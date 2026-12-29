from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playbox import auto_clean, local_media
from playbox.auto_clean import (
    CHECK_INTERVAL_SECONDS,
    FIRST_CHECK_SECONDS,
    GB,
    RESERVE_BYTES,
    AutoCleaner,
    CleanCandidate,
    CleanSources,
    clean_now,
    finished_downloads,
    make_room,
    playing_item_ids,
    preview,
    remove_finished_download,
    target_free_bytes,
)
from playbox.config import (
    AUTO_CLEAN_MIN_FREE_GB_CHOICES,
    DEFAULT_AUTO_CLEAN_MIN_FREE_GB,
    AppConfig,
    config_path,
    load_config,
    save_config,
    valid_auto_clean_min_free_gb,
)
from playbox.downloads import STATE_DOWNLOADING, DownloadManager
from playbox.local_media import LocalMediaError
from playbox.local_progress import FINISHED_FRACTION, LocalProgress, LocalProgressStore
from playbox.models import Book
from playbox.nfc_cards import ACTION_ABS, ACTION_LOCAL, NfcCard
from playbox.player_control import WebPlayerStatus
from playbox.player_state import LastPlaybackState


ON = AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=3)
OFF = AppConfig(auto_clean_enabled=False, auto_clean_min_free_gb=3)


def finished(updated_at: float = 100.0) -> LocalProgress:
    return LocalProgress(current_time=1000.0, duration=1000.0, updated_at=updated_at)


def unfinished(updated_at: float = 100.0) -> LocalProgress:
    return LocalProgress(current_time=500.0, duration=1000.0, updated_at=updated_at)


class FakeDisk:
    """Free space that grows when a book is removed, by an amount chosen per book."""

    def __init__(self, free: int, frees: dict[str, int] | None = None) -> None:
        self.free = free
        self.frees = frees or {}
        self.removed: list[str] = []
        self.calls = 0

    def free_space(self) -> int:
        self.calls += 1
        return self.free

    def remove(self, item_id: str) -> None:
        local_media.remove_download(item_id)
        self.removed.append(item_id)
        self.free += self.frees.get(item_id, 0)


class AutoCleanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        env = {
            "PLAYBOX_MEDIA_DIR": str(self.media),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
            "PLAYBOX_CONFIG_DIR": str(self.root / "config"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.progress: dict[str, LocalProgress] = {}
        self.cards: list[NfcCard] = []
        self.books: list[Book] = []
        self.playing: set[str] = set()
        self.disk = FakeDisk(10 * GB)

    def write_download(self, item_id: str, title: str = "Book", size: int = 1000, modified: float | None = None) -> None:
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True)
        (directory / "001.mp3").write_bytes(b"x" * size)
        manifest = {
            "title": title,
            "author": "Me",
            "duration": 100.0,
            "tracks": [{"index": 1, "start_offset": 0, "duration": 100.0, "file": "001.mp3", "title": "t"}],
            "chapters": [{"index": 1, "title": "c", "start": 0, "end": 100.0}],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        if modified is not None:
            os.utime(directory / "manifest.json", (modified, modified))

    def folder_bytes(self, item_id: str) -> int:
        return sum(path.stat().st_size for path in local_media.download_dir_for_item(item_id).rglob("*") if path.is_file())

    def sources(self, **changes) -> CleanSources:
        values = {
            "progress_loader": lambda: dict(self.progress),
            "cards_loader": lambda: list(self.cards),
            "books_loader": lambda config: list(self.books),
            "free_space": self.disk.free_space,
            "remover": self.disk.remove,
            "playing_provider": lambda titles: self.playing & set(titles),
        }
        values.update(changes)
        return CleanSources(**values)

    def card(self, target: str, action: str = ACTION_ABS) -> NfcCard:
        return NfcCard(uid="04A1B2C3", label="Card", action=action, target=target)

    def server_book(self, item_id: str, progress: float) -> Book:
        return Book(item_id, "Server title", "Me", 1000.0, "", current_time=progress * 1000.0, progress=progress)

    def exists(self, item_id: str) -> bool:
        return local_media.download_dir_for_item(item_id).exists()


class FinishedDetectionTest(AutoCleanTestCase):
    def test_a_book_the_local_progress_calls_finished_is_a_candidate(self) -> None:
        self.write_download("a", "Alpha", size=4000)
        self.progress["a"] = finished(updated_at=250.0)

        candidates, protected = finished_downloads(ON, self.sources())

        self.assertEqual(candidates, [CleanCandidate("a", "Alpha", self.folder_bytes("a"), 250.0)])
        self.assertGreater(candidates[0].size_bytes, 4000)  # the manifest counts too
        self.assertEqual(protected, [])

    def test_a_book_listened_to_only_part_way_is_not_finished(self) -> None:
        self.write_download("a")
        self.progress["a"] = unfinished()

        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))

    def test_when_only_the_server_knows_it_is_finished_that_counts(self) -> None:
        self.write_download("a", "Alpha", modified=5000.0)
        self.books = [self.server_book("a", 1.0)]

        candidates, _ = finished_downloads(ON, self.sources())

        # The server's list has no time, so the time the copy was downloaded orders it.
        self.assertEqual([(c.item_id, c.finished_at) for c in candidates], [("a", 5000.0)])

    def test_the_server_list_is_not_read_when_the_player_has_a_record_for_every_book(self) -> None:
        self.write_download("a")
        self.progress["a"] = unfinished()
        books_loader = Mock(return_value=[])

        finished_downloads(ON, self.sources(books_loader=books_loader))

        books_loader.assert_not_called()

    def test_a_server_that_says_finished_does_not_beat_a_local_record_of_a_restarted_book(self) -> None:
        self.write_download("a")
        self.progress["a"] = unfinished()
        self.books = [self.server_book("a", 1.0)]

        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))

    def test_a_local_record_of_finishing_counts_even_when_the_server_has_not_heard(self) -> None:
        self.write_download("a")
        self.progress["a"] = finished()
        self.books = [self.server_book("a", 0.3)]

        candidates, _ = finished_downloads(ON, self.sources())

        self.assertEqual([c.item_id for c in candidates], ["a"])

    def test_a_book_nobody_knows_anything_about_is_not_finished(self) -> None:
        self.write_download("unknown")
        self.write_download("halfway")
        self.books = [self.server_book("halfway", 0.5)]

        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))

    def test_the_server_bar_is_the_same_as_the_local_one(self) -> None:
        self.write_download("a")
        self.books = [self.server_book("a", FINISHED_FRACTION - 0.001)]
        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))

        self.books = [self.server_book("a", FINISHED_FRACTION)]
        self.assertEqual([c.item_id for c in finished_downloads(ON, self.sources())[0]], ["a"])

    def test_candidates_come_oldest_finished_first(self) -> None:
        for item_id, title, when in (("c", "Charlie", 300.0), ("a", "Alpha", 100.0), ("b", "Bravo", 200.0)):
            self.write_download(item_id, title)
            self.progress[item_id] = finished(updated_at=when)

        candidates, _ = finished_downloads(ON, self.sources())

        self.assertEqual([c.title for c in candidates], ["Alpha", "Bravo", "Charlie"])

    def test_local_and_server_finish_times_sort_together_and_ties_go_by_title(self) -> None:
        self.write_download("late", "Late", modified=900.0)
        self.books = [self.server_book("late", 1.0)]
        self.write_download("b", "bravo")
        self.write_download("a", "Alpha")
        self.progress["a"] = finished(updated_at=500.0)
        self.progress["b"] = finished(updated_at=500.0)

        candidates, _ = finished_downloads(ON, self.sources())

        self.assertEqual([c.title for c in candidates], ["Alpha", "bravo", "Late"])

    def test_a_book_an_nfc_card_plays_is_kept_and_says_why(self) -> None:
        self.write_download("a", "Alpha")
        self.progress["a"] = finished()
        self.cards = [self.card("a")]

        candidates, protected = finished_downloads(ON, self.sources())

        self.assertEqual(candidates, [])
        self.assertEqual(protected, [{"item_id": "a", "title": "Alpha", "reason": "An NFC card plays it"}])

    def test_only_cards_for_audiobookshelf_books_protect_a_book(self) -> None:
        self.write_download("a", "Alpha")
        self.write_download("b", "Bravo")
        self.progress["a"] = finished()
        self.progress["b"] = finished()
        self.cards = [self.card("a", action=ACTION_LOCAL), self.card("other")]

        candidates, protected = finished_downloads(ON, self.sources())

        self.assertEqual([c.item_id for c in candidates], ["a", "b"])
        self.assertEqual(protected, [])

    def test_the_book_playing_now_is_kept_and_says_so(self) -> None:
        self.write_download("a", "Alpha")
        self.progress["a"] = finished()
        self.playing = {"a"}

        candidates, protected = finished_downloads(ON, self.sources())

        self.assertEqual(candidates, [])
        self.assertEqual(protected, [{"item_id": "a", "title": "Alpha", "reason": "Playing now"}])

    def test_a_book_that_is_playing_and_on_a_card_is_reported_as_playing(self) -> None:
        self.write_download("a", "Alpha")
        self.progress["a"] = finished()
        self.cards = [self.card("a")]
        self.playing = {"a"}

        _, protected = finished_downloads(ON, self.sources())

        self.assertEqual([entry["reason"] for entry in protected], ["Playing now"])

    def test_unfinished_books_are_never_listed_as_kept(self) -> None:
        self.write_download("a")
        self.progress["a"] = unfinished()
        self.cards = [self.card("a")]
        self.playing = {"a"}

        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))

    def test_when_the_cards_or_the_playing_book_cannot_be_read_nothing_is_offered(self) -> None:
        self.write_download("a")
        self.progress["a"] = finished()

        self.assertEqual(finished_downloads(ON, self.sources(cards_loader=Mock(side_effect=OSError("disk")))), ([], []))
        self.assertEqual(
            finished_downloads(ON, self.sources(playing_provider=Mock(side_effect=ValueError("bad file")))),
            ([], []),
        )

    def test_no_downloads_folder_is_no_candidates(self) -> None:
        self.assertEqual(finished_downloads(ON, self.sources()), ([], []))


