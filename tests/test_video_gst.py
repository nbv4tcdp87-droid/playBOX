"""The GStreamer video player: its command handling, its socket, the decisions about giving up, and the GStreamer wrapper.

GStreamer is replaced by a stand-in written from the PyGObject API as I understand it, so the wrapper tests prove that the
calls are made in a sensible order and that the events come out right, not that PyGObject agrees: that part was tried on
the real Pi.
"""
from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from playbox import video_gst as vg


# ---- the helper's logic ----------------------------------------------------------------------------------------------


class FakePlayback:
    def __init__(self) -> None:
        self.events: List[tuple] = []
        self.calls: List[tuple] = []
        self.closed = False
        self.position: Optional[float] = 12.5

    def poll(self) -> List[tuple]:
        events, self.events = self.events, []
        return events

    def position_seconds(self) -> Optional[float]:
        return self.position

    def state_name(self) -> str:
        return "playing"

    def set_debug(self, on: bool) -> None:
        self.calls.append(("debug", on))

    def take_audio_peak(self) -> Optional[float]:
        return 0.25

    def take_timeline(self) -> str:
        return "####.."

    def audio_settings(self) -> str:
        return "volume 1.00, muted False"

    def set_paused(self, paused: bool) -> None:
        self.calls.append(("paused", paused))

    def seek_relative(self, seconds: float) -> None:
        self.calls.append(("seek", seconds))

    def set_volume(self, percent: int) -> None:
        self.calls.append(("volume", percent))

    def set_mute(self, muted: bool) -> None:
        self.calls.append(("mute", muted))

    def close(self) -> None:
        self.closed = True


class FakeServer:
    def __init__(self) -> None:
        self.commands: List[list] = []
        self.sent: List[Dict[str, Any]] = []

    def service(self, timeout: float) -> List[list]:
        commands, self.commands = self.commands, []
        return commands

    def send(self, message: Dict[str, Any]) -> None:
        self.sent.append(message)

    def close(self) -> None:
        pass


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class HelperCase(unittest.TestCase):
    def setUp(self) -> None:
        self.playback = FakePlayback()
        self.server = FakeServer()
        self.clock = FakeClock()
        self.helper = vg.Helper(self.playback, self.server, clock=self.clock, start_timeout=15.0)

    def command(self, *command: Any) -> Optional[int]:
        self.server.commands.append(list(command))
        return self.helper.step(0.0)

    def event(self, *event: Any) -> Optional[int]:
        self.playback.events.append(tuple(event))
        return self.helper.step(0.0)

    def sent(self, name: str) -> List[Dict[str, Any]]:
        return [message for message in self.server.sent if message["name"] == name]


class ObservingTests(HelperCase):
    def test_asking_to_observe_a_property_answers_with_its_current_value_at_once(self) -> None:
        self.command("observe_property", 1, "pause")
        self.command("observe_property", 2, "vo-configured")
        self.assertEqual(self.server.sent[0], {"event": "property-change", "id": 1, "name": "pause", "data": False})
        self.assertEqual(self.server.sent[1], {"event": "property-change", "id": 2, "name": "vo-configured", "data": False})

    def test_the_first_picture_is_reported_once(self) -> None:
        self.command("observe_property", 2, "vo-configured")
        self.event("playing")
        self.event("playing")
        self.assertEqual([m["data"] for m in self.sent("vo-configured")], [False, True])

    def test_nothing_is_sent_for_a_property_nobody_asked_about(self) -> None:
        self.event("playing")
        self.command("cycle", "pause")
        self.assertEqual(self.server.sent, [])

    def test_unknown_properties_are_not_made_up(self) -> None:
        self.command("observe_property", 3, "time-pos")
        self.assertEqual(self.server.sent, [])


class ControlTests(HelperCase):
    def test_cycle_pause_toggles_and_tells_the_session(self) -> None:
        self.command("observe_property", 1, "pause")
        self.command("cycle", "pause")
        self.command("cycle", "pause")
        self.assertEqual(self.playback.calls, [("paused", True), ("paused", False)])
        self.assertEqual([m["data"] for m in self.sent("pause")], [False, True, False])

    def test_set_property_pause_only_acts_on_a_change(self) -> None:
        self.command("set_property", "pause", False)
        self.assertEqual(self.playback.calls, [])
        self.command("set_property", "pause", True)
        self.assertEqual(self.playback.calls, [("paused", True)])

    def test_relative_seeks_pass_their_seconds_on(self) -> None:
        self.command("seek", -60, "relative")
        self.command("seek", 10, "relative")
        self.command("seek", 2.5, "relative")
        self.assertEqual(self.playback.calls, [("seek", -60.0), ("seek", 10.0), ("seek", 2.5)])

    def test_other_kinds_of_seek_and_bad_amounts_are_ignored(self) -> None:
        self.command("seek", 10, "absolute")
        self.command("seek", "ten", "relative")
        self.command("seek", True, "relative")
        self.command("seek")
        self.assertEqual(self.playback.calls, [])

    def test_volume_is_kept_between_0_and_100(self) -> None:
        for value in (70, 150, -5, 33.7):
            self.command("set_property", "volume", value)
        self.assertEqual([call[1] for call in self.playback.calls], [70, 100, 0, 33])
        self.command("set_property", "volume", "loud")
        self.command("set_property", "volume", True)
        self.assertEqual(len(self.playback.calls), 4)

    def test_mute(self) -> None:
        self.command("set_property", "mute", True)
        self.command("set_property", "mute", False)
        self.command("set_property", "mute", "yes")
        self.assertEqual(self.playback.calls, [("mute", True), ("mute", False)])

    def test_mpvs_on_screen_commands_and_junk_are_ignored(self) -> None:
        self.command("osd-overlay", 1, "ass-events", "{\\an2}text", 1280, 720)
        self.command("osd-overlay", 2, "none", "")
        self.command("show-text", "hi")
        self.command("cycle")
        self.command("set_property")
        self.command("observe_property")
        self.assertEqual((self.playback.calls, self.server.sent, self.helper.exit_code), ([], [], None))

    def test_quit_ends_with_exit_code_zero(self) -> None:
        self.assertEqual(self.command("quit"), vg.EXIT_OK)

    def test_a_stop_request_from_a_signal_ends_it_too(self) -> None:
        self.helper.stop_requested = True
        self.assertEqual(self.helper.step(0.0), vg.EXIT_OK)


class EndingTests(HelperCase):
    def test_the_end_of_the_video_is_a_normal_exit(self) -> None:
        self.event("playing")
        self.assertEqual(self.event("eos"), vg.EXIT_OK)

    def test_an_error_before_the_first_picture_means_use_mpv(self) -> None:
        self.assertEqual(self.event("error", "Internal data stream error"), vg.EXIT_FALLBACK)

    def test_an_error_after_the_picture_is_a_real_failure(self) -> None:
        self.event("playing")
        self.assertEqual(self.event("error", "decoder died"), vg.EXIT_ERROR)

    def test_a_software_decoder_means_use_mpv(self) -> None:
        self.assertEqual(self.event("software_decoder", "avdec_h265"), vg.EXIT_FALLBACK)

    def test_a_software_decoder_that_shows_up_after_the_picture_is_left_alone(self) -> None:
        self.event("playing")
        self.assertIsNone(self.event("software_decoder", "avdec_aac_fixed"))

    def test_no_picture_in_time_means_use_mpv(self) -> None:
        self.assertIsNone(self.helper.step(0.0))
        self.clock.now += 14.9
        self.assertIsNone(self.helper.step(0.0))
        self.clock.now += 0.2
        self.assertEqual(self.helper.step(0.0), vg.EXIT_FALLBACK)

    def test_a_picture_in_time_cancels_the_wait(self) -> None:
        self.event("playing")
        self.clock.now += 100
        self.assertIsNone(self.helper.step(0.0))

    def test_paused_before_the_picture_is_not_a_failure(self) -> None:
        self.command("cycle", "pause")
        self.clock.now += 100
        self.assertIsNone(self.helper.step(0.0))

    def test_the_first_result_wins(self) -> None:
        self.event("eos")
        self.event("error", "late")
        self.assertEqual(self.helper.exit_code, vg.EXIT_OK)

    def test_run_loops_until_something_ends_it(self) -> None:
        self.server.commands.append(["quit"])
        self.assertEqual(self.helper.run(), vg.EXIT_OK)


