"""Mikrofonla hoparlör frekans yanıtı ölçümü, otomatik EQ ve bas yönetimi önerisi.

Yöntem: her cihaz için ayrı üstel sinüs taraması (Farina). Hepsi tek bir oynatma akışında
zamanlanır ve tek bir sürekli kayıtta yakalanır. Kayıt ters filtreyle evrişilerek her
taramanın darbe yanıtı çıkarılır; ortak saat sayesinde iki ayrı oynatma komutunun
başlatma gecikmesi sonuca karışmaz.

Kalibre edilmemiş mikrofonla mutlak eğri ölçülemez. Bu yüzden her cihaz KENDİ orta bölgesine
(500 Hz–4 kHz) göre düzleştirilir. İki cihaz böylece aynı tona yaklaşır; mikrofonun kendi
rengi iki cihaza eşit etki eder.
"""
import numpy as np
from scipy.signal import fftconvolve, sosfreqz

from .dsp import peaking

RATE = 48000
F1, F2 = 20.0, 20000.0
SWEEP_SECONDS = 3.0
GAP_SECONDS = 1.6
REPEATS = 2
LEVEL = .35
GRID = np.geomspace(20, 20000, 24 * 10 + 1)   # 1/24 oktav aralık
MID = (500, 4000)
MAX_CUT, MAX_BOOST = -12.0, 4.0
MAX_BANDS = 6


def build_sweep(rate=RATE, seconds=SWEEP_SECONDS):
    n = int(rate * seconds)
    t = np.arange(n) / rate
    k = np.log(F2 / F1)
    sweep = np.sin(2 * np.pi * F1 * seconds / k * (np.exp(t * k / seconds) - 1))
    fade = int(.02 * rate)
    window = np.ones(n)
    window[:fade] = np.hanning(2 * fade)[:fade]
    window[-fade:] = np.hanning(2 * fade)[fade:]
    sweep *= window
    # Farina ters filtresi: zamanda ters, üstel genlik düzeltmeli. Normalize: sweep*inv ~ darbe.
    inverse = sweep[::-1] * np.exp(-t * k / seconds)
    spectrum = np.abs(np.fft.rfft(fftconvolve(sweep, inverse)))
    inverse /= np.median(spectrum[(np.fft.rfftfreq(2 * n - 1, 1 / rate) > 200) & (np.fft.rfftfreq(2 * n - 1, 1 / rate) < 8000)])
    return sweep, inverse


def build_plan(rate=RATE, repeats=REPEATS):
    sweep, _ = build_sweep(rate)
    events = []
    position = int(.6 * rate)
    for repeat in range(repeats):
        for channel in range(2):
            events.append({'channel': channel, 'sample': position, 'repeat': repeat})
            position += len(sweep) + int(GAP_SECONDS * rate)
    audio = np.zeros((position + rate, 2), dtype=np.float32)
    for event in events:
        audio[event['sample']:event['sample'] + len(sweep), event['channel']] = LEVEL * sweep
    return audio, {'rate': rate, 'events': events, 'repeats': repeats, 'sweep_samples': len(sweep)}


def smooth(frequencies, magnitude_db, fraction=6):
    """Kesirli oktav yumuşatma, GRID üzerinde. Güç ortalaması kullanılır."""
    power = 10 ** (magnitude_db / 10)
    out = np.empty(len(GRID))
    half = 2 ** (1 / (2 * fraction))
    for i, f in enumerate(GRID):
        band = (frequencies >= f / half) & (frequencies <= f * half)
        out[i] = 10 * np.log10(np.mean(power[band]) + 1e-20) if np.any(band) else np.nan
    # Düşük frekansta boş kalan noktalar komşudan doldurulur.
    good = np.isfinite(out)
    return np.interp(np.log(GRID), np.log(GRID[good]), out[good])


def response_from_ir(ir, rate=RATE, window_ms=80):
    """Doğrudan sesten 2 ms önce başlayan, window_ms süren yarım Hann pencereli yanıt."""
    peak = int(np.argmax(np.abs(ir)))
    start = max(0, peak - int(.002 * rate))
    length = int(window_ms / 1000 * rate)
    segment = ir[start:start + length].copy()
    tail = np.hanning(2 * len(segment))[len(segment):]
    segment *= tail
    n = 1 << 16
    spectrum = np.fft.rfft(segment, n)
    frequencies = np.fft.rfftfreq(n, 1 / rate)
    return smooth(frequencies[1:], 20 * np.log10(np.abs(spectrum[1:]) + 1e-12))


