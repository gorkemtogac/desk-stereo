"""Synthetic mixer tests. These do not claim neural separation quality."""
import json
from unittest import mock
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from desk_stereo.stems import STEMS, SeparationJob, StemMixer, read_audio


class MixerTests(unittest.TestCase):
    def make_mixer(self):
        tracks = {}
        for index, name in enumerate(STEMS):
            data = np.zeros((1000, 2), dtype=np.float32)
            data[100] = (index + 1) / 10
            data[700] = (index + 1) / 20
            tracks[name] = data
        return StemMixer(tracks, sum(tracks.values()), rate=1000)

    def test_shared_clock_pause_seek(self):
        mixer = self.make_mixer()
        self.assertFalse(mixer.render(200).any())
        self.assertEqual(mixer.cursor, 0)
        mixer.pause(False)
        result = mixer.render(200)
        self.assertEqual(np.argmax(result[:, 0]), 100)
        np.testing.assert_allclose(result[100], np.sqrt(.5), atol=1e-6)
        mixer.seek(.6)
        result = mixer.render(200)
        self.assertEqual(np.argmax(result[:, 0]), 100)
        mixer.seek(0)
        self.assertEqual(np.argmax(mixer.render(200)[:, 0]), 100)
        mixer.pause(True)
        cursor = mixer.cursor
        mixer.render(100)
        self.assertEqual(mixer.cursor, cursor)

    def test_pan_solo_mute(self):
        mixer = self.make_mixer()
        mixer.set_track('drums', pan=-1, solo=True)
        mixer.pause(False)
        result = mixer.render(200)
        self.assertAlmostEqual(float(result[100, 0]), .2)
        np.testing.assert_allclose(result[:, 1], 0, atol=1e-8)
        mixer.seek(0)
        mixer.set_track('drums', pan=1)
        result = mixer.render(200)
        np.testing.assert_allclose(result[:, 0], 0, atol=1e-8)
        self.assertAlmostEqual(float(result[100, 1]), .2)
        mixer.seek(0)
        mixer.set_track('drums', mute=True)
        self.assertFalse(mixer.render(200).any())

    def test_original_comparison_same_cursor(self):
        mixer = self.make_mixer()
        mixer.seek(.6)
        mixer.compare_original(True)
        mixer.pause(False)
        result = mixer.render(200)
        self.assertEqual(np.argmax(result[:, 0]), 100)
        np.testing.assert_allclose(result[100], .5)
        self.assertEqual(mixer.cursor, 800)
        mixer.compare_original(False)
        self.assertEqual(mixer.cursor, 800)

    def test_file_load_resample_cache_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for name in STEMS:
                wavfile.write(str(directory / (name + '.wav')), 24000, np.zeros((240, 2), dtype=np.float32))
            self.assertTrue(SeparationJob._valid_cache(directory, manifest=False))
            self.assertFalse(SeparationJob._valid_cache(directory))
            mixer = StemMixer.from_directory(directory)
            self.assertEqual(mixer.frames, 480)
            (directory / 'bass.wav').unlink()
            self.assertFalse(SeparationJob._valid_cache(directory, manifest=False))

    def test_integer_wav_conversion(self):
        with tempfile.TemporaryDirectory() as temporary:
            filename = Path(temporary) / 'test.wav'
            wavfile.write(str(filename), 48000, np.array([0, 32767, -32768], dtype=np.int16))
            result = read_audio(filename)
            self.assertEqual(result.shape, (3, 2))
            self.assertEqual(result[2, 0], -1)
            self.assertAlmostEqual(float(result[1, 0]), 32767 / 32768)

    def test_base_without_demucs(self):
        with tempfile.TemporaryDirectory() as temporary:
            job = SeparationJob(environment_dir=Path(temporary) / 'absent')
            self.assertFalse(job.status()['installed'])
            self.assertEqual(job.detect_device(), 'cpu')
            job.download_model()
            status = job.wait(2)
            self.assertEqual(status['state'], 'error')
            self.assertIn('Demucs', status['message'])

    def test_invalid_controls_and_length(self):
        mixer = self.make_mixer()
        with self.assertRaises(ValueError):
            mixer.set_track('bass', pan=float('nan'))
        with self.assertRaises(ValueError):
            mixer.set_track('bass', gain=-1)
        with self.assertRaises(ValueError):
            mixer.seek(float('inf'))
        tracks = dict(mixer.tracks)
        tracks['bass'] = tracks['bass'][:10]
        with self.assertRaises(ValueError):
            StemMixer(tracks)


if __name__ == '__main__':
    unittest.main()


class OriginalFallbackTests(unittest.TestCase):
    """Orijinal kayıt okunamasa da dört parça açılır (ffmpeg yokken MP3 hatası açılışı engelliyordu)."""
    def write_stems(self, directory, source=None):
        from scipy.io import wavfile
        t = np.arange(4410) / 44100
        for name in ('vocals', 'drums', 'bass', 'other'):
            wavfile.write(str(Path(directory) / f'{name}.wav'), 44100,
                          np.column_stack([.1 * np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32))
        if source:
            (Path(directory) / 'manifest.json').write_text(json.dumps({'source': str(source)}))

    def test_unreadable_original_does_not_block_stems(self):
        from desk_stereo.stems import StemMixer
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / 'bozuk.mp3'
            bad.write_bytes(b'bu bir ses dosyasi degil')
            self.write_stems(tmp)
            with mock.patch('desk_stereo.stems.shutil.which', return_value=None):
                mixer = StemMixer.from_directory(tmp, original_path=str(bad), rate=48000)
            status = mixer.status()
        self.assertFalse(status['original_available'])
        self.assertIn('Could not read', status['original_error'])
        with self.assertRaises(ValueError):
            mixer.compare_original(True)

    def test_manifest_source_used_when_no_original_given(self):
        from desk_stereo.stems import StemMixer
        from scipy.io import wavfile
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'kaynak.wav'
            wavfile.write(str(source), 44100, np.zeros((4410, 2), np.float32))
            self.write_stems(tmp, source)
            status = StemMixer.from_directory(tmp, rate=48000).status()
        self.assertTrue(status['original_available'])

    @unittest.skipUnless((Path.home() / '.local/share/desk-stereo/demucs-env/bin/python').exists(), 'Demucs environment unavailable')
    def test_soundfile_decoder_without_ffmpeg(self):
        import subprocess
        from desk_stereo.stems import read_audio, DECODER_PYTHON
        with tempfile.TemporaryDirectory() as tmp:
            flac = Path(tmp) / 'deneme.flac'
            subprocess.run([str(DECODER_PYTHON), '-I', '-c',
                            "import sys,numpy as np,soundfile as sf; t=np.arange(44100)/44100;"
                            "sf.write(sys.argv[1], np.column_stack([.2*np.sin(2*np.pi*440*t)]*2), 44100)", str(flac)], check=True)
            with mock.patch('desk_stereo.stems.shutil.which', return_value=None):
                data = read_audio(flac, 48000)
        self.assertEqual(data.shape, (48000, 2))
        self.assertAlmostEqual(float(np.abs(data).max()), .2, delta=.01)
