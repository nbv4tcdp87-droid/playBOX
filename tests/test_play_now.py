"""The setup page's "Play now" button: what it refuses, what it leaves for the player, and what the player does with it.

Three layers, as in the code:
  * play_now.request_play checks a request that came from a web form (RequestPlayTest);
  * player_control writes it to a file and the display service's PlayNowWatcher finds it once (QueuedFileTest, WatcherTest);
  * the real display loop, on a virtual clock, starts the item through the same code a tapped NFC card uses (the rest).
Nothing here has run on a Pi, with a TV or with real sound.
"""
from __future__ import annotations

import json
import os
import queue
import stat
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from playbox import local_media, display_service, play_now, player_control, tv_catalog
from playbox.config import AppConfig, save_config
from playbox.models import AudioTrack, Chapter, PlaybackSession
from playbox.nfc_cards import ACTION_ABS, ACTION_GAME, ACTION_LOCAL, ACTION_VIDEO, NfcCard, normalize_uid
from playbox.player_control import (
    PlayNowRequest,
    PlayNowWatcher,
    parse_play_now,
    play_now_path,
    queue_play_now,
    read_play_now,
    valid_play_now_target,
)
from playbox.rotary_ui import TwoLineFrame
from playbox.schedule import DAY_KEYS, QuietDay, QuietHours, QuietStatus
from playbox.tv_session import TvStep

from tests.test_loop_performance import LoopCase
from tests.test_tv_service import FakeSession


def put_things_away(root: Path) -> None:
    """One of each kind of thing a parent can preview: two audio items, a game, a video."""
    (root / "media" / "Bedtime").mkdir(parents=True)
    (root / "media" / "Bedtime" / "01.mp3").write_bytes(b"x")
    (root / "media" / "story.mp3").write_bytes(b"x")
    (root / "media" / ".abs-downloads").mkdir()
    (root / "games" / "nes").mkdir(parents=True)
    (root / "games" / "nes" / "Mario (USA).nes").write_bytes(b"x")
    (root / "videos" / "Show").mkdir(parents=True)
    (root / "videos" / "Show" / "ep1.mkv").write_bytes(b"x")


