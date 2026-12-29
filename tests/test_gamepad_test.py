"""The guided controller test: listing pads, the table of expected controls, and the checklist a test builds.

No real evdev: a fake module hands out fake devices whose events the test feeds by hand, and the reader is driven one round
at a time (`threaded=False`) on a fake clock. One test at the end runs the real thread against a pipe.
"""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
from collections import namedtuple
from typing import Any, Dict, List, Optional, Tuple

from playbox import gamepad_input as gi
from playbox import gamepad_test as gt

AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")
RawEvent = namedtuple("RawEvent", "type code value")

PATH = "/dev/input/event1"
PATH2 = "/dev/input/event2"
KEY, ABS = gt.EV_KEY, gt.EV_ABS

# What the codes are called in the kernel header, written out again here on purpose.
BTN_SOUTH, BTN_EAST, BTN_C, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x132, 0x133, 0x134
BTN_TL, BTN_TR, BTN_TL2, BTN_TR2, BTN_SELECT, BTN_START = 0x136, 0x137, 0x138, 0x139, 0x13A, 0x13B
BTN_MODE, BTN_THUMBL, BTN_THUMBR = 0x13C, 0x13D, 0x13E
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_BRAKE, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x0A, 0x10, 0x11


class FakeClock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


class FakeDevice:
    _next_fd = 200

    def __init__(self, name: str, keys: List[int], axes: Optional[Dict[int, Tuple[int, int, int]]] = None) -> None:
        """`axes` maps a code to (minimum, maximum, value when opened)."""
        FakeDevice._next_fd += 1
        self.fd = FakeDevice._next_fd
        self.name = name
        self.keys = list(keys)
        self.axes = dict(axes or {})
        self.pending: List[RawEvent] = []
        self.unplugged = False
        self.closed = False
        self.grab_calls = 0

    def capabilities(self) -> Dict[int, Any]:
        caps: Dict[int, Any] = {0: [0, 1, 3], KEY: list(self.keys)}
        if self.axes:
            caps[ABS] = [(code, AbsInfo(start, lo, hi, 0, 0, 0)) for code, (lo, hi, start) in self.axes.items()]
        return caps

    def read(self):
        if self.unplugged:
            raise OSError(19, "No such device")
        events, self.pending = self.pending, []
        if not events:
            raise BlockingIOError()
        return iter(events)

    def grab(self) -> None:  # a test must never take the device away from other readers
        self.grab_calls += 1

    def close(self) -> None:
        self.closed = True


class FakeEvdev:
    def __init__(self) -> None:
        self.devices: Dict[str, FakeDevice] = {}
        self.open_errors: Dict[str, Exception] = {}
        self.open_calls: List[str] = []
        self.list_error: Optional[Exception] = None

    def list_devices(self) -> List[str]:
        if self.list_error:
            raise self.list_error
        return sorted(self.devices)

    def InputDevice(self, path: str) -> FakeDevice:  # noqa: N802 - the real module's name
        self.open_calls.append(path)
        if path in self.open_errors:
            raise self.open_errors[path]
        if path not in self.devices:
            raise FileNotFoundError(path)
        return self.devices[path]

    def selector(self, readers, writers, errors, timeout):
        by_fd = {device.fd: device for device in self.devices.values()}
        return [fd for fd in readers if by_fd[fd].pending or by_fd[fd].unplugged], [], []


STICKS = {ABS_X: (-32768, 32767, 0), ABS_Y: (-32768, 32767, 0), ABS_RX: (-32768, 32767, 0), ABS_RY: (-32768, 32767, 0)}
TRIGGERS = {ABS_Z: (0, 255, 0), ABS_RZ: (0, 255, 0)}
HATS = {ABS_HAT0X: (-1, 1, 0), ABS_HAT0Y: (-1, 1, 0)}
XBOX_KEYS = [BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST, BTN_TL, BTN_TR, BTN_SELECT, BTN_START, BTN_MODE, BTN_THUMBL, BTN_THUMBR]


def xbox_pad(name: str = "Xbox Wireless Controller") -> FakeDevice:
    """Face buttons, shoulders, analog triggers on ABS_Z/ABS_RZ, two sticks and a hat D-pad."""
    return FakeDevice(name, XBOX_KEYS, {**STICKS, **TRIGGERS, **HATS})


def snes_pad(name: str = "8BitDo SN30") -> FakeDevice:
    """No sticks and no triggers: the eight buttons and a hat D-pad."""
    return FakeDevice(name, [BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST, BTN_TL, BTN_TR, BTN_SELECT, BTN_START], HATS)


def everything_pad() -> FakeDevice:
    """Claims every code the table knows, including button triggers and button D-pad."""
    keys = XBOX_KEYS + [BTN_TL2, BTN_TR2, 0x220, 0x221, 0x222, 0x223]
    return FakeDevice("Everything Pad", keys, {**STICKS, **TRIGGERS, **HATS})


def events_for(control: gt.Control, device: FakeDevice, alternative: Optional[gt.Alternative] = None) -> List[RawEvent]:
    """The press and release of one control, using the first alternative the device can send (or the one given)."""
    for event_type, code, direction in ([alternative] if alternative else control.alternatives):
        if event_type == KEY and code in device.keys:
            return [RawEvent(KEY, code, 1), RawEvent(KEY, code, 0)]
        if event_type == ABS and code in device.axes:
            low, high, start = device.axes[code]
            return [RawEvent(ABS, code, high if direction > 0 else low), RawEvent(ABS, code, start)]
    raise AssertionError(f"{device.name} can not send {control.id}")


