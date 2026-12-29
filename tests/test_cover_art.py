"""Tests for the book cover on the playing screen (playbox/cover_art.py): finding a cover on the server, beside the audio
or inside it (ID3, M4B, FLAC), turning it into the panel's black and white, and keeping it. No network and no hardware."""
from __future__ import annotations

import io
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playbox import cover_art
from playbox.models import AudioTrack, Chapter, PlaybackSession

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def picture_bytes(size=(120, 180), colour=(200, 40, 40), form="PNG") -> bytes:
    """A picture with something in it (a light disc on a coloured ground), as file bytes."""
    from PIL import ImageDraw

    image = Image.new("RGB", size, colour)
    ImageDraw.Draw(image).ellipse((size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4), fill=(250, 250, 250))
    buffer = io.BytesIO()
    image.save(buffer, form)
    return buffer.getvalue()


def synchsafe(number: int) -> bytes:
    return bytes([(number >> 21) & 0x7F, (number >> 14) & 0x7F, (number >> 7) & 0x7F, number & 0x7F])


def apic_body(image: bytes, picture_type: int = 3, encoding: int = 0, description: str = "") -> bytes:
    text = description.encode("utf-16" if encoding == 1 else "latin-1") + (b"\x00\x00" if encoding == 1 else b"\x00")
    return bytes([encoding]) + b"image/png\x00" + bytes([picture_type]) + text + image


def id3_file(frames: list[bytes], major: int = 3, unsynchronised: bool = False) -> bytes:
    """An MP3-like file: an ID3v2 tag made of the given frames (id, body) and some audio-looking bytes after it."""
    body = b"".join(frames) + b"\x00" * 16
    flags = 0x80 if unsynchronised else 0
    if unsynchronised:  # the whole tag is stored with a zero after every 0xFF; frame sizes are those of the original
        body = body.replace(b"\xff", b"\xff\x00")
    return b"ID3" + bytes([major, 0, flags]) + synchsafe(len(body)) + body + b"\xff\xfb\x90\x00" * 50


def id3_frame(frame_id: bytes, body: bytes, major: int = 3) -> bytes:
    size = synchsafe(len(body)) if major == 4 else struct.pack(">I", len(body))
    return frame_id + size + b"\x00\x00" + body


