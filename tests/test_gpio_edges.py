"""The quiet knob watcher (gpio_edges.py): the kernel request it builds, and how it turns edges into steps, clicks and holds.

The kernel side cannot run off the Pi, so the layout of the request is checked against the sizes and ioctl numbers of
/usr/include/linux/gpio.h as read on the Pi (592-byte line request, 48-byte event, 0xC250B407), and the thread is driven
through an os.pipe() that stands in for the line request's file descriptor.
"""
from __future__ import annotations

import errno
import os
import queue
import select
import struct
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

from playbox import appliance_io, gpio_edges
from playbox.appliance_io import InputEvent, Ky040Pins, NavigationRotaryInput, VolumeRotaryInput
from playbox.gpio_edges import (
    EDGE_INPUT_FLAGS,
    EVENT,
    EVENT_FALLING_EDGE,
    EVENT_RISING_EDGE,
    GpioLines,
    KnobWatcher,
    pack_line_request,
    request_lines,
)

CLK, DT, SW = 5, 6, 13


class LayoutTest(unittest.TestCase):
    def test_the_sizes_are_the_kernels(self) -> None:
        self.assertEqual(gpio_edges.REQUEST_SIZE, 592)
        self.assertEqual(gpio_edges.CONFIG_SIZE, 272)
        self.assertEqual(gpio_edges.ATTRIBUTE.size, 24)
        self.assertEqual(gpio_edges.EVENT_SIZE, 48)
        self.assertEqual(gpio_edges.VALUES.size, 16)

    def test_the_ioctl_numbers_are_the_kernels(self) -> None:
        self.assertEqual(gpio_edges.GPIO_V2_GET_LINE_IOCTL, 0xC250B407)
        self.assertEqual(gpio_edges.GPIO_V2_LINE_GET_VALUES_IOCTL, 0xC010B40E)

    def test_the_flags_are_the_kernels(self) -> None:
        self.assertEqual(gpio_edges.FLAG_INPUT, 4)
        self.assertEqual(gpio_edges.FLAG_EDGE_RISING, 16)
        self.assertEqual(gpio_edges.FLAG_EDGE_FALLING, 32)
        self.assertEqual(gpio_edges.FLAG_BIAS_PULL_UP, 256)
        self.assertEqual(EDGE_INPUT_FLAGS, 4 | 16 | 32 | 256)

    def test_the_request_holds_the_lines_the_flags_and_one_attribute_per_debounce_period(self) -> None:
        request = pack_line_request([CLK, DT, SW], EDGE_INPUT_FLAGS, {CLK: 1000, DT: 1000, SW: 50000})

        self.assertEqual(len(request), 592)
        self.assertEqual(struct.unpack_from("<4I", request, 0), (CLK, DT, SW, 0))  # the line offsets, then zeros
        self.assertEqual(bytes(request[256:263]), b"playbox")  # the consumer name
        flags, num_attrs = struct.unpack_from("<QI", request, 288)  # the config starts after 256 + 32 bytes
        self.assertEqual((flags, num_attrs), (EDGE_INPUT_FLAGS, 2))
        first = struct.unpack_from("<IIQQ", request, 288 + 32)  # (id, padding, debounce in microseconds, mask)
        second = struct.unpack_from("<IIQQ", request, 288 + 32 + 24)
        self.assertEqual(first, (3, 0, 1000, 0b011))  # the two encoder lines (places 0 and 1) share one
        self.assertEqual(second, (3, 0, 50000, 0b100))  # the button (place 2) has its own
        num_lines, buffer_size, *_padding, fd = struct.unpack_from("<II5Ii", request, 560)
        self.assertEqual((num_lines, buffer_size, fd), (3, 0, 0))

    def test_no_debounce_means_no_attributes(self) -> None:
        request = pack_line_request([CLK, DT, SW], EDGE_INPUT_FLAGS, {})

        self.assertEqual(struct.unpack_from("<QI", request, 288)[1], 0)

    def test_a_request_needs_lines_but_not_more_than_the_kernel_allows(self) -> None:
        with self.assertRaises(ValueError):
            pack_line_request([])
        with self.assertRaises(ValueError):
            pack_line_request(list(range(65)))


