"""Renaming, removing and downloading the media stored on the player, for the setup page's "Manage media" tab.

Four kinds of media live on the player:

  audio   preloaded audio in the media folder (`~/playbox-media`): a folder of audio, or one audio file
  music   albums and playlists from Navidrome, in a hidden folder of the media folder (see music_store.py)
  game    NES, SNES and arcade games in `~/playbox-games/<system>/`
  video   videos in `~/playbox-videos`

Everything here works from a name the browser sent, so every function checks that the name is one of the listed
items (never a path it built itself) before touching the disk. NFC cards and "where I stopped" records remember an
item by its place in these folders, so renaming moves them along with the file; removing leaves the cards alone (they
would just say the item is missing) and the page warns when a card still uses what is being removed.

The web server runs as root and these functions only rename, delete or read files, so nothing here changes who owns a file.
"""
from __future__ import annotations

import os
import shutil
import time
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterable

from . import jellyfin_store, music_store, tv_catalog
from .local_media import AUDIO_EXTENSIONS, is_audio_file, local_item_id, media_root
from .local_progress import LocalProgressStore
from .models import natural_key
from .nfc_cards import ACTION_GAME, ACTION_LOCAL, ACTION_VIDEO, NfcCard, load_cards, save_cards
from .offline_library import scan_local_items

MAX_NAME_CHARS = 120
# One audio file sent through the web page (an audiobook as a single .m4b can be a few hundred megabytes).
MAX_AUDIO_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
# A "remove selected" request names at most this many items, so one request cannot hold the page for minutes.
MAX_BULK_ITEMS = 300
SIZE_CACHE_SECONDS = 15.0
# Characters that cannot be in a file name on the player's disk, or would make a name mean a path.
_FORBIDDEN_LOCAL_CHARS = frozenset('/\\:*?"<>|')


class MediaError(ValueError):
    """Something the person managing media should be told, in words they can act on."""


@dataclass(frozen=True)
class RenameResult:
    old_relative: str
    new_relative: str
    cards_updated: int = 0


@dataclass(frozen=True)
class LocalAudioEntry:
    """One preloaded audio item as the page lists it."""

    relative: str
    title: str
    is_folder: bool
    size: int
    files: int
    cards: tuple[str, ...] = field(default_factory=tuple)
    modified: float = 0.0


# --- names -------------------------------------------------------------------------------------------------------


def clean_local_name(name: str) -> str:
    """A new name for preloaded audio: a plain name with no path in it. Accents and spaces are fine."""
    text = "".join(char for char in name if char.isprintable() and char not in _FORBIDDEN_LOCAL_CHARS)
    text = " ".join(text.split()).lstrip(".").rstrip(" .")
    if not any(char.isalnum() for char in text):
        raise MediaError("Type a new name.")
    return text[:MAX_NAME_CHARS].rstrip(" .")


def new_file_name(typed: str, old_name: str, cleaner) -> str:
    """The new file name: what was typed, with the old extension kept (and not doubled if it was typed too)."""
    suffix = Path(old_name).suffix
    stem = typed.strip()
    if suffix and stem.lower().endswith(suffix.lower()):
        stem = stem[: -len(suffix)]
    if not any(char.isalnum() for char in stem):
        raise MediaError("Type a new name.")
    try:
        return cleaner(stem + suffix)
    except ValueError as error:
        raise MediaError(str(error)) from error


# --- games and videos ----------------------------------------------------------------------------------------------


def stored_tv_files(kind: str, games: Path | None = None, videos: Path | None = None) -> dict[str, Path]:
    """Every stored game or video, keyed by its path below that kind's folder: the only paths a request may name."""
    if kind == "game":
        root = games or tv_catalog.games_root()
        items = [item for group in tv_catalog.scan_games(root).values() for item in group]
    elif kind == "video":
        root = videos or tv_catalog.videos_root()
        items = tv_catalog.scan_videos(root)
    else:
        return {}
    files: dict[str, Path] = {}
    for item in items:
        path = Path(item.path)
        try:
            files[path.relative_to(root).as_posix()] = path
        except ValueError:
            continue
    return files


def remove_stored_tv_file(kind: str, relative_path: str, games: Path | None = None, videos: Path | None = None) -> bool:
    """Delete one stored game or video named by the browser. The name must match a listed file exactly."""
    path = stored_tv_files(kind, games, videos).get(relative_path)
    if path is None:
        return False
    try:
        removed = tv_catalog.remove_item(path, games, videos)
    except OSError:
        return False
    clear_size_cache()
    return removed