class PlayingItemTest(unittest.TestCase):
    NOW = 10_000.0
    TITLES = {"a": "Alpha", "b": "Bravo", "c": "Charlie"}

    def run_provider(
        self,
        status: WebPlayerStatus | None = None,
        state: LastPlaybackState | None = None,
        titles: dict[str, str] | None = None,
    ) -> set[str]:
        def load_status():
            if status is None:
                return WebPlayerStatus()
            return status

        return playing_item_ids(
            self.TITLES if titles is None else titles,
            status_loader=load_status,
            state_loader=lambda: state,
            clock=lambda: self.NOW,
        )

    def status(self, title: str = "", age: float = 1.0, playing: bool = True) -> WebPlayerStatus:
        return WebPlayerStatus(title=title, is_playing=playing, updated_at=self.NOW - age)

    def state(self, book_id: str = "b", title: str = "Bravo", age: float = 3600.0) -> LastPlaybackState:
        return LastPlaybackState(book_id=book_id, title=title, updated_at=self.NOW - age)

    def test_the_loaded_book_is_found_by_its_title(self) -> None:
        self.assertEqual(self.run_provider(self.status("Alpha"), state=None), {"a"})

    def test_a_paused_book_still_counts(self) -> None:
        self.assertEqual(self.run_provider(self.status("Alpha", playing=False)), {"a"})

    def test_titles_are_compared_without_case_or_extra_spaces(self) -> None:
        self.assertEqual(self.run_provider(self.status("  alpha  ")), {"a"})

    def test_two_copies_with_the_same_title_are_both_kept(self) -> None:
        titles = {"a": "Same", "b": "Same", "c": "Other"}

        self.assertEqual(self.run_provider(self.status("Same"), titles=titles), {"a", "b"})

    def test_the_id_in_the_last_playback_file_is_used_when_its_title_matches(self) -> None:
        # The book is not among the downloads checked, but its id is known from the file.
        found = self.run_provider(self.status("Delta"), self.state("d", "Delta"), titles={"a": "Alpha"})

        self.assertEqual(found, {"d"})

    def test_a_player_that_reports_nothing_loaded_protects_nothing_if_the_last_play_was_long_ago(self) -> None:
        self.assertEqual(self.run_provider(self.status(""), self.state(age=3600.0)), set())

    def test_a_book_played_in_the_last_minutes_counts_even_if_nothing_is_loaded(self) -> None:
        self.assertEqual(self.run_provider(self.status(""), self.state("b", age=60.0)), {"b"})

    def test_when_the_status_is_stale_the_book_played_last_is_assumed_to_be_playing(self) -> None:
        self.assertEqual(self.run_provider(self.status("Alpha", age=600.0), self.state("b", age=3600.0)), {"b"})

    def test_when_there_is_no_status_file_the_book_played_last_is_assumed_to_be_playing(self) -> None:
        self.assertEqual(self.run_provider(None, self.state("b", age=3600.0)), {"b"})

    def test_a_status_from_the_future_is_not_trusted(self) -> None:
        self.assertEqual(self.run_provider(self.status("", age=-600.0), self.state("b", age=3600.0)), {"b"})

    def test_nothing_known_at_all_protects_nothing(self) -> None:
        self.assertEqual(self.run_provider(None, None), set())

    def test_unreadable_state_files_are_the_same_as_unknown(self) -> None:
        provider = playing_item_ids(
            self.TITLES,
            status_loader=Mock(side_effect=ValueError("bad json")),
            state_loader=lambda: self.state("b", age=3600.0),
            clock=lambda: self.NOW,
        )

        self.assertEqual(provider, {"b"})


class PreviewTest(AutoCleanTestCase):
    def test_numbers_for_the_page(self) -> None:
        self.write_download("a", "Alpha", size=2000)
        self.write_download("b", "Bravo", size=3000)
        self.write_download("c", "Charlie", size=500)
        self.write_download("d", "Delta", size=500)
        self.progress.update({"a": finished(100.0), "b": finished(50.0), "c": finished(70.0), "d": unfinished()})
        self.cards = [self.card("c")]
        self.disk.free = 4 * GB

        result = preview(AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=5), self.sources())

        self.assertEqual(
            result["candidates"],
            [
                {"item_id": "b", "title": "Bravo", "size": self.folder_bytes("b"), "finished_at": 50.0},
                {"item_id": "a", "title": "Alpha", "size": self.folder_bytes("a"), "finished_at": 100.0},
            ],
        )
        self.assertEqual(result["protected"], [{"item_id": "c", "title": "Charlie", "reason": "An NFC card plays it"}])
        self.assertEqual(result["total_bytes"], self.folder_bytes("a") + self.folder_bytes("b"))
        self.assertEqual(result["free_bytes"], 4 * GB)
        self.assertEqual(result["min_free_bytes"], 5 * GB)
        self.assertIs(result["enabled"], True)
        self.assertEqual(
            sorted(result),
            ["candidates", "enabled", "free_bytes", "min_free_bytes", "protected", "total_bytes"],
        )

    def test_it_is_plain_data_the_page_can_send_as_json(self) -> None:
        self.write_download("a")
        self.progress["a"] = finished()

        self.assertEqual(json.loads(json.dumps(preview(OFF, self.sources())))["enabled"], False)

    def test_a_preview_removes_nothing(self) -> None:
        self.write_download("a")
        self.progress["a"] = finished()

        preview(ON, self.sources())

        self.assertTrue(self.exists("a"))
        self.assertEqual(self.disk.removed, [])

    def test_with_nothing_to_clean(self) -> None:
        result = preview(OFF, self.sources())

        self.assertEqual((result["candidates"], result["protected"], result["total_bytes"]), ([], [], 0))

    def test_an_unreadable_disk_reads_as_zero_free(self) -> None:
        result = preview(ON, self.sources(free_space=Mock(side_effect=OSError("gone"))))

        self.assertEqual(result["free_bytes"], 0)

    def test_the_setting_is_clamped_like_everywhere_else(self) -> None:
        self.assertEqual(preview(AppConfig(auto_clean_min_free_gb=7), self.sources())["min_free_bytes"], 3 * GB)