class LoggingTests(HelperCase):
    """What the helper says is all anyone has to go on when a video ends early, so it says why."""

    def say(self, action: Any) -> str:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            action()
        return buffer.getvalue()

    def test_the_first_picture_says_how_long_it_took(self) -> None:
        self.clock.now += 2.34
        self.assertIn("Picture is up after 2.3 s", self.say(lambda: self.event("playing")))

    def test_every_way_of_ending_gives_its_reason(self) -> None:
        self.assertIn("the video reached its end", self.say(lambda: self.event("eos")))
        other = HelperCase("run")
        other.setUp()
        self.assertIn("told to quit", self.say(lambda: other.command("quit")))
        third = HelperCase("run")
        third.setUp()
        third.helper.stop_requested = True
        self.assertIn("asked to stop", self.say(lambda: third.helper.step(0.0)))

    def test_only_the_first_ending_is_announced(self) -> None:
        text = self.say(lambda: (self.event("eos"), self.command("quit")))
        self.assertEqual(text.count("Ending with code"), 1)

    def test_a_verbose_helper_reports_how_far_the_video_has_got(self) -> None:
        helper = vg.Helper(self.playback, self.server, clock=self.clock, verbose=True, report_every=5.0)
        helper.picture = True
        helper.step(0.0)  # nothing yet
        self.clock.now += 5.1
        text = self.say(lambda: helper.step(0.0))
        self.assertIn("video position 12.5 s after 5.1 s", text)
        self.assertEqual(self.say(lambda: helper.step(0.0)), "")  # not again until 5 s later

    def test_a_quiet_helper_does_not_report_progress(self) -> None:
        self.helper.picture = True
        self.clock.now += 60
        self.assertEqual(self.say(lambda: self.helper.step(0.0)), "")

    def test_an_unknown_position_is_said_so(self) -> None:
        self.playback.position = None
        helper = vg.Helper(self.playback, self.server, clock=self.clock, verbose=True, report_every=1.0)
        helper.picture = True
        self.clock.now += 1.5
        self.assertIn("video position unknown", self.say(lambda: helper.step(0.0)))


class DiagnosticTests(unittest.TestCase):
    """--verbose: what really reached the TV, which the running clock cannot say."""

    def verbose_playback(self) -> Tuple[vg.GstPlayback, FakeGst, FakeElement]:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4", "sysdefault:CARD=vc4hdmi", verbose=True)
        playback.start()
        return playback, gst, gst.made["playbin"]

    def test_the_pictures_and_the_sound_that_reach_the_sinks_are_counted(self) -> None:
        playback, gst, _ = self.verbose_playback()
        video_probe = gst.made["kmssink"].sink_pad.probes[0]
        audio_probe = gst.audio_bin.sink_pad.probes[0]
        for _ in range(3):
            self.assertEqual(video_probe(None, None, None), FakeGst.PadProbeReturn.OK)
        audio_probe(None, None, None)
        self.assertEqual(playback.counters(), {"video frames": 3, "audio buffers": 1})

    def test_without_verbose_nothing_is_counted_and_no_probe_is_added(self) -> None:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4")
        playback.start()
        self.assertEqual(playback.counters(), {})
        self.assertEqual(gst.made["kmssink"].sink_pad.probes, [])

    def test_a_pad_that_cannot_be_probed_does_not_stop_the_video(self) -> None:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        original = gst.ElementFactory.make

        def make(kind: str, name: str) -> Optional[FakeElement]:
            element = original(kind, name)
            if kind == "kmssink" and element is not None:
                element.get_static_pad = lambda _name: None  # type: ignore[method-assign]
            return element

        gst.ElementFactory.make = staticmethod(make)  # type: ignore[method-assign]
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            playback.start()
        self.assertIn("Could not count the video buffers", buffer.getvalue())
        self.assertEqual(gst.made["playbin"].states, [FakeGst.State.PLAYING])

    def test_warnings_always_come_out_and_quality_reports_only_when_verbose(self) -> None:
        for verbose, expected in ((False, [("warning", "Late frame (v4l2 buffer)")]),
                                  (True, [("warning", "Late frame (v4l2 buffer)"), ("qos", 600, 12)])):
            gst = FakeGst()
            playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=verbose)
            playback.start()
            bus = gst.made["playbin"].bus
            bus.messages += [
                FakeMessage(FakeGst.MessageType.WARNING, error="Late frame", debug="v4l2 buffer"),
                FakeMessage(FakeGst.MessageType.QOS, states=(600, 12, 0)),
                FakeMessage(FakeGst.MessageType.QOS, states=(700, 0, 0)),  # nothing dropped: not worth saying
            ]
            self.assertEqual(playback.poll(), expected, verbose)

    def say(self, action: Any) -> str:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            action()
        return buffer.getvalue()

    def test_the_progress_line_carries_the_counts(self) -> None:
        playback = FakePlayback()
        playback.counters = lambda: {"video frames": 600, "audio buffers": 700}  # type: ignore[method-assign]
        clock = FakeClock()
        helper = vg.Helper(playback, FakeServer(), clock=clock, verbose=True, report_every=5.0)
        helper.picture = True
        clock.now += 5.5
        line = self.say(lambda: helper.step(0.0))
        self.assertIn("video frames 600 (+600), audio buffers 700 (+700)", line)
        self.assertIn("sound level 0.250", line)
        self.assertIn("sound at the HDMI card |####..|", line)
        self.assertIn("pipeline playing, volume 1.00, muted False", line)

    def test_warnings_and_dropped_frames_are_printed(self) -> None:
        playback, server = FakePlayback(), FakeServer()
        playback.events = [("warning", "Late frame"), ("qos", 600, 12)]
        quiet = vg.Helper(playback, server)
        self.assertEqual(self.say(lambda: quiet.step(0.0)), "GStreamer warning: Late frame\n")
        playback.events = [("qos", 600, 12)]
        loud = vg.Helper(playback, server, verbose=True)
        self.assertIn("12 dropped", self.say(lambda: loud.step(0.0)))


