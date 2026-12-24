"""Transient, owned PulseAudio routes. No desktop daemon configuration is edited."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid


LEFT = "alsa_output.pci-0000_00_1f.3.analog-stereo"
RIGHT = "alsa_output.pci-0000_01_00.1.hdmi-stereo"


def detect_outputs(names):
    """(sol, sağ) çıkış: bilinen ad varsa o, yoksa ilk analog ve ilk HDMI çıkışı."""
    hardware = sorted(n for n in names if n.startswith("alsa_output."))
    left = LEFT if LEFT in names else next((n for n in hardware if "analog" in n), "")
    right = RIGHT if RIGHT in names else next((n for n in hardware if "hdmi" in n), "")
    return left, right

def command(*argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=6,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode:
        raise RuntimeError(f"{argv[0]} {argv[1]}: {result.stderr.strip() or result.returncode}")
    return result.stdout.strip()


def pulse_list(kind):
    return json.loads(command("pactl", "-f", "json", "list", kind) or "[]")


def default():
    return command("pactl", "get-default-sink")


def headphones(item):
    return "headphone" in str(item.get("active_port", "")).lower()


def unavailable(item):
    if not item:
        return True
    selected = item.get("active_port")
    for port in item.get("ports", []):
        if port["name"] == selected and str(port.get("availability", "")).lower() in (
                "no", "not available", "unavailable"):
            return True
    # Older pactl versions return (null) for port availability. A persistently
    # exposed HDMI sink can still lose its display. ELD belongs to this ALSA card.
    card = str(item.get("properties", {}).get("alsa.card", ""))
    if card.isdigit() and "hdmi" in item["name"].lower():
        present = []
        for path in Path(f"/proc/asound/card{card}").glob("eld#*"):
            try:
                match = re.search(r"^monitor_present\s+([01])", path.read_text(), re.M)
            except OSError:
                continue
            if match:
                present.append(match.group(1) == "1")
        if present and not any(present):
            return True
    return False


def user_stream(row):
    props = row.get("properties", {})
    client = row.get("client")
    app = str(props.get("application.name", "")).lower()
    return (client not in (None, "", "n/a", 4294967295, "4294967295")
            and "pulse.module.id" not in props
            and str(props.get("node.virtual", "")).lower() != "true"
            and (app == "desk stereo local player"
                 or not app.startswith(("desk stereo", "desk-stereo", "desk_stereo"))))


def repair_combined():
    """Null sink + iki loopback'li combined'da, HDMI sökülünce silinen loopback'i geri kurar."""
    modules = [row.split("\t") for row in command("pactl", "list", "short", "modules").splitlines()]
    args = [set(row[2].split()) for row in modules if len(row) >= 3]
    if not any(row[1] == "module-null-sink" and "sink_name=combined" in row[2].split()
               for row in modules if len(row) >= 3):
        return
    sinks = {sink["name"] for sink in pulse_list("sinks")}
    for sink in filter(None, detect_outputs(sinks)):
        wanted = {"source=combined.monitor", f"sink={sink}"}
        if not any(wanted <= have for have in args):
            command("pactl", "load-module", "module-loopback", "source=combined.monitor",
                    f"sink={sink}", "channels=2", "channel_map=front-left,front-right", "remix=no",
                    "latency_msec=60", "adjust_time=1", "source_dont_move=true", "sink_dont_move=true")

