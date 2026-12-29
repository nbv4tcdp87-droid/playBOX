"""Finishing an MP4 that arrived in fragments. The files are built here, box by box, so what must come out is known."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from playbox.mp4_finish import FragmentWatcher, NotFragmented, _boxes, _child, finish_mp4


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def full(kind: bytes, flags: int, *parts: bytes, version: int = 0) -> bytes:
    return box(kind, struct.pack(">I", version << 24 | flags), *parts)


def u32(*values: int) -> bytes:
    return struct.pack(f">{len(values)}I", *values)


def trak(number: int, scale: int, handler: bytes, start: int) -> bytes:
    return box(
        b"trak",
        full(b"tkhd", 3, u32(0, 0, number, 0, 0), bytes(60)),
        box(b"edts", full(b"elst", 0, u32(1, 0, start, 0x10000))),
        box(
            b"mdia",
            full(b"mdhd", 0, u32(0, 0, scale, 0, 0)),
            full(b"hdlr", 0, u32(0), handler, bytes(13)),
            box(
                b"minf",
                box(b"vmhd", b"kept"),
                box(b"stbl", full(b"stsd", 0, u32(1), box(b"avc1", b"codec")), full(b"stts", 0, u32(0)), full(b"stco", 0, u32(0))),
            ),
        ),
    )


SYNC, NOT_SYNC = 0x02000000, 0x01010000


def fragment(at: int, video_time: int, sound_time: int, pictures: list[bytes], sounds: list[bytes]) -> bytes:
    """One moof + mdat: pictures of 1000 units each (the first a key frame, each shown 500 late), then sounds of 1024."""

    def moof(video_offset: int, sound_offset: int) -> bytes:
        rows = b"".join(u32(len(data), 500) for data in pictures)
        video = box(
            b"traf",
            full(b"tfhd", 0x20028, u32(1, 1000, NOT_SYNC)),
            full(b"tfdt", 0, struct.pack(">Q", video_time), version=1),
            full(b"trun", 0xA05, u32(len(pictures), video_offset, SYNC), rows),
        )
        sound = box(
            b"traf",
            full(b"tfhd", 0x20000, u32(2)),
            full(b"tfdt", 0, u32(sound_time)),
            full(b"trun", 0x201, u32(len(sounds), sound_offset), u32(*(len(data) for data in sounds))),
        )
        return box(b"moof", full(b"mfhd", 0, u32(1)), video, sound)

    size = len(moof(0, 0))
    video_offset = size + 8
    header = moof(video_offset, video_offset + sum(map(len, pictures)))
    return header + box(b"mdat", *pictures, *sounds)


def film(gap: int = 0) -> tuple[bytes, list[bytes], list[bytes]]:
    pictures = [bytes([65 + index]) * (3 + index) for index in range(5)]
    sounds = [bytes([97 + index]) * (2 + index) for index in range(4)]
    head = box(b"ftyp", b"isom") + box(
        b"moov",
        full(b"mvhd", 0, u32(0, 0, 1000, 0), bytes(80)),
        trak(1, 24000, b"vide", 500),
        trak(2, 48000, b"soun", 0),
        box(b"mvex", full(b"trex", 0, u32(1, 1, 0, 0, 0)), full(b"trex", 0, u32(2, 1, 1024, 0, 0))),
    )
    data = head + fragment(len(head), 0, 0, pictures[:3], sounds[:2])
    data += fragment(len(data), 3000 + gap, 2048, pictures[3:], sounds[2:])
    return data + box(b"mfra", b"index"), pictures, sounds


def table(stbl: bytes, kind: bytes) -> list[int]:
    body = _child(stbl, kind)
    return list(struct.unpack(f">{len(body) // 4 - 1}I", body[4:]))


class FinishTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "film.mp4"

    def finished(self, data: bytes) -> tuple[float, bytes, bytes]:
        self.path.write_bytes(data)
        seconds = finish_mp4(self.path)
        after = self.path.read_bytes()
        return seconds, after, _child(after, b"moov")

    def stored_samples(self, data: bytes, trak_body: bytes) -> list[bytes]:
        """Reads the samples the way a player does: chunk positions, samples per chunk, sizes."""
        stbl = _child(trak_body, b"mdia", b"minf", b"stbl")
        offsets = _child(stbl, b"co64")
        chunks = struct.unpack(f">{(len(offsets) - 8) // 8}Q", offsets[8:])
        sizes = iter(table(stbl, b"stsz")[2:])
        groups = table(stbl, b"stsc")[1:]
        per_chunk = {groups[at]: groups[at + 1] for at in range(0, len(groups), 3)}
        samples, count = [], 0
        for number, position in enumerate(chunks, start=1):
            count = per_chunk.get(number, count)
            for _ in range(count):
                size = next(sizes)
                samples.append(data[position : position + size])
                position += size
        return samples

    def test_every_picture_and_sound_is_found_through_the_new_index(self) -> None:
        data, pictures, sounds = film()
        _seconds, after, moov = self.finished(data)
        video, sound = (body for kind, body in _boxes(moov) if kind == b"trak")
        self.assertEqual(self.stored_samples(after, video), pictures)
        self.assertEqual(self.stored_samples(after, sound), sounds)

    def test_nothing_is_moved_and_the_fragment_headers_become_unused_space(self) -> None:
        data, _pictures, _sounds = film()
        _seconds, after, _moov = self.finished(data)
        self.assertEqual([kind for kind, _body in _boxes(after)], [b"ftyp", b"free", b"free", b"mdat", b"free", b"mdat", b"free", b"moov"])
        changed = [at for at in range(len(data)) if data[at] != after[at]]
        self.assertLessEqual(len(changed), 4 * 4)  # the four letters of four box names

    def test_the_length_key_frames_and_timing_are_right(self) -> None:
        data, _pictures, _sounds = film()
        seconds, _after, moov = self.finished(data)
        self.assertAlmostEqual(seconds, 5000 / 24000)
        self.assertEqual(struct.unpack_from(">I", _child(moov, b"mvhd"), 16)[0], 208)  # thousandths of a second
        self.assertFalse(any(kind == b"mvex" for kind, _body in _boxes(moov)))
        video = _child(moov, b"trak")
        stbl = _child(video, b"mdia", b"minf", b"stbl")
        self.assertEqual(table(stbl, b"stss"), [2, 1, 4])
        self.assertEqual(table(stbl, b"stts"), [1, 5, 1000])
        self.assertEqual(table(stbl, b"ctts"), [1, 5, 500])
        self.assertEqual(struct.unpack_from(">I", _child(video, b"mdia", b"mdhd"), 16)[0], 5000)
        self.assertEqual(struct.unpack_from(">4I", _child(video, b"edts", b"elst"), 4), (1, 208, 500, 0x10000))
        self.assertEqual(_child(video, b"mdia", b"minf", b"vmhd"), b"kept")

    def test_a_gap_between_fragments_keeps_the_picture_before_it_on_longer(self) -> None:
        data, _pictures, _sounds = film(gap=250)
        seconds, _after, moov = self.finished(data)
        stbl = _child(moov, b"trak", b"mdia", b"minf", b"stbl")
        self.assertEqual(table(stbl, b"stts"), [3, 2, 1000, 1, 1250, 2, 1000])
        self.assertAlmostEqual(seconds, 5250 / 24000)

    def test_a_file_cut_short_or_already_normal_is_refused_and_left_as_it_was(self) -> None:
        data, _pictures, _sounds = film()
        cut = data[: data.rindex(b"mdat") + 6]
        self.path.write_bytes(cut)
        with self.assertRaises(ValueError):
            finish_mp4(self.path)
        self.assertEqual(self.path.read_bytes(), cut)
        _seconds, after, _moov = self.finished(data)
        # The unused old header is passed over, so a second run finds a normal file.
        with self.assertRaises(NotFragmented):
            finish_mp4(self.path)
        self.assertEqual(self.path.read_bytes(), after)

    def test_the_watcher_follows_a_file_as_it_grows(self) -> None:
        data, _pictures, _sounds = film()
        watcher = FragmentWatcher(self.path)
        self.assertEqual(watcher.seconds(), 0.0)  # not there yet
        second = data.rindex(b"moof") - 4
        self.path.write_bytes(data[: second + 20])  # the second header is only half there
        self.assertEqual(watcher.seconds(), 0.0)
        self.path.write_bytes(data)
        self.assertAlmostEqual(watcher.seconds(), 3000 / 24000)


if __name__ == "__main__":
    unittest.main()
