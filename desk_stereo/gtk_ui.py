"""Desk Stereo • GTK4 + libadwaita arayüzü.

Görsel dünya: masa bir sahne, pencere onun teknik rider'ı. Üstten sahne planı, kablolar,
giriş listesi; konumlar gaffer bandıyla (koyu temada fosforlu bant) işaretlenir.

Motorla konuşan her şey arka planda çalışır: durum 0,75 sn'de bir ayrı iş parçacığında okunur,
ayar değişiklikleri tek bir sırada birleştirilerek gönderilir. Pencere yalnız çizer.
"""
import json
import math
import queue
import threading
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

PROFILES = [('desk', 'Desk Stereo'), ('combined', 'Eski combined'), ('laptop', 'Laptop stereo')]
TRACKS = [('vocals', 'Vokal'), ('drums', 'Davul'), ('bass', 'Bas'), ('other', 'Diğer')]
BASS = [('', 'Kapalı'), ('left', 'Laptopa'), ('right', 'Monitöre')]
STATE_WORDS = {'RUNNING': 'Ses alıyor', 'IDLE': 'Hazır', 'SUSPENDED': 'Bekliyor'}

PALETTE = {
    False: dict(bg='#f4f3ee', paper='#faf9f5', ink='#1c1c1a', ink2='#5a5952', hair='#cfcdc3', desk='#eae8df',
                cable='#2a62c9', tape='#e0a000', tape_ink='#1c1c1a', warn='#c8372d', head='#ecebe4', on_fill='#ffffff'),
    True: dict(bg='#161615', paper='#1c1c1a', ink='#ecebe4', ink2='#a6a59c', hair='#3b3b37', desk='#22221f',
               cable='#74a0f2', tape='#d4ee5e', tape_ink='#161615', warn='#ff6b5c', head='#1f1f1d', on_fill='#161615'),
}


def tr_upper(s):
    """Türkçe büyük harf: i → İ, ı → I (str.upper 'i'yi 'I' yapar). ' · ' sonrası birim olduğu gibi kalır (dB, Hz, ms)."""
    head, sep, unit = s.partition(' · ')
    return head.replace('i', 'İ').replace('ı', 'I').upper() + sep + unit


def rgb(hex_color, alpha=1.0):
    h = hex_color.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (alpha,)


def css(p):
    return f"""
@define-color window_bg_color {p['bg']};
@define-color window_fg_color {p['ink']};
@define-color view_bg_color {p['paper']};
@define-color view_fg_color {p['ink']};
@define-color headerbar_bg_color {p['head']};
@define-color headerbar_fg_color {p['ink']};
@define-color headerbar_border_color {p['hair']};
@define-color popover_bg_color {p['paper']};
@define-color popover_fg_color {p['ink']};
@define-color card_bg_color {p['paper']};
@define-color accent_bg_color {p['cable']};
@define-color accent_color {p['cable']};
@define-color accent_fg_color {p['on_fill']};
@define-color destructive_bg_color {p['warn']};
@define-color destructive_color {p['warn']};
@define-color borders {p['hair']};
@define-color tape {p['tape']};
@define-color tape_ink {p['tape_ink']};
@define-color ink2 {p['ink2']};
@define-color hair {p['hair']};
@define-color warn {p['warn']};
@define-color cable {p['cable']};

window, .main {{ font-family: "Ubuntu"; font-size: 10.5pt; }}
.plan-heading {{ font-family: "Ubuntu"; font-weight: 700; font-size: 15pt; letter-spacing: -0.01em; }}
.section-heading {{ font-family: "Ubuntu"; font-weight: 700; font-size: 13pt; }}
.caps {{ font-family: "Ubuntu Condensed"; font-size: 10pt; letter-spacing: 0.06em; color: @ink2; }}
.mono {{ font-family: "Ubuntu Mono"; font-size: 11pt; font-feature-settings: "tnum"; }}
.dim {{ color: @ink2; }}
.warn-text {{ color: @warn; }}
.hairline {{ background: @hair; min-height: 1px; min-width: 1px; }}
.strip {{ padding: 10px 18px; border-bottom: 1px solid @hair; }}
.bottom-strip {{ padding: 12px 18px; border-top: 1px solid @hair; }}

/* Gaffer bant: konumlar ve testler. Dolu = seçili/basılı, boş = mürekkep çerçeve. */
button.tape {{
  font-family: "Ubuntu Condensed"; font-size: 10.5pt; letter-spacing: 0.06em;
  background: transparent; color: @window_fg_color; border: 1px solid @window_fg_color;
  border-radius: 3px; padding: 5px 12px; min-height: 0; box-shadow: none;
}}
button.tape:hover {{ background: alpha(@tape, 0.25); }}
button.tape, button.peek, button.ink, button.outline {{
  transition: background-color 200ms ease-out, color 200ms ease-out, border-color 200ms ease-out;
}}
button.tape:active, button.tape:checked {{ background: @tape; color: @tape_ink; border-color: @tape; }}
button.tape:disabled {{ opacity: 0.45; }}
button.ink {{
  background: @window_fg_color; color: @window_bg_color; border-radius: 4px; border: none;
  padding: 7px 16px; font-weight: 700; box-shadow: none;
}}
button.ink:hover {{ background: alpha(@window_fg_color, 0.86); }}
button.ink:disabled {{ opacity: 0.4; }}
button.outline {{
  background: transparent; border: 1px solid @hair; border-radius: 4px; padding: 7px 14px; box-shadow: none;
}}
button.outline:hover {{ border-color: @window_fg_color; }}
button.outline:disabled {{ opacity: 0.4; }}
button.peek {{
  background: @window_fg_color; color: @window_bg_color; border-radius: 6px; border: none; box-shadow: none;
  padding: 10px 22px; min-width: 240px;
}}
button.peek.listening {{ background: @tape; color: @tape_ink; }}
button.peek .peek-title {{ font-family: "Ubuntu"; font-weight: 700; font-size: 12.5pt; }}
button.peek .peek-sub {{ font-family: "Ubuntu"; font-size: 9.5pt; opacity: 0.8; }}
.channel {{
  font-family: "Ubuntu Condensed"; font-size: 11pt; background: @tape; color: @tape_ink;
  border-radius: 3px; padding: 1px 7px; min-width: 14px;
}}
.channel.warn {{ background: @warn; color: {p['on_fill']}; }}
.inputlist {{ background: @view_bg_color; border-left: 1px solid @hair; }}
.inrow {{ padding: 10px 18px; border-bottom: 1px solid @hair; }}
scale trough {{ background: @hair; min-height: 4px; border-radius: 2px; }}
scale highlight {{ background: @window_fg_color; border-radius: 2px; }}
scale slider {{ background: @tape; border: 1px solid @tape_ink; border-radius: 3px; min-width: 14px; min-height: 18px; box-shadow: none; }}
scale marks, scale mark {{ color: @ink2; font-family: "Ubuntu Condensed"; font-size: 9pt; }}
progressbar trough {{ background: @hair; min-height: 4px; }}
progressbar progress {{ background: @cable; min-height: 4px; }}
/* Sayı alanları rider tablosundaki yazılı değerler gibi: dolgu yok, alt çizgi, mono değer. */
spinbutton {{ background: transparent; border: none; border-bottom: 1px solid @hair; border-radius: 0; box-shadow: none; }}
spinbutton:focus-within {{ border-bottom-color: @cable; }}
spinbutton text {{ font-family: "Ubuntu Mono"; font-size: 11pt; background: transparent; }}
spinbutton button {{ background: transparent; border: none; box-shadow: none; color: @ink2; min-width: 22px; padding: 0 4px; }}
spinbutton button:hover {{ color: @window_fg_color; }}
dropdown > button {{ background: transparent; border: 1px solid @hair; border-radius: 4px; box-shadow: none; }}
entry {{ background: transparent; border: none; border-bottom: 1px solid @hair; border-radius: 0; box-shadow: none; }}
.inhead {{ padding: 6px 18px; border-bottom: 1px solid @window_fg_color; }}
.inrow.empty {{ min-height: 34px; padding-top: 6px; padding-bottom: 6px; }}
.ruled {{ border-top: 1px solid @hair; padding-top: 8px; padding-bottom: 8px; }}
dropdown.device label {{ font-family: "Ubuntu Mono"; font-weight: normal; font-size: 10.5pt; }}
.title-text {{ font-family: "Ubuntu"; font-weight: 700; font-size: 11.5pt; }}
textview.diag {{ font-family: "Ubuntu Mono"; font-size: 9.5pt; }}
*:focus-visible {{ outline: 2px solid @cable; outline-offset: 2px; }}
selection {{ background: alpha(@cable, 0.3); color: @window_fg_color; }}
"""


# ---------- Cairo yardımcıları -------------------------------------------------------------
def set_color(cr, hex_color, alpha=1.0):
    cr.set_source_rgba(*rgb(hex_color, alpha))


