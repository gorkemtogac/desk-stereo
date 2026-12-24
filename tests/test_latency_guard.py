"""A sink whose latency crept far above its target is restarted."""
from desk_stereo import routing

LEFT, RIGHT = routing.LEFT, routing.RIGHT


def sink(name, actual_ms, configured_ms=20):
    return {"name": name, "latency": {"actual": actual_ms * 1000, "configured": configured_ms * 1000}}


def guard(monkeypatch):
    calls, now = [], [1000.0]
    monkeypatch.setattr(routing, "command", lambda *argv: calls.append(argv[1:]) or "")
    monkeypatch.setattr(routing.time, "sleep", lambda seconds: None)
    return routing.LatencyGuard(clock=lambda: now[0]), calls, now


def test_stuck_sink_is_suspended_and_resumed(monkeypatch):
    watcher, calls, now = guard(monkeypatch)
    rows = [sink(LEFT, 167), sink(RIGHT, 20)]
    watcher.check(rows, (LEFT, RIGHT))
    assert calls == []          # one sample can be a spike
    now[0] += 5
    watcher.check(rows, (LEFT, RIGHT))
    assert calls == [("suspend-sink", LEFT, "1"), ("suspend-sink", LEFT, "0")]


def test_healthy_and_large_requested_buffers_are_left_alone(monkeypatch):
    watcher, calls, now = guard(monkeypatch)
    for _ in range(3):
        now[0] += 5
        watcher.check([sink(LEFT, 45), sink(RIGHT, 1900, 2000)], (LEFT, RIGHT))
    assert calls == []


def test_restarts_are_rate_limited(monkeypatch):
    watcher, calls, now = guard(monkeypatch)
    for _ in range(6):
        now[0] += 5
        watcher.check([sink(LEFT, 167)], (LEFT,))
    assert len(calls) == 2
    now[0] += 60
    for _ in range(2):
        now[0] += 5
        watcher.check([sink(LEFT, 167)], (LEFT,))
    assert len(calls) == 4


def test_samples_are_spaced(monkeypatch):
    watcher, calls, now = guard(monkeypatch)
    for _ in range(3):
        now[0] += 1
        watcher.check([sink(LEFT, 167)], (LEFT,))
    assert calls == []


def loopback(monkeypatch, buffer_ms, module="128"):
    watcher, calls, now = guard(monkeypatch)
    args = f"source=side0 sink={LEFT} latency_msec=80"
    modules = f"{module}\tmodule-loopback\t{args}\t"

    def command(*argv):
        if argv[1:4] == ("list", "short", "modules"):
            return modules
        calls.append(argv[1:])
        return ""

    monkeypatch.setattr(routing, "command", command)
    inputs = [{"owner_module": module, "buffer_latency_usec": buffer_ms * 1000, "sink_latency_usec": 20000}]
    for _ in range(2):
        now[0] += 5
        watcher.check([sink(LEFT, 20)], (LEFT, RIGHT), inputs)
    return calls, args


def test_swollen_loopback_is_recreated_with_the_same_arguments(monkeypatch):
    calls, args = loopback(monkeypatch, buffer_ms=155)
    assert calls == [("unload-module", "128"), ("load-module", "module-loopback", *args.split())]


def test_loopback_near_its_target_is_left_alone(monkeypatch):
    calls, _ = loopback(monkeypatch, buffer_ms=65)
    assert calls == []
