"""Cover art for the "now playing" screen of the e-paper.

A cover can come from three places, tried in this order for each kind of book:

* the Audiobookshelf server (books and podcasts that have a `cover_url`, and downloaded books while the player is online);
* a picture file next to the audio: `cover.jpg`, `folder.png`... inside a book's folder (or `Title.jpg` beside `Title.mp3`
  for a single file, because a folder shared by many files says nothing about which book is meant);
* the picture stored inside the audio file itself (the album art of an MP3's ID3 tag, an M4A/M4B's `covr` atom or a
  FLAC `PICTURE` block).

Whatever the source, the result is a small black and white picture (the panel has no grey) kept in the state folder, so the
slow work (a download, reading tags, scaling, dithering) happens once per book and the display only has to paste a file.

Everything here runs on a worker thread of the display service (see `prepare_cover_safely`): a slow or unreachable server, an
unreadable file or a broken picture only means "no cover", never a delay for the knobs and never a crash.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import time
import traceback
from pathlib import Path
from typing import BinaryIO, Callable
from urllib.request import Request, urlopen

from .models import is_music_id
from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file

# The largest the picture is drawn: a book that is taller than wide fills the height, a wide one fills the width. (It was
# 64 x 64 at first, then 88 x 92, which was still small; the size is part of the cache name, so those old pictures are not
# used again.)
COVER_MAX_WIDTH = 96
COVER_MAX_HEIGHT = 112

COVERS_DIR_NAME = "covers"
MAX_CACHED_COVERS = 200
# A cover kept from the server is looked up again after this long (the cached one is used when the server cannot be reached).
REMOTE_COVER_MAX_AGE_SECONDS = 7 * 24 * 3600
FETCH_TIMEOUT_SECONDS = 6.0
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
MAX_EMBEDDED_BYTES = 16 * 1024 * 1024
MAX_TAG_BYTES = 16 * 1024 * 1024
MAX_SOURCE_PIXELS = 40_000_000
# How many of a book's files are searched for embedded art (the first usually has it, if any do).
EMBEDDED_FILES_TO_TRY = 3

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
# Picture file names (without the suffix) in the order they are preferred.
IMAGE_STEMS = ("cover", "folder", "front", "album", "albumart", "artwork", "poster", "thumb")
USER_AGENT = "playBOX/1.0"


# ---- where the pictures are kept --------------------------------------------------------------------------------------
def covers_dir() -> Path:
    configured = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured).expanduser() if configured else STATE_DIR
    return base / COVERS_DIR_NAME


def cache_path(signature: str, directory: Path | None = None) -> Path:
    digest = hashlib.sha256(f"{COVER_MAX_WIDTH}x{COVER_MAX_HEIGHT}|{signature}".encode("utf-8")).hexdigest()[:24]
    return (directory or covers_dir()) / f"{digest}.png"


def file_signature(path: Path, extra: str = "") -> str | None:
    """Names a file and the state it is in, so a changed file gets a new picture. None when it cannot be read."""
    try:
        info = path.resolve().stat()
    except OSError:
        return None
    return f"file|{path.resolve()}|{info.st_size}|{info.st_mtime_ns}|{extra}"


# ---- turning any picture into the panel's black and white ------------------------------------------------------------
# Pushes shades towards the ends (a smoothstep curve), so highlights come out clean white and shadows solid black.
CONTRAST_CURVE = [round(255 * (v / 255) ** 2 * (3 - 2 * v / 255)) for v in range(256)]


def atkinson_dither(grey):
    """A greyscale image as a 1-bit one by Atkinson dithering (the method of the first Macintosh): each pixel turns black or
    white and 6/8 of its error is spread over the six pixels after and below it. Dropping a quarter of the error keeps
    highlights and shadows clean and the picture crisp, which matters at under 100 pixels; shades in between become dot patterns."""
    from PIL import Image

    width, height = grey.size
    values = [float(value) for value in grey.tobytes()]
    result = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            index = y * width + x
            old = values[index]
            new = 255.0 if old > 127.0 else 0.0
            result[index] = int(new)
            error = (old - new) / 8.0
            if error == 0.0:
                continue
            if x + 1 < width:
                values[index + 1] += error
                if x + 2 < width:
                    values[index + 2] += error
            if y + 1 < height:
                below = index + width
                values[below] += error
                if x > 0:
                    values[below - 1] += error
                if x + 1 < width:
                    values[below + 1] += error
                if y + 2 < height:
                    values[below + width] += error
    return Image.frombytes("L", (width, height), bytes(result)).convert("1", dither=Image.Dither.NONE)


def render_cover(data: bytes, max_width: int = COVER_MAX_WIDTH, max_height: int = COVER_MAX_HEIGHT):
    """The picture in `data` as a 1-bit image no larger than max_width x max_height, or None when it is not a picture.

    The whole cover is kept (a cover is mostly its lettering, so it is not cropped to a square), stretched to the contrast the
    panel can show, and dithered: the panel has no grey, so shades become patterns of dots, which keeps a drawing or a
    photograph recognisable.
    """
    from PIL import Image, ImageOps

    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > MAX_SOURCE_PIXELS or image.width < 1 or image.height < 1:
            return None
        image.draft("L", (max_width * 4, max_height * 4))  # a JPEG is decoded at a fraction of its size: faster, less memory
        image = image.convert("RGBA")
        flat = Image.new("RGBA", image.size, (255, 255, 255, 255))  # see-through areas are white paper
        flat.alpha_composite(image)
        grey = ImageOps.autocontrast(flat.convert("L"), cutoff=1)
        grey.thumbnail((max_width, max_height), Image.LANCZOS)
        return atkinson_dither(grey.point(CONTRAST_CURVE))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def save_cover(picture, path: Path) -> None:
    ensure_storage_directory(path.parent)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        picture.save(temporary, "PNG", optimize=True)
        finalize_storage_file(temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def prune_cache(directory: Path | None = None, keep: int = MAX_CACHED_COVERS) -> None:
    """Delete the oldest pictures beyond `keep`."""
    directory = directory or covers_dir()
    try:
        files = [(entry.stat().st_mtime, entry) for entry in directory.glob("*.png")]
    except OSError:
        return
    files.sort(key=lambda item: item[0], reverse=True)
    for _modified, entry in files[keep:]:
        try:
            entry.unlink()
        except OSError:
            pass


# ---- pictures stored beside the audio ---------------------------------------------------------------------------------
def sidecar_image(item_path: Path) -> Path | None:
    """A picture file that belongs to the book at `item_path`.

    For a folder: `cover.jpg`, `folder.png` and the like (any case), or the only picture in it. For a single file: only a
    picture with the same name (`Title.jpg` beside `Title.mp3`), since the folder may hold many books.
    """
    try:
        if item_path.is_file():
            for suffix in IMAGE_SUFFIXES:
                for candidate in (item_path.with_suffix(suffix), item_path.with_suffix(suffix.upper())):
                    if candidate.is_file():
                        return candidate
            return None
        images = sorted(
            (entry for entry in item_path.iterdir() if entry.suffix.lower() in IMAGE_SUFFIXES and not entry.name.startswith(".") and entry.is_file()),
            key=lambda entry: entry.name.casefold(),
        )
    except OSError:
        return None
    for stem in IMAGE_STEMS:
        for entry in images:
            if entry.stem.casefold() == stem:
                return entry
    return images[0] if len(images) == 1 else None


# ---- pictures stored inside the audio ---------------------------------------------------------------------------------
def syncsafe(raw: bytes) -> int:
    value = 0
    for byte in raw:
        value = (value << 7) | (byte & 0x7F)
    return value


def read_embedded_cover(path: Path) -> bytes | None:
    """The picture inside an audio file (MP3 ID3, M4A/M4B, FLAC), or None. Only the headers are read, never the audio."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(12)
            handle.seek(0)
            if head[:3] == b"ID3":
                return id3_picture(handle)
            if head[:4] == b"fLaC":
                return flac_picture(handle)
            if head[4:8] == b"ftyp":
                return mp4_picture(handle, size)
    except (OSError, ValueError, IndexError, struct.error):
        return None
    return None


