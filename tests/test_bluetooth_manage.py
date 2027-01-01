"""The Bluetooth tab: classifying devices, listing what is paired, forgetting a device and the pairing mode.

No real bluetoothctl: `FakeCtl` answers the arguments the code sends from a small table of devices, and the pairing mode
runs on an instant clock (a scan "takes" its seconds by moving the fake clock, nothing really waits).
"""
from __future__ import annotations

import io
import itertools
import json
import queue
import subprocess
import sys
import threading
import time
import unittest
from typing import Any, Dict, List, Optional
from unittest.mock import patch

from playbox import bluetooth_manage as bm
from playbox.bluetooth_audio import (
    KIND_AUDIO,
    KIND_CONTROLLER,
    BluetoothDevice,
    CommandResult,
)
from playbox.bluetooth_manage import (
    KIND_LABELS,
    PairingMode,
    bluetooth_state,
    device_kind,
    forget_device,
    list_paired_devices,
    normalize_address,
)

PAD = "55:66:77:88:99:AA"
SPEAKER = "22:33:44:55:66:77"
KEYBOARD = "66:77:88:99:AA:BB"
PHONE = "10:20:30:40:50:60"
OLD = "AA:BB:CC:DD:EE:01"  # paired already
UNNAMED = "11:22:33:44:55:66"

HID = "Human Interface Device (00001124-0000-1000-8000-00805f9b34fb)"
SINK = "Audio Sink (0000110b-0000-1000-8000-00805f9b34fb)"
HEADSET = "Headset (00001108-0000-1000-8000-00805f9b34fb)"
HANDSFREE = "Handsfree (0000111e-0000-1000-8000-00805f9b34fb)"
SOURCE = "Audio Source (0000110a-0000-1000-8000-00805f9b34fb)"


def info_text(
    address: str,
    name: str,
    icon: str = "",
    cls: str = "",
    uuids: tuple = (),
    paired: bool = False,
    trusted: bool = False,
    connected: bool = False,
    bonded: Optional[bool] = None,
    with_paired_line: bool = True,
) -> str:
    """What `bluetoothctl info` prints, tab-indented like the real thing."""
    lines = [f"Device {address} (public)", f"\tName: {name}", f"\tAlias: {name}"]
    if cls:
        lines.append(f"\tClass: {cls}")
    if icon:
        lines.append(f"\tIcon: {icon}")
    if bonded is None:
        bonded = paired
    if with_paired_line:
        lines.append(f"\tPaired: {'yes' if paired else 'no'}")
    lines += [
        f"\tBonded: {'yes' if bonded else 'no'}",
        f"\tTrusted: {'yes' if trusted else 'no'}",
        "\tBlocked: no",
        f"\tConnected: {'yes' if connected else 'no'}",
    ]
    lines += [f"\tUUID: {uuid}" for uuid in uuids]
    return "\n".join(lines)


CONTROLLER_INFO = info_text(PAD, "Wireless Controller", icon="input-gaming", cls="0x00002508", uuids=(HID,))
SPEAKER_INFO = info_text(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414", uuids=(SINK, SOURCE))
KEYBOARD_INFO = info_text(KEYBOARD, "Desk Keyboard", icon="input-keyboard", cls="0x00002540", uuids=(HID,))
PHONE_INFO = info_text(PHONE, "Pixel 8", icon="phone", cls="0x005a020c", uuids=(SOURCE, HANDSFREE))


class FakeCtl:
    """A bluetoothctl that knows a few devices. `calls` records every argument tuple it was asked."""

    def __init__(self, **options: Any) -> None:
        self.calls: List[tuple] = []
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.adapter = options.get("adapter", True)
        self.powered = options.get("powered", True)
        self.legacy_error = options.get("legacy_error", False)  # `devices Paired` fails, `paired-devices` works
        self.legacy_ignores_filter = options.get("legacy_ignores_filter", False)  # it lists every device instead
        self.remove_fails = options.get("remove_fails", False)
        self.remove_does_nothing = options.get("remove_does_nothing", False)
        self.pair_fails = options.get("pair_fails", False)
        self.connect_fails = options.get("connect_fails", False)
        # `pair` fails but trust and connect work: the controller connects, and nothing is ever bonded.
        self.bond_fails = options.get("bond_fails", False)
        self.hide_paired_line = options.get("hide_paired_line", False)
        # The device bonds by itself this many `info` calls after it connected (the real 8BitDo did, about 2 s later).
        self.late_bond_after = options.get("late_bond_after")
        self._late_info_calls = 0

    def add(self, address: str, name: str, **fields: Any) -> None:
        self.devices[address] = {"name": name, "icon": "", "cls": "", "uuids": (), "paired": False, "trusted": False, "connected": False, "bonded": None, **fields}

    def info(self, address: str) -> str:
        d = self.devices[address]
        return info_text(address, d["name"], d["icon"], d["cls"], d["uuids"], d["paired"], d["trusted"], d["connected"],
                         d["bonded"], with_paired_line=not self.hide_paired_line)

    @staticmethod
    def _lines(addresses: Any, devices: Dict[str, Dict[str, Any]]) -> str:
        return "\n".join(f"Device {address} {devices[address]['name']}" for address in addresses)

    def __call__(self, args, _timeout: float) -> CommandResult:
        args = tuple(args)
        self.calls.append(args)
        if not self.adapter:
            return CommandResult(1, "No default controller available")
        if args == ("show",):
            return CommandResult(0, f"Controller 00:11:22:33:44:55 (public)\n\tPowered: {'yes' if self.powered else 'no'}")
        if args == ("power", "on"):
            self.powered = True
            return CommandResult(0, "Changing power on succeeded")
        if args in {("agent", "NoInputNoOutput"), ("default-agent",), ("pairable", "on"), ("scan", "off"), ("scan", "on")}:
            return CommandResult(0, "")
        if args == ("devices",):
            return CommandResult(0, self._lines(self.devices, self.devices))
        if args == ("devices", "Paired"):
            if self.legacy_error:
                return CommandResult(1, "Invalid command in menu main: devices Paired")
            if self.legacy_ignores_filter:
                return CommandResult(0, self._lines(self.devices, self.devices))
            return CommandResult(0, self._lines([a for a, d in self.devices.items() if d["paired"]], self.devices))
        if args == ("paired-devices",):
            return CommandResult(0, self._lines([a for a, d in self.devices.items() if d["paired"]], self.devices))
        if len(args) == 2 and args[0] in {"info", "disconnect", "untrust", "remove", "pair", "trust", "connect"}:
            return self._device_command(args[0], args[1])
        return CommandResult(1, "unexpected command")

    def _device_command(self, command: str, address: str) -> CommandResult:
        if address not in self.devices:
            return CommandResult(1, f"Device {address} not available")
        device = self.devices[address]
        if command == "info":
            if self.late_bond_after is not None and device["connected"] and not device["paired"]:
                self._late_info_calls += 1
                if self._late_info_calls > self.late_bond_after:
                    device["paired"] = True
            return CommandResult(0, self.info(address))
        if command == "disconnect":
            device["connected"] = False
            return CommandResult(0, "Successful disconnected")
        if command == "untrust":
            device["trusted"] = False
            return CommandResult(0, "untrust succeeded")
        if command == "remove":
            if self.remove_fails:
                return CommandResult(1, "Failed to remove device: org.bluez.Error.Failed")
            if not self.remove_does_nothing:
                del self.devices[address]
            return CommandResult(0, "Device has been removed")
        if command == "pair":
            if self.bond_fails:
                return CommandResult(1, "Failed to pair: org.bluez.Error.AuthenticationCanceled")
            if self.pair_fails:
                return CommandResult(1, "Failed to pair: org.bluez.Error.AuthenticationFailed")
            device["paired"] = True
            return CommandResult(0, "Pairing successful")
        if command == "trust":
            device["trusted"] = True
            return CommandResult(0, "trust succeeded")
        if self.connect_fails:  # connect
            return CommandResult(1, "Failed to connect: org.bluez.Error.Failed")
        device["connected"] = True
        return CommandResult(0, "Connection successful")


def standard_ctl(**options: Any) -> FakeCtl:
    ctl = FakeCtl(**options)
    ctl.add(PAD, "Wireless Controller", icon="input-gaming", cls="0x00002508", uuids=(HID,))
    ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414", uuids=(SINK, SOURCE))
    return ctl


# ---- classifying a device ------------------------------------------------------------------------------------------


class DeviceKindTests(unittest.TestCase):
    def test_a_controller_speaker_and_keyboard_from_real_looking_info(self) -> None:
        self.assertEqual(device_kind(CONTROLLER_INFO, "Wireless Controller"), "controller")
        self.assertEqual(device_kind(SPEAKER_INFO, "Kitchen Speaker"), "audio")
        self.assertEqual(device_kind(KEYBOARD_INFO, "Desk Keyboard"), "keyboard")
        self.assertEqual(device_kind(PHONE_INFO, "Pixel 8"), "phone")
        mouse = info_text("AA:AA:AA:AA:AA:AA", "MX Anywhere", icon="input-mouse", cls="0x00002580", uuids=(HID,))
        self.assertEqual(device_kind(mouse, "MX Anywhere"), "mouse")

    def test_the_icon_decides_even_when_the_profiles_say_otherwise(self) -> None:
        # A controller that lists a Headset profile is still a controller ...
        pad = info_text(PAD, "Gaming Pad", icon="input-gaming", uuids=(HID, HEADSET))
        self.assertEqual(device_kind(pad, "Gaming Pad"), KIND_CONTROLLER)
        # ... and headphones that list the Human Interface Device profile (for their buttons) are still audio.
        for icon in ("audio-headset", "audio-headphones", "audio-card"):
            with self.subTest(icon=icon):
                headphones = info_text(SPEAKER, "Controller Buds", icon=icon, uuids=(HID, SINK))
                self.assertEqual(device_kind(headphones, "Controller Buds"), KIND_AUDIO)

    def test_the_class_of_device_decides_when_there_is_no_icon(self) -> None:
        cases = {
            "0x00002508": "controller",  # peripheral, gamepad
            "0x00002504": "controller",  # peripheral, joystick
            "0x00002540": "keyboard",
            "0x000025c0": "keyboard",  # keyboard and pointer combined
            "0x00002580": "mouse",
            "0x00240404": "audio",  # audio/video, wearable headset
            "0x00240414": "audio",  # loudspeaker
            "0x005a020c": "phone",
            "0x0000011c": "phone",  # a computer, but minor class 7: tablet
            "0x0000010c": "other",  # a laptop
            "0x00200438": "other",  # video monitor, not something you listen with
        }
        for cls, expected in cases.items():
            with self.subTest(cls=cls):
                self.assertEqual(device_kind(f"Name: Thing\nClass: {cls}", "Thing"), expected)

    def test_a_class_with_a_decimal_suffix_still_parses(self) -> None:
        self.assertEqual(device_kind("Class: 0x00002508 (9480)", ""), "controller")

    def test_a_computer_icon_is_other_unless_the_class_says_tablet(self) -> None:
        self.assertEqual(device_kind("Icon: computer\nClass: 0x0000010c", "MacBook"), "other")
        self.assertEqual(device_kind("Icon: computer\nClass: 0x0000011c", "Galaxy Tab"), "phone")
        self.assertEqual(device_kind("Icon: computer", "Desktop"), "other")

    def test_profiles_and_names_are_the_fallback(self) -> None:
        self.assertEqual(device_kind(f"Name: Mystery\nUUID: {HID}", "Mystery"), "controller")
        self.assertEqual(device_kind(f"Name: Mystery\nUUID: {SINK}", "Mystery"), "audio")
        # Both profiles and no icon: the name breaks the tie, and without a hint it is headphones with buttons.
        both = f"Name: X\nUUID: {HID}\nUUID: {SINK}"
        self.assertEqual(device_kind(both, "Pro Headphones"), "audio")
        self.assertEqual(device_kind(both, "Retro Controller"), "controller")
        self.assertEqual(device_kind(both, "X"), "audio")
        self.assertEqual(device_kind(f"UUID: {HID}", "Logitech Keyboard K380"), "keyboard")
        self.assertEqual(device_kind(f"UUID: {HID}", "Travel Mouse"), "mouse")

    def test_the_name_alone_is_enough_without_any_info(self) -> None:
        self.assertEqual(device_kind("", "Xbox Wireless Controller"), "controller")
        self.assertEqual(device_kind("", "Bose SoundLink"), "audio")
        self.assertEqual(device_kind("", "Xbox Wireless Headset"), "audio")  # "xbox" is a controller word, "headset" wins
        self.assertEqual(device_kind("", "Sam's iPhone"), "phone")
        self.assertEqual(device_kind("", "ProSmart 236142E"), "other")
        self.assertEqual(device_kind("", ""), "other")

    def test_an_unknown_icon_falls_through_to_the_rest(self) -> None:
        self.assertEqual(device_kind("Icon: modem\nClass: 0x00002508", "x"), "controller")
        self.assertEqual(device_kind("Icon: input-tablet\nUUID: " + HID, "Wacom"), "other")

    def test_every_kind_has_a_label(self) -> None:
        self.assertEqual(
            KIND_LABELS,
            {
                "audio": "Speaker or headphones",
                "controller": "Game controller",
                "keyboard": "Keyboard",
                "mouse": "Mouse",
                "phone": "Phone or tablet",
                "other": "Other device",
            },
        )


class AddressTests(unittest.TestCase):
    def test_good_addresses_are_upper_cased(self) -> None:
        self.assertEqual(normalize_address("aa:bb:cc:dd:ee:0f"), "AA:BB:CC:DD:EE:0F")
        self.assertEqual(normalize_address(PAD), PAD)

    def test_everything_else_is_refused(self) -> None:
        for bad in ("", "nope", "AA:BB:CC:DD:EE:FF; rm -rf /", "AA:BB:CC:DD:EE:FF\n", ":" * 17, "AA-BB-CC-DD-EE-FF",
                    "AA:BB:CC:DD:EE:GG", "AA:BB:CC:DD:EE", "-AA:BB:CC:DD:EE:FF", None, 12, ["AA:BB:CC:DD:EE:FF"]):
            with self.subTest(bad=bad):
                self.assertEqual(normalize_address(bad), "")


# ---- what is paired ------------------------------------------------------------------------------------------------


class BluetoothStateTests(unittest.TestCase):
    def test_on_off_no_adapter_and_not_installed(self) -> None:
        self.assertEqual(bluetooth_state(FakeCtl(powered=True)), {"available": True, "powered": True})
        self.assertEqual(bluetooth_state(FakeCtl(powered=False)), {"available": True, "powered": False})
        self.assertEqual(bluetooth_state(FakeCtl(adapter=False)), {"available": False, "powered": False})
        self.assertEqual(
            bluetooth_state(lambda args, timeout: CommandResult(127, "bluetoothctl is not installed")),
            {"available": False, "powered": False},
        )
        self.assertEqual(
            bluetooth_state(lambda args, timeout: CommandResult(124, "Waiting to connect to bluetoothd...")),
            {"available": False, "powered": False},
        )

    def test_a_runner_that_raises_is_not_available(self) -> None:
        def boom(args, timeout):
            raise RuntimeError("boom")

        self.assertEqual(bluetooth_state(boom), {"available": False, "powered": False})


class ListPairedTests(unittest.TestCase):
    def make(self, **options: Any) -> FakeCtl:
        ctl = FakeCtl(**options)
        ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", uuids=(SINK,), paired=True, trusted=True)
        ctl.add(PAD, "Wireless Controller", icon="input-gaming", uuids=(HID,), paired=True, trusted=True, connected=True)
        ctl.add(KEYBOARD, "Desk Keyboard", icon="input-keyboard", uuids=(HID,), paired=True)
        ctl.add(UNNAMED, "Nearby Thing", paired=False)  # seen but never paired
        return ctl

    def test_lists_paired_devices_sorted_by_name_with_kind_and_state(self) -> None:
        rows = list_paired_devices(self.make())
        self.assertEqual([row["name"] for row in rows], ["Desk Keyboard", "Kitchen Speaker", "Wireless Controller"])
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["Wireless Controller"], {
            "address": PAD, "name": "Wireless Controller", "kind": "controller", "kind_label": "Game controller",
            "connected": True, "trusted": True,
        })
        self.assertEqual((by_name["Kitchen Speaker"]["kind"], by_name["Kitchen Speaker"]["connected"], by_name["Kitchen Speaker"]["trusted"]),
                         ("audio", False, True))
        self.assertEqual((by_name["Desk Keyboard"]["kind"], by_name["Desk Keyboard"]["trusted"]), ("keyboard", False))
        json.dumps(rows)

    def test_asks_for_paired_devices_first(self) -> None:
        ctl = self.make()
        list_paired_devices(ctl)
        self.assertEqual(ctl.calls[0], ("devices", "Paired"))
        self.assertNotIn(("paired-devices",), ctl.calls)

    def test_falls_back_to_paired_devices_when_the_filter_errors(self) -> None:
        ctl = self.make(legacy_error=True)
        rows = list_paired_devices(ctl)
        self.assertEqual(len(rows), 3)
        self.assertIn(("paired-devices",), ctl.calls)

    def test_falls_back_when_the_filter_prints_an_error_but_exits_zero(self) -> None:
        ctl = self.make()

        def runner(args, timeout):
            if tuple(args) == ("devices", "Paired"):
                return CommandResult(0, "Invalid argument")
            return ctl(args, timeout)

        self.assertEqual(len(list_paired_devices(runner)), 3)
        self.assertIn(("paired-devices",), ctl.calls)

    def test_nothing_paired_is_an_empty_list_without_a_fallback(self) -> None:
        ctl = FakeCtl()
        self.assertEqual(list_paired_devices(ctl), [])
        self.assertNotIn(("paired-devices",), ctl.calls)

    def test_a_bluetoothctl_that_ignores_the_filter_does_not_list_unpaired_devices(self) -> None:
        rows = list_paired_devices(self.make(legacy_ignores_filter=True))
        self.assertEqual(sorted(row["address"] for row in rows), sorted([SPEAKER, PAD, KEYBOARD]))

    def test_an_unnamed_paired_device_is_still_listed_so_it_can_be_forgotten(self) -> None:
        ctl = FakeCtl()
        ctl.add(UNNAMED, UNNAMED, paired=True)
        rows = list_paired_devices(ctl)
        self.assertEqual([row["name"] for row in rows], [UNNAMED])

    def test_a_device_that_disappears_between_the_two_calls_is_skipped(self) -> None:
        ctl = self.make()
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("info", PAD):
                return CommandResult(1, f"Device {PAD} not available")
            return original(args, timeout)

        self.assertEqual([row["address"] for row in list_paired_devices(runner)], [KEYBOARD, SPEAKER])

    def test_no_bluetoothctl_or_no_adapter_gives_an_empty_list(self) -> None:
        self.assertEqual(list_paired_devices(lambda args, timeout: CommandResult(127, "bluetoothctl is not installed")), [])
        self.assertEqual(list_paired_devices(FakeCtl(adapter=False)), [])

    def test_a_runner_that_raises_gives_an_empty_list(self) -> None:
        def boom(args, timeout):
            raise RuntimeError("boom")

        with self.assertLogs("playbox.bluetooth_manage", level="ERROR"):
            self.assertEqual(list_paired_devices(boom), [])


