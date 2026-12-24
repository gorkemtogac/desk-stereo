"""Şarkıya göre EQ: çalan şarkının türünü bulup tür profilini Desk Stereo DSP'sinde uygular.

Kullanıcının spotify-autoeq kurulumunu kütüphane olarak kullanır:
  - GenreResolver: iTunes / Deezer / MusicBrainz, ortak önbellek (~/.cache/spotify-autoeq/genres.sqlite3)
  - PresetMapper: tür -> profil adı, config.yaml içindeki elle kurallar dahil
  - builtin_profiles: 10 bantlık eğriler (31 Hz–16 kHz, Q 1.41)
PulseEffects kullanılmaz; eğri DSP'de tepe filtreleri olarak uygulanır, ön kazanç birleşik eğrinin
gerçek tepe değerinden hesaplanır (kırpılmaz, Flat'te ses kısılmaz).

Spotify reklamlarında EQ değişmez; podcast bölümleri Podcast profilini alır (spotify-autoeq ile aynı).
Ağ araması bu iş parçacığında yapılır; motoru ve arayüzü bekletmez.
"""
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .dsp import peaking

SOURCE = Path.home() / '.local/share/spotify-autoeq-source/src'
PLAYERS = ('spotify', 'firefox')
DEBOUNCE = 1.5
POLL = 1.5


class Library:
    """spotify-autoeq bileşenleri. Yoksa ImportError verir; Desk Stereo onsuz çalışır."""
    def __init__(self, source=SOURCE):
        if str(source) not in sys.path:
            sys.path.insert(0, str(source))
        from spotify_autoeq.apps.autoeq.config import load_config
        from spotify_autoeq.apps.autoeq.runtime import build_mapper, build_resolver
        from spotify_autoeq.modules.eq_controller import BAND_FREQUENCIES_HZ, builtin_profiles
        from spotify_autoeq.modules.eq_controller.pulseeffects import BAND_Q
        config = load_config()
        self.mapper = build_mapper(config)
        self.resolver = build_resolver(config)
        self.profiles = {name: p.gains_db for name, p in builtin_profiles().items()}
        self.frequencies = tuple(BAND_FREQUENCIES_HZ)
        self.q = float(BAND_Q)

    def profile_for(self, artist, title, kind):
        if kind == 'episode':
            return self.mapper.podcast_profile, (), 'podcast bölümü', False
        rule = self.mapper.override_for(artist, title)
        if rule:
            return rule, (), 'elle kural', False
        resolution = self.resolver.resolve_detailed(artist, title)
        return self.mapper.map_genres(resolution.genres), resolution.genres, resolution.source, resolution.cached


def profile_bands(gains, frequencies, q):
    """Grafik EQ eğrisini DSP tepe filtrelerine çevirir (0 dB bantlar atlanır)."""
    return [{'frequency': float(f), 'gain_db': round(float(g), 2), 'q': q}
            for f, g in zip(frequencies, gains) if abs(float(g)) > 0.01]


def preamp_for(bands, rate=48000):
    """Birleşik eğrinin gerçek tepe noktası kadar ön zayıflatma (dB, <= 0)."""
    if not bands:
        return 0.0
    freqs = np.geomspace(20, 20000, 400)
    z = np.exp(-1j * 2 * np.pi * freqs / rate)
    total = np.zeros(len(freqs))
    for band in bands:
        b, a = peaking(rate, band['frequency'], band['gain_db'], band['q'])
        total += 20 * np.log10(np.abs((b[0] + b[1] * z + b[2] * z ** 2) / (a[0] + a[1] * z + a[2] * z ** 2)))
    return round(-max(0.0, float(total.max())), 2)


def read_players():
    """playerctl'den (çalar, durum, sanatçı, başlık, tür) listesi; playerctl yoksa boş."""
    if not shutil.which('playerctl'):
        return []
    try:
        out = subprocess.run(['playerctl', '-a', 'metadata', '--format',
                              '{{playerName}}\t{{status}}\t{{artist}}\t{{title}}\t{{mpris:trackid}}'],
                             capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) == 5:
            player, status, artist, title, trackid = (x.strip() for x in parts)
            kind = 'ad' if ':ad:' in trackid else 'episode' if ':episode:' in trackid else 'track'
            rows.append({'player': player.split('.')[0].lower(), 'status': status, 'artist': artist,
                         'title': title, 'kind': kind})
    return rows


