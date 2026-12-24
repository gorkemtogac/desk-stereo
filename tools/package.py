#!/usr/bin/python3
"""Build source archive and a dependency-declaring Debian package."""
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
root = Path(__file__).resolve().parents[1]
dist = root/'dist'
dist.mkdir(exist_ok=True)
with tarfile.open(dist/'desk-stereo-0.1.0.tar.gz','w:gz') as archive:
    for path in root.iterdir():
        if path.name not in ('dist','.git'):
            archive.add(path,arcname='desk-stereo/'+path.name,filter=lambda info: None if '__pycache__' in info.name or info.name.endswith('.pyc') else info)
with tempfile.TemporaryDirectory(prefix='desk-package-') as staging:
    base=Path(staging)
    app=base/'usr/share/desk-stereo'
    app.mkdir(parents=True)
    shutil.copytree(root/'desk_stereo',app/'desk_stereo',ignore=shutil.ignore_patterns('__pycache__'))
    binary=base/'usr/bin/desk-stereo'
    binary.parent.mkdir(parents=True)
    binary.write_text('#!/bin/sh\nexport PYTHONPATH=/usr/share/desk-stereo${PYTHONPATH:+:$PYTHONPATH}\nexec /usr/bin/python3 -m desk_stereo "$@"\n')
    binary.chmod(0o755)
    desktop=base/'usr/share/applications/desk-stereo.desktop'
    desktop.parent.mkdir(parents=True)
    desktop.write_text('[Desktop Entry]\nType=Application\nName=Desk Stereo\nExec=desk-stereo\nIcon=audio-speakers\nTerminal=false\nCategories=AudioVideo;Audio;\n')
    docs=base/'usr/share/doc/desk-stereo'
    shutil.copytree(root/'docs',docs)
    shutil.copy(root/'README.md',docs)
    control=base/'DEBIAN/control'
    control.parent.mkdir()
    control.write_text('Package: desk-stereo\nVersion: 0.1.0\nSection: sound\nPriority: optional\nArchitecture: all\nMaintainer: Desk Stereo local project\nDepends: python3 (>= 3.10), python3-numpy, python3-scipy, python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-adw-1, pulseaudio-utils, libpulse0\nRecommends: python3-tk, python3-venv, python3-pil, playerctl, ffmpeg\nDescription: Desktop stereo system for Linux\n Route audio to laptop and monitor speakers, calibrate them and optionally separate stems.\n')
    subprocess.run(['dpkg-deb','--root-owner-group','--build',str(base),str(dist/'desk-stereo_0.1.0_all.deb')],check=True)