def id3_picture(handle: BinaryIO) -> bytes | None:
    header = handle.read(10)
    if len(header) < 10 or header[:3] != b"ID3":
        return None
    major, flags = header[3], header[5]
    size = syncsafe(header[6:10])
    if major not in (2, 3, 4) or size > MAX_TAG_BYTES:
        return None
    data = handle.read(size)
    if flags & 0x80 and major < 4:  # the whole tag was "unsynchronised": every 0xFF 0x00 stands for 0xFF
        data = data.replace(b"\xff\x00", b"\xff")
    position = 0
    if flags & 0x40 and major >= 3 and len(data) >= 4:  # an extended header to skip
        position = 4 + int.from_bytes(data[:4], "big") if major == 3 else syncsafe(data[:4])
    frame_header = 6 if major == 2 else 10
    fallback: bytes | None = None
    while position + frame_header <= len(data) and data[position] != 0:
        if major == 2:
            frame_id = data[position : position + 3]
            length = int.from_bytes(data[position + 3 : position + 6], "big")
            frame_flags = b"\x00\x00"
        else:
            frame_id = data[position : position + 4]
            raw_length = data[position + 4 : position + 8]
            length = syncsafe(raw_length) if major == 4 else int.from_bytes(raw_length, "big")
            frame_flags = data[position + 8 : position + 10]
        body_start = position + frame_header
        body = data[body_start : body_start + length]
        if len(body) < length:  # the file ends inside this frame
            break
        position = body_start + length
        if frame_id not in (b"APIC", b"PIC"):
            continue
        if major == 4:
            if frame_flags[1] & 0x0C:  # compressed or encrypted: not readable here
                continue
            if frame_flags[1] & 0x01:  # a data length indicator in front
                body = body[4:]
            if frame_flags[1] & 0x02:
                body = body.replace(b"\xff\x00", b"\xff")
        parsed = parse_attached_picture(body, old_format=major == 2)
        if parsed is None:
            continue
        picture_type, image = parsed
        if picture_type == 3:  # the front cover
            return image
        fallback = fallback or image
    return fallback