class CleanNowTest(AutoCleanTestCase):
    def setUp(self) -> None:
        super().setUp()
        for item_id, title, when in (("a", "Alpha", 100.0), ("b", "Bravo", 200.0)):
            self.write_download(item_id, title, size=2000)
            self.progress[item_id] = finished(when)
        self.write_download("half", "Half Way", size=2000)
        self.progress["half"] = unfinished()

    def test_it_removes_every_candidate_even_with_auto_clean_off(self) -> None:
        result = clean_now(OFF, sources=self.sources())

        self.assertEqual(result["removed"], ["Alpha", "Bravo"])
        self.assertFalse(self.exists("a") or self.exists("b"))
        self.assertTrue(self.exists("half"))

    def test_it_ignores_how_much_space_is_free(self) -> None:
        self.disk.free = 500 * GB

        self.assertEqual(clean_now(ON, sources=self.sources())["removed"], ["Alpha", "Bravo"])

    def test_it_reports_what_was_freed(self) -> None:
        expected = self.folder_bytes("a") + self.folder_bytes("b")

        result = clean_now(OFF, sources=self.sources())

        self.assertEqual(result, {"removed": ["Alpha", "Bravo"], "freed_bytes": expected})

    def test_kept_books_stay(self) -> None:
        self.cards = [self.card("a")]
        self.playing = {"b"}

        result = clean_now(ON, sources=self.sources())

        self.assertEqual(result, {"removed": [], "freed_bytes": 0})
        self.assertTrue(self.exists("a") and self.exists("b"))

    def test_a_remover_can_be_passed_in(self) -> None:
        remover = Mock()

        result = clean_now(ON, remover=remover, sources=self.sources())

        self.assertEqual([call.args[0] for call in remover.call_args_list], ["a", "b"])
        self.assertEqual(result["removed"], ["Alpha", "Bravo"])

    def test_a_book_that_started_playing_since_the_list_was_made_is_left(self) -> None:
        def remover(item_id: str) -> None:
            self.disk.remove(item_id)
            self.playing = {"b"}  # a kid picked the second book while the first was being removed

        result = clean_now(ON, remover=remover, sources=self.sources())

        self.assertEqual(result["removed"], ["Alpha"])
        self.assertTrue(self.exists("b"))

    def test_nothing_raises_when_the_downloads_folder_is_missing(self) -> None:
        local_media.remove_download("a")
        local_media.remove_download("b")
        local_media.remove_download("half")
        os.rmdir(local_media.downloads_root())

        self.assertEqual(clean_now(ON, sources=self.sources()), {"removed": [], "freed_bytes": 0})

    def test_nothing_raises_when_something_unexpected_goes_wrong(self) -> None:
        sources = self.sources(downloads_scanner=Mock(side_effect=RuntimeError("boom")))

        self.assertEqual(clean_now(ON, sources=sources), {"removed": [], "freed_bytes": 0})


class CleanNowRemoverFailureSizeTest(AutoCleanTestCase):
    def test_freed_bytes_count_only_what_was_removed(self) -> None:
        for item_id, title, when in (("a", "Alpha", 100.0), ("b", "Bravo", 200.0)):
            self.write_download(item_id, title, size=2000 + int(when))
            self.progress[item_id] = finished(when)
        expected = self.folder_bytes("b")

        def remover(item_id: str) -> None:
            if item_id == "a":
                raise OSError("read-only card")
            self.disk.remove(item_id)

        self.assertEqual(
            clean_now(ON, remover=remover, sources=self.sources()),
            {"removed": ["Bravo"], "freed_bytes": expected},
        )


