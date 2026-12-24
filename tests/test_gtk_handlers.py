"""GTK işleyicilerinin mantığı, pencere açmadan (sahte mikser).

Bu testler 22.11.2026'da kullanıcının bulduğu üç hatayı korur: SOLO/SESSİZ ve sürükleme
mix()'e adlandırılmış argüman gönderiyordu (TypeError, sessizce yutuluyordu); geri sarma
hiç tetiklenmeyen bir 'bırakıldı' dinleyicisine bağlıydı; sahnede ön/arka tersti.
"""
import types
import unittest

try:
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from desk_stereo import gtk_ui
except (ImportError, ValueError):
    gtk_ui = None


class FakeMixer:
    def __init__(self):
        self.calls = []
        self.paused = True
        self.tracks = {n: {'pan': 0., 'gain': 1., 'mute': False, 'solo': False} for n, _ in (gtk_ui.TRACKS if gtk_ui else [])}

    def set_track(self, name, **controls):
        self.calls.append(('set_track', name, controls))
        self.tracks[name].update(controls)

    def seek(self, seconds):
        self.calls.append(('seek', seconds))

    def pause(self, paused=True):
        self.paused = paused

    def status(self):
        return {'paused': self.paused, 'duration': 283.3, 'tracks': self.tracks}


class Label:
    def __init__(self):
        self.text = ''

    def set_label(self, text):
        self.text = text

    set_text = set_label


@unittest.skipIf(gtk_ui is None, 'GTK4/libadwaita unavailable')
class HandlerTests(unittest.TestCase):
    def window(self):
        mixer = FakeMixer()
        errors = []
        w = types.SimpleNamespace(engine=types.SimpleNamespace(mixer=mixer), syncing=False, touched={},
                                  stage=types.SimpleNamespace(queue_draw=lambda: None, get_width=lambda: 900,
                                                              get_height=lambda: 700),
                                  show_error=errors.append, play_button=Label(), job_text=Label(), drag=None)
        for name in ('mix', 'on_track_toggle', 'on_seek', 'toggle_play', 'stage_geometry', 'mark_position',
                     'stage_drag_begin', 'stage_drag_update', 'stage_drag_end'):
            setattr(w, name, getattr(gtk_ui.MasaWindow, name).__get__(w))
        return w, mixer, errors

    def test_solo_and_mute_reach_mixer(self):
        w, mixer, errors = self.window()
        button = types.SimpleNamespace(get_active=lambda: True)
        w.on_track_toggle(button, 'drums', 'solo')
        w.on_track_toggle(button, 'vocals', 'mute')
        self.assertEqual(errors, [])
        self.assertTrue(mixer.tracks['drums']['solo'])
        self.assertTrue(mixer.tracks['vocals']['mute'])

    def test_seek_uses_change_value_and_clamps(self):
        w, mixer, _ = self.window()
        self.assertFalse(w.on_seek(None, None, 120.0))
        w.on_seek(None, None, 999.0)
        self.assertEqual(mixer.calls[0], ('seek', 120.0))
        self.assertLess(mixer.calls[1][1], 283.3)

    def test_play_label_changes_immediately(self):
        w, mixer, _ = self.window()
        w.toggle_play()
        self.assertFalse(mixer.paused)
        self.assertEqual(w.play_button.text, 'Pause')
        w.toggle_play()
        self.assertTrue(mixer.paused)
        self.assertEqual(w.play_button.text, 'Play')

    def test_drag_grabs_the_right_mark_and_front_is_louder(self):
        w, mixer, errors = self.window()
        names = [n for n, _ in gtk_ui.TRACKS]
        x, y = w.mark_position(mixer.tracks['other'], 900, 700, names.index('other'))
        w.stage_drag_begin(None, x, y)
        self.assertEqual(w.drag[0], 'other')       # üst üste binen bantlardan doğrusu tutulur
        w.stage_drag_update(None, -300, 100)          # sola ve öne (aşağı)
        w.stage_drag_end()
        self.assertEqual(errors, [])
        self.assertLess(mixer.tracks['other']['pan'], -0.5)
        self.assertGreater(mixer.tracks['other']['gain'], 1.0)   # sahne önü yüksek
        top = w.mark_position({'pan': 0, 'gain': 0}, 900, 700)[1]
        bottom = w.mark_position({'pan': 0, 'gain': 1.5}, 900, 700)[1]
        self.assertLess(top, bottom)                  # sessiz üstte (ARKA), yüksek altta (ÖN)


if __name__ == '__main__':
    unittest.main()
