"""The game controllers this player has seen, so one that is switched on after a game has started still works.

RetroArch decides what each button of a controller does from a profile written for it before the game starts (see
`retroarch_pad`). A controller that appears later (a Bluetooth pad that is switched on, or wakes up, after the game began)
is noticed by RetroArch, but it only finds a profile for it if one was written, so until now it did nothing. The player
therefore remembers every controller it has seen, with what each reports, and writes a profile for all of them before
every game, connected or not.

A controller is remembered whenever the player sees it: when a game starts, when it is paired, and when the setup page's
Bluetooth tab lists it, tests it or maps it. The file is `known-pads.json` next to the player's settings; the setup page
(root) and the display service (the player's user) both write it, so it is replaced atomically and handed to the storage
owner like the other settings files. A missing or damaged file means "none known".

    {"pads": {"2dc8:301b": {"name": "8BitDo Ultimate 2C Wireless", "vendor": 11720, "product": 12315,
                            "keys": [304, 305, ...], "axes": {"0": [-32768, 32767], ...}, "seen": 1797040000.0}}}
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import pad_maps
from .config import config_path
from .retroarch_pad import PadInfo
from .storage import finalize_storage_file

log = logging.getLogger(__name__)

FILE_NAME = "known-pads.json"
MAX_KNOWN_PADS = 12  # the least recently seen are dropped beyond this
REFRESH_SECONDS = 7 * 24 * 3600  # the "seen" time is only rewritten this often when nothing else about a pad changed
MAX_KEY_CODE = 0x2FF
_LOCK = threading.Lock()


def known_pads_path() -> Path:
    return config_path().parent / FILE_NAME


def _entry_for(pad: PadInfo, seen: float) -> Dict[str, Any]:
    return {
        "name": str(pad.name)[:80],
        "vendor": int(pad.vendor),
        "product": int(pad.product),
        "keys": sorted(int(code) for code in pad.keys),
        "axes": {str(int(code)): [int(low), int(high)] for code, (low, high) in sorted(pad.axes.items())},
        "seen": float(seen),
    }


def _pad_from(entry: Any) -> Optional[PadInfo]:
    """One saved pad, or None when the entry is not well formed. Never raises."""
    if not isinstance(entry, dict):
        return None
    try:
        vendor, product = int(entry["vendor"]), int(entry["product"])
        keys = frozenset(int(code) for code in entry["keys"] if 0 <= int(code) <= MAX_KEY_CODE)
        axes: Dict[int, Any] = {}
        for code, bounds in dict(entry["axes"]).items():
            low, high = bounds
            axes[int(code)] = (int(low), int(high))
        name = str(entry.get("name", "")).strip()
    except (KeyError, TypeError, ValueError):
        return None
    if not name or not 0 <= vendor <= 0xFFFF or not 0 <= product <= 0xFFFF or not keys:
        return None
    return PadInfo(name[:80], vendor, product, keys, axes)


def _load_entries(path: Path) -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pads = data.get("pads") if isinstance(data, dict) else None
    if not isinstance(pads, dict):
        return {}
    entries: Dict[str, Dict[str, Any]] = {}
    for key, entry in list(pads.items())[: MAX_KNOWN_PADS * 2]:
        if isinstance(key, str) and _pad_from(entry) is not None:
            entries[key] = entry
    return entries


def load_known(path: Optional[Path] = None) -> List[PadInfo]:
    """Every controller seen before, most recently seen first. Never raises."""
    entries = _load_entries(Path(path) if path is not None else known_pads_path())
    ordered = sorted(entries.values(), key=lambda entry: -float(entry.get("seen") or 0))
    return [pad for pad in (_pad_from(entry) for entry in ordered) if pad is not None][:MAX_KNOWN_PADS]


def remember(pads: Iterable[PadInfo], path: Optional[Path] = None, now: Optional[float] = None) -> bool:
    """Keep what these controllers report. True when the file changed. Never raises: this is bookkeeping, not a reason to
    stop a game or a page."""
    pads = list(pads)
    if not pads:
        return False
    target = Path(path) if path is not None else known_pads_path()
    moment = time.time() if now is None else now
    try:
        with _LOCK:
            entries = _load_entries(target)
            changed = False
            for pad in pads:
                key = pad_maps.pad_key(pad.vendor, pad.product)
                fresh = _entry_for(pad, moment)
                old = entries.get(key)
                if old is not None:
                    same = {name: old.get(name) for name in ("name", "vendor", "product", "keys", "axes")} == {
                        name: fresh[name] for name in ("name", "vendor", "product", "keys", "axes")
                    }
                    if same and moment - float(old.get("seen") or 0) < REFRESH_SECONDS:
                        continue
                entries[key] = fresh
                changed = True
            if not changed:
                return False
            if len(entries) > MAX_KNOWN_PADS:
                newest = sorted(entries.items(), key=lambda item: -float(item[1].get("seen") or 0))[:MAX_KNOWN_PADS]
                entries = dict(newest)
            _save(target, entries)
            return True
    except Exception:
        log.warning("Could not remember the connected controllers", exc_info=True)
        return False


def forget(vendor: int, product: int, path: Optional[Path] = None) -> bool:
    """Drop one model from the list. True when it was there."""
    target = Path(path) if path is not None else known_pads_path()
    try:
        with _LOCK:
            entries = _load_entries(target)
            if entries.pop(pad_maps.pad_key(vendor, product), None) is None:
                return False
            _save(target, entries)
            return True
    except Exception:
        log.warning("Could not forget a controller", exc_info=True)
        return False


def with_known(connected: Iterable[PadInfo], path: Optional[Path] = None) -> List[PadInfo]:
    """The connected controllers followed by the known ones that are not connected now (by vendor and product)."""
    pads = list(connected)
    present = {(pad.vendor, pad.product) for pad in pads}
    for pad in load_known(path):
        if (pad.vendor, pad.product) not in present:
            pads.append(pad)
            present.add((pad.vendor, pad.product))
    return pads


def _save(path: Path, entries: Dict[str, Dict[str, Any]]) -> None:
    text = json.dumps({"pads": entries}, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=".known-pads-", suffix=".tmp", dir=path.parent)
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
