"""A guided "is this controller mapped properly?" test for the setup page.

The page lists the connected controllers (`list_gamepads`), starts a `GamepadTest` on one of them and polls
`snapshot()`: a checklist of every button and stick a standard controller sends, which ones have been seen, which one to
ask for next, and a short log of the raw events so an odd controller can be diagnosed by eye.

The setup web server runs as root, and while a TV session runs it is stopped, so nothing else is reading the controller
(RetroArch reads gamepads itself). The device is opened read-only and never grabbed. `python3-evdev` is installed only
with the installer's --with-tv option: without it every call reports a clear message instead of failing. Event codes are
the kernel's (`input-event-codes.h`) and named here, so nothing depends on evdev's own `ecodes` table.
"""
from __future__ import annotations

import logging
import math
import re
import select
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from .bluetooth_audio import CONTROLLER_NAME_MARKERS
from .gamepad_input import (
    ABS_HAT0X,
    ABS_HAT0Y,
    ABS_X,
    ABS_Y,
    AXIS_PRESS_FRACTION,
    AXIS_RELEASE_FRACTION,
    BTN_DPAD_DOWN,
    BTN_DPAD_LEFT,
    BTN_DPAD_RIGHT,
    BTN_DPAD_UP,
    BTN_EAST,
    BTN_MODE,
    BTN_SELECT,
    BTN_SOUTH,
    BTN_START,
    BTN_TL,
    BTN_TR,
    EV_ABS,
    EV_KEY,
    POLL_TIMEOUT_SECONDS,
    _axis_ranges,
    _import_evdev,
)

log = logging.getLogger(__name__)

# More kernel codes than gamepad_input needs.
BTN_NORTH = 0x133  # X on an Xbox-style pad (the legacy BTN_X)
BTN_WEST = 0x134  # Y (the legacy BTN_Y)
BTN_TL2 = 0x138
BTN_TR2 = 0x139
BTN_THUMBL = 0x13D
BTN_THUMBR = 0x13E
ABS_Z = 0x02
ABS_RX = 0x03
ABS_RY = 0x04
ABS_RZ = 0x05
ABS_THROTTLE = 0x06
ABS_GAS = 0x09
ABS_BRAKE = 0x0A

STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_FINISHED = "finished"
STATE_ERROR = "error"

DEFAULT_TEST_SECONDS = 120
MIN_TEST_SECONDS = 5
MAX_TEST_SECONDS = 600
UNKNOWN_EVENTS_KEPT = 8
LOG_EVENTS_KEPT = 30

EVDEV_MISSING_MESSAGE = (
    "The controller test needs python3-evdev, which is not installed. "
    "Run the installer again with --with-tv to add it."
)
DISCONNECTED_MESSAGE = "The controller was disconnected, so the test ended. Reconnect it and start again."

# /dev/input/event7 and nothing else: the path comes from a web form and is opened by a process running as root.
DEVICE_PATH_PATTERN = re.compile(r"/dev/input/event[0-9]+")

# A device is a game controller when it reports any of the BTN_GAMEPAD..BTN_THUMBR buttons ...
GAMEPAD_BUTTON_RANGE = range(0x130, 0x13F)
# ... or the older joystick buttons together with a stick axis (cheap USB pads), ...
JOYSTICK_BUTTON_RANGE = range(0x120, 0x130)
# ... or has a gamepad-like name and is not one of the things below.
GAMEPAD_NAME_MARKERS = tuple(marker for marker in CONTROLLER_NAME_MARKERS if marker != "remote") + (
    "joypad",
    "joystick",
    "playstation",
    "nintendo",
)
# Other input nodes that share a controller's name or live inside the Pi: a DualShock shows up as three devices (pad,
# motion sensors, touchpad), the HDMI port and the GPIO knobs make input devices too, and keyboards and mice are not pads.
IGNORED_NAME_MARKERS = (
    "keyboard",
    "mouse",
    "touchpad",
    "trackpad",
    "touchscreen",
    "motion sensor",
    "consumer control",
    "system control",
    "hdmi",
    "gpio",
    "rotary",
    "power button",
    "pwr_button",
    "sense hat",
)
IGNORED_NAME_WORDS = frozenset({"imu", "cec"})
LETTER_KEYS = range(16, 26)  # KEY_Q..KEY_P: a device with most of them is a keyboard

# ---- names for raw codes --------------------------------------------------------------------------------------------

