"""Turn an MP4 that was written in fragments (what a server sends while it is still converting) into a normal one.

A fragmented file has no length and no complete index. This adds a normal index at the end of the file and marks the
fragment headers as unused space. The pictures and the sound are not moved or copied, so it takes seconds, not a second
copy of a film. Call it on a file that is not in use yet: a failure part of the way leaves the file unusable.

`FragmentWatcher` reads how many seconds of film a file holds while it is still arriving.
"""
from __future__ import annotations

import struct
from array import array
from pathlib import Path
from typing import BinaryIO, Iterator


class NotFragmented(ValueError):
    pass


def _boxes(data: bytes, start: int = 0) -> Iterator[tuple[bytes, bytes]]:
    at = start
    while at + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, at)
        if size < 8 or at + size > len(data):
            raise ValueError("damaged MP4 box")
        yield kind, data[at + 8 : at + size]
        at += size


def _child(data: bytes, *path: bytes) -> bytes:
    for name in path:
        data = next((body for kind, body in _boxes(data) if kind == name), None)
        if data is None:
            raise ValueError(f"no {name.decode()} in the MP4")
    return data


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def _runs(values: array) -> bytes:
    """Equal neighbours as (count, value) pairs, the way stts and ctts store them."""
    out = array("I")
    count, last = 0, None
    for value in values:
        if value == last:
            count += 1
            continue
        if count:
            out.extend((count, last & 0xFFFFFFFF))
        count, last = 1, value
    if count:
        out.extend((count, last & 0xFFFFFFFF))
    return struct.pack(">I", len(out) // 2) + _big_endian(out)


def _big_endian(values: array) -> bytes:
    copy = array(values.typecode, values)
    copy.byteswap()  # every machine this runs on is little endian
    return copy.tobytes()


def _timescale(trak: bytes) -> int:
    header = _child(trak, b"mdia", b"mdhd")
    return struct.unpack_from(">I", header, 12 if header[0] == 0 else 20)[0]


def _track_number(trak: bytes) -> int:
    header = _child(trak, b"tkhd")
    return struct.unpack_from(">I", header, 12 if header[0] == 0 else 20)[0]


class _Track:
    def __init__(self, trak: bytes, defaults: tuple[int, int, int]) -> None:
        self.trak = trak
        self.defaults = defaults  # duration, size, flags
        self.timescale = _timescale(trak)
        self.is_video = _child(trak, b"mdia", b"hdlr")[8:12] == b"vide"
        self.durations, self.sizes, self.offsets = array("I"), array("I"), array("i")
        self.sync = array("I")
        self.chunks, self.chunk_samples = array("Q"), array("I")
        self.end = 0  # in the track's own time units

    def start_fragment(self, decode_time: int) -> None:
        if self.durations and decode_time > self.end:  # a gap: the sample before it lasts until here
            self.durations[-1] += decode_time - self.end
            self.end = decode_time

    def add_run(self, body: bytes, base: int, defaults: tuple[int, int, int]) -> int:
        flags = struct.unpack_from(">I", body)[0] & 0xFFFFFF
        signed = body[0] == 1
        count = struct.unpack_from(">I", body, 4)[0]
        at, position, first_flags = 8, base, None
        if flags & 0x1:
            position = base + struct.unpack_from(">i", body, at)[0]
            at += 4
        if flags & 0x4:
            first_flags = struct.unpack_from(">I", body, at)[0]
            at += 4
        fields = [bit for bit in (0x100, 0x200, 0x400, 0x800) if flags & bit]
        row = struct.Struct(">" + "".join("i" if bit == 0x800 and signed else "I" for bit in fields))
        total = 0
        for index in range(count):
            values = dict(zip(fields, row.unpack_from(body, at)))
            at += row.size
            duration, size = values.get(0x100, defaults[0]), values.get(0x200, defaults[1])
            sample_flags = values.get(0x400, first_flags if index == 0 and first_flags is not None else defaults[2])
            self.durations.append(duration)
            self.sizes.append(size)
            self.offsets.append(values.get(0x800, 0))
            if not sample_flags & 0x10000:
                self.sync.append(len(self.sizes))
            self.end += duration
            total += size
        if count:
            self.chunks.append(position)
            self.chunk_samples.append(count)
        return position + total

    def table(self) -> bytes:
        to_chunk = array("I")
        last = None
        for number, count in enumerate(self.chunk_samples, start=1):
            if count != last:
                to_chunk.extend((number, count, 1))
                last = count
        full = b"\0\0\0\0"
        parts = [_box(b"stsd", _child(self.trak, b"mdia", b"minf", b"stbl", b"stsd")), _box(b"stts", full, _runs(self.durations))]
        if any(self.offsets):
            version = b"\1\0\0\0" if min(self.offsets) < 0 else full
            parts.append(_box(b"ctts", version, _runs(self.offsets)))
        if self.is_video:
            parts.append(_box(b"stss", full, struct.pack(">I", len(self.sync)), _big_endian(self.sync)))
        parts += [
            _box(b"stsc", full, struct.pack(">I", len(to_chunk) // 3), _big_endian(to_chunk)),
            _box(b"stsz", full, struct.pack(">II", 0, len(self.sizes)), _big_endian(self.sizes)),
            _box(b"co64", full, struct.pack(">I", len(self.chunks)), _big_endian(self.chunks)),
        ]
        return _box(b"stbl", *parts)

    def rebuilt(self, movie_scale: int) -> bytes:
        movie_time = self.end * movie_scale // self.timescale

        def rebuild(kind: bytes, body: bytes) -> bytes:
            if kind == b"stbl":
                return self.table()
            if kind in (b"mdia", b"minf", b"edts"):
                return _box(kind, *(rebuild(k, b) for k, b in _boxes(body)))
            if kind == b"tkhd":
                return _box(kind, _with_time(body, 20, 28, movie_time))
            if kind == b"mdhd":
                return _box(kind, _with_time(body, 16, 24, self.end))
            if kind == b"elst":
                return _box(kind, _edit_list(body, movie_time))
            return _box(kind, body)

        return _box(b"trak", *(rebuild(kind, body) for kind, body in _boxes(self.trak)))


def _with_time(body: bytes, at_32: int, at_64: int, value: int) -> bytes:
    if body[0] == 0:
        return body[:at_32] + struct.pack(">I", min(value, 0xFFFFFFFF)) + body[at_32 + 4 :]
    return body[:at_64] + struct.pack(">Q", value) + body[at_64 + 8 :]


def _edit_list(body: bytes, movie_time: int) -> bytes:
    """In fragments an edit of length 0 means "to the end"; a normal file has to say how long that is."""
    row = struct.Struct(">IiI") if body[0] == 0 else struct.Struct(">QqI")
    out = bytearray(body)
    for index in range(struct.unpack_from(">I", body, 4)[0]):
        length, media_time, rate = row.unpack_from(body, 8 + index * row.size)
        if length == 0 and media_time >= 0:
            row.pack_into(out, 8 + index * row.size, movie_time, media_time, rate)
    return bytes(out)


def _top_level(handle: BinaryIO, end: int) -> Iterator[tuple[bytes, int, int, int]]:
    at = 0
    while at + 8 <= end:
        handle.seek(at)
        size, kind = struct.unpack(">I4s", handle.read(8))
        head = 8
        if size == 1:
            size, head = struct.unpack(">Q", handle.read(8))[0], 16
        if size < head or at + size > end:
            raise ValueError("the MP4 is cut short")
        yield kind, at, head, size
        at += size


def finish_mp4(path: Path) -> float:
    """Make the file a normal MP4, in place. Returns its length in seconds."""
    end = Path(path).stat().st_size
    with open(path, "r+b") as handle:
        moov_at, moov, unused, tracks = None, b"", [], {}
        for kind, at, head, size in _top_level(handle, end):
            if kind == b"moov":
                handle.seek(at + head)
                moov_at, moov = at, handle.read(size - head)
                if not any(name == b"mvex" for name, _body in _boxes(moov)):
                    raise NotFragmented("already a normal MP4")
                extends = {}
                for name, body in _boxes(_child(moov, b"mvex")):
                    if name == b"trex":
                        number, _description, *defaults = struct.unpack_from(">5I", body, 4)
                        extends[number] = tuple(defaults)
                for name, body in _boxes(moov):
                    if name == b"trak":
                        number = _track_number(body)
                        tracks[number] = _Track(body, extends.get(number, (0, 0, 0)))
                unused.append(at)
            elif kind == b"moof":
                handle.seek(at + head)
                _read_fragment(handle.read(size - head), at, tracks)
                unused.append(at)
            elif kind in (b"mfra", b"sidx"):
                unused.append(at)
        if moov_at is None or not any(track.sizes for track in tracks.values()):
            raise ValueError("no pictures or sound in the MP4")
        scale_at = 12 if _child(moov, b"mvhd")[0] == 0 else 20
        movie_scale = struct.unpack_from(">I", _child(moov, b"mvhd"), scale_at)[0]
        seconds = max(track.end / track.timescale for track in tracks.values())
        parts, order = [], iter(tracks.values())
        for name, body in _boxes(moov):
            if name == b"mvex":
                continue
            if name == b"mvhd":
                body = _with_time(body, 16, 24, int(seconds * movie_scale))
            parts.append(next(order).rebuilt(movie_scale) if name == b"trak" else _box(name, body))
        handle.seek(end)
        handle.write(_box(b"moov", *parts))
        for at in unused:
            handle.seek(at + 4)
            handle.write(b"free")
    return seconds


def _read_fragment(moof: bytes, moof_at: int, tracks: dict[int, _Track]) -> None:
    position = moof_at
    for kind, traf in _boxes(moof):
        if kind != b"traf":
            continue
        header = _child(traf, b"tfhd")
        flags, number = struct.unpack_from(">II", header)
        flags &= 0xFFFFFF
        track, at = tracks[number], 8
        base = moof_at if flags & 0x20000 else position
        defaults = list(track.defaults)
        if flags & 0x1:
            base = struct.unpack_from(">Q", header, at)[0]
            at += 8
        if flags & 0x2:
            at += 4
        for bit, index in ((0x8, 0), (0x10, 1), (0x20, 2)):
            if flags & bit:
                defaults[index] = struct.unpack_from(">I", header, at)[0]
                at += 4
        position = base
        for name, body in _boxes(traf):
            if name == b"tfdt":
                track.start_fragment(struct.unpack_from(">Q" if body[0] else ">I", body, 4)[0])
            elif name == b"trun":
                position = track.add_run(body, base if struct.unpack_from(">I", body)[0] & 0x1 else position, tuple(defaults))



class FragmentWatcher:
    """Follows a fragmented MP4 while it is being written: `seconds()` is how far into the film it has got.

    Each call only looks at what is new, a few bytes per fragment, so it costs next to nothing.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._at = 0
        self._scales: dict[int, int] = {}
        self._seconds = 0.0

    def seconds(self) -> float:
        try:
            end = self.path.stat().st_size
            with open(self.path, "rb") as handle:
                while self._at + 16 <= end:
                    handle.seek(self._at)
                    size, kind = struct.unpack(">I4s", handle.read(8))
                    head = 8
                    if size == 1:
                        size, head = struct.unpack(">Q", handle.read(8))[0], 16
                    if size < head or (kind in (b"moov", b"moof") and self._at + size > end):
                        break
                    if kind == b"moov":
                        moov = handle.read(size - head)
                        self._scales = {_track_number(body): _timescale(body) for name, body in _boxes(moov) if name == b"trak"}
                    elif kind == b"moof":
                        self._read(handle.read(size - head))
                    self._at += size
        except (OSError, ValueError, struct.error):
            pass  # only for showing progress
        return self._seconds

    def _read(self, moof: bytes) -> None:
        for kind, traf in _boxes(moof):
            if kind != b"traf":
                continue
            scale = self._scales.get(struct.unpack_from(">I", _child(traf, b"tfhd"), 4)[0])
            started = _child(traf, b"tfdt")
            if scale:
                self._seconds = max(self._seconds, struct.unpack_from(">Q" if started[0] else ">I", started, 4)[0] / scale)
