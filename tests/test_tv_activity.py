"""The shared record of what the TV is doing: written by the display service, read by the setup page."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import tv_activity as ta


class TvActivityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = Path(self.tmp.name) / ta.ACTIVITY_NAME

    def read(self, running: bool = True, boot: str = "boot-1"):
        return ta.read(is_running=lambda pid: running, boot_id=lambda: boot)

    def test_nothing_is_playing_until_something_is_published(self) -> None:
        self.assertIsNone(self.read())

    def test_a_published_game_or_video_is_read_back(self) -> None:
        with patch.object(ta, "current_boot_id", return_value="boot-1"):
            ta.publish("video", "Toy Story 2", pid=4242, now=100.0)
        activity = self.read()
        self.assertEqual((activity.kind, activity.title, activity.since), ("video", "Toy Story 2", 100.0))
        self.assertEqual(json.loads(self.path.read_text())["pid"], 4242)

    def test_it_is_written_with_this_process_as_the_owner_by_default(self) -> None:
        ta.publish("game", "Mario")
        self.assertEqual(json.loads(self.path.read_text())["pid"], os.getpid())
        self.assertEqual(ta.read().title, "Mario")  # the real pid check: this process is running

    def test_clearing_removes_it_and_clearing_nothing_is_fine(self) -> None:
        ta.publish("game", "Mario")
        ta.clear()
        self.assertFalse(self.path.exists())
        ta.clear()

    def test_a_record_whose_display_service_is_gone_does_not_count(self) -> None:
        ta.publish("video", "Film", pid=999999)
        self.assertIsNone(self.read(running=False))

    def test_a_record_from_before_the_last_restart_does_not_count(self) -> None:
        with patch.object(ta, "current_boot_id", return_value="boot-1"):
            ta.publish("video", "Film", pid=1)
        self.assertIsNotNone(self.read(boot="boot-1"))
        self.assertIsNone(self.read(boot="boot-2"))

    def test_boots_that_cannot_be_told_apart_do_not_hide_a_running_game(self) -> None:
        with patch.object(ta, "current_boot_id", return_value=""):
            ta.publish("game", "Mario", pid=1)
        self.assertIsNotNone(self.read(boot="boot-2"))  # a development machine has no boot id

    def test_damaged_or_foreign_records_are_nothing(self) -> None:
        for text in ("not json", "[]", json.dumps({"kind": "audiobook", "pid": 1}), json.dumps({"kind": "game", "pid": "x"})):
            self.path.write_text(text)
            self.assertIsNone(self.read(), text)

    def test_an_unknown_kind_is_recorded_as_a_video(self) -> None:
        ta.publish("movie", "Film", pid=1)
        self.assertEqual(json.loads(self.path.read_text())["kind"], "video")

    def test_a_very_long_title_is_cut(self) -> None:
        ta.publish("game", "x" * 1000, pid=1)
        self.assertEqual(len(json.loads(self.path.read_text())["title"]), 200)

    def test_publishing_never_raises(self) -> None:
        with patch.object(ta, "ensure_storage_directory", side_effect=OSError("read-only")), patch("builtins.print") as shown:
            ta.publish("game", "Mario")
        self.assertIn("Could not record", shown.call_args[0][0])

    def test_the_words_for_a_parent(self) -> None:
        video = ta.TvActivity("video", "Toy Story 2")
        self.assertEqual(video.describe(), "A video is playing on the TV: Toy Story 2.")
        self.assertEqual(ta.TvActivity("game", "").describe(), "A game is playing on the TV.")
        self.assertEqual(ta.TvActivity("game", "Super Mario Bros.").describe(), "A game is playing on the TV: Super Mario Bros.")
        self.assertEqual(ta.TvActivity("video", "  Up!  ").describe(), "A video is playing on the TV: Up!")
        message = ta.busy_message(video)
        self.assertIn("A video is playing on the TV", message)
        self.assertIn("Stop", message)
        self.assertIn("heavy", message)

    def test_pid_checks(self) -> None:
        self.assertTrue(ta.pid_is_running(os.getpid()))
        self.assertFalse(ta.pid_is_running(0))
        self.assertFalse(ta.pid_is_running(-5))
        with patch.object(os, "kill", side_effect=PermissionError):
            self.assertTrue(ta.pid_is_running(1))  # exists, not ours
        with patch.object(os, "kill", side_effect=ProcessLookupError):
            self.assertFalse(ta.pid_is_running(12345))


if __name__ == "__main__":
    unittest.main()
