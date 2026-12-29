from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .config import AppConfig, load_config, valid_auto_clean_min_free_gb
from .library_cache import load_cached_books
from .local_media import (
    MANIFEST_NAME,
    LocalMediaError,
    download_dir_for_item,
    free_bytes,
    remove_download,
)
from .local_progress import FINISHED_FRACTION, LocalProgress, LocalProgressStore
from .models import Book
from .nfc_cards import ACTION_ABS, NfcCard, load_cards
from .offline_library import DownloadedItem, scan_downloads
from .player_control import WebPlayerStatus, load_web_player_status
from .player_state import LastPlaybackState, load_player_state


# The setup page offers whole gigabytes; the existing 1.5 GB download rule is in decimal gigabytes too.
GB = 1_000_000_000
# A new download or upload keeps this much free on top of its own size so logs and updates still work.
RESERVE_BYTES = 1024 * 1024 * 1024
# How often the background thread looks at the free space, and how soon after the setup server starts.
CHECK_INTERVAL_SECONDS = 600.0
FIRST_CHECK_SECONDS = 60.0
# The player publishes its status a few times a second while it runs (at least every 5 s when nothing
# changes); an older one says nothing about what is loaded now.
STATUS_FRESH_SECONDS = 15.0
# A book played this recently still counts as playing: a card tap or a menu choice takes a few seconds
# to load, and nothing is published as loaded in between.
RECENT_PLAY_SECONDS = 300.0

REASON_CARD = "An NFC card plays it"
REASON_PLAYING = "Playing now"

# Only one clean-up at a time: the checker thread, a queued download and the "Clean up now" button
# may all ask at once, and two of them must not remove the same book twice.
_CLEAN_LOCK = threading.Lock()


@dataclass(frozen=True)
class CleanCandidate:
    """A downloaded book that was listened to all the way through and may be removed."""

    item_id: str
    title: str
    size_bytes: int
    # Epoch seconds: when the local progress last changed (the moment it was finished) or, when only the
    # server knows the book is finished, when this copy was downloaded (the server's list has no time).
    finished_at: float


def load_local_progress() -> dict[str, LocalProgress]:
    # A new store each time, so the path follows the environment (the setup server runs as root).
    return LocalProgressStore().load()


def folder_size(path: Path) -> int:
    """Bytes in a folder, not following links, so nothing outside it is ever counted."""
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        total += folder_size(Path(entry.path))
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def download_size(item_id: str) -> int:
    try:
        return folder_size(download_dir_for_item(item_id))
    except LocalMediaError:
        return 0


def downloaded_at(item_id: str) -> float:
    """When a copy was finished downloading (its manifest is written last), or 0 if that cannot be read."""
    try:
        return (download_dir_for_item(item_id) / MANIFEST_NAME).stat().st_mtime
    except (LocalMediaError, OSError):
        return 0.0


def remove_finished_download(item_id: str) -> None:
    """Remove one downloaded book. Raises when its folder is still there afterwards.

    local_media.remove_download ignores errors; a clean-up that counted a book as removed while its
    files were still using the card would report room that is not there.
    """
    directory = download_dir_for_item(item_id)  # refuses anything that is not a plain item id
    if directory.is_symlink():
        raise OSError(f"{directory.name} is a link, not a download")
    remove_download(item_id)
    if directory.exists():
        raise OSError(f"{directory.name} is still there after removing it")


def playing_item_ids(
    titles: Mapping[str, str],
    status_loader: Callable[[], WebPlayerStatus] = load_web_player_status,
    state_loader: Callable[[], LastPlaybackState | None] = load_player_state,
    clock: Callable[[], float] = time.time,
) -> set[str]:
    """Which of the books in `titles` (item id -> title) the player has loaded or just played.

    The web player status says what is loaded (title, no item id); the last-playback file names the
    item that was played last (its id, and its title). The ids come from the downloads on disk.
    A loaded book counts whether it plays or is paused: it can resume at any moment. When the status
    is missing or stale the service may be stopped or busy, so what is loaded cannot be known and the
    book played last is assumed to still be.
    """
    now = clock()
    status = safely(status_loader)
    state = safely(state_loader)
    last_id = state.book_id if state is not None else ""
    playing: set[str] = set()

    status_known = status is not None and abs(now - status.updated_at) <= STATUS_FRESH_SECONDS
    if not status_known:
        if last_id:
            playing.add(last_id)
        return playing

    if status.has_session:
        loaded = normalized_title(status.title)
        playing.update(item_id for item_id, title in titles.items() if normalized_title(title) == loaded)
        if last_id and state is not None and normalized_title(state.title) == loaded:
            playing.add(last_id)
    # A future time (the clock was set back) counts as recent too, which is the safe side.
    if last_id and state is not None and now - state.updated_at <= RECENT_PLAY_SECONDS:
        playing.add(last_id)
    return playing


def safely(loader: Callable[[], object]):
    try:
        return loader()
    except Exception as error:
        print(f"Auto-clean could not read the player's state: {error}")
        return None


