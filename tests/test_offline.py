from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playbox import local_media
from playbox.downloads import (
    STATE_FAILED,
    DownloadManager,
)
from playbox.library_cache import cached_books_fetched_at, library_cache_path, save_cached_books
from playbox.api import AudiobookshelfError
from playbox.local_progress import (
    FINISHED_FRACTION,
    LocalProgress,
    LocalProgressClient,
    LocalProgressStore,
    ProgressSyncer,
    sync_local_progress,
)
from playbox.models import Book
from playbox.offline_library import (
    DownloadedItem,
    LocalItem,
    OfflineCatalog,
    compose_library,
    replace_menu_books,
    scan_downloads,
    scan_local_items,
    with_local_progress,
)
from playbox.player_state import LastPlaybackState
from playbox.rotary_ui import ApplianceMenu, Screen


class TempMediaTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        env = {
            "PLAYBOX_MEDIA_DIR": str(self.media),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def touch(self, relative: str) -> Path:
        path = self.media / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def write_download(self, item_id: str, title: str = "Book", author: str = "Me", duration: float = 100.0) -> None:
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True)
        (directory / "001.mp3").write_bytes(b"x")
        manifest = {
            "title": title,
            "author": author,
            "duration": duration,
            "tracks": [{"index": 1, "start_offset": 0, "duration": duration, "file": "001.mp3", "title": "t"}],
            "chapters": [{"index": 1, "title": "c", "start": 0, "end": duration}],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def book(book_id: str, title: str = "T", current_time: float = 0.0, progress: float = 0.0, duration: float = 1000.0) -> Book:
    return Book(book_id, title, "A", duration, "", current_time=current_time, progress=progress)


class LocalProgressTest(TempMediaTestCase):
    def test_remembers_where_listening_stopped(self) -> None:
        store = LocalProgressStore()

        store.save("local:Bedtime", 120.0, 600.0, now=50.0)

        loaded = LocalProgressStore().get("local:Bedtime")
        self.assertEqual(loaded, LocalProgress(120.0, 600.0, 50.0))
        self.assertAlmostEqual(loaded.progress, 0.2)

    def test_resume_time_starts_over_once_finished(self) -> None:
        store = LocalProgressStore()
        store.save("a", 100.0, 1000.0)
        store.save("b", 1000.0 * FINISHED_FRACTION, 1000.0)

        self.assertEqual(store.resume_time("a"), 100.0)
        self.assertEqual(store.resume_time("b"), 0.0)
        self.assertEqual(store.resume_time("unknown"), 0.0)

    def test_unknown_duration_never_counts_as_finished(self) -> None:
        self.assertFalse(LocalProgress(5000.0, 0.0, 1.0).finished)

    def test_forget_and_damaged_file(self) -> None:
        store = LocalProgressStore()
        store.save("a", 1.0, 10.0)
        store.forget("a")
        self.assertIsNone(store.get("a"))

        store.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(store.load(), {})
        store.path.write_text(json.dumps({"items": {"x": {"current_time": "bad"}}}), encoding="utf-8")
        self.assertEqual(store.load(), {})
        store.path.write_text(json.dumps({"items": None}), encoding="utf-8")
        self.assertEqual(store.load(), {})

    def test_only_the_most_recent_items_are_kept(self) -> None:
        store = LocalProgressStore()
        with patch("playbox.local_progress.MAX_REMEMBERED_ITEMS", 3):
            for index in range(5):
                store.save(f"item-{index}", 1.0, 10.0, now=float(index))

        self.assertEqual(set(store.load()), {"item-2", "item-3", "item-4"})

    def test_client_saves_locally_and_mirrors_to_the_server(self) -> None:
        store = LocalProgressStore()
        remote = Mock()
        client = LocalProgressClient(store, remote)

        client.update_progress("abs-1", 30.0, 300.0, session_id="ignored", time_listened=12.0)
        self.assertTrue(client.flush())

        self.assertEqual(store.get("abs-1").current_time, 30.0)
        remote.update_progress.assert_called_once_with("abs-1", 30.0, 300.0, time_listened=12.0)
        self.assertFalse(store.get("abs-1").unsynced)

    def test_client_keeps_working_when_the_server_cannot_be_reached(self) -> None:
        store = LocalProgressStore()
        remote = Mock()
        remote.update_progress.side_effect = OSError("no route to host")

        client = LocalProgressClient(store, remote)
        client.update_progress("abs-1", 45.0, 300.0)
        self.assertTrue(client.flush())

        self.assertEqual(store.get("abs-1").current_time, 45.0)
        self.assertTrue(store.get("abs-1").unsynced)

    def test_client_without_a_server_only_saves(self) -> None:
        store = LocalProgressStore()

        LocalProgressClient(store).update_progress("local:x", 9.0, 90.0)

        self.assertEqual(store.get("local:x").current_time, 9.0)


class ProgressSyncTest(TempMediaTestCase):
    def test_a_save_is_unsynced_until_the_server_has_it(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 10.0, 100.0, now=50.0)
        self.assertTrue(store.get("abs-1").unsynced)

        store.mark_synced("abs-1", 50.0)
        self.assertFalse(store.get("abs-1").unsynced)

        store.save("abs-1", 20.0, 100.0, now=60.0)
        self.assertTrue(store.get("abs-1").unsynced)
        self.assertEqual(store.get("abs-1").synced_at, 50.0)

    def test_marking_an_older_moment_never_undoes_a_newer_one(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 10.0, 100.0, now=50.0, synced=True)

        store.mark_synced("abs-1", 40.0)

        self.assertEqual(store.get("abs-1").synced_at, 50.0)
        store.mark_synced("missing", 1.0)  # unknown items are ignored

    def test_records_from_before_syncing_existed_count_as_unsent(self) -> None:
        store = LocalProgressStore()
        store.path.parent.mkdir(parents=True, exist_ok=True)
        store.path.write_text(json.dumps({"items": {"abs-1": {"current_time": 5, "duration": 50, "updated_at": 9}}}), encoding="utf-8")

        self.assertTrue(store.get("abs-1").unsynced)

    def test_unreadable_progress_file_is_treated_as_empty(self) -> None:
        store = LocalProgressStore()
        store.path.parent.mkdir(parents=True, exist_ok=True)
        store.path.write_bytes(b"\xff\xfe\x00 not text")

        self.assertEqual(store.load(), {})

    def test_the_place_is_saved_even_while_the_server_call_is_stuck(self) -> None:
        store = LocalProgressStore()
        release = threading.Event()
        calls: list[tuple] = []

        class SlowServer:
            def update_progress(self, item_id, current_time, duration, time_listened=0):
                calls.append((current_time, time_listened))
                release.wait(5)

        client = LocalProgressClient(store, SlowServer())
        client.update_progress("abs-1", 10.0, 100.0, time_listened=5.0)
        deadline = time.monotonic() + 2
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)

        started = time.monotonic()
        client.update_progress("abs-1", 20.0, 100.0, time_listened=5.0)
        client.update_progress("abs-1", 30.0, 100.0, time_listened=5.0)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(store.get("abs-1").current_time, 30.0)

        release.set()
        self.assertTrue(client.flush())
        # While the first call was stuck the later updates merged into one.
        self.assertEqual(calls, [(10.0, 5.0), (30.0, 10.0)])
        self.assertFalse(store.get("abs-1").unsynced)

    def test_a_failed_send_leaves_the_record_unsent(self) -> None:
        store = LocalProgressStore()
        remote = Mock()
        remote.update_progress.side_effect = AudiobookshelfError("Could not reach Audiobookshelf: down")
        client = LocalProgressClient(store, remote)

        client.update_progress("abs-1", 10.0, 100.0)
        self.assertTrue(client.flush())

        self.assertTrue(store.get("abs-1").unsynced)

    def test_sync_sends_what_the_server_has_not_seen(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 250.0, 500.0, now=100.0)
        store.save("abs-2", 10.0, 90.0, now=100.0, synced=True)
        store.save("local:Bedtime", 5.0, 50.0, now=100.0)
        store.save("nfc:0102", 5.0, 50.0, now=100.0)
        server = Mock()
        server.get_progress.return_value = {"lastUpdate": 50_000}  # the server's own record is older

        sent = sync_local_progress(server, store)

        self.assertEqual(sent, 1)
        server.update_progress.assert_called_once_with("abs-1", 250.0, 500.0)
        self.assertFalse(store.get("abs-1").unsynced)
        self.assertTrue(store.get("local:Bedtime").unsynced)  # never goes to the server

    def test_sync_keeps_the_servers_record_when_it_is_newer(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 250.0, 500.0, now=100.0)
        server = Mock()
        server.get_progress.return_value = {"lastUpdate": 200_000}  # listened elsewhere since

        sent = sync_local_progress(server, store)

        self.assertEqual(sent, 0)
        server.update_progress.assert_not_called()
        self.assertFalse(store.get("abs-1").unsynced)

    def test_sync_sends_when_the_server_has_nothing(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 250.0, 500.0, now=100.0)
        server = Mock()
        server.get_progress.return_value = None

        self.assertEqual(sync_local_progress(server, store), 1)

    def test_sync_gives_up_quietly_when_the_server_cannot_be_reached(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 250.0, 500.0, now=100.0)
        store.save("abs-2", 10.0, 90.0, now=100.0)
        server = Mock()
        server.get_progress.side_effect = AudiobookshelfError("Could not reach Audiobookshelf: down")

        sent = sync_local_progress(server, store)

        self.assertEqual(sent, 0)
        self.assertEqual(server.get_progress.call_count, 1)  # no point trying the rest
        self.assertTrue(store.get("abs-1").unsynced)
        self.assertTrue(store.get("abs-2").unsynced)

    def test_listening_done_offline_survives_reconnecting(self) -> None:
        # The reviewer's scenario: listen offline, get Wi-Fi back, the library refreshes.
        store = LocalProgressStore()
        store.save("abs-1", 2400.0, 4000.0, now=100.0)
        downloads = {"abs-1": DownloadedItem("abs-1", "The Wild Robot", "Peter Brown", 4000.0)}
        refreshed_list = [book("abs-1", current_time=10.0, progress=0.0025, duration=4000.0)]
        list_fetched_at = 200.0  # after the listening, but the server never heard about it

        before = compose_library(refreshed_list, True, [], downloads, store.load(), list_fetched_at)
        self.assertEqual(before[0].current_time, 2400.0)

        server = Mock()
        server.get_progress.return_value = {"lastUpdate": 50_000}
        sync_local_progress(server, store)
        after_next_refresh = [book("abs-1", current_time=2400.0, progress=0.6, duration=4000.0)]
        after = compose_library(after_next_refresh, True, [], downloads, store.load(), 300.0)

        self.assertEqual(after[0].current_time, 2400.0)  # now the server's own figure agrees

    def test_a_record_the_server_has_still_loses_to_a_newer_list(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 100.0, 4000.0, now=100.0, synced=True)
        downloads = {"abs-1": DownloadedItem("abs-1", "The Wild Robot", "Peter Brown", 4000.0)}
        listened_elsewhere = [book("abs-1", current_time=3000.0, progress=0.75, duration=4000.0)]

        books = compose_library(listened_elsewhere, True, [], downloads, store.load(), 500.0)

        self.assertEqual(books[0].current_time, 3000.0)


