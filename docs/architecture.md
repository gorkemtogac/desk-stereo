# Desk Stereo ses yolu

Uygulamalar tek bir stereo çıkış görür. DSP ve yönlendirme 48 kHz float32 çalışır.

## Mimari şema

```text
 Tarayıcı / video / müzik çalar / Desk Stereo parça mikseri (stems.py)
                    │  stereo (L,R) — uygulamanın kendi örnekleme hızı
                    ▼
 ┌───────────────────────────────────────────────┐
 │ desk_input_<token>  (null sink, 48 kHz, 2 kn) │  ← sistem varsayılanı (routing.py)
 └───────────────────────────────────────────────┘
   [1] YENİDEN ÖRNEKLEME: 44.1 kHz vb. akışlar burada ses sunucusu tarafından
       48 kHz'e çevrilir. Parça mikseri kendi içinde 48 kHz'e çevirir.
                    │ .monitor  (libpulse-simple kaydı, 480 çerçeve = 10 ms)
                    ▼
 ┌──────────────── DSP işçisi (engine.py → dsp.py Processor, ayrı süreç) ─────────────┐
 │  M=(L+R)/2, S=(L−R)/2 → genişlik w / "miksin içine bak"                           │
 │  → BAS YÖNETİMİ (BassStage): zayıf cihaz LR4 yüksek geçiren; kesilen LR4 alçak    │
 │    geçiren bas güçlü cihaza eklenir; cihaz başına 2. derece koruma filtresi       │
 │  → cihaz başına otomatik EQ (mikrofon taraması) + manuel parametrik EQ            │
 │    (biquad zinciri, 30 ms çapraz geçiş)                                            │
 │  → cihaz başına kazanç, solo/sessiz, ana seviye (20 ms rampa)                     │
 │  → [2] CİHAZ BAŞINA GECİKME: 1 sn'lik örnek geçmişinden kesirli okuma           │
 │        (sol kanal = laptop gecikmesi, sağ kanal = HDMI gecikmesi, 0–1000 ms)       │
 │  Çıkış: (L', R')  — L' yalnız laptop, R' yalnız HDMI için işlenmiş sinyal         │
 └────────────────────────────────────────────────────────────────────────────────────┘
                    │ libpulse-simple oynatma
                    ▼
 ┌───────────────────────────────────────────────┐
 │ desk_bus_<token>   (null sink, 48 kHz, 2 kn)  │  ← yalnız Desk Stereo kullanır
 └───────────────────────────────────────────────┘
                    │ monitor_FL = L'          monitor_FR = R'
   [3] KANAL AYRIMI  (L,R) → (L,L) / (R,R)   (routing.py)
                    │
     ┌──────────────┴──────────────────────────┐
     ▼                                         ▼
  PipeWire (bu makine): pw-link -L         PipeWire (bu makine): pw-link -L
   monitor_FL → analog playback_FL          monitor_FR → HDMI playback_FL
   monitor_FL → analog playback_FR          monitor_FR → HDMI playback_FR
  Native PulseAudio:                       Native PulseAudio:
   module-remap-source                      module-remap-source
     master_channel_map=front-left,front-left  master_channel_map=front-right,front-right
   → module-loopback adjust_time=1          → module-loopback adjust_time=1
     latency_msec=80                           latency_msec=80
     │                                         │
   [4] SAAT KAYMASI TELAFİSİ: analog ve HDMI ayrı ALSA kartları = ayrı kristaller.
       PipeWire: grafik sürücüsü olmayan aygıtı uyarlamalı yeniden örnekler.
       Native PulseAudio: her loopback hızını saniyede bir hedef aygıta göre ayarlar.
     ▼                                         ▼
 alsa_output.pci-0000_00_1f.3.analog-stereo  alsa_output.pci-0000_01_00.1.hdmi-stereo
   SOL: laptop hoparlörleri (L', L')            SAĞ: monitör hoparlörleri (R', R')
```

