from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from playbox.playback import (
    GStreamerPlayback,
    PlaybackBlockedError,
    PlaybackError,
    SILENCE_VOLUME,
    SPOKEN_NAVIGATION_DUCK_FACTOR,
    smart_resume_rewind_seconds,
)


class FakePlaybin:
    def __init__(self, reject_mute: bool = False) -> None:
        self.reject_mute = reject_mute
        self.properties: dict[str, object] = {}
        self.volume_values: list[float] = []
        self.states: list[object] = []
        self.seeks: list[tuple[object, object, int]] = []
        self.events: list[tuple[str, object]] = []
        self.position = 0
        self.query_position_calls = 0
        self.messages: list[object] = []  # what waits on the message bus

    def get_bus(self) -> "FakePlaybin":
        return self

    def timed_pop_filtered(self, _wait: int, kinds: int) -> object:
        found = next((message for message in self.messages if message.type & kinds), None)
        if found is not None:
            self.messages.remove(found)
        return found

    def set_property(self, name: str, value: object) -> None:
        if name == "mute" and self.reject_mute:
            raise TypeError("unknown property mute")
        self.properties[name] = value
        if name == "volume":
            self.volume_values.append(float(value))
            self.events.append(("volume", float(value)))

    def set_state(self, state: object) -> None:
        self.states.append(state)
        self.events.append(("state", state))

    def get_state(self, _timeout: int) -> tuple[None, None, None]:
        self.events.append(("get_state", _timeout))
        return None, None, None

    def query_position(self, _format: object) -> tuple[bool, int]:
        self.query_position_calls += 1
        return True, self.position

    def seek_simple(self, format_: object, flags: object, position: int) -> None:
        self.seeks.append((format_, flags, position))
        self.events.append(("seek", position))


class FakeSink:
    def __init__(self) -> None:
        self.properties: dict[str, object] = {}

    def set_property(self, name: str, value: object) -> None:
        self.properties[name] = value

from playbox.schedule import QuietDay, QuietHours, QuietHoursGuard, default_quiet_days


class FakeGst:
    SECOND = 1

    class ElementFactory:
        @staticmethod
        def make(_element_type: str, _name: str) -> FakePlaybin:
            return FakePlaybin()

    class State:
        NULL = "null"
        PAUSED = "paused"
        PLAYING = "playing"

    class Format:
        TIME = "time"

    class MessageType:
        EOS = 1
        ERROR = 2

    class SeekFlags:
        FLUSH = 1
        KEY_UNIT = 2
        ACCURATE = 4


class FakeGstWithSink(FakeGst):
    sinks: list[FakeSink] = []

    class ElementFactory:
        @staticmethod
        def make(element_type: str, _name: str):
            if element_type == "alsasink":
                sink = FakeSink()
                FakeGstWithSink.sinks.append(sink)
                return sink
            return FakePlaybin()


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float, float, str, float]] = []

    def update_progress(
        self,
        item_id: str,
        current_time: float,
        duration: float,
        session_id: str = "",
        time_listened: float = 0,
    ) -> None:
        self.calls.append((item_id, current_time, duration, session_id, time_listened))


