"""Quiet edge detection for the knobs, straight from the kernel's GPIO character device.

Why this exists: gpiozero (through its lgpio library) watches a pin for edges with a native thread that polls about 1,800
times a second as soon as ONE pin has an edge callback, whatever the debounce setting. Measured on the Pi on 12 December
2026 on spare pins: 0.2 wake-ups a second with no pins, 1,780 to 1,824 with any input that had a callback. That thread kept
the CPU from ever resting and was by far the biggest cost of an idle player.

Here each knob (its two encoder lines and its button) is one request to /dev/gpiochip0 through the kernel's GPIO v2
interface, with edge detection and the pull-up asked for, and the kernel doing the debouncing. One thread per knob sleeps in
poll() on the request's file descriptor and wakes only for an edge (or, while a button is held down, for the moment the hold
counts as long enough). The constants and the layout of the structures are those of /usr/include/linux/gpio.h on the Pi
(kernel 6.12, read on 12 December 2026); nothing needs installing.

`PLAYBOX_KNOB_BACKEND=gpiozero` in the display service's environment brings the old way back.
"""

from __future__ import annotations

import errno
import fcntl
import os
import select
import struct
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Callable

GPIO_CHIP = "/dev/gpiochip0"
GPIO_MAX_NAME_SIZE = 32
GPIO_V2_LINES_MAX = 64
GPIO_V2_LINE_NUM_ATTRS_MAX = 10

# gpio_v2_line_flag
FLAG_INPUT = 1 << 2
FLAG_OUTPUT = 1 << 3
FLAG_EDGE_RISING = 1 << 4
FLAG_EDGE_FALLING = 1 << 5
FLAG_BIAS_PULL_UP = 1 << 8
FLAG_BIAS_PULL_DOWN = 1 << 9
# gpio_v2_line_attr_id
ATTR_ID_DEBOUNCE = 3
# gpio_v2_line_event_id
EVENT_RISING_EDGE = 1
EVENT_FALLING_EDGE = 2

# struct gpio_v2_line_attribute { u32 id; u32 padding; u64 value (a union) } and gpio_v2_line_config_attribute { attr; u64 mask }
ATTRIBUTE = struct.Struct("<IIQQ")
# struct gpio_v2_line_config { u64 flags; u32 num_attrs; u32 padding[5]; attrs[10] }
CONFIG_HEAD = struct.Struct("<QI5I")
# struct gpio_v2_line_request tail { u32 num_lines; u32 event_buffer_size; u32 padding[5]; s32 fd }
REQUEST_TAIL = struct.Struct("<II5Ii")
# struct gpio_v2_line_values { u64 bits; u64 mask }
VALUES = struct.Struct("<QQ")
# struct gpio_v2_line_event { u64 timestamp_ns; u32 id; u32 offset; u32 seqno; u32 line_seqno; u32 padding[6] }
EVENT = struct.Struct("<QIIII6I")

CONFIG_SIZE = CONFIG_HEAD.size + GPIO_V2_LINE_NUM_ATTRS_MAX * ATTRIBUTE.size  # 272
REQUEST_SIZE = GPIO_V2_LINES_MAX * 4 + GPIO_MAX_NAME_SIZE + CONFIG_SIZE + REQUEST_TAIL.size  # 592
EVENT_SIZE = EVENT.size  # 48


def _iowr(kind: int, number: int, size: int) -> int:
    """_IOWR() as the kernel's headers define it for arm and arm64 (and x86): direction 3 in the top two bits."""
    return (3 << 30) | (size << 16) | (kind << 8) | number


GPIO_V2_GET_LINE_IOCTL = _iowr(0xB4, 0x07, REQUEST_SIZE)  # 0xC250B407
GPIO_V2_LINE_GET_VALUES_IOCTL = _iowr(0xB4, 0x0E, VALUES.size)  # 0xC010B40E
GPIO_V2_LINE_SET_VALUES_IOCTL = _iowr(0xB4, 0x0F, VALUES.size)  # 0xC010B40F

# The kernel filters contact bounce itself (in software when the chip has no hardware for it), as lgpio did.
ENCODER_DEBOUNCE_US = 1000
BUTTON_DEBOUNCE_US = 50000
EDGE_INPUT_FLAGS = FLAG_INPUT | FLAG_EDGE_RISING | FLAG_EDGE_FALLING | FLAG_BIAS_PULL_UP