class ProgressSyncerTest(TempMediaTestCase):
    def unsynced(self) -> dict[str, LocalProgress]:
        return {"abs-1": LocalProgress(10.0, 100.0, updated_at=5.0)}

    def test_syncs_in_the_background_once_online(self) -> None:
        store = LocalProgressStore()
        store.save("abs-1", 10.0, 100.0, now=5.0)
        server = Mock()
        server.get_progress.return_value = None
        syncer = ProgressSyncer(store, lambda: server, interval_seconds=30.0)

        self.assertTrue(syncer.maybe_sync(0.0, True, store.load()))
        self.assertTrue(syncer.wait())

        server.update_progress.assert_called_once()
        self.assertFalse(store.get("abs-1").unsynced)

    def test_does_nothing_while_offline_or_when_everything_is_sent(self) -> None:
        syncer = ProgressSyncer(LocalProgressStore(), lambda: Mock())

        self.assertFalse(syncer.maybe_sync(0.0, False, self.unsynced()))
        self.assertFalse(syncer.maybe_sync(0.0, True, {"abs-1": LocalProgress(1.0, 10.0, 5.0, synced_at=5.0)}))
        self.assertFalse(syncer.maybe_sync(0.0, True, {"local:x": LocalProgress(1.0, 10.0, 5.0)}))
        self.assertFalse(syncer.maybe_sync(0.0, True, {}))

    def test_tries_again_only_after_the_interval(self) -> None:
        server = Mock()
        server.get_progress.side_effect = AudiobookshelfError("Could not reach Audiobookshelf: down")
        store = LocalProgressStore()
        store.save("abs-1", 10.0, 100.0, now=5.0)
        syncer = ProgressSyncer(store, lambda: server, interval_seconds=30.0)

        self.assertTrue(syncer.maybe_sync(0.0, True, store.load()))
        syncer.wait()
        self.assertFalse(syncer.maybe_sync(10.0, True, store.load()))
        self.assertTrue(syncer.maybe_sync(31.0, True, store.load()))
        syncer.wait()

    def test_a_client_that_cannot_be_created_does_not_wedge_the_syncer(self) -> None:
        def broken_loader():
            raise AudiobookshelfError("Audiobookshelf is not set up.")

        syncer = ProgressSyncer(LocalProgressStore(), broken_loader, interval_seconds=0.0)

        self.assertTrue(syncer.maybe_sync(0.0, True, self.unsynced()))
        self.assertTrue(syncer.wait())
        self.assertTrue(syncer.maybe_sync(1.0, True, self.unsynced()))
        syncer.wait()


