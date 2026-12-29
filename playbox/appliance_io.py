from __future__ import annotations

import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .rotary_ui import DisplayFrame


BATTERY_ICON_WIDTH = 20
OFFLINE_ICON_WIDTH = 14
STATUS_ICON_GAP = 4


@dataclass(frozen=True)
class StatusIcons:
    """Small indicators drawn in the top-right corner of every normal screen."""

    battery_visible: bool = False
    # Charge level, or None when the battery only reports a low-battery signal.
    battery_percent: int | None = None
    offline: bool = False
    plugged_in: bool = False


class TextDisplay(Protocol):
    def show(self, frame: DisplayFrame) -> None:
        ...

    def set_status(self, icons: StatusIcons) -> None:
        ...


class ConsoleDisplay:
    def show(self, frame: DisplayFrame) -> None:
        print(f"{frame.top}\n{frame.bottom}\n")

    def set_status(self, icons: StatusIcons) -> None:
        pass


@dataclass(frozen=True)
class Ky040Pins:
    clk: int
    dt: int
    sw: int
    reversed: bool = False


@dataclass(frozen=True)
class InputEvent:
    name: str
    steps: int = 0


class AmpShutdownPin:
    def __init__(self, pin: int) -> None:
        from gpiozero import DigitalInputDevice
        from gpiozero import OutputDevice

        self.pin = pin
        self._input_device = DigitalInputDevice
        self._output_device = OutputDevice
        self.input = None
        self.output = None
        self.set_shutdown(False)

    def set_shutdown(self, shutdown: bool) -> None:
        if shutdown:
            if self.input is not None:
                self.input.close()
                self.input = None
            if self.output is None:
                self.output = self._output_device(self.pin, initial_value=False)
            else:
                self.output.off()
            return

        if self.output is not None:
            self.output.close()
            self.output = None
        if self.input is None:
            # Keep SD/MODE high-Z with no internal pull so the breakout's mode resistor
            # selects its default mono mix while still letting us pull low for shutdown.
            self.input = self._input_device(self.pin, pull_up=None, active_state=True)

    def close(self) -> None:
        if self.output is not None:
            self.output.close()
            self.output = None
        if self.input is not None:
            self.input.close()
            self.input = None


class RotaryEncoderInputs:
    def __init__(
        self,
        events: queue.SimpleQueue[InputEvent],
        nav: Ky040Pins = Ky040Pins(clk=5, dt=6, sw=13),
        volume: Ky040Pins = Ky040Pins(clk=12, dt=16, sw=26),
        nav_hold_seconds: int = 3,
        volume_hold_seconds: int = 10,
    ) -> None:
        from gpiozero import Button

        self.events = events
        self.nav_hold_fired = False
        self.volume_hold_fired = False
        self.nav_encoder = QuadratureInput(
            nav.clk,
            nav.dt,
            lambda step: events.put(InputEvent("nav", step)),
            reversed=nav.reversed,
        )
        self.volume_encoder = QuadratureInput(
            volume.clk,
            volume.dt,
            lambda step: events.put(InputEvent("volume", step)),
            reversed=volume.reversed,
        )
        self.nav_button = Button(
            nav.sw,
            pull_up=True,
            bounce_time=0.05,
            hold_time=nav_hold_seconds,
            hold_repeat=False,
        )
        self.volume_button = Button(
            volume.sw,
            pull_up=True,
            bounce_time=0.05,
            hold_time=volume_hold_seconds,
            hold_repeat=False,
        )

        self.nav_button.when_held = self.on_nav_held
        self.nav_button.when_released = self.on_nav_released
        self.volume_button.when_held = self.on_volume_held
        self.volume_button.when_released = self.on_volume_released

    def on_nav_held(self) -> None:
        self.nav_hold_fired = True
        self.events.put(InputEvent("nav_hold"))

    def on_nav_released(self) -> None:
        if self.nav_hold_fired:
            self.nav_hold_fired = False
            return
        self.events.put(InputEvent("nav_click"))

    def on_volume_held(self) -> None:
        self.volume_hold_fired = True
        self.events.put(InputEvent("show_ip"))

    def on_volume_released(self) -> None:
        if self.volume_hold_fired:
            self.volume_hold_fired = False
            return
        self.events.put(InputEvent("volume_click"))