class RequestAndEventsTest(unittest.TestCase):
    def test_request_lines_asks_the_chip_and_returns_the_descriptor_the_kernel_filled_in(self) -> None:
        line_read, line_write = os.pipe()
        self.addCleanup(os.close, line_write)
        seen: dict[str, object] = {}

        def ioctl(fd, number, buffer, mutate):
            seen.update(fd=fd, number=number, size=len(buffer), mutate=mutate)
            struct.pack_into("<i", buffer, 588, line_read)  # the kernel puts the new descriptor at the end
            return 0

        from unittest.mock import Mock

        opened, closed = Mock(return_value=99), Mock()
        fake_os = types.SimpleNamespace(open=opened, close=closed, O_RDWR=os.O_RDWR, O_CLOEXEC=os.O_CLOEXEC, set_blocking=os.set_blocking)
        with patch.object(gpio_edges, "os", fake_os), patch.object(gpio_edges, "fcntl", types.SimpleNamespace(ioctl=ioctl)):
            lines = request_lines([CLK, DT, SW], EDGE_INPUT_FLAGS, {CLK: 1000})

        self.addCleanup(os.close, line_read)
        self.assertEqual(opened.call_args[0][0], "/dev/gpiochip0")
        self.assertEqual((seen["fd"], seen["number"], seen["size"], seen["mutate"]), (99, 0xC250B407, 592, True))
        closed.assert_called_once_with(99)  # the chip descriptor is not kept: the line request has its own
        self.assertEqual(lines.fd, line_read)
        self.assertEqual(lines.offsets, [CLK, DT, SW])
        self.assertFalse(os.get_blocking(line_read))  # reading never blocks the thread's poll

    def test_events_are_read_in_order_with_their_edge_and_line(self) -> None:
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, write_end)
        os.set_blocking(read_end, False)
        lines = GpioLines(read_end, [CLK, DT, SW])
        self.addCleanup(lines.close)
        self.assertEqual(lines.read_events(), [])  # nothing yet, and no waiting

        for offset, kind in ((CLK, EVENT_FALLING_EDGE), (DT, EVENT_RISING_EDGE)):
            os.write(write_end, EVENT.pack(123_000, kind, offset, 1, 1, 0, 0, 0, 0, 0, 0))
        events = lines.read_events()

        self.assertEqual([(e.offset, e.rising) for e in events], [(CLK, False), (DT, True)])
        self.assertEqual(events[0].timestamp_ns, 123_000)

    def test_the_levels_come_from_the_values_ioctl_by_place_in_the_request(self) -> None:
        lines = GpioLines(-1, [CLK, DT, SW])

        def ioctl(fd, number, buffer, mutate):
            self.assertEqual(number, 0xC010B40E)
            bits, mask = struct.unpack("<QQ", buffer)
            self.assertEqual(mask, 0b111)
            struct.pack_into("<Q", buffer, 0, 0b101)  # the first and third line are high
            return 0

        with patch.object(gpio_edges, "fcntl", types.SimpleNamespace(ioctl=ioctl)):
            self.assertEqual(lines.values(), {CLK: 1, DT: 0, SW: 1})


class FakeLines(GpioLines):
    """A line request whose events come through a pipe; the levels it reports at the start are what a resting knob has."""

    def __init__(self, resting: dict[int, int] | None = None) -> None:
        read_end, self.write_end = os.pipe()
        os.set_blocking(read_end, False)
        super().__init__(read_end, [CLK, DT, SW])
        self.resting = resting or {CLK: 1, DT: 1, SW: 1}
        self.closed = False

    def values(self) -> dict[int, int]:
        return dict(self.resting)

    def edge(self, offset: int, rising: bool) -> None:
        kind = EVENT_RISING_EDGE if rising else EVENT_FALLING_EDGE
        os.write(self.write_end, EVENT.pack(time.monotonic_ns(), kind, offset, 0, 0, 0, 0, 0, 0, 0, 0))

    def close(self) -> None:
        self.closed = True
        super().close()
        try:
            os.close(self.write_end)
        except OSError:
            pass


