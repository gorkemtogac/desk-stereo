"""HDMI sökülüp takılınca combined'ın kaybolan loopback'i geri kurulmalı."""
from desk_stereo import routing


def fake(monkeypatch, modules, sinks):
    loaded = []

    def command(*argv):
        if argv[1:4] == ("list", "short", "modules"):
            return modules
        loaded.append(argv[2:])
        return ""

    monkeypatch.setattr(routing, "command", command)
    monkeypatch.setattr(routing, "pulse_list", lambda kind: [{"name": name} for name in sinks])
    return loaded


NULL = "22\tmodule-null-sink\tsink_name=combined rate=48000\t"
LEFT_LOOP = f"81\tmodule-loopback\tsource=combined.monitor sink={routing.LEFT} channels=2\t"


def test_missing_loopback_is_restored(monkeypatch):
    loaded = fake(monkeypatch, f"{NULL}\n{LEFT_LOOP}", ["combined", routing.LEFT, routing.RIGHT])
    routing.repair_combined()
    assert len(loaded) == 1
    assert f"sink={routing.RIGHT}" in loaded[0]


def test_nothing_loaded_while_output_is_absent(monkeypatch):
    loaded = fake(monkeypatch, f"{NULL}\n{LEFT_LOOP}", ["combined", routing.LEFT])
    routing.repair_combined()
    assert loaded == []


def test_other_combined_kinds_are_left_alone(monkeypatch):
    loaded = fake(monkeypatch, "5\tmodule-combine-sink\tsink_name=combined\t",
                  ["combined", routing.LEFT, routing.RIGHT])
    routing.repair_combined()
    assert loaded == []


def test_outputs_are_detected_on_other_hardware():
    names = {"combined", "alsa_output.usb-dac.analog-stereo", "alsa_output.pci-0000_0a_00.1.hdmi-stereo"}
    assert routing.detect_outputs(names) == ("alsa_output.usb-dac.analog-stereo",
                                             "alsa_output.pci-0000_0a_00.1.hdmi-stereo")
