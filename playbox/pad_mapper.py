"""The "map the buttons" wizard on the setup page's Bluetooth tab.

The page starts a `ButtonMapper` on one controller and polls `snapshot()`. The mapper walks through the RetroPad's controls
(`pad_maps.PAD_CONTROLS`: D-pad, B, A, Y, X, L, R, Select, Start, then triggers, stick clicks and sticks) and, for each, waits
for the person to press the controller's own button for it. What was pressed is remembered as a kernel code (a button, a
D-pad hat direction, or an axis pushed to one side), not as a number, so the result does not depend on how RetroArch numbers
things; `save()` keeps it per controller model in `pad_maps`, and the next game writes RetroArch a profile from it.

Rules that make it hard to get wrong:
* the first press that fits the step counts, and the same press is not counted again until it has been let go, so a held
  button does not answer the next question too;
* a button that is already used for another control is refused with a note, a D-pad hat direction has to be the one asked
  for, and a stick step only accepts a stick (a button press or a trigger is ignored);
* the optional controls can be skipped, Back undoes the last answer, and Finish ends early once the required ones are done;
* nothing is saved until the person presses Save, and it stops by itself after two minutes without an answer.

The controller is opened read-only and never grabbed. Like the controller test, this only works when python3-evdev is
installed (the installer's --with-tv option).
"""
from __future__ import annotations

import logging
import math
import select
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import pad_maps
from .gamepad_input import EV_ABS, EV_KEY, POLL_TIMEOUT_SECONDS, _axis_ranges, _import_evdev
from .gamepad_test import (
    DEVICE_PATH_PATTERN,
    DISCONNECTED_MESSAGE,
    HAT_AXES,
    _Axis,
    _axis_start_values,
    _close_quietly,
    _codes,
    _default_range,
    code_name,
)

log = logging.getLogger(__name__)

STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_REVIEW = "review"  # every step answered or skipped; waiting for Save
STATE_SAVED = "saved"
STATE_ERROR = "error"

IDLE_SECONDS = 120.0  # without an answer the wizard stops by itself
REVIEW_SECONDS = 600.0

EVDEV_MISSING_MESSAGE = (
    "Mapping buttons needs python3-evdev, which is not installed. Run the installer again with --with-tv to add it."
)

STICK_IDS = ("lx", "ly", "rx", "ry")
TRIGGER_IDS = ("l2", "r2")
STICK_PARTNER = {"ly": "lx", "ry": "rx"}  # the second question about a stick must move a different axis
DPAD_IDS = ("up", "down", "left", "right")
# Which hat axis (X = even code, Y = odd code) and which way each D-pad direction is.
HAT_DIRECTIONS: Dict[str, Tuple[int, int]] = {"up": (1, -1), "down": (1, 1), "left": (0, -1), "right": (0, 1)}
HAT_NAMES = {(1, -1): "Up", (1, 1): "Down", (0, -1): "Left", (0, 1): "Right"}
BTN_DPAD_FIRST, BTN_DPAD_LAST = 0x220, 0x223


class _Run:
    """Everything about one mapping. Only touched with the ButtonMapper lock held (the device itself aside)."""

    def __init__(self, path: str, device: Any, name: str, vendor: int, product: int, now: float) -> None:
        self.path = path
        self.device = device
        self.name = name
        self.vendor = vendor
        self.product = product
        self.state = STATE_RUNNING
        self.message = ""
        self.note = ""
        self.deadline = now + IDLE_SECONDS
        self.index = 0
        self.captured: Dict[str, Dict[str, Any]] = {}
        self.skipped: Set[str] = set()
        self.axes: Dict[int, _Axis] = {}
        self.has_hat = False
        self.has_button_dpad = False
        self.pending_release: Optional[Tuple[str, int]] = None  # the press just counted, until it is let go
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.closed = False