def tv_file_for_download(kind: str, relative_path: str, games: Path | None = None, videos: Path | None = None) -> Path | None:
    return stored_tv_files(kind, games, videos).get(relative_path)


def is_arcade_path(relative_path: str) -> bool:
    """Arcade games are found by their file name (a ROM set called pacman.zip), so they cannot be renamed."""
    system = tv_catalog.SYSTEMS.get("arcade")
    return system is not None and relative_path.replace("\\", "/").split("/")[0] == system.folder


def rename_tv_file(
    kind: str,
    relative_path: str,
    typed_name: str,
    games: Path | None = None,
    videos: Path | None = None,
) -> RenameResult:
    """Rename a stored game or video inside its own folder, keeping its extension, and follow it with any NFC card."""
    path = stored_tv_files(kind, games, videos).get(relative_path)
    if path is None:
        raise MediaError("That file is not stored on the player.")
    if kind == "game" and is_arcade_path(relative_path):
        raise MediaError(
            "Arcade games are found by their file name, so they cannot be renamed. "
            "Remove it and upload it again under the right name if you need to."
        )
    allowed = frozenset({path.suffix.lower()})
    new_name = new_file_name(typed_name, path.name, lambda name: tv_catalog.safe_upload_name(name, allowed))
    if new_name == path.name:
        raise MediaError("That is already its name.")
    target = path.with_name(new_name)
    if target.exists():
        raise MediaError(f"There is already a file called {new_name} in that folder.")
    try:
        path.rename(target)
    except OSError as error:
        raise MediaError(f"The player could not rename it: {error.strerror or error}") from error
    root = (games or tv_catalog.games_root()) if kind == "game" else (videos or tv_catalog.videos_root())
    new_relative = target.relative_to(root).as_posix()
    action = ACTION_GAME if kind == "game" else ACTION_VIDEO
    updated = retarget_cards(action, relative_path, new_relative)
    if kind == "video":
        jellyfin_store.follow_rename(relative_path, new_relative)
    clear_size_cache()
    return RenameResult(relative_path, new_relative, updated)


# --- preloaded audio ---------------------------------------------------------------------------------------------


def local_relative(item_id: str) -> str:
    return item_id[len("local:") :] if item_id.startswith("local:") else item_id


def listed_local_paths(root: Path | None = None) -> dict[str, Path]:
    """Every preloaded audio item the player lists, keyed by its place in the media folder."""
    base = root or media_root()
    return {local_relative(item.id): base / local_relative(item.id) for item in scan_local_items(base)}


def audio_files_in(path: Path) -> list[Path]:
    """The audio of an item: the file itself, or the audio files directly inside the folder."""
    if path.is_file():
        return [path] if is_audio_file(path) else []
    try:
        return sorted((child for child in path.iterdir() if is_audio_file(child)), key=lambda child: child.name.casefold())
    except OSError:
        return []


def local_audio_entries(root: Path | None = None, cards: Iterable[NfcCard] | None = None) -> list[LocalAudioEntry]:
    base = root or media_root()
    all_cards = list(load_cards() if cards is None else cards)
    entries: list[LocalAudioEntry] = []
    for item in scan_local_items(base):
        relative = local_relative(item.id)
        path = base / relative
        files = audio_files_in(path)
        size = 0
        modified = 0.0
        for file in files:
            try:
                info = file.stat()
            except OSError:
                continue
            size += info.st_size
            modified = max(modified, info.st_mtime)
        entries.append(
            LocalAudioEntry(
                relative=relative,
                title=item.title,
                is_folder=path.is_dir(),
                size=size,
                files=len(files),
                cards=cards_using(ACTION_LOCAL, relative, all_cards),
                modified=modified,
            )
        )
    entries.sort(key=lambda entry: natural_key(entry.title))
    return entries