class KnobCase(unittest.TestCase):
    def setUp(self) -> None:
        self.steps: list[int] = []
        self.clicks = 0
        self.holds = 0
        self.long_holds = 0
        self.lines = FakeLines()
        self.factory_calls: list[dict] = []

    def make(
        self, hold_seconds: float = 3.0, reversed: bool = False, lines_factory=None, long_hold_seconds: float = 0.0, long: bool = False
    ) -> KnobWatcher:
        def factory(offsets, flags, debounce):
            self.factory_calls.append({"offsets": offsets, "flags": flags, "debounce": debounce})
            return self.lines

        knob = KnobWatcher(
            CLK, DT, SW,
            self.steps.append,
            lambda: setattr(self, "clicks", self.clicks + 1),
            lambda: setattr(self, "holds", self.holds + 1),
            hold_seconds=hold_seconds,
            reversed=reversed,
            lines_factory=lines_factory or factory,
            long_hold_seconds=long_hold_seconds,
            on_long_hold=(lambda: setattr(self, "long_holds", self.long_holds + 1)) if long else None,
        )
        self.addCleanup(knob.close)
        return knob

    def wait_for(self, condition, seconds: float = 3.0) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.005)
        return condition()

    def turn(self, *edges: tuple[int, bool]) -> None:
        for offset, rising in edges:
            self.lines.edge(offset, rising)

    # one detent each way from rest (both lines high): the order the two lines fall and rise in
    CLOCKWISE = ((DT, False), (CLK, False), (DT, True), (CLK, True))
    COUNTERCLOCKWISE = ((CLK, False), (DT, False), (CLK, True), (DT, True))


class EncoderTest(KnobCase):
    def test_the_kernel_is_asked_for_both_edges_the_pull_up_and_a_debounce_for_each_line(self) -> None:
        self.make()

        (call,) = self.factory_calls
        self.assertEqual(call["offsets"], [CLK, DT, SW])
        self.assertEqual(call["flags"], EDGE_INPUT_FLAGS)
        self.assertEqual(call["debounce"], {CLK: 1000, DT: 1000, SW: 50000})

    def test_one_detent_clockwise_is_one_step_forward(self) -> None:
        self.make()

        self.turn(*self.CLOCKWISE)

        self.assertTrue(self.wait_for(lambda: self.steps == [1]))

    def test_one_detent_the_other_way_is_one_step_back(self) -> None:
        self.make()

        self.turn(*self.COUNTERCLOCKWISE)

        self.assertTrue(self.wait_for(lambda: self.steps == [-1]))

    def test_reversed_swaps_the_directions(self) -> None:
        self.make(reversed=True)

        self.turn(*self.CLOCKWISE)
        self.turn(*self.COUNTERCLOCKWISE)

        self.assertTrue(self.wait_for(lambda: self.steps == [-1, 1]))

    def test_several_detents_in_a_row_are_each_counted(self) -> None:
        self.make()

        for _ in range(3):
            self.turn(*self.CLOCKWISE)

        self.assertTrue(self.wait_for(lambda: self.steps == [1, 1, 1]))

    def test_less_than_a_detent_is_not_a_step(self) -> None:
        self.make()

        self.turn(*self.CLOCKWISE[:3])
        time.sleep(0.1)

        self.assertEqual(self.steps, [])

    def test_an_edge_that_changes_nothing_is_ignored_and_a_bounce_that_returns_counts_for_nothing(self) -> None:
        self.make()

        self.turn((CLK, False), (CLK, False), (CLK, True))  # down, a repeat of the same edge, back up: 11 -> 01 -> 01 -> 11
        time.sleep(0.15)

        self.assertEqual(self.steps, [])

    def test_the_levels_at_the_start_are_the_levels_the_kernel_reports(self) -> None:
        self.lines.resting = {CLK: 0, DT: 1, SW: 1}  # the knob happens to rest between two detents
        self.make()

        self.turn((CLK, True), (DT, False), (CLK, False), (DT, True))  # 01 -> 11 -> 10 -> 00 -> 01: four steps forward

        self.assertTrue(self.wait_for(lambda: self.steps == [1]))


