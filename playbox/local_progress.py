from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .api import AudiobookshelfError
from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file


LOCAL_PROGRESS_NAME = "local-progress.json"
MAX_REMEMBERED_ITEMS = 300
# Listened to at least this much, the next play starts from the beginning.
FINISHED_FRACTION = 0.98
# Ids that exist only on this player; the server has never heard of them.
PLAYER_ONLY_PREFIXES = ("local:", "nfc:")
SYNC_INTERVAL_SECONDS = 30.0


@dataclass(frozen=True)
class LocalProgress:
    current_time: float
    duration: float
    updated_at: float
    # Everything up to this moment has been sent to Audiobookshelf.
    synced_at: float = 0.0

    @property
    def progress(self) -> float:
        if self.duration <= 0:
            return 0.0
        return min(1.0, max(0.0, self.current_time / self.duration))

    @property
    def finished(self) -> bool:
        return self.duration > 0 and self.progress >= FINISHED_FRACTION

    @property
    def unsynced(self) -> bool:
        return self.updated_at > self.synced_at


def is_player_only_item(item_id: str) -> bool:
    return item_id.startswith(PLAYER_ONLY_PREFIXES)


def local_progress_path() -> Path:
    configured = os.environ.get("PLAYBOX_LOCAL_PROGRESS_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / LOCAL_PROGRESS_NAME


class LocalProgressStore:
    """Where listening stopped for audio stored on the player, keyed by library item id."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path or local_progress_path()

    def load(self) -> dict[str, LocalProgress]:
        with self._lock:
            return self._read()

    def signature(self) -> tuple[int, int] | None:
        """Changes whenever the stored progress is rewritten, and costs one stat call to ask."""
        try:
            info = self.path.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size

    def get(self, item_id: str) -> LocalProgress | None:
        return self.load().get(item_id)

    def save(
        self,
        item_id: str,
        current_time: float,
        duration: float,
        now: float | None = None,
        synced: bool = False,
    ) -> None:
        moment = time.time() if now is None else now
        with self._lock:
            items = self._read()
            previous = items.get(item_id)
            items[item_id] = LocalProgress(
                current_time=max(0.0, float(current_time)),
                duration=max(0.0, float(duration)),
                updated_at=moment,
                synced_at=moment if synced else (previous.synced_at if previous else 0.0),
            )
            newest = sorted(items.items(), key=lambda pair: pair[1].updated_at, reverse=True)
            self._write(dict(newest[:MAX_REMEMBERED_ITEMS]))

    def mark_synced(self, item_id: str, up_to: float) -> None:
        """Record that the server has everything saved up to `up_to`. Later saves stay unsynced."""
        with self._lock:
            items = self._read()
            entry = items.get(item_id)
            if entry is None or entry.synced_at >= up_to:
                return
            items[item_id] = replace(entry, synced_at=up_to)
            self._write(items)

    def forget(self, item_id: str) -> None:
        with self._lock:
            items = self._read()
            if items.pop(item_id, None) is not None:
                self._write(items)

    def rename_items(self, old_id: str, new_id: str) -> int:
        """Move where listening stopped from one item id to another, so a renamed folder or file keeps its place.

        Items below a folder ("local:Series/Book" under "local:Series") move with it. Returns how many were moved.
        """
        if old_id == new_id:
            return 0
        below = old_id + "/"
        with self._lock:
            items = self._read()
            moved: dict[str, LocalProgress] = {}
            for item_id in list(items):
                if item_id == old_id:
                    moved[new_id] = items.pop(item_id)
                elif item_id.startswith(below):
                    moved[new_id + "/" + item_id[len(below):]] = items.pop(item_id)
            if moved:
                items.update(moved)
                self._write(items)
            return len(moved)

    def resume_time(self, item_id: str) -> float:
        """Where to start this item: where it stopped, or the beginning once it has been finished."""
        progress = self.get(item_id)
        if progress is None or progress.finished:
            return 0.0
        return progress.current_time

    def _read(self) -> dict[str, LocalProgress]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        raw = data.get("items") if isinstance(data, dict) else None
        items: dict[str, LocalProgress] = {}
        for item_id, value in raw.items() if isinstance(raw, dict) else []:
            try:
                items[str(item_id)] = LocalProgress(
                    current_time=float(value["current_time"]),
                    duration=float(value["duration"]),
                    updated_at=float(value["updated_at"]),
                    synced_at=float(value.get("synced_at", 0.0)),
                )
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        return items

    def _write(self, items: dict[str, LocalProgress]) -> None:
        path = self.path
        payload = {
            "items": {
                item_id: {
                    "current_time": entry.current_time,
                    "duration": entry.duration,
                    "updated_at": entry.updated_at,
                    "synced_at": entry.synced_at,
                }
                for item_id, entry in items.items()
            }
        }
        temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            ensure_storage_directory(path.parent)
            temporary_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            finalize_storage_file(temporary_path)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


class LocalProgressClient:
    """Progress target for audio stored on the player.

    It remembers where listening stopped on the player itself, so it works with no network, and
    mirrors each update to Audiobookshelf whenever the server can be reached. The mirroring runs on
    its own thread, so a slow or unreachable server never delays saving the place locally; updates
    that arrive while one is in flight are merged into the next.
    """

    def __init__(self, store: LocalProgressStore, remote=None) -> None:
        self.store = store
        self.remote = remote
        self._lock = threading.Lock()
        self._pending: tuple[str, float, float, float, float] | None = None
        self._thread: threading.Thread | None = None

    def update_progress(
        self,
        item_id: str,
        current_time: float,
        duration: float,
        session_id: str = "",
        time_listened: float = 0,
    ) -> None:
        saved_at = time.time()
        try:
            self.store.save(item_id, current_time, duration, now=saved_at)
        except OSError as error:
            print(f"Listening progress could not be saved: {error}")
        if self.remote is None:
            return
        with self._lock:
            earlier = self._pending[3] if self._pending is not None and self._pending[0] == item_id else 0.0
            self._pending = (item_id, current_time, duration, earlier + max(0.0, time_listened), saved_at)
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._mirror, name="progress-mirror", daemon=True)
            self._thread.start()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until nothing is waiting to be sent. For tests and shutdown."""
        end = time.monotonic() + timeout
        while True:
            with self._lock:
                if self._thread is None and self._pending is None:
                    return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.01)

    def _mirror(self) -> None:
        while True:
            with self._lock:
                pending, self._pending = self._pending, None
                if pending is None:
                    self._thread = None
                    return
            item_id, current_time, duration, listened, saved_at = pending
            try:
                self.remote.update_progress(item_id, current_time, duration, time_listened=listened)
            except Exception as error:
                print(f"Progress will sync to Audiobookshelf later: {error}")
                continue
            try:
                self.store.mark_synced(item_id, saved_at)
            except OSError as error:
                print(f"Listening progress could not be marked as sent: {error}")