def rename_local_audio(
    relative_path: str,
    typed_name: str,
    root: Path | None = None,
    progress: LocalProgressStore | None = None,
) -> RenameResult:
    """Rename a preloaded audio file or folder. Cards that play it and the place where listening stopped move with it."""
    base = root or media_root()
    path = listed_local_paths(base).get(relative_path)
    if path is None:
        raise MediaError("That audio is not stored on the player.")
    if path.is_dir():
        new_name = clean_local_name(typed_name)
    else:
        new_name = new_file_name(typed_name, path.name, clean_local_name)
    if new_name == path.name:
        raise MediaError("That is already its name.")
    target = path.with_name(new_name)
    if target.exists():
        raise MediaError(f"There is already something called {new_name} here.")
    try:
        path.rename(target)
    except OSError as error:
        raise MediaError(f"The player could not rename it: {error.strerror or error}") from error
    new_relative = target.relative_to(base).as_posix()
    updated = retarget_cards(ACTION_LOCAL, relative_path, new_relative)
    (progress or LocalProgressStore()).rename_items(local_item_id(relative_path), local_item_id(new_relative))
    return RenameResult(relative_path, new_relative, updated)


def remove_local_audio(relative_path: str, root: Path | None = None, progress: LocalProgressStore | None = None) -> bool:
    """Delete a preloaded audio file, or the files of a folder (and the folder, once it is empty).

    Folders inside it hold other items, so they are left alone: only the files directly in the folder go.
    """
    base = root or media_root()
    path = listed_local_paths(base).get(relative_path)
    if path is None:
        return False
    try:
        if path.is_dir():
            for child in path.iterdir():
                if child.is_file() or child.is_symlink():
                    child.unlink()
            try:
                path.rmdir()
            except OSError:
                pass  # still holds a folder with other audio in it
        else:
            path.unlink()
    except OSError:
        return False
    (progress or LocalProgressStore()).forget(local_item_id(relative_path))
    clear_size_cache()
    return True


def local_audio_for_download(relative_path: str, root: Path | None = None) -> Path | None:
    return listed_local_paths(root).get(relative_path)


def write_folder_zip(folder: Path, output: BinaryIO) -> None:
    """Write the folder's files as a zip to `output`, which may be a socket (it is never seeked). Audio is already
    compressed, so files are stored as they are: this costs the Pi almost no processor time."""
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
        for child in sorted(folder.iterdir(), key=lambda entry: entry.name.casefold()):
            if child.is_file() and not child.name.startswith("."):
                archive.write(child, arcname=f"{folder.name}/{child.name}")


# --- uploading audio from the web page -----------------------------------------------------------------------------


def audio_upload_directory(folder: str, root: Path | None = None) -> Path:
    """Where an uploaded audio file goes: the media folder itself, or one folder inside it (made if it is new).

    Files of one audiobook belong in one folder, because the player treats a folder of audio as a single book and plays
    its files in name order; a file at the top level is a book of its own.
    """
    base = root or media_root()
    if not folder.strip():
        return base
    return base / clean_local_name(folder)


def safe_audio_name(name: str) -> str:
    """A name that is safe to create on disk for uploaded audio: a plain file name with an audio extension."""
    base = name.replace("\\", "/").split("/")[-1]
    suffix = Path(base).suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        raise ValueError("That file type is not supported here")
    try:
        stem = clean_local_name(base[: -len(suffix)])
    except MediaError as error:
        raise ValueError("That file name cannot be used") from error
    return stem + suffix


def audio_folders(root: Path | None = None) -> list[str]:
    """Names of the folders directly inside the media folder, for suggesting where an upload could go."""
    base = root or media_root()
    try:
        return sorted(
            (entry.name for entry in base.iterdir() if entry.is_dir() and not entry.name.startswith(".")),
            key=str.casefold,
        )
    except OSError:
        return []


# --- removing several at once --------------------------------------------------------------------------------------


def remove_many(kind: str, paths: Iterable[str], games: Path | None = None, videos: Path | None = None) -> tuple[int, int]:
    """Remove each named item. Returns (removed, not removed). Names that repeat count once."""
    removed = failed = 0
    seen: set[str] = set()
    for relative in list(paths)[:MAX_BULK_ITEMS]:
        if relative in seen:
            continue
        seen.add(relative)
        if kind in ("game", "video"):
            done = remove_stored_tv_file(kind, relative, games, videos)
        elif kind == "audio":
            done = remove_local_audio(relative)
        elif kind == "music":
            done = music_store.remove(relative)
        else:
            done = False
        removed += 1 if done else 0
        failed += 0 if done else 1
    clear_size_cache()
    return removed, failed