class Harness:
    def __init__(self, device: FakeDevice, path: str = PATH, **kwargs: Any) -> None:
        self.clock = FakeClock()
        self.evdev = FakeEvdev()
        self.device = device
        self.evdev.devices[path] = device
        self.test = gt.GamepadTest(loader=lambda: self.evdev, clock=self.clock, selector=self.evdev.selector, threaded=False)
        self.snapshot = self.test.start(path, **kwargs)

    def feed(self, *events: Tuple[int, int, int], advance: float = 0.0) -> Dict[str, Any]:
        self.device.pending.extend(RawEvent(*event) for event in events)
        self.clock.now += advance
        self.test.poll_once()
        self.snapshot = self.test.snapshot()
        return self.snapshot

    def control(self, snapshot: Optional[Dict[str, Any]], control_id: str) -> Dict[str, Any]:
        return next(c for c in (snapshot or self.snapshot)["controls"] if c["id"] == control_id)

    def seen(self) -> List[str]:
        return [c["id"] for c in self.snapshot["controls"] if c["seen"]]


# ---- listing controllers ---------------------------------------------------------------------------------------------


class ListGamepadsTests(unittest.TestCase):
    def test_without_evdev_nothing_is_listed_and_it_says_so(self) -> None:
        self.assertEqual(gt.list_gamepads(loader=lambda: None), [])
        self.assertFalse(gt.evdev_available(loader=lambda: None))
        self.assertTrue(gt.evdev_available(loader=lambda: FakeEvdev()))

    def test_pads_are_listed_and_keyboards_mice_sensors_and_the_pis_own_devices_are_not(self) -> None:
        evdev = FakeEvdev()
        evdev.devices = {
            "/dev/input/event1": xbox_pad("Xbox Wireless Controller"),
            "/dev/input/event2": FakeDevice("Logitech Keyboard K380", list(range(1, 90))),
            "/dev/input/event3": FakeDevice("USB Optical Mouse", [0x110, 0x111, 0x112]),
            "/dev/input/event4": FakeDevice("Wireless Controller Motion Sensors", [], {0: (-8000, 8000, 0), 1: (-8000, 8000, 0)}),
            "/dev/input/event5": FakeDevice("Wireless Controller Touchpad", [0x110, 0x14A]),
            "/dev/input/event6": FakeDevice("vc4-hdmi", [28, 103, 108]),
            "/dev/input/event7": FakeDevice("gpio-keys", [103, 108, 28]),
            "/dev/input/event8": FakeDevice("Generic USB Joystick", [0x120, 0x121, 0x122], {0: (0, 255, 128), 1: (0, 255, 128)}),
            "/dev/input/event9": FakeDevice("Fire TV Remote", [164, 115]),
            "/dev/input/event10": FakeDevice("Cheap Gamepad", [103, 108, 28]),  # sends keyboard codes, but calls itself a pad
            "/dev/input/event11": FakeDevice("Nintendo Switch Pro Controller IMU", [], {0: (-32767, 32767, 0)}),
        }
        found = gt.list_gamepads(loader=lambda: evdev)
        self.assertEqual([pad["name"] for pad in found], ["Cheap Gamepad", "Generic USB Joystick", "Xbox Wireless Controller"])
        self.assertEqual(found[2], {"path": "/dev/input/event1", "name": "Xbox Wireless Controller", "connected": True})
        json.dumps(found)

    def test_every_device_that_was_opened_to_look_is_closed_again(self) -> None:
        evdev = FakeEvdev()
        evdev.devices = {PATH: xbox_pad(), PATH2: FakeDevice("Mouse", [0x110])}
        gt.list_gamepads(loader=lambda: evdev)
        self.assertTrue(all(device.closed for device in evdev.devices.values()))

    def test_unreadable_devices_are_skipped_and_an_unreadable_directory_means_none(self) -> None:
        evdev = FakeEvdev()
        evdev.devices = {PATH: xbox_pad("Locked Pad"), PATH2: xbox_pad("Open Pad")}
        evdev.open_errors[PATH] = PermissionError(13, "denied")
        self.assertEqual([pad["name"] for pad in gt.list_gamepads(loader=lambda: evdev)], ["Open Pad"])
        evdev.list_error = OSError("no /dev/input")
        self.assertEqual(gt.list_gamepads(loader=lambda: evdev), [])

    def test_pads_with_the_same_name_are_ordered_by_event_number(self) -> None:
        evdev = FakeEvdev()
        for number in (10, 2, 9):
            evdev.devices[f"/dev/input/event{number}"] = xbox_pad("Pad")
        self.assertEqual([pad["path"] for pad in gt.list_gamepads(loader=lambda: evdev)],
                         ["/dev/input/event2", "/dev/input/event9", "/dev/input/event10"])


# ---- the table -------------------------------------------------------------------------------------------------------