# ---- forgetting a device -------------------------------------------------------------------------------------------


class ForgetTests(unittest.TestCase):
    def test_a_bad_address_is_refused_before_anything_runs(self) -> None:
        for bad in ("", "nope", "AA:BB:CC:DD:EE:FF; reboot", "AA:BB:CC:DD:EE:FF\n", None):
            with self.subTest(bad=bad):
                ctl = standard_ctl()
                result = forget_device(bad, ctl)
                self.assertFalse(result["ok"])
                self.assertIn("valid Bluetooth address", result["message"])
                self.assertEqual(ctl.calls, [])

    def test_success_disconnects_untrusts_and_removes_then_names_the_device(self) -> None:
        ctl = standard_ctl()
        ctl.devices[PAD]["paired"] = True
        result = forget_device(PAD, ctl)
        self.assertEqual(result, {"ok": True, "message": "Forgot Wireless Controller"})
        self.assertNotIn(PAD, ctl.devices)
        order = [call[0] for call in ctl.calls if len(call) == 2 and call[1] == PAD]
        self.assertEqual([c for c in order if c != "info"], ["disconnect", "untrust", "remove"])
        self.assertEqual(order[-1], "info")  # the check that it is really gone comes last

    def test_a_lower_case_address_works(self) -> None:
        ctl = standard_ctl()
        self.assertTrue(forget_device(PAD.lower(), ctl)["ok"])
        self.assertNotIn(PAD, ctl.devices)

    def test_a_device_that_is_already_gone_counts_as_forgotten(self) -> None:
        ctl = standard_ctl()
        result = forget_device("AA:AA:AA:AA:AA:AA", ctl)
        self.assertTrue(result["ok"])
        self.assertIn("already forgotten", result["message"])
        self.assertNotIn(("remove", "AA:AA:AA:AA:AA:AA"), ctl.calls)

    def test_a_device_that_will_not_go_is_reported_with_its_name(self) -> None:
        ctl = standard_ctl(remove_fails=True)
        with patch("playbox.bluetooth_audio.time.sleep"):  # remove_bluetooth_device waits between its three tries
            result = forget_device(PAD, ctl)
        self.assertFalse(result["ok"])
        self.assertTrue(result["message"].startswith("Could not forget Wireless Controller"), result["message"])
        self.assertIn(PAD, ctl.devices)

    def test_a_remove_that_claims_success_but_leaves_the_device_is_a_failure(self) -> None:
        ctl = standard_ctl(remove_does_nothing=True)
        result = forget_device(SPEAKER, ctl)
        self.assertFalse(result["ok"])
        self.assertIn("Kitchen Speaker", result["message"])

    def test_without_bluetoothctl_nothing_is_claimed(self) -> None:
        result = forget_device(PAD, lambda args, timeout: CommandResult(127, "bluetoothctl is not installed"))
        self.assertFalse(result["ok"])

    def test_a_runner_that_raises_is_caught(self) -> None:
        def boom(args, timeout):
            raise RuntimeError("boom")

        with self.assertLogs("playbox.bluetooth_manage", level="ERROR"):
            result = forget_device(PAD, boom)
        self.assertEqual(result["ok"], False)


