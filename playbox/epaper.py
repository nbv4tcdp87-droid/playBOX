"""The player's display when it is a Waveshare 2.13 inch e-Paper HAT (V4): 250 x 122 pixels, black and white.

The player's frames (rotary_ui.py) are drawn here for a screen that behaves quite differently from an ordinary display:

* it keeps its picture with no power, shows nothing it is not told to, and has no brightness;
* a change takes 0.3 s (partial refresh) or about 2 s with a flash (full refresh), so nothing animates: titles are
  wrapped instead of scrolled, the screen saver stands still, and countdowns and clocks change only now and then;
* after several partial refreshes the panel needs a full one to clear the ghosts (Waveshare: after about 5), and it
  should not be left in its active state for long, so it is put to sleep when nothing changes.

`Epd2in13V4` is the controller, written from Waveshare's published driver (epd2in13_V4.py, MIT licence) and kept
free of the player: it can be tried alone with `python3 -m playbox.display_test`.
`EpaperDisplay` draws frames and decides when each refresh happens; it never blocks the caller (a thread does the
slow work), so the service loop keeps reading the knobs.
"""
from __future__ import annotations

import os
import re
import threading
import time
import traceback
from dataclasses import dataclass, replace
from typing import Callable, NamedTuple

from .logo_assets import ASSET_DIR, BOOT_LOGO_FILE, SHUTDOWN_ICON_FILE
from .appliance_io import (
    BATTERY_ICON_WIDTH,
    OFFLINE_ICON_WIDTH,
    STATUS_ICON_GAP,
    StatusIcons,
    fit_text,
    load_font,
    display_safe_text,
    text_bbox,
    text_width,
)
from .rotary_ui import (
    BluetoothDevicesFrame,
    DisplayFrame,
    HomeFrame,
    PlayingFrame,
    MenuFrame,
    PasswordFrame,
    ResumeChoiceFrame,
    ScreenSaverFrame,
    SleepConfirmFrame,
    SplashFrame,
    StartupResumeFrame,
    TwoLineFrame,
    VolumeFrame,
    WifiSetupFrame,
)

# The picture as the player draws it (landscape) and the controller's own layout (portrait, 122 wide, 250 tall).
PANEL_WIDTH = 250
PANEL_HEIGHT = 122
NATIVE_WIDTH = 122
NATIVE_HEIGHT = 250
ROW_BYTES = 16  # 122 pixels padded to 128 bits
BUFFER_BYTES = ROW_BYTES * NATIVE_HEIGHT

# Wiring (BCM numbers).
DEFAULT_DC_PIN = 24
DEFAULT_RESET_PIN = 25
DEFAULT_BUSY_PIN = 23
DEFAULT_SPEED_HZ = 2_000_000
# The playBOX case holds the panel half a turn from the HAT's own way up (Pi turned 180 degrees, display above it), so
# the service and the test command draw upside down by default; `--epaper-rotation 0` draws it the HAT's way up.
DEFAULT_ROTATION = 180
BUSY_TIMEOUT_SECONDS = 15.0

# When refreshes happen.
DEFAULT_PARTIALS_PER_FULL = 5  # Waveshare: a full refresh after about 5 partial ones
FULL_MIN_INTERVAL_SECONDS = 180.0  # Waveshare: refresh no more often than every 3 minutes; the flashing kind waits for this
PARTIAL_RUN_LIMIT_FACTOR = 6  # ...unless partials_per_full times this many quick refreshes have piled up: then it flashes anyway
PASSIVE_INTERVAL_SECONDS = 300.0  # a changed remaining time or battery level is drawn at most this often
CLOCK_INTERVAL_SECONDS = 60.0
PASSIVE_FULL_MIN_SECONDS = 3600.0  # a quiet update may cost a full refresh (a flash) at most this often
DEFAULT_MAX_STATIC_SECONDS = 12 * 3600.0  # Waveshare: refresh at least once a day, even if nothing changed
DEFAULT_SLEEP_AFTER_SECONDS = 300.0  # then the controller is put to sleep until the next change
RETRY_SECONDS = 5.0

# The playBOX logo, as 1-bit pictures made from the black versions of the brand's SVGs (the panel has no grey, so the
# one-colour artwork is the right one). Boot shows the whole logo; the shutdown screens show the cube beside the words,
# because the panel keeps what it last showed after the power is gone and "Powered off" is the cue that it is safe to unplug.
ICON_MESSAGE_TITLES = frozenset({"Shutting down", "Powered off", "Battery empty"})

OPTION_GAP = 4  # between the buttons of a row

# The library screen: the title in the largest of these sizes at which all of it fits, then as much of the author as is left.
HOME_TITLE_SIZES = (30, 26, 22, 19, 16, 14)
HOME_AUTHOR_SIZES = (16, 13)
HOME_AUTHOR_MAX_LINES = 2
HOME_AUTHOR_TITLE_MIN = 16  # the title is made smaller to make room for the author only down to this size

# The playing screen: the four buttons stacked down the right side.
BUTTON_COLUMN_WIDTH = 52
BUTTON_HEIGHT = 21
BUTTON_GAP = 3
PLAYING_TOP = 22  # the buttons start under the battery icon
PLAYING_COVER_TOP = 4  # the cover and the chapter text may use the strip above that: nothing is written there but the icons
PLAYING_ICON_CLEARANCE = 18  # ...except that the chapter text starts under the muted and Bluetooth icons when they are shown
PLAYING_BOTTOM_MARGIN = 4
# The book's name above the chapter: sizes tried from the largest, how many lines it may take, and the gap (with a hairline in
# it) between it and the chapter's position. The chapter keeps its place: the name gives way first, at the smallest size
# and cut short, before the chapter's title does.
BOOK_TITLE_SIZES = (15, 14, 13, 12)
BOOK_TITLE_SIZES_NUMBER_ONLY = (17, 15, 14, 13, 12)  # nothing but "3/12" under it: more room
BOOK_TITLE_MAX_LINES = 4
BOOK_TITLE_GAP = 7
BOOK_RULE_LENGTH = 40
CHAPTER_TITLE_SIZES = (17, 15, 14, 13, 12)
PLAYING_RIGHT_MARGIN = 4

FINAL_POWER_OFF_FRAME = TwoLineFrame("Powered off","To start it again, unplug the power and plug it back in")
FINAL_BATTERY_FRAME = TwoLineFrame("Battery empty", "Charge it, then switch the player on")
# Turned off after a while without playing, because the battery is low: the picture that stays says why.
LOW_BATTERY_OFF_FRAME = TwoLineFrame("Shutting down", "The battery is low")
FINAL_LOW_BATTERY_FRAME = TwoLineFrame("Powered off", "The battery is low. Charge it, then switch the player on")


class EpaperError(RuntimeError):
    pass


class BusyLine:
    """The panel's BUSY output as the driver wants it: `value` is true while the line is high, which means it is working.

    The Pi's pull-up is switched on for this pin. The panel drives the line either way, but a BUSY wire that has come
    loose then reads high ("busy") and the driver stops with an error that names the pin; with a pull-down a loose wire
    would look like an idle panel, and pictures would be sent while it was still working. The pin is only read, so it is
    a plain kernel input (gpio_edges.LevelInput) and not a gpiozero device, whose edge detection keeps lgpio polling
    about 1,800 times a second for as long as it exists.
    """

    def __init__(self, pin: int) -> None:
        from .gpio_edges import open_level_input

        self._input = open_level_input(pin, pull_up=True)

    @property
    def value(self) -> bool:
        return bool(self._input.level)

    def close(self) -> None:
        self._input.close()


