"""Optional, isolated Demucs jobs and sample-synchronous local stem playback.

Demucs is imported only in its optional worker environment. The base application
needs numpy/scipy. htdemucs yields vocals/drums/bass/other; guitar is usually other.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

STEMS = ("vocals", "drums", "bass", "other")
LABELS = {"vocals": "Vokal", "drums": "Davul", "bass": "Bas", "other": "Diğer"}
MODEL = "htdemucs"


DECODER_PYTHON = Path.home() / ".local/share/desk-stereo/demucs-env/bin/python"
# Demucs ortamındaki libsndfile (>=1.1) MP3/FLAC/OGG okur; ffmpeg olmadan yedek çözücü.
_DECODE = (
    "import sys, numpy as np, soundfile as sf\n"
    "data, sr = sf.read(sys.argv[1], dtype='float32', always_2d=True)\n"
    "data = np.repeat(data, 2, axis=1) if data.shape[1] == 1 else data[:, :2]\n"
    "sys.stdout.buffer.write(np.array([sr], '<i4').tobytes() + np.ascontiguousarray(data, '<f4').tobytes())\n")


def decode_with_soundfile(path, rate=48000, python=None):
    python = Path(python or DECODER_PYTHON)
    if not python.exists():
        raise ValueError("MP3/FLAC okumak için ffmpeg ya da Demucs ortamı gerekiyor.")
    result = subprocess.run([str(python), "-I", "-c", _DECODE, str(path)], capture_output=True, timeout=300)
    if result.returncode or len(result.stdout) < 4:
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError("Dosya çözülemedi" + (f": {lines[-1]}" if lines else "."))
    source_rate = int(np.frombuffer(result.stdout[:4], "<i4")[0])
    data = np.frombuffer(result.stdout[4:], "<f4").reshape(-1, 2).copy()
    if source_rate != rate:
        divisor = math.gcd(source_rate, int(rate))
        data = resample_poly(data, rate // divisor, source_rate // divisor, axis=0).astype(np.float32)
    return data


def read_audio(path, rate=48000):
    """Decode WAV directly, or other formats through optional ffmpeg."""
    try:
        source_rate, data = wavfile.read(str(path))
        if data.dtype.kind == "u":
            data = (data.astype(np.float32) - 128) / 128
        elif data.dtype.kind == "i":
            data = data.astype(np.float32) / (2 ** (8 * data.dtype.itemsize - 1))
        else:
            data = data.astype(np.float32)
        if data.ndim == 1:
            data = np.repeat(data[:, None], 2, axis=1)
        if data.shape[1] != 2:
            raise ValueError("Yalnız mono veya stereo dosya destekleniyor.")
        if source_rate != rate:
            divisor = math.gcd(int(source_rate), int(rate))
            data = resample_poly(data, rate // divisor, source_rate // divisor, axis=0)
    except (ValueError, OSError):
        if shutil.which("ffmpeg"):
            result = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(rate), "pipe:1"], capture_output=True, check=True)
            data = np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2).copy()
        else:
            data = decode_with_soundfile(path, rate)
    if not len(data) or not np.isfinite(data).all():
        raise ValueError("Ses dosyası boş veya geçersiz örnekler içeriyor.")
    return np.asarray(data, dtype=np.float32)


class StemMixer:
    """One cursor advances all stems and the original by exactly the same frames."""
    def __init__(self, tracks, original=None, rate=48000):
        if set(tracks) != set(STEMS):
            raise ValueError("Dört parça da gerekli.")
        self.rate = int(rate)
        self.tracks = {name: np.asarray(tracks[name], dtype=np.float32) for name in STEMS}
        lengths = {len(track) for track in self.tracks.values()}
        if len(lengths) != 1 or not next(iter(lengths)):
            raise ValueError("Parçaların uzunluğu aynı ve sıfırdan büyük olmalı.")
        if any(track.ndim != 2 or track.shape[1] != 2 or not np.isfinite(track).all() for track in self.tracks.values()):
            raise ValueError("Parçalar sonlu stereo örneklerden oluşmalı.")
        self.frames = next(iter(lengths))
        self.original = None if original is None else np.asarray(original, dtype=np.float32)
        if self.original is not None and (self.original.ndim != 2 or self.original.shape[1] != 2 or not np.isfinite(self.original).all()):
            raise ValueError("Orijinal kayıt sonlu stereo örneklerden oluşmalı.")
        self.cursor = 0
        self.paused = True
        self.use_original = False
        self.controls = {name: {"pan": 0., "gain": 1., "mute": False, "solo": False} for name in STEMS}
        self._lock = threading.RLock()
        self.peak = 0.
        self.original_error = ""

    @classmethod
    def from_directory(cls, directory, original_path=None, rate=48000):
        tracks = {name: read_audio(Path(directory) / (name + ".wav"), rate) for name in STEMS}
        if not original_path:
            # Yeniden açılışta orijinal, ayırma özetindeki kaynak yolundan bulunur.
            try:
                source = json.loads((Path(directory) / "manifest.json").read_text()).get("source")
                original_path = source if source and Path(source).exists() else None
            except (OSError, ValueError):
                original_path = None
        original, problem = None, ""
        if original_path:
            try:
                original = read_audio(original_path, rate)
                frames = len(next(iter(tracks.values())))
                # Demucs çıktısı ile kaynak birkaç örnek farklı olabilir: ortak saate uydur.
                original = original[:frames] if len(original) >= frames else np.vstack([original, np.zeros((frames - len(original), 2), np.float32)])
            except Exception as error:  # orijinal okunamasa da parçalar açılır
                original, problem = None, f"Orijinal kayıt okunamadı: {error}"
        mixer = cls(tracks, original, rate)
        mixer.original_error = problem if original_path else "Orijinal kayıt bulunamadı."
        return mixer

    def set_track(self, name, **controls):
        if name not in self.controls:
            raise ValueError("Bilinmeyen parça.")
        if set(controls) - {"pan", "gain", "mute", "solo"}:
            raise ValueError("Bilinmeyen parça kontrolü.")
        with self._lock:
            new = dict(self.controls[name], **controls)
            if not np.isfinite(new["pan"]) or not -1 <= new["pan"] <= 1:
                raise ValueError("Pan -1 ile 1 arasında olmalı.")
            if not np.isfinite(new["gain"]) or not 0 <= new["gain"] <= 4:
                raise ValueError("Seviye 0 ile 4 arasında olmalı.")
            self.controls[name] = new

    def seek(self, seconds):
        if not np.isfinite(seconds):
            raise ValueError("Geçersiz zaman.")
        with self._lock:
            self.cursor = min(self.frames, max(0, round(seconds * self.rate)))

    def pause(self, paused=True):
        with self._lock:
            self.paused = bool(paused)

    def compare_original(self, enabled=True):
        if enabled and self.original is None:
            raise ValueError("Orijinal kayıt yüklenmedi.")
        with self._lock:
            self.use_original = bool(enabled)

    def render(self, frames):
        if frames < 0:
            raise ValueError("Örnek sayısı negatif olamaz.")
        output = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            if self.paused:
                return output
            end = min(self.frames, self.cursor + frames)
            count = end - self.cursor
            if self.use_original:
                segment = self.original[self.cursor:end]
                output[:len(segment)] = segment
            else:
                solo_active = any(control["solo"] for control in self.controls.values())
                for name, track in self.tracks.items():
                    control = self.controls[name]
                    if control["mute"] or (solo_active and not control["solo"]):
                        continue
                    # Mono position uses constant-power panning. Center -3 dB per side.
                    mono = track[self.cursor:end].mean(axis=1) * control["gain"]
                    angle = (control["pan"] + 1) * np.pi / 4
                    output[:count, 0] += mono * np.cos(angle)
                    output[:count, 1] += mono * np.sin(angle)
            self.cursor = end
            if end == self.frames:
                self.paused = True
            self.peak = float(np.max(np.abs(output))) if frames else 0.
        return output

    def status(self):
        with self._lock:
            return {"position": self.cursor / self.rate, "duration": self.frames / self.rate,
                    "paused": self.paused, "original": self.use_original, "peak": self.peak,
                    "original_available": self.original is not None, "original_error": self.original_error,
                    "tracks": {key: dict(value) for key, value in self.controls.items()}}


class SeparationJob:
    """Cancellable background tasks. Installation and model download are explicit."""
    def __init__(self, cache_dir=None, environment_dir=None):
        self.cache_dir = Path(cache_dir or Path.home() / ".cache/desk-stereo/stems")
        self.environment_dir = Path(environment_dir or Path.home() / ".local/share/desk-stereo/demucs-env")
        self.python = self.environment_dir / "bin/python"
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._process = None
        self._thread = None
        self._status = {"state": "idle", "progress": None, "message": "Demucs isteğe bağlıdır.", "output_dir": None}

    def status(self):
        with self._lock:
            return dict(self._status, installed=self.installed(), model=MODEL)

    def installed(self):
        return self.python.exists() and any(self.environment_dir.glob("lib/python*/site-packages/demucs/__init__.py"))

    def _update(self, **values):
        with self._lock:
            self._status.update(values)

    def _run(self, command, env=None):
        if self._cancel.is_set():
            raise InterruptedError()
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, bufsize=1, start_new_session=True, env=env)
        with self._lock:
            self._process = process
        if self._cancel.is_set():
            self.cancel()
        for line in process.stdout:
            progress = re.search(r"(\d{1,3})%", line)
            self._update(message=line.strip()[-1000:], progress=int(progress[1]) / 100 if progress else None)
        returncode = process.wait()
        with self._lock:
            self._process = None
        if self._cancel.is_set():
            raise InterruptedError()
        if returncode:
            raise RuntimeError(self.status()["message"] or "İşlem başarısız.")

    def _start(self, work):
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("Önce mevcut işlemi bitirin veya iptal edin.")
            self._cancel.clear()
            self._update(state="running", progress=None, output_dir=None)
            def worker():
                try:
                    work()
                    self._update(state="complete", progress=1.)
                except InterruptedError:
                    self._update(state="cancelled", message="İşlem iptal edildi.")
                except Exception as error:
                    self._update(state="error", message=str(error))
            self._thread = threading.Thread(target=worker, daemon=True)
            self._thread.start()

    def install(self):
        def work():
            self._update(message="İsteğe bağlı Demucs ortamı kuruluyor…")
            self.environment_dir.parent.mkdir(parents=True, exist_ok=True)
            self._run([sys.executable, "-m", "venv", str(self.environment_dir)])
            # Pin a compatible torch/torchaudio pair. CPU works on every supported host.
            self._run([str(self.python), "-m", "pip", "install", "torch==2.5.1", "torchaudio==2.5.1", "--index-url", "https://download.pytorch.org/whl/cpu"])
            self._run([str(self.python), "-m", "pip", "install", "demucs==4.0.1", "soundfile"])
            self._update(message="Demucs kuruldu. Model indirmesi ayrı başlatılabilir.")
        self._start(work)

    def download_model(self):
        def work():
            self._require_environment()
            self._update(message="htdemucs model ağırlıkları indiriliyor…")
            self._run([str(self.python), "-c", "from demucs.pretrained import get_model; get_model('htdemucs'); print('Model hazır.')"])
        self._start(work)

    def _require_environment(self):
        if not self.installed():
            raise RuntimeError("Önce isteğe bağlı Demucs kurulumunu tamamlayın.")

    def detect_device(self):
        if not self.python.exists():
            return "cpu"
        result = subprocess.run([str(self.python), "-c", "import torch; print('cuda' if torch.cuda.is_available() else 'cpu')"], capture_output=True, text=True, timeout=30)
        return "cuda" if result.returncode == 0 and result.stdout.strip() == "cuda" else "cpu"

    def separate(self, source, device="auto"):
        source = Path(source).resolve()
        if not source.is_file():
            raise ValueError("Yerel ses dosyası bulunamadı.")
        if device not in ("cpu", "cuda", "auto"):
            raise ValueError("Geçersiz işleme aygıtı.")
        def work():
            self._require_environment()
            digest = hashlib.sha256((MODEL + ":demucs4.0.1:float32").encode())
            with source.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    if self._cancel.is_set():
                        raise InterruptedError()
                    digest.update(block)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            destination = self.cache_dir / digest.hexdigest()
            if self._valid_cache(destination):
                self._update(output_dir=str(destination), message="Önbellekteki dört parça hazır.")
                return
            with tempfile.TemporaryDirectory(prefix="separate-", dir=self.cache_dir) as temporary:
                selected_device = self.detect_device() if device == "auto" else device
                self._update(message=f"htdemucs {selected_device} üzerinde ayırıyor…")
                self._run([str(self.python), "-m", "demucs", "-n", MODEL, "-d", selected_device,
                           "--float32", "--out", temporary, str(source)])
                candidates = list(Path(temporary).glob("htdemucs/*"))
                if len(candidates) != 1 or not self._valid_cache(candidates[0], manifest=False):
                    raise RuntimeError("Demucs çıktısında eş uzunluklu dört WAV bulunamadı.")
                output = candidates[0]
                (output / "manifest.json").write_text(json.dumps({"model": MODEL, "demucs": "4.0.1", "source": str(source), "key": digest.hexdigest()}, ensure_ascii=False), encoding="utf-8")
                # Concurrent completed writer wins. Incomplete cache is never accepted.
                if destination.exists() and not self._valid_cache(destination):
                    shutil.rmtree(destination)
                try:
                    output.rename(destination)
                except FileExistsError:
                    if not self._valid_cache(destination):
                        raise
            self._update(output_dir=str(destination), message="Dört parça hazır. Gitar genellikle Diğer grubundadır.")
        self._start(work)

    @staticmethod
    def _valid_cache(directory, manifest=True):
        try:
            if manifest and json.loads((directory / "manifest.json").read_text())["model"] != MODEL:
                return False
            dimensions = []
            for name in STEMS:
                rate, data = wavfile.read(str(directory / (name + ".wav")), mmap=True)
                dimensions.append((rate, data.shape))
                if data.ndim != 2 or data.shape[1] != 2 or not len(data):
                    return False
            return len(set(dimensions)) == 1
        except (OSError, ValueError, KeyError):
            return False

    def cancel(self):
        self._cancel.set()
        with self._lock:
            process = self._process
        if process and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
            def kill_later():
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            threading.Thread(target=kill_later, daemon=True).start()

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)
        return self.status()
