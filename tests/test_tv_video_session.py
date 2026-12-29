"""TV sessions, the video half: mpv, its JSON IPC socket, the menu on the TV, and the gamepad bridge it runs.

Popen, the clock, the IPC socket and the bridge are fakes. One test at the end uses a real unix socket.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import stat
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

try:
    from tests.test_tv_session import FakeClock, FakePopen, make_executable
except ImportError:  # when run with "unittest discover -s tests"
    from test_tv_session import FakeClock, FakePopen, make_executable

from playbox import tv_session as tvs
from playbox.appliance_io import InputEvent
from playbox.rotary_ui import TwoLineFrame
from playbox.tv_catalog import TvItem


class FakeIpcSocket:
    def __init__(self) -> None:
        self.sent = bytearray()
        self.incoming: deque = deque()
        self.closed = False
        self.send_limit: Optional[int] = None  # None: everything fits; 0: the buffer is full
        self.send_error: Optional[Exception] = None
        self.recv_error: Optional[Exception] = None

    def send(self, data: bytes) -> int:
        if self.send_error is not None:
            raise self.send_error
        if self.send_limit == 0:
            raise BlockingIOError()
        count = len(data) if self.send_limit is None else min(self.send_limit, len(data))
        self.sent += data[:count]
        return count

    def recv(self, size: int) -> bytes:
        if self.recv_error is not None:
            raise self.recv_error
        if self.incoming:
            return self.incoming.popleft()
        raise BlockingIOError()

    def close(self) -> None:
        self.closed = True

    def feed(self, message: Any) -> None:
        self.incoming.append((json.dumps(message) + "\n").encode())

    def commands(self) -> List[list]:
        return [json.loads(line)["command"] for line in bytes(self.sent).decode().splitlines()]


class FakeConnector:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.calls: List[str] = []
        self.socket = FakeIpcSocket()

    def __call__(self, path: str) -> FakeIpcSocket:
        self.calls.append(path)
        if self.failures > 0:
            self.failures -= 1
            raise FileNotFoundError(path)
        return self.socket


class FakeBridge:
    def __init__(self, put: Any) -> None:
        self.put = put
        self.started = 0
        self.closed = 0

    def start(self) -> None:
        self.started += 1

    def close(self) -> None:
        self.closed += 1


def highlighted(data: str) -> str:
    match = re.search(r"\[ (.+?) \]", data)
    assert match, data
    return match.group(1)


class VideoCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        patcher = mock.patch.object(tvs, "ASOUND_CARDS_PATH", str(self.tmp / "no-asound-cards"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = self.tmp / "state"
        self.clock = FakeClock()
        self.popen = FakePopen(self.clock)
        self.connector = FakeConnector()
        self.bridges: List[FakeBridge] = []
        self.mpv = make_executable(self.tmp / "bin" / "mpv")
        self.video = self.tmp / "videos" / "Bluey.mp4"
        self.video.parent.mkdir(parents=True)
        self.video.write_bytes(b"video")
        self.item = TvItem("video", "", "Bluey", str(self.video))
        self.sessions: List[tvs.TvSession] = []

    def tearDown(self) -> None:
        for session in self.sessions:
            session.stop()

    def bridge_factory(self, put: Any) -> FakeBridge:
        bridge = FakeBridge(put)
        self.bridges.append(bridge)
        return bridge

    def make(self, **overrides: Any) -> tvs.VideoSession:
        options: Dict[str, Any] = dict(
            popen=self.popen,
            hdmi_check=lambda: True,
            clock=self.clock,
            sleep=self.clock.sleep,
            state_dir=self.state,
            environ={},
            mpv_candidates=[self.mpv],
            ipc_connect=self.connector,
            gamepad_factory=self.bridge_factory,
            ipc_dir=self.tmp / "ipc",
            gst_available=lambda: False,  # the tests that use the GStreamer player say so
        )
        options.update(overrides)
        session = tvs.create_session(self.item, **options)
        self.sessions.append(session)
        return session  # type: ignore[return-value]

    def started(self, **overrides: Any) -> tvs.VideoSession:
        session = self.make(**overrides)
        session.start()
        return session

    @property
    def ipc(self) -> FakeIpcSocket:
        return self.connector.socket

    def overlays(self, overlay_id: int) -> List[list]:
        return [command for command in self.ipc.commands() if command[0] == "osd-overlay" and command[1] == overlay_id]

    def last_overlay(self, overlay_id: int) -> Optional[list]:
        found = self.overlays(overlay_id)
        return found[-1] if found else None

    def commands_named(self, name: str) -> List[list]:
        return [command for command in self.ipc.commands() if command[0] == name]

    def picture_up(self, session: tvs.VideoSession, now: float) -> None:
        self.ipc.feed({"event": "property-change", "id": 2, "name": "vo-configured", "data": True})
        session.step(now, [])


class VideoStartErrorTests(VideoCase):
    def expect_error(self, message: str, **overrides: Any) -> None:
        session = self.make(**overrides)
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), message)
        self.assertLessEqual(len(message), 28)
        self.assertEqual(self.popen.created, [])

    def test_no_tv(self) -> None:
        self.expect_error("No TV found", hdmi_check=lambda: False)

    def test_no_player_installed(self) -> None:
        self.expect_error("No video player", mpv_candidates=[str(self.tmp / "nope")])

    def test_video_file_missing(self) -> None:
        self.video.unlink()
        self.expect_error("Video file missing")

    def test_the_process_cannot_be_launched(self) -> None:
        self.popen.error = OSError(8, "Exec format error")
        session = self.make()
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "Video won't start")
        self.assertEqual(self.bridges, [])  # the bridge only runs while a video does

    def test_a_failed_launch_removes_the_private_folder_it_made(self) -> None:
        self.popen.error = OSError("no")
        session = self.make(ipc_dir=None)
        with self.assertRaises(tvs.TvStartError):
            session.start()
        leftovers = list((self.state / "tv").glob("ipc-*")) if (self.state / "tv").exists() else []
        self.assertEqual(leftovers, [])

    def test_the_mpv_binary_can_be_overridden_with_the_environment(self) -> None:
        mine = make_executable(self.tmp / "mine" / "mpv")
        session = self.make(mpv_candidates=None, environ={tvs.MPV_PATH_ENV: mine})
        self.assertEqual(session.find_mpv(), mine)


class VideoLaunchTests(VideoCase):
    def test_command_line(self) -> None:
        session = self.started()
        argv = self.popen.last.argv
        self.assertEqual(argv[0], self.mpv)
        for option in (
            "--no-config", f"--input-ipc-server={self.tmp / 'ipc' / 'mpv.sock'}", "--vo=gpu,drm", "--gpu-context=drm",
            "--profile=sw-fast", "--hwdec=auto-safe", "--fs", "--audio-device=alsa/sysdefault:CARD=vc4hdmi",
            "--audio-channels=stereo", "--volume=100", "--volume-max=100", "--osd-level=0", "--no-osc", "--no-ytdl",
            "--no-input-default-bindings", "--no-input-terminal",
        ):
            self.assertIn(option, argv)
        self.assertEqual(argv[-2:], ["--", str(self.video)])
        kwargs = self.popen.last.kwargs
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(Path(kwargs["stdout"].name), self.state / "tv" / "video.log")
        self.assertEqual((session.kind, session.title), ("video", "Bluey"))

    def test_environment_overrides(self) -> None:
        environ = {tvs.MPV_VO_ENV: "drm", tvs.MPV_HWDEC_ENV: "v4l2m2m-copy", tvs.AUDIO_DEVICE_ENV: "plughw:CARD=x,DEV=1",
                   tvs.MPV_ARGS_ENV: "--audio-delay=0.2 --sub-auto=no"}
        self.started(environ=environ)
        argv = self.popen.last.argv
        self.assertIn("--vo=drm", argv)
        self.assertIn("--hwdec=v4l2m2m-copy", argv)
        self.assertIn("--audio-device=alsa/plughw:CARD=x,DEV=1", argv)
        self.assertIn("--audio-delay=0.2", argv)
        self.assertLess(argv.index("--sub-auto=no"), argv.index("--"))

    def test_the_socket_lives_in_a_private_folder_in_the_state_dir_and_goes_away(self) -> None:
        session = self.started(ipc_dir=None)
        path = Path(self.popen.last.argv[[a.startswith("--input-ipc-server=") for a in self.popen.last.argv].index(True)]
                    .split("=", 1)[1])
        self.assertEqual(path.name, "mpv.sock")
        self.assertEqual(path.parent.parent, self.state / "tv")
        self.assertEqual(stat.S_IMODE(os.stat(path.parent).st_mode), 0o700)
        session.stop()
        self.assertFalse(path.parent.exists())

    def test_the_bridge_starts_with_the_video_and_closes_with_it(self) -> None:
        session = self.started()
        self.assertEqual(len(self.bridges), 1)
        self.assertEqual(self.bridges[0].started, 1)
        session.stop()
        self.assertEqual(self.bridges[0].closed, 1)
        session.stop()
        self.assertEqual(self.bridges[0].closed, 1)

    def test_a_bridge_that_cannot_start_does_not_stop_the_video(self) -> None:
        def broken(put: Any) -> Any:
            raise RuntimeError("no evdev")

        with self.assertLogs("playbox.tv_session", level="ERROR"):
            session = self.started(gamepad_factory=broken)
        self.assertEqual(session.step(0.0, []).frame, TwoLineFrame("Bluey", "Playing"))


class IpcConnectionTests(VideoCase):
    def test_the_first_step_connects_and_asks_mpv_to_report_pause_and_picture(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.assertEqual(self.connector.calls, [str(self.tmp / "ipc" / "mpv.sock")])
        self.assertEqual(self.ipc.commands(), [["observe_property", 1, "pause"], ["observe_property", 2, "vo-configured"]])

    def test_connecting_is_retried_every_half_second_while_mpv_starts(self) -> None:
        self.connector.failures = 2
        session = self.started()
        for now in (0.0, 0.25, 0.5, 0.75, 1.0, 1.25):
            session.step(now, [])
        self.assertEqual(len(self.connector.calls), 3)  # 0.0 fails, 0.5 fails, 1.0 works
        self.assertEqual(len(self.ipc.commands()), 2)

    def test_it_gives_up_after_thirty_seconds_but_the_video_goes_on(self) -> None:
        self.connector.failures = 10**6
        session = self.started()
        with self.assertLogs("playbox.tv_session", level="WARNING"):
            now = 0.0
            while now <= 40.0:
                step = session.step(now, [InputEvent("nav", 1)])
                now += 0.25
        calls = len(self.connector.calls)
        session.step(41.0, [])
        self.assertEqual(len(self.connector.calls), calls)
        self.assertFalse(step.finished)
        # Every step pressed the knob, so the menu is open on the e-paper at its last item (the TV overlay needs the socket).
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "[ Stop ]"))
        self.assertEqual(session.step(50.0, []).frame, TwoLineFrame("Bluey", "Playing"))  # and it closes by itself

    def test_garbage_and_replies_from_mpv_are_ignored(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.ipc.incoming.append(b"not json\n[1,2]\n")
        self.ipc.feed({"error": "success", "data": None, "request_id": 0})
        self.ipc.feed({"event": "playback-restart"})
        step = session.step(0.25, [])
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Playing"))

    def test_a_message_split_across_reads_is_put_together(self) -> None:
        session = self.started()
        session.step(0.0, [])
        text = json.dumps({"event": "property-change", "id": 1, "name": "pause", "data": True}) + "\n"
        self.ipc.incoming.append(text[:20].encode())
        session.step(0.25, [])
        self.assertEqual(session.step(0.5, []).frame, TwoLineFrame("Bluey", "Playing"))
        self.ipc.incoming.append(text[20:].encode())
        self.assertEqual(session.step(0.75, []).frame, TwoLineFrame("Bluey", "Paused"))

    def test_a_full_socket_buffer_is_flushed_later_without_losing_or_blocking(self) -> None:
        session = self.started()
        self.ipc.send_limit = 0
        session.step(0.0, [])
        self.assertEqual(self.ipc.commands(), [])
        self.ipc.send_limit = 7
        for now in (0.25, 0.5, 0.75):
            session.step(now, [])
        self.ipc.send_limit = None
        session.step(1.0, [])
        self.assertEqual(self.ipc.commands()[:2], [["observe_property", 1, "pause"], ["observe_property", 2, "vo-configured"]])

    def test_mpv_closing_the_socket_drops_the_connection_quietly(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.ipc.incoming.append(b"")
        step = session.step(0.25, [InputEvent("nav", 1)])
        self.assertTrue(self.ipc.closed)
        self.assertFalse(step.finished)
        session.step(0.5, [InputEvent("volume", 1)])  # nothing to send to, nothing breaks
        self.assertEqual(len(self.connector.calls), 1)

    def test_a_send_error_drops_the_connection_quietly(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.ipc.send_error = BrokenPipeError()
        session.step(0.25, [InputEvent("volume", 1)])
        self.assertTrue(self.ipc.closed)

    def test_a_receive_error_drops_the_connection_quietly(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.ipc.recv_error = ConnectionResetError()
        session.step(0.25, [])
        self.assertTrue(self.ipc.closed)


class HintAndPauseFrameTests(VideoCase):
    def test_the_hint_appears_with_the_picture_for_five_seconds(self) -> None:
        session = self.started()
        session.step(0.0, [])
        session.step(1.0, [])
        self.assertIsNone(self.last_overlay(2))  # no picture yet: nothing to show
        self.picture_up(session, 2.0)
        overlay = self.last_overlay(2)
        self.assertEqual(overlay[2], "ass-events")
        self.assertIn("Turn the Select knob for controls. Hold it to exit.", overlay[3])
        self.assertEqual(overlay[4:], [1280, 720])
        session.step(6.75, [])
        self.assertEqual(self.last_overlay(2)[2], "ass-events")
        session.step(7.0, [])
        self.assertEqual(self.last_overlay(2), ["osd-overlay", 2, "none", ""])

    def test_the_hint_is_shown_once_only(self) -> None:
        session = self.started()
        self.picture_up(session, 0.0)
        session.step(10.0, [])
        count = len(self.overlays(2))
        self.picture_up(session, 11.0)
        session.step(12.0, [])
        self.assertEqual(len(self.overlays(2)), count)

    def test_turning_the_knob_replaces_the_hint_with_the_menu(self) -> None:
        session = self.started()
        self.picture_up(session, 0.0)
        session.step(1.0, [InputEvent("nav", 1)])
        self.assertEqual(self.last_overlay(2), ["osd-overlay", 2, "none", ""])
        self.assertEqual(self.last_overlay(1)[2], "ass-events")

    def test_the_frame_follows_pause_and_changes_only_when_it_does(self) -> None:
        session = self.started()
        first = session.step(0.0, []).frame
        self.assertEqual(first, TwoLineFrame("Bluey", "Playing"))
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": False})
        frame = session.step(0.25, []).frame
        self.assertIs(frame, first)  # mpv's first report says "not paused": same frame object, no new frame
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": True})
        paused = session.step(0.5, []).frame
        self.assertEqual(paused, TwoLineFrame("Bluey", "Paused"))
        self.assertIs(session.step(0.75, []).frame, paused)
        self.assertIs(session.step(1.0, []).frame, paused)
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": False})
        self.assertIs(session.step(1.25, []).frame, first)

    def test_a_change_of_pause_shows_a_short_note_on_the_tv(self) -> None:
        session = self.started()
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": False})
        session.step(0.0, [])
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": True})
        session.step(1.0, [])
        self.assertIn("Paused", self.last_overlay(2)[3])
        session.step(2.5, [])
        self.assertEqual(self.last_overlay(2), ["osd-overlay", 2, "none", ""])


class MenuTests(VideoCase):
    def menu_text(self) -> Optional[str]:
        overlay = self.last_overlay(1)
        return None if overlay is None or overlay[2] == "none" else overlay[3]

    def test_the_menu_is_one_row_of_six_in_the_agreed_order(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        text = self.menu_text()
        for label in ("Play/Pause", "Back 1m", "Back 10s", "Fwd 10s", "Fwd 1m", "Stop"):
            self.assertIn(label, text)
        positions = [text.index(label) for label in ("Play/Pause", "Back 1m", "Back 10s", "Fwd 10s", "Fwd 1m", "Stop")]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("\n", text)
        self.assertEqual(tvs.MENU_LABELS, ("Play/Pause", "Back 1m", "Back 10s", "Fwd 10s", "Fwd 1m", "Stop"))

    def test_the_first_turn_only_shows_the_menu(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.assertIsNone(self.menu_text())
        session.step(0.25, [InputEvent("nav", 1)])
        self.assertEqual(highlighted(self.menu_text()), "Play/Pause")  # shown, not moved

    def test_the_first_click_only_shows_the_menu(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav_click")])
        self.assertEqual(highlighted(self.menu_text()), "Play/Pause")
        self.assertEqual(self.commands_named("cycle"), [])

    def test_turning_moves_the_highlight_and_clamps_at_both_ends(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        seen = []
        for steps in (1, 1, -1, 3, 1, 1, -9, -1):
            session.step(1.0, [InputEvent("nav", steps)])
            seen.append(highlighted(self.menu_text()))
        self.assertEqual(seen, ["Back 1m", "Back 10s", "Back 1m", "Fwd 1m", "Stop", "Stop", "Play/Pause", "Play/Pause"])

    def test_a_fast_turn_inside_one_step_counts_every_click(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", 1), InputEvent("nav", 1), InputEvent("nav", 1)])
        self.assertEqual(highlighted(self.menu_text()), "Fwd 10s")

    def run_item(self, index: int) -> tvs.TvStep:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", index)] if index else [])
        return session.step(0.5, [InputEvent("nav_click")])

    def test_each_menu_item_runs_its_command(self) -> None:
        expected = {
            0: ["cycle", "pause"],
            1: ["seek", -60, "relative"],
            2: ["seek", -10, "relative"],
            3: ["seek", 10, "relative"],
            4: ["seek", 60, "relative"],
            5: ["quit"],
        }
        for index, command in expected.items():
            with self.subTest(item=tvs.MENU_LABELS[index]):
                self.setUp()
                step = self.run_item(index)
                self.assertEqual(self.ipc.commands()[-1] if index == 5 else
                                 [c for c in self.ipc.commands() if c[0] in ("cycle", "seek", "quit")][-1], command)
                self.assertEqual(step.frame, TwoLineFrame("Bluey", "Stopping...") if index == 5 else step.frame)
                self.assertFalse(step.finished)
                self.tearDown()
                self.sessions = []

    def test_a_menu_action_shows_what_it_did_and_keeps_the_menu_open(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", 2)])
        session.step(0.5, [InputEvent("nav_click")])
        self.assertIn("Back 10 s", self.last_overlay(2)[3])
        self.assertEqual(highlighted(self.menu_text()), "Back 10s")

    def test_stop_in_the_menu_ends_the_video_by_asking_mpv_to_quit(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", 9)])
        step = session.step(0.5, [InputEvent("nav_click")])
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Stopping..."))
        self.assertEqual(self.commands_named("quit"), [["quit"]])
        self.popen.last.returncode = 0
        step = session.step(0.75, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Bluey", "Stopped"), True))

    def test_the_menu_hides_after_six_seconds_without_input(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(5.75, [])
        self.assertIsNotNone(self.menu_text())
        session.step(6.0, [])
        self.assertIsNone(self.menu_text())
        self.assertEqual(self.last_overlay(1), ["osd-overlay", 1, "none", ""])

    def test_input_keeps_the_menu_up_another_six_seconds(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(4.0, [InputEvent("nav", 1)])
        session.step(9.75, [])
        self.assertIsNotNone(self.menu_text())
        session.step(10.0, [])
        self.assertIsNone(self.menu_text())

    def test_after_it_hid_the_next_turn_shows_it_again_from_the_start(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", 3)])
        session.step(10.0, [])
        self.assertIsNone(self.menu_text())
        session.step(11.0, [InputEvent("nav", 1)])
        self.assertEqual(highlighted(self.menu_text()), "Play/Pause")
        self.assertEqual(self.commands_named("seek"), [])

    def test_a_click_after_the_menu_hid_does_not_run_the_old_choice(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        session.step(0.25, [InputEvent("nav", 3)])
        session.step(10.0, [])
        session.step(11.0, [InputEvent("nav_click")])
        self.assertEqual(self.commands_named("seek"), [])

    def test_the_overlay_is_only_sent_when_it_changes(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1)])
        count = len(self.ipc.commands())
        session.step(0.25, [])
        session.step(0.5, [])
        self.assertEqual(len(self.ipc.commands()), count)


class VolumeTests(VideoCase):
    def volume_commands(self) -> List[int]:
        return [c[2] for c in self.ipc.commands() if c[:2] == ["set_property", "volume"]]

    def test_turning_changes_mpv_volume_in_steps_of_five(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", -1)])
        session.step(0.25, [InputEvent("volume", -2)])
        self.assertEqual(self.volume_commands(), [95, 85])
        self.assertIn("Volume 85", self.last_overlay(2)[3])

    def test_it_is_clamped_between_zero_and_one_hundred(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", 4)])
        session.step(0.25, [InputEvent("volume", -50)])
        session.step(0.5, [InputEvent("volume", 1)])
        session.step(0.75, [InputEvent("volume", 99)])
        self.assertEqual(self.volume_commands(), [100, 0, 5, 100])
        self.assertTrue(all(0 <= value <= 100 for value in self.volume_commands()))

    def test_the_volume_note_goes_away_by_itself(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", -1)])
        session.step(1.25, [])
        self.assertEqual(self.last_overlay(2)[2], "ass-events")
        session.step(1.5, [])
        self.assertEqual(self.last_overlay(2), ["osd-overlay", 2, "none", ""])

    def test_clicking_the_volume_knob_mutes_and_unmutes(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", -2)])
        session.step(1.0, [InputEvent("volume_click")])
        self.assertEqual(self.commands_named("set_property")[-1], ["set_property", "mute", True])
        self.assertIn("Muted", self.last_overlay(2)[3])
        session.step(2.0, [InputEvent("volume_click")])
        self.assertEqual(self.commands_named("set_property")[-1], ["set_property", "mute", False])
        self.assertIn("Volume 90", self.last_overlay(2)[3])

    def test_turning_the_knob_while_muted_unmutes(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume_click")])
        session.step(1.0, [InputEvent("volume", -1)])
        self.assertEqual(self.commands_named("set_property")[-2:], [["set_property", "volume", 95],
                                                                    ["set_property", "mute", False]])

    def test_a_turn_of_zero_steps_does_nothing(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", 0)])
        self.assertEqual(self.volume_commands(), [])

    def test_volume_works_while_the_menu_is_hidden_and_does_not_show_it(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("volume", 1)])
        self.assertIsNone(self.last_overlay(1))


class BridgeEventTests(VideoCase):
    def test_pause_seek_and_exit_come_from_the_bridge(self) -> None:
        session = self.started()
        put = self.bridges[0].put
        session.step(0.0, [])
        put(InputEvent("pause_toggle"))
        put(InputEvent("seek", 1))
        put(InputEvent("seek", -1))
        session.step(0.25, [])
        self.assertEqual(self.commands_named("cycle"), [["cycle", "pause"]])
        self.assertEqual(self.commands_named("seek"), [["seek", 10, "relative"], ["seek", -10, "relative"]])
        self.assertIn("Back 10 s", self.last_overlay(2)[3])
        put(InputEvent("exit"))
        step = session.step(0.5, [])
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Stopping..."))
        self.assertEqual(self.commands_named("quit"), [["quit"]])

    def test_bridge_nav_click_and_volume_use_the_same_menu_and_volume_as_the_knobs(self) -> None:
        session = self.started()
        put = self.bridges[0].put
        put(InputEvent("nav", 1))
        session.step(0.0, [])
        self.assertIsNotNone(self.last_overlay(1))
        put(InputEvent("nav", 1))
        put(InputEvent("nav_click"))
        put(InputEvent("volume", -1))
        put(InputEvent("volume_click"))
        session.step(0.25, [])
        self.assertEqual(self.commands_named("seek"), [["seek", -60, "relative"]])
        self.assertEqual(self.commands_named("set_property")[0], ["set_property", "volume", 95])
        self.assertEqual(self.commands_named("set_property")[-1], ["set_property", "mute", True])

    def test_service_events_and_bridge_events_are_both_handled_in_one_step(self) -> None:
        session = self.started()
        self.bridges[0].put(InputEvent("pause_toggle"))
        session.step(0.0, [InputEvent("volume", -1)])
        self.assertEqual(self.commands_named("cycle"), [["cycle", "pause"]])
        self.assertEqual(self.commands_named("set_property")[0][2], 95)

    def test_events_the_video_does_not_use_are_ignored(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("show_ip"), InputEvent("something_new", 3)])
        self.assertEqual(self.popen.last.signals, [])
        self.assertEqual([c[0] for c in self.ipc.commands()], ["observe_property", "observe_property"])

    def test_pause_toggle_before_mpv_is_listening_is_dropped_not_queued_for_later(self) -> None:
        self.connector.failures = 1
        session = self.started()
        self.bridges[0].put(InputEvent("pause_toggle"))
        session.step(0.0, [])
        session.step(1.0, [])
        self.assertEqual(self.commands_named("cycle"), [])


class VideoStopTests(VideoCase):
    def test_select_held_stops_the_video_through_mpv(self) -> None:
        session = self.started()
        session.step(0.0, [])
        step = session.step(10.0, [InputEvent("nav_hold")])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Bluey", "Stopping..."), False))
        self.assertEqual(self.commands_named("quit"), [["quit"]])
        self.assertEqual(self.popen.last.signals, [])
        self.popen.last.returncode = 0
        self.assertTrue(session.step(10.25, []).finished)

    def test_nav_hold_wins_over_other_events_in_the_same_step(self) -> None:
        session = self.started()
        session.step(0.0, [InputEvent("nav", 1), InputEvent("nav_hold"), InputEvent("volume", 1)])
        self.assertEqual(self.commands_named("quit"), [["quit"]])
        self.assertEqual([c for c in self.commands_named("set_property")], [])

    def test_escalation_quit_sigterm_after_three_seconds_sigkill_two_seconds_later(self) -> None:
        self.popen.exits_on = {"kill"}
        session = self.started()
        session.step(0.0, [])
        step = session.step(20.0, [InputEvent("nav_hold")])
        now = 20.0
        signal_at: Dict[str, float] = {}
        while not step.finished and now < 30:
            before = list(self.popen.last.signals)
            now += 0.25
            step = session.step(now, [])
            if self.popen.last.signals != before:
                signal_at[self.popen.last.signals[-1]] = now
        self.assertEqual(signal_at, {"terminate": 23.0, "kill": 25.0})
        self.assertEqual(self.commands_named("quit")[0], ["quit"])
        self.assertTrue(step.finished)

    def test_without_a_control_socket_the_video_is_terminated_at_once(self) -> None:
        self.connector.failures = 10**6
        session = self.started()
        session.step(0.0, [InputEvent("nav_hold")])
        self.assertEqual(self.popen.last.signals, ["terminate"])

    def test_blocking_stop_runs_the_same_ladder(self) -> None:
        self.popen.exits_on = {"kill"}
        session = self.started()
        session.step(0.0, [])
        began = self.clock.now
        session.stop()
        process = self.popen.last
        self.assertEqual(process.signals, ["terminate", "kill"])
        self.assertAlmostEqual(process.signal_times["terminate"] - began, 3.0, delta=0.1)
        self.assertAlmostEqual(process.signal_times["kill"] - began, 5.0, delta=0.1)
        self.assertIn(["quit"], self.ipc.commands())
        self.assertTrue(self.ipc.closed)

    def test_blocking_stop_leaves_a_player_that_quits_when_asked(self) -> None:
        session = self.started()
        session.step(0.0, [])
        original_send = self.ipc.send

        def quitting_send(data: bytes) -> int:
            if b'"quit"' in data:
                self.popen.last.returncode = 0
            return original_send(data)

        self.ipc.send = quitting_send  # type: ignore[assignment]
        session.stop()
        self.assertEqual(self.popen.last.signals, [])

    def test_stop_is_idempotent_and_safe_before_start(self) -> None:
        self.make().stop()
        session = self.started()
        session.step(0.0, [])
        session.stop()
        signals = list(self.popen.last.signals)
        session.stop()
        self.assertEqual(self.popen.last.signals, signals)

    def test_stop_closes_the_log_the_bridge_and_the_socket(self) -> None:
        session = self.started()
        session.step(0.0, [])
        handle = self.popen.last.kwargs["stdout"]
        session.stop()
        self.assertTrue(handle.closed)
        self.assertTrue(self.ipc.closed)
        self.assertEqual(self.bridges[0].closed, 1)


class VideoExitTests(VideoCase):
    def test_a_video_that_ends_finishes_the_session(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.popen.last.returncode = 0
        step = session.step(3000.0, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Bluey", "Finished"), True))
        self.assertEqual(self.bridges[0].closed, 1)
        self.assertTrue(self.ipc.closed)

    def test_a_failure_within_three_seconds_is_a_video_that_will_not_start(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.popen.last.returncode = 2  # mpv: the file could not be played
        step = session.step(1.5, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Video won't start", "See the log"), True))

    def test_a_failure_later_is_just_the_end(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.popen.last.returncode = 4
        self.assertEqual(session.step(40.0, []).frame, TwoLineFrame("Bluey", "Finished"))

    def test_the_session_is_done_for_good_afterwards(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.popen.last.returncode = 0
        first = session.step(1.0, [])
        self.assertEqual(session.step(2.0, [InputEvent("nav", 1)]), first)


class RealSocketTest(unittest.TestCase):
    """The default connector against a real unix socket: non-blocking connect, JSON lines both ways."""

    def test_menu_and_pause_over_a_real_unix_socket(self) -> None:
        if not hasattr(socket, "AF_UNIX"):
            self.skipTest("no unix sockets here")
        folder = Path(tempfile.mkdtemp(prefix="tvs", dir="/tmp"))  # sun_path is short (104 bytes on macOS)
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        sock_path = folder / "mpv.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(sock_path))
        server.listen(1)
        server.settimeout(2.0)

        tmp = Path(tempfile.mkdtemp(prefix="tvsess"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        video = tmp / "v.mp4"
        video.write_bytes(b"v")
        mpv = make_executable(tmp / "mpv")
        clock = FakeClock()
        popen = FakePopen(clock)
        session = tvs.create_session(
            TvItem("video", "", "Real", str(video)), popen=popen, hdmi_check=lambda: True, clock=clock,
            sleep=clock.sleep, state_dir=tmp / "state", environ={}, mpv_candidates=[mpv], ipc_dir=folder,
            gamepad_factory=lambda put: FakeBridge(put),
        )
        session.start()
        self.addCleanup(session.stop)
        session.step(0.0, [])
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        connection.settimeout(2.0)
        received = b""
        while received.count(b"\n") < 2:
            received += connection.recv(4096)
        self.assertEqual([json.loads(line)["command"][0] for line in received.splitlines()],
                         ["observe_property", "observe_property"])
        event = json.dumps({"event": "property-change", "id": 1, "name": "pause", "data": True}) + "\n"
        connection.sendall(event[:15].encode())
        session.step(0.25, [])
        connection.sendall(event[15:].encode())
        frame = TwoLineFrame("Real", "Playing")
        for now in (0.5, 0.75, 1.0):
            frame = session.step(now, []).frame
            if frame.bottom == "Paused":
                break
            import time as _time
            _time.sleep(0.05)
        self.assertEqual(frame, TwoLineFrame("Real", "Paused"))
        session.step(1.25, [InputEvent("nav", 1)])
        received = b""
        while b"osd-overlay" not in received:
            received += connection.recv(4096)
        self.assertIn(b"Play/Pause", received)


# ---- the e-paper menu (both players) ---------------------------------------------------------------------------------


class EpaperMenuTests(VideoCase):
    """The controls live on the e-paper: GStreamer's hardware path draws nothing on the picture, and mpv shows them twice."""

    def started_and_playing(self, **overrides: Any) -> tvs.VideoSession:
        session = self.started(**overrides)
        session.step(0.0, [])
        self.picture_up(session, 0.25)
        session.step(6.0, [])  # the hint is over
        return session

    def bottom(self, session: tvs.VideoSession, now: float, *events: InputEvent) -> str:
        return session.step(now, list(events)).frame.bottom

    def test_the_first_turn_opens_the_menu_on_the_e_paper(self) -> None:
        session = self.started_and_playing()
        self.assertEqual(self.bottom(session, 7.0, InputEvent("nav", 1)), "[ Pause ]")

    def test_the_menu_item_changes_with_the_knob_and_the_top_line_stays_the_title(self) -> None:
        session = self.started_and_playing()
        session.step(7.0, [InputEvent("nav", 1)])
        seen = []
        for now in (7.25, 7.5, 7.75, 8.0, 8.25):
            frame = session.step(now, [InputEvent("nav", 1)]).frame
            seen.append(frame.bottom)
            self.assertEqual(frame.top, "Bluey")
        self.assertEqual(seen, ["[ Back 1m ]", "[ Back 10s ]", "[ Fwd 10s ]", "[ Fwd 1m ]", "[ Stop ]"])

    def test_the_first_item_says_play_while_paused(self) -> None:
        session = self.started_and_playing()
        self.ipc.feed({"event": "property-change", "id": 1, "name": "pause", "data": True})
        session.step(7.0, [])
        self.assertEqual(self.bottom(session, 13.0, InputEvent("nav", 1)), "[ Play ]")

    def test_the_menu_goes_away_after_six_seconds_and_the_status_comes_back(self) -> None:
        session = self.started_and_playing()
        session.step(7.0, [InputEvent("nav", 1)])
        self.assertEqual(self.bottom(session, 12.9), "[ Pause ]")
        self.assertEqual(self.bottom(session, 13.1), "Playing")

    def test_a_menu_action_shows_what_it_did_for_a_moment_then_the_menu_then_the_status(self) -> None:
        session = self.started_and_playing()
        session.step(7.0, [InputEvent("nav", 1)])      # opens the menu
        session.step(7.25, [InputEvent("nav", 1), InputEvent("nav", 1)])  # Back 1m, then Back 10s
        self.assertEqual(self.bottom(session, 7.5, InputEvent("nav_click", 0)), "[ Back 10s ]")  # the menu stays up
        self.assertEqual(self.bottom(session, 14.0), "Playing")

    def test_a_note_shows_on_the_e_paper_when_the_menu_is_closed(self) -> None:
        session = self.started_and_playing()
        self.assertEqual(self.bottom(session, 7.0, InputEvent("volume", -3)), "Volume 85")
        self.assertEqual(self.bottom(session, 9.9), "Volume 85")
        self.assertEqual(self.bottom(session, 10.1), "Playing")

    def test_a_seek_from_the_gamepad_shows_a_note(self) -> None:
        session = self.started_and_playing()
        self.assertEqual(self.bottom(session, 7.0, InputEvent("seek", 1)), "Forward 10 s")

    def test_muting_shows_a_note(self) -> None:
        session = self.started_and_playing()
        self.assertEqual(self.bottom(session, 7.0, InputEvent("volume_click", 0)), "Muted")

    def test_the_hint_for_the_knob_is_on_the_e_paper_for_five_seconds_with_the_picture(self) -> None:
        session = self.started()
        session.step(0.0, [])
        self.assertEqual(self.bottom(session, 0.5), "Playing")  # no picture yet
        self.picture_up(session, 1.0)
        self.assertEqual(self.bottom(session, 1.25), "Turn for menu, hold to exit")
        self.assertLessEqual(len("Turn for menu, hold to exit"), 28)
        self.assertEqual(self.bottom(session, 6.1), "Playing")

    def test_an_unchanged_screen_is_the_very_same_frame_object(self) -> None:
        session = self.started_and_playing()
        first = session.step(7.0, []).frame
        self.assertIs(session.step(7.25, []).frame, first)
        menu = session.step(7.5, [InputEvent("nav", 1)]).frame
        self.assertIs(session.step(7.75, []).frame, menu)

    def test_every_line_fits_the_e_paper(self) -> None:
        session = self.started_and_playing()
        for now, event in ((7.0, InputEvent("nav", 1)), (7.25, InputEvent("nav", 5))):
            self.assertLessEqual(len(session.step(now, [event]).frame.bottom), 28)