class GpiozeroKnob:
    """A knob watched the old way, through gpiozero's callbacks.

    lgpio then keeps a native thread polling about 1,800 times a second, which is why gpio_edges.KnobWatcher exists; this is
    kept for PLAYBOX_KNOB_BACKEND=gpiozero and for a machine whose kernel GPIO device cannot be used.
    """

    def __init__(
        self, pins: Ky040Pins, hold_seconds: float, on_step, on_click, on_hold, long_hold_seconds: float = 0.0, on_long_hold=None
    ) -> None:
        from gpiozero import Button

        self.on_click, self.on_hold = on_click, on_hold
        self.hold_seconds, self.long_hold_seconds, self.on_long_hold = hold_seconds, long_hold_seconds, on_long_hold
        self._long_timer: threading.Timer | None = None
        self.hold_fired = False
        self.encoder = QuadratureInput(pins.clk, pins.dt, on_step, reversed=pins.reversed)
        self.button = Button(
            pins.sw,
            pull_up=True,
            bounce_time=0.05,
            hold_time=hold_seconds,
            hold_repeat=False,
        )
        self.button.when_held = self.held
        self.button.when_released = self.released

    def held(self) -> None:
        self.hold_fired = True
        self.on_hold()
        if self.on_long_hold is not None and self.long_hold_seconds > self.hold_seconds:
            self._long_timer = threading.Timer(self.long_hold_seconds - self.hold_seconds, self._long_held)
            self._long_timer.daemon = True
            self._long_timer.start()

    def _long_held(self) -> None:
        if self.button.is_pressed:
            self.on_long_hold()

    def released(self) -> None:
        if self._long_timer is not None:
            self._long_timer.cancel()
            self._long_timer = None
        if self.hold_fired:
            self.hold_fired = False
            return
        self.on_click()

    def close(self) -> None:
        for device in (self.button, self.encoder.clk, self.encoder.dt):
            try:
                device.close()
            except Exception:
                pass


def open_knob(pins: Ky040Pins, hold_seconds: float, on_step, on_click, on_hold, long_hold_seconds: float = 0.0, on_long_hold=None):
    """The quiet kernel-based watcher (gpio_edges.py) unless the environment asks for gpiozero or the kernel will not have it."""
    if os.environ.get("PLAYBOX_KNOB_BACKEND", "").strip().lower() != "gpiozero":
        try:
            from .gpio_edges import KnobWatcher

            knob = KnobWatcher(
                pins.clk,
                pins.dt,
                pins.sw,
                on_step,
                on_click,
                on_hold,
                hold_seconds=hold_seconds,
                reversed=pins.reversed,
                long_hold_seconds=long_hold_seconds,
                on_long_hold=on_long_hold,
            )
            print(f"Knob on GPIO{pins.clk}/{pins.dt}/{pins.sw}: kernel edge watcher (no polling)")
            return knob
        except OSError as error:
            print(f"The kernel GPIO device could not be used for GPIO{pins.clk}/{pins.dt}/{pins.sw} ({error}); using gpiozero")
    return GpiozeroKnob(pins, hold_seconds, on_step, on_click, on_hold, long_hold_seconds, on_long_hold)


class NavigationRotaryInput:
    def __init__(
        self,
        events: queue.SimpleQueue[InputEvent],
        nav: Ky040Pins = Ky040Pins(clk=5, dt=6, sw=13),
        nav_hold_seconds: int = 3,
    ) -> None:
        self.events = events
        self.knob = open_knob(
            nav,
            nav_hold_seconds,
            lambda step: events.put(InputEvent("nav", step)),
            lambda: events.put(InputEvent("nav_click")),
            lambda: events.put(InputEvent("nav_hold")),
        )

    def close(self) -> None:
        self.knob.close()


# Holding the Volume knob: at 3 seconds the screen shows the setup address; keep holding, and at 5 seconds the player powers off.
SETUP_ADDRESS_HOLD_SECONDS = 3
POWER_OFF_HOLD_SECONDS = 5


class VolumeRotaryInput:
    def __init__(
        self,
        events: queue.SimpleQueue[InputEvent],
        volume: Ky040Pins = Ky040Pins(clk=12, dt=16, sw=26),
        volume_hold_seconds: int = SETUP_ADDRESS_HOLD_SECONDS,
        power_off_hold_seconds: int = POWER_OFF_HOLD_SECONDS,
    ) -> None:
        self.events = events
        # Set (from the knob's thread) when the knob has been held long enough to power off. The display loop checks it every pass,
        # whatever it is showing (a game or video included), instead of waiting its turn behind the other input events.
        self.power_off_requested = threading.Event()
        self.knob = open_knob(
            volume,
            volume_hold_seconds,
            lambda step: events.put(InputEvent("volume", step)),
            lambda: events.put(InputEvent("volume_click")),
            lambda: events.put(InputEvent("show_ip")),
            long_hold_seconds=power_off_hold_seconds,
            on_long_hold=self.power_off_requested.set,
        )

    def close(self) -> None:
        self.knob.close()


