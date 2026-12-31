"""Tests for the e-paper display (playbox/epaper.py): the controller's command sequences, the picture layout the
panel expects, when the display refreshes, and that every screen is drawn inside the 250 x 122 picture. No hardware is used."""
from __future__ import annotations

import argparse
import os
import sys
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from playbox import epaper
from playbox.appliance_io import StatusIcons
from playbox.epaper import (
    BUFFER_BYTES,
    NATIVE_HEIGHT,
    PANEL_HEIGHT,
    PANEL_WIDTH,
    ROW_BYTES,
    EpaperDisplay,
    EpaperError,
    Epd2in13V4,
    epaper_look,
    pack_epaper,
    threshold_picture,
)
from playbox.epaper_preview import NoPanel, sample_screens
from playbox.rotary_ui import (
    HomeFrame,
    PlayingFrame,
    ScreenSaverFrame,
    SleepConfirmFrame,
    TwoLineFrame,
    VolumeFrame,
)

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


class FakePin:
    """A GPIO output (`on`/`off`) or input (`value`) that remembers what happened to it."""

    def __init__(self, bus: "FakeBus", name: str, values=None) -> None:
        self.bus = bus
        self.name = name
        self.state = 0
        self._values = iter(values) if values is not None else None
        self.closed = False

    def on(self) -> None:
        self.state = 1
        self.bus.events.append((self.name, 1))

    def off(self) -> None:
        self.state = 0
        self.bus.events.append((self.name, 0))

    @property
    def value(self) -> int:
        if self._values is not None:
            return next(self._values, 0)
        return self.state

    def close(self) -> None:
        self.closed = True