def mp4_atom(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def m4b_file(image: bytes, with_cover: bool = True) -> bytes:
    data_atom = mp4_atom(b"data", struct.pack(">II", 14, 0) + image)
    ilst = mp4_atom(b"ilst", mp4_atom(b"covr", data_atom) if with_cover else mp4_atom(b"\xa9nam", b""))
    meta = mp4_atom(b"meta", b"\x00\x00\x00\x00" + mp4_atom(b"hdlr", b"\x00" * 24) + ilst)
    moov = mp4_atom(b"moov", mp4_atom(b"mvhd", b"\x00" * 100) + mp4_atom(b"udta", meta))
    return mp4_atom(b"ftyp", b"M4B \x00\x00\x00\x00M4B isom") + mp4_atom(b"mdat", b"\x00" * 1000) + moov  # moov at the end, as in real files


def flac_file(image: bytes, picture_type: int = 3) -> bytes:
    streaminfo = b"\x00" * 34
    mime, description = b"image/png", b""
    picture = (
        struct.pack(">I", picture_type)
        + struct.pack(">I", len(mime))
        + mime
        + struct.pack(">I", len(description))
        + description
        + struct.pack(">IIII", 100, 100, 24, 0)
        + struct.pack(">I", len(image))
        + image
    )
    return (
        b"fLaC"
        + bytes([0x00]) + len(streaminfo).to_bytes(3, "big") + streaminfo
        + bytes([0x80 | 6]) + len(picture).to_bytes(3, "big") + picture
        + b"\x00" * 100
    )


def make_session(files: list[Path] | None = None, item_id: str = "local:Book", cover_url: str = "") -> PlaybackSession:
    tracks = [AudioTrack(index + 1, 0, 60, path.resolve().as_uri(), path.stem) for index, path in enumerate(files or [])]
    return PlaybackSession(
        id=f"nfc:{item_id}",
        library_item_id=item_id,
        title="Book",
        author="",
        duration=60.0 * max(1, len(tracks)),
        current_time=0.0,
        cover_url=cover_url,
        tracks=tracks,
        chapters=[Chapter(track.index, track.title, track.start_offset, track.start_offset + track.duration) for track in tracks],
    )


@unittest.skipIf(Image is None, "needs Pillow")
class CoverCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.cache = self.root / "covers"
        environment = patch.dict(os.environ, {"PLAYBOX_MEDIA_DIR": str(self.media), "PLAYBOX_STATE_DIR": str(self.root / "state")})
        environment.start()
        self.addCleanup(environment.stop)
        quiet = patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def write(self, relative: str, data: bytes) -> Path:
        path = self.media / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def prepare(self, session, url_factory=None, **options) -> str:
        return cover_art.prepare_cover(session, url_factory, directory=self.cache, **options)


class ReadingTagsTest(CoverCase):
    def test_an_mp3s_id3_cover_is_found(self) -> None:
        image = picture_bytes()
        for major in (3, 4):
            with self.subTest(version=f"2.{major}"):
                path = self.write(f"v{major}.mp3", id3_file([id3_frame(b"TIT2", b"\x00Title", major), id3_frame(b"APIC", apic_body(image), major)], major))
                self.assertEqual(cover_art.read_embedded_cover(path), image)

    def test_the_front_cover_is_preferred_over_other_pictures(self) -> None:
        back, front = picture_bytes(colour=(10, 10, 10)), picture_bytes(colour=(240, 240, 10))
        path = self.write("b.mp3", id3_file([id3_frame(b"APIC", apic_body(back, picture_type=4)), id3_frame(b"APIC", apic_body(front, picture_type=3))]))
        self.assertEqual(cover_art.read_embedded_cover(path), front)

    def test_another_picture_is_used_when_there_is_no_front_cover(self) -> None:
        image = picture_bytes()
        path = self.write("o.mp3", id3_file([id3_frame(b"APIC", apic_body(image, picture_type=0))]))
        self.assertEqual(cover_art.read_embedded_cover(path), image)

    def test_a_utf16_description_does_not_end_the_text_early(self) -> None:
        image = picture_bytes()
        path = self.write("u.mp3", id3_file([id3_frame(b"APIC", apic_body(image, encoding=1, description="Front é"))]))
        self.assertEqual(cover_art.read_embedded_cover(path), image)

    def test_an_old_id3v22_tag_is_read(self) -> None:
        image = picture_bytes()
        body = b"\x00PNG\x03\x00" + image  # encoding, image format, picture type, description, picture
        frame = b"PIC" + len(body).to_bytes(3, "big") + body
        path = self.write("old.mp3", id3_file([frame], major=2))
        self.assertEqual(cover_art.read_embedded_cover(path), image)

    def test_an_unsynchronised_tag_is_put_back(self) -> None:
        image = b"\x89PNG" + b"\xff\xd8\xff\xe0" * 8 + b"end"
        path = self.write("s.mp3", id3_file([id3_frame(b"APIC", apic_body(image))], unsynchronised=True))
        self.assertEqual(cover_art.read_embedded_cover(path), image)

    def test_an_m4b_covr_atom_is_found_even_with_moov_at_the_end(self) -> None:
        image = picture_bytes()
        self.assertEqual(cover_art.read_embedded_cover(self.write("b.m4b", m4b_file(image))), image)

    def test_an_m4b_without_a_cover_has_none(self) -> None:
        self.assertIsNone(cover_art.read_embedded_cover(self.write("n.m4b", m4b_file(b"", with_cover=False))))

    def test_a_flac_picture_block_is_found(self) -> None:
        image = picture_bytes()
        self.assertEqual(cover_art.read_embedded_cover(self.write("a.flac", flac_file(image))), image)

    def test_files_without_art_and_broken_files_have_none(self) -> None:
        image = picture_bytes()
        cases = {
            "plain.mp3": b"\xff\xfb\x90\x00" * 100,
            "empty.mp3": b"",
            "cut-tag.mp3": id3_file([id3_frame(b"APIC", apic_body(image))])[:60],
            "huge-tag.mp3": b"ID3\x03\x00\x00" + synchsafe(cover_art.MAX_TAG_BYTES + 1) + b"x" * 40,
            "cut.m4b": m4b_file(image)[:40],
            "cut.flac": flac_file(image)[:50],
        }
        for name, data in cases.items():
            with self.subTest(file=name):
                self.assertIsNone(cover_art.read_embedded_cover(self.write(name, data)))
        self.assertIsNone(cover_art.read_embedded_cover(self.media / "missing.mp3"))


class RenderingTest(CoverCase):
    def test_a_cover_becomes_a_small_one_bit_picture_that_keeps_its_shape(self) -> None:
        for size, tall in (((400, 600), True), ((500, 500), None), ((600, 400), False)):
            with self.subTest(size=size):
                picture = cover_art.render_cover(picture_bytes(size))
                self.assertEqual(picture.mode, "1")
                self.assertLessEqual(picture.width, cover_art.COVER_MAX_WIDTH)
                self.assertLessEqual(picture.height, cover_art.COVER_MAX_HEIGHT)
                self.assertTrue(picture.width == cover_art.COVER_MAX_WIDTH or picture.height == cover_art.COVER_MAX_HEIGHT)  # it is made as large as allowed
                if tall is not None:
                    self.assertEqual(picture.height > picture.width, tall)

    def test_covers_are_large_enough_to_tell_apart(self) -> None:
        self.assertGreaterEqual(cover_art.COVER_MAX_WIDTH, 80)
        self.assertGreaterEqual(cover_art.COVER_MAX_HEIGHT, 80)

    def test_the_picture_has_both_black_and_white_in_it(self) -> None:
        picture = cover_art.render_cover(picture_bytes())
        colours = {value for _count, value in picture.getcolors()}
        self.assertEqual(colours, {0, 255})

    def test_a_see_through_picture_is_laid_on_white(self) -> None:
        image = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
        image.putpixel((25, 25), (0, 0, 0, 255))
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        picture = cover_art.render_cover(buffer.getvalue())
        self.assertEqual(picture.getpixel((2, 2)), 255)

    def test_something_that_is_not_a_picture_gives_none(self) -> None:
        self.assertIsNone(cover_art.render_cover(b"this is not a picture"))
        self.assertIsNone(cover_art.render_cover(b""))
        self.assertIsNone(cover_art.render_cover(picture_bytes()[:30]))

    def test_a_picture_with_too_many_pixels_is_refused(self) -> None:
        with patch.object(cover_art, "MAX_SOURCE_PIXELS", 1000):
            self.assertIsNone(cover_art.render_cover(picture_bytes((100, 100))))

    def test_dithering_keeps_dark_dark_and_light_light(self) -> None:
        dark = cover_art.atkinson_dither(Image.new("L", (16, 16), 10))
        light = cover_art.atkinson_dither(Image.new("L", (16, 16), 245))
        grey = cover_art.atkinson_dither(Image.new("L", (16, 16), 128))
        self.assertEqual({value for _c, value in dark.getcolors()}, {0})
        self.assertEqual({value for _c, value in light.getcolors()}, {255})
        self.assertEqual({value for _c, value in grey.getcolors()}, {0, 255})  # a shade in between becomes dots

    def test_a_picture_is_saved_as_a_png_that_reads_back_the_same(self) -> None:
        picture = cover_art.render_cover(picture_bytes())
        target = self.cache / "one.png"
        cover_art.save_cover(picture, target)
        with Image.open(target) as saved:
            self.assertEqual(saved.mode, "1")
            self.assertEqual(saved.tobytes(), picture.tobytes())
        self.assertEqual([entry.name for entry in self.cache.iterdir()], ["one.png"])  # no half-written file is left

    def test_the_oldest_pictures_beyond_the_limit_are_deleted(self) -> None:
        picture = cover_art.render_cover(picture_bytes())
        for number in range(5):
            target = self.cache / f"{number}.png"
            cover_art.save_cover(picture, target)
            os.utime(target, (1000 + number, 1000 + number))
        cover_art.prune_cache(self.cache, keep=2)
        self.assertEqual(sorted(entry.name for entry in self.cache.iterdir()), ["3.png", "4.png"])


class SidecarImageTest(CoverCase):
    def test_a_folder_uses_its_cover_file_in_any_case(self) -> None:
        folder = self.media / "Book"
        folder.mkdir()
        (folder / "01.mp3").write_bytes(b"x")
        (folder / "notes.png").write_bytes(b"x")
        (folder / "Cover.JPG").write_bytes(b"x")
        self.assertEqual(cover_art.sidecar_image(folder).name, "Cover.JPG")

    def test_cover_wins_over_folder_and_the_only_picture_is_taken(self) -> None:
        folder = self.media / "Book"
        folder.mkdir()
        (folder / "folder.png").write_bytes(b"x")
        self.assertEqual(cover_art.sidecar_image(folder).name, "folder.png")
        (folder / "cover.png").write_bytes(b"x")
        self.assertEqual(cover_art.sidecar_image(folder).name, "cover.png")
        only = self.media / "Other"
        only.mkdir()
        (only / "whatever.jpg").write_bytes(b"x")
        self.assertEqual(cover_art.sidecar_image(only).name, "whatever.jpg")

    def test_several_unnamed_pictures_are_not_guessed_between(self) -> None:
        folder = self.media / "Book"
        folder.mkdir()
        (folder / "a.jpg").write_bytes(b"x")
        (folder / "b.jpg").write_bytes(b"x")
        self.assertIsNone(cover_art.sidecar_image(folder))

    def test_a_single_file_only_uses_a_picture_with_its_own_name(self) -> None:
        audio = self.write("Bedtime.mp3", b"x")
        self.write("cover.jpg", b"x")  # belongs to the folder, which holds other books too
        self.assertIsNone(cover_art.sidecar_image(audio))
        self.write("Bedtime.jpg", b"x")
        self.assertEqual(cover_art.sidecar_image(audio).name, "Bedtime.jpg")

    def test_hidden_files_are_ignored(self) -> None:
        folder = self.media / "Book"
        folder.mkdir()
        (folder / ".cover.jpg").write_bytes(b"x")
        self.assertIsNone(cover_art.sidecar_image(folder))


class CacheNameTest(CoverCase):
    def test_pictures_made_at_another_size_are_not_reused(self) -> None:
        here = cover_art.cache_path("file|/books/a.mp3|1|2|image", self.cache)
        with patch.object(cover_art, "COVER_MAX_WIDTH", 64), patch.object(cover_art, "COVER_MAX_HEIGHT", 64):
            old = cover_art.cache_path("file|/books/a.mp3|1|2|image", self.cache)
        self.assertNotEqual(here, old)  # the 64 x 64 pictures cached before the covers were made larger are left behind
        self.assertEqual(here, cover_art.cache_path("file|/books/a.mp3|1|2|image", self.cache))


class LocalBookCoverTest(CoverCase):
    def test_a_folders_cover_file_becomes_the_cover(self) -> None:
        track = self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10)
        self.write("Book/cover.png", picture_bytes())
        path = self.prepare(make_session([track], "local:Book"))
        with Image.open(path) as cover:
            self.assertEqual(cover.mode, "1")
            self.assertLessEqual(cover.width, cover_art.COVER_MAX_WIDTH)
            self.assertLessEqual(cover.height, cover_art.COVER_MAX_HEIGHT)

    def test_the_picture_inside_the_first_file_is_used_when_there_is_no_cover_file(self) -> None:
        tracks = [self.write("Book/01.mp3", id3_file([id3_frame(b"APIC", apic_body(picture_bytes()))])), self.write("Book/02.mp3", b"\xff\xfb\x90\x00" * 10)]
        self.assertTrue(self.prepare(make_session(tracks, "local:Book")))

    def test_a_later_file_is_tried_when_the_first_has_no_picture(self) -> None:
        tracks = [self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10), self.write("Book/02.mp3", id3_file([id3_frame(b"APIC", apic_body(picture_bytes()))]))]
        self.assertTrue(self.prepare(make_session(tracks, "local:Book")))

    def test_a_cover_file_beats_the_picture_inside(self) -> None:
        track = self.write("Book/01.mp3", id3_file([id3_frame(b"APIC", apic_body(picture_bytes(colour=(10, 10, 10))))]))
        self.write("Book/cover.png", picture_bytes(colour=(240, 240, 240), size=(300, 100)))
        path = self.prepare(make_session([track], "local:Book"))
        with Image.open(path) as cover:
            self.assertGreater(cover.width, cover.height)  # the wide cover file, not the tall embedded picture

    def test_a_book_with_no_picture_anywhere_has_no_cover(self) -> None:
        track = self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10)
        self.assertEqual(self.prepare(make_session([track], "local:Book")), "")

    def test_the_second_play_reads_nothing_again(self) -> None:
        track = self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10)
        self.write("Book/cover.png", picture_bytes())
        session = make_session([track], "local:Book")
        first = self.prepare(session)
        with patch.object(cover_art, "read_picture_file", side_effect=AssertionError("read again")):
            self.assertEqual(self.prepare(session), first)

    def test_a_changed_cover_file_makes_a_new_picture(self) -> None:
        track = self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10)
        cover = self.write("Book/cover.png", picture_bytes(colour=(10, 10, 10)))
        session = make_session([track], "local:Book")
        first = self.prepare(session)
        cover.write_bytes(picture_bytes(colour=(240, 200, 20), size=(300, 100)))
        os.utime(cover, (time.time() + 5, time.time() + 5))
        self.assertNotEqual(self.prepare(session), first)

    def test_an_unreadable_picture_is_skipped_for_the_next_source(self) -> None:
        track = self.write("Book/01.mp3", id3_file([id3_frame(b"APIC", apic_body(picture_bytes()))]))
        self.write("Book/cover.jpg", b"this is not a jpeg")
        self.assertTrue(self.prepare(make_session([track], "local:Book")))

    def test_a_book_that_was_removed_gives_no_cover_and_no_error(self) -> None:
        self.assertEqual(self.prepare(make_session([], "local:Gone")), "")


