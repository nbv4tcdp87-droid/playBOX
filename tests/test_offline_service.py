from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playbox import local_media, display_service
from playbox.api import AudiobookshelfError
from playbox.appliance_io import StatusIcons
from playbox.config import AppConfig
from playbox.local_progress import LocalProgressClient, LocalProgressStore
from playbox.nfc_cards import NfcCard
from playbox.display_service import (
    NOT_DOWNLOADED_FRAME,
    frame_for_boot_state,
    is_connection_error,
    play_book_command_result,
    play_card_result,
    status_icons_for,
)
from playbox.rotary_ui import CommandType, HomeFrame, MenuCommand, TwoLineFrame
from playbox.schedule import QuietStatus
from playbox.wifi import SETUP_HOTSPOT_SSID, WifiStatus


class RecordingPlayback:
    def __init__(self) -> None:
        self.started: list[tuple] = []
        self.session = None
        self.is_playing = False

    def quiet_status(self) -> QuietStatus:
        return QuietStatus()

    def start(self, session, client) -> None:
        self.started.append((session, client))


class StoredAudioTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        env = {
            "PLAYBOX_MEDIA_DIR": str(self.media),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
            "PLAYBOX_NFC_CARDS_PATH": str(self.root / "cards.json"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = LocalProgressStore()
        store_patch = patch.object(display_service, "LOCAL_PROGRESS", self.store)
        store_patch.start()
        self.addCleanup(store_patch.stop)
        duration_patch = patch.object(local_media, "probe_duration", return_value=100.0)
        duration_patch.start()
        self.addCleanup(duration_patch.stop)

    def touch(self, relative: str) -> None:
        path = self.media / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def write_download(self, item_id: str) -> None:
        directory = local_media.download_dir_for_item(item_id)
        directory.mkdir(parents=True)
        (directory / "001.mp3").write_bytes(b"x")
        manifest = {
            "title": "Stored Book",
            "author": "Me",
            "duration": 100.0,
            "tracks": [{"index": 1, "start_offset": 0, "duration": 100.0, "file": "001.mp3", "title": "t"}],
            "chapters": [{"index": 1, "title": "c", "start": 0, "end": 100.0}],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


class PlayStoredBookTest(StoredAudioTestCase):
    def play(self, command: MenuCommand, playback: RecordingPlayback, config: AppConfig | None = None):
        with patch.object(display_service, "load_config", return_value=config or AppConfig()):
            return play_book_command_result(command, playback)

    def test_preloaded_item_plays_from_where_it_stopped(self) -> None:
        self.touch("Bedtime/01.mp3")
        playback = RecordingPlayback()

        result = self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="local:Bedtime", resume_time=42.0), playback)

        self.assertIsNone(result.error_frame)
        session, client = playback.started[0]
        self.assertEqual((session.library_item_id, session.current_time), ("local:Bedtime", 42.0))
        self.assertIsInstance(client, LocalProgressClient)
        self.assertIsNone(client.remote)

    def test_start_over_begins_at_zero(self) -> None:
        self.touch("Bedtime/01.mp3")
        playback = RecordingPlayback()

