"""Application coordinator. DSP lives in a killable child process."""
import copy
import json
import multiprocessing as mp
import os
from pathlib import Path
import threading
import time
import numpy as np
from .audio import Stream
from .dsp import Processor, DEFAULTS
from .calibration import build_probe, analyze
from . import speakers
from .songeq import SongEQ
from .stems import SeparationJob, StemMixer
from .routing import Routing


def audio_worker(input_name, bus_name, settings, commands, events):
    # PR_SET_PDEATHSIG kullanılmaz: Linux bu sinyali süreci başlatan İŞ PARÇACIĞI bitince
    # gönderir. Arayüz start() çağrısını kısa ömürlü bir iş parçacığında yaptığı için işçi
    # hemen ölüyordu. Bunun yerine her 10 ms'lik blokta üst sürecin yaşadığı kontrol edilir.
    parent = os.getppid()
    streams = []
    try:
        capture = Stream(input_name+'.monitor',record=True)
        streams.append(capture)
        output = Stream(bus_name)
        streams.append(output)
        dsp = Processor()
        dsp.configure(settings)
        events.put(('ready',None))
        count = 0
        while os.getppid() == parent:
            while not commands.empty():
                dsp.configure(commands.get_nowait())
            samples = capture.read(480)
            output.write(dsp.process(samples))
            count += 1
            if count % 25 == 0:
                events.put(('meter',dsp.status))
    except Exception as error:
        events.put(('error',str(error)))
    finally:
        for stream in streams:
            stream.close()


def play_audio(device, samples):
    output = Stream(device)
    try:
        for start in range(0,len(samples),480):
            output.write(samples[start:start+480])
        output.write(np.zeros((4800,2),dtype=np.float32))
        time.sleep(.15)
    finally:
        output.close()


