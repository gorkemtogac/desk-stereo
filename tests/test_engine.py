"""Coordinator acceptance tests using mocked hardware, never listening claims."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from desk_stereo.engine import Engine


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.routing_patch = patch('desk_stereo.engine.Routing')
        self.routing_type = self.routing_patch.start()
        self.routing = self.routing_type.return_value
        self.routing.snapshot.return_value = {'profile':'desk', 'sources':[]}
        with patch('desk_stereo.engine.threading.Thread.start'):
            self.engine = Engine(self.temporary.name)

    def tearDown(self):
        self.engine.close()
        self.routing_patch.stop()
        self.temporary.cleanup()

    def active(self):
        self.engine.worker = MagicMock()
        self.engine.worker.is_alive.return_value = True

    def test_transient_peek_never_persists(self):
        self.engine.update({'peek':True,'width':1.4,'left':{'gain_db':-3}})
        saved = json.loads((Path(self.temporary.name)/'settings.json').read_text())
        self.assertFalse(saved['settings']['peek'])
        self.assertEqual(saved['settings']['width'],1.4)
        self.engine.update({'peek':False})
        self.assertEqual(self.engine.settings['width'],1.4)
        self.assertEqual(self.engine.settings['left']['gain_db'],-3)

    def test_invalid_update_keeps_previous_settings(self):
        before = copy.deepcopy(self.engine.settings)
        with self.assertRaises(ValueError):
            self.engine.update({'left':{'delay_ms':float('nan')}})
        self.assertEqual(before,self.engine.settings)

    def test_second_start_does_not_create_second_chain(self):
        self.active()
        self.engine.start('left','right')
        self.routing.start.assert_not_called()

    def test_partial_start_restores_route(self):
        self.routing.start.side_effect = RuntimeError('failure during module creation')
        with self.assertRaises(RuntimeError):
            self.engine.start('left','right')
        self.routing.stop.assert_called_once()
        self.assertIsNone(self.engine.worker)

    def test_monitor_source_rejected_before_any_settings_change(self):
        self.active()
        self.routing.snapshot.return_value = {'profile':'desk','sources':[{'name':'fake.monitor','monitor_of_sink':1}]}
        before = copy.deepcopy(self.engine.settings)
        with self.assertRaises(ValueError):
            self.engine.calibrate('fake.monitor')
        self.assertEqual(before,self.engine.settings)
        self.assertIsNone(self.engine.calibration_process)

    def test_invalid_measurement_cannot_be_applied(self):
        self.engine.calibration = {'valid':False,'suggested_left_delay_ms':10}
        before = copy.deepcopy(self.engine.settings)
        with self.assertRaises(ValueError):
            self.engine.apply_calibration()
        self.assertEqual(before,self.engine.settings)

    def test_apply_preserves_existing_delays_and_attenuates_louder_side(self):
        self.engine.update({'left':{'delay_ms':3},'right':{'delay_ms':5}})
        self.engine.calibration = {'valid':True,'suggested_left_delay_ms':0,'suggested_right_delay_ms':7,'level_difference_db':4}
        self.engine.measure_source = 'microphone'
        with patch.object(self.engine,'calibrate') as measure:
            self.engine.apply_calibration()
            measure.assert_called_once_with('microphone')
        self.assertEqual(self.engine.settings['left']['delay_ms'],3)
        self.assertEqual(self.engine.settings['right']['delay_ms'],12)
        self.assertEqual(self.engine.settings['right']['gain_db'],-4)

    def test_stop_during_calibration_restores_settings_and_clears_process(self):
        self.engine.update({'width':1.6,'left':{'solo':True}})
        before = copy.deepcopy(self.engine.settings)
        self.engine.measure_previous = before
        self.engine.calibration_process = MagicMock()
        self.engine.calibration_process.is_alive.return_value = True
        self.engine.update({'width':1,'left':{'solo':False}})
        self.engine.stop()
        self.assertEqual(self.engine.settings,before)
        self.assertIsNone(self.engine.calibration_process)


if __name__ == '__main__':
    unittest.main()
