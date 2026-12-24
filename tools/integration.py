"""End-to-end checks for prototype.py --engine-isolated. Requires an isolated server."""
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
from scipy import signal

from desk_stereo.engine import Engine
from desk_stereo.routing import Routing
from prototype import RATE, measure, stop


def wait_for(predicate, description, timeout=8):
    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        if predicate():
            return
        time.sleep(0.1)
    raise RuntimeError(description)


def engine_checks(root, targets, ids, pactl, pcm, cleanup):
    left, right = targets
    combined = pactl("load-module", "module-null-sink", "sink_name=combined", "rate=48000")
    pactl("set-default-sink", "combined")
    with open("/dev/zero", "rb") as silence:
        app = subprocess.Popen(["pacat", *pcm, "--client-name=IntegrationPlayer", f"--device={left}"],
                               stdin=silence)
    cleanup.callback(stop, app)

    def sink_of_player():
        sinks = {r["index"]: r["name"] for r in json.loads(pactl("-f", "json", "list", "sinks"))}
        for row in json.loads(pactl("-f", "json", "list", "sink-inputs")):
            if row["properties"].get("application.name") == "IntegrationPlayer":
                return sinks.get(row["sink"])
        return None

    def record(name, source):
        path = Path(root) / (name + ".f32")
        out = cleanup.enter_context(path.open("wb"))
        proc = subprocess.Popen(["parec", *pcm, f"--device={source}.monitor"], stdout=out)
        cleanup.callback(stop, proc)
        return path, proc

    def play(samples):
        subprocess.run(["pacat", *pcm], input=np.asarray(samples, dtype="<f4").tobytes(),
                       check=True, timeout=12)

    wait_for(lambda: sink_of_player() == left, "Existing app stream did not start.")
    engine = Engine(root / "engine")
    cleanup.callback(engine.close)
    # Arayüz start() çağrısını kısa ömürlü bir iş parçacığında yapar; işçi bundan sonra da yaşamalı.
    import threading
    starter = threading.Thread(target=engine.start, args=(left, right))
    starter.start()
    starter.join()
    time.sleep(1.5)
    if not (engine.worker and engine.worker.is_alive()):
        raise RuntimeError("DSP worker launched from a thread exited: " + engine.status)
    print("DSP worker launched from a thread is running after 1.5 s.")
    desk = engine.routing.input_name
    wait_for(lambda: sink_of_player() == desk, "Playing app did not move to the virtual input.")
    engine.update({"master": 1.0})
    monitors = [(record("engine-" + label, dev), tone, other)
                for dev, label, tone, other in ((left, "laptop", 480, 1360), (right, "hdmi", 1360, 480))]
    wave_t = np.arange(2 * RATE) / RATE
    tones = np.stack([np.sin(2 * np.pi * hz * wave_t) for hz in (480, 1360)], axis=1)
    play(0.2 * tones)
    time.sleep(.4)
    for (path, proc), wanted, unwanted in monitors:
        stop(proc)
        measure(path, wanted, unwanted)

    recs = [record("delay-" + label, dev) for dev, label in (
        (left, "laptop"), (right, "hdmi"), (engine.routing.bus_name, "bus"))]
    marker_t = np.arange(1920) / RATE
    marker = .2 * signal.chirp(marker_t, f0=900, t1=.04, f1=5300) * np.hanning(len(marker_t))
    burst = np.zeros(2 * RATE)
    for seconds in (.35, .85, 1.35):
        i = round(seconds * RATE)
        burst[i:i + len(marker)] = marker
    time.sleep(.2)
    play(np.column_stack((burst, burst)))
    engine.update({"left": {"delay_ms": 25.0}})
    time.sleep(.4)
    play(np.column_stack((burst, burst)))
    time.sleep(.4)
    for path, proc in recs:
        stop(proc)

    def peaks(path, channel):
        raw = np.fromfile(path, dtype="<f4").reshape(-1, 2)[:, channel]
        score = signal.fftconvolve(raw, marker[::-1], mode="valid")
        found, _ = signal.find_peaks(score, distance=RATE // 4, height=np.max(score) * .25)
        if len(found) != 6:
            raise RuntimeError(f"{path} {channel}: detected {len(found)} of six pulses.")
        return found

    def delay_change(left_times, right_times):
        offsets = left_times - right_times
        return 1000 * (np.median(offsets[3:]) - np.median(offsets[:3])) / RATE

    bus = recs[2][0]
    exact = delay_change(peaks(bus, 0), peaks(bus, 1))
    endpoints = delay_change(peaks(recs[0][0], 0), peaks(recs[1][0], 0))
    print(f"25 ms change: DSP bus {exact:.3f} ms, endpoints {endpoints:.3f} ms")
    if abs(exact - 25) > .1 or abs(endpoints - 25) > 6:
        raise RuntimeError("Expected delay change missing from recording.")

    for _ in range(2):
        pactl("unload-module", ids[right])
        wait_for(lambda: pactl("get-default-sink") == left and sink_of_player() == left,
                 "Laptop stereo was not selected after HDMI disconnect.")
        ids[right] = pactl("load-module", "module-null-sink", f"sink_name={right}",
                           "channels=2", "rate=48000", "format=float32le")
        wait_for(lambda: pactl("get-default-sink") == desk and sink_of_player() == desk,
                 "Desk profile was not restored after HDMI reconnect.")
    engine.set_profile("combined")
    assert pactl("get-default-sink") == "combined"
    engine.set_profile("laptop")
    assert pactl("get-default-sink") == left
    engine.set_profile("desk")
    assert pactl("get-default-sink") == desk
    engine.stop()
    assert pactl("get-default-sink") == "combined"
    assert sink_of_player() == left, "Original laptop output preference was not restored."

    failure = Routing(root / "failure")
    with patch.object(failure, "_connect", side_effect=RuntimeError("Test error")):
        try:
            failure.start(left, right)
        except RuntimeError as error:
            assert str(error) == "Test error"
        else:
            raise RuntimeError("Expected a startup error.")
    modules = pactl("list", "short", "modules")
    assert "desk_input_" not in modules and "desk_bus_" not in modules
    assert any(line.startswith(combined + "\t") and "sink_name=combined" in line
               for line in modules.splitlines())
    assert pactl("get-default-sink") == "combined"
    # Simulate abrupt death without a graceful stop in the session owner.
    crash_dir = root / "crash"
    action = ("import os,sys; from desk_stereo.routing import Routing; "
              "r=Routing(sys.argv[1]); r.start(*sys.argv[2:]); r.activate(); os._exit(44)")
    crashed = subprocess.run([sys.executable, "-c", action, str(crash_dir), left, right],
                             cwd=Path(__file__).resolve().parents[1])
    assert crashed.returncode == 44 and pactl("get-default-sink").startswith("desk_input_")
    Routing(crash_dir).recover()
    assert pactl("get-default-sink") == "combined" and sink_of_player() == left
    assert "desk_bus_" not in pactl("list", "short", "modules")
    engine.start(left, right)
    other = pactl("load-module", "module-null-sink", "sink_name=external_headset")
    pactl("set-default-sink", "external_headset")
    wait_for(lambda: "System" in engine.routing.snapshot()["status"], "External output selection was not preserved.")
    engine.stop()
    assert pactl("get-default-sink") == "external_headset"
    pactl("unload-module", other)
    print("Crash recovery and external output selection passed.")
    print("Passed: active stream, two HDMI reconnects, profile switches, default and stream restoration, "
          "and startup failure cleanup.")
