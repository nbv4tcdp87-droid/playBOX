"""The controller button maps a person made on the setup page, and the layout choice.

Before every game the player writes RetroArch a button profile for each connected controller (see `retroarch_pad`). It is
worked out automatically from what the controller reports, which is right for standard pads. When it is not what someone
wants, the setup page's Bluetooth tab has a wizard (`pad_mapper`) that asks for each RetroPad button in turn and saves
what was pressed here, per controller model, and a switch for how the four face buttons are laid out.

The file is `pad-maps.json` next to the player's settings. The setup page (running as root) writes it and the display
service (running as the player's user) reads it when a game starts, so it is replaced atomically and handed to the
storage owner like the other settings files. A missing or damaged file means "automatic".

    {"layout": "nintendo",
     "pads": {"2dc8:301b": {"name": "8BitDo Ultimate 2C Wireless",
                            "controls": {"b": {"t": "key", "code": 304},
                                         "up": {"t": "hat", "code": 17, "dir": -1},
                                         "lx": {"t": "axis", "code": 0, "dir": 1}}}}}

`t` says what was pressed: a button (`key`, an evdev key code), a D-pad hat (`hat`) or an axis moved to one side
(`axis`, with `dir` -1 or +1). Codes are the kernel's, so a map does not depend on how RetroArch numbers things.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .config import config_path
from .storage import finalize_storage_file

log = logging.getLogger(__name__)

LAYOUT_NINTENDO = "nintendo"  # bottom button = B, right = A, left = Y, top = X: the SNES pad's positions (the default)
LAYOUT_XBOX = "xbox"  # the buttons keep their Xbox letters: bottom = A, right = B, left = X, top = Y
LAYOUTS = (LAYOUT_NINTENDO, LAYOUT_XBOX)
FILE_NAME = "pad-maps.json"

KIND_KEY = "key"
KIND_HAT = "hat"
KIND_AXIS = "axis"
KINDS = (KIND_KEY, KIND_HAT, KIND_AXIS)

MAX_PADS = 16  # a file with more than this many models is not one the player wrote


@dataclass(frozen=True)
class PadControl:
    """One RetroPad control the wizard asks for. `id` is RetroArch's own name for it (input_<id>_btn ...)."""

    id: str
    label: str  # short: "B", "Left stick right"
    hint: str  # what to ask the person to press
    group: str  # dpad, face, shoulder, centre, stick
    optional: bool  # can be skipped
    accepts: Tuple[str, ...]  # the kinds of press that count for it


_BUTTON = (KIND_KEY,)
_BUTTON_OR_TRIGGER = (KIND_KEY, KIND_AXIS)
_DPAD = (KIND_HAT, KIND_KEY, KIND_AXIS)
_STICK = (KIND_AXIS,)

# In the order the wizard asks. The first group is what NES, SNES and arcade games need; the rest can be skipped.
PAD_CONTROLS: Tuple[PadControl, ...] = (
    PadControl("up", "D-pad up", "Press Up on the D-pad.", "dpad", False, _DPAD),
    PadControl("down", "D-pad down", "Press Down on the D-pad.", "dpad", False, _DPAD),
    PadControl("left", "D-pad left", "Press Left on the D-pad.", "dpad", False, _DPAD),
    PadControl("right", "D-pad right", "Press Right on the D-pad.", "dpad", False, _DPAD),
    PadControl("b", "B", "Press the button you want for B: on a Super Nintendo pad it is the bottom one of the four buttons on the right.", "face", False, _BUTTON),
    PadControl("a", "A", "Press the button you want for A: on a Super Nintendo pad it is the right one of the four.", "face", False, _BUTTON),
    PadControl("y", "Y", "Press the button you want for Y: on a Super Nintendo pad it is the left one of the four. (Skip it for NES games.)", "face", True, _BUTTON),
    PadControl("x", "X", "Press the button you want for X: on a Super Nintendo pad it is the top one of the four. (Skip it for NES games.)", "face", True, _BUTTON),
    PadControl("l", "L", "Press the left shoulder button on the top edge of the pad.", "shoulder", True, _BUTTON),
    PadControl("r", "R", "Press the right shoulder button on the top edge of the pad.", "shoulder", True, _BUTTON),
    PadControl("select", "Select", "Press Select, the small button left of the middle (it may be called Back, View or Share).", "centre", False, _BUTTON),
    PadControl("start", "Start", "Press Start, the small button right of the middle (it may be called Menu or Options).", "centre", False, _BUTTON),
    PadControl("l2", "L2", "Pull the left trigger all the way in, if you want it used.", "shoulder", True, _BUTTON_OR_TRIGGER),
    PadControl("r2", "R2", "Pull the right trigger all the way in, if you want it used.", "shoulder", True, _BUTTON_OR_TRIGGER),
    PadControl("l3", "L3", "Click the left stick straight down, if you want it used.", "stick", True, _BUTTON),
    PadControl("r3", "R3", "Click the right stick straight down, if you want it used.", "stick", True, _BUTTON),
    PadControl("lx", "Left stick right", "Push the left stick all the way to the right.", "stick", True, _STICK),
    PadControl("ly", "Left stick down", "Push the left stick all the way down.", "stick", True, _STICK),
    PadControl("rx", "Right stick right", "Push the right stick all the way to the right.", "stick", True, _STICK),
    PadControl("ry", "Right stick down", "Push the right stick all the way down.", "stick", True, _STICK),
)
CONTROL_IDS = tuple(control.id for control in PAD_CONTROLS)
CONTROLS_BY_ID: Dict[str, PadControl] = {control.id: control for control in PAD_CONTROLS}
REQUIRED_IDS = tuple(control.id for control in PAD_CONTROLS if not control.optional)