# ---- pairing mode --------------------------------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class RoundScanner:
    """Each call is one scan round: it "takes" its seconds on the fake clock and returns the scripted devices."""

    def __init__(self, clock: FakeClock, rounds: List[List[BluetoothDevice]], on_round: Any = None) -> None:
        self.clock = clock
        self.rounds = rounds
        self.chunks: List[float] = []
        self.on_round = on_round

    def __call__(self, seconds: float, runner: Any) -> List[BluetoothDevice]:
        self.chunks.append(seconds)
        self.clock.sleep(seconds)
        index = len(self.chunks) - 1
        if self.on_round:
            self.on_round(index)
        return list(self.rounds[min(index, len(self.rounds) - 1)])


class GatedScanner:
    """Round 1 returns at once; round 2 waits until the test lets it go, so the test can look at a scan in progress."""

    def __init__(self, clock: FakeClock, first: List[BluetoothDevice], second: List[BluetoothDevice]) -> None:
        self.clock = clock
        self.first = first
        self.second = second
        self.calls = 0
        self.in_second_round = threading.Event()
        self.release = threading.Event()

    def __call__(self, seconds: float, runner: Any) -> List[BluetoothDevice]:
        self.calls += 1
        if self.calls == 1:
            self.clock.sleep(seconds)
            return list(self.first)
        self.in_second_round.set()
        self.release.wait(5)
        self.clock.sleep(seconds)
        return list(self.second)


class PairingFixture(unittest.TestCase):
    """The shared setup of the pairing-mode tests (no tests of its own, so subclasses do not re-run each other's)."""

    def setUp(self) -> None:
        for patcher in (
            patch("playbox.bluetooth_audio.unblock_bluetooth_adapter"),  # never run the real rfkill
            patch("sys.stdout", io.StringIO()),  # the log lines of the code under test
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        self.mode = PairingMode(clock=self.clock, sleep=self.clock.sleep)

    def finish(self, mode: Optional[PairingMode] = None) -> Dict[str, Any]:
        mode = mode or self.mode
        self.assertTrue(mode.wait(5), "the scan thread did not end")
        return mode.status()

    def nearby_ctl(self) -> FakeCtl:
        ctl = FakeCtl(powered=False)
        ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414", uuids=(SINK,))
        ctl.add(PAD, "Wireless Controller", icon="input-gaming", uuids=(HID,))
        ctl.add(UNNAMED, "11-22-33-44-55-66")  # BlueZ's name for a device that never told its name
        ctl.add(OLD, "Old Headphones", icon="audio-headphones", uuids=(SINK,), paired=True)
        return ctl

    def scanned(self, ctl: Optional[FakeCtl] = None) -> FakeCtl:
        ctl = ctl or self.nearby_ctl()
        scanner = RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "Kitchen Speaker"), BluetoothDevice(PAD, "Wireless Controller")]])
        self.mode.start(10, ctl, scanner)
        self.finish()
        return ctl


class PairingModeTests(PairingFixture):
    # -- lifecycle --

    def test_idle_before_anything_starts(self) -> None:
        self.assertEqual(self.mode.status(), {"state": "idle", "seconds_left": 0, "message": "", "devices": []})

    def test_a_scan_goes_from_scanning_to_done_in_short_rounds(self) -> None:
        ctl = self.nearby_ctl()
        scanner = RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "Kitchen Speaker")]])
        self.assertTrue(self.mode.start(12, ctl, scanner))
        status = self.finish()
        self.assertEqual(scanner.chunks, [5.0, 7.0])  # a low-energy round, then a classic one of what is left
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["seconds_left"], 0)
        self.assertIn("Found 2 devices", status["message"])
        self.assertTrue(ctl.powered)  # it switched Bluetooth on
        for command in (("agent", "NoInputNoOutput"), ("default-agent",), ("pairable", "on"), ("scan", "off")):
            self.assertIn(command, ctl.calls)
        json.dumps(status)

    def test_a_whole_search_has_several_full_length_classic_rounds(self) -> None:
        """A classic search takes 10.24 s, and slow headphones needed two. The old 5-second rounds found no classic device at all."""
        rounds = []

        def scan(seconds: float, runner: Any, transport: str, stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            rounds.append((transport, seconds))
            self.assertFalse(stop.is_set())
            self.clock.sleep(seconds + 2.5)  # the questions after each round take time too
            return []

        with patch("playbox.bluetooth_manage.scan_for_devices", scan):
            self.mode.start(runner=self.nearby_ctl())
            self.finish()
        self.assertEqual([transport for transport, _ in rounds[:4]], ["le", "bredr", "bredr", "le"])
        self.assertGreaterEqual(len([seconds for transport, seconds in rounds if transport == "bredr" and seconds > 10.24]), 3)

    def test_stopping_tells_the_running_round_to_stop(self) -> None:
        running, ended = threading.Event(), threading.Event()

        def scan(seconds: float, runner: Any, transport: str, stop: threading.Event, heard: Any = None) -> List[BluetoothDevice]:
            running.set()
            if stop.wait(5):
                ended.set()
            return []

        with patch("playbox.bluetooth_manage.scan_for_devices", scan):
            self.mode.start(runner=self.nearby_ctl())
            self.assertTrue(running.wait(5))
            self.mode.stop()
            self.assertTrue(self.mode.wait(5))
        self.assertTrue(ended.is_set())

    def test_found_devices_are_classified_and_shown_in_the_order_they_were_first_seen(self) -> None:
        ctl = self.nearby_ctl()
        scanner = RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "Kitchen Speaker")]])
        self.mode.start(10, ctl, scanner)
        self.assertEqual(self.finish()["devices"], [
            {"address": SPEAKER, "name": "Kitchen Speaker", "kind": "audio", "kind_label": "Speaker or headphones"},
            {"address": PAD, "name": "Wireless Controller", "kind": "controller", "kind_label": "Game controller"},
        ])

    def test_unnamed_and_already_paired_devices_are_not_listed(self) -> None:
        ctl = self.nearby_ctl()
        scanner = RoundScanner(self.clock, [[
            BluetoothDevice(UNNAMED, UNNAMED),  # a MAC address as its name
            BluetoothDevice(OLD, "Old Headphones"),
            BluetoothDevice(PAD, "Wireless Controller"),
        ]])
        self.mode.start(10, ctl, scanner)
        addresses = [device["address"] for device in self.finish()["devices"]]
        self.assertNotIn(UNNAMED, addresses)
        self.assertNotIn(OLD, addresses)
        self.assertIn(PAD, addresses)

    def test_nothing_found_says_how_to_try_again(self) -> None:
        scanner = RoundScanner(self.clock, [[]])
        self.mode.start(10, FakeCtl(), scanner)
        status = self.finish()
        self.assertEqual((status["state"], status["devices"]), ("done", []))
        self.assertIn("No devices found", status["message"])

    def test_a_device_whose_kind_was_unclear_is_looked_at_again_in_the_next_round(self) -> None:
        ctl = FakeCtl()
        ctl.add(PAD, "Mystery Thing")  # BlueZ has not told its icon or profiles yet

        def learn(index: int) -> None:
            if index == 0:
                ctl.devices[PAD].update(icon="input-gaming", uuids=(HID,))

        scanner = RoundScanner(self.clock, [[BluetoothDevice(PAD, "Mystery Thing")]], on_round=learn)
        self.mode.start(10, ctl, scanner)
        self.assertEqual(self.finish()["devices"][0]["kind"], "controller")

    def test_a_scan_that_fails_at_once_does_not_spin(self) -> None:
        calls = []

        def failing(seconds: float, runner: Any) -> List[BluetoothDevice]:
            calls.append(seconds)
            raise RuntimeError("bluetoothctl died")

        with self.assertLogs("playbox.bluetooth_manage", level="WARNING"):
            self.mode.start(30, FakeCtl(), failing)
            status = self.finish()
        self.assertEqual(status["state"], "done")  # a failed round is not the end of the world
        self.assertEqual(len(calls), 3)  # one try per round of the 30 seconds (5, 13 and 12), not thousands

    def test_bluetooth_that_will_not_power_on_is_an_error(self) -> None:
        ctl = FakeCtl(powered=False)
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("power", "on"):
                return CommandResult(1, "Failed to set power on: org.bluez.Error.Blocked")
            return original(args, timeout)

        self.assertTrue(self.mode.start(10, runner, RoundScanner(self.clock, [[]])))
        status = self.finish()
        self.assertEqual(status["state"], "error")
        self.assertIn("Could not turn Bluetooth on", status["message"])
        self.assertTrue(self.mode.start(10, FakeCtl(), RoundScanner(self.clock, [[]])))  # and it can be tried again
        self.finish()

    def test_no_bluetoothctl_is_an_error_with_a_message(self) -> None:
        self.mode.start(10, lambda args, timeout: CommandResult(127, "bluetoothctl is not installed"), RoundScanner(self.clock, [[]]))
        status = self.finish()
        self.assertEqual(status["state"], "error")
        self.assertIn("not installed", status["message"])

    # -- while it runs --

    def test_the_list_fills_in_during_the_scan_and_status_never_waits_for_a_slow_scan(self) -> None:
        ctl = self.nearby_ctl()
        scanner = GatedScanner(self.clock, [BluetoothDevice(SPEAKER, "Kitchen Speaker")], [BluetoothDevice(PAD, "Wireless Controller")])
        self.mode.start(30, ctl, scanner)
        self.assertTrue(scanner.in_second_round.wait(5))  # round 1 is in, round 2 is "slow"
        began = time.monotonic()
        status = self.mode.status()
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertEqual(status["state"], "scanning")
        self.assertEqual(status["seconds_left"], 25)  # 30 seconds, one 5-second round done
        self.assertIn(SPEAKER, [device["address"] for device in status["devices"]])
        scanner.release.set()
        self.assertEqual(self.finish()["state"], "done")

    def test_a_second_start_is_refused_while_scanning_and_allowed_afterwards(self) -> None:
        ctl = self.nearby_ctl()
        scanner = GatedScanner(self.clock, [], [])
        self.assertTrue(self.mode.start(30, ctl, scanner))
        self.assertTrue(scanner.in_second_round.wait(5))
        self.assertFalse(self.mode.start(30, ctl, RoundScanner(self.clock, [[]])))
        self.assertEqual(self.mode.status()["state"], "scanning")
        scanner.release.set()
        self.finish()
        self.assertTrue(self.mode.start(10, ctl, RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "Kitchen Speaker")]])))
        self.finish()

    def test_a_new_scan_starts_with_an_empty_list(self) -> None:
        ctl = self.nearby_ctl()
        self.mode.start(10, ctl, RoundScanner(self.clock, [[]]))
        self.assertTrue(self.finish()["devices"])
        ctl2 = FakeCtl()
        self.mode.start(10, ctl2, RoundScanner(self.clock, [[]]))
        self.assertEqual(self.finish()["devices"], [])

    def test_stop_ends_the_scan_at_once_and_keeps_what_was_found(self) -> None:
        ctl = self.nearby_ctl()
        scanner = GatedScanner(self.clock, [BluetoothDevice(SPEAKER, "Kitchen Speaker")], [BluetoothDevice(PAD, "Wireless Controller")])
        self.mode.start(30, ctl, scanner)
        self.assertTrue(scanner.in_second_round.wait(5))
        self.mode.stop()
        status = self.mode.status()
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["seconds_left"], 0)
        self.assertIn("stopped", status["message"])
        self.assertIn(SPEAKER, [device["address"] for device in status["devices"]])
        scanner.release.set()  # the round that was running ends, and is ignored
        after = self.finish()
        self.assertEqual(after["state"], "done")
        self.assertIn("stopped", after["message"])
        self.assertEqual(after["devices"], status["devices"])
        self.assertEqual(scanner.calls, 2)  # and no third round was started
        self.assertIn(("scan", "off"), ctl.calls)

    def test_stop_with_nothing_running_does_nothing(self) -> None:
        self.mode.stop()
        self.assertEqual(self.mode.status()["state"], "idle")

    # -- pairing --

    def test_pairing_a_controller_uses_the_controller_kind_and_stops_the_scan_first(self) -> None:
        ctl = self.scanned()
        mark = len(ctl.calls)
        with patch("playbox.bluetooth_manage.pair_bluetooth_device", wraps=bm.pair_bluetooth_device) as spy:
            result = self.mode.pair(PAD, ctl)
        self.assertEqual(spy.call_args.kwargs["kind"], KIND_CONTROLLER)
        self.assertEqual(spy.call_args.args[0], BluetoothDevice(PAD, "Wireless Controller"))
        self.assertEqual(result, {
            "ok": True, "message": "Paired and connected Wireless Controller", "name": "Wireless Controller",
            "kind": "controller", "connected": True,
        })
        later = ctl.calls[mark:]
        self.assertLess(later.index(("scan", "off")), later.index(("pair", PAD)))
        for command in ("pair", "trust", "connect"):
            self.assertIn((command, PAD), later)
        self.assertNotIn(PAD, [device["address"] for device in self.mode.status()["devices"]])  # it is paired now
        self.assertIn(SPEAKER, [device["address"] for device in self.mode.status()["devices"]])

    def test_pairing_a_speaker_uses_the_audio_kind(self) -> None:
        ctl = self.scanned()
        found_again = lambda *_args, **_kwargs: ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414") or []
        self.mode._scanner = None
        with patch("playbox.bluetooth_manage.pair_bluetooth_device", wraps=bm.pair_bluetooth_device) as spy, \
                patch("playbox.bluetooth_manage.scan_for_devices", found_again):
            result = self.mode.pair(SPEAKER.lower(), ctl)  # the address may come in lower case
        self.assertEqual(spy.call_args.kwargs["kind"], KIND_AUDIO)
        self.assertEqual((result["ok"], result["kind"], result["name"]), (True, "audio", "Kitchen Speaker"))

    def test_pairing_ends_a_scan_that_is_still_running(self) -> None:
        ctl = self.nearby_ctl()
        scanner = GatedScanner(self.clock, [BluetoothDevice(PAD, "Wireless Controller")], [])
        self.mode.start(30, ctl, scanner)
        self.assertTrue(scanner.in_second_round.wait(5))
        threading.Timer(0.1, scanner.release.set).start()  # the running round finishes soon
        result = self.mode.pair(PAD, ctl)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.mode.status()["state"], "done")
        self.assertEqual(scanner.calls, 2)  # no further rounds after the pair

    def test_a_refused_pairing_says_what_to_do(self) -> None:
        ctl = self.scanned(self.nearby_ctl())
        ctl.pair_fails = True
        ctl.connect_fails = True
        with patch("playbox.bluetooth_audio.time.sleep"):  # connect_bluetooth_device waits between tries
            result = self.mode.pair(PAD, ctl)
        self.assertFalse(result["ok"])
        self.assertFalse(result["connected"])
        self.assertTrue(result["message"].startswith("Could not pair Wireless Controller"), result["message"])
        self.assertIn("pairing mode", result["message"])
        self.assertIn(("remove", PAD), ctl.calls)  # what trust and connect left behind is cleared for the next try
        self.assertNotIn(PAD, [device["address"] for device in self.mode.status()["devices"]])

    def test_paired_but_not_connected_is_reported_as_such(self) -> None:
        ctl = self.scanned()
        ctl.connect_fails = True
        with patch("playbox.bluetooth_audio.time.sleep"):
            result = self.mode.pair(PAD, ctl)
        self.assertFalse(result["ok"])
        self.assertFalse(result["connected"])
        self.assertIn("Paired Wireless Controller, but it did not connect", result["message"])
        self.assertNotIn(PAD, [device["address"] for device in self.mode.status()["devices"]])

    def test_a_bad_address_is_refused_before_anything_runs(self) -> None:
        ctl = self.scanned()
        mark = len(ctl.calls)
        for bad in ("", "nope", "AA:BB:CC:DD:EE:FF; reboot", None):
            with self.subTest(bad=bad):
                result = self.mode.pair(bad, ctl)
                self.assertFalse(result["ok"])
                self.assertIn("valid Bluetooth address", result["message"])
        self.assertEqual(len(ctl.calls), mark)

    def test_a_device_that_is_not_in_the_list_but_known_to_bluez_can_be_paired(self) -> None:
        ctl = FakeCtl()
        ctl.add(PAD, "Wireless Controller", icon="input-gaming", uuids=(HID,))
        with patch("playbox.bluetooth_manage.pair_bluetooth_device", wraps=bm.pair_bluetooth_device) as spy:
            result = self.mode.pair(PAD, ctl)  # no scan was ever started
        self.assertTrue(result["ok"], result)
        self.assertEqual((spy.call_args.kwargs["kind"], result["kind"]), (KIND_CONTROLLER, "controller"))

    def test_a_device_nobody_knows_is_refused(self) -> None:
        ctl = self.scanned()
        result = self.mode.pair("AA:AA:AA:AA:AA:AA", ctl)
        self.assertFalse(result["ok"])
        self.assertIn("not nearby", result["message"])
        self.assertNotIn(("pair", "AA:AA:AA:AA:AA:AA"), ctl.calls)

    def test_only_one_pairing_at_a_time_and_no_new_scan_during_it(self) -> None:
        ctl = self.scanned()
        entered = threading.Event()
        release = threading.Event()
        original = ctl.__call__

        def slow(args, timeout):
            if tuple(args) == ("pair", PAD):
                entered.set()
                release.wait(5)
            return original(args, timeout)

        results: List[Dict[str, Any]] = []
        worker = threading.Thread(target=lambda: results.append(self.mode.pair(PAD, slow)))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            second = self.mode.pair(SPEAKER, ctl)
            self.assertFalse(second["ok"])
            self.assertIn("Another device is being paired", second["message"])
            self.assertFalse(self.mode.start(10, ctl, RoundScanner(self.clock, [[]])))
            began = time.monotonic()
            self.mode.status()  # a slow pairing does not block the page's polling either
            self.assertLess(time.monotonic() - began, 0.5)
        finally:
            release.set()
            worker.join(5)
        self.assertTrue(results and results[0]["ok"])

    def test_every_result_is_json_friendly(self) -> None:
        ctl = self.scanned()
        json.dumps(self.mode.status())
        json.dumps(self.mode.pair(PAD, ctl))
        json.dumps(self.mode.pair("bad", ctl))