# ---- which player: GStreamer's hardware decoder, or mpv --------------------------------------------------------------


class EngineChoiceTests(VideoCase):
    def gst(self, **overrides: Any) -> tvs.VideoSession:
        return self.make(gst_available=lambda: True, **overrides)

    def test_by_default_a_pi_with_the_hardware_decoder_uses_the_gstreamer_player(self) -> None:
        session = self.gst()
        session.start()
        argv = self.popen.last.argv
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(argv[1:3], ["-m", "playbox.video_gst"])
        self.assertEqual(argv[argv.index("--socket") + 1], str(self.tmp / "ipc" / "mpv.sock"))
        self.assertEqual(argv[argv.index("--audio-device") + 1], "sysdefault:CARD=vc4hdmi")
        self.assertEqual(argv[-2:], ["--", str(self.video)])
        self.assertEqual(Path(self.popen.last.kwargs["stdout"].name), self.state / "tv" / "video.log")

    def test_the_log_starts_with_the_command_that_was_run(self) -> None:
        session = self.gst()
        session.start()
        self.assertIn("playbox.video_gst", (self.state / "tv" / "video.log").read_text().splitlines()[0])

    def test_without_the_hardware_decoder_it_is_mpv(self) -> None:
        self.started()
        self.assertEqual(self.popen.last.argv[0], self.mpv)

    def test_the_environment_can_force_mpv(self) -> None:
        session = self.gst(environ={tvs.VIDEO_ENGINE_ENV: "mpv"})
        session.start()
        self.assertEqual(self.popen.last.argv[0], self.mpv)

    def test_the_environment_can_force_gstreamer_with_no_way_back(self) -> None:
        session = self.gst(environ={tvs.VIDEO_ENGINE_ENV: "gstreamer"})
        session.start()
        self.assertEqual(self.popen.last.argv[1:3], ["-m", "playbox.video_gst"])
        session.step(0.0, [])
        self.popen.last.returncode = 3
        step = session.step(1.0, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 1)

    def test_forcing_gstreamer_where_it_cannot_work_says_so(self) -> None:
        session = self.make(gst_available=lambda: False, environ={tvs.VIDEO_ENGINE_ENV: "gstreamer"})
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "No video player")

    def test_an_unknown_setting_means_auto(self) -> None:
        session = self.gst(environ={tvs.VIDEO_ENGINE_ENV: "vlc"})
        session.start()
        self.assertEqual(self.popen.last.argv[1:3], ["-m", "playbox.video_gst"])

    def test_gstreamer_works_without_mpv_installed(self) -> None:
        session = self.gst(mpv_candidates=[str(self.tmp / "nope")])
        session.start()
        self.assertEqual(self.popen.last.argv[1:3], ["-m", "playbox.video_gst"])

    def test_with_neither_player_there_is_nothing_to_play_with(self) -> None:
        session = self.make(gst_available=lambda: False, mpv_candidates=[str(self.tmp / "nope")])
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "No video player")

    def test_a_missing_video_file_is_reported_whichever_player_it_would_have_been(self) -> None:
        self.video.unlink()
        session = self.gst()
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "Video file missing")
        self.assertEqual(self.popen.created, [])

    def test_the_tv_overlay_is_for_mpv_only(self) -> None:
        session = self.gst()
        session.start()
        session.step(0.0, [])
        self.picture_up(session, 0.5)
        session.step(1.0, [InputEvent("nav", 1)])
        session.step(1.5, [InputEvent("volume", -1)])
        self.assertEqual(self.commands_named("osd-overlay"), [])
        self.assertEqual(self.commands_named("set_property"), [["set_property", "volume", 95]])  # it still works
        self.assertEqual(session.step(2.0, []).frame.bottom, "[ Pause ]")  # the open menu is on the e-paper

    def test_the_controls_use_the_same_commands_as_with_mpv(self) -> None:
        session = self.gst()
        session.start()
        session.step(0.0, [])
        session.step(0.25, [InputEvent("pause_toggle", 0), InputEvent("seek", -2), InputEvent("volume", -2)])
        self.assertEqual(
            self.ipc.commands()[2:],
            [["cycle", "pause"], ["seek", -20, "relative"], ["set_property", "volume", 90]],
        )

    def test_the_default_check_is_false_off_the_pi(self) -> None:
        with mock.patch.object(tvs, "GST_HARDWARE_DEVICE", str(self.tmp / "no-video10")):
            self.assertFalse(tvs._gstreamer_available())


