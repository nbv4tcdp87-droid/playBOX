"""A book that was renamed on the Audiobookshelf server.

The player's list follows the server, but two things are written once and would keep the old name for good: the
manifest of a stored copy (the name on the playing screen and the Overview tab) and the name of an NFC card made for the
book. Both are brought up to date when the list is saved. A card that was given its own name is left as it is.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace

from .config import AppConfig
from .library_cache import load_cached_books, save_cached_books
from .local_media import MANIFEST_NAME, LocalMediaError, download_dir_for_item
from .models import Book
from .nfc_cards import ACTION_ABS, load_cards, save_cards
from .storage import apply_configured_owner


def save_library(config: AppConfig, books: list[Book]) -> None:
    """Save the list the server just gave, then pass any new names on to what was written under the old ones."""
    earlier = {book.id: book for book in load_cached_books(config)}
    save_cached_books(config, books)
    try:
        follow_renames(earlier, books)
    except Exception as error:  # the list is saved; the names are tried again with the next one
        print(f"Renamed books were not updated: {error}")


def follow_renames(earlier: dict[str, Book], books: list[Book]) -> None:
    renamed: dict[str, tuple[set[str], str]] = {}  # item id -> (the names it went by, the name it has now)
    for book in books:
        if book.id.startswith("podcast:"):
            continue
        old_names: set[str] = set()
        stored_title = rename_stored_copy(book)
        if stored_title:
            old_names |= {stored_title, replace(book, title=stored_title).display_title}
        before = earlier.get(book.id)
        if before is not None and before.display_title != book.display_title:
            old_names |= {before.title, before.display_title}
        if old_names:
            renamed[book.id] = (old_names, book.display_title)
    if renamed:
        rename_cards(renamed)


def rename_stored_copy(book: Book) -> str:
    """Give the stored copy the server's title and author. Returns the title it had, or "" if that did not change."""
    try:
        path = download_dir_for_item(book.id) / MANIFEST_NAME
        stored_at = path.stat()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        title = str(manifest.get("title", ""))
        author = book.author or manifest.get("author", "")
        if title == book.title and manifest.get("author", "") == author:
            return ""
        manifest.update(title=book.title, author=author)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        apply_configured_owner(temporary)
        # The file's date is when the book was downloaded: the list sorts by it and auto-clean goes by it.
        os.utime(temporary, ns=(stored_at.st_atime_ns, stored_at.st_mtime_ns))
        temporary.replace(path)
    except (LocalMediaError, OSError, ValueError, AttributeError):
        return ""  # not stored (the usual case), or not readable
    return title if title != book.title else ""


def rename_cards(renamed: dict[str, tuple[set[str], str]]) -> None:
    cards = load_cards()
    updated = [
        replace(card, label=renamed[card.target][1])
        if card.action == ACTION_ABS and card.target in renamed and card.label in renamed[card.target][0]
        else card
        for card in cards
    ]
    if updated != cards:
        save_cards(updated)