class ButtonTest(KnobCase):
    def test_a_short_press_is_one_click(self) -> None:
        self.make(hold_seconds=3.0)

        self.turn((SW, False), (SW, True))

        self.assertTrue(self.wait_for(lambda: self.clicks == 1))
        self.assertEqual(self.holds, 0)

    def test_holding_fires_the_hold_once_and_the_release_after_it_is_not_a_click(self) -> None:
        self.make(hold_seconds=0.05)

        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.holds == 1))
        time.sleep(0.1)
        self.assertEqual(self.holds, 1)  # not repeated while it stays down
        self.turn((SW, True))
        time.sleep(0.1)

        self.assertEqual((self.clicks, self.holds), (0, 1))

    def test_the_next_press_after_a_hold_is_a_click_again(self) -> None:
        self.make(hold_seconds=0.05)
        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.holds == 1))
        self.turn((SW, True))
        time.sleep(0.05)

        self.turn((SW, False), (SW, True))

        self.assertTrue(self.wait_for(lambda: self.clicks == 1))

    def test_releasing_before_the_hold_time_cancels_it(self) -> None:
        self.make(hold_seconds=0.2)

        self.turn((SW, False), (SW, True))
        time.sleep(0.4)

        self.assertEqual((self.clicks, self.holds), (1, 0))

    def test_a_release_with_no_press_before_it_is_nothing(self) -> None:
        self.make()

        self.turn((SW, True))
        time.sleep(0.1)

        self.assertEqual((self.clicks, self.holds), (0, 0))

    def test_a_knob_with_no_hold_time_never_holds(self) -> None:
        self.make(hold_seconds=0)

        self.turn((SW, False))
        time.sleep(0.2)
        self.turn((SW, True))

        self.assertTrue(self.wait_for(lambda: self.clicks == 1))
        self.assertEqual(self.holds, 0)


class LongHoldTest(KnobCase):
    """A second, longer stage on the same press (the Volume knob: the setup address, then power off)."""

    def test_a_long_press_fires_the_hold_and_then_the_long_hold_once_each(self) -> None:
        self.make(hold_seconds=0.05, long_hold_seconds=0.15, long=True)

        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.holds == 1))
        self.assertEqual(self.long_holds, 0)  # the long stage has not come yet
        self.assertTrue(self.wait_for(lambda: self.long_holds == 1))
        time.sleep(0.2)
        self.turn((SW, True))
        time.sleep(0.1)

        self.assertEqual((self.clicks, self.holds, self.long_holds), (0, 1, 1))

    def test_the_long_stage_is_timed_from_the_press_not_from_the_first_hold(self) -> None:
        self.make(hold_seconds=0.1, long_hold_seconds=0.2, long=True)
        started = time.monotonic()

        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.long_holds == 1))

        self.assertLess(time.monotonic() - started, 0.35)  # 0.2 s from the press (it would be 0.3 s from the first hold)

    def test_letting_go_between_the_two_stages_stops_the_long_one(self) -> None:
        self.make(hold_seconds=0.05, long_hold_seconds=0.3, long=True)

        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.holds == 1))
        self.turn((SW, True))
        time.sleep(0.45)

        self.assertEqual((self.clicks, self.holds, self.long_holds), (0, 1, 0))  # not a click, and no power off

    def test_a_short_press_after_a_long_one_is_a_click_again(self) -> None:
        self.make(hold_seconds=0.05, long_hold_seconds=0.1, long=True)
        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.long_holds == 1))
        self.turn((SW, True))
        time.sleep(0.05)

        self.turn((SW, False), (SW, True))

        self.assertTrue(self.wait_for(lambda: self.clicks == 1))
        self.assertEqual(self.long_holds, 1)

    def test_a_knob_without_a_long_hold_is_unchanged(self) -> None:
        self.make(hold_seconds=0.05)

        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: self.holds == 1))
        time.sleep(0.2)
        self.turn((SW, True))
        time.sleep(0.05)

        self.assertEqual((self.clicks, self.holds, self.long_holds), (0, 1, 0))

    def test_a_long_hold_must_be_longer_than_the_hold(self) -> None:
        for hold, long in ((3.0, 3.0), (3.0, 2.0), (0.0, 5.0)):
            with self.subTest(hold=hold, long=long), self.assertRaises(ValueError):
                self.make(hold_seconds=hold, long_hold_seconds=long, long=True)
        self.assertEqual(self.factory_calls, [])  # nothing was requested from the kernel