class ButtonMapper:
    """Reads one controller and keeps the wizard's progress.

    `loader` returns the evdev module (or None); `clock`, `selector` and `saver` are injectable like in GamepadTest. With
    `threaded=False` nothing runs in the background and `poll_once()` does one round of reading by hand (tests).
    """

    def __init__(
        self,
        loader: Callable[[], Optional[Any]] = _import_evdev,
        clock: Callable[[], float] = time.monotonic,
        selector: Callable[..., Any] = select.select,
        threaded: bool = True,
        saver: Optional[Callable[..., None]] = None,
    ) -> None:
        self._loader = loader
        self._clock = clock
        self._selector = selector
        self._threaded = threaded
        self._saver = saver or pad_maps.save_pad_map
        self._lock = threading.Lock()
        self._run: Optional[_Run] = None

    # -- control ------------------------------------------------------------------------------------------------

    def start(self, path: str) -> Dict[str, Any]:
        """Stop any mapping that is running, open `path` and ask the first question. Returns the first snapshot."""
        self.cancel()
        evdev = self._loader()
        if evdev is None:
            return self._fail(EVDEV_MISSING_MESSAGE)
        if not isinstance(path, str) or not DEVICE_PATH_PATTERN.fullmatch(path):
            return self._fail("That is not a controller.")
        try:
            present: Optional[List[str]] = list(evdev.list_devices())
        except Exception:
            present = None
        if present is not None and path not in present:
            return self._fail("That controller is not connected any more. Refresh the list and choose it again.")
        try:
            device = evdev.InputDevice(path)
        except PermissionError:
            return self._fail("No permission to read the controller.")
        except OSError:
            return self._fail("Could not open the controller. It may have been unplugged.")
        try:
            capabilities = device.capabilities()
            name = str(getattr(device, "name", "") or path)
            info = getattr(device, "info", None)
            vendor = int(getattr(info, "vendor", 0) or 0)
            product = int(getattr(info, "product", 0) or 0)
        except Exception:
            _close_quietly(device)
            return self._fail("Could not read the controller.")

        run = _Run(path, device, name, vendor, product, self._clock())
        self._describe_capabilities(run, capabilities)
        with self._lock:
            self._run = run
        if self._threaded:
            thread = threading.Thread(target=self._loop, args=(run,), name="pad-mapper", daemon=True)
            run.thread = thread
            thread.start()
        return self.snapshot()

    def cancel(self) -> Dict[str, Any]:
        """Stop and forget a mapping that is running or waiting for Save. Nothing is saved. Safe to call at any time."""
        with self._lock:
            run = self._run
            self._run = None
        if run is not None:
            run.stop.set()
            thread = run.thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)
            self._close_device(run)
        return self.snapshot()

    def skip(self) -> Dict[str, Any]:
        """Leave the current optional control unmapped and ask the next question."""
        with self._lock:
            run = self._run
            if run is not None and run.state == STATE_RUNNING:
                control = pad_maps.PAD_CONTROLS[run.index]
                if control.optional:
                    run.skipped.add(control.id)
                    self._next(run)
        return self.snapshot()

    def back(self) -> Dict[str, Any]:
        """Take back the last answer (or skip) and ask that question again."""
        with self._lock:
            run = self._run
            if run is not None and run.state in (STATE_RUNNING, STATE_REVIEW) and run.index > 0:
                run.index -= 1
                control = pad_maps.PAD_CONTROLS[run.index]
                run.captured.pop(control.id, None)
                run.skipped.discard(control.id)
                run.note = ""
                run.state = STATE_RUNNING
                run.pending_release = None
                run.deadline = self._clock() + IDLE_SECONDS
        return self.snapshot()

    def finish(self) -> Dict[str, Any]:
        """Stop asking: the controls not answered yet are left unmapped. Only once the required ones are done."""
        with self._lock:
            run = self._run
            if run is not None and run.state == STATE_RUNNING and self._required_done(run):
                for control in pad_maps.PAD_CONTROLS[run.index:]:
                    run.skipped.add(control.id)
                run.index = len(pad_maps.PAD_CONTROLS)
                self._review(run)
        return self.snapshot()

    def save(self) -> Dict[str, Any]:
        """Keep the finished map for this controller model. Only from the review step."""
        with self._lock:
            run = self._run
            if run is None or run.state != STATE_REVIEW:
                return self._snapshot_locked()
            try:
                self._saver(run.vendor, run.product, run.name, dict(run.captured))
            except (OSError, ValueError):
                log.exception("Could not save the controller map")
                run.note = "The map could not be saved. Try again."
                return self._snapshot_locked()
            run.state = STATE_SAVED
            run.message = (
                f"Saved. The next game you start uses this map for {run.name}. "
                "Start the mapping again to change it, or use the automatic mapping to go back."
            )
            run.stop.set()
        self._close_device(run)
        return self.snapshot()

    def poll_once(self, timeout: float = 0.0) -> None:
        """One round of reading, for `threaded=False`: read what is waiting (up to `timeout` seconds) and update."""
        with self._lock:
            run = self._run
        if run is not None and run.state in (STATE_RUNNING, STATE_REVIEW):
            self._poll(run, timeout)

    # -- the page's view ----------------------------------------------------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> Dict[str, Any]:
        run = self._run
        if run is None:
            return {
                "state": STATE_IDLE, "message": "Choose a controller and start the mapping.", "note": "",
                "device_name": "", "seconds_left": 0, "current": "", "prompt": "", "hint": "", "optional": False,
                "steps": [], "can_skip": False, "can_back": False, "can_finish": False, "can_save": False,
            }
        steps = []
        for position, control in enumerate(pad_maps.PAD_CONTROLS):
            if control.id in run.captured:
                status = "done"
            elif control.id in run.skipped:
                status = "skipped"
            elif run.state == STATE_RUNNING and position == run.index:
                status = "current"
            else:
                status = "todo"
            steps.append({
                "id": control.id,
                "label": control.label,
                "optional": control.optional,
                "state": status,
                "captured": describe_entry(run.captured[control.id]) if control.id in run.captured else "",
            })
        running = run.state == STATE_RUNNING
        control = pad_maps.PAD_CONTROLS[run.index] if running and run.index < len(pad_maps.PAD_CONTROLS) else None
        message = run.message
        if running and control is not None:
            message = control.hint
        elif run.state == STATE_REVIEW:
            message = "Every control has an answer. Press Save to use this map, or Back to change the last one."
        return {
            "state": run.state,
            "message": message,
            "note": run.note,
            "device_name": run.name,
            "seconds_left": max(0, int(math.ceil(run.deadline - self._clock()))) if run.state in (STATE_RUNNING, STATE_REVIEW) else 0,
            "current": control.id if control is not None else "",
            "prompt": control.label if control is not None else "",
            "hint": control.hint if control is not None else "",
            "optional": bool(control is not None and control.optional),
            "steps": steps,
            "can_skip": bool(control is not None and control.optional),
            "can_back": run.state in (STATE_RUNNING, STATE_REVIEW) and run.index > 0,
            "can_finish": running and self._required_done(run),
            "can_save": run.state == STATE_REVIEW,
        }

    # -- the reader ---------------------------------------------------------------------------------------------

    @staticmethod
    def _describe_capabilities(run: _Run, capabilities: Dict[int, Any]) -> None:
        keys = _codes(capabilities, EV_KEY)
        axes = _codes(capabilities, EV_ABS)
        run.has_hat = bool(axes & HAT_AXES)
        run.has_button_dpad = any(BTN_DPAD_FIRST <= code <= BTN_DPAD_LAST for code in keys)
        ranges = _axis_ranges(capabilities)
        starts = _axis_start_values(capabilities)
        for code in axes:
            low, high = ranges.get(code, _default_range(code))
            run.axes[code] = _Axis(code, low, high, starts.get(code))

    def _loop(self, run: _Run) -> None:
        try:
            while not run.stop.is_set() and run.state in (STATE_RUNNING, STATE_REVIEW):
                self._poll(run, POLL_TIMEOUT_SECONDS)
        except Exception:  # a strange device must not leave the page waiting on a dead thread
            log.exception("Button mapper reader error")
            self._end(run, STATE_ERROR, "The mapping stopped unexpectedly. Nothing was saved.")
        finally:
            self._close_device(run)

    def _poll(self, run: _Run, timeout: float) -> None:
        if self._clock() >= run.deadline:
            self._end(run, STATE_IDLE, "The mapping stopped because nothing was pressed for a while. Nothing was saved.")
            self._close_device(run)
            return
        try:
            readable, _, _ = self._selector([run.device.fd], [], [], timeout)
            events = list(run.device.read()) if readable else []
        except BlockingIOError:
            return
        except (OSError, ValueError, AttributeError):  # unplugged, or the descriptor went bad
            self._end(run, STATE_ERROR, DISCONNECTED_MESSAGE.replace("the test ended", "the mapping stopped"))
            self._close_device(run)
            return
        if not events:
            return
        with self._lock:
            if run.state != STATE_RUNNING:
                return
            for event in events:
                self._handle(run, event.type, event.code, event.value)

    def _handle(self, run: _Run, event_type: int, code: int, value: int) -> None:
        if event_type == EV_KEY:
            if value == 0:
                if run.pending_release == (pad_maps.KIND_KEY, code):
                    run.pending_release = None
                return
            if value != 1:
                return  # 2 is the kernel's auto-repeat
            self._offer(run, pad_maps.KIND_KEY, code, 0, is_trigger=False)
        elif event_type == EV_ABS:
            axis = run.axes.get(code)
            if axis is None:
                low, high = _default_range(code)
                axis = run.axes[code] = _Axis(code, low, high, None)
            direction = axis.update(value)
            if direction is None:
                return
            kind = pad_maps.KIND_HAT if code in HAT_AXES else pad_maps.KIND_AXIS
            if direction == 0:
                if run.pending_release == (kind, code):
                    run.pending_release = None
                return
            self._offer(run, kind, code, direction, is_trigger=axis.is_trigger)

    def _offer(self, run: _Run, kind: str, code: int, direction: int, is_trigger: bool) -> None:
        """Something was pressed: it answers the current question, or is ignored, or earns a note."""
        if run.pending_release == (kind, code):
            return  # still holding what was just counted
        control = pad_maps.PAD_CONTROLS[run.index]
        if kind not in control.accepts:
            return  # a stick wobbling during a button question, a button during a stick question
        if kind == pad_maps.KIND_AXIS:
            if control.id in STICK_IDS and is_trigger:
                return  # a trigger is not a stick
            if control.id in TRIGGER_IDS and not is_trigger:
                return  # and a stick is not a trigger
            if control.id in DPAD_IDS and (run.has_hat or run.has_button_dpad):
                return  # this pad has a real D-pad: a stick moving does not answer a D-pad question
        if kind == pad_maps.KIND_HAT and control.id in DPAD_IDS:
            wanted = HAT_DIRECTIONS[control.id]
            if (code % 2, direction) != wanted:
                run.note = f"That was {HAT_NAMES.get((code % 2, direction), 'another direction')}. {control.hint}"
                run.pending_release = (kind, code)
                return
        entry: Dict[str, Any] = {"t": kind, "code": code}
        if kind != pad_maps.KIND_KEY:
            entry["dir"] = direction
        taken = next((other for other, saved in run.captured.items() if _signature(saved) == _signature(entry)), None)
        if taken is not None:
            run.note = f"That is already used for {pad_maps.CONTROLS_BY_ID[taken].label}. Press a different one."
            run.pending_release = (kind, code)
            return
        partner = STICK_PARTNER.get(control.id)
        if partner is not None and partner in run.captured and run.captured[partner]["code"] == code:
            run.note = "That moves the same way as before. " + control.hint
            run.pending_release = (kind, code)
            return
        run.captured[control.id] = entry
        run.pending_release = (kind, code)
        self._next(run)

    def _next(self, run: _Run) -> None:
        run.note = ""
        run.index += 1
        run.deadline = self._clock() + IDLE_SECONDS
        if run.index >= len(pad_maps.PAD_CONTROLS):
            self._review(run)

    def _review(self, run: _Run) -> None:
        run.state = STATE_REVIEW
        run.deadline = self._clock() + REVIEW_SECONDS
        run.note = ""

    @staticmethod
    def _required_done(run: _Run) -> bool:
        return all(control_id in run.captured for control_id in pad_maps.REQUIRED_IDS)

    def _end(self, run: _Run, state: str, message: str) -> None:
        with self._lock:
            if run.state in (STATE_RUNNING, STATE_REVIEW):
                run.state = state
                run.message = message

    def _fail(self, message: str) -> Dict[str, Any]:
        run = _Run("", None, "", 0, 0, self._clock())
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


def _signature(entry: Dict[str, Any]) -> Tuple[str, int, int]:
    return (entry["t"], entry["code"], 0 if entry["t"] == pad_maps.KIND_KEY else entry.get("dir", 0))


def describe_entry(entry: Dict[str, Any]) -> str:
    """BTN_SOUTH, "ABS_HAT0Y -", "ABS_X +": what was pressed, as the page shows it."""
    if entry["t"] == pad_maps.KIND_KEY:
        return code_name(EV_KEY, entry["code"])
    return f"{code_name(EV_ABS, entry['code'])} {'+' if entry.get('dir', 1) > 0 else '-'}"