class ExpectedControlsTests(unittest.TestCase):
    # The table the feature was specified with: id -> every (type, code, direction) that counts.
    SPEC = {
        "a": [(KEY, 0x130, 0)], "b": [(KEY, 0x131, 0)], "x": [(KEY, 0x133, 0)], "y": [(KEY, 0x134, 0)],
        "l": [(KEY, 0x136, 0)], "r": [(KEY, 0x137, 0)],
        "l2": [(KEY, 0x138, 0), (ABS, 0x02, 1)], "r2": [(KEY, 0x139, 0), (ABS, 0x05, 1)],
        "select": [(KEY, 0x13A, 0)], "start": [(KEY, 0x13B, 0)],
        "mode": [(KEY, 0x13C, 0)], "thumbl": [(KEY, 0x13D, 0)], "thumbr": [(KEY, 0x13E, 0)],
        "dpad_up": [(ABS, 0x11, -1), (KEY, 0x220, 0)], "dpad_down": [(ABS, 0x11, 1), (KEY, 0x221, 0)],
        "dpad_left": [(ABS, 0x10, -1), (KEY, 0x222, 0)], "dpad_right": [(ABS, 0x10, 1), (KEY, 0x223, 0)],
        "lstick_left": [(ABS, 0x00, -1)], "lstick_right": [(ABS, 0x00, 1)],
        "lstick_up": [(ABS, 0x01, -1)], "lstick_down": [(ABS, 0x01, 1)],
        "rstick_left": [(ABS, 0x03, -1)], "rstick_right": [(ABS, 0x03, 1)],
        "rstick_up": [(ABS, 0x04, -1)], "rstick_down": [(ABS, 0x04, 1)],
    }

    def test_the_controls_come_in_the_order_the_guided_test_asks_for_them(self) -> None:
        self.assertEqual([control.id for control in gt.EXPECTED_CONTROLS], list(self.SPEC))

    def test_every_control_accepts_exactly_the_specified_events(self) -> None:
        for control in gt.EXPECTED_CONTROLS:
            with self.subTest(control=control.id):
                self.assertEqual(list(control.alternatives), self.SPEC[control.id])

    def test_only_home_and_the_stick_clicks_are_optional(self) -> None:
        self.assertEqual({c.id for c in gt.EXPECTED_CONTROLS if c.optional}, {"mode", "thumbl", "thumbr"})
        self.assertEqual(len([c for c in gt.EXPECTED_CONTROLS if not c.optional]), 22)

    def test_ids_and_labels_are_unique_and_every_control_has_a_hint(self) -> None:
        self.assertEqual(len({c.id for c in gt.EXPECTED_CONTROLS}), len(gt.EXPECTED_CONTROLS))
        self.assertEqual(len({c.label for c in gt.EXPECTED_CONTROLS}), len(gt.EXPECTED_CONTROLS))
        for control in gt.EXPECTED_CONTROLS:
            self.assertTrue(control.hint.endswith("."), control.id)

    def test_a_control_has_a_role_exactly_when_the_video_menu_uses_it(self) -> None:
        menu_axes = gi.HORIZONTAL_AXES | gi.VERTICAL_AXES
        for control in gt.EXPECTED_CONTROLS:
            used = any(
                (event_type == KEY and (code in gi.KEY_ACTIONS or code in gi.COMBO_KEYS)) or (event_type == ABS and code in menu_axes)
                for event_type, code, _direction in control.alternatives
            )
            with self.subTest(control=control.id):
                self.assertEqual(bool(control.role), used)

    def test_the_numbers_match_what_gamepad_input_uses(self) -> None:
        self.assertEqual((gi.BTN_SOUTH, gi.BTN_EAST, gi.BTN_TL, gi.BTN_TR, gi.BTN_SELECT, gi.BTN_START, gi.BTN_MODE),
                         (BTN_SOUTH, BTN_EAST, BTN_TL, BTN_TR, BTN_SELECT, BTN_START, BTN_MODE))
        self.assertEqual((gi.ABS_X, gi.ABS_Y, gi.ABS_HAT0X, gi.ABS_HAT0Y), (ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y))
        self.assertEqual((gt.BTN_NORTH, gt.BTN_WEST, gt.BTN_TL2, gt.BTN_TR2, gt.BTN_THUMBL, gt.BTN_THUMBR),
                         (BTN_NORTH, BTN_WEST, BTN_TL2, BTN_TR2, BTN_THUMBL, BTN_THUMBR))

    def test_raw_codes_have_names_and_unknown_ones_fall_back_to_hex(self) -> None:
        self.assertEqual(gt.code_name(KEY, BTN_SOUTH), "BTN_SOUTH")
        self.assertEqual(gt.code_name(KEY, 0x223), "BTN_DPAD_RIGHT")
        self.assertEqual(gt.code_name(ABS, ABS_HAT0X), "ABS_HAT0X")
        self.assertEqual(gt.code_name(ABS, ABS_RZ), "ABS_RZ")
        self.assertEqual(gt.code_name(KEY, 0x2C0), "code 0x2c0")
        self.assertEqual(gt.code_name(KEY, 0x10), "code 0x10")  # the same number is a key and an axis with different names
        self.assertEqual(gt.code_name(ABS, 0x2F), "code 0x2f")


# ---- starting ---------------------------------------------------------------------------------------------------------