class Epd2in13V4:
    """The controller (SSD1680 class) on Waveshare's 2.13 inch e-Paper HAT (V4), over 4-wire SPI.

    Every refresh starts with `init()` (a full refresh) or goes straight to `show_partial()`; Waveshare's flow is
    kept exactly: a full refresh that loads the picture as the base for the partial ones, partial refreshes after it,
    and `init()` again whenever a full refresh is wanted or the controller has been asleep.
    """

    width = NATIVE_WIDTH
    height = NATIVE_HEIGHT

    def __init__(
        self,
        spi_bus: int = 0,
        spi_device: int = 0,
        dc_pin: int = DEFAULT_DC_PIN,
        reset_pin: int = DEFAULT_RESET_PIN,
        busy_pin: int = DEFAULT_BUSY_PIN,
        max_speed_hz: int = DEFAULT_SPEED_HZ,
        *,
        spi=None,
        dc=None,
        reset=None,
        busy=None,
        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        busy_timeout_seconds: float = BUSY_TIMEOUT_SECONDS,
    ) -> None:
        self._sleep = sleeper
        self._monotonic = monotonic
        self.busy_timeout_seconds = busy_timeout_seconds
        self.busy_pin = busy_pin
        if spi is None or dc is None or reset is None or busy is None:
            from gpiozero import OutputDevice
            import spidev

            dc = dc or OutputDevice(dc_pin, initial_value=False)
            reset = reset or OutputDevice(reset_pin, initial_value=True)
            busy = busy or BusyLine(busy_pin)
            if spi is None:
                spi = spidev.SpiDev()
                spi.open(spi_bus, spi_device)
                spi.max_speed_hz = max_speed_hz
                spi.mode = 0
        self.spi = spi
        self.dc = dc
        self.reset = reset
        self.busy = busy

    # ---- the wires -------------------------------------------------------------------------------------------------
    def _write(self, values) -> None:
        writer = getattr(self.spi, "writebytes2", None)
        if writer is not None:
            writer(values)
            return
        for start in range(0, len(values), 4096):
            self.spi.writebytes(list(values[start : start + 4096]))

    def _command(self, code: int, *data: int) -> None:
        self.dc.off()
        self._write(bytes([code]))
        if data:
            self.dc.on()
            self._write(bytes(data))

    def _data(self, values: bytes) -> None:
        self.dc.on()
        self._write(values)

    def _wait_busy(self) -> None:
        """BUSY is high while the controller works; nothing may be sent until it goes low."""
        deadline = self._monotonic() + self.busy_timeout_seconds
        while self.busy.value:
            if self._monotonic() >= deadline:
                raise EpaperError(
                    f"the e-paper BUSY line (GPIO{self.busy_pin}) stayed high for {self.busy_timeout_seconds:.0f} s: "
                    "check the wiring, the 3.3 V supply and that SPI is enabled"
                )
            self._sleep(0.01)

    def _pulse_reset(self, low_seconds: float, settle_seconds: float) -> None:
        self.reset.on()
        self._sleep(settle_seconds)
        self.reset.off()
        self._sleep(low_seconds)
        self.reset.on()
        self._sleep(settle_seconds)

    # ---- commands --------------------------------------------------------------------------------------------------
    def _set_window_and_cursor(self) -> None:
        self._command(0x44, 0x00, (self.width - 1) >> 3)  # RAM x start / end, in bytes
        self._command(0x45, 0x00, 0x00, (self.height - 1) & 0xFF, (self.height - 1) >> 8)  # RAM y start / end
        self._command(0x4E, 0x00)  # RAM x counter
        self._command(0x4F, 0x00, 0x00)  # RAM y counter

    def init(self) -> None:
        """Hardware reset and the full set-up (Waveshare's init())."""
        self._pulse_reset(low_seconds=0.002, settle_seconds=0.02)
        self._wait_busy()
        self._command(0x12)  # software reset
        self._wait_busy()
        self._command(0x01, 0xF9, 0x00, 0x00)  # driver output control: 250 gate lines
        self._command(0x11, 0x03)  # data entry mode: x and y increase
        self._set_window_and_cursor()
        self._command(0x3C, 0x05)  # border waveform
        self._command(0x21, 0x00, 0x80)  # display update control 1
        self._command(0x18, 0x80)  # the built-in temperature sensor
        self._wait_busy()

    def _update(self, sequence: int) -> None:
        self._command(0x22, sequence)  # display update control 2
        self._command(0x20)  # activate
        self._wait_busy()

    def show_base(self, buffer: bytes) -> None:
        """A full refresh that also loads the picture as the base the partial refreshes work from."""
        self._check(buffer)
        self._command(0x24)
        self._data(buffer)
        self._command(0x26)
        self._data(buffer)
        self._update(0xF7)

    def show_partial(self, buffer: bytes) -> None:
        """A partial refresh: about 0.3 s and no flash."""
        self._check(buffer)
        self._pulse_reset(low_seconds=0.001, settle_seconds=0.0)
        self._sleep(0.01)
        self._wait_busy()
        self._command(0x3C, 0x80)  # border waveform for partial refreshes
        self._command(0x01, 0xF9, 0x00, 0x00)
        self._command(0x11, 0x03)
        self._set_window_and_cursor()
        self._command(0x24)
        self._data(buffer)
        self._update(0xFF)

    def sleep(self) -> None:
        """Deep sleep: the picture stays, and nothing is sent again until init()."""
        self._command(0x10, 0x01)

    def close(self) -> None:
        for device in (self.spi, self.dc, self.reset, self.busy):
            try:
                device.close()
            except Exception:
                pass

    @staticmethod
    def _check(buffer: bytes) -> None:
        if len(buffer) != BUFFER_BYTES:
            raise ValueError(f"an e-paper picture is {BUFFER_BYTES} bytes, not {len(buffer)}")


def threshold_picture(image, black_below: int = 170):
    """A grey picture as pure black and white. The threshold is a little high so thin strokes come out bold."""
    return image.convert("L").point(lambda value: 0 if value < black_below else 255)


def pack_epaper(image, rotation: int = 0) -> bytes:
    """The 250 x 122 picture in the controller's layout: turned a quarter, 16 bytes per row, 1 = white, MSB first.

    `rotation` 180 turns the picture upside down first (for a panel mounted the other way up).
    """
    if image.size != (PANEL_WIDTH, PANEL_HEIGHT):
        raise ValueError(f"an e-paper picture is {PANEL_WIDTH} x {PANEL_HEIGHT}, not {image.size[0]} x {image.size[1]}")
    if rotation not in (0, 180):
        raise ValueError("the rotation is 0 or 180")
    picture = threshold_picture(image).convert("1")
    if rotation == 180:
        picture = picture.rotate(180)
    return picture.rotate(90, expand=True).tobytes()


# ---- what counts as a change ---------------------------------------------------------------------------------------
class Look(NamedTuple):
    """What a frame looks like on this display: the part that changes the picture for good (`active`), and the part that
    only keeps a clock or a counter up to date (`passive`), which is drawn when it is cheap to do so."""

    active: object
    passive: object
    passive_interval: float = PASSIVE_INTERVAL_SECONDS
    passive_full_min: float = PASSIVE_FULL_MIN_SECONDS


# A chapter title that starts with the chapter's own number: "Chapter 7: The Mirror", "07 - The Mirror", "Track 7".
LEADING_CHAPTER_NUMBER = re.compile(r"^\s*(?:chapter|chap\.?|ch\.?|track|part)?\s*0*(\d+)\s*(?:[:.\-\u2013\u2014)_]+\s*|\s+|$)", re.IGNORECASE)


def chapter_label(number: int, total: int) -> str:
    """'3/12', or '' for a book that is not split into chapters."""
    return f"{number}/{total}" if total > 1 and 1 <= number <= total else ""


def chapter_title_without_number(title: str, number: int) -> str:
    """The title without a leading 'Chapter 3' or '03 -' that says what the '3/12' label already says ('' when nothing else is left)."""
    match = LEADING_CHAPTER_NUMBER.match(title)
    if match and int(match.group(1)) == number:
        return title[match.end() :].strip(" _-\u2013\u2014:.")
    return title.strip()