        self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="local:Bedtime", start_over=True, resume_time=42.0), playback)

        self.assertEqual(playback.started[0][0].current_time, 0.0)

    def test_progress_updates_land_in_the_local_store(self) -> None:
        self.touch("Bedtime/01.mp3")
        playback = RecordingPlayback()
        self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="local:Bedtime"), playback)

        _session, client = playback.started[0]
        client.update_progress("local:Bedtime", 33.0, 100.0)

        self.assertEqual(self.store.resume_time("local:Bedtime"), 33.0)

    def test_missing_preloaded_audio_says_so(self) -> None:
        result = self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="local:Gone"), RecordingPlayback())

        self.assertEqual(result.error_frame, TwoLineFrame("Could not play", "Audio file missing"))

    def test_downloaded_book_plays_offline_without_the_server(self) -> None:
        self.write_download("abs-1")
        playback = RecordingPlayback()

        with patch.object(display_service, "client_from_config") as client_from_config:
            result = self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="abs-1", resume_time=10.0), playback)

        self.assertIsNone(result.error_frame)
        session, client = playback.started[0]
        self.assertEqual((session.id, session.library_item_id, session.current_time), ("abs-1", "abs-1", 10.0))
        self.assertIsNone(client.remote)
        client_from_config.assert_not_called()

    def test_downloaded_book_mirrors_progress_when_the_server_is_configured(self) -> None:
        self.write_download("abs-1")
        playback = RecordingPlayback()
        config = AppConfig("https://books.example.com", "token")
        server = Mock()

        with patch.object(display_service, "client_from_config", return_value=server):
            self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="abs-1"), playback, config)

        self.assertIs(playback.started[0][1].remote, server)

    def test_book_that_is_not_stored_needs_the_server(self) -> None:
        config = AppConfig("https://books.example.com", "token")
        server = Mock()
        server.start_playback.side_effect = AudiobookshelfError("Could not reach Audiobookshelf: [Errno 65] No route to host")

        with patch.object(display_service, "client_from_config", return_value=server):
            result = self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="abs-9"), RecordingPlayback(), config)

        self.assertEqual(result.error_frame, NOT_DOWNLOADED_FRAME)

    def test_other_server_errors_still_point_to_setup(self) -> None:
        config = AppConfig("https://books.example.com", "token")
        server = Mock()
        server.start_playback.side_effect = AudiobookshelfError("Audiobookshelf returned 404: not found")

        with patch.object(display_service, "client_from_config", return_value=server):
            result = self.play(MenuCommand(CommandType.PLAY_BOOK, book_id="abs-9"), RecordingPlayback(), config)

        self.assertEqual(result.error_frame, TwoLineFrame("Could not play", "Check setup"))

    def test_connection_errors_are_recognised(self) -> None:
        self.assertTrue(is_connection_error(AudiobookshelfError("Could not reach Audiobookshelf: down")))
        self.assertTrue(is_connection_error(AudiobookshelfError("Audiobookshelf request timed out.")))
        self.assertFalse(is_connection_error(AudiobookshelfError("Audiobookshelf returned 401: no")))


class PlayCardWithProgressTest(StoredAudioTestCase):
    def test_card_resumes_where_the_library_entry_stopped(self) -> None:
        self.touch("Bedtime/01.mp3")
        self.store.save("local:Bedtime", 61.0, 100.0)
        playback = RecordingPlayback()

        play_card_result(NfcCard("0102", "Story", "local", "Bedtime"), playback)

        self.assertEqual(playback.started[0][0].current_time, 61.0)

    def test_card_starts_over_once_finished(self) -> None:
        self.touch("Bedtime/01.mp3")
        self.store.save("local:Bedtime", 99.5, 100.0)
        playback = RecordingPlayback()

        play_card_result(NfcCard("0102", "Story", "local", "Bedtime"), playback)

        self.assertEqual(playback.started[0][0].current_time, 0.0)

    def test_audiobookshelf_card_mirrors_progress_and_resumes(self) -> None:
        self.write_download("abs-1")
        self.store.save("abs-1", 20.0, 100.0)
        playback = RecordingPlayback()
        config = AppConfig("https://books.example.com", "token")
        server = Mock()

        with (
            patch.object(display_service, "load_config", return_value=config),
            patch.object(display_service, "client_from_config", return_value=server),
        ):
            play_card_result(NfcCard("0102", "Book", "abs", "abs-1"), playback)

        session, client = playback.started[0]
        self.assertEqual((session.id, session.current_time), ("nfc-abs:abs-1:0102", 20.0))
        self.assertIs(client.remote, server)