class TraceTests(unittest.TestCase):
    """The trace that shows, after the fact, what a pause or a seek did to the picture and the sound."""

    def setUp(self) -> None:
        self.playback = FakePlayback()
        self.counts = {"video frames": 0, "audio buffers": 0}
        self.playback.counters = lambda: dict(self.counts)  # type: ignore[method-assign]
        self.server = FakeServer()
        self.clock = FakeClock()
        self.helper = vg.Helper(self.playback, self.server, clock=self.clock, verbose=True)
        self.helper.picture = True

    def say(self, action: Any) -> str:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            action()
        return buffer.getvalue()

    def advance(self, seconds: float, video: int = 0, audio: int = 0) -> str:
        self.clock.now += seconds
        self.counts["video frames"] += video
        self.counts["audio buffers"] += audio
        return self.say(lambda: self.helper.step(0.0))

    def test_a_command_is_logged_with_a_timestamp_how_long_it_took_and_the_state_after(self) -> None:
        self.server.commands.append(["cycle", "pause"])
        text = self.say(lambda: self.helper.step(0.0))
        self.assertRegex(text, r'\d\d:\d\d:\d\d\.\d{3} command \["cycle", "pause"\] took \d+ ms, pipeline now playing')

    def test_only_the_commands_people_cause_are_logged(self) -> None:
        for command in (["observe_property", 1, "pause"], ["osd-overlay", 1, "none", ""]):
            self.server.commands.append(command)
            self.assertNotIn("command", self.say(lambda: self.helper.step(0.0)))
        for command in (["seek", 10, "relative"], ["set_property", "volume", 70], ["set_property", "mute", True]):
            self.server.commands.append(command)
            self.assertIn("command", self.say(lambda: self.helper.step(0.0)))

    def test_a_quiet_helper_logs_no_commands(self) -> None:
        helper = vg.Helper(self.playback, self.server, clock=self.clock)
        self.server.commands.append(["cycle", "pause"])
        self.assertEqual(self.say(lambda: helper.step(0.0)), "")

    def test_after_a_command_the_progress_comes_every_second_and_then_settles_to_every_ten(self) -> None:
        self.server.commands.append(["seek", 10, "relative"])
        self.say(lambda: self.helper.step(0.0))
        lines = [self.advance(1.0, 24, 47) for _ in range(8)]
        self.assertTrue(all("Playing:" in line for line in lines[:7]), lines)
        later = [self.advance(1.0, 24, 47) for _ in range(8)]
        self.assertEqual(sum("Playing:" in line for line in later), 0, later)  # quiet again until ten seconds have passed
        self.assertIn("Playing:", self.advance(1.0, 24, 47))  # ten seconds after the last one of the burst

    def test_a_progress_line_says_how_much_each_stream_moved_since_the_last_one(self) -> None:
        self.helper._last_report = self.clock.now - 10.0
        first = self.advance(0.0, 240, 470)
        self.assertIn("video frames 240 (+240), audio buffers 470 (+470)", first)
        self.helper._last_report = self.clock.now - 10.0
        second = self.advance(0.0, 240, 12)
        self.assertIn("video frames 480 (+240), audio buffers 482 (+12)", second)

    def test_a_stream_that_stops_while_the_video_plays_is_reported_once_and_again_when_it_moves(self) -> None:
        self.advance(0.5, 12, 24)
        self.assertEqual(self.advance(1.0, 24, 0), "")  # the sound has been still for 1.0 s: not yet
        stuck = self.advance(0.6, 14, 0)
        self.assertIn("audio buffers has not moved for 1.5 s (stuck at 24)", stuck)
        self.assertNotIn("video frames has not moved", stuck)
        self.assertEqual(self.advance(1.0, 24, 0), "")  # said once
        back = self.advance(0.1, 2, 5)
        self.assertIn("audio buffers is moving again after 2.7 s", back)

    def test_a_paused_video_is_not_a_stall(self) -> None:
        self.helper.paused = True
        self.advance(0.5, 12, 24)
        self.assertEqual(self.advance(5.0, 0, 0), "")

    def test_a_command_restarts_the_stall_timers(self) -> None:
        self.advance(0.5, 12, 24)
        self.advance(1.0, 0, 0)
        self.server.commands.append(["cycle", "pause"])
        self.advance(0.0, 0, 0)
        self.server.commands.append(["cycle", "pause"])  # resumed
        self.advance(0.0, 0, 0)
        self.assertNotIn("has not moved", self.advance(1.0, 0, 0))  # the clock for it started again at the command
        self.assertIn("has not moved", self.advance(0.6, 0, 0))

    def test_nothing_is_watched_before_the_first_picture(self) -> None:
        self.helper.picture = False
        self.assertEqual(self.advance(10.0, 0, 0), "")


class DebugWindowTests(unittest.TestCase):
    def say(self, action: Any) -> str:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            action()
        return buffer.getvalue()

    def make(self) -> Tuple[vg.Helper, FakePlayback, FakeServer, FakeClock]:
        playback, server, clock = FakePlayback(), FakeServer(), FakeClock()
        playback.counters = lambda: {"video frames": 1, "audio buffers": 1}  # type: ignore[method-assign]
        helper = vg.Helper(playback, server, clock=clock, verbose=True, debug_windows=True)
        helper.picture = True
        return helper, playback, server, clock

    def test_the_heavy_debug_lines_are_off_unless_asked_for(self) -> None:
        playback, server, clock = FakePlayback(), FakeServer(), FakeClock()
        helper = vg.Helper(playback, server, clock=clock, verbose=True)  # verbose but no debug windows
        helper.picture = True
        server.commands.append(["seek", 10, "relative"])
        text = self.say(lambda: helper.step(0.0))
        self.assertNotIn("debug lines", text)
        self.assertIn("command", text)  # the timing line is still there
        self.assertEqual([c for c in playback.calls if c[0] == "debug"], [])

    def test_gstreamers_debug_lines_are_on_only_around_a_command(self) -> None:
        helper, playback, server, clock = self.make()
        server.commands.append(["cycle", "pause"])
        text = self.say(lambda: helper.step(0.0))
        self.assertIn("GStreamer debug lines on", text)
        self.assertEqual([c for c in playback.calls if c[0] == "debug"], [("debug", True)])
        clock.now += vg.BURST_SECONDS + 0.5
        text = self.say(lambda: helper.step(0.0))
        self.assertIn("GStreamer debug lines off", text)
        self.assertEqual([c for c in playback.calls if c[0] == "debug"], [("debug", True), ("debug", False)])

    def test_another_command_inside_the_window_keeps_it_open(self) -> None:
        helper, playback, server, clock = self.make()
        for _ in range(3):
            server.commands.append(["seek", 10, "relative"])
            clock.now += 2.0
            self.say(lambda: helper.step(0.0))
        self.assertEqual([c for c in playback.calls if c[0] == "debug"], [("debug", True)])

    def test_a_quiet_helper_never_turns_it_on(self) -> None:
        playback, server, clock = FakePlayback(), FakeServer(), FakeClock()
        helper = vg.Helper(playback, server, clock=clock)
        server.commands.append(["cycle", "pause"])
        self.say(lambda: helper.step(0.0))
        self.assertEqual([c for c in playback.calls if c[0] == "debug"], [])

    def test_the_wrapper_sets_the_categories_and_resets_them(self) -> None:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        playback.set_debug(True)
        playback.set_debug(False)
        self.assertEqual(gst.debug_calls[0], ("active", True))
        self.assertEqual(gst.debug_calls[1], ("threshold", vg.DEBUG_CATEGORIES, False))
        self.assertEqual(gst.debug_calls[2], ("active", True))
        self.assertEqual(gst.debug_calls[3], ("threshold", vg.QUIET_CATEGORIES, True))
        self.assertIn("alsa:2", vg.QUIET_CATEGORIES)  # an underrun ("xrun recovery") is a warning from alsa
        for category in ("alsa:", "ringbuffer:", "audiobasesink:4"):  # the sound output; INFO only: DEBUG prints every buffer
            self.assertIn(category, vg.DEBUG_CATEGORIES)

    def test_a_gstreamer_that_refuses_the_debug_calls_does_not_matter(self) -> None:
        gst = FakeGst()

        def boom(*args: Any) -> None:
            raise RuntimeError("no debug in this build")

        gst.debug_set_active = boom  # type: ignore[method-assign]
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        self.assertIn("Could not change GStreamer's debug level", self.say(lambda: playback.set_debug(True)))

    def test_the_start_says_when_gstreamers_own_clock_began(self) -> None:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        self.assertIn("GStreamer started", self.say(playback.start))
        quiet = vg.GstPlayback(FakeGst(), "/v/a.mp4")
        self.assertNotIn("GStreamer started", self.say(quiet.start))