class QuietTest(KnobCase):
    def spy_on_poll(self) -> list[object]:
        timeouts: list[object] = []
        real_poll = select.poll

        class Spy:
            def __init__(self) -> None:
                self.inner = real_poll()

            def register(self, fd, mask) -> None:
                self.inner.register(fd, mask)

            def poll(self, timeout=None):
                timeouts.append(timeout)
                return self.inner.poll(timeout)

        patcher = patch.object(gpio_edges, "select", types.SimpleNamespace(poll=Spy, POLLIN=select.POLLIN))
        patcher.start()
        self.addCleanup(patcher.stop)
        return timeouts

    def test_the_thread_sleeps_for_ever_in_poll_while_nothing_happens(self) -> None:
        timeouts = self.spy_on_poll()
        self.make()
        time.sleep(0.5)

        self.assertEqual(timeouts, [None])  # one call, no timeout: no wake-ups at all until an edge arrives

    def test_a_turn_costs_wake_ups_only_while_it_lasts(self) -> None:
        timeouts = self.spy_on_poll()
        self.make()
        time.sleep(0.1)
        self.turn(*self.CLOCKWISE)
        self.assertTrue(self.wait_for(lambda: self.steps == [1]))
        time.sleep(0.5)

        self.assertLessEqual(len(timeouts), 6)  # the first call, then one per batch of edges: not hundreds a second
        self.assertEqual(timeouts[-1], None)  # and it goes back to sleeping for ever

    def test_while_the_button_is_held_down_poll_waits_for_the_moment_the_hold_counts(self) -> None:
        timeouts = self.spy_on_poll()
        self.make(hold_seconds=0.3)
        time.sleep(0.1)
        self.turn((SW, False))
        self.assertTrue(self.wait_for(lambda: any(t is not None for t in timeouts)))

        finite = [t for t in timeouts if t is not None]
        self.assertTrue(all(0 <= t <= 301 for t in finite), finite)

    def test_close_wakes_the_thread_and_closes_the_lines(self) -> None:
        knob = self.make()
        time.sleep(0.1)

        started = time.monotonic()
        knob.close()

        self.assertLess(time.monotonic() - started, 1.0)
        self.assertFalse(knob._thread.is_alive())
        self.assertTrue(self.lines.closed)

    def test_a_handler_that_fails_does_not_end_the_listening(self) -> None:
        def broken(step: int) -> None:
            raise RuntimeError("boom")

        knob = self.make()
        knob.on_step = broken
        with patch("builtins.print"):
            self.turn(*self.CLOCKWISE)
            time.sleep(0.2)
            knob.on_step = self.steps.append
            self.turn(*self.CLOCKWISE)

        self.assertTrue(self.wait_for(lambda: self.steps == [1]))


class DebounceFallbackTest(KnobCase):
    def test_a_kernel_that_cannot_debounce_is_asked_again_without_it(self) -> None:
        calls: list[dict] = []

        def factory(offsets, flags, debounce):
            calls.append(dict(debounce))
            if debounce:
                raise OSError(errno.EINVAL, "Invalid argument")
            return self.lines

        with patch("builtins.print"):
            self.make(lines_factory=factory)

        self.assertEqual(calls, [{CLK: 1000, DT: 1000, SW: 50000}, {}])

    def test_any_other_failure_is_not_hidden(self) -> None:
        def factory(offsets, flags, debounce):
            raise OSError(errno.EACCES, "Permission denied")

        with self.assertRaises(PermissionError):
            KnobWatcher(CLK, DT, SW, print, print, print, lines_factory=factory)