class ScanTest(TempMediaTestCase):
    def test_folders_of_audio_and_loose_files_become_items(self) -> None:
        self.touch("song.mp3")
        self.touch("Bedtime/02.mp3")
        self.touch("Bedtime/01.mp3")
        self.touch("Series/Book One/a.mp3")
        self.touch("Series/notes.txt")
        self.touch("empty/readme.txt")
        self.touch(".hidden.mp3")
        self.touch(".abs-downloads/123/001.mp3")

        items = scan_local_items()

        self.assertEqual(
            sorted((item.id, item.title) for item in items),
            [
                ("local:Bedtime", "Bedtime"),
                ("local:Series/Book One", "Book One"),
                ("local:song.mp3", "song"),
            ],
        )

    def test_missing_media_folder_has_no_items(self) -> None:
        self.assertEqual(scan_local_items(self.root / "nowhere"), [])

    def test_downloads_are_found_by_their_manifests(self) -> None:
        self.write_download("li_1", title="The Wild Robot", author="Peter Brown", duration=300.0)
        broken = local_media.download_dir_for_item("li_2")
        broken.mkdir(parents=True)
        (broken / "manifest.json").write_text("{}", encoding="utf-8")

        downloads = scan_downloads()

        self.assertEqual(downloads, {"li_1": DownloadedItem("li_1", "The Wild Robot", "Peter Brown", 300.0)})

    def test_catalog_rescans_only_when_due(self) -> None:
        catalog = OfflineCatalog(refresh_seconds=10.0)
        self.assertTrue(catalog.refresh(0.0))
        self.touch("song.mp3")

        self.assertFalse(catalog.refresh(5.0))
        self.assertEqual(catalog.local_items, [])
        self.assertTrue(catalog.refresh(10.0))
        self.assertEqual([item.id for item in catalog.local_items], ["local:song.mp3"])
        self.assertTrue(catalog.refresh(11.0, force=True))


