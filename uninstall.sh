#!/bin/sh
set -eu
"$HOME/.local/bin/desk-stereo" --recover
rm -rf "$HOME/.local/share/desk-stereo"
rm -f "$HOME/.local/bin/desk-stereo" "$HOME/.local/share/applications/desk-stereo.desktop"
printf '%s\n' 'Uygulama kaldırıldı. Kalibrasyonlar ~/.local/state/desk-stereo içinde saklandı.'
