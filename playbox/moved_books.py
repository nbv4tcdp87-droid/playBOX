"""A book that the Audiobookshelf server has given a new id.

That happens when a library is removed and added again, or a book's folder moves. The player knows stored books by id
only, so it would download the whole book a second time and keep the old copy for good. When a book is downloaded, a
stored copy of the same book under an id the server no longer lists supplies the files instead, and once every file has
come from it, the cards and the place reached move to the new id and the old copy is removed.

Finding an earlier copy is a favour: whatever goes wrong here, the book is downloaded the ordinary way.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .auto_clean import playing_item_ids
from .config import load_config
from .library_cache import load_cached_books
from .local_media import cached_download_session, downloads_root, remove_download
from .local_progress import LocalProgressStore
from .media_manage import retarget_cards
from .models import PlaybackSession
from .nfc_cards import ACTION_ABS

# The same audio measured again by the server can differ by a rounding, not by more.
TRACK_TOLERANCE_SECONDS = 0.5


@dataclass(frozen=True)
class EarlierCopy:
    item_id: str
    title: str
    files: tuple[Path, ...]  # in track order


def find_earlier_copy(item_id: str, remote: PlaybackSession) -> EarlierCopy | None:
    """A stored copy of the book the server calls `item_id`, kept under an id it no longer lists."""
    try:
        listed = {book.id for book in load_cached_books(load_config())}
        # Without a list that has the new id in it, nothing says any other id is gone.
        if item_id not in listed:
            return None
        for directory in sorted(downloads_root().iterdir()):
            if directory.name in listed or not directory.is_dir():
                continue
            stored = cached_download_session(directory.name, directory)
            if stored is not None and same_book(stored, remote):
                files = tuple(Path(url2pathname(urlsplit(track.url).path)) for track in stored.tracks)
                return EarlierCopy(directory.name, stored.title, files)
    except Exception as error:
        print(f"Looking for an earlier copy of {item_id} failed: {error}")
    return None


def same_book(stored: PlaybackSession, remote: PlaybackSession) -> bool:
    """The same title, cut into the same tracks. Each file's size is checked too before it is used."""
    if normalized(stored.title) != normalized(remote.title) or len(stored.tracks) != len(remote.tracks):
        return False
    return all(abs(a.duration - b.duration) <= TRACK_TOLERANCE_SECONDS for a, b in zip(stored.tracks, remote.tracks))


def normalized(title: str) -> str:
    return " ".join(title.split()).casefold()


def reuse_file(source: Path, target: Path, size: int | None) -> bool:
    """Put `source` at `target` without copying it, if it is exactly the size the server is about to send."""
    try:
        if size is None or source.stat().st_size != size:
            return False
        os.link(source, target)  # a second name for the same file: no space used, and the old copy stays whole
    except OSError:
        return False
    return True


def replace_copy(old: EarlierCopy, new_id: str) -> None:
    """`new_id` now holds every file of `old`: move what pointed at the old id, then remove the old copy."""
    try:
        if old.item_id in playing_item_ids({old.item_id: old.title}):
            return  # leave the copy being listened to alone; it stays listed and can be removed later
        retarget_cards(ACTION_ABS, old.item_id, new_id)
        progress = LocalProgressStore()
        if progress.get(new_id) is None:
            progress.rename_items(old.item_id, new_id)
        remove_download(old.item_id)
        print(f"'{old.title}' has a new id on the server: {old.item_id} is now {new_id}")
    except Exception as error:
        print(f"The earlier copy {old.item_id} was kept: {error}")
