"""Turkish desktop control panel backed by the live audio engine."""
import json
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

PROFILES = {'Desk Stereo': 'desk', 'Eski combined': 'combined', 'Laptop stereo': 'laptop'}
# Mikrofonla hoparlör taraması (speakers.py). Kullanıcının mikrofonu yok: arayüzde gizli.
# Mikrofon edinilirse True yapın.
SPEAKER_MEASUREMENT = False
BASS = {'Kapalı': '', 'Laptopa': 'left', 'Monitöre': 'right'}
TRACKS = {'vocals': 'Vokal', 'drums': 'Davul', 'bass': 'Bas', 'other': 'Diğer'}


class Window:
    def __init__(self, engine):
        self.engine = engine
        self.root = tk.Tk()
        self.root.title('Desk Stereo')
        self.root.geometry('1100x920')
        self.root.minsize(960, 860)
        self.root.configure(background='#f5f3ee')
        self.queue = queue.Queue()
        self.error = ''
        self.error_until = 0.0
        self.current = {}
        self.syncing = False
        self.drag_track = None
        self.original = ''
        self.last_output = None
        self.vars = {}
        self.track_vars = {}
        self.last_eq = {}
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', font=('DejaVu Sans', 10), background='#f5f3ee', foreground='#24333a')
        style.configure('TButton', padding=(12, 8))
        style.configure('TNotebook.Tab', padding=(18, 10))
        style.configure('TLabel', padding=(0, 3))
        style.configure('Title.TLabel', font=('DejaVu Sans', 23, 'bold'))
        style.configure('Section.TLabel', font=('DejaVu Sans', 12, 'bold'))
        style.configure('Accent.TButton', background='#225e68', foreground='white')
        outer = ttk.Frame(self.root, padding=22)
        outer.pack(fill='both', expand=True)
        header = ttk.Frame(outer)
        header.pack(fill='x')
        ttk.Label(header, text='Desk Stereo', style='Title.TLabel').pack(side='left')
        ttk.Button(header, text='Tanılama', command=self.diagnose).pack(side='right')
        ttk.Button(header, text='PipeWire’a geç', command=lambda: self.switch_server('pipewire')).pack(side='right', padx=(0, 8))
        ttk.Button(header, text='PulseAudio’ya geç', command=lambda: self.switch_server('pulseaudio')).pack(side='right', padx=(0, 8))
        self.server_text = tk.StringVar(value='Ses sunucusu: okunuyor…')
        ttk.Label(header, textvariable=self.server_text).pack(side='right', padx=(0, 12))
        self.status = tk.StringVar(value='Ses motoru okunuyor…')
        ttk.Label(outer, textvariable=self.status, wraplength=980).pack(fill='x', pady=(4, 12))
        self.book = ttk.Notebook(outer)
        self.book.pack(fill='both', expand=True)
        self.main = self.tab('Masa')
        self.calibration = self.tab('Kalibrasyon')
        self.eq = self.tab('Cihaz EQ')
        self.stems = self.tab('Enstrümanlar')
        self.build_main()
        self.build_calibration()
        self.build_eq()
        self.build_stems()
        self.root.bind('<KeyPress-F8>', lambda event: self.peek(True))
        self.root.bind('<KeyRelease-F8>', lambda event: self.peek(False))
        self.root.bind('<FocusOut>', lambda event: self.root.after(50, self.check_focus))
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(100, self.poll)

    def tab(self, title):
        frame = ttk.Frame(self.book, padding=18)
        self.book.add(frame, text=title)
        return frame

    def invoke(self, function, *args):
        def worker():
            try:
                function(*args)
            except Exception as error:
                self.queue.put(str(error))
        threading.Thread(target=worker, daemon=True).start()

    def button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command)
        button.pack(side='left', padx=(0, 8), pady=4)
        return button

    def scale(self, parent, label, low, high, value, callback):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=6)
        ttk.Label(row, text=label, width=24).pack(side='left')
        variable = tk.DoubleVar(value=value)
        shown = tk.StringVar(value=f'{value:.2f}')
        def change(raw):
            shown.set(f'{float(raw):.2f}')
            if not self.syncing:
                callback(float(raw))
        ttk.Scale(row, from_=low, to=high, variable=variable, command=change).pack(side='left', fill='x', expand=True, padx=10)
        ttk.Label(row, textvariable=shown, width=8, anchor='e').pack(side='right')
        return variable, shown

    def update(self, values):
        if self.syncing:
            return
        try:
            self.engine.update(values)
        except Exception as error:
            self.status.set(str(error))

    def build_main(self):
        self.desk = tk.Canvas(self.main, height=175, background='#e4e9e4', highlightthickness=0)
        self.desk.pack(fill='x', pady=(0, 12))
        self.desk.bind('<Configure>', lambda event: self.draw_desk())
        devices = ttk.Frame(self.main)
        devices.pack(fill='x')
        devices.columnconfigure(0, weight=1)
        devices.columnconfigure(1, weight=1)
        self.left_device = tk.StringVar()
        self.right_device = tk.StringVar()
        self.device_boxes = []
        for column, label, variable in [(0, 'Sol • Laptop çıkışı', self.left_device), (1, 'Sağ • HDMI çıkışı', self.right_device)]:
            ttk.Label(devices, text=label).grid(row=0,column=column,sticky='w')
            box = ttk.Combobox(devices, textvariable=variable, state='readonly')
            box.grid(row=1,column=column,sticky='ew',padx=(0,12))
            self.device_boxes.append(box)
        actions = ttk.Frame(self.main)
        actions.pack(fill='x', pady=12)
        self.profile = tk.StringVar(value='Desk Stereo')
        box = ttk.Combobox(actions, textvariable=self.profile, values=list(PROFILES), state='readonly', width=18)
        box.pack(side='left',padx=(0,12))
        box.bind('<<ComboboxSelected>>', lambda event: self.invoke(self.engine.set_profile, PROFILES[self.profile.get()]))
        self.button(actions, 'Başlat', lambda: self.invoke(self.engine.start, self.left_device.get(), self.right_device.get()))
        self.button(actions, 'Durdur ve geri dön', lambda: self.invoke(self.engine.stop))
        self.vars['master'] = self.scale(self.main,'Ana seviye',0,1,.5,lambda value:self.update({'master':value}))
        self.vars['width'] = self.scale(self.main,'Genişlik • 0 mono / 1 stereo',0,2,1,lambda value:self.update({'width':value}))
        row = ttk.Frame(self.main)
        row.pack(fill='x',pady=(12,0))
        for label, code in [('Sol','left'),('Sağ','right'),('İkisi','both'),('Merkez mono','mono')]:
            self.button(row, label, lambda mode=code:self.invoke(self.engine.test,mode))
        peek = ttk.Button(row,text='Miksin içine bak • basılı tut / F8', style='Accent.TButton')
        peek.pack(side='right')
        peek.bind('<ButtonPress-1>', lambda event:self.peek(True))
        peek.bind('<ButtonRelease-1>', lambda event:self.peek(False))
        peek.bind('<Leave>', lambda event:self.peek(False))
        self.meters = tk.StringVar()
        ttk.Label(self.main,textvariable=self.meters).pack(fill='x',pady=(8,0))
        ttk.Label(self.main,text='Şu an çalanlar',style='Section.TLabel').pack(anchor='w',pady=(10,2))
        columns=('app','title','state','route')
        self.playing=ttk.Treeview(self.main,columns=columns,show='headings',height=3)
        for key,title,width in (('app','Uygulama',110),('title','Çalan',430),('state','Durum',110),('route','Geçtiği yol',300)):
            self.playing.heading(key,text=title,anchor='w')
            self.playing.column(key,width=width,anchor='w',stretch=key=='title')
        self.playing.tag_configure('warning',foreground='#a33a1f')
        self.playing.tag_configure('desk',foreground='#245b54')
        self.playing.pack(fill='x')
        self.playing_note=tk.StringVar()
        ttk.Label(self.main,textvariable=self.playing_note,wraplength=980).pack(fill='x')

    def draw_desk(self):
        canvas = self.desk
        canvas.delete('all')
        width = max(canvas.winfo_width(),800)
        left, right, center = width*.2, width*.8, width*.5
        for x,name,device in [(left,'Laptop',self.current.get('left_device','')), (right,'Monitör',self.current.get('right_device',''))]:
            canvas.create_rectangle(x-65,27,x+65,100,fill='#f8faf7',outline='#48656b',width=2)
            if name == 'Laptop':
                canvas.create_polygon(x-65,104,x+65,104,x+78,119,x-78,119,fill='#b6c8c5',outline='#48656b')
            else:
                canvas.create_line(x,102,x,118,fill='#48656b',width=4)
                canvas.create_line(x-28,120,x+28,120,fill='#48656b',width=3)
            canvas.create_text(x,64,text=name,font=('DejaVu Sans',15,'bold'),fill='#24333a')
            sinks = self.current.get('sinks',[])
            active = next((s.get('state','') for s in sinks if s.get('name') == device),'Seçilmedi')
            canvas.create_text(x,134,text={'RUNNING':'Ses alıyor','IDLE':'Hazır','SUSPENDED':'Bekliyor'}.get(active,active),fill='#245b54',font=('DejaVu Sans',10))
            canvas.create_line(x,146,center,160,fill='#7b9591',dash=(4,4))
        canvas.create_oval(center-9,141,center+9,159,fill='#225e68',outline='')
        canvas.create_text(center,169,text='Dinleme noktası',fill='#24333a',font=('DejaVu Sans',10,'bold'))

    def build_calibration(self):
        ttk.Label(self.calibration,text='Zaman ve merkez dengesi',style='Section.TLabel').pack(anchor='w')
        ttk.Label(self.calibration,text='Erken gelen cihazı geciktirin. Mikrofonu oturduğunuz noktaya yerleştirin.',wraplength=900).pack(anchor='w',pady=(0,10))
        for side, title in [('left','Laptop'),('right','Monitör')]:
            self.vars[side+'.delay_ms'] = self.scale(self.calibration,title+' gecikme (ms)',0,150,0,lambda value,s=side:self.update({s:{'delay_ms':value}}))
            self.vars[side+'.gain_db'] = self.scale(self.calibration,title+' seviye (dB)',-24,6,0,lambda value,s=side:self.update({s:{'gain_db':value}}))
        row = ttk.Frame(self.calibration); row.pack(fill='x',pady=10)
        self.button(row,'Tekrarlanan tıklamalar',lambda:self.invoke(self.engine.test,'clicks'))
        self.button(row,'Merkez mono dinle',lambda:self.invoke(self.engine.test,'mono'))
        ttk.Separator(self.calibration).pack(fill='x',pady=8)
        ttk.Label(self.calibration,text='Fiziksel mikrofon',style='Section.TLabel').pack(anchor='w')
        self.microphone = tk.StringVar()
        self.microphone_box = ttk.Combobox(self.calibration,textvariable=self.microphone,state='readonly')
        self.microphone_box.pack(fill='x',pady=6)
        row = ttk.Frame(self.calibration); row.pack(fill='x')
        self.button(row,'Ölç',lambda:self.invoke(self.engine.calibrate,self.microphone.get()))
        self.apply_button = self.button(row,'Uygula ve yeniden ölç',lambda:self.invoke(self.engine.apply_calibration))
        self.cal_result = tk.StringVar(value='Henüz ölçüm yapılmadı. Mikrofon olmadan yukarıdaki kontrolleri kullanabilirsiniz.')
        ttk.Label(self.calibration,textvariable=self.cal_result,wraplength=900).pack(fill='x',pady=12)
        self.speaker_text = tk.StringVar()
        self.speaker_apply = None
        if SPEAKER_MEASUREMENT:
            self.build_speaker_measurement()
        row=ttk.Frame(self.calibration); row.pack(fill='x')
        self.saved = tk.StringVar(value='Masa ayarım')
        self.saved_box=ttk.Combobox(row,textvariable=self.saved,width=24)
        self.saved_box.pack(side='left',padx=(0,8))
        self.button(row,'Kalibrasyonu kaydet',lambda:self.invoke(self.engine.save_calibration,self.saved.get()))
        self.button(row,'Geri yükle',lambda:self.invoke(self.engine.restore_calibration,self.saved.get()))

    def build_speaker_measurement(self):
        ttk.Separator(self.calibration).pack(fill='x',pady=8)
        ttk.Label(self.calibration,text='Hoparlör tonu ve bas • mikrofonla tarama',style='Section.TLabel').pack(anchor='w')
        ttk.Label(self.calibration,text='Her cihaza ~3 sn tarama sesi çalınır. İki cihaz aynı tona getirilir, zayıf cihazın bası güçlü cihaza aktarılır.',wraplength=900).pack(anchor='w')
        row = ttk.Frame(self.calibration); row.pack(fill='x',pady=4)
        self.button(row,'Hoparlörleri ölç',lambda:self.invoke(self.engine.measure_speakers,self.microphone.get()))
        self.speaker_apply = self.button(row,'Düzeltmeyi uygula',lambda:self.invoke(self.engine.apply_speakers))
        self.button(row,'Düzeltmeyi kapat',lambda:self.invoke(self.engine.disable_speakers))
        self.speaker_text = tk.StringVar(value='Henüz hoparlör ölçümü yok.')
        ttk.Label(self.calibration,textvariable=self.speaker_text,wraplength=900).pack(fill='x',pady=(4,8))

    def build_eq(self):
        ttk.Label(self.eq,text='Cihaz başına parametrik EQ',style='Section.TLabel').pack(anchor='w')
        ttk.Label(self.eq,text='Başlangıç eğrisi düzdür. Pozitif kazançta ana seviyeyi düşürerek pay bırakın.').pack(anchor='w',pady=(0,15))
        self.eq_fields={}
        self.auto_fields={}
        for side,title in [('left','Laptop • sol'),('right','Monitör • sağ')]:
            group=ttk.LabelFrame(self.eq,text=title,padding=14); group.pack(fill='x',pady=8)
            row=ttk.Frame(group); row.pack(fill='x')
            bypass=tk.BooleanVar(); solo=tk.BooleanVar()
            ttk.Checkbutton(row,text='EQ bypass / önce',variable=bypass,command=lambda s=side,v=bypass:self.update({s:{'bypass':v.get()}})).pack(side='left',padx=8)
            ttk.Checkbutton(row,text='Solo',variable=solo,command=lambda s=side,v=solo:self.update({s:{'solo':v.get()}})).pack(side='left',padx=8)
            auto=tk.BooleanVar(); auto_text=tk.StringVar(value='Otomatik düzeltme yok')
            if SPEAKER_MEASUREMENT:
                ttk.Checkbutton(row,textvariable=auto_text,variable=auto,command=lambda s=side,v=auto:self.update({s:{'auto_eq_on':v.get()}})).pack(side='left',padx=8)
            self.auto_fields[side]=(auto,auto_text)
            fields=[]
            for number in range(3):
                row=ttk.Frame(group); row.pack(fill='x',pady=5)
                band=[]
                for label,value in [('Frekans (Hz)',[120,1000,6000][number]),('Kazanç (dB)',0),('Q',1)]:
                    ttk.Label(row,text=label).pack(side='left',padx=(0,6))
                    var=tk.StringVar(value=str(value)); band.append(var)
                    ttk.Entry(row,textvariable=var,width=9).pack(side='left',padx=(0,20))
                fields.append(band)
            self.eq_fields[side]=(fields,bypass,solo)
            ttk.Button(group,text='EQ uygula',command=lambda s=side:self.apply_eq(s)).pack(anchor='e')
        group=ttk.LabelFrame(self.eq,text='Bas yönetimi',padding=14); group.pack(fill='x',pady=8)
        row=ttk.Frame(group); row.pack(fill='x')
        ttk.Label(row,text='Bası gönder').pack(side='left',padx=(0,6))
        self.bass_to=tk.StringVar(value='Kapalı')
        box=ttk.Combobox(row,textvariable=self.bass_to,values=list(BASS),state='readonly',width=14)
        box.pack(side='left',padx=(0,16))
        box.bind('<<ComboboxSelected>>',lambda event:self.update({'bass_to':BASS[self.bass_to.get()]}))
        ttk.Label(row,text='Crossover (Hz)').pack(side='left',padx=(0,6))
        self.crossover=tk.StringVar(value='120')
        ttk.Entry(row,textvariable=self.crossover,width=7).pack(side='left',padx=(0,8))
        ttk.Button(row,text='Uygula',command=self.apply_crossover).pack(side='left')
        self.bass_text=tk.StringVar()
        ttk.Label(group,textvariable=self.bass_text,wraplength=900).pack(fill='x',pady=(6,0))
        self.eq_status=tk.StringVar()
        ttk.Label(self.eq,textvariable=self.eq_status,wraplength=900).pack(fill='x',pady=10)

    def apply_crossover(self):
        try:
            self.update({'crossover_hz':float(self.crossover.get().replace(',','.'))})
        except ValueError:
            self.status.set('Crossover için sayısal frekans girin.')

    def apply_eq(self, side):
        try:
            bands=[dict(zip(('frequency','gain_db','q'),map(lambda var:float(var.get()),band))) for band in self.eq_fields[side][0]]
            self.update({side:{'eq':bands}})
        except ValueError:
            self.status.set('EQ için sayısal frekans, kazanç ve Q girin.')

    def build_stems(self):
        ttk.Label(self.stems,text='Yerel şarkıyı masaya yerleştir',style='Section.TLabel').pack(anchor='w')
        ttk.Label(self.stems,text='htdemucs • Vokal, davul, bas ve diğer. Gitar genellikle Diğer grubunda kalır.').pack(anchor='w')
        row=ttk.Frame(self.stems); row.pack(fill='x',pady=8)
        self.button(row,'Demucs kur',lambda:self.invoke(self.engine.separation.install))
        self.button(row,'Modeli indir',lambda:self.invoke(self.engine.separation.download_model))
        self.button(row,'Yerel dosya seç ve ayır',self.choose_file)
        self.button(row,'İptal',self.engine.separation.cancel)
        self.job_text=tk.StringVar(value='Demucs kurulumu isteğe bağlıdır.')
        ttk.Label(self.stems,textvariable=self.job_text,wraplength=900).pack(fill='x')
        self.progress=ttk.Progressbar(self.stems,maximum=1)
        self.progress.pack(fill='x',pady=8)
        self.stage=tk.Canvas(self.stems,height=120,background='#e4e9e4',highlightthickness=0)
        self.stage.pack(fill='x',pady=8)
        self.stage.bind('<Configure>',lambda event:self.draw_tracks())
        self.stage.bind('<ButtonPress-1>',self.track_press)
        self.stage.bind('<B1-Motion>',self.track_drag)
        self.stage.bind('<ButtonRelease-1>',lambda event:setattr(self,'drag_track',None))
        for name,title in TRACKS.items():
            self.track_vars[name] = {}
            row=ttk.Frame(self.stems); row.pack(fill='x',pady=3)
            ttk.Label(row,text=title,width=8).pack(side='left')
            ttk.Label(row,text='Sol').pack(side='left')
            pan=tk.DoubleVar(value=0)
            self.track_vars[name]['pan']=pan
            ttk.Scale(row,from_=-1,to=1,variable=pan,command=lambda value,n=name:self.track_control(n,pan=float(value))).pack(side='left',fill='x',expand=True,padx=5)
            ttk.Label(row,text='Sağ').pack(side='left',padx=(0,15))
            ttk.Label(row,text='Seviye').pack(side='left')
            gain=tk.DoubleVar(value=1)
            self.track_vars[name]['gain']=gain
            ttk.Scale(row,from_=0,to=1.5,variable=gain,command=lambda value,n=name:self.track_control(n,gain=float(value))).pack(side='left',padx=5)
            for label,key in [('Sessiz','mute'),('Solo','solo')]:
                var=tk.BooleanVar()
                self.track_vars[name][key]=var
                ttk.Checkbutton(row,text=label,variable=var,command=lambda n=name,k=key,v=var:self.track_control(n,**{k:v.get()})).pack(side='left',padx=5)
        row=ttk.Frame(self.stems); row.pack(fill='x',pady=8)
        self.button(row,'Hazır parçaları aç',self.open_stems)
        self.button(row,'Oynat',lambda:self.mix_call('pause',False))
        self.button(row,'Duraklat',lambda:self.mix_call('pause',True))
        self.compare=tk.BooleanVar()
        ttk.Checkbutton(row,text='Orijinali dinle',variable=self.compare,command=lambda:self.mix_call('compare_original',self.compare.get())).pack(side='left')
        self.seek=tk.DoubleVar(value=0)
        self.seek_scale=ttk.Scale(self.stems,from_=0,to=1,variable=self.seek)
        self.seek_scale.pack(fill='x')
        self.seek_scale.bind('<ButtonRelease-1>',lambda event:self.mix_call('seek',self.seek.get()))
        self.position=tk.StringVar(value='0.0 / 0.0 saniye')
        ttk.Label(self.stems,textvariable=self.position).pack(anchor='e')

    def choose_file(self):
        path=filedialog.askopenfilename(title='Yerel ses dosyası seç',filetypes=[('Ses dosyaları','*.wav *.flac *.mp3 *.ogg *.m4a'),('Tüm dosyalar','*')])
        if path:
            self.original=path
            self.invoke(self.engine.separation.separate,path)

    def open_stems(self):
        path=self.last_output or filedialog.askdirectory(title='Dört WAV içeren klasör')
        if path:
            self.invoke(self.engine.play_stems,path,self.original or None)

    def mix_call(self, method, *args):
        mixer=getattr(self.engine,'mixer',None)
        if mixer is None:
            self.status.set('Önce ayrılmış dört parçayı açın.')
            return
        try:
            getattr(mixer,method)(*args)
        except Exception as error:
            self.status.set(str(error))

    def track_control(self,name,**settings):
        if self.syncing:
            return
        mixer=getattr(self.engine,'mixer',None)
        if mixer is not None:
            mixer.set_track(name,**settings)
            self.draw_tracks()

    def draw_tracks(self):
        self.stage.delete('all')
        width=max(300,self.stage.winfo_width())
        self.stage.create_text(20,15,text='Laptop',anchor='w',fill='#24333a')
        self.stage.create_text(width-20,15,text='Monitör',anchor='e',fill='#24333a')
        mixer=getattr(self.engine,'mixer',None)
        if mixer is None:
            self.stage.create_text(width/2,65,text='Parçaları açtıktan sonra sesleri burada sürükleyin.',fill='#48656b')
            return
        controls=mixer.status().get('tracks',mixer.controls)
        for index,(name,title) in enumerate(TRACKS.items()):
            x=60+(width-120)*(controls[name]['pan']+1)/2
            y=39+index*23
            self.stage.create_oval(x-5,y-5,x+5,y+5,fill='#225e68',outline='',tags=(name,))
            self.stage.create_text(x+10,y,text=title,anchor='w',fill='#24333a',tags=(name,))

    def track_press(self,event):
        items=self.stage.find_closest(event.x,event.y)
        if items:
            for tag in self.stage.gettags(items[0]):
                if tag in TRACKS:
                    self.drag_track=tag

    def track_drag(self,event):
        if self.drag_track:
            pan=max(-1,min(1,2*(event.x-60)/max(1,self.stage.winfo_width()-120)-1))
            self.track_control(self.drag_track,pan=pan)

    def show_playing(self, rows):
        values=[(r['app'],r['title'],r['state'],('⚠ ' if r['warning'] else '')+r['route'],
                 'warning' if r['warning'] else 'desk' if r['on_desk'] else '') for r in rows]
        if values == getattr(self,'_last_playing',None):
            return
        self._last_playing=values
        self.playing.delete(*self.playing.get_children())
        for *cells,tag in values:
            self.playing.insert('', 'end', values=cells, tags=(tag,) if tag else ())
        if not rows:
            self.playing_note.set('Şu an ses çalan uygulama yok.')
        elif any(r['warning'] for r in rows):
            self.playing_note.set('⚠ İşaretli uygulama masa düzeninin dışında çalıyor. Başka bir program onu taşımış olabilir; Desk Stereo profilini yeniden seçin.')
        else:
            self.playing_note.set('')

    def switch_server(self, target):
        name = {'pulseaudio':'PulseAudio','pipewire':'PipeWire'}[target]
        if not messagebox.askyesno('Ses sunucusu', f'{name} başlatılacak. Tüm uygulamaların sesi birkaç saniye kesilecek. '
                                   'Başarısız olursa önceki sunucuya otomatik dönülür. Devam edilsin mi?'):
            return
        self.invoke(self.engine.switch_server, target)

    def peek(self, enabled):
        self.update({'peek':enabled})

    def check_focus(self):
        if self.root.focus_displayof() is None:
            self.peek(False)

    def diagnose(self):
        window=tk.Toplevel(self.root); window.title('Desk Stereo • Tanılama'); window.geometry('850x600')
        text=tk.Text(window,wrap='word',font=('DejaVu Sans Mono',10)); text.pack(fill='both',expand=True)
        try:
            text.insert('end',json.dumps(self.engine.diagnose(),ensure_ascii=False,indent=2,default=str))
        except Exception as error:
            text.insert('end',str(error))
        text.configure(state='disabled')

    def poll(self):
        try:
            self.current=self.engine.state()
            while not self.queue.empty():
                # Hata mesajı bir sonraki yenilemede silinmesin; 8 saniye görünür kalsın.
                self.error = self.queue.get_nowait()
                self.error_until = time.monotonic()+8
            if self.error and time.monotonic() < self.error_until:
                self.status.set('⚠ '+self.error)
            else:
                running = self.current.get('running')
                hint = '' if running else ' • Ses için önce Başlat’a basın.'
                self.status.set(str(self.current.get('status','Hazır'))+hint)
            sinks=self.current.get('sinks',[])
            names=[s['name'] for s in sinks if 'HARDWARE' in s.get('flags',[]) and not s['name'].startswith('desk_')]
            for box in self.device_boxes:
                box['values']=names
            for var,key in [(self.left_device,'left_device'),(self.right_device,'right_device')]:
                if not var.get() and self.current.get(key):
                    var.set(self.current[key])
            sources=[s['name'] for s in self.current.get('sources',[]) if not s['name'].endswith('.monitor') and s.get('monitor_of_sink') in (None,4294967295,'4294967295')]
            self.microphone_box['values']=sources
            if not self.microphone.get() and sources:
                self.microphone.set(sources[0])
            self.syncing=True
            settings=self.current.get('settings',{})
            for label,code in PROFILES.items():
                if code==self.current.get('profile'):
                    self.profile.set(label)
            for side,(fields,bypass,solo) in self.eq_fields.items():
                values=settings.get(side,{})
                bypass.set(values.get('bypass',False))
                solo.set(values.get('solo',False))
                bands=values.get('eq',[])
                if bands != self.last_eq.get(side):
                    for i,band in enumerate(fields):
                        spec=bands[i] if i<len(bands) else {'frequency':[120,1000,6000][i],'gain_db':0,'q':1}
                        for var,key in zip(band,('frequency','gain_db','q')):
                            var.set(str(spec[key]))
                    self.last_eq[side]=bands
            for side,(auto,auto_text) in self.auto_fields.items():
                values=settings.get(side,{})
                bands=values.get('auto_eq',[])
                auto.set(bool(values.get('auto_eq_on')))
                hp=values.get('highpass_hz',0)
                auto_text.set((f'Otomatik düzeltme ({len(bands)} bant)' if bands else 'Otomatik düzeltme yok')+(f' • koruma {hp:.0f} Hz altı' if hp else ''))
            for label,code in BASS.items():
                if code==settings.get('bass_to',''):
                    self.bass_to.set(label)
            if self.root.focus_get() is None or 'entry' not in str(self.root.focus_get()):
                self.crossover.set(f"{settings.get('crossover_hz',120):.0f}")
            target=settings.get('bass_to','')
            self.bass_text.set('Bas aktarımı kapalı.' if not target else
                f"{settings.get('crossover_hz',120):.0f} Hz altındaki bas {'monitörden laptopa' if target=='left' else 'laptoptan monitöre'} aktarılıyor (LR4 crossover).")
            speaker=self.current.get('speakers') or {}
            if speaker:
                self.speaker_text.set(speaker.get('message',''))
            if self.speaker_apply is not None:
                self.speaker_apply['state']='normal' if speaker.get('valid') else 'disabled'
            for key,(variable,shown) in self.vars.items():
                parts=key.split('.')
                value=settings.get(parts[0],{}) .get(parts[1]) if len(parts)==2 else settings.get(key)
                if value is not None:
                    variable.set(value); shown.set(f'{value:.2f}')
            self.syncing=False
            dsp=self.current.get('dsp',{})
            self.meters.set(f"Tepe {float(dsp.get('peak',0)):.3f} • Kazanç payı {float(dsp.get('headroom_db',0)):.1f} dB")
            self.eq_status.set('Kırpılma riski var. Ana seviyeyi azaltın.' if dsp.get('risk') else 'Kazanç payı uygun.')
            result=self.current.get('calibration') or {}
            if isinstance(result,dict) and result:
                self.cal_result.set(result.get('message') or result.get('reason') or str(result))
            self.apply_button['state']='normal' if isinstance(result,dict) and result.get('valid') else 'disabled'
            self.saved_box['values']=self.engine.list_calibrations()
            job=self.engine.separation.status()
            self.job_text.set(job.get('message',''))
            self.progress['value']=job.get('progress') or 0
            if job.get('output_dir'):
                self.last_output=job['output_dir']
            mixer=getattr(self.engine,'mixer',None)
            if mixer:
                state=mixer.status()
                self.syncing=True
                for name,controls in state['tracks'].items():
                    for key,value in controls.items():
                        self.track_vars[name][key].set(value)
                self.compare.set(state['original'])
                self.syncing=False
                duration=state.get('duration',0)
                position=state.get('position',0)
                self.seek_scale['to']=max(1,duration)
                if self.root.focus_get() != self.seek_scale:
                    self.seek.set(position)
                self.position.set(f'{position:.1f} / {duration:.1f} saniye')
            server=self.current.get('server_name','')
            self.server_text.set('Ses sunucusu: '+('PipeWire' if 'PipeWire' in server else 'PulseAudio' if server else 'bulunamadı'))
            self.show_playing(self.current.get('now_playing') or [])
            self.draw_desk()
            self.draw_tracks()
        except Exception as error:
            self.syncing=False
            self.status.set(str(error))
        self.root.after(750,self.poll)

    def close(self):
        self.peek(False)
        try:
            self.engine.close()
        finally:
            self.root.destroy()


def run(engine):
    Window(engine).root.mainloop()
