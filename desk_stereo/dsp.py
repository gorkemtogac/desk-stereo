"""Stateful 48 kHz stereo DSP. Output channels represent the two desk devices."""
import copy
import threading
import numpy as np
from scipy.signal import lfilter, butter, sosfilt

SIDE = {'gain_db': 0., 'delay_ms': 0., 'eq': [], 'bypass': False, 'mute': False, 'solo': False,
        'auto_eq': [], 'auto_eq_on': False, 'highpass_hz': 0.}
DEFAULTS = {
    'master': .5, 'width': 1., 'peek': False,
    # Bas yönetimi: bass_to='left'/'right' ise karşı cihazın crossover altı bası o cihaza aktarılır.
    'bass_to': '', 'crossover_hz': 120.,
    # Şarkıya göre EQ (songeq.py): iki cihaza ortak tür profili ve onun ön kazancı.
    'song_eq_on': False, 'song_eq': [], 'song_preamp_db': 0.,
    'left': copy.deepcopy(SIDE), 'right': copy.deepcopy(SIDE),
}


class BassStage:
    """Linkwitz-Riley 4. derece crossover ile bas aktarımı ve cihaz başına koruma filtresi.

    Zayıf cihaz: LR4 yüksek geçiren (crossover). Kestiği LR4 alçak geçiren bas güçlü cihaza eklenir.
    LR4 alçak + yüksek geçiren toplamı tüm frekanslarda düz genliklidir (tüm geçiren).
    Koruma filtresi (highpass_hz): 2. derece Butterworth, cihazın çalamadığı derin bası keser.
    """
    def __init__(self, rate, bass_to, crossover, highpass):
        self.bass_to = bass_to
        self.sections = {}
        if bass_to in ('left', 'right'):
            lp = butter(2, crossover, 'low', fs=rate, output='sos')
            hp = butter(2, crossover, 'high', fs=rate, output='sos')
            self.sections['lp'] = [np.vstack([lp, lp]), np.zeros((2, 2))]
            self.sections['hp'] = [np.vstack([hp, hp]), np.zeros((2, 2))]
        for index, frequency in enumerate(highpass):
            if frequency > 0:
                sos = butter(2, frequency, 'high', fs=rate, output='sos')
                self.sections[index] = [sos, np.zeros((1, 2))]

    @property
    def active(self):
        return bool(self.sections)

    def _run(self, key, signal):
        sos, state = self.sections[key]
        out, self.sections[key][1] = sosfilt(sos, signal, zi=state)
        return out

    def process(self, samples):
        out = samples.copy()
        if self.bass_to in ('left', 'right'):
            strong = 0 if self.bass_to == 'left' else 1
            weak = 1 - strong
            low = self._run('lp', samples[:, weak])
            out[:, weak] = self._run('hp', samples[:, weak])
            out[:, strong] = samples[:, strong] + low
        for index in (0, 1):
            if index in self.sections:
                out[:, index] = self._run(index, out[:, index])
        return out


def peaking(rate, frequency, gain_db, q):
    frequency = float(np.clip(frequency, 20, rate * .45))
    q = float(np.clip(q, .1, 20))
    gain_db = float(np.clip(gain_db, -24, 24))
    amplitude = 10 ** (gain_db / 40)
    omega = 2 * np.pi * frequency / rate
    alpha = np.sin(omega) / (2 * q)
    cosine = np.cos(omega)
    b = np.array([1 + alpha * amplitude, -2 * cosine, 1 - alpha * amplitude])
    a = np.array([1 + alpha / amplitude, -2 * cosine, 1 - alpha / amplitude])
    return b / a[0], a / a[0]