class StartTests(unittest.TestCase):
    def test_without_evdev_the_test_explains_instead_of_crashing(self) -> None:
        test = gt.GamepadTest(loader=lambda: None, threaded=False)
        snapshot = test.start(PATH)
        self.assertEqual(snapshot["state"], "error")
        self.assertIn("python3-evdev", snapshot["message"])
        self.assertIn("--with-tv", snapshot["message"])
        self.assertEqual(test.snapshot()["state"], "error")
        self.assertEqual(test.stop()["state"], "error")  # still safe
        json.dumps(snapshot)

    def test_only_real_event_device_paths_are_opened(self) -> None:
        harness = Harness(xbox_pad())
        for bad in ("/etc/shadow", "/dev/input/../../etc/passwd", "/dev/input/event1; ls", "/dev/input/mice", "", None, 7):
            with self.subTest(bad=bad):
                snapshot = harness.test.start(bad)
                self.assertEqual(snapshot["state"], "error")
                self.assertIn("not a controller", snapshot["message"])
        self.assertEqual(harness.evdev.open_calls, [PATH])  # only the first, good start opened anything

    def test_a_controller_that_is_no_longer_connected_is_reported(self) -> None:
        harness = Harness(xbox_pad())
        snapshot = harness.test.start("/dev/input/event9")
        self.assertEqual(snapshot["state"], "error")
        self.assertIn("not connected any more", snapshot["message"])

    def test_permission_and_open_errors_have_their_own_messages(self) -> None:
        harness = Harness(xbox_pad())
        harness.evdev.open_errors[PATH] = PermissionError(13, "denied")
        self.assertIn("No permission", harness.test.start(PATH)["message"])
        harness.evdev.open_errors[PATH] = OSError(5, "I/O error")
        self.assertIn("unplugged", harness.test.start(PATH)["message"])

    def test_the_device_is_opened_for_reading_and_never_grabbed(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        harness.test.stop()
        self.assertEqual(harness.device.grab_calls, 0)

    def test_the_first_snapshot_is_running_and_asks_for_the_first_control(self) -> None:
        harness = Harness(xbox_pad("Pad One"))
        snapshot = harness.snapshot
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["device_name"], "Pad One")
        self.assertEqual(snapshot["seconds_left"], 120)
        self.assertEqual(snapshot["current_step"], "a")
        self.assertEqual(snapshot["message"], gt.EXPECTED_CONTROLS[0].hint)
        self.assertEqual((snapshot["unknown_events"], snapshot["log"]), ([], []))
        self.assertFalse(snapshot["all_required_seen"])
        self.assertEqual(len(snapshot["missing_required"]), 22)

    def test_the_time_limit_is_kept_within_sensible_bounds(self) -> None:
        self.assertEqual(Harness(xbox_pad(), seconds=1).snapshot["seconds_left"], gt.MIN_TEST_SECONDS)
        self.assertEqual(Harness(xbox_pad(), seconds=99999).snapshot["seconds_left"], gt.MAX_TEST_SECONDS)
        self.assertEqual(Harness(xbox_pad(), seconds="soon").snapshot["seconds_left"], gt.DEFAULT_TEST_SECONDS)

    def test_a_snapshot_before_any_test_is_an_idle_checklist(self) -> None:
        snapshot = gt.GamepadTest(loader=lambda: None, threaded=False).snapshot()
        self.assertEqual(snapshot["state"], "idle")
        self.assertEqual(len(snapshot["controls"]), 25)
        self.assertFalse(any(c["seen"] or c["current"] for c in snapshot["controls"]))
        self.assertEqual((snapshot["current_step"], snapshot["device_name"], snapshot["seconds_left"]), ("", "", 0))
        self.assertEqual(set(snapshot), {
            "state", "message", "device_name", "seconds_left", "controls", "current_step", "unknown_events", "log",
            "missing_required", "all_required_seen",
        })
        self.assertEqual(set(snapshot["controls"][0]), {"id", "label", "hint", "role", "optional", "advertised", "seen", "current"})
        json.dumps(snapshot)


# ---- seeing every control ---------------------------------------------------------------------------------------------