# ---- the bond has to be real --------------------------------------------------------------------------------------


class BondCheckTests(PairingFixture):
    """pair() claims success only when `info` shows the device bonded. Same setup as the pairing tests above."""

    def pair_with_log(self, ctl: FakeCtl, address: str = PAD) -> tuple:
        out = io.StringIO()
        with patch("sys.stdout", out), patch("playbox.bluetooth_audio.time.sleep"):
            result = self.mode.pair(address, ctl)
        return result, out.getvalue()

    def test_a_bonded_and_connected_device_is_a_success_and_the_log_says_why(self) -> None:
        ctl = self.scanned()
        result, out = self.pair_with_log(ctl)
        self.assertTrue(result["ok"])
        self.assertIn("bond check 55:66:77:88:99:AA Wireless Controller: Paired=yes Bonded=yes Trusted=yes Connected=yes", out)
        self.assertNotIn(("remove", PAD), ctl.calls)

    def test_connected_but_never_bonded_is_not_a_success_and_is_removed(self) -> None:
        ctl = self.scanned()
        ctl.bond_fails = True  # `pair` fails, trust works, connect works: the real controller's behaviour
        mark = len(ctl.calls)
        result, out = self.pair_with_log(ctl)
        self.assertEqual(result, {
            "ok": False,
            "message": "Wireless Controller connected but did not finish pairing, so it would disconnect again. "
                       "Put it back in pairing mode and try again.",
            "name": "Wireless Controller", "kind": "controller", "connected": False,
        })
        self.assertIn(("remove", PAD), ctl.calls[mark:])
        self.assertNotIn(PAD, ctl.devices)
        self.assertNotIn(PAD, [device["address"] for device in self.mode.status()["devices"]])
        self.assertIn("Paired=no Bonded=no Trusted=yes Connected=yes", out)
        self.assertIn("removed 55:66:77:88:99:AA Wireless Controller (not bonded)", out)

    def test_a_bond_that_completes_a_moment_after_connect_is_a_success_and_nothing_is_removed(self) -> None:
        # The real controller: `pair` is cancelled, `connect` works, and our agent is asked to accept the pairing
        # about two seconds later. Declaring failure at the first look removed a bond that was about to exist.
        ctl = self.scanned()
        ctl.bond_fails = True
        ctl.late_bond_after = 3
        result, out = self.pair_with_log(ctl)
        self.assertEqual((result["ok"], result["connected"]), (True, True))
        self.assertEqual(result["message"], "Paired and connected Wireless Controller")
        self.assertNotIn(("remove", PAD), ctl.calls)
        self.assertIn("waiting for 55:66:77:88:99:AA to finish bonding", out)
        self.assertIn("Paired=yes Bonded=yes Trusted=yes Connected=yes", out)

    def test_a_bond_that_is_too_late_is_still_a_failure_after_the_wait(self) -> None:
        ctl = self.scanned()
        ctl.bond_fails = True
        ctl.late_bond_after = 100
        infos_before = sum(1 for call in ctl.calls if call == ("info", PAD))
        result, _out = self.pair_with_log(ctl)
        self.assertFalse(result["ok"])
        self.assertIn("did not finish pairing", result["message"])
        self.assertIn(("remove", PAD), ctl.calls)
        polls = sum(1 for call in ctl.calls if call == ("info", PAD)) - infos_before
        self.assertLessEqual(polls, 20)  # the wait is bounded by a count of polls, not by a clock that may not move

    def test_a_device_that_is_neither_bonded_nor_connected_is_given_up_on_quickly(self) -> None:
        ctl = self.scanned()
        ctl.pair_fails = True
        ctl.connect_fails = True
        infos_before = sum(1 for call in ctl.calls if call == ("info", PAD))
        result, _out = self.pair_with_log(ctl)
        self.assertFalse(result["ok"])
        self.assertIn("Could not pair", result["message"])
        polls = sum(1 for call in ctl.calls if call == ("info", PAD)) - infos_before
        self.assertLessEqual(polls, 6)

    def test_paired_but_not_bonded_does_not_count_either(self) -> None:
        ctl = self.scanned()
        ctl.devices[PAD]["bonded"] = False  # BlueZ says Paired: yes and Bonded: no
        result, _out = self.pair_with_log(ctl)
        self.assertFalse(result["ok"])
        self.assertIn("did not finish pairing", result["message"])
        self.assertIn(("remove", PAD), ctl.calls)

    def test_a_missing_paired_line_is_not_a_bond(self) -> None:
        ctl = self.scanned()
        ctl.hide_paired_line = True
        result, _out = self.pair_with_log(ctl)
        self.assertFalse(result["ok"])
        self.assertIn(("remove", PAD), ctl.calls)

    def test_paired_but_not_connected_keeps_its_own_message_and_is_not_removed(self) -> None:
        ctl = self.scanned()
        ctl.connect_fails = True
        result, out = self.pair_with_log(ctl)
        self.assertEqual((result["ok"], result["connected"]), (False, False))
        self.assertIn("Paired Wireless Controller, but it did not connect", result["message"])
        self.assertNotIn(("remove", PAD), ctl.calls)
        self.assertIn("Paired=yes Bonded=yes Trusted=yes Connected=no", out)

    def test_when_bluetoothctl_does_not_answer_the_final_check_nothing_is_claimed_or_removed(self) -> None:
        ctl = self.scanned()
        original = ctl.__call__
        paired = []
        infos_after_pair = []

        def flaky(args, timeout):
            args = tuple(args)
            if args == ("pair", PAD):
                paired.append(True)
            if args == ("info", PAD) and paired:
                infos_after_pair.append(True)
                if len(infos_after_pair) == 2:  # the one pair() runs itself, after pair_bluetooth_device's own
                    return CommandResult(124, "bluetoothctl timed out")
            return original(args, timeout)

        with patch("sys.stdout", io.StringIO()):
            result = self.mode.pair(PAD, flaky)
        self.assertFalse(result["ok"])
        self.assertIn("Could not confirm", result["message"])
        self.assertNotIn(("remove", PAD), ctl.calls)


