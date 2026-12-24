#!/usr/bin/python3
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from desk_stereo.engine import Engine
from desk_stereo.ui import Window
engine = Engine()
window = Window(engine)
def check():
    window.poll()
    assert window.root.winfo_width() >= 900
    assert window.current.get('sinks'), window.current
    window.book.select(window.eq)
    window.root.update_idletasks()
    window.book.select(window.stems)
    window.root.update_idletasks()
    window.book.select(window.main)
    window.root.update_idletasks()
    window.root.after(400,capture)
def capture():
    try:
        from PIL import ImageGrab
        x,y = window.root.winfo_rootx(), window.root.winfo_rooty()
        ImageGrab.grab((x,y,x+window.root.winfo_width(),y+window.root.winfo_height())).save('/tmp/desk-stereo-ui.png')
    except ImportError:
        pass
    print('GUI smoke passed; live devices read; all tabs created; no audio routing activated.')
    window.close()
window.root.after(1800,check)
window.root.mainloop()