KEY_NAMES: Dict[int, str] = {
    0x110: "BTN_LEFT", 0x111: "BTN_RIGHT", 0x112: "BTN_MIDDLE",
    0x120: "BTN_TRIGGER", 0x121: "BTN_THUMB", 0x122: "BTN_THUMB2", 0x123: "BTN_TOP", 0x124: "BTN_TOP2",
    0x125: "BTN_PINKIE", 0x126: "BTN_BASE", 0x127: "BTN_BASE2", 0x128: "BTN_BASE3", 0x129: "BTN_BASE4",
    0x12A: "BTN_BASE5", 0x12B: "BTN_BASE6", 0x12F: "BTN_DEAD",
    0x130: "BTN_SOUTH", 0x131: "BTN_EAST", 0x132: "BTN_C", 0x133: "BTN_NORTH", 0x134: "BTN_WEST", 0x135: "BTN_Z",
    0x136: "BTN_TL", 0x137: "BTN_TR", 0x138: "BTN_TL2", 0x139: "BTN_TR2", 0x13A: "BTN_SELECT", 0x13B: "BTN_START",
    0x13C: "BTN_MODE", 0x13D: "BTN_THUMBL", 0x13E: "BTN_THUMBR",
    0x220: "BTN_DPAD_UP", 0x221: "BTN_DPAD_DOWN", 0x222: "BTN_DPAD_LEFT", 0x223: "BTN_DPAD_RIGHT",
    28: "KEY_ENTER", 103: "KEY_UP", 105: "KEY_LEFT", 106: "KEY_RIGHT", 108: "KEY_DOWN", 113: "KEY_MUTE",
    114: "KEY_VOLUMEDOWN", 115: "KEY_VOLUMEUP", 119: "KEY_PAUSE", 128: "KEY_STOP", 163: "KEY_NEXTSONG",
    164: "KEY_PLAYPAUSE", 165: "KEY_PREVIOUSSONG", 168: "KEY_REWIND", 207: "KEY_PLAY", 208: "KEY_FASTFORWARD",
}
ABS_NAMES: Dict[int, str] = {
    0x00: "ABS_X", 0x01: "ABS_Y", 0x02: "ABS_Z", 0x03: "ABS_RX", 0x04: "ABS_RY", 0x05: "ABS_RZ",
    0x06: "ABS_THROTTLE", 0x07: "ABS_RUDDER", 0x08: "ABS_WHEEL", 0x09: "ABS_GAS", 0x0A: "ABS_BRAKE",
    0x10: "ABS_HAT0X", 0x11: "ABS_HAT0Y", 0x12: "ABS_HAT1X", 0x13: "ABS_HAT1Y", 0x14: "ABS_HAT2X",
    0x15: "ABS_HAT2Y", 0x16: "ABS_HAT3X", 0x17: "ABS_HAT3Y", 0x18: "ABS_PRESSURE", 0x19: "ABS_DISTANCE",
    0x20: "ABS_VOLUME", 0x28: "ABS_MISC",
}


def code_name(event_type: int, code: int) -> str:
    """BTN_SOUTH, ABS_HAT0X, ... or "code 0x2c0" for a code this table does not know."""
    table = ABS_NAMES if event_type == EV_ABS else KEY_NAMES
    return table.get(code, f"code 0x{code:x}")


# ---- what a standard controller sends --------------------------------------------------------------------------------

Alternative = Tuple[int, int, int]  # (event type, code, direction); a button's direction is 0, an axis' is -1 or +1


@dataclass(frozen=True)
class Control:
    id: str
    label: str  # short: it goes into "Not seen: L2, Select"
    hint: str  # what to ask the user to do
    role: str  # what this control does in the player's video menu ("" when it does nothing there)
    alternatives: Tuple[Alternative, ...]  # any one of these counts as this control
    optional: bool = False


def _button(code: int) -> Alternative:
    return (EV_KEY, code, 0)


def _axis(code: int, direction: int) -> Alternative:
    return (EV_ABS, code, direction)