class Processor:
    def __init__(self, rate=48000):
        self.rate = int(rate)
        self.settings = copy.deepcopy(DEFAULTS)
        self._lock = threading.Lock()
        self._history = np.zeros((self.rate + 2, 2), dtype=np.float64)
        self._filters = [[], []]
        self._old_filters = None
        self._filter_fade = 0
        self._bass = BassStage(self.rate, '', 120, (0, 0))
        self._old_bass = None
        self._bass_fade = 0
        self._delay = np.zeros(2)
        self._target_delay = np.zeros(2)
        self._gain = np.array([.5, .5])
        self._width = 1.
        self._peek = 0.
        self.status = {'peak': 0., 'clipped_samples': 0, 'headroom_db': 6.02, 'risk': False}
        self._started = False

    def configure(self, settings):
        with self._lock:
            merged = copy.deepcopy(self.settings)
            for key, value in settings.items():
                if key in ('left', 'right'):
                    merged[key].update(copy.deepcopy(value))
                elif key in DEFAULTS:
                    merged[key] = value
            for key in ('master', 'width'):
                if not np.isfinite(float(merged[key])):
                    raise ValueError('Sonlu bir kontrol değeri gerekiyor')
            merged['master'] = float(np.clip(merged['master'], 0, 1))
            preamp = float(merged.get('song_preamp_db', 0) or 0)
            if not np.isfinite(preamp):
                raise ValueError('Sonlu bir ön kazanç gerekiyor')
            merged['song_preamp_db'] = float(np.clip(preamp, -24, 0))
            merged['song_eq_on'] = bool(merged.get('song_eq_on'))
            merged['song_eq'] = list(merged.get('song_eq') or [])
            merged['width'] = float(np.clip(merged['width'], 0, 2))
            updated = []
            changed = False
            for index, name in enumerate(('left', 'right')):
                side = merged[name]
                for key in ('gain_db', 'delay_ms'):
                    if not np.isfinite(float(side[key])):
                        raise ValueError('Sonlu bir cihaz ayarı gerekiyor')
                side['gain_db'] = float(np.clip(side['gain_db'], -60, 12))
                side['delay_ms'] = float(np.clip(side['delay_ms'], 0, 1000))
                hp = float(side.get('highpass_hz', 0) or 0)
                if not np.isfinite(hp):
                    raise ValueError('Sonlu bir koruma filtresi gerekiyor')
                side['highpass_hz'] = 0. if hp < 20 else float(np.clip(hp, 20, 300))
                side['auto_eq'] = list(side.get('auto_eq') or [])
                side['auto_eq_on'] = bool(side.get('auto_eq_on'))
                spec = self._chain_spec(side, merged)
                previous = self.settings[name]
                previous_spec = self._chain_spec(previous, self.settings)
                if spec == previous_spec:
                    updated.append(self._filters[index])
                else:
                    changed = True
                    chain = []
                    # Şarkı (≤10) + otomatik (≤6) + manuel EQ (3) sığar; sınır manuel bantları kesmemeli.
                    for band in spec[:24]:
                        values = [float(band[k]) for k in ('frequency', 'gain_db', 'q')]
                        if not np.all(np.isfinite(values)):
                            raise ValueError('Sonlu bir EQ ayarı gerekiyor')
                        b, a = peaking(self.rate, *values)
                        chain.append([b, a, np.zeros(2)])
                    updated.append(chain)
            if changed:
                self._old_filters = self._filters
                self._filters = updated
                self._filter_fade = int(self.rate * .03) if self._started else 0
            if merged.get('bass_to') not in ('', 'left', 'right'):
                raise ValueError('Bas yönü sol, sağ veya kapalı olmalı')
            crossover = float(merged.get('crossover_hz', 120))
            if not np.isfinite(crossover):
                raise ValueError('Sonlu bir crossover frekansı gerekiyor')
            merged['crossover_hz'] = float(np.clip(crossover, 40, 300))
            bass_key = lambda c: (c.get('bass_to', ''), c.get('crossover_hz', 120), c['left'].get('highpass_hz', 0), c['right'].get('highpass_hz', 0))
            if bass_key(merged) != bass_key(self.settings) or not self._started:
                self._old_bass = self._bass
                self._bass = BassStage(self.rate, merged['bass_to'], merged['crossover_hz'],
                                       (merged['left']['highpass_hz'], merged['right']['highpass_hz']))
                self._bass_fade = int(self.rate * .03) if self._started else 0
            self.settings = merged
            self._target_delay = np.array([merged[name]['delay_ms'] * self.rate / 1000 for name in ('left', 'right')])
            if not self._started:
                self._delay = self._target_delay.copy()
                self._width = merged['width']
                self._peek = float(bool(merged['peek']))
                self._gain = self._target_gains()

    @staticmethod
    def _chain_spec(side, top=None):
        """Filtre zinciri: şarkı EQ (iki cihaza ortak) + otomatik EQ + manuel EQ. Bypass hepsini atlar."""
        if side['bypass']:
            return []
        song = list(top.get('song_eq') or []) if top and top.get('song_eq_on') else []
        auto = list(side.get('auto_eq') or []) if side.get('auto_eq_on') else []
        return song + auto + list(side['eq'])

    def _target_gains(self):
        any_solo = any(self.settings[name]['solo'] for name in ('left', 'right'))
        gains = []
        for name in ('left', 'right'):
            side = self.settings[name]
            audible = not side['mute'] and (not any_solo or side['solo'])
            preamp = self.settings['song_preamp_db'] if self.settings.get('song_eq_on') and not side['bypass'] else 0.
            gains.append(self.settings['master'] * 10 ** ((side['gain_db'] + preamp) / 20) * audible)
        return np.array(gains)

    @staticmethod
    def _filter(samples, chains):
        output = samples.copy()
        for channel, chain in enumerate(chains):
            for item in chain:
                b, a, state = item
                output[:, channel], item[2] = lfilter(b, a, output[:, channel], zi=state)
        return output

    def process(self, samples):
        samples = np.asarray(samples, dtype=np.float64)
        if samples.ndim != 2 or samples.shape[1] != 2:
            raise ValueError('İki kanallı N×2 ses gerekiyor')
        if not len(samples):
            return samples.astype(np.float32)
        if not np.all(np.isfinite(samples)):
            raise ValueError('Ses örnekleri sonlu olmalı')
        with self._lock:
            self._started = True
            count = len(samples)
            ramp = np.minimum((np.arange(count) + 1) / max(1, self.rate * .02), 1)
            width = self._width + ramp * (self.settings['width'] - self._width)
            peek = self._peek + ramp * (float(bool(self.settings['peek'])) - self._peek)
            mid = samples.mean(axis=1)
            side = (samples[:, 0] - samples[:, 1]) * .5
            norm = np.maximum(1, width)
            output = np.column_stack(((mid + width * side) / norm, (mid - width * side) / norm))
            output = output * (1 - peek[:, None]) + side[:, None] * peek[:, None]
            self._width, self._peek = width[-1], peek[-1]
            if self._bass.active or (self._bass_fade and self._old_bass is not None and self._old_bass.active):
                staged = self._bass.process(output) if self._bass.active else output
                if self._bass_fade and self._old_bass is not None:
                    old = self._old_bass.process(output) if self._old_bass.active else output
                    total = max(1, int(self.rate * .03))
                    blend = np.clip(1 - (self._bass_fade - np.arange(count)) / total, 0, 1)
                    staged = old * (1 - blend[:, None]) + staged * blend[:, None]
                    self._bass_fade = max(0, self._bass_fade - count)
                output = staged
            filtered = self._filter(output, self._filters)
            if self._filter_fade and self._old_filters is not None:
                # Unchanged channel chains share state; only run the old changed chains.
                old = output.copy()
                for ch in range(2):
                    if self._old_filters[ch] is self._filters[ch]:
                        old[:, ch] = filtered[:, ch]
                    else:
                        for item in self._old_filters[ch]:
                            old[:, ch], item[2] = lfilter(item[0], item[1], old[:, ch], zi=item[2])
                total = max(1, int(self.rate * .03))
                blend = np.clip(1 - (self._filter_fade - np.arange(count)) / total, 0, 1)
                filtered = old * (1 - blend[:, None]) + filtered * blend[:, None]
                self._filter_fade = max(0, self._filter_fade - count)
            target_gain = self._target_gains()
            gain = self._gain[None, :] + ramp[:, None] * (target_gain - self._gain)[None, :]
            filtered *= gain
            self._gain = gain[-1]
            history = np.vstack((self._history, filtered))
            positions = len(self._history) + np.arange(count)
            for channel in range(2):
                # Crossfade between real sample delay taps, keeping a continuous history.
                before = np.interp(positions - self._delay[channel], np.arange(len(history)), history[:, channel])
                after = np.interp(positions - self._target_delay[channel], np.arange(len(history)), history[:, channel])
                output[:, channel] = before * (1 - ramp) + after * ramp
            self._delay += ramp[-1] * (self._target_delay - self._delay)
            self._history = history[-len(self._history):].copy()
            peak = float(np.max(np.abs(output)))
            boosts = [sum(max(0, float(b['gain_db'])) for b in self._chain_spec(self.settings[name], self.settings)) for name in ('left', 'right')]
            if self.settings.get('bass_to') in ('left', 'right'):
                boosts[0 if self.settings['bass_to'] == 'left' else 1] += 6.02
            worst = max((20 * np.log10(max(g, 1e-12)) + boost for g, boost in zip(target_gain, boosts)))
            self.status = {'peak': peak, 'clipped_samples': int(np.sum(np.abs(output) > 1)), 'headroom_db': round(-worst, 2), 'risk': worst > 0}
            return np.clip(output, -1, 1).astype(np.float32)
