"""A book the server has given a new id is taken from the copy already on the player."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playbox import local_media, moved_books
from playbox.local_progress import LocalProgressStore
from playbox.models import Book
from playbox.nfc_cards import ACTION_ABS, NfcCard, load_cards, save_cards


class Response:
    """A file as the server sends it: its size is known before any of it is read."""

    def __init__(self, content: bytes) -> None:
        self.body = io.BytesIO(content)
        self.read_any = False
        self.headers = Mock(
            get_content_type=lambda: "audio/mpeg",
            get=lambda name, default=None: str(len(content)) if name == "Content-Length" else default,
        )

    def read(self, size: int = -1) -> bytes:
        self.read_any = True
        return self.body.read(size)

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_exc) -> None:
        return None


def session(title: str = "Two Parter", durations: tuple[float, ...] = (10.0, 10.0)):
    return local_media.PlaybackSession(
        id="s",
        library_item_id="new-id",
        title=title,
        author="Me",
        duration=sum(durations),
        current_time=0.0,
        cover_url="",
        tracks=[
            local_media.AudioTrack(number, 0.0, duration, f"http://x/{number}", "t")
            for number, duration in enumerate(durations, start=1)
        ],
        chapters=[local_media.Chapter(1, "c", 0.0, sum(durations))],
    )


class MovedBookTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        env = patch.dict(
            os.environ,
            {
                "PLAYBOX_MEDIA_DIR": str(root / "media"),
                "PLAYBOX_STATE_DIR": str(root / "state"),
                "PLAYBOX_CONFIG_DIR": str(root / "config"),
                "PLAYBOX_NFC_CARDS_PATH": str(root / "config" / "nfc-cards.json"),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.listed = ["new-id"]
        self.playing: set[str] = set()
        for target, replacement in (
            ("load_config", lambda: None),
            ("load_cached_books", lambda _config: [Book(i, "Two Parter", "Me", 20.0, "") for i in self.listed]),
            ("playing_item_ids", lambda _titles: self.playing),
        ):
            patcher = patch.object(moved_books, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.old = self.store("old-id", [b"audio", b"sound"])
        save_cards([NfcCard("04AA", "Two Parter", ACTION_ABS, "old-id")])
        LocalProgressStore().save("old-id", 7.0, 20.0)

    def store(self, item_id: str, contents: list[bytes]) -> Path:
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True)
        tracks = []
        for number, content in enumerate(contents, start=1):
            (directory / f"{number:03d}.mp3").write_bytes(content)
            tracks.append(
                {"index": number, "start_offset": 0, "duration": 10.0, "file": f"{number:03d}.mp3", "title": "t"}
            )
        manifest = {"title": "Two Parter", "author": "Me", "duration": 20.0, "tracks": tracks, "chapters": []}
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return directory

    def download(self, contents: list[bytes], remote=None) -> list[Response]:
        client = Mock()
        client.start_playback.return_value = remote or session()
        client.authenticated_media_url.side_effect = lambda url: url
        responses = [Response(content) for content in contents]
        waiting = list(responses)
        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: waiting.pop(0)):
            local_media.download_abs_item(client, "new-id")
        return responses

    def assert_nothing_moved(self) -> None:
        self.assertTrue((self.old / "manifest.json").is_file())
        self.assertEqual(load_cards()[0].target, "old-id")
        self.assertEqual(LocalProgressStore().get("old-id").current_time, 7.0)

    def test_the_stored_files_are_used_and_everything_moves_to_the_new_id(self) -> None:
        kept = (self.old / "001.mp3").stat().st_ino

        responses = self.download([b"audio", b"sound"])

        self.assertEqual([r.read_any for r in responses], [False, False])  # nothing was fetched again
        new = local_media.download_dir_for_item("new-id")
        self.assertEqual((new / "001.mp3").stat().st_ino, kept)
        self.assertEqual((new / "002.mp3").read_bytes(), b"sound")
        self.assertFalse(self.old.exists())
        self.assertEqual(load_cards()[0].target, "new-id")
        self.assertEqual(LocalProgressStore().get("new-id").current_time, 7.0)
        self.assertIsNone(LocalProgressStore().get("old-id"))

    def test_a_file_that_changed_is_fetched_and_the_old_copy_stays(self) -> None:
        responses = self.download([b"audio", b"a longer second part"])

        self.assertEqual([r.read_any for r in responses], [False, True])
        new = local_media.download_dir_for_item("new-id")
        self.assertEqual((new / "002.mp3").read_bytes(), b"a longer second part")
        self.assertEqual((self.old / "002.mp3").read_bytes(), b"sound")
        self.assert_nothing_moved()

    def test_a_copy_the_server_still_lists_is_another_book(self) -> None:
        self.listed = ["new-id", "old-id"]

        responses = self.download([b"audio", b"sound"])

        self.assertEqual([r.read_any for r in responses], [True, True])
        self.assert_nothing_moved()

    def test_nothing_is_reused_when_the_new_id_is_not_in_the_list(self) -> None:
        self.listed = []

        responses = self.download([b"audio", b"sound"])

        self.assertEqual([r.read_any for r in responses], [True, True])
        self.assert_nothing_moved()

    def test_another_title_or_other_tracks_are_another_book(self) -> None:
        for remote in (session(title="Something Else"), session(durations=(10.0, 12.0))):
            with self.subTest(remote=remote.title, duration=remote.duration):
                responses = self.download([b"audio", b"sound"], remote)

                self.assertEqual([r.read_any for r in responses], [True, True])
                self.assert_nothing_moved()
                local_media.remove_download("new-id")

    def test_the_copy_being_listened_to_is_left_alone(self) -> None:
        self.playing = {"old-id"}

        self.download([b"audio", b"sound"])

        self.assert_nothing_moved()
        self.assertTrue(local_media.cached_download_session("new-id"))

    def test_a_download_that_fails_leaves_the_old_copy_whole(self) -> None:
        with self.assertRaises(local_media.LocalMediaError):
            self.download([b"audio"])  # the second file never comes

        self.assertFalse(local_media.download_dir_for_item("new-id").exists())
        self.assertEqual((self.old / "001.mp3").read_bytes(), b"audio")
        self.assert_nothing_moved()

    def test_trouble_looking_never_stops_a_download(self) -> None:
        with patch.object(moved_books, "load_cached_books", side_effect=OSError("no list")):
            responses = self.download([b"audio", b"sound"])

        self.assertEqual([r.read_any for r in responses], [True, True])


if __name__ == "__main__":
    unittest.main()