def epaper_look(frame: DisplayFrame, icons: StatusIcons) -> Look:
    """The frame as this display sees it: scroll positions, fades, animations and countdown seconds are not drawn."""
    battery = None if icons.battery_percent is None else icons.battery_percent // 10
    icon_look = (icons.battery_visible, icons.offline, icons.plugged_in)
    if isinstance(frame, PlayingFrame):
        return Look((replace(frame, remaining_text="", title_scroll_px=0), icon_look), (battery,))  # the time left is not drawn
    if isinstance(frame, HomeFrame):
        shown = frame.section_letter and frame.section_letter_fill > 0
        active = replace(frame, title_scroll_px=0, title_scrolling=False, section_letter_fill=255 if shown else 0)
        return Look((active, icon_look), (battery,))
    if isinstance(frame, ScreenSaverFrame):
        if frame.mode == "clock":
            return Look(("clock",), (frame.clock_text,), CLOCK_INTERVAL_SECONDS, 0.0)
        return Look(("screen saver",), ())
    if isinstance(frame, SplashFrame):
        return Look((frame,), ())
    if isinstance(frame, SleepConfirmFrame):
        return Look((replace(frame, countdown_seconds=0), icon_look), (battery,))
    if isinstance(frame, TwoLineFrame):
        # "Scanning." / "Scanning.." / "Scanning...": the dots are an animation
        return Look((replace(frame, top=frame.top.rstrip("."), bottom=frame.bottom.rstrip(".")), icon_look), (battery,))
    return Look((frame, icon_look), (battery,))


def is_shutdown_frame(frame: object) -> bool:
    return isinstance(frame, TwoLineFrame) and frame.top in ("Shutting down", "Battery empty")


def final_frame(shutdown_frame: TwoLineFrame) -> TwoLineFrame:
    """What the panel goes on showing once the power is off."""
    if shutdown_frame.top == "Battery empty":
        return FINAL_BATTERY_FRAME
    return FINAL_LOW_BATTERY_FRAME if shutdown_frame == LOW_BATTERY_OFF_FRAME else FINAL_POWER_OFF_FRAME


@dataclass
class _Wanted:
    frame: DisplayFrame
    icons: StatusIcons
    look: Look


