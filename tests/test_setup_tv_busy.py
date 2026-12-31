"""The setup page while a game or video plays on the TV: it stays up, but refuses the heavy jobs.

The player must be controllable remotely at all times, so Reboot, Shut down and Stop keep working; uploads, big
downloads and the like are refused (server side, whatever the page shows) until the game or video ends.
"""
from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from playbox import player_control, setup_server, tv_activity
from playbox.nfc_cards import ACTION_ABS, NfcCard
from tests.test_setup_tv_upload import TOKEN, ServerTestCase


class BusyCase(ServerTestCase):
    def start_tv(self, kind: str = "video", title: str = "Toy Story 2") -> None:
        tv_activity.publish(kind, title)  # owned by this very process, so it counts as running

    def end_tv(self) -> None:
        tv_activity.clear()

    def post_json(self, path: str, **fields) -> tuple[int, dict]:
        status, body, _ = self.post_form(path, {"csrf_token": TOKEN, **fields})
        try:
            return status, json.loads(body)
        except ValueError:
            return status, {"page": body}

    def queued_commands(self) -> list[str]:
        return [command.action for command in player_control.consume_web_player_commands()]


class UploadWhileBusyTests(BusyCase):
    def test_an_upload_is_refused_with_the_reason_and_nothing_is_stored(self) -> None:
        self.start_tv()
        status, data, _ = self.put("Mario.nes", b"x" * 2048)
        self.assertEqual(status, 409)
        self.assertFalse(data["ok"])
        self.assertIn("A video is playing on the TV: Toy Story 2.", data["message"])
        self.assertIn("Stop", data["message"])
        self.assertEqual([name for name in self.files_under_root() if not name.startswith("state/")], [])

    def test_the_same_upload_works_when_nothing_is_playing(self) -> None:
        status, data, _ = self.put("Mario.nes", b"x" * 2048)
        self.assertEqual(status, 200, data)
        self.start_tv()
        self.end_tv()
        status, data, _ = self.put("Zelda.nes", b"x" * 2048)
        self.assertEqual(status, 200, data)

    def test_it_works_again_the_moment_the_video_ends(self) -> None:
        self.start_tv()
        self.assertEqual(self.put("A.nes")[0], 409)
        self.end_tv()
        self.assertEqual(self.put("A.nes")[0], 200)

    def test_a_stale_page_is_still_told_to_reload_first(self) -> None:
        self.start_tv()
        status, data, _ = self.put("A.nes", token="wrong")
        self.assertEqual(status, 403)

    def test_a_leftover_record_from_a_dead_player_does_not_block_uploads(self) -> None:
        tv_activity.publish("video", "Film", pid=2**22 + 12345)  # no such process
        with patch.object(tv_activity, "pid_is_running", return_value=False):
            self.assertEqual(self.put("A.nes")[0], 200)

    def test_a_refused_upload_does_not_make_the_server_read_the_whole_file(self) -> None:
        self.start_tv()
        sock = self.raw_socket()
        sock.sendall(self.upload_head(8 * 1024 * 1024 * 1024, "Big.nes"))  # says 8 GB, sends nothing
        status, data = self.read_reply(sock)
        self.assertEqual(status, 409)


