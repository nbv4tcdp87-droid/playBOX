"""Button profiles that let RetroArch use a game controller it has no profile for.

RetroArch needs an "autoconfig" file for every model of controller: a list saying which of the pad's buttons and sticks
is the RetroPad's A, B, D-pad and so on. RetroArch from RetroPie-Setup comes with no such files (the folder is empty), so
a Bluetooth pad shows up in the log as `Pad #0 (/dev/input/event2)` followed by `... not configured`, and every press is
ignored. Before each game the player therefore writes one profile per connected pad into a folder of its own
(`joypad_autoconfig_dir`), built from what the pad reports to Linux: which evdev buttons and axes it has.

The numbering follows RetroArch's "udev" joypad driver, which is what the player selects:

* buttons are numbered in the order the driver scans the key codes (see `button_indexes`), counting only the keys the pad
  really has, so the same physical button gets a different number on a pad with fewer buttons;
* axes are numbered 0, 1, 2 ... in ABS code order, counting only the axes the pad has (the D-pad hats are not axes and
  are written `h0up`, `h0down`, `h0left`, `h0right`).

Both rules were checked against libretro's own profiles for the 8BitDo Ultimate 2C (Bluetooth) and the Microsoft X-Box 360
pad: for the capabilities of those two pads `profile_for` gives the same numbers (tests/test_retroarch_pad.py).

The RetroPad layout is the SNES one: B is the bottom face button, A the right one, Y the left one, X the top one. Linux
calls the Xbox-style buttons BTN_SOUTH (A), BTN_EAST (B), BTN_NORTH (X, the left button) and BTN_WEST (Y, the top button);
Sony and Nintendo pads put their left and top buttons the other way round, which `SWAPPED_FACE_VENDORS` handles (not
tried on real Sony or Nintendo pads).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from . import pad_maps
from .gamepad_input import _import_evdev
from .gamepad_test import capability_codes, looks_like_gamepad
from .storage import finalize_storage_file

log = logging.getLogger(__name__)

EV_KEY = 1
EV_ABS = 3

# evdev key codes (input-event-codes.h)
KEY_UP, KEY_DOWN = 0x67, 0x6C
BTN_MISC, KEY_MAX = 0x100, 0x2FF
BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x133, 0x134
BTN_TL, BTN_TR, BTN_TL2, BTN_TR2 = 0x136, 0x137, 0x138, 0x139
BTN_SELECT, BTN_START, BTN_THUMBL, BTN_THUMBR = 0x13A, 0x13B, 0x13D, 0x13E
BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT = 0x220, 0x221, 0x222, 0x223

# evdev axis codes
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05
ABS_GAS, ABS_BRAKE = 0x09, 0x0A
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11
ABS_HAT_FIRST, ABS_HAT_LAST = 0x10, 0x17  # ABS_HAT0X .. ABS_HAT3Y

UDEV_NUM_BUTTONS = 64  # RetroArch's limit

SONY_VENDOR = 0x054C
NINTENDO_VENDOR = 0x057E
SWAPPED_FACE_VENDORS = frozenset({SONY_VENDOR, NINTENDO_VENDOR})

PROFILE_SUFFIX = ".cfg"


class PadInfo(NamedTuple):
    """What one connected pad reports: its name, USB/Bluetooth ids, key codes, and axis codes with (minimum, maximum)."""

    name: str
    vendor: int
    product: int
    keys: frozenset
    axes: Dict[int, Tuple[int, int]]


# ---- RetroArch's numbering ---------------------------------------------------------------------------------------------


def button_indexes(keys: Iterable[int]) -> Dict[int, int]:
    """The number RetroArch's udev driver gives each key code the pad has.

    The driver scans the arrow keys first, then BTN_MISC upwards (where every gamepad button lives), then the codes below
    the arrow keys, then the ones between the arrow keys and BTN_MISC, and numbers the keys it finds 0, 1, 2 ...
    """
    present = set(keys)
    scan_order = (
        range(KEY_UP, KEY_DOWN + 1),
        range(BTN_MISC, KEY_MAX + 1),
        range(0, KEY_UP),
        range(KEY_DOWN + 1, BTN_MISC),
    )
    indexes: Dict[int, int] = {}
    for codes in scan_order:
        for code in codes:
            if code in present and len(indexes) < UDEV_NUM_BUTTONS:
                indexes[code] = len(indexes)
    return indexes


def axis_indexes(axes: Mapping[int, Tuple[int, int]]) -> Dict[int, int]:
    """The number RetroArch gives each real axis: 0, 1, 2 ... in ABS code order. Hats are not axes; flat axes are skipped."""
    codes = sorted(
        code for code, (low, high) in axes.items() if not ABS_HAT_FIRST <= code <= ABS_HAT_LAST and high > low
    )
    return {code: number for number, code in enumerate(codes)}


# ---- one pad's profile -------------------------------------------------------------------------------------------------


def profile_for(pad: PadInfo, layout: str = pad_maps.LAYOUT_NINTENDO) -> Dict[str, str]:
    """The `input_*` lines (without the name and ids) of a profile, in the order they are written.

    `layout` is how the four face buttons are used: the Super Nintendo positions (bottom = B, right = A, left = Y,
    top = X, the default) or the Xbox letters (bottom = A, right = B, left = X, top = Y).
    """
    buttons = button_indexes(pad.keys)
    axes = axis_indexes(pad.axes)
    lines: Dict[str, str] = {}

    left_face, top_face = (BTN_WEST, BTN_NORTH) if pad.vendor in SWAPPED_FACE_VENDORS else (BTN_NORTH, BTN_WEST)
    if layout == pad_maps.LAYOUT_XBOX:
        face_buttons = (("a", BTN_SOUTH), ("b", BTN_EAST), ("x", left_face), ("y", top_face))
    else:
        face_buttons = (("b", BTN_SOUTH), ("a", BTN_EAST), ("y", left_face), ("x", top_face))
    for retropad, code in (
        *face_buttons,
        ("l", BTN_TL),
        ("r", BTN_TR),
        ("select", BTN_SELECT),
        ("start", BTN_START),
        ("l3", BTN_THUMBL),
        ("r3", BTN_THUMBR),
    ):
        if code in buttons:
            lines[f"input_{retropad}_btn"] = str(buttons[code])

    # The D-pad: a hat on most pads, four buttons on a few.
    if ABS_HAT0X in pad.axes and ABS_HAT0Y in pad.axes:
        for direction in ("up", "down", "left", "right"):
            lines[f"input_{direction}_btn"] = f"h0{direction}"
    else:
        for direction, code in (
            ("up", BTN_DPAD_UP),
            ("down", BTN_DPAD_DOWN),
            ("left", BTN_DPAD_LEFT),
            ("right", BTN_DPAD_RIGHT),
        ):
            if code in buttons:
                lines[f"input_{direction}_btn"] = str(buttons[code])

    # The triggers: buttons when the pad has them, else the analogue triggers.
    right_stick = _right_stick(axes)
    if BTN_TL2 in buttons and BTN_TR2 in buttons:
        lines["input_l2_btn"] = str(buttons[BTN_TL2])
        lines["input_r2_btn"] = str(buttons[BTN_TR2])
    else:
        trigger_axes = _trigger_axes(axes, right_stick)
        if trigger_axes is not None:
            lines["input_l2_axis"] = f"+{axes[trigger_axes[0]]}"
            lines["input_r2_axis"] = f"+{axes[trigger_axes[1]]}"

    for stick, pair in (("l", (ABS_X, ABS_Y)), ("r", right_stick)):
        if pair is not None and pair[0] in axes and pair[1] in axes:
            for axis_name, code in (("x", pair[0]), ("y", pair[1])):
                lines[f"input_{stick}_{axis_name}_plus_axis"] = f"+{axes[code]}"
                lines[f"input_{stick}_{axis_name}_minus_axis"] = f"-{axes[code]}"
    return lines


def _right_stick(axes: Mapping[int, int]) -> Optional[Tuple[int, int]]:
    """ABS_RX/ABS_RY, or ABS_Z/ABS_RZ on the pads (Xbox One over Bluetooth, 8BitDo) that use those for the right stick."""
    if ABS_RX in axes and ABS_RY in axes:
        return ABS_RX, ABS_RY
    if ABS_Z in axes and ABS_RZ in axes:
        return ABS_Z, ABS_RZ
    return None


def _trigger_axes(axes: Mapping[int, int], right_stick: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    if ABS_BRAKE in axes and ABS_GAS in axes:
        return ABS_BRAKE, ABS_GAS
    if right_stick == (ABS_RX, ABS_RY) and ABS_Z in axes and ABS_RZ in axes:
        return ABS_Z, ABS_RZ
    return None


DPAD_IDS = ("up", "down", "left", "right")
TRIGGER_IDS = ("l2", "r2")
STICK_IDS = ("lx", "ly", "rx", "ry")


def profile_from_controls(pad: PadInfo, controls: Mapping[str, Mapping[str, Any]]) -> Dict[str, str]:
    """The `input_*` lines for a map somebody made with the wizard (see `pad_maps`): what they pressed for each control.

    A control whose button or axis this pad does not have (the saved map is for another model with the same ids, or the
    file was edited) is left out rather than guessed.
    """
    buttons = button_indexes(pad.keys)
    axes = axis_indexes(pad.axes)
    lines: Dict[str, str] = {}
    for control_id in pad_maps.CONTROL_IDS:
        entry = controls.get(control_id)
        if not entry:
            continue
        kind, code = entry.get("t"), entry.get("code")
        direction = entry.get("dir", 1)
        sign, opposite = ("+", "-") if direction > 0 else ("-", "+")
        if kind == pad_maps.KIND_KEY:
            if code in buttons:
                lines[f"input_{control_id}_btn"] = str(buttons[code])
        elif kind == pad_maps.KIND_HAT:
            if control_id in DPAD_IDS and code in pad.axes and ABS_HAT_FIRST <= code <= ABS_HAT_LAST:
                lines[f"input_{control_id}_btn"] = f"h{(code - ABS_HAT_FIRST) // 2}{control_id}"
        elif kind == pad_maps.KIND_AXIS and code in axes:
            number = axes[code]
            if control_id in STICK_IDS:
                stick, axis_name = control_id[0], control_id[1]
                lines[f"input_{stick}_{axis_name}_plus_axis"] = f"{sign}{number}"
                lines[f"input_{stick}_{axis_name}_minus_axis"] = f"{opposite}{number}"
            elif control_id in TRIGGER_IDS or control_id in DPAD_IDS:
                lines[f"input_{control_id}_axis"] = f"{sign}{number}"
    return lines


# For a joystick game the D-pad directions are also bound to the left stick: "up" to the stick pushed up and so on.
STICK_AS_DPAD = (("up", "l_y_minus"), ("down", "l_y_plus"), ("left", "l_x_minus"), ("right", "l_x_plus"))


def with_stick_as_dpad(lines: Mapping[str, str]) -> Dict[str, str]:
    """`lines` plus an `input_<direction>_axis` for each D-pad direction, taken from where the left stick is bound.

    RetroArch keeps a button binding (the D-pad hat) and an axis binding side by side for one control, so the D-pad
    still works. A direction that already has an axis (a map made with the wizard) is left as it is, and a pad with no
    left stick gets nothing.
    """
    merged = dict(lines)
    for direction, stick in STICK_AS_DPAD:
        axis = lines.get(f"input_{stick}_axis")
        if axis and f"input_{direction}_axis" not in merged:
            merged[f"input_{direction}_axis"] = axis
    return merged


def profile_text(
    pad: PadInfo,
    layout: str = pad_maps.LAYOUT_NINTENDO,
    controls: Optional[Mapping[str, Mapping[str, Any]]] = None,
    stick_as_dpad: bool = False,
) -> str:
    """The text of the autoconfig file for one pad: the person's own map when there is one, else the automatic one.

    `stick_as_dpad` is for joystick games (arcade): the left stick also works the D-pad's four directions.
    """
    name = _clean(pad.name)
    head = {
        "input_driver": "udev",
        "input_device": name,
        "input_device_display_name": name,
        "input_vendor_id": str(pad.vendor),
        "input_product_id": str(pad.product),
    }
    body = profile_from_controls(pad, controls) if controls else profile_for(pad, layout)
    if stick_as_dpad:
        body = with_stick_as_dpad(body)
    return "\n".join(f'{key} = "{value}"' for key, value in {**head, **body}.items()) + "\n"


def _clean(text: str) -> str:
    return re.sub(r'[\r\n"]+', " ", str(text)).strip() or "Gamepad"


def profile_file_name(pad: PadInfo) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", pad.name).strip("_") or "pad"
    return f"{slug}_{pad.vendor:04x}_{pad.product:04x}{PROFILE_SUFFIX}"


# ---- finding the connected pads and writing the files -----------------------------------------------------------------


def connected_pads(loader: Callable[[], Optional[Any]] = _import_evdev) -> List[PadInfo]:
    """Every connected game controller with what it reports. [] when evdev is missing. Never raises."""
    evdev = loader()
    if evdev is None:
        return []
    try:
        paths = list(evdev.list_devices())
    except Exception:
        log.debug("Could not list /dev/input", exc_info=True)
        return []
    pads: List[PadInfo] = []
    seen = set()
    for path in sorted(paths):
        try:
            device = evdev.InputDevice(path)
        except OSError:
            continue
        try:
            name = str(getattr(device, "name", "") or "")
            capabilities = device.capabilities()
            if not looks_like_gamepad(name, capabilities):
                continue
            info = getattr(device, "info", None)
            vendor = int(getattr(info, "vendor", 0) or 0)
            product = int(getattr(info, "product", 0) or 0)
            if (name, vendor, product) in seen:
                continue
            seen.add((name, vendor, product))
            pads.append(PadInfo(name, vendor, product, frozenset(capability_codes(capabilities, EV_KEY)), _axis_ranges(capabilities)))
        except Exception:
            log.debug("Could not read the capabilities of %s", path, exc_info=True)
        finally:
            try:
                device.close()
            except Exception:
                pass
    return pads


def _axis_ranges(capabilities: Mapping[int, Any]) -> Dict[int, Tuple[int, int]]:
    ranges: Dict[int, Tuple[int, int]] = {}
    for entry in capabilities.get(EV_ABS, []):
        try:
            code, info = entry
            ranges[int(code)] = (int(info.min), int(info.max))
        except (TypeError, ValueError, AttributeError):
            continue
    return ranges


def write_profiles(
    folder: Path, pads: Iterable[PadInfo], maps: Optional[pad_maps.PadMaps] = None, stick_as_dpad: bool = False
) -> List[Path]:
    """Replace the profiles in `folder` with one per pad. Returns the files written.

    `maps` is what was saved on the setup page: a controller with a map of its own gets that, every other one the
    automatic profile laid out as the person chose (Super Nintendo positions or Xbox letters).
    """
    folder = Path(folder)
    layout = maps.layout if maps is not None else pad_maps.LAYOUT_NINTENDO
    for old in folder.glob("*" + PROFILE_SUFFIX):
        try:
            old.unlink()
        except OSError:
            pass
    written: List[Path] = []
    for pad in pads:
        path = folder / profile_file_name(pad)
        controls = maps.controls_for(pad.vendor, pad.product) if maps is not None else None
        path.write_text(profile_text(pad, layout, controls, stick_as_dpad), encoding="utf-8")
        finalize_storage_file(path)
        written.append(path)
    return written