# --- how full the player is ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StorageUsage:
    """The player's storage as the page's bar draws it. `other` is everything that is not media (the system)."""

    total: int
    free: int
    audio: int
    games: int
    videos: int
    other: int
    music: int = 0


_SIZE_CACHE: dict[str, tuple[float, int]] = {}


def clear_size_cache() -> None:
    _SIZE_CACHE.clear()


def tree_size(path: Path, clock=time.monotonic) -> int:
    """Bytes in every file below `path` (symbolic links are not followed). Cached for a few seconds: a page load asks
    for the sizes of the whole media library, and walking thousands of files on the SD card each time would be slow."""
    key = str(path)
    now = clock()
    cached = _SIZE_CACHE.get(key)
    if cached is not None and now - cached[0] < SIZE_CACHE_SECONDS:
        return cached[1]
    total = 0
    pending = [str(path)]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    _SIZE_CACHE[key] = (now, total)
    return total


def _device(path: Path) -> int | None:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return probe.stat().st_dev
    except OSError:
        return None


def storage_usage(
    media: Path | None = None,
    games: Path | None = None,
    videos: Path | None = None,
) -> StorageUsage:
    """Sizes of the three media folders against the volume the media folder is on. A folder on a different volume is
    left out of the bar (it has its own free space, which the Games and Video sections already show)."""
    media = media or media_root()
    games = games or tv_catalog.games_root()
    videos = videos or tv_catalog.videos_root()
    probe = media
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
    except OSError:
        return StorageUsage(0, 0, 0, 0, 0, 0)
    here = _device(media)
    music = tree_size(media / music_store.FOLDER_NAME)
    audio = max(0, tree_size(media) - music)
    game_bytes = tree_size(games) if _device(games) == here else 0
    video_bytes = tree_size(videos) if _device(videos) == here else 0
    used = usage.total - usage.free
    other = max(0, used - audio - music - game_bytes - video_bytes)
    return StorageUsage(usage.total, usage.free, audio, game_bytes, video_bytes, other, music)


# --- NFC cards that name an item -----------------------------------------------------------------------------------


def _same_or_below(target: str, relative: str) -> bool:
    clean = target.replace("\\", "/").strip("/")
    return clean == relative or clean.startswith(relative + "/")


def cards_using(action: str, relative: str, cards: Iterable[NfcCard] | None = None) -> tuple[str, ...]:
    """Labels of the cards that start this item (or something inside it), for the page's "used by" note."""
    labels = []
    for card in load_cards() if cards is None else cards:
        if card.action == action and _same_or_below(card.target, relative):
            labels.append(card.label or f"card {card.uid}")
    return tuple(labels)


def retarget_cards(action: str, old_relative: str, new_relative: str) -> int:
    """Point every card that played the old place at the new one. Returns how many cards changed."""
    cards = load_cards()
    changed = 0
    updated: list[NfcCard] = []
    for card in cards:
        if card.action == action and _same_or_below(card.target, old_relative):
            clean = card.target.replace("\\", "/").strip("/")
            target = new_relative + clean[len(old_relative) :]
            updated.append(NfcCard(uid=card.uid, label=card.label, action=card.action, target=target))
            changed += 1
        else:
            updated.append(card)
    if changed:
        save_cards(updated)
    return changed


# --- downloads -----------------------------------------------------------------------------------------------------


def content_disposition(file_name: str) -> str:
    """A Content-Disposition value for a download, with a plain fallback name and the real (UTF-8) name."""
    fallback = "".join(char if 32 <= ord(char) < 127 and char not in '"\\' else "_" for char in file_name) or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{urllib.parse.quote(file_name)}"


__all__ = [
    "LocalAudioEntry",
    "MAX_AUDIO_UPLOAD_BYTES",
    "StorageUsage",
    "audio_folders",
    "audio_upload_directory",
    "clear_size_cache",
    "remove_many",
    "safe_audio_name",
    "storage_usage",
    "tree_size",
    "MediaError",
    "RenameResult",
    "audio_files_in",
    "cards_using",
    "clean_local_name",
    "content_disposition",
    "is_arcade_path",
    "listed_local_paths",
    "local_audio_entries",
    "local_audio_for_download",
    "remove_local_audio",
    "remove_stored_tv_file",
    "rename_local_audio",
    "rename_tv_file",
    "retarget_cards",
    "stored_tv_files",
    "tv_file_for_download",
    "write_folder_zip",
]