class HeavyJobsWhileBusyTests(BusyCase):
    def test_downloads_of_stored_files_are_refused(self) -> None:
        self.start_tv()
        status, body, _ = self.request("GET", "/media/download?kind=video&path=film.mp4")
        self.assertEqual(status, 409)
        self.assertIn("A video is playing on the TV", body)

    def test_downloads_are_not_blocked_by_the_busy_check_when_nothing_plays(self) -> None:
        status, _body, _ = self.request("GET", "/media/download?kind=video&path=film.mp4")
        self.assertNotEqual(status, 409)

    def test_offline_downloads_and_the_clean_up_show_the_reason_on_the_page(self) -> None:
        self.start_tv()
        with patch.object(setup_server, "DOWNLOADS") as downloads:
            for path in ("/offline/download", "/offline/clean-now"):
                status, body, _ = self.post_form(path, {"csrf_token": TOKEN, "item_id": "book1"})
                self.assertEqual(status, 200, path)
                self.assertIn('class="message error"', body, path)
                self.assertIn("heavy jobs are switched off", body, path)
            downloads.enqueue.assert_not_called()

    def test_play_now_and_bluetooth_starts_answer_json_with_409(self) -> None:
        self.start_tv()
        for path in (
            "/media/play",
            "/bluetooth/pairing/start",
            "/bluetooth/pair",
            "/bluetooth/test/start",
            "/bluetooth/mapping/start",
        ):
            status, data = self.post_json(path, kind="video", target="film.mp4", address="AA:BB")
            self.assertEqual(status, 409, path)
            self.assertTrue(data["busy"], path)
            self.assertFalse(data["ok"], path)
            self.assertIn("Stop", data["message"], path)

    def test_the_bluetooth_status_polls_are_answered_without_asking_bluetooth(self) -> None:
        self.start_tv()
        with patch.object(setup_server, "default_bluetooth_web") as web:
            for path in ("/bluetooth/devices", "/bluetooth/pairing", "/bluetooth/test", "/bluetooth/mapping"):
                status, body, _ = self.request("GET", path)
                self.assertEqual(status, 409, path)
                self.assertTrue(json.loads(body)["busy"], path)
            web.assert_not_called()

    def test_bluetooth_answers_normally_when_nothing_plays(self) -> None:
        fake = MagicMock()
        fake.get.return_value = (200, {"state": {"available": True}, "devices": []})
        with patch.object(setup_server, "default_bluetooth_web", return_value=fake):
            status, body, _ = self.request("GET", "/bluetooth/devices")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["devices"], [])

    def test_stopping_a_bluetooth_job_is_never_refused(self) -> None:
        """A test or scan that was already running must be stoppable, whatever else is going on."""
        self.start_tv()
        fake = MagicMock()
        fake.post.return_value = (200, {"ok": True, "message": "Stopped."})
        with patch.object(setup_server, "default_bluetooth_web", return_value=fake):
            for path in ("/bluetooth/pairing/stop", "/bluetooth/test/stop", "/bluetooth/mapping/cancel"):
                status, _data = self.post_json(path)
                self.assertNotEqual(status, 409, path)

    def test_refusals_need_the_page_token_like_any_other_post(self) -> None:
        self.start_tv()
        status, _body, _ = self.post_form("/offline/download", {"csrf_token": "wrong"})
        self.assertEqual(status, 403)


class SavingACardWhileBusyTests(BusyCase):
    def save(self) -> tuple[int, str, dict]:
        card = NfcCard("AABBCCDD", "", ACTION_ABS, "book1")
        with patch.object(setup_server, "save_card_from_fields", return_value=card), patch.object(
            setup_server, "listed_books", return_value=[SimpleNamespace(id="book1")]
        ), patch.object(setup_server, "DOWNLOADS") as downloads:
            result = self.post_form("/cards/save", {"csrf_token": TOKEN})
        self.downloads = downloads
        return result

    def test_the_card_is_saved_but_its_book_is_not_downloaded_now(self) -> None:
        self.start_tv("game", "Mario")
        status, body, _ = self.save()
        self.assertEqual(status, 200)
        self.assertIn("Card saved", body)
        self.assertIn("game is playing on the TV", body)
        self.downloads.enqueue.assert_not_called()

    def test_with_nothing_playing_the_book_starts_downloading_as_before(self) -> None:
        status, _body, headers = self.save()
        self.assertEqual(status, 303)
        self.downloads.enqueue.assert_called_once_with("book1")


def wait_for_call(mocked, seconds: float = 5.0) -> None:
    """The page answers first and acts right after, in the server's thread, so the answer can be here before the call is."""
    end = time.monotonic() + seconds
    while not mocked.called and time.monotonic() < end:
        time.sleep(0.01)


class RemoteControlWhileBusyTests(BusyCase):
    def test_reboot_and_shutdown_still_work(self) -> None:
        self.start_tv()
        with patch.object(setup_server, "schedule_system_reboot") as reboot:
            status, body, _ = self.post_form("/system/reboot", {"csrf_token": TOKEN})
            wait_for_call(reboot)
        self.assertEqual(status, 200)
        self.assertIn("Rebooting the playBOX", body)
        reboot.assert_called_once()
        with patch.object(setup_server, "schedule_system_shutdown") as shutdown:
            status, body, _ = self.post_form("/system/shutdown", {"csrf_token": TOKEN})
            wait_for_call(shutdown)
        self.assertEqual(status, 200)
        self.assertIn("Shutting down", body)
        shutdown.assert_called_once()
        self.assertEqual(self.queued_commands(), ["shutdown"])  # the display service ends the video and powers off

    def test_stop_asks_the_player_to_end_the_game_or_video(self) -> None:
        self.start_tv("game", "Mario")
        status, body, _ = self.post_form("/tv/stop", {"csrf_token": TOKEN})
        self.assertEqual(status, 200)
        self.assertIn("Stopping the game", body)
        self.assertEqual(self.queued_commands(), [tv_activity.STOP_COMMAND])

    def test_stop_with_nothing_playing_does_nothing(self) -> None:
        status, body, _ = self.post_form("/tv/stop", {"csrf_token": TOKEN})
        self.assertEqual(status, 200)
        self.assertIn("Nothing is playing on the TV", body)
        self.assertEqual(self.queued_commands(), [])

    def test_stop_needs_the_page_token(self) -> None:
        self.start_tv()
        status, _body, _ = self.post_form("/tv/stop", {"csrf_token": "wrong"})
        self.assertEqual(status, 403)
        self.assertEqual(self.queued_commands(), [])

    def test_light_settings_still_work(self) -> None:
        self.start_tv()
        status, _body, _ = self.post_form("/settings/click", {"csrf_token": TOKEN, "enabled": "1"})
        self.assertNotEqual(status, 409)
        self.assertNotEqual(status, 403)