class SeeingControlsTests(unittest.TestCase):
    def test_every_control_is_seen_by_each_event_that_should_count_for_it(self) -> None:
        for control in gt.EXPECTED_CONTROLS:
            for alternative in control.alternatives:
                with self.subTest(control=control.id, alternative=alternative):
                    harness = Harness(everything_pad())
                    harness.feed(*[tuple(e) for e in events_for(control, harness.device, alternative)])
                    self.assertEqual(harness.seen(), [control.id])  # that one and nothing else

    def test_a_pad_that_sends_triggers_as_axes_and_the_dpad_as_a_hat_sees_everything(self) -> None:
        harness = Harness(xbox_pad())
        for control in gt.EXPECTED_CONTROLS:
            harness.feed(*[tuple(e) for e in events_for(control, harness.device)])
        self.assertEqual(harness.seen(), [c.id for c in gt.EXPECTED_CONTROLS])
        self.assertTrue(harness.snapshot["all_required_seen"])
        self.assertEqual(harness.snapshot["missing_required"], [])
        self.assertEqual(harness.snapshot["current_step"], "")
        self.assertEqual(harness.snapshot["unknown_events"], [])

    def test_current_is_true_only_while_the_control_is_held(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1))
        self.assertTrue(harness.control(None, "a")["current"])
        self.assertFalse(harness.control(None, "b")["current"])
        harness.feed((KEY, BTN_SOUTH, 0))
        self.assertFalse(harness.control(None, "a")["current"])
        self.assertTrue(harness.control(None, "a")["seen"])  # seen stays

    def test_the_dpad_hat_is_held_then_released(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((ABS, ABS_HAT0X, -1))
        self.assertTrue(harness.control(None, "dpad_left")["current"])
        self.assertFalse(harness.control(None, "dpad_right")["current"])
        harness.feed((ABS, ABS_HAT0X, 0), (ABS, ABS_HAT0X, 1))
        self.assertFalse(harness.control(None, "dpad_left")["current"])
        self.assertTrue(harness.control(None, "dpad_right")["current"])
        harness.feed((ABS, ABS_HAT0X, 0))
        self.assertEqual(harness.seen(), ["dpad_left", "dpad_right"])

    def test_auto_repeat_is_ignored(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 2), (KEY, BTN_SOUTH, 2), (KEY, BTN_SOUTH, 0))
        self.assertEqual([e["value"] for e in harness.snapshot["log"]], [1, 0])

    def test_the_guided_step_moves_to_the_first_control_not_yet_seen(self) -> None:
        harness = Harness(xbox_pad())
        self.assertEqual(harness.snapshot["current_step"], "a")
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        self.assertEqual(harness.snapshot["current_step"], "b")
        self.assertEqual(harness.snapshot["message"], harness.control(None, "b")["hint"])
        harness.feed((KEY, BTN_START, 1), (KEY, BTN_START, 0))  # out of order: Start does not change the next step
        self.assertEqual(harness.snapshot["current_step"], "b")
        harness.feed((KEY, BTN_EAST, 1), (KEY, BTN_EAST, 0))
        self.assertEqual(harness.snapshot["current_step"], "x")
        self.assertNotIn("a", harness.snapshot["missing_required"])
        self.assertIn("X", harness.snapshot["missing_required"])

    def test_when_everything_required_is_seen_the_message_says_so_and_the_test_keeps_running(self) -> None:
        harness = Harness(snes_pad())
        for control in gt.EXPECTED_CONTROLS:
            if not harness.control(None, control.id)["optional"]:
                harness.feed(*[tuple(e) for e in events_for(control, harness.device)])
        self.assertEqual(harness.snapshot["state"], "running")
        self.assertTrue(harness.snapshot["all_required_seen"])
        self.assertEqual(harness.snapshot["current_step"], "")
        self.assertIn("All the required controls were seen", harness.snapshot["message"])

    def test_a_pad_without_sticks_or_triggers_is_not_asked_for_them(self) -> None:
        snes = Harness(snes_pad()).snapshot
        required = [c["id"] for c in snes["controls"] if not c["optional"]]
        self.assertEqual(required, ["a", "b", "x", "y", "l", "r", "select", "start", "dpad_up", "dpad_down", "dpad_left", "dpad_right"])
        by_id = {c["id"]: c for c in snes["controls"]}
        self.assertFalse(by_id["lstick_left"]["advertised"])
        self.assertTrue(by_id["lstick_left"]["optional"])
        self.assertFalse(by_id["l2"]["advertised"])
        self.assertTrue(by_id["dpad_up"]["advertised"])
        xbox = Harness(xbox_pad()).snapshot
        self.assertEqual(len([c for c in xbox["controls"] if not c["optional"]]), 22)
        self.assertTrue(all(c["advertised"] for c in xbox["controls"]))


# ---- sticks, triggers and hysteresis -----------------------------------------------------------------------------------