@dataclass
class PadMaps:
    layout: str = LAYOUT_NINTENDO
    pads: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def controls_for(self, vendor: int, product: int) -> Optional[Dict[str, Dict[str, Any]]]:
        entry = self.pads.get(pad_key(vendor, product))
        return dict(entry["controls"]) if entry else None


def pad_key(vendor: int, product: int) -> str:
    return f"{int(vendor):04x}:{int(product):04x}"


def maps_path() -> Path:
    return config_path().parent / FILE_NAME


# ---- reading ---------------------------------------------------------------------------------------------------------


def load_maps(path: Optional[Path] = None) -> PadMaps:
    """The saved maps. Never raises: a missing, unreadable or damaged file (or part of one) means automatic."""
    path = Path(path) if path is not None else maps_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return PadMaps()
    if not isinstance(data, dict):
        return PadMaps()
    layout = data.get("layout")
    maps = PadMaps(layout=layout if layout in LAYOUTS else LAYOUT_NINTENDO)
    pads = data.get("pads")
    if isinstance(pads, dict):
        for key, entry in list(pads.items())[:MAX_PADS]:
            clean = _clean_pad(key, entry)
            if clean is not None:
                maps.pads[str(key)] = clean
    return maps


def _clean_pad(key: Any, entry: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(key, str) or not isinstance(entry, dict):
        return None
    controls_in = entry.get("controls")
    if not isinstance(controls_in, dict):
        return None
    controls: Dict[str, Dict[str, Any]] = {}
    for control_id, value in controls_in.items():
        clean = clean_control(control_id, value)
        if clean is not None:
            controls[control_id] = clean
    if not controls:
        return None
    return {"name": str(entry.get("name", ""))[:80], "controls": controls}


def clean_control(control_id: Any, value: Any) -> Optional[Dict[str, Any]]:
    """One saved control if it is well formed and something the control accepts, else None."""
    control = CONTROLS_BY_ID.get(control_id) if isinstance(control_id, str) else None
    if control is None or not isinstance(value, dict):
        return None
    kind = value.get("t")
    code = value.get("code")
    if kind not in control.accepts or not isinstance(code, int) or isinstance(code, bool) or not 0 <= code <= 0x2FF:
        return None
    if kind == KIND_KEY:
        return {"t": kind, "code": code}
    direction = value.get("dir")
    if direction not in (-1, 1) or isinstance(direction, bool):
        return None
    return {"t": kind, "code": code, "dir": direction}


# ---- writing ---------------------------------------------------------------------------------------------------------


def save_maps(maps: PadMaps, path: Optional[Path] = None) -> None:
    """Replace the file atomically. Raises OSError when it cannot be written."""
    path = Path(path) if path is not None else maps_path()
    text = json.dumps({"layout": maps.layout, "pads": maps.pads}, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=".pad-maps-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        finalize_storage_file(temporary)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def save_pad_map(
    vendor: int,
    product: int,
    name: str,
    controls: Dict[str, Dict[str, Any]],
    path: Optional[Path] = None,
) -> None:
    """Keep this model's map (replacing an older one) and leave everything else in the file as it is."""
    clean = {}
    for control_id, value in controls.items():
        checked = clean_control(control_id, value)
        if checked is not None:
            clean[control_id] = checked
    if not clean:
        raise ValueError("There is nothing to save.")
    maps = load_maps(path)
    maps.pads[pad_key(vendor, product)] = {"name": str(name)[:80], "controls": clean}
    save_maps(maps, path)


def forget_pad_map(key: str, path: Optional[Path] = None) -> bool:
    """Go back to the automatic profile for one model. True when a map was removed."""
    maps = load_maps(path)
    if key not in maps.pads:
        return False
    del maps.pads[key]
    save_maps(maps, path)
    return True


def set_layout(layout: str, path: Optional[Path] = None) -> bool:
    if layout not in LAYOUTS:
        return False
    maps = load_maps(path)
    maps.layout = layout
    save_maps(maps, path)
    return True
