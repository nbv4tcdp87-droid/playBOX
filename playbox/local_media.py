from __future__ import annotations

import fcntl
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, TypeVar
from urllib.request import Request, urlopen

from .api import AudiobookshelfClient
from .models import AudioTrack, Chapter, PlaybackSession, natural_key
from .player_control import STATE_DIR
from .playback import load_gstreamer
from .storage import apply_configured_owner, ensure_storage_directory, finalize_storage_file


AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav"})
CONTENT_TYPE_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
}
MANIFEST_NAME = "manifest.json"
LOCAL_ID_PREFIX = "local:"
DURATION_CACHE_NAME = "media-durations.json"
MAX_CACHED_DURATIONS = 5000
_DURATION_LOCK = threading.Lock()
_DURATION_MEMORY: dict[str, tuple[tuple, dict[str, float]]] = {}
DOWNLOAD_TIMEOUT_SECONDS = 30
DOWNLOAD_CHUNK_BYTES = 256 * 1024
# While a download is being slowed down it is read in smaller pieces, so the limit is kept evenly.
DOWNLOAD_PACED_CHUNK_BYTES = 32 * 1024
# A download that fell behind its limit may catch up by at most this much at full speed.
DOWNLOAD_PACE_BURST_SECONDS = 0.5


T = TypeVar("T")


class LocalMediaError(RuntimeError):
    pass


class DownloadBusyError(LocalMediaError):
    """Another process (the setup page, started by saving a card) is already downloading this book."""


