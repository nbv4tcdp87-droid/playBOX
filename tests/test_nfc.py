from __future__ import annotations

import json
import os
import queue
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from playbox import local_media, nfc_cards
from playbox.nfc_cards import NfcCard
from playbox.playback import PlaybackBlockedError
from playbox.nfc_reader import (
    NfcReader,
    POLL_PAUSE_SECONDS,
    POLL_TIMEOUT_SECONDS,
    Pn532I2cSource,
    REPEAT_SUPPRESS_SECONDS,
)
from playbox.schedule import QuietStatus
from playbox.display_service import NFC_UNKNOWN_CARD_FRAME, handle_nfc_scans, play_card_result


class TempEnvTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = {
            "PLAYBOX_NFC_CARDS_PATH": str(self.root / "cards.json"),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
            "PLAYBOX_MEDIA_DIR": str(self.root / "media"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.root / "media").mkdir()


class CardStoreTests(TempEnvTestCase):
    def test_normalize_uid(self) -> None:
        self.assertEqual(nfc_cards.normalize_uid("04:a1-b2 c3"), "04A1B2C3")
        self.assertEqual(nfc_cards.normalize_uid("xyz"), "")
        self.assertEqual(nfc_cards.normalize_uid("abc"), "")

    def test_upsert_replaces_and_delete_removes(self) -> None:
        nfc_cards.upsert_card(NfcCard("04a1b2c3", "Story", "local", "story.mp3"))
        nfc_cards.upsert_card(NfcCard("04A1B2C3", "Story 2", "abs", "li_1"))
        cards = nfc_cards.load_cards()
        self.assertEqual(cards, [NfcCard("04A1B2C3", "Story 2", "abs", "li_1")])
        nfc_cards.delete_card("04:a1:b2:c3")
        self.assertEqual(nfc_cards.load_cards(), [])

    def test_upsert_rejects_bad_input(self) -> None:
        with self.assertRaises(ValueError):
            nfc_cards.upsert_card(NfcCard("zz", "", "local", "a.mp3"))
        with self.assertRaises(ValueError):
            nfc_cards.upsert_card(NfcCard("04A1", "", "local", " "))
        with self.assertRaises(ValueError):
            nfc_cards.upsert_card(NfcCard("04A1", "", "nope", "a.mp3"))

    def test_recent_scan_expires(self) -> None:
        nfc_cards.record_scan("04a1", now=1000.0)
        self.assertEqual(nfc_cards.recent_scan(now=1010.0), "04A1")
        self.assertEqual(nfc_cards.recent_scan(now=1000.0 + nfc_cards.RECENT_SCAN_SECONDS + 1), "")