# ---- the display ---------------------------------------------------------------------------------------------------
class EpaperDisplay:
    """Draws the player's frames on the e-paper and decides when to refresh."""

    width = PANEL_WIDTH
    height = PANEL_HEIGHT
    margin = 6
    status_icons = StatusIcons()

    def __init__(
        self,
        driver: Epd2in13V4 | None = None,
        *,
        rotation: int = 0,
        partials_per_full: int = DEFAULT_PARTIALS_PER_FULL,
        full_min_interval_seconds: float = FULL_MIN_INTERVAL_SECONDS,
        max_static_seconds: float = DEFAULT_MAX_STATIC_SECONDS,
        sleep_after_seconds: float = DEFAULT_SLEEP_AFTER_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        start_worker: bool = True,
        **driver_options,
    ) -> None:
        from PIL import Image, ImageDraw, ImageFont

        if rotation not in (0, 180):
            raise ValueError("the rotation is 0 or 180")
        self.driver = driver if driver is not None else Epd2in13V4(**driver_options)
        self.rotation = rotation
        self.partials_per_full = max(0, int(partials_per_full))
        self.full_min_interval = max(0.0, float(full_min_interval_seconds))
        self.max_static_seconds = max_static_seconds
        self.sleep_after_seconds = sleep_after_seconds
        self.retry_seconds = retry_seconds
        self._clock = clock
        self._image_module = Image
        self.image = Image.new("L", (self.width, self.height), 255)
        self.draw = ImageDraw.Draw(self.image)
        self._font_module = ImageFont
        self._fonts: dict[int, object] = {}
        self._pictures: dict[str, object | None] = {}
        self._cover: tuple[tuple[str, int], object | None] | None = None

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._wanted: _Wanted | None = None
        self._shown: Look | None = None
        self._shown_icons: StatusIcons | None = None
        self._draw_icons = StatusIcons()  # the icons of the picture being drawn (only the drawing thread touches it)
        self._asleep = True  # not set up yet: the first refresh is a full one
        self._partials_since_full = 0
        self._last_refresh_at: float | None = None
        self._last_full_at: float | None = None
        self._failures = 0
        self._retry_at = 0.0
        self._stopping = False
        self._closed = False
        self._thread: threading.Thread | None = None
        if start_worker:
            self._thread = threading.Thread(target=self._run, name="epaper", daemon=True)
            self._thread.start()

    # ---- the interface the service uses ---------------------------------------------------------------------------
    def show(self, frame: DisplayFrame) -> None:
        icons = self.status_icons
        look = epaper_look(frame, icons)
        with self._lock:
            if self._wanted is not None and self._wanted.look == look:
                return
            self._wanted = _Wanted(frame, icons, look)
        self._wake.set()

    def set_brightness(self, percent: int) -> None:
        """An e-paper has no light to dim."""

    def wait_until_drawn(self, timeout: float = 30.0) -> bool:
        """Wait until the latest frame is on the panel (for test tools; the service never waits). False on timeout."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                wanted, shown = self._wanted, self._shown
            if wanted is None or (shown is not None and shown == wanted.look):
                return True
            time.sleep(0.05)
        return False

    def set_status(self, icons: StatusIcons) -> None:
        self.status_icons = icons

    def close(self) -> None:
        """Finish the refresh in progress, leave a last picture if the player is shutting down, and put the panel to sleep."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stopping = True
            wanted = self._wanted
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=BUSY_TIMEOUT_SECONDS + 10.0)
        try:
            if wanted is not None and is_shutdown_frame(wanted.frame):
                self._refresh(final_frame(wanted.frame), StatusIcons(), full=True)
            if not self._asleep:
                self.driver.sleep()
                self._asleep = True
        except Exception:
            print("The e-paper could not be put to sleep:")
            traceback.print_exc()
        finally:
            self.driver.close()

    # ---- when to refresh ------------------------------------------------------------------------------------------
    def process_pending(self) -> float | None:
        """Do whatever is due now. Returns how long to wait before looking again, or None to wait for a new frame."""
        now = self._clock()
        with self._lock:
            wanted = self._wanted
            stopping = self._stopping
        if stopping:
            return None
        if now < self._retry_at:
            return self._retry_at - now
        if wanted is None:
            return self._idle(now)
        action, wait = self._decide(wanted, now)
        if action == "none":
            idle = self._idle(now)
            return wait if idle is None else idle if wait is None else min(wait, idle)
        try:
            self._refresh(wanted.frame, wanted.icons, full=action == "full")
        except Exception:
            self._failures += 1
            self._asleep = True  # whatever state it is in, set it up again next time
            delay = min(60.0, self.retry_seconds * 2 ** min(self._failures - 1, 4))
            self._retry_at = self._clock() + delay
            print(f"The e-paper refresh failed (try {self._failures}); trying again in {delay:.0f} s:")
            traceback.print_exc()
            return delay
        self._failures = 0
        return self._idle(self._clock())

    def _decide(self, wanted: _Wanted, now: float) -> tuple[str, float | None]:
        """What to do about the wanted picture: ("full" | "partial", None) now, or ("none", seconds to look again | None)."""
        shown = self._shown
        if shown is None or self._last_full_at is None:
            return "full", None  # nothing has been drawn yet
        active_changed = wanted.look.active != shown.active
        passive_changed = wanted.look.passive != shown.passive
        if not active_changed and not passive_changed:
            until_daily = self._last_full_at + self.max_static_seconds - now
            if until_daily <= 0:
                return "full", None  # the daily refresh, even though nothing changed
            return "none", until_daily
        budget_left = not self._asleep and self._partials_since_full < self.partials_per_full
        if active_changed:
            if self._asleep:
                return "full", None  # the controller has to be set up again first
            if budget_left:
                return "partial", None
            # A full refresh is due, but it flashes, and Waveshare wants refreshes at least 3 minutes apart: keep using
            # quick ones (a little more ghosting) until that time has passed, unless too many have piled up.
            if now - self._last_full_at >= self.full_min_interval:
                return "full", None
            if self._partials_since_full >= self.partials_per_full * PARTIAL_RUN_LIMIT_FACTOR:
                return "full", None
            return "partial", None
        # Only a clock, a countdown or a battery level differs: draw it when that is cheap, never as a nuisance.
        wait = (self._last_refresh_at or 0.0) + wanted.look.passive_interval - now
        if wait > 0:
            return "none", wait
        if budget_left:
            return "partial", None
        flash_wait = self._last_full_at + max(wanted.look.passive_full_min, self.full_min_interval) - now
        if flash_wait <= 0:
            return "full", None
        return "none", flash_wait

    def _idle(self, now: float) -> float | None:
        """Nothing to draw: put the controller to sleep after a while. Returns when to look again, or None."""
        if self._last_refresh_at is None or self._last_full_at is None:
            return None
        until_daily = max(0.0, self._last_full_at + self.max_static_seconds - now)
        if self._asleep:
            return until_daily
        quiet_for = now - self._last_refresh_at
        if quiet_for >= self.sleep_after_seconds:
            try:
                self.driver.sleep()
            except Exception:
                print("The e-paper could not be put to sleep:")
                traceback.print_exc()
            self._asleep = True
            return until_daily
        return min(self.sleep_after_seconds - quiet_for, until_daily)

    def _refresh(self, frame: DisplayFrame, icons: StatusIcons, full: bool) -> None:
        picture = self.render_frame(frame, icons)
        buffer = pack_epaper(picture, self.rotation)
        if full:
            self.driver.init()
            self.driver.show_base(buffer)
        else:
            self.driver.show_partial(buffer)
        now = self._clock()
        self._last_refresh_at = now
        self._asleep = False
        if full:
            self._last_full_at = now
            self._partials_since_full = 0
        else:
            self._partials_since_full += 1
        self._shown = epaper_look(frame, icons)
        self._shown_icons = icons

    def _run(self) -> None:
        while True:
            self._wake.clear()
            if self._stopping:
                return
            try:
                delay = self.process_pending()
            except Exception:
                print("The e-paper thread hit an error:")
                traceback.print_exc()
                delay = self.retry_seconds
            if self._stopping:
                return
            self._wake.wait(timeout=delay)

    # ---- drawing --------------------------------------------------------------------------------------------------
    def render_frame(self, frame: DisplayFrame, icons: StatusIcons | None = None):
        """The picture for a frame, as a 250 x 122 greyscale image (black is 0). Used for the panel and for previews."""
        self._draw_icons = icons if icons is not None else self.status_icons
        self.draw.rectangle((0, 0, self.width, self.height), fill=255)
        self.draw_frame(frame)
        return self.image.copy()

    def picture(self, file_name: str):
        """A logo bitmap from the assets folder as a greyscale image (loaded once), or None when it cannot be read, in
        which case the screen is drawn with text instead."""
        if file_name not in self._pictures:
            try:
                self._pictures[file_name] = self._image_module.open(ASSET_DIR / file_name).convert("L")
            except (OSError, ValueError):
                print(f"The e-paper could not load {file_name}; drawing text instead.")
                traceback.print_exc()
                self._pictures[file_name] = None
        return self._pictures[file_name]

    def cover_picture(self, path: str):
        """The book's cover (a small black and white picture made by cover_art.py) as a greyscale image, or None when there
        is none or it cannot be read, in which case the screen is drawn without it. The last one is kept."""
        if not path:
            return None
        try:
            key = (path, os.stat(path).st_mtime_ns)
        except OSError:
            return None
        if self._cover is not None and self._cover[0] == key:
            return self._cover[1]
        try:
            with self._image_module.open(path) as opened:
                picture = opened.convert("L")
        except (OSError, ValueError):
            print("The e-paper could not load the cover; drawing without it.")
            picture = None
        self._cover = (key, picture)
        return picture

    def font(self, size: int):
        font = self._fonts.get(size)
        if font is None:
            font = self._fonts[size] = load_font(self._font_module, size, label="e-paper")
        return font

    def draw_frame(self, frame: DisplayFrame) -> None:
        if isinstance(frame, SplashFrame):
            self.draw_splash(frame)
        elif isinstance(frame, ScreenSaverFrame):
            self.draw_screen_saver(frame)
        elif isinstance(frame, HomeFrame):
            self.draw_home(frame)
        elif isinstance(frame, VolumeFrame):
            self.draw_volume(frame)
        elif isinstance(frame, PlayingFrame):
            self.draw_playing(frame)
        elif isinstance(frame, SleepConfirmFrame):
            self.draw_prompt("Are you still listening?", frame.options, frame.selected_index)
        elif isinstance(frame, ResumeChoiceFrame):
            self.draw_prompt(frame.title, frame.options, frame.selected_index)
        elif isinstance(frame, StartupResumeFrame):
            self.draw_startup_resume(frame)
        elif isinstance(frame, MenuFrame):
            self.draw_prompt(frame.top, frame.options, frame.selected_index)
        elif isinstance(frame, PasswordFrame):
            self.draw_password(frame)
        elif isinstance(frame, BluetoothDevicesFrame):
            self.draw_bluetooth_devices(frame)
        elif isinstance(frame, WifiSetupFrame):
            self.draw_wifi_setup(frame)
        elif isinstance(frame, TwoLineFrame) and frame.top in ICON_MESSAGE_TITLES:
            self.draw_icon_message(frame)
        else:
            self.draw_two_line(frame)
        muted = not isinstance(frame, VolumeFrame) and getattr(frame, "muted", False)
        connected = getattr(frame, "bluetooth_connected", False)
        if isinstance(frame, PlayingFrame):
            self.draw_playing_icons(muted, connected)
        else:
            if muted:
                self.draw_muted_icon(x=self.margin)
            if connected:
                self.draw_bluetooth_icon(x=self.margin + 24 if muted else self.margin)
        if not isinstance(frame, (ScreenSaverFrame, SplashFrame)):
            self.draw_status_icons()

    # -- text helpers
    def line_height(self, font) -> int:
        _left, top, _right, bottom = text_bbox(self.draw, "Ag", font)
        return bottom - top + 4

    def baseline_offset(self, font) -> int:
        """Where the top of a line with tall and low letters starts, so every line of a font sits on the same baseline."""
        return text_bbox(self.draw, "Ag", font)[1]

    def wrap_lines(self, text: str, font, max_width: int, max_lines: int) -> tuple[list[str], bool]:
        """Words broken into lines no wider than max_width. What does not fit in max_lines is cut and ends in '...'."""
        text = display_safe_text(text).strip()
        if not text:
            return [], False
        lines: list[str] = []
        current = ""
        for word in text.split():
            candidate = word if not current else f"{current} {word}"
            if text_width(self.draw, candidate, font) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            while text_width(self.draw, word, font) > max_width and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and text_width(self.draw, word[:cut], font) > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        if current:
            lines.append(current)
        truncated = len(lines) > max_lines
        if truncated:
            lines = lines[:max_lines - 1] + [fit_text(self.draw, " ".join(lines[max_lines - 1 :]) + "...", font, max_width)]
        return lines, truncated

    def wrap(self, text: str, font, max_width: int, max_lines: int) -> list[str]:
        return self.wrap_lines(text, font, max_width, max_lines)[0]

    def has_broken_word(self, text: str, font, max_width: int) -> bool:
        """True when a single word is wider than the box, so wrapping would have to split it in the middle."""
        return any(text_width(self.draw, word, font) > max_width for word in display_safe_text(text).split())

    def fit_block(self, text: str, sizes: tuple[int, ...], max_width: int, max_height: int, max_lines: int, keep_words: bool = False):
        """(font, lines): the largest of `sizes` at which the text, wrapped, fits the box whole. If none does, the smallest
        font with as many lines as the height allows, the last one ending in '...'. With keep_words, a size at which a word
        would be split in the middle is passed over for a smaller one (the smallest is used anyway if none is better)."""
        chosen = None
        for size in sizes:
            font = self.font(size)
            chosen = font
            if keep_words and self.has_broken_word(text, font, max_width):
                continue
            lines, truncated = self.wrap_lines(text, font, max_width, max_lines)
            if not truncated and len(lines) * self.line_height(font) <= max_height:
                return font, lines
        fit_lines = max(1, min(max_lines, max_height // self.line_height(chosen)))
        return chosen, self.wrap_lines(text, chosen, max_width, fit_lines)[0]

    def draw_lines(self, lines: list[str], font, top: int, align: str = "center", left: int | None = None, right: int | None = None) -> int:
        """Draw lines one under the other starting at `top`; returns the y under the last one."""
        left = self.margin if left is None else left
        right = self.width - self.margin if right is None else right
        y = top
        for line in lines:
            box_left, _box_top, box_right, _box_bottom = text_bbox(self.draw, line, font)
            if align == "center":
                x = left + max(0, (right - left - (box_right - box_left)) // 2) - box_left
            elif align == "right":
                x = right - (box_right - box_left) - box_left
            else:
                x = left - box_left
            self.draw.text((x, y - self.baseline_offset(font)), line, font=font, fill=0)
            y += self.line_height(font)
        return y

    def draw_text_block(self, text: str, sizes: tuple[int, ...], top: int, bottom: int, max_lines: int, align: str = "center") -> int:
        """Text in the box between `top` and `bottom`, centred vertically; returns the y under it."""
        font, lines = self.fit_block(text, sizes, self.width - 2 * self.margin, bottom - top, max_lines)
        height = len(lines) * self.line_height(font)
        return self.draw_lines(lines, font, top + max(0, (bottom - top - height) // 2), align)

    def draw_right_text(self, text: str, font, y: int, right: int) -> None:
        text = display_safe_text(text)
        left, top, text_right, _bottom = text_bbox(self.draw, text, font)
        self.draw.text((max(0, right - (text_right - left) - left), y - top), text, font=font, fill=0)

    # -- frames
    def draw_two_line(self, frame: TwoLineFrame) -> None:
        body_top, body_bottom = 20, self.height - 6
        body = body_bottom - body_top
        width = self.width - 2 * self.margin
        gap = 8 if frame.bottom else 0
        top_cap = body - 36 - gap if frame.bottom else body  # the second line always gets room for two small lines
        top_font, top_lines = self.fit_block(frame.top, (30, 26, 22, 18), width, top_cap, 2)
        top_height = len(top_lines) * self.line_height(top_font)
        bottom_font, bottom_lines = None, []
        if frame.bottom:
            bottom_font, bottom_lines = self.fit_block(frame.bottom, (18, 16, 14), width, body - top_height - gap, 3)
        bottom_height = len(bottom_lines) * self.line_height(bottom_font) if bottom_lines else 0
        y = body_top + max(0, (body - top_height - (gap if bottom_lines else 0) - bottom_height) // 2)
        y = self.draw_lines(top_lines, top_font, y)
        if bottom_lines:
            self.draw_lines(bottom_lines, bottom_font, y + gap)

    def draw_icon_message(self, frame: TwoLineFrame) -> None:
        """The playBOX cube on the left and the message on the right: the shutting-down and powered-off screens."""
        icon = self.picture(SHUTDOWN_ICON_FILE)
        if icon is None:
            self.draw_two_line(frame)
            return
        icon_left = self.margin + 4
        self.image.paste(icon, (icon_left, (self.height - icon.height) // 2))
        left = icon_left + icon.width + 14
        right = self.width - self.margin
        width = right - left
        body_top, body_bottom = 8, self.height - 8
        gap = 6 if frame.bottom else 0
        # The title on one line if it can be one (the largest size that fits), otherwise on two.
        top_font, top_lines = None, []
        for size in (22, 20, 18):
            lines, cut = self.wrap_lines(frame.top, self.font(size), width, 1)
            if lines and not cut:
                top_font, top_lines = self.font(size), lines
                break
        if top_font is None:
            top_font, top_lines = self.fit_block(frame.top, (22, 20, 18), width, 56, 2)
        top_height = len(top_lines) * self.line_height(top_font)
        bottom_font, bottom_lines = None, []
        if frame.bottom:
            bottom_font, bottom_lines = self.fit_block(frame.bottom, (15, 14, 13, 12), width, body_bottom - body_top - top_height - gap, 4)
        bottom_height = len(bottom_lines) * self.line_height(bottom_font) if bottom_lines else 0
        y = body_top + max(0, (body_bottom - body_top - top_height - (gap if bottom_lines else 0) - bottom_height) // 2)
        y = self.draw_lines(top_lines, top_font, y, align="left", left=left, right=right)
        if bottom_lines:
            self.draw_lines(bottom_lines, bottom_font, y + gap, align="left", left=left, right=right)

    def draw_splash(self, frame: SplashFrame) -> None:
        logo = self.picture(BOOT_LOGO_FILE)
        if logo is not None:
            self.image.paste(logo, ((self.width - logo.width) // 2, (self.height - logo.height) // 2))
            return
        font = self.font(48)
        text = fit_text(self.draw, frame.text, font, self.width - 2 * self.margin)
        left, top, right, bottom = text_bbox(self.draw, text, font)
        x = max(0, (self.width - (right - left)) // 2) - left
        y = max(0, (self.height - (bottom - top)) // 2) - top
        self.draw.text((x, y), text, font=font, fill=0)
        self.draw.line((self.margin + 40, self.height - 16, self.width - self.margin - 40, self.height - 16), fill=0, width=2)

    def home_text(self, title: str, author: str, width: int, height: int):
        """(title font, title lines, author font, author lines) for the book on the library screen.

        The title comes first and gets the room it needs: the largest size at which all of it fits. The author is written
        after it, as much as is left, ending in '...' when only part fits. The title may drop a size or two (not below
        HOME_AUTHOR_TITLE_MIN) to make room for a line of the author, never for more than that."""
        gap = 2
        whole = []  # (size, font, lines) for every size at which the whole title fits
        for size in HOME_TITLE_SIZES:
            font = self.font(size)
            if self.has_broken_word(title, font, width):
                continue
            lines, cut = self.wrap_lines(title, font, width, 12)
            if not cut and len(lines) * self.line_height(font) <= height:
                whole.append((size, font, lines))
        if not whole:  # a title too long even in the smallest size: all the room is the title's, the end is cut
            font = self.font(HOME_TITLE_SIZES[-1])
            return font, self.wrap_lines(title, font, width, max(1, height // self.line_height(font)))[0], None, []
        if author:
            for size, font, lines in whole:
                if size < HOME_AUTHOR_TITLE_MIN:
                    break
                room = height - len(lines) * self.line_height(font) - gap
                for author_size in HOME_AUTHOR_SIZES:
                    author_font = self.font(author_size)
                    count = min(HOME_AUTHOR_MAX_LINES, room // self.line_height(author_font))
                    if count >= 1:
                        return font, lines, author_font, self.wrap_lines(author, author_font, width, count)[0]
        _size, font, lines = whole[0]
        return font, lines, None, []

    def draw_home(self, frame: HomeFrame) -> None:
        if frame.is_podcast:
            self.draw_right_text("PODCAST", self.font(13), 3, self.content_right)
        letter_shown = bool(frame.section_letter) and frame.section_letter_fill > 0
        bottom_bar = 24 if letter_shown else 18 if frame.series_position else 0
        area_top, area_bottom = 20, self.height - bottom_bar - 4
        title_font, title_lines, author_font, author_lines = self.home_text(frame.title, frame.bottom, self.width - 2 * self.margin, area_bottom - area_top)
        title_height = len(title_lines) * self.line_height(title_font)
        if author_lines:
            # A short title is centred above an author line that sits at the bottom; a long one has its author right after it.
            author_top = max(area_top + title_height + 2, area_bottom - len(author_lines) * self.line_height(author_font))
            title_top = area_top + max(0, (author_top - 2 - area_top - title_height) // 2)
            self.draw_lines(title_lines, title_font, title_top)
            self.draw_lines(author_lines, author_font, author_top)
        else:
            self.draw_lines(title_lines, title_font, area_top + max(0, (area_bottom + 2 - area_top - title_height) // 2))
        if frame.series_position:
            series = display_safe_text(frame.series_position)
            small = self.font(13)
            left, _top, _right, bottom = text_bbox(self.draw, series, small)
            self.draw.text((self.margin - left, self.height - 5 - self.line_height(small) + 2 - self.baseline_offset(small)), series, font=small, fill=0)
        if letter_shown:
            letter_font = self.font(30)
            left, top, right, bottom = text_bbox(self.draw, frame.section_letter, letter_font)
            self.draw.text(
                (self.width - self.margin - (right - left) - left, self.height - 3 - (bottom - top) - top),
                frame.section_letter,
                font=letter_font,
                fill=0,
            )

    def draw_volume(self, frame: VolumeFrame) -> None:
        label = frame.top
        font = self.font(30)
        self.draw_lines([label], font, 14)
        bar_width, bar_height = 200, 24
        bar_x, bar_y = (self.width - bar_width) // 2, 60
        percent = 0 if frame.is_muted else frame.percent
        self.draw.rounded_rectangle((bar_x, bar_y, bar_x + bar_width - 1, bar_y + bar_height - 1), radius=bar_height // 2, outline=0, width=2)
        fill_width = round(percent / 100 * (bar_width - 8))
        if fill_width > 0:
            self.draw.rounded_rectangle(
                (bar_x + 4, bar_y + 4, bar_x + 3 + max(fill_width, bar_height - 8), bar_y + bar_height - 5),
                radius=(bar_height - 8) // 2,
                fill=0,
            )
        self.draw_lines([f"{percent}%"], self.font(22), 94)

    def draw_playing_icons(self, muted: bool, connected: bool) -> None:
        """The muted and Bluetooth icons of the playing screen: at the top right beside the battery, where the time left used to
        be, so that the cover can have the whole left side."""
        right = self.content_right - 4
        if connected:
            self.draw_bluetooth_icon(x=right - 13)  # the drawing spans x + 4 .. x + 13
            right -= 15
        if muted:
            self.draw_muted_icon(x=right - 18)  # and this one x .. x + 18

    def draw_playing(self, frame: PlayingFrame) -> None:
        # The four buttons are stacked down the far right; the cover and the chapter take the rest of the width.
        bottom = self.height - PLAYING_BOTTOM_MARGIN
        column_left = self.width - PLAYING_RIGHT_MARGIN - BUTTON_COLUMN_WIDTH
        column_height = len(frame.actions) * BUTTON_HEIGHT + (len(frame.actions) - 1) * BUTTON_GAP
        self.draw_option_column(frame.actions, frame.selected_index, column_left, PLAYING_TOP + max(0, (bottom - PLAYING_TOP - column_height) // 2), BUTTON_COLUMN_WIDTH)
        text_right = column_left - 6
        cover = self.cover_picture(frame.cover_path)
        if cover is None:
            self.draw_chapter_text(frame, self.margin, text_right, PLAYING_TOP, bottom, "center")
            return
        # The cover on the left in a thin frame, as tall as the screen allows; the chapter beside it, centred on the cover.
        frame_height = cover.height + 2
        frame_top = PLAYING_COVER_TOP + max(0, (bottom - PLAYING_COVER_TOP - frame_height) // 2)
        self.draw.rectangle((self.margin, frame_top, self.margin + cover.width + 1, frame_top + frame_height - 1), outline=0, width=1)
        self.image.paste(cover, (self.margin + 1, frame_top + 1))
        text_top = PLAYING_ICON_CLEARANCE if (frame.muted or frame.bluetooth_connected) else PLAYING_COVER_TOP
        self.draw_chapter_text(frame, self.margin + cover.width + 2 + 8, text_right, text_top, bottom, "left", middle=frame_top + frame_height // 2)

    def draw_chapter_text(self, frame: PlayingFrame, left: int, right: int, top: int, bottom: int, align: str, middle: int | None = None) -> None:
        """'3/12' above the chapter's title, the two together centred on `middle` (the middle of the box by default) and kept
        between `top` and `bottom`."""
        width, space = right - left, bottom - top
        middle = (top + bottom) // 2 if middle is None else middle

        def block_top(used: int) -> int:
            return max(top, min(middle - used // 2, bottom - used))

        label = chapter_label(frame.chapter_number, frame.chapter_total)
        if not label:
            font, lines = self.fit_block(frame.chapter_text, (24, 21, 18, 16, 14, 12), width, space, 5, keep_words=True)
            self.draw_lines(lines, font, block_top(len(lines) * self.line_height(font)), align, left, right)
            return
        title = chapter_title_without_number(frame.chapter_text, frame.chapter_number)
        book = frame.book_title.strip()
        if book.casefold() in (title.casefold(), frame.chapter_text.strip().casefold()):
            book = ""  # the chapter says the same: once is enough
        if not title:  # the title said nothing but the number: the count is the whole message
            label_font, label_lines = self.fit_block(label, (27, 24, 22, 19, 17, 15, 13), width, space, 1)  # on one line
            label_height = len(label_lines) * self.line_height(label_font)
            if not book:
                self.draw_lines(label_lines, label_font, block_top(label_height), align, left, right)
                return
            book_font, book_lines = self.book_title_for_room(book, BOOK_TITLE_SIZES_NUMBER_ONLY, width, space - label_height - BOOK_TITLE_GAP)
            book_height = len(book_lines) * self.line_height(book_font)
            y = block_top(book_height + BOOK_TITLE_GAP + label_height)
            y = self.draw_book_title(book_lines, book_font, y, align, left, right)
            self.draw_lines(label_lines, label_font, y, align, left, right)
            return
        label_font = self.font(20)
        label_height = self.line_height(label_font) + 2
        if not book:
            font, lines = self.fit_block(title, CHAPTER_TITLE_SIZES, width, space - label_height, 6, keep_words=True)
            y = block_top(label_height + len(lines) * self.line_height(font))
            y = self.draw_lines([label], label_font, y, align, left, right) + 2
            self.draw_lines(lines, font, y, align, left, right)
            return
        book_font, book_lines, font, lines = self.book_and_chapter_blocks(book, title, width, space - label_height - BOOK_TITLE_GAP)
        used = len(book_lines) * self.line_height(book_font) + BOOK_TITLE_GAP + label_height + len(lines) * self.line_height(font)
        y = self.draw_book_title(book_lines, book_font, block_top(used), align, left, right)
        y = self.draw_lines([label], label_font, y, align, left, right) + 2
        self.draw_lines(lines, font, y, align, left, right)

    @staticmethod
    def title_pieces(text: str) -> list[tuple[str, bool]]:
        """(piece, a space goes before it): the words of a title, each split after its hyphens ('Winnie-', 'the-', 'Pooh'), so a
        long compound can wrap where it has a hyphen instead of in the middle of a letter."""
        pieces: list[tuple[str, bool]] = []
        for word in display_safe_text(text).split():
            for index, part in enumerate(re.findall(r"[^-]+-*|-+", word)):
                pieces.append((part, index == 0))
        return pieces

    def title_has_broken_piece(self, text: str, font, max_width: int) -> bool:
        return any(text_width(self.draw, piece, font) > max_width for piece, _spaced in self.title_pieces(text))

    def wrap_title(self, text: str, font, max_width: int, max_lines: int) -> tuple[list[str], bool]:
        """Like wrap_lines, but a hyphen is a place to break a line and what does not fit is cut at a word: the last line that
        stays ends in '...' (a word that is too wide for a line by itself is still split)."""
        lines: list[str] = []
        current = ""
        for piece, spaced in self.title_pieces(text):
            candidate = piece if not current else (f"{current} {piece}" if spaced else current + piece)
            if text_width(self.draw, candidate, font) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            while text_width(self.draw, piece, font) > max_width and len(piece) > 1:
                cut = len(piece) - 1
                while cut > 1 and text_width(self.draw, piece[:cut], font) > max_width:
                    cut -= 1
                lines.append(piece[:cut])
                piece = piece[cut:]
            current = piece
        if current:
            lines.append(current)
        truncated = len(lines) > max_lines
        if truncated:
            lines = lines[:max_lines]
            words = lines[-1].split(" ")
            while len(words) > 1 and text_width(self.draw, " ".join(words) + "...", font) > max_width:
                words.pop()
            lines[-1] = fit_text(self.draw, " ".join(words) + "...", font, max_width)
        return lines, truncated

    def book_title_options(self, book: str, sizes: tuple[int, ...], width: int) -> list[tuple[object, list[str]]]:
        """Ways to write the book's name, the most readable first: the whole name at each size at which no word is split and
        it fits BOOK_TITLE_MAX_LINES, then the smallest size cut short to fewer and fewer lines (the last one ending in '...')."""
        options: list[tuple[object, list[str]]] = []
        for size in sizes:
            font = self.font(size)
            if self.title_has_broken_piece(book, font, width):
                continue
            lines, truncated = self.wrap_title(book, font, width, BOOK_TITLE_MAX_LINES)
            if not truncated:
                options.append((font, lines))
        smallest = self.font(sizes[-1])
        for count in range(BOOK_TITLE_MAX_LINES - 1, 0, -1):
            lines, truncated = self.wrap_title(book, smallest, width, count)
            if truncated:
                options.append((smallest, lines))
        if not options:
            options.append((smallest, self.wrap_title(book, smallest, width, 1)[0]))
        return options

    def book_title_for_room(self, book: str, sizes: tuple[int, ...], width: int, room: int):
        """The first way of writing the book's name that fits `room` pixels of height (the last, shortest one when none does)."""
        options = self.book_title_options(book, sizes, width)
        for font, lines in options:
            if len(lines) * self.line_height(font) <= room:
                return font, lines
        return options[-1]

    def whole_fit(self, text: str, sizes: tuple[int, ...], width: int, room: int, max_lines: int):
        """(font, lines) at the largest size at which the whole text fits `room` with no word split, or None."""
        for size in sizes:
            font = self.font(size)
            if self.has_broken_word(text, font, width):
                continue
            lines, truncated = self.wrap_lines(text, font, width, max_lines)
            if not truncated and len(lines) * self.line_height(font) <= room:
                return font, lines
        return None

    def book_and_chapter_blocks(self, book: str, title: str, width: int, rows: int):
        """(book font, book lines, chapter font, chapter lines) sharing `rows` pixels of height: the book's name as readable as it
        can be while the whole chapter title still fits; when no way fits both, the name is the shortest it can be and the chapter
        title takes the rest, cut short if it must."""
        options = self.book_title_options(book, BOOK_TITLE_SIZES, width)
        for book_font, book_lines in options:
            room = rows - len(book_lines) * self.line_height(book_font)
            chosen = self.whole_fit(title, CHAPTER_TITLE_SIZES, width, room, 6) if room > 0 else None
            if chosen is not None:
                return book_font, book_lines, chosen[0], chosen[1]
        # No way fits both: the name is cut to two lines (one when it cannot be two), and the chapter title takes the rest.
        cut_short = [option for option in options if option[1] and option[1][-1].endswith("...")]
        book_font, book_lines = next((option for option in cut_short if len(option[1]) <= 2), options[-1])
        room = max(self.line_height(self.font(CHAPTER_TITLE_SIZES[-1])), rows - len(book_lines) * self.line_height(book_font))
        font = self.font(CHAPTER_TITLE_SIZES[-1])  # the smallest size, as many lines as there is room for, cut at a word
        lines = self.wrap_title(title, font, width, max(1, room // self.line_height(font)))[0]
        return book_font, book_lines, font, lines

    def draw_book_title(self, lines: list[str], font, top: int, align: str, left: int, right: int) -> int:
        """The book's name, then a short hairline that sets it apart from the chapter; returns the y under the gap."""
        y = self.draw_lines(lines, font, top, align, left, right)
        rule_y = y + BOOK_TITLE_GAP // 2
        length = min(BOOK_RULE_LENGTH, right - left)
        rule_left = left + max(0, (right - left - length) // 2) if align == "center" else left
        self.draw.line((rule_left, rule_y, rule_left + length, rule_y), fill=0, width=1)
        return y + BOOK_TITLE_GAP

    def draw_prompt(self, text: str, options: tuple[str, ...], selected_index: int) -> None:
        row_top = self.height - 36
        if self.option_row(options) is not None:
            self.draw_text_block(text, (24, 21, 18), 20, row_top - 4, 3)
            self.draw_option_row(options, selected_index, y=row_top, height=28)
            return
        # Too many buttons for one row: two rows, and one line of text above them.
        first = (len(options) + 1) // 2
        self.draw_text_block(text, (21, 18, 16), 20, row_top - 36, 1)
        self.draw_option_row(options[:first], selected_index, y=row_top - 32, height=28)
        self.draw_option_row(options[first:], selected_index - first, y=row_top, height=28)

    def draw_startup_resume(self, frame: StartupResumeFrame) -> None:
        row_top = self.height - 36
        self.draw_lines(["You were listening to"], self.font(15), 18)
        self.draw_text_block(frame.title, (24, 21, 18), 40, row_top - 4, 2)
        self.draw_option_row(frame.options, frame.selected_index, y=row_top, height=28)

    def draw_bluetooth_devices(self, frame: BluetoothDevicesFrame) -> None:
        self.draw_lines([frame.top], self.font(20), 22)
        self.draw_text_block(frame.bottom, (26, 22, 18), 52, self.height - 8, 2)

    def draw_password(self, frame: PasswordFrame) -> None:
        """One box for each digit: a dot for the ones that are entered, the one being chosen in white on black."""
        self.draw_lines([frame.top], self.font(20), 20)
        size, gap, top = 42, 10, 50
        left = (self.width - frame.length * size - (frame.length - 1) * gap) // 2
        for index in range(frame.length):
            current = index == frame.entered
            box = (left, top, left + size - 1, top + size - 1)
            self.draw.rounded_rectangle(box, radius=4, fill=0 if current else 255, outline=0, width=2)
            middle_x, middle_y = left + size // 2, top + size // 2
            if index < frame.entered:
                self.draw.ellipse((middle_x - 5, middle_y - 5, middle_x + 5, middle_y + 5), fill=0)
            elif current:
                font = self.fit_block(frame.choice, (30, 15, 14, 13, 12, 11), size - 6, size, 1)[0]
                x0, y0, x1, y1 = text_bbox(self.draw, frame.choice, font)
                self.draw.text((middle_x - (x1 - x0) // 2 - x0, middle_y - (y1 - y0) // 2 - y0), frame.choice, font=font, fill=255)
            left += size + gap
        font, lines = self.fit_block("Turn to choose, click to enter", (14, 13, 12), self.width - 2 * self.margin, 22, 1)
        self.draw_lines(lines, font, self.height - 23)

    def draw_wifi_setup(self, frame: WifiSetupFrame) -> None:
        middle = 66
        self.draw_text_block(frame.top, (22, 19, 17), 18, middle, 2)
        self.draw.line((self.margin + 30, middle + 1, self.width - self.margin - 30, middle + 1), fill=0, width=1)
        self.draw_text_block(frame.bottom, (22, 19, 17), middle + 4, self.height - 6, 3)

    def draw_screen_saver(self, frame: ScreenSaverFrame) -> None:
        if frame.mode == "clock":
            room = self.width - 2 * self.margin
            text = frame.clock_text or "--:-- --"
            for size in (56, 52, 48, 44, 40, 36):  # "10:42 PM" is too wide at 56 in the Raspberry Pi's font
                font = self.font(size)
                if text_width(self.draw, text, font) <= room:
                    break
            text = fit_text(self.draw, text, font, room)
            left, top, right, bottom = text_bbox(self.draw, text, font)
            self.draw.text(((self.width - (right - left)) // 2 - left, (self.height - (bottom - top)) // 2 - top), text, font=font, fill=0)
            return
        logo = self.picture(BOOT_LOGO_FILE)
        if logo is not None:
            self.image.paste(logo, ((self.width - logo.width) // 2, 12))
        else:
            font = self.font(46)
            left, top, right, bottom = text_bbox(self.draw, "playBOX", font)
            self.draw.text(((self.width - (right - left)) // 2 - left, 24 - top), "playBOX", font=font, fill=0)
        # The Raspberry Pi's DejaVu Sans Bold is wider than the condensed one: at size 15 this line is wider than the panel.
        font, lines = self.fit_block("Turn a knob to wake the player", (15, 14, 13, 12), self.width - 2 * self.margin, 30, 1)
        self.draw_lines(lines, font, self.height - 34)

    def option_row(self, options: tuple[str, ...]) -> tuple[object, list[int]] | None:
        """The largest font in which every label fits its button, and the buttons' widths. None when there is none.

        Buttons of one width look best; where a long label does not fit then, each gets a width of its own.
        """
        pad = 4
        room = self.width - self.margin * 2 - OPTION_GAP * (len(options) - 1)
        same = room // len(options)
        for sizes, alike in (((16, 15, 14, 13), True), ((16, 15, 14, 13, 12), False)):
            for size in sizes:
                font = self.font(size)
                needed = [text_width(self.draw, option, font) + 2 * pad for option in options]
                if alike and max(needed) <= same:
                    return font, [same] * len(options)
                if not alike and sum(needed) <= room:
                    spare = (room - sum(needed)) // len(options)
                    return font, [width + spare for width in needed]
        return None

    def draw_option_row(self, options: tuple[str, ...], selected_index: int, y: int, height: int = 26) -> None:
        pad = 4
        count = len(options)
        if count == 0:
            return
        font, widths = self.option_row(options) or (self.font(12), [(self.width - self.margin * 2 - OPTION_GAP * (count - 1)) // count] * count)
        if count == 1:
            widths = [min(110, self.width - self.margin * 2)]
        left = (self.width - widths[0]) // 2 if count == 1 else self.margin
        for index, option in enumerate(options):
            right = self.width - self.margin if index == count - 1 and count > 1 else left + widths[index]
            box = (left, y, right, y + height)
            selected = index == selected_index
            self.draw.rounded_rectangle(box, radius=4, fill=0 if selected else 255, outline=0, width=2)
            label = fit_text(self.draw, option, font, max(1, right - left - 2 * pad))
            box_left, _box_top, box_right, _box_bottom = text_bbox(self.draw, label, font)
            self.draw.text(
                (left + max(0, (right - left - (box_right - box_left)) // 2) - box_left, y + max(0, (height - self.line_height(font) + 4) // 2) - self.baseline_offset(font)),
                label,
                font=font,
                fill=255 if selected else 0,
            )
            left = right + OPTION_GAP

    def draw_option_column(self, options: tuple[str, ...], selected_index: int, left: int, top: int, width: int) -> None:
        """The buttons one under the other (the selected one filled black), all the same width and height."""
        pad = 4
        sizes = (15, 14, 13, 12)
        font = self.font(sizes[-1])
        for size in sizes:  # the largest font in which every label fits the buttons
            candidate = self.font(size)
            if all(text_width(self.draw, option, candidate) <= width - 2 * pad for option in options):
                font = candidate
                break
        for index, option in enumerate(options):
            y = top + index * (BUTTON_HEIGHT + BUTTON_GAP)
            selected = index == selected_index
            self.draw.rounded_rectangle((left, y, left + width - 1, y + BUTTON_HEIGHT - 1), radius=4, fill=0 if selected else 255, outline=0, width=2)
            label = fit_text(self.draw, option, font, max(1, width - 2 * pad))
            box_left, _box_top, box_right, _box_bottom = text_bbox(self.draw, label, font)
            self.draw.text(
                (left + max(0, (width - (box_right - box_left)) // 2) - box_left, y + max(0, (BUTTON_HEIGHT - self.line_height(font) + 4) // 2) - self.baseline_offset(font)),
                label,
                font=font,
                fill=255 if selected else 0,
            )

    # -- icons
    def status_icons_width(self) -> int:
        icons = self._draw_icons
        width = 0
        if icons.battery_visible:
            width += BATTERY_ICON_WIDTH + STATUS_ICON_GAP
        if icons.offline:
            width += OFFLINE_ICON_WIDTH + STATUS_ICON_GAP
        return width

    @property
    def content_right(self) -> int:
        """Right edge for text in the top corner, clear of the status icons."""
        return self.width - self.margin - self.status_icons_width()

    def draw_status_icons(self) -> None:
        icons = self._draw_icons
        right = self.width - self.margin
        if icons.battery_visible:
            self.draw_battery_icon(right, icons.battery_percent, icons.plugged_in)
            right -= BATTERY_ICON_WIDTH + STATUS_ICON_GAP
        if icons.offline:
            self.draw_offline_icon(right)

    def draw_battery_icon(self, right: int, percent: int | None, plugged_in: bool = False) -> None:
        left = right - BATTERY_ICON_WIDTH + 1
        self.draw.rectangle((left, 3, left + 17, 13), outline=0, width=1)
        self.draw.rectangle((left + 18, 6, left + 19, 10), fill=0)
        if percent is not None:
            fill_width = round(min(max(percent, 0), 100) / 100 * 14)
            if fill_width > 0:
                self.draw.rectangle((left + 2, 5, left + 1 + fill_width, 11), fill=0)
        elif plugged_in:  # a lightning bolt
            self.draw.line((left + 10, 5, left + 6, 8), fill=0)
            self.draw.line((left + 6, 8, left + 11, 8), fill=0)
            self.draw.line((left + 11, 8, left + 7, 11), fill=0)

    def draw_offline_icon(self, right: int) -> None:
        left = right - OFFLINE_ICON_WIDTH + 1
        center = left + 6
        self.draw.arc((center - 6, 2, center + 6, 14), 220, 320, fill=0, width=1)
        self.draw.arc((center - 3, 5, center + 3, 11), 220, 320, fill=0, width=1)
        self.draw.ellipse((center - 1, 10, center + 1, 12), fill=0)
        self.draw.line((left, 13, right, 2), fill=0, width=1)

    def draw_muted_icon(self, x: int = 6) -> None:
        y = 2
        self.draw.rectangle((x, y + 5, x + 4, y + 10), outline=0)
        self.draw.polygon([(x + 5, y + 5), (x + 10, y + 1), (x + 10, y + 14), (x + 5, y + 10)], outline=0)
        self.draw.line((x + 13, y + 4, x + 18, y + 11), fill=0, width=2)
        self.draw.line((x + 18, y + 4, x + 13, y + 11), fill=0, width=2)

    def draw_bluetooth_icon(self, x: int = 6) -> None:
        y = 2
        self.draw.line((x + 7, y, x + 7, y + 14), fill=0, width=1)
        self.draw.line((x + 7, y, x + 13, y + 5), fill=0, width=1)
        self.draw.line((x + 13, y + 5, x + 4, y + 12), fill=0, width=1)
        self.draw.line((x + 4, y + 2, x + 13, y + 9), fill=0, width=1)
        self.draw.line((x + 13, y + 9, x + 7, y + 14), fill=0, width=1)