def media_root() -> Path:
    """Folder for audio copied onto the player (preloaded files and ABS downloads)."""
    configured = os.environ.get("PLAYBOX_MEDIA_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "playbox-media"


def downloads_root() -> Path:
    return media_root() / ".abs-downloads"


def is_audio_file(path: Path) -> bool:
    return path.is_file() and not path.name.startswith(".") and path.suffix.lower() in AUDIO_EXTENSIONS


def list_media_choices(root: Path | None = None) -> list[str]:
    """Relative paths of audio files, and of folders holding audio, for the setup page."""
    base = root or media_root()
    if not base.is_dir():
        return []
    choices: set[str] = set()
    for path in base.rglob("*"):
        relative = path.relative_to(base)
        if any(part.startswith(".") for part in relative.parts) or not is_audio_file(path):
            continue
        choices.add(relative.as_posix())
        if relative.parent != Path("."):
            choices.add(relative.parent.as_posix())
    return sorted(choices, key=natural_key)


def resolve_media_target(target: str, root: Path | None = None) -> Path:
    base = (root or media_root()).resolve()
    path = (base / target).resolve()
    if path != base and base not in path.parents:
        raise LocalMediaError("Card points outside the media folder.")
    if not path.exists():
        raise LocalMediaError(f"Missing audio: {target}")
    return path


def audio_files_for_target(path: Path) -> list[Path]:
    if path.is_file():
        files = [path] if is_audio_file(path) else []
    else:
        files = sorted((child for child in path.iterdir() if is_audio_file(child)), key=lambda child: child.name.casefold())
    if not files:
        raise LocalMediaError(f"No audio files in {path.name}")
    return files


def duration_cache_path() -> Path:
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / DURATION_CACHE_NAME


def duration_cache_key(path: Path) -> str | None:
    try:
        info = path.resolve().stat()
    except OSError:
        return None
    return f"{path.resolve()}|{info.st_size}|{info.st_mtime_ns}"


def read_duration_cache() -> dict[str, float]:
    """The remembered lengths. Do not modify the result: it is shared until the file changes."""
    path = duration_cache_path()
    try:
        info = path.stat()
    except OSError:
        return {}
    signature = (str(path), info.st_mtime_ns, info.st_size)
    cached = _DURATION_MEMORY.get("loaded")
    if cached is not None and cached[0] == signature:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    lengths = (
        {str(key): float(value) for key, value in data.items() if isinstance(value, (int, float))}
        if isinstance(data, dict)
        else {}
    )
    _DURATION_MEMORY["loaded"] = (signature, lengths)
    return lengths


def remember_duration(path: Path, seconds: float) -> None:
    key = duration_cache_key(path)
    if key is None or seconds <= 0:
        return
    with _DURATION_LOCK:
        cache = dict(read_duration_cache())
        cache[key] = seconds
        while len(cache) > MAX_CACHED_DURATIONS:
            del cache[next(iter(cache))]
        target = duration_cache_path()
        temporary = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            ensure_storage_directory(target.parent)
            temporary.write_text(json.dumps(cache, separators=(",", ":")), encoding="utf-8")
            finalize_storage_file(temporary)
            temporary.replace(target)
        except OSError as error:
            print(f"Audio lengths could not be remembered: {error}")
        finally:
            temporary.unlink(missing_ok=True)


def probe_duration(path: Path) -> float:
    """Length of an audio file in seconds, or 0 when GStreamer cannot tell.

    Measuring a file can take a while on a Pi, so each length is remembered (until the file changes).
    """
    key = duration_cache_key(path)
    if key is not None:
        remembered = read_duration_cache().get(key)
        if remembered:
            return remembered
    seconds = measure_duration(path)
    remember_duration(path, seconds)
    return seconds


def measure_duration(path: Path) -> float:
    try:
        gst = load_gstreamer()
        import gi

        gi.require_version("GstPbutils", "1.0")
        from gi.repository import GstPbutils

        info = GstPbutils.Discoverer.new(10 * gst.SECOND).discover_uri(path.resolve().as_uri())
        return max(0.0, info.get_duration() / gst.SECOND)
    except Exception as error:
        print(f"Could not read duration of {path.name}: {error}")
        return 0.0


def local_item_id(relative: str) -> str:
    """Library item id of audio stored under the media folder, for example "local:Bedtime"."""
    return f"{LOCAL_ID_PREFIX}{relative}"


def is_local_item_id(item_id: str) -> bool:
    return item_id.startswith(LOCAL_ID_PREFIX)


def item_title(path: Path) -> str:
    return path.stem if path.is_file() else path.name


def local_session(
    card_uid: str,
    title: str,
    files: list[Path],
    durations: list[float] | None = None,
    item_id: str | None = None,
) -> PlaybackSession:
    """A session started by an NFC card. Progress is kept under `item_id` so a card and the library
    entry for the same audio share their place."""
    return build_local_session(f"nfc:{card_uid}", item_id or f"nfc:{card_uid}", title, files, durations)


def build_local_session(
    session_id: str,
    item_id: str,
    title: str,
    files: list[Path],
    durations: list[float] | None = None,
) -> PlaybackSession:
    durations = durations if durations is not None else [probe_duration(path) for path in files]
    tracks: list[AudioTrack] = []
    chapters: list[Chapter] = []
    offset = 0.0
    for index, (path, duration) in enumerate(zip(files, durations), start=1):
        tracks.append(AudioTrack(index=index, start_offset=offset, duration=duration, url=path.resolve().as_uri(), title=path.stem))
        chapters.append(Chapter(index=index, title=path.stem, start=offset, end=offset + duration))
        offset += duration
    return PlaybackSession(
        id=session_id,
        library_item_id=item_id,
        title=title,
        author="",
        duration=offset,
        current_time=0.0,
        cover_url="",
        tracks=tracks,
        chapters=chapters,
    )


def relative_media_path(path: Path, root: Path | None = None) -> str:
    return path.relative_to((root or media_root()).resolve()).as_posix()


def preloaded_session(card_uid: str, label: str, target: str, root: Path | None = None) -> PlaybackSession:
    path = resolve_media_target(target, root)
    return local_session(
        card_uid,
        label or item_title(path),
        audio_files_for_target(path),
        item_id=local_item_id(relative_media_path(path, root)),
    )


def library_session(item_id: str, root: Path | None = None) -> PlaybackSession:
    """A session for a preloaded item chosen from the library (its id is "local:<path>")."""
    if not is_local_item_id(item_id):
        raise LocalMediaError("Not a preloaded item.")
    path = resolve_media_target(item_id[len(LOCAL_ID_PREFIX) :], root)
    return build_local_session(item_id, item_id, item_title(path), audio_files_for_target(path))


def download_dir_for_item(item_id: str) -> Path:
    safe = "".join(char for char in item_id if char.isalnum() or char in "-_")
    if not safe or safe != item_id:
        raise LocalMediaError("Invalid Audiobookshelf item ID.")
    return downloads_root() / safe


def cached_download_session(item_id: str, directory: Path | None = None) -> PlaybackSession | None:
    if directory is None:
        try:
            directory = download_dir_for_item(item_id)
        except LocalMediaError:
            return None
    try:
        manifest = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
        tracks = []
        for track in manifest["tracks"]:
            path = directory / str(track["file"])
            if not path.is_file():
                return None
            tracks.append(
                AudioTrack(
                    index=int(track["index"]),
                    start_offset=float(track["start_offset"]),
                    duration=float(track["duration"]),
                    url=path.resolve().as_uri(),
                    title=str(track.get("title", "")),
                )
            )
        chapters = [
            Chapter(index=int(c["index"]), title=str(c["title"]), start=float(c["start"]), end=float(c["end"]))
            for c in manifest["chapters"]
        ]
        if not tracks:
            return None
        return PlaybackSession(
            id=f"nfc-abs:{item_id}",
            library_item_id=item_id,
            title=str(manifest["title"]),
            author=str(manifest.get("author", "")),
            duration=float(manifest["duration"]),
            current_time=0.0,
            cover_url="",
            tracks=tracks,
            chapters=chapters,
        )
    except (OSError, KeyError, TypeError, ValueError):
        return None


def make_owned_directory(path: Path) -> None:
    """Create a directory and any missing parents, owned by the player's user when run as root."""
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir()
        apply_configured_owner(directory)


def remove_download(item_id: str) -> None:
    shutil.rmtree(download_dir_for_item(item_id), ignore_errors=True)


def free_bytes(path: Path | None = None) -> int:
    """Free space on the volume holding the media folder."""
    target = path or media_root()
    while not target.exists() and target != target.parent:
        target = target.parent
    return shutil.disk_usage(target).free


@contextmanager
def download_lock(item_id: str):
    """Only one process (the display service or the setup page) may download a book at a time."""
    lock_path = downloads_root() / f".{download_dir_for_item(item_id).name}.lock"
    make_owned_directory(lock_path.parent)
    handle = lock_path.open("a+")
    try:
        apply_configured_owner(lock_path)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise DownloadBusyError("This book is already being downloaded.") from error
        yield
    finally:
        handle.close()


def expected_length(response) -> int | None:
    try:
        return int(response.headers.get("Content-Length"))
    except (TypeError, ValueError):
        return None


def copy_download(source, target, pace: Callable[[], float | None] | None = None, clock=time.monotonic, sleep=time.sleep) -> None:
    """Copy a download to disk, slowing down to whatever `pace()` allows (bytes per second).

    Without `pace` this is shutil.copyfileobj. With one, the limit is asked for before every piece,
    so it may change while the file is coming in (a book starts playing, or stops), and a None
    means full speed. Slowing the reads makes the server slow the transfer, which also spares the
    Wi-Fi driver and the SD card, a big share of what a Pi Zero's one core has to give.
    """
    if pace is None:
        shutil.copyfileobj(source, target, DOWNLOAD_CHUNK_BYTES)
        return
    ready_at = clock()
    while True:
        limit = pace()
        paced = limit is not None and limit > 0
        data = source.read(DOWNLOAD_PACED_CHUNK_BYTES if paced else DOWNLOAD_CHUNK_BYTES)
        if not data:
            return
        target.write(data)
        now = clock()
        if not paced:
            ready_at = now
            continue
        ready_at = max(ready_at, now - DOWNLOAD_PACE_BURST_SECONDS) + len(data) / limit
        if ready_at > now:
            sleep(ready_at - now)


# A card tapped while its book is still coming in waits for it, for as long as this at the most (a long book over a slow
# Wi-Fi link takes many minutes; the wait also ends the moment the other download finishes or fails).
DOWNLOAD_WAIT_SECONDS = 30 * 60.0
DOWNLOAD_WAIT_POLL_SECONDS = 2.0


def retry_while_busy(
    attempt: Callable[[], T],
    max_wait: float | None = None,
    poll: float | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> T:
    """Run `attempt` (a download); if another process is already downloading the same book, wait for it instead of failing.

    Saving a card on the setup page starts the book's download there, so a card tapped for the first time often meets that
    download half done. Trying again every `poll` seconds is enough: when the other download finishes the book is found
    stored and `attempt` returns it at once; if it failed, the lock is free and this attempt downloads the book itself.
    After `max_wait` seconds the busy error is raised after all. Any other error is raised at once.
    """
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    max_wait = DOWNLOAD_WAIT_SECONDS if max_wait is None else max_wait
    poll = DOWNLOAD_WAIT_POLL_SECONDS if poll is None else poll
    deadline = clock() + max_wait
    announced = False
    while True:
        try:
            return attempt()
        except DownloadBusyError:
            if clock() >= deadline:
                raise
            if not announced:
                print("The book is already being downloaded (by the setup page); waiting for it to finish.")
                announced = True
            sleep(poll)


def download_abs_item(
    client: AudiobookshelfClient,
    item_id: str,
    on_progress: Callable[[int, int], None] | None = None,
    pace: Callable[[], float | None] | None = None,
) -> PlaybackSession:
    """Download every audio track of an Audiobookshelf item; return a session that plays the copies.

    The manifest is written last, so an interrupted download is never mistaken for a complete one,
    and a file that arrives shorter than the server said it would be counts as a failed download.
    `on_progress(files_done, files_total)` is called after each file. `pace()` may return a speed
    limit in bytes per second (or None for full speed); it is asked again as the download goes on.
    """
    directory = download_dir_for_item(item_id)
    cached = cached_download_session(item_id, directory)
    if cached is not None:
        return cached

    with download_lock(item_id):
        cached = cached_download_session(item_id, directory)  # another process may just have finished it
        if cached is not None:
            return cached
        return download_locked(client, item_id, directory, on_progress, pace)


def download_locked(
    client: AudiobookshelfClient,
    item_id: str,
    directory: Path,
    on_progress: Callable[[int, int], None] | None,
    pace: Callable[[], float | None] | None = None,
) -> PlaybackSession:
    from . import moved_books  # imports this module, so it cannot be imported at the top

    remote = client.start_playback(item_id, start_over=True)
    earlier = moved_books.find_earlier_copy(item_id, remote)  # the same book, stored under an id the server dropped
    reused = 0
    shutil.rmtree(directory, ignore_errors=True)
    make_owned_directory(directory)
    try:
        manifest_tracks = []
        for done, track in enumerate(remote.tracks, start=1):
            request = Request(client.authenticated_media_url(track.url), headers={"User-Agent": "playBOX/1.0"})
            with urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                extension = CONTENT_TYPE_EXTENSIONS.get(response.headers.get_content_type(), ".mp3")
                filename = f"{track.index:03d}{extension}"
                expected = expected_length(response)
                if earlier is not None and moved_books.reuse_file(earlier.files[done - 1], directory / filename, expected):
                    reused += 1  # closing the response leaves the file on the server unread
                else:
                    with (directory / filename).open("wb") as output:
                        copy_download(response, output, pace)
                        written = output.tell()
                    if expected is not None and written != expected:
                        raise LocalMediaError(f"{filename} was cut short ({written} of {expected} bytes).")
            apply_configured_owner(directory / filename)
            if on_progress is not None:
                on_progress(done, len(remote.tracks))
            manifest_tracks.append(
                {"index": track.index, "start_offset": track.start_offset, "duration": track.duration, "file": filename, "title": track.title}
            )
        manifest = {
            "title": remote.title,
            "author": remote.author,
            "duration": remote.duration,
            "tracks": manifest_tracks,
            "chapters": [
                {"index": c.index, "title": c.title, "start": c.start, "end": c.end} for c in remote.chapters
            ],
        }
        (directory / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        apply_configured_owner(directory / MANIFEST_NAME)
    except Exception as error:
        shutil.rmtree(directory, ignore_errors=True)
        raise LocalMediaError(f"Download failed: {error}") from error

    session = cached_download_session(item_id, directory)
    if session is None:
        raise LocalMediaError("Download finished but could not be read.")
    if earlier is not None and reused == len(remote.tracks):
        moved_books.replace_copy(earlier, item_id)
    return session