def _stick(side: str, name: str, x: int, y: int, roles: Tuple[str, str, str, str]) -> Tuple[Control, ...]:
    return (
        Control(f"{side}stick_left", f"{name} stick left", f"Push the {name.lower()} stick all the way to the left.", roles[0], (_axis(x, -1),)),
        Control(f"{side}stick_right", f"{name} stick right", f"Push the {name.lower()} stick all the way to the right.", roles[1], (_axis(x, 1),)),
        Control(f"{side}stick_up", f"{name} stick up", f"Push the {name.lower()} stick all the way up.", roles[2], (_axis(y, -1),)),
        Control(f"{side}stick_down", f"{name} stick down", f"Push the {name.lower()} stick all the way down.", roles[3], (_axis(y, 1),)),
    )


# In the order the guided test asks for them. Roles follow KEY_ACTIONS in gamepad_input (the video menu): left/right
# move through the menu, up/down are volume, A selects, B and Start pause, L/R go back/forward 10 s, Select and Start
# together stop, holding Home stops.
EXPECTED_CONTROLS: Tuple[Control, ...] = (
    Control("a", "A", "Press the bottom face button (Xbox A, PlayStation cross).", "Select in the video menu", (_button(BTN_SOUTH),)),
    Control("b", "B", "Press the right face button (Xbox B, PlayStation circle).", "Pause or resume the video", (_button(BTN_EAST),)),
    Control("x", "X", "Press the left face button (Xbox X, PlayStation square).", "", (_button(BTN_NORTH),)),
    Control("y", "Y", "Press the top face button (Xbox Y, PlayStation triangle).", "", (_button(BTN_WEST),)),
    Control("l", "L", "Press the left shoulder button on top of the pad (L1, LB).", "Back 10 seconds", (_button(BTN_TL),)),
    Control("r", "R", "Press the right shoulder button on top of the pad (R1, RB).", "Forward 10 seconds", (_button(BTN_TR),)),
    Control("l2", "L2", "Pull the left trigger all the way in (L2, LT).", "", (_button(BTN_TL2), _axis(ABS_Z, 1))),
    Control("r2", "R2", "Pull the right trigger all the way in (R2, RT).", "", (_button(BTN_TR2), _axis(ABS_RZ, 1))),
    Control("select", "Select", "Press the small button left of the middle (Select, Back, View, Share).", "Stop the video, together with Start", (_button(BTN_SELECT),)),
    Control("start", "Start", "Press the small button right of the middle (Start, Menu, Options).", "Pause or resume the video (with Select: stop it)", (_button(BTN_START),)),
    Control("mode", "Home", "Press the big button in the middle (Home, Guide, Xbox, PS).", "Hold for 2 seconds to stop the video", (_button(BTN_MODE),), optional=True),
    Control("thumbl", "L3", "Click the left stick straight down.", "", (_button(BTN_THUMBL),), optional=True),
    Control("thumbr", "R3", "Click the right stick straight down.", "", (_button(BTN_THUMBR),), optional=True),
    Control("dpad_up", "D-pad up", "Press up on the D-pad.", "Volume up", (_axis(ABS_HAT0Y, -1), _button(BTN_DPAD_UP))),
    Control("dpad_down", "D-pad down", "Press down on the D-pad.", "Volume down", (_axis(ABS_HAT0Y, 1), _button(BTN_DPAD_DOWN))),
    Control("dpad_left", "D-pad left", "Press left on the D-pad.", "Move left in the video menu", (_axis(ABS_HAT0X, -1), _button(BTN_DPAD_LEFT))),
    Control("dpad_right", "D-pad right", "Press right on the D-pad.", "Move right in the video menu", (_axis(ABS_HAT0X, 1), _button(BTN_DPAD_RIGHT))),
    *_stick("l", "Left", ABS_X, ABS_Y, ("Move left in the video menu", "Move right in the video menu", "Volume up", "Volume down")),
    *_stick("r", "Right", ABS_RX, ABS_RY, ("", "", "", "")),
)



def _controls_by_event() -> Dict[Alternative, Tuple[str, ...]]:
    index: Dict[Alternative, Tuple[str, ...]] = {}
    for control in EXPECTED_CONTROLS:
        for alternative in control.alternatives:
            index[alternative] = index.get(alternative, ()) + (control.id,)
    return index


# Which controls an event (type, code, direction) counts for, and every (type, code) that any control accepts.
_CONTROLS_BY_EVENT = _controls_by_event()
KNOWN_CODES = frozenset((event_type, code) for event_type, code, _direction in _CONTROLS_BY_EVENT)