class ChoosingTheBackendTest(unittest.TestCase):
    PINS = Ky040Pins(clk=CLK, dt=DT, sw=SW, reversed=True)

    def test_the_kernel_watcher_is_the_default(self) -> None:
        made: list[dict] = []

        def marker() -> None:
            pass

        class FakeWatcher:
            def __init__(self, clk, dt, sw, on_step, on_click, on_hold, hold_seconds, reversed, long_hold_seconds, on_long_hold) -> None:
                made.append(
                    {"pins": (clk, dt, sw), "hold": hold_seconds, "reversed": reversed, "long": long_hold_seconds, "long_cb": on_long_hold}
                )

        with patch.dict(os.environ, {}, clear=False), patch.object(gpio_edges, "KnobWatcher", FakeWatcher), patch("builtins.print"):
            os.environ.pop("PLAYBOX_KNOB_BACKEND", None)
            knob = appliance_io.open_knob(self.PINS, 3, print, print, print)
            appliance_io.open_knob(self.PINS, 3, print, print, print, long_hold_seconds=5, on_long_hold=marker)

        self.assertIsInstance(knob, FakeWatcher)
        self.assertEqual(
            made,
            [
                {"pins": (CLK, DT, SW), "hold": 3, "reversed": True, "long": 0.0, "long_cb": None},
                {"pins": (CLK, DT, SW), "hold": 3, "reversed": True, "long": 5, "long_cb": marker},  # passed on to the watcher
            ],
        )

    def test_the_environment_can_bring_back_gpiozero(self) -> None:
        with patch.dict(os.environ, {"PLAYBOX_KNOB_BACKEND": "gpiozero"}), patch.object(appliance_io, "GpiozeroKnob", lambda *a: ("gpiozero", a)), patch.object(
            gpio_edges, "KnobWatcher", side_effect=AssertionError("the kernel watcher must not be tried")
        ):
            knob = appliance_io.open_knob(self.PINS, 3, print, print, print)

        self.assertEqual(knob[0], "gpiozero")

    def test_a_kernel_that_will_not_do_it_falls_back_to_gpiozero(self) -> None:
        with patch.dict(os.environ, {}, clear=False), patch.object(gpio_edges, "KnobWatcher", side_effect=FileNotFoundError("/dev/gpiochip0")), patch.object(
            appliance_io, "GpiozeroKnob", lambda *a: ("gpiozero", a)
        ), patch("builtins.print") as printed:
            os.environ.pop("PLAYBOX_KNOB_BACKEND", None)
            knob = appliance_io.open_knob(self.PINS, 3, print, print, print)

        self.assertEqual(knob[0], "gpiozero")
        self.assertIn("using gpiozero", " ".join(str(c) for c in printed.call_args_list))


