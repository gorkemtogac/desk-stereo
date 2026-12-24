#!/usr/bin/env python3
"""Record and verify four output channels on an isolated PulseAudio server."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
import time
from contextlib import ExitStack

import numpy as np


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desk_stereo.routing import Routing


RATE = 48000
CHANNELS = ("front-left", "front-right")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def measure(path, wanted, unwanted):
    frames = np.fromfile(path, dtype="<f4").reshape(-1, 2)
    duration = RATE // 4
    if len(frames) < duration:
        raise RuntimeError("Not enough audio recorded for measurement")
    # Yakın iki örnekleme saatinin küçük sapmaları için kısa bir analiz penceresi kullan.
    start = int(np.argmax(np.abs(frames[:, 0]) > 0.04)) + RATE // 3
    block = frames[start:start + duration].astype(float)
    if len(block) != duration:
        raise RuntimeError("Could not record the steady part of the test signal")
    weights = np.hanning(duration)
    t = np.arange(duration) / RATE

    def magnitude(hz):
        reference = weights * np.exp(-2j * np.pi * hz * t)
        return 2 * np.abs(reference @ block) / weights.sum()

    target, leakage = magnitude(wanted), magnitude(unwanted)
    duplicate_error = np.max(np.abs(block[:, 0] - block[:, 1]))
    print(f"{path.stem}: target {wanted} Hz {target.round(5)}, "
          f"other {unwanted} Hz {leakage.round(7)}, copy difference {duplicate_error:.8f}")
    if np.min(target) < 0.08 or np.max(leakage) > 0.002 or duplicate_error > 0.0001:
        raise RuntimeError(f"{path.stem} channel check failed")


def run(root, live=False, engine=False):
    runtime = root / "pulse"
    runtime.mkdir(mode=0o700)
    env = dict(os.environ, LC_ALL="C")
    if not live:
        env.update(PULSE_RUNTIME_PATH=str(runtime), PULSE_STATE_PATH=str(root),
                   PULSE_COOKIE=str(root / "cookie"), PULSE_SERVER="unix:" + str(runtime / "native"),
                   XDG_RUNTIME_DIR=str(root), DBUS_SESSION_BUS_ADDRESS="unix:path=" + str(root / "private-bus"))
    os.environ.update(env)

    def pactl(*args):
        return subprocess.run(["pactl", *args], env=env, capture_output=True,
                              text=True, check=True, timeout=4).stdout.strip()

    pcm = ["--raw", "--format=float32le", f"--rate={RATE}", "--channels=2",
           "--channel-map=front-left,front-right", "--latency-msec=40"]
    with ExitStack() as cleanup:
        if not live:
            log = cleanup.enter_context((root / "pulse.log").open("w"))
            server = subprocess.Popen(["pulseaudio", "-n", "--daemonize=no", "--use-pid-file=no",
                                       "--realtime=no", "--exit-idle-time=-1", "--log-target=stderr",
                                       "-L", "module-native-protocol-unix"], env=env,
                                      stdout=log, stderr=log)
            cleanup.callback(stop, server)
            for _ in range(60):
                try:
                    pactl("info")
                    break
                except subprocess.SubprocessError:
                    if server.poll() is not None:
                        raise RuntimeError((root / "pulse.log").read_text())
                    time.sleep(0.05)
            else:
                raise RuntimeError("Could not connect to isolated PulseAudio socket")

        before = pactl("get-default-sink")
        token = uuid.uuid4().hex[:8]
        targets = [f"test_{sink}_{token}" for sink in ("laptop", "hdmi")]
        target_ids = {}
        for sink in targets:
            idx = pactl("load-module", "module-null-sink", f"sink_name={sink}", "channels=2",
                        "rate=48000", "format=float32le", "channel_map=front-left,front-right")
            target_ids[sink] = idx
            if live:
                cleanup.callback(pactl, "unload-module", idx)
        if live:
            def restore_default():
                if pactl("get-default-sink") in targets and before:
                    pactl("set-default-sink", before)
            cleanup.callback(restore_default)
        if engine:
            from integration import engine_checks
            engine_checks(root, targets, target_ids, pactl, pcm, cleanup)
            return
        route = Routing(root / "state")
        graph = route.start(*targets)
        cleanup.callback(route.stop)
        if live and route._data["pw"]:
            route._disconnect()
            after = subprocess.check_output(["pw-link", "-l", "-o"], text=True)
            for lines in after.split(graph["bus"] + ":monitor_")[1:]:
                if lines.splitlines()[1:2] and lines.splitlines()[1].strip().startswith("|->"):
                    raise RuntimeError(f"Could not isolate private bus connection: {lines[:180]}")
            route._connect()
        recordings = []
        for sink, label in zip(targets, ("laptop", "hdmi")):
            path = root / f"{label}.f32"
            f = cleanup.enter_context(path.open("wb"))
            proc = subprocess.Popen(["parec", *pcm, f"--device={sink}.monitor"],
                                    env=env, stdout=f)
            cleanup.callback(stop, proc)
            recordings.append((path, proc))
        t = np.arange(2 * RATE) / RATE
        tones = np.column_stack([np.sin(2 * np.pi * hz * t) for hz in (480, 1360)])
        time.sleep(0.4)
        subprocess.run(["pacat", *pcm, f"--device={graph['bus']}"], env=env,
                       input=(0.17 * tones).astype("<f4").tobytes(), check=True, timeout=9)
        time.sleep(0.3)
        for (path, proc), wanted, unwanted in zip(recordings, (480, 1360), (1360, 480)):
            stop(proc)
            measure(path, wanted, unwanted)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, help="Save raw stereo float32 recordings in a new directory")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--engine-isolated", action="store_true", help="Test the full engine, delay and profile switches")
    group.add_argument("--live-virtual", action="store_true",
                        help="Send audio only to temporary virtual outputs on the session server")
    args = parser.parse_args()
    if args.save:
        args.save.mkdir(mode=0o700)
        run(args.save.resolve(), args.live_virtual, args.engine_isolated)
    else:
        with tempfile.TemporaryDirectory(prefix="desk-stereo-prototype-") as tmp:
            run(Path(tmp), args.live_virtual, args.engine_isolated)