class LiveListTests(PairingFixture):
    """A device is listed when it is heard, not when the round it was heard in ends."""

    def search(self, ctl: FakeCtl, during: Any) -> None:
        """One search whose first round calls `during(heard)`; what that sees is the page in the middle of a round."""
        rounds = []

        def scan(seconds: float, _runner: Any, _transport: str, _stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            rounds.append(seconds)
            if len(rounds) == 1:
                during(heard)
            self.clock.sleep(seconds)
            return []

        with patch("playbox.bluetooth_manage.scan_for_devices", scan), patch("sys.stdout", io.StringIO()) as self.log:
            self.mode.start(10, ctl)
            self.finish()

    def names(self) -> List[str]:
        return [entry["name"] for entry in self.mode.status()["devices"]]

    def test_a_device_is_on_the_page_while_the_round_still_runs(self) -> None:
        ctl, seen = FakeCtl(), []

        def during(heard: Any) -> None:
            self.clock.sleep(3)
            ctl.add(SPEAKER, "AirPods - Find My", icon="audio-headphones", cls="0x00240418")
            heard(f"[\x01\x1b[0;92m\x02NEW\x01\x1b[0m\x02] Device {SPEAKER} AirPods - Find My\n")
            seen.append(self.mode.status())

        self.search(ctl, during)
        self.assertEqual(seen[0]["state"], "scanning")
        self.assertEqual([(entry["name"], entry["kind"]) for entry in seen[0]["devices"]], [("AirPods - Find My", "audio")])
        self.assertEqual(self.names(), ["AirPods - Find My"])  # and only once when the round ends
        self.assertEqual(self.log.getvalue().count("found AirPods - Find My (audio) after 3 s"), 1)

    def test_a_search_that_repeats_itself_asks_about_a_device_once(self) -> None:
        ctl, asked = FakeCtl(), []

        def during(heard: Any) -> None:
            ctl.add(SPEAKER, "Kitchen Speaker", cls="0x00240414")
            mark = len(ctl.calls)
            for line in ("[NEW] Device {} Kitchen Speaker", "[CHG] Device {} RSSI: -42", "[CHG] Device {} Name: Kitchen Speaker",
                         "[CHG] Device {} Alias: Kitchen Speaker", "[NEW] Device {} Kitchen Speaker"):
                heard(line.format(SPEAKER) + "\n")
            asked.extend(ctl.calls[mark:])

        self.search(ctl, during)
        self.assertEqual(asked, [("info", SPEAKER)])

    def test_a_device_without_a_name_waits_for_it(self) -> None:
        ctl, seen = FakeCtl(), []

        def during(heard: Any) -> None:
            ctl.add(SPEAKER, SPEAKER.replace(":", "-"))
            heard(f"[NEW] Device {SPEAKER} {SPEAKER.replace(':', '-')}\n")
            seen.append(self.names())
            ctl.add(SPEAKER, "Kitchen Speaker", cls="0x00240414")
            heard(f"[CHG] Device {SPEAKER} Name: Kitchen Speaker\n")
            seen.append(self.names())

        self.search(ctl, during)
        self.assertEqual(seen, [[], ["Kitchen Speaker"]])

    def test_paired_and_vanished_devices_and_a_stopped_search_list_nothing(self) -> None:
        ctl, seen = FakeCtl(), []

        def during(heard: Any) -> None:
            ctl.add(SPEAKER, "Kitchen Speaker", paired=True)
            heard(f"[NEW] Device {SPEAKER} Kitchen Speaker\n")
            heard("[NEW] Device AA:AA:AA:AA:AA:AA Gone Already\n")
            seen.append(self.names())
            ctl.add(PAD, "Wireless Controller", icon="input-gaming")
            self.mode.stop()
            heard(f"[NEW] Device {PAD} Wireless Controller\n")
            seen.append(self.names())

        self.search(ctl, during)
        self.assertEqual(seen, [[], []])

    def test_a_problem_with_one_device_does_not_end_the_search(self) -> None:
        ctl = FakeCtl()

        def during(heard: Any) -> None:
            ctl.add(SPEAKER, "Kitchen Speaker", cls="0x00240414")
            with patch("playbox.bluetooth_manage._heard_devices", side_effect=RuntimeError("boom")), self.assertLogs("playbox", "WARNING"):
                heard(f"[NEW] Device {SPEAKER} Kitchen Speaker\n")

        self.search(ctl, during)
        self.assertEqual(self.names(), ["Kitchen Speaker"])  # the end of the round listed it
        self.assertEqual(self.mode.status()["state"], "done")

    def test_pairing_looks_again_at_what_a_device_is(self) -> None:
        """Listed before BlueZ knew its class, headphones still have to be paired the way headphones are."""
        for later, headphones in (({"cls": "0x00240418"}, True), ({}, False)):
            with self.subTest(later=later):
                ctl = FakeCtl()
                ctl.add(SPEAKER, "XM5", **later)
                self.mode._found = [{"address": SPEAKER, "name": "XM5", "kind": "other", "kind_label": "Other device"}]
                with patch.object(self.mode, "_pair_headphones", return_value={"ok": True, "message": "as headphones"}) as as_headphones, \
                        patch.object(self.mode, "_pair_once", return_value={"ok": True, "message": "as it is"}) as as_it_is:
                    self.mode.pair(SPEAKER, ctl)
                self.assertEqual((as_headphones.called, as_it_is.called), (headphones, not headphones))


class PairAtOnceTests(PairingFixture):
    """Headphones that have just answered a classic search are paired right away; they will not wait for another search."""

    # Exactly as bluetoothctl prints them: each colour is between \x01 and \x02.
    NEW = f"[\x01\x1b[0;92m\x02NEW\x01\x1b[0m\x02] Device {SPEAKER} AirPods - Find My\n"
    AGAIN = f"[\x01\x1b[0;93m\x02CHG\x01\x1b[0m\x02] Device {SPEAKER} RSSI: -43\n"

    def pair_during(self, *rounds: str) -> tuple:
        """Search; each of `rounds` is what one round prints, and Pair is pressed in the last. Returns answer, searches, steps."""
        ctl, searches, pressed = FakeCtl(), [], threading.Event()

        def scan(_seconds: float, _runner: Any, transport: str, stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            searches.append(transport)
            if pressed.is_set():  # the search that Pair makes: they answer, and that has to end it
                ctl.add(SPEAKER, "AirPods - Find My", cls="0x00240418")
                heard(self.AGAIN.replace(SPEAKER, PAD))
                self.assertFalse(stop.is_set())
                heard(self.NEW)
                self.assertTrue(stop.is_set())
                return []
            text = rounds[len(searches) - 1]
            if text:
                ctl.add(SPEAKER, "AirPods - Find My", cls="0x00240418")
                heard(text)
            if len(searches) == len(rounds):
                pressed.set()
                stop.wait(5)
            return []

        with patch("sys.stdout", io.StringIO()), patch("playbox.bluetooth_manage.scan_for_devices", scan):
            self.mode.start(75, ctl)
            self.assertTrue(pressed.wait(5))
            before, mark = len(searches), len(ctl.calls)
            answer = self.mode.pair(SPEAKER, ctl)
        steps = [call[0] for call in ctl.calls[mark:] if len(call) == 2 and call[1] == SPEAKER and call[0] in ("pair", "remove")]
        return answer, searches[before:], steps

    def test_no_second_search_after_they_answered_a_classic_one(self) -> None:
        for rounds in (("", self.NEW), (self.NEW, self.AGAIN), ("", self.NEW, "")):
            with self.subTest(rounds=rounds):
                answer, searches, steps = self.pair_during(*rounds)
                self.assertTrue(answer["ok"], answer)
                self.assertEqual((searches, steps), ([], ["pair"]))

    def test_otherwise_a_classic_search_that_ends_when_they_answer(self) -> None:
        for why, rounds in (
            ("heard over low energy only", (self.NEW,)),
            ("only remembered by BlueZ, which every search prints first", (self.NEW, self.NEW)),
            ("a low-energy search came after it", ("", self.NEW, "", "")),
        ):
            with self.subTest(why):
                answer, searches, steps = self.pair_during(*rounds)
                self.assertTrue(answer["ok"], answer)
                self.assertEqual((searches, steps), (["bredr"], ["remove", "pair"]))

    def test_connected_for_a_moment_is_not_given_as_the_reason_it_failed(self) -> None:
        entry = {"address": SPEAKER, "name": "Kitchen Speaker", "kind": "audio"}
        ctl = FakeCtl()
        ctl.add(SPEAKER, "Kitchen Speaker")
        with patch("sys.stdout", io.StringIO()):
            answer = self.mode._outcome(entry, bm.BluetoothActionResult(True, "Bluetooth connected", connected=True), ctl)
        self.assertEqual(answer["message"], "Could not pair Kitchen Speaker (it did not finish pairing). Make sure it is in pairing mode, then search again.")

    def call(self, connects: bool, pairs: bool = False, address_type: str = "public") -> tuple:
        """Pair headphones that were heard over low energy only. Returns the answer, the calls and searches made, and the steps."""
        ctl, done = FakeCtl(), []
        ctl.add(SPEAKER, "AirPods - Find My")
        described = ctl.info
        ctl.info = lambda address: described(address).replace("(public)", f"({address_type})")

        def caller(address: str) -> CommandResult:
            done.append("call " + address)
            if connects:
                ctl.devices[SPEAKER].update(connected=True, paired=pairs)
            return CommandResult(0 if connects else 1, "" if connects else "Call failed: Host is down")

        def scan(_seconds: float, _runner: Any, transport: str, _stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            done.append(transport)
            ctl.add(SPEAKER, "AirPods - Find My", cls="0x00240418")
            return []

        self.mode._classic_caller = caller
        self.mode._found = [{"address": SPEAKER, "name": "AirPods - Find My", "kind": "audio", "kind_label": ""}]
        with patch("sys.stdout", io.StringIO()) as log, patch("playbox.bluetooth_manage.scan_for_devices", scan):
            answer = self.mode.pair(SPEAKER, ctl)
        self.log = log.getvalue()
        return answer, done, [call[0] for call in ctl.calls if len(call) == 2 and call[1] == SPEAKER and call[0] in ("pair", "remove")]

    def test_heard_over_low_energy_they_are_called_over_classic_instead_of_searched_for(self) -> None:
        for pairs in (False, True):  # the call may have paired them already
            with self.subTest(pairs=pairs):
                answer, done, steps = self.call(connects=True, pairs=pairs)
                self.assertTrue(answer["ok"], answer)
                self.assertEqual((done, steps), (["call " + SPEAKER], ["pair"]))
                self.assertIn("called it over classic Bluetooth: connected", self.log)

    def test_when_they_do_not_take_the_call_they_are_searched_for(self) -> None:
        answer, done, steps = self.call(connects=False)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((done, steps), (["call " + SPEAKER, "bredr"], ["remove", "pair"]))
        self.assertIn("not connected after 0.0 s (Call failed: Host is down)", self.log)

    def test_an_address_that_only_exists_over_low_energy_is_not_called(self) -> None:
        _answer, done, _steps = self.call(connects=True, address_type="random")
        self.assertEqual(done, ["bredr"])

    def test_looking_again_for_a_controller_is_not_cut_short(self) -> None:
        ctl, stops = FakeCtl(), []

        def scan(_seconds: float, _runner: Any, _transport: str, stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            heard(f"[NEW] Device {PAD} Wireless Controller\n")
            stops.append(stop)
            ctl.add(PAD, "Wireless Controller", icon="input-gaming")
            return []

        with patch("sys.stdout", io.StringIO()), patch("playbox.bluetooth_manage.scan_for_devices", scan):
            entry = {"address": PAD, "name": "Wireless Controller", "kind": "controller"}
            self.assertEqual(self.mode._known_to_bluez(entry, ctl), entry)
        self.assertEqual(stops, [None])


class HeadphonesTests(PairingFixture):
    """Headphones that have not just answered are paired from a clean start: forgotten, found by a classic search, and paired."""

    def pair(self, ctl: FakeCtl, *found: bool) -> tuple:
        """Pair the speaker. `found`: whether each classic search finds it (the last one stays). Returns answer, searches, steps."""
        self.mode.start(10, ctl, RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "AirPods - Find My")]]))
        self.finish()
        self.mode._scanner = None
        rounds, mark, left = [], len(ctl.calls), list(found)

        def scan(_seconds: float, _runner: Any, transport: str, _stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            rounds.append(transport)
            if left.pop(0) if len(left) > 1 else left[0]:
                ctl.add(SPEAKER, "AirPods - Find My", icon="audio-headphones", cls="0x00240418", uuids=(SINK,))
            return []

        with patch("sys.stdout", io.StringIO()), patch("playbox.bluetooth_manage.scan_for_devices", scan), \
                patch("playbox.bluetooth_audio.time.sleep"):
            answer = self.mode.pair(SPEAKER, ctl)
        return answer, rounds, [call[0] for call in ctl.calls[mark:] if len(call) == 2 and call[1] == SPEAKER and call[0] in ("pair", "remove")]

    def near(self, ctl: Optional[FakeCtl] = None, **fields: Any) -> FakeCtl:
        ctl = ctl or FakeCtl()
        ctl.add(SPEAKER, "AirPods - Find My", **{"icon": "audio-headphones", "cls": "0x00240418", **fields})
        return ctl

    def test_they_are_forgotten_and_found_again_before_pairing(self) -> None:
        for fields in ({}, {"cls": ""}):  # seen by a classic search, or so far only over low energy
            with self.subTest(fields=fields):
                answer, rounds, steps = self.pair(self.near(**fields), True)
                self.assertEqual((answer["ok"], answer["message"]), (True, "Paired and connected AirPods - Find My"))
                self.assertEqual((rounds, steps), (["bredr"], ["remove", "pair"]))

    def test_slow_ones_get_three_searches(self) -> None:
        answer, rounds, _steps = self.pair(self.near(), False, False, True)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(rounds, ["bredr"] * 3)

    def test_not_found_again_there_is_nothing_to_pair_with(self) -> None:
        answer, rounds, steps = self.pair(self.near(), False)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["message"], "AirPods - Find My did not answer. Put it back in pairing mode, then search again.")
        self.assertEqual((rounds, steps), (["bredr"] * 3, ["remove"]))

    def failing_first(self) -> FakeCtl:
        """The first pairing never ends, and BlueZ forgets the device when the waiting is given up."""
        ctl = self.near()
        original, tries = ctl._device_command, []

        def command(name: str, address: str) -> CommandResult:
            if name == "pair":
                tries.append(address)
                if len(tries) == 1:
                    del ctl.devices[address]
                    return CommandResult(124, "bluetoothctl timed out")
            return original(name, address)

        ctl._device_command = command
        return ctl

    def test_a_failed_try_is_followed_by_one_more_and_the_page_says_so(self) -> None:
        shown = []
        look = self.mode._known_to_bluez

        def looking(entry, runner):
            shown.append(self.mode.status()["message"])
            return look(entry, runner)

        with patch.object(self.mode, "_known_to_bluez", looking):
            answer, rounds, steps = self.pair(self.failing_first(), True)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((rounds, steps.count("pair")), (["bredr", "bredr"], 2))
        self.assertIn("Keep it in pairing mode", shown[0])
        self.assertIn("Trying once more: put it back in pairing mode", shown[1])
        self.assertNotIn("Could not", " ".join(shown))  # it is not over yet
        self.assertEqual(self.mode.status()["message"], answer["message"])

    def test_gone_after_a_failed_try_the_real_reason_is_shown(self) -> None:
        answer, _rounds, steps = self.pair(self.failing_first(), True, False)
        self.assertEqual(answer["message"], "Could not pair AirPods - Find My (it did not answer). Make sure it is in pairing mode, then search again.")
        self.assertEqual(steps.count("pair"), 1)
        self.assertEqual(self.mode.status()["message"], answer["message"])

    def test_paired_but_not_connected_is_not_tried_again(self) -> None:
        answer, rounds, steps = self.pair(self.near(FakeCtl(connect_fails=True)), True)
        self.assertIn("but it did not connect", answer["message"])
        self.assertEqual((rounds, steps), (["bredr"], ["remove", "pair"]))

    def test_headphones_that_are_paired_already_are_never_forgotten(self) -> None:
        ctl = self.near()
        self.mode.start(10, ctl, RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "AirPods - Find My")]]))
        self.finish()
        ctl.devices[SPEAKER].update(paired=True, connected=True)  # it finished by itself in the meantime
        self.assertTrue(self.mode.pair(SPEAKER, ctl)["ok"])
        self.assertNotIn(("remove", SPEAKER), ctl.calls)

    def test_the_first_try_is_cut_short_and_other_commands_are_not(self) -> None:
        asked = []
        with patch.object(bm, "run_bluetoothctl", lambda args, timeout: asked.append((args[0], timeout))), \
                patch.object(type(self.mode._agent), "ready", True):
            runner = self.mode._pairing_runner(bm.run_bluetoothctl, bm.FIRST_AUDIO_PAIR_SECONDS)
            runner(["pair", SPEAKER], 30.0)
            runner(["connect", SPEAKER], 25.0)
        self.assertEqual(asked, [("pair", bm.FIRST_AUDIO_PAIR_SECONDS), ("connect", 25.0)])

    def test_a_device_that_is_gone_does_not_leave_the_page_at_pairing(self) -> None:
        ctl = self.scanned()
        answer = self.mode.pair("AA:AA:AA:AA:AA:AA", ctl)
        self.assertIn("not nearby", answer["message"])
        self.assertEqual(self.mode.status()["message"], answer["message"])