def sync_local_progress(client, store: LocalProgressStore) -> int:
    """Send listening done while the server could not be reached. Returns how many records were sent.

    If the server has a more recent record for a book (it was listened to somewhere else since),
    the server's is kept and the player's is dropped.
    """
    sent = 0
    for item_id, entry in store.load().items():
        if is_player_only_item(item_id) or not entry.unsynced:
            continue
        try:
            remote = client.get_progress(item_id) or {}
            server_updated = float(remote.get("lastUpdate") or 0) / 1000.0
            if server_updated <= entry.updated_at:
                client.update_progress(item_id, entry.current_time, entry.duration)
                sent += 1
            store.mark_synced(item_id, entry.updated_at)
        except AudiobookshelfError as error:
            print(f"Listening progress could not be sent yet: {error}")
            break
        except OSError as error:
            print(f"Listening progress could not be marked as sent: {error}")
    return sent


class ProgressSyncer:
    """Sends unsent listening progress to Audiobookshelf in the background once it can be reached."""

    def __init__(
        self,
        store: LocalProgressStore,
        client_loader: Callable[[], object],
        interval_seconds: float = SYNC_INTERVAL_SECONDS,
    ) -> None:
        self.store = store
        self.client_loader = client_loader
        self.interval_seconds = interval_seconds
        self._last_attempt: float | None = None
        self._running = threading.Event()

    def maybe_sync(self, now: float, online: bool, progress: dict[str, LocalProgress]) -> bool:
        """Start a background sync if there is something to send. Returns True if one started."""
        if not online or self._running.is_set():
            return False
        if self._last_attempt is not None and now - self._last_attempt < self.interval_seconds:
            return False
        if not any(entry.unsynced and not is_player_only_item(item_id) for item_id, entry in progress.items()):
            return False
        self._last_attempt = now
        self._running.set()
        threading.Thread(target=self._run, name="progress-sync", daemon=True).start()
        return True

    def wait(self, timeout: float = 5.0) -> bool:
        """For tests: wait for a running sync to finish."""
        end = time.monotonic() + timeout
        while self._running.is_set():
            if time.monotonic() >= end:
                return False
            time.sleep(0.01)
        return True

    def _run(self) -> None:
        try:
            sync_local_progress(self.client_loader(), self.store)
        except Exception as error:
            print(f"Listening progress sync failed: {error}")
        finally:
            self._running.clear()