class SoundLevelTests(unittest.TestCase):
    def test_peak_level_of_16_bit_sound(self) -> None:
        import struct

        data = struct.pack("<4h", 0, -16384, 8000, 3)
        self.assertAlmostEqual(vg.peak_level(data, "S16LE"), 0.5)
        self.assertEqual(vg.peak_level(struct.pack("<4h", 0, 0, 0, 0), "S16LE"), 0.0)
        self.assertEqual(vg.peak_level(b"", "S16LE"), 0.0)

    def test_peak_level_of_float_sound(self) -> None:
        import struct

        self.assertAlmostEqual(vg.peak_level(struct.pack("<3f", 0.1, -0.6, 0.3), "F32LE"), 0.6, places=5)
        self.assertEqual(vg.peak_level(struct.pack("<2f", 0.0, 0.0), "F32LE"), 0.0)
        self.assertEqual(vg.peak_level(struct.pack("<2f", 4.0, 0.0), "F32LE"), 1.0)  # louder than full scale counts as full
        self.assertEqual(vg.peak_level(struct.pack("<2f", float("nan"), 0.5), "F32LE"), 0.5)

    def test_a_ragged_end_and_unknown_formats(self) -> None:
        import struct

        self.assertAlmostEqual(vg.peak_level(struct.pack("<2h", 16384, 0) + b"\x01", "S16LE"), 0.5)
        self.assertIsNone(vg.peak_level(b"abcd", "S24LE"))

    def test_the_pure_python_fallback_agrees(self) -> None:
        import struct
        from unittest import mock

        data = struct.pack("<5h", 100, -20000, 5, 0, 7)
        with mock.patch.object(vg, "audioop", None):
            self.assertAlmostEqual(vg.peak_level(data, "S16LE"), 20000 / 32768.0)

    def test_the_wrapper_measures_what_reaches_the_sound_output_and_resets(self) -> None:
        import struct

        gst = FakeGst()
        gst.MapFlags = type("MapFlags", (), {"READ": 1})
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        playback.start()
        probe = gst.audio_bin.sink_pad.probes[0]

        class Structure:
            def get_string(self, name: str) -> str:
                return "S16LE"

        pad = type("Pad", (), {"get_current_caps": lambda self: type("Caps", (), {"get_structure": lambda s, i: Structure()})()})()

        def info(samples: tuple) -> Any:
            mapped = type("Mapped", (), {"data": struct.pack(f"<{len(samples)}h", *samples)})()
            buffer = type("Buffer", (), {"map": lambda self, flags: (True, mapped), "unmap": lambda self, m: None})()
            return type("Info", (), {"get_buffer": lambda self: buffer})()

        probe(pad, info((0, 8192, -100)), None)
        probe(pad, info((0, 16384)), None)
        self.assertAlmostEqual(playback.take_audio_peak(), 0.5)
        probe(pad, info((0, 0)), None)
        self.assertEqual(playback.take_audio_peak(), 0.0)  # the silence is seen as silence

    def test_without_readable_levels_none_is_reported(self) -> None:
        gst = FakeGst()
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        playback.start()
        gst.audio_bin.sink_pad.probes[0](object(), object(), None)  # a pad and buffer it cannot read
        self.assertIsNone(playback.take_audio_peak())
        self.assertEqual(playback.counters()["audio buffers"], 1)

    def test_the_settings_say_volume_and_mute(self) -> None:
        playback, gst = GstPlaybackTests().make()
        playback.start()
        gst.made["playbin"].properties.update({"volume": 0.25, "mute": True})
        gst.made["playbin"].get_property = lambda name: gst.made["playbin"].properties[name]  # type: ignore[attr-defined]
        self.assertEqual(playback.audio_settings(), "volume 0.25, muted True")


class AlwaysOnSoundTests(unittest.TestCase):
    """The video's sound goes through a second pipeline that never stops, so pausing never stops the HDMI sound stream."""

    def started(self, **kwargs: Any) -> Tuple[vg.GstPlayback, FakeGst, FakeElement]:
        gst = FakeGst(inter=True)
        playback = vg.GstPlayback(gst, "/v/a.mp4", "sysdefault:CARD=vc4hdmi", **kwargs)
        playback.start()
        return playback, gst, gst.made["playbin"]

    def test_the_output_pipeline_plays_to_the_hdmi_card_from_the_start(self) -> None:
        playback, gst, playbin = self.started()
        self.assertEqual(playback.sound_path, "always-on")
        description = gst.launched[0]
        self.assertIn("interaudiosrc name=hop channel=playbox-hdmi", description)
        self.assertIn("audio/x-raw,format=S16LE,rate=48000,channels=2,layout=interleaved", description)
        self.assertIn('alsasink name=hdmi device="sysdefault:CARD=vc4hdmi"', description)
        self.assertEqual(gst.output.states, [FakeGst.State.PLAYING])  # running before the video pipeline starts

    def test_the_video_pipeline_feeds_it_and_keeps_time_to_its_clock(self) -> None:
        _, gst, playbin = self.started()
        self.assertIn("interaudiosink name=feed channel=playbox-hdmi", gst.parsed[0])
        self.assertEqual(playbin.clock_used, "output-clock")

    def test_the_extra_delay_is_taken_out_of_the_sound(self) -> None:
        _, _, playbin = self.started()
        self.assertEqual(playbin.properties["av-offset"], 130_000_000)

    def test_without_a_delay_figure_the_offset_is_left_alone(self) -> None:
        gst = FakeGst(inter=True)
        FakeElement.latency = None
        try:
            vg.GstPlayback(gst, "/v/a.mp4").start()
        finally:
            FakeElement.latency = 130_000_000
        self.assertNotIn("av-offset", gst.made["playbin"].properties)

    def test_the_buffers_counted_are_the_ones_that_reach_the_hdmi_card(self) -> None:
        playback, gst, _ = self.started(verbose=True)
        self.assertEqual(len(gst.output.hdmi.sink_pad.probes), 1)
        gst.output.hdmi.sink_pad.probes[0](None, None, None)
        self.assertEqual(playback.counters()["audio buffers"], 1)

    def test_pausing_and_seeking_touch_only_the_video_pipeline(self) -> None:
        playback, gst, playbin = self.started()
        playback.set_paused(True)
        playback.set_paused(False)
        playback.seek_relative(10)
        self.assertEqual(gst.output.states, [FakeGst.State.PLAYING])  # the sound output never changed state
        self.assertEqual(len(playbin.seeks), 1)

    def test_without_the_inter_elements_the_plain_sound_output_is_used(self) -> None:
        gst = FakeGst(inter=False)
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            playback = vg.GstPlayback(gst, "/v/a.mp4")
            playback.start()
        self.assertEqual(playback.sound_path, "direct")
        self.assertEqual(gst.launched, [])
        self.assertIn("no interaudio", buffer.getvalue())
        self.assertIn('alsasink name=hdmi device="sysdefault:CARD=vc4hdmi"', gst.parsed[0])

    def test_it_can_be_turned_off(self) -> None:
        gst = FakeGst(inter=True)
        playback = vg.GstPlayback(gst, "/v/a.mp4", keep_alive=False)
        playback.start()
        self.assertEqual((playback.sound_path, gst.launched), ("direct", []))

    def test_an_output_pipeline_that_will_not_start_falls_back_to_the_plain_one(self) -> None:
        gst = FakeGst(inter=True)
        original = gst.parse_launch

        def launch(description: str) -> FakeElement:
            pipeline = original(description)
            pipeline.state_result = FakeGst.StateChangeReturn.FAILURE
            return pipeline

        gst.parse_launch = launch  # type: ignore[method-assign]
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            playback = vg.GstPlayback(gst, "/v/a.mp4")
            playback.start()
        self.assertEqual(playback.sound_path, "direct")
        self.assertIn("could not be set up", buffer.getvalue())
        self.assertEqual(gst.output.states[-1], FakeGst.State.NULL)  # and the half-started one was shut down

    def test_a_property_the_element_will_not_take_is_skipped(self) -> None:
        gst = FakeGst(inter=True)
        original = gst.parse_launch

        def launch(description: str) -> FakeElement:
            pipeline = original(description)

            def refuse(name: str, value: Any) -> None:
                raise TypeError("no such property")

            pipeline.hop.set_property = refuse  # type: ignore[method-assign]
            return pipeline

        gst.parse_launch = launch  # type: ignore[method-assign]
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            playback = vg.GstPlayback(gst, "/v/a.mp4")
            playback.start()
        self.assertEqual(playback.sound_path, "always-on")
        self.assertIn("would not take buffer-time", buffer.getvalue())

    def test_closing_stops_the_output_pipeline_too(self) -> None:
        playback, gst, _ = self.started()
        playback.close()
        self.assertEqual(gst.output.states[-1], FakeGst.State.NULL)
        playback.close()
        self.assertEqual(gst.output.states.count(FakeGst.State.NULL), 1)

    def test_a_problem_in_the_output_pipeline_is_reported_but_its_other_messages_are_not(self) -> None:
        playback, gst, playbin = self.started()
        output_bus = gst.output.bus
        output_bus.messages += [
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=gst.output, states=(3, 4, 0)),
            FakeMessage(FakeGst.MessageType.EOS),
            FakeMessage(FakeGst.MessageType.ERROR, error="Could not write to the sound device", debug="alsa"),
            FakeMessage(FakeGst.MessageType.WARNING, error="Underrun", debug=""),
        ]
        self.assertEqual(
            playback.poll(),
            [("error", "Could not write to the sound device (alsa)"), ("warning", "Underrun")],
        )

    def run_main(self, argv: List[str], env: Dict[str, str]) -> FakeGst:
        import os
        from unittest import mock

        gst = FakeGst(inter=True)
        original = gst.ElementFactory.make

        def make(kind: str, name: str) -> Optional[FakeElement]:
            element = original(kind, name)
            if kind == "playbin" and element is not None:
                element.bus.messages += [
                    FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=element, states=(3, 4, 0)),
                    FakeMessage(FakeGst.MessageType.EOS),
                ]
            return element

        gst.ElementFactory.make = staticmethod(make)  # type: ignore[method-assign]
        with mock.patch.dict(os.environ, env):
            self.assertEqual(vg.main([*argv, "/v/a.mp4"], loader=lambda: gst, install_signals=False), vg.EXIT_OK)
        return gst

    def test_by_default_the_program_uses_the_always_on_output(self) -> None:
        self.assertEqual(len(self.run_main([], {}).launched), 1)

    def test_the_command_line_switch_turns_it_off(self) -> None:
        self.assertEqual(self.run_main(["--no-keepalive"], {}).launched, [])

    def test_the_setting_turns_it_off(self) -> None:
        self.assertEqual(self.run_main([], {vg.KEEP_ALIVE_ENV: "0"}).launched, [])