| Konu | Uygulandığı bileşen |
|---|---|
| Kanal ayrımı `(L,R) → (L,L)/(R,R)` | `routing.py`: PipeWire'da `write_pw_links` (4 bağlantı), native PulseAudio'da `_connect` içindeki `module-remap-source` |
| Uygulama akışlarının 48 kHz'e çevrilmesi | Ses sunucusu (`desk_input` null sink'e yazarken); parça mikseri `stems.read_audio`/`StemMixer` içinde |
| Aygıtlar arası saat kayması telafisi | PipeWire grafiği (uyarlamalı yeniden örnekleme) veya `module-loopback adjust_time=1`. Desk Stereo kendi kayma telafisini yapmaz |
| Cihaz başına gecikme (zaman hizalama) | `dsp.py Processor.process`: örnek geçmişi + kesirli interpolasyon. Değeri kalibrasyon (`calibration.py`) veya kullanıcı belirler |
| Genişlik, Mid/Side, EQ, kazanç | `dsp.py`, ayrı DSP sürecinde (`engine.audio_worker`) |
| Bas aktarımı ve koruma filtresi | `dsp.py BassStage`; değerleri `speakers.py` (tarama ölçümü) önerir |
| PulseAudio'da `combined` | `server.py`: `~/.config/pulse/default.pa` içinde null sink + 2 loopback (combine-sink yerine) |
| HDMI kaybı / dönüşü | `routing.Routing.tick` → `_apply_profile` (saniyede bir); arka planda çökme kurtarması `guardian.py` |

Her başlatmada iki geçici PulseAudio null sink oluşur. DSP işçisi libpulse-simple ile girişin monitor kaynağını okur, işlenen stereo çerçeveleri ikinci çıkışa yazar. İşçi hazır olduğunu bildirdikten sonra yönlendirme sınıfı kullanıcı akışlarını taşır. Genişlik 1 iken DSP girişindeki sol ve sağ birbirinden bağımsızdır. Bir cihazın iki fiziksel kanalına aynı örnekler gönderilir.

## Sunucu ve saat farkları