class ComposeLibraryTest(unittest.TestCase):
    local = [LocalItem("local:Bedtime", "Bedtime")]
    downloads = {"abs-1": DownloadedItem("abs-1", "Stored Book", "Author", 500.0)}

    def ids(self, books: list[Book]) -> list[str]:
        return [item.id for item in books]

    def test_online_offers_everything(self) -> None:
        remote = [book("abs-1"), book("abs-2"), book("podcast:daily")]

        books = compose_library(remote, True, self.local, self.downloads, {}, 0.0)

        self.assertEqual(self.ids(books), ["abs-1", "abs-2", "podcast:daily", "local:Bedtime"])

    def test_offline_offers_only_what_is_stored(self) -> None:
        remote = [book("abs-1"), book("abs-2"), book("podcast:daily")]

        books = compose_library(remote, False, self.local, self.downloads, {}, 0.0)

        self.assertEqual(self.ids(books), ["abs-1", "local:Bedtime"])

    def test_stored_book_missing_from_the_server_list_is_still_offered(self) -> None:
        books = compose_library([], False, [], self.downloads, {}, 0.0)

        self.assertEqual(books, [Book("abs-1", "Stored Book", "Author", 500.0, "")])
        online = compose_library([book("abs-9")], True, [], self.downloads, {}, 0.0)
        self.assertEqual(self.ids(online), ["abs-9", "abs-1"])

    def test_nothing_stored_and_offline_means_an_empty_library(self) -> None:
        self.assertEqual(compose_library([book("abs-1")], False, [], {}, {}, 0.0), [])

    def test_local_progress_newer_than_the_server_list_wins(self) -> None:
        progress = {"abs-1": LocalProgress(250.0, 500.0, updated_at=100.0)}

        books = compose_library([book("abs-1", current_time=10.0, progress=0.01)], False, [], self.downloads, progress, 50.0)

        self.assertEqual((books[0].current_time, books[0].progress), (250.0, 0.5))

    def test_server_list_newer_than_local_progress_wins(self) -> None:
        progress = {"abs-1": LocalProgress(250.0, 500.0, updated_at=100.0, synced_at=100.0)}

        books = compose_library([book("abs-1", current_time=400.0, progress=0.4)], True, [], self.downloads, progress, 200.0)

        self.assertEqual(books[0].current_time, 400.0)

    def test_preloaded_items_show_their_saved_place(self) -> None:
        progress = {"local:Bedtime": LocalProgress(90.0, 300.0, updated_at=5.0)}

        (item,) = compose_library([], False, self.local, {}, progress, 0.0)

        self.assertEqual((item.title, item.current_time, item.duration), ("Bedtime", 90.0, 300.0))
        self.assertTrue(item.has_play_history)

    def test_finished_items_offer_a_fresh_start(self) -> None:
        local = LocalProgress(299.0, 300.0, updated_at=5.0)
        result = with_local_progress(book("abs-1"), local, 0.0)

        self.assertEqual((result.current_time, result.progress), (0.0, 1.0))
        self.assertFalse(result.has_play_history)

    def test_progress_older_than_the_list_is_ignored(self) -> None:
        original = book("abs-1", current_time=7.0)

        self.assertIs(with_local_progress(original, LocalProgress(1.0, 10.0, 5.0, synced_at=5.0), 9.0), original)
        self.assertIs(with_local_progress(original, None, 9.0), original)