class TimelineTests(unittest.TestCase):
    """One character per 100 ms: was there sound at the HDMI card, only silence, or nothing at all."""

    def make(self) -> vg.GstPlayback:
        playback = vg.GstPlayback(FakeGst(), "/v/a.mp4", verbose=True)
        playback._peak_readable = True
        return playback

    def test_bins_show_sound_silence_and_gaps(self) -> None:
        from unittest import mock

        playback = self.make()
        playback._timeline_from = 100.0
        playback._levels.extend([(100.01, 0.2), (100.05, 0.2), (100.12, 0.0), (100.31, 0.2), (100.38, 0.001)])
        with mock.patch.object(vg.time, "monotonic", return_value=100.5):
            line = playback.take_timeline()
        # 0-100 ms sound, 100-200 only silence, 200-300 no buffers at all, 300-400 sound (the louder one wins), 400-500 none
        self.assertEqual(line, "#. # ")

    def test_nothing_is_reported_before_levels_can_be_read(self) -> None:
        from unittest import mock

        playback = vg.GstPlayback(FakeGst(), "/v/a.mp4", verbose=True)
        playback._timeline_from = 100.0
        with mock.patch.object(vg.time, "monotonic", return_value=101.0):
            self.assertEqual(playback.take_timeline(), "")

    def test_each_call_continues_where_the_last_one_ended(self) -> None:
        from unittest import mock

        playback = self.make()
        playback._timeline_from = 100.0
        playback._levels.append((100.05, 0.2))
        with mock.patch.object(vg.time, "monotonic", return_value=100.2):
            self.assertEqual(len(playback.take_timeline()), 2)
        playback._levels.append((100.25, 0.2))
        with mock.patch.object(vg.time, "monotonic", return_value=100.4):
            self.assertEqual(playback.take_timeline(), "#" + " ")

    def test_a_long_gap_is_capped(self) -> None:
        from unittest import mock

        playback = self.make()
        playback._timeline_from = 0.0
        with mock.patch.object(vg.time, "monotonic", return_value=1000.0):
            self.assertEqual(len(playback.take_timeline()), 100)

    def test_the_probe_feeds_it(self) -> None:
        import struct

        gst = FakeGst()
        gst.MapFlags = type("MapFlags", (), {"READ": 1})
        playback = vg.GstPlayback(gst, "/v/a.mp4", verbose=True)
        playback.start()
        probe = gst.audio_bin.sink_pad.probes[0]

        class Structure:
            def get_string(self, name: str) -> str:
                return "S16LE"

        pad = type("Pad", (), {"get_current_caps": lambda self: type("Caps", (), {"get_structure": lambda s, i: Structure()})()})()
        mapped = type("Mapped", (), {"data": struct.pack("<2h", 0, 8192)})()
        buffer = type("Buffer", (), {"map": lambda self, flags: (True, mapped), "unmap": lambda self, m: None})()
        info = type("Info", (), {"get_buffer": lambda self: buffer})()
        probe(pad, info, None)
        self.assertEqual(len(playback._levels), 1)
        self.assertAlmostEqual(playback._levels[0][1], 0.25)

    def test_the_output_pipeline_uses_a_short_buffer(self) -> None:
        gst = FakeGst(inter=True)
        playback = vg.GstPlayback(gst, "/v/a.mp4")
        playback.start()
        self.assertIn(f"buffer-time={vg.OUTPUT_BUFFER_US}", gst.launched[0])
        self.assertLess(vg.OUTPUT_BUFFER_US, vg.AUDIO_BUFFER_US)


class OutputVariantTests(unittest.TestCase):
    """The always-on output mixes in a faint filler by default; the environment can switch that off or change it."""

    def description(self, variant: Optional[str]) -> str:
        import os
        from unittest import mock

        environment = {} if variant is None else {vg.OUTPUT_VARIANT_ENV: variant}
        with mock.patch.dict(os.environ, environment, clear=False):
            if variant is None:
                os.environ.pop(vg.OUTPUT_VARIANT_ENV, None)
            return vg.GstPlayback(FakeGst(inter=True), "/v/a.mp4")._output_description()

    def test_the_normal_output_mixes_a_faint_never_silent_source_with_the_video_sound(self) -> None:
        text = self.description(None)
        self.assertIn("audiomixer name=mix", text)
        self.assertIn("audiotestsrc is-live=true wave=sine", text)
        self.assertIn(f"volume={vg.FILLER_VOLUME}", text)
        self.assertIn("interaudiosrc name=hop", text)
        self.assertEqual(text.count("mix."), 2)
        self.assertNotIn("sync=false", text)
        self.assertIn(f"buffer-time={vg.OUTPUT_BUFFER_US}", text)

    def test_the_filler_is_far_too_quiet_to_hear(self) -> None:
        self.assertLessEqual(vg.FILLER_VOLUME, 0.001)  # -60 dB or less

    def test_plain_is_the_old_output_without_the_filler(self) -> None:
        text = self.description("plain")
        self.assertTrue(text.startswith("interaudiosrc name=hop"))
        self.assertNotIn("audiomixer", text)
        self.assertNotIn("audiotestsrc", text)
        self.assertNotIn("sync=false", text)

    def test_nosync_turns_off_time_stamp_placement(self) -> None:
        text = self.description("nosync")
        self.assertIn("sync=false", text)
        self.assertIn("audiomixer", text)
        plain = self.description("plain+nosync")
        self.assertIn("sync=false", plain)
        self.assertNotIn("audiomixer", plain)

    def test_junk_and_capitals_are_ignored(self) -> None:
        text = self.description("Plain+whatever")
        self.assertNotIn("audiomixer", text)
        self.assertEqual(self.description("whatever"), self.description(None))

    def test_the_log_names_the_variant_only_when_there_is_one(self) -> None:
        import os
        from io import StringIO
        from unittest import mock

        for variant, expected in (("nosync", "variant nosync"), (None, None)):
            gst = FakeGst(inter=True)
            playback = vg.GstPlayback(gst, "/v/a.mp4")
            environment = {} if variant is None else {vg.OUTPUT_VARIANT_ENV: variant}
            with mock.patch.dict(os.environ, environment), mock.patch("sys.stdout", new=StringIO()) as out:
                if variant is None:
                    os.environ.pop(vg.OUTPUT_VARIANT_ENV, None)
                playback.start()
            if expected:
                self.assertIn(expected, out.getvalue())
            else:
                self.assertNotIn("variant", out.getvalue())