class PageWhileBusyTests(BusyCase):
    def test_the_banner_and_body_class_are_in_the_page_from_the_start(self) -> None:
        self.start_tv()
        page = self.page()
        self.assertIn('<body class="tv-busy">', page)
        self.assertRegex(page, r'class="message tv-banner" data-tv-banner role="status">')
        self.assertIn("A video is playing on the TV: Toy Story 2.", page)
        self.assertIn('<form method="post" action="/tv/stop">', page)
        self.assertIn("Stop it", page)

    def test_the_title_is_escaped(self) -> None:
        self.start_tv("video", '<script>alert(1)</script>')
        page = self.page()
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_the_banner_is_hidden_when_nothing_plays(self) -> None:
        page = self.page()
        self.assertIn("<body>", page)
        self.assertRegex(page, r'data-tv-banner role="status" hidden>')

    def test_the_heavy_controls_are_marked_so_they_grey_out(self) -> None:
        page = self.page()
        self.assertIn("data-tv-heavy data-tv-upload", page)  # the upload box
        self.assertIn("<div data-bt-panel data-tv-heavy>", page)  # the Bluetooth tab
        self.assertIn("body.tv-busy [data-tv-heavy]", page)  # and the rule that greys them
        self.assertIn("function applyTvState(tv)", page)  # the page notices a game starting or ending without a reload

    def test_the_status_feed_carries_what_is_playing(self) -> None:
        status, body, _ = self.request("GET", "/player/status")
        self.assertIsNone(json.loads(body)["tv"])
        self.start_tv("game", "Mario")
        status, body, _ = self.request("GET", "/player/status")
        tv = json.loads(body)["tv"]
        self.assertEqual((tv["kind"], tv["title"]), ("game", "Mario"))
        self.assertIn("A game is playing on the TV: Mario.", tv["text"])
        self.assertIn("Stop", tv["busy"])

    def test_the_live_feed_notices_a_change_even_when_the_audiobook_did_not_change(self) -> None:
        idle = setup_server.player_status_payload(setup_server.WebPlayerStatus())
        busy = setup_server.player_status_payload(
            setup_server.WebPlayerStatus(), tv_activity.TvActivity("video", "Film")
        )
        self.assertNotEqual(
            setup_server.player_status_event_signature(idle), setup_server.player_status_event_signature(busy)
        )


class DownloadPaceTests(BusyCase):
    def test_a_running_download_crawls_while_something_plays_and_recovers_after(self) -> None:
        now = [0.0]
        playing = [False]
        pace = setup_server.pace_downloads(
            audiobook_pace=lambda: 500_000.0,
            tv_reader=lambda: object() if playing[0] else None,
            clock=lambda: now[0],
        )
        self.assertEqual(pace(), 500_000.0)
        playing[0] = True
        self.assertEqual(pace(), 500_000.0)  # not asked again yet: it looks every couple of seconds
        now[0] += 2.5
        self.assertEqual(pace(), setup_server.TV_BUSY_DOWNLOAD_BYTES_PER_SECOND)
        playing[0] = False
        now[0] += 2.5
        self.assertEqual(pace(), 500_000.0)

    def test_the_busy_check_is_not_repeated_for_every_piece_of_a_download(self) -> None:
        calls = []
        pace = setup_server.pace_downloads(
            audiobook_pace=lambda: None, tv_reader=lambda: calls.append(1), clock=lambda: 0.0
        )
        for _ in range(500):
            pace()
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    import unittest

    unittest.main()
