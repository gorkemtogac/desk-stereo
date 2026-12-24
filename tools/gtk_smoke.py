#!/usr/bin/python3
"""GTK arayüz duman testi: gerçek motor durumu okunur, üç sayfa açılır ve PNG olarak kaydedilir.
Ses yönlendirmesi başlatılmaz. Kullanım: gtk_smoke.py [çıktı-dizini] [--dark]"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib  # noqa: E402
from desk_stereo.engine import Engine  # noqa: E402
from desk_stereo import gtk_ui  # noqa: E402

out = Path(next((a for a in sys.argv[1:] if not a.startswith('--')), '/tmp/desk-gtk'))
out.mkdir(parents=True, exist_ok=True)
dark = '--dark' in sys.argv
engine = Engine()
app = Adw.Application(application_id='tr.masastereo.Smoke', flags=Gio.ApplicationFlags.NON_UNIQUE)
pages = ['sahne', 'sahne-peek', 'enstrumanlar', 'rider', 'rider-eq', 'rider-song', 'sahne-song']
result = {}

def capture(win, name):
    """GTK 4.6 + PyGObject'te render düğümleri Python'a taşınamıyor; X11'den pencere bölgesi alınır."""
    import re, subprocess
    from PIL import ImageGrab
    title = win.get_title()
    subprocess.run(['wmctrl', '-r', title, '-b', 'add,above'], capture_output=True)
    info = subprocess.run(['xwininfo', '-name', title], capture_output=True, text=True).stdout
    get = lambda key: int(re.search(key + r':\s+(-?\d+)', info).group(1))
    x, y, w, h = get('Absolute upper-left X'), get('Absolute upper-left Y'), get('Width'), get('Height')
    path = out / f'{name}{"-dark" if dark else ""}.png'
    ImageGrab.grab((x, y, x + w, y + h), all_screens=True).save(path)
    result[name] = path

def activate(a):
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
    win = gtk_ui.MasaWindow(a, engine)
    win.set_title('Desk Stereo smoke')
    global previous_song
    previous_song = bool(engine.settings.get('song_eq_on'))
    win.set_default_size(1320, 880)
    win.present()
    steps = iter(pages)
    def step():
        name = next(steps, None)
        if name is None:
            engine.set_song_eq(previous_song)
            print('GTK smoke passed:', ', '.join(str(p) for p in result.values()))
            win.closed.set(); engine.close(); a.quit(); return False
        # 'sahne-peek': Miksin içine bak basılıyken yalnız çizim (motor kapalıyken ses değişmez)
        win.set_peek(name == 'sahne-peek')  # düğmenin kendi yolu: basılı hal de görüntüye girer
        win.stack.set_visible_child_name(name.split('-')[0])
        win.plot.queue_draw()
        scroller = win.stack.get_child_by_name('rider')
        if name == 'rider-eq':
            scroller.get_vadjustment().set_value(560)
        if name == 'rider-song':
            # Şarkıya göre EQ açık hali; test sonunda eski ayar geri gelir.
            engine.set_song_eq(True)
            y = win.song_message.translate_coordinates(scroller.get_child(), 0, 0)[-1]
            scroller.get_vadjustment().set_value(max(0, y - 40))
        if name == 'sahne-song':
            win.stack.set_visible_child_name('sahne')
        GLib.timeout_add(900, lambda: (capture(win, name), GLib.timeout_add(100, step))[0] and False)
        return False
    GLib.timeout_add(2500, step)

app.connect('activate', activate)
app.run([])