def eq_response(bands, rate=RATE):
    total = np.zeros(len(GRID))
    for band in bands:
        b, a = peaking(rate, band['frequency'], band['gain_db'], band['q'])
        _, h = sosfreqz(np.hstack([b, a])[None, :], worN=GRID, fs=rate)
        total += 20 * np.log10(np.abs(h) + 1e-12)
    return total


def low_limit(curve):
    """Orta bölge referansının 10 dB altına inilen en düşük sürekli frekans."""
    reference = np.mean(curve[(GRID >= MID[0]) & (GRID <= MID[1])])
    index = int(np.searchsorted(GRID, 500))
    while index > 0 and curve[index - 1] >= reference - 10:
        index -= 1
    return float(np.clip(GRID[index], 40, 450)), float(reference)


def high_limit(curve, reference):
    index = int(np.searchsorted(GRID, 4000))
    while index < len(GRID) - 1 and curve[index + 1] >= reference - 10:
        index += 1
    return float(np.clip(GRID[index], 6000, 20000))


def fit_eq(curve, low, high, max_bands=MAX_BANDS):
    """Açgözlü parametrik EQ: en büyük sapmaya bir tepe filtresi yerleştir, tekrarla."""
    reference = np.mean(curve[(GRID >= MID[0]) & (GRID <= MID[1])])
    deviation = curve - reference
    lo, hi = max(low * 1.3, 70.0), min(high, 12000.0)
    span = (GRID >= lo) & (GRID <= hi)
    bands = []
    for _ in range(max_bands):
        error = deviation + eq_response(bands)
        error[~span] = 0
        index = int(np.argmax(np.abs(error)))
        if abs(error[index]) < 2.0:
            break
        gain = float(np.clip(-error[index], MAX_CUT, MAX_BOOST))
        if abs(gain) < 1.0:
            break
        half = abs(error[index]) / 2
        left = index
        while left > 0 and span[left - 1] and abs(error[left - 1]) > half and np.sign(error[left - 1]) == np.sign(error[index]):
            left -= 1
        right = index
        while right < len(GRID) - 1 and span[right + 1] and abs(error[right + 1]) > half and np.sign(error[right + 1]) == np.sign(error[index]):
            right += 1
        octaves = max(np.log2(GRID[right] / GRID[left]), 1 / 6)
        q = float(np.clip(np.sqrt(2 ** octaves) / (2 ** octaves - 1), .7, 5.0))
        bands.append({'frequency': round(float(GRID[index]), 1), 'gain_db': round(gain, 1), 'q': round(q, 2)})
    residual = (deviation + eq_response(bands))[span]
    return bands, float(np.sqrt(np.mean(residual ** 2))), float(np.max(np.abs(residual)))


def bass_plan(low_left, low_right):
    """Zayıf cihazın bası güçlüye aktarılır; güçlü cihaz kendi sınırının altında korunur."""
    weak, strong = ('left', 'right') if low_left > low_right else ('right', 'left')
    lows = {'left': low_left, 'right': low_right}
    plan = {'bass_to': '', 'crossover_hz': 120.0, 'left': {'highpass_hz': 0.0}, 'right': {'highpass_hz': 0.0}}
    if lows[weak] / lows[strong] >= 1.4 and lows[weak] >= 90:
        plan['bass_to'] = strong
        plan['crossover_hz'] = float(np.clip(round(lows[weak] * 1.25 / 5) * 5, 80, 250))
    for side in ('left', 'right'):
        if side != weak or not plan['bass_to']:
            protect = round(lows[side] * .8 / 5) * 5
            plan[side]['highpass_hz'] = float(protect) if protect >= 45 else 0.0
    return plan


