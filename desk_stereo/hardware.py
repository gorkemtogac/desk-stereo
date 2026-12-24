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
REPLAY = {'tekrar', 't', 'replay', 'r'}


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
        self.say(f"  [AUTO] {key}: {'PASS' if passed else 'FAIL'} {details if details else ''}")
        self.save()
        return passed

    def listen(self, key, question, play=None):
        """Dinleyici onayı. play verilirse önce ses çalınır, 'tekrar' ile yeniden çalınır."""
        while True:
            if play:
                play()
            answer = self.ask(f'  [LISTENER] {question} (yes/no, replay, skip) > ').strip().lower()
            if answer in REPLAY and play:
                continue
            if answer in YES | NO | SKIP:
                break
            self.say('  Enter yes, no, replay or skip.')
        # Keep the original answer codes in hardware-acceptance.json.
        result = 'evet' if answer in YES else 'hayır' if answer in NO else 'atlandı'
        self.report['listener'][key] = {'question': question, 'answer': result}
        self.save()
        return result

    def note(self, key, question):
        self.report['listener'][key] = {'question': question, 'answer': 'not', 'note': self.ask(f'  [NOTE] {question} > ').strip()}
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
            self.say(f'  ERROR ({key}): {error}')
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
        self.say('1/8 Preflight checks (automatic)')
        state = self.engine.state()
        self.report['automatic']['before'] = {'passed': None, 'default_sink': self.current_default(), 'state': state}
        names = {s['name']: s for s in state.get('sinks', [])}
        saved = self.engine.devices
        self.left = saved.get('left') or LEFT
        self.right = saved.get('right') or RIGHT
        self.say(f'  Left (laptop): {self.left}\n  Right (HDMI):  {self.right}')
        if self.ask('  Are these outputs correct? Press Enter for yes or type "n" to change them > ').strip().lower() in NO:
            for name in names:
                self.say('   ', name)
            self.left = self.ask('  Laptop output name > ').strip()
            self.right = self.ask('  HDMI output name > ').strip()
        self.auto('devices_present', self.left in names and self.right in names, left=self.left, right=self.right)
        rates = {n: names[n].get('sample_specification', '') for n in (self.left, self.right) if n in names}
        self.auto('both_48khz', all('48000' in str(v) for v in rates.values()) and len(rates) == 2, rates=rates)
        self.has_combined = 'combined' in names
        self.auto('combined_present', self.has_combined)

    def start(self):
        self.say('2/8 Starting Desk Stereo (automatic)')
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
        self.say('3/8 Left / Right / Center (listener). Sit at your desk and keep the system volume low.')
        self.listen('left_only_laptop', 'Did you hear the beep ONLY from the laptop?', self.tone('left'))
        self.listen('right_only_monitor', 'Did you hear the beep ONLY from the monitor?', self.tone('right'))
        self.listen('center_mono_tone', 'Does the mono tone sound centered between the devices?', self.tone('mono'))
        self.say('  Play a talk or podcast in your browser. Width will temporarily change to 0 (mono).')
        width = self.engine.settings.get('width', 1)
        self.engine.update({'width': 0})
        try:
            self.listen('center_speech', 'Does the voice sound like a single source at the center of the screen?')
        finally:
            self.engine.update({'width': width})

    def clicks(self):
        self.say('4/8 Click alignment (listener and adjustment)')
        self.say('  Both devices play clicks together. If you hear two clicks or an echo, name the earlier side.')
        for _ in range(12):
            self.engine.test('clicks')
            answer = self.ask('  One click? Enter "yes", the earlier side ("left" or "right", optionally with ms, e.g. "left 5"), "replay" or "skip" > ').strip().lower()
            parts = answer.split()
            if not parts or parts[0] in REPLAY:
                continue
            if parts[0] in YES | SKIP | NO:
                break
            if parts[0] in ('sol', 'sağ', 'sag', 'left', 'right'):
                side = 'left' if parts[0] in ('sol', 'left') else 'right'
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
                self.say(f"  Delay: left {s['left']['delay_ms']:.1f} ms, right {s['right']['delay_ms']:.1f} ms")
        s = self.engine.settings
        self.report['automatic']['click_alignment_delays'] = {'passed': None, 'left_delay_ms': s['left']['delay_ms'],
                                                               'right_delay_ms': s['right']['delay_ms']}
        self.listen('clicks_single', 'Do the clicks sound like one beat now?', self.tone('clicks'))

    def microphone(self):
        self.say('5/8 Automatic microphone measurement (optional)')
        sources = [s['name'] for s in self.engine.state().get('sources', [])
                   if not s['name'].endswith('.monitor') and s.get('monitor_of_sink') in (None, 4294967295, '4294967295')]
        for name in sources:
            self.say('   ', name)
        self.source = self.ask('  Place the mic at the listening position. Microphone name (Enter to skip) > ').strip()
        if not self.source:
            self.report['automatic']['calibration'] = {'passed': None, 'skipped': True}
            self.save()
            return
        result = self.measure()
        self.auto('calibration', bool(result.get('valid')), result=result)
        if result.get('valid') and self.ask('  Apply the correction and measure again? (yes/no) > ').strip().lower() in YES:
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
            raw = self.ask('6/8 Video playback and sync test. Duration in minutes (Enter for 10, 0 to skip) > ').strip()
            seconds = 600 if not raw else max(0, float(raw.replace(',', '.')))*60
        if not seconds:
            self.report['listener']['video'] = {'question': 'video', 'answer': 'atlandı'}
            self.save()
            return
        self.say('  Play a full-screen video in your browser with visible lip movements, such as a talk or music video.')
        self.ask('  Press Enter when the video starts > ')
        self.listen('video_start_lipsync', 'Is the audio in sync with lip movements at the start?')
        self.listen('video_start_devices', 'Is the sound free of echoes or doubling at the start?')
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
            self.say(f'  {int(seconds-elapsed)} seconds left')
        desk = self.engine.routing.input_name
        self.auto('video_engine_stable', all(s['worker_alive'] and s['default_sink'] == desk for s in samples),
                  seconds=seconds, samples=samples, clipped_last_block_before=clipped_before)
        self.listen('video_end_smooth', 'Was playback free of stutters, crackles and dropouts throughout?')
        self.listen('video_end_lipsync', 'Is lip sync still correct at the end?')
        self.listen('video_end_devices', 'Are the devices still in sync and free of echoes at the end?')
        if getattr(self, 'source', ''):
            result = self.measure()
            self.auto('drift_end_calibration', bool(result.get('valid')), result=result)

    def hdmi(self):
        self.say('7/8 HDMI disconnect and automatic recovery')
        self.say('  Keep music or a video playing.')
        self.ask('  Unplug HDMI NOW, then press Enter > ')
        left, desk = self.left, self.engine.routing.input_name
        self.auto('unplug_fallback_to_laptop', self.wait_for(lambda: self.current_default() == left, 20),
                  expected=left, actual=self.current_default(), status=self.engine.state().get('status'))
        self.listen('unplug_both_channels', 'Can you hear both channels in stereo from the laptop?')
        self.ask('  Reconnect HDMI NOW, then press Enter > ')
        self.auto('replug_desk_restored', self.wait_for(lambda: self.current_default() == desk, 30),
                  expected=desk, actual=self.current_default(), status=self.engine.state().get('status'))
        self.listen('replug_audio_back', 'Is Desk Stereo back (laptop left, monitor right, app audio still playing)?',
                    self.tone('right'))

    def combined(self):
        self.say('8/8 Return to the legacy combined profile')
        if not self.has_combined:
            self.auto('combined_profile', False, reason='No "combined" output found. Step skipped.')
            return
        self.engine.set_profile('combined')
        self.auto('combined_default_sink', self.wait_for(lambda: self.current_default() == 'combined', 5),
                  actual=self.current_default())
        self.listen('combined_works', 'Do both devices play audio with the legacy combined profile?')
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
        self.say('Desk Stereo • hardware acceptance test')
        self.say('Close the Desk Stereo window, pause other audio and keep the system volume low.')
        self.say('[AUTO] shows measured results. [LISTENER] asks for your feedback.')
        try:
            self.step('preflight', self.preflight)
            if self.report['automatic'].get('devices_present', {}).get('passed'):
                self.step('start', self.start)
            else:
                self.report['errors'].setdefault('start', 'Selected outputs not found. Audio settings unchanged.')
            if 'start' in self.report['errors']:
                self.say('Audio engine failed to start. Skipping listening tests.')
            else:
                for key, function in (('channels', self.channels), ('clicks', self.clicks), ('microphone', self.microphone),
                                      ('video', self.video), ('hdmi', self.hdmi), ('combined', self.combined)):
                    self.step(key, function)
        except (KeyboardInterrupt, EOFError):
            self.report['errors']['interrupted'] = 'Test interrupted by user.'
        finally:
            self.step('finish', self.finish)
            self.report['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
            self.save()
        summary = self.report['summary']
        self.say('\nSUMMARY')
        self.say(f"  Automatic checks passed: {len(summary['automatic_passed'])}  failed: {summary['automatic_failed']}")
        self.say(f"  Listener yes: {len(summary['listener_yes'])}  no: {summary['listener_no']}  skipped: {summary['skipped']}")
        if summary['errors']:
            self.say(f"  Errors: {summary['errors']}")
        self.say(f'Report: {self.path}')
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
