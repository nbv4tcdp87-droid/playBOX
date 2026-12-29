from __future__ import annotations

import os
import threading
import time
import unittest
from collections import namedtuple
from typing import Dict, List

from playbox import gamepad_input as gp
from playbox.appliance_io import InputEvent

AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")
RawEvent = namedtuple("RawEvent", "type code value")


def press(mapper: gp.PadMapper, code: int, now: float = 0.0) -> None:
    mapper.handle(gp.EV_KEY, code, 1, now)
    mapper.handle(gp.EV_KEY, code, 0, now)


class Collector:
    def __init__(self) -> None:
        self.events: List[InputEvent] = []

    def __call__(self, event: InputEvent) -> None:
        self.events.append(event)

    def take(self) -> List[InputEvent]:
        events, self.events = self.events, []
        return events


class MappingTableTests(unittest.TestCase):
    # The table the feature was specified with, written out again here on purpose.
    SPEC = {
        gp.KEY_LEFT: ("nav", -1), gp.BTN_DPAD_LEFT: ("nav", -1),
        gp.KEY_RIGHT: ("nav", 1), gp.BTN_DPAD_RIGHT: ("nav", 1),
        gp.KEY_UP: ("volume", 1), gp.BTN_DPAD_UP: ("volume", 1),
        gp.KEY_DOWN: ("volume", -1), gp.BTN_DPAD_DOWN: ("volume", -1),
        gp.BTN_SOUTH: ("nav_click", 0),
        gp.BTN_EAST: ("pause_toggle", 0),
        gp.BTN_START: ("pause_toggle", 0),
        gp.BTN_TL: ("seek", -1),
        gp.BTN_TR: ("seek", 1),
        gp.KEY_PLAYPAUSE: ("pause_toggle", 0),
        gp.KEY_PLAY: ("pause_toggle", 0),
        gp.KEY_PAUSE: ("pause_toggle", 0),
        gp.KEY_FASTFORWARD: ("seek", 1),
        gp.KEY_NEXTSONG: ("seek", 1),
        gp.KEY_REWIND: ("seek", -1),
        gp.KEY_PREVIOUSSONG: ("seek", -1),
        gp.KEY_STOP: ("exit", 0),
        gp.KEY_VOLUMEUP: ("volume", 1),
        gp.KEY_VOLUMEDOWN: ("volume", -1),
        gp.KEY_MUTE: ("volume_click", 0),
        gp.KEY_ENTER: ("nav_click", 0),
        gp.KEY_OK: ("nav_click", 0),
    }

    def test_every_specified_button_maps_to_its_event(self) -> None:
        for code, (name, steps) in self.SPEC.items():
            collector = Collector()
            mapper = gp.PadMapper(collector)
            press(mapper, code)
            self.assertEqual(collector.take(), [InputEvent(name, steps)], hex(code))

    def test_the_table_has_nothing_that_was_not_specified(self) -> None:
        extras = set(gp.KEY_ACTIONS) - set(self.SPEC)
        self.assertEqual(extras, {gp.KEY_KPENTER, gp.KEY_STOPCD})  # the keypad Enter and the CD-style stop key

    def test_the_numeric_codes_match_the_kernel_header(self) -> None:
        self.assertEqual((gp.BTN_SOUTH, gp.BTN_EAST, gp.BTN_TL, gp.BTN_TR), (0x130, 0x131, 0x136, 0x137))
        self.assertEqual((gp.BTN_SELECT, gp.BTN_START, gp.BTN_MODE), (0x13A, 0x13B, 0x13C))
        self.assertEqual((gp.KEY_PLAYPAUSE, gp.KEY_FASTFORWARD, gp.KEY_REWIND, gp.KEY_STOP), (164, 208, 168, 128))

    def test_release_and_unknown_codes_say_nothing(self) -> None:
        collector = Collector()
        mapper = gp.PadMapper(collector)
        mapper.handle(gp.EV_KEY, gp.BTN_SOUTH, 0, 0.0)
        mapper.handle(gp.EV_KEY, 30, 1, 0.0)  # the A key of a keyboard
        mapper.handle(0x02, gp.BTN_SOUTH, 1, 0.0)  # EV_REL, not a key
        mapper.handle(gp.EV_ABS, 0x02, 255, 0.0)  # an axis the bridge does not use
        self.assertEqual(collector.take(), [])

    def test_kernel_auto_repeat_only_repeats_directions_and_volume(self) -> None:
        collector = Collector()
        mapper = gp.PadMapper(collector)
        mapper.handle(gp.EV_KEY, gp.KEY_RIGHT, 2, 0.0)
        mapper.handle(gp.EV_KEY, gp.KEY_VOLUMEUP, 2, 0.0)
        mapper.handle(gp.EV_KEY, gp.KEY_ENTER, 2, 0.0)
        mapper.handle(gp.EV_KEY, gp.BTN_TR, 2, 0.0)
        mapper.handle(gp.EV_KEY, gp.KEY_PLAYPAUSE, 2, 0.0)
        self.assertEqual(collector.take(), [InputEvent("nav", 1), InputEvent("volume", 1)])


class ComboTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collector = Collector()
        self.mapper = gp.PadMapper(self.collector)

    def test_select_then_start_exits_and_does_not_pause(self) -> None:
        self.mapper.handle(gp.EV_KEY, gp.BTN_SELECT, 1, 0.0)
        self.mapper.handle(gp.EV_KEY, gp.BTN_START, 1, 0.1)
        self.assertEqual(self.collector.take(), [InputEvent("exit")])

    def test_start_then_select_exits(self) -> None:
        self.mapper.handle(gp.EV_KEY, gp.BTN_START, 1, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("pause_toggle")])
        self.mapper.handle(gp.EV_KEY, gp.BTN_SELECT, 1, 0.1)
        self.assertEqual(self.collector.take(), [InputEvent("exit")])

    def test_select_alone_does_nothing_and_start_alone_pauses(self) -> None:
        press(self.mapper, gp.BTN_SELECT)
        self.assertEqual(self.collector.take(), [])
        press(self.mapper, gp.BTN_START)
        self.assertEqual(self.collector.take(), [InputEvent("pause_toggle")])

    def test_releasing_select_forgets_it(self) -> None:
        press(self.mapper, gp.BTN_SELECT)
        press(self.mapper, gp.BTN_START)
        self.assertEqual(self.collector.take(), [InputEvent("pause_toggle")])

    def test_mode_button_long_press_exits_once(self) -> None:
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 1, 10.0)
        self.mapper.tick(11.9)
        self.assertEqual(self.collector.take(), [])
        self.mapper.tick(12.0)
        self.mapper.tick(13.0)
        self.assertEqual(self.collector.take(), [InputEvent("exit")])

    def test_mode_button_short_press_does_nothing(self) -> None:
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 1, 10.0)
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 0, 11.0)
        self.mapper.tick(20.0)
        self.assertEqual(self.collector.take(), [])

    def test_mode_button_can_exit_again_on_a_second_long_press(self) -> None:
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 1, 0.0)
        self.mapper.tick(2.5)
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 0, 3.0)
        self.mapper.handle(gp.EV_KEY, gp.BTN_MODE, 1, 4.0)
        self.mapper.tick(6.5)
        self.assertEqual(self.collector.take(), [InputEvent("exit"), InputEvent("exit")])


class AxisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collector = Collector()

    def test_dpad_hat_left_right_is_nav(self) -> None:
        mapper = gp.PadMapper(self.collector)
        for value in (-1, 0, 1, 0):
            mapper.handle(gp.EV_ABS, gp.ABS_HAT0X, value, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", -1), InputEvent("nav", 1)])

    def test_dpad_hat_up_is_volume_up_and_down_is_volume_down(self) -> None:
        mapper = gp.PadMapper(self.collector)
        for value in (-1, 0, 1, 0):  # up reports the smaller number
            mapper.handle(gp.EV_ABS, gp.ABS_HAT0Y, value, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("volume", 1), InputEvent("volume", -1)])

    def test_left_stick_uses_the_device_range(self) -> None:
        mapper = gp.PadMapper(self.collector, axis_ranges={gp.ABS_X: (0, 255), gp.ABS_Y: (0, 255)})
        for value in (128, 140, 255, 128, 0, 128):
            mapper.handle(gp.EV_ABS, gp.ABS_X, value, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1), InputEvent("nav", -1)])
        mapper.handle(gp.EV_ABS, gp.ABS_Y, 0, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_Y, 128, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_Y, 255, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("volume", 1), InputEvent("volume", -1)])

    def test_stick_without_a_known_range_assumes_a_signed_16_bit_axis(self) -> None:
        mapper = gp.PadMapper(self.collector)
        mapper.handle(gp.EV_ABS, gp.ABS_X, 30000, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_X, 0, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_X, -30000, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1), InputEvent("nav", -1)])

    def test_a_stick_wobbling_near_the_threshold_does_not_chatter(self) -> None:
        mapper = gp.PadMapper(self.collector, axis_ranges={gp.ABS_X: (-100, 100)})
        for value in (60, 45, 55, 40, 52, 35):  # pressed at 60, released only below 30
            mapper.handle(gp.EV_ABS, gp.ABS_X, value, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1)])
        mapper.handle(gp.EV_ABS, gp.ABS_X, 10, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_X, 60, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1)])

    def test_flipping_straight_from_one_side_to_the_other_reports_the_new_side(self) -> None:
        mapper = gp.PadMapper(self.collector, axis_ranges={gp.ABS_X: (-100, 100)})
        mapper.handle(gp.EV_ABS, gp.ABS_X, 90, 0.0)
        mapper.handle(gp.EV_ABS, gp.ABS_X, -90, 0.0)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1), InputEvent("nav", -1)])

    def test_held_direction_repeats_after_a_delay_then_steadily(self) -> None:
        mapper = gp.PadMapper(self.collector, repeat_delay=0.5, repeat_interval=0.2)
        mapper.handle(gp.EV_ABS, gp.ABS_HAT0Y, -1, 10.0)  # up: volume +1
        self.assertEqual(self.collector.take(), [InputEvent("volume", 1)])
        mapper.tick(10.4)
        self.assertEqual(self.collector.take(), [])
        mapper.tick(10.5)
        mapper.tick(10.6)
        mapper.tick(10.7)
        mapper.tick(10.9)
        self.assertEqual(self.collector.take(), [InputEvent("volume", 1)] * 3)
        mapper.handle(gp.EV_ABS, gp.ABS_HAT0Y, 0, 11.0)
        mapper.tick(12.0)
        self.assertEqual(self.collector.take(), [])

    def test_a_late_tick_does_not_fire_a_burst(self) -> None:
        mapper = gp.PadMapper(self.collector, repeat_delay=0.5, repeat_interval=0.2)
        mapper.handle(gp.EV_ABS, gp.ABS_HAT0X, 1, 0.0)
        self.collector.take()
        mapper.tick(30.0)
        mapper.tick(30.05)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1)])


# ---- the device layer with fake evdev ----------------------------------------------------------------------------------


class FakeDevice:
    _next_fd = 100

    def __init__(self, name: str, keys: List[int], axes: Dict[int, tuple] = None) -> None:
        FakeDevice._next_fd += 1
        self.fd = FakeDevice._next_fd
        self.name = name
        self.keys = keys
        self.axes = axes or {}
        self.pending: List[RawEvent] = []
        self.unplugged = False
        self.closed = False

    def capabilities(self):
        caps = {gp.EV_KEY: list(self.keys)}
        if self.axes:
            caps[gp.EV_ABS] = [(code, AbsInfo(0, lo, hi, 0, 0, 0)) for code, (lo, hi) in self.axes.items()]
        return caps

    def read(self):
        if self.unplugged:
            raise OSError(19, "No such device")
        events, self.pending = self.pending, []
        if not events:
            raise BlockingIOError()
        return iter(events)

    def close(self) -> None:
        self.closed = True


class FakeEvdev:
    def __init__(self) -> None:
        self.devices: Dict[str, FakeDevice] = {}
        self.open_errors: Dict[str, Exception] = {}
        self.open_calls: List[str] = []
        self.list_error: Exception = None

    def list_devices(self):
        if self.list_error:
            raise self.list_error
        return sorted(self.devices)

    def InputDevice(self, path: str):  # noqa: N802 - the real module's name
        self.open_calls.append(path)
        if path in self.open_errors:
            raise self.open_errors[path]
        if path not in self.devices:
            raise FileNotFoundError(path)
        return self.devices[path]

    def selector(self, readers, writers, errors, timeout):
        by_fd = {device.fd: device for device in self.devices.values()}
        return [fd for fd in readers if by_fd[fd].pending or by_fd[fd].unplugged], [], []


def make_input(evdev: FakeEvdev, collector: Collector, scan_interval: float = 3.0) -> gp.GamepadInput:
    bridge = gp.GamepadInput(collector, loader=lambda: evdev, scan_interval=scan_interval, selector=evdev.selector)
    bridge._evdev = evdev  # poll_once is driven by hand: no thread
    return bridge


PAD_KEYS = [gp.BTN_SOUTH, gp.BTN_EAST, gp.BTN_START, gp.BTN_SELECT, gp.BTN_TL, gp.BTN_TR]


class DeviceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.evdev = FakeEvdev()
        self.collector = Collector()
        self.bridge = make_input(self.evdev, self.collector)

    def test_without_evdev_start_does_nothing_and_says_so_once(self) -> None:
        bridge = gp.GamepadInput(self.collector, loader=lambda: None)
        with self.assertLogs("playbox.gamepad_input", level="WARNING") as logged:
            bridge.start()
            bridge.start()
        self.assertEqual(len(logged.records), 1)
        self.assertIn("python3-evdev", logged.output[0])
        self.assertIsNone(bridge._thread)
        bridge.close()  # still safe

    def test_only_gamepads_remotes_and_keyboards_are_opened(self) -> None:
        self.evdev.devices = {
            "/dev/input/event1": FakeDevice("Pad", PAD_KEYS),
            "/dev/input/event2": FakeDevice("Remote", [gp.KEY_PLAYPAUSE, gp.KEY_VOLUMEUP]),
            "/dev/input/event3": FakeDevice("Mouse", [0x110, 0x111]),
            "/dev/input/event4": FakeDevice("Pad motion sensors", []),
            "/dev/input/event5": FakeDevice("Keyboard", [gp.KEY_UP, gp.KEY_ENTER, 30]),
        }
        self.bridge.poll_once(0.0)
        self.assertEqual(self.bridge.device_paths, ["/dev/input/event1", "/dev/input/event2", "/dev/input/event5"])
        self.assertTrue(self.evdev.devices["/dev/input/event3"].closed)
        self.assertTrue(self.evdev.devices["/dev/input/event4"].closed)

    def test_events_from_a_pad_reach_the_callback_in_order(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS, {gp.ABS_HAT0X: (-1, 1)})
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        pad.pending = [
            RawEvent(gp.EV_KEY, gp.BTN_SOUTH, 1), RawEvent(gp.EV_KEY, gp.BTN_SOUTH, 0),
            RawEvent(gp.EV_ABS, gp.ABS_HAT0X, 1), RawEvent(gp.EV_ABS, gp.ABS_HAT0X, 0),
            RawEvent(gp.EV_KEY, gp.BTN_TL, 1),
        ]
        self.bridge.poll_once(0.1)
        self.assertEqual(self.collector.take(), [InputEvent("nav_click"), InputEvent("nav", 1), InputEvent("seek", -1)])

    def test_the_axis_range_comes_from_the_device(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS, {gp.ABS_X: (0, 255)})
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        pad.pending = [RawEvent(gp.EV_ABS, gp.ABS_X, 255)]
        self.bridge.poll_once(0.1)
        self.assertEqual(self.collector.take(), [InputEvent("nav", 1)])

    def test_a_pad_connected_later_is_picked_up_at_the_next_scan(self) -> None:
        self.bridge.poll_once(0.0)
        pad = FakeDevice("Pad", PAD_KEYS)
        self.evdev.devices["/dev/input/event7"] = pad
        self.bridge.poll_once(1.0)  # not yet: the directory is scanned every 3 seconds
        self.assertEqual(self.bridge.device_paths, [])
        self.bridge.poll_once(3.1)
        self.assertEqual(self.bridge.device_paths, ["/dev/input/event7"])
        pad.pending = [RawEvent(gp.EV_KEY, gp.BTN_EAST, 1)]
        self.bridge.poll_once(3.2)
        self.assertEqual(self.collector.take(), [InputEvent("pause_toggle")])

    def test_an_unplugged_pad_is_dropped_without_a_crash_and_can_come_back(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS)
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        pad.unplugged = True
        self.bridge.poll_once(0.5)  # the read fails with ENODEV
        self.assertEqual(self.bridge.device_paths, [])
        self.assertTrue(pad.closed)
        self.evdev.devices = {"/dev/input/event1": FakeDevice("Pad again", PAD_KEYS)}
        self.bridge.poll_once(3.5)
        self.assertEqual(self.bridge.device_paths, ["/dev/input/event1"])

    def test_a_pad_whose_node_disappears_is_dropped_at_the_next_scan(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS)
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        self.evdev.devices = {}
        self.bridge.poll_once(3.1)
        self.assertEqual(self.bridge.device_paths, [])
        self.assertTrue(pad.closed)

    def test_a_device_that_is_not_a_pad_is_not_reopened_at_every_scan(self) -> None:
        self.evdev.devices = {"/dev/input/event3": FakeDevice("Mouse", [0x110])}
        for step in range(5):
            self.bridge.poll_once(step * 3.1)
        self.assertEqual(self.evdev.open_calls, ["/dev/input/event3"])

    def test_a_permission_problem_is_reported_once_and_not_retried(self) -> None:
        self.evdev.devices = {"/dev/input/event1": FakeDevice("Pad", PAD_KEYS)}
        self.evdev.open_errors["/dev/input/event1"] = PermissionError(13, "denied")
        with self.assertLogs("playbox.gamepad_input", level="WARNING") as logged:
            for step in range(4):
                self.bridge.poll_once(step * 3.1)
        self.assertEqual(len(logged.records), 1)
        self.assertIn("input", logged.output[0])
        self.assertEqual(self.evdev.open_calls.count("/dev/input/event1"), 1)

    def test_a_node_that_vanishes_while_opening_is_retried_later(self) -> None:
        self.evdev.devices = {"/dev/input/event1": FakeDevice("Pad", PAD_KEYS)}
        self.evdev.open_errors["/dev/input/event1"] = FileNotFoundError("gone")
        self.bridge.poll_once(0.0)
        self.assertEqual(self.bridge.device_paths, [])
        del self.evdev.open_errors["/dev/input/event1"]
        self.bridge.poll_once(3.1)
        self.assertEqual(self.bridge.device_paths, ["/dev/input/event1"])

    def test_an_unreadable_input_directory_means_no_devices(self) -> None:
        self.evdev.list_error = OSError("no /dev/input")
        self.bridge.poll_once(0.0)
        self.assertEqual(self.bridge.device_paths, [])

    def test_a_callback_that_raises_does_not_stop_the_reading(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS)
        self.evdev.devices = {"/dev/input/event1": pad}
        seen: List[InputEvent] = []

        def flaky(event: InputEvent) -> None:
            seen.append(event)
            raise RuntimeError("boom")

        bridge = make_input(self.evdev, flaky)
        bridge.poll_once(0.0)
        pad.pending = [RawEvent(gp.EV_KEY, gp.BTN_EAST, 1), RawEvent(gp.EV_KEY, gp.BTN_SOUTH, 1)]
        with self.assertLogs("playbox.gamepad_input", level="ERROR"):
            bridge.poll_once(0.1)
        self.assertEqual([event.name for event in seen], ["pause_toggle", "nav_click"])

    def test_held_buttons_repeat_between_events(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS, {gp.ABS_HAT0Y: (-1, 1)})
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        pad.pending = [RawEvent(gp.EV_ABS, gp.ABS_HAT0Y, 1)]  # down
        self.bridge.poll_once(1.0)
        self.collector.take()
        self.bridge.poll_once(1.5)
        self.assertEqual(self.collector.take(), [InputEvent("volume", -1)])

    def test_close_closes_every_device_and_can_be_repeated(self) -> None:
        pad = FakeDevice("Pad", PAD_KEYS)
        self.evdev.devices = {"/dev/input/event1": pad}
        self.bridge.poll_once(0.0)
        self.bridge.close()
        self.bridge.close()
        self.assertTrue(pad.closed)
        self.assertEqual(self.bridge.device_paths, [])