# Axes that are triggers on most pads: they rest at one end of their range, not in the middle.
TRIGGER_AXES = frozenset({ABS_Z, ABS_RZ, ABS_THROTTLE, ABS_GAS, ABS_BRAKE})
HAT_AXES = frozenset(range(0x10, 0x18))
TRIGGER_REST_FRACTION = 0.2  # an axis that starts within 20% of an end of its range is a trigger


def evdev_available(loader: Callable[[], Optional[Any]] = _import_evdev) -> bool:
    return loader() is not None


# ---- listing controllers ---------------------------------------------------------------------------------------------


def list_gamepads(loader: Callable[[], Optional[Any]] = _import_evdev) -> List[Dict[str, Any]]:
    """Connected game controllers as {"path", "name", "connected": True}; [] when evdev is missing. Never raises."""
    evdev = loader()
    if evdev is None:
        return []
    try:
        paths = list(evdev.list_devices())
    except Exception:
        log.debug("Could not list /dev/input", exc_info=True)
        return []
    pads = []
    for path in paths:
        try:
            device = evdev.InputDevice(path)
        except OSError:  # no permission, or it vanished between listing and opening
            continue
        try:
            name = str(getattr(device, "name", "") or "")
            if _looks_like_gamepad(name, device.capabilities()):
                pads.append({"path": path, "name": name or path, "connected": True})
        except Exception:
            log.debug("Could not read the capabilities of %s", path, exc_info=True)
        finally:
            _close_quietly(device)
    pads.sort(key=lambda pad: (pad["name"].lower(), _natural_key(pad["path"])))
    return pads


