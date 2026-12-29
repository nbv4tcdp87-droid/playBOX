"""Bluetooth and USB gamepads, media remotes and keyboards as controls for video playback.

The Linux evdev interface (`/dev/input/event*`) is read by a background thread; every press that means something becomes an
`InputEvent` handed to the callback. `tv_session.VideoSession` is the only user: it feeds these events into the same
menu the two knobs drive, so a gamepad or a TV-style remote does what the Select and Volume knobs do. Games do not use it
(RetroArch reads gamepads itself).

Events produced (name, steps):
  nav -1/+1            D-pad or left stick left/right, left/right arrow keys
  volume +1/-1         D-pad or left stick up/down, up/down arrow keys, volume keys
  volume_click         mute key
  nav_click            A (BTN_SOUTH), Enter, OK
  pause_toggle         B (BTN_EAST), Start, play/pause/play-only/pause-only keys
  seek -1/+1           shoulder buttons L/R, rewind/fast-forward and previous/next keys (10 seconds each)
  exit                 Select and Start together, BTN_MODE held, the stop key

`python3-evdev` is an optional import. Without it `start()` logs one line and does nothing, so the module can be
imported and tested on a computer that has no evdev.
"""
from __future__ import annotations

import logging
import select
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .appliance_io import InputEvent

log = logging.getLogger(__name__)

# Linux input event codes (include/uapi/linux/input-event-codes.h). These numbers are kernel ABI and never change, so
# the mapping below does not depend on the evdev module's own `ecodes` table.
EV_KEY = 0x01
EV_ABS = 0x03

KEY_ENTER = 28
KEY_KPENTER = 96
KEY_UP = 103
KEY_LEFT = 105
KEY_RIGHT = 106
KEY_DOWN = 108
KEY_MUTE = 113
KEY_VOLUMEDOWN = 114
KEY_VOLUMEUP = 115
KEY_PAUSE = 119
KEY_STOP = 128
KEY_NEXTSONG = 163
KEY_PLAYPAUSE = 164
KEY_PREVIOUSSONG = 165
KEY_STOPCD = 166
KEY_REWIND = 168
KEY_PLAY = 207
KEY_FASTFORWARD = 208
KEY_OK = 0x160

BTN_SOUTH = 0x130  # A on an Xbox-style pad
BTN_EAST = 0x131  # B
BTN_TL = 0x136
BTN_TR = 0x137
BTN_SELECT = 0x13A
BTN_START = 0x13B
BTN_MODE = 0x13C
BTN_DPAD_UP = 0x220
BTN_DPAD_DOWN = 0x221
BTN_DPAD_LEFT = 0x222
BTN_DPAD_RIGHT = 0x223

ABS_X = 0x00
ABS_Y = 0x01
ABS_HAT0X = 0x10
ABS_HAT0Y = 0x11