class SongEQ:
    def __init__(self, apply, library_factory=Library, reader=read_players, clock=time.monotonic,
                 sleep=None):
        self.apply = apply
        self.library_factory = library_factory
        self.reader = reader
        self.clock = clock
        self.stop_event = threading.Event()
        self.sleep = sleep
        self.generation = 0     # her kapatmada artar; eski aramaların sonucu atılır
        self.thread = None
        self.library = None
        self.lock = threading.Lock()
        self._status = {'enabled': False, 'available': None, 'player': '', 'artist': '', 'title': '',
                        'genres': [], 'source': '', 'cached': False, 'profile': '', 'preamp_db': 0.0,
                        'message': 'Şarkıya göre EQ kapalı.'}
        self.current = None
        self.pending = None

    def status(self):
        with self.lock:
            return dict(self._status, genres=list(self._status['genres']))

    def _set(self, **values):
        with self.lock:
            self._status.update(values)

    def start(self):
        """İzleyiciyi başlatır; zaten çalışıyorsa da başarılı sayılır. Kütüphane yoksa False."""
        if self.thread and self.thread.is_alive():
            return True
        if self.library is None:
            try:
                self.library = self.library_factory()
                self._set(available=True)
            except Exception as error:  # spotify-autoeq yok ya da yapılandırması bozuk
                self._set(available=False, enabled=False,
                          message=f'spotify-autoeq kütüphanesi yüklenemedi: {error}')
                return False
        self.stop_event = threading.Event()   # eski iş parçacığı kendi (kurulu) olayını görür
        self.current = None
        self._set(enabled=True, message='Çalan şarkı bekleniyor…')
        self.thread = threading.Thread(target=self._loop, args=(self.stop_event,), daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.stop_event.set()
        self.generation += 1
        if self.thread:
            self.thread.join(3)
        self.thread = None
        self.current = None
        self._set(enabled=False, message='Şarkıya göre EQ kapalı.')

    def pick(self, rows):
        """Önce çalan Spotify, sonra çalan diğer çalar."""
        playing = [r for r in rows if r['status'] == 'Playing' and (r['artist'] or r['title'])]
        playing.sort(key=lambda r: PLAYERS.index(r['player']) if r['player'] in PLAYERS else len(PLAYERS))
        return playing[0] if playing else None

    def step(self):
        """Bir yoklama adımı (testler doğrudan çağırır)."""
        generation = self.generation
        row = self.pick(self.reader())
        if row is None:
            return None
        key = (row['player'], row['artist'], row['title'], row['kind'])
        if key == self.current:
            return None
        if row['kind'] == 'ad':
            self._set(player=row['player'], artist='', title='Reklam', message='Reklam: EQ değiştirilmedi.')
            return None
        now = self.clock()
        if self.pending is None or self.pending[0] != key:
            self.pending = (key, now)
            return None
        if now - self.pending[1] < DEBOUNCE:
            return None
        self.pending = None
        self.current = key
        self._set(player=row['player'], artist=row['artist'], title=row['title'],
                  message='Tür aranıyor…')
        try:
            profile, genres, source, cached = self.library.profile_for(row['artist'], row['title'], row['kind'])
        except Exception as error:
            profile, genres, source, cached = 'Flat', (), f'hata: {error}', False
        if generation != self.generation:     # arama sürerken kapatıldı
            return None
        gains = self.library.profiles.get(profile) or self.library.profiles.get('Flat') or ()
        bands = profile_bands(gains, self.library.frequencies, self.library.q)
        preamp = preamp_for(bands)
        self.apply(profile, bands, preamp)
        genre_text = ', '.join(genres[:3]) if genres else 'tür bulunamadı'
        self._set(profile=profile, genres=list(genres), source=source or 'none', cached=bool(cached),
                  preamp_db=preamp,
                  message=f"{profile} · {genre_text}" + (' (önbellek)' if cached else ''))
        return profile

    def _loop(self, stop_event):
        sleep = self.sleep or stop_event.wait
        while not stop_event.is_set():
            try:
                self.step()
            except Exception as error:
                self._set(message=f'Şarkıya göre EQ hatası: {error}')
            sleep(POLL / 3)
