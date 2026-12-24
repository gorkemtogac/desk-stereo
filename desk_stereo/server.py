"""Ses sunucusu geçişi: PulseAudio 15.99.1 <-> PipeWire (pipewire-pulse).

Yalnız kullanıcı düzeyinde çalışır (systemctl --user, ~/.config). sudo gerekmez.

PulseAudio 15.99.1'de module-combine-sink zamanlayıcı hatasıyla çöküyor
(Assertion 'u->time_event == e' failed at module-combine-sink.c:369). Bu yüzden
PulseAudio modunda "combined" çıkışı ~/.config/pulse/default.pa içinde bir null sink ve
her fiziksel çıkış için bir module-loopback ile kurulur; combine-sink hiç yüklenmez.
Başka bir araç (ör. spotify-autoeq) "combined" zaten var olduğunu görünce kendi
combine-sink modülünü yüklemez.
"""
import json
import os
from pathlib import Path
import subprocess
import time

HOME = Path.home()
CONFIG = Path(os.environ.get('XDG_CONFIG_HOME', HOME/'.config'))
PULSE_DEFAULT = CONFIG/'pulse/default.pa'
PW_FLAG = CONFIG/'pipewire/media-session.d/with-pulseaudio'
PW_FLAG_OFF = PW_FLAG.with_name('with-pulseaudio.desk-kapali')
MARK = '# desk-stereo: yönetilen dosya'
PA_UNITS = ['pulseaudio.socket', 'pulseaudio.service']
PW_UNITS = ['pipewire-pulse.socket', 'pipewire-pulse.service']
LEFT = 'alsa_output.pci-0000_00_1f.3.analog-stereo'
RIGHT = 'alsa_output.pci-0000_01_00.1.hdmi-stereo'


def default_pa(left=LEFT, right=RIGHT):
    lines = [MARK, '# Desk Stereo > Sunucu: PulseAudio seçildiğinde yazıldı. Silerseniz sistem varsayılanı kullanılır.',
             '.include /etc/pulse/default.pa', '',
             '# Güvenli "combined": module-combine-sink yerine null sink + iki loopback.',
             '.nofail',
             'load-module module-null-sink sink_name=combined rate=48000 channels=2 channel_map=front-left,front-right '
             'sink_properties=device.description=Combined_safe']
    for target in (right, left):
        lines.append(f'load-module module-loopback source=combined.monitor sink={target} channels=2 '
                     'channel_map=front-left,front-right remix=no latency_msec=60 adjust_time=1 '
                     'source_dont_move=true sink_dont_move=true')
    lines += ['set-default-sink combined', '.fail', '']
    return '\n'.join(lines)


def run(*argv, timeout=20):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env={**os.environ, 'LC_ALL': 'C'})
        return result.returncode, result.stdout.strip() + result.stderr.strip()
    except (OSError, subprocess.SubprocessError) as error:
        return 1, str(error)


def current():
    code, info = run('pactl', 'info', timeout=4)
    if code:
        return 'unavailable'
    return 'pipewire' if 'on PipeWire' in info else 'pulseaudio'


def unit_states():
    states = {}
    for unit in PA_UNITS + PW_UNITS:
        states[unit] = run('systemctl', '--user', 'is-enabled', unit)[1] or 'unknown'
    return states


def status():
    return {'server': current(), 'units': unit_states(), 'pulse_default_pa': PULSE_DEFAULT.exists(),
            'pipewire_owns_alsa': PW_FLAG.exists()}


def _sinks():
    code, out = run('pactl', '-f', 'json', 'list', 'sinks', timeout=4)
    try:
        return {s['name'] for s in json.loads(out)} if not code else set()
    except ValueError:
        return set()


def _wait(target, devices, seconds=15):
    limit = time.monotonic()+seconds
    while time.monotonic() < limit:
        if current() == target and devices <= _sinks():
            return True
        time.sleep(.5)
    return False


def _write_default_pa(left, right):
    if PULSE_DEFAULT.exists() and MARK not in PULSE_DEFAULT.read_text(errors='replace'):
        backup = PULSE_DEFAULT.with_suffix('.pa.desk-yedek')
        if not backup.exists():
            PULSE_DEFAULT.replace(backup)
    PULSE_DEFAULT.parent.mkdir(parents=True, exist_ok=True)
    PULSE_DEFAULT.write_text(default_pa(left, right))


def _apply(target):
    if target == 'pulseaudio':
        run('systemctl', '--user', 'stop', *PW_UNITS)
        run('systemctl', '--user', 'mask', *PW_UNITS)
        if PW_FLAG.exists():
            PW_FLAG.replace(PW_FLAG_OFF)  # PipeWire ALSA kartlarını bıraksın
        run('systemctl', '--user', 'restart', 'pipewire-media-session.service', 'pipewire.service')
        run('systemctl', '--user', 'unmask', *PA_UNITS)
        run('systemctl', '--user', 'start', *PA_UNITS)
    else:
        run('systemctl', '--user', 'stop', *PA_UNITS)
        run('systemctl', '--user', 'mask', *PA_UNITS)
        if PW_FLAG_OFF.exists() and not PW_FLAG.exists():
            PW_FLAG_OFF.replace(PW_FLAG)
        elif not PW_FLAG.exists():
            PW_FLAG.parent.mkdir(parents=True, exist_ok=True)
            PW_FLAG.touch()
        run('systemctl', '--user', 'unmask', *PW_UNITS)
        run('systemctl', '--user', 'restart', 'pipewire.service', 'pipewire-media-session.service')
        run('systemctl', '--user', 'start', *PW_UNITS)


def switch(target, left=LEFT, right=RIGHT, log=print):
    """Sunucuyu değiştirir. Başarısızsa önceki sunucuya geri döner ve RuntimeError verir."""
    if target not in ('pulseaudio', 'pipewire'):
        raise ValueError('Server must be "pulseaudio" or "pipewire".')
    before = current()
    if before == target:
        return f'{target} is already running.'
    if target == 'pulseaudio':
        _write_default_pa(left, right)
    log(f'Switching from {before} to {target}. Audio will pause for a few seconds.')
    _apply(target)
    devices = {left, right} | ({'combined'} if target == 'pulseaudio' else set())
    if _wait(target, devices):
        run('systemctl', '--user', 'try-restart', 'spotify-autoeq.service')
        return f'{target} is running. Laptop, HDMI and combined outputs are ready.'
    found = sorted(_sinks())
    log(f'{target} started without the expected outputs ({found}). Restoring {before}.')
    _apply(before if before in ('pulseaudio', 'pipewire') else 'pipewire')
    _wait(before, set(), 15)
    raise RuntimeError(f'Could not start {target}. Restored {before}. Outputs found: {found}')