def parse_attached_picture(body: bytes, old_format: bool) -> tuple[int, bytes] | None:
    """(picture type, image bytes) from the body of an APIC (or v2.2 PIC) frame."""
    if len(body) < 6:
        return None
    encoding = body[0]
    if old_format:
        position = 4  # a three letter image format ("JPG", "PNG") instead of a MIME type
    else:
        end = body.index(b"\x00", 1)
        position = end + 1
    picture_type = body[position]
    position += 1
    if encoding in (1, 2):  # UTF-16 text ends with two zero bytes, on an even step from its start
        while position + 1 < len(body) and not (body[position] == 0 and body[position + 1] == 0):
            position += 2
        position += 2
    else:
        end = body.find(b"\x00", position)
        if end < 0:
            return None
        position = end + 1
    image = body[position:]
    return (picture_type, image) if image else None


def flac_picture(handle: BinaryIO) -> bytes | None:
    if handle.read(4) != b"fLaC":
        return None
    fallback: bytes | None = None
    while True:
        header = handle.read(4)
        if len(header) < 4:
            break
        last, block_type = bool(header[0] & 0x80), header[0] & 0x7F
        length = int.from_bytes(header[1:4], "big")
        if block_type == 6 and length <= MAX_EMBEDDED_BYTES:
            block = handle.read(length)
            picture_type = struct.unpack(">I", block[:4])[0]
            position = 4
            mime_length = struct.unpack(">I", block[position : position + 4])[0]
            position += 4 + mime_length
            description_length = struct.unpack(">I", block[position : position + 4])[0]
            position += 4 + description_length + 16  # width, height, depth and colour count
            data_length = struct.unpack(">I", block[position : position + 4])[0]
            position += 4
            image = block[position : position + data_length]
            if picture_type == 3:
                return image
            fallback = fallback or image
        else:
            handle.seek(length, os.SEEK_CUR)
        if last:
            break
    return fallback


