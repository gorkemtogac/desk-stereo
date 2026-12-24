"""Şu an çalanlar: ses sunucusundaki uygulama akışları + MPRIS'ten şarkı/video adı.

PulseAudio/PipeWire akış adı çoğu zaman yalnız uygulama adıdır (Spotify için "Spotify").
Sanatçı ve başlık, uygulamanın MPRIS arayüzünden `playerctl` ile okunur. playerctl yoksa
akış adı gösterilir. Yalnız okuma yapılır; hiçbir akış taşınmaz.
"""
import shutil
import subprocess

from .routing import LEFT, RIGHT, pulse_list, user_stream

SYSTEM_APPS = ('libcanberra', 'speech-dispatcher', 'speech-dispatcher-dummy')
FIELDS = ('player', 'status', 'artist', 'title')


def players():
    if not shutil.which('playerctl'):
        return []
    try:
        out = subprocess.run(['playerctl', '-a', 'metadata', '--format',
                              '{{playerName}}\t{{status}}\t{{artist}}\t{{title}}'],
                             capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) == 4:
            rows.append(dict(zip(FIELDS, (p.strip() for p in parts))))
    return rows


def route_label(sink, desk_input, left=LEFT, right=RIGHT):
    if desk_input and sink == desk_input:
        return 'Desk Stereo • sol laptop / sağ monitör', True
    if sink and sink.startswith('desk_input_'):
        return 'Desk Stereo (eski oturum)', True
    return {
        'combined': 'combined • iki cihaza aynı stereo',
        left: 'Yalnız laptop',
        right: 'Yalnız monitör',
    }.get(sink, sink or 'Bağlı değil'), False


def collect(desk_input='', active=False, sinks=None, inputs=None, mpris=None, left=LEFT, right=RIGHT):
    sinks = pulse_list('sinks') if sinks is None else sinks
    inputs = pulse_list('sink-inputs') if inputs is None else inputs
    mpris = players() if mpris is None else mpris
    names = {s['index']: s['name'] for s in sinks}
    rows = []
    for stream in inputs:
        props = stream.get('properties', {})
        app = str(props.get('application.name', '') or props.get('application.process.binary', '') or 'Bilinmeyen')
        if not user_stream(stream) or app.lower() in SYSTEM_APPS:
            continue
        key = app.lower().split()[0]
        player = next((p for p in mpris if p['player'].lower().split('.')[0] == key), None)
        corked = bool(stream.get('corked'))
        if player and (player['title'] or player['artist']):
            title = ' — '.join(x for x in (player['artist'], player['title']) if x)
        else:
            title = str(props.get('media.name', ''))
        if player and player['status']:
            state = {'Playing': 'Çalıyor', 'Paused': 'Duraklatıldı', 'Stopped': 'Durdu'}.get(player['status'], player['status'])
        else:
            state = 'Duraklatıldı' if corked else 'Çalıyor'
        if stream.get('mute'):
            state += ' • sessiz'
        sink = names.get(stream.get('sink'))
        label, on_desk = route_label(sink, desk_input, left, right)
        warning = bool(active and not on_desk and not corked)
        shown = 'Desk Stereo oynatıcı' if app.lower() == 'desk stereo local player' else (app[:1].upper() + app[1:] if app.islower() else app)
        rows.append({'index': stream.get('index'), 'app': shown,
                     'title': title[:120], 'state': state, 'route': label, 'sink': sink or '', 'on_desk': on_desk, 'warning': warning})
    rows.sort(key=lambda r: (r['state'] != 'Çalıyor', r['app'].lower()))
    return rows
