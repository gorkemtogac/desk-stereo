"""Restore owned routes if the UI process disappears unexpectedly."""
from pathlib import Path
import sys
import time
from .routing import Routing

def identity(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]
    except FileNotFoundError:
        return None

def main():
    pid, expected, directory = sys.argv[1:]
    while identity(pid) == expected:
        time.sleep(.5)
    try:
        Routing(directory).recover()
    except Exception as error:
        (Path(directory)/'recovery-error.log').write_text(str(error))

if __name__ == '__main__':
    main()