# What one step of a quadrature encoder looks like, from the two-bit state (clk << 1 | dt) before and after.
TRANSITIONS = {
    (0b00, 0b01): 1,
    (0b01, 0b11): 1,
    (0b11, 0b10): 1,
    (0b10, 0b00): 1,
    (0b00, 0b10): -1,
    (0b10, 0b11): -1,
    (0b11, 0b01): -1,
    (0b01, 0b00): -1,
}


@dataclass(frozen=True)
class LineEvent:
    timestamp_ns: int
    rising: bool
    offset: int


def pack_line_request(
    offsets: list[int],
    flags: int = EDGE_INPUT_FLAGS,
    debounce_us: dict[int, int] | None = None,
    consumer: str = "playbox",
) -> bytearray:
    """The bytes of a struct gpio_v2_line_request for these lines, all with the same flags; lines with the same debounce
    period share one attribute (its mask has a bit for each line, counted by place in `offsets`)."""
    if not offsets or len(offsets) > GPIO_V2_LINES_MAX:
        raise ValueError("a request needs between 1 and 64 lines")
    masks: dict[int, int] = {}
    for index, offset in enumerate(offsets):
        period = (debounce_us or {}).get(offset, 0)
        if period:
            masks[period] = masks.get(period, 0) | (1 << index)
    if len(masks) > GPIO_V2_LINE_NUM_ATTRS_MAX:
        raise ValueError("too many different debounce periods")
    attributes = b"".join(ATTRIBUTE.pack(ATTR_ID_DEBOUNCE, 0, period, mask) for period, mask in masks.items())
    attributes = attributes.ljust(GPIO_V2_LINE_NUM_ATTRS_MAX * ATTRIBUTE.size, b"\0")
    config = CONFIG_HEAD.pack(flags, len(masks), 0, 0, 0, 0, 0) + attributes
    offsets_bytes = struct.pack(f"<{GPIO_V2_LINES_MAX}I", *offsets, *([0] * (GPIO_V2_LINES_MAX - len(offsets))))
    consumer_bytes = consumer.encode("ascii", "replace")[: GPIO_MAX_NAME_SIZE - 1].ljust(GPIO_MAX_NAME_SIZE, b"\0")
    tail = REQUEST_TAIL.pack(len(offsets), 0, 0, 0, 0, 0, 0, 0)
    request = offsets_bytes + consumer_bytes + config + tail
    if len(request) != REQUEST_SIZE:  # a mistake in the layout above would otherwise be a silent kernel error
        raise AssertionError(f"line request is {len(request)} bytes, the kernel expects {REQUEST_SIZE}")
    return bytearray(request)


class GpioLines:
    """The file descriptor of one line request: events to read, the lines' levels to ask for."""

    def __init__(self, fd: int, offsets: list[int]) -> None:
        self.fd = fd
        self.offsets = list(offsets)

    def read_events(self) -> list[LineEvent]:
        try:
            data = os.read(self.fd, EVENT_SIZE * 16)
        except BlockingIOError:
            return []
        events = []
        for start in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
            timestamp, kind, offset, _seqno, _line_seqno, *_padding = EVENT.unpack_from(data, start)
            events.append(LineEvent(timestamp, kind == EVENT_RISING_EDGE, offset))
        return events

    def values(self) -> dict[int, int]:
        mask = (1 << len(self.offsets)) - 1
        buffer = bytearray(VALUES.pack(0, mask))
        fcntl.ioctl(self.fd, GPIO_V2_LINE_GET_VALUES_IOCTL, buffer, True)
        bits, _mask = VALUES.unpack(buffer)
        return {offset: (bits >> index) & 1 for index, offset in enumerate(self.offsets)}

    def set_all(self, high: bool) -> None:
        """Drive every line of the request high or low (it must have been asked for with FLAG_OUTPUT, which starts low)."""
        mask = (1 << len(self.offsets)) - 1
        fcntl.ioctl(self.fd, GPIO_V2_LINE_SET_VALUES_IOCTL, bytearray(VALUES.pack(mask if high else 0, mask)), True)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


