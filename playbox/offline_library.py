from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .local_media import (
    cached_download_session,
    downloads_root,
    is_audio_file,
    local_item_id,
    media_root,
)
from .local_progress import LocalProgress
from .models import Book


CATALOG_REFRESH_SECONDS = 10.0


@dataclass(frozen=True)
class LocalItem:
    """Preloaded audio shown in the library: a folder of audio, or one audio file in the media folder."""

    id: str
    title: str


@dataclass(frozen=True)
class DownloadedItem:
    """An Audiobookshelf book whose audio is stored on the player."""

    item_id: str
    title: str
    author: str
    duration: float


def scan_local_items(root: Path | None = None) -> list[LocalItem]:
    base = root or media_root()
    if not base.is_dir():
        return []
    items: list[LocalItem] = []
    try:
        for directory, subdirectories, files in walk_visible(base):
            audio = [name for name in files if is_audio_file(directory / name)]
            if not audio:
                continue
            if directory == base:
                items.extend(LocalItem(local_item_id(name), Path(name).stem) for name in sorted(audio, key=str.casefold))
            else:
                items.append(LocalItem(local_item_id(directory.relative_to(base).as_posix()), directory.name))
    except OSError as error:
        print(f"Preloaded audio could not be listed: {error}")
    return items


def walk_visible(base: Path):
    """os.walk without hidden folders such as the downloads folder."""
    pending = [base]
    while pending:
        directory = pending.pop()
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name.casefold())
        except OSError:
            continue
        subdirectories = [entry for entry in entries if entry.is_dir() and not entry.name.startswith(".")]
        files = [entry.name for entry in entries if entry.is_file() and not entry.name.startswith(".")]
        yield directory, [entry.name for entry in subdirectories], files
        pending.extend(reversed(subdirectories))


def scan_downloads() -> dict[str, DownloadedItem]:
    root = downloads_root()
    if not root.is_dir():
        return {}
    found: dict[str, DownloadedItem] = {}
    try:
        directories = [entry for entry in root.iterdir() if entry.is_dir()]
    except OSError:
        return {}
    for directory in directories:
        session = cached_download_session(directory.name, directory)
        if session is not None:
            found[directory.name] = DownloadedItem(directory.name, session.title, session.author, session.duration)
    return found


class OfflineCatalog:
    """What is stored on the player, rescanned at most every CATALOG_REFRESH_SECONDS."""

    def __init__(self, refresh_seconds: float = CATALOG_REFRESH_SECONDS) -> None:
        self.refresh_seconds = refresh_seconds
        self.local_items: list[LocalItem] = []
        self.downloads: dict[str, DownloadedItem] = {}
        # Goes up whenever a scan finds something different from the one before.
        self.version = 0
        self._scanned_at: float | None = None

    def refresh(self, now: float, force: bool = False) -> bool:
        """Rescan if due. Returns True when a scan happened."""
        if not force and self._scanned_at is not None and now - self._scanned_at < self.refresh_seconds:
            return False
        self._scanned_at = now
        local_items = scan_local_items()
        downloads = scan_downloads()
        if local_items != self.local_items or downloads != self.downloads:
            self.version += 1
        self.local_items = local_items
        self.downloads = downloads
        return True


def compose_library(
    remote_books: list[Book],
    online: bool,
    local_items: list[LocalItem],
    downloads: dict[str, DownloadedItem],
    progress: dict[str, LocalProgress],
    remote_fetched_at: float,
) -> list[Book]:
    """The books to offer, given what the server listed and what is stored on the player.

    Online, everything the server lists is offered. Offline, only books that are stored on the
    player are. Preloaded audio is always offered. For a stored book the player's own record of
    where listening stopped is used when the server has not heard about it yet, or when it is newer
    than the list the server last gave.
    """
    books: list[Book] = []
    listed: set[str] = set()
    for book in remote_books:
        listed.add(book.id)
        if book.id.startswith("podcast:"):
            if online:
                books.append(book)
            continue
        if book.id in downloads:
            books.append(with_local_progress(book, progress.get(book.id), remote_fetched_at))
        elif online:
            books.append(book)
    for item_id, item in downloads.items():
        if item_id in listed:
            continue
        local = progress.get(item_id)
        books.append(
            with_local_progress(
                Book(id=item_id, title=item.title, author=item.author, duration=item.duration, cover_url=""),
                local,
                0.0,
            )
        )
    for item in local_items:
        local = progress.get(item.id)
        books.append(
            with_local_progress(
                Book(id=item.id, title=item.title, author="", duration=local.duration if local else 0.0, cover_url=""),
                local,
                0.0,
            )
        )
    return books


def with_local_progress(book: Book, local: LocalProgress | None, remote_fetched_at: float) -> Book:
    if local is None:
        return book
    # A record the server already has is only better than the list if the list is older than it.
    if not local.unsynced and local.updated_at <= remote_fetched_at:
        return book
    if local.finished:
        return replace(book, current_time=0.0, progress=1.0)
    return replace(
        book,
        current_time=local.current_time,
        progress=local.progress,
        duration=book.duration or local.duration,
    )


def replace_menu_books(menu, books: list[Book]) -> bool:
    """Swap the menu's list for `books`, keeping the same book selected. Returns True if it changed."""
    return menu.replace_books(books)

