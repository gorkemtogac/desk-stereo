"""Hoparlör ölçümü, otomatik EQ ve bas yönetimi: bilinen sanal hoparlörlerle doğrulama."""
import unittest
import numpy as np
from scipy.signal import butter, sosfilt, lfilter

from desk_stereo import speakers
from desk_stereo.dsp import Processor, peaking

RATE = 48000


def speaker(signal, low_hz, peak_hz, peak_db, rng):
    """Sanal hoparlör: bas kesimi + tepe + 8 ms'de oda yansıması + hafif gürültü."""
    out = sosfilt(butter(4, low_hz, 'high', fs=RATE, output='sos'), signal)
    b, a = peaking(RATE, peak_hz, peak_db, 2.0)
    out = lfilter(b, a, out)
    echo = np.zeros_like(out)
    echo[int(.008 * RATE):] = .3 * out[:-int(.008 * RATE)]
    return out + echo


def record(plan_audio, lows=(220, 80), peaks=((3000, 6), (900, -5)), noise=1e-4, latency=3000, seed=1):
    rng = np.random.default_rng(seed)
    mic = np.zeros(len(plan_audio) + latency + RATE)
    for channel in range(2):
        mic[latency:latency + len(plan_audio)] += speaker(plan_audio[:, channel].astype(float), lows[channel],
                                                          *peaks[channel], rng) * (.5 if channel else .8)
    return mic + rng.normal(0, noise, len(mic))


class SpeakerMeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audio, cls.plan = speakers.build_plan()
        cls.result = speakers.analyze(record(cls.audio), cls.plan)

    def test_valid_and_low_limits(self):
        r = self.result
        self.assertTrue(r['valid'], r.get('reason'))
        self.assertAlmostEqual(r['left']['low_hz'] / 220, 1, delta=.3)
        self.assertAlmostEqual(r['right']['low_hz'] / 80, 1, delta=.3)

    def test_eq_corrects_known_peak_and_dip(self):
        left = self.result['left']['bands']
        self.assertTrue(any(abs(b['frequency'] - 3000) / 3000 < .2 and b['gain_db'] < -3 for b in left), left)
        right = self.result['right']['bands']
        self.assertTrue(any(abs(b['frequency'] - 900) / 900 < .2 and b['gain_db'] > 2 for b in right), right)
        self.assertTrue(all(speakers.MAX_CUT <= b['gain_db'] <= speakers.MAX_BOOST for b in left + right))
        for side in ('left', 'right'):
            self.assertLess(self.result[side]['residual_rms_db'], 2.0)

    def test_bass_goes_to_stronger_device(self):
        bass = self.result['bass']
        self.assertEqual(bass['bass_to'], 'right')
        self.assertTrue(80 <= bass['crossover_hz'] <= 300)
        self.assertEqual(bass['left']['highpass_hz'], 0.0)   # zayıf taraf zaten crossover'la kesilir

    def test_rejects_noise_clipping_and_silence(self):
        # Tarama ~50 dB işlem kazancı sağlar: sinyalden güçlü gürültü bile ölçülebilir.
        # Sinyalin ~3 katı gürültüde SNR 25 dB altına iner ve sonuç reddedilmelidir.
        loud = record(self.audio, noise=3.0)
        noisy = speakers.analyze(loud / (np.max(np.abs(loud)) * 1.05), self.plan)
        self.assertFalse(noisy['valid'])
        self.assertIn('noise', noisy['reason'])
        clipped = speakers.analyze(np.clip(record(self.audio) * 40, -1, 1), self.plan)
        self.assertFalse(clipped['valid'])
        silent = speakers.analyze(np.zeros(len(self.audio) + RATE), self.plan)
        self.assertFalse(silent['valid'])

    def test_internal_mic_warning(self):
        r = speakers.analyze(record(self.audio), self.plan, internal_mic=True)
        self.assertTrue(r['warnings'])
        self.assertIn('built-in', r['message'])


class BassManagementDSPTests(unittest.TestCase):
    def amplitude(self, y, hz):
        y = y[RATE // 2:]
        return np.abs(np.fft.rfft(y * np.hanning(len(y))))[round(hz * len(y) / RATE)] * 4 / len(y)

    def run_dsp(self, x, **settings):
        p = Processor()
        p.configure(dict(master=1, **settings))
        return np.vstack([p.process(b) for b in np.array_split(x, 40)])

    def tone(self, hz, channel):
        t = np.arange(RATE * 2) / RATE
        x = np.zeros((len(t), 2))
        x[:, channel] = .3 * np.sin(2 * np.pi * hz * t)
        return x

    def test_bass_from_weak_left_moves_to_right(self):
        y = self.run_dsp(self.tone(50, 0), bass_to='right', crossover_hz=150)
        self.assertLess(self.amplitude(y[:, 0], 50), .01)
        self.assertAlmostEqual(self.amplitude(y[:, 1], 50), .3, delta=.02)
        y = self.run_dsp(self.tone(1000, 0), bass_to='right', crossover_hz=150)
        self.assertAlmostEqual(self.amplitude(y[:, 0], 1000), .3, delta=.01)
        self.assertLess(self.amplitude(y[:, 1], 1000), .002)

    def test_crossover_sum_is_flat(self):
        for hz in (100, 150, 220):  # crossover civarında LR4 toplamı düz
            y = self.run_dsp(self.tone(hz, 0), bass_to='right', crossover_hz=150)
            # Aynı fazda çalan iki hoparlörün toplamı (akustik toplam yaklaşık)
            self.assertAlmostEqual(self.amplitude(y[:, 0] + y[:, 1], hz), .3, delta=.03)

    def test_protection_highpass(self):
        y = self.run_dsp(self.tone(30, 1), right={'highpass_hz': 80})
        self.assertLess(self.amplitude(y[:, 1], 30), .3 * .2)
        y = self.run_dsp(self.tone(1000, 1), right={'highpass_hz': 80})
        self.assertAlmostEqual(self.amplitude(y[:, 1], 1000), .3, delta=.01)

    def test_auto_eq_toggle_and_bypass(self):
        band = [{'frequency': 1000, 'gain_db': -6, 'q': 1}]
        off = self.run_dsp(self.tone(1000, 0), left={'auto_eq': band, 'auto_eq_on': False})
        on = self.run_dsp(self.tone(1000, 0), left={'auto_eq': band, 'auto_eq_on': True})
        bypass = self.run_dsp(self.tone(1000, 0), left={'auto_eq': band, 'auto_eq_on': True, 'bypass': True})
        self.assertAlmostEqual(self.amplitude(off[:, 0], 1000), .3, delta=.01)
        self.assertAlmostEqual(self.amplitude(on[:, 0], 1000), .3 * 10 ** (-6 / 20), delta=.01)
        self.assertAlmostEqual(self.amplitude(bypass[:, 0], 1000), .3, delta=.01)

    def test_defaults_unchanged_identity(self):
        x = np.random.default_rng(5).uniform(-.4, .4, (4800, 2))
        np.testing.assert_allclose(self.run_dsp(x), x, atol=1e-7)

    def test_live_change_has_no_jump(self):
        p = Processor()
        p.configure({'master': 1})
        x = self.tone(60, 0)
        blocks = np.array_split(x, 100)
        out = [p.process(b) for b in blocks[:50]]
        p.configure({'bass_to': 'right', 'crossover_hz': 150})
        out += [p.process(b) for b in blocks[50:]]
        y = np.vstack(out)
        self.assertLess(np.max(np.abs(np.diff(y[:, 0]))), .05)  # 60 Hz 0,3 genlik: normal adım ~0,0024


if __name__ == '__main__':
    unittest.main()