class LatencyGuard:
    """PulseAudio raises latency after underruns and never lowers it, which puts the two
    speakers out of sync. A stuck sink is suspended and resumed; a swollen loopback
    (which keeps its delay even after its sink recovers) is recreated."""
    SLACK_US, EVERY, COOLDOWN = 60_000, 5, 60

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._checked = 0.0
        self._strikes = {}
        self._reset = {}

    def due(self):
        return self.clock() - self._checked >= self.EVERY

    def check(self, sinks, names, inputs=()):
        if not self.due():
            return
        self._checked = now = self.clock()
        for sink in sinks:
            name, latency = sink.get("name", ""), sink.get("latency") or {}
            if name not in names or not name.startswith("alsa_output."):
                continue
            excess = latency.get("actual", 0) - latency.get("configured", 0)
            if self._stuck(name, excess, now):
                command("pactl", "suspend-sink", name, "1")
                try:
                    time.sleep(0.5)
                finally:
                    command("pactl", "suspend-sink", name, "0")
        if inputs:
            self._check_loopbacks(inputs, names, now)

    def _check_loopbacks(self, inputs, names, now):
        delay = {str(row.get("owner_module")):
                 row.get("buffer_latency_usec", 0) + row.get("sink_latency_usec", 0) for row in inputs}
        for row in command("pactl", "list", "short", "modules").splitlines():
            columns = row.split("\t")
            if len(columns) < 3 or columns[1] != "module-loopback" or columns[0] not in delay:
                continue
            args = columns[2].split()
            options = dict(arg.split("=", 1) for arg in args if "=" in arg)
            if options.get("sink") not in names:
                continue
            excess = delay[columns[0]] - int(options.get("latency_msec", 200)) * 1000
            if self._stuck(columns[2], excess, now):
                command("pactl", "unload-module", columns[0])
                command("pactl", "load-module", "module-loopback", *args)

    def _stuck(self, key, excess, now):
        """True when a repair is due: too slow twice in a row and not repaired recently."""
        if excess <= self.SLACK_US:
            self._strikes[key] = 0
            return False
        self._strikes[key] = self._strikes.get(key, 0) + 1
        if self._strikes[key] < 2 or now - self._reset.get(key, -self.COOLDOWN) < self.COOLDOWN:
            return False
        self._strikes[key], self._reset[key] = 0, now
        return True