class KnobClassesTest(unittest.TestCase):
    """The two knob classes turn what the watcher reports into the events the rest of the player knows."""

    def capture(self, cls, **options):
        captured: dict[str, object] = {}

        def fake_open(pins, hold_seconds, on_step, on_click, on_hold, long_hold_seconds=0.0, on_long_hold=None):
            captured.update(
                pins=pins, hold=hold_seconds, step=on_step, click=on_click, hold_cb=on_hold, long_hold=long_hold_seconds, long_cb=on_long_hold
            )
            return types.SimpleNamespace(close=lambda: captured.update(closed=True))

        events: queue.SimpleQueue[InputEvent] = queue.SimpleQueue()
        with patch.object(appliance_io, "open_knob", fake_open):
            knob = cls(events, **options)
        return knob, events, captured

    def drain(self, events) -> list[tuple[str, int]]:
        out = []
        while not events.empty():
            event = events.get_nowait()
            out.append((event.name, event.steps))
        return out

    def test_navigation_events_and_hold_time(self) -> None:
        knob, events, captured = self.capture(NavigationRotaryInput, nav=Ky040Pins(clk=5, dt=6, sw=13, reversed=True))

        captured["step"](1)
        captured["step"](-1)
        captured["click"]()
        captured["hold_cb"]()

        self.assertEqual(self.drain(events), [("nav", 1), ("nav", -1), ("nav_click", 0), ("nav_hold", 0)])
        self.assertEqual(captured["hold"], 3)
        self.assertEqual((captured["pins"].clk, captured["pins"].sw), (5, 13))
        knob.close()
        self.assertTrue(captured["closed"])

    def test_volume_events_and_the_hold_that_shows_the_address(self) -> None:
        knob, events, captured = self.capture(VolumeRotaryInput)

        captured["step"](1)
        captured["click"]()
        captured["hold_cb"]()

        self.assertEqual(self.drain(events), [("volume", 1), ("volume_click", 0), ("show_ip", 0)])
        self.assertEqual(captured["hold"], 3)
        self.assertFalse(knob.power_off_requested.is_set())  # the setup address is not a power off
        self.assertEqual((captured["pins"].clk, captured["pins"].dt, captured["pins"].sw), (12, 16, 26))

    def test_holding_the_volume_knob_on_to_five_seconds_asks_for_a_power_off(self) -> None:
        knob, events, captured = self.capture(VolumeRotaryInput)
        self.assertEqual(captured["long_hold"], 5)
        self.assertFalse(knob.power_off_requested.is_set())

        captured["hold_cb"]()
        captured["long_cb"]()

        self.assertTrue(knob.power_off_requested.is_set())
        self.assertEqual(self.drain(events), [("show_ip", 0)])  # nothing but the address is queued: the loop reads the flag itself


class FakeLevelLines:
    """Stands in for the descriptor of a line request: only the level of the one line, and whether it was closed."""

    def __init__(self, levels: dict[int, int]) -> None:
        self.levels = levels
        self.closed = False

    def values(self) -> dict[int, int]:
        return dict(self.levels)

    def close(self) -> None:
        self.closed = True