class DiagnosticsNeverStopTheVideoTests(unittest.TestCase):
    """The progress lines are for reading only: on 10 December a list changing under them ended a real video."""

    def say(self, action: Any) -> str:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            action()
        return buffer.getvalue()

    def test_a_progress_line_that_fails_is_switched_off_and_the_video_goes_on(self) -> None:
        playback, server, clock = FakePlayback(), FakeServer(), FakeClock()

        def boom() -> str:
            raise RuntimeError("deque mutated during iteration")

        playback.take_timeline = boom  # type: ignore[attr-defined]
        playback.counters = lambda: {"audio buffers": 1}  # type: ignore[method-assign]
        helper = vg.Helper(playback, server, clock=clock, verbose=True)
        helper.picture = True
        clock.now += vg.REPORT_EVERY_SECONDS + 1
        text = self.say(lambda: helper.step(0.0))
        self.assertIn("progress lines failed", text)
        self.assertIsNone(helper.exit_code)  # still playing
        self.assertFalse(helper.verbose)
        clock.now += vg.REPORT_EVERY_SECONDS + 1
        self.assertEqual(self.say(lambda: helper.step(0.0)), "")  # and no more tries

    def test_the_sound_probe_and_the_timeline_can_run_at_once(self) -> None:
        import threading
        from unittest import mock

        playback = vg.GstPlayback(FakeGst(), "/v/a.mp4", verbose=True)
        playback._peak_readable = True
        stop = threading.Event()
        failures: List[BaseException] = []

        def writer() -> None:
            while not stop.is_set():
                with playback._levels_lock:
                    playback._levels.append((time.monotonic(), 0.2))

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            for _ in range(300):
                try:
                    playback.take_timeline()
                except BaseException as error:  # noqa: BLE001
                    failures.append(error)
                    break
                time.sleep(0.001)
        finally:
            stop.set()
            thread.join()
        self.assertEqual(failures, [])

    def test_the_debug_windows_flag_and_variable_reach_the_helper(self) -> None:
        import os
        from unittest import mock

        for argv, environment, expected in (
            (["--verbose", "--debug-windows"], {}, True),
            (["--verbose"], {vg.DEBUG_WINDOWS_ENV: "1"}, True),
            (["--verbose"], {}, False),
        ):
            captured: List[bool] = []
            original = vg.Helper.__init__

            def spy(self: Any, *args: Any, **kwargs: Any) -> None:
                captured.append(kwargs.get("debug_windows", False))
                kwargs["start_timeout"] = 0.1  # there is no picture here to wait for
                original(self, *args, **kwargs)

            environment = dict(environment)
            with mock.patch.dict(os.environ, environment), mock.patch.object(vg.Helper, "__init__", spy):
                os.environ.pop(vg.DEBUG_WINDOWS_ENV, None) if not environment else None
                vg.main([*argv, "/v/a.mp4"], loader=lambda: FakeGst(), install_signals=False)
            self.assertEqual(captured, [expected], (argv, environment))


# ---- the socket ------------------------------------------------------------------------------------------------------


class UnixServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="vg")  # short: a socket path has about 100 bytes
        self.path = os.path.join(self._tmp, "v.sock")
        self.server = vg.UnixServer(self.path)
        self.addCleanup(self.cleanup)
        self.clients: List[socket.socket] = []

    def cleanup(self) -> None:
        for client in self.clients:
            client.close()
        self.server.close()
        try:
            os.rmdir(self._tmp)
        except OSError:
            pass

    def connect(self) -> socket.socket:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(self.path)
        self.clients.append(client)
        self.server.service(0.5)  # accepts it
        return client

    def test_a_command_sent_as_a_json_line_arrives_as_a_list(self) -> None:
        client = self.connect()
        client.sendall(b'{"command":["cycle","pause"]}\n{"command":["seek",10,"relative"]}\n')
        self.assertEqual(self.server.service(0.5), [["cycle", "pause"], ["seek", 10, "relative"]])

    def test_a_line_that_arrives_in_two_pieces_is_put_together(self) -> None:
        client = self.connect()
        client.sendall(b'{"command":["qu')
        self.assertEqual(self.server.service(0.2), [])
        client.sendall(b'it"]}\n')
        self.assertEqual(self.server.service(0.5), [["quit"]])

    def test_junk_is_skipped(self) -> None:
        client = self.connect()
        client.sendall(b'not json\n[1,2]\n{"command":[]}\n{"command":[5]}\n{"nope":1}\n{"command":["quit"]}\n')
        self.assertEqual(self.server.service(0.5), [["quit"]])

    def test_events_reach_the_client_as_lines(self) -> None:
        client = self.connect()
        self.server.send({"event": "property-change", "id": 1, "name": "pause", "data": True})
        data = client.recv(4096)
        self.assertEqual(json.loads(data.decode()), {"event": "property-change", "id": 1, "name": "pause", "data": True})
        self.assertTrue(data.endswith(b"\n"))

    def test_sending_with_nobody_connected_is_harmless(self) -> None:
        self.server.send({"event": "x"})

    def test_a_client_that_goes_away_is_forgotten(self) -> None:
        client = self.connect()
        client.close()
        self.server.service(0.5)
        self.assertIsNone(self.server.client)
        self.server.send({"event": "x"})

    def test_a_new_client_replaces_the_old_one(self) -> None:
        first = self.connect()
        second = self.connect()
        second.sendall(b'{"command":["quit"]}\n')
        self.assertEqual(self.server.service(0.5), [["quit"]])
        self.assertEqual(first.recv(10), b"")  # the first was closed

    def test_a_stale_socket_file_does_not_stop_it_listening(self) -> None:
        self.server.close()
        Path(self.path).write_text("left over")
        self.server = vg.UnixServer(self.path)
        self.connect()

    def test_closing_removes_the_socket_file(self) -> None:
        self.server.close()
        self.assertFalse(os.path.exists(self.path))

    def test_a_very_long_line_with_no_end_is_dropped_not_kept_forever(self) -> None:
        client = self.connect()
        client.setblocking(False)  # a Unix socket holds only a few KB on some systems: send as the server reads
        sent = 0
        while sent <= vg.MAX_LINE_BYTES + 10:
            try:
                sent += client.send(b"x" * 4096)
            except BlockingIOError:
                pass
            self.server.service(0.01)
        self.assertLess(len(self.server._rx), vg.MAX_LINE_BYTES + 4096 + 1)
        self.assertEqual(self.server.service(0.05), [])
        client.send(b'{"command":["quit"]}\n')
        self.assertEqual(self.server.service(0.5), [["quit"]])  # and it listens normally afterwards


class ParseCommandTests(unittest.TestCase):
    def test_only_a_non_empty_list_starting_with_a_name_counts(self) -> None:
        self.assertEqual(vg.parse_command(b'{"command":["quit"]}'), ["quit"])
        for bad in (b"", b"[", b'"quit"', b'{"command":"quit"}', b'{"command":[]}', b'{"command":[1]}'):
            self.assertIsNone(vg.parse_command(bad), bad)


# ---- the GStreamer wrapper, against a stand-in -----------------------------------------------------------------------


class FakeFeature:
    def __init__(self, name: str) -> None:
        self.name = name
        self.rank: Optional[int] = None

    def set_rank(self, rank: int) -> None:
        self.rank = rank


class FakeRegistry:
    def __init__(self, names: Tuple[str, ...]) -> None:
        self.features = {name: FakeFeature(name) for name in names}

    def lookup_feature(self, name: str) -> Optional[FakeFeature]:
        return self.features.get(name)


class FakeBus:
    def __init__(self) -> None:
        self.messages: List[Any] = []

    def pop_filtered(self, mask: int) -> Any:
        for index, message in enumerate(self.messages):
            if message.type & mask:
                return self.messages.pop(index)
        return None


class FakeMessage:
    def __init__(self, kind: int, src: Any = None, error: str = "", debug: str = "", states: Tuple[int, int, int] = (0, 0, 0)) -> None:
        self.type = kind
        self.src = src
        self._error = error
        self._debug = debug
        self._states = states

    def parse_error(self) -> Tuple[Any, str]:
        return type("GError", (), {"message": self._error})(), self._debug

    parse_warning = parse_error

    def parse_qos_stats(self) -> Tuple[int, int, int]:
        return (3, self._states[0], self._states[1])

    def parse_state_changed(self) -> Tuple[int, int, int]:
        return self._states