class MakeRoomTest(AutoCleanTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recorded_sizes: dict[str, int] = {}

    def add_finished(self, item_id: str, title: str, when: float, frees: int = 2 * GB) -> None:
        self.write_download(item_id, title)
        self.recorded_sizes[item_id] = self.folder_bytes(item_id)  # measured now: the folder is gone after removal
        self.progress[item_id] = finished(when)
        self.disk.frees[item_id] = frees

    def test_it_does_nothing_when_auto_clean_is_off(self) -> None:
        self.add_finished("a", "Alpha", 100.0)
        self.disk.free = 1 * GB

        result = make_room(config=OFF, sources=self.sources())

        self.assertEqual(result, {"removed": [], "freed_bytes": 0, "enough": False})
        self.assertTrue(self.exists("a"))

    def test_off_still_says_whether_there_is_room(self) -> None:
        self.disk.free = 8 * GB

        self.assertEqual(make_room(config=OFF, sources=self.sources())["enough"], True)

    def test_it_does_nothing_and_reads_nothing_when_there_is_room(self) -> None:
        scanner = Mock(return_value={})
        self.disk.free = 3 * GB

        result = make_room(config=ON, sources=self.sources(downloads_scanner=scanner))

        self.assertEqual(result, {"removed": [], "freed_bytes": 0, "enough": True})
        scanner.assert_not_called()
        self.assertEqual(self.disk.calls, 1)

    def test_it_removes_the_oldest_first_and_stops_as_soon_as_there_is_enough(self) -> None:
        self.add_finished("new", "Newest", 300.0, frees=2 * GB)
        self.add_finished("old", "Oldest", 100.0, frees=1_500_000_000)
        self.add_finished("mid", "Middle", 200.0, frees=2 * GB)
        self.disk.free = 1 * GB

        result = make_room(config=ON, sources=self.sources())

        # 1 GB + 1.5 GB is still under the 3 GB target, 1 GB + 1.5 GB + 2 GB is over it.
        self.assertEqual(self.disk.removed, ["old", "mid"])
        self.assertEqual(result["removed"], ["Oldest", "Middle"])
        self.assertEqual(result["freed_bytes"], self.recorded_sizes["old"] + self.recorded_sizes["mid"])
        self.assertTrue(result["enough"])
        self.assertTrue(self.exists("new"))

    def test_one_book_is_enough_when_it_frees_enough(self) -> None:
        self.add_finished("old", "Oldest", 100.0, frees=5 * GB)
        self.add_finished("new", "Newest", 200.0, frees=5 * GB)
        self.disk.free = 1 * GB

        result = make_room(config=ON, sources=self.sources())

        self.assertEqual(result["removed"], ["Oldest"])
        self.assertTrue(self.exists("new"))

    def test_a_download_that_needs_more_raises_the_target_by_its_size_plus_a_reserve(self) -> None:
        self.add_finished("old", "Oldest", 100.0, frees=2 * GB)
        self.add_finished("new", "Newest", 200.0, frees=2 * GB)
        self.disk.free = 4 * GB  # fine for the 3 GB setting, not for a 5 GB book

        self.assertEqual(make_room(config=ON, sources=self.sources())["removed"], [])
        result = make_room(5 * GB, config=ON, sources=self.sources())

        self.assertEqual(target_free_bytes(ON, 5 * GB), 5 * GB + RESERVE_BYTES)
        self.assertEqual(result["removed"], ["Oldest", "Newest"])  # 4 + 2 = 6 GB is under 5 GB + 1 GiB
        self.assertTrue(result["enough"] is True)

    def test_the_target_is_never_below_the_setting(self) -> None:
        self.assertEqual(target_free_bytes(ON, 0), 3 * GB)
        self.assertEqual(target_free_bytes(ON, 10), 3 * GB)
        self.assertEqual(target_free_bytes(AppConfig(auto_clean_min_free_gb=2), 0), 2 * GB)
        self.assertEqual(target_free_bytes(AppConfig(auto_clean_min_free_gb=99), 0), 3 * GB)

    def test_kept_books_are_skipped_even_when_they_are_the_oldest(self) -> None:
        self.add_finished("card", "On a card", 100.0)
        self.add_finished("now", "Now", 150.0)
        self.add_finished("free", "Free to go", 200.0)
        self.cards = [self.card("card")]
        self.playing = {"now"}
        self.disk.free = 2 * GB

        result = make_room(config=ON, sources=self.sources())

        self.assertEqual(result["removed"], ["Free to go"])
        self.assertTrue(self.exists("card") and self.exists("now"))

    def test_it_says_there_is_not_enough_when_everything_left_is_kept(self) -> None:
        self.add_finished("card", "On a card", 100.0)
        self.add_finished("now", "Now", 150.0)
        self.cards = [self.card("card")]
        self.playing = {"now"}
        self.disk.free = 1 * GB

        result = make_room(config=ON, sources=self.sources())

        self.assertEqual(result, {"removed": [], "freed_bytes": 0, "enough": False})

    def test_it_says_there_is_not_enough_when_removing_everything_still_is_not_enough(self) -> None:
        self.add_finished("a", "Alpha", 100.0, frees=GB // 2)
        self.add_finished("b", "Bravo", 200.0, frees=GB // 2)
        self.disk.free = 1 * GB

        result = make_room(config=ON, sources=self.sources())

        self.assertEqual(result["removed"], ["Alpha", "Bravo"])
        self.assertFalse(result["enough"])

    def test_unfinished_books_are_never_touched(self) -> None:
        self.write_download("half", "Half")
        self.progress["half"] = unfinished()
        self.disk.free = 1 * GB

        self.assertEqual(make_room(config=ON, sources=self.sources())["removed"], [])
        self.assertTrue(self.exists("half"))

    def test_a_failing_remover_is_logged_and_the_next_book_is_tried(self) -> None:
        self.add_finished("a", "Alpha", 100.0)
        self.add_finished("b", "Bravo", 200.0, frees=5 * GB)
        self.disk.free = 1 * GB

        def remover(item_id: str) -> None:
            if item_id == "a":
                raise OSError("busy")
            self.disk.remove(item_id)

        with patch("builtins.print") as printed:
            result = make_room(config=ON, remover=remover, sources=self.sources())

        self.assertEqual(result["removed"], ["Bravo"])
        self.assertTrue(result["enough"])
        self.assertTrue(any("Alpha" in str(call) for call in printed.call_args_list))

    def test_a_remover_that_always_fails_reports_nothing_removed(self) -> None:
        self.add_finished("a", "Alpha", 100.0)
        self.disk.free = 1 * GB

        result = make_room(config=ON, remover=Mock(side_effect=OSError("busy")), sources=self.sources())

        self.assertEqual(result, {"removed": [], "freed_bytes": 0, "enough": False})

    def test_it_never_raises(self) -> None:
        self.write_download("x")  # no local record, so the server's list is read too
        self.disk.free = 1 * GB
        for broken in (
            {"free_space": Mock(side_effect=OSError("gone"))},
            {"downloads_scanner": Mock(side_effect=RuntimeError("boom"))},
            {"progress_loader": Mock(side_effect=RuntimeError("boom"))},
            {"books_loader": Mock(side_effect=RuntimeError("boom"))},
            {"playing_provider": Mock(side_effect=RuntimeError("boom"))},
            {"cards_loader": Mock(side_effect=RuntimeError("boom"))},
        ):
            with self.subTest(broken=next(iter(broken))):
                result = make_room(config=ON, sources=self.sources(**broken))

                self.assertEqual(result["removed"], [])
                self.assertFalse(result["enough"])

    def test_nothing_raises_when_the_downloads_folder_is_missing(self) -> None:
        self.disk.free = 1 * GB

        self.assertEqual(make_room(config=ON, sources=self.sources()), {"removed": [], "freed_bytes": 0, "enough": False})

    def test_the_real_remover_takes_only_the_download_folder(self) -> None:
        self.write_download("a", "Alpha")
        self.write_download("b", "Bravo")
        self.progress["a"] = finished(100.0)
        self.progress["b"] = finished(200.0)
        preloaded = self.media / "Bedtime" / "story.mp3"
        preloaded.parent.mkdir()
        preloaded.write_bytes(b"audio")
        self.disk.free = 1 * GB

        result = make_room(
            config=ON,
            sources=CleanSources(
                progress_loader=lambda: dict(self.progress),
                cards_loader=list,
                books_loader=lambda config: [],
                free_space=lambda: 1 * GB if self.exists("a") else 9 * GB,
                playing_provider=lambda titles: set(),
            ),
        )

        self.assertEqual(result["removed"], ["Alpha"])
        self.assertFalse(self.exists("a"))
        self.assertTrue(self.exists("b"))
        self.assertTrue(preloaded.exists())


class RealRemoverTest(AutoCleanTestCase):
    def test_it_removes_the_download_folder(self) -> None:
        self.write_download("a")

        remove_finished_download("a")

        self.assertFalse(self.exists("a"))

    def test_it_refuses_an_id_that_is_not_a_plain_item_id(self) -> None:
        outside = self.media / "Bedtime"
        outside.mkdir()
        (outside / "story.mp3").write_bytes(b"audio")

        for bad in ("../Bedtime", "..", "a/b", ""):
            with self.subTest(bad=bad), self.assertRaises(LocalMediaError):
                remove_finished_download(bad)

        self.assertTrue((outside / "story.mp3").exists())

    def test_it_raises_when_the_folder_survives_so_nothing_is_counted_as_freed(self) -> None:
        self.write_download("a")

        with patch("playbox.auto_clean.remove_download"):
            with self.assertRaises(OSError):
                remove_finished_download("a")

    def test_a_link_in_the_downloads_folder_is_never_followed(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "precious.txt").write_text("keep", encoding="utf-8")
        self.write_download("real")
        (local_media.downloads_root() / "linked").symlink_to(local_media.download_dir_for_item("real"), target_is_directory=True)
        (local_media.downloads_root() / "linked_out").symlink_to(elsewhere, target_is_directory=True)

        with self.assertRaises(OSError):
            remove_finished_download("linked")
        with self.assertRaises(OSError):
            remove_finished_download("linked_out")

        self.assertTrue((elsewhere / "precious.txt").exists())
        self.assertTrue(self.exists("real"))

    def test_sizes_of_missing_or_invalid_folders_are_zero(self) -> None:
        self.assertEqual(auto_clean.download_size("nothing"), 0)
        self.assertEqual(auto_clean.download_size("../escape"), 0)
        self.assertEqual(auto_clean.folder_size(self.root / "no" / "such" / "folder"), 0)


class ConfigFieldsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_raw(self, text: str) -> None:
        config_path().write_text(text, encoding="utf-8")

    def test_defaults(self) -> None:
        config = AppConfig()

        self.assertIs(config.auto_clean_enabled, False)
        self.assertEqual(config.auto_clean_min_free_gb, 3)
        self.assertEqual(DEFAULT_AUTO_CLEAN_MIN_FREE_GB, 3)
        self.assertEqual(AUTO_CLEAN_MIN_FREE_GB_CHOICES, (2, 3, 5, 10))

    def test_they_round_trip_through_the_config_file(self) -> None:
        save_config(AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=10))

        loaded = load_config()

        self.assertIs(loaded.auto_clean_enabled, True)
        self.assertEqual(loaded.auto_clean_min_free_gb, 10)
        stored = json.loads(config_path().read_text(encoding="utf-8"))
        self.assertEqual((stored["auto_clean_enabled"], stored["auto_clean_min_free_gb"]), (True, 10))

    def test_each_allowed_size_survives(self) -> None:
        for gigabytes in (2, 3, 5, 10):
            with self.subTest(gigabytes=gigabytes):
                save_config(AppConfig(auto_clean_min_free_gb=gigabytes))

                self.assertEqual(load_config().auto_clean_min_free_gb, gigabytes)

    def test_anything_else_falls_back_to_three(self) -> None:
        for value in (0, 1, 4, 7, 11, -5, 1_000_000, "abc", "", None, True, [], {}, 3.5 * 1e300):
            with self.subTest(value=value):
                self.assertEqual(valid_auto_clean_min_free_gb(value), 3)
                self.write_raw(json.dumps({"auto_clean_min_free_gb": value}))
                self.assertEqual(load_config().auto_clean_min_free_gb, 3)

    def test_text_and_whole_floats_are_accepted(self) -> None:
        self.assertEqual(valid_auto_clean_min_free_gb("5"), 5)
        self.assertEqual(valid_auto_clean_min_free_gb(10.0), 10)

    def test_infinity_in_the_file_does_not_break_loading(self) -> None:
        self.write_raw('{"auto_clean_min_free_gb": Infinity, "auto_clean_enabled": true}')

        loaded = load_config()

        self.assertEqual(loaded.auto_clean_min_free_gb, 3)
        self.assertIs(loaded.auto_clean_enabled, True)

    def test_an_older_file_without_the_fields_gets_the_defaults(self) -> None:
        self.write_raw(json.dumps({"server_url": "https://books.example.com", "token": "t"}))

        loaded = load_config()

        self.assertEqual((loaded.auto_clean_enabled, loaded.auto_clean_min_free_gb), (False, 3))
        self.assertEqual(loaded.server_url, "https://books.example.com")

    def test_saving_other_settings_keeps_them(self) -> None:
        save_config(AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=5))
        loaded = load_config()
        loaded.games_enabled = False
        save_config(loaded)

        again = load_config()

        self.assertEqual((again.auto_clean_enabled, again.auto_clean_min_free_gb, again.games_enabled), (True, 5, False))


class DownloadHookTest(AutoCleanTestCase):
    def make_manager(self, downloader, free_space, make_room_hook=None) -> DownloadManager:
        return DownloadManager(
            client_loader=lambda: Mock(),
            downloader=downloader,
            free_space=free_space,
            min_free_bytes=1_500_000_000,
            make_room=make_room_hook,
        )

    def test_a_queued_download_asks_for_room_before_the_space_check(self) -> None:
        order: list[str] = []

        def room() -> dict:
            order.append("room")
            return {"removed": [], "freed_bytes": 0, "enough": True}

        def free() -> int:
            order.append("free")
            return 10 * GB

        manager = self.make_manager(lambda *_a, **_k: order.append("download"), free, room)

        manager.enqueue("li_1")
        self.assertTrue(manager.wait_until_idle())

        self.assertEqual(order, ["room", "free", "download"])

    def test_a_download_that_would_have_been_refused_gets_its_chance(self) -> None:
        space = {"free": 500_000_000}
        downloader = Mock()

        def room() -> dict:
            space["free"] = 5 * GB  # auto-clean removed finished books
            return {"removed": ["Old Book"], "freed_bytes": 4_500_000_000, "enough": True}

        manager = self.make_manager(downloader, lambda: space["free"], room)

        manager.enqueue("li_1")
        self.assertTrue(manager.wait_until_idle())

        downloader.assert_called_once()
        self.assertEqual(manager.states(), {})

    def test_the_state_message_says_how_many_books_were_removed(self) -> None:
        messages: list[str] = []
        manager = self.make_manager(
            lambda *_a, **_k: messages.append(manager.states()["li_1"].message),
            lambda: 10 * GB,
            lambda: {"removed": ["One"], "freed_bytes": 1, "enough": True},
        )
        manager.enqueue("li_1")
        manager.wait_until_idle()

        manager = self.make_manager(
            lambda *_a, **_k: messages.append(manager.states()["li_2"].message),
            lambda: 10 * GB,
            lambda: {"removed": ["One", "Two"], "freed_bytes": 1, "enough": True},
        )
        manager.enqueue("li_2")
        manager.wait_until_idle()

        self.assertEqual(
            messages,
            ["Starting (removed 1 finished book to make room)", "Starting (removed 2 finished books to make room)"],
        )

    def test_nothing_removed_leaves_the_message_as_it_was(self) -> None:
        seen: list[tuple[str, str]] = []
        manager = self.make_manager(
            lambda *_a, **_k: seen.append((manager.states()["li_1"].state, manager.states()["li_1"].message)),
            lambda: 10 * GB,
            lambda: {"removed": [], "freed_bytes": 0, "enough": True},
        )

        manager.enqueue("li_1")
        manager.wait_until_idle()

        self.assertEqual(seen, [(STATE_DOWNLOADING, "Starting")])

    def test_the_existing_refusal_still_applies_when_making_room_did_not_help(self) -> None:
        downloader = Mock()
        manager = self.make_manager(
            downloader,
            lambda: 500_000_000,
            lambda: {"removed": [], "freed_bytes": 0, "enough": False},
        )

        manager.enqueue("li_1")
        manager.wait_until_idle()

        downloader.assert_not_called()
        self.assertEqual(manager.states()["li_1"].message, "Not enough free space on the player.")

    def test_a_failing_hook_does_not_stop_the_download(self) -> None:
        downloader = Mock()
        manager = self.make_manager(downloader, lambda: 10 * GB, Mock(side_effect=RuntimeError("boom")))

        manager.enqueue("li_1")
        self.assertTrue(manager.wait_until_idle())

        downloader.assert_called_once()
        self.assertEqual(manager.states(), {})

    def test_by_default_the_hook_is_auto_clean_judged_by_the_managers_own_free_space(self) -> None:
        free = lambda: 10 * GB  # noqa: E731
        manager = self.make_manager(Mock(), free)

        with patch("playbox.downloads.auto_clean.make_room", return_value={"removed": []}) as make:
            manager.enqueue("li_1")
            self.assertTrue(manager.wait_until_idle())

        make.assert_called_once()
        self.assertIs(make.call_args.kwargs["sources"].free_space, free)

    def test_with_auto_clean_on_a_full_card_makes_room_for_a_new_book(self) -> None:
        self.write_download("old", "Old Book")
        self.progress_file({"old": finished(100.0)})
        save_config(AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=3))
        downloader = Mock()
        manager = self.make_manager(downloader, lambda: 9 * GB if not self.exists("old") else 500_000_000)

        manager.enqueue("li_new")
        self.assertTrue(manager.wait_until_idle())

        downloader.assert_called_once()
        self.assertFalse(self.exists("old"))

    def test_with_auto_clean_off_a_full_card_is_still_refused_and_nothing_is_removed(self) -> None:
        self.write_download("old", "Old Book")
        self.progress_file({"old": finished(100.0)})
        downloader = Mock()
        manager = self.make_manager(downloader, lambda: 500_000_000)

        manager.enqueue("li_new")
        manager.wait_until_idle()

        downloader.assert_not_called()
        self.assertTrue(self.exists("old"))
        self.assertIn("free space", manager.states()["li_new"].message)

    def progress_file(self, items: dict[str, LocalProgress]) -> None:
        store = LocalProgressStore()
        for item_id, entry in items.items():
            store.save(item_id, entry.current_time, entry.duration, now=entry.updated_at)


