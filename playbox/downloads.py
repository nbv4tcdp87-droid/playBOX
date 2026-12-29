from __future__ import annotations

import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import auto_clean
from .api import AudiobookshelfClient, AudiobookshelfError, client_from_config
from .config import load_config
from .local_media import (
    LocalMediaError,
    cached_download_session,
    download_abs_item,
    free_bytes,
)
from .player_control import load_web_player_status


STATE_QUEUED = "queued"
STATE_DOWNLOADING = "downloading"
STATE_FAILED = "failed"
# Keep this much of the card free so logs and updates still work.
MIN_FREE_BYTES = 1_500_000_000
IDLE_EXIT_SECONDS = 30.0
# While something is playing, a download from the setup page is slowed to this speed (bytes per
# second, about 3 Mbit/s): far more than any audiobook needs to keep playing, and a modest load
# for a Pi Zero's single core, its Wi-Fi driver and its SD card, which also hold the audio.
PLAYING_DOWNLOAD_BYTES_PER_SECOND = 400_000
# The player's status is only believed to be current for this long.
PLAYER_STATUS_FRESH_SECONDS = 15.0
PLAYING_CHECK_SECONDS = 2.0
# The download thread yields to everything else when the CPU is busy.
DOWNLOAD_THREAD_NICE = 19


@dataclass(frozen=True)
class DownloadState:
    state: str
    message: str = ""

    @property
    def active(self) -> bool:
        return self.state in (STATE_QUEUED, STATE_DOWNLOADING)


def default_client() -> AudiobookshelfClient:
    config = load_config()
    if not config.is_ready:
        raise LocalMediaError("Audiobookshelf is not set up on this player.")
    return client_from_config(config, AudiobookshelfClient)


def pace_while_playing(
    rate: float = PLAYING_DOWNLOAD_BYTES_PER_SECOND,
    status_loader=load_web_player_status,
    wall_clock: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    recheck_seconds: float = PLAYING_CHECK_SECONDS,
) -> Callable[[], float | None]:
    """A `pace` function for download_abs_item: `rate` while the player is playing, otherwise None.

    "Playing" comes from the status the display service publishes; a status that has not been
    refreshed lately (the service is not running) counts as not playing.
    """
    checked_at: float | None = None
    current: float | None = None

    def pace() -> float | None:
        nonlocal checked_at, current
        now = clock()
        if checked_at is None or now - checked_at >= recheck_seconds:
            status = status_loader()
            playing = status.is_playing and wall_clock() - status.updated_at <= PLAYER_STATUS_FRESH_SECONDS
            current = rate if playing else None
            checked_at = now
        return current

    return pace


def lower_thread_priority(increment: int = DOWNLOAD_THREAD_NICE) -> None:
    """Make the calling thread yield to the player when the CPU is busy.

    Linux keeps a nice value per thread, so this leaves the setup page's other threads alone.
    Elsewhere it does nothing (a thread id is not a process id there).
    """
    if not sys.platform.startswith("linux"):
        return
    try:
        os.nice(increment)
    except OSError:
        pass


class DownloadManager:
    """Downloads Audiobookshelf books for offline listening, one at a time, in the background.

    Finished downloads are not tracked here: they are simply on disk (see offline_library).
    """

    def __init__(
        self,
        client_loader: Callable[[], AudiobookshelfClient] = default_client,
        downloader: Callable[..., object] = download_abs_item,
        free_space: Callable[[], int] = free_bytes,
        min_free_bytes: int = MIN_FREE_BYTES,
        pace: Callable[[], float | None] | None = None,
        make_room: Callable[[], dict] | None = None,
    ) -> None:
        self.client_loader = client_loader
        self.downloader = downloader
        self.free_space = free_space
        self.min_free_bytes = min_free_bytes
        self.pace = pace
        self.make_room = make_room or self._auto_clean_room
        self._states: dict[str, DownloadState] = {}
        self._pending: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def enqueue(self, item_id: str) -> bool:
        """Queue a book. Returns False when it is already on the player or already queued."""
        with self._lock:
            current = self._states.get(item_id)
            if current is not None and current.active:
                return False
            if cached_download_session(item_id) is not None:
                return False
            self._states[item_id] = DownloadState(STATE_QUEUED, "Waiting for its turn")
            self._pending.put(item_id)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="offline-downloads", daemon=True)
                self._worker.start()
        return True

    def states(self) -> dict[str, DownloadState]:
        with self._lock:
            return dict(self._states)

    def active(self) -> bool:
        return any(state.active for state in self.states().values())

    def wait_until_idle(self, timeout: float = 5.0) -> bool:
        """For tests: wait until nothing is queued or downloading."""
        end = time.monotonic() + timeout
        while self.active():
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)
        return True

    def _set(self, item_id: str, state: DownloadState | None) -> None:
        with self._lock:
            if state is None:
                self._states.pop(item_id, None)
            else:
                self._states[item_id] = state

    def _run(self) -> None:
        lower_thread_priority()
        while True:
            try:
                item_id = self._pending.get(timeout=IDLE_EXIT_SECONDS)
            except queue.Empty:
                with self._lock:
                    if self._pending.empty():
                        self._worker = None
                        return
                continue
            self._download(item_id)

    def _auto_clean_room(self) -> dict:
        # Judged by the same free-space reading as the rule below, so the two always agree.
        return auto_clean.make_room(sources=auto_clean.CleanSources(free_space=self.free_space))

    def _make_room(self, item_id: str) -> None:
        """Before the space rule is applied, let auto-clean (when the parent switched it on) remove finished books.

        Auto-clean aims for at least 2 GB free, more than the rule below asks for, so a download that
        was only held back by a full card now gets its chance. Whatever happens here, the rule decides.
        """
        try:
            result = self.make_room()
        except Exception as error:  # clearing space is a favour; it must never break a download
            print(f"Making room for {item_id} failed: {error}")
            return
        removed = result.get("removed") if isinstance(result, dict) else None
        if removed:
            books = "1 finished book" if len(removed) == 1 else f"{len(removed)} finished books"
            self._set(item_id, DownloadState(STATE_DOWNLOADING, f"Starting (removed {books} to make room)"))

    def _download(self, item_id: str) -> None:
        self._set(item_id, DownloadState(STATE_DOWNLOADING, "Starting"))
        self._make_room(item_id)
        try:
            if self.free_space() < self.min_free_bytes:
                raise LocalMediaError("Not enough free space on the player.")
            client = self.client_loader()
            options = {} if self.pace is None else {"pace": self.pace}
            self.downloader(
                client,
                item_id,
                on_progress=lambda done, total: self._set(
                    item_id,
                    DownloadState(STATE_DOWNLOADING, f"File {done} of {total}"),
                ),
                **options,
            )
        except (LocalMediaError, AudiobookshelfError, OSError) as error:
            print(f"Download of {item_id} failed: {error}")
            self._set(item_id, DownloadState(STATE_FAILED, str(error)))
        except Exception as error:  # a download must never take the setup page down
            print(f"Download of {item_id} failed unexpectedly: {error}")
            self._set(item_id, DownloadState(STATE_FAILED, "The download could not be completed."))
        else:
            self._set(item_id, None)