class CardTappedDuringDownloadTest(StoredAudioTestCase):
    """A card saved on the setup page starts that book's download there; tapping it before the download ends must wait."""

    CARD = NfcCard("0102", "Book", "abs", "abs-1")

    def tap(self, download) -> tuple:
        playback = RecordingPlayback()
        config = AppConfig("https://books.example.com", "token")
        with (
            patch.object(display_service, "load_config", return_value=config),
            patch.object(display_service, "client_from_config", return_value=Mock()),
            patch.object(display_service, "download_abs_item", side_effect=download) as downloader,
            patch.object(local_media, "DOWNLOAD_WAIT_POLL_SECONDS", 0.0),
        ):
            return play_card_result(self.CARD, playback), playback, downloader

    def test_it_waits_for_the_download_in_progress_and_then_plays_the_book(self) -> None:
        calls = []

        def download(_client, item_id):
            calls.append(item_id)
            if len(calls) < 4:
                raise local_media.DownloadBusyError("This book is already being downloaded.")
            self.write_download(item_id)  # the setup page's download finished
            return local_media.cached_download_session(item_id)

        result, playback, downloader = self.tap(download)

        self.assertIsNone(result.error_frame)
        self.assertEqual(downloader.call_count, 4)
        session, _client = playback.started[0]
        self.assertEqual((session.title, session.id), ("Stored Book", "nfc-abs:abs-1:0102"))

    def test_it_still_says_could_not_play_when_the_download_really_fails(self) -> None:
        def download(_client, _item_id):
            raise local_media.LocalMediaError("Download failed: no space")

        result, playback, downloader = self.tap(download)

        self.assertEqual(downloader.call_count, 1)  # a real failure is not waited for
        self.assertEqual(playback.started, [])
        self.assertEqual((result.error_frame.top, result.error_frame.bottom), ("Could not play", "Check card setup"))

    def test_it_gives_up_when_the_other_download_never_ends(self) -> None:
        def download(_client, _item_id):
            raise local_media.DownloadBusyError("This book is already being downloaded.")

        with patch.object(local_media, "DOWNLOAD_WAIT_SECONDS", 0.0):
            result, playback, _downloader = self.tap(download)

        self.assertEqual(playback.started, [])
        self.assertEqual(result.error_frame.top, "Could not play")


class WorkerSafetyTest(StoredAudioTestCase):
    def test_a_crashed_start_still_answers_so_the_loading_screen_clears(self) -> None:
        def crash() -> None:
            raise ValueError("bug in a new code path")

        result = display_service.safe_playback_result(crash)

        self.assertEqual(result.error_frame, TwoLineFrame("Could not play", "Something went wrong"))
        self.assertIsNone(result.session)

    def test_a_normal_result_passes_through(self) -> None:
        expected = display_service.PlaybackCommandResult(session="session")

        with patch.object(display_service.cover_art, "prepare_cover_safely", return_value="") as prepare:
            self.assertIs(display_service.safe_playback_result(lambda: expected), expected)

        self.assertEqual(expected.cover_path, "")
        prepare.assert_called_once_with("session", None)

    def test_a_result_that_started_playing_gets_its_cover_from_the_worker(self) -> None:
        client = Mock()
        started = display_service.PlaybackCommandResult(session="session", client=client)
        failed = display_service.PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Check card setup"))

        with patch.object(display_service.cover_art, "prepare_cover_safely", return_value="/covers/a.png") as prepare:
            self.assertEqual(display_service.safe_playback_result(lambda: started).cover_path, "/covers/a.png")
            self.assertEqual(display_service.safe_playback_result(lambda: failed).cover_path, "")

        prepare.assert_called_once_with("session", client)  # nothing is prepared for a book that did not start

    def test_the_book_worker_always_puts_a_result_on_the_queue(self) -> None:
        import queue

        results: queue.SimpleQueue = queue.SimpleQueue()
        with patch.object(display_service, "play_book_command_result", side_effect=RuntimeError("boom")):
            display_service.start_play_book_worker(MenuCommand(CommandType.PLAY_BOOK, book_id="x"), RecordingPlayback(), results)
            result = results.get(timeout=2)

        self.assertEqual(result.error_frame.bottom, "Something went wrong")

    def test_the_card_worker_always_puts_a_result_on_the_queue(self) -> None:
        import queue

        nfc_cards = __import__("playbox.nfc_cards", fromlist=["upsert_card"])
        nfc_cards.upsert_card(NfcCard("0102", "A", "local", "a.mp3"))
        results: queue.SimpleQueue = queue.SimpleQueue()
        uids: queue.SimpleQueue = queue.SimpleQueue()
        uids.put("0102")
        with patch.object(display_service, "play_card_result", side_effect=RuntimeError("boom")):
            display_service.handle_nfc_scans(uids, RecordingPlayback(), results, False)
            result = results.get(timeout=2)

        self.assertEqual(result.error_frame.bottom, "Something went wrong")