def request_lines(
    offsets: list[int],
    flags: int = EDGE_INPUT_FLAGS,
    debounce_us: dict[int, int] | None = None,
    chip_path: str = GPIO_CHIP,
    consumer: str = "playbox",
) -> GpioLines:
    request = pack_line_request(offsets, flags, debounce_us, consumer)
    chip = os.open(chip_path, os.O_RDWR | os.O_CLOEXEC)
    try:
        fcntl.ioctl(chip, GPIO_V2_GET_LINE_IOCTL, request, True)
    finally:
        os.close(chip)
    (fd,) = struct.unpack_from("<i", request, REQUEST_SIZE - 4)
    os.set_blocking(fd, False)
    return GpioLines(fd, offsets)


class LevelInput:
    """One pin that is only READ, never watched for edges.

    gpiozero's DigitalInputDevice always turns edge detection on, and lgpio then keeps a native thread polling about 1,800
    times a second for as long as one such pin exists (see the note on GpiozeroKnob in appliance_io.py). A pin that is
    only read now and then (the e-paper's BUSY line, a charger board's low-battery output) has no need for that, so it is
    requested from the kernel as a plain input with a bias resistor and no events: the level is one ioctl away and nothing
    wakes up in between. `pull_up` follows gpiozero's meaning: the pin's bias is up, and `is_active` is true while the pin is
    pulled LOW (a pull-down bias is active while the pin is HIGH).
    """

    def __init__(self, pin: int, pull_up: bool = True, chip_path: str = GPIO_CHIP) -> None:
        self.pin = pin
        self.pull_up = pull_up
        bias = FLAG_BIAS_PULL_UP if pull_up else FLAG_BIAS_PULL_DOWN
        self._lines = request_lines([pin], FLAG_INPUT | bias, None, chip_path)

    @property
    def level(self) -> int:
        """The pin's level right now: 1 for high, 0 for low."""
        return self._lines.values()[self.pin]

    @property
    def is_active(self) -> bool:
        return self.level == (0 if self.pull_up else 1)

    def close(self) -> None:
        self._lines.close()


class _GpiozeroLevel:
    """The same four members on gpiozero's DigitalInputDevice, for a machine whose kernel GPIO device cannot be used."""

    def __init__(self, pin: int, pull_up: bool) -> None:
        from gpiozero import DigitalInputDevice

        self.pin = pin
        self.pull_up = pull_up
        self._device = DigitalInputDevice(pin, pull_up=pull_up)

    @property
    def level(self) -> int:
        value = int(self._device.value)  # gpiozero's value is 1 while the pin is active
        return 1 - value if self.pull_up else value

    @property
    def is_active(self) -> bool:
        return bool(self._device.value)

    def close(self) -> None:
        self._device.close()


def open_level_input(pin: int, pull_up: bool = True):
    """A LevelInput on the kernel's GPIO device, or the gpiozero one when that cannot be opened (no chip, no permission)."""
    try:
        return LevelInput(pin, pull_up)
    except OSError as error:
        print(f"The kernel GPIO device could not be used for GPIO{pin} ({error}); using gpiozero")
        return _GpiozeroLevel(pin, pull_up)


