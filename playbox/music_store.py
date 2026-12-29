"""The music on the player: albums and playlists copied from Navidrome, in the hidden folder `.music` of the media folder.

  songs/<song id>.<type>        each song once, however many albums and playlists it is in
  collections/<kind>-<id>.json  an album or playlist: its title and its songs in order
  collections/<kind>-<id>.jpg   its cover

The setup page writes here and the display service reads, so a collection's file is put in place whole, after its songs.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .local_media import make_owned_directory, media_root
from .models import natural_key
from .navidrome import Collection, valid_collection_id, valid_id
from .storage import finalize_storage_file

FOLDER_NAME = ".music"
PART_SUFFIX = ".part"
_LOCK = threading.RLock()


@dataclass(frozen=True)
class StoredSong:
    id: str
    title: str
    artist: str = ""
    seconds: float = 0.0
    file: str = ""  # its name in the songs folder


@dataclass(frozen=True)
class StoredCollection:
    id: str
    title: str
    artist: str = ""
    artist_id: str = ""
    changed: str = ""
    added: float = 0.0
    songs: tuple[StoredSong, ...] = field(default_factory=tuple)

    @property
    def complete(self) -> bool:
        return all(song_path(song) is not None for song in self.songs)


def music_root() -> Path:
    return media_root() / FOLDER_NAME


def songs_folder() -> Path:
    return music_root() / "songs"


def collections_folder() -> Path:
    return music_root() / "collections"


def _place(collection_id: str, suffix: str) -> Path:
    if not valid_collection_id(collection_id):
        raise ValueError("Not an album or playlist.")
    return collections_folder() / (collection_id.replace(":", "-", 1) + suffix)


def song_path(song: StoredSong) -> Path | None:
    path = songs_folder() / song.file
    return path if song.file and Path(song.file).name == song.file and path.is_file() else None


def find_song(song_id: str) -> Path | None:
    """A song's file, whichever album or playlist it came with."""
    if not valid_id(song_id):
        return None
    return next((path for path in songs_folder().glob(f"{song_id}.*") if path.suffix != PART_SUFFIX), None)


def cover_path(collection_id: str) -> Path | None:
    path = _place(collection_id, ".jpg")
    return path if path.is_file() else None


def any_stored() -> bool:
    return next(collections_folder().glob("*.json"), None) is not None


def load(collection_id: str) -> StoredCollection | None:
    try:
        return _read(_place(collection_id, ".json"))
    except ValueError:
        return None


def _read(path: Path) -> StoredCollection | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        songs = tuple(StoredSong(**song) for song in data.pop("songs"))
        found = StoredCollection(**data, songs=songs)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return found if valid_collection_id(found.id) else None


def collections() -> list[StoredCollection]:
    found = [_read(path) for path in collections_folder().glob("*.json")]
    return sorted((entry for entry in found if entry is not None), key=lambda entry: natural_key(entry.title))


def size_of(collection: StoredCollection) -> int:
    total = 0
    for song in {song.file: song for song in collection.songs}.values():
        path = song_path(song)
        total += path.stat().st_size if path is not None else 0
    return total


def save(collection: Collection, files: dict[str, str], clock=time.time) -> StoredCollection:
    """Write down an album or playlist whose songs are in the songs folder (`files`: song id -> file name)."""
    stored = StoredCollection(
        id=collection.id,
        title=collection.title,
        artist=collection.artist,
        artist_id=collection.artist_id,
        changed=collection.changed,
        added=clock(),
        songs=tuple(StoredSong(song.id, song.title, song.artist, song.seconds, files[song.id]) for song in collection.songs),
    )
    with _LOCK:
        write_file(_place(collection.id, ".json"), json.dumps(asdict(stored), ensure_ascii=False, indent=1).encode("utf-8"))
    return stored


def save_cover(collection_id: str, picture: bytes) -> None:
    write_file(_place(collection_id, ".jpg"), picture)


def write_file(path: Path, data: bytes) -> None:
    make_owned_directory(path.parent)
    temporary = path.with_name(path.name + PART_SUFFIX)
    try:
        temporary.write_bytes(data)
        finalize_storage_file(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def remove(collection_id: str) -> bool:
    """Take an album or playlist off the player, with the songs that nothing else on it uses."""
    with _LOCK:
        if load(collection_id) is None:
            return False
        try:
            _place(collection_id, ".json").unlink()
            _place(collection_id, ".jpg").unlink(missing_ok=True)
        except OSError:
            return False
        sweep()
    return True


def sweep(keep: frozenset[str] = frozenset()) -> None:
    """Delete the songs no album or playlist uses, and half-written files. `keep` names songs that are about to be used."""
    with _LOCK:
        paths = list(collections_folder().glob("*.json"))
        stored = [_read(path) for path in paths]
        if None in stored:  # one could not be read, so what it uses is unknown: better a few songs too many
            return
        used = {song.file for collection in stored for song in collection.songs}
        for path in songs_folder().glob("*"):
            if path.name not in used and path.stem.split(".")[0] not in keep:
                try:
                    path.unlink()
                except OSError:
                    pass