def measure_audio(device, source, result_queue):
    recording = []
    capture = Stream(source,record=True,channels=1)
    probe, plan = build_probe()
    # Both speaker probes are scheduled in the same output stream. Capture remains continuous.
    player = threading.Thread(target=play_audio,args=(device,probe),daemon=True)
    player.start()
    try:
        for _ in range((len(probe)+96000)//480):
            recording.append(capture.read(480))
        result_queue.put(analyze(np.concatenate(recording),plan))
    except Exception as error:
        result_queue.put({'valid':False,'reason':str(error)})
    finally:
        capture.close()


def measure_speaker_audio(device, source, result_queue, internal_mic=False):
    recording = []
    capture = Stream(source,record=True,channels=1)
    audio, plan = speakers.build_plan()
    player = threading.Thread(target=play_audio,args=(device,audio),daemon=True)
    player.start()
    try:
        for _ in range((len(audio)+96000)//480):
            recording.append(capture.read(480))
        result_queue.put(speakers.analyze(np.concatenate(recording),plan,internal_mic=internal_mic))
    except Exception as error:
        result_queue.put({'kind':'speakers','valid':False,'reason':str(error),'message':str(error)+' Previous settings kept.'})
    finally:
        capture.close()


class Engine:
    def __init__(self, state_dir=None):
        self.directory = Path(state_dir or Path.home()/'.local/state/desk-stereo')
        self.directory.mkdir(parents=True,exist_ok=True)
        self.config_path = self.directory/'settings.json'
        self.settings = copy.deepcopy(DEFAULTS)
        self.devices = {'left':'','right':''}
        if self.config_path.exists():
            data = json.loads(self.config_path.read_text())
            processor = Processor()
            processor.configure(data.get('settings',{}))
            self.settings = processor.settings
            self.settings['peek'] = False
            self.devices.update(data.get('devices',{}))
        self.routing = Routing(self.directory)
        self.commands, self.events = mp.Queue(), mp.Queue()
        self.worker = None
        self.status = 'Select devices and press Start.'
        self.dsp_status = {}
        self.calibration = {}
        self.calibration_process = None
        self.calibration_queue = mp.Queue()
        self.speaker_result = {}
        self.speaker_process = None
        self.speaker_queue = mp.Queue()
        self.separation = SeparationJob()
        self.mixer = None
        self.player_thread = None
        self.player_stop = threading.Event()
        self.tests = []
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.monitor = threading.Thread(target=self._monitor,daemon=True)
        self.monitor.start()
        self.song = SongEQ(self._apply_song)
        if self.settings.get('song_eq_on') and not self.song.start():
            self.update({'song_eq_on':False})

    def _save(self):
        temporary = self.config_path.with_suffix('.tmp')
        saved = copy.deepcopy(self.settings)
        saved['peek'] = False
        temporary.write_text(json.dumps({'settings':saved,'devices':self.devices},ensure_ascii=False,indent=2))
        temporary.replace(self.config_path)

    def start(self,left,right):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return
            if not left or not right or left == right:
                raise ValueError('Select two different physical outputs.')
            try:
                self.routing.start(left,right)
                self.commands, self.events = mp.Queue(), mp.Queue()
                self.worker = mp.Process(target=audio_worker,args=(self.routing.input_name,self.routing.bus_name,self.settings,self.commands,self.events),daemon=True)
                self.worker.start()
                event,value = self.events.get(timeout=8)
                if event != 'ready':
                    raise RuntimeError(value)
                self.routing.activate()
                self.devices = {'left':left,'right':right}
                self._save()
                self.status = 'Desk Stereo is ready.'
            except Exception:
                self.stop()
                raise

    def stop(self):
        with self.lock:
            self.player_stop.set()
            if self.mixer:
                self.mixer.pause(True)
            if self.calibration_process and self.calibration_process.is_alive():
                self.calibration_process.terminate()
                self.calibration_process.join(2)
            if self.calibration_process:
                self.calibration_process = None
                self.update(self.measure_previous)
                self.calibration = {'valid':False,'reason':'Measurement canceled. Previous settings kept.'}
            if self.speaker_process:
                if self.speaker_process.is_alive():
                    self.speaker_process.terminate()
                    self.speaker_process.join(2)
                self.speaker_process = None
                self.update(self.speaker_previous)
                self.speaker_result = {'kind':'speakers','valid':False,'message':'Speaker measurement canceled. Previous settings kept.'}
            for process in self.tests:
                if process.is_alive():
                    process.terminate()
                process.join(2)
            self.tests.clear()
            if self.worker:
                self.worker.terminate()
                self.worker.join(3)
                self.worker = None
            self.routing.stop()
            if self.player_thread:
                self.player_thread.join(2)
            self.status = 'Stopped. Previous audio output restored.'

    def set_profile(self,profile):
        with self.lock:
            self.routing.set_profile(profile)

    def update(self,settings):
        with self.lock:
            checker = Processor()
            checker.configure(self.settings)
            checker.configure(settings)
            self.settings = checker.settings
            if self.worker:
                self.commands.put(settings)
            self._save()

    def _apply_song(self,profile,bands,preamp):
        self.update({'song_eq':bands,'song_preamp_db':preamp})

    def set_song_eq(self,enabled):
        """Şarkıya göre EQ'yu aç/kapat. Kapatınca tür eğrisi ve ön kazanç kalkar."""
        if enabled:
            if not self.song.start():
                raise RuntimeError(self.song.status()['message'])
            self.update({'song_eq_on':True})
        else:
            self.song.stop()
            self.update({'song_eq_on':False,'song_eq':[],'song_preamp_db':0.})

    def _require_desk(self):
        if not self.worker or not self.worker.is_alive():
            raise RuntimeError('Start the audio engine first.')
        if self.routing.snapshot().get('profile') != 'desk':
            raise RuntimeError('Select the Desk Stereo profile first.')

    def test(self,mode):
        self._require_desk()
        rate = 48000
        audio = np.zeros((rate*4,2),dtype=np.float32)
        if mode == 'clicks':
            for start in range(rate//2,len(audio),rate//2):
                length = 240
                pulse = np.sin(np.arange(length)*2*np.pi*1400/rate)*np.hanning(length)*.15
                audio[start:start+length] = pulse[:,None]
        else:
            t = np.arange(rate*2)/rate
            tone = .12*np.sin(2*np.pi*440*t)*np.minimum(1,t/.04)*np.minimum(1,(2-t)/.04)
            channels = [0] if mode=='left' else [1] if mode=='right' else [0,1]
            for channel in channels:
                audio[rate//2:rate//2+len(tone),channel] = tone
        process = mp.Process(target=play_audio,args=(self.routing.input_name,audio),daemon=True)
        process.start()
        self.tests.append(process)

    def calibrate(self,source):
        self._require_desk()
        sources = self.routing.snapshot().get('sources',[])
        selected = next((s for s in sources if s['name']==source),None)
        if not selected or source.endswith('.monitor') or selected.get('monitor_of_sink') not in (None,4294967295,'4294967295'):
            raise ValueError('Select a physical microphone. Monitor sources cannot be used for measurement.')
        if selected.get('mute'):
            raise ValueError('The selected microphone is muted. Unmute it in system sound settings.')
        if self.calibration_process and self.calibration_process.is_alive():
            raise RuntimeError('Measurement in progress.')
        if self.mixer:
            self.mixer.pause(True)
        self.measure_source = source
        self.measure_previous = copy.deepcopy(self.settings)
        self.update({'width':1,'peek':False,'left':{'mute':False,'solo':False},'right':{'mute':False,'solo':False}})
        self.calibration = {'valid':False,'message':'Measuring. Pause audio in other apps.'}
        self.calibration_queue = mp.Queue()
        self.calibration_process = mp.Process(target=measure_audio,args=(self.routing.input_name,source,self.calibration_queue),daemon=True)
        self.calibration_process.start()
        self.measure_deadline = time.monotonic()+25

    def _microphone(self, source):
        sources = self.routing.snapshot().get('sources',[])
        selected = next((s for s in sources if s['name']==source),None)
        if not selected or source.endswith('.monitor') or selected.get('monitor_of_sink') not in (None,4294967295,'4294967295'):
            raise ValueError('Select a physical microphone. Monitor sources cannot be used for measurement.')
        if selected.get('mute'):
            raise ValueError('The selected microphone is muted. Unmute it in system sound settings.')
        return selected

    def measure_speakers(self,source):
        """Her cihaza ayrı tarama çalar; tek kayıtta frekans yanıtını ölçer (~16 sn)."""
        self._require_desk()
        selected = self._microphone(source)
        if (self.speaker_process and self.speaker_process.is_alive()) or (self.calibration_process and self.calibration_process.is_alive()):
            raise RuntimeError('Measurement in progress.')
        if self.mixer:
            self.mixer.pause(True)
        internal = 'internal' in str(selected.get('active_port','')).lower()
        self.speaker_previous = copy.deepcopy(self.settings)
        neutral = {'width':1,'peek':False,'bass_to':''}
        for side in ('left','right'):
            neutral[side] = {'mute':False,'solo':False,'bypass':True,'highpass_hz':0,'delay_ms':0}
        self.update(neutral)
        self.speaker_result = {'kind':'speakers','valid':False,'message':'Playing sweeps (~16 s). Keep quiet and hold the mic still.'}
        self.speaker_queue = mp.Queue()
        self.speaker_process = mp.Process(target=measure_speaker_audio,args=(self.routing.input_name,source,self.speaker_queue,internal),daemon=True)
        self.speaker_process.start()
        self.speaker_deadline = time.monotonic()+40

    def apply_speakers(self):
        result = self.speaker_result
        if not result.get('valid'):
            raise ValueError('No reliable speaker measurement to apply.')
        bass = result['bass']
        change = {'bass_to':bass['bass_to'],'crossover_hz':bass['crossover_hz']}
        for side in ('left','right'):
            change[side] = {'auto_eq':result[side]['bands'],'auto_eq_on':True,'highpass_hz':bass[side]['highpass_hz']}
        self.update(change)

    def disable_speakers(self):
        self.update({'bass_to':'','left':{'auto_eq_on':False,'highpass_hz':0},'right':{'auto_eq_on':False,'highpass_hz':0}})

    def apply_calibration(self):
        if not self.calibration.get('valid'):
            raise ValueError('No reliable measurement to apply.')
        result = self.calibration
        change = {}
        for side in ('left','right'):
            change[side] = {'delay_ms':self.settings[side]['delay_ms']+result['suggested_'+side+'_delay_ms']}
        # Correct relative level by attenuating the louder device.
        difference = result.get('level_difference_db',0)
        louder = 'right' if difference>0 else 'left'
        change[louder]['gain_db'] = self.settings[louder]['gain_db']-abs(difference)
        self.update(change)
        self.calibrate(self.measure_source)

    def save_calibration(self,name):
        if not self.calibration.get('valid'):
            raise ValueError('Complete a reliable measurement first.')
        if not name.strip():
            raise ValueError('Enter a calibration name.')
        path = self.directory/'calibrations.json'
        saved = json.loads(path.read_text()) if path.exists() else {}
        saved[name] = {'settings':self.settings,'measurement':self.calibration}
        path.write_text(json.dumps(saved,ensure_ascii=False,indent=2))

    def list_calibrations(self):
        path = self.directory/'calibrations.json'
        return list(json.loads(path.read_text())) if path.exists() else []

    def restore_calibration(self,name):
        saved = json.loads((self.directory/'calibrations.json').read_text())[name]
        self.update(saved['settings'])
        self.calibration = saved['measurement']

    def latest_stems(self):
        """Önbellekteki en son ayrılmış şarkı: (klasör, kaynak dosya adı) ya da (None, '')."""
        cache = self.separation.cache_dir
        best = None
        for folder in (cache.glob('*') if cache.exists() else []):
            if folder.is_dir() and all((folder/f'{n}.wav').exists() for n in ('vocals','drums','bass','other')):
                if best is None or folder.stat().st_mtime > best.stat().st_mtime:
                    best = folder
        if best is None:
            return None, ''
        try:
            source = json.loads((best/'manifest.json').read_text()).get('source','')
        except (OSError, ValueError):
            source = ''
        return str(best), Path(source).name if source else best.name[:12]

    def play_stems(self,directory,original=None):
        self._require_desk()
        self.player_stop.set()
        if self.player_thread:
            self.player_thread.join(2)
            if self.player_thread.is_alive():
                raise RuntimeError('Previous player is closing. Try again.')
        self.status = 'Loading stems…'
        self.mixer = StemMixer.from_directory(directory,original_path=original,rate=48000)
        self.status = 'Four stems loaded. Press Play.' + (f' {self.mixer.original_error}' if self.mixer.original_error else '')
        self.player_stop = threading.Event()
        stop = self.player_stop
        def play():
            stream = None
            try:
                stream = Stream(self.routing.input_name,app_name="Desk Stereo Local Player")
                while not stop.is_set():
                    stream.write(self.mixer.render(480))
            except Exception as error:
                self.status = str(error)
            finally:
                if stream:
                    stream.close()
        self.player_thread = threading.Thread(target=play,daemon=True)
        self.player_thread.start()

    def _monitor(self):
        while not self.closed.wait(.25):
            with self.lock:
                try:
                    if self.worker:
                        while not self.events.empty():
                            event,value = self.events.get_nowait()
                            if event=='meter':
                                self.dsp_status = value
                            elif event=='error':
                                self.stop()
                                self.status = 'Audio engine stopped. '+value
                        if self.worker and not self.worker.is_alive():
                            self.stop()
                            self.status = 'Audio engine stopped. Previous output restored.'
                        self.routing.tick()
                    if self.speaker_process:
                        if not self.speaker_queue.empty():
                            self.speaker_result = self.speaker_queue.get_nowait()
                            self.speaker_process.join(2)
                            self.speaker_process = None
                            self.update(self.speaker_previous)
                        elif time.monotonic()>self.speaker_deadline:
                            self.speaker_process.terminate()
                            self.speaker_process.join(2)
                            self.speaker_process = None
                            self.update(self.speaker_previous)
                            self.speaker_result = {'kind':'speakers','valid':False,'message':'Speaker measurement timed out. Previous settings kept.'}
                    if self.calibration_process:
                        if not self.calibration_queue.empty():
                            self.calibration = self.calibration_queue.get_nowait()
                            self.calibration_process.join(2)
                            self.calibration_process = None
                            self.update(self.measure_previous)
                        elif time.monotonic()>self.measure_deadline:
                            self.calibration_process.terminate()
                            self.calibration_process.join(2)
                            self.calibration_process = None
                            self.update(self.measure_previous)
                            self.calibration = {'valid':False,'reason':'Measurement timed out. Previous settings kept.'}
                except Exception as error:
                    self.status = str(error)

    def state(self):
        with self.lock:
            try:
                state = self.routing.snapshot()
            except Exception as error:
                state = {'running':False,'sinks':[],'sources':[],'profile':'desk','status':str(error)}
            state.update(settings=copy.deepcopy(self.settings),dsp=self.dsp_status,calibration=self.calibration,speakers=self.speaker_result,song_eq=self.song.status(),stems=self.separation.status())
            state['status'] = self.status+' '+state.get('status','')
            state.setdefault('left_device',self.devices['left'])
            state.setdefault('right_device',self.devices['right'])
            desk_active = bool(state.get('running')) and state.get('profile') == 'desk' and 'Desk Stereo is on' in state['status']
        rows = self.now_playing(state.get('input',''), desk_active, state.get('sinks'),
                                state.get('left_device'), state.get('right_device'))
        song = state['song_eq']
        for row in rows:  # hangi kanala tür profili uygulanıyor
            row['eq'] = song['profile'] if song.get('enabled') and song.get('player') and \
                row['app'].lower().startswith(song['player']) else ''
        state['now_playing'] = rows
        return state

    def now_playing(self, desk_input='', desk_active=False, sinks=None, left='', right=''):
        """Çalan uygulamalar ve geçtikleri yol; 1,5 sn önbellekli, motor kilidi dışında."""
        from . import nowplaying
        now = time.monotonic()
        cache = getattr(self, '_now_cache', None)
        if cache and now - cache[0] < 1.5 and cache[1] == (desk_input, desk_active):
            return cache[2]
        try:
            rows = nowplaying.collect(desk_input, desk_active, sinks=sinks or None,
                                      left=left or nowplaying.LEFT, right=right or nowplaying.RIGHT)
        except Exception as error:
            rows = [{'app':'—','title':str(error),'state':'','route':'','on_desk':False,'warning':False}]
        self._now_cache = (now, (desk_input, desk_active), rows)
        return rows

    def diagnose(self):
        state = self.state()
        from . import server
        state['audio_server'] = server.status()
        return state

    def switch_server(self, target):
        from . import server
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise RuntimeError('Click Stop and restore before switching servers.')
            left = self.devices.get('left') or self.routing.left_device or server.LEFT
            right = self.devices.get('right') or self.routing.right_device or server.RIGHT
            self.status = 'Switching audio servers. Audio will pause for a few seconds…'
            message = server.switch(target, left, right, log=lambda text: setattr(self, 'status', text))
            self.routing._last_scan = 0
            self.status = message
            return message

    def close(self):
        self.closed.set()
        self.song.stop()
        self.separation.cancel()
        self.stop()
