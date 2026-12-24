#!/bin/sh
set -eu
cd "$(dirname "$0")"
/usr/bin/python3 -c 'import numpy, scipy, tkinter' || { echo 'Required packages: sudo apt install python3-numpy python3-scipy python3-tk pulseaudio-utils libpulse0 python3-venv ffmpeg'; exit 1; }
command -v pactl >/dev/null
/usr/bin/python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); import cairo" 2>/dev/null \
  || echo 'Warning: GTK4/libadwaita not found. Using the Tk interface. To install the GTK interface, run: sudo apt install python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1'
install_dir="$HOME/.local/share/desk-stereo"
mkdir -p "$install_dir" "$HOME/.local/bin" "$HOME/.local/share/applications"
cp -R desk_stereo "$install_dir/"
cp README.md "$install_dir/"
cat > "$HOME/.local/bin/desk-stereo" <<'EOF'
#!/bin/sh
export PYTHONPATH="$HOME/.local/share/desk-stereo${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m desk_stereo "$@"
EOF
chmod +x "$HOME/.local/bin/desk-stereo"
cat > "$HOME/.local/share/applications/desk-stereo.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Desk Stereo
Comment=Align and balance laptop and monitor speakers
Exec=$HOME/.local/bin/desk-stereo
Icon=audio-speakers
Terminal=false
Categories=AudioVideo;Audio;
EOF
printf '%s\n' "Installed. Run: $HOME/.local/bin/desk-stereo"
