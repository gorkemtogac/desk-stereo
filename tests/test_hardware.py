"""Donanım kabul betiğinin akışı: gerçek ses yerine sahte motor ve betiklenmiş yanıtlar."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from desk_stereo import hardware
from desk_stereo.dsp import DEFAULTS
from desk_stereo.routing import LEFT, RIGHT


class Alive:
    def is_alive(self):
        return True


class FakeRouting:
    input_name = 'desk_input_x'
    bus_name = 'desk_bus_x'


class FakeEngine:
    def __init__(self, directory, world):
        self.directory = Path(directory)
        self.world = world
        self.devices = {'left': LEFT, 'right': RIGHT}
        self.settings = copy.deepcopy(DEFAULTS)
        self.routing = FakeRouting()
        self.worker = None
        self.dsp_status = {'peak': .1, 'clipped_samples': 0}
        self.calibration = {}
        self.calibration_process = None
        self.played = []

    def state(self):
        sinks = [{'name': n, 'sample_specification': 's32le 2ch 48000Hz'} for n in (LEFT, RIGHT, 'combined')]
        return {'sinks': sinks, 'sources': [], 'status': 'Desk Stereo açık'}

    def start(self, left, right):
        self.worker = Alive()
        self.world['default'] = self.routing.input_name

    def set_profile(self, profile):
        self.world['default'] = {'desk': self.routing.input_name, 'combined': 'combined'}[profile]

    def update(self, values):
        for key, value in values.items():
            if key in ('left', 'right'):
                self.settings[key].update(value)
            else:
                self.settings[key] = value

    def test(self, mode):
        self.played.append(mode)

    def stop(self):
        self.world['default'] = 'combined'


class HardwareAcceptanceTest(unittest.TestCase):
    def test_full_scripted_run_separates_listener_and_automatic(self):
        world = {'default': 'combined'}
        answers = iter([
            '',                       # çıkışlar doğru
            'duydum', 'duydum', 'tekrar', 'evet', 'evet',  # sol, sağ, mono (bir kez tekrar), konuşma
            'sol 5', 'evet', 'duydum',  # tıklama: sol erken, sonra tek vuruş, son onay
            '',                       # mikrofon atla
            '', 'evet', 'evet', 'evet', 'evet', 'evet',  # video
            'UNPLUG', 'duydum', 'REPLUG', 'evet',  # HDMI
            'evet',                   # combined
        ])

        def ask(prompt):
            answer = next(answers)
            if answer == 'UNPLUG':
                world['default'] = LEFT
                return ''
            if answer == 'REPLUG':
                world['default'] = 'desk_input_x'
                return ''
            return answer

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(hardware, 'pw_links', return_value=4), \
                mock.patch.object(hardware, 'pulse_modules_owned', return_value=0):
            engine = FakeEngine(tmp, world)
            report = hardware.Acceptance(engine, ask=ask, say=lambda *a: None, sleep=lambda s: None,
                                         current_default=lambda: world['default'], video_seconds=1).run()
            saved = json.loads((Path(tmp)/'hardware-acceptance.json').read_text())
        self.assertEqual(saved['summary'], report['summary'])
        self.assertEqual(report['errors'], {})
        self.assertEqual(report['summary']['listener_no'], [])
        self.assertEqual(report['summary']['automatic_failed'], [])
        for key in ('desk_default_sink', 'pipewire_links', 'unplug_fallback_to_laptop', 'replug_desk_restored',
                    'combined_default_sink', 'stop_restores_default', 'video_engine_stable'):
            self.assertIn(key, report['summary']['automatic_passed'])
        for key in ('left_only_laptop', 'right_only_monitor', 'center_mono_tone', 'center_speech', 'clicks_single',
                    'unplug_both_channels', 'replug_audio_back', 'combined_works'):
            self.assertEqual(report['listener'][key]['answer'], 'evet')
        self.assertNotIn('left_only_laptop', report['automatic'])
        self.assertEqual(engine.settings['left']['delay_ms'], 5.0)
        self.assertEqual(engine.settings['width'], 1)  # konuşma testinden sonra geri alınır
        self.assertEqual(engine.played.count('mono'), 2)

    def test_failure_in_step_still_writes_report(self):
        world = {'default': 'combined'}
        with tempfile.TemporaryDirectory() as tmp:
            engine = FakeEngine(tmp, world)
            engine.start = mock.Mock(side_effect=RuntimeError('ses sunucusu yok'))
            report = hardware.Acceptance(engine, ask=lambda p: '', say=lambda *a: None, sleep=lambda s: None,
                                         current_default=lambda: world['default'], video_seconds=0).run()
            self.assertTrue((Path(tmp)/'hardware-acceptance.json').exists())
        self.assertIn('start', report['errors'])
        self.assertEqual(report['listener'], {})

    def test_closed_input_never_starts_audio(self):
        world = {'default': 'combined'}

        def ask(prompt):
            raise EOFError

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(hardware, 'pulse_modules_owned', return_value=0):
            engine = FakeEngine(tmp, world)
            engine.start = mock.Mock()
            report = hardware.Acceptance(engine, ask=ask, say=lambda *a: None, sleep=lambda s: None,
                                         current_default=lambda: world['default']).run()
        engine.start.assert_not_called()
        self.assertIn('interrupted', report['errors'])
        self.assertEqual(world['default'], 'combined')


if __name__ == '__main__':
    unittest.main()
