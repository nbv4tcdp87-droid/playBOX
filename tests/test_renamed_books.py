"""A book renamed on the server takes its new name on the stored copy and on its cards."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import local_media, renamed_books
from playbox.config import AppConfig
from playbox.library_cache import load_cached_books
from playbox.models import Book
from playbox.nfc_cards import ACTION_ABS, ACTION_LOCAL, NfcCard, load_cards, save_cards


CONFIG = AppConfig(server_url="https://books.example.com", token="token")


def book(title: str, series: str = "", book_id: str = "abs-1", author: str = "Ann") -> Book:
    return Book(book_id, title, author, 100.0, "", series_name=series)


class RenamedBookTest(unittest.TestCase):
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
                "PLAYBOX_LIBRARY_CACHE_PATH": str(root / "state" / "library-cache.json"),
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def store(self, title: str, item_id: str = "abs-1") -> Path:
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True)
        (directory / "001.mp3").write_bytes(b"x")
        manifest = {
            "title": title,
            "author": "Ann",
            "duration": 100.0,
            "tracks": [{"index": 1, "start_offset": 0, "duration": 100.0, "file": "001.mp3", "title": "t"}],
            "chapters": [],
        }
        path = directory / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        os.utime(path, (1_000_000, 1_000_000))
        return path

    def test_the_stored_copy_takes_the_new_name_and_keeps_its_download_date(self) -> None:
        path = self.store("Old Name")

        renamed_books.save_library(CONFIG, [book("New Name")])

        self.assertEqual(local_media.cached_download_session("abs-1").title, "New Name")
        self.assertEqual(path.stat().st_mtime, 1_000_000)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["001.mp3", "manifest.json"])
        self.assertEqual([b.title for b in load_cached_books(CONFIG)], ["New Name"])

    def test_cards_named_after_the_book_follow_it_and_others_do_not(self) -> None:
        renamed_books.save_library(CONFIG, [book("Old Name", "Series")])
        save_cards(
            [
                NfcCard("01", "Series: Old Name", ACTION_ABS, "abs-1"),
                NfcCard("02", "Old Name", ACTION_ABS, "abs-1"),
                NfcCard("03", "Bedtime", ACTION_ABS, "abs-1"),
                NfcCard("04", "Old Name", ACTION_ABS, "abs-2"),
                NfcCard("05", "Old Name", ACTION_LOCAL, "abs-1"),
            ]
        )

        renamed_books.save_library(CONFIG, [book("New Name", "Series")])

        self.assertEqual(
            [card.label for card in load_cards()],
            ["Series: New Name", "Series: New Name", "Bedtime", "Old Name", "Old Name"],
        )

    def test_a_copy_left_behind_by_an_earlier_list_is_still_caught_up(self) -> None:
        renamed_books.save_library(CONFIG, [book("New Name", "Series")])
        self.store("Old Name")
        save_cards([NfcCard("01", "Series: Old Name", ACTION_ABS, "abs-1")])

        renamed_books.save_library(CONFIG, [book("New Name", "Series")])

        self.assertEqual(local_media.cached_download_session("abs-1").title, "New Name")
        self.assertEqual(load_cards()[0].label, "Series: New Name")

    def test_nothing_is_rewritten_when_nothing_changed(self) -> None:
        self.store("Same Name")
        save_cards([NfcCard("01", "Same Name", ACTION_ABS, "abs-1")])
        renamed_books.save_library(CONFIG, [book("Same Name")])

        with patch.object(renamed_books, "save_cards") as write_cards, patch.object(renamed_books.os, "utime") as write:
            renamed_books.save_library(CONFIG, [book("Same Name")])

        write_cards.assert_not_called()
        write.assert_not_called()

    def test_a_list_without_an_author_keeps_the_stored_one(self) -> None:
        self.store("Old Name")

        renamed_books.save_library(CONFIG, [book("New Name", author="")])

        self.assertEqual(local_media.cached_download_session("abs-1").author, "Ann")

    def test_trouble_renaming_never_loses_the_list(self) -> None:
        with patch.object(renamed_books, "follow_renames", side_effect=OSError("card full")):
            renamed_books.save_library(CONFIG, [book("New Name")])

        self.assertEqual([b.title for b in load_cached_books(CONFIG)], ["New Name"])


if __name__ == "__main__":
    unittest.main()