class PlaybackTest(unittest.TestCase):
    def test_the_first_words_of_a_book_are_at_full_volume(self) -> None:
        """The start used to be nearly silent, then faded up, while the recording was already running: about 0.6 s of it
        could not be heard and it took 0.9 s to reach full volume (measured on the Pi, 29 December 2026)."""
        playback = GStreamerPlayback()
        playback.volume_percent = 40
        session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            current_time=42,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3")],
        )

        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.time.sleep", side_effect=lambda _seconds: playback.playbin.events.append(("wait", 0))):
                playback.start(session, FakeClient())

        self.assertEqual(set(playback.playbin.volume_values), {0.4})
        self.assertEqual(playback.playbin.states[0], FakeGst.State.NULL)
        self.assertEqual(playback.playbin.states[-1], FakeGst.State.PLAYING)
        self.assertEqual(playback.playbin.seeks[-1], (FakeGst.Format.TIME, 3, 42))
        playing_index = playback.playbin.events.index(("state", FakeGst.State.PLAYING))
        preroll_seek_index = playback.playbin.events.index(("seek", 42))
        self.assertLess(playback.playbin.events.index(("volume", 0.4)), playback.playbin.events.index(("state", FakeGst.State.PAUSED)))
        self.assertLess(preroll_seek_index, playing_index)
        # The sound device gets a moment to wake up before the recording runs, not while it runs.
        self.assertLess(preroll_seek_index, playback.playbin.events.index(("wait", 0)))
        self.assertNotIn(("wait", 0), playback.playbin.events[playing_index:])

    def test_a_book_started_while_muted_stays_silent(self) -> None:
        playback = GStreamerPlayback()
        playback.set_volume_state(40, muted=True)
        session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            current_time=0,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3")],
        )

        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.time.sleep"):
                playback.start(session, FakeClient())

        self.assertEqual(set(playback.playbin.volume_values), {SILENCE_VOLUME})

    def test_start_uses_bluetooth_alsa_sink_when_connected(self) -> None:
        playback = GStreamerPlayback()
        playback.set_bluetooth_output_enabled(True)
        session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            current_time=42,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3")],
        )
        FakeGstWithSink.sinks = []
        device = "bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp"

        with patch("playbox.playback.load_gstreamer", return_value=FakeGstWithSink()):
            with patch("playbox.playback.preferred_bluetooth_alsa_device", return_value=device):
                with patch("playbox.playback.time.sleep"):
                    playback.start(session, FakeClient())

        self.assertEqual(playback.audio_output_device, device)
        self.assertEqual(len(FakeGstWithSink.sinks), 1)
        self.assertEqual(FakeGstWithSink.sinks[0].properties["device"], device)
        self.assertIs(playback.playbin.properties["audio-sink"], FakeGstWithSink.sinks[0])

    def with_headphones(self, **track) -> GStreamerPlayback:
        """A book that plays on Bluetooth headphones and has got to 50 seconds."""
        playback = GStreamerPlayback()
        playback.set_bluetooth_output_enabled(True)
        tracks = [SimpleNamespace(**dict(dict(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3"), **track))]
        session = SimpleNamespace(library_item_id="book-1", id="s", is_music=False, duration=300, current_time=42, tracks=tracks)
        for patcher in (
            patch("playbox.playback.load_gstreamer", return_value=FakeGstWithSink()),
            patch("playbox.playback.preferred_bluetooth_alsa_device", return_value="bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp"),
            patch("playbox.playback.time.sleep"),
            patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        playback.start(session, FakeClient())
        playback.current_time = 50
        playback.request_progress_sync = Mock()
        playback.playbin.states.clear()
        playback.playbin.seeks.clear()
        return playback

    def test_headphones_that_go_away_leave_the_book_paused_at_its_place_on_the_speaker(self) -> None:
        playback = self.with_headphones()
        playback.lose_bluetooth_output()
        self.assertEqual((playback.is_playing, playback.audio_output_device, playback.current_time), (False, "", 50))
        self.assertIsNone(playback.playbin.properties["audio-sink"])
        self.assertEqual(playback.playbin.states, ["null", "paused"])
        self.assertEqual([seek[2] for seek in playback.playbin.seeks], [50])
        playback.request_progress_sync.assert_called_once_with()
        playback.resume()
        self.assertEqual((playback.is_playing, playback.playbin.states[-1]), (True, "playing"))
        self.assertGreater(playback.playbin.properties["volume"], 0.1)
        self.assertEqual(playback.audio_output_device, "")

    def test_losing_headphones_that_were_not_in_use_changes_nothing(self) -> None:
        playback = self.with_headphones()
        playback.select_default_audio_sink()
        playback.lose_bluetooth_output()
        self.assertTrue(playback.is_playing)
        self.assertEqual(playback.playbin.states, [])

    def test_an_error_from_the_headphones_is_not_a_playback_error(self) -> None:
        playback = self.with_headphones()
        source = SimpleNamespace(get_name=lambda: "playbox-bluetooth-sink")
        playback.playbin.messages = [SimpleNamespace(type=FakeGst.MessageType.ERROR, src=source)]
        playback.poll()
        self.assertEqual((playback.is_playing, playback.current_time, playback.audio_output_device), (False, 50, ""))
        self.assertIsNotNone(playback.session)

    def test_any_other_error_still_stops_the_book_with_headphones_on(self) -> None:
        for source in (SimpleNamespace(get_name=lambda: "source"), None):
            with self.subTest(source=source):
                playback = self.with_headphones()
                playback.playbin.messages = [SimpleNamespace(type=FakeGst.MessageType.ERROR, src=source)]
                with self.assertRaises(PlaybackError):
                    playback.poll()
                self.assertIsNone(playback.session)

    def test_start_uses_internal_speaker_without_probing_bluetooth(self) -> None:
        playback = GStreamerPlayback()
        session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            current_time=42,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3")],
        )

        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.preferred_bluetooth_alsa_device") as bluetooth_device:
                with patch("playbox.playback.time.sleep"):
                    playback.start(session, FakeClient())

        bluetooth_device.assert_not_called()
        self.assertEqual(playback.audio_output_device, "")
        self.assertIsNone(playback.playbin.properties["audio-sink"])

    def test_set_volume_state_applies_gstreamer_volume(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin()

        playback.set_volume_state(75, muted=False)

        self.assertEqual(playback.volume_percent, 75)
        self.assertFalse(playback.muted)
        self.assertAlmostEqual(playback.playbin.properties["volume"], 0.75)
        self.assertNotIn("mute", playback.playbin.properties)

    def test_the_quiet_level_plays_about_half_as_loud_as_five_percent(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin()

        with patch("playbox.playback.time.sleep"):
            playback.set_volume_state(2, muted=False)

        self.assertFalse(playback.muted)
        self.assertAlmostEqual(playback.playbin.properties["volume"], 0.016)

    def test_spoken_navigation_temporarily_ducks_and_restores_playback(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin()
        playback.volume_percent = 75

        with patch("playbox.playback.time.sleep"):
            playback.set_spoken_navigation_ducked(True)
            ducked_volume = playback.playbin.properties["volume"]
            playback.set_spoken_navigation_ducked(False)

        self.assertAlmostEqual(ducked_volume, 0.75 * SPOKEN_NAVIGATION_DUCK_FACTOR)
        self.assertAlmostEqual(playback.playbin.properties["volume"], 0.75)

    def test_muted_volume_sets_effective_gstreamer_volume_to_zero(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin()

        playback.set_volume_state(75, muted=True)

        self.assertEqual(playback.volume_percent, 75)
        self.assertTrue(playback.muted)
        self.assertEqual(playback.playbin.properties["volume"], 0.0)
        self.assertNotIn("mute", playback.playbin.properties)

    def test_zero_volume_counts_as_muted(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin()

        playback.set_volume_state(0, muted=False)

        self.assertTrue(playback.muted)
        self.assertEqual(playback.playbin.properties["volume"], 0.0)

    def test_missing_mute_property_does_not_block_volume_control(self) -> None:
        playback = GStreamerPlayback()
        playback.playbin = FakePlaybin(reject_mute=True)

        playback.set_volume_state(40, muted=False)

        self.assertAlmostEqual(playback.playbin.properties["volume"], 0.4)
        self.assertNotIn("mute", playback.playbin.properties)

    def test_mute_pause_can_skip_progress_sync(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(library_item_id="book-1", is_music=False, duration=300, tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)])
        playback.current_time = 42
        playback.is_playing = True
        playback.playbin.position = 42

        with patch("playbox.playback.time.sleep"):
            playback.pause(sync=False)

        self.assertFalse(playback.is_playing)
        self.assertTrue(playback.soft_paused)
        self.assertEqual(playback.soft_pause_time, 42)
        self.assertEqual(playback.playbin.properties["volume"], 0.0)
        self.assertEqual(playback.playbin.states, [])
        self.assertEqual(playback.client.calls, [])

    def test_mute_resume_can_skip_progress_sync(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(library_item_id="book-1", is_music=False, duration=300, tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)])
        playback.current_time = 42

        with patch("playbox.playback.time.sleep"):
            playback.resume(sync=False)

        self.assertTrue(playback.is_playing)
        self.assertEqual(playback.playbin.states[-1], FakeGst.State.PLAYING)
        self.assertEqual(playback.client.calls, [])

    def test_smart_resume_rewind_depends_on_pause_duration(self) -> None:
        self.assertEqual(smart_resume_rewind_seconds(9.9), 0)
        self.assertEqual(smart_resume_rewind_seconds(10), 3)
        self.assertEqual(smart_resume_rewind_seconds(299), 3)
        self.assertEqual(smart_resume_rewind_seconds(300), 8)

    def test_soft_pause_resume_seeks_back_after_long_pause(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)],
        )
        playback.current_time = 42
        playback.volume_percent = 50
        playback.playbin.position = 42

        with patch("playbox.playback.time.sleep"):
            with patch("playbox.playback.time.monotonic", side_effect=[100.0, 112.0]):
                playback.pause(sync=False)
                playback.current_time = 100
                playback.resume(sync=False)

        self.assertTrue(playback.is_playing)
        self.assertFalse(playback.soft_paused)
        self.assertEqual(playback.current_time, 39)
        self.assertEqual(playback.playbin.seeks[-1], (FakeGst.Format.TIME, 3, 39))
        self.assertAlmostEqual(playback.playbin.properties["volume"], 0.5)

    def test_soft_pause_resume_does_not_rewind_after_short_pause(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)],
        )
        playback.current_time = 42

        with patch("playbox.playback.time.sleep"):
            with patch("playbox.playback.time.monotonic", side_effect=[100.0, 105.0]):
                playback.pause(sync=False)
                playback.current_time = 100
                playback.resume(sync=False)

        self.assertEqual(playback.current_time, 42)
        self.assertEqual(playback.playbin.seeks[-1], (FakeGst.Format.TIME, 3, 42))

    def test_going_on_after_a_pause_starts_at_full_volume_from_the_first_word(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)],
        )
        playback.current_time = 42
        playback.volume_percent = 0
        playback.muted = True
        playback.soft_paused = True
        playback.soft_pause_time = 42
        playback._effective_volume = SILENCE_VOLUME

        playback.soft_paused_at = 100.0

        with patch("playbox.playback.time.sleep"), patch("playbox.playback.time.monotonic", return_value=101.0):
            playback.resume(sync=False, percent=50, muted=False)

        self.assertEqual(set(playback.playbin.volume_values), {0.5})
        # Before the jump back: what was made in silence is thrown away by the jump, so nothing else is heard.
        self.assertLess(playback.playbin.events.index(("volume", 0.5)), playback.playbin.events.index(("seek", 42)))
        self.assertEqual(playback.playbin.states[-1], FakeGst.State.PLAYING)
        self.assertFalse(playback.muted)

    def test_a_new_audio_output_goes_on_at_full_volume(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.session = SimpleNamespace(
            library_item_id="book-1", is_music=False, duration=300, tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="file:///book.mp3")]
        )
        playback.volume_percent = 50
        playback.current_time = 42
        for playing in (True, False):
            with self.subTest(playing=playing):
                playback.playbin.events.clear()
                playback.playbin.volume_values.clear()
                playback.is_playing, playback.soft_paused = playing, not playing

                with patch("playbox.playback.time.sleep"):
                    playback.refresh_audio_output()

                self.assertEqual(set(playback.playbin.volume_values), {0.5 if playing else SILENCE_VOLUME})
                self.assertEqual(playback.playbin.states[-1], FakeGst.State.PLAYING if playing else FakeGst.State.PAUSED)

    def test_soft_pause_fades_volume_down_to_true_silence(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.client = FakeClient()
        playback.session = SimpleNamespace(library_item_id="book-1", is_music=False, duration=300, tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300)])
        playback.current_time = 42
        playback.volume_percent = 50
        playback._effective_volume = 0.5

        with patch("playbox.playback.time.sleep"):
            playback.pause(sync=False)

        self.assertGreater(len(playback.playbin.volume_values), 1)
        self.assertEqual(playback.playbin.volume_values[-1], 0.0)
        self.assertGreater(playback.playbin.volume_values[0], playback.playbin.volume_values[-1])

    def test_poll_does_not_query_position_while_paused(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.is_playing = False

        playback.poll()

        self.assertEqual(playback.playbin.query_position_calls, 0)

    def test_poll_stops_after_end_of_session_clears_player(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playbin = FakePlaybin()
        playback.playbin = playbin
        playback.is_playing = True

        with patch.object(playback, "handle_bus_messages", side_effect=playback.stop):
            playback.poll()

        self.assertEqual(playbin.query_position_calls, 0)
        self.assertFalse(playback.is_playing)

    def test_multifile_audiobook_advances_only_within_active_session(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        session = SimpleNamespace(
            id="session-1",
            library_item_id="book-1",
            is_music=False,
            duration=200,
            tracks=[
                SimpleNamespace(seekable=True, start_offset=0, duration=100, url="http://example.test/part-1.mp3"),
                SimpleNamespace(seekable=True, start_offset=100, duration=100, url="http://example.test/part-2.mp3"),
            ],
        )
        playback.session = session
        playback.client = FakeClient()
        playback.is_playing = True

        with patch.object(playback, "load_current_track") as load_current_track:
            advanced = playback.advance_within_session()

        self.assertTrue(advanced)
        self.assertIs(playback.session, session)
        self.assertEqual(playback.session.library_item_id, "book-1")
        self.assertEqual(playback.track_index, 1)
        self.assertEqual(playback.current_time, 100)
        load_current_track.assert_called_once_with()

    def test_completed_audiobook_stops_instead_of_starting_another_book(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.session = SimpleNamespace(
            id="session-1",
            library_item_id="book-1",
            is_music=False,
            duration=100,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=100, url="http://example.test/book.mp3")],
        )
        playback.client = FakeClient()
        playback.is_playing = True

        with patch.object(playback, "request_progress_sync") as sync_progress:
            advanced = playback.advance_within_session()

        self.assertFalse(advanced)
        sync_progress.assert_called_once_with()
        self.assertIsNone(playback.session)
        self.assertIsNone(playback.playbin)
        self.assertFalse(playback.is_playing)

    def test_completed_podcast_stops_instead_of_starting_another_title(self) -> None:
        playback = GStreamerPlayback()
        playback.Gst = FakeGst()
        playback.playbin = FakePlaybin()
        playback.session = SimpleNamespace(
            id="podcast:yoto-daily",
            library_item_id="podcast:yoto-daily",
            duration=600,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=600, url="http://example.test/episode.mp3")],
        )
        playback.client = FakeClient()
        playback.is_playing = True

        with patch.object(playback, "request_progress_sync"):
            advanced = playback.advance_within_session()

        self.assertFalse(advanced)
        self.assertIsNone(playback.session)
        self.assertIsNone(playback.playbin)
        self.assertFalse(playback.is_playing)

    def test_sync_progress_passes_session_id_and_time_listened(self) -> None:
        playback = GStreamerPlayback()
        client = FakeClient()
        playback.client = client
        playback.session = SimpleNamespace(id="play-1", library_item_id="book-1", duration=300)
        playback.current_time = 42
        playback.is_playing = True

        with patch("playbox.playback.time.monotonic", return_value=112.0):
            playback.last_sync = 100.0
            playback.sync_progress()

        self.assertEqual(client.calls[0][:4], ("book-1", 42, 300, "play-1"))
        self.assertEqual(client.calls[0][4], 12.0)