class LevelInputTest(unittest.TestCase):
    """Pins that are only READ (the e-paper's BUSY line, a charger board's LBO) must not start lgpio's polling thread."""

    def open(self, pin: int, pull_up: bool, level: int):
        asked: list[tuple] = []
        lines = FakeLevelLines({pin: level})

        def fake_request(offsets, flags=EDGE_INPUT_FLAGS, debounce=None, chip_path=gpio_edges.GPIO_CHIP, consumer="playbox"):
            asked.append((offsets, flags, debounce))
            return lines

        with patch.object(gpio_edges, "request_lines", fake_request):
            device = gpio_edges.LevelInput(pin, pull_up)
        return device, asked, lines

    def test_it_asks_the_kernel_for_a_plain_input_with_the_pull_up_and_no_edges(self) -> None:
        _device, asked, _lines = self.open(17, True, 1)

        offsets, flags, debounce = asked[0]
        self.assertEqual(offsets, [17])
        self.assertEqual(flags, gpio_edges.FLAG_INPUT | gpio_edges.FLAG_BIAS_PULL_UP)
        self.assertEqual(flags & (gpio_edges.FLAG_EDGE_RISING | gpio_edges.FLAG_EDGE_FALLING), 0)
        self.assertIsNone(debounce)

    def test_a_pull_down_bias_is_the_other_flag(self) -> None:
        _device, asked, _lines = self.open(22, False, 0)

        self.assertEqual(asked[0][1], gpio_edges.FLAG_INPUT | gpio_edges.FLAG_BIAS_PULL_DOWN)

    def test_a_pulled_up_pin_is_active_while_it_is_low(self) -> None:
        device, _asked, lines = self.open(17, True, 1)
        self.assertEqual(device.level, 1)
        self.assertFalse(device.is_active)

        lines.levels[17] = 0
        self.assertEqual(device.level, 0)
        self.assertTrue(device.is_active)

    def test_a_pulled_down_pin_is_active_while_it_is_high(self) -> None:
        device, _asked, lines = self.open(22, False, 0)
        self.assertFalse(device.is_active)

        lines.levels[22] = 1
        self.assertTrue(device.is_active)

    def test_close_releases_the_line(self) -> None:
        device, _asked, lines = self.open(17, True, 1)

        device.close()

        self.assertTrue(lines.closed)

    def test_when_the_kernel_device_cannot_be_opened_gpiozero_is_used_with_the_same_meaning(self) -> None:
        made: list[tuple] = []

        class FakeDevice:
            def __init__(self, pin, pull_up=False) -> None:
                made.append((pin, pull_up))
                self.value = 1  # a pulled-up pin that is LOW is active in gpiozero

            def close(self) -> None:
                pass

        fake = types.ModuleType("gpiozero")
        fake.DigitalInputDevice = FakeDevice
        with patch.object(gpio_edges, "request_lines", side_effect=FileNotFoundError(errno.ENOENT, "no chip")), patch.dict(
            sys.modules, {"gpiozero": fake}
        ), patch("builtins.print"):
            device = gpio_edges.open_level_input(17, pull_up=True)

        self.assertEqual(made, [(17, True)])
        self.assertEqual(device.level, 0)
        self.assertTrue(device.is_active)

    def test_the_epaper_busy_line_and_the_battery_pin_read_through_it(self) -> None:
        from playbox.battery import PinSensor
        from playbox.epaper import BusyLine

        opened: list[tuple] = []
        levels = {23: 1, 17: 0}

        class Pin:
            def __init__(self, pin, pull_up) -> None:
                opened.append((pin, pull_up))
                self.pin, self.pull_up = pin, pull_up

            @property
            def level(self) -> int:
                return levels[self.pin]

            @property
            def is_active(self) -> bool:
                return self.level == (0 if self.pull_up else 1)

            def close(self) -> None:
                pass

        with patch.object(gpio_edges, "open_level_input", lambda pin, pull_up=True: Pin(pin, pull_up)):
            busy = BusyLine(23)
            sensor = PinSensor(17, active_low=True)

        self.assertTrue(busy.value)  # high means busy
        levels[23] = 0
        self.assertFalse(busy.value)
        self.assertTrue(sensor.read().pin_asserted)  # LBO pulled low
        levels[17] = 1
        self.assertFalse(sensor.read().pin_asserted)
        self.assertEqual(opened, [(23, True), (17, True)])


class GpiozeroFallbackTest(unittest.TestCase):
    """The old path keeps its behaviour: a click on release, nothing on the release that ends a hold."""

    def make(self):
        class FakeDevice:
            def __init__(self, *args, **kwargs) -> None:
                self.value = 1
                self.closed = False

            def close(self) -> None:
                self.closed = True

        fake = types.ModuleType("gpiozero")
        fake.Button = FakeDevice
        fake.DigitalInputDevice = FakeDevice
        clicks: list[str] = []
        with patch.dict(sys.modules, {"gpiozero": fake}):
            knob = appliance_io.GpiozeroKnob(Ky040Pins(clk=5, dt=6, sw=13), 3, lambda s: None, lambda: clicks.append("click"), lambda: clicks.append("hold"))
        return knob, clicks

    def test_a_release_is_a_click(self) -> None:
        knob, clicks = self.make()

        knob.released()

        self.assertEqual(clicks, ["click"])

    def test_a_release_after_a_hold_is_not(self) -> None:
        knob, clicks = self.make()

        knob.held()
        knob.released()
        knob.released()

        self.assertEqual(clicks, ["hold", "click"])

    def test_close_closes_every_device(self) -> None:
        knob, _clicks = self.make()

        knob.close()

        self.assertTrue(knob.button.closed and knob.encoder.clk.closed and knob.encoder.dt.closed)


if __name__ == "__main__":
    unittest.main()