    def test_corrupt_file_loads_empty(self) -> None:
        (self.root / "cards.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(nfc_cards.load_cards(), [])


class CardPathTest(unittest.TestCase):
    def test_card_list_follows_the_config_directory_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": directory}):
                os.environ.pop("PLAYBOX_NFC_CARDS_PATH", None)
                self.assertEqual(nfc_cards.cards_path(), Path(directory) / "nfc-cards.json")

    def test_explicit_card_path_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            explicit = Path(directory) / "mine.json"
            with patch.dict(os.environ, {"PLAYBOX_NFC_CARDS_PATH": str(explicit), "PLAYBOX_CONFIG_DIR": "/elsewhere"}):
                self.assertEqual(nfc_cards.cards_path(), explicit)


class UnreadableStateTest(TempEnvTestCase):
    def test_garbage_in_the_card_list_means_no_cards_not_a_crash(self) -> None:
        (self.root / "cards.json").write_bytes(b"\xff\xfe\x00 not text")

        self.assertEqual(nfc_cards.load_cards(), [])

    def test_garbage_in_the_last_scan_file_means_no_recent_scan(self) -> None:
        path = nfc_cards.last_scan_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xfe\x00")

        self.assertEqual(nfc_cards.recent_scan(), "")


class ReaderTests(TempEnvTestCase):
    def make_reader(self, clock):
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        return NfcReader(uids, source_factory=lambda: None, clock=clock), uids

    def test_card_left_on_reader_fires_once_then_again_after_removal(self) -> None:
        now = [0.0]
        reader, uids = self.make_reader(lambda: now[0])
        card = bytes.fromhex("04a1b2c3")
        reader.handle_uid(card)
        now[0] = 1.0
        reader.handle_uid(card)
        self.assertEqual(uids.get_nowait(), "04A1B2C3")
        self.assertTrue(uids.empty())
        now[0] = 1.0 + REPEAT_SUPPRESS_SECONDS + 1
        reader.handle_uid(None)
        now[0] += 0.5
        reader.handle_uid(card)
        self.assertEqual(uids.get_nowait(), "04A1B2C3")

    def test_different_card_fires_immediately(self) -> None:
        reader, uids = self.make_reader(lambda: 0.0)
        reader.handle_uid(bytes.fromhex("01020304"))
        reader.handle_uid(bytes.fromhex("0a0b0c0d"))
        self.assertEqual([uids.get_nowait(), uids.get_nowait()], ["01020304", "0A0B0C0D"])
        self.assertEqual(nfc_cards.recent_scan(now=None), "0A0B0C0D")


class LocalMediaTests(TempEnvTestCase):
    def test_choices_and_folder_session(self) -> None:
        media = self.root / "media"
        (media / "bedtime").mkdir()
        (media / "bedtime" / "02.mp3").write_bytes(b"x")
        (media / "bedtime" / "01.mp3").write_bytes(b"x")
        (media / "song.wav").write_bytes(b"x")
        (media / "notes.txt").write_text("hi")
        (media / ".abs-downloads").mkdir()
        (media / ".abs-downloads" / "hidden.mp3").write_bytes(b"x")
        self.assertEqual(local_media.list_media_choices(), ["bedtime", "bedtime/01.mp3", "bedtime/02.mp3", "song.wav"])

        files = local_media.audio_files_for_target(local_media.resolve_media_target("bedtime"))
        session = local_media.local_session("04A1", "Bedtime", files, durations=[10.0, 20.0])
        self.assertEqual([t.start_offset for t in session.tracks], [0.0, 10.0])
        self.assertEqual(session.duration, 30.0)
        self.assertTrue(session.tracks[0].url.startswith("file://"))
        self.assertEqual(session.library_item_id, "nfc:04A1")

    def test_target_cannot_escape_media_folder(self) -> None:
        (self.root / "secret.mp3").write_bytes(b"x")
        with self.assertRaises(local_media.LocalMediaError):
            local_media.resolve_media_target("../secret.mp3")
        with self.assertRaises(local_media.LocalMediaError):
            local_media.resolve_media_target("missing.mp3")

    def test_cached_download_requires_manifest_and_files(self) -> None:
        directory = local_media.download_dir_for_item("li_abc")
        directory.mkdir(parents=True)
        (directory / "001.mp3").write_bytes(b"x")
        self.assertIsNone(local_media.cached_download_session("li_abc"))
        manifest = {
            "title": "Book",
            "author": "Me",
            "duration": 5.0,
            "tracks": [{"index": 1, "start_offset": 0, "duration": 5.0, "file": "001.mp3", "title": "t"}],
            "chapters": [{"index": 1, "title": "c", "start": 0, "end": 5.0}],
        }
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        session = local_media.cached_download_session("li_abc")
        self.assertEqual((session.title, session.library_item_id), ("Book", "li_abc"))
        (directory / "001.mp3").unlink()
        self.assertIsNone(local_media.cached_download_session("li_abc"))

    def test_item_id_is_sanitized(self) -> None:
        with self.assertRaises(local_media.LocalMediaError):
            local_media.download_dir_for_item("../x")


class FakePlayback:
    def __init__(self) -> None:
        self.session = None
        self.is_playing = False
        self.started = []

    def quiet_status(self) -> QuietStatus:
        return QuietStatus()

    def start(self, session, client) -> None:
        self.session = session
        self.is_playing = True
        self.started.append((session, client))


class CardPlaybackTests(TempEnvTestCase):
    def test_unknown_card_shows_overlay(self) -> None:
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        uids.put("DEADBEEF")
        overlay, started = handle_nfc_scans(uids, FakePlayback(), queue.SimpleQueue(), False)
        self.assertEqual(overlay, NFC_UNKNOWN_CARD_FRAME)
        self.assertFalse(started)

    def test_scan_ignored_while_loading(self) -> None:
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        uids.put("DEADBEEF")
        self.assertEqual(handle_nfc_scans(uids, FakePlayback(), queue.SimpleQueue(), True), (None, False))

    def test_known_card_starts_worker_and_plays(self) -> None:
        (self.root / "media" / "a.mp3").write_bytes(b"x")
        nfc_cards.upsert_card(NfcCard("0102", "A", "local", "a.mp3"))
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        uids.put("0102")
        results: queue.SimpleQueue = queue.SimpleQueue()
        playback = FakePlayback()
        with patch.object(local_media, "probe_duration", return_value=12.0):
            _overlay, started = handle_nfc_scans(uids, playback, results, False)
            result = results.get(timeout=5)
        self.assertTrue(started)
        self.assertIsNone(result.error_frame)
        self.assertEqual(result.session.title, "A")
        self.assertEqual(len(playback.started), 1)

    def test_same_card_already_playing_is_ignored(self) -> None:
        (self.root / "media" / "a.mp3").write_bytes(b"x")
        nfc_cards.upsert_card(NfcCard("0102", "A", "local", "a.mp3"))
        playback = FakePlayback()
        with patch.object(local_media, "probe_duration", return_value=1.0):
            play_card_result(nfc_cards.card_for_uid("0102"), playback)
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        uids.put("0102")
        self.assertEqual(handle_nfc_scans(uids, playback, queue.SimpleQueue(), False), (None, False))

    def test_scan_during_quiet_hours_is_refused_before_the_card_is_looked_up(self) -> None:
        class QuietPlayback(FakePlayback):
            def quiet_status(self) -> QuietStatus:
                return QuietStatus(True, datetime(2026, 10, 5, 5, 0))

        nfc_cards.upsert_card(NfcCard("0102", "A", "abs", "li_1"))
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        uids.put("0102")
        results: queue.SimpleQueue = queue.SimpleQueue()
        with patch("playbox.display_service.card_for_uid") as lookup:
            overlay, started = handle_nfc_scans(uids, QuietPlayback(), results, False)

        lookup.assert_not_called()
        self.assertEqual(overlay.top, "Quiet time")
        self.assertFalse(started)
        self.assertTrue(results.empty())

    def test_card_that_loses_the_race_with_quiet_time_shows_quiet_time(self) -> None:
        (self.root / "media" / "a.mp3").write_bytes(b"x")
        playback = FakePlayback()
        playback.start = lambda _session, _client: (_ for _ in ()).throw(
            PlaybackBlockedError(QuietStatus(True, datetime(2026, 10, 5, 5, 0)))
        )
        with patch.object(local_media, "probe_duration", return_value=1.0):
            result = play_card_result(NfcCard("0102", "A", "local", "a.mp3"), playback)

        self.assertIsNone(result.session)
        self.assertEqual(result.error_frame.top, "Quiet time")

    def test_missing_file_gives_error_frame(self) -> None:
        card = NfcCard("0102", "A", "local", "gone.mp3")
        result = play_card_result(card, FakePlayback())
        self.assertIsNotNone(result.error_frame)


class Pn532SourceTest(unittest.TestCase):
    def make_source(self, power_down_error: Exception | None = None):
        calls: list[str] = []

        class Chip:
            def power_down(self_inner) -> bool:
                calls.append("power_down")
                if power_down_error is not None:
                    raise power_down_error
                return True

        class Bus:
            def deinit(self_inner) -> None:
                calls.append("deinit")

        source = object.__new__(Pn532I2cSource)
        source._pn532 = Chip()
        source._i2c = Bus()
        return source, calls

    def test_close_puts_the_reader_to_sleep_before_releasing_the_bus(self) -> None:
        source, calls = self.make_source()

        source.close()

        self.assertEqual(calls, ["power_down", "deinit"])

    def test_close_still_releases_the_bus_if_sleep_fails(self) -> None:
        source, calls = self.make_source(power_down_error=RuntimeError("bus error"))

        source.close()

        self.assertEqual(calls, ["power_down", "deinit"])

    def test_the_classic_poll_rests_most_of_the_time_between_its_asks(self) -> None:  # (the chip itself keeps scanning: see test_nfc_autopoll.py)
        duty = POLL_TIMEOUT_SECONDS / (POLL_TIMEOUT_SECONDS + POLL_PAUSE_SECONDS)

        self.assertLess(duty, 0.35)
        self.assertLess(POLL_TIMEOUT_SECONDS + POLL_PAUSE_SECONDS, 0.6)


if __name__ == "__main__":
    unittest.main()