class QuadratureInput:
    transitions = {
        (0b00, 0b01): 1,
        (0b01, 0b11): 1,
        (0b11, 0b10): 1,
        (0b10, 0b00): 1,
        (0b00, 0b10): -1,
        (0b10, 0b11): -1,
        (0b11, 0b01): -1,
        (0b01, 0b00): -1,
    }

    def __init__(
        self,
        clk_pin: int,
        dt_pin: int,
        on_step,
        steps_per_detent: int = 4,
        reversed: bool = False,
    ) -> None:
        from gpiozero import DigitalInputDevice

        self.clk = DigitalInputDevice(clk_pin, pull_up=True, bounce_time=0.001)
        self.dt = DigitalInputDevice(dt_pin, pull_up=True, bounce_time=0.001)
        self.on_step = on_step
        self.steps_per_detent = steps_per_detent
        self.reversed = reversed
        self.accumulator = 0
        self.previous = self.state
        self.clk.when_activated = self.changed
        self.clk.when_deactivated = self.changed
        self.dt.when_activated = self.changed
        self.dt.when_deactivated = self.changed

    @property
    def state(self) -> int:
        return (int(self.clk.value) << 1) | int(self.dt.value)

    def changed(self) -> None:
        current = self.state
        delta = self.transitions.get((self.previous, current), 0)
        self.previous = current
        if not delta:
            return
        self.accumulator += delta
        if abs(self.accumulator) >= self.steps_per_detent:
            step = 1 if self.accumulator > 0 else -1
            self.on_step(-step if self.reversed else step)
            self.accumulator = 0


def load_font(image_font_module, size: int, label: str = "display"):
    override = os.environ.get("PLAYBOX_FONT_PATH")  # for trying the screens on a computer that lacks DejaVu
    paths = ([override] if override else []) + [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    candidates = [Path(path) for path in paths]
    font_root = Path("/usr/share/fonts")
    if font_root.exists():
        candidates.extend(font_root.rglob("*Sans*Bold*.ttf"))
        candidates.extend(font_root.rglob("*Sans*.ttf"))

    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            font = image_font_module.truetype(str(path), size=size)
            print(f"Loaded {label} font {path} at size {size}")
            return font
        except OSError:
            pass
    print(f"Could not find a scalable {label} font; using PIL default at requested size {size}")
    return image_font_module.load_default()


def fit_text(draw, text: str, font, max_width: int) -> str:
    text = display_safe_text(text)
    if text_width(draw, text, font) <= max_width:
        return text
    ellipsis = "..."
    trimmed = text
    while trimmed and text_width(draw, trimmed + ellipsis, font) > max_width:
        trimmed = trimmed[:-1]
    return trimmed + ellipsis


def text_width(draw, text: str, font) -> int:
    text = display_safe_text(text)
    left, _top, right, _bottom = text_bbox(draw, text, font)
    return right - left


# Measuring text is as slow as drawing it, and every redraw measures the same few strings again.
_TEXT_BBOX_CACHE_ATTRIBUTE = "_playbox_text_bbox_cache"
_TEXT_BBOX_CACHE_LIMIT = 1024


def text_bbox(draw, text: str, font) -> tuple[int, int, int, int]:
    """`draw.textbbox((0, 0), text, font=font)`, remembered per drawing surface."""
    try:
        cache = draw.__dict__.setdefault(_TEXT_BBOX_CACHE_ATTRIBUTE, {})
    except AttributeError:  # an object without a __dict__ cannot hold a cache
        return draw.textbbox((0, 0), text, font=font)
    key = (font, text)
    box = cache.get(key)
    if box is None:
        box = tuple(draw.textbbox((0, 0), text, font=font))
        if len(cache) >= _TEXT_BBOX_CACHE_LIMIT:
            cache.clear()
        cache[key] = box
    return box


_SAFE_TEXT_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u02bc": "'",
        "\uff07": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2033": '"',
        "\uff02": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u00a0": " ",
    }
)


def display_safe_text(text: str) -> str:
    if text.isascii():  # nothing below changes plain ASCII, and nearly all text is
        return text
    translated = text.translate(_SAFE_TEXT_TABLE)
    characters = list(translated)
    for index, character in enumerate(characters):
        if character != "\ufffd":
            continue
        previous = characters[index - 1] if index > 0 else ""
        following = characters[index + 1] if index + 1 < len(characters) else ""
        characters[index] = "'" if previous.isalnum() and following.isalnum() else "?"
    return "".join(characters)