def _natural_key(text: str) -> List[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def _looks_like_gamepad(name: str, capabilities: Dict[int, Any]) -> bool:
    lower = name.lower()
    words = set(re.findall(r"[a-z0-9]+", lower))
    if any(marker in lower for marker in IGNORED_NAME_MARKERS) or words & IGNORED_NAME_WORDS:
        return False
    keys = _codes(capabilities, EV_KEY)
    axes = _codes(capabilities, EV_ABS)
    if len(keys.intersection(LETTER_KEYS)) >= 8:
        return False  # a keyboard
    if keys.intersection(GAMEPAD_BUTTON_RANGE):
        return True
    if keys.intersection(JOYSTICK_BUTTON_RANGE) and ABS_X in axes:
        return True
    return bool(keys or axes) and any(marker in lower for marker in GAMEPAD_NAME_MARKERS)


def _codes(capabilities: Dict[int, Any], event_type: int) -> Set[int]:
    """The codes a device reports for one event type; absolute axes come as (code, AbsInfo) pairs, keys as numbers."""
    codes: Set[int] = set()
    for entry in capabilities.get(event_type, []):
        try:
            codes.add(int(entry[0] if isinstance(entry, (tuple, list)) else entry))
        except (TypeError, ValueError, IndexError):
            continue
    return codes


# The same two helpers under public names, for retroarch_pad (which needs a pad's buttons and axes, not just its name).
looks_like_gamepad = _looks_like_gamepad
capability_codes = _codes


def _close_quietly(device: Any) -> None:
    try:
        device.close()
    except Exception:
        pass


# ---- one axis, with hysteresis ----------------------------------------------------------------------------------------


def _default_range(code: int) -> Tuple[int, int]:
    if code in HAT_AXES:
        return (-1, 1)
    if code in TRIGGER_AXES:
        return (0, 255)
    return (-32768, 32767)


class _Axis:
    """One absolute axis turned into "pressed in direction -1/0/+1" with the same hysteresis PadMapper uses.

    A stick or D-pad hat rests in the middle of its range: pressed past 50% of the travel, released inside 30%, so a
    stick that sits a little off-centre never counts. A trigger rests at one end (ABS_Z, ABS_RZ and a few others start
    there): the travel is measured from that end and pulling it is direction +1. Whether an axis is a trigger is decided
    from the value it had when the device was opened; ABS_Z and ABS_RZ that start in the middle are the right stick of an
    older generic pad, and are treated as a stick.
    """

    def __init__(self, code: int, low: int, high: int, start: Optional[int]) -> None:
        self.code = code
        self.low = low
        self.high = high
        self.direction = 0
        self.rest: Optional[int] = None  # the end a trigger rests at; None for a centred axis
        span = high - low
        if code in TRIGGER_AXES and span > 0:
            edge = span * TRIGGER_REST_FRACTION
            if start is None or start <= low + edge:
                self.rest = low
            elif start >= high - edge:
                self.rest = high

    @property
    def is_trigger(self) -> bool:
        return self.rest is not None

    @property
    def counts(self) -> bool:
        """False for ABS_Z/ABS_RZ on a pad where they are a stick, not a trigger."""
        return self.code not in TRIGGER_AXES or self.is_trigger

    def update(self, value: int) -> Optional[int]:
        """The new direction if this value changed it, else None."""
        span = self.high - self.low
        if span <= 0:
            return None
        if self.rest is not None:
            fraction = abs(value - self.rest) / span  # 0 at rest, 1 fully pulled
            previous = self.direction
            if previous and fraction > AXIS_RELEASE_FRACTION:
                return None
            direction = 1 if fraction >= AXIS_PRESS_FRACTION else 0
        else:
            fraction = (value - (self.high + self.low) / 2.0) / (span / 2.0)
            previous = self.direction
            if previous and fraction * previous > AXIS_RELEASE_FRACTION:
                return None  # still held in the same direction
            if fraction <= -AXIS_PRESS_FRACTION:
                direction = -1
            elif fraction >= AXIS_PRESS_FRACTION:
                direction = 1
            else:
                direction = 0
        if direction == previous:
            return None
        self.direction = direction
        return direction


def _axis_start_values(capabilities: Dict[int, Any]) -> Dict[int, int]:
    values: Dict[int, int] = {}
    for entry in capabilities.get(EV_ABS, []):
        try:
            code, info = entry
            values[int(code)] = int(info.value)
        except (TypeError, ValueError, AttributeError):
            continue
    return values


# ---- the test --------------------------------------------------------------------------------------------------------


class _Run:
    """Everything about one test. Only touched with the GamepadTest lock held (the device itself aside)."""

    def __init__(self, path: str, device: Any, name: str, started: float, deadline: float) -> None:
        self.path = path
        self.device = device
        self.name = name
        self.started = started
        self.deadline = deadline
        self.state = STATE_RUNNING
        self.message = ""
        self.advertised: Set[Tuple[int, int]] = set()  # (type, code) pairs the device says it can send
        self.known_caps = False
        self.axes: Dict[int, _Axis] = {}
        self.held: Set[int] = set()
        self.seen: Set[str] = set()
        self.unknown: Deque[Dict[str, Any]] = deque(maxlen=UNKNOWN_EVENTS_KEPT)
        self.log: Deque[Dict[str, Any]] = deque(maxlen=LOG_EVENTS_KEPT)
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.closed = False


class GamepadTest:
    """Reads one controller for a while and keeps the checklist the page shows.

    `loader` returns the evdev module (or None), `clock` and `selector` are injectable like in GamepadInput. With
    `threaded=False` nothing runs in the background and `poll_once()` does one round of reading by hand (tests).
    """

    def __init__(
        self,
        loader: Callable[[], Optional[Any]] = _import_evdev,
        clock: Callable[[], float] = time.monotonic,
        selector: Callable[..., Any] = select.select,
        threaded: bool = True,
    ) -> None:
        self._loader = loader
        self._clock = clock
        self._selector = selector
        self._threaded = threaded
        self._lock = threading.Lock()
        self._run: Optional[_Run] = None

    # -- control ------------------------------------------------------------------------------------------------

    def start(self, path: str, seconds: float = DEFAULT_TEST_SECONDS) -> Dict[str, Any]:
        """Stop any test that is running, open `path` and begin. Returns the first snapshot (state running or error)."""
        self.stop()
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = float(DEFAULT_TEST_SECONDS)
        seconds = max(float(MIN_TEST_SECONDS), min(float(MAX_TEST_SECONDS), seconds))

        evdev = self._loader()
        if evdev is None:
            return self._fail(EVDEV_MISSING_MESSAGE)
        if not isinstance(path, str) or not DEVICE_PATH_PATTERN.fullmatch(path):
            return self._fail("That is not a controller.")
        try:
            present: Optional[List[str]] = list(evdev.list_devices())
        except Exception:
            present = None  # can not check; opening will fail by itself if the device is gone
        if present is not None and path not in present:
            return self._fail("That controller is not connected any more. Refresh the list and choose it again.")
        try:
            device = evdev.InputDevice(path)  # read-only use: this module never grabs the device
        except PermissionError:
            return self._fail("No permission to read the controller.")
        except OSError:
            return self._fail("Could not open the controller. It may have been unplugged.")
        try:
            capabilities = device.capabilities()
            name = str(getattr(device, "name", "") or path)
        except Exception:
            _close_quietly(device)
            return self._fail("Could not read the controller.")

        now = self._clock()
        run = _Run(path, device, name, now, now + seconds)
        self._describe_capabilities(run, capabilities)
        with self._lock:
            self._run = run
        if self._threaded:
            thread = threading.Thread(target=self._loop, args=(run,), name="gamepad-test", daemon=True)
            run.thread = thread
            thread.start()
        return self.snapshot()

    def stop(self) -> Dict[str, Any]:
        """End the test that is running (keeping what it saw) and release the device. Safe to call at any time."""
        with self._lock:
            run = self._run
        if run is not None:
            self._finish(run, STATE_FINISHED, "")
            run.stop.set()
            thread = run.thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)
            self._close_device(run)
        return self.snapshot()

    def poll_once(self, timeout: float = 0.0) -> None:
        """One round of reading, for `threaded=False`: read what is waiting (up to `timeout` seconds) and update."""
        with self._lock:
            run = self._run
        if run is not None and run.state == STATE_RUNNING:
            self._poll(run, timeout)

    # -- the page's view ----------------------------------------------------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        """The checklist as plain JSON-friendly data. Cheap: it only copies a few dozen small values."""
        with self._lock:
            run = self._run
            controls = []
            for control in EXPECTED_CONTROLS:
                advertised = run is None or not run.known_caps or any(
                    (event_type, code) in run.advertised for event_type, code, _direction in control.alternatives
                )
                controls.append({
                    "id": control.id,
                    "label": control.label,
                    "hint": control.hint,
                    "role": control.role,
                    # A control the pad does not even claim to have (a SNES-style pad has no sticks) is not required.
                    "optional": control.optional or not advertised,
                    "advertised": advertised,
                    "seen": run is not None and control.id in run.seen,
                    "current": run is not None and _is_current(control, run),
                })
            state = run.state if run is not None else STATE_IDLE
            required = [control for control in controls if not control["optional"]]
            missing = [str(control["label"]) for control in required if not control["seen"]]
            first_missing = next((control for control in required if not control["seen"]), None)
            data: Dict[str, Any] = {
                "state": state,
                "message": "",
                "device_name": run.name if run is not None else "",
                "seconds_left": 0,
                "controls": controls,
                "current_step": first_missing["id"] if first_missing and state == STATE_RUNNING else "",
                "unknown_events": [dict(event) for event in run.unknown] if run is not None else [],
                "log": [dict(event) for event in run.log] if run is not None else [],
                "missing_required": missing,
                "all_required_seen": bool(required) and not missing,
            }
            if run is not None and state == STATE_RUNNING:
                data["seconds_left"] = max(0, int(math.ceil(run.deadline - self._clock())))
            message = run.message if run is not None else ""
        if state == STATE_RUNNING:
            if first_missing is not None:
                message = str(first_missing["hint"])
            else:
                message = "All the required controls were seen. Stop the test when you are done."
        elif state in (STATE_FINISHED, STATE_IDLE):
            message = describe_result(data)
        data["message"] = message
        return data

    # -- the reader ---------------------------------------------------------------------------------------------

    @staticmethod
    def _describe_capabilities(run: _Run, capabilities: Dict[int, Any]) -> None:
        run.advertised.update((EV_KEY, code) for code in _codes(capabilities, EV_KEY))
        ranges = _axis_ranges(capabilities)
        starts = _axis_start_values(capabilities)
        for code in _codes(capabilities, EV_ABS):
            run.advertised.add((EV_ABS, code))
            low, high = ranges.get(code, _default_range(code))
            run.axes[code] = _Axis(code, low, high, starts.get(code))
        run.known_caps = bool(run.advertised)

    def _loop(self, run: _Run) -> None:
        try:
            while not run.stop.is_set() and run.state == STATE_RUNNING:
                self._poll(run, POLL_TIMEOUT_SECONDS)
        except Exception:  # a strange device must not leave the page waiting on a dead thread
            log.exception("Gamepad test reader error")
            self._finish(run, STATE_ERROR, "The controller test stopped unexpectedly.")
        finally:
            self._close_device(run)

    def _poll(self, run: _Run, timeout: float) -> None:
        """Read once: ends the run when the time is up or the device is gone."""
        if self._clock() >= run.deadline:
            self._finish(run, STATE_FINISHED, "")
            self._close_device(run)
            return
        try:
            readable, _, _ = self._selector([run.device.fd], [], [], timeout)
            events = list(run.device.read()) if readable else []
        except BlockingIOError:
            return
        except (OSError, ValueError, AttributeError):  # unplugged (ENODEV), or the descriptor went bad
            self._finish(run, STATE_ERROR, DISCONNECTED_MESSAGE)
            self._close_device(run)
            return
        if not events:
            return
        now = self._clock()
        with self._lock:
            if run.state != STATE_RUNNING:
                return
            for event in events:
                self._handle(run, event.type, event.code, event.value, now)

    def _handle(self, run: _Run, event_type: int, code: int, value: int, now: float) -> None:
        if event_type == EV_KEY:
            if value not in (0, 1):
                return  # 2 is the kernel's auto-repeat
            if value:
                run.held.add(code)
            else:
                run.held.discard(code)
            self._record(run, event_type, code, value, now)
            if value:
                self._credit(run, event_type, code, 0, value)
        elif event_type == EV_ABS:
            axis = run.axes.get(code)
            if axis is None:
                low, high = _default_range(code)
                axis = run.axes[code] = _Axis(code, low, high, None)
            direction = axis.update(value)
            if direction is None:
                return
            # Only the moments an axis crosses its press/release thresholds are logged: a moving stick sends
            # hundreds of raw values a second and would push everything else out of the log.
            self._record(run, event_type, code, value, now)
            if direction:
                self._credit(run, event_type, code, direction, value, counts=axis.counts)

    def _credit(self, run: _Run, event_type: int, code: int, direction: int, value: int, counts: bool = True) -> None:
        """A press happened: mark the controls it counts for, or remember it as a code the checklist does not know."""
        if counts and (event_type, code) in KNOWN_CODES:
            run.seen.update(_CONTROLS_BY_EVENT.get((event_type, code, direction), ()))
            return
        entry = {"name": code_name(event_type, code), "code": code, "value": value}
        if not run.unknown or run.unknown[-1] != entry:
            run.unknown.append(entry)

    @staticmethod
    def _record(run: _Run, event_type: int, code: int, value: int, now: float) -> None:
        run.log.append({
            "name": code_name(event_type, code),
            "code": code,
            "value": value,
            "t": round(max(0.0, now - run.started), 2),
        })

    def _finish(self, run: _Run, state: str, message: str) -> None:
        with self._lock:
            if run.state == STATE_RUNNING:
                run.state = state
                run.message = message

    def _fail(self, message: str) -> Dict[str, Any]:
        run = _Run("", None, "", self._clock(), self._clock())
        run.state = STATE_ERROR
        run.message = message
        run.closed = True
        with self._lock:
            self._run = run
        return self.snapshot()

    def _close_device(self, run: _Run) -> None:
        with self._lock:
            if run.closed:
                return
            run.closed = True
        _close_quietly(run.device)