def mp4_atoms(handle: BinaryIO, start: int, end: int):
    """(type, content start, content end) of each atom between `start` and `end`, found by seeking from header to header."""
    position = start
    while position + 8 <= end:
        handle.seek(position)
        header = handle.read(8)
        if len(header) < 8:
            return
        size = int.from_bytes(header[:4], "big")
        kind = header[4:8]
        header_size = 8
        if size == 1:
            size = int.from_bytes(handle.read(8), "big")
            header_size = 16
        elif size == 0:
            size = end - position
        if size < header_size:
            return
        yield kind, position + header_size, min(position + size, end)
        position += size


def mp4_picture(handle: BinaryIO, file_size: int) -> bytes | None:
    """The `covr` picture of an M4A/M4B: moov > udta > meta > ilst > covr > data."""
    inside = (b"moov", b"udta", b"meta", b"ilst", b"covr")

    def search(start: int, end: int, depth: int) -> bytes | None:
        for kind, content_start, content_end in mp4_atoms(handle, start, end):
            if kind != inside[depth]:
                continue
            if depth == len(inside) - 1:
                for data_kind, data_start, data_end in mp4_atoms(handle, content_start, content_end):
                    if data_kind == b"data" and data_end - data_start > 8 and data_end - data_start <= MAX_EMBEDDED_BYTES + 8:
                        handle.seek(data_start + 8)  # a version and flags word, then a reserved one
                        return handle.read(data_end - data_start - 8)
                return None
            if kind == b"meta":
                content_start += 4  # `meta` is the one atom here that starts with a version and flags word
            found = search(content_start, content_end, depth + 1)
            if found is not None:
                return found
        return None

    return search(0, file_size, 0)


# ---- finding and preparing a book's cover -----------------------------------------------------------------------------
def file_from_url(url: str) -> Path | None:
    from urllib.parse import unquote, urlparse

    parsed = urlparse(url)
    return Path(unquote(parsed.path)) if parsed.scheme == "file" else None


def audio_paths(session) -> list[Path]:
    """The files of a session that live on the player."""
    return [path for path in (file_from_url(track.url) for track in session.tracks) if path is not None]


def local_item_path(item_id: str) -> Path | None:
    """The file or folder of a book that was copied onto the player ("local:Bedtime"), or None for any other book."""
    from .local_media import LocalMediaError, is_local_item_id, resolve_media_target, LOCAL_ID_PREFIX

    if not is_local_item_id(item_id):
        return None
    try:
        return resolve_media_target(item_id[len(LOCAL_ID_PREFIX) :])
    except LocalMediaError:
        return None


def download_cover(url: str, fetch: Callable[[str], bytes] | None = None) -> bytes | None:
    """The bytes of the picture at `url`, or None when it cannot be had (offline, a 404, too big)."""
    if not url.lower().startswith(("http://", "https://")):
        return None
    try:
        if fetch is not None:
            return fetch(url)
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
        return data if 0 < len(data) <= MAX_DOWNLOAD_BYTES else None
    except Exception as error:  # a network error of any kind means "no cover for now"
        print(f"The cover could not be downloaded: {type(error).__name__}")
        return None