class FakeBus:
    """The SPI bus and the pins of one panel, with everything written to it in order."""

    def __init__(self, busy_values=None) -> None:
        self.events: list[tuple] = []
        self.dc = FakePin(self, "dc")
        self.reset = FakePin(self, "reset")
        self.busy = FakePin(self, "busy", busy_values)
        self.spi = self
        self.closed = False
        self.sleeps: list[float] = []

    # SPI
    def writebytes2(self, data) -> None:
        self.events.append(("data" if self.dc.state else "cmd", bytes(data)))

    def close(self) -> None:
        self.closed = True

    def sleeper(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def driver(self, **options) -> Epd2in13V4:
        return Epd2in13V4(spi=self.spi, dc=self.dc, reset=self.reset, busy=self.busy, sleeper=self.sleeper, **options)

    def commands(self) -> list[tuple[int, bytes]]:
        """(command byte, the data that followed it) for everything sent over SPI."""
        result: list[tuple[int, bytes]] = []
        for kind, payload in (event for event in self.events if event[0] in ("cmd", "data")):
            if kind == "cmd":
                result.append((payload[0], b""))
            else:
                code, data = result[-1]
                result[-1] = (code, data + payload)
        return result


class ControllerTest(unittest.TestCase):
    def test_init_follows_waveshares_sequence(self) -> None:
        bus = FakeBus()
        bus.driver().init()

        self.assertEqual(
            bus.commands(),
            [
                (0x12, b""),  # software reset
                (0x01, bytes([0xF9, 0x00, 0x00])),  # driver output control
                (0x11, bytes([0x03])),  # data entry mode
                (0x44, bytes([0x00, 0x0F])),  # RAM x window: 122 pixels = bytes 0 to 15
                (0x45, bytes([0x00, 0x00, 0xF9, 0x00])),  # RAM y window: rows 0 to 249
                (0x4E, bytes([0x00])),
                (0x4F, bytes([0x00, 0x00])),
                (0x3C, bytes([0x05])),  # border waveform
                (0x21, bytes([0x00, 0x80])),
                (0x18, bytes([0x80])),  # built-in temperature sensor
            ],
        )

    def test_init_starts_with_a_hardware_reset_pulse(self) -> None:
        bus = FakeBus()
        bus.driver().init()

        resets = [event for event in bus.events if event[0] == "reset"]
        self.assertEqual(resets[:3], [("reset", 1), ("reset", 0), ("reset", 1)])

    def test_show_base_loads_both_ram_planes_and_does_a_full_update(self) -> None:
        bus = FakeBus()
        picture = bytes(range(256)) * 15 + bytes(160)

        bus.driver().show_base(picture)

        self.assertEqual(bus.commands(), [(0x24, picture), (0x26, picture), (0x22, bytes([0xF7])), (0x20, b"")])

    def test_show_partial_follows_waveshares_sequence(self) -> None:
        bus = FakeBus()
        picture = b"\xa5" * BUFFER_BYTES

        bus.driver().show_partial(picture)

        self.assertEqual(
            bus.commands(),
            [
                (0x3C, bytes([0x80])),
                (0x01, bytes([0xF9, 0x00, 0x00])),
                (0x11, bytes([0x03])),
                (0x44, bytes([0x00, 0x0F])),
                (0x45, bytes([0x00, 0x00, 0xF9, 0x00])),
                (0x4E, bytes([0x00])),
                (0x4F, bytes([0x00, 0x00])),
                (0x24, picture),
                (0x22, bytes([0xFF])),
                (0x20, b""),
            ],
        )

    def test_sleep_sends_deep_sleep_mode_1(self) -> None:
        bus = FakeBus()
        bus.driver().sleep()
        self.assertEqual(bus.commands(), [(0x10, bytes([0x01]))])

    def test_a_picture_of_the_wrong_size_is_refused(self) -> None:
        driver = FakeBus().driver()
        with self.assertRaises(ValueError):
            driver.show_base(b"\x00" * 10)
        with self.assertRaises(ValueError):
            driver.show_partial(b"\x00" * 10)

    def test_commands_wait_for_busy_to_go_low(self) -> None:
        bus = FakeBus(busy_values=[1, 1, 1, 0] + [0] * 20)
        bus.driver().show_base(b"\x00" * BUFFER_BYTES)

        self.assertGreaterEqual(len([s for s in bus.sleeps if s == 0.01]), 3)

    def test_a_busy_line_that_never_clears_raises_a_helpful_error(self) -> None:
        bus = FakeBus(busy_values=[1] * 100000)
        now = [0.0]

        def monotonic() -> float:
            now[0] += 1.0
            return now[0]

        driver = Epd2in13V4(spi=bus.spi, dc=bus.dc, reset=bus.reset, busy=bus.busy, sleeper=bus.sleeper, monotonic=monotonic, busy_pin=23)
        with self.assertRaises(EpaperError) as caught:
            driver.init()
        self.assertIn("GPIO23", str(caught.exception))

    def test_without_writebytes2_the_data_goes_out_in_chunks(self) -> None:
        bus = FakeBus()
        chunks: list[int] = []

        class OldSpi:
            def writebytes(self, values) -> None:
                chunks.append(len(values))
                bus.events.append(("data" if bus.dc.state else "cmd", bytes(values)))

            def close(self) -> None:
                pass

        driver = Epd2in13V4(spi=OldSpi(), dc=bus.dc, reset=bus.reset, busy=bus.busy, sleeper=bus.sleeper)
        driver.show_base(b"\x00" * BUFFER_BYTES)

        self.assertTrue(all(size <= 4096 for size in chunks))
        self.assertGreaterEqual(len(chunks), 4)

    def test_close_closes_everything(self) -> None:
        bus = FakeBus()
        bus.driver().close()
        self.assertTrue(bus.closed and bus.dc.closed and bus.reset.closed and bus.busy.closed)


@unittest.skipIf(Image is None, "needs Pillow")
class PackingTest(unittest.TestCase):
    def picture_with(self, *black: tuple[int, int]):
        image = Image.new("L", (PANEL_WIDTH, PANEL_HEIGHT), 255)
        for position in black:
            image.putpixel(position, 0)
        return image

    @staticmethod
    def bit(buffer: bytes, row: int, column: int) -> int:
        return (buffer[row * ROW_BYTES + column // 8] >> (7 - column % 8)) & 1

    def test_the_buffer_has_the_controllers_size(self) -> None:
        self.assertEqual(len(pack_epaper(self.picture_with())), BUFFER_BYTES)
        self.assertEqual(BUFFER_BYTES, 4000)

    def test_a_white_picture_is_all_ones(self) -> None:
        buffer = pack_epaper(self.picture_with())
        for row in range(NATIVE_HEIGHT):
            self.assertEqual(buffer[row * ROW_BYTES : row * ROW_BYTES + 15], b"\xff" * 15)

    def test_landscape_pixel_goes_to_row_249_minus_x_and_column_y(self) -> None:
        for x, y in ((0, 0), (249, 121), (10, 3), (200, 77), (0, 121), (249, 0)):
            buffer = pack_epaper(self.picture_with((x, y)))
            self.assertEqual(self.bit(buffer, NATIVE_HEIGHT - 1 - x, y), 0, (x, y))
            black = sum(8 - bin(byte).count("1") for byte in buffer) - self.padding_zero_bits()
            self.assertEqual(black, 1, (x, y))

    @staticmethod
    def padding_zero_bits() -> int:
        """Pillow pads each 122-pixel row to 128 bits with zeros."""
        white = pack_epaper(Image.new("L", (PANEL_WIDTH, PANEL_HEIGHT), 255))
        return sum(8 - bin(byte).count("1") for byte in white)

    def test_rotation_180_turns_the_picture_upside_down(self) -> None:
        x, y = 10, 3
        buffer = pack_epaper(self.picture_with((x, y)), rotation=180)
        self.assertEqual(self.bit(buffer, NATIVE_HEIGHT - 1 - (PANEL_WIDTH - 1 - x), PANEL_HEIGHT - 1 - y), 0)

    def test_grey_is_thresholded_not_dithered(self) -> None:
        image = Image.new("L", (PANEL_WIDTH, PANEL_HEIGHT), 128)
        picture = threshold_picture(image)
        self.assertEqual(set(picture.getdata()), {0})
        image = Image.new("L", (PANEL_WIDTH, PANEL_HEIGHT), 200)
        self.assertEqual(set(threshold_picture(image).getdata()), {255})

    def test_wrong_size_or_rotation_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            pack_epaper(Image.new("L", (122, 250), 255))
        with self.assertRaises(ValueError):
            pack_epaper(self.picture_with(), rotation=90)


class LookTest(unittest.TestCase):
    icons = StatusIcons(battery_visible=True, battery_percent=62)

    def test_a_scrolling_title_is_one_picture(self) -> None:
        first = HomeFrame("A very long title", "Someone", title_scroll_px=0)
        later = HomeFrame("A very long title", "Someone", title_scroll_px=240, title_scrolling=True)
        self.assertEqual(epaper_look(first, self.icons), epaper_look(later, self.icons))

    def test_the_jump_letters_fade_is_not_a_change_but_its_appearance_is(self) -> None:
        shown = HomeFrame("Miracles", "C. S. Lewis", section_letter="M", section_letter_fill=255)
        fading = HomeFrame("Miracles", "C. S. Lewis", section_letter="M", section_letter_fill=90)
        gone = HomeFrame("Miracles", "C. S. Lewis")
        self.assertEqual(epaper_look(shown, self.icons), epaper_look(fading, self.icons))
        self.assertNotEqual(epaper_look(shown, self.icons).active, epaper_look(gone, self.icons).active)

    def test_the_time_left_is_not_drawn_so_its_ticking_is_no_change_at_all(self) -> None:
        a = PlayingFrame("Chapter 1", "-1:23:45", ("Home", "Prev", "Pause", "Next"), 2)
        b = replace(a, remaining_text="-1:22:45", title_scroll_px=99)
        c = replace(a, chapter_text="Chapter 2")
        self.assertEqual(epaper_look(a, self.icons), epaper_look(b, self.icons))
        self.assertNotEqual(epaper_look(a, self.icons).active, epaper_look(c, self.icons).active)

    def test_the_battery_level_is_a_quiet_change_of_the_playing_screen(self) -> None:
        a = PlayingFrame("Chapter 1", "-1:23:45", ("Home", "Prev", "Pause", "Next"), 2)
        low = StatusIcons(battery_visible=True, battery_percent=41)
        self.assertEqual(epaper_look(a, self.icons).active, epaper_look(a, low).active)
        self.assertNotEqual(epaper_look(a, self.icons).passive, epaper_look(a, low).passive)

    def test_the_sleep_countdown_and_animated_dots_are_not_changes(self) -> None:
        self.assertEqual(epaper_look(SleepConfirmFrame(29), self.icons), epaper_look(SleepConfirmFrame(7), self.icons))
        self.assertEqual(
            epaper_look(TwoLineFrame("Scanning.", "Please wait"), self.icons).active,
            epaper_look(TwoLineFrame("Scanning...", "Please wait"), self.icons).active,
        )

    def test_the_screen_savers_stand_still(self) -> None:
        a = ScreenSaverFrame(0)
        b = ScreenSaverFrame(900)
        self.assertEqual(epaper_look(a, self.icons), epaper_look(b, self.icons))
        clock_a = ScreenSaverFrame(0, mode="clock", clock_text="7:41 PM")
        clock_b = ScreenSaverFrame(50, mode="clock", clock_text="7:42 PM")
        self.assertEqual(epaper_look(clock_a, self.icons).active, epaper_look(clock_b, self.icons).active)
        self.assertNotEqual(epaper_look(clock_a, self.icons).passive, epaper_look(clock_b, self.icons).passive)

    def test_battery_level_is_a_quiet_change_in_steps_of_ten(self) -> None:
        frame = HomeFrame("Miracles", "C. S. Lewis")
        look_62 = epaper_look(frame, StatusIcons(battery_visible=True, battery_percent=62))
        look_67 = epaper_look(frame, StatusIcons(battery_visible=True, battery_percent=67))
        look_58 = epaper_look(frame, StatusIcons(battery_visible=True, battery_percent=58))
        self.assertEqual(look_62, look_67)
        self.assertEqual(look_62.active, look_58.active)
        self.assertNotEqual(look_62.passive, look_58.passive)
        self.assertNotEqual(look_62.active, epaper_look(frame, StatusIcons()).active)


class FakeDriver:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.buffers: list[bytes] = []
        self.fail_next: list[str] = []

    def _do(self, name: str) -> None:
        if self.fail_next and self.fail_next[0] == name:
            self.fail_next.pop(0)
            raise EpaperError(f"{name} failed")
        self.calls.append(name)

    def init(self) -> None:
        self._do("init")

    def show_base(self, buffer: bytes) -> None:
        self._do("base")
        self.buffers.append(buffer)

    def show_partial(self, buffer: bytes) -> None:
        self._do("partial")
        self.buffers.append(buffer)

    def sleep(self) -> None:
        self._do("sleep")

    def close(self) -> None:
        self.calls.append("close")


@unittest.skipIf(Image is None, "needs Pillow")
class RefreshPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.driver = FakeDriver()

    def display(self, **options) -> EpaperDisplay:
        options.setdefault("sleep_after_seconds", 10_000.0)
        options.setdefault("max_static_seconds", 100_000.0)
        return EpaperDisplay(self.driver, start_worker=False, clock=lambda: self.now, **options)

    def draw(self, display: EpaperDisplay, frame) -> None:
        display.show(frame)
        display.process_pending()

    @staticmethod
    def home(title: str) -> HomeFrame:
        return HomeFrame(title, "Someone")

    def test_the_first_picture_is_a_full_refresh_and_the_next_partial(self) -> None:
        display = self.display()
        self.draw(display, self.home("A"))
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.draw(display, self.home("B"))
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])

    def test_the_same_picture_is_not_drawn_again(self) -> None:
        display = self.display()
        self.draw(display, self.home("A"))
        for _ in range(5):
            self.draw(display, self.home("A"))
        self.assertEqual(self.driver.calls, ["init", "base"])

    def test_a_full_refresh_clears_the_ghosts_after_the_allowed_partial_ones(self) -> None:
        display = self.display(partials_per_full=2)
        for title in "ABCDE":
            self.draw(display, self.home(title))
            self.now += epaper.FULL_MIN_INTERVAL_SECONDS  # changes far enough apart for a flash to be allowed
        self.assertEqual(self.driver.calls, ["init", "base", "partial", "partial", "init", "base", "partial"])

    def test_a_flash_waits_for_three_minutes_after_the_last_one(self) -> None:
        display = self.display(partials_per_full=2, full_min_interval_seconds=180.0)
        self.draw(display, self.home("A"))
        for title in "BCDEF":  # the full refresh is due after the second, but it is only seconds since the first
            self.now += 5
            self.draw(display, self.home(title))
        self.assertEqual(self.driver.calls, ["init", "base"] + ["partial"] * 5)
        self.now += 180
        self.draw(display, self.home("G"))
        self.assertEqual(self.driver.calls[-2:], ["init", "base"])
        self.assertEqual(display._partials_since_full, 0)

    def test_too_many_quick_refreshes_in_a_row_flash_anyway(self) -> None:
        display = self.display(partials_per_full=2)
        self.draw(display, self.home("A"))
        limit = 2 * epaper.PARTIAL_RUN_LIMIT_FACTOR
        for index in range(limit):
            self.now += 1
            self.draw(display, self.home(f"title {index}"))
        self.assertEqual(self.driver.calls, ["init", "base"] + ["partial"] * limit)
        self.now += 1
        self.draw(display, self.home("one more"))
        self.assertEqual(self.driver.calls[-2:], ["init", "base"])

    def test_choosing_all_full_refreshes_means_every_change_flashes(self) -> None:
        display = self.display(partials_per_full=0)
        for title in "ABC":
            self.draw(display, self.home(title))
        self.assertEqual(self.driver.calls, ["init", "base"] * 3)

    def test_waking_from_sleep_is_a_full_refresh_even_soon_after_the_last_one(self) -> None:
        display = self.display(partials_per_full=1, sleep_after_seconds=10_000.0)
        self.draw(display, self.home("A"))
        self.draw(display, self.home("B"))
        display._asleep = True  # as after a failed refresh: the controller must be set up again
        self.now += 5
        self.draw(display, self.home("C"))
        self.assertEqual(self.driver.calls[-2:], ["init", "base"])

    def test_pictures_asked_for_while_busy_are_skipped_and_only_the_newest_is_drawn(self) -> None:
        display = self.display()
        self.draw(display, self.home("A"))
        for title in "BCD":
            display.show(self.home(title))
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])
        self.assertEqual(self.driver.buffers[-1], pack_epaper(display.render_frame(self.home("D"))))

    def test_a_changing_battery_level_is_drawn_rarely(self) -> None:
        display = self.display()
        display.status_icons = StatusIcons(battery_visible=True, battery_percent=62)
        playing = PlayingFrame("Chapter 1", "-1:23:45", ("Home", "Prev", "Pause", "Next"), 2)
        self.draw(display, playing)
        self.now += 10
        display.status_icons = StatusIcons(battery_visible=True, battery_percent=41)
        display.show(playing)
        wait = display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.assertAlmostEqual(wait, epaper.PASSIVE_INTERVAL_SECONDS - 10, delta=1)
        self.now += epaper.PASSIVE_INTERVAL_SECONDS
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])

    def test_a_ticking_time_left_is_never_drawn(self) -> None:
        display = self.display()
        playing = PlayingFrame("Chapter 1", "-1:23:45", ("Home", "Prev", "Pause", "Next"), 2)
        self.draw(display, playing)
        for minutes in range(20, 0, -1):
            self.now += 60
            display.show(replace(playing, remaining_text=f"-1:{minutes:02d}:00"))
            display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base"])

    def test_a_quiet_change_never_costs_a_flash_unless_it_has_been_an_hour(self) -> None:
        display = self.display(partials_per_full=1)
        display.status_icons = StatusIcons(battery_visible=True, battery_percent=62)
        playing = PlayingFrame("Chapter 1", "-1:23:45", ("Home", "Prev", "Pause", "Next"), 2)
        self.draw(display, playing)
        self.draw(display, replace(playing, selected_index=1))  # uses the one partial refresh
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])
        self.now += epaper.PASSIVE_INTERVAL_SECONDS + 1
        display.status_icons = StatusIcons(battery_visible=True, battery_percent=41)
        display.show(replace(playing, selected_index=1))
        wait = display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])  # no flash for a clock
        self.assertGreater(wait, 1000)
        self.now += epaper.PASSIVE_FULL_MIN_SECONDS
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "partial", "init", "base"])

    def test_a_clock_screen_saver_updates_every_minute(self) -> None:
        display = self.display(partials_per_full=3)
        saver = ScreenSaverFrame(0, mode="clock", clock_text="7:41 PM")
        self.draw(display, saver)
        self.now += 30
        display.show(replace(saver, clock_text="7:42 PM"))
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.now += 31
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "partial"])

    def test_a_picture_nobody_changed_is_refreshed_once_a_day(self) -> None:
        display = self.display(max_static_seconds=1000.0, sleep_after_seconds=10_000.0)
        self.draw(display, self.home("A"))
        self.now += 999
        self.assertIsNotNone(display.process_pending())
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.now += 2
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "init", "base"])

    def test_the_panel_sleeps_when_nothing_changes_and_wakes_with_a_full_refresh(self) -> None:
        display = self.display(sleep_after_seconds=300.0)
        self.draw(display, self.home("A"))
        self.now += 301
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "sleep"])
        self.draw(display, self.home("B"))
        self.assertEqual(self.driver.calls, ["init", "base", "sleep", "init", "base"])

    def test_a_failed_refresh_is_retried_from_scratch_after_a_pause(self) -> None:
        display = self.display(retry_seconds=5.0)
        self.draw(display, self.home("A"))
        self.driver.fail_next = ["partial"]
        display.show(self.home("B"))
        with patch("builtins.print"):
            wait = display.process_pending()
        self.assertEqual(wait, 5.0)
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.now += 2
        self.assertAlmostEqual(display.process_pending(), 3.0)
        self.assertEqual(self.driver.calls, ["init", "base"])
        self.now += 4
        display.process_pending()
        self.assertEqual(self.driver.calls, ["init", "base", "init", "base"])

    def test_shutting_down_leaves_a_powered_off_screen(self) -> None:
        display = self.display()
        self.draw(display, self.home("A"))
        self.draw(display, TwoLineFrame("Shutting down", "Please wait..."))
        display.close()
        self.assertEqual(self.driver.calls[-4:], ["init", "base", "sleep", "close"])
        self.assertEqual(self.driver.buffers[-1], pack_epaper(display.render_frame(epaper.FINAL_POWER_OFF_FRAME)))

    def test_the_last_picture_says_when_a_low_battery_was_the_reason(self) -> None:
        for shown, final in (
            (epaper.LOW_BATTERY_OFF_FRAME, epaper.FINAL_LOW_BATTERY_FRAME),
            (TwoLineFrame("Battery empty", "Shutting down..."), epaper.FINAL_BATTERY_FRAME),
            (TwoLineFrame("Shutting down", "Please wait..."), epaper.FINAL_POWER_OFF_FRAME),
        ):
            self.assertEqual(epaper.final_frame(shown), final)
        display = self.display()
        self.draw(display, epaper.LOW_BATTERY_OFF_FRAME)
        display.close()
        self.assertEqual(self.driver.buffers[-1], pack_epaper(display.render_frame(epaper.FINAL_LOW_BATTERY_FRAME)))

    def test_closing_a_player_that_is_not_shutting_down_leaves_the_last_picture(self) -> None:
        display = self.display()
        self.draw(display, self.home("A"))
        display.close()
        self.assertEqual(self.driver.calls, ["init", "base", "sleep", "close"])

    def test_brightness_is_ignored(self) -> None:
        display = self.display()
        display.set_brightness(10)
        self.assertEqual(self.driver.calls, [])

    def test_the_background_thread_draws_and_stops(self) -> None:
        display = EpaperDisplay(self.driver, partials_per_full=5)
        try:
            display.show(self.home("A"))
            self.assertTrue(display.wait_until_drawn(timeout=10))
            display.show(self.home("B"))
            self.assertTrue(display.wait_until_drawn(timeout=10))
        finally:
            display.close()
        self.assertEqual(self.driver.calls[:3], ["init", "base", "partial"])
        self.assertEqual(self.driver.calls[-1], "close")