def sunday_night_hours() -> QuietHours:
    days = default_quiet_days()
    days["sun"] = QuietDay(True, "20:00", "05:00")
    return QuietHours(True, days)


class QuietHoursPlaybackTest(unittest.TestCase):
    def make_session(self) -> SimpleNamespace:
        return SimpleNamespace(
            library_item_id="book-1",
            is_music=False,
            duration=300,
            current_time=42,
            tracks=[SimpleNamespace(seekable=True, start_offset=0, duration=300, url="http://example.test/book.mp3")],
        )

    def make_playback(self, now: list[datetime]) -> GStreamerPlayback:
        playback = GStreamerPlayback()
        playback.quiet_guard = QuietHoursGuard(sunday_night_hours(), clock=lambda: now[0])
        return playback

    def test_start_is_refused_during_quiet_hours_without_dropping_the_current_session(self) -> None:
        playback = self.make_playback([datetime(2026, 10, 4, 21, 0)])
        current = object()
        playback.session = current

        with patch("playbox.playback.load_gstreamer") as load_gstreamer:
            with self.assertRaises(PlaybackBlockedError) as raised:
                playback.start(self.make_session(), FakeClient())

        load_gstreamer.assert_not_called()
        self.assertIs(playback.session, current)
        self.assertEqual(raised.exception.status.until, datetime(2026, 10, 5, 5, 0))

    def test_start_works_the_moment_quiet_time_ends(self) -> None:
        playback = self.make_playback([datetime(2026, 10, 5, 5, 0)])

        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.time.sleep"):
                playback.start(self.make_session(), FakeClient())

        self.assertTrue(playback.is_playing)

    def test_resume_is_refused_during_quiet_hours_and_counted(self) -> None:
        now = [datetime(2026, 10, 4, 19, 0)]
        playback = self.make_playback(now)
        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.time.sleep"):
                playback.start(self.make_session(), FakeClient())
                playback.pause(sync=False)
                playing_states = playback.playbin.states.count(FakeGst.State.PLAYING)

                now[0] = datetime(2026, 10, 4, 21, 0)
                playback.resume(percent=40, muted=False)

                self.assertFalse(playback.is_playing)
                self.assertEqual(playback.quiet_blocked_attempts, 1)
                self.assertEqual(playback.playbin.states.count(FakeGst.State.PLAYING), playing_states)
                self.assertEqual(playback.volume_percent, 40)

                now[0] = datetime(2026, 10, 5, 5, 0)
                playback.resume()

        self.assertTrue(playback.is_playing)
        self.assertEqual(playback.quiet_blocked_attempts, 1)

    def test_toggle_cannot_resume_during_quiet_hours(self) -> None:
        now = [datetime(2026, 10, 4, 19, 0)]
        playback = self.make_playback(now)
        with patch("playbox.playback.load_gstreamer", return_value=FakeGst()):
            with patch("playbox.playback.time.sleep"):
                playback.start(self.make_session(), FakeClient())
                playback.pause(sync=False)
                now[0] = datetime(2026, 10, 4, 22, 0)
                playback.toggle()

        self.assertFalse(playback.is_playing)

    def test_playback_is_never_blocked_without_a_schedule(self) -> None:
        playback = GStreamerPlayback()
        self.assertFalse(playback.quiet_status().blocked)


if __name__ == "__main__":
    unittest.main()
