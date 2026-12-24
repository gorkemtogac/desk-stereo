"""One continuous recording and one scheduled stereo probe establish a common clock."""
import numpy as np
from scipy.signal import chirp, correlate, find_peaks


def build_probe(rate=48000, repeats=4):
    rate, repeats = int(rate), int(repeats)
    duration = .08
    t = np.arange(round(duration * rate)) / rate
    reference = chirp(t, f0=550, f1=min(6500, rate * .4), t1=duration, method='logarithmic')
    reference *= np.hanning(len(t)) * .12
    events = []
    for repeat in range(repeats):
        for channel in range(2):
            events.append({'channel': channel, 'sample': round((.7 + repeat * 1.8 + channel * .65) * rate), 'repeat': repeat})
    audio = np.zeros((events[-1]['sample'] + rate, 2), dtype=np.float32)
    for event in events:
        start = event['sample']
        audio[start:start + len(reference), event['channel']] = reference
    return audio, {'rate': rate, 'reference': reference.tolist(), 'events': events, 'repeats': repeats}


def analyze(recording, plan):
    recording = np.asarray(recording, dtype=float)
    if recording.ndim == 2:
        recording = recording.mean(axis=1)
    rate = plan['rate']
    reference = np.asarray(plan['reference'])
    failed = {'valid': False, 'reason': '', 'difference_ms': None,
              'suggested_left_delay_ms': 0., 'suggested_right_delay_ms': 0., 'repeats': []}
    if recording.ndim != 1 or len(recording) < len(reference) or not np.all(np.isfinite(recording)):
        return dict(failed, reason='Kayıt kısa veya geçersiz.')
    if np.max(np.abs(recording)) >= .995:
        return dict(failed, reason='Mikrofon kaydı kırpılmış. Mikrofon kazancını azaltın.')
    energy = np.dot(reference, reference)
    correlation = np.abs(correlate(recording, reference, mode='valid', method='fft')) / energy
    # A long leading capture buffer is allowed. Identify a full schedule, not merely
    # the loudest isolated reflection. Candidate origins are first-channel peaks.
    peaks, properties = find_peaks(correlation, distance=max(1, int(.12 * rate)), height=max(.003, np.max(correlation) * .12))
    if len(peaks) < len(plan['events']):
        return dict(failed, reason='Yeterli sayıda ölçüm darbesi bulunamadı. Sinyal zayıf veya kayıt eksik.')
    radius = int(.12 * rate)
    first = plan['events'][0]['sample']
    candidates = peaks[:min(len(peaks), 12)] - first
    def schedule_score(origin):
        score = 0
        for event in plan['events']:
            center = int(origin + event['sample'])
            lo, hi = max(0, center-radius), min(len(correlation), center+radius)
            if hi <= lo:
                return -1
            score += float(np.max(correlation[lo:hi]))
        return score
    origin = int(max(candidates, key=schedule_score))
    arrivals, amplitudes, reasons = {}, {}, []
    for event in plan['events']:
        center = origin + event['sample']
        lo, hi = max(0, center-radius), min(len(correlation), center+radius)
        if hi <= lo:
            return dict(failed, reason='Kayıtta ölçümün sonu eksik.')
        window = correlation[lo:hi]
        index = int(np.argmax(window)) + lo
        amplitude = float(correlation[index])
        exclusion = max(2, int(.004 * rate))
        competitors = window.copy()
        competitors[max(0,index-lo-exclusion):min(len(window),index-lo+exclusion)] = 0
        background = float(np.median(window)) + 1e-12
        if amplitude < .003 or amplitude / background < 12:
            reasons.append('Sinyal/gürültü oranı yetersiz.')
        earlier = window[:max(0, index-lo-exclusion)]
        dominant_late = len(earlier) and np.max(earlier) > amplitude * .2
        if np.max(competitors) > amplitude * .65 or dominant_late:
            reasons.append('Güçlü yansıma veya belirsiz varış zamanı.')
        key = (event['repeat'], event['channel'])
        arrivals[key] = index - event['sample']
        amplitudes[key] = amplitude
    differences = np.array([(arrivals[(i,1)]-arrivals[(i,0)]) * 1000 / rate for i in range(plan['repeats'])])
    levels = np.array([20*np.log10(max(amplitudes[(i,1)],1e-12)/max(amplitudes[(i,0)],1e-12)) for i in range(plan['repeats'])])
    if np.ptp(differences) > 1.5:
        reasons.append('Tekrarlar arası zaman farkı tutarsız.')
    if np.ptp(levels) > 3:
        reasons.append('Tekrarlar arası seviye tutarsız.')
    difference = float(np.median(differences))
    result = {'valid': not reasons, 'reason': ' '.join(dict.fromkeys(reasons)),
              'difference_ms': difference,
              'suggested_left_delay_ms': max(0., difference),
              'suggested_right_delay_ms': max(0., -difference),
              'level_difference_db': float(np.median(levels)),
              'suggested_right_gain_db': float(-np.median(levels)),
              'start_difference_ms': float(differences[0]),
              'end_difference_ms': float(differences[-1]),
              'drift_ms': float(differences[-1]-differences[0]),
              'repeats': differences.tolist()}
    if result['valid']:
        early = 'Laptop' if difference > 0 else 'Monitör'
        result['message'] = f'{early} yaklaşık {abs(difference):.2f} ms erken. Önerilen ek gecikme {abs(difference):.2f} ms.'
    else:
        result['message'] = result['reason'] + ' Eski ayar korundu.'
    return result