def text(cr, s, x, y, size=10, color='#000000', family='Ubuntu', bold=False, align='left', max_width=None, alpha=1.0,
         wrap=False, knockout=None, middle=False):
    layout = PangoCairo.create_layout(cr)
    # Virgül şart: 'Ubuntu Condensed 11' aileyi 'Ubuntu' + dar genişlik sanır ve normal Ubuntu'ya düşer.
    desc = Pango.FontDescription.from_string(f'{family}, {size}')
    if bold:
        desc.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(desc)
    layout.set_text(s, -1)
    if max_width:
        layout.set_width(int(max_width * Pango.SCALE))
        if wrap:
            layout.set_wrap(Pango.WrapMode.WORD)
            layout.set_alignment(Pango.Alignment.CENTER if align == 'center' else Pango.Alignment.LEFT)
        else:
            layout.set_ellipsize(Pango.EllipsizeMode.MIDDLE if middle else Pango.EllipsizeMode.END)
    _, logical = layout.get_pixel_extents()
    width = logical.width
    if wrap and max_width and align == 'center':
        x -= max_width / 2
    elif align == 'center':
        x -= width / 2
    elif align == 'right':
        x -= width
    if knockout:
        set_color(cr, knockout)
        cr.rectangle(x - 3, y, width + 6, logical.height)
        cr.fill()
    set_color(cr, color, alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    return width, logical.height


def tape_mark(cr, x, y, label, p, w=None, lifted=False, warn=False, ghost=False):
    """Gaffer bant parçası: hafif eğik kenarlı dikdörtgen, üzerinde yoğun büyük harf."""
    layout_w = w or max(46, 9 * len(label) + 18)
    h = 22
    if lifted:
        cr.save()
        for spread, alpha in ((7, .04), (5, .06), (3, .08), (1.5, .1)):
            set_color(cr, '#000000', alpha)
            cr.rectangle(x - layout_w / 2 - spread, y - h / 2 + 3 - spread, layout_w + 2 * spread, h + 2 * spread)
            cr.fill()
        cr.restore()
    cr.save()
    cr.move_to(x - layout_w / 2, y - h / 2)
    cr.line_to(x + layout_w / 2 - 2, y - h / 2 + 1)
    cr.line_to(x + layout_w / 2, y + h / 2)
    cr.line_to(x - layout_w / 2 + 2, y + h / 2 - 1)
    cr.close_path()
    if ghost:
        set_color(cr, p['ink2'])
        cr.set_line_width(1)
        cr.set_dash([3, 3])
        cr.stroke()
        cr.set_dash([])
        color = p['ink2']
    else:
        set_color(cr, p['warn'] if warn else p['tape'])
        cr.fill()
        color = p['on_fill'] if warn else p['tape_ink']
    cr.restore()
    text(cr, label, x, y - 8, 9.5, color, family='Ubuntu Condensed', align='center')
    return layout_w, h


class Executor:
    """Tek sıralı arka plan işçisi. Ayar güncellemeleri birleştirilir (sürükleme sırasında kuyruk şişmez)."""
    def __init__(self, on_error):
        self.jobs = queue.Queue()
        self.on_error = on_error
        self.pending = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def submit(self, fn, *args):
        self.jobs.put((fn, args))

    def update(self, engine, values):
        with self.lock:
            fresh = not self.pending
            for key, value in values.items():
                if isinstance(value, dict) and isinstance(self.pending.get(key), dict):
                    self.pending[key].update(value)
                else:
                    self.pending[key] = value
        if fresh:
            self.jobs.put((self._flush, (engine,)))

    def _flush(self, engine):
        with self.lock:
            values, self.pending = self.pending, {}
        if values:
            engine.update(values)

    def _run(self):
        while True:
            fn, args = self.jobs.get()
            try:
                fn(*args)
            except Exception as error:  # motor hataları kullanıcıya Türkçe iletilir
                GLib.idle_add(self.on_error, str(error))


class MasaWindow(Adw.ApplicationWindow):
    def __init__(self, app, engine):
        super().__init__(application=app, title='Desk Stereo')
        self.engine = engine
        self.state = {}
        self.syncing = False
        self.touched = {}
        self.closed = threading.Event()
        self.dark = Adw.StyleManager.get_default().get_dark()
        self.p = PALETTE[self.dark]
        self.exec = Executor(self.show_error)
        self.flow = 0.0
        self.drag = None
        self.peeking = False
        self.file_dialog = None
        self.set_default_size(1320, 880)
        self.set_size_request(1040, 720)

        # Tutarlı tek renkli simgeler: sistem teması (Mint-X) bazılarını renkli sürümle değiştiriyor.
        Gtk.Settings.get_default().set_property('gtk-icon-theme-name', 'Adwaita')
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.apply_theme()
        Adw.StyleManager.get_default().connect('notify::dark', self.on_theme)

        self.toasts = Adw.ToastOverlay()
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.toasts.set_child(root)
        self.set_content(self.toasts)

        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcherTitle(title='Desk Stereo')
        switcher.set_stack(self.stack)
        header.set_title_widget(switcher)
        title = self.label('Desk Stereo', 'title-text')
        title.set_margin_start(6)
        header.pack_start(title)
        header.pack_end(self.build_server_menu())
        root.append(header)
        root.append(self.build_strip())
        root.append(self.stack)
        self.stack.set_vexpand(True)
        self.stack.add_titled(self.build_stage_page(), 'sahne', 'Sahne').set_icon_name('audio-speakers-symbolic')
        self.stack.add_titled(self.build_stems_page(), 'enstrumanlar', 'Enstrümanlar').set_icon_name('audio-x-generic-symbolic')
        self.stack.add_titled(self.build_rider_page(), 'rider', 'Teknik rider').set_icon_name('document-properties-symbolic')

        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self.on_key, True)
        keys.connect('key-released', self.on_key, False)
        self.add_controller(keys)
        self.connect('notify::is-active', self.on_active)
        self.connect('close-request', self.on_close)
        self.plot.add_tick_callback(self.on_tick)
        threading.Thread(target=self.poll_loop, daemon=True).start()

    # ---------- tema ----------
    def apply_theme(self):
        self.p = PALETTE[self.dark]
        self.provider.load_from_data(css(self.p).encode())

    def on_theme(self, manager, _param):
        self.dark = manager.get_dark()
        self.apply_theme()
        for area in (getattr(self, 'plot', None), getattr(self, 'stage', None)):
            if area:
                area.queue_draw()

    # ---------- kısa yollar ----------
    def call(self, fn, *args):
        self.exec.submit(fn, *args)

    def update(self, values, key=None):
        if self.syncing:
            return
        if key:
            self.touched[key] = time.monotonic()
        self.exec.update(self.engine, values)

    def recently(self, key, seconds=1.5):
        return time.monotonic() - self.touched.get(key, 0) < seconds

    def show_error(self, message):
        self.status.set_text(message)
        self.status.add_css_class('warn-text')
        self.error_until = time.monotonic() + 8
        toast = Adw.Toast.new(message)
        toast.set_timeout(8)
        self.toasts.add_toast(toast)
        return False

    def label(self, s, *classes, xalign=0, wrap=False, ellipsize=False):
        if 'caps' in classes:
            s = tr_upper(s)
        lab = Gtk.Label(label=s, xalign=xalign)
        for c in classes:
            if c:
                lab.add_css_class(c)
        if wrap:
            lab.set_wrap(True)
            lab.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if ellipsize:
            lab.set_ellipsize(Pango.EllipsizeMode.END)
        return lab

    def button(self, s, cls, handler, *args):
        b = Gtk.Button(label=s)
        b.add_css_class(cls)
        b.connect('clicked', lambda _b: handler(*args))
        return b

    # ---------- üst şerit ----------
    def build_server_menu(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        self.server_detail = self.label('Ses sunucusu okunuyor…', 'dim', wrap=True)
        self.server_detail.set_max_width_chars(34)
        box.append(self.label('Ses sunucusu', 'section-heading'))
        box.append(self.server_detail)
        for target, title in (('pulseaudio', 'PulseAudio’ya geç'), ('pipewire', 'PipeWire’a geç')):
            box.append(self.button(title, 'outline', self.confirm_server, target))
        box.append(Gtk.Separator())
        box.append(self.button('Tanılama raporu', 'outline', lambda: self.stack.set_visible_child_name('rider') or self.diag_expander.set_expanded(True)))
        popover = Gtk.Popover()
        popover.set_child(box)
        self.server_button = Gtk.MenuButton(label='Sunucu')
        self.server_button.set_popover(popover)
        self.server_button.add_css_class('flat')
        return self.server_button

    def build_strip(self):
        strip = Gtk.Box(spacing=10)
        strip.add_css_class('strip')
        self.profile_buttons = {}
        group = None
        for code, title in PROFILES:
            t = Gtk.ToggleButton(label=title.upper())
            t.add_css_class('tape')
            if group:
                t.set_group(group)
            group = group or t
            t.connect('toggled', self.on_profile, code)
            self.profile_buttons[code] = t
            strip.append(t)
        spacer = Gtk.Box()
        spacer.set_size_request(14, 1)
        strip.append(spacer)
        self.start_button = self.button('Başlat', 'ink', self.start)
        strip.append(self.start_button)
        self.status = self.label('Ses motoru okunuyor…', 'dim', ellipsize=True)
        self.status.set_hexpand(True)
        self.status.set_margin_start(10)
        strip.append(self.status)
        # Geri dönüş eylemi diğerlerinden boşlukla ayrı durur.
        self.stop_button = self.button('Durdur ve geri dön', 'outline', self.call, self.engine.stop)
        strip.append(self.stop_button)
        self.error_until = 0
        return strip

    def on_profile(self, button, code):
        if self.syncing or not button.get_active():
            return
        self.touched['profile'] = time.monotonic()
        self.call(self.engine.set_profile, code)

    def start(self):
        left = self.chosen.get('left') or self.state.get('left_device')
        right = self.chosen.get('right') or self.state.get('right_device')
        self.call(self.engine.start, left, right)

    # ---------- Sahne sayfası ----------
    def build_stage_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body = Gtk.Box()
        body.set_vexpand(True)
        page.append(body)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.set_hexpand(True)
        self.plot = Gtk.DrawingArea()
        self.plot.set_vexpand(True)
        self.plot.set_hexpand(True)
        self.plot.set_draw_func(self.draw_plot)
        left.append(self.plot)
        tests = Gtk.Box(spacing=8, margin_start=18, margin_end=18, margin_bottom=12)
        tests.append(self.label('Test sesi', 'caps'))
        for mode, title in (('left', 'SOL'), ('right', 'SAĞ'), ('both', 'İKİSİ'), ('mono', 'MERKEZ MONO')):
            tests.append(self.button(title, 'tape', self.call, self.engine.test, mode))
        spacer = Gtk.Box(hexpand=True)
        tests.append(spacer)
        self.song_note = self.label('', 'dim', ellipsize=True)
        self.song_note.set_max_width_chars(42)
        tests.append(self.song_note)
        self.song_toggles = []
        tests.append(self.song_toggle())
        left.append(tests)
        body.append(left)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        right.add_css_class('inputlist')
        right.set_size_request(560, -1)
        right.set_hexpand(False)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=18, margin_end=18,
                       margin_top=16, margin_bottom=10)
        head.append(self.label('Şu an çalanlar', 'plan-heading'))
        head.append(self.label('Sahneye giren her uygulama bir kanal. Geçtiği yol, sesin hangi çıkıştan çıktığıdır.', 'dim', wrap=True))
        right.append(head)
        columns = Gtk.Grid(column_spacing=12)
        columns.add_css_class('inhead')
        for col, (cap, width, expand) in enumerate(self.INPUT_COLUMNS):
            lab = self.label(cap, 'caps')
            lab.set_size_request(width, -1)
            lab.set_hexpand(expand)
            columns.attach(lab, col, 0, 1, 1)
        right.append(columns)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.inputs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scroller.set_child(self.inputs)
        right.append(scroller)
        self.input_note = self.label('', 'warn-text', wrap=True)
        self.input_note.set_margin_start(18)
        self.input_note.set_margin_end(18)
        self.input_note.set_margin_bottom(12)
        right.append(self.input_note)
        body.append(right)
        self.last_inputs = None

        bottom = Gtk.Box(spacing=24)
        bottom.add_css_class('bottom-strip')
        grid = Gtk.Grid(column_spacing=14, row_spacing=6)
        grid.set_hexpand(True)
        self.master = self.slider(grid, 0, 'Ana seviye', 0, 1, .01, lambda v: self.update({'master': v}, 'master'), [])
        self.width = self.slider(grid, 1, 'Genişlik', 0, 2, .01, lambda v: self.update({'width': v}, 'width'),
                                 [(0, 'MONO'), (1, 'STEREO'), (2, 'GENİŞ')])
        bottom.append(grid)
        meter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        meter.append(self.label('Çıkış', 'caps'))
        self.meter = self.label('tepe 0.000 · pay 0.0 dB', 'mono')
        meter.append(self.meter)
        bottom.append(meter)
        self.peek_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.peek_button.add_css_class('peek')
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.peek_title = self.label('Miksin içine bak', 'peek-title', xalign=.5)
        self.peek_sub = self.label('basılı tut · F8', 'peek-sub', xalign=.5)
        inner.append(self.peek_title)
        inner.append(self.peek_sub)
        self.peek_button.set_child(inner)
        press = Gtk.GestureClick()
        press.connect('pressed', lambda *_: self.set_peek(True))
        press.connect('released', lambda *_: self.set_peek(False))
        press.connect('cancel', lambda *_: self.set_peek(False))
        self.peek_button.add_controller(press)
        bottom.append(self.peek_button)
        page.append(bottom)
        return page

    def hairline(self):
        line = Gtk.Box()
        line.add_css_class('hairline')
        return line

    def slider(self, grid, row, title, low, high, step, on_change, marks):
        grid.attach(self.label(title, 'caps'), 0, row, 1, 1)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        readout = self.label('—', 'mono', xalign=1)
        readout.set_width_chars(6)
        def changed(widget):
            readout.set_text(f'{widget.get_value():.2f}')
            if not self.syncing:
                on_change(widget.get_value())
        scale.connect('value-changed', changed)
        if marks:
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            column.set_hexpand(True)
            column.append(scale)
            ticks = Gtk.Box()
            for i, (_value, name) in enumerate(marks):
                tick = self.label(name, 'caps', xalign=(0, .5, 1)[min(i, 2)] if len(marks) == 3 else 0)
                tick.set_hexpand(True)
                ticks.append(tick)
            column.append(ticks)
            grid.attach(column, 1, row, 1, 1)
        else:
            grid.attach(scale, 1, row, 1, 1)
        grid.attach(readout, 2, row, 1, 1)
        return scale, readout

    def song_toggle(self):
        toggle = Gtk.ToggleButton(label='ŞARKIYA GÖRE EQ')
        toggle.add_css_class('tape')
        toggle.set_tooltip_text('Çalan şarkının türünü bulur, tür profilini iki cihaza uygular.')
        toggle.connect('toggled', self.on_song_toggle)
        self.song_toggles.append(toggle)
        return toggle

    def on_song_toggle(self, button):
        if self.syncing:
            return
        self.touched['song'] = time.monotonic()
        active = button.get_active()
        self.syncing = True
        for other in self.song_toggles:
            other.set_active(active)
        self.syncing = False
        self.call(self.engine.set_song_eq, active)

    def set_peek(self, enabled):
        if enabled == self.peeking:
            return
        self.peeking = enabled
        self.peek_title.set_text('Yan sinyal dinleniyor' if enabled else 'Miksin içine bak')
        self.peek_sub.set_text('S = (L − R) / 2' if enabled else 'basılı tut · F8')
        (self.peek_button.add_css_class if enabled else self.peek_button.remove_css_class)('listening')
        self.exec.update(self.engine, {'peek': enabled})
        self.plot.queue_draw()

    def on_key(self, _controller, keyval, _code, _state, pressed):
        if keyval == Gdk.KEY_F8:
            self.set_peek(pressed)
            return True
        return False

    def on_active(self, *_):
        if not self.is_active():
            self.set_peek(False)

    INPUT_COLUMNS = (('KANAL', 40, False), ('KAYNAK', 78, False), ('ÇALAN', 140, True), ('DURUM', 74, False), ('GEÇTİĞİ YOL', 150, False))

    def render_inputs(self, rows):
        signature = json.dumps(rows, sort_keys=True, default=str)
        if signature == self.last_inputs:
            return
        self.last_inputs = signature
        child = self.inputs.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.inputs.remove(child)
            child = nxt
        def cell(widget, col, row_grid):
            _cap, width, expand = self.INPUT_COLUMNS[col]
            widget.set_size_request(width, -1)
            widget.set_hexpand(expand)
            widget.set_valign(Gtk.Align.START)
            row_grid.attach(widget, col, 0, 1, 1)
        for number, row in enumerate(rows, 1):
            grid = Gtk.Grid(column_spacing=12)
            grid.add_css_class('inrow')
            channel = self.label(str(number), 'channel', xalign=.5)
            if row['warning']:
                channel.add_css_class('warn')
            holder = Gtk.Box()
            channel.set_halign(Gtk.Align.START)
            holder.append(channel)
            cell(holder, 0, grid)
            cell(self.label(row['app'], 'section-heading', ellipsize=True), 1, grid)
            title = self.label(row['title'] or '—', ellipsize=True)
            title.set_tooltip_text(row['title'] or None)
            cell(title, 2, grid)
            state_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            state_box.append(self.label(row['state'], 'dim', wrap=True))
            if row.get('eq'):
                state_box.append(self.label('EQ · ' + row['eq'], 'caps'))
            cell(state_box, 3, grid)
            route = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            short = row['route'].split(' • ')[0]
            line = Gtk.Box(spacing=4)
            if row['warning']:
                icon = Gtk.Image.new_from_icon_name('dialog-warning-symbolic')
                icon.add_css_class('warn-text')
                line.append(icon)
            line.append(self.label(short, 'warn-text' if row['warning'] else '', ellipsize=True))
            route.append(line)
            sink = self.label(row.get('sink') or '—', 'mono', 'dim', ellipsize=True)
            sink.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            sink.set_tooltip_text(row.get('sink') or None)
            route.append(sink)
            cell(route, 4, grid)
            self.inputs.append(grid)
        # Rider giriş listesi gibi: boş satırlar numaralı ve çizgili kalır.
        for number in range(len(rows) + 1, max(len(rows), 7) + 1):
            grid = Gtk.Grid(column_spacing=12)
            grid.add_css_class('inrow')
            grid.add_css_class('empty')
            cell(self.label(str(number), 'caps'), 0, grid)
            if number == len(rows) + 1:
                cell(self.label('', 'dim'), 1, grid)
                cell(self.label('Boş kanal — çalan bir uygulama burada görünür.' if not rows else '', 'dim', ellipsize=True), 2, grid)
            self.inputs.append(grid)
        self.input_note.set_text('İşaretli kanal masa düzeninin dışında çalıyor; başka bir program onu taşımış olabilir. '
                                 'Desk Stereo profilini yeniden seçin.' if any(r['warning'] for r in rows) else '')

    # ---------- sahne planı çizimi ----------
    def on_tick(self, widget, clock):
        playing = any(r.get('state') == 'Çalıyor' for r in self.state.get('now_playing') or [])
        if playing and Gtk.Settings.get_default().get_property('gtk-enable-animations'):
            self.flow = (clock.get_frame_time() / 1e6) * 22
            widget.queue_draw()
        return True

    def draw_plot(self, area, cr, w, h, _data=None):
        p = self.p
        st = self.state
        set_color(cr, p['bg'])
        cr.paint()
        m = 26
        # Sahne sınırı ve başlık bloğu (teknik çizim düzeni)
        cr.set_line_width(1)
        set_color(cr, p['hair'])
        cr.rectangle(m, m, w - 2 * m, h - 2 * m)
        cr.stroke()
        tb_w, tb_h = 300, 52
        tbx, tby = w - m - tb_w, h - m - tb_h
        cr.rectangle(tbx, tby, tb_w, tb_h)
        cr.stroke()
        cr.move_to(tbx, tby + 26)
        cr.line_to(tbx + tb_w, tby + 26)
        cr.stroke()
        text(cr, 'SAHNE PLANI · DESK STEREO', tbx + 10, tby + 5, 10, p['ink'], family='Ubuntu Condensed')
        server = st.get('server_name') or 'ses sunucusu bulunamadı'
        text(cr, f'48 kHz · {server}', tbx + 10, tby + 31, 9, p['ink2'], family='Ubuntu Mono', max_width=tb_w - 20)

        running = bool(st.get('running'))
        profile = st.get('profile', 'desk')
        settings = st.get('settings') or {}
        peek = bool(settings.get('peek')) or self.peeking
        sinks = {s.get('name'): s for s in st.get('sinks', [])}
        left_name, right_name = st.get('left_device', ''), st.get('right_device', '')

        # Masa
        desk_y = h * .40
        desk_x0, desk_x1 = m + 34, w - m - 34
        set_color(cr, p['desk'])
        cr.rectangle(desk_x0, desk_y, desk_x1 - desk_x0, 74)
        cr.fill()
        set_color(cr, p['ink'])
        cr.set_line_width(1.4)
        cr.rectangle(desk_x0, desk_y, desk_x1 - desk_x0, 74)
        cr.stroke()
        text(cr, 'MASA', (desk_x0 + desk_x1) / 2, desk_y + 76, 9, p['ink2'], family='Ubuntu Condensed', align='center')

        lx, rx = desk_x0 + 110, desk_x1 - 110
        dev_y = desk_y + 37
        # Laptop: üstten klavye gövdesi + menteşe çizgisi
        set_color(cr, p['paper'])
        cr.rectangle(lx - 62, dev_y - 26, 124, 52)
        cr.fill()
        set_color(cr, p['ink'])
        cr.set_line_width(1.6)
        cr.rectangle(lx - 62, dev_y - 26, 124, 52)
        cr.stroke()
        cr.set_line_width(4)
        cr.move_to(lx - 62, dev_y - 26)
        cr.line_to(lx + 62, dev_y - 26)
        cr.stroke()
        cr.set_line_width(1)
        cr.rectangle(lx - 50, dev_y - 16, 100, 26)
        cr.stroke()
        # Monitör: üstten ince ekran çubuğu + ayak
        cr.set_line_width(6)
        cr.move_to(rx - 78, dev_y - 18)
        cr.line_to(rx + 78, dev_y - 18)
        cr.stroke()
        cr.set_line_width(1.4)
        cr.rectangle(rx - 24, dev_y - 14, 48, 30)
        cr.stroke()

        # Ses yayılımı: cihaz ses alıyorsa dinleyiciye doğru üç yay
        chair_x, chair_y = w / 2, h * .80
        emit_y = desk_y + 146
        for x, name in ((lx, left_name), (rx, right_name)):
            active = sinks.get(name, {}).get('state') == 'RUNNING'
            if active:
                angle = math.atan2(chair_y - emit_y, chair_x - x)
                set_color(cr, p['cable'], .55)
                cr.set_line_width(1.4)
                for radius in (8, 16, 24):
                    cr.arc(x, emit_y, radius, angle - .45, angle + .45)
                    cr.stroke()

        # Dinleme noktası: sandalye
        set_color(cr, p['ink'])
        cr.set_line_width(1.6)
        cr.arc(chair_x, chair_y, 15, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(chair_x, chair_y + 2, 24, math.radians(30), math.radians(150))
        cr.stroke()
        text(cr, 'DİNLEME NOKTASI', chair_x, chair_y + 30, 9.5, p['ink2'], family='Ubuntu Condensed', align='center')

        # Ölçü çizgileri: cihazdan dinleyiciye, üzerinde canlı gecikme/seviye
        for side, x in (('left', lx), ('right', rx)):
            values = settings.get(side) or {}
            set_color(cr, p['ink2'], .7)
            cr.set_line_width(.8)
            cr.set_dash([2, 4])
            cr.move_to(x, emit_y + 30)
            cr.line_to(chair_x + (-20 if side == 'left' else 20), chair_y - 8)
            cr.stroke()
            cr.set_dash([])
            mx, my = (x + chair_x) / 2, (emit_y + 30 + chair_y) / 2
            readout = f"+{values.get('delay_ms', 0):.1f} ms  {values.get('gain_db', 0):+.1f} dB"
            text(cr, readout, mx + (-12 if side == 'left' else 12), my - 8, 9, p['ink2'], family='Ubuntu Mono',
                 align='right' if side == 'left' else 'left', knockout=p['bg'])

        # Cihaz etiketleri
        for x, title, name in ((lx, 'SOL • LAPTOP', left_name), (rx, 'SAĞ • MONİTÖR', right_name)):
            state = sinks.get(name, {}).get('state')
            word = STATE_WORDS.get(state, 'Bağlı değil' if name and name not in sinks else (state or 'Seçilmedi'))
            text(cr, title, x, desk_y + 90, 11.5, p['ink'], family='Ubuntu Condensed', align='center')
            text(cr, name or '—', x, desk_y + 108, 8.5, p['ink2'], family='Ubuntu Mono', align='center',
                 max_width=max(250, (rx - lx) - 20), middle=True)
            text(cr, word, x, desk_y + 123, 9.5, p['cable'] if state == 'RUNNING' else p['ink2'], align='center')

        # DSP kutusu
        bx, by, bw, bh = w / 2 - 78, desk_y - 96, 156, 46
        set_color(cr, p['paper'])
        cr.rectangle(bx, by, bw, bh)
        cr.fill()
        set_color(cr, p['ink'] if running else p['ink2'])
        cr.set_line_width(1.6)
        if not running:
            cr.set_dash([4, 3])
        cr.rectangle(bx, by, bw, bh)
        cr.stroke()
        cr.set_dash([])
        text(cr, 'DESK STEREO DSP', w / 2, by + 5, 10.5, p['ink'], family='Ubuntu Condensed', align='center')
        if running:
            sub, family = ('yan sinyal' if peek else f"genişlik {settings.get('width', 1):.2f}"), 'Ubuntu Mono'
        else:
            sub, family = 'kapalı · Başlat’a basın', 'Ubuntu'
        text(cr, sub, w / 2, by + 25, 9, p['ink'] if (peek and running) else p['ink2'], family=family, align='center')
        dim = .28 if peek else 1.0  # dinlerken orta (mono) kablolar söner

        def cable(points, color, flowing, width=2.2, dashed=False, alpha=1.0):
            set_color(cr, color, alpha)
            cr.set_line_width(width)
            if flowing:
                cr.set_dash([10, 7], -self.flow)
            elif dashed:
                cr.set_dash([5, 4])
            (x0, y0), *rest = points
            cr.move_to(x0, y0)
            for point in rest:
                cr.line_to(*point)
            cr.stroke()
            cr.set_dash([])

        desk_route = running and profile == 'desk' and 'Desk Stereo açık' in (st.get('status') or '')
        any_flow = any(r.get('on_desk') and r.get('state') == 'Çalıyor' for r in st.get('now_playing') or [])
        # DSP'den cihazlara: L → laptop (L,L), R → monitör (R,R)
        if desk_route:
            for x, lab in ((lx, 'L → L+L'), (rx, 'R → R+R')):
                start = (w / 2 + (-40 if x < w / 2 else 40), by + bh)
                end = (x, desk_y + 10)
                cable([start, (start[0], desk_y - 24), (x, desk_y - 24), end], p['cable'], any_flow and not peek, width=2.6, alpha=dim)
                text(cr, lab, (start[0] + x) / 2, desk_y - 42, 9, p['cable'], family='Ubuntu Mono', align='center', alpha=dim)

        # Kombine kutusu (sahne dışı, sağ üst)
        combined_box = (w - m - 230, desk_y - 92, 190, 34)
        rows = st.get('now_playing') or []
        uses_combined = any('combined' in r.get('route', '') for r in rows) or profile == 'combined'
        if uses_combined:
            cx, cy, cw, ch = combined_box
            set_color(cr, p['ink2'])
            cr.set_line_width(1)
            cr.set_dash([4, 3])
            cr.rectangle(cx, cy, cw, ch)
            cr.stroke()
            cr.set_dash([])
            text(cr, 'COMBINED · iki cihaza kopya', cx + cw / 2, cy + 9, 9, p['ink2'], family='Ubuntu Condensed', align='center')
            for j, x in enumerate((lx, rx)):
                drop = x + (40 if x < w / 2 else -40)
                run_y = desk_y - 12 + 5 * j
                cable([(cx + cw / 2 + (j * 8 - 4), cy + ch), (cx + cw / 2 + (j * 8 - 4), run_y), (drop, run_y), (drop, desk_y)],
                      p['ink2'], False, width=1, dashed=True, alpha=dim)

        # Giriş kabloları: üst kenardan sahneye
        shown = rows[:6]
        span = max(1, len(shown))
        for i, row in enumerate(shown):
            x = w * .30 + (w * .40) * ((i + .5) / span)
            y0 = m + 18
            flowing = row.get('state') == 'Çalıyor'
            route = row.get('route', '')
            if row.get('on_desk'):
                target = (w / 2 + (i - (span - 1) / 2) * 14, by)
                color = p['cable']
            elif 'combined' in route:
                cx, cy, cw, ch = combined_box
                target = (cx + 20 + 12 * i, cy)
                color = p['warn'] if row.get('warning') else p['ink2']
            elif route == 'Yalnız laptop':
                target, color = (lx + 30, dev_y - 30), p['warn'] if row.get('warning') else p['ink2']
            elif route == 'Yalnız monitör':
                target, color = (rx - 30, dev_y - 30), p['warn'] if row.get('warning') else p['ink2']
            else:
                target, color = (x, by - 20), p['ink2']
            run_y = target[1] - 22 - 9 * i  # her kablonun kendi yatay hattı: üst üste binmez
            cable([(x, y0 + 40), (x, run_y), (target[0], run_y), target], color, flowing, width=2, alpha=dim)
            tape_mark(cr, x, y0 + 11, str(i + 1), p, w=26, warn=row.get('warning'))
            text(cr, row.get('app', ''), x, y0 + 24, 9.5, p['ink'], family='Ubuntu Condensed', align='center', max_width=110)
        if not shown:
            text(cr, 'Giriş yok — çalan uygulama sahneye kablo olarak girer.', w / 2, m + 22, 10, p['ink2'], align='center')

        # Miksin içine bak: yan sinyal yolu masanın üstünde, iki cihazın arasında (başka hiçbir öğe orayı kullanmaz)
        if peek:
            live = desk_route
            x0, x1 = lx + 70, rx - 86
            if live:
                # Bant bir dolgudur: geniş bant şeridi altta, üstünde mürekkep çizgi (açık temada sarı çizgi okunmaz).
                set_color(cr, p['tape'])
                cr.rectangle(x0, dev_y - 10, x1 - x0, 8)
                cr.fill()
            set_color(cr, p['tape_ink'] if live else p['ink2'])
            cr.set_line_width(1.8 if live else 1.4)
            if not live:
                cr.set_dash([5, 4])
            cr.move_to(x0, dev_y - 6)
            cr.line_to(x1, dev_y - 6)
            cr.stroke()
            cr.set_dash([])
            for x, direction in ((x0, 1), (x1, -1)):  # iki uçta ok: aynı sinyal iki cihaza
                cr.move_to(x, dev_y - 6)
                cr.line_to(x + 8 * direction, dev_y - 11)
                cr.move_to(x, dev_y - 6)
                cr.line_to(x + 8 * direction, dev_y - 1)
                cr.stroke()
            note = 'S = (L − R) / 2 · iki cihazda yan sinyal' if live else 'Yan sinyal · motor kapalı, önce Başlat’a basın'
            # Yazı mürekkep renginde (açık temada sarı zeminde okunmaz); bant rengi yalnız çizgi ve oklarda.
            text(cr, note, (x0 + x1) / 2, dev_y + 2, 9.5, p['ink'] if live else p['ink2'], family='Ubuntu Condensed',
                 align='center', max_width=x1 - x0 - 10, wrap=True)

    # ---------- Enstrümanlar sayfası ----------
    def build_stems_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        prep = Gtk.Box(spacing=8)
        prep.add_css_class('strip')
        prep.append(self.label('Hazırlık', 'caps'))
        self.demucs_install = self.button('Demucs kur', 'outline', self.call, self.engine.separation.install)
        self.demucs_model = self.button('Modeli indir', 'outline', self.call, self.engine.separation.download_model)
        prep.append(self.demucs_install)
        prep.append(self.demucs_model)
        prep.append(self.button('Şarkı seç ve ayır', 'ink', self.choose_file))
        self.open_button = self.button('Hazır parçaları aç', 'outline', self.open_stems)
        prep.append(self.open_button)
        self.cancel_button = self.button('İptal', 'outline', self.engine.separation.cancel)
        prep.append(self.cancel_button)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, margin_start=12)
        self.job_text = self.label('Demucs isteğe bağlıdır; ilk sekiz özellik onsuz çalışır.', 'dim', ellipsize=True)
        self.progress = Gtk.ProgressBar()
        info.append(self.job_text)
        info.append(self.progress)
        prep.append(info)
        page.append(prep)

        body = Gtk.Box()
        body.set_vexpand(True)
        self.stage = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.stage.set_draw_func(self.draw_stage)
        drag = Gtk.GestureDrag()
        drag.connect('drag-begin', self.stage_drag_begin)
        drag.connect('drag-update', self.stage_drag_update)
        drag.connect('drag-end', self.stage_drag_end)
        self.stage.add_controller(drag)
        body.append(self.stage)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.add_css_class('inputlist')
        side.set_size_request(420, -1)
        side.set_hexpand(False)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=18, margin_end=18, margin_top=16, margin_bottom=10)
        head.append(self.label('Parçalar', 'plan-heading'))
        head.append(self.label('Bandı sahnede sürükleyin: sağa-sola yer, öne-arkaya seviye. Gitar çoğunlukla Diğer’dedir.', 'dim', wrap=True))
        side.append(head)
        side.append(self.hairline())
        self.track_widgets = {}
        for name, title in TRACKS:
            row = Gtk.Grid(column_spacing=10, row_spacing=4)
            row.add_css_class('inrow')
            row.attach(self.label(title, 'section-heading'), 0, 0, 1, 1)
            readout = self.label('—', 'mono', xalign=1)
            readout.set_hexpand(True)
            row.attach(readout, 1, 0, 1, 1)
            mute = Gtk.ToggleButton(label='SESSİZ')
            solo = Gtk.ToggleButton(label='SOLO')
            for t, key in ((mute, 'mute'), (solo, 'solo')):
                t.add_css_class('tape')
                t.connect('toggled', self.on_track_toggle, name, key)
            row.attach(mute, 2, 0, 1, 1)
            row.attach(solo, 3, 0, 1, 1)
            self.track_widgets[name] = (readout, mute, solo)
            side.append(row)
        transport = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=18, margin_end=18, margin_top=14)
        buttons = Gtk.Box(spacing=8)
        self.play_button = self.button('Oynat', 'ink', self.toggle_play)
        buttons.append(self.play_button)
        self.compare = Gtk.ToggleButton(label='ORİJİNALİ DİNLE')
        self.compare.add_css_class('tape')
        self.compare.connect('toggled', lambda b: self.syncing or self.mix('compare_original', b.get_active()))
        buttons.append(self.compare)
        transport.append(buttons)
        self.seek = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, .1)
        self.seek.set_draw_value(False)
        # GTK4'te kaydırıcı fare olaylarını kendisi sahiplenir; ek bir 'bırakıldı' dinleyicisi hiç tetiklenmez.
        # Kullanıcı etkileşimi 'change-value' sinyaliyle gelir (tık, sürükleme, klavye).
        self.seek.connect('change-value', self.on_seek)
        transport.append(self.seek)
        self.position = self.label('0:00 / 0:00', 'mono')
        transport.append(self.position)
        side.append(transport)
        body.append(side)
        page.append(body)
        return page

    def mix(self, method, *args, **kwargs):
        # SOLO/SESSİZ ve sahnede sürükleme ayarları adlandırılmış argümanla gelir (solo=True, pan=…).
        mixer = getattr(self.engine, 'mixer', None)
        if mixer is None:
            self.show_error('Önce ayrılmış dört parçayı açın.')
            return
        try:
            getattr(mixer, method)(*args, **kwargs)
        except Exception as error:
            self.show_error(str(error))
        self.stage.queue_draw()

    def on_seek(self, scale, _scroll, value):
        if self.syncing:
            return False
        self.touched['seek'] = time.monotonic()
        mixer = getattr(self.engine, 'mixer', None)
        if mixer is not None:
            duration = mixer.status().get('duration', 0)
            self.mix('seek', max(0.0, min(float(value), max(0.0, duration - .05))))
        return False  # kaydırıcı kendi konumunu da güncellesin

    def toggle_play(self):
        mixer = getattr(self.engine, 'mixer', None)
        if mixer is None:
            self.show_error('Önce ayrılmış dört parçayı açın.')
            return
        playing = mixer.status().get('paused')  # duraklatılmışsa şimdi çalacak
        self.mix('pause', not playing)
        # Yazı basıldığı anda değişir; bir sonraki yenilemeyi beklemek ikinci basışa (= tekrar duraklatma) yol açıyordu.
        self.play_button.set_label('Duraklat' if playing else 'Oynat')
        self.job_text.set_text('Parçalar çalıyor.' if playing else 'Duraklatıldı.')

    def on_track_toggle(self, button, name, key):
        if not self.syncing:
            self.mix('set_track', name, **{key: button.get_active()})

    def choose_file(self):
        dialog = Gtk.FileChooserNative.new('Yerel şarkı seç', self, Gtk.FileChooserAction.OPEN, 'Ayır', 'Vazgeç')
        audio = Gtk.FileFilter()
        audio.set_name('Ses dosyaları')
        for pattern in ('*.wav', '*.flac', '*.mp3', '*.ogg', '*.m4a'):
            audio.add_pattern(pattern)
        dialog.add_filter(audio)
        def done(d, response):
            if response == Gtk.ResponseType.ACCEPT:
                path = d.get_file().get_path()
                self.original = path
                self.call(self.engine.separation.separate, path)
            self.file_dialog = None
        dialog.connect('response', done)
        self.file_dialog = dialog
        dialog.show()

    def open_stems(self):
        output = (self.state.get('stems') or {}).get('output_dir') or self.engine.latest_stems()[0]
        if not output:
            self.show_error('Hazır parça yok. Önce bir şarkı seçip ayırın.')
            return
        self.job_text.set_text('Parçalar yükleniyor… (uzun şarkılarda birkaç saniye sürer)')
        self.call(self.engine.play_stems, output, getattr(self, 'original', None))

    def stage_geometry(self, w, h):
        m = 40
        return m, m + 30, w - 2 * m, h - 2 * m - 70  # x, y, genişlik, derinlik

    def mark_position(self, controls, w, h, index=None):
        """Bandın çizildiği yer. index verilirse aynı yere düşen bantlar 28 px aralıkla dizilir
        (yalnız görünüm; ses değerleri sürüklemede göreli hesaplanır)."""
        sx, sy, sw, sh = self.stage_geometry(w, h)
        x = sx + sw * (controls.get('pan', 0) + 1) / 2
        # Sahne önü (alt, dinleyiciye yakın) yüksek, arka (üst) sessiz: seviye 0 üstte, 1,5 altta.
        y = sy + sh * min(1.5, controls.get('gain', 1)) / 1.5
        if index is not None:
            y += (index - 1.5) * 28
        return x, y

    def draw_stage(self, area, cr, w, h, _data=None):
        p = self.p
        set_color(cr, p['bg'])
        cr.paint()
        sx, sy, sw, sh = self.stage_geometry(w, h)
        set_color(cr, p['ink'])
        cr.set_line_width(1.6)
        cr.rectangle(sx, sy, sw, sh)
        cr.stroke()
        mixer = getattr(self.engine, 'mixer', None)
        # Orta çizgi (yalnız parçalar varken; boş sahne metnini kesmez) ve sahne önü
        if mixer is not None:
            set_color(cr, p['hair'])
            cr.set_line_width(1)
            cr.set_dash([3, 5])
            cr.move_to(sx + sw / 2, sy)
            cr.line_to(sx + sw / 2, sy + sh)
            cr.stroke()
            cr.set_dash([])
        set_color(cr, p['ink'])
        cr.set_line_width(4)
        cr.move_to(sx, sy + sh)
        cr.line_to(sx + sw, sy + sh)
        cr.stroke()
        text(cr, 'SAHNE ÖNÜ · DİNLEYİCİ', sx + sw / 2, sy + sh + 10, 10, p['ink2'], family='Ubuntu Condensed', align='center')
        text(cr, 'SOL • LAPTOP', sx, sy - 22, 11, p['ink'], family='Ubuntu Condensed')
        text(cr, 'SAĞ • MONİTÖR', sx + sw, sy - 22, 11, p['ink'], family='Ubuntu Condensed', align='right')
        text(cr, 'ARKA · sessiz', sx + 8, sy + 6, 9, p['ink2'], family='Ubuntu Condensed')
        text(cr, 'ÖN · yüksek', sx + 8, sy + sh - 20, 9, p['ink2'], family='Ubuntu Condensed')

        if mixer is None:
            # Parçalar açılınca bantların konacağı yerler (örnek dizilim, gerçek konum değil)
            for (_, title), pan in zip(TRACKS, (-.55, -.18, .18, .55)):
                tape_mark(cr, sx + sw * (pan + 1) / 2, sy + sh * .30, title.upper(), p, w=86, ghost=True)
            text(cr, 'Sahne boş.', sx + sw / 2, sy + sh / 2 - 30, 15, p['ink'], bold=True, align='center')
            text(cr, 'Yerel bir şarkıyı ayırıp “Hazır parçaları aç”a basın; vokal, davul, bas ve diğer '
                     'bant işaretleri olarak buraya konur.', sx + sw / 2, sy + sh / 2, 10.5, p['ink2'],
                 align='center', max_width=min(520, sw - 40), wrap=True)
            return
        status = mixer.status()
        any_solo = any(c.get('solo') for c in status['tracks'].values())
        for name, title in TRACKS:
            controls = status['tracks'].get(name)
            if not controls:
                continue
            x, y = self.mark_position(controls, w, h, [n for n, _ in TRACKS].index(name))
            audible = not controls.get('mute') and (not any_solo or controls.get('solo'))
            lifted = self.drag and self.drag[0] == name
            tape_mark(cr, x, y, title.upper(), p, w=86, lifted=lifted, ghost=not audible)
            text(cr, f"{controls.get('pan', 0):+.2f}  ×{controls.get('gain', 1):.2f}", x, y + 14, 8.5, p['ink2'],
                 family='Ubuntu Mono', align='center')
        text(cr, 'ORİJİNAL KAYIT ÇALIYOR' if status.get('original') else '', sx + sw - 8, sy + 6, 9.5, p['cable'],
             family='Ubuntu Condensed', align='right')

    def stage_drag_begin(self, gesture, x, y):
        mixer = getattr(self.engine, 'mixer', None)
        if mixer is None:
            return
        w, h = self.stage.get_width(), self.stage.get_height()
        best = None
        tracks = mixer.status()['tracks']
        for index, (name, _) in enumerate(TRACKS):
            controls = tracks.get(name)
            if controls:
                mx, my = self.mark_position(controls, w, h, index)
                # Bant 86 × 22 px: önce bandın üstüne tıklanıp tıklanmadığına bakılır.
                inside = abs(mx - x) <= 46 and abs(my - y) <= 13
                distance = math.hypot(mx - x, my - y) - (100 if inside else 0)
                if (inside or distance < 40) and (best is None or distance < best[1]):
                    best = (name, distance)
        self.drag = (best[0], dict(tracks[best[0]])) if best else None

    def stage_drag_update(self, gesture, dx, dy):
        if not self.drag:
            return
        name, start = self.drag
        w, h = self.stage.get_width(), self.stage.get_height()
        sx, sy, sw, sh = self.stage_geometry(w, h)
        # Göreli: bandın başladığı değerden ne kadar çekildiği (görünümdeki dizilim kayması sesi etkilemez).
        pan = max(-1, min(1, start.get('pan', 0) + dx / sw * 2))
        gain = max(0, min(1.5, start.get('gain', 1) + dy / sh * 1.5))  # aşağı (öne) çekmek sesi artırır
        self.mix('set_track', name, pan=round(pan, 3), gain=round(gain, 3))

    def stage_drag_end(self, *_):
        self.drag = None
        self.stage.queue_draw()

    # ---------- Teknik rider sayfası ----------
    def build_rider_page(self):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_start=36, margin_end=36, margin_top=24, margin_bottom=36)
        clamp = Adw.Clamp(maximum_size=1100)
        clamp.set_child(column)
        scroller.set_child(clamp)
        self.side_controls = {}

        def section(title, description):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=22, margin_bottom=18)
            box.append(self.label(title, 'plan-heading'))
            box.append(self.label(description, 'dim', wrap=True))
            column.append(box)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.append(body)
            column.append(self.hairline())
            return body

        # Cihazlar
        body = section('Cihazlar', 'Hangi fiziksel çıkışın sol, hangisinin sağ olduğu. Değişiklik bir sonraki Başlat’ta geçerli olur.')
        self.device_drops, self.device_names, self.chosen = {}, [], {}
        for side, title in (('left', 'Sol • Laptop'), ('right', 'Sağ • Monitör')):
            row = Gtk.Box(spacing=14)
            row.add_css_class('ruled')
            name = self.label(title, 'section-heading')
            name.set_size_request(160, -1)
            row.append(name)
            drop = Gtk.DropDown.new_from_strings([])
            drop.add_css_class('device')
            drop.set_hexpand(True)
            drop.connect('notify::selected', self.on_device, side)
            row.append(drop)
            body.append(row)
            self.device_drops[side] = drop

        # Zaman ve denge
        body = section('Zaman ve denge', 'Erken gelen cihazı geciktirin. Tıklamalar tek vuruş, mono ses tam ortada duyulana kadar ayarlayın. '
                                         'Ana seviye bu oranı korur.')
        grid = Gtk.Grid(column_spacing=28, row_spacing=8)
        grid.attach(self.label('', 'caps'), 0, 0, 1, 1)
        grid.attach(self.label('GECİKME · ms', 'caps'), 1, 0, 1, 1)
        grid.attach(self.label('SEVİYE · dB', 'caps'), 2, 0, 1, 1)
        for row, (side, title) in enumerate((('left', 'Sol • Laptop'), ('right', 'Sağ • Monitör')), 1):
            grid.attach(self.hairline(), 0, 2 * row - 1, 3, 1)
            row = 2 * row
            name = self.label(title, 'section-heading')
            name.set_size_request(160, -1)
            grid.attach(name, 0, row, 1, 1)
            delay = Gtk.SpinButton.new_with_range(0, 150, .1)
            delay.set_digits(1)
            gain = Gtk.SpinButton.new_with_range(-24, 6, .1)
            gain.set_digits(1)
            gain.set_value(0)
            delay.connect('value-changed', lambda b, s=side: self.update({s: {'delay_ms': b.get_value()}}, s + '.delay'))
            gain.connect('value-changed', lambda b, s=side: self.update({s: {'gain_db': b.get_value()}}, s + '.gain'))
            grid.attach(delay, 1, row, 1, 1)
            grid.attach(gain, 2, row, 1, 1)
            self.side_controls[side] = {'delay': delay, 'gain': gain}
        body.append(grid)
        tests = Gtk.Box(spacing=8)
        tests.append(self.button('TEKRARLANAN TIKLAMALAR', 'tape', self.call, self.engine.test, 'clicks'))
        tests.append(self.button('MERKEZ MONO', 'tape', self.call, self.engine.test, 'mono'))
        body.append(tests)
        self.mic_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.mic_box.set_visible(False)
        self.mic_drop = Gtk.DropDown.new_from_strings([])
        mic_row = Gtk.Box(spacing=8)
        mic_row.append(self.label('Mikrofon', 'caps'))
        mic_row.append(self.mic_drop)
        mic_row.append(self.button('Ölç', 'outline', self.measure))
        self.apply_cal = self.button('Uygula ve yeniden ölç', 'outline', self.call, self.engine.apply_calibration)
        mic_row.append(self.apply_cal)
        self.mic_box.append(mic_row)
        self.cal_text = self.label('', 'dim', wrap=True)
        self.mic_box.append(self.cal_text)
        body.append(self.mic_box)

        # Cihaz EQ
        body = section('Cihaz EQ', 'Her cihaz için üç parametrik bant. Başlangıç eğrisi düzdür; pozitif kazançta ana seviyeyi düşürün. '
                                   'Bypass, önce/sonra karşılaştırmasıdır.')
        self.eq_widgets, self.eq_curves = {}, {}
        for side, title in (('left', 'Sol • Laptop'), ('right', 'Sağ • Monitör')):
            head = Gtk.Box(spacing=10)
            head.append(self.label(title, 'section-heading'))
            bypass = Gtk.ToggleButton(label='BYPASS · ÖNCE')
            solo = Gtk.ToggleButton(label='SOLO')
            for t, key in ((bypass, 'bypass'), (solo, 'solo')):
                t.add_css_class('tape')
                t.connect('toggled', lambda b, s=side, k=key: self.update({s: {k: b.get_active()}}, s + '.' + k))
                head.append(t)
            body.append(head)
            curve = Gtk.DrawingArea()
            curve.set_content_height(170)
            curve.set_hexpand(True)
            curve.set_draw_func(self.draw_eq, side)
            body.append(curve)
            grid = Gtk.Grid(column_spacing=14, row_spacing=6)
            for col, cap in enumerate(('', 'FREKANS · Hz', 'KAZANÇ · dB', 'Q')):
                grid.attach(self.label(cap, 'caps'), col, 0, 1, 1)
            bands = []
            for i, default in enumerate((120, 1000, 6000)):
                grid.attach(self.label(f'Bant {i + 1}', 'dim'), 0, i + 1, 1, 1)
                f = Gtk.SpinButton.new_with_range(20, 20000, 1)
                g = Gtk.SpinButton.new_with_range(-24, 24, .1)
                g.set_digits(1)
                q = Gtk.SpinButton.new_with_range(.1, 20, .05)
                q.set_digits(2)
                f.set_value(default)
                g.set_value(0)
                q.set_value(1)
                for col, widget in enumerate((f, g, q), 1):
                    grid.attach(widget, col, i + 1, 1, 1)
                    widget.connect('value-changed', lambda *_a, c=curve: c.queue_draw())
                bands.append((f, g, q))
            grid.attach(self.button('EQ uygula', 'ink', self.apply_eq, side), 4, 3, 1, 1)
            body.append(grid)
            self.eq_widgets[side] = (bands, bypass, solo)
            self.eq_curves[side] = curve
            bypass.connect('toggled', lambda *_a, c=curve: c.queue_draw())
        self.headroom = self.label('', 'dim')
        body.append(self.headroom)

        # Şarkıya göre EQ
        body = section('Şarkıya göre EQ', 'Çalan şarkının türü iTunes, Deezer ve MusicBrainz’den bulunur (spotify-autoeq ile ortak önbellek; '
                                          'önbellekteki şarkılar çevrimdışı çalışır). Tür profili iki cihaza uygulanır, şarkı değişince '
                                          '30 ms’lik geçişle değişir. Reklamlarda EQ değişmez, podcast bölümleri Podcast profilini alır. '
                                          'Yalnız Desk Stereo çalışırken duyulur.')
        row = Gtk.Box(spacing=12)
        row.append(self.song_toggle())
        self.song_message = self.label('', 'dim', wrap=True)
        self.song_message.set_hexpand(True)
        row.append(self.song_message)
        body.append(row)
        grid = Gtk.Grid(column_spacing=28, row_spacing=6)
        self.song_fields = {}
        for i, (key, cap) in enumerate((('player', 'ÇALAR'), ('track', 'ŞARKI'), ('genres', 'TÜR'), ('source', 'KAYNAK'),
                                        ('profile', 'PROFİL'), ('preamp', 'ÖN KAZANÇ'))):
            grid.attach(self.label(cap, 'caps'), (i % 3) * 2, i // 3, 1, 1)
            value = self.label('—', 'mono' if key in ('source', 'preamp') else '', ellipsize=True)
            value.set_max_width_chars(34)
            grid.attach(value, (i % 3) * 2 + 1, i // 3, 1, 1)
            self.song_fields[key] = value
        body.append(grid)
        self.song_curve = Gtk.DrawingArea()
        self.song_curve.set_content_height(150)
        self.song_curve.set_hexpand(True)
        self.song_curve.set_draw_func(self.draw_song)
        body.append(self.song_curve)

        # Bas yönetimi
        body = section('Bas yönetimi', 'Zayıf cihazın crossover altındaki bası güçlü cihaza aktarılır (Linkwitz-Riley 4. derece; toplam düz kalır). '
                                       'Mikrofon olmadan kulakla ayarlayın: laptopta bas cızırdıyorsa crossover’ı yükseltin.')
        row = Gtk.Box(spacing=10)
        row.append(self.label('BASI GÖNDER', 'caps'))
        self.bass_drop = Gtk.DropDown.new_from_strings([t for _, t in BASS])
        self.bass_drop.connect('notify::selected', lambda d, *_: self.update({'bass_to': BASS[d.get_selected()][0]}, 'bass_to'))
        row.append(self.bass_drop)
        row.append(self.label('CROSSOVER · Hz', 'caps'))
        self.crossover = Gtk.SpinButton.new_with_range(40, 300, 5)
        self.crossover.set_value(120)
        self.crossover.connect('value-changed', lambda b: self.update({'crossover_hz': b.get_value()}, 'crossover'))
        row.append(self.crossover)
        body.append(row)
        self.bass_text = self.label('', 'dim', wrap=True)
        body.append(self.bass_text)

        # Kayıtlı ayarlar
        body = section('Kayıtlı ayarlar', 'Başarılı bir hizalamayı adlandırıp saklayın; gerektiğinde geri yükleyin.')
        row = Gtk.Box(spacing=10)
        self.cal_name = Gtk.Entry(text='Masa ayarım')
        row.append(self.cal_name)
        row.append(self.button('Kaydet', 'outline', lambda: self.call(self.engine.save_calibration, self.cal_name.get_text())))
        self.saved_drop = Gtk.DropDown.new_from_strings([])
        row.append(self.saved_drop)
        row.append(self.button('Geri yükle', 'outline', self.restore_saved))
        body.append(row)
        self.saved_names = []

        # Ses sunucusu
        body = section('Ses sunucusu', 'PulseAudio’da combined, çöken module-combine-sink yerine null sink ve iki loopback ile kurulur. '
                                       'Geçişte tüm sesler birkaç saniye kesilir; başarısız olursa önceki sunucuya dönülür.')
        self.server_line = self.label('', 'mono', wrap=True)
        body.append(self.server_line)
        row = Gtk.Box(spacing=10)
        row.append(self.button('PulseAudio’ya geç', 'outline', self.confirm_server, 'pulseaudio'))
        row.append(self.button('PipeWire’a geç', 'outline', self.confirm_server, 'pipewire'))
        body.append(row)

        # Tanılama
        body = section('Tanılama', 'Ses sunucusu, cihazlar, Desk Stereo’nun oluşturduğu kaynaklar ve etkin yönlendirme. '
                                   'Komut satırında: desk-stereo --diagnose')
        self.diag_expander = Gtk.Expander(label='Raporu göster')
        self.diag_view = Gtk.TextView(editable=False, monospace=True)
        self.diag_view.add_css_class('diag')
        diag_scroll = Gtk.ScrolledWindow(min_content_height=320)
        diag_scroll.set_child(self.diag_view)
        self.diag_expander.set_child(diag_scroll)
        self.diag_expander.connect('notify::expanded', lambda e, *_: e.get_expanded() and self.call(self.load_diagnostics))
        body.append(self.diag_expander)
        return scroller

    def draw_eq(self, area, cr, w, h, side):
        """Frekans yanıtı: log 20 Hz–20 kHz, ±24 dB; DSP'nin kullandığı aynı biquad formülü."""
        import numpy as np
        from .dsp import peaking
        p = self.p
        set_color(cr, p['bg'])
        cr.paint()
        left_pad, right_pad, top, bottom = 44, 12, 10, 22
        pw, ph = w - left_pad - right_pad, h - top - bottom
        fx = lambda f: left_pad + pw * (math.log10(f) - math.log10(20)) / 3
        gy = lambda g: top + ph * (1 - (g + 24) / 48)
        cr.set_line_width(1)
        for g in (-24, -12, -6, 0, 6, 12, 24):
            set_color(cr, p['ink'] if g == 0 else p['hair'], .9 if g == 0 else 1)
            cr.move_to(left_pad, gy(g))
            cr.line_to(left_pad + pw, gy(g))
            cr.stroke()
            text(cr, f'{g:+d}' if g else '0 dB', left_pad - 6, gy(g) - 7, 8, p['ink2'], family='Ubuntu Mono', align='right')
        for f, lab in ((20, '20'), (100, '100'), (1000, '1 k'), (10000, '10 k'), (20000, '20 k')):
            set_color(cr, p['hair'])
            cr.move_to(fx(f), top)
            cr.line_to(fx(f), top + ph)
            cr.stroke()
            text(cr, lab, fx(f), top + ph + 4, 8, p['ink2'], family='Ubuntu Mono', align='center')
        bands, bypass, _solo = self.eq_widgets[side]
        spec = [{'frequency': f.get_value(), 'gain_db': g.get_value(), 'q': q.get_value()} for f, g, q in bands]
        settings = self.state.get('settings') or {}
        values = settings.get(side) or {}
        auto = (values.get('auto_eq') if values.get('auto_eq_on') else []) or []
        auto = ((settings.get('song_eq') or []) if settings.get('song_eq_on') else []) + auto
        freqs = np.geomspace(20, 20000, 240)
        z = np.exp(-1j * 2 * np.pi * freqs / 48000)
        total = np.zeros(len(freqs))
        for band in (auto or []) + spec:
            b, a = peaking(48000, band['frequency'], band['gain_db'], band['q'])
            hz = (b[0] + b[1] * z + b[2] * z ** 2) / (a[0] + a[1] * z + a[2] * z ** 2)
            total += 20 * np.log10(np.abs(hz) + 1e-12)
        flat = bypass.get_active()
        set_color(cr, p['ink2'] if flat else p['cable'])
        cr.set_line_width(1.4 if flat else 2.4)
        if flat:
            cr.set_dash([5, 4])
        for i, (f, g) in enumerate(zip(freqs, np.zeros(len(freqs)) if flat else np.clip(total, -24, 24))):
            (cr.move_to if i == 0 else cr.line_to)(fx(f), gy(g))
        cr.stroke()
        cr.set_dash([])
        for i, band in enumerate(spec, 1):
            tape_mark(cr, fx(max(20, min(20000, band['frequency']))), gy(max(-24, min(24, band['gain_db']))), str(i), p, w=22,
                      ghost=flat)
        if flat:
            text(cr, 'BYPASS · önce/sonra karşılaştırması: EQ devre dışı', left_pad + 8, top + 4, 9, p['ink2'], family='Ubuntu Condensed')

    def draw_song(self, area, cr, w, h, _data=None):
        """Uygulanan tür profilinin eğrisi (iki cihaza ortak), aynı çizim dili."""
        import numpy as np
        from .dsp import peaking
        p = self.p
        settings = self.state.get('settings') or {}
        song = self.state.get('song_eq') or {}
        bands = (settings.get('song_eq') or []) if settings.get('song_eq_on') else []
        set_color(cr, p['bg'])
        cr.paint()
        left_pad, right_pad, top, bottom = 44, 12, 10, 22
        pw, ph = w - left_pad - right_pad, h - top - bottom
        fx = lambda f: left_pad + pw * (math.log10(f) - math.log10(20)) / 3
        gy = lambda g: top + ph * (1 - (g + 6) / 12)
        cr.set_line_width(1)
        for g in (-6, -3, 0, 3, 6):
            set_color(cr, p['ink'] if g == 0 else p['hair'])
            cr.move_to(left_pad, gy(g))
            cr.line_to(left_pad + pw, gy(g))
            cr.stroke()
            text(cr, f'{g:+d}' if g else '0 dB', left_pad - 6, gy(g) - 7, 8, p['ink2'], family='Ubuntu Mono', align='right')
        for f, lab in ((31.25, '31'), (125, '125'), (500, '500'), (2000, '2 k'), (8000, '8 k'), (16000, '16 k')):
            set_color(cr, p['hair'])
            cr.move_to(fx(f), top)
            cr.line_to(fx(f), top + ph)
            cr.stroke()
            text(cr, lab, fx(f), top + ph + 4, 8, p['ink2'], family='Ubuntu Mono', align='center')
        freqs = np.geomspace(20, 20000, 240)
        z = np.exp(-1j * 2 * np.pi * freqs / 48000)
        total = np.zeros(len(freqs))
        for band in bands:
            b, a = peaking(48000, band['frequency'], band['gain_db'], band['q'])
            total += 20 * np.log10(np.abs((b[0] + b[1] * z + b[2] * z ** 2) / (a[0] + a[1] * z + a[2] * z ** 2)))
        total += float(settings.get('song_preamp_db', 0) or 0) if bands else 0
        set_color(cr, p['cable'] if bands else p['ink2'])
        cr.set_line_width(2.4 if bands else 1.4)
        if not bands:
            cr.set_dash([5, 4])
        for i, (f, g) in enumerate(zip(freqs, np.clip(total, -6, 6))):
            (cr.move_to if i == 0 else cr.line_to)(fx(f), gy(g))
        cr.stroke()
        cr.set_dash([])
        title = (song.get('profile') or 'Flat') + ' · ön kazanç dahil' if bands else \
            ('Düz · tür profili uygulanmıyor' if song.get('enabled') else 'Kapalı')
        text(cr, title, left_pad + 8, top + 4, 9.5, p['ink'], family='Ubuntu Condensed', knockout=p['bg'])

    def on_device(self, drop, _param, side):
        if self.syncing:
            return
        index = drop.get_selected()
        if 0 <= index < len(self.device_names):
            self.chosen[side] = self.device_names[index]
            self.touched['device.' + side] = time.monotonic()

    def load_diagnostics(self):
        report = json.dumps(self.engine.diagnose(), ensure_ascii=False, indent=2, default=str)
        GLib.idle_add(lambda: self.diag_view.get_buffer().set_text(report) or False)

    def apply_eq(self, side):
        bands = [{'frequency': f.get_value(), 'gain_db': g.get_value(), 'q': q.get_value()} for f, g, q in self.eq_widgets[side][0]]
        self.update({side: {'eq': bands}}, side + '.eq')

    def restore_saved(self):
        index = self.saved_drop.get_selected()
        if 0 <= index < len(self.saved_names):
            self.call(self.engine.restore_calibration, self.saved_names[index])

    def measure(self):
        index = self.mic_drop.get_selected()
        if 0 <= index < len(getattr(self, 'mic_names', [])):
            self.call(self.engine.calibrate, self.mic_names[index])

    def confirm_server(self, target):
        name = {'pulseaudio': 'PulseAudio', 'pipewire': 'PipeWire'}[target]
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.NONE,
                                   text=f'{name} başlatılsın mı?',
                                   secondary_text='Tüm uygulamaların sesi birkaç saniye kesilir. Önce “Durdur ve geri dön” yapılmış olmalı. '
                                                  'Başarısız olursa önceki sunucuya otomatik dönülür.')
        dialog.add_button('Vazgeç', Gtk.ResponseType.CANCEL)
        dialog.add_button(f'{name}’a geç' if target == 'pulseaudio' else f'{name}’a geç', Gtk.ResponseType.ACCEPT)
        def done(d, response):
            d.destroy()
            if response == Gtk.ResponseType.ACCEPT:
                self.call(self.engine.switch_server, target)
        dialog.connect('response', done)
        dialog.present()

    # ---------- durum senkronu ----------
    def poll_loop(self):
        while not self.closed.is_set():
            try:
                state = self.engine.state()
            except Exception as error:
                state = {'status': str(error), 'sinks': [], 'sources': [], 'now_playing': []}
            GLib.idle_add(self.apply_state, state)
            self.closed.wait(.75)

    def apply_state(self, st):
        if self.closed.is_set():
            return False
        self.state = st
        self.syncing = True
        try:
            settings = st.get('settings') or {}
            running = bool(st.get('running'))
            if time.monotonic() > self.error_until:
                self.status.remove_css_class('warn-text')
                words = ' '.join(str(st.get('status', '')).split())
                self.status.set_text(words if running or 'Başlat' in words else words + ' · ses için Başlat’a basın')
            self.start_button.set_sensitive(not running)
            self.stop_button.set_sensitive(running)
            if not self.recently('profile'):
                button = self.profile_buttons.get(st.get('profile', 'desk'))
                if button and not button.get_active():
                    button.set_active(True)
            for key, (scale, readout) in (('master', self.master), ('width', self.width)):
                if key in settings and not self.recently(key):
                    scale.set_value(float(settings[key]))
                    readout.set_text(f'{float(settings[key]):.2f}')
            dsp = st.get('dsp') or {}
            self.meter.set_text(f"tepe {float(dsp.get('peak', 0)):.3f} · pay {float(dsp.get('headroom_db', 0)):.1f} dB")
            self.render_inputs(st.get('now_playing') or [])
            server = st.get('server_name') or 'bulunamadı'
            kind = 'PipeWire' if 'PipeWire' in server else 'PulseAudio' if server != 'bulunamadı' else 'Sunucu yok'
            self.server_button.set_label(kind)
            self.server_detail.set_text(server)
            self.server_line.set_text(server)
            hardware = [s['name'] for s in st.get('sinks', []) if 'HARDWARE' in s.get('flags', []) and not s['name'].startswith('desk_')]
            if hardware != self.device_names:
                self.device_names = hardware
                for drop in self.device_drops.values():
                    drop.set_model(Gtk.StringList.new(hardware))
            for side, key in (('left', 'left_device'), ('right', 'right_device')):
                current = self.chosen.get(side) or st.get(key)
                if current in hardware and not self.recently('device.' + side):
                    self.device_drops[side].set_selected(hardware.index(current))
            for side in ('left', 'right'):
                values = settings.get(side) or {}
                controls = self.side_controls[side]
                for key, field in (('delay', 'delay_ms'), ('gain', 'gain_db')):
                    if field in values and not self.recently(f'{side}.{key}'):
                        controls[key].set_value(float(values[field]))
                bands, bypass, solo = self.eq_widgets[side]
                bypass.set_active(bool(values.get('bypass')))
                solo.set_active(bool(values.get('solo')))
                if not self.recently(side + '.eq'):
                    saved = values.get('eq') or []
                    for i, (f, g, q) in enumerate(bands):
                        band = saved[i] if i < len(saved) else {'frequency': (120, 1000, 6000)[i], 'gain_db': 0, 'q': 1}
                        f.set_value(float(band['frequency']))
                        g.set_value(float(band['gain_db']))
                        q.set_value(float(band['q']))
            self.headroom.set_text('Kırpılma riski var: ana seviyeyi azaltın.' if dsp.get('risk') else
                                   f"Kazanç payı uygun · {float(dsp.get('headroom_db', 0)):.1f} dB")
            if not self.recently('bass_to'):
                codes = [c for c, _ in BASS]
                self.bass_drop.set_selected(codes.index(settings.get('bass_to', '')) if settings.get('bass_to', '') in codes else 0)
            if not self.recently('crossover'):
                self.crossover.set_value(float(settings.get('crossover_hz', 120)))
            target = settings.get('bass_to', '')
            self.bass_text.set_text('Bas aktarımı kapalı.' if not target else
                                    f"{settings.get('crossover_hz', 120):.0f} Hz altındaki bas "
                                    f"{'monitörden laptopa' if target == 'left' else 'laptoptan monitöre'} aktarılıyor.")
            # Harici fiziksel mikrofon varsa ölçüm görünür; dahili laptop mikrofonu dinleme noktasında değildir.
            mics = [s for s in st.get('sources', []) if not s['name'].endswith('.monitor')
                    and s.get('monitor_of_sink') in (None, 4294967295, '4294967295')
                    and 'internal' not in str(s.get('active_port', '')).lower()]
            names = [s['name'] for s in mics]
            if names != getattr(self, 'mic_names', None):
                self.mic_names = names
                self.mic_drop.set_model(Gtk.StringList.new(names))
            self.mic_box.set_visible(bool(names))
            calibration = st.get('calibration') or {}
            self.cal_text.set_text(calibration.get('message') or calibration.get('reason') or '')
            self.apply_cal.set_sensitive(bool(calibration.get('valid')))
            saved = self.engine.list_calibrations()
            if saved != self.saved_names:
                self.saved_names = saved
                self.saved_drop.set_model(Gtk.StringList.new(saved))
            song = st.get('song_eq') or {}
            enabled = bool(song.get('enabled'))
            if not self.recently('song'):
                for toggle in self.song_toggles:
                    toggle.set_active(enabled)
            self.song_message.set_text(song.get('message') or '')
            self.song_note.set_text(song.get('message', '') if enabled else '')
            track = ' — '.join(x for x in (song.get('artist'), song.get('title')) if x)
            for key, value in (('player', song.get('player') or '—'), ('track', track or '—'),
                               ('genres', ', '.join(song.get('genres') or []) or '—'),
                               ('source', (song.get('source') or '—') + (' · önbellek' if song.get('cached') else '')),
                               ('profile', song.get('profile') or '—'),
                               ('preamp', f"{float(song.get('preamp_db') or 0):+.1f} dB")):
                self.song_fields[key].set_text(value)
                self.song_fields[key].set_tooltip_text(value if value != '—' else None)
            self.song_curve.queue_draw()
            job = st.get('stems') or {}
            self.job_text.set_text(job.get('message') or '')
            self.progress.set_fraction(float(job.get('progress') or 0))
            self.cancel_button.set_sensitive(job.get('state') == 'running')
            has_mix = getattr(self.engine, 'mixer', None) is not None
            for widget in [self.play_button, self.compare, self.seek] + [w for trio in self.track_widgets.values() for w in trio[1:]]:
                widget.set_sensitive(has_mix)
            latest_dir, latest_name = self.engine.latest_stems() if not job.get('output_dir') else (job['output_dir'], '')
            self.open_button.set_sensitive(bool(latest_dir) and job.get('state') != 'running')
            self.open_button.set_tooltip_text(f'Son ayrılan şarkı: {latest_name}' if latest_name else None)
            installed = bool(job.get('installed'))
            self.demucs_install.set_label('Demucs kurulu' if installed else 'Demucs kur')
            self.demucs_install.set_sensitive(not installed)
            mixer = getattr(self.engine, 'mixer', None)
            if mixer is not None:
                status = mixer.status()
                for name, (readout, mute, solo) in self.track_widgets.items():
                    c = status['tracks'].get(name, {})
                    readout.set_text(f"{c.get('pan', 0):+.2f}  ×{c.get('gain', 1):.2f}")
                    mute.set_active(bool(c.get('mute')))
                    solo.set_active(bool(c.get('solo')))
                self.compare.set_active(bool(status.get('original')))
                self.compare.set_sensitive(bool(status.get('original_available')))
                self.compare.set_tooltip_text(status.get('original_error') or 'Aynı zaman noktasında orijinal kaydı dinle')
                self.play_button.set_label('Duraklat' if not status.get('paused') else 'Oynat')
                duration, position = status.get('duration', 0), status.get('position', 0)
                self.seek.set_range(0, max(1, duration))
                if not self.recently('seek'):
                    self.seek.set_value(position)
                fmt = lambda s: f'{int(s // 60)}:{int(s % 60):02d}'
                self.position.set_text(f'{fmt(position)} / {fmt(duration)}')
                if job.get('state') != 'running':  # parçalar açıkken bu satır çalma durumunu söyler
                    self.job_text.set_text(('Çalıyor' if not status.get('paused') else 'Duraklatıldı — Oynat’a basın')
                                           + f' · {fmt(position)} / {fmt(duration)}'
                                           + (' · orijinal kayıt' if status.get('original') else ''))
            self.stage.queue_draw()
            self.plot.queue_draw()
            for curve in self.eq_curves.values():
                curve.queue_draw()
        finally:
            self.syncing = False
        return False

    def on_close(self, *_):
        self.closed.set()
        self.set_peek(False)
        try:
            self.engine.close()
        except Exception:
            pass
        return False


def run(engine):
    app = Adw.Application(application_id='tr.masastereo.MasaStereo', flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect('activate', lambda a: MasaWindow(a, engine).present())
    app.run([])