def write_stored_book(media: Path, item_id: str, title: str = "Stored Book") -> None:
    """A finished Audiobookshelf download, the way download_abs_item leaves it."""
    folder = media / ".abs-downloads" / item_id
    folder.mkdir(parents=True)
    (folder / "001.mp3").write_bytes(b"x")
    manifest = {
        "title": title,
        "author": "A. Writer",
        "duration": 100.0,
        "tracks": [{"index": 1, "start_offset": 0.0, "duration": 100.0, "file": "001.mp3", "title": "One"}],
        "chapters": [{"index": 1, "title": "One", "start": 0.0, "end": 100.0}],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def always_quiet() -> QuietHours:
    return QuietHours(True, {key: QuietDay(True, "00:00", "00:00") for key in DAY_KEYS})


def school_nights() -> QuietHours:
    return QuietHours(True, {key: QuietDay(True, "20:00", "05:00") for key in DAY_KEYS})


class PlayNowEnvironment(unittest.TestCase):
    """A player's folders in a temporary place, and the setup page's environment pointing at them."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = {
            "PLAYBOX_MEDIA_DIR": str(self.root / "media"),
            "PLAYBOX_GAMES_DIR": str(self.root / "games"),
            "PLAYBOX_VIDEOS_DIR": str(self.root / "videos"),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
            "PLAYBOX_CONFIG_DIR": str(self.root / "config"),
            "PLAYBOX_NFC_CARDS_PATH": str(self.root / "cards.json"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        put_things_away(self.root)


class RequestPlayTest(PlayNowEnvironment):
    def queued(self) -> PlayNowRequest | None:
        return read_play_now()

    def test_each_kind_is_sent_and_the_message_says_what_happens_next(self) -> None:
        for kind, target in (
            ("audio", "story.mp3"),
            ("audio", "Bedtime"),
            ("book", "li_abc123"),
            ("book", "5c4e5d6f-1a2b-4c3d-8e9f-0a1b2c3d4e5f"),
            ("game", "nes/Mario (USA).nes"),
            ("video", "Show/ep1.mkv"),
        ):
            with self.subTest(kind=kind, target=target):
                result = play_now.request_play(kind, target)

                self.assertEqual(result, {"ok": True, "message": play_now.SENT[kind]})
                request = self.queued()
                self.assertEqual((request.kind, request.target), (kind, target))

    def test_the_messages_a_parent_reads(self) -> None:
        self.assertEqual(play_now.request_play("audio", "story.mp3")["message"], "Sent to the player. It will start in a moment.")
        self.assertEqual(
            play_now.request_play("game", "nes/Mario (USA).nes")["message"],
            "Sent to the player. A TV must be connected to its HDMI port.",
        )
        self.assertEqual(
            play_now.request_play("video", "Show/ep1.mkv")["message"],
            "Sent to the player. A TV must be connected to its HDMI port.",
        )
        self.assertIn("downloaded first", play_now.request_play("book", "li_abc123")["message"])

    def test_an_unknown_kind_is_refused_and_nothing_is_queued(self) -> None:
        for kind in ("photo", "", "AUDIO", "local", "abs", " audio", None, 5, ["audio"]):
            with self.subTest(kind=kind):
                self.assertEqual(play_now.request_play(kind, "story.mp3"), {"ok": False, "message": play_now.UNKNOWN_KIND})
        self.assertFalse(play_now_path().exists())

    def test_audio_must_be_something_the_player_lists(self) -> None:
        for target in (
            "missing.mp3",
            "../outside.mp3",
            "Bedtime/../story.mp3",
            "/etc/passwd",
            "",
            "Bedtime/01.mp3",  # a file inside a folder is played by playing its folder
            ".abs-downloads",
            "story.mp3 ",
            "STORY.MP3",
            "story",
            None,
            7,
        ):
            with self.subTest(target=target):
                self.assertEqual(
                    play_now.request_play("audio", target), {"ok": False, "message": play_now.NOT_ON_PLAYER["audio"]}
                )
        self.assertFalse(play_now_path().exists())

    def test_a_game_must_be_a_stored_game(self) -> None:
        for target in (
            "../x.nes",
            "nes/../../etc/passwd",
            "nes",
            "nes/missing.nes",
            "gba/a.gba",
            "/etc/passwd",
            ".hidden/x.nes",
            "nes/Mario (USA).txt",
            "",
            None,
        ):
            with self.subTest(target=target):
                self.assertEqual(
                    play_now.request_play("game", target), {"ok": False, "message": play_now.NOT_ON_PLAYER["game"]}
                )
        self.assertFalse(play_now_path().exists())

    def test_a_video_must_be_a_stored_video(self) -> None:
        for target in ("Show/ep1.nes", "../x.mp4", "Show", "missing.mp4", "Show/../../ep1.mkv", "", None):
            with self.subTest(target=target):
                self.assertEqual(
                    play_now.request_play("video", target), {"ok": False, "message": play_now.NOT_ON_PLAYER["video"]}
                )
        self.assertFalse(play_now_path().exists())

    def test_a_book_id_must_look_like_an_id(self) -> None:
        self.assertEqual(play_now.request_play("book", ""), {"ok": False, "message": play_now.NO_BOOK_CHOSEN})
        self.assertEqual(play_now.request_play("book", "   "), {"ok": False, "message": play_now.NO_BOOK_CHOSEN})
        for target in ("a/b", "../x", "a\\b", "a b", "li_abc?x=1", "li_abc\n", "x" * 200, "li/../abc", "li\x00abc", None, 3):
            with self.subTest(target=target):
                self.assertEqual(play_now.request_play("book", target), {"ok": False, "message": play_now.BAD_BOOK})
        self.assertFalse(play_now_path().exists())

    def test_a_book_need_not_be_stored_yet(self) -> None:
        # The player decides: it plays a stored book and downloads one that is not stored, as for a card.
        self.assertTrue(play_now.request_play("book", "li_not_here_yet")["ok"])

    def test_games_that_are_turned_off_are_refused_but_video_still_goes(self) -> None:
        save_config(AppConfig(games_enabled=False))

        self.assertEqual(
            play_now.request_play("game", "nes/Mario (USA).nes"), {"ok": False, "message": play_now.TURNED_OFF["game"]}
        )
        self.assertIn("Games are turned off", play_now.TURNED_OFF["game"])
        self.assertTrue(play_now.request_play("video", "Show/ep1.mkv")["ok"])
        self.assertTrue(play_now.request_play("audio", "story.mp3")["ok"])

    def test_video_that_is_turned_off_is_refused_but_games_still_go(self) -> None:
        save_config(AppConfig(video_enabled=False))

        self.assertEqual(
            play_now.request_play("video", "Show/ep1.mkv"), {"ok": False, "message": play_now.TURNED_OFF["video"]}
        )
        self.assertIn("Video is turned off", play_now.TURNED_OFF["video"])
        self.assertTrue(play_now.request_play("game", "nes/Mario (USA).nes")["ok"])
        self.assertTrue(play_now.request_play("book", "li_abc123")["ok"])

    def test_a_switch_that_is_off_wins_over_a_missing_file(self) -> None:
        save_config(AppConfig(games_enabled=False))

        self.assertEqual(play_now.request_play("game", "nes/gone.nes")["message"], play_now.TURNED_OFF["game"])

    def test_quiet_hours_are_refused_with_the_time_play_is_allowed_again(self) -> None:
        save_config(AppConfig(quiet_hours=school_nights()))

        with patch.object(play_now, "datetime") as fake:
            fake.now.return_value = datetime(2026, 12, 8, 22, 30)  # a Tuesday night
            result = play_now.request_play("audio", "story.mp3")

        self.assertEqual(result, {"ok": False, "message": "Quiet hours are on until 5:00 AM."})
        self.assertFalse(play_now_path().exists())

    def test_quiet_hours_cover_every_kind(self) -> None:
        save_config(AppConfig(quiet_hours=school_nights()))

        with patch.object(play_now, "datetime") as fake:
            fake.now.return_value = datetime(2026, 12, 8, 21, 0)
            for kind, target in (("audio", "story.mp3"), ("book", "li_abc123"), ("game", "nes/Mario (USA).nes"), ("video", "Show/ep1.mkv")):
                with self.subTest(kind=kind):
                    self.assertFalse(play_now.request_play(kind, target)["ok"])

    def test_outside_quiet_hours_playing_is_allowed(self) -> None:
        save_config(AppConfig(quiet_hours=school_nights()))

        with patch.object(play_now, "datetime") as fake:
            fake.now.return_value = datetime(2026, 12, 8, 15, 0)
            self.assertTrue(play_now.request_play("audio", "story.mp3")["ok"])

    def test_a_block_with_no_end_says_so(self) -> None:
        save_config(AppConfig(quiet_hours=always_quiet()))

        self.assertEqual(
            play_now.request_play("audio", "story.mp3"), {"ok": False, "message": "Quiet hours are on, so nothing can play right now."}
        )

    def test_a_far_off_end_includes_the_day(self) -> None:
        blocked_days = {**{key: QuietDay() for key in DAY_KEYS}, "mon": QuietDay(True, "00:00", "00:00"), "tue": QuietDay(True, "00:00", "00:00")}

        message = play_now.quiet_hours_message(AppConfig(quiet_hours=QuietHours(True, blocked_days)), datetime(2026, 12, 7, 6, 0))  # a Monday

        self.assertEqual(message, "Quiet hours are on until Wed 12:00 AM.")

    def test_when_the_player_cannot_be_written_to_the_parent_is_told_without_jargon(self) -> None:
        with patch.object(play_now, "queue_play_now", side_effect=OSError("disk full")):
            result = play_now.request_play("audio", "story.mp3")

        self.assertEqual(result, {"ok": False, "message": play_now.NOT_SENT})
        self.assertNotIn("disk", result["message"])

    def test_every_message_is_plain_text(self) -> None:
        messages = [
            play_now.UNKNOWN_KIND, play_now.NO_BOOK_CHOSEN, play_now.BAD_BOOK, play_now.QUIET_ALL_DAY, play_now.NOT_SENT,
            *play_now.NOT_ON_PLAYER.values(), *play_now.TURNED_OFF.values(), *play_now.SENT.values(),
        ]
        for message in messages:
            with self.subTest(message=message):
                self.assertFalse(set(message) & set("<>&\"{}"), message)
                self.assertTrue(message.endswith("."))


class QueuedFileTest(PlayNowEnvironment):
    def test_the_file_holds_one_request(self) -> None:
        request = queue_play_now("audio", "Bedtime", now=1_700_000_000.5)

        data = json.loads(play_now_path().read_text(encoding="utf-8"))
        self.assertEqual(data, {"id": request.id, "kind": "audio", "target": "Bedtime", "created_at": 1_700_000_000.5})
        self.assertEqual(request, PlayNowRequest(request.id, "audio", "Bedtime", 1_700_000_000.5))
        self.assertEqual(read_play_now(), request)

    def test_it_lives_beside_the_other_web_commands(self) -> None:
        queue_play_now("audio", "Bedtime")

        self.assertEqual(play_now_path(), self.root / "state" / "web-play-now.json")
        self.assertEqual(play_now_path().parent, player_control.commands_path().parent)

    def test_the_path_can_be_moved_like_the_other_files(self) -> None:
        moved = self.root / "elsewhere" / "play.json"
        with patch.dict(os.environ, {"PLAYBOX_WEB_PLAY_NOW_PATH": str(moved)}):
            queue_play_now("audio", "Bedtime")

            self.assertEqual(play_now_path(), moved)
            self.assertTrue(moved.is_file())
        self.assertFalse((self.root / "state" / "web-play-now.json").exists())

    def test_a_second_request_replaces_the_first_with_a_higher_id(self) -> None:
        first = queue_play_now("audio", "Bedtime", now=1_700_000_000.0)
        second = queue_play_now("video", "Show/ep1.mkv", now=1_700_000_001.0)

        self.assertGreater(second.id, first.id)
        self.assertEqual(read_play_now(), second)

    def test_the_id_never_goes_back_even_if_the_clock_does(self) -> None:
        first = queue_play_now("audio", "Bedtime", now=2_000_000_000.0)
        second = queue_play_now("audio", "Bedtime", now=1_000_000_000.0)
        third = queue_play_now("audio", "Bedtime", now=1_000_000_000.0)

        self.assertGreater(second.id, first.id)
        self.assertGreater(third.id, second.id)

    def test_two_requests_in_the_same_instant_still_differ(self) -> None:
        first = queue_play_now("audio", "Bedtime", now=1_700_000_000.0)
        second = queue_play_now("audio", "Bedtime", now=1_700_000_000.0)

        self.assertNotEqual(first.id, second.id)

    def test_requests_made_at_once_from_several_threads_all_get_different_ids(self) -> None:
        ids: list[int] = []

        def press() -> None:
            ids.append(queue_play_now("audio", "Bedtime").id)

        threads = [threading.Thread(target=press) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(set(ids)), 20)
        self.assertEqual(read_play_now().id, max(ids))

    def test_it_is_written_in_one_step_and_nothing_is_left_beside_it(self) -> None:
        queue_play_now("audio", "Bedtime")
        queue_play_now("audio", "story.mp3")

        self.assertEqual([path.name for path in play_now_path().parent.iterdir()], ["web-play-now.json"])

    def test_the_file_is_private_to_the_player_like_the_other_state_files(self) -> None:
        queue_play_now("audio", "Bedtime")

        self.assertEqual(stat.S_IMODE(play_now_path().stat().st_mode), 0o600)

    def test_it_is_handed_to_the_players_user_before_it_appears(self) -> None:
        # The setup page runs as root; finalize_storage_file is what makes the file the player's (PLAYBOX_STORAGE_OWNER).
        seen: list[tuple[str, bool]] = []
        real = player_control.finalize_storage_file

        def watching(path, *args, **kwargs):
            seen.append((Path(path).name, play_now_path().exists()))
            return real(path, *args, **kwargs)

        with patch.object(player_control, "finalize_storage_file", side_effect=watching):
            queue_play_now("audio", "Bedtime")

        self.assertEqual(len(seen), 1)
        name, final_file_existed = seen[0]
        self.assertTrue(name.startswith(".web-play-now.json."), name)
        self.assertFalse(final_file_existed)  # the temporary file is finished first, then renamed into place
        self.assertTrue(play_now_path().is_file())

    def test_a_request_that_cannot_be_written_leaves_the_old_one_alone(self) -> None:
        first = queue_play_now("audio", "Bedtime")

        with patch.object(player_control, "finalize_storage_file", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                queue_play_now("audio", "story.mp3")

        self.assertEqual(read_play_now(), first)
        self.assertEqual([path.name for path in play_now_path().parent.iterdir()], ["web-play-now.json"])

    def test_things_that_cannot_be_requests_are_refused(self) -> None:
        for kind, target in (("photo", "a"), ("audio", ""), ("audio", "../x"), ("book", "a/b"), ("game", "/etc/passwd"), ("video", None)):
            with self.subTest(kind=kind, target=target):
                with self.assertRaises(ValueError):
                    queue_play_now(kind, target)
        self.assertFalse(play_now_path().exists())

    def test_what_a_file_may_hold_is_checked_again_when_it_is_read(self) -> None:
        good = {"id": 5, "kind": "audio", "target": "story.mp3", "created_at": 10.0}
        self.assertEqual(parse_play_now(good), PlayNowRequest(5, "audio", "story.mp3", 10.0))
        for change in (
            {"id": 0}, {"id": -3}, {"id": True}, {"id": "5"}, {"id": 5.5}, {"id": None},
            {"kind": "photo"}, {"kind": None}, {"target": ""}, {"target": "../x"}, {"target": "/etc/passwd"}, {"target": 4},
            {"target": "x" * 2000}, {"target": "a\x00b"},
            {"created_at": float("nan")}, {"created_at": float("inf")}, {"created_at": "now"}, {"created_at": True}, {"created_at": None},
        ):
            with self.subTest(change=change):
                self.assertIsNone(parse_play_now({**good, **change}))
        self.assertIsNone(parse_play_now([good]))
        self.assertIsNone(parse_play_now("audio"))
        self.assertIsNone(parse_play_now({"kind": "audio", "target": "story.mp3"}))

    def test_a_book_target_in_a_file_must_be_an_id(self) -> None:
        for target in ("li_abc", "5c4e5d6f-1a2b-4c3d-8e9f-0a1b2c3d4e5f"):
            self.assertTrue(valid_play_now_target("book", target))
        for target in ("a/b", "..", "a b", "", "li_abc\n"):
            self.assertFalse(valid_play_now_target("book", target))

    def test_an_unreadable_file_is_no_request(self) -> None:
        path = play_now_path()
        path.parent.mkdir(parents=True)
        for text in ("", "{", "[]", "null", "{}", '{"id": 1e999}'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text):
                self.assertIsNone(read_play_now())
        path.write_bytes(b"\xff\xfe\x00")
        self.assertIsNone(read_play_now())
        path.write_text("[" * 100000, encoding="utf-8")  # deep enough to overflow the parser's stack
        self.assertIsNone(read_play_now())


class WatcherTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "play.json"
        self.now = 1_700_000_000.0
        self.reads = 0
        real_read = player_control.read_play_now

        def counting_read(*args, **kwargs):
            self.reads += 1
            return real_read(*args, **kwargs)

        patcher = patch.object(player_control, "read_play_now", side_effect=counting_read)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.watcher = PlayNowWatcher(self.path, clock=lambda: self.now)

    def write(self, request_id: int, created_at: float | None = None, kind: str = "audio", target: str = "story.mp3") -> None:
        data = {"id": request_id, "kind": kind, "target": target, "created_at": self.now if created_at is None else created_at}
        temporary = self.path.with_name("tmp.json")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(self.path)

    def test_nothing_there_means_nothing_to_do_and_nothing_is_read(self) -> None:
        for _ in range(20):
            self.assertIsNone(self.watcher.poll())
        self.assertEqual(self.reads, 0)

    def test_a_fresh_request_is_handed_over_once(self) -> None:
        self.now += 5
        self.write(10)

        first = self.watcher.poll()

        self.assertEqual(first, PlayNowRequest(10, "audio", "story.mp3", self.now))
        self.assertIsNone(self.watcher.poll())
        self.assertIsNone(self.watcher.poll())

    def test_an_unchanged_file_is_not_opened_again(self) -> None:
        self.now += 5
        self.write(10)
        for _ in range(100):
            self.watcher.poll()

        self.assertEqual(self.reads, 1)

    def test_the_same_request_written_again_is_not_acted_on_twice(self) -> None:
        self.now += 5
        self.write(10)
        self.assertIsNotNone(self.watcher.poll())

        self.write(10)  # a new file with the same id: a replay
        self.assertIsNone(self.watcher.poll())

    def test_an_older_id_is_not_acted_on(self) -> None:
        self.now += 5
        self.write(10)
        self.assertIsNotNone(self.watcher.poll())

        self.write(9)
        self.assertIsNone(self.watcher.poll())

    def test_a_newer_request_is_acted_on(self) -> None:
        self.now += 5
        self.write(10)
        self.watcher.poll()

        self.write(11, kind="video", target="Show/ep1.mkv")
        request = self.watcher.poll()

        self.assertEqual((request.id, request.kind, request.target), (11, "video", "Show/ep1.mkv"))

    def test_what_was_left_from_before_the_service_started_is_old_news(self) -> None:
        self.write(10, created_at=self.now - 60)  # pressed while the player was off
        self.now += 5
        late_watcher = PlayNowWatcher(self.path, clock=lambda: self.now)

        self.assertIsNone(late_watcher.poll())
        self.assertIsNone(late_watcher.poll())

    def test_a_request_just_after_the_start_counts(self) -> None:
        self.write(10, created_at=self.now + 0.2)
        self.now += 0.5

        self.assertIsNotNone(self.watcher.poll())

    def test_a_request_that_has_waited_too_long_is_dropped(self) -> None:
        self.write(10, created_at=self.now + 1)
        self.now += 1 + player_control.PLAY_NOW_MAX_AGE_SECONDS + 1  # the loop was busy for half a minute

        self.assertIsNone(self.watcher.poll())
        self.write(11, created_at=self.now - 5)
        self.assertEqual(self.watcher.poll().id, 11)

    def test_the_wait_that_is_allowed_can_be_set(self) -> None:
        watcher = PlayNowWatcher(self.path, clock=lambda: self.now, max_age=2.0)
        self.write(10, created_at=self.now + 1)
        self.now += 4

        self.assertIsNone(watcher.poll())

    def test_a_file_that_is_not_a_request_is_ignored_and_a_good_one_after_it_is_not(self) -> None:
        self.path.write_text("not json", encoding="utf-8")
        self.assertIsNone(self.watcher.poll())
        self.write(10, created_at=self.now + 1)
        self.now += 2

        self.assertEqual(self.watcher.poll().id, 10)

    def test_requests_with_bad_fields_are_ignored(self) -> None:
        self.now += 5
        for number, (kind, target, created_at) in enumerate(
            (("photo", "a", None), ("audio", "../x", None), ("audio", "story.mp3", float("nan")), ("book", "a/b", None)), start=1
        ):
            with self.subTest(kind=kind, target=target):
                self.write(number, created_at=created_at, kind=kind, target=target)
                self.assertIsNone(self.watcher.poll())

    def test_a_request_after_the_file_was_removed_is_found(self) -> None:
        self.now += 5
        self.write(10)
        self.watcher.poll()
        self.path.unlink()
        self.assertIsNone(self.watcher.poll())

        self.write(11)
        self.assertEqual(self.watcher.poll().id, 11)

    def test_it_asks_the_disk_once_per_poll_when_nothing_changes(self) -> None:
        self.now += 5
        self.write(10)
        self.watcher.poll()
        calls: list[object] = []
        real_stat = os.stat

        def counting(target, *args, **kwargs):
            calls.append(target)
            return real_stat(target, *args, **kwargs)

        with patch.object(os, "stat", counting):
            for _ in range(10):
                self.watcher.poll()

        self.assertEqual(len(calls), 10)


class HandlePlayNowTest(PlayNowEnvironment):
    """handle_play_now by itself, with a stand-in for the player."""

    class FakePlayback:
        def __init__(self, quiet: QuietStatus | None = None) -> None:
            self.session = None
            self.is_playing = False
            self.started: list = []
            self._quiet = quiet or QuietStatus()

        def quiet_status(self) -> QuietStatus:
            return self._quiet

        def start(self, session, client) -> None:
            self.session = session
            self.is_playing = True
            self.started.append((session, client))

    def setUp(self) -> None:
        super().setUp()
        patcher = patch.object(local_media, "probe_duration", return_value=30.0)  # no GStreamer here
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, kind: str, target: str) -> PlayNowRequest:
        return PlayNowRequest(1, kind, target, 0.0)

    def test_the_card_it_stands_for_is_named_after_the_item(self) -> None:
        a = display_service.card_for_play_now(self.request("audio", "Bedtime"))
        again = display_service.card_for_play_now(PlayNowRequest(99, "audio", "Bedtime", 5.0))
        other = display_service.card_for_play_now(self.request("audio", "story.mp3"))
        same_name_as_a_book = display_service.card_for_play_now(self.request("book", "Bedtime"))

        self.assertEqual((a.action, a.target, a.label), (ACTION_LOCAL, "Bedtime", ""))
        self.assertEqual(a.uid, again.uid)
        self.assertNotEqual(a.uid, other.uid)
        self.assertNotEqual(a.uid, same_name_as_a_book.uid)
        self.assertEqual(same_name_as_a_book.action, ACTION_ABS)

    def test_its_uid_can_never_be_the_uid_of_a_real_card(self) -> None:
        for kind, target in (("audio", "Bedtime"), ("book", "li_abc"), ("game", "nes/a.nes"), ("video", "a.mp4")):
            card = display_service.card_for_play_now(self.request(kind, target))
            self.assertEqual(normalize_uid(card.uid), "")
            self.assertTrue(card.uid.startswith("PLAYNOW-"))

    def test_each_kind_becomes_the_card_action_that_starts_it(self) -> None:
        self.assertEqual(
            [display_service.card_for_play_now(self.request(kind, "x")).action for kind in ("audio", "book", "game", "video")],
            [ACTION_LOCAL, ACTION_ABS, ACTION_GAME, ACTION_VIDEO],
        )
        self.assertIsNone(display_service.card_for_play_now(self.request("photo", "x")))

    def test_an_unknown_kind_does_nothing(self) -> None:
        results: queue.SimpleQueue = queue.SimpleQueue()

        self.assertEqual(
            display_service.handle_play_now(self.request("photo", "x"), self.FakePlayback(), results, False), (None, False)
        )
        self.assertTrue(results.empty())

    def test_audio_is_loaded_on_a_worker_as_for_a_card(self) -> None:
        results: queue.SimpleQueue = queue.SimpleQueue()
        playback = self.FakePlayback()

        overlay, started = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)
        result = results.get(timeout=5)

        self.assertEqual((overlay, started), (display_service.BOOK_LOADING_FRAME, True))
        self.assertIsNone(result.error_frame)
        self.assertEqual((result.session.title, result.session.library_item_id), ("story", "local:story.mp3"))
        self.assertEqual(len(playback.started), 1)

    def test_a_game_goes_to_the_tv_hand_over_not_to_a_worker(self) -> None:
        results: queue.SimpleQueue = queue.SimpleQueue()
        handed_over: list[NfcCard] = []

        outcome = display_service.handle_play_now(
            self.request("game", "nes/Mario (USA).nes"), self.FakePlayback(), results, False, on_tv_card=handed_over.append
        )

        self.assertEqual(outcome, (None, False))
        self.assertEqual([(card.action, card.target) for card in handed_over], [(ACTION_GAME, "nes/Mario (USA).nes")])
        self.assertTrue(results.empty())

    def test_a_game_with_no_tv_mode_says_so(self) -> None:
        overlay, started = display_service.handle_play_now(
            self.request("game", "nes/Mario (USA).nes"), self.FakePlayback(), queue.SimpleQueue(), False
        )

        self.assertEqual(overlay, TwoLineFrame("Can't start", "TV mode is not on"))
        self.assertFalse(started)

    def test_nothing_starts_while_another_load_is_running(self) -> None:
        results: queue.SimpleQueue = queue.SimpleQueue()

        self.assertEqual(
            display_service.handle_play_now(self.request("audio", "story.mp3"), self.FakePlayback(), results, True), (None, False)
        )
        self.assertTrue(results.empty())

    def test_quiet_hours_refuse_it_with_the_frame_a_card_gets(self) -> None:
        playback = self.FakePlayback(QuietStatus(True, datetime(2026, 12, 9, 5, 0)))
        results: queue.SimpleQueue = queue.SimpleQueue()

        overlay, started = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)

        self.assertEqual(overlay, display_service.quiet_frame(QuietStatus(True, datetime(2026, 12, 9, 5, 0))))
        self.assertFalse(started)
        self.assertTrue(results.empty())

    def test_the_item_that_is_already_playing_is_left_alone(self) -> None:
        playback = self.FakePlayback()
        playback.session = SimpleNamespace(id="nfc:04A1B2C3", library_item_id="local:story.mp3")  # started by a real card
        playback.is_playing = True
        results: queue.SimpleQueue = queue.SimpleQueue()

        outcome = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)

        self.assertEqual(outcome, (None, False))
        self.assertTrue(results.empty())

    def test_a_book_that_is_already_playing_is_left_alone(self) -> None:
        playback = self.FakePlayback()
        playback.session = SimpleNamespace(id="li_abc", library_item_id="li_abc")  # started from the menu
        playback.is_playing = True

        outcome = display_service.handle_play_now(self.request("book", "li_abc"), playback, queue.SimpleQueue(), False)

        self.assertEqual(outcome, (None, False))

    def test_a_paused_item_is_started_again_as_a_card_would(self) -> None:
        playback = self.FakePlayback()
        playback.session = SimpleNamespace(id="nfc:04A1B2C3", library_item_id="local:story.mp3")
        playback.is_playing = False
        results: queue.SimpleQueue = queue.SimpleQueue()

        _overlay, started = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)

        self.assertTrue(started)
        results.get(timeout=5)

    def test_another_item_replaces_the_one_that_is_playing(self) -> None:
        playback = self.FakePlayback()
        playback.session = SimpleNamespace(id="nfc:04A1B2C3", library_item_id="local:Bedtime")
        playback.is_playing = True
        results: queue.SimpleQueue = queue.SimpleQueue()

        _overlay, started = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)
        result = results.get(timeout=5)

        self.assertTrue(started)
        self.assertEqual(result.session.library_item_id, "local:story.mp3")

    def test_the_same_item_started_twice_by_the_button_is_loaded_once(self) -> None:
        playback = self.FakePlayback()
        results: queue.SimpleQueue = queue.SimpleQueue()
        display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)
        results.get(timeout=5)

        outcome = display_service.handle_play_now(self.request("audio", "story.mp3"), playback, results, False)

        self.assertEqual(outcome, (None, False))
        self.assertEqual(len(playback.started), 1)

    def test_taps_of_real_cards_still_work_after_sharing_the_code(self) -> None:
        from playbox import nfc_cards

        nfc_cards.upsert_card(NfcCard("0102", "A", "local", "story.mp3"))
        uids: queue.SimpleQueue = queue.SimpleQueue()
        uids.put("0102")
        results: queue.SimpleQueue = queue.SimpleQueue()
        playback = self.FakePlayback()

        overlay, started = display_service.handle_nfc_scans(uids, playback, results, False)
        result = results.get(timeout=5)

        self.assertEqual((overlay, started), (display_service.BOOK_LOADING_FRAME, True))
        self.assertEqual((result.session.title, result.session.id), ("A", "nfc:0102"))


def playing_session() -> SimpleNamespace:
    """What the loop reads of a session that was started by a card some time ago."""
    return SimpleNamespace(
        id="nfc:04A1", library_item_id="local:story.mp3", title="story", author="", duration=30.0, chapters=[], tracks=[]
    )


class InlineThread:
    """Runs its target when started, so a worker's answer is queued before the loop's next pass (no races in these tests)."""

    def __init__(self, target=None, daemon=None, **_ignored) -> None:
        self.target = target

    def start(self) -> None:
        self.target()


class TimedSession(FakeSession):
    """A game or video that lasts `lasts` seconds of the loop's clock and then ends by itself."""

    lasts = 15.0
    began: float | None = None

    def step(self, now: float, events) -> TvStep:
        self.steps += 1
        if self.began is None:
            self.began = now
        return TvStep(TwoLineFrame("Playing on TV", "Exit: Start + Select"), finished=now - self.began >= self.lasts)


class PlayNowLoopCase(LoopCase):
    """The real display loop with a stand-in player, on a virtual clock. Workers run inline; sessions are fakes."""

    run_seconds = 40.0

    def setUp(self) -> None:
        super().setUp()
        self.games, self.videos = self.root / "games", self.root / "videos"
        patcher = patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": str(self.games), "PLAYBOX_VIDEOS_DIR": str(self.videos)})
        patcher.start()
        self.addCleanup(patcher.stop)
        put_things_away(self.root)
        self.starts: list = []
        self.playing_after_start = False
        self.sessions: list[TimedSession] = []
        self.make_session = self.fake_session
        self.playback.start.side_effect = self.record_start
        real_begin = display_service.begin_tv_session
        patches = [
            patch.object(display_service, "threading", SimpleNamespace(Thread=InlineThread)),
            patch.object(local_media, "probe_duration", return_value=30.0),
            patch.object(display_service, "begin_tv_session", side_effect=lambda *a, **k: real_begin(*a, create=self.make_session, **k)),
            patch.object(display_service.background_services, "pause_in_background"),
            patch.object(display_service.background_services, "resume_in_background"),
            patch.object(display_service.background_services, "resume_background_services"),
        ]
        for started in patches:
            started.start()
            self.addCleanup(started.stop)

    def fake_session(self, item) -> TimedSession:
        session = TimedSession(item)
        session.kind = item.kind
        self.sessions.append(session)
        return session

    def record_start(self, session, client) -> None:
        self.starts.append(session)
        if self.playing_after_start:
            self.playback.session = session
            self.playback.is_playing = True

    def ask(self, seconds: float, kind: str, target: str) -> None:
        """The setup page's button being pressed `seconds` into the run (it skips the page's own checks)."""
        self.clock.at(seconds, lambda: queue_play_now(kind, target, now=self.clock.time()))

    def tops(self) -> list[str]:
        return [getattr(frame, "top", "") for frame in self.display.frames]

    def bottoms(self) -> list[str]:
        return [getattr(frame, "bottom", "") for frame in self.display.frames]

    def started_ids(self) -> list[str]:
        return [session.library_item_id for session in self.starts]


class AudioThroughTheLoopTest(PlayNowLoopCase):
    def test_a_request_for_audio_starts_it_through_the_path_a_card_uses(self) -> None:
        cards: list[NfcCard] = []
        real = display_service.play_card_result
        self.ask(10, "audio", "Bedtime")

        with patch.object(display_service, "play_card_result", side_effect=lambda card, playback: cards.append(card) or real(card, playback)):
            self.run_loop()

        self.assertFalse(self.config.nfc_enabled)  # the button does not need the card reader to be switched on
        self.assertEqual(self.started_ids(), ["local:Bedtime"])
        session = self.starts[0]
        self.assertEqual(session.title, "Bedtime")
        self.assertTrue(session.id.startswith("nfc:PLAYNOW-"), session.id)
        self.assertEqual([(card.action, card.target, card.label) for card in cards], [(ACTION_LOCAL, "Bedtime", "")])

    def test_the_screen_shows_what_it_shows_for_a_card(self) -> None:
        self.ask(10, "audio", "story.mp3")

        self.run_loop()

        self.assertIn(display_service.BOOK_LOADING_FRAME.top, self.tops())
        self.assertEqual(self.started_ids(), ["local:story.mp3"])

    def test_nothing_starts_without_a_request(self) -> None:
        self.run_loop()

        self.assertEqual(self.starts, [])
        self.assertNotIn(display_service.BOOK_LOADING_FRAME.top, self.tops())

    def test_the_place_where_listening_stopped_is_used_as_for_a_card(self) -> None:
        self.store.save("local:Bedtime", 12.0, 30.0, now=1.0)
        self.ask(10, "audio", "Bedtime")

        self.run_loop()

        self.assertEqual(self.starts[0].current_time, 12.0)

    def test_a_second_press_of_the_same_request_is_acted_on_once(self) -> None:
        self.ask(10, "audio", "story.mp3")
        # The same request again, a moment later (the file touched, its id unchanged): a replay of one already handled.
        self.clock.at(20, lambda: play_now_path().write_text(play_now_path().read_text(encoding="utf-8") + "\n", encoding="utf-8"))

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3"])  # the player here never reports "playing", so only the id stops a replay

    def test_the_same_request_rewritten_with_a_new_file_is_acted_on_once(self) -> None:
        self.ask(10, "audio", "story.mp3")

        def rewrite() -> None:
            content = play_now_path().read_text(encoding="utf-8")
            replacement = play_now_path().with_name("copy.json")
            replacement.write_text(content, encoding="utf-8")
            replacement.replace(play_now_path())

        self.clock.at(20, rewrite)

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3"])

    def test_two_different_requests_each_start(self) -> None:
        self.ask(10, "audio", "story.mp3")
        self.ask(20, "audio", "Bedtime")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3", "local:Bedtime"])

    def test_a_request_left_from_before_the_service_started_is_ignored(self) -> None:
        queue_play_now("audio", "Bedtime", now=self.clock.time() - 3600)  # pressed while the player was off
        self.ask(10, "audio", "story.mp3")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3"])

    def test_the_item_that_is_playing_is_not_started_again(self) -> None:
        self.playing_after_start = True
        self.ask(10, "audio", "story.mp3")
        self.ask(20, "audio", "story.mp3")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3"])

    def test_another_item_replaces_the_one_that_is_playing(self) -> None:
        self.playing_after_start = True
        self.ask(10, "audio", "story.mp3")
        self.ask(20, "audio", "Bedtime")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3", "local:Bedtime"])
        self.assertEqual(self.playback.session.library_item_id, "local:Bedtime")

    def test_an_item_that_is_gone_shows_the_card_message_and_starts_nothing(self) -> None:
        self.ask(10, "audio", "vanished.mp3")

        self.run_loop()

        self.assertEqual(self.starts, [])
        self.assertIn("Check card setup", self.bottoms())

    def test_quiet_hours_refuse_it_as_they_refuse_a_card(self) -> None:
        self.playback.quiet_status.return_value = QuietStatus(True, datetime(2026, 12, 9, 5, 0))
        self.ask(10, "audio", "story.mp3")

        self.run_loop()

        self.assertEqual(self.starts, [])
        self.assertIn("Quiet time", self.tops())

    def test_a_request_during_quiet_hours_does_not_wait_and_start_when_they_end(self) -> None:
        self.playback.quiet_status.return_value = QuietStatus(True, datetime(2026, 12, 9, 5, 0))
        self.clock.at(25, lambda: setattr(self.playback.quiet_status, "return_value", QuietStatus()))
        self.ask(10, "audio", "story.mp3")

        self.run_loop()

        self.assertEqual(self.starts, [])


class DeferredThread:
    """Holds its target until the test lets it run, so a load can take as long as the test wants."""

    waiting: list = []

    def __init__(self, target=None, daemon=None, **_ignored) -> None:
        self.target = target

    def start(self) -> None:
        DeferredThread.waiting.append(self.target)


class LongLoadThroughTheLoopTest(PlayNowLoopCase):
    run_seconds = 240.0

    def setUp(self) -> None:
        super().setUp()
        DeferredThread.waiting = []
        patcher = patch.object(display_service, "threading", SimpleNamespace(Thread=DeferredThread))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_the_load(self) -> None:
        for target in DeferredThread.waiting:
            target()

    def test_the_loading_message_stays_up_for_as_long_as_the_load_takes(self) -> None:
        # A book that is still being downloaded can take many minutes; the message used to run out after 60 seconds and
        # let the screen underneath show for a moment before coming back.
        loading = display_service.BOOK_LOADING_FRAME.top
        self.ask(10, "audio", "story.mp3")
        self.clock.at(200, self.run_the_load)

        self.run_loop()

        tops = self.tops()
        first = tops.index(loading)
        last = len(tops) - 1 - tops[::-1].index(loading)
        self.assertGreater(last - first, 100)  # it was up for minutes, not for one minute
        self.assertEqual(set(tops[first : last + 1]), {loading}, "another screen showed while the book was loading")
        self.assertEqual(self.started_ids(), ["local:story.mp3"])  # and the book started when the load ended
        self.assertNotEqual(tops[-1], loading)  # without the message staying up afterwards


class BooksThroughTheLoopTest(PlayNowLoopCase):
    def test_a_stored_book_plays_the_way_an_audiobookshelf_card_does(self) -> None:
        write_stored_book(self.media, "li_book1")
        self.ask(10, "book", "li_book1")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["li_book1"])
        session = self.starts[0]
        self.assertEqual(session.title, "Stored Book")
        self.assertTrue(session.id.startswith("nfc-abs:li_book1:PLAYNOW-"), session.id)

    def test_a_book_that_is_not_stored_is_downloaded_first_then_played(self) -> None:
        self.config = AppConfig("https://books.example.com", "token")
        remote = Mock()
        downloaded = PlaybackSession(
            id="x", library_item_id="li_book2", title="Fresh Book", author="", duration=60.0, current_time=0.0, cover_url="",
            tracks=[AudioTrack(index=1, start_offset=0.0, duration=60.0, url="file:///x.mp3", title="One")],
            chapters=[Chapter(index=1, title="One", start=0.0, end=60.0)],
        )
        self.ask(10, "book", "li_book2")

        with (
            patch.object(display_service, "client_from_config", return_value=remote),
            patch.object(display_service, "download_abs_item", return_value=downloaded) as download,
            patch.object(display_service, "start_book_load_worker"),
        ):
            self.run_loop()

        download.assert_called_once_with(remote, "li_book2")
        self.assertEqual(self.started_ids(), ["li_book2"])
        self.assertTrue(self.starts[0].id.startswith("nfc-abs:li_book2:PLAYNOW-"), self.starts[0].id)

    def test_a_book_that_is_not_stored_and_no_server_shows_where_to_set_it_up(self) -> None:
        self.ask(10, "book", "li_book3")

        with patch.object(display_service, "download_abs_item") as download:
            self.run_loop()

        download.assert_not_called()
        self.assertEqual(self.starts, [])
        self.assertIn(display_service.setup_address_frame().top, self.tops())

    def test_a_book_that_is_playing_is_not_started_again(self) -> None:
        write_stored_book(self.media, "li_book1")
        self.playing_after_start = True
        self.ask(10, "book", "li_book1")
        self.ask(20, "book", "li_book1")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["li_book1"])