class FakePad:
    def __init__(self) -> None:
        self.probes: List[Any] = []

    def add_probe(self, kind: int, callback: Any, data: Any) -> int:
        self.probes.append(callback)
        return len(self.probes)


class FakeElement:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.sink_pad = FakePad()
        self.properties: Dict[str, Any] = {}
        self.signals: Dict[str, Any] = {}
        self.states: List[int] = []
        self.seeks: List[Tuple[Any, int, int]] = []
        self.position: Optional[int] = 60 * FakeGst.SECOND
        self.duration: Optional[int] = 600 * FakeGst.SECOND
        self.bus = FakeBus()
        self.state_result = 1  # success

    def set_property(self, name: str, value: Any) -> None:
        self.properties[name] = value

    def connect(self, signal: str, callback: Any) -> None:
        self.signals[signal] = callback

    def get_bus(self) -> FakeBus:
        return self.bus

    def get_static_pad(self, name: str) -> FakePad:
        return self.sink_pad

    def get_by_name(self, name: str) -> Any:
        return self

    def set_state(self, state: int) -> int:
        self.states.append(state)
        return self.state_result

    def query_position(self, fmt: Any) -> Tuple[bool, int]:
        return (self.position is not None, self.position or 0)

    def query_duration(self, fmt: Any) -> Tuple[bool, int]:
        return (self.duration is not None, self.duration or 0)

    def seek_simple(self, fmt: Any, flags: int, position: int) -> bool:
        self.seeks.append((fmt, flags, position))
        return True

    def use_clock(self, clock: Any) -> None:
        self.clock_used = clock

    def get_clock(self) -> Any:
        return "output-clock"

    def get_state(self, timeout: int) -> Tuple[int, int, int]:
        return (1, self.states[-1] if self.states else 1, 0)

    def query(self, query: Any) -> bool:
        return self.latency is not None

    latency: Optional[int] = 130_000_000
    clock_used: Any = None


class FakeGst:
    """Just the parts of PyGObject's Gst module that video_gst uses."""

    SECOND = 1_000_000_000

    class State:
        NULL, PAUSED, PLAYING = 1, 3, 4

    class StateChangeReturn:
        FAILURE, SUCCESS = 0, 1

    class MessageType:
        ERROR, EOS, STATE_CHANGED, WARNING, QOS = 1, 2, 4, 8, 16

    class PadProbeType:
        BUFFER = 1

    class PadProbeReturn:
        OK = 0

    class Format:
        TIME = 3

    class SeekFlags:
        FLUSH, KEY_UNIT = 1, 4
        SNAP_BEFORE, SNAP_AFTER = 32, 64

    def __init__(
        self,
        features: Tuple[str, ...] = ("v4l2h264dec", "avdec_h264"),
        kmssink: bool = True,
        inter: bool = False,
    ) -> None:
        self.inter = inter
        self.launched: List[str] = []
        self.registry = FakeRegistry(features)
        self.made: Dict[str, FakeElement] = {}
        self.kmssink = kmssink
        self.initialised = False
        self.parsed: List[str] = []
        self.debug_calls: List[tuple] = []

        class Registry:
            @staticmethod
            def get() -> FakeRegistry:
                return outer.registry

        class ElementFactory:
            @staticmethod
            def find(name: str) -> Any:
                return object() if outer.inter and name.startswith("interaudio") else None

            @staticmethod
            def make(kind: str, name: str) -> Optional[FakeElement]:
                if kind == "kmssink" and not outer.kmssink:
                    return None
                element = FakeElement(kind)
                outer.made[kind] = element
                return element

        outer = self
        self.Registry = Registry
        self.ElementFactory = ElementFactory

    def init(self, argv: Any) -> None:
        self.initialised = True

    class Query:
        @staticmethod
        def new_latency() -> Any:
            return type("LatencyQuery", (), {"parse_latency": lambda self: (True, FakeElement.latency, 2 * FakeElement.latency)})()

    def parse_launch(self, description: str) -> FakeElement:
        self.launched.append(description)
        pipeline = FakeElement("output-pipeline")
        pipeline.hop = FakeElement("interaudiosrc")
        pipeline.hdmi = FakeElement("alsasink")
        pipeline.get_by_name = lambda name: pipeline.hop if name == "hop" else pipeline.hdmi  # type: ignore[method-assign]
        self.output = pipeline
        return pipeline

    def debug_set_active(self, active: bool) -> None:
        self.debug_calls.append(("active", active))

    def debug_set_threshold_from_string(self, spec: str, reset: bool) -> None:
        self.debug_calls.append(("threshold", spec, reset))

    def parse_bin_from_description(self, description: str, ghost: bool) -> Any:
        self.parsed.append(description)
        self.audio_bin = FakeElement("audio-bin")
        return self.audio_bin