class RediscoveryTests(PairingFixture):
    """BlueZ drops a device it has not seen for a while; the listed device is looked for once more before pairing."""

    def test_a_device_bluez_forgot_is_found_again_by_one_more_scan(self) -> None:
        ctl = self.scanned()
        del ctl.devices[PAD]  # gone from BlueZ's cache, still in the page's list
        rounds = []

        def comes_back(index: int) -> None:
            rounds.append(index)
            ctl.add(PAD, "Wireless Controller", icon="input-gaming", uuids=(HID,))

        self.mode._scanner = RoundScanner(self.clock, [[]], on_round=comes_back)
        with patch("sys.stdout", io.StringIO()):
            result = self.mode.pair(PAD, ctl)
        self.assertTrue(result["ok"], result)
        self.assertEqual(rounds, [0])

    def test_headphones_bluez_forgot_are_looked_for_with_classic_searches(self) -> None:
        ctl = self.scanned()
        del ctl.devices[SPEAKER]
        self.mode._scanner = None
        rounds = []

        def scan(seconds: float, runner: Any, transport: str, stop: Any, heard: Any = None) -> List[BluetoothDevice]:
            rounds.append(transport)
            if len(rounds) == 2:  # slow to answer, like the real ones
                ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414", uuids=(SINK,))
            return []

        with patch("sys.stdout", io.StringIO()), patch("playbox.bluetooth_manage.scan_for_devices", scan):
            result = self.mode.pair(SPEAKER, ctl)
        self.assertTrue(result["ok"], result)
        self.assertEqual(rounds, ["bredr", "bredr"])

    def test_a_device_that_does_not_come_back_is_reported_as_gone(self) -> None:
        ctl = self.scanned()
        del ctl.devices[PAD]
        self.mode._scanner = RoundScanner(self.clock, [[]])
        with patch("sys.stdout", io.StringIO()):
            result = self.mode.pair(PAD, ctl)
        self.assertFalse(result["ok"])
        self.assertIn("not nearby", result["message"])
        self.assertNotIn(("pair", PAD), ctl.calls)

    def test_a_device_bluez_still_knows_costs_no_extra_scan(self) -> None:
        ctl = self.scanned()
        scanner = RoundScanner(self.clock, [[]])
        self.mode._scanner = scanner
        with patch("sys.stdout", io.StringIO()):
            self.mode.pair(PAD, ctl)
        self.assertEqual(scanner.chunks, [])


# ---- the agent -----------------------------------------------------------------------------------------------------


class FakeStdout:
    """Blocks in read() until something was fed or the process ended, like a real pipe."""

    def __init__(self) -> None:
        self.queue: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self.closed = False

    def feed(self, text: str) -> None:
        self.queue.put(text.encode())

    def end(self) -> None:
        self.queue.put(None)

    def read(self, size: int) -> bytes:
        item = self.queue.get()
        if item is None:
            self.queue.put(None)  # the end stays the end
            return b""
        return item

    def close(self) -> None:
        self.closed = True