class VideoUnplugTests(VideoCase):
    def test_unplugging_stops_the_video_through_the_player(self) -> None:
        plugged = [True]
        session = self.started(hdmi_check=lambda: plugged[0])
        session.step(0.0, [])
        plugged[0] = False
        session.step(4.0, [])
        self.assertEqual(self.commands_named("quit"), [])
        step = session.step(8.0, [])
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Stopping..."))
        self.assertEqual(self.commands_named("quit"), [["quit"]])
        self.popen.last.returncode = 0
        step = session.step(8.25, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Bluey", "TV unplugged"), True, notice=True))

    def test_no_second_player_is_tried_when_the_tv_is_gone(self) -> None:
        plugged = [True]
        session = self.started(hdmi_check=lambda: plugged[0], gst_available=lambda: True)
        session.step(0.0, [])
        plugged[0] = False
        self.popen.last.returncode = 1
        step = session.step(1.0, [])
        self.assertEqual(len(self.popen.created), 1)
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "TV unplugged"))


class GstFallbackTests(VideoCase):
    """When the GStreamer player cannot show the picture, mpv takes over, once, without the person doing anything."""

    def gst_started(self, **overrides: Any) -> tvs.VideoSession:
        session = self.make(gst_available=lambda: True, **overrides)
        session.start()
        session.step(0.0, [])
        return session

    def gst_exits(self, code: int) -> None:
        self.popen.last.returncode = code

    def test_exit_code_three_before_a_picture_starts_mpv(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)  # video_gst.EXIT_FALLBACK: "use mpv instead"
        step = session.step(1.0, [])
        self.assertFalse(step.finished)
        self.assertEqual(len(self.popen.created), 2)
        self.assertEqual(self.popen.last.argv[0], self.mpv)
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Playing"))

    def test_any_failure_before_a_picture_starts_mpv_even_a_crash(self) -> None:
        for code in (1, -11, 127):
            with self.subTest(code=code):
                self.popen.created.clear()
                session = self.gst_started()
                self.gst_exits(code)
                session.step(1.0, [])
                self.assertEqual(len(self.popen.created), 2, code)
                self.assertEqual(self.popen.last.argv[0], self.mpv)

    def test_mpv_gets_the_same_socket_and_the_session_asks_it_about_pause_and_picture_again(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        session.step(1.0, [])
        mpv_argv = self.popen.last.argv
        self.assertIn(f"--input-ipc-server={self.tmp / 'ipc' / 'mpv.sock'}", mpv_argv)
        session.step(1.5, [])
        self.assertEqual([c[0] for c in self.ipc.commands()].count("observe_property"), 4)  # twice for each player

    def test_the_old_players_socket_file_is_removed_first(self) -> None:
        session = self.gst_started()
        socket_file = self.tmp / "ipc" / "mpv.sock"
        socket_file.write_text("left behind by the dead player")
        self.gst_exits(3)
        session.step(1.0, [])
        self.assertFalse(socket_file.exists())

    def test_the_log_says_what_happened(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        session.step(1.0, [])
        text = (self.state / "tv" / "video.log").read_text()
        self.assertIn("The GStreamer player ended (code 3) before showing a picture, so mpv is used instead.", text)
        self.assertIn(self.mpv, text.splitlines()[-1])

    def test_the_tv_overlay_comes_back_with_mpv(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        session.step(1.0, [])
        session.step(1.5, [])
        session.step(2.0, [InputEvent("nav", 1)])
        self.assertTrue(self.overlays(1))

    def test_only_one_fallback(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        session.step(1.0, [])
        self.popen.last.returncode = 1
        step = session.step(1.5, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 2)
        self.assertEqual(step.frame, TwoLineFrame("Video won't start", "See the log"))

    def test_a_picture_that_was_shown_is_never_replayed_with_mpv(self) -> None:
        session = self.gst_started()
        self.picture_up(session, 0.5)
        self.gst_exits(1)
        step = session.step(10.0, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 1)
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Finished"))

    def test_the_end_of_the_video_is_not_a_failure(self) -> None:
        session = self.gst_started()
        self.gst_exits(0)
        step = session.step(1.0, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 1)

    def test_a_stop_the_person_asked_for_is_not_a_failure(self) -> None:
        session = self.gst_started()
        session.step(0.5, [InputEvent("nav_hold", 0)])
        self.gst_exits(-15)
        step = session.step(1.0, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 1)
        self.assertEqual(step.frame, TwoLineFrame("Bluey", "Stopped"))

    def test_without_mpv_installed_there_is_nothing_to_fall_back_to(self) -> None:
        session = self.gst_started(mpv_candidates=[str(self.tmp / "nope")])
        self.gst_exits(3)
        step = session.step(1.0, [])
        self.assertTrue(step.finished)
        self.assertEqual(len(self.popen.created), 1)
        self.assertEqual(step.frame, TwoLineFrame("Video won't start", "See the log"))

    def test_when_mpv_cannot_be_launched_either_the_session_ends(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        self.popen.error = OSError(8, "Exec format error")
        step = session.step(1.0, [])
        self.assertTrue(step.finished)

    def test_a_player_stuck_without_a_picture_is_stopped_after_25_seconds_and_mpv_starts(self) -> None:
        session = self.gst_started()
        step = session.step(24.9, [])
        self.assertEqual(self.popen.last.signals, [])
        with self.assertLogs("playbox.tv_session", level="WARNING"):
            session.step(25.1, [])
        self.assertEqual(self.popen.created[0].signals, ["kill"])
        step = session.step(25.35, [])
        self.assertFalse(step.finished)
        self.assertEqual(len(self.popen.created), 2)
        self.assertEqual(self.popen.last.argv[0], self.mpv)

    def test_a_picture_in_time_cancels_the_watchdog(self) -> None:
        session = self.gst_started()
        self.picture_up(session, 5.0)
        session.step(60.0, [])
        self.assertEqual(self.popen.last.signals, [])

    def test_mpv_after_a_fallback_gets_the_normal_failure_rules(self) -> None:
        session = self.gst_started()
        self.gst_exits(3)
        session.step(10.0, [])  # mpv starts at 10 s
        self.popen.last.returncode = 1
        step = session.step(11.0, [])  # and fails 1 s later
        self.assertTrue(step.finished)
        self.assertEqual(step.frame.bottom, "See the log")


class SessionTraceTests(VideoCase):
    """video.log records what the person pressed and what was sent, with the helper's own timestamps to line up with."""

    STAMP = r"\d\d:\d\d:\d\d\.\d{3}"

    def log_text(self) -> str:
        return (self.state / "tv" / "video.log").read_text()

    def test_inputs_and_the_commands_they_cause_are_logged(self) -> None:
        session = self.started(gst_available=lambda: True)
        session.step(0.0, [])
        self.picture_up(session, 0.5)
        session.step(1.0, [InputEvent("pause_toggle", 0), InputEvent("seek", -1), InputEvent("volume", -2)])
        text = self.log_text()
        for pattern in (
            rf"{self.STAMP} input pause_toggle 0",
            rf"{self.STAMP} input seek -1",
            rf"{self.STAMP} input volume -2",
            rf'{self.STAMP} sent \["cycle", "pause"\]',
            rf'{self.STAMP} sent \["seek", -10, "relative"\]',
            rf'{self.STAMP} sent \["set_property", "volume", 90\]',
        ):
            self.assertRegex(text, pattern)

    def test_the_bookkeeping_commands_are_not_logged(self) -> None:
        session = self.started(gst_available=lambda: True)
        session.step(0.0, [])
        self.assertNotIn("observe_property", self.log_text())
        session.step(1.0, [InputEvent("nav", 1)])
        self.assertNotIn("osd-overlay", self.log_text())

    def test_a_command_before_the_player_is_listening_is_logged_as_not_sent(self) -> None:
        self.connector.failures = 10**6
        session = self.started(gst_available=lambda: True)
        session.step(0.0, [InputEvent("pause_toggle", 0)])
        self.assertRegex(self.log_text(), rf'{self.STAMP} not sent \(no connection yet\) \["cycle", "pause"\]')

    def test_the_gstreamer_player_is_started_verbose_and_mpv_is_not(self) -> None:
        self.started(gst_available=lambda: True)
        self.assertIn("--verbose", self.popen.last.argv)
        self.popen.created.clear()
        self.started()
        self.assertNotIn("--verbose", self.popen.last.argv)

    def test_the_heavy_sound_debug_lines_need_the_environment_variable(self) -> None:
        self.started(gst_available=lambda: True)
        self.assertNotIn("--debug-windows", self.popen.last.argv)
        self.popen.created.clear()
        self.started(gst_available=lambda: True, environ={"PLAYBOX_VIDEO_DEBUG": "1"})
        self.assertIn("--debug-windows", self.popen.last.argv)


if __name__ == "__main__":
    unittest.main()