def remote_cover_url(url: str) -> str:
    """Asks an Audiobookshelf server for a small copy of its cover (the panel shows under 100 pixels) instead of the full file.

    Only the server's own cover address takes these options; any other address is used as it is.
    """
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

    parsed = urlparse(url)
    if not re.search(r"/api/items/[^/]+/cover$", parsed.path):
        return url
    query = [(key, value) for key, value in parse_qsl(parsed.query) if key not in ("width", "format")]
    query += [("width", "300"), ("format", "jpeg")]
    return urlunparse(parsed._replace(query=urlencode(query)))


def prepare_cover(
    session,
    url_factory: Callable[[], str] | None = None,
    *,
    directory: Path | None = None,
    fetch: Callable[[str], bytes] | None = None,
    clock: Callable[[], float] = time.time,
) -> str:
    """The path of the black and white cover for what `session` plays, made first if need be; "" when it has none.

    `url_factory` gives the server's cover address for a book that was played from a download (its session has none);
    it may touch the network, which is fine here.
    """
    directory = directory or covers_dir()
    item_id = session.library_item_id or session.id
    local_path = local_item_path(item_id)

    picture_of_music = file_from_url(session.cover_url or "")  # music on the player has its cover in a file
    if local_path is None and picture_of_music is None:  # a book of the server (or a podcast): its own cover first
        url = session.cover_url
        if not url and url_factory is not None:
            try:
                url = url_factory()
            except Exception as error:
                print(f"The cover address could not be made: {type(error).__name__}")
                url = ""
        if url:
            # A shuffled playlist has a number after its id, and the same cover.
            subject = ":".join(item_id.split(":")[:3]) if is_music_id(item_id) else item_id
            target = cache_path(f"remote|{subject}", directory)
            age = clock() - target.stat().st_mtime if target.exists() else None
            if age is not None and age < REMOTE_COVER_MAX_AGE_SECONDS:
                return str(target)
            data = download_cover(remote_cover_url(url), fetch)
            picture = render_cover(data) if data else None
            if picture is not None:
                save_cover(picture, target)
                prune_cache(directory)
                return str(target)
            if age is not None:  # the server cannot be reached or sent nonsense: the old picture is still right
                return str(target)

    sources: list[tuple[str, Callable[[], bytes | None]]] = []
    if local_path is not None or picture_of_music is not None:
        image = picture_of_music or sidecar_image(local_path)
        if image is not None:
            signature = file_signature(image, "image")
            if signature:
                sources.append((signature, lambda image=image: read_picture_file(image)))
    for audio in audio_paths(session)[:EMBEDDED_FILES_TO_TRY]:
        signature = file_signature(audio, "embedded")
        if signature:
            sources.append((signature, lambda audio=audio: read_embedded_cover(audio)))
    for signature, read in sources:
        target = cache_path(signature, directory)
        if target.exists():
            return str(target)
        data = read()
        picture = render_cover(data) if data else None
        if picture is not None:
            save_cover(picture, target)
            prune_cache(directory)
            return str(target)
    return ""


def read_picture_file(path: Path) -> bytes | None:
    try:
        if path.stat().st_size > MAX_EMBEDDED_BYTES:
            return None
        return path.read_bytes()
    except OSError:
        return None


def prepare_cover_safely(session, client=None, **options) -> str:
    """`prepare_cover` that never raises: whatever goes wrong the player simply has no cover to show.

    `client` is whatever the playback was started with: the Audiobookshelf client itself, or the local progress recorder
    that holds it in `.remote`. A book of the server that was played from a download asks it for the cover address.
    """
    remote = getattr(client, "remote", client)
    builder = getattr(remote, "authenticated_media_url", None)
    item_id = getattr(session, "library_item_id", "") or ""
    url_factory = (lambda: builder(f"/api/items/{item_id}/cover")) if callable(builder) and item_id and not item_id.startswith(("local:", "nfc:")) else None
    try:
        return prepare_cover(session, url_factory, **options)
    except Exception:
        print("The cover could not be prepared:")
        traceback.print_exc()
        return ""
