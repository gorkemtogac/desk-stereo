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
        return dict(failed, reason='Recording too short or invalid.')
    if np.max(np.abs(recording)) >= .995:
        return dict(failed, reason='Microphone recording clipped. Lower the mic gain.')
    energy = np.dot(reference, reference)
    correlation = np.abs(correlate(recording, reference, mode='valid', method='fft')) / energy
    # A long leading capture buffer is allowed. Identify a full schedule, not merely
    # the loudest isolated reflection. Candidate origins are first-channel peaks.
    peaks, properties = find_peaks(correlation, distance=max(1, int(.12 * rate)), height=max(.003, np.max(correlation) * .12))
    if len(peaks) < len(plan['events']):
        return dict(failed, reason='Too few measurement pulses detected. The signal is weak or the recording is incomplete.')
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
            return dict(failed, reason='The end of the measurement is missing.')
        window = correlation[lo:hi]
        index = int(np.argmax(window)) + lo
        amplitude = float(correlation[index])
        exclusion = max(2, int(.004 * rate))
        competitors = window.copy()
        competitors[max(0,index-lo-exclusion):min(len(window),index-lo+exclusion)] = 0
        background = float(np.median(window)) + 1e-12
        if amplitude < .003 or amplitude / background < 12:
            reasons.append('Signal-to-noise ratio too low.')
        earlier = window[:max(0, index-lo-exclusion)]
        dominant_late = len(earlier) and np.max(earlier) > amplitude * .2
        if np.max(competitors) > amplitude * .65 or dominant_late:
            reasons.append('Strong reflection or unclear arrival time.')
        key = (event['repeat'], event['channel'])
        arrivals[key] = index - event['sample']
        amplitudes[key] = amplitude
    differences = np.array([(arrivals[(i,1)]-arrivals[(i,0)]) * 1000 / rate for i in range(plan['repeats'])])
    levels = np.array([20*np.log10(max(amplitudes[(i,1)],1e-12)/max(amplitudes[(i,0)],1e-12)) for i in range(plan['repeats'])])
    if np.ptp(differences) > 1.5:
        reasons.append('Timing varies between repeats.')
    if np.ptp(levels) > 3:
        reasons.append('Level varies between repeats.')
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
        early = 'Laptop' if difference > 0 else 'Monitor'
        result['message'] = f'{early} is about {abs(difference):.2f} ms early. Add {abs(difference):.2f} ms of delay.'
    else:
        result['message'] = result['reason'] + ' Previous settings kept.'
    return result