class ReplaceMenuBooksTest(unittest.TestCase):
    def test_selection_follows_the_book_when_the_list_changes(self) -> None:
        menu = ApplianceMenu([book("a", "A"), book("b", "B"), book("c", "C")])
        menu.book_index = 1

        changed = replace_menu_books(menu, [book("z", "Z"), book("a", "A"), book("b", "B")])

        self.assertTrue(changed)
        self.assertEqual(menu.books[menu.book_index].id, "b")

    def test_same_list_is_left_alone(self) -> None:
        books = [book("a")]
        menu = ApplianceMenu(list(books))

        self.assertFalse(replace_menu_books(menu, list(books)))

    def test_selection_stays_in_range_when_its_book_disappears(self) -> None:
        menu = ApplianceMenu([book("a"), book("b"), book("c")])
        menu.book_index = 2

        replace_menu_books(menu, [book("a")])

        self.assertEqual(menu.book_index, 0)

    def test_an_empty_list_does_not_wipe_the_resume_prompt(self) -> None:
        # Cold boot: Wi-Fi is not up yet and nothing is stored, so the first rebuilt list is empty.
        menu = ApplianceMenu([book("a")])
        menu.set_startup_resume(LastPlaybackState("a", "The Wild Robot", 120.0))
        self.assertEqual(menu.screen, Screen.STARTUP_RESUME)

        replace_menu_books(menu, [])

        self.assertEqual(menu.screen, Screen.STARTUP_RESUME)
        replace_menu_books(menu, [book("a")])
        self.assertEqual(menu.screen, Screen.STARTUP_RESUME)

    def test_an_empty_list_does_not_throw_the_listener_out_of_the_playing_screen(self) -> None:
        menu = ApplianceMenu([book("a")])
        menu.screen = Screen.PLAYING

        replace_menu_books(menu, [])

        self.assertEqual(menu.screen, Screen.PLAYING)

    def test_menus_stay_open_when_the_list_is_rebuilt_empty(self) -> None:
        for screen in (Screen.BLUETOOTH, Screen.BLUETOOTH_DEVICES, Screen.POWER_CONFIRM, Screen.SLEEP_CONFIRM):
            menu = ApplianceMenu([book("a")])
            menu.screen = screen
            replace_menu_books(menu, [])
            self.assertEqual(menu.screen, screen, screen)

    def test_a_choice_about_a_book_that_vanished_goes_back_to_the_library(self) -> None:
        menu = ApplianceMenu([book("a")])
        menu.screen = Screen.RESUME_CHOICE

        replace_menu_books(menu, [])

        self.assertEqual(menu.screen, Screen.LIBRARY)

    def test_emptying_the_list_works(self) -> None:
        menu = ApplianceMenu([book("a")])

        self.assertTrue(replace_menu_books(menu, []))
        self.assertEqual(menu.books, [])


class LibraryCacheFreshnessTest(TempMediaTestCase):
    def test_reports_when_the_cache_was_last_written(self) -> None:
        self.assertEqual(cached_books_fetched_at(), 0.0)
        from playbox.config import AppConfig

        before = time.time()
        save_cached_books(AppConfig(server_url="http://x", token="t"), [book("abs-1")])

        self.assertGreaterEqual(cached_books_fetched_at(), before - 2)
        self.assertTrue(library_cache_path().exists())


class StoredSessionTest(TempMediaTestCase):
    def test_library_session_plays_a_folder_in_name_order(self) -> None:
        self.touch("Bedtime/02.mp3")
        self.touch("Bedtime/01.mp3")

        with patch.object(local_media, "probe_duration", return_value=10.0):
            session = local_media.library_session("local:Bedtime")

        self.assertEqual((session.id, session.library_item_id, session.title), ("local:Bedtime", "local:Bedtime", "Bedtime"))
        self.assertEqual([track.title for track in session.tracks], ["01", "02"])
        self.assertEqual(session.duration, 20.0)

    def test_library_session_rejects_other_ids_and_escapes(self) -> None:
        with self.assertRaises(local_media.LocalMediaError):
            local_media.library_session("abs-1")
        with self.assertRaises(local_media.LocalMediaError):
            local_media.library_session("local:../secret")
        with self.assertRaises(local_media.LocalMediaError):
            local_media.library_session("local:missing")

    def test_card_sessions_share_progress_with_the_library_entry(self) -> None:
        self.touch("Bedtime/01.mp3")

        with patch.object(local_media, "probe_duration", return_value=10.0):
            session = local_media.preloaded_session("0102", "Story time", "Bedtime")

        self.assertEqual(session.id, "nfc:0102")
        self.assertEqual(session.library_item_id, "local:Bedtime")
        self.assertEqual(session.title, "Story time")

    def test_folder_names_with_dots_keep_their_whole_name(self) -> None:
        self.touch("Vol. 2/01.mp3")

        with patch.object(local_media, "probe_duration", return_value=1.0):
            session = local_media.library_session("local:Vol. 2")

        self.assertEqual(session.title, "Vol. 2")

    def test_free_bytes_looks_at_the_nearest_existing_folder(self) -> None:
        self.assertGreater(local_media.free_bytes(self.root / "not" / "yet" / "created"), 0)

    def test_owned_directories_are_created_with_their_parents(self) -> None:
        target = self.media / ".abs-downloads" / "li_1"
        owned: list[Path] = []

        with patch.object(local_media, "apply_configured_owner", side_effect=owned.append):
            local_media.make_owned_directory(target)

        self.assertTrue(target.is_dir())
        self.assertEqual(owned, [self.media / ".abs-downloads", target])

    def test_remove_download_deletes_the_folder(self) -> None:
        self.write_download("li_1")

        local_media.remove_download("li_1")

        self.assertIsNone(local_media.cached_download_session("li_1"))