def _is_current(control: Control, run: _Run) -> bool:
    """Is this control held down right now?"""
    for event_type, code, direction in control.alternatives:
        if event_type == EV_KEY:
            if code in run.held:
                return True
        else:
            axis = run.axes.get(code)
            if axis is not None and axis.counts and axis.direction == direction:
                return True
    return False


# ---- the verdict -----------------------------------------------------------------------------------------------------


def describe_result(snapshot: Dict[str, Any]) -> str:
    """One friendly sentence about a snapshot (finished or still running)."""
    state = snapshot.get("state")
    if state == STATE_ERROR:
        return str(snapshot.get("message") or "The controller test could not run.")
    controls = snapshot.get("controls") or []
    required = [control for control in controls if not control.get("optional")]
    if state == STATE_IDLE or not required:
        return "Choose a controller and start the test."
    missing = [str(control.get("label")) for control in required if not control.get("seen")]
    if not missing:
        count = len(required)
        return f"All {count} required control{'s were' if count != 1 else ' was'} seen."
    if not any(control.get("seen") for control in controls):
        return "No button presses were seen. Check that this is the controller you meant, then press its buttons."
    pronoun = "it" if len(missing) == 1 else "them"
    return f"Not seen: {', '.join(missing)}. Press {pronoun} again, or this controller sends {pronoun} as something unusual."