class FakeStdin:
    def __init__(self, process: "FakeAgentProcess") -> None:
        self.process = process
        self.closed = False
        self.broken = False

    def write(self, data: bytes) -> int:
        if self.broken or self.closed:
            raise BrokenPipeError(32, "Broken pipe")
        for command in data.decode().splitlines():
            self.process.received(command)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeAgentProcess:
    """What `bluetoothctl --agent NoInputNoOutput` does with the commands it is given, as far as the code cares."""

    _pids = itertools.count(4000)

    def __init__(self, ignore_terminate: bool = False, registered: bool = True, answers_default_agent: bool = True) -> None:
        self.pid = next(self._pids)
        self.stdin = FakeStdin(self)
        self.stdout = FakeStdout()
        self.written: List[str] = []
        self.returncode: Optional[int] = None
        self.terminated = False
        self.killed = False
        self.reaped = False
        self.ignore_terminate = ignore_terminate
        self.registered = registered  # has `--agent` finished registering?
        self.answers_default_agent = answers_default_agent

    def received(self, command: str) -> None:
        self.written.append(command)
        if command == "agent NoInputNoOutput":
            self.stdout.feed("Agent is already registered\n" if self.registered else "Agent registered\n")
            self.registered = True
        elif command == "default-agent" and self.answers_default_agent:
            self.stdout.feed("Default agent request successful\n" if self.registered else "No agent is registered\n")
        elif command == "pairable on":
            self.stdout.feed("Changing pairable on succeeded\n")

    def poll(self) -> Optional[int]:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if not self.ignore_terminate:
            self._die(-15)

    def kill(self) -> None:
        self.killed = True
        self._die(-9)

    def wait(self, timeout: Optional[float] = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake bluetoothctl", timeout or 0)
        self.reaped = True
        return self.returncode

    def _die(self, code: int) -> None:
        self.returncode = code
        self.stdout.end()


class FakeAgentFactory:
    def __init__(self, **options: Any) -> None:
        self.options = options
        self.processes: List[FakeAgentProcess] = []
        self.error: Optional[Exception] = None

    def __call__(self) -> FakeAgentProcess:
        if self.error is not None:
            raise self.error
        process = FakeAgentProcess(**self.options)
        self.processes.append(process)
        return process

    @property
    def starts(self) -> int:
        return len(self.processes)

    @property
    def last(self) -> FakeAgentProcess:
        return self.processes[-1]


def wait_until(condition: Any, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return bool(condition())


class BluetoothAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.out = io.StringIO()
        patcher = patch("sys.stdout", self.out)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.factory = FakeAgentFactory()
        self.agent = bm.BluetoothAgent(self.factory)
        self.addCleanup(self.agent.stop, "test over")

    def test_start_runs_one_process_and_sets_it_up_as_the_default_agent(self) -> None:
        self.assertTrue(self.agent.start())
        process = self.factory.last
        self.assertEqual(process.written[:3], ["agent NoInputNoOutput", "default-agent", "pairable on"])
        self.assertTrue(wait_until(lambda: self.agent.ready))
        self.assertTrue(self.agent.running)

    def test_starting_again_keeps_the_same_process(self) -> None:
        self.agent.start()
        first = self.agent.process
        self.assertTrue(self.agent.start())
        self.assertIs(self.agent.process, first)
        self.assertEqual(self.factory.starts, 1)

    def test_a_process_that_died_is_replaced_and_reaped(self) -> None:
        self.agent.start()
        first = self.factory.last
        first._die(1)
        self.assertFalse(self.agent.running)
        self.assertTrue(self.agent.start())
        self.assertEqual(self.factory.starts, 2)
        self.assertTrue(first.reaped)

    def test_a_default_agent_request_that_came_too_early_is_repeated_once_registered(self) -> None:
        self.factory.options = {"registered": False}
        process_holder: List[FakeAgentProcess] = []
        real = self.factory.__call__

        def factory() -> FakeAgentProcess:
            process = real()
            process.registered = False
            process.ignore_agent_command = True  # --agent has not finished registering yet
            process_holder.append(process)
            return process

        agent = bm.BluetoothAgent(factory)
        self.addCleanup(agent.stop, "test over")
        with patch.object(FakeAgentProcess, "received", autospec=True) as received:
            def behave(self_inner: FakeAgentProcess, command: str) -> None:
                self_inner.written.append(command)
                if command == "default-agent":
                    self_inner.stdout.feed("Default agent request successful\n" if self_inner.registered else "No agent is registered\n")
            received.side_effect = behave
            agent.start()
            process = process_holder[0]
            self.assertTrue(wait_until(lambda: process.written.count("default-agent") == 1))
            self.assertFalse(agent.ready)  # "No agent is registered"
            process.registered = True
            process.stdout.feed("[NEW] Controller 00:11:22:33:44:55 hci0\nAgent registered\n")
            self.assertTrue(wait_until(lambda: agent.ready))
        self.assertEqual(process.written.count("default-agent"), 2)

    def test_the_output_is_drained_all_the_time_and_only_the_last_lines_are_kept(self) -> None:
        self.agent.start()
        process = self.factory.last
        for number in range(3000):
            process.stdout.feed(f"[CHG] Device AA:BB:CC:DD:EE:FF RSSI: line {number}\n")
        self.assertTrue(wait_until(lambda: process.stdout.queue.qsize() == 0))
        self.assertTrue(wait_until(lambda: any(line.endswith("line 2999") for line in self.agent.last_lines())))
        lines = self.agent.last_lines()
        self.assertEqual(len(lines), bm.AGENT_OUTPUT_LINES)
        self.assertFalse(any(line.endswith("line 0") for line in lines))

    def test_a_question_waiting_for_yes_is_answered_even_without_a_newline(self) -> None:
        self.agent.start()
        process = self.factory.last
        process.stdout.feed("[agent] Confirm passkey 123456 (yes/no): ")
        self.assertTrue(wait_until(lambda: "yes" in process.written))
        process.stdout.feed("[agent] Authorize service 0000110b-0000-1000-8000-00805f9b34fb (yes/no): \n")
        self.assertTrue(wait_until(lambda: process.written.count("yes") == 2))
        self.assertIn("answering yes", self.out.getvalue())

    def test_a_question_split_over_two_reads_is_answered_once(self) -> None:
        self.agent.start()
        process = self.factory.last
        process.stdout.feed("[agent] Accept pa")
        process.stdout.feed("iring (yes/no): ")
        self.assertTrue(wait_until(lambda: "yes" in process.written))
        time.sleep(0.05)
        self.assertEqual(process.written.count("yes"), 1)

    def test_stop_terminates_reaps_and_logs_the_last_output(self) -> None:
        self.agent.start()
        process = self.factory.last
        process.stdout.feed("Failed to pair: org.bluez.Error.AuthenticationCanceled\n")
        self.assertTrue(wait_until(lambda: any("Failed to pair" in line for line in self.agent.last_lines())))
        self.agent.stop("test")
        self.assertTrue(process.terminated and process.reaped)
        self.assertFalse(process.killed)
        self.assertFalse(self.agent.running)
        self.assertIn("agent: stopped (test); last output:", self.out.getvalue())
        self.assertIn("Failed to pair", self.out.getvalue())
        self.agent.stop("again")  # stopping twice is fine
        self.assertEqual(self.out.getvalue().count("agent: stopped"), 1)

    def test_a_process_that_ignores_terminate_is_killed_and_reaped(self) -> None:
        self.factory.options = {"ignore_terminate": True}
        self.agent.start()
        process = self.factory.last
        self.agent.stop("test")
        self.assertTrue(process.terminated and process.killed and process.reaped)

    def test_a_missing_bluetoothctl_is_not_an_error(self) -> None:
        self.factory.error = FileNotFoundError(2, "No such file or directory: 'bluetoothctl'")
        self.assertFalse(self.agent.start())
        self.assertFalse(self.agent.running)
        self.assertIn("bluetoothctl is not installed", self.out.getvalue())
        self.agent.stop("nothing to stop")

    def test_any_other_start_failure_is_also_survived(self) -> None:
        self.factory.error = PermissionError(13, "denied")
        self.assertFalse(self.agent.start())
        self.assertIn("could not start", self.out.getvalue())

    def test_a_process_whose_stdin_is_already_broken_does_not_raise(self) -> None:
        def broken() -> FakeAgentProcess:
            process = FakeAgentProcess()
            process.stdin.broken = True
            return process

        agent = bm.BluetoothAgent(broken)
        self.addCleanup(agent.stop, "test over")
        self.assertTrue(agent.start())

    def test_the_real_factory_starts_an_interactive_bluetoothctl_with_open_pipes(self) -> None:
        with patch("playbox.bluetooth_manage.subprocess.Popen") as popen:
            bm.start_agent_process()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["bluetoothctl", "--agent", "NoInputNoOutput"])
        self.assertEqual((kwargs["stdin"], kwargs["stdout"], kwargs["stderr"], kwargs["bufsize"]),
                         (subprocess.PIPE, subprocess.PIPE, subprocess.STDOUT, 0))

    def test_the_real_factory_without_bluetoothctl_gives_no_agent_and_no_crash(self) -> None:
        with patch("playbox.bluetooth_manage.subprocess.Popen", side_effect=FileNotFoundError(2, "bluetoothctl")):
            self.assertFalse(bm.BluetoothAgent(bm.start_agent_process).start())

    def test_terminate_reaps_a_real_child_and_kills_one_that_ignores_terminate(self) -> None:
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        bm._terminate(sleeper)
        self.assertIsNotNone(sleeper.returncode)  # reaped: no zombie
        stubborn = subprocess.Popen(
            [sys.executable, "-c", "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('up', flush=True); time.sleep(60)"],
            stdout=subprocess.PIPE,
        )
        self.addCleanup(stubborn.stdout.close)
        self.assertEqual(stubborn.stdout.readline().strip(), b"up")  # the handler is installed
        with patch.object(bm, "AGENT_STOP_WAIT_SECONDS", 0.3):
            bm._terminate(stubborn)
        self.assertIsNotNone(stubborn.returncode)
        self.assertEqual(stubborn.returncode, -9)  # SIGKILL


class AgentLifetimeTests(unittest.TestCase):
    """The agent as PairingMode keeps it: the window, a pairing, the grace period, stop(), errors and the safety limit."""

    def setUp(self) -> None:
        self.out = io.StringIO()
        for patcher in (patch("sys.stdout", self.out), patch("playbox.bluetooth_audio.unblock_bluetooth_adapter")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        self.factory = FakeAgentFactory()
        self.mode = self.make_mode()
        self.addCleanup(self.mode.close)

    def make_mode(self, **options: Any) -> PairingMode:
        settings = dict(clock=self.clock, sleep=self.clock.sleep, agent_factory=self.factory, agent_poll_seconds=0,
                        agent_ready_seconds=2.0, grace_seconds=20, hard_limit_seconds=180)
        settings.update(options)
        return PairingMode(**settings)

    def nearby_ctl(self) -> FakeCtl:
        ctl = FakeCtl(powered=False)
        ctl.add(SPEAKER, "Kitchen Speaker", icon="audio-card", cls="0x00240414", uuids=(SINK,))
        ctl.add(PAD, "Wireless Controller", icon="input-gaming", uuids=(HID,))
        return ctl

    def scan(self, ctl: Optional[FakeCtl] = None, mode: Optional[PairingMode] = None, seconds: float = 10) -> FakeCtl:
        mode = mode or self.mode
        ctl = ctl or self.nearby_ctl()
        scanner = RoundScanner(self.clock, [[BluetoothDevice(SPEAKER, "Kitchen Speaker"), BluetoothDevice(PAD, "Wireless Controller")]])
        self.assertTrue(mode.start(seconds, ctl, scanner))
        self.assertTrue(mode.wait(5))
        return ctl

    def agent_stopped(self, process: FakeAgentProcess) -> bool:
        return process.terminated and process.reaped and not self.mode._agent.running

    # -- starting --

    def test_the_agent_starts_with_the_search_and_is_the_default_agent(self) -> None:
        ctl = self.scan()
        self.assertEqual(self.factory.starts, 1)
        process = self.factory.last
        self.assertEqual(process.written[:3], ["agent NoInputNoOutput", "default-agent", "pairable on"])
        self.assertTrue(wait_until(lambda: self.mode._agent.ready))
        self.assertIsNone(process.poll())
        # the one-shot agent commands (whose agent would end with the command) are not used when the real one is up
        self.assertNotIn(("agent", "NoInputNoOutput"), ctl.calls)
        self.assertNotIn(("default-agent",), ctl.calls)
        self.assertIn(("pairable", "on"), ctl.calls)
        self.assertIn("agent: started", self.out.getvalue())

    def test_the_agent_is_not_started_when_bluetooth_will_not_power_on(self) -> None:
        ctl = self.nearby_ctl()
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("power", "on"):
                return CommandResult(1, "Failed to set power on: org.bluez.Error.Blocked")
            return original(args, timeout)

        self.mode.start(10, runner, RoundScanner(self.clock, [[]]))
        self.assertTrue(self.mode.wait(5))
        self.assertEqual((self.mode.status()["state"], self.factory.starts), ("error", 0))

    def test_without_a_factory_a_fake_runner_never_starts_a_real_bluetoothctl(self) -> None:
        mode = PairingMode(clock=self.clock, sleep=self.clock.sleep, agent_poll_seconds=0)  # no agent_factory
        with patch("playbox.bluetooth_manage.subprocess.Popen") as popen:
            ctl = self.scan(mode=mode)
        popen.assert_not_called()
        self.assertIn(("default-agent",), ctl.calls)  # the old one-shot preparation instead

    def test_a_missing_bluetoothctl_does_not_stop_the_search_or_the_pairing(self) -> None:
        self.factory.error = FileNotFoundError(2, "bluetoothctl")
        ctl = self.scan()
        status = self.mode.status()
        self.assertEqual(status["state"], "done")
        self.assertEqual(len(status["devices"]), 2)
        self.assertIn(("default-agent",), ctl.calls)  # the one-shot fallback
        self.assertIn("bluetoothctl is not installed", self.out.getvalue())
        self.assertTrue(self.mode.pair(PAD, ctl)["ok"])
        self.assertEqual(self.factory.starts, 0)

    # -- while pairing --

    def test_pair_uses_the_agent_that_is_already_running(self) -> None:
        ctl = self.scan()
        process = self.factory.last
        seen = []
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("pair", PAD):
                seen.append((process.poll(), self.factory.starts, process.terminated))
            return original(args, timeout)

        self.assertTrue(self.mode.pair(PAD, runner)["ok"])
        self.assertEqual(seen, [(None, 1, False)])  # alive, the only process ever started, not being stopped
        self.assertEqual(self.factory.starts, 1)

    def test_pair_after_the_agent_was_stopped_starts_a_new_one_and_waits_for_it(self) -> None:
        ctl = self.scan()
        first = self.factory.last
        self.clock.now += 25
        self.assertTrue(self.mode.check_agent())
        self.assertTrue(self.agent_stopped(first))
        result = self.mode.pair(PAD, ctl)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.factory.starts, 2)
        self.assertTrue(self.mode._agent.ready)

    def test_the_agent_outlives_a_pairing_by_the_grace_period(self) -> None:
        ctl = self.scan()
        process = self.factory.last
        self.clock.now += 100  # long after the window; the grace period has run out ...
        self.assertTrue(self.mode.check_agent())
        self.mode.pair(PAD, ctl)  # ... so pair() starts a fresh agent
        fresh = self.factory.last
        self.assertIsNot(fresh, process)
        self.clock.now += 19
        self.assertFalse(self.mode.check_agent())
        self.assertIsNone(fresh.poll())
        self.clock.now += 2
        self.assertTrue(self.mode.check_agent())
        self.assertTrue(self.agent_stopped(fresh))

    def test_a_running_pairing_keeps_the_agent_even_past_the_grace_period(self) -> None:
        ctl = self.scan()
        process = self.factory.last
        entered, release = threading.Event(), threading.Event()
        original = ctl.__call__

        def slow(args, timeout):
            if tuple(args) == ("pair", PAD):
                entered.set()
                release.wait(5)
            return original(args, timeout)

        results: List[Dict[str, Any]] = []
        worker = threading.Thread(target=lambda: results.append(self.mode.pair(PAD, slow)))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.clock.now += 60  # far beyond the grace period, but a pair is running
            self.assertFalse(self.mode.check_agent())
            self.mode.stop()  # stop() must not pull the agent out from under it either
            self.assertIsNone(process.poll())
        finally:
            release.set()
            worker.join(5)
        self.assertTrue(results[0]["ok"])
        self.assertIsNone(process.poll())  # now in its grace period
        self.clock.now += 21
        self.assertTrue(self.mode.check_agent())

    # -- ending --

    def test_the_agent_stays_through_the_grace_period_after_the_window_and_then_stops(self) -> None:
        self.scan()
        process = self.factory.last
        self.assertFalse(self.mode.check_agent())
        self.clock.now += 19
        self.assertFalse(self.mode.check_agent())
        self.assertIsNone(process.poll())
        self.clock.now += 2
        self.assertTrue(self.mode.check_agent())
        self.assertTrue(self.agent_stopped(process))
        self.assertFalse(process.killed)
        self.assertIn("agent: stopped (grace period over)", self.out.getvalue())

    def test_the_watchdog_thread_stops_the_agent_by_itself(self) -> None:
        mode = self.make_mode(agent_poll_seconds=0.01)
        self.addCleanup(mode.close)
        self.scan(mode=mode)
        process = self.factory.last
        self.clock.now += 25
        self.assertTrue(wait_until(lambda: process.terminated and process.reaped))
        self.assertTrue(wait_until(lambda: mode._watchdog is None))

    def test_a_second_search_inside_the_grace_period_keeps_the_same_agent(self) -> None:
        ctl = self.scan()
        process = self.factory.last
        self.clock.now += 10
        self.scan(ctl)
        self.assertEqual(self.factory.starts, 1)
        self.assertIsNone(process.poll())

    def test_the_agent_stays_for_the_whole_window_however_long(self) -> None:
        scanner = GatedScanner(self.clock, [], [])
        self.mode.start(120, self.nearby_ctl(), scanner)
        self.assertTrue(scanner.in_second_round.wait(5))
        self.clock.now += 100  # past the grace period, but the window is open
        self.assertFalse(self.mode.check_agent())
        self.assertIsNone(self.factory.last.poll())
        scanner.release.set()
        self.assertTrue(self.mode.wait(5))

    def test_stop_ends_the_agent_at_once(self) -> None:
        scanner = GatedScanner(self.clock, [], [])
        self.mode.start(30, self.nearby_ctl(), scanner)
        self.assertTrue(scanner.in_second_round.wait(5))
        process = self.factory.last
        self.mode.stop()
        self.assertTrue(self.agent_stopped(process))
        self.assertIn("agent: stopped (search stopped)", self.out.getvalue())
        scanner.release.set()
        self.assertTrue(self.mode.wait(5))

    def test_stop_during_the_grace_period_also_ends_it(self) -> None:
        self.scan()
        process = self.factory.last
        self.mode.stop()
        self.assertTrue(self.agent_stopped(process))

    def test_an_error_in_the_search_ends_the_agent(self) -> None:
        ctl = self.nearby_ctl()
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("pairable", "on"):
                raise RuntimeError("boom")
            return original(args, timeout)

        with self.assertLogs("playbox.bluetooth_manage", level="ERROR"):
            self.mode.start(10, runner, RoundScanner(self.clock, [[]]))
            self.assertTrue(self.mode.wait(5))
        self.assertEqual(self.mode.status()["state"], "error")
        self.assertTrue(self.agent_stopped(self.factory.last))

    def test_an_error_while_pairing_ends_the_agent(self) -> None:
        ctl = self.scan()
        process = self.factory.last
        original = ctl.__call__

        def runner(args, timeout):
            if tuple(args) == ("pair", PAD):
                raise RuntimeError("boom")
            return original(args, timeout)

        with self.assertLogs("playbox.bluetooth_manage", level="ERROR"):
            result = self.mode.pair(PAD, runner)
        self.assertFalse(result["ok"])
        self.assertIn("Pairing failed", result["message"])
        self.assertTrue(self.agent_stopped(process))

    def test_the_safety_limit_ends_the_agent_even_in_the_middle_of_a_search(self) -> None:
        mode = self.make_mode(hard_limit_seconds=50)
        self.addCleanup(mode.close)
        scanner = GatedScanner(self.clock, [], [])
        mode.start(120, self.nearby_ctl(), scanner)
        self.assertTrue(scanner.in_second_round.wait(5))
        process = self.factory.last
        self.clock.now += 40
        self.assertFalse(mode.check_agent())
        self.clock.now += 20  # 60 s after it started
        self.assertTrue(mode.check_agent())
        self.assertTrue(process.terminated and process.reaped)
        self.assertIn("agent: stopped (safety limit reached)", self.out.getvalue())
        scanner.release.set()
        self.assertTrue(mode.wait(5))

    def test_the_default_safety_limit_is_three_minutes(self) -> None:
        self.assertEqual(bm.AGENT_HARD_LIMIT_SECONDS, 180.0)
        self.assertEqual(bm.AGENT_GRACE_SECONDS, 20.0)

    def test_a_process_that_ignores_terminate_is_killed_not_left_behind(self) -> None:
        self.factory.options = {"ignore_terminate": True}
        self.scan()
        process = self.factory.last
        self.mode.stop()
        self.assertTrue(process.terminated and process.killed and process.reaped)

    def test_close_stops_everything_even_during_a_pairing(self) -> None:
        self.scan()
        process = self.factory.last
        self.mode.close()
        self.assertTrue(self.agent_stopped(process))
        self.mode.close()  # twice is fine

    # -- which runner pair_bluetooth_device gets --

    def test_with_a_ready_agent_pair_runs_a_plain_bluetoothctl_pair_not_one_with_its_own_agent(self) -> None:
        ctl = self.scan()
        with patch.object(bm, "run_bluetoothctl", ctl), \
             patch("playbox.bluetooth_manage.pair_bluetooth_device", wraps=bm.pair_bluetooth_device) as spy:
            result = self.mode.pair(PAD, ctl)  # `ctl` stands in for the real runner here
        self.assertTrue(result["ok"], result)
        # pair_bluetooth_device_once starts `bluetoothctl --agent ... pair` only for the real runner itself; a wrapper
        # makes it use a plain `pair`, whose questions go to the long-lived agent.
        self.assertIsNot(spy.call_args.args[1], ctl)
        self.assertIn(("pair", PAD), ctl.calls)

    def test_without_a_ready_agent_the_old_way_stays(self) -> None:
        self.factory.options = {"answers_default_agent": False}
        mode = self.make_mode(agent_ready_seconds=0.05)
        self.addCleanup(mode.close)
        ctl = self.scan(mode=mode)
        with patch.object(bm, "run_bluetoothctl", ctl), \
             patch("playbox.bluetooth_manage.pair_bluetooth_device", wraps=bm.pair_bluetooth_device) as spy:
            result = mode.pair(PAD, ctl)
        self.assertTrue(result["ok"], result)
        self.assertIs(spy.call_args.args[1], ctl)
        self.assertIn("not confirmed as the default agent", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
