"""Etkileşimli donanım kabul testi.

Rapor iki ayrı bölüm tutar:
  automatic  -> programın kendi ölçtüğü/okuduğu değerler (yönlendirme, varsayılan çıkış,
                ses motoru, HDMI algılama, mikrofon ölçümü, kırpılma sayacı)
  listener   -> yalnızca dinleyicinin "duydum / duymadım" veya "evet / hayır" onayı
Her adımdan sonra rapor diske yazılır. Bir adım hata verse de rapor kaybolmaz.
"""
import json
import subprocess
import time

from .routing import LEFT, RIGHT, default as default_sink

YES = {'duydum', 'evet', 'e', 'd', 'yes', 'y'}
NO = {'duymadım', 'duymadim', 'hayır', 'hayir', 'h', 'no', 'n'}
SKIP = {'atla', 'a', 'skip', 's'}
REPLAY = {'tekrar', 't'}


class Acceptance:
    def __init__(self, engine, ask=input, say=print, sleep=time.sleep, current_default=default_sink,
                 video_seconds=None):
        self.engine = engine
        self.ask = ask
        self.say = say
        self.sleep = sleep
        self.current_default = current_default
        self.video_seconds = video_seconds
        self.path = engine.directory/'hardware-acceptance.json'
        self.report = {'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'automatic': {}, 'listener': {},
                       'errors': {}, 'summary': {}}

    # ---- yardımcılar -------------------------------------------------------------
    def save(self):
        self.report['summary'] = self.summary()
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.report, ensure_ascii=False, indent=2, default=str))
        temporary.replace(self.path)

    def auto(self, key, passed, **details):
        self.report['automatic'][key] = {'passed': passed, **details}
        self.say(f"  [OTOMATİK] {key}: {'GEÇTİ' if passed else 'KALDI'} {details if details else ''}")
        self.save()
        return passed

    def listen(self, key, question, play=None):
        """Dinleyici onayı. play verilirse önce ses çalınır, 'tekrar' ile yeniden çalınır."""
        while True:
            if play:
                play()
            answer = self.ask(f'  [DİNLEYİCİ] {question} (duydum/duymadım, evet/hayır, tekrar, atla) > ').strip().lower()
            if answer in REPLAY and play:
                continue
            if answer in YES | NO | SKIP:
                break
            self.say('  Lütfen duydum / duymadım, evet / hayır, tekrar veya atla yazın.')
        result = 'evet' if answer in YES else 'hayır' if answer in NO else 'atlandı'
        self.report['listener'][key] = {'question': question, 'answer': result}
        self.save()
        return result

    def note(self, key, question):
        self.report['listener'][key] = {'question': question, 'answer': 'not', 'note': self.ask(f'  [NOT] {question} > ').strip()}
        self.save()

    def wait_for(self, predicate, seconds):
        limit = time.monotonic()+seconds
        while time.monotonic() < limit:
            try:
                if predicate():
                    return True
            except Exception:
                pass
            self.sleep(.5)
        return False

    def tone(self, mode):
        return lambda: (self.engine.test(mode), self.sleep(.2))

    def step(self, key, function):
        self.say('')
        try:
            function()
        except EOFError:
            raise
        except Exception as error:
            self.report['errors'][key] = str(error)
            self.say(f'  HATA ({key}): {error}')
            self.save()

    def summary(self):
        automatic = self.report['automatic']
        listener = self.report['listener']
        return {
            'automatic_passed': sorted(k for k, v in automatic.items() if v.get('passed') is True),
            'automatic_failed': sorted(k for k, v in automatic.items() if v.get('passed') is False),
            'listener_yes': sorted(k for k, v in listener.items() if v['answer'] == 'evet'),
            'listener_no': sorted(k for k, v in listener.items() if v['answer'] == 'hayır'),
            'skipped': sorted(k for k, v in listener.items() if v['answer'] == 'atlandı'),
            'errors': sorted(self.report['errors']),
        }

    # ---- adımlar -------------------------------------------------------------------
    def preflight(self):
        self.say('1/8 Ön kontrol (otomatik)')
        state = self.engine.state()
        self.report['automatic']['before'] = {'passed': None, 'default_sink': self.current_default(), 'state': state}
        names = {s['name']: s for s in state.get('sinks', [])}
        saved = self.engine.devices
        self.left = saved.get('left') or LEFT
        self.right = saved.get('right') or RIGHT
        self.say(f'  Sol (laptop): {self.left}\n  Sağ (HDMI):   {self.right}')
        if self.ask('  Bu çıkışlar doğru mu? Enter = evet, değiştirmek için "h" > ').strip().lower() in NO:
            for name in names:
                self.say('   ', name)
            self.left = self.ask('  Laptop çıkış adı > ').strip()
            self.right = self.ask('  HDMI çıkış adı > ').strip()
        self.auto('devices_present', self.left in names and self.right in names, left=self.left, right=self.right)
        rates = {n: names[n].get('sample_specification', '') for n in (self.left, self.right) if n in names}
        self.auto('both_48khz', all('48000' in str(v) for v in rates.values()) and len(rates) == 2, rates=rates)
        self.has_combined = 'combined' in names
        self.auto('combined_present', self.has_combined)

    def start(self):
        self.say('2/8 Desk Stereo başlatılıyor (otomatik)')
        self.previous_default = self.current_default()
        self.engine.start(self.left, self.right)
        self.engine.set_profile('desk')
        desk = self.engine.routing.input_name
        self.auto('desk_default_sink', self.wait_for(lambda: self.current_default() == desk, 5), expected=desk,
                  actual=self.current_default())
        worker = getattr(self.engine, 'worker', None)
        self.auto('dsp_worker_alive', bool(worker and worker.is_alive()))
        links = pw_links(self.engine.routing.bus_name)
        if links is not None:
            self.auto('pipewire_links', links == 4, count=links, expected=4)

    def channels(self):
        self.say('3/8 Sol / Sağ / Merkez (dinleyici). Sistem sesini düşük tutun, sandalyede oturun.')
        self.listen('left_only_laptop', 'Bip sesini YALNIZ laptoptan duydunuz mu?', self.tone('left'))
        self.listen('right_only_monitor', 'Bip sesini YALNIZ monitörden duydunuz mu?', self.tone('right'))
        self.listen('center_mono_tone', 'Mono ton iki cihazın ORTASINDAN geliyor gibi mi?', self.tone('mono'))
        self.say('  Konuşma referansı: tarayıcıda bir konuşma/podcast videosu açın. Genişlik geçici olarak 0 (mono) yapılıyor.')
        width = self.engine.settings.get('width', 1)
        self.engine.update({'width': 0})
        try:
            self.listen('center_speech', 'Konuşmacının sesi ekranın ortasında, tek kaynak gibi mi?')
        finally:
            self.engine.update({'width': width})

    def clicks(self):
        self.say('4/8 Tıklama ile zaman hizalama (dinleyici + ayar)')
        self.say('  Tıklamalar iki cihazdan aynı anda çalınır. Çift vuruş/yankı duyarsanız önce gelen tarafı söyleyin.')
        for _ in range(12):
            self.engine.test('clicks')
            answer = self.ask('  Tek vuruş mu? "evet" | erken gelen taraf "sol"/"sağ" [+ms, örn. "sol 5"] | "tekrar" | "atla" > ').strip().lower()
            parts = answer.split()
            if not parts or parts[0] in REPLAY:
                continue
            if parts[0] in YES | SKIP | NO:
                break
            if parts[0] in ('sol', 'sağ', 'sag'):
                side = 'left' if parts[0] == 'sol' else 'right'
                other = 'right' if side == 'left' else 'left'
                try:
                    step = float(parts[1].replace(',', '.')) if len(parts) > 1 else 2.0
                except ValueError:
                    step = 2.0
                # Önce gelen tarafı geciktir; karşı taraf zaten gecikmeliyse önce onu azalt.
                settings = self.engine.settings
                if settings[other]['delay_ms'] >= step:
                    self.engine.update({other: {'delay_ms': settings[other]['delay_ms']-step}})
                else:
                    self.engine.update({side: {'delay_ms': settings[side]['delay_ms']+step}})
                s = self.engine.settings
                self.say(f"  Gecikme: sol {s['left']['delay_ms']:.1f} ms, sağ {s['right']['delay_ms']:.1f} ms")
        s = self.engine.settings
        self.report['automatic']['click_alignment_delays'] = {'passed': None, 'left_delay_ms': s['left']['delay_ms'],
                                                               'right_delay_ms': s['right']['delay_ms']}
        self.listen('clicks_single', 'Son ayarla tıklamalar tek vuruş gibi mi?', self.tone('clicks'))

    def microphone(self):
        self.say('5/8 Mikrofonla otomatik ölçüm (isteğe bağlı, otomatik)')
        sources = [s['name'] for s in self.engine.state().get('sources', [])
                   if not s['name'].endswith('.monitor') and s.get('monitor_of_sink') in (None, 4294967295, '4294967295')]
        for name in sources:
            self.say('   ', name)
        self.source = self.ask('  Mikrofonu dinleme noktasına koyun. Mikrofon adı (Enter = atla) > ').strip()
        if not self.source:
            self.report['automatic']['calibration'] = {'passed': None, 'skipped': True}
            self.save()
            return
        result = self.measure()
        self.auto('calibration', bool(result.get('valid')), result=result)
        if result.get('valid') and self.ask('  Düzeltmeyi uygulayıp yeniden ölçeyim mi? (evet/hayır) > ').strip().lower() in YES:
            self.engine.apply_calibration()
            self.wait_for(lambda: not self.engine.calibration_process, 30)
            self.auto('calibration_residual', bool(self.engine.calibration.get('valid')), result=self.engine.calibration)

    def measure(self):
        self.engine.calibrate(self.source)
        self.wait_for(lambda: not self.engine.calibration_process, 30)
        return dict(self.engine.calibration)

    def video(self):
        seconds = self.video_seconds
        if seconds is None:
            raw = self.ask('6/8 Video akıcılık/senkron testi. Süre dakika (Enter = 10, 0 = atla) > ').strip()
            seconds = 600 if not raw else max(0, float(raw.replace(',', '.')))*60
        if not seconds:
            self.report['listener']['video'] = {'question': 'video', 'answer': 'atlandı'}
            self.save()
            return
        self.say('  Tarayıcıda dudak hareketi görünen bir video (konuşma veya müzik klibi) tam ekranda oynatın.')
        self.ask('  Video oynuyorsa Enter > ')
        self.listen('video_start_lipsync', 'Başlangıçta dudak hareketi ile ses senkron mu?')
        self.listen('video_start_devices', 'Başlangıçta iki cihaz arasında yankı/çift ses YOK mu?')
        clipped_before = int(self.engine.dsp_status.get('clipped_samples', 0) or 0)
        samples, elapsed = [], 0.0
        while elapsed < seconds:
            interval = min(30.0, seconds-elapsed)
            self.sleep(interval)
            elapsed += interval
            worker = getattr(self.engine, 'worker', None)
            samples.append({'t': round(elapsed), 'worker_alive': bool(worker and worker.is_alive()),
                            'default_sink': self.current_default(), 'peak': self.engine.dsp_status.get('peak'),
                            'clipped_samples': self.engine.dsp_status.get('clipped_samples')})
            self.say(f'  Kalan {int(seconds-elapsed)} saniye')
        desk = self.engine.routing.input_name
        self.auto('video_engine_stable', all(s['worker_alive'] and s['default_sink'] == desk for s in samples),
                  seconds=seconds, samples=samples, clipped_last_block_before=clipped_before)
        self.listen('video_end_smooth', 'Süre boyunca takılma, cızırtı veya kesinti OLMADI mı?')
        self.listen('video_end_lipsync', 'Sonda dudak senkronu hâlâ doğru mu?')
        self.listen('video_end_devices', 'Sonda iki cihaz arasında yankı/kayma YOK mu?')
        if getattr(self, 'source', ''):
            result = self.measure()
            self.auto('drift_end_calibration', bool(result.get('valid')), result=result)

    def hdmi(self):
        self.say('7/8 HDMI sök-tak ve otomatik toparlanma')
        self.say('  Bir müzik/video açık kalsın.')
        self.ask('  HDMI kablosunu ŞİMDİ çıkarın, sonra Enter > ')
        left, desk = self.left, self.engine.routing.input_name
        self.auto('unplug_fallback_to_laptop', self.wait_for(lambda: self.current_default() == left, 20),
                  expected=left, actual=self.current_default(), status=self.engine.state().get('status'))
        self.listen('unplug_both_channels', 'Laptoptan müziğin iki kanalı (tam stereo) duyuluyor mu?')
        self.ask('  HDMI kablosunu ŞİMDİ takın, sonra Enter > ')
        self.auto('replug_desk_restored', self.wait_for(lambda: self.current_default() == desk, 30),
                  expected=desk, actual=self.current_default(), status=self.engine.state().get('status'))
        self.listen('replug_audio_back', 'Masa düzeni geri geldi mi (sol laptop, sağ monitör, uygulama sesi devam ediyor)?',
                    self.tone('right'))

    def combined(self):
        self.say('8/8 Eski combined profiline dönüş')
        if not self.has_combined:
            self.auto('combined_profile', False, reason='Sistemde "combined" çıkışı yok; adım atlandı.')
            return
        self.engine.set_profile('combined')
        self.auto('combined_default_sink', self.wait_for(lambda: self.current_default() == 'combined', 5),
                  actual=self.current_default())
        self.listen('combined_works', 'Eski combined düzeninde ses iki cihazdan da geliyor mu?')
        self.engine.set_profile('desk')

    def finish(self):
        previous = getattr(self, 'previous_default', None)
        try:
            self.engine.stop()
        finally:
            after = self.current_default()
            self.auto('stop_restores_default', previous is None or after == previous, expected=previous, actual=after)
            owned = pulse_modules_owned()
            if owned is not None:
                self.auto('no_owned_modules_left', owned == 0, count=owned)

    def run(self):
        self.say('Desk Stereo • donanım kabul testi')
        self.say('Desk Stereo arayüzü kapalı olmalı. Diğer sesleri durdurun, sistem seviyesini düşük tutun.')
        self.say('[OTOMATİK] satırları program ölçer; [DİNLEYİCİ] satırları sizin onayınızdır.')
        try:
            self.step('preflight', self.preflight)
            if self.report['automatic'].get('devices_present', {}).get('passed'):
                self.step('start', self.start)
            else:
                self.report['errors'].setdefault('start', 'Seçilen çıkışlar bulunamadı; ses düzeni değiştirilmedi.')
            if 'start' in self.report['errors']:
                self.say('Ses motoru başlamadı; dinleme adımları atlanıyor.')
            else:
                for key, function in (('channels', self.channels), ('clicks', self.clicks), ('microphone', self.microphone),
                                      ('video', self.video), ('hdmi', self.hdmi), ('combined', self.combined)):
                    self.step(key, function)
        except (KeyboardInterrupt, EOFError):
            self.report['errors']['interrupted'] = 'Kullanıcı testi yarıda kesti.'
        finally:
            self.step('finish', self.finish)
            self.report['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
            self.save()
        summary = self.report['summary']
        self.say('\nÖZET')
        self.say(f"  Otomatik geçen: {len(summary['automatic_passed'])}  kalan: {summary['automatic_failed']}")
        self.say(f"  Dinleyici evet: {len(summary['listener_yes'])}  hayır: {summary['listener_no']}  atlanan: {summary['skipped']}")
        if summary['errors']:
            self.say(f"  Hatalar: {summary['errors']}")
        self.say(f'Rapor: {self.path}')
        return self.report


def pw_links(bus):
    """Özel bus monitöründen çıkan PipeWire bağlantı sayısı; PipeWire yoksa None."""
    if not bus:
        return None
    try:
        lines = subprocess.run(['pw-link', '-l', '-o'], capture_output=True, text=True, timeout=5).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    count, inside = 0, False
    for line in lines:
        if not line.startswith(' '):
            inside = line.startswith(bus+':monitor_')
        elif inside and '|->' in line:
            count += 1
    return count


def pulse_modules_owned():
    try:
        rows = subprocess.run(['pactl', 'list', 'short', 'modules'], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return sum('desk_input_' in row or 'desk_bus_' in row or 'desk_side' in row for row in rows.splitlines())


def run(engine, video_seconds=None):
    return Acceptance(engine, video_seconds=video_seconds).run()