class CoverOnPlayTest(StoredAudioTestCase):
    def test_a_card_for_a_folder_with_a_cover_file_plays_with_that_cover(self) -> None:
        try:
            from PIL import Image
        except ImportError:  # pragma: no cover
            self.skipTest("needs Pillow")
        self.touch("Book/01.mp3")
        self.touch("Book/02.mp3")
        (self.media / "Book").mkdir(exist_ok=True)
        Image.new("RGB", (80, 120), (30, 30, 200)).save(self.media / "Book" / "cover.png")
        card = NfcCard("0102", "Book", "local", "Book")

        result = display_service.safe_playback_result(lambda: play_card_result(card, RecordingPlayback()))

        self.assertIsNotNone(result.session)
        self.assertTrue(Path(result.cover_path).is_file())
        self.assertTrue(result.cover_path.startswith(str(self.root / "state")))  # kept in the player's state folder
        with Image.open(result.cover_path) as cover:
            self.assertEqual(cover.mode, "1")

    def test_a_card_for_a_book_with_no_picture_plays_with_no_cover(self) -> None:
        self.touch("Plain.mp3")
        card = NfcCard("0103", "Plain", "local", "Plain.mp3")

        result = display_service.safe_playback_result(lambda: play_card_result(card, RecordingPlayback()))

        self.assertIsNotNone(result.session)
        self.assertEqual(result.cover_path, "")


class OfflineFrameTest(unittest.TestCase):
    home = HomeFrame("Bedtime", "")
    offline = WifiStatus(connected=False)
    hotspot = WifiStatus(connected=True, ssid=SETUP_HOTSPOT_SSID)
    online = WifiStatus(connected=True, ssid="Home")

    def test_stored_audio_keeps_the_player_usable_without_wifi(self) -> None:
        self.assertEqual(frame_for_boot_state(self.offline, self.home, offline_ready=True), self.home)
        self.assertEqual(frame_for_boot_state(self.hotspot, self.home, offline_ready=True), self.home)

    def test_without_stored_audio_it_still_asks_for_wifi(self) -> None:
        for status in (self.offline, self.hotspot):
            frame = frame_for_boot_state(status, self.home, offline_ready=False)
            self.assertEqual(frame.top, f"Connect to {SETUP_HOTSPOT_SSID}")

    def test_the_splash_still_covers_the_wait_for_wifi_at_boot(self) -> None:
        frame = frame_for_boot_state(self.offline, self.home, startup_waiting=True, offline_ready=True)

        self.assertNotEqual(frame, self.home)

    def test_online_behaviour_is_unchanged(self) -> None:
        self.assertEqual(frame_for_boot_state(self.online, self.home), self.home)

    def test_the_offline_icon_follows_the_flag(self) -> None:
        self.assertEqual(status_icons_for(None, offline=True), StatusIcons(offline=True))
        self.assertFalse(status_icons_for(None).offline)


if __name__ == "__main__":
    unittest.main()