Test makinesinde `pactl info` gerçek sunucuyu **PulseAudio (on PipeWire 0.3.48)** olarak bildirdi. Analog ve HDMI çıkışları ayrı ALSA kartlarında, ikisi de 48 kHz. Desk Stereo bu kurulumda PulseAudio istemci arayüzüyle sanal çıkış oluşturur. Mevcut PipeWire grafiğine `pw-link` ile dört bağlantı ekler. Özel çıkışın `monitor_FL` portu laptopun `playback_FL` ve `playback_FR` portlarına, `monitor_FR` ise HDMI tarafındaki iki porta bağlıdır. Bağlı aygıtlarda grafiğin saatiyle farklı çalışan donanımı PipeWire uyarlamalı olarak yeniden örnekler. Ses sunucusu ve oturum yöneticisi kurulum boyunca korunur. [PipeWire aygıt saatleri ve resampling](https://docs.pipewire.org/page_man_pipewire-props_7.html)

Yerel PulseAudio sunucusunda her dalda bir `module-remap-source` ve bir `module-loopback` çalışır. Kaynakta `master_channel_map=front-left,front-left` veya `front-right,front-right`, her iki dalda `channel_map=front-left,front-right remix=no` kullanılır. Çıkışa ulaşan iki kanal açıkça çoğaltılmıştır. Loopback her saniye (`adjust_time=1`) ilgili aygıtın saatine göre hızını düzenler. 80 ms loopback gecikmesi bir tampon hedefidir. DSP içindeki kanal başına gecikme ise örnek geçmişinden okunan sinyale uygulanır. İşletim sistemi ve ekran elektroniğinin sabit gecikmesi akustik ölçümle ayrıca dengelenebilir. [PulseAudio modül belgesi](https://www.freedesktop.org/wiki/Software/PulseAudio/Documentation/User/Modules/)

## DSP seçimi

CamillaDSP'nin Linux sürümü, derlerken seçilmişse `Pulse` giriş/çıkışlarını destekler. İki kanallı monitor ve özel sink bu modelle uyumludur. Proje ayrıca yapılandırma doğrulama ve WebSocket üzerinden yapılandırma değişiklikleri sunar. Bu makinenin PATH’inde CamillaDSP yürütülebilir dosyası bulunmadı. Çalışan sürüm ayrı süreçte NumPy ve SciPy kullanır. Genişlik, taraf başına kazanç, gecikme, EQ ve geçici mono dinleme aynı çerçeve dizisi üzerinde uygulanır. Kontrol değişiklikleri çalışan işçiye kuyruktan iletilir. Ek DSP çalıştırılabilir dosyası veya ağ indirmesi gerekmiyor. [CamillaDSP proje ve cihaz belgeleri](https://github.com/HEnquist/camilladsp)

Örnek geçmişi, kanal başına bir saniyelik gecikmeyi tutar. Kesirli örneklerde iki komşu örnek arasında interpolasyon yapılır. 48 kHz'de 25 ms, 1.200 örnektir. Kısa geçişler kazanç ve filtre değişikliklerindeki keskin sıçramaları sınırlar. Native PulseAudio modülü ile PipeWire grafiğinin akış tamponları, DAC ve televizyon elektroniği toplam uçtan uca süreye eklenir.

## Profil ve kaynak sahipliği

- **Desk Stereo** sanal girişi varsayılan yapar. Başlatıldığında önceki varsayılan, seçilen iki çıkış ve mevcut combined üstündeki açık kullanıcı akışları taşınır. Ses motorunun ve diğer modüllerin iç akışları filtrelenir.
- **Combined** mevcut `combined` çıkışını seçer. Yapılandırması ve donanım bağlantıları kullanıcıya aittir.
- **Laptop** normal stereo akışı doğrudan seçilen laptop çıkışına taşır. HDMI kaybı veya laptop kulaklık portunun etkinleşmesi de doğrudan stereo yolu kullanır. HDMI geri geldiğinde masa profili tekrar kurulabilir. Kullanıcının oturum sırasında başka bir varsayılan aygıt seçmesi otomatik devralmayı durdurur.
- Her oturuma benzersiz bir ad atanır. Diskteki geçici günlük ilk modül yüklenmeden önce eski varsayılanı ve bu adı saklar. Her taşınan akış başlangıç aygıtıyla kaydedilir. Durdurma veya çökme kurtarması kullanıcı tercihlerini dikkate alır ve sunucudaki gerçek modül argümanlarını bu oturumun kesin adlarıyla eşleştirerek temizlik yapar. PipeWire bağlantıları özel çıkış düğümü kaldırıldığında kaybolur.

## Tekrarlanabilir kanal ölçümü

`/usr/bin/python3 tools/prototype.py` ayrı bir PulseAudio sunucusunda sanal laptop ve HDMI çıkışlarının stereo monitor kayıtlarını alır. `--live-virtual` aynı testi oturumun sunucusunda geçici sanal hedeflerle yürütür. `--save /tmp/desk-kayit-yeni` ile yeni dizinde 48 kHz ham stereo float32 kayıtları saklanabilir. Her iki dalın iki kanalında istenen tonun genliği, karşı dalın ton sızıntısı ve kanal kopyaları arasındaki maksimum fark ölçülür.

| Kayıt | Her iki laptop kanalı, 480 Hz | Her iki HDMI kanalı, 1360 Hz | Karşı taraftaki ton | Aynı cihazdaki kanalların farkı |
|---|---:|---:|---:|---:|
| Oturumun PipeWire 0.3.48 sunucusu, sanal hedefler | 0,17000 | 0,17000 | <0,0000001 | 0 |
| Ayrı PulseAudio 15.99.1 sunucusu, sanal hedefler | 0,16570 | 0,13759 | <0,000001 | 0 |

Ölçüm özel stereo çıkıştan itibaren yazılım yönlendirmesini kapsar. Ayrı PulseAudio sunucusunda yeniden örnekleme sırasında sabit frekans bininde ölçülen genlik değişebilir. Fiziksel hoparlörler ile dinleme noktasındaki gecikme, masa düzeni ve seçilen mikrofonla ayrıca ölçülür.

## Motor üzerinden doğrulama

`/usr/bin/python3 tools/prototype.py --engine-isolated` seçeneği sanal masaüstünde gerçek `Engine.start` giriş noktasından DSP’yi çalıştırır. Sürekli kayıt içinde üç darbe çiftiyle önce sıfır, ardından sol tarafta 25 ms gecikme ölçülür. İki taraftaki varış zamanlarının farkındaki değişim DSP çıkışında **25,000 ms**, ayrı sanal cihazların kayıtlarında **24,979 ms** bulundu. Aynı koşuda zaten çalan ve başlangıçta laptopa bağlı olan akışın varsayılan combined üzerinden masa profiline alınması, iki HDMI çıkarma/takma çevrimi, her iki alternatif profil, eski varsayılan ve özgün akış aygıtının geri yüklenmesi, yarıda kalan başlatmanın temizlenmesi sınandı. Sonraki koşuda sahip süreç normal kapanış yapmadan sonlandırıldı ve özgün çıkışlarla birlikte oturum günlüğü kurtarıldı. Ayrı bir haricî çıkış seçiminin durdurma sırasında korunduğu da sınandı.

Test makinesinde 48 kHz, 480 çerçevelik blok, her kanalda üç parametrik EQ bandı ve sırasıyla 25/5 ms gecikme ile yapılan yerel zamanlamada 100 ısınma bloğundan sonra 1.000 blok işlendi. 10 ms bütçeli blok için medyan **1,269 ms**, yüzde 95 **1,497 ms**, yüzde 99 **1,656 ms** sürdü. Bu süreler yalnız DSP hesaplamasına aittir. Fiziksel ses yolunun toplam gecikmesini ve uzun süreli cihaz kaymasını ölçmek için gerçek çıkışlarla akustik kayıt gerekir.