def analyze(recording, plan, internal_mic=False):
    recording = np.asarray(recording, dtype=float)
    if recording.ndim == 2:
        recording = recording.mean(axis=1)
    rate = plan['rate']
    failed = {'valid': False, 'kind': 'speakers'}
    if len(recording) < plan['events'][-1]['sample'] or not np.all(np.isfinite(recording)):
        return dict(failed, reason='Recording too short or invalid.', message='Recording too short or invalid. Previous settings kept.')
    if np.max(np.abs(recording)) >= .99:
        return dict(failed, reason='Microphone recording clipped.', message='Microphone recording clipped. Lower the mic gain or master level. Previous settings kept.')
    _, inverse = build_sweep(rate)
    irs = fftconvolve(recording, inverse, mode='full')
    n = plan['sweep_samples']
    # Ortak gecikme: ilk olayın beklenen tepe noktasından sonraki 1,5 sn içinde en güçlü tepe.
    first = plan['events'][0]['sample'] + n - 1
    search = irs[first:first + int(1.5 * rate)]
    if not len(search):
        return dict(failed, reason='Incomplete recording.', message='Incomplete recording. Previous settings kept.')
    # İki cihazın tepe noktaları da aynı gecikme aralığında olmalı: her olay için ara, medyanı al.
    offsets = []
    for event in plan['events']:
        center = event['sample'] + n - 1
        window = np.abs(irs[center:center + int(1.5 * rate)])
        if len(window):
            offsets.append(int(np.argmax(window)))
    reasons = []
    curves = {0: [], 1: []}
    snrs = []
    for event, offset in zip(plan['events'], offsets):
        center = event['sample'] + n - 1 + offset
        ir = irs[max(0, center - int(.05 * rate)):center + int(.3 * rate)]
        peak = int(np.argmax(np.abs(ir)))
        # Harmonik bozulma ürünleri tepeden ÖNCE çıkar; gürültü, yanıt söndükten sonra ölçülür.
        noise = irs[center + int(.6 * rate):center + int(1.4 * rate)]
        snr = 20 * np.log10(np.max(np.abs(ir)) / (np.sqrt(np.mean(noise ** 2)) + 1e-12)) if len(noise) else 0
        snrs.append(float(snr))
        curves[event['channel']].append(response_from_ir(ir[max(0, peak - int(.01 * rate)):], rate))
    if min(snrs) < 25:
        reasons.append(f'Low signal-to-noise ratio ({min(snrs):.0f} dB, minimum 25 dB). Reduce background noise or raise the level.')
    span = (GRID >= 100) & (GRID <= 10000)
    for channel, title in ((0, 'Laptop'), (1, 'Monitor')):
        a, b = curves[channel][0], curves[channel][-1]
        spread = float(np.sqrt(np.mean(((a - np.mean(a[span])) - (b - np.mean(b[span])))[span] ** 2)))
        if spread > 3:
            reasons.append(f'{title} measurements vary by {spread:.1f} dB. Keep quiet and hold the mic still.')
    result = {'kind': 'speakers', 'valid': not reasons, 'reason': ' '.join(reasons), 'snr_db': snrs,
              'grid_hz': GRID.round(1).tolist()}
    sides = {}
    for channel, side in ((0, 'left'), (1, 'right')):
        # Güç ortalaması: tekrarlar birleştirilir.
        curve = 10 * np.log10(np.mean([10 ** (c / 10) for c in curves[channel]], axis=0))
        low, reference = low_limit(curve)
        high = high_limit(curve, reference)
        bands, rms, worst = fit_eq(curve, low, high)
        sides[side] = {'curve_db': (curve - reference).round(2).tolist(), 'low_hz': round(low, 1), 'high_hz': round(high, 1),
                       'reference_db': round(reference, 2), 'bands': bands, 'residual_rms_db': round(rms, 2),
                       'residual_max_db': round(worst, 2)}
    result.update(sides)
    result['level_difference_db'] = round(sides['right']['reference_db'] - sides['left']['reference_db'], 2)
    result['bass'] = bass_plan(sides['left']['low_hz'], sides['right']['low_hz'])
    warnings = []
    if internal_mic:
        warnings.append('The built-in mic is closer to the laptop than the listening position, so the laptop will measure louder. '
                        'If possible, place an external or USB mic at your seat.')
    result['warnings'] = warnings
    if result['valid']:
        bass = result['bass']
        names = {'left': 'laptop', 'right': 'monitor'}
        text = [f"Bass roll-off (−10 dB): laptop {sides['left']['low_hz']:.0f} Hz, monitor {sides['right']['low_hz']:.0f} Hz."]
        if bass['bass_to']:
            weak = 'right' if bass['bass_to'] == 'left' else 'left'
            text.append(f"Bass below {bass['crossover_hz']:.0f} Hz will go from the {names[weak]} to the {names[bass['bass_to']]}.")
        else:
            text.append('Both devices have similar bass limits. No bass routing needed.')
        for side in ('left', 'right'):
            info = sides[side]
            text.append(f"{names[side].capitalize()}: {len(info['bands'])} EQ bands, residual error ±{info['residual_rms_db']:.1f} dB (RMS).")
        result['message'] = ' '.join(text + warnings)
    else:
        result['message'] = result['reason'] + ' Previous settings kept.'
    return result
