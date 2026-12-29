"""Runs the real display loop on a virtual clock and counts the work it does.

run_display_service waits 0.14 s between screen refreshes. Here those waits cost no real time, so a
few minutes of "player running" take a moment, and what the loop does in them (how often it asks
NetworkManager about Wi-Fi, rebuilds the library list, rewrites the status file) can be counted.
See docs/stress-test.md for why those counts matter on a Pi Zero.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from playbox import display_service
from playbox.config import LIBRARY_SORT_AUTHOR, AppConfig
from playbox.local_progress import LocalProgressStore
from playbox.player_control import StatusPublisher, WebPlayerStatus
from playbox.schedule import QuietStatus
from playbox.wifi import WifiStatus


class VirtualTime:
    """Stands in for the `time` module inside display_service: sleeping just moves the clock forward."""

    def __init__(self, run_seconds: float) -> None:
        self.now = 1000.0
        self.start = self.now
        self.run_seconds = run_seconds
        self.shutdown = None
        self.events: list[tuple[float, object]] = []

    def elapsed(self) -> float:
        return self.now - self.start

    def at(self, seconds: float, action) -> None:
        self.events.append((seconds, action))

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return 1_700_000_000.0 + self.elapsed()

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for event in [event for event in self.events if self.elapsed() >= event[0]]:
            self.events.remove(event)
            event[1]()
        if self.elapsed() >= self.run_seconds:
            self.shutdown.requested = True

    def __getattr__(self, name):  # anything else the module might use comes from the real clock
        import time

        return getattr(time, name)


class FakeDisplay:
    def __init__(self) -> None:
        self.frames: list = []

    def show(self, frame) -> None:
        self.frames.append(frame)

    def set_brightness(self, percent: int) -> None:
        pass

    def set_status(self, icons) -> None:
        pass

    def close(self) -> None:
        pass


class FakePlayback(MagicMock):
    """A playback object the loop can drive: a session that advances in step with the virtual clock."""


class LoopCase(unittest.TestCase):
    run_seconds = 120.0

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
            "PLAYBOX_CONFIG_DIR": str(self.root / "config"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.clock = VirtualTime(self.run_seconds)
        self.shutdown = display_service.Shutdown()
        self.clock.shutdown = self.shutdown
        self.display = FakeDisplay()
        self.store = LocalProgressStore()
        self.config = AppConfig()
        self.wifi = WifiStatus(connected=True, ssid="Home")
        self.wifi_calls: list[float] = []
        self.compose_calls: list[float] = []
        self.saved_statuses: list[tuple[float, WebPlayerStatus]] = []
        self.publisher = StatusPublisher(
            clock=self.clock.monotonic,
            save=lambda status: self.saved_statuses.append((self.clock.elapsed(), status)),
        )
        self.playback = FakePlayback()
        self.playback.session = None
        self.playback.is_playing = False
        self.playback.current_time = 0.0
        self.playback.quiet_status.return_value = QuietStatus()

        real_compose = display_service.compose_library

        def counting_compose(*args, **kwargs):
            self.compose_calls.append(self.clock.elapsed())
            return real_compose(*args, **kwargs)

        def counting_wifi():
            self.wifi_calls.append(self.clock.elapsed())
            return self.wifi

        patches = [
            patch.object(display_service, "time", self.clock),
            patch.object(display_service, "Shutdown", lambda: self.shutdown),
            patch.object(display_service, "signal", SimpleNamespace(SIGTERM=15, SIGINT=2, SIGUSR1=10, signal=lambda *a, **k: None)),
            patch.object(display_service, "enable_stack_dump_signal"),
            patch.object(display_service, "GStreamerPlayback", return_value=self.playback),
            patch.object(display_service, "load_config", side_effect=lambda: self.config),
            patch.object(display_service, "wifi_status", side_effect=counting_wifi),
            patch.object(display_service, "get_lan_ip", return_value="192.168.0.9"),
            patch.object(display_service, "start_bluetooth_status_worker"),
            patch.object(display_service, "play_boot_chime"),
            patch.object(display_service, "compose_library", side_effect=counting_compose),
            patch.object(display_service, "LOCAL_PROGRESS", self.store),
            patch.object(display_service, "STATUS_PUBLISHER", self.publisher),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_loop(self, volume_input_enabled: bool = False, **options) -> str:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            display_service.run_display_service(
                self.display,
                nav_input_enabled=False,
                volume_input_enabled=volume_input_enabled,
                **options,
            )
        text = output.getvalue()
        self.assertNotIn("Display service loop error", text, text)
        return text

    def calls_between(self, calls: list[float], start: float, end: float) -> int:
        return len([call for call in calls if start <= call < end])


class IdleLoopTest(LoopCase):
    def test_wifi_is_asked_about_every_ten_seconds_once_connected(self) -> None:
        self.run_loop()

        self.assertGreaterEqual(len(self.wifi_calls), 10)
        self.assertLessEqual(len(self.wifi_calls), 14)  # it used to be 60 in two minutes

    def test_wifi_is_asked_about_every_two_seconds_while_not_connected(self) -> None:
        self.wifi = WifiStatus(connected=False, message="Not connected")

        self.run_loop()

        self.assertGreaterEqual(len(self.wifi_calls), 55)

    def test_the_setup_hotspot_counts_as_not_connected_for_polling(self) -> None:
        self.wifi = WifiStatus(connected=True, ssid=display_service.SETUP_HOTSPOT_SSID)

        self.run_loop()

        self.assertGreaterEqual(len(self.wifi_calls), 55)

    def test_the_connected_interval_can_be_changed(self) -> None:
        self.run_loop(connected_status_refresh_seconds=30.0)

        self.assertLessEqual(len(self.wifi_calls), 6)

    def test_the_library_is_rebuilt_every_fifteen_seconds_when_nothing_changes(self) -> None:
        self.run_loop()

        self.assertGreaterEqual(len(self.compose_calls), 7)
        self.assertLessEqual(len(self.compose_calls), 10)  # it used to be about 60

    def test_an_unchanging_status_is_written_every_few_seconds_not_every_refresh(self) -> None:
        self.run_loop()

        self.assertGreaterEqual(len(self.saved_statuses), 20)
        self.assertLessEqual(len(self.saved_statuses), 30)  # the loop refreshes the screen about 850 times

    def test_the_loop_publishes_how_long_its_iterations_take(self) -> None:
        self.run_loop()

        stats = json.loads((self.root / "state" / "loop-stats.json").read_text(encoding="utf-8"))
        self.assertGreater(stats["iterations"], 20)
        self.assertAlmostEqual(stats["avg_ms"], 140.0, delta=2.0)  # the 0.14 s wait, and no work on a virtual clock

    def test_an_idle_loop_does_not_write_the_web_command_file_at_all(self) -> None:
        self.run_loop()

        # It used to be rewritten ("[]") on every pass: about 850 times in these two minutes.
        self.assertFalse((self.root / "state" / "web-player-commands.json").exists())

    def test_the_screen_is_refreshed_at_the_same_rate_as_before(self) -> None:
        self.run_loop()

        # The skipping of unchanged pictures happens in the display, not in the loop.
        self.assertGreater(len(self.display.frames), 700)


class VolumeKnobPowerOffTest(LoopCase):
    def test_holding_the_volume_knob_starts_the_knob_shutdown(self) -> None:
        knob = SimpleNamespace(power_off_requested=threading.Event(), close=lambda: None)
        started: list[str] = []
        real = display_service.begin_shutdown

        def spy(controller, playback, menu, volume, muted, reason, now):
            started.append(reason)
            return real(controller, playback, menu, volume, muted, reason, now)

        self.clock.at(30.0, knob.power_off_requested.set)
        with patch.object(display_service, "VolumeRotaryInput", lambda events, volume=None: knob), patch.object(
            display_service, "begin_shutdown", spy
        ):
            text = self.run_loop(volume_input_enabled=True)

        self.assertEqual(started, ["knob"], text)
        self.assertFalse(knob.power_off_requested.is_set())  # it was taken once
        self.assertIn("Shutdown started (knob)", text)

    def test_without_a_hold_nothing_shuts_down(self) -> None:
        knob = SimpleNamespace(power_off_requested=threading.Event(), close=lambda: None)
        with patch.object(display_service, "VolumeRotaryInput", lambda events, volume=None: knob):
            text = self.run_loop(volume_input_enabled=True)

        self.assertNotIn("Shutdown started", text)


class WhatChangesTheLibraryTest(LoopCase):
    def test_new_listening_progress_rebuilds_the_list_at_once(self) -> None:
        self.clock.at(40.0, lambda: self.store.save("li_1", 30.0, 100.0, now=1.0))

        self.run_loop()

        self.assertEqual(self.calls_between(self.compose_calls, 40.0, 41.0), 1)
        self.assertEqual(self.calls_between(self.compose_calls, 41.0, 54.0), 0)

    def test_a_new_audio_file_is_found_by_the_next_scan(self) -> None:
        self.clock.at(32.0, lambda: (self.media / "story.mp3").write_bytes(b"x"))

        with patch("playbox.local_media.probe_duration", return_value=60.0):
            self.run_loop()

        self.assertGreaterEqual(self.calls_between(self.compose_calls, 32.0, 43.0), 1)
        books = [frame for frame in self.display.frames if getattr(frame, "title", "") == "story"]
        self.assertTrue(books, "the new file never showed up in the library")

    def test_a_new_sort_order_rebuilds_the_list(self) -> None:
        self.clock.at(60.0, lambda: setattr(self, "config", AppConfig(library_sort_mode=LIBRARY_SORT_AUTHOR)))

        self.run_loop()

        self.assertGreaterEqual(self.calls_between(self.compose_calls, 60.0, 62.5), 1)

    def test_coming_online_rebuilds_the_list(self) -> None:
        self.wifi = WifiStatus(connected=False, message="Not connected")
        self.clock.at(30.0, lambda: setattr(self, "wifi", WifiStatus(connected=True, ssid="Home")))

        self.run_loop()

        self.assertGreaterEqual(self.calls_between(self.compose_calls, 30.0, 33.0), 1)


class PlayingLoopTest(LoopCase):
    run_seconds = 60.0

    def setUp(self) -> None:
        super().setUp()
        self.playback.session = SimpleNamespace(
            title="Stress Test",
            author="Me",
            duration=7200.0,
            library_item_id="li_1",
            id="session",
            chapters=[],
            tracks=[],
        )
        self.playback.is_playing = True
        self.started_at = self.clock.now

        def current_time() -> float:
            return 100.0 + (self.clock.now - self.started_at) if self.playback.is_playing else self.paused_at

        self.paused_at = 0.0
        type(self.playback).current_time = property(lambda _self: current_time())

    def tearDown(self) -> None:
        del type(self.playback).current_time

    def test_the_position_is_saved_about_once_a_second(self) -> None:
        self.run_loop()

        saved = len(self.saved_statuses)
        self.assertGreaterEqual(saved, 50)  # every eighth refresh, a little over a second apart
        self.assertLessEqual(saved, 75)  # not the ~420 screen refreshes
        self.assertTrue(all(status.is_playing for _, status in self.saved_statuses))

    def test_pausing_is_saved_without_waiting_for_the_next_second(self) -> None:
        def pause() -> None:
            self.paused_at = self.playback.current_time
            self.playback.is_playing = False

        self.clock.at(30.0, pause)

        self.run_loop()

        paused = [moment for moment, status in self.saved_statuses if not status.is_playing]
        self.assertTrue(paused)
        self.assertLess(paused[0] - 30.0, 0.3)

    def test_the_book_is_not_rebuilt_into_the_list_every_few_seconds_while_it_plays(self) -> None:
        self.run_loop()

        self.assertLessEqual(len(self.compose_calls), 6)


if __name__ == "__main__":
    unittest.main()