# One press (value 1) of these keys or buttons makes this event.
KEY_ACTIONS: Dict[int, Tuple[str, int]] = {
    KEY_LEFT: ("nav", -1),
    BTN_DPAD_LEFT: ("nav", -1),
    KEY_RIGHT: ("nav", 1),
    BTN_DPAD_RIGHT: ("nav", 1),
    KEY_UP: ("volume", 1),
    BTN_DPAD_UP: ("volume", 1),
    KEY_DOWN: ("volume", -1),
    BTN_DPAD_DOWN: ("volume", -1),
    KEY_VOLUMEUP: ("volume", 1),
    KEY_VOLUMEDOWN: ("volume", -1),
    KEY_MUTE: ("volume_click", 0),
    BTN_SOUTH: ("nav_click", 0),
    KEY_ENTER: ("nav_click", 0),
    KEY_KPENTER: ("nav_click", 0),
    KEY_OK: ("nav_click", 0),
    BTN_EAST: ("pause_toggle", 0),
    BTN_START: ("pause_toggle", 0),  # Select + Start together is "exit" instead; see PadMapper
    KEY_PLAYPAUSE: ("pause_toggle", 0),
    KEY_PLAY: ("pause_toggle", 0),
    KEY_PAUSE: ("pause_toggle", 0),
    BTN_TL: ("seek", -1),
    KEY_REWIND: ("seek", -1),
    KEY_PREVIOUSSONG: ("seek", -1),
    BTN_TR: ("seek", 1),
    KEY_FASTFORWARD: ("seek", 1),
    KEY_NEXTSONG: ("seek", 1),
    KEY_STOP: ("exit", 0),
    KEY_STOPCD: ("exit", 0),
}
# Held keys the kernel auto-repeats (value 2) and that should keep moving something while held.
REPEATING_KEYS = frozenset({
    KEY_LEFT, KEY_RIGHT, KEY_UP, KEY_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT, BTN_DPAD_UP, BTN_DPAD_DOWN,
    KEY_VOLUMEUP, KEY_VOLUMEDOWN,
})
# Buttons that are not in KEY_ACTIONS but still make a device worth opening.
COMBO_KEYS = frozenset({BTN_SELECT, BTN_START, BTN_MODE})
INTERESTING_KEYS = frozenset(KEY_ACTIONS) | COMBO_KEYS

# Stick or D-pad axes (hats are -1/0/1). Horizontal moves the menu; vertical is volume (up is the smaller number).
HORIZONTAL_AXES = frozenset({ABS_X, ABS_HAT0X})
VERTICAL_AXES = frozenset({ABS_Y, ABS_HAT0Y})
AXIS_PRESS_FRACTION = 0.5  # beyond half of the travel counts as pressed ...
AXIS_RELEASE_FRACTION = 0.3  # ... and it must come back inside 30% to count as released (a little hysteresis)

AXIS_REPEAT_DELAY = 0.45
AXIS_REPEAT_INTERVAL = 0.15
MODE_HOLD_SECONDS = 2.0
SCAN_INTERVAL_SECONDS = 3.0
POLL_TIMEOUT_SECONDS = 0.2