class TvThroughTheLoopTest(PlayNowLoopCase):
    def test_a_game_starts_a_tv_session_as_its_card_would(self) -> None:
        self.ask(10, "game", "nes/Mario (USA).nes")

        self.run_loop()

        self.assertEqual(len(self.sessions), 1)
        session = self.sessions[0]
        self.assertTrue(session.item.path.endswith("nes/Mario (USA).nes"))
        self.assertEqual((session.item.kind, session.item.system, session.item.title), ("game", "nes", "Mario"))
        self.assertEqual((session.started, session.stopped), (1, 1))
        self.assertIn("Starting", self.tops())
        self.assertIn("Playing on TV", self.tops())
        self.assertEqual(self.starts, [])  # no audio is started for it

    def test_a_video_starts_a_tv_session(self) -> None:
        self.ask(10, "video", "Show/ep1.mkv")

        self.run_loop()

        self.assertEqual([(s.item.kind, s.item.title) for s in self.sessions], [("video", "Show: ep1")])
        self.assertEqual(self.sessions[0].started, 1)

    def test_the_setup_page_is_stopped_for_the_session_and_started_when_it_ends(self) -> None:
        self.ask(10, "game", "nes/Mario (USA).nes")

        self.run_loop()

        display_service.background_services.pause_in_background.assert_called_once()
        display_service.background_services.resume_in_background.assert_called()

    def test_audio_that_is_playing_is_handed_over_to_the_tv_as_for_a_card(self) -> None:
        self.playback.session = playing_session()
        self.playback.is_playing = True
        self.ask(10, "game", "nes/Mario (USA).nes")

        with patch.object(display_service, "free_the_pi_for_tv") as freed:
            self.run_loop()

        freed.assert_called_once()
        self.assertEqual(len(self.sessions), 1)

    def test_a_game_that_is_turned_off_does_not_start_and_says_so(self) -> None:
        self.config = AppConfig(games_enabled=False)
        self.ask(10, "game", "nes/Mario (USA).nes")

        self.run_loop()

        self.assertEqual(self.sessions, [])
        self.assertIn("Games are turned off", self.bottoms())

    def test_video_that_is_turned_off_does_not_start_but_a_game_still_does(self) -> None:
        self.config = AppConfig(video_enabled=False)
        self.ask(10, "video", "Show/ep1.mkv")
        self.ask(20, "game", "nes/Mario (USA).nes")

        self.run_loop()

        self.assertEqual([s.item.kind for s in self.sessions], ["game"])
        self.assertIn("Video is turned off", self.bottoms())

    def test_quiet_hours_refuse_a_game(self) -> None:
        self.playback.quiet_status.return_value = QuietStatus(True, datetime(2026, 12, 9, 5, 0))
        self.ask(10, "game", "nes/Mario (USA).nes")

        self.run_loop()

        self.assertEqual(self.sessions, [])
        self.assertIn("Quiet time", self.tops())

    def test_a_game_file_that_is_gone_says_so(self) -> None:
        self.ask(10, "game", "nes/gone.nes")

        self.run_loop()

        self.assertEqual(self.sessions, [])
        self.assertIn("Game file missing", self.bottoms())

    def test_a_video_file_that_is_gone_says_so(self) -> None:
        self.ask(10, "video", "Show/gone.mkv")

        self.run_loop()

        self.assertIn("Video file missing", self.bottoms())

    def test_with_no_tv_connected_it_says_so_and_the_audio_keeps_playing(self) -> None:
        self.make_session = None  # the real session, whose start checks the HDMI port first
        self.playback.session = playing_session()
        self.playback.is_playing = True
        self.ask(10, "game", "nes/Mario (USA).nes")

        with patch.object(tv_catalog, "hdmi_connected", return_value=False), patch.object(display_service, "free_the_pi_for_tv") as freed:
            self.run_loop()

        self.assertIn("No TV found", self.bottoms())
        freed.assert_not_called()  # the audiobook and the setup page were left alone
        self.playback.pause.assert_not_called()
        display_service.background_services.pause_in_background.assert_not_called()

    def test_a_request_during_a_game_is_dropped_and_does_not_start_when_the_game_ends(self) -> None:
        self.ask(10, "game", "nes/Mario (USA).nes")  # lasts about 15 s
        self.ask(18, "audio", "story.mp3")
        self.ask(19, "game", "nes/Mario (USA).nes")
        self.ask(20, "video", "Show/ep1.mkv")

        self.run_loop()

        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(self.sessions[0].stopped, 1)
        self.assertEqual(self.starts, [])
        self.assertGreater(self.clock.elapsed(), 39)  # it ran to the end of the test, so there was time for a late start

    def test_after_a_game_a_new_request_is_acted_on_again(self) -> None:
        self.ask(10, "game", "nes/Mario (USA).nes")
        self.ask(18, "audio", "Bedtime")  # dropped
        self.ask(30, "audio", "story.mp3")

        self.run_loop()

        self.assertEqual(self.started_ids(), ["local:story.mp3"])