class ThreadTests(unittest.TestCase):
    """The real thread with a real select(): the fake device's descriptor is a pipe."""

    def test_the_reader_thread_delivers_events_and_stops_on_close(self) -> None:
        read_end, write_end = os.pipe()
        self.addCleanup(lambda: [os.close(fd) for fd in (read_end, write_end) if fd >= 0])

        class PipeDevice(FakeDevice):
            def read(self_inner):  # noqa: N805
                os.read(read_end, 64)
                return iter([RawEvent(gp.EV_KEY, gp.BTN_SOUTH, 1)])

        evdev = FakeEvdev()
        device = PipeDevice("Pad", PAD_KEYS)
        device.fd = read_end
        evdev.devices = {"/dev/input/event1": device}
        delivered = threading.Event()
        events: List[InputEvent] = []

        def put(event: InputEvent) -> None:
            events.append(event)
            delivered.set()

        bridge = gp.GamepadInput(put, loader=lambda: evdev, scan_interval=0.05)
        bridge.start()
        try:
            time.sleep(0.2)  # let it find the device
            os.write(write_end, b"x")
            self.assertTrue(delivered.wait(2.0))
        finally:
            began = time.monotonic()
            bridge.close()
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual(events, [InputEvent("nav_click")])
        self.assertFalse(bridge._thread is not None)
        self.assertTrue(device.closed)


if __name__ == "__main__":
    unittest.main()