class PadMapper:
    """Turns raw (type, code, value) events from one device into InputEvents. Pure logic: no I/O, easy to test."""

    def __init__(
        self,
        emit: Callable[[InputEvent], None],
        axis_ranges: Optional[Dict[int, Tuple[int, int]]] = None,
        repeat_delay: float = AXIS_REPEAT_DELAY,
        repeat_interval: float = AXIS_REPEAT_INTERVAL,
        mode_hold: float = MODE_HOLD_SECONDS,
    ) -> None:
        self._emit = emit
        self._axis_ranges = dict(axis_ranges or {})
        self._repeat_delay = repeat_delay
        self._repeat_interval = repeat_interval
        self._mode_hold = mode_hold
        self._held: set = set()
        self._axis_direction: Dict[int, int] = {}
        self._axis_next_repeat: Dict[int, float] = {}
        self._mode_down_at: Optional[float] = None
        self._mode_fired = False

    def handle(self, event_type: int, code: int, value: int, now: float) -> None:
        if event_type == EV_KEY:
            self._handle_key(code, value, now)
        elif event_type == EV_ABS and (code in HORIZONTAL_AXES or code in VERTICAL_AXES):
            self._handle_axis(code, value, now)

    def tick(self, now: float) -> None:
        """Called regularly: auto-repeat for a held stick or D-pad, and the BTN_MODE long press."""
        for code, direction in list(self._axis_direction.items()):
            if direction and now >= self._axis_next_repeat.get(code, now + 1):
                self._send_direction(code, direction)
                due = self._axis_next_repeat[code] + self._repeat_interval
                self._axis_next_repeat[code] = due if due > now else now + self._repeat_interval
        if self._mode_down_at is not None and not self._mode_fired and now - self._mode_down_at >= self._mode_hold:
            self._mode_fired = True
            self._emit(InputEvent("exit"))

    def _handle_key(self, code: int, value: int, now: float) -> None:
        if value == 0:
            self._held.discard(code)
            if code == BTN_MODE:
                self._mode_down_at = None
                self._mode_fired = False
            return
        if value == 2:  # the kernel's own auto-repeat
            if code in REPEATING_KEYS:
                self._emit_action(code)
            return
        if value != 1:
            return
        self._held.add(code)
        if code == BTN_MODE:
            self._mode_down_at = now
            self._mode_fired = False
        elif code == BTN_SELECT:
            if BTN_START in self._held:
                self._emit(InputEvent("exit"))
        elif code == BTN_START and BTN_SELECT in self._held:
            self._emit(InputEvent("exit"))
        elif code in KEY_ACTIONS:
            self._emit_action(code)

    def _emit_action(self, code: int) -> None:
        name, steps = KEY_ACTIONS[code]
        self._emit(InputEvent(name, steps))

    def _handle_axis(self, code: int, value: int, now: float) -> None:
        lo, hi = self._axis_ranges.get(code, (-1, 1) if code in (ABS_HAT0X, ABS_HAT0Y) else (-32768, 32767))
        half = (hi - lo) / 2.0
        if half <= 0:
            return
        fraction = (value - (hi + lo) / 2.0) / half
        previous = self._axis_direction.get(code, 0)
        if previous and fraction * previous > AXIS_RELEASE_FRACTION:
            return  # still held in the same direction
        if fraction <= -AXIS_PRESS_FRACTION:
            direction = -1
        elif fraction >= AXIS_PRESS_FRACTION:
            direction = 1
        else:
            direction = 0
        if direction == previous:
            return
        self._axis_direction[code] = direction
        if direction:
            self._send_direction(code, direction)
            self._axis_next_repeat[code] = now + self._repeat_delay
        else:
            self._axis_next_repeat.pop(code, None)

    def _send_direction(self, code: int, direction: int) -> None:
        if code in HORIZONTAL_AXES:
            self._emit(InputEvent("nav", direction))
        else:  # a stick pushed up reports the smaller number
            self._emit(InputEvent("volume", -direction))


def _import_evdev() -> Optional[Any]:
    try:
        import evdev  # type: ignore[import-not-found]
    except ImportError:
        return None
    return evdev


class _OpenDevice:
    def __init__(self, path: str, device: Any, mapper: PadMapper) -> None:
        self.path = path
        self.device = device
        self.mapper = mapper