class KnobWatcher:
    """One KY-040: the two encoder lines and the push button, handled by one thread that sleeps until the kernel has an edge.

    on_step(+1 or -1) is called once per detent, on_click() when the button is released after a short press, on_hold() once
    when it has been held for hold_seconds (the release after that is not a click). The button is wired to ground with the
    pull-up on, so a falling edge is a press. A knob can have a second, longer stage: on_long_hold() is called once more when
    the same press has lasted long_hold_seconds (so a press of that length calls on_hold() and then on_long_hold()).
    """

    def __init__(
        self,
        clk: int,
        dt: int,
        sw: int,
        on_step: Callable[[int], None],
        on_click: Callable[[], None],
        on_hold: Callable[[], None],
        hold_seconds: float = 3.0,
        reversed: bool = False,
        steps_per_detent: int = 4,
        lines_factory: Callable[..., GpioLines] = request_lines,
        clock: Callable[[], float] = time.monotonic,
        long_hold_seconds: float = 0.0,
        on_long_hold: Callable[[], None] | None = None,
    ) -> None:
        if on_long_hold is not None and not (hold_seconds > 0 and long_hold_seconds > hold_seconds):
            raise ValueError("the long hold must be longer than the hold, which must be longer than zero")
        self.clk, self.dt, self.sw = clk, dt, sw
        self.on_step, self.on_click, self.on_hold = on_step, on_click, on_hold
        self.on_long_hold = on_long_hold
        self.long_hold_seconds = long_hold_seconds
        self.hold_seconds = hold_seconds
        self.reversed = reversed
        self.steps_per_detent = steps_per_detent
        self.clock = clock
        offsets = [clk, dt, sw]
        debounce = {clk: ENCODER_DEBOUNCE_US, dt: ENCODER_DEBOUNCE_US, sw: BUTTON_DEBOUNCE_US}
        try:
            self._lines = lines_factory(offsets, EDGE_INPUT_FLAGS, debounce)
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
                raise
            print(f"The kernel would not debounce GPIO{clk}/{dt}/{sw} ({error}); watching them without it")
            self._lines = lines_factory(offsets, EDGE_INPUT_FLAGS, {})
        self._levels = self._lines.values()
        self._previous = self._state()
        self._accumulator = 0
        self._pressed = False
        self._hold_fired = False
        self._hold_deadline: float | None = None
        self._press_at = 0.0
        self._stage = 0  # 0: pressed, nothing fired yet; 1: on_hold has fired
        self._stopping = False
        self._wake_read, self._wake_write = os.pipe()
        os.set_blocking(self._wake_read, False)
        self._thread = threading.Thread(target=self._run, name=f"knob-gpio{sw}", daemon=True)
        self._thread.start()

    # -- the thread
    def _state(self) -> int:
        return (self._levels.get(self.clk, 1) << 1) | self._levels.get(self.dt, 1)

    def _timeout_ms(self) -> int | None:
        """How long poll() may sleep: for ever when nothing is pending, which is nearly always."""
        if self._hold_deadline is None:
            return None
        return max(0, int((self._hold_deadline - self.clock()) * 1000) + 1)

    def _run(self) -> None:
        poller = select.poll()
        poller.register(self._lines.fd, select.POLLIN)
        poller.register(self._wake_read, select.POLLIN)
        try:
            while not self._stopping:
                for fd, _mask in poller.poll(self._timeout_ms()):
                    if fd == self._wake_read:
                        return
                    for event in self._lines.read_events():
                        self._handle(event)
                self._check_hold()
        except Exception:
            print(f"The knob on GPIO{self.sw} stopped listening:")
            traceback.print_exc()

    def _handle(self, event: LineEvent) -> None:
        self._levels[event.offset] = 1 if event.rising else 0
        try:
            if event.offset in (self.clk, self.dt):
                self._decode()
            elif event.offset == self.sw:
                self._button(event.rising)
        except Exception:  # a failing handler must not end the listening
            print(f"The knob on GPIO{self.sw} could not act on an edge:")
            traceback.print_exc()

    def _decode(self) -> None:
        current = self._state()
        delta = TRANSITIONS.get((self._previous, current), 0)
        self._previous = current
        if not delta:
            return
        self._accumulator += delta
        if abs(self._accumulator) >= self.steps_per_detent:
            step = 1 if self._accumulator > 0 else -1
            self._accumulator = 0
            self.on_step(-step if self.reversed else step)

    def _button(self, rising: bool) -> None:
        if not rising:  # pressed
            if not self._pressed:
                self._pressed = True
                self._hold_fired = False
                self._stage = 0
                self._press_at = self.clock()
                if self.hold_seconds:
                    self._hold_deadline = self._press_at + self.hold_seconds
            return
        if not self._pressed:
            return
        self._pressed = False
        self._hold_deadline = None
        if self._hold_fired:
            self._hold_fired = False  # it was a hold, and the hold has been acted on
        else:
            self.on_click()

    def _check_hold(self) -> None:
        if self._hold_deadline is None or not self._pressed or self.clock() < self._hold_deadline:
            return
        if self._stage == 0:
            self._stage = 1
            self._hold_fired = True
            # a longer second stage is timed from the press, not from the first hold
            self._hold_deadline = self._press_at + self.long_hold_seconds if self.on_long_hold is not None else None
            action, what = self.on_hold, "a hold"
        else:
            self._hold_deadline = None
            action, what = self.on_long_hold, "a long hold"
        try:
            action()
        except Exception:
            print(f"The knob on GPIO{self.sw} could not act on {what}:")
            traceback.print_exc()

    def close(self) -> None:
        self._stopping = True
        try:
            os.write(self._wake_write, b"x")
        except OSError:
            pass
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._lines.close()
        for fd in (self._wake_read, self._wake_write):
            try:
                os.close(fd)
            except OSError:
                pass