class DurationCacheTest(TempMediaTestCase):
    def test_a_measured_length_is_remembered_until_the_file_changes(self) -> None:
        path = self.touch("a.mp3")
        with patch.object(local_media, "measure_duration", return_value=125.5) as measure:
            first = local_media.probe_duration(path)
            second = local_media.probe_duration(path)

        self.assertEqual((first, second), (125.5, 125.5))
        measure.assert_called_once()

        path.write_bytes(b"a different, longer file")
        with patch.object(local_media, "measure_duration", return_value=200.0) as measure:
            self.assertEqual(local_media.probe_duration(path), 200.0)
        measure.assert_called_once()

    def test_a_failed_measurement_is_not_remembered(self) -> None:
        path = self.touch("a.mp3")
        with patch.object(local_media, "measure_duration", return_value=0.0):
            self.assertEqual(local_media.probe_duration(path), 0.0)
        with patch.object(local_media, "measure_duration", return_value=30.0) as measure:
            self.assertEqual(local_media.probe_duration(path), 30.0)
        measure.assert_called_once()

    def test_the_cache_is_bounded(self) -> None:
        with patch.object(local_media, "MAX_CACHED_DURATIONS", 3):
            for index in range(6):
                local_media.remember_duration(self.touch(f"{index}.mp3"), float(index + 1))

        self.assertEqual(len(local_media.read_duration_cache()), 3)

    def test_damaged_cache_file_is_ignored(self) -> None:
        local_media.duration_cache_path().parent.mkdir(parents=True, exist_ok=True)
        local_media.duration_cache_path().write_text("{broken", encoding="utf-8")
        path = self.touch("a.mp3")

        with patch.object(local_media, "measure_duration", return_value=9.0):
            self.assertEqual(local_media.probe_duration(path), 9.0)

    def test_a_duration_cache_full_of_garbage_bytes_is_ignored(self) -> None:
        local_media.duration_cache_path().parent.mkdir(parents=True, exist_ok=True)
        local_media.duration_cache_path().write_bytes(b"\xff\xfe\x00")

        self.assertEqual(local_media.read_duration_cache(), {})

    def test_missing_files_are_never_cached(self) -> None:
        local_media.remember_duration(self.media / "nope.mp3", 10.0)

        self.assertEqual(local_media.read_duration_cache(), {})


class FakeResponse:
    def __init__(self, content: bytes = b"audio", content_length: int | None = None) -> None:
        import io

        self.body = io.BytesIO(content)
        lengths = {} if content_length is None else {"Content-Length": str(content_length)}
        self.headers = Mock(get_content_type=lambda: "audio/mpeg", get=lambda name, default=None: lengths.get(name, default))

    def read(self, size: int = -1) -> bytes:
        return self.body.read(size)

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_exc) -> None:
        return None


class DownloadProgressTest(TempMediaTestCase):
    def test_progress_is_reported_per_file_and_ownership_applied(self) -> None:
        remote = local_media.PlaybackSession(
            id="s",
            library_item_id="li_1",
            title="Two Parter",
            author="Me",
            duration=20.0,
            current_time=0.0,
            cover_url="",
            tracks=[
                local_media.AudioTrack(1, 0.0, 10.0, "http://x/1", "One"),
                local_media.AudioTrack(2, 10.0, 10.0, "http://x/2", "Two"),
            ],
            chapters=[local_media.Chapter(1, "c", 0.0, 20.0)],
        )
        client = Mock()
        client.start_playback.return_value = remote
        client.authenticated_media_url.side_effect = lambda url: url
        progress: list[tuple[int, int]] = []
        owned: list[Path] = []

        with (
            patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: FakeResponse()),
            patch.object(local_media, "apply_configured_owner", side_effect=owned.append),
        ):
            session = local_media.download_abs_item(client, "li_1", on_progress=lambda done, total: progress.append((done, total)))

        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(session.title, "Two Parter")
        names = {path.name for path in owned}
        self.assertTrue({"001.mp3", "002.mp3", "manifest.json", "li_1"} <= names)


def two_file_session():
    return local_media.PlaybackSession(
        id="s",
        library_item_id="li_1",
        title="Two Parter",
        author="Me",
        duration=20.0,
        current_time=0.0,
        cover_url="",
        tracks=[
            local_media.AudioTrack(1, 0.0, 10.0, "http://x/1", "One"),
            local_media.AudioTrack(2, 10.0, 10.0, "http://x/2", "Two"),
        ],
        chapters=[local_media.Chapter(1, "c", 0.0, 20.0)],
    )