class GamepadInput:
    """Reads every gamepad, remote and keyboard it can open and reports their buttons as InputEvents.

    `put` is called from the reader thread; give it something thread-safe (a queue or deque append).
    `loader` returns the evdev module (or None): tests pass a fake. The directory is rescanned every few seconds, so a
    controller connected later is picked up and one that is unplugged is dropped.
    """

    def __init__(
        self,
        put: Callable[[InputEvent], None],
        loader: Callable[[], Optional[Any]] = _import_evdev,
        scan_interval: float = SCAN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        selector: Callable[..., Any] = select.select,
    ) -> None:
        self._put = put
        self._loader = loader
        self._scan_interval = scan_interval
        self._clock = clock
        self._selector = selector
        self._evdev: Optional[Any] = None
        self._devices: Dict[str, _OpenDevice] = {}
        self._ignored: set = set()
        self._next_scan = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._missing_reported = False

    @property
    def device_paths(self) -> List[str]:
        return sorted(self._devices)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._evdev = self._loader()
        if self._evdev is None:
            if not self._missing_reported:
                self._missing_reported = True
                log.warning("python3-evdev is not installed: gamepads and remotes are not available for video")
            return
        self._stop.clear()
        self._next_scan = 0.0
        self._thread = threading.Thread(target=self._run, name="tv-gamepad-input", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None
        for path in list(self._devices):
            self._drop(path, "closing")
        self._ignored.clear()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once(self._clock(), POLL_TIMEOUT_SECONDS)
            except Exception:  # the reader must survive anything a strange device does
                log.exception("Gamepad reader error")
                self._stop.wait(0.5)

    def poll_once(self, now: float, timeout: float = 0.0) -> None:
        """One round: rescan when due, read whatever is waiting (for up to `timeout` seconds), repeat held buttons."""
        if self._evdev is None:
            self._evdev = self._loader()
            if self._evdev is None:
                return
        if now >= self._next_scan:
            self._next_scan = now + self._scan_interval
            self._rescan()
        by_fd: Dict[Any, _OpenDevice] = {}
        for entry in list(self._devices.values()):
            try:
                by_fd[entry.device.fd] = entry
            except (OSError, AttributeError, ValueError):
                self._drop(entry.path, "unreadable")
        if by_fd:
            try:
                readable, _, _ = self._selector(list(by_fd), [], [], timeout)
            except (OSError, ValueError):
                # a descriptor went bad between listing and select: find which one and carry on
                readable = []
                for fd, entry in by_fd.items():
                    try:
                        self._selector([fd], [], [], 0)
                    except (OSError, ValueError):
                        self._drop(entry.path, "unreadable")
            for fd in readable:
                self._read(by_fd[fd], now)
        elif timeout > 0:
            self._stop.wait(timeout)
        for entry in list(self._devices.values()):
            entry.mapper.tick(now)

    def _read(self, entry: _OpenDevice, now: float) -> None:
        try:
            for event in list(entry.device.read()):
                entry.mapper.handle(event.type, event.code, event.value, now)
        except BlockingIOError:
            return
        except OSError:  # unplugged (ENODEV) or the node went away
            self._drop(entry.path, "unplugged")

    def _rescan(self) -> None:
        evdev = self._evdev
        try:
            paths = list(evdev.list_devices())
        except Exception:
            log.debug("Could not list /dev/input", exc_info=True)
            paths = []
        present = set(paths)
        for path in list(self._devices):
            if path not in present:
                self._drop(path, "removed")
        self._ignored &= present
        for path in paths:
            if path in self._devices or path in self._ignored:
                continue
            self._open(path)

    def _open(self, path: str) -> None:
        try:
            device = self._evdev.InputDevice(path)
        except PermissionError:
            self._ignored.add(path)
            log.warning("No permission to read %s (the player's user must be in the 'input' group)", path)
            return
        except OSError:
            return  # vanished between listing and opening: the next scan will see
        try:
            capabilities = device.capabilities()
        except Exception:
            self._close_device(device)
            self._ignored.add(path)
            return
        keys = set(capabilities.get(EV_KEY, []))
        if not keys & INTERESTING_KEYS:
            self._close_device(device)
            self._ignored.add(path)
            return
        mapper = PadMapper(self._deliver, axis_ranges=_axis_ranges(capabilities))
        self._devices[path] = _OpenDevice(path, device, mapper)
        log.info("Gamepad input from %s (%s)", path, getattr(device, "name", "unknown"))

    def _deliver(self, event: InputEvent) -> None:
        try:
            self._put(event)
        except Exception:
            log.exception("Gamepad event callback failed")

    def _drop(self, path: str, reason: str) -> None:
        entry = self._devices.pop(path, None)
        if entry is None:
            return
        log.info("Gamepad input from %s ended (%s)", path, reason)
        self._close_device(entry.device)

    @staticmethod
    def _close_device(device: Any) -> None:
        try:
            device.close()
        except Exception:
            pass


def _axis_ranges(capabilities: Dict[int, Iterable[Any]]) -> Dict[int, Tuple[int, int]]:
    ranges: Dict[int, Tuple[int, int]] = {}
    for entry in capabilities.get(EV_ABS, []):
        try:
            code, info = entry
            ranges[int(code)] = (int(info.min), int(info.max))
        except (TypeError, ValueError, AttributeError):
            continue  # capabilities listed without ranges: the mapper assumes the usual ones
    return ranges