def atomic_json(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as output:
        json.dump(data, output, ensure_ascii=False)
        output.flush()
        os.fsync(output.fileno())
    os.replace(tmp, path)


# Desk Stereo açıkken kullanıcı akışlarını başka çıkışa geri çeken servisler. Oturum boyunca
# duraklatılır, kapanışta/çökme kurtarmasında yeniden başlatılır. DESK_PAUSE_SERVICES="" kapatır.
CONFLICTING_SERVICES = tuple(filter(None, os.environ.get(
    "DESK_PAUSE_SERVICES", "spotify-autoeq.service").split(",")))


def systemctl_user(*args):
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def pause_services():
    paused = []
    for name in CONFLICTING_SERVICES:
        if systemctl_user("is-active", "--quiet", name) and systemctl_user("stop", name):
            paused.append(name)
    return paused


def resume_services(names):
    for name in names or ():
        systemctl_user("start", "--no-block", name)


def write_pw_links(bus, left, right):
    """Owned links disappear when the private bus node is unloaded."""
    expected = [(f"{bus}:monitor_{side}", f"{sink}:playback_{out}")
                for side, sink in (("FL", left), ("FR", right)) for out in ("FL", "FR")]
    for _ in range(20):
        inputs = set(command("pw-link", "-i").splitlines())
        outputs = set(command("pw-link", "-o").splitlines())
        if all(src in outputs and dst in inputs for src, dst in expected):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("FL/FR ports not ready. Check the stereo device profile.")
    # Native links join both devices in a single clock domain of the graph.
    for src, dst in expected:
        command("pw-link", "-L", src, dst)


class Routing:
    def __init__(self, state_dir):
        self.directory = Path(state_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.journal = self.directory / "routing-session.json"
        self.devices_file = self.directory / "routing-devices.json"
        self.guard = threading.RLock()
        self._latency = LatencyGuard()
        self._lock_file = None
        self._data = {}
        self._sinks = []
        self._sources = []
        self._last_scan = 0
        self._status = "Ready"
        self._server = ""
        self._profile = "desk"
        self._external = False
        self.left_device, self.right_device = "", ""
        self._last_tick = 0
        os.register_at_fork(after_in_child=self._unlock)
        if self.devices_file.exists():
            saved = json.loads(self.devices_file.read_text())
            self.left_device, self.right_device = saved["left"], saved["right"]
        if self.journal.exists():
            self.recover(required=False)

    def recover(self, required=True):
        with self.guard:
            if self._data or not self.journal.exists():
                return
            if not self._take_lock(required):
                return
            try:
                if self.journal.exists():
                    data = json.loads(self.journal.read_text())
                    if not re.fullmatch(r"[0-9a-f]{12}", str(data.get("token", ""))):
                        raise ValueError("Could not read session file.")
                    self._data = data
                    self.stop()
            finally:
                self._unlock()

    def _take_lock(self, required=True):
        if self._lock_file:
            return True
        lock = (self.directory / "routing.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            if required:
                raise RuntimeError("Another Desk Stereo session is running.")
            return False
        self._lock_file = lock
        return True

    def _unlock(self):
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None

    @property
    def input_name(self):
        return self._data.get("input", "")

    @property
    def bus_name(self):
        return self._data.get("bus", "")

    def _save(self):
        atomic_json(self.journal, self._data)

    def _scan(self, force=False):
        if force or time.monotonic() - self._last_scan > 1:
            self._sinks = pulse_list("sinks")
            self._sources = pulse_list("sources")
            try:
                self._server = json.loads(command("pactl", "-f", "json", "info")).get("server_name", "")
            except (RuntimeError, ValueError, subprocess.TimeoutExpired):
                self._server = ""
            self._last_scan = time.monotonic()
            names = {s["name"] for s in self._sinks}
            left, right = detect_outputs(names)
            self.left_device = self.left_device or left
            self.right_device = self.right_device or right
        return {s["name"]: s for s in self._sinks}

    def _load(self, module, *args):
        command("pactl", "load-module", module, *args)

    def start(self, left=None, right=None):
        with self.guard:
            if self._data:
                raise RuntimeError("Audio session already open.")
            self._take_lock()
            try:
                if self.journal.exists():
                    self._data = json.loads(self.journal.read_text())
                    self.stop()
                    self._take_lock()
                left, right = left or self.left_device, right or self.right_device
                if left == right or any(not re.fullmatch(r"[a-zA-Z0-9_.:-]+", value)
                                        or value.startswith("desk_") or value == "combined"
                                        for value in (left, right)):
                    raise ValueError("Select two different stereo outputs.")
                devices = self._scan(True)
                if left not in devices:
                    raise ValueError(f"Laptop output not found: {left}")
                self.left_device, self.right_device = left, right
                token = uuid.uuid4().hex[:12]
                # Save ownership before the first server mutation, covering abrupt death.
                self._data = dict(token=token, input=f"desk_input_{token}", bus=f"desk_bus_{token}",
                                  left=left, right=right, previous=default(), selected="", pending="",
                                  pw="(on PipeWire" in command("pactl", "info"),
                                  active=False, branches=False, moves={}, paused=[])
                self._save()
                atomic_json(self.devices_file, {"left": left, "right": right})
                for name, label in ((self.input_name, "Desk_Stereo"), (self.bus_name, "Desk_Stereo_DSP")):
                    self._load("module-null-sink", f"sink_name={name}", "rate=48000", "channels=2",
                               "format=float32le", "channel_map=front-left,front-right",
                               f"sink_properties=device.description={label}")
                self._external = False
                if not unavailable(devices.get(right)) and not headphones(devices[left]):
                    self._connect()
                self._status = "Preparing audio engine"
                return {"input": self.input_name, "bus": self.bus_name}
            except Exception:
                if self._data:
                    self.stop()
                else:
                    self._unlock()
                raise

    def _connect(self):
        if self._data["branches"]:
            return
        left, right = self._data["left"], self._data["right"]
        if self._data["pw"]:
            write_pw_links(self.bus_name, left, right)
        else:
            for i, (target, channel) in enumerate(((left, "front-left"), (right, "front-right"))):
                name = f"desk_side{i}_{self._data['token']}"
                self._load("module-remap-source", f"master={self.bus_name}.monitor",
                           f"source_name={name}", "channels=2", f"master_channel_map={channel},{channel}",
                           "channel_map=front-left,front-right", "remix=no")
                self._load("module-loopback", f"source={name}", f"sink={target}",
                           "channels=2", "channel_map=front-left,front-right", "remix=no",
                           "rate=48000", "adjust_time=1", "latency_msec=80",
                           "source_dont_move=true", "sink_dont_move=true")
        self._data["branches"] = True
        self._save()

    def _modules(self):
        rows = command("pactl", "list", "short", "modules").splitlines()
        sides = {f"desk_side{i}_{self._data['token']}" for i in (0, 1)}
        expected = {"module-null-sink": {f"sink_name={name}" for name in (self.bus_name, self.input_name)},
                    "module-remap-source": {f"source_name={side}" for side in sides},
                    "module-loopback": {f"source={side}" for side in sides}}
        return [cols for row in rows if len(cols := row.split("\t")) >= 3
                and expected.get(cols[1], set()).intersection(cols[2].split())]

    def _disconnect(self):
        if self._data["pw"]:
            # At most four links, all originate at this session's private bus.
            lines = command("pw-link", "-l", "-o").splitlines()
            owned = False
            for line in lines:
                if not line.startswith((" ", "\t")):
                    owned = line.startswith(f"{self.bus_name}:monitor_")
                    source = line.strip()
                elif owned and "|->" in line:
                    command("pw-link", "-d", source, line.split("|->", 1)[1].strip())
        else:
            for idx, mod, *_ in reversed(self._modules()):
                if mod != "module-null-sink":
                    command("pactl", "unload-module", idx)
        self._data["branches"] = False
        self._save()

    @staticmethod
    def _stream_key(stream):
        props = stream.get("properties", {})
        return f"{stream['index']}/{stream.get('client')}/{props.get('application.process.id', '')}"

    def _route(self, destination, origins, devices):
        index_to_name = {s["index"]: s["name"] for s in devices.values()}
        streams = pulse_list("sink-inputs")
        self._data["pending"] = destination
        for stream in streams:
            origin = index_to_name.get(stream["sink"])
            if user_stream(stream) and origin in origins and origin != destination:
                key = self._stream_key(stream)
                self._data["moves"].setdefault(key, origin)
        self._save()
        command("pactl", "set-default-sink", destination)
        for stream in streams:
            if user_stream(stream) and index_to_name.get(stream["sink"]) in origins:
                self._move(stream, destination)
        self._data.update(selected=destination, pending="")
        self._save()

    @staticmethod
    def _move(stream, destination):
        try:
            command("pactl", "move-sink-input", str(stream["index"]), destination)
        except RuntimeError:
            # Playback can stop between the list and move calls.
            if any(row["index"] == stream["index"] for row in pulse_list("sink-inputs")):
                raise

    def activate(self):
        with self.guard:
            if not self._data:
                raise RuntimeError("No active audio session.")
            self._data["active"] = True
            self._external = False
            if not self._data.get("paused"):
                self._data["paused"] = pause_services()
                self._save()
            self._apply_profile(force=True)

    def set_profile(self, profile):
        with self.guard:
            if profile not in ("desk", "combined", "laptop"):
                raise ValueError("Unknown audio profile.")
            old = self._profile
            self._profile = profile
            if self._data.get("active"):
                self._external = False
                try:
                    self._apply_profile(force=True)
                except Exception:
                    self._profile = old
                    raise

    def _apply_profile(self, force=False):
        devices = self._scan(True)
        left, right = self._data["left"], self._data["right"]
        current = default()
        selected = self._data["selected"]
        if (not selected and self._profile == "desk" and current != left
                and (current.startswith(("bluez_output.", "bluez_sink."))
                     or headphones(devices.get(current, {})))):
            self._external = True
        if not force and not self._external and selected and current != selected and selected in devices:
            # A desktop picker can change the default without moving existing streams.
            # Release our stream destinations to the new user-selected output as well.
            self._external = True
            src_index = devices[selected]["index"]
            for stream in pulse_list("sink-inputs"):
                key = self._stream_key(stream)
                if (user_stream(stream) and stream["sink"] == src_index and
                        (selected == self.input_name or key in self._data["moves"])):
                    self._move(stream, current)
        if self._external:
            if self._data["branches"]:
                self._disconnect()
            self._status = "System output selection preserved"
            return
        desk = self._profile == "desk"
        ready = not unavailable(devices.get(left)) and not unavailable(devices.get(right))
        headset = headphones(devices.get(left, {}))
        if self._profile == "combined":
            if "combined" not in devices:
                raise RuntimeError("No existing combined output found.")
            target, status = "combined", "Existing combined output"
        elif not desk or not ready or headset:
            target, status = left, "Laptop stereo"
            if headset:
                status = "Headphone stereo"
            elif desk and not ready:
                status = "Waiting for HDMI • laptop stereo"
            if target not in devices:
                target = self._data["previous"] if self._data["previous"] in devices else current
                status = "Waiting for selected outputs"
        else:
            target, status = self.input_name, "Desk Stereo is on"
        if target == "combined":
            repair_combined()
        if target != self.input_name and self._data["branches"]:
            self._disconnect()
        if target == self.input_name and not self._data["branches"]:
            try:
                self._connect()
            except Exception:
                self._disconnect()
                raise
        if force or target != selected:
            origins = {selected or self._data["previous"], current}
            if not selected and target == self.input_name:
                origins.update((left, right, "combined"))
            self._route(target, origins, devices)
        self._status = status

    def tick(self):
        with self.guard:
            if self._data.get("active") and time.monotonic() - self._last_tick >= 1:
                self._last_tick = time.monotonic()
                self._apply_profile()
                self._guard_latency()

    def _guard_latency(self):
        # PipeWire manages latency itself; the creeping watermark is PulseAudio behaviour.
        if self._data.get("pw") or not self._latency.due():
            return
        try:
            self._latency.check(pulse_list("sinks"), (self._data["left"], self._data["right"]),
                                pulse_list("sink-inputs"))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass  # an optional repair must not stop routing
        except RuntimeError:
            # A branch may have been unloaded but not reloaded: rebuild on the next tick.
            self._disconnect()
            self._data["selected"] = ""

    def stop(self):
        with self.guard:
            if not self._data:
                return
            modules = self._modules()
            if not modules:
                resume_services(self._data.get("paused"))
                self.journal.unlink(missing_ok=True)
                self._data = {}
                self._unlock()
                return
            devices = self._scan(True)
            selected = {self._data.get("selected"), self._data.get("pending"), self.input_name}
            current = default()
            preferred = self._data["previous"]
            if preferred not in devices:
                preferred = self._data["left"]
            streams = pulse_list("sink-inputs")
            if current in selected and preferred in devices:
                command("pactl", "set-default-sink", preferred)
            index_to_name = {s["index"]: s["name"] for s in devices.values()}
            for stream in streams:
                origin = index_to_name.get(stream["sink"])
                key = self._stream_key(stream)
                if not user_stream(stream) or origin not in selected:
                    continue
                # Only streams moved by us, and streams created on our private sink.
                if key not in self._data["moves"] and origin != self.input_name:
                    continue
                target = self._data["moves"].get(key, preferred)
                if target not in devices or target in (self.input_name, self.bus_name):
                    target = preferred
                if target in devices:
                    # The server can move this stream on set-default-sink even when
                    # it was already on the desired physical target in the snapshot.
                    self._move(stream, target)
            for idx, *_ in reversed(modules):
                command("pactl", "unload-module", idx)
            try:
                repair_combined()
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                pass  # combined onarımı kapanışı engellemesin
            resume_services(self._data.get("paused"))
            self.journal.unlink(missing_ok=True)
            self._data = {}
            self._status = "Off"
            self._last_scan = 0
            self._unlock()

    def snapshot(self):
        with self.guard:
            try:
                self._scan()
                status = self._status
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                status = str(exc)
            return dict(sinks=self._sinks, sources=self._sources, profile=self._profile,
                        status=status, server_name=self._server, left_device=self.left_device, right_device=self.right_device,
                        running=bool(self._data.get("active")), input=self.input_name, bus=self.bus_name)
