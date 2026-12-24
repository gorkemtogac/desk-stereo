#!/usr/bin/python3
"""Donanım kabul testini kaynak klasöründen başlatır.

Kurulu sürümde eşdeğeri:  desk-stereo --hardware-test [--video-dakika N]
Bu betik aynı tek-örnek kilidini, kurtarma bekçisini ve raporu kullanır.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desk_stereo.__main__ import main  # noqa: E402

if __name__ == '__main__':
    sys.argv = [sys.argv[0], '--hardware-test', *sys.argv[1:]]
    main()