class AutoCleanerTest(AutoCleanTestCase):
    def make_cleaner(self, config: AppConfig = ON, room_maker=None, **options) -> AutoCleaner:
        return AutoCleaner(
            config_loader=lambda: config,
            sources=self.sources(),
            room_maker=room_maker or Mock(return_value={"removed": [], "freed_bytes": 0, "enough": True}),
            **options,
        )

    def test_the_defaults_are_a_check_every_ten_minutes(self) -> None:
        self.assertEqual(CHECK_INTERVAL_SECONDS, 600.0)
        self.assertEqual(AutoCleaner().interval_seconds, 600.0)
        self.assertGreater(FIRST_CHECK_SECONDS, 0)
        self.assertIsInstance(auto_clean.AUTO_CLEANER, AutoCleaner)

    def test_a_check_with_auto_clean_off_reads_no_disk_at_all(self) -> None:
        cleaner = self.make_cleaner(OFF)

        self.assertIsNone(cleaner.run_once())

        self.assertEqual(self.disk.calls, 0)
        cleaner.room_maker.assert_not_called()

    def test_a_check_with_plenty_of_space_costs_one_disk_reading(self) -> None:
        self.disk.free = 8 * GB
        scanner = Mock(return_value={})
        cleaner = AutoCleaner(
            config_loader=lambda: ON,
            sources=self.sources(downloads_scanner=scanner),
            room_maker=Mock(),
        )

        self.assertIsNone(cleaner.run_once())

        self.assertEqual(self.disk.calls, 1)
        cleaner.room_maker.assert_not_called()
        scanner.assert_not_called()

    def test_a_check_with_low_space_asks_for_room(self) -> None:
        self.disk.free = 1 * GB
        answer = {"removed": ["Alpha"], "freed_bytes": 10, "enough": True}
        cleaner = self.make_cleaner(room_maker=Mock(return_value=answer))

        self.assertEqual(cleaner.run_once(), answer)

        cleaner.room_maker.assert_called_once_with(config=ON, sources=cleaner.sources)

    def test_a_check_really_removes_finished_books_when_space_is_low(self) -> None:
        self.write_download("a", "Alpha")
        self.progress["a"] = finished(100.0)
        self.disk.free = 1 * GB
        self.disk.frees["a"] = 5 * GB
        cleaner = AutoCleaner(config_loader=lambda: ON, sources=self.sources())

        result = cleaner.run_once()

        self.assertEqual(result["removed"], ["Alpha"])
        self.assertFalse(self.exists("a"))

    def test_the_setting_for_the_free_space_is_the_one_in_the_config(self) -> None:
        self.disk.free = 4 * GB
        low_for_five = AppConfig(auto_clean_enabled=True, auto_clean_min_free_gb=5)

        self.assertIsNone(self.make_cleaner(ON).run_once())
        cleaner = self.make_cleaner(low_for_five)
        cleaner.run_once()

        cleaner.room_maker.assert_called_once()

    def test_each_check_is_stamped_with_the_clock(self) -> None:
        times = iter([100.0, 700.0])
        cleaner = self.make_cleaner(OFF, clock=lambda: next(times))

        self.assertIsNone(cleaner.last_checked_at)
        cleaner.run_once()
        self.assertEqual(cleaner.last_checked_at, 100.0)
        cleaner.run_once()
        self.assertEqual(cleaner.last_checked_at, 700.0)

    def test_a_check_that_fails_is_logged_and_the_next_one_still_runs(self) -> None:
        loads = [RuntimeError("config broke"), OFF]

        def config_loader() -> AppConfig:
            value = loads.pop(0)
            if isinstance(value, Exception):
                raise value
            return value

        cleaner = AutoCleaner(config_loader=config_loader, sources=self.sources(), room_maker=Mock())

        self.assertIsNone(cleaner.run_once())
        self.assertIsNone(cleaner.run_once())
        self.assertEqual(loads, [])

    def test_a_failing_disk_or_room_maker_does_not_escape(self) -> None:
        self.disk.free = 1 * GB
        cleaner = self.make_cleaner(room_maker=Mock(side_effect=RuntimeError("boom")))
        self.assertIsNone(cleaner.run_once())

        broken = AutoCleaner(
            config_loader=lambda: ON,
            sources=self.sources(free_space=Mock(side_effect=OSError("gone"))),
            room_maker=Mock(),
        )
        self.assertIsNone(broken.run_once())

    def test_the_loop_waits_a_first_delay_and_then_the_interval(self) -> None:
        delays: list[float] = []
        answers = iter([False, False, True])  # two checks, then told to stop

        def wait(delay: float) -> bool:
            delays.append(delay)
            return next(answers)

        cleaner = self.make_cleaner(OFF, wait=wait, interval_seconds=600.0, first_check_seconds=45.0)
        checks: list[None] = []
        cleaner.run_once = lambda: checks.append(None)  # type: ignore[method-assign]

        cleaner.run_loop()

        self.assertEqual(delays, [45.0, 600.0, 600.0])
        self.assertEqual(len(checks), 2)

    def test_the_default_loop_uses_ten_minutes(self) -> None:
        delays: list[float] = []
        answers = iter([False, False, True])

        def wait(delay: float) -> bool:
            delays.append(delay)
            return next(answers)

        cleaner = AutoCleaner(wait=wait, config_loader=lambda: OFF, sources=self.sources())

        cleaner.run_loop()

        self.assertEqual(delays, [FIRST_CHECK_SECONDS, 600.0, 600.0])

    def test_the_thread_checks_repeatedly_and_stops(self) -> None:
        calls = threading.Semaphore(0)
        cleaner = AutoCleaner(
            interval_seconds=0.01,
            first_check_seconds=0.01,
            config_loader=lambda: self.count_and_return(calls),
            sources=self.sources(),
        )

        cleaner.start()
        for _ in range(3):
            self.assertTrue(calls.acquire(timeout=3))
        cleaner.stop()

        self.assertIsNone(cleaner._thread)

    def count_and_return(self, calls: threading.Semaphore) -> AppConfig:
        calls.release()
        return OFF

    def test_starting_twice_keeps_one_thread(self) -> None:
        cleaner = AutoCleaner(
            interval_seconds=60.0,
            first_check_seconds=60.0,
            config_loader=lambda: OFF,
            sources=self.sources(),
        )
        self.addCleanup(cleaner.stop)

        cleaner.start()
        first = cleaner._thread
        cleaner.start()

        self.assertIs(cleaner._thread, first)
        self.assertTrue(first.is_alive())
        self.assertTrue(first.daemon)

    def test_stop_ends_the_thread_without_waiting_for_the_interval(self) -> None:
        cleaner = AutoCleaner(
            interval_seconds=3600.0,
            first_check_seconds=3600.0,
            config_loader=lambda: OFF,
            sources=self.sources(),
        )
        cleaner.start()
        thread = cleaner._thread

        started = time.monotonic()
        cleaner.stop()

        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 2.0)

    def test_it_can_be_started_again_after_a_stop_and_stop_is_harmless_when_not_running(self) -> None:
        cleaner = AutoCleaner(
            interval_seconds=3600.0,
            first_check_seconds=3600.0,
            config_loader=lambda: OFF,
            sources=self.sources(),
        )
        cleaner.stop()

        cleaner.start()
        cleaner.stop()
        cleaner.start()
        self.addCleanup(cleaner.stop)

        self.assertTrue(cleaner._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