class AxisTests(unittest.TestCase):
    def stick_pad(self) -> FakeDevice:
        """An 8-bit stick (0..255, resting at 128) of the kind cheap pads have."""
        return FakeDevice("Byte Pad", [BTN_SOUTH], {ABS_X: (0, 255, 128), ABS_Y: (0, 255, 128)})

    def test_a_stick_counts_past_half_travel_and_lets_go_inside_thirty_percent(self) -> None:
        harness = Harness(self.stick_pad())
        harness.feed((ABS, ABS_X, 128))
        self.assertEqual(harness.seen(), [])
        harness.feed((ABS, ABS_X, 200))  # (200 - 127.5) / 127.5 = 0.57: pressed
        self.assertTrue(harness.control(None, "lstick_right")["current"])
        self.assertEqual(harness.seen(), ["lstick_right"])
        harness.feed((ABS, ABS_X, 180))  # 0.41: still held (hysteresis)
        self.assertTrue(harness.control(None, "lstick_right")["current"])
        harness.feed((ABS, ABS_X, 160))  # 0.25: released
        self.assertFalse(harness.control(None, "lstick_right")["current"])
        self.assertEqual([(e["name"], e["value"]) for e in harness.snapshot["log"]], [("ABS_X", 200), ("ABS_X", 160)])

    def test_a_stick_that_wobbles_around_the_threshold_does_not_chatter(self) -> None:
        harness = Harness(self.stick_pad())
        for value in (200, 185, 195, 170, 190, 175):
            harness.feed((ABS, ABS_X, value))
        self.assertEqual(len(harness.snapshot["log"]), 1)  # pressed once, never released

    def test_a_stick_that_sits_slightly_off_centre_does_not_count(self) -> None:
        harness = Harness(self.stick_pad())
        for value in (150, 110, 160, 100, 145):  # up to 25% off, in both directions
            harness.feed((ABS, ABS_X, value), (ABS, ABS_Y, value))
        self.assertEqual(harness.seen(), [])
        self.assertEqual((harness.snapshot["log"], harness.snapshot["unknown_events"]), ([], []))
        self.assertFalse(any(c["current"] for c in harness.snapshot["controls"]))

    def test_a_stick_pushed_the_other_way_is_the_other_direction(self) -> None:
        harness = Harness(self.stick_pad())
        harness.feed((ABS, ABS_Y, 5))  # up reports the smaller number
        self.assertEqual(harness.seen(), ["lstick_up"])
        harness.feed((ABS, ABS_Y, 250))  # straight across to the other side
        self.assertEqual(harness.seen(), ["lstick_up", "lstick_down"])
        self.assertTrue(harness.control(None, "lstick_down")["current"])
        self.assertFalse(harness.control(None, "lstick_up")["current"])

    def test_a_signed_stick_uses_its_own_range(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((ABS, ABS_RX, 14000))  # 43% of 32767: not yet
        self.assertEqual(harness.seen(), [])
        harness.feed((ABS, ABS_RX, 20000))
        self.assertEqual(harness.seen(), ["rstick_right"])

    def test_a_trigger_that_is_an_axis_counts_when_pulled_and_rests_at_zero(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((ABS, ABS_Z, 0))  # at rest: nothing, and certainly not "pressed the wrong way"
        self.assertEqual((harness.seen(), harness.snapshot["log"]), ([], []))
        harness.feed((ABS, ABS_Z, 100))  # 39% of the travel: not yet
        self.assertEqual(harness.seen(), [])
        harness.feed((ABS, ABS_Z, 140))  # 55%
        self.assertEqual(harness.seen(), ["l2"])
        self.assertTrue(harness.control(None, "l2")["current"])
        harness.feed((ABS, ABS_Z, 90))  # 35%: still held
        self.assertTrue(harness.control(None, "l2")["current"])
        harness.feed((ABS, ABS_Z, 60))  # 24%: released
        self.assertFalse(harness.control(None, "l2")["current"])
        self.assertEqual([e["value"] for e in harness.snapshot["log"]], [140, 60])
        self.assertFalse(harness.control(None, "r2")["seen"])

    def test_a_trigger_that_is_a_button_counts_too(self) -> None:
        harness = Harness(FakeDevice("PS Pad", XBOX_KEYS + [BTN_TL2, BTN_TR2], {**HATS}))
        harness.feed((KEY, BTN_TR2, 1))
        self.assertEqual(harness.seen(), ["r2"])
        self.assertTrue(harness.control(None, "r2")["current"])

    def test_a_trigger_that_rests_at_the_top_of_its_range_works_the_other_way_round(self) -> None:
        harness = Harness(FakeDevice("Odd Pad", [BTN_SOUTH], {ABS_RZ: (0, 255, 255)}))
        harness.feed((ABS, ABS_RZ, 255))
        self.assertEqual(harness.seen(), [])
        harness.feed((ABS, ABS_RZ, 20))
        self.assertEqual(harness.seen(), ["r2"])

    def test_abs_z_that_rests_in_the_middle_is_a_stick_not_a_trigger(self) -> None:
        # Older generic pads put the right stick on ABS_Z/ABS_RZ.
        harness = Harness(FakeDevice("Generic Pad", [BTN_SOUTH], {ABS_Z: (0, 255, 128), ABS_RZ: (0, 255, 128)}))
        harness.feed((ABS, ABS_Z, 255))
        self.assertEqual(harness.seen(), [])  # it is not L2
        self.assertEqual(harness.snapshot["unknown_events"], [{"name": "ABS_Z", "code": ABS_Z, "value": 255}])
        self.assertFalse(harness.control(None, "l2")["current"])

    def test_a_dpad_reported_as_buttons_and_the_hat_both_count(self) -> None:
        harness = Harness(everything_pad())
        harness.feed((KEY, 0x221, 1), (KEY, 0x221, 0), (ABS, ABS_HAT0Y, -1), (ABS, ABS_HAT0Y, 0))
        self.assertEqual(harness.seen(), ["dpad_up", "dpad_down"])


# ---- unknown codes and the log -----------------------------------------------------------------------------------------


class LogTests(unittest.TestCase):
    def test_codes_that_match_no_control_are_listed_as_unknown_with_their_names(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_C, 1), (KEY, BTN_C, 0), (KEY, 0x2C0, 1), (ABS, ABS_BRAKE, 255))
        self.assertEqual(harness.snapshot["unknown_events"], [
            {"name": "BTN_C", "code": BTN_C, "value": 1},
            {"name": "code 0x2c0", "code": 0x2C0, "value": 1},
            {"name": "ABS_BRAKE", "code": ABS_BRAKE, "value": 255},
        ])
        self.assertEqual(harness.seen(), [])

    def test_expected_codes_are_never_unknown_and_releases_are_not_unknown_events(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0), (KEY, BTN_C, 0))
        self.assertEqual(harness.snapshot["unknown_events"], [])

    def test_only_the_last_few_unknown_events_are_kept_and_repeats_collapse(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed(*[(KEY, 0x2C0, 1)] * 3)  # the same button three times in a row: one entry
        self.assertEqual(len(harness.snapshot["unknown_events"]), 1)
        harness.feed(*[(KEY, 0x2C0 + n, 1) for n in range(1, 13)])
        unknown = harness.snapshot["unknown_events"]
        self.assertEqual(len(unknown), gt.UNKNOWN_EVENTS_KEPT)
        self.assertEqual(unknown[-1]["code"], 0x2C0 + 12)

    def test_the_log_has_name_code_value_and_time_and_keeps_the_last_thirty(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), advance=1.5)
        harness.feed((KEY, BTN_SOUTH, 0), advance=0.25)
        self.assertEqual(harness.snapshot["log"], [
            {"name": "BTN_SOUTH", "code": BTN_SOUTH, "value": 1, "t": 1.5},
            {"name": "BTN_SOUTH", "code": BTN_SOUTH, "value": 0, "t": 1.75},
        ])
        for _ in range(40):
            harness.feed((KEY, BTN_EAST, 1), (KEY, BTN_EAST, 0))
        self.assertEqual(len(harness.snapshot["log"]), gt.LOG_EVENTS_KEPT)
        json.dumps(harness.snapshot)

    def test_a_moving_stick_does_not_flood_the_log(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed(*[(ABS, ABS_X, value) for value in range(0, 20000, 60)])  # 330 raw values, one threshold crossing
        self.assertEqual(len(harness.snapshot["log"]), 1)
        self.assertEqual(harness.snapshot["log"][0]["name"], "ABS_X")


# ---- ending a test ----------------------------------------------------------------------------------------------------


class EndingTests(unittest.TestCase):
    def test_unplugging_mid_test_ends_it_with_a_clear_message_and_keeps_what_was_seen(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        harness.device.unplugged = True
        snapshot = harness.feed()
        self.assertEqual(snapshot["state"], "error")
        self.assertIn("disconnected", snapshot["message"])
        self.assertEqual(harness.seen(), ["a"])
        self.assertTrue(harness.device.closed)
        self.assertEqual(snapshot["seconds_left"], 0)
        # a new test on the same path works after the pad is back
        harness.device.unplugged = False
        harness.device.closed = False
        self.assertEqual(harness.test.start(PATH)["state"], "running")

    def test_a_vanished_descriptor_ends_the_test_the_same_way(self) -> None:
        harness = Harness(xbox_pad())

        def broken(readers, writers, errors, timeout):
            raise ValueError("file descriptor cannot be a negative integer")

        harness.test._selector = broken
        self.assertEqual(harness.feed()["state"], "error")

    def test_time_running_out_finishes_the_test_and_describes_the_result(self) -> None:
        harness = Harness(xbox_pad(), seconds=60)
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0), advance=20)
        self.assertEqual(harness.snapshot["seconds_left"], 40)
        harness.clock.now += 40.2
        snapshot = harness.feed()
        self.assertEqual(snapshot["state"], "finished")
        self.assertEqual(snapshot["seconds_left"], 0)
        self.assertTrue(snapshot["message"].startswith("Not seen: B, X, Y, L, R, L2, R2"), snapshot["message"])
        self.assertEqual(snapshot["current_step"], "")
        self.assertTrue(harness.device.closed)

    def test_stop_finishes_the_test_keeps_the_result_and_releases_the_device(self) -> None:
        harness = Harness(xbox_pad())
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        snapshot = harness.test.stop()
        self.assertEqual(snapshot["state"], "finished")
        self.assertEqual(snapshot["device_name"], "Xbox Wireless Controller")
        self.assertTrue(snapshot["controls"][0]["seen"])
        self.assertTrue(harness.device.closed)
        harness.feed((KEY, BTN_EAST, 1))  # nothing is read any more
        self.assertEqual(harness.seen(), ["a"])
        self.assertEqual(harness.test.stop()["state"], "finished")  # and stopping twice is fine

    def test_a_finished_test_with_everything_seen_says_so(self) -> None:
        harness = Harness(snes_pad())
        for control in gt.EXPECTED_CONTROLS:
            if not harness.control(None, control.id)["optional"]:
                harness.feed(*[tuple(e) for e in events_for(control, harness.device)])
        self.assertEqual(harness.test.stop()["message"], "All 12 required controls were seen.")

    def test_stop_with_nothing_started_is_harmless(self) -> None:
        test = gt.GamepadTest(loader=lambda: FakeEvdev(), threaded=False)
        self.assertEqual(test.stop()["state"], "idle")

    def test_starting_a_second_test_stops_the_first(self) -> None:
        harness = Harness(xbox_pad("First Pad"))
        second = xbox_pad("Second Pad")
        harness.evdev.devices[PATH2] = second
        harness.feed((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        snapshot = harness.test.start(PATH2)
        self.assertTrue(harness.device.closed)
        self.assertFalse(second.closed)
        self.assertEqual((snapshot["state"], snapshot["device_name"]), ("running", "Second Pad"))
        self.assertEqual([c["id"] for c in snapshot["controls"] if c["seen"]], [])  # nothing carried over
        harness.device = second
        harness.feed((KEY, BTN_EAST, 1))
        self.assertEqual(harness.seen(), ["b"])


class DescribeResultTests(unittest.TestCase):
    def snapshot(self, state: str = "finished", seen: Tuple[str, ...] = (), required: int = 14, optional: Tuple[str, ...] = ()) -> Dict[str, Any]:
        controls = [{"id": f"c{n}", "label": f"C{n}", "optional": False, "seen": f"c{n}" in seen} for n in range(required)]
        controls += [{"id": o, "label": o.upper(), "optional": True, "seen": False} for o in optional]
        return {"state": state, "message": "", "controls": controls}

    def test_all_seen(self) -> None:
        everything = tuple(f"c{n}" for n in range(14))
        self.assertEqual(gt.describe_result(self.snapshot(seen=everything)), "All 14 required controls were seen.")
        self.assertEqual(gt.describe_result(self.snapshot("running", seen=everything, optional=("home",))), "All 14 required controls were seen.")

    def test_some_missing_names_them_and_gives_the_two_ways_out(self) -> None:
        controls = [{"id": "l2", "label": "L2", "optional": False, "seen": False},
                    {"id": "select", "label": "Select", "optional": False, "seen": False},
                    {"id": "a", "label": "A", "optional": False, "seen": True}]
        self.assertEqual(
            gt.describe_result({"state": "finished", "controls": controls}),
            "Not seen: L2, Select. Press them again, or this controller sends them as something unusual.",
        )
        controls[1]["seen"] = True
        self.assertEqual(
            gt.describe_result({"state": "finished", "controls": controls}),
            "Not seen: L2. Press it again, or this controller sends it as something unusual.",
        )

    def test_optional_controls_never_count_as_missing(self) -> None:
        controls = [{"id": "a", "label": "A", "optional": False, "seen": True},
                    {"id": "mode", "label": "Home", "optional": True, "seen": False}]
        self.assertEqual(gt.describe_result({"state": "finished", "controls": controls}), "All 1 required control was seen.")

    def test_nothing_pressed_at_all_is_its_own_sentence(self) -> None:
        self.assertIn("No button presses were seen", gt.describe_result(self.snapshot()))

    def test_errors_and_idle(self) -> None:
        self.assertEqual(gt.describe_result({"state": "error", "message": "The controller was disconnected."}), "The controller was disconnected.")
        self.assertEqual(gt.describe_result({"state": "error", "message": ""}), "The controller test could not run.")
        self.assertIn("Choose a controller", gt.describe_result({"state": "idle", "controls": []}))
        self.assertIn("Choose a controller", gt.describe_result({}))


# ---- the real thread ---------------------------------------------------------------------------------------------------


class ThreadTests(unittest.TestCase):
    """The real reader thread with a real select(): the fake device's descriptor is a pipe."""

    def setUp(self) -> None:
        self.read_end, self.write_end = os.pipe()
        self.addCleanup(lambda: [os.close(fd) for fd in (self.read_end, self.write_end)])
        read_end = self.read_end

        class PipeDevice(FakeDevice):
            def read(self_inner):  # noqa: N805
                os.read(read_end, 64)
                return super().read()

        self.device = PipeDevice("Pipe Pad", XBOX_KEYS, {**STICKS, **TRIGGERS, **HATS})
        self.device.fd = read_end
        self.evdev = FakeEvdev()
        self.evdev.devices[PATH] = self.device
        self.test = gt.GamepadTest(loader=lambda: self.evdev)
        self.addCleanup(self.test.stop)

    def push(self, *events: Tuple[int, int, int]) -> None:
        self.device.pending.extend(RawEvent(*event) for event in events)
        os.write(self.write_end, b"x")

    def wait_for(self, condition, timeout: float = 3.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(0.01)
        return False

    def test_the_thread_reads_events_serves_snapshots_meanwhile_and_stops_quickly(self) -> None:
        self.assertEqual(self.test.start(PATH)["state"], "running")
        self.push((KEY, BTN_SOUTH, 1), (KEY, BTN_SOUTH, 0))
        self.assertTrue(self.wait_for(lambda: self.test.snapshot()["controls"][0]["seen"]))

        errors: List[BaseException] = []

        def hammer() -> None:
            try:
                for _ in range(200):
                    json.dumps(self.test.snapshot())
            except BaseException as error:  # noqa: BLE001 - the test reports whatever went wrong
                errors.append(error)

        threads = [threading.Thread(target=hammer) for _ in range(4)]
        for thread in threads:
            thread.start()
        for number in range(20):  # events keep arriving while the snapshots are read
            self.push((KEY, BTN_EAST, number % 2))
            time.sleep(0.002)
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])

        began = time.monotonic()
        snapshot = self.test.stop()
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual(snapshot["state"], "finished")
        self.assertTrue(self.device.closed)
        self.assertEqual(self.device.grab_calls, 0)

    def test_unplugging_is_noticed_by_the_thread(self) -> None:
        self.test.start(PATH)
        self.device.unplugged = True
        os.write(self.write_end, b"x")
        self.assertTrue(self.wait_for(lambda: self.test.snapshot()["state"] == "error"))
        self.assertIn("disconnected", self.test.snapshot()["message"])
        self.assertTrue(self.wait_for(lambda: self.device.closed))

    def test_a_second_start_replaces_the_running_thread(self) -> None:
        self.test.start(PATH)
        first_thread = self.test._run.thread
        self.evdev.devices[PATH2] = FakeDevice("Second", XBOX_KEYS)  # an ordinary fake; its fd is not a pipe
        self.evdev.devices[PATH2].fd = self.read_end
        self.test.start(PATH2)
        self.assertFalse(first_thread.is_alive())
        self.assertTrue(self.device.closed)
        self.assertEqual(self.test.snapshot()["device_name"], "Second")


if __name__ == "__main__":
    unittest.main()