class DownloadSafetyTest(TempMediaTestCase):
    def make_client(self) -> Mock:
        client = Mock()
        client.start_playback.return_value = two_file_session()
        client.authenticated_media_url.side_effect = lambda url: url
        return client

    def test_a_file_cut_short_is_a_failed_download(self) -> None:
        responses = [FakeResponse(b"audio", content_length=5), FakeResponse(b"aud", content_length=5)]

        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: responses.pop(0)):
            with self.assertRaisesRegex(local_media.LocalMediaError, "cut short"):
                local_media.download_abs_item(self.make_client(), "li_1")

        self.assertFalse(local_media.download_dir_for_item("li_1").exists())
        self.assertIsNone(local_media.cached_download_session("li_1"))

    def test_files_of_the_promised_length_are_accepted(self) -> None:
        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: FakeResponse(b"audio", content_length=5)):
            session = local_media.download_abs_item(self.make_client(), "li_1")

        self.assertEqual(session.title, "Two Parter")

    def test_a_server_that_does_not_say_how_long_a_file_is_still_works(self) -> None:
        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: FakeResponse(b"audio")):
            self.assertEqual(local_media.download_abs_item(self.make_client(), "li_1").title, "Two Parter")

    def test_a_second_process_cannot_download_the_same_book_at_once(self) -> None:
        with local_media.download_lock("li_1"):
            with self.assertRaisesRegex(local_media.LocalMediaError, "already being downloaded"):
                local_media.download_abs_item(self.make_client(), "li_1")

        # Once the first finishes (or fails) the lock is free again.
        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: FakeResponse()):
            local_media.download_abs_item(self.make_client(), "li_1")

    def finish_book_elsewhere(self, item_id: str, title: str = "Done Elsewhere") -> None:
        """What the setup page's download leaves behind when it finishes: the files and the manifest."""
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "001.mp3").write_bytes(b"x")
        (directory / "manifest.json").write_text(
            json.dumps(
                {
                    "title": title,
                    "author": "",
                    "duration": 10.0,
                    "tracks": [{"index": 1, "start_offset": 0, "duration": 10.0, "file": "001.mp3", "title": "t"}],
                    "chapters": [{"index": 1, "title": "c", "start": 0, "end": 10.0}],
                }
            ),
            encoding="utf-8",
        )

    def test_a_busy_download_is_told_apart_from_other_failures(self) -> None:
        self.assertTrue(issubclass(local_media.DownloadBusyError, local_media.LocalMediaError))
        with local_media.download_lock("li_1"):
            with self.assertRaises(local_media.DownloadBusyError):
                local_media.download_abs_item(self.make_client(), "li_1")

    def test_a_tap_waits_for_the_download_in_progress_and_uses_the_finished_book(self) -> None:
        client = self.make_client()
        other_download = local_media.download_lock("li_1")
        other_download.__enter__()  # the setup page is downloading the book
        waits = []

        def sleep(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 3:  # ...and finishes a little later
                self.finish_book_elsewhere("li_1")
                other_download.__exit__(None, None, None)

        session = local_media.retry_while_busy(lambda: local_media.download_abs_item(client, "li_1"), max_wait=600, poll=2, clock=lambda: 0.0, sleep=sleep)

        self.assertEqual(session.title, "Done Elsewhere")
        self.assertEqual(waits, [2, 2, 2])
        client.start_playback.assert_not_called()  # it was not downloaded a second time

    def test_a_tap_downloads_the_book_itself_when_the_other_download_failed(self) -> None:
        client = self.make_client()
        other_download = local_media.download_lock("li_1")
        other_download.__enter__()

        def sleep(_seconds: float) -> None:
            other_download.__exit__(None, None, None)  # it failed and let go, leaving nothing stored

        with patch.object(local_media, "urlopen", side_effect=lambda *_a, **_k: FakeResponse()):
            session = local_media.retry_while_busy(lambda: local_media.download_abs_item(client, "li_1"), max_wait=600, poll=2, clock=lambda: 0.0, sleep=sleep)

        self.assertEqual(session.title, "Two Parter")
        client.start_playback.assert_called_once()

    def test_waiting_for_a_download_has_a_limit(self) -> None:
        now = [0.0]
        sleeps = []

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        with local_media.download_lock("li_1"):
            with self.assertRaises(local_media.DownloadBusyError):
                local_media.retry_while_busy(lambda: local_media.download_abs_item(self.make_client(), "li_1"), max_wait=10, poll=2, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(sum(sleeps), 10)
        self.assertEqual(local_media.DOWNLOAD_WAIT_SECONDS, 30 * 60)

    def test_any_other_failure_is_not_waited_for(self) -> None:
        sleeps = []

        def attempt() -> None:
            raise local_media.LocalMediaError("Download failed: no space")

        with self.assertRaisesRegex(local_media.LocalMediaError, "no space"):
            local_media.retry_while_busy(attempt, sleep=sleeps.append)
        self.assertEqual(sleeps, [])

    def test_a_book_finished_while_waiting_for_the_lock_is_not_downloaded_again(self) -> None:
        client = self.make_client()
        real_lock = local_media.download_lock

        from contextlib import contextmanager

        @contextmanager
        def lock_after_another_process_finished(item_id):
            with real_lock(item_id):
                directory = local_media.download_dir_for_item(item_id)
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "001.mp3").write_bytes(b"x")
                (directory / "manifest.json").write_text(
                    json.dumps(
                        {
                            "title": "Done Elsewhere",
                            "author": "",
                            "duration": 10.0,
                            "tracks": [{"index": 1, "start_offset": 0, "duration": 10.0, "file": "001.mp3", "title": "t"}],
                            "chapters": [{"index": 1, "title": "c", "start": 0, "end": 10.0}],
                        }
                    ),
                    encoding="utf-8",
                )
                yield

        with patch.object(local_media, "download_lock", lock_after_another_process_finished):
            session = local_media.download_abs_item(client, "li_1")

        self.assertEqual(session.title, "Done Elsewhere")
        client.start_playback.assert_not_called()

    def test_ids_that_cannot_be_folder_names_simply_have_no_download(self) -> None:
        self.assertIsNone(local_media.cached_download_session("../escape"))
        self.assertIsNone(local_media.cached_download_session("has space"))
        self.assertIsNone(local_media.cached_download_session(""))


class DownloadManagerTest(TempMediaTestCase):
    def make_manager(self, downloader, free: int = 10_000_000_000) -> DownloadManager:
        return DownloadManager(
            client_loader=lambda: Mock(),
            downloader=downloader,
            free_space=lambda: free,
            min_free_bytes=1_000_000_000,
        )

    def test_download_runs_in_the_background_and_reports_progress(self) -> None:
        gate = threading.Event()
        seen: list[str] = []

        def downloader(_client, item_id, on_progress):
            on_progress(1, 3)
            seen.append(manager.states()[item_id].message)
            gate.wait(2)

        manager = self.make_manager(downloader)

        self.assertTrue(manager.enqueue("li_1"))
        deadline = time.monotonic() + 2
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(manager.active())
        self.assertEqual(seen, ["File 1 of 3"])
        gate.set()
        self.assertTrue(manager.wait_until_idle())
        self.assertEqual(manager.states(), {})

    def test_a_book_already_queued_is_not_queued_twice(self) -> None:
        gate = threading.Event()
        manager = self.make_manager(lambda *_a, **_k: gate.wait(2))

        self.assertTrue(manager.enqueue("li_1"))
        self.assertFalse(manager.enqueue("li_1"))
        gate.set()
        manager.wait_until_idle()

    def test_a_book_already_on_the_player_is_not_downloaded_again(self) -> None:
        self.write_download("li_1")
        downloader = Mock()
        manager = self.make_manager(downloader)

        self.assertFalse(manager.enqueue("li_1"))
        downloader.assert_not_called()

    def test_books_download_one_after_another(self) -> None:
        order: list[str] = []
        manager = self.make_manager(lambda _client, item_id, on_progress: order.append(item_id))

        manager.enqueue("li_1")
        manager.enqueue("li_2")
        manager.wait_until_idle()

        self.assertEqual(order, ["li_1", "li_2"])

    def test_failure_is_kept_so_the_page_can_say_why(self) -> None:
        def downloader(*_args, **_kwargs):
            raise local_media.LocalMediaError("Download failed: boom")

        manager = self.make_manager(downloader)
        manager.enqueue("li_1")
        manager.wait_until_idle()

        state = manager.states()["li_1"]
        self.assertEqual((state.state, state.message), (STATE_FAILED, "Download failed: boom"))
        self.assertFalse(manager.active())
        self.assertTrue(manager.enqueue("li_1"))  # retry is allowed
        manager.wait_until_idle()

    def test_unexpected_errors_do_not_escape(self) -> None:
        manager = self.make_manager(Mock(side_effect=ZeroDivisionError("bug")))

        manager.enqueue("li_1")
        manager.wait_until_idle()

        self.assertEqual(manager.states()["li_1"].state, STATE_FAILED)

    def test_refuses_when_the_card_is_nearly_full(self) -> None:
        downloader = Mock()
        manager = self.make_manager(downloader, free=500_000_000)

        manager.enqueue("li_1")
        manager.wait_until_idle()

        downloader.assert_not_called()
        self.assertIn("free space", manager.states()["li_1"].message)

    def test_worker_survives_to_handle_later_requests(self) -> None:
        results: queue.SimpleQueue[str] = queue.SimpleQueue()
        manager = self.make_manager(lambda _c, item_id, on_progress: results.put(item_id))
        with patch("playbox.downloads.IDLE_EXIT_SECONDS", 0.05):
            manager.enqueue("li_1")
            manager.wait_until_idle()
            time.sleep(0.2)  # the idle worker has exited by now
            manager.enqueue("li_2")
            manager.wait_until_idle()

        self.assertEqual([results.get(timeout=1), results.get(timeout=1)], ["li_1", "li_2"])


if __name__ == "__main__":
    unittest.main()