def normalized_title(title: str) -> str:
    return " ".join(title.split()).casefold()


@dataclass(frozen=True)
class CleanSources:
    """Everything auto-clean reads or does, so tests can replace each piece."""

    progress_loader: Callable[[], dict[str, LocalProgress]] = load_local_progress
    downloads_scanner: Callable[[], dict[str, DownloadedItem]] = scan_downloads
    cards_loader: Callable[[], list[NfcCard]] = load_cards
    books_loader: Callable[[AppConfig], list[Book]] = load_cached_books
    free_space: Callable[[], int] = free_bytes
    remover: Callable[[str], None] = remove_finished_download
    # Takes {item id: title} and returns the ids among them that are loaded or were just played.
    playing_provider: Callable[[Mapping[str, str]], set[str]] = playing_item_ids


def min_free_bytes(config: AppConfig) -> int:
    return valid_auto_clean_min_free_gb(config.auto_clean_min_free_gb) * GB


def target_free_bytes(config: AppConfig, needed_bytes: int = 0) -> int:
    """How much should be free: the parent's setting, or more when something big is about to arrive."""
    return max(min_free_bytes(config), max(0, int(needed_bytes)) + RESERVE_BYTES)


def finished_downloads(
    config: AppConfig | None = None,
    sources: CleanSources | None = None,
) -> tuple[list[CleanCandidate], list[dict]]:
    """(books that can be removed, oldest finished first; finished books that are kept, and why).

    A book is finished when its local progress says so, or, with no local progress, when the library
    list the server last gave says so. Finished books that an NFC card plays, or that are loaded in the
    player now, are kept. When anything needed to decide cannot be read, nothing is offered.
    """
    sources = sources or CleanSources()
    try:
        config = config or load_config()
        downloads = sources.downloads_scanner()
        if not downloads:
            return [], []
        progress = sources.progress_loader()
        card_books = {card.target for card in sources.cards_loader() if card.action == ACTION_ABS}
        playing = sources.playing_provider({item_id: item.title for item_id, item in downloads.items()})
        finished = finished_times(config, sources, downloads, progress)
    except Exception as error:
        print(f"Auto-clean could not look at the downloads: {error}")
        return [], []

    candidates: list[CleanCandidate] = []
    protected: list[dict] = []
    for item_id, finished_at in finished.items():
        title = downloads[item_id].title
        if item_id in playing:
            protected.append({"item_id": item_id, "title": title, "reason": REASON_PLAYING})
        elif item_id in card_books:
            protected.append({"item_id": item_id, "title": title, "reason": REASON_CARD})
        else:
            candidates.append(CleanCandidate(item_id, title, download_size(item_id), finished_at))
    candidates.sort(key=lambda candidate: (candidate.finished_at, candidate.title.casefold(), candidate.item_id))
    protected.sort(key=lambda entry: (entry["title"].casefold(), entry["item_id"]))
    return candidates, protected


def finished_times(
    config: AppConfig,
    sources: CleanSources,
    downloads: Mapping[str, DownloadedItem],
    progress: Mapping[str, LocalProgress],
) -> dict[str, float]:
    """item id -> finishing time, for the downloaded books that were listened to all the way through."""
    server_books: dict[str, Book] | None = None  # read only if a book has no local record
    finished: dict[str, float] = {}
    for item_id in downloads:
        local = progress.get(item_id)
        if local is not None:
            # The player's own record is newer than the server's list, and a restarted book is not finished.
            if local.finished:
                finished[item_id] = local.updated_at
            continue
        if server_books is None:
            server_books = {book.id: book for book in sources.books_loader(config)}
        book = server_books.get(item_id)
        if book is not None and book.progress >= FINISHED_FRACTION:
            finished[item_id] = downloaded_at(item_id)
    return finished


def free_space_or_zero(sources: CleanSources) -> int:
    try:
        return int(sources.free_space())
    except Exception as error:
        print(f"Auto-clean could not read the free space: {error}")
        return 0


def preview(config: AppConfig | None = None, sources: CleanSources | None = None) -> dict:
    """What "Clean up now" would remove and what is kept, for the setup page."""
    sources = sources or CleanSources()
    config = config or load_config()
    candidates, protected = finished_downloads(config, sources)
    return {
        "candidates": [
            {
                "item_id": candidate.item_id,
                "title": candidate.title,
                "size": candidate.size_bytes,
                "finished_at": candidate.finished_at,
            }
            for candidate in candidates
        ],
        "protected": protected,
        "total_bytes": sum(candidate.size_bytes for candidate in candidates),
        "free_bytes": free_space_or_zero(sources),
        "min_free_bytes": min_free_bytes(config),
        "enabled": bool(config.auto_clean_enabled),
    }