class ServerCoverTest(CoverCase):
    URL = "http://abs.test/api/items/li_1/cover?token=secret"

    def test_the_server_cover_is_downloaded_made_small_and_kept(self) -> None:
        fetch = Mock(return_value=picture_bytes())
        session = make_session(item_id="li_1", cover_url=self.URL)
        path = self.prepare(session, fetch=fetch)
        self.assertTrue(Path(path).is_file())
        asked = fetch.call_args[0][0]
        self.assertIn("width=300", asked)
        self.assertIn("token=secret", asked)  # the server's own sign-in is kept
        self.assertEqual(self.prepare(session, fetch=fetch), path)
        self.assertEqual(fetch.call_count, 1)  # the second play uses the kept picture

    def test_only_the_servers_cover_address_gets_the_size_options(self) -> None:
        self.assertEqual(cover_art.remote_cover_url("http://podcast.test/art.jpg?x=1"), "http://podcast.test/art.jpg?x=1")
        resized = cover_art.remote_cover_url("http://abs.test/audiobookshelf/api/items/li_1/cover?token=t&width=900")
        self.assertIn("width=300", resized)
        self.assertNotIn("width=900", resized)
        self.assertIn("format=jpeg", resized)

    def test_the_cover_is_looked_up_again_after_a_week(self) -> None:
        fetch = Mock(return_value=picture_bytes())
        session = make_session(item_id="li_1", cover_url=self.URL)
        now = [time.time()]
        path = self.prepare(session, fetch=fetch, clock=lambda: now[0])
        now[0] += cover_art.REMOTE_COVER_MAX_AGE_SECONDS + 60
        self.assertEqual(self.prepare(session, fetch=fetch, clock=lambda: now[0]), path)
        self.assertEqual(fetch.call_count, 2)

    def test_the_old_picture_is_kept_when_the_server_cannot_be_reached(self) -> None:
        session = make_session(item_id="li_1", cover_url=self.URL)
        now = [time.time()]
        path = self.prepare(session, fetch=Mock(return_value=picture_bytes()), clock=lambda: now[0])
        now[0] += cover_art.REMOTE_COVER_MAX_AGE_SECONDS + 60
        offline = Mock(side_effect=OSError("offline"))
        self.assertEqual(self.prepare(session, fetch=offline, clock=lambda: now[0]), path)
        self.assertTrue(Path(path).is_file())

    def test_no_cover_and_no_error_when_the_server_cannot_be_reached_the_first_time(self) -> None:
        session = make_session(item_id="li_1", cover_url=self.URL)
        self.assertEqual(self.prepare(session, fetch=Mock(side_effect=OSError("offline"))), "")
        self.assertEqual(self.prepare(session, fetch=Mock(return_value=b"<html>not found</html>")), "")

    def test_a_downloaded_book_asks_the_server_through_the_url_factory(self) -> None:
        fetch = Mock(return_value=picture_bytes())
        factory = Mock(return_value="http://abs.test/api/items/li_1/cover?token=t")
        path = self.prepare(make_session(item_id="li_1"), factory, fetch=fetch)
        self.assertTrue(path)
        factory.assert_called_once_with()

    def test_a_downloaded_book_offline_falls_back_to_the_picture_inside_its_files(self) -> None:
        track = self.write(".abs-downloads/li_1/1.mp3", id3_file([id3_frame(b"APIC", apic_body(picture_bytes()))]))
        factory = Mock(side_effect=OSError("offline"))
        self.assertTrue(self.prepare(make_session([track], "li_1"), factory, fetch=Mock(side_effect=OSError("offline"))))

    def test_a_server_that_hands_over_a_broken_picture_does_not_replace_the_old_one(self) -> None:
        session = make_session(item_id="li_1", cover_url=self.URL)
        now = [time.time()]
        path = self.prepare(session, fetch=Mock(return_value=picture_bytes()), clock=lambda: now[0])
        before = Path(path).read_bytes()
        now[0] += cover_art.REMOTE_COVER_MAX_AGE_SECONDS + 60
        self.assertEqual(self.prepare(session, fetch=Mock(return_value=b"garbage"), clock=lambda: now[0]), path)
        self.assertEqual(Path(path).read_bytes(), before)

    def test_only_web_addresses_are_downloaded(self) -> None:
        fetch = Mock()
        for url in ("file:///etc/passwd", "ftp://example.test/a.jpg", "javascript:alert(1)", ""):
            self.assertIsNone(cover_art.download_cover(url, fetch))
        fetch.assert_not_called()


