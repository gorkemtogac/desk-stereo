# Desk Stereo

> This project was built by vibe coding, so you may run into problems. I'm sharing it because it improved my listening experience and I enjoy using it.

**Turn a Linux laptop and an HDMI monitor into one desk-sized stereo system.**
The laptop speakers become the left channel, the monitor speakers the right one.

[Türkçe](README.tr.md) · Linux only · PulseAudio / PipeWire · MIT

![Stage view](docs/img/stage.png)

## Features

- **One virtual stereo output** for every application (Spotify, browsers, players).
- **Per-device alignment**: delay, level, 3-band parametric EQ, bass management.
- **Stereo width** control and a hold-to-listen side-signal view.
- **Song-aware EQ**: detects the genre of the playing track and applies a matching profile (optional, see below).
- **Now playing** view showing which app plays what, and through which output.
- **HDMI hot-plug recovery**: audio falls back to the laptop and returns when the monitor is back.
- **Sync guard**: if PulseAudio lets one speaker drift behind (growing latency after underruns), the output or its loopback is restarted automatically. You may hear a short gap.
- **Microphone calibration** and **stem separation** with Demucs (optional).
- **Switch between PulseAudio and PipeWire** from the app.

The interface is in English.

## Requirements

Linux with Python 3.10+ and PulseAudio or PipeWire (`pipewire-pulse`).
Developed and tested on Linux Mint 21.2 with a laptop plus one HDMI monitor; other setups are not yet verified.

Debian / Ubuntu / Mint:

```sh
sudo apt install python3-numpy python3-scipy python3-gi python3-gi-cairo \
  gir1.2-gtk-4.0 gir1.2-adw-1 python3-tk python3-venv \
  pulseaudio-utils libpulse0 playerctl ffmpeg
```

On PipeWire also install `pipewire-bin` (for `pw-link`).
Without GTK4/libadwaita a simpler Tk interface opens instead.

## Install

```sh
git clone https://github.com/gorkemtogac/desk-stereo.git
cd desk-stereo
./install.sh          # per-user, no sudo
desk-stereo           # or ~/.local/bin/desk-stereo
```

Outputs are detected automatically (first analog output on the left, first HDMI output on the right) and can be changed under **Setup → Devices**.
Press **Start** to enable Desk Stereo and **Stop and restore** to restore your previous audio setup.

## Song-aware EQ (optional)

Genre lookup and EQ profiles come from [spotify-autoeq](https://github.com/hllerden/spotify-autoeq) by Halil Erden (MIT). It is not bundled; install it where Desk Stereo looks for it:

```sh
sudo apt install python3-yaml playerctl
git clone https://github.com/hllerden/spotify-autoeq.git ~/.local/share/spotify-autoeq-source
```

The artist and title of the playing track are sent to iTunes, Deezer and MusicBrainz to find its genre. Results are cached locally. PulseEffects is not needed: the curve runs in Desk Stereo's own DSP.

## Things to know

- Switching the audio server from the app writes `~/.config/pulse/default.pa` (creating a `combined` output) and masks or unmasks user services. Back up an existing `default.pa` first.
- While running, Desk Stereo pauses `spotify-autoeq.service` if present, because it would move Spotify elsewhere. Disable with `DESK_PAUSE_SERVICES= desk-stereo`.
- Stem separation works on local files only, not on streaming services.

## Troubleshooting and removal

```sh
desk-stereo --diagnose   # read-only report as JSON
desk-stereo --recover    # remove leftover virtual devices after a crash
./uninstall.sh           # remove the app; settings are kept
```

## Development

```sh
python3 -m pytest
```

Architecture notes (Turkish): [docs/architecture.md](docs/architecture.md)

## License

[MIT](LICENSE)