class CostOfWatchingTest(PlayNowLoopCase):
    """What the loop pays for watching the request file, counted over a run of about 200 passes (30 s at 0.14 s)."""

    run_seconds = 30.0

    def watch(self) -> SimpleNamespace:
        """Run the loop and count what the display service does about the request file (not what the page does)."""
        path = os.fspath(play_now_path())
        counts = SimpleNamespace(polls=0, stats=0, reads=0, handled=0, passes=0)
        watching: list[bool] = []
        real_stat, real_read = os.stat, player_control.read_play_now

        class CountingWatcher(PlayNowWatcher):
            def poll(me):
                counts.polls += 1
                watching.append(True)
                try:
                    return super().poll()
                finally:
                    watching.pop()

        def counting_stat(target, *args, **kwargs):
            if watching and isinstance(target, (str, bytes, os.PathLike)) and os.fspath(target) == path:
                counts.stats += 1
            return real_stat(target, *args, **kwargs)

        def counting_read(*args, **kwargs):
            if watching:
                counts.reads += 1
            return real_read(*args, **kwargs)

        with (
            patch.object(os, "stat", counting_stat),
            patch.object(player_control, "read_play_now", side_effect=counting_read),
            patch.object(display_service, "PlayNowWatcher", CountingWatcher),
            patch.object(display_service, "handle_play_now", wraps=display_service.handle_play_now) as handled,
            patch.object(display_service, "handle_nfc_scans", wraps=display_service.handle_nfc_scans) as passes,
        ):
            self.run_loop()
        counts.handled, counts.passes = handled.call_count, passes.call_count
        return counts

    def test_with_no_request_a_pass_costs_one_stat_and_nothing_else(self) -> None:
        counts = self.watch()

        self.assertGreater(counts.passes, 100)
        self.assertEqual(counts.polls, counts.passes)  # one look at the file per pass of the loop
        self.assertEqual(counts.stats, counts.polls)  # and a look is one stat
        self.assertEqual((counts.reads, counts.handled), (0, 0))
        self.assertEqual(self.starts, [])
        self.assertFalse(play_now_path().exists())  # nothing written either

    def test_a_request_that_has_been_handled_costs_no_more_reads(self) -> None:
        self.ask(5, "audio", "story.mp3")

        counts = self.watch()

        self.assertEqual((counts.reads, counts.handled), (1, 1))  # opened once, handled once, in about 200 passes
        self.assertEqual(counts.stats, counts.polls)
        self.assertEqual(self.started_ids(), ["local:story.mp3"])

    def test_the_loop_stays_as_cheap_with_a_game_running(self) -> None:
        self.ask(5, "game", "nes/Mario (USA).nes")

        def long_session(item):
            session = self.fake_session(item)
            session.lasts = 100.0
            return session

        self.make_session = long_session
        counts = self.watch()

        self.assertEqual((counts.reads, counts.handled), (1, 1))
        # While a session runs the loop steps four times a second; it looks at the file once per step, no more.
        self.assertGreater(self.sessions[0].steps, 50)
        self.assertEqual(counts.polls, counts.passes + self.sessions[0].steps)
        self.assertEqual(counts.stats, counts.polls)


if __name__ == "__main__":
    unittest.main()


class StaleWebCommandTest(unittest.TestCase):
    """A play/pause/volume/shutdown command left in the file while the display service was down must not run later."""

    def test_old_commands_are_dropped_and_fresh_ones_kept(self) -> None:
        import tempfile
        from unittest import mock

        from playbox import player_control

        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"PLAYBOX_STATE_DIR": folder}):
            player_control.write_command_data([
                {"action": "shutdown", "id": "old", "created_at": 1000.0},
                {"action": "pause", "id": "fresh", "created_at": 1950.0},
                {"action": "volume", "value": 40, "id": "no-time"},
            ])
            commands = player_control.consume_web_player_commands(now=2000.0)
            self.assertEqual([command.action for command in commands], ["pause", "volume"])
            self.assertEqual(player_control.consume_web_player_commands(now=2000.0), [])  # the file was emptied
