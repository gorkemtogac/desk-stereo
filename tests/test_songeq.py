"""Şarkıya göre EQ: sahte çalar ve sahte tür bulucuyla izleyici mantığı, DSP katmanı ve ön kazanç."""
import threading
import time
import unittest
import numpy as np

from desk_stereo import songeq
from desk_stereo.dsp import Processor

FREQS = (31.25, 62.5, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
ROCK = (0.0, 0.0, 0.8, 0.0, -0.4, -0.4, 0.4, 1.2, 1.6, 1.2)


class FakeLibrary:
    def __init__(self):
        self.profiles = {'Flat': (0.0,) * 10, 'Rock': ROCK, 'Podcast': (0, 0, -.8, 0, .8, 1.2, 1.2, .4, -.4, -.8)}
        self.frequencies, self.q = FREQS, 1.41
        self.calls = []

    def profile_for(self, artist, title, kind):
        self.calls.append((artist, title, kind))
        if kind == 'episode':
            return 'Podcast', (), 'podcast bölümü', False
        return ('Rock', ('hard rock',), 'deezer', False) if artist == 'Band' else ('Flat', (), 'none', False)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def track(artist='Band', title='Song', status='Playing', kind='track', player='spotify'):
    return {'player': player, 'status': status, 'artist': artist, 'title': title, 'kind': kind}


class SongEQTests(unittest.TestCase):
    def setUp(self):
        self.applied = []
        self.rows = [track()]
        self.clock = Clock()
        self.lib = FakeLibrary()
        self.song = songeq.SongEQ(lambda *a: self.applied.append(a), library_factory=lambda: self.lib,
                                  reader=lambda: self.rows, clock=self.clock)
        self.song.library = self.lib

    def settle(self):
        self.song.step()
        self.clock.t += songeq.DEBOUNCE + .1
        return self.song.step()

    def test_track_change_applies_profile_once_after_debounce(self):
        self.assertIsNone(self.song.step())          # ilk görüş: bekle
        self.clock.t += .5
        self.assertIsNone(self.song.step())          # 1,5 sn dolmadı
        self.clock.t += 1.1
        self.assertEqual(self.song.step(), 'Rock')
        profile, bands, preamp = self.applied[-1]
        self.assertEqual(profile, 'Rock')
        self.assertEqual(len(bands), 7)              # 0 dB bantlar atlanır
        self.assertLess(preamp, 0)
        self.clock.t += 5
        self.assertIsNone(self.song.step())          # aynı şarkı: tekrar uygulanmaz
        self.assertEqual(len(self.applied), 1)
        status = self.song.status()
        self.assertEqual(status['genres'], ['hard rock'])
        self.assertIn('Rock', status['message'])

    def test_ad_leaves_eq_and_episode_gets_podcast(self):
        self.settle()
        self.rows = [track(kind='ad', artist='', title='Reklam')]
        self.assertIsNone(self.settle())
        self.assertEqual(len(self.applied), 1)
        self.rows = [track(artist='Host', title='Bölüm 3', kind='episode')]
        self.assertEqual(self.settle(), 'Podcast')

    def test_paused_and_unknown_player_order(self):
        self.rows = [track(status='Paused')]
        self.assertIsNone(self.settle())
        self.rows = [track(artist='Kanal', title='Video', player='firefox'), track(artist='Band', title='Song')]
        self.assertEqual(self.settle(), 'Rock')     # çalan Spotify önce gelir

    def test_start_is_idempotent(self):
        song = songeq.SongEQ(lambda *a: None, library_factory=lambda: self.lib, reader=lambda: [],
                             sleep=lambda s: time.sleep(.01))
        self.assertTrue(song.start())
        self.assertTrue(song.start())      # ikinci açma hata değil
        song.stop()
        self.assertFalse(song.status()['enabled'])

    def test_lookup_finishing_after_stop_is_discarded(self):
        lookup = self.lib.profile_for
        def slow(*args):
            self.song.stop()            # arama sürerken kullanıcı kapatır
            return lookup(*args)
        self.lib.profile_for = slow
        self.assertIsNone(self.settle())
        self.assertEqual(self.applied, [])
        self.assertFalse(self.song.status()['enabled'])

    def test_restart_does_not_leave_the_old_watcher_running(self):
        release, entered = threading.Event(), threading.Event()
        def reader():
            entered.set()
            release.wait(5)
            return []
        song = songeq.SongEQ(lambda *a: None, library_factory=lambda: self.lib, reader=reader)
        song.start()
        old = song.thread
        entered.wait(2)
        song.stop_event.set()
        song.thread = None              # stop() join süresi dolmuş gibi
        song.start()
        release.set()
        old.join(2)
        self.assertFalse(old.is_alive())
        song.stop()

    def test_unavailable_library_disables_cleanly(self):
        def broken():
            raise ImportError('spotify_autoeq yok')
        song = songeq.SongEQ(lambda *a: None, library_factory=broken, reader=lambda: [])
        self.assertFalse(song.start())
        self.assertFalse(song.status()['enabled'])
        self.assertIn('yüklenemedi', song.status()['message'])

    def test_preamp_matches_real_peak(self):
        bands = songeq.profile_bands(ROCK, FREQS, 1.41)
        preamp = songeq.preamp_for(bands)
        self.assertTrue(-2.5 < preamp < -1.0, preamp)  # en yüksek bant +1,6 dB, komşularla biraz üstü
        self.assertEqual(songeq.preamp_for(songeq.profile_bands((0.0,) * 10, FREQS, 1.41)), 0.0)


class SongEQDSPTests(unittest.TestCase):
    def amp(self, y, hz):
        y = y[24000:]
        return np.abs(np.fft.rfft(y * np.hanning(len(y))))[round(hz * len(y) / 48000)] * 4 / len(y)

    def process(self, **settings):
        p = Processor()
        p.configure(dict(master=1, **settings))
        t = np.arange(96000) / 48000
        x = np.column_stack([.2 * np.sin(2 * np.pi * 8000 * t)] * 2)
        return np.vstack([p.process(b) for b in np.array_split(x, 40)])

    def test_song_layer_and_preamp_on_both_devices(self):
        bands = songeq.profile_bands(ROCK, FREQS, 1.41)
        preamp = songeq.preamp_for(bands)
        off = self.process(song_eq=bands, song_eq_on=False, song_preamp_db=preamp)
        on = self.process(song_eq=bands, song_eq_on=True, song_preamp_db=preamp)
        for ch in (0, 1):
            self.assertAlmostEqual(self.amp(off[:, ch], 8000), .2, delta=.005)
            gain_db = 20 * np.log10(self.amp(on[:, ch], 8000) / .2)
            self.assertTrue(-1.0 < gain_db < 0.5, gain_db)   # 8 kHz +1,6 dB bant, eksi ön kazanç

    def test_bypass_skips_song_layer_and_preamp(self):
        bands = songeq.profile_bands(ROCK, FREQS, 1.41)
        y = self.process(song_eq=bands, song_eq_on=True, song_preamp_db=-3,
                     left={'bypass': True}, right={'bypass': True})
        self.assertAlmostEqual(self.amp(y[:, 0], 8000), .2, delta=.005)

    def test_manual_eq_not_truncated_by_song_bands(self):
        bands = songeq.profile_bands(ROCK, FREQS, 1.41)
        manual = [{'frequency': 8000, 'gain_db': -12, 'q': 1}] * 3
        y = self.process(song_eq=bands, song_eq_on=True, song_preamp_db=0, left={'eq': manual})
        self.assertLess(self.amp(y[:, 0], 8000), .2 * 10 ** (-20 / 20))   # üç -12 dB bant da uygulanır


if __name__ == '__main__':
    unittest.main()
