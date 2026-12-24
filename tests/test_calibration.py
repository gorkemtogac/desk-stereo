import unittest
import numpy as np
from desk_stereo.calibration import build_probe, analyze

class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.audio, self.plan = build_probe(rate=12000)

    def recording(self, left=0, right=0, right_gain=1):
        output = np.zeros(len(self.audio)+5000)
        origin = 2000
        for ch, delay, gain in [(0,left,1),(1,right,right_gain)]:
            start = origin + delay
            output[start:start+len(self.audio)] += self.audio[:,ch]*gain
        return output

    def test_delay_direction_and_level(self):
        result = analyze(self.recording(left=240,right=60,right_gain=.5), self.plan)
        self.assertTrue(result['valid'], result)
        self.assertAlmostEqual(result['difference_ms'], -15, places=4)
        self.assertAlmostEqual(result['suggested_right_delay_ms'], 15, places=4)
        self.assertAlmostEqual(result['level_difference_db'], -6.0206, places=3)
        self.assertAlmostEqual(result['drift_ms'], 0, places=4)

    def test_correction_residual(self):
        result = analyze(self.recording(left=240,right=240), self.plan)
        self.assertTrue(result['valid'], result)
        self.assertAlmostEqual(result['difference_ms'], 0, places=4)

    def test_silence_and_clipping_rejected(self):
        self.assertFalse(analyze(np.zeros(100000),self.plan)['valid'])
        x = self.recording(); x[0] = 1
        self.assertFalse(analyze(x,self.plan)['valid'])

    def test_reflection_rejected(self):
        x = self.recording()
        x[120:] += .9*x[:-120].copy()
        self.assertFalse(analyze(x,self.plan)['valid'])

    def test_dominant_late_reflection_rejected(self):
        x = self.recording()*.3
        direct = x.copy()
        x[120:] += 3*direct[:-120]
        self.assertFalse(analyze(x,self.plan)['valid'])

    def test_inconsistent_repeats_rejected(self):
        x = self.recording()
        event = self.plan['events'][-1]
        start = 2000 + event['sample']
        length = len(self.plan['reference'])
        pulse = x[start:start+length].copy()
        x[start:start+length] = 0
        x[start+72:start+72+length] += pulse
        result = analyze(x,self.plan)
        self.assertFalse(result['valid'], result)
        self.assertAlmostEqual(result['drift_ms'], 6, places=3)