def remove_candidates(
    candidates: list[CleanCandidate],
    sources: CleanSources,
    remover: Callable[[str], None],
    keep_going: Callable[[], bool] = lambda: True,
) -> tuple[list[str], int]:
    """Remove books in the order given until `keep_going()` says stop. Returns (titles, bytes) removed.

    A book that began playing since the list was made is skipped, and a book that cannot be removed is
    left and the next one tried.
    """
    titles = {candidate.item_id: candidate.title for candidate in candidates}
    removed: list[str] = []
    freed = 0
    for candidate in candidates:
        try:
            if not keep_going():
                break
        except Exception as error:  # cannot tell whether more room is needed: stop rather than guess
            print(f"Auto-clean could not read the free space: {error}")
            break
        try:
            playing_now = candidate.item_id in sources.playing_provider(titles)
        except Exception as error:  # cannot tell whether it is in use: leave it
            print(f"Auto-clean left {candidate.title!r}: {error}")
            continue
        if playing_now:
            print(f"Auto-clean left {candidate.title!r}: it started playing")
            continue
        try:
            remover(candidate.item_id)
        except Exception as error:
            print(f"Auto-clean could not remove {candidate.title!r}: {error}")
            continue
        print(f"Auto-clean removed the finished book {candidate.title!r} ({candidate.size_bytes} bytes)")
        removed.append(candidate.title)
        freed += candidate.size_bytes
    return removed, freed


def clean_now(
    config: AppConfig | None = None,
    remover: Callable[[str], None] | None = None,
    sources: CleanSources | None = None,
) -> dict:
    """Remove every finished book that is not kept, whatever the automatic setting says.

    This is the "Clean up now" button: the parent asked for it. Returns {"removed": titles, "freed_bytes": n}.
    """
    sources = sources or CleanSources()
    remover = remover or sources.remover
    try:
        with _CLEAN_LOCK:
            candidates, _protected = finished_downloads(config, sources)
            removed, freed = remove_candidates(candidates, sources, remover)
    except Exception as error:
        print(f"Auto-clean failed: {error}")
        return {"removed": [], "freed_bytes": 0}
    return {"removed": removed, "freed_bytes": freed}


def make_room(
    needed_bytes: int = 0,
    config: AppConfig | None = None,
    remover: Callable[[str], None] | None = None,
    sources: CleanSources | None = None,
) -> dict:
    """Remove finished books, oldest first, until enough is free for `needed_bytes` (plus a reserve).

    Does nothing unless the parent switched auto-clean on. Stops as soon as the target is met, never
    removes a book that is kept, and never raises. Returns {"removed": titles, "freed_bytes": n,
    "enough": whether there is room now}.
    """
    sources = sources or CleanSources()
    remover = remover or sources.remover
    removed: list[str] = []
    freed = 0
    try:
        config = config or load_config()
        target = target_free_bytes(config, needed_bytes)
        free = sources.free_space()
        if not config.auto_clean_enabled or free >= target:
            return {"removed": removed, "freed_bytes": freed, "enough": free >= target}
        with _CLEAN_LOCK:
            candidates, _protected = finished_downloads(config, sources)
            removed, freed = remove_candidates(
                candidates,
                sources,
                remover,
                keep_going=lambda: sources.free_space() < target,
            )
        return {"removed": removed, "freed_bytes": freed, "enough": sources.free_space() >= target}
    except Exception as error:
        print(f"Auto-clean failed: {error}")
        return {"removed": removed, "freed_bytes": freed, "enough": False}


class AutoCleaner:
    """Looks at the free space every few minutes and, if auto-clean is on and space is low, makes room.

    It runs on a daemon thread inside the setup server. When there is nothing to do a check is one read
    of the settings and one disk_usage call; the downloads are only scanned when space is actually low.
    """

    def __init__(
        self,
        interval_seconds: float = CHECK_INTERVAL_SECONDS,
        first_check_seconds: float = FIRST_CHECK_SECONDS,
        clock: Callable[[], float] = time.time,
        wait: Callable[[float], bool] | None = None,
        config_loader: Callable[[], AppConfig] = load_config,
        sources: CleanSources | None = None,
        room_maker: Callable[..., dict] = make_room,
    ) -> None:
        self.interval_seconds = interval_seconds
        self.first_check_seconds = first_check_seconds
        self.clock = clock
        self.config_loader = config_loader
        self.sources = sources or CleanSources()
        self.room_maker = room_maker
        self.last_checked_at: float | None = None
        self._stop = threading.Event()
        # Returns True when told to stop, like Event.wait; a test can pass a fake that does not sleep.
        self._wait = wait or self._stop.wait
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self.run_loop, name="auto-clean", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            thread = self._thread
            self._thread = None
        self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def run_loop(self) -> None:
        delay = self.first_check_seconds
        while not self._wait(delay):
            self.run_once()
            delay = self.interval_seconds

    def run_once(self) -> dict | None:
        """One check. Returns what make_room did, or None when nothing needed doing."""
        self.last_checked_at = self.clock()
        try:
            config = self.config_loader()
            if not config.auto_clean_enabled:
                return None
            if self.sources.free_space() >= min_free_bytes(config):
                return None
            return self.room_maker(config=config, sources=self.sources)
        except Exception as error:  # the thread must outlive any one bad check
            print(f"Auto-clean check failed: {error}")
            return None


AUTO_CLEANER = AutoCleaner()
