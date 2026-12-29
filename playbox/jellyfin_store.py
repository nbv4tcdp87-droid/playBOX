"""Which Jellyfin videos are on the player: a small file that maps a Jellyfin item to its place in the videos folder.

The videos themselves are ordinary files in `~/playbox-videos`. This only lets the setup page say "On this player"
beside the right title in the Jellyfin list, also after the file was renamed on the player.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import tv_catalog
from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file

STORE_NAME = "jellyfin-videos.json"
_LOCK = threading.RLock()


def store_path() -> Path:
    configured = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    return (Path(configured).expanduser() if configured else STATE_DIR) / STORE_NAME


def load() -> dict[str, str]:
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}


def _save(stored: dict[str, str]) -> None:
    path = store_path()
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        ensure_storage_directory(path.parent)
        temporary.write_text(json.dumps(stored, indent=1), encoding="utf-8")
        finalize_storage_file(temporary)
        temporary.replace(path)
    except OSError as error:  # the video is stored either way
        print(f"The list of Jellyfin videos could not be saved: {error}")
    finally:
        temporary.unlink(missing_ok=True)


def on_player() -> dict[str, str]:
    """Item id -> place in the videos folder, for the videos that are still there."""
    root = tv_catalog.videos_root()
    return {item_id: relative for item_id, relative in load().items() if (root / relative).is_file()}


def remember(item_id: str, relative: str) -> None:
    with _LOCK:
        stored = {key: value for key, value in on_player().items() if value != relative}  # drops removed videos too
        stored[item_id] = relative
        _save(stored)


def follow_rename(old_relative: str, new_relative: str) -> None:
    with _LOCK:
        stored = load()
        if old_relative in stored.values():
            _save({key: new_relative if value == old_relative else value for key, value in stored.items()})
