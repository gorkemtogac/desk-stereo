"""Şu an çalanlar: akış + MPRIS eşleştirme ve yol etiketleri (sahte sunucu verisi)."""
import unittest
from desk_stereo import nowplaying
from desk_stereo.routing import LEFT, RIGHT

SINKS = [{'index': 1, 'name': LEFT}, {'index': 2, 'name': RIGHT}, {'index': 3, 'name': 'combined'},
         {'index': 4, 'name': 'desk_input_abc'}]


def stream(index, app, sink, corked=False, media='', **extra):
    return {'index': index, 'client': 7, 'sink': sink, 'corked': corked, 'mute': False,
            'properties': {'application.name': app, 'media.name': media, **extra}}


class NowPlayingTests(unittest.TestCase):
    def rows(self, inputs, mpris, active=True):
        return nowplaying.collect('desk_input_abc', active, sinks=SINKS, inputs=inputs, mpris=mpris)

    def test_spotify_title_from_mpris_and_desk_route(self):
        rows = self.rows([stream(5, 'spotify', 4, media='Spotify')],
                         [{'player': 'spotify', 'status': 'Playing', 'artist': 'Sanatçı', 'title': 'Şarkı'}])
        self.assertEqual(rows[0]['title'], 'Sanatçı — Şarkı')
        self.assertEqual(rows[0]['state'], 'Çalıyor')
        self.assertTrue(rows[0]['on_desk'])
        self.assertFalse(rows[0]['warning'])

    def test_stream_pulled_to_combined_is_flagged(self):
        rows = self.rows([stream(5, 'spotify', 3)], [{'player': 'spotify', 'status': 'Playing', 'artist': 'A', 'title': 'B'}])
        self.assertTrue(rows[0]['warning'])
        self.assertIn('combined', rows[0]['route'])

    def test_no_warning_when_desk_not_active_or_paused(self):
        self.assertFalse(self.rows([stream(5, 'spotify', 3)], [], active=False)[0]['warning'])
        self.assertFalse(self.rows([stream(5, 'Firefox', 3, corked=True)], [])[0]['warning'])

    def test_firefox_instance_matched_and_system_sounds_hidden(self):
        rows = self.rows([stream(6, 'Firefox', 1, media='Video - YouTube'), stream(7, 'libcanberra', 3),
                          stream(8, 'speech-dispatcher-dummy', 3), stream(9, 'Desk Stereo', 4)],
                         [{'player': 'firefox.instance_1_113', 'status': 'Paused', 'artist': 'Kanal', 'title': 'Video'}])
        self.assertEqual([r['app'] for r in rows], ['Firefox'])
        self.assertEqual(rows[0]['title'], 'Kanal — Video')
        self.assertEqual(rows[0]['state'], 'Duraklatıldı')
        self.assertEqual(rows[0]['route'], 'Yalnız laptop')

    def test_falls_back_to_media_name_without_mpris(self):
        rows = self.rows([stream(5, 'mpv', 2, media='film.mkv')], [])
        self.assertEqual(rows[0]['title'], 'film.mkv')
        self.assertEqual(rows[0]['route'], 'Yalnız monitör')


if __name__ == '__main__':
    unittest.main()