class GstPlaybackTests(unittest.TestCase):
    def make(self, gst: Optional[FakeGst] = None, path: str = "/home/playbox/playbox-videos/My Movie (1999).mp4") -> Tuple[vg.GstPlayback, FakeGst]:
        gst = gst or FakeGst()
        playback = vg.GstPlayback(gst, path, "sysdefault:CARD=vc4hdmi")
        return playback, gst

    def started(self, **kwargs: Any) -> Tuple[vg.GstPlayback, FakeGst, FakeElement]:
        playback, gst = self.make(**kwargs)
        playback.start()
        return playback, gst, gst.made["playbin"]

    def test_the_pipeline_is_built_for_hardware_decoding_and_the_tv(self) -> None:
        playback, gst, playbin = self.started()
        self.assertTrue(gst.initialised)
        self.assertEqual(playbin.properties["uri"], "file:///home/playbox/playbox-videos/My%20Movie%20%281999%29.mp4")
        self.assertIs(playbin.properties["video-sink"], gst.made["kmssink"])
        self.assertIs(playbin.properties["audio-sink"], gst.audio_bin)
        self.assertEqual(playbin.properties["flags"], 0x1 | 0x2 | 0x10 | 0x40)  # video, audio, soft volume, native video
        self.assertEqual(playbin.states, [FakeGst.State.PLAYING])
        self.assertIn("deep-element-added", playbin.signals)

    def test_the_hardware_decoder_is_preferred_and_the_software_h264_one_is_demoted(self) -> None:
        _, gst, _ = self.started()
        self.assertGreater(gst.registry.features["v4l2h264dec"].rank, 256)
        self.assertEqual(gst.registry.features["avdec_h264"].rank, 0)

    def test_the_sound_goes_to_the_hdmi_card_in_stereo_with_a_big_buffer(self) -> None:
        _, gst, _ = self.started()
        description = gst.parsed[0]
        self.assertIn('alsasink name=hdmi device="sysdefault:CARD=vc4hdmi"', description)
        self.assertIn("audio/x-raw,channels=2", description)
        self.assertIn("buffer-time=500000", description)

    def test_no_hardware_decoder_means_use_mpv(self) -> None:
        playback, _ = self.make(FakeGst(features=("avdec_h264",)))
        with self.assertRaises(vg.PlaybackUnavailable):
            playback.start()

    def test_no_kmssink_means_use_mpv(self) -> None:
        playback, _ = self.make(FakeGst(kmssink=False))
        with self.assertRaises(vg.PlaybackUnavailable):
            playback.start()

    def test_a_pipeline_that_will_not_start_means_use_mpv(self) -> None:
        gst = FakeGst()
        playback, _ = self.make(gst)
        original = gst.ElementFactory.make

        def make(kind: str, name: str) -> Optional[FakeElement]:
            element = original(kind, name)
            if kind == "playbin" and element is not None:
                element.state_result = FakeGst.StateChangeReturn.FAILURE
            return element

        gst.ElementFactory.make = staticmethod(make)  # type: ignore[method-assign]
        with self.assertRaises(vg.PlaybackUnavailable):
            playback.start()

    def message(self, gst: FakeGst, kind: int, **kwargs: Any) -> FakeMessage:
        return FakeMessage(kind, **kwargs)

    def test_playing_is_reported_once_and_only_for_the_player_itself(self) -> None:
        playback, gst, playbin = self.started()
        other = object()
        playbin.bus.messages += [
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=other, states=(3, 4, 0)),
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=playbin, states=(1, 3, 4)),
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=playbin, states=(3, 4, 0)),
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=playbin, states=(4, 3, 0)),
            FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=playbin, states=(3, 4, 0)),
        ]
        self.assertEqual(playback.poll(), [("playing",)])
        self.assertEqual(playback.poll(), [])

    def test_errors_and_the_end_come_out_as_events(self) -> None:
        playback, gst, playbin = self.started()
        playbin.bus.messages += [
            FakeMessage(FakeGst.MessageType.ERROR, error="Could not decode", debug="v4l2: no frames"),
            FakeMessage(FakeGst.MessageType.ERROR, error="Bare"),
            FakeMessage(FakeGst.MessageType.EOS),
        ]
        self.assertEqual(
            playback.poll(),
            [("error", "Could not decode (v4l2: no frames)"), ("error", "Bare"), ("eos",)],
        )

    def element(self, name: str, klass: str) -> Any:
        factory = type("Factory", (), {"get_name": lambda self: name, "get_klass": lambda self: klass})()
        return type("Element", (), {"get_factory": lambda self: factory})()

    def test_a_software_video_decoder_is_noticed_and_nothing_else(self) -> None:
        playback, gst, playbin = self.started()
        added = playbin.signals["deep-element-added"]
        added(playbin, None, self.element("avdec_h265", "Codec/Decoder/Video"))
        added(playbin, None, self.element("v4l2h264dec", "Codec/Decoder/Video/Hardware"))
        added(playbin, None, self.element("avdec_aac", "Codec/Decoder/Audio"))
        added(playbin, None, self.element("h264parse", "Codec/Parser/Converter/Video"))
        added(playbin, None, type("E", (), {"get_factory": lambda self: None})())
        self.assertEqual(playback.poll(), [("software_decoder", "avdec_h265")])

    def test_pausing_and_resuming(self) -> None:
        playback, _, playbin = self.started()
        playback.set_paused(True)
        playback.set_paused(False)
        self.assertEqual(playbin.states, [FakeGst.State.PLAYING, FakeGst.State.PAUSED, FakeGst.State.PLAYING])

    def test_a_relative_seek_goes_from_the_current_position(self) -> None:
        playback, _, playbin = self.started()
        playback.seek_relative(10)
        playback.seek_relative(-60)
        positions = [seek[2] for seek in playbin.seeks]
        self.assertEqual(positions, [70 * FakeGst.SECOND, 0])
        # Forward to the next key frame, back to the one before: with key frames 10 seconds apart, a skip that always took
        # the one before would land where it started.
        flags = FakeGst.SeekFlags
        self.assertEqual(playbin.seeks[0][1], flags.FLUSH | flags.KEY_UNIT | flags.SNAP_AFTER)
        self.assertEqual(playbin.seeks[1][1], flags.FLUSH | flags.KEY_UNIT | flags.SNAP_BEFORE)

    def test_a_seek_never_goes_before_the_start_or_to_the_very_end(self) -> None:
        playback, _, playbin = self.started()
        playbin.position = 5 * FakeGst.SECOND
        playback.seek_relative(-60)
        playbin.position = 595 * FakeGst.SECOND
        playback.seek_relative(60)
        self.assertEqual([seek[2] for seek in playbin.seeks], [0, 599 * FakeGst.SECOND])

    def test_a_seek_when_the_position_is_not_known_yet_does_nothing(self) -> None:
        playback, _, playbin = self.started()
        playbin.position = None
        playback.seek_relative(10)
        self.assertEqual(playbin.seeks, [])

    def test_a_seek_without_a_known_duration_still_works(self) -> None:
        playback, _, playbin = self.started()
        playbin.duration = None
        playback.seek_relative(10)
        self.assertEqual([seek[2] for seek in playbin.seeks], [70 * FakeGst.SECOND])

    def test_the_position_in_seconds(self) -> None:
        playback, _, playbin = self.started()
        self.assertEqual(playback.position_seconds(), 60.0)
        playbin.position = None
        self.assertIsNone(playback.position_seconds())
        playback.close()
        self.assertIsNone(playback.position_seconds())

    def test_volume_follows_a_squared_curve_and_mute_is_passed_on(self) -> None:
        playback, _, playbin = self.started()
        playback.set_volume(100)
        self.assertEqual(playbin.properties["volume"], 1.0)
        playback.set_volume(50)
        self.assertEqual(playbin.properties["volume"], 0.25)
        playback.set_volume(0)
        self.assertEqual(playbin.properties["volume"], 0.0)
        playback.set_mute(True)
        self.assertIs(playbin.properties["mute"], True)

    def test_closing_stops_the_pipeline_and_is_safe_twice(self) -> None:
        playback, _, playbin = self.started()
        playback.close()
        playback.close()
        self.assertEqual(playbin.states[-1], FakeGst.State.NULL)
        self.assertEqual(playbin.states.count(FakeGst.State.NULL), 1)

    def test_polling_before_the_start_gives_nothing(self) -> None:
        playback, _ = self.make()
        self.assertEqual(playback.poll(), [])


# ---- the program ------------------------------------------------------------------------------------------------------


class MainTests(unittest.TestCase):
    def run_main(self, gst: Any = None, loader: Any = None, extra: Tuple[str, ...] = ()) -> int:
        def default_loader() -> Any:
            if gst is None:
                raise ImportError("No module named 'gi'")
            return gst

        return vg.main(["--audio-device", "sysdefault:CARD=vc4hdmi", *extra, "/videos/a.mp4"], loader=loader or default_loader, install_signals=False)

    def test_without_pygobject_it_asks_for_mpv(self) -> None:
        self.assertEqual(self.run_main(), vg.EXIT_FALLBACK)

    def test_without_the_hardware_decoder_it_asks_for_mpv(self) -> None:
        self.assertEqual(self.run_main(FakeGst(features=("avdec_h264",))), vg.EXIT_FALLBACK)

    def test_a_mistake_during_start_up_also_asks_for_mpv(self) -> None:
        def boom() -> Any:
            raise AttributeError("module 'Gst' has no attribute 'Nope'")

        self.assertEqual(self.run_main(loader=boom), vg.EXIT_FALLBACK)

    def test_a_video_that_plays_to_the_end_exits_zero(self) -> None:
        gst = FakeGst()
        original = gst.ElementFactory.make

        def make(kind: str, name: str) -> Optional[FakeElement]:
            element = original(kind, name)
            if kind == "playbin" and element is not None:
                element.bus.messages += [
                    FakeMessage(FakeGst.MessageType.STATE_CHANGED, src=element, states=(3, 4, 0)),
                    FakeMessage(FakeGst.MessageType.EOS),
                ]
            return element

        gst.ElementFactory.make = staticmethod(make)  # type: ignore[method-assign]
        self.assertEqual(self.run_main(gst), vg.EXIT_OK)
        self.assertEqual(gst.made["playbin"].states[-1], FakeGst.State.NULL)

    def test_it_listens_on_the_socket_and_cleans_up(self) -> None:
        gst = FakeGst()
        original = gst.ElementFactory.make

        def make(kind: str, name: str) -> Optional[FakeElement]:
            element = original(kind, name)
            if kind == "playbin" and element is not None:
                element.bus.messages += [FakeMessage(FakeGst.MessageType.ERROR, error="no frames")]
            return element

        gst.ElementFactory.make = staticmethod(make)  # type: ignore[method-assign]
        folder = tempfile.mkdtemp(prefix="vg")
        path = os.path.join(folder, "v.sock")
        try:
            self.assertEqual(self.run_main(gst, extra=("--socket", path)), vg.EXIT_FALLBACK)  # the error came before a picture
            self.assertFalse(os.path.exists(path))
        finally:
            os.rmdir(folder)

    def test_the_program_prints_why_it_gives_up(self) -> None:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.run_main()
        self.assertIn("cannot play this here", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
