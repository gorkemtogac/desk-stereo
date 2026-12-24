# Desk Stereo

> Bu proje vibe coding ile yapıldı, sorun çıkabilir. Ses deneyimimi arttırdığı için severek paylaşıyorum.

**Linux'ta laptop ve HDMI monitörü masa boyunda tek bir stereo sisteme dönüştürür.**
Laptop hoparlörü sol, monitör hoparlörü sağ kanal olur.

[English](README.md) · Yalnız Linux · PulseAudio / PipeWire · MIT

![Sahne görünümü](docs/img/stage.png)

## Özellikler

- Tüm uygulamalar (Spotify, tarayıcı, çalarlar) için **tek sanal stereo çıkış**
- Cihaz başına **gecikme, seviye, 3 bant EQ ve bas yönetimi**
- **Stereo genişliği** ve basılı tutunca yan sinyali dinleme
- **Song-aware EQ**: çalan şarkının türünü bulup uygun profili uygular (isteğe bağlı)
- **Now playing**: hangi uygulama ne çalıyor, ses hangi çıkıştan gidiyor
- **HDMI sök-tak kurtarması**: ses laptopa geçer, monitör gelince geri döner
- **Senkron koruması**: PulseAudio bir hoparlörü geride bırakırsa (underrun sonrası büyüyen gecikme) çıkış ya da aktarım kanalı otomatik yenilenir. Kısa bir ses boşluğu duyulabilir.
- İsteğe bağlı **mikrofonla kalibrasyon** ve Demucs ile **enstrüman ayırma**
- Uygulama içinden **PulseAudio ↔ PipeWire** geçişi

Uygulama arayüzü İngilizcedir.

## Gereksinimler

Python 3.10+ ve PulseAudio ya da PipeWire (`pipewire-pulse`) olan bir Linux.
Linux Mint 21.2 üzerinde, laptop + bir HDMI monitörle geliştirildi ve denendi. Başka düzenler henüz doğrulanmadı.

```sh
sudo apt install python3-numpy python3-scipy python3-gi python3-gi-cairo \
  gir1.2-gtk-4.0 gir1.2-adw-1 python3-tk python3-venv \
  pulseaudio-utils libpulse0 playerctl ffmpeg
```

PipeWire'da ayrıca `pipewire-bin` gerekir. GTK4/libadwaita yoksa daha sade Tk arayüzü açılır.

## Kurulum

```sh
git clone https://github.com/gorkemtogac/desk-stereo.git
cd desk-stereo
./install.sh          # yalnız kullanıcı dizinine, sudo istemez
desk-stereo
```

Çıkışlar otomatik algılanır (ilk analog çıkış sol, ilk HDMI çıkışı sağ); **Setup → Devices** altından değiştirilebilir.
**Start** ile açılır, **Stop and restore** ile önceki ses düzeni geri gelir.

## Şarkıya göre EQ (isteğe bağlı)

Tür bulma ve EQ profilleri Halil Erden'in [spotify-autoeq](https://github.com/hllerden/spotify-autoeq) projesinden (MIT) gelir. Pakete dahil değildir:

```sh
sudo apt install python3-yaml playerctl
git clone https://github.com/hllerden/spotify-autoeq.git ~/.local/share/spotify-autoeq-source
```

Tür bulmak için çalan şarkının sanatçı ve başlığı iTunes, Deezer ve MusicBrainz'e gönderilir. Sonuçlar yerelde önbelleğe alınır.

## Bilinmesi gerekenler

- Uygulamadan ses sunucusu değiştirmek `~/.config/pulse/default.pa` dosyasını yazar ve kullanıcı servislerini maskeler/açar. Mevcut `default.pa` dosyanızı önce yedekleyin.
- Çalışırken varsa `spotify-autoeq.service` duraklatılır. Kapatmak için: `DESK_PAUSE_SERVICES= desk-stereo`
- Enstrüman ayırma yalnız yerel dosyalarda çalışır.

## Sorun giderme ve kaldırma

```sh
desk-stereo --diagnose   # salt okunur JSON raporu
desk-stereo --recover    # çökme sonrası kalan sanal aygıtları temizler
./uninstall.sh           # uygulamayı kaldırır; ayarlar kalır
```

## Lisans

[MIT](LICENSE)