@unittest.skipIf(Image is None, "needs Pillow")
class DrawingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch("builtins.print"):
            cls.display = EpaperDisplay(NoPanel(), start_worker=False)

    def test_every_screen_is_drawn_inside_the_picture_and_not_empty(self) -> None:
        for name, frame, icons in sample_screens():
            with self.subTest(screen=name):
                with patch("builtins.print"):
                    picture = threshold_picture(self.display.render_frame(frame, icons))
                self.assertEqual(picture.size, (PANEL_WIDTH, PANEL_HEIGHT))
                black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                self.assertGreater(len(black), 40, "the screen is blank")
                self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 3 for x, y in black), "ink touches the edge")

    def test_very_long_text_is_cut_to_fit(self) -> None:
        text = "Word " * 80
        frames = [
            HomeFrame(text, text),
            PlayingFrame(text, "-1:00:00", ("Home", "Prev", "Pause", "Next"), 0),
            TwoLineFrame(text, text),
        ]
        for frame in frames:
            with self.subTest(frame=type(frame).__name__):
                with patch("builtins.print"):
                    picture = threshold_picture(self.display.render_frame(frame, StatusIcons()))
                black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 3 for x, y in black))

    def test_wrapping_cuts_what_does_not_fit_with_an_ellipsis(self) -> None:
        font = self.display.font(20)
        lines, truncated = self.display.wrap_lines("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda " * 6, font, 120, 2)
        self.assertTrue(truncated)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("..."))
        lines, truncated = self.display.wrap_lines("Please wait...", font, 240, 2)
        self.assertFalse(truncated)
        self.assertEqual(lines, ["Please wait..."])

    def test_a_word_wider_than_the_screen_is_broken(self) -> None:
        font = self.display.font(20)
        lines, _truncated = self.display.wrap_lines("W" * 60, font, 200, 5)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(epaper.text_width(self.display.draw, line, font) <= 200 for line in lines))

    def test_the_selected_button_is_drawn_inverted(self) -> None:
        with patch("builtins.print"):
            frame = PlayingFrame("Chapter", "-1:00", ("Home", "Prev", "Pause", "Next"), 0)
            picture = threshold_picture(self.display.render_frame(frame, StatusIcons()))
        left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH + 3  # just inside the buttons' left edge, away from the labels
        step = epaper.BUTTON_HEIGHT + epaper.BUTTON_GAP
        self.assertEqual(picture.getpixel((left, 23 + epaper.BUTTON_HEIGHT // 2)), 0)  # inside the first (selected) button
        self.assertEqual(picture.getpixel((left, 23 + step + epaper.BUTTON_HEIGHT // 2)), 255)  # inside the second, not selected

    def test_the_volume_bar_fills_with_the_volume(self) -> None:
        def ink(percent: int) -> int:
            with patch("builtins.print"):
                picture = threshold_picture(self.display.render_frame(VolumeFrame(percent), StatusIcons()))
            return sum(1 for y in range(60, 84) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0)

        self.assertLess(ink(10), ink(50))
        self.assertLess(ink(50), ink(100))


class ChapterTextTest(unittest.TestCase):
    def test_the_label_says_which_chapter_of_how_many(self) -> None:
        self.assertEqual(epaper.chapter_label(3, 12), "3/12")
        self.assertEqual(epaper.chapter_label(12, 12), "12/12")

    def test_a_book_without_chapters_or_with_one_has_no_label(self) -> None:
        for number, total in ((0, 0), (1, 1), (3, 0), (0, 5), (6, 5)):
            with self.subTest(number=number, total=total):
                self.assertEqual(epaper.chapter_label(number, total), "")

    def test_a_number_the_label_already_says_is_taken_off_the_title(self) -> None:
        cases = {
            ("Chapter 7: A Day with the Beavers", 7): "A Day with the Beavers",
            ("Chapter 07 - The Mirror", 7): "The Mirror",
            ("07 - The Mirror", 7): "The Mirror",
            ("07_The_Mirror", 7): "The_Mirror",
            ("7. The Mirror", 7): "The Mirror",
            ("Track 7", 7): "",
            ("Chapter 7", 7): "",
            ("007", 7): "",
        }
        for (title, number), expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(epaper.chapter_title_without_number(title, number), expected)

    def test_a_title_is_left_alone_when_its_number_is_not_this_chapters_or_is_not_a_number_at_all(self) -> None:
        for title, number in (("Chapter 7: The Mirror", 3), ("7th Heaven", 7), ("The Mirror", 7), ("Chapter Seven", 7), ("1984", 3)):
            with self.subTest(title=title):
                self.assertEqual(epaper.chapter_title_without_number(title, number), title)


@unittest.skipIf(Image is None, "Pillow is not installed")
class HomeTextTest(unittest.TestCase):
    """The library screen writes the whole title first and then as much of the author as there is room for."""

    WIDTH = PANEL_WIDTH - 12
    FULL, WITH_SERIES = 98, 80  # the room for the text without and with the series number at the bottom

    @classmethod
    def setUpClass(cls) -> None:
        with patch("builtins.print"):
            cls.display = EpaperDisplay(NoPanel(), start_worker=False)

    def text(self, title: str, author: str, height: int = 98):
        with patch("builtins.print"):
            return self.display.home_text(title, author, self.WIDTH, height)

    def test_a_long_title_is_written_out_in_full(self) -> None:
        for title in (
            "Magic Tree House Collection: Books 25-32",
            "Magic Tree House: Magic Tree House Collection: Books 25-32",
            "The Lion, the Witch and the Wardrobe: A Story from the Chronicles of Narnia",
            "The Lord of the Rings: The Two Towers",
        ):
            for height in (self.FULL, self.WITH_SERIES):
                with self.subTest(title=title, height=height):
                    _font, lines, _author_font, _author = self.text(title, "By Mary Pope Osborne", height)
                    self.assertEqual(" ".join(lines), title)

    def test_the_author_is_written_after_the_title_when_there_is_room(self) -> None:
        font, lines, author_font, author = self.text("Miracles", "By C. S. Lewis")
        self.assertEqual((lines, author), (["Miracles"], ["By C. S. Lewis"]))
        font, lines, author_font, author = self.text("Magic Tree House: Magic Tree House Collection: Books 25-32", "By Mary Pope Osborne", self.WITH_SERIES)
        self.assertEqual(" ".join(author), "By Mary Pope Osborne")
        used = len(lines) * self.display.line_height(font) + len(author) * self.display.line_height(author_font)
        self.assertLessEqual(used, self.WITH_SERIES)

    def test_a_title_stays_large_when_it_is_short(self) -> None:
        font, _lines, _author_font, _author = self.text("Miracles", "By C. S. Lewis")
        self.assertIs(font, self.display.font(epaper.HOME_TITLE_SIZES[0]))

    def test_only_as_much_of_a_long_author_as_is_left_is_written(self) -> None:
        author = "By " + ", ".join(["Mary Pope Osborne", "Sal Murdocca", "Salvatore Murdocca", "Someone Else Entirely"] * 6)
        font, lines, author_font, written = self.text("Magic Tree House Collection: Books 25-32", author, self.WITH_SERIES)
        self.assertLessEqual(len(written), epaper.HOME_AUTHOR_MAX_LINES)
        self.assertTrue(written[-1].endswith("..."))
        self.assertTrue(author.startswith(" ".join(written)[: -3].rstrip()))
        self.assertLessEqual(len(lines) * self.display.line_height(font) + len(written) * self.display.line_height(author_font), self.WITH_SERIES)

    def test_a_title_that_fills_the_room_leaves_no_author_and_is_cut_only_as_a_last_resort(self) -> None:
        title = "The Complete Chronicles of Narnia: " + "The Magician's Nephew, The Lion, the Witch and the Wardrobe, " * 12
        font, lines, _author_font, author = self.text(title, "By C. S. Lewis")
        self.assertEqual(author, [])
        self.assertTrue(lines[-1].endswith("..."))
        self.assertLessEqual(len(lines) * self.display.line_height(font), self.FULL)
        _font, lines, _author_font, author = self.text("Wow in the World", "")  # no author: nothing is written for one
        self.assertEqual(author, [])

    def test_a_word_is_not_split_in_the_middle_when_a_smaller_size_keeps_it_whole(self) -> None:
        for title in ("Extraordinarily Unforgettable Adventures", "Incomprehensibilities and Tales"):
            with self.subTest(title=title):
                _font, lines, _author_font, _author = self.text(title, "By A. Writer")
                self.assertEqual(" ".join(lines).split(), title.split())

    def test_the_screens_draw_inside_the_picture(self) -> None:
        for frame in (
            HomeFrame("Magic Tree House: Magic Tree House Collection: Books 25-32", "Mary Pope Osborne", series_position="4/8"),
            HomeFrame("Magic Tree House Collection: Books 25-32", "Mary Pope Osborne and Sal Murdocca", series_position="4/8", section_letter="M", section_letter_fill=255),
            HomeFrame("Word " * 80, "Someone " * 20),
        ):
            with self.subTest(title=frame.title[:20]):
                with patch("builtins.print"):
                    picture = threshold_picture(self.display.render_frame(frame, StatusIcons()))
                black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                self.assertTrue(black)
                self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 2 for x, y in black))


@unittest.skipIf(Image is None, "Pillow is not installed")
class PlayingCoverTest(unittest.TestCase):
    """The playing screen with a cover, a chapter count, both or neither."""

    ACTIONS = ("Home", "Prev", "Pause", "Next")

    @classmethod
    def setUpClass(cls) -> None:
        with patch("builtins.print"):
            cls.display = EpaperDisplay(NoPanel(), start_worker=False)

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def make_cover(self, name: str, size: tuple[int, int]) -> str:
        picture = Image.new("1", size, 1)
        for x in range(size[0]):
            for y in range(size[1] // 2):
                picture.putpixel((x, y), 0)  # the top half black, so the cover is easy to find on the screen
        path = self.folder / name
        picture.save(path)
        return str(path)

    def draw(self, frame: PlayingFrame):
        with patch("builtins.print"):
            return threshold_picture(self.display.render_frame(frame, StatusIcons()))

    def black_pixels(self, picture, box: tuple[int, int, int, int]) -> int:
        left, top, right, bottom = box
        return sum(1 for y in range(top, bottom) for x in range(left, right) if picture.getpixel((x, y)) == 0)

    def test_the_cover_is_drawn_on_the_left_in_a_frame(self) -> None:
        cover = self.make_cover("tall.png", (40, 60))
        picture = self.draw(PlayingFrame("Chapter 7: The Mirror", "-1:00:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=cover))
        left = self.display.margin
        # the frame is centred between y = 4 and the bottom margin: 62 pixels tall, from y = 4 + (114 - 62) / 2 = 30
        self.assertTrue(all(picture.getpixel((left, y)) == 0 for y in range(30, 92)))
        self.assertEqual(picture.getpixel((left + 10, 36)), 0)  # the cover's black half is inside it
        self.assertEqual(picture.getpixel((left + 10, 85)), 255)  # and its white half

    def test_the_cover_may_be_as_large_as_the_covers_are_made(self) -> None:
        from playbox import cover_art

        self.assertGreaterEqual(cover_art.COVER_MAX_WIDTH, 96)  # 64 was too small to tell covers apart, and so was 88
        cover = self.make_cover("big.png", (cover_art.COVER_MAX_WIDTH, cover_art.COVER_MAX_HEIGHT))
        picture = self.draw(PlayingFrame("Chapter 7: The Mirror", "-1:00:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=cover))
        left, size = self.display.margin, (cover_art.COVER_MAX_WIDTH + 2, cover_art.COVER_MAX_HEIGHT + 2)
        top = epaper.PLAYING_COVER_TOP
        self.assertTrue(all(picture.getpixel((left, y)) == 0 for y in range(top, top + size[1])))  # the frame fits in the strip down to the bottom margin
        self.assertLessEqual(top + size[1], PANEL_HEIGHT - epaper.PLAYING_BOTTOM_MARGIN)
        text_room = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH - 6 - (left + size[0] + 8)
        self.assertGreaterEqual(text_room, 70)  # and leaves room for the text

    def test_the_buttons_are_stacked_on_the_far_right_and_the_selected_one_is_filled(self) -> None:
        column_left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH
        for selected in range(4):
            with self.subTest(selected=selected):
                picture = self.draw(PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, selected, chapter_number=7, chapter_total=17))
                tops = []
                for index in range(4):
                    middle = 23 + index * (epaper.BUTTON_HEIGHT + epaper.BUTTON_GAP) + epaper.BUTTON_HEIGHT // 2
                    tops.append(middle)
                    self.assertEqual(picture.getpixel((column_left, middle)), 0)  # every button has its left edge in the same column
                    self.assertEqual(picture.getpixel((column_left + 3, middle)), 0 if index == selected else 255)
                # nothing but the buttons is in the last stretch of the picture, and the buttons do not touch each other
                self.assertTrue(all(picture.getpixel((column_left + 20, y)) == 255 for y in (tops[0] + 10 + 2, tops[1] + 10 + 2, tops[2] + 10 + 2) if y < PANEL_HEIGHT))

    def test_the_buttons_are_the_same_with_and_without_a_cover(self) -> None:
        cover = self.make_cover("tall.png", (40, 60))
        base = PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, 1, chapter_number=7, chapter_total=17)
        column_left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH
        plain, with_cover = self.draw(base), self.draw(replace(base, cover_path=cover))
        for y in range(22, PANEL_HEIGHT):
            self.assertEqual([plain.getpixel((x, y)) for x in range(column_left, PANEL_WIDTH)], [with_cover.getpixel((x, y)) for x in range(column_left, PANEL_WIDTH)])

    def test_the_text_moves_aside_for_the_cover(self) -> None:
        cover = self.make_cover("tall.png", (40, 60))
        plain = self.draw(PlayingFrame("Chapter 7", "-1:00:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17))
        with_cover = self.draw(PlayingFrame("Chapter 7", "-1:00:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=cover))
        column_left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH
        text_area = (self.display.margin + 40 + 2, 22, column_left - 4, 118)
        self.assertGreater(self.black_pixels(with_cover, text_area), 20)  # the count is beside the cover
        self.assertEqual(self.black_pixels(with_cover, (0, 22, self.display.margin, 118)), 0)  # and nothing is left of it
        self.assertNotEqual(plain.tobytes(), with_cover.tobytes())

    def test_a_square_cover_a_wide_one_and_a_small_one_all_fit(self) -> None:
        for name, size in (("square.png", (96, 96)), ("tall.png", (75, 112)), ("wide.png", (96, 60)), ("small.png", (20, 20))):
            with self.subTest(cover=name):
                picture = self.draw(PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=self.make_cover(name, size)))
                self.assertGreater(self.black_pixels(picture, (self.display.margin, 21, self.display.margin + size[0] + 2, PANEL_HEIGHT - 3)), 0)
                black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 3 for x, y in black))

    def test_the_label_is_drawn_even_without_a_cover(self) -> None:
        plain = PlayingFrame("A Day with the Beavers", "-1:00:00", self.ACTIONS, 2)
        counted = replace(plain, chapter_number=7, chapter_total=17)
        self.assertNotEqual(self.draw(plain).tobytes(), self.draw(counted).tobytes())
        self.assertEqual(self.draw(plain).tobytes(), self.draw(replace(plain, chapter_number=1, chapter_total=1)).tobytes())  # one chapter: no label

    def test_a_cover_that_cannot_be_read_is_drawn_without_it(self) -> None:
        missing = str(self.folder / "missing.png")
        broken = self.folder / "broken.png"
        broken.write_bytes(b"not a png")
        plain = self.draw(PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17))
        for path in (missing, str(broken)):
            with self.subTest(path=path):
                frame = PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=path)
                self.assertEqual(self.draw(frame).tobytes(), plain.tobytes())

    def test_a_changed_cover_file_is_read_again(self) -> None:
        path = self.make_cover("a.png", (40, 60))
        first = self.display.cover_picture(path)
        self.assertIs(self.display.cover_picture(path), first)  # the same file is not opened for every redraw
        os.utime(path, (1, 1))
        self.make_cover("a.png", (30, 30))
        self.assertEqual(self.display.cover_picture(path).size, (30, 30))
        self.assertIsNone(self.display.cover_picture(""))

    def test_everything_still_fits_with_the_longest_titles(self) -> None:
        column_left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH
        for cover in (self.make_cover("tall.png", (75, 112)), self.make_cover("square.png", (96, 96)), ""):
            for title in ("Word " * 80, "A" * 90, "Chapter 12", "12 - " + "Heffalump " * 20):
                with self.subTest(title=title[:20], cover=bool(cover)):
                    picture = self.draw(PlayingFrame(title, "-0:41", self.ACTIONS, 3, muted=True, bluetooth_connected=True, chapter_number=12, chapter_total=20, cover_path=cover))
                    black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                    self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 3 for x, y in black))
                    self.assertEqual(self.black_pixels(picture, (column_left - 5, 4, column_left, PANEL_HEIGHT - 4)), 0, "text reaches the buttons")

    def test_a_word_is_not_split_in_the_middle_while_a_smaller_size_would_keep_it_whole(self) -> None:
        width = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH - 6 - (self.display.margin + 88 + 2 + 8)
        for text in ("The Gruffalo", "Digory and His Uncle", "Elephants Everywhere"):
            with self.subTest(text=text):
                _font, lines = self.display.fit_block(text, (24, 21, 18, 16, 14, 12), width, 90, 5, keep_words=True)
                self.assertEqual(" ".join(lines).split(), text.split())

    def test_the_time_left_is_not_drawn(self) -> None:
        for cover in ("", self.make_cover("a.png", (60, 60))):
            with self.subTest(cover=bool(cover)):
                base = PlayingFrame("Chapter 7: The Mirror", "-1:23:45", self.ACTIONS, 2, chapter_number=7, chapter_total=17, cover_path=cover)
                self.assertEqual(self.draw(base).tobytes(), self.draw(replace(base, remaining_text="-0:12")).tobytes())
                self.assertEqual(self.black_pixels(self.draw(base), (60, 0, 190, 4)), 0)  # the top strip between the corners is empty

    def test_the_muted_and_bluetooth_icons_move_to_the_top_right_on_the_playing_screen(self) -> None:
        frame = PlayingFrame("Chapter 7", "-1:00", self.ACTIONS, 2, muted=True, bluetooth_connected=True, chapter_number=7, chapter_total=17)
        picture = self.draw(frame)
        self.assertEqual(self.black_pixels(picture, (0, 0, 70, 20)), 0)  # nothing is left in the top left corner
        self.assertGreater(self.black_pixels(picture, (170, 0, PANEL_WIDTH, 18)), 30)  # both are beside the battery's place
        plain = self.draw(replace(frame, muted=False, bluetooth_connected=False))
        self.assertGreater(self.black_pixels(picture, (170, 0, PANEL_WIDTH, 18)), self.black_pixels(plain, (170, 0, PANEL_WIDTH, 18)))
        with patch("builtins.print"):
            home = threshold_picture(self.display.render_frame(HomeFrame("Miracles", "C. S. Lewis", muted=True), StatusIcons()))
        self.assertGreater(self.black_pixels(home, (0, 0, 40, 20)), 20)  # the other screens keep them at the top left

    def test_a_new_cover_or_chapter_redraws_the_screen_but_the_time_does_not(self) -> None:
        icons = StatusIcons()
        base = PlayingFrame("Chapter 1", "-1:23:45", self.ACTIONS, 2, chapter_number=1, chapter_total=5, cover_path="/a.png")
        self.assertEqual(epaper_look(base, icons).active, epaper_look(replace(base, remaining_text="-1:22:45"), icons).active)
        self.assertNotEqual(epaper_look(base, icons).active, epaper_look(replace(base, cover_path="/b.png"), icons).active)
        self.assertNotEqual(epaper_look(base, icons).active, epaper_look(replace(base, chapter_number=2), icons).active)
        self.assertNotEqual(epaper_look(base, icons).active, epaper_look(replace(base, cover_path=""), icons).active)


@unittest.skipIf(Image is None, "Pillow is not installed")
class PlayingBookTitleTest(unittest.TestCase):
    """The book's name above the chapter's position and title, on a book with chapters."""

    ACTIONS = ("Home", "Prev", "Pause", "Next")
    TEXT_LEFT, TEXT_RIGHT = 110, 188  # the column beside a 96-pixel cover

    @classmethod
    def setUpClass(cls) -> None:
        with patch("builtins.print"):
            cls.display = EpaperDisplay(NoPanel(), start_worker=False)

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        picture = Image.new("1", (96, 112), 1)
        for x in range(96):
            for y in range(56):
                picture.putpixel((x, y), 0)
        self.cover = str(Path(self.tmp.name) / "cover.png")
        picture.save(self.cover)

    def frame(self, chapter: str, book: str, number: int = 7, cover: bool = True, **extra) -> PlayingFrame:
        return PlayingFrame(chapter, "-1:00:00", self.ACTIONS, 2, chapter_number=number, chapter_total=17,
                            cover_path=self.cover if cover else "", book_title=book, **extra)

    def draw(self, frame: PlayingFrame):
        with patch("builtins.print"):
            return threshold_picture(self.display.render_frame(frame, StatusIcons()))

    def ink(self, picture, box: tuple[int, int, int, int]) -> int:
        left, top, right, bottom = box
        return sum(1 for y in range(top, bottom) for x in range(left, right) if picture.getpixel((x, y)) == 0)

    def blocks(self, book: str, title: str, rows: int = 83, width: int = 78):
        with patch("builtins.print"):
            return self.display.book_and_chapter_blocks(book, title, width, rows)

    def test_a_short_name_and_a_short_chapter_are_both_written_whole(self) -> None:
        _book_font, book, _font, chapter = self.blocks("Miracles", "Digory and His Uncle")

        self.assertEqual(book, ["Miracles"])
        self.assertEqual(" ".join(chapter), "Digory and His Uncle")

    def first_ink_row(self, picture) -> int:
        """The highest row with ink in the text column (the cover is to its left and the buttons to its right)."""
        for y in range(PANEL_HEIGHT):
            if any(picture.getpixel((x, y)) == 0 for x in range(self.TEXT_LEFT, self.TEXT_RIGHT)):
                return y
        return PANEL_HEIGHT

    def test_the_name_is_written_above_the_chapter(self) -> None:
        without = self.draw(self.frame("Chapter 2: Digory and His Uncle", ""))
        with_name = self.draw(self.frame("Chapter 2: Digory and His Uncle", "Miracles"))

        self.assertLess(self.first_ink_row(with_name), self.first_ink_row(without))  # the text now starts higher up
        self.assertGreater(self.ink(with_name, (self.TEXT_LEFT, 0, self.TEXT_RIGHT, PANEL_HEIGHT)), self.ink(without, (self.TEXT_LEFT, 0, self.TEXT_RIGHT, PANEL_HEIGHT)))

    def test_the_name_is_written_above_a_count_with_no_title_too(self) -> None:
        without = self.draw(self.frame("Chapter 3", ""))
        with_name = self.draw(self.frame("Chapter 3", "The Hobbit, or There and Back Again"))

        self.assertLess(self.first_ink_row(with_name), self.first_ink_row(without))

    def test_a_book_without_a_chapter_count_shows_no_separate_name(self) -> None:
        plain = self.draw(PlayingFrame("The Gruffalo", "-12:30", self.ACTIONS, 2, cover_path=self.cover))
        named = self.draw(PlayingFrame("The Gruffalo", "-12:30", self.ACTIONS, 2, cover_path=self.cover, book_title="Some Other Name"))

        self.assertEqual(list(plain.getdata()), list(named.getdata()))

    def test_a_chapter_that_says_the_books_name_is_not_written_twice(self) -> None:
        once = self.draw(self.frame("Miracles", ""))
        twice = self.draw(self.frame("Miracles", "Miracles"))

        self.assertEqual(list(once.getdata()), list(twice.getdata()))

    def test_a_long_name_is_cut_at_a_word_with_three_dots_not_in_the_middle_of_one(self) -> None:
        book = "The Lord of the Rings and the Two Towers and Other Very Long Stories"
        _font, lines, _chapter_font, chapter = self.blocks(book, "The Hobbit Who Lived Under the Hill for Many Years")

        self.assertTrue(lines[-1].endswith("..."))
        kept = " ".join(lines)[: -3].split()
        self.assertEqual(kept, book.split()[: len(kept)])  # whole words, from the start of the name
        self.assertTrue(chapter)

    def test_the_chapter_gives_way_after_the_name_has_been_cut_down_not_before(self) -> None:
        # The name takes the room it needs while the whole chapter title still fits next to it.
        font, lines, chapter_font, chapter = self.blocks("The Hobbit", "Riddles in the Dark")
        self.assertEqual((" ".join(lines), " ".join(chapter)), ("The Hobbit", "Riddles in the Dark"))
        # With a chapter title of nine words the name is the one that is cut.
        title = "In Which Piglet Meets a Heffalump and Nothing Is Quite Right"
        font, lines, chapter_font, chapter = self.blocks("Winnie the Pooh and the Honey Tree Adventures", title, rows=69)
        self.assertTrue(lines[-1].endswith("..."))
        used = len(lines) * self.display.line_height(font) + len(chapter) * self.display.line_height(chapter_font)
        self.assertLessEqual(used, 69)

    def test_a_hyphenated_name_wraps_at_its_hyphens(self) -> None:
        font = self.display.font(12)
        width = epaper.text_width(self.display.draw, "Winnie-the-", font) - 1  # "Winnie-the-" would just not fit
        lines, truncated = self.display.wrap_title("Winnie-the-Pooh", font, width, 4)

        self.assertEqual(lines, ["Winnie-", "the-Pooh"])
        self.assertFalse(truncated)

    def test_wrap_title_keeps_words_apart_with_a_space_and_hyphen_pieces_together(self) -> None:
        font = self.display.font(12)
        lines, truncated = self.display.wrap_title("Spider-Man: Far From Home", font, 400, 4)

        self.assertEqual(lines, ["Spider-Man: Far From Home"])
        self.assertFalse(truncated)

    def test_a_new_book_name_is_a_change_the_panel_must_draw(self) -> None:
        icons = StatusIcons()
        a = epaper_look(self.frame("Chapter 2: Tea", "Frog and Toad"), icons)
        b = epaper_look(self.frame("Chapter 2: Tea", "Miracles"), icons)

        self.assertNotEqual(a.active, b.active)

    def test_nothing_is_drawn_outside_the_text_column_or_over_the_buttons(self) -> None:
        column_left = PANEL_WIDTH - epaper.PLAYING_RIGHT_MARGIN - epaper.BUTTON_COLUMN_WIDTH
        cases = [
            ("Chapter 7: A Day with the Beavers", "The Lion, the Witch and the Wardrobe", {}),
            ("Chapter 12: In Which Piglet Meets a Heffalump and Nothing Is Quite the Same Again", "Winnie-the-Pooh: The Complete Collection of Stories", {"muted": True, "bluetooth_connected": True}),
            ("Chapter 3", "The Hobbit, or There and Back Again", {}),
            ("Chapter 7: The Hobbit Who Lived Under the Hill and Other Strange Happenings", "The Lord of the Rings: The Two Towers", {"bluetooth_connected": True}),
            ("Chapter 2: Tea", "Frog and Toad", {}),
            ("Chapter 1", "Supercalifragilisticexpialidocious Adventures", {}),
        ]
        for chapter, book, extra in cases:
            for cover in (True, False):
                with self.subTest(chapter=chapter[:24], book=book[:24], cover=cover):
                    base = self.draw(self.frame(chapter, "", cover=cover, **extra))
                    picture = self.draw(self.frame(chapter, book, cover=cover, **extra))
                    black = [(x, y) for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0]
                    self.assertTrue(all(3 <= x < PANEL_WIDTH - 3 and 1 <= y < PANEL_HEIGHT - 2 for x, y in black), "ink touches the edge")
                    for y in range(22, PANEL_HEIGHT):  # the buttons are exactly where they were
                        self.assertEqual([picture.getpixel((x, y)) for x in range(column_left, PANEL_WIDTH)], [base.getpixel((x, y)) for x in range(column_left, PANEL_WIDTH)])
                    if cover:  # and the text stays out of the strip between the cover and the buttons' column, left of x = column_left - 6
                        self.assertEqual(self.ink(picture, (column_left - 5, 22, column_left, PANEL_HEIGHT)), 0)


@unittest.skipIf(Image is None, "Pillow is not installed")
class LogoScreensTest(unittest.TestCase):
    """The boot screen is the whole playBOX logo; the shutting-down, powered-off and battery-empty screens show the cube."""

    @classmethod
    def setUpClass(cls) -> None:
        with patch("builtins.print"):
            cls.display = EpaperDisplay(NoPanel(), start_worker=False)

    def render(self, frame):
        with patch("builtins.print"):
            return threshold_picture(self.display.render_frame(frame, StatusIcons()))

    def ink(self, picture, box):
        left, top, right, bottom = box
        return sum(1 for y in range(top, bottom) for x in range(left, right) if picture.getpixel((x, y)) == 0)

    def test_the_logo_bitmaps_are_one_bit_and_fit_the_panel(self) -> None:
        for name, limit in ((epaper.BOOT_LOGO_FILE, (PANEL_WIDTH - 12, PANEL_HEIGHT - 12)), (epaper.SHUTDOWN_ICON_FILE, (110, PANEL_HEIGHT - 12))):
            with self.subTest(file=name):
                with Image.open(epaper.ASSET_DIR / name) as picture:
                    self.assertEqual(picture.mode, "1")
                    self.assertLessEqual(picture.width, limit[0])
                    self.assertLessEqual(picture.height, limit[1])
                    black = sum(1 for pixel in picture.convert("L").getdata() if pixel == 0)
                    self.assertGreater(black, 500, "the bitmap is nearly blank")

    def test_the_boot_screen_is_the_logo_centred_with_no_text(self) -> None:
        picture = self.render(epaper.SplashFrame("playBOX"))
        logo = self.display.picture(epaper.BOOT_LOGO_FILE)
        left = (PANEL_WIDTH - logo.width) // 2
        top = (PANEL_HEIGHT - logo.height) // 2
        self.assertEqual(self.ink(picture, (0, 0, PANEL_WIDTH, PANEL_HEIGHT)), self.ink(picture, (left, top, left + logo.width, top + logo.height)))
        self.assertGreater(self.ink(picture, (left, top, left + 70, top + logo.height)), 300, "the cube is on the left")
        self.assertGreater(self.ink(picture, (left + 80, top, left + logo.width, top + logo.height)), 300, "the word playBOX is on the right")

    def test_the_screen_saver_is_the_logo_over_the_wake_message(self) -> None:
        picture = self.render(epaper.ScreenSaverFrame(0))
        logo = self.display.picture(epaper.BOOT_LOGO_FILE)
        left = (PANEL_WIDTH - logo.width) // 2
        self.assertGreater(self.ink(picture, (left, 12, left + logo.width, 12 + logo.height)), 800, "the logo")
        self.assertGreater(self.ink(picture, (0, PANEL_HEIGHT - 36, PANEL_WIDTH, PANEL_HEIGHT)), 80, "Turn a knob to wake the player")
        self.assertEqual(self.ink(picture, (0, 0, PANEL_WIDTH, 12)), 0)

    def test_the_wake_message_is_whole_in_the_wide_font_of_the_raspberry_pi(self) -> None:
        from PIL import ImageFont

        try:
            scalable = ImageFont.load_default(60)
        except TypeError:
            self.skipTest("this Pillow has no scalable font of its own")
        message = "Turn a knob to wake the player"
        self.render(epaper.ScreenSaverFrame(0))
        normal = epaper.text_width(self.display.draw, message, scalable) / 60
        # DejaVu Sans Bold, the font Raspberry Pi OS has, makes the line 256 pixels wide at size 15; the panel has 250.
        wide = {size: ImageFont.load_default(size * 256 / 15 / normal) for size in range(10, 16)}
        self.assertGreater(epaper.text_width(self.display.draw, message, wide[15]), PANEL_WIDTH)
        with patch.object(self.display, "font", wide.get), patch.object(self.display, "draw_lines", wraps=self.display.draw_lines) as drawn:
            picture = self.render(epaper.ScreenSaverFrame(0))
        self.assertEqual(drawn.call_args.args[0], [message])
        edge = self.display.margin - 1
        self.assertEqual(self.ink(picture, (0, PANEL_HEIGHT - 36, edge, PANEL_HEIGHT)), 0, "cut off on the left")
        self.assertEqual(self.ink(picture, (PANEL_WIDTH - edge, PANEL_HEIGHT - 36, PANEL_WIDTH, PANEL_HEIGHT)), 0, "cut off on the right")

    def test_the_clock_is_whole_in_the_wide_font_of_the_raspberry_pi(self) -> None:
        from PIL import ImageFont

        try:
            scalable = ImageFont.load_default(60)
        except TypeError:
            self.skipTest("this Pillow has no scalable font of its own")
        self.render(epaper.ScreenSaverFrame(0))
        for clock in ("7:42 PM", "10:42 PM", "12:00 AM"):
            with self.subTest(clock=clock):
                normal = epaper.text_width(self.display.draw, clock, scalable) / 60
                wide = lambda size: ImageFont.load_default(size * 5.4 / normal)  # noqa: E731  about DejaVu Sans Bold's "10:42 PM"
                self.assertGreater(epaper.text_width(self.display.draw, clock, wide(56)), PANEL_WIDTH)
                with patch.object(self.display, "font", wide), patch.object(epaper, "fit_text", wraps=epaper.fit_text) as fitted:
                    self.render(epaper.ScreenSaverFrame(0, mode="clock", clock_text=clock))
                _draw, text, font, room = fitted.call_args.args
                self.assertEqual(text, clock)
                self.assertLessEqual(epaper.text_width(self.display.draw, clock, font), room, "it would be cut short with '...'")

    def test_the_shutdown_screens_have_the_cube_on_the_left_and_the_words_beside_it(self) -> None:
        icon = self.display.picture(epaper.SHUTDOWN_ICON_FILE)
        cube_right = self.display.margin + 4 + icon.width
        for frame in (
            TwoLineFrame("Shutting down", "Please wait..."),
            TwoLineFrame("Battery empty", "Shutting down..."),
            epaper.FINAL_POWER_OFF_FRAME,
            epaper.FINAL_BATTERY_FRAME,
            epaper.LOW_BATTERY_OFF_FRAME,
            epaper.FINAL_LOW_BATTERY_FRAME,
        ):
            with self.subTest(frame=frame.top):
                picture = self.render(frame)
                self.assertGreater(self.ink(picture, (0, 0, cube_right, PANEL_HEIGHT)), 1500, "the cube")
                self.assertGreater(self.ink(picture, (cube_right + 6, 0, PANEL_WIDTH, PANEL_HEIGHT)), 150, "the words")

    def test_other_two_line_screens_do_not_get_the_cube(self) -> None:
        picture = self.render(TwoLineFrame("Grabbing that book", "from the shelf..."))
        self.assertLess(self.ink(picture, (0, 20, 60, PANEL_HEIGHT - 6)), 400)

    def test_a_missing_logo_file_falls_back_to_text(self) -> None:
        # (the screen saver is covered too)
        with patch.object(epaper, "ASSET_DIR", epaper.ASSET_DIR / "no-such-folder"):
            with patch("builtins.print"):
                display = EpaperDisplay(NoPanel(), start_worker=False)
                splash = threshold_picture(display.render_frame(epaper.SplashFrame("playBOX"), StatusIcons()))
                shutdown = threshold_picture(display.render_frame(epaper.FINAL_POWER_OFF_FRAME, StatusIcons()))
                saver = threshold_picture(display.render_frame(epaper.ScreenSaverFrame(0), StatusIcons()))
        for picture in (splash, shutdown, saver):
            self.assertGreater(sum(1 for y in range(PANEL_HEIGHT) for x in range(PANEL_WIDTH) if picture.getpixel((x, y)) == 0), 100)

    def test_the_shutdown_screens_still_count_as_shutdown_frames(self) -> None:
        self.assertTrue(epaper.is_shutdown_frame(TwoLineFrame("Shutting down", "Please wait...")))
        self.assertTrue(epaper.is_shutdown_frame(TwoLineFrame("Battery empty", "Shutting down...")))


class ServiceWiringTest(unittest.TestCase):
    def args(self, **overrides) -> argparse.Namespace:
        values = dict(spi_bus=0, spi_device=0, dc_pin=24, reset_pin=25, busy_pin=23, speed=None, epaper_rotation=0, epaper_partials_per_full=5)
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_create_display_builds_the_e_paper_with_its_pins(self) -> None:
        from playbox import display_service

        with patch.object(display_service, "EpaperDisplay") as epaper_display, patch("builtins.print"):
            display_service.create_display(self.args(busy_pin=27, epaper_rotation=180, speed=1_000_000))

        epaper_display.assert_called_once_with(
            spi_bus=0, spi_device=0, dc_pin=24, reset_pin=25, busy_pin=27, max_speed_hz=1_000_000, rotation=180, partials_per_full=5
        )

    def test_the_old_boot_splash_options_in_an_installed_service_file_are_still_accepted(self) -> None:
        from playbox import display_service

        # Players installed before the boot splash was removed start the service with this option, empty.
        args = display_service.build_parser().parse_args(["--boot-splash-handoff-path="])
        self.assertEqual(args.boot_splash_handoff_path, "")
        self.assertEqual(display_service.build_parser().parse_args([]).busy_pin, epaper.DEFAULT_BUSY_PIN)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            display_service.build_parser().parse_args(["--display", "oled"])

    def test_the_service_draws_upside_down_unless_told_otherwise(self) -> None:
        from playbox import display_service, display_test

        self.assertEqual(epaper.DEFAULT_ROTATION, 180)
        self.assertEqual(display_service.build_parser().parse_args([]).epaper_rotation, 180)
        self.assertEqual(display_service.build_parser().parse_args(["--epaper-rotation", "0"]).epaper_rotation, 0)
        with patch.object(display_test, "run_epaper_test") as run_test, patch("sys.argv", ["display_test"]):
            display_test.main()
        self.assertEqual(run_test.call_args.args[0].epaper_rotation, 180)

    def test_the_hardware_test_tool_loads(self) -> None:
        from playbox import display_test

        self.assertTrue(callable(display_test.main))


class StubGpio:
    """Stands in for gpiozero and spidev so the driver can build its own pins, as it does on the Pi."""

    def __init__(self) -> None:
        self.levels: dict[int, int] = {}  # what the panel drives onto an input pin (1 = high); a missing pin is a loose wire
        self.inputs: list = []
        self.outputs: list = []
        stub = self

        class DigitalInputDevice:
            def __init__(self, pin, pull_up=False):
                self.pin, self.pull_up, self.closed = pin, pull_up, False
                stub.inputs.append(self)

            @property
            def value(self) -> int:
                # a loose wire floats to whatever the Pi's own resistor pulls it to
                hardware = stub.levels.get(self.pin, 1 if self.pull_up else 0)
                # gpiozero reads a pulled-up input as active (1) while the pin is LOW
                return int(hardware == 0) if self.pull_up else int(hardware == 1)

            def close(self) -> None:
                self.closed = True

        class OutputDevice:
            def __init__(self, pin, initial_value=False):
                self.pin, self.state = pin, int(initial_value)
                stub.outputs.append(self)

            def on(self) -> None:
                self.state = 1

            def off(self) -> None:
                self.state = 0

            def close(self) -> None:
                pass

        class SpiDev:
            def __init__(self):
                self.opened = None
                self.max_speed_hz = 0
                self.mode = None

            def open(self, bus, device) -> None:
                self.opened = (bus, device)

            def writebytes2(self, data) -> None:
                pass

            def close(self) -> None:
                pass

        self.gpiozero = type(sys)("gpiozero")
        self.gpiozero.DigitalInputDevice = DigitalInputDevice
        self.gpiozero.OutputDevice = OutputDevice
        self.spidev = type(sys)("spidev")
        self.spidev.SpiDev = SpiDev

    def patched(self):
        return patch.dict(sys.modules, {"gpiozero": self.gpiozero, "spidev": self.spidev})


class RealPinsTest(unittest.TestCase):
    """The driver's own pins, built the way they are on the Pi (against stand-ins for gpiozero and spidev)."""

    def make(self, stub: StubGpio, **options) -> tuple[Epd2in13V4, list[float]]:
        now = [0.0]
        sleeps: list[float] = []

        def sleeper(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        with stub.patched():
            driver = Epd2in13V4(sleeper=sleeper, monotonic=lambda: now[0], **options)
        return driver, sleeps

    def test_the_spi_bus_is_opened_in_mode_0_at_the_requested_speed(self) -> None:
        stub = StubGpio()
        driver, _ = self.make(stub, spi_bus=0, spi_device=0, max_speed_hz=1_500_000)

        self.assertEqual(driver.spi.opened, (0, 0))
        self.assertEqual(driver.spi.mode, 0)
        self.assertEqual(driver.spi.max_speed_hz, 1_500_000)

    def test_busy_is_read_with_the_pull_up_on(self) -> None:
        stub = StubGpio()
        self.make(stub, busy_pin=23)

        busy = [device for device in stub.inputs if device.pin == 23]
        self.assertEqual(len(busy), 1)
        self.assertTrue(busy[0].pull_up)

    def test_busy_high_means_the_panel_is_working_and_low_means_it_is_idle(self) -> None:
        stub = StubGpio()
        driver, _ = self.make(stub)

        stub.levels[23] = 1
        self.assertTrue(driver.busy.value)
        stub.levels[23] = 0
        self.assertFalse(driver.busy.value)

    def test_waiting_ends_when_the_panel_drives_busy_low(self) -> None:
        stub = StubGpio()
        stub.levels[23] = 0
        driver, sleeps = self.make(stub)

        driver._wait_busy()

        self.assertEqual(sleeps, [])

    def test_waiting_follows_the_panel_while_it_is_busy(self) -> None:
        stub = StubGpio()
        stub.levels[23] = 1
        now = [0.0]
        sleeps: list[float] = []

        def sleeper(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds
            if len(sleeps) == 5:
                stub.levels[23] = 0  # the refresh is over

        with stub.patched():
            driver = Epd2in13V4(sleeper=sleeper, monotonic=lambda: now[0])
        driver._wait_busy()

        self.assertEqual(len(sleeps), 5)

    def test_a_loose_busy_wire_stops_with_an_error_that_names_the_pin(self) -> None:
        stub = StubGpio()  # nothing drives GPIO23: it floats up to the pull-up
        driver, sleeps = self.make(stub, busy_pin=23, busy_timeout_seconds=2.0)

        with self.assertRaises(EpaperError) as caught:
            driver._wait_busy()

        self.assertIn("GPIO23", str(caught.exception))
        self.assertGreaterEqual(sum(sleeps), 2.0)

    def test_closing_the_driver_closes_the_busy_line(self) -> None:
        stub = StubGpio()
        driver, _ = self.make(stub)

        driver.close()

        self.assertTrue(all(device.closed for device in stub.inputs))


try:
    from test_loop_performance import LoopCase  # when run with "unittest discover -s tests"
except ImportError:  # pragma: no cover
    from tests.test_loop_performance import LoopCase


class ImmediateEpaper(EpaperDisplay):
    """An e-paper display whose refreshes happen at once, so a loop on a virtual clock sees what the thread would do."""

    def show(self, frame) -> None:
        super().show(frame)
        self.process_pending()


@unittest.skipIf(Image is None, "needs Pillow")
class ServiceLoopOnEpaperTest(LoopCase):
    """The player's real loop, driving the e-paper for ten minutes of virtual time."""

    run_seconds = 700.0

    def setUp(self) -> None:
        super().setUp()
        self.driver = FakeDriver()
        with patch("builtins.print"):
            self.display = ImmediateEpaper(self.driver, start_worker=False, clock=self.clock.monotonic)

    def refreshes(self) -> int:
        return self.driver.calls.count("base") + self.driver.calls.count("partial")

    def test_an_idle_player_refreshes_the_screen_only_a_handful_of_times_in_ten_minutes(self) -> None:
        with patch("builtins.print"):
            self.run_loop()

        self.assertGreaterEqual(self.refreshes(), 1)
        self.assertLessEqual(self.refreshes(), 4, self.driver.calls)  # a loop that redraws every pass would redraw about 5000 times
        self.assertEqual(self.driver.calls[:2], ["init", "base"])

    def test_the_panel_is_put_to_sleep_once_the_screen_stands_still(self) -> None:
        with patch("builtins.print"):
            self.run_loop()

        self.assertIn("sleep", self.driver.calls)

    def test_the_screen_saver_is_one_refresh_and_stands_still(self) -> None:
        with patch("builtins.print"):
            self.run_loop(screen_saver_idle_seconds=100.0)

        refreshes_with_saver = self.refreshes()
        self.assertLessEqual(refreshes_with_saver, 4, self.driver.calls)
        self.assertNotIn("close", self.driver.calls[:-1])


if __name__ == "__main__":
    unittest.main()
