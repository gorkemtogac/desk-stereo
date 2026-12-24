import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import subprocess


def main():
    parser = argparse.ArgumentParser(description='Desk Stereo — desktop audio for Linux')
    parser.add_argument('--diagnose',action='store_true',help='Show audio server and routing details as JSON')
    parser.add_argument('--recover',action='store_true',help='Remove only Desk Stereo resources and restore the previous output')
    parser.add_argument('--hardware-test',action='store_true',help='Run the interactive hardware acceptance test')
    parser.add_argument('--sunucu',choices=['durum','pulseaudio','pipewire'],help='Use durum to show server status or select a server to switch to while the app is closed')
    parser.add_argument('--video-dakika',type=float,default=None,metavar='MINUTES',help='Video test duration in minutes (0 to skip)')
    args = parser.parse_args()
    from .routing import Routing, command, pulse_list
    directory = Path(os.environ.get('DESK_STATE_DIR',Path.home()/'.local/state/desk-stereo'))
    directory.mkdir(parents=True,exist_ok=True)
    if args.diagnose:
        routing = Routing(directory)
        report = routing.snapshot()
        for key,read in [('server',lambda:json.loads(command('pactl','-f','json','info'))),('streams',lambda:pulse_list('sink-inputs')),('modules',lambda:pulse_list('modules'))]:
            try:
                report[key] = read()
            except Exception as error:
                report[key] = {'error':str(error)}
        print(json.dumps(report,ensure_ascii=False,indent=2,default=str))
        return
    if args.sunucu == 'durum':
        from . import server
        print(json.dumps(server.status(),ensure_ascii=False,indent=2))
        return
    lock = (directory/'application.lock').open('w')
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        print('Desk Stereo is already running. Use the existing window.')
        return
    if args.sunucu:
        from . import server
        print(server.switch(args.sunucu))
        return
    if args.recover:
        Routing(directory).recover()
        print('Desk Stereo resources removed. Previous output restored.')
        return
    from .guardian import identity
    subprocess.Popen([sys.executable, '-m', 'desk_stereo.guardian', str(os.getpid()), identity(os.getpid()), str(directory)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    from .engine import Engine
    engine = Engine(directory)
    def shutdown(*unused):
        engine.close()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        if args.hardware_test:
            from .hardware import run
            run(engine,None if args.video_dakika is None else args.video_dakika*60)
        else:
            if os.environ.get('DESK_UI') == 'tk':
                from .ui import run
            else:
                try:
                    from .gtk_ui import run
                except (ImportError, ValueError):
                    from .ui import run
            run(engine)
    finally:
        engine.close()

if __name__ == '__main__':
    main()