class NeverRaisesTest(CoverCase):
    def test_a_failure_means_no_cover_not_a_crash(self) -> None:
        with patch.object(cover_art, "prepare_cover", side_effect=RuntimeError("boom")):
            self.assertEqual(cover_art.prepare_cover_safely(make_session()), "")
        self.assertEqual(cover_art.prepare_cover_safely("not a session"), "")

    def test_the_server_client_behind_the_progress_recorder_makes_the_cover_address(self) -> None:
        remote = Mock()
        remote.authenticated_media_url.return_value = "http://abs.test/api/items/li_1/cover?token=t"
        recorder = Mock(remote=remote)
        fetch = Mock(return_value=picture_bytes())
        with patch.object(cover_art, "download_cover", side_effect=lambda url, _f=None: fetch(url)):
            path = cover_art.prepare_cover_safely(make_session(item_id="li_1"), recorder, directory=self.cache)
        self.assertTrue(path)
        remote.authenticated_media_url.assert_called_once_with("/api/items/li_1/cover")

    def test_a_book_on_the_player_never_asks_a_server(self) -> None:
        remote = Mock()
        track = self.write("Book/01.mp3", b"\xff\xfb\x90\x00" * 10)
        cover_art.prepare_cover_safely(make_session([track], "local:Book"), Mock(remote=remote), directory=self.cache)
        remote.authenticated_media_url.assert_not_called()


if __name__ == "__main__":
    unittest.main()
