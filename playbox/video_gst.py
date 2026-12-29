"""A video player for the TV that decodes H.264 on the Pi's hardware decoder, through GStreamer.

mpv (and ffmpeg) reach only about 19 frames a second on a 1080p H.264 file on a Pi Zero 2 W, with the hardware decoder
or without it: their V4L2 code is slow there (a Raspberry Pi forum thread about the same problem, t=391473, found no fix).
GStreamer's `v4l2h264dec` driving `kmssink` uses the same decoder without that cost: about 11% of one core on the same
file, and a smooth picture. This program plays one file that way and nothing else.

The display service runs it like it runs mpv, as a separate process, and talks to it through a Unix socket in the same
line-by-line JSON that mpv's IPC uses, limited to what the video session sends:

    {"command": ["observe_property", 1, "pause"]}      -> {"event": "property-change", "id": 1, "name": "pause", "data": false}
    {"command": ["observe_property", 2, "vo-configured"]}   (true once the first picture is on the TV)
    {"command": ["cycle", "pause"]}   {"command": ["seek", 10, "relative"]}
    {"command": ["set_property", "volume", 70]}   {"command": ["set_property", "mute", true]}   {"command": ["quit"]}

Anything else (mpv's on-screen menu, `osd-overlay`) is ignored: this player draws nothing on the picture, the menu is on
the e-paper. Replies to commands are not sent; the session does not read them.

Exit codes: 0 the video ended or was told to quit; 1 it failed after the picture was up; 3 "use mpv instead": GStreamer or
the hardware decoder is not usable here, the video is not H.264 the hardware can decode (another codec, 10-bit, ...), or no
picture appeared in time. The session starts mpv when it sees 3, or any failure before the first picture.

Run it by hand to try a file (from the player's folder, as the player's user):
    python3 -m playbox.video_gst --audio-device sysdefault:CARD=vc4hdmi /path/to/video.mp4
"""
from __future__ import annotations

import argparse
import array
import collections
import json
import os
import select
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_FALLBACK = 3

HARDWARE_DECODER = "v4l2h264dec"
INTER_ELEMENTS = ("interaudiosrc", "interaudiosink")
# Demoted so decodebin cannot quietly decode H.264 in software (which is what mpv does, too slowly).
DEMOTED_DECODERS = ("avdec_h264",)
DEFAULT_AUDIO_DEVICE = "sysdefault:CARD=vc4hdmi"

START_TIMEOUT_SECONDS = 15.0  # no picture by then: give up and let the session use mpv
POLL_SECONDS = 0.05
REPORT_EVERY_SECONDS = 10.0  # with --verbose: how far the video has got, so an early end shows
BURST_SECONDS = 8.0  # after a command the progress line comes every second for this long ...
BURST_EVERY_SECONDS = 1.0  # ... so what a pause or a seek did to the picture and the sound shows
STALL_SECONDS = 1.5  # a stream that has not moved for this long while playing is reported
LOGGED_COMMANDS = ("cycle", "set_property", "seek", "quit")
# GStreamer's own account of the sound output and of state changes, switched on only for the seconds after a command:
# on all the time it would fill the log.
# Heavy debug lines (every buffer written to the sound card) for 8 s after each command. Off unless asked for
# (PLAYBOX_VIDEO_DEBUG=1 or --debug-windows): on 10 December 2026 the log writes themselves, made while the video was
# being read from the same SD card, stalled the sound output for 300 ms and caused an ALSA underrun on a seek.
DEBUG_CATEGORIES = "alsa:5,ringbuffer:5,audiobasesink:4,GST_STATES:4"  # (alsa and ringbuffer are the real category names)
DEBUG_WINDOWS_ENV = "PLAYBOX_VIDEO_DEBUG"
# What is always logged (a few lines at most): warnings from the sound output, such as an ALSA underrun ("xrun").
QUIET_CATEGORIES = "*:1,alsa:2,audiobasesink:2,audiomixer:2,aggregator:2"
# GstPlayFlags: video, audio, soft-volume, native-video (no conversion elements in front of the sink: the decoder's
# frames go to kmssink untouched). No text, so subtitle tracks do nothing.
PLAY_FLAGS = 0x1 | 0x2 | 0x10 | 0x40
SECOND_NS = 1_000_000_000
AUDIO_BUFFER_US = 500_000  # a bigger sound buffer than ALSA's 200 ms default rides out a short stall
AUDIO_LATENCY_US = 50_000
# The always-on sound output (see GstPlayback): the video's sound is handed to a second pipeline that plays to the HDMI
# sound device without ever stopping, so a pause or a seek never stops and restarts the HDMI sound stream. (Every pause
# makes a plain alsasink drop and re-prepare the device, and the TV then sometimes stays silent for 10 to 20 s.)
KEEP_ALIVE_ENV = "PLAYBOX_VIDEO_KEEPALIVE"  # "0" turns it off
KEEP_ALIVE_CHANNEL = "playbox-hdmi"
OUTPUT_CAPS = "audio/x-raw,format=S16LE,rate=48000,channels=2,layout=interleaved"
# The always-on output normally mixes a faint, never-silent tone into the sound. Without it the output carries "gap"
# buffers while nothing plays, and for about a second after every resume the sound reaches the HDMI card late and in
# lumps (heard as four short beeps; measured 2026-12-10). For comparing: PLAYBOX_OUTPUT_VARIANT is a "+"-separated list
# of plain (no filler: the old output) and nosync (the sound device plays what it is given instead of placing it by
# time stamp; its cushion is then only 0-2 segments, and the delay it adds cannot be measured).
OUTPUT_VARIANT_ENV = "PLAYBOX_OUTPUT_VARIANT"
FILLER_VOLUME = 0.0003  # about 10 steps of 32768 (-70 dB): far below anything audible
INTER_BUFFER_NS = 500_000_000
INTER_LATENCY_NS = 20_000_000
# The always-on output has a pipeline of its own, so it can use a short ALSA buffer: what is queued behind a pause is
# what keeps playing after it (the direct path needs the long one to ride out stalls).
OUTPUT_BUFFER_US = 200_000
OUTPUT_LATENCY_US = 20_000
TIMELINE_BIN_SECONDS = 0.1
TONE_LEVEL = 0.002  # a bin with anything louder than this counts as sound in the timeline (quiet film sound is not silence)
MAX_LINE_BYTES = 64 * 1024
OBSERVABLE = ("pause", "vo-configured")  # the only properties the video session asks about

try:
    import audioop  # in Python up to 3.12 (the Pi has 3.11); without it a slower pure-Python loop does the same
except ImportError:  # pragma: no cover
    audioop = None

Event = Tuple[Any, ...]  # ("playing",), ("eos",), ("error", text), ("software_decoder", name)


def stamp() -> str:
    """The wall-clock time with milliseconds: the session logs with the same stamps, so the two logs line up."""
    now = time.time()
    return time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now * 1000) % 1000:03d}"


def peak_level(data: bytes, sample_format: str) -> Optional[float]:
    """The loudest sample in `data` as a fraction of full scale (0.0 is digital silence), or None for a format not read."""
    if sample_format == "S16LE":
        data = data[: len(data) // 2 * 2]
        if audioop is not None:
            return audioop.max(data, 2) / 32768.0
        samples = array.array("h")
        samples.frombytes(data)
        return max((abs(value) for value in samples), default=0) / 32768.0
    if sample_format == "F32LE":
        floats = array.array("f")
        floats.frombytes(data[: len(data) // 4 * 4])
        return min(max((abs(value) for value in floats if value == value), default=0.0), 1.0)
    return None


class PlaybackUnavailable(RuntimeError):
    """GStreamer, a plugin or the hardware decoder is missing or refused: the session should use mpv."""


# ---- the Unix socket the session talks to ----------------------------------------------------------------------------


class NullServer:
    """No socket (run by hand): nothing is received and events are printed."""

    def service(self, timeout: float) -> List[list]:
        time.sleep(timeout)
        return []

    def send(self, message: Dict[str, Any]) -> None:
        print(json.dumps(message), flush=True)

    def close(self) -> None:
        pass


class UnixServer:
    """One client at a time (the display service). Commands arrive as JSON lines; events go out the same way."""

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(path)
        self.listener.listen(1)
        self.listener.setblocking(False)
        self.client: Optional[socket.socket] = None
        self._rx = b""

    def service(self, timeout: float) -> List[list]:
        """Wait up to `timeout` for the client, and return the commands that arrived (as lists)."""
        readers: List[Any] = [self.listener] + ([self.client] if self.client is not None else [])
        ready, _, _ = select.select(readers, [], [], timeout)
        commands: List[list] = []
        for sock in ready:
            if sock is self.listener:
                self._accept()
            else:
                commands.extend(self._read())
        return commands

    def _accept(self) -> None:
        try:
            client, _ = self.listener.accept()
        except (BlockingIOError, OSError):
            return
        self._drop_client()
        client.setblocking(False)
        self.client = client
        self._rx = b""

    def _read(self) -> List[list]:
        commands: List[list] = []
        client = self.client
        if client is None:
            return commands
        try:
            data = client.recv(65536)
        except (BlockingIOError, InterruptedError):
            return commands
        except OSError:
            self._drop_client()
            return commands
        if not data:
            self._drop_client()
            return commands
        self._rx += data
        if len(self._rx) > MAX_LINE_BYTES and b"\n" not in self._rx:
            self._rx = b""  # not a command: do not grow without limit
        while b"\n" in self._rx:
            line, _, self._rx = self._rx.partition(b"\n")
            command = parse_command(line)
            if command is not None:
                commands.append(command)
        return commands

    def send(self, message: Dict[str, Any]) -> None:
        client = self.client
        if client is None:
            return
        try:
            client.sendall((json.dumps(message, separators=(",", ":")) + "\n").encode("ascii"))
        except (BlockingIOError, OSError):
            self._drop_client()

    def _drop_client(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            try:
                client.close()
            except OSError:
                pass

    def close(self) -> None:
        self._drop_client()
        try:
            self.listener.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass


def parse_command(line: bytes) -> Optional[list]:
    """The `command` list of one JSON line, or None for anything else."""
    try:
        message = json.loads(line.decode("utf-8", "replace"))
    except ValueError:
        return None
    command = message.get("command") if isinstance(message, dict) else None
    if isinstance(command, list) and command and isinstance(command[0], str):
        return command
    return None


# ---- the player's logic (no GStreamer in here, so it can be tested anywhere) -----------------------------------------


class Helper:
    """Turns commands into playback calls and playback events into the session's events, and decides when to give up."""

    def __init__(
        self,
        playback: Any,
        server: Any,
        clock: Callable[[], float] = time.monotonic,
        start_timeout: float = START_TIMEOUT_SECONDS,
        verbose: bool = False,
        report_every: float = REPORT_EVERY_SECONDS,
        debug_windows: bool = False,
    ) -> None:
        self.playback = playback
        self.server = server
        self._clock = clock
        self.start_timeout = start_timeout
        self.verbose = verbose
        self.debug_windows = debug_windows
        self.report_every = report_every
        self.started_at = clock()
        self._last_report = self.started_at
        self._last_report_counts: Dict[str, int] = {}
        self._burst_until = 0.0
        self._stream_seen: Dict[str, Tuple[int, float]] = {}
        self._stalled: set = set()
        self._debug_on = False
        self.paused = False
        self.picture = False
        self.volume = 100
        self.muted = False
        self.exit_code: Optional[int] = None
        self._observers: Dict[str, Any] = {}
        self.stop_requested = False

    # -- one round --------------------------------------------------------------------------------------------

    def step(self, timeout: float = POLL_SECONDS) -> Optional[int]:
        """Do one round of work. Returns the exit code once the player is finished, else None."""
        for command in self.server.service(timeout):
            self.handle_command(command)
        for event in self.playback.poll():
            self.handle_event(event)
        if self.exit_code is None and self.stop_requested:
            self._finish(EXIT_OK, "asked to stop")
        self._diagnose()
        waiting = not self.picture and not self.paused  # paused before the first picture is the person's doing, not a fault
        if self.exit_code is None and waiting and self._clock() - self.started_at >= self.start_timeout:
            print(f"No picture after {self.start_timeout:.0f} s: use the other player", flush=True)
            self.exit_code = EXIT_FALLBACK
        return self.exit_code

    def _counts(self) -> Dict[str, int]:
        return getattr(self.playback, "counters", lambda: {})()

    def _state_name(self) -> str:
        return getattr(self.playback, "state_name", lambda: "?")()

    def _diagnose(self) -> None:
        """The log's progress lines and stall notices. They are only for reading: a fault in them must never end the video."""
        if not self.verbose:
            return
        try:
            self._report_progress()
            self._watch_streams()
        except Exception as error:
            self.verbose = False
            print(f"{stamp()} The progress lines failed ({error!r}) and are switched off; the video goes on", flush=True)

    def _report_progress(self) -> None:
        if not self.verbose or not self.picture or self.exit_code is not None:
            return
        now = self._clock()
        if self._debug_on and now >= self._burst_until:
            self._set_debug(False)
        every = BURST_EVERY_SECONDS if now < self._burst_until else self.report_every
        if now - self._last_report < every:
            return
        self._last_report = now
        position = self.playback.position_seconds()
        shown = "unknown" if position is None else f"{position:.1f} s"
        counts = self._counts()
        shown_counts = "".join(
            f", {name} {count} (+{count - self._last_report_counts.get(name, 0)})" for name, count in counts.items()
        )
        self._last_report_counts = dict(counts)
        peak = getattr(self.playback, "take_audio_peak", lambda: None)()
        shown_peak = "" if peak is None else f", sound level {peak:.3f}"
        timeline = getattr(self.playback, "take_timeline", lambda: "")()
        shown_timeline = f", sound at the HDMI card |{timeline}|" if timeline else ""
        settings = getattr(self.playback, "audio_settings", lambda: "")()
        print(
            f"{stamp()} Playing: video position {shown} after {now - self.started_at:.1f} s{shown_counts}"
            f"{shown_peak}{shown_timeline}, pipeline {self._state_name()}{', ' + settings if settings else ''}",
            flush=True,
        )

    def _watch_streams(self) -> None:
        """Say so when the picture or the sound stops moving while the video should be playing, and when it moves again."""
        if not self.verbose or not self.picture or self.paused or self.exit_code is not None:
            return
        now = self._clock()
        for name, count in self._counts().items():
            seen = self._stream_seen.get(name)
            if seen is None or count != seen[0]:
                if name in self._stalled and seen is not None:
                    self._stalled.discard(name)
                    print(f"{stamp()} {name} is moving again after {now - seen[1]:.1f} s", flush=True)
                self._stream_seen[name] = (count, now)
            elif now - seen[1] >= STALL_SECONDS and name not in self._stalled:
                self._stalled.add(name)
                print(f"{stamp()} {name} has not moved for {STALL_SECONDS:.1f} s (stuck at {count})", flush=True)

    def run(self) -> int:
        while True:
            code = self.step()
            if code is not None:
                return code

    # -- commands from the session ---------------------------------------------------------------------------

    def _set_debug(self, on: bool) -> None:
        if on == self._debug_on:
            return
        self._debug_on = on
        print(f"{stamp()} GStreamer debug lines {'on' if on else 'off'}", flush=True)
        getattr(self.playback, "set_debug", lambda _on: None)(on)

    def handle_command(self, command: list) -> None:
        if self.verbose and self.debug_windows and command[0] in LOGGED_COMMANDS:
            self._set_debug(True)
        started = self._clock()
        self._dispatch(command)
        if self.verbose and command[0] in LOGGED_COMMANDS:
            took = (self._clock() - started) * 1000
            print(f"{stamp()} command {json.dumps(command)} took {took:.0f} ms, pipeline now {self._state_name()}", flush=True)
            self._burst_until = self._clock() + BURST_SECONDS
            self._last_report = self._clock() - BURST_EVERY_SECONDS  # a line right away
            self._stream_seen.clear()
            self._stalled.clear()

    def _dispatch(self, command: list) -> None:
        name = command[0]
        arguments = command[1:]
        if name == "observe_property" and len(arguments) >= 2 and arguments[1] in OBSERVABLE:
            self._observers[arguments[1]] = arguments[0]
            self._emit(arguments[1])
        elif name == "cycle" and arguments[:1] == ["pause"]:
            self._set_paused(not self.paused)
        elif name == "set_property" and len(arguments) >= 2:
            self._set_property(arguments[0], arguments[1])
        elif name == "seek" and len(arguments) >= 2 and arguments[1] == "relative":
            if isinstance(arguments[0], (int, float)) and not isinstance(arguments[0], bool):
                self.playback.seek_relative(float(arguments[0]))
        elif name == "quit":
            self._finish(EXIT_OK, "told to quit")
        # everything else (osd-overlay, ...) is for mpv's on-screen display and is ignored

    def _set_property(self, name: Any, value: Any) -> None:
        if name == "pause" and isinstance(value, bool):
            self._set_paused(value)
        elif name == "volume" and isinstance(value, (int, float)) and not isinstance(value, bool):
            self.volume = int(min(max(value, 0), 100))
            self.playback.set_volume(self.volume)
        elif name == "mute" and isinstance(value, bool):
            self.muted = value
            self.playback.set_mute(value)

    def _set_paused(self, paused: bool) -> None:
        if paused == self.paused:
            return
        self.paused = paused
        self.playback.set_paused(paused)
        self._emit("pause")

    # -- what the player reports ------------------------------------------------------------------------------

    def handle_event(self, event: Event) -> None:
        kind = event[0]
        if kind == "playing":
            if not self.picture:
                self.picture = True
                print(f"Picture is up after {self._clock() - self.started_at:.1f} s", flush=True)
                self._emit("vo-configured")
        elif kind == "eos":
            self._finish(EXIT_OK, "the video reached its end")
        elif kind == "software_decoder":
            if not self.picture:
                print(f"Not hardware decodable ({event[1]} was chosen): use the other player", flush=True)
                self._finish(EXIT_FALLBACK)
        elif kind == "error":
            print(f"Playback error: {event[1]}", flush=True)
            self._finish(EXIT_ERROR if self.picture else EXIT_FALLBACK)
        elif kind == "warning":
            print(f"GStreamer warning: {event[1]}", flush=True)
        elif kind == "qos":
            if self.verbose:
                print(f"GStreamer is dropping frames to keep up: {event[1]} shown, {event[2]} dropped", flush=True)

    def _finish(self, code: int, reason: str = "") -> None:
        """The first result is the result: a late event does not turn a normal end into a failure."""
        if self.exit_code is None:
            self.exit_code = code
            if reason:
                print(f"Ending with code {code}: {reason}", flush=True)

    def _emit(self, name: str) -> None:
        observer = self._observers.get(name)
        if observer is None:
            return
        value = self.paused if name == "pause" else self.picture if name == "vo-configured" else None
        self.server.send({"event": "property-change", "id": observer, "name": name, "data": value})


# ---- GStreamer itself ------------------------------------------------------------------------------------------------


class GstPlayback:
    """playbin with the hardware H.264 decoder, kmssink for the picture and ALSA for the HDMI sound.

    Only this class touches GStreamer. `gst` is the `Gst` module from PyGObject (or a stand-in in tests).
    """

    def __init__(
        self,
        gst: Any,
        path: str,
        audio_device: str = DEFAULT_AUDIO_DEVICE,
        verbose: bool = False,
        keep_alive: bool = True,
    ) -> None:
        self.gst = gst
        self.path = path
        self.audio_device = audio_device
        self.verbose = verbose
        self.keep_alive = keep_alive
        self._output: Any = None  # the always-on sound pipeline, when there is one
        self._output_bus: Any = None
        self.sound_path = "direct"
        self._video_buffers = 0
        self._audio_buffers = 0
        self._audio_peak = 0.0
        self._peak_readable = False
        self._levels: Deque[Tuple[float, float]] = collections.deque(maxlen=4000)
        self._levels_lock = threading.Lock()  # the sound probe (GStreamer's thread) writes, the progress line reads
        self._timeline_from = time.monotonic()
        self.playbin: Any = None
        self._bus: Any = None
        self._events: Deque[Event] = collections.deque()  # filled from GStreamer's threads
        self._reported_playing = False

    def start(self) -> None:
        gst = self.gst
        if self.verbose:
            os.environ.setdefault("GST_DEBUG_NO_COLOR", "1")  # plain text in the log
        gst.init(None)
        if self.verbose:
            self.set_debug(False)  # warnings from the sound output only (an underrun shows as "xrun recovery")
            print(f"{stamp()} GStreamer started (its own debug lines count their time from here)", flush=True)
        registry = gst.Registry.get()
        decoder = registry.lookup_feature(HARDWARE_DECODER)
        if decoder is None:
            raise PlaybackUnavailable(f"GStreamer has no {HARDWARE_DECODER} (is the V4L2 plugin installed?)")
        decoder.set_rank(256 + 100)  # above every software decoder
        for name in DEMOTED_DECODERS:
            feature = registry.lookup_feature(name)
            if feature is not None:
                feature.set_rank(0)
        playbin = gst.ElementFactory.make("playbin", "player")
        video_sink = gst.ElementFactory.make("kmssink", "video-sink")
        if playbin is None or video_sink is None:
            raise PlaybackUnavailable("GStreamer has no playbin or kmssink")
        audio_sink, counted_sink = self._make_audio_sink(playbin)
        playbin.set_property("uri", Path(os.path.abspath(self.path)).as_uri())  # not resolve(): keep the path as it is
        playbin.set_property("video-sink", video_sink)
        playbin.set_property("audio-sink", audio_sink)
        playbin.set_property("flags", PLAY_FLAGS)
        playbin.connect("deep-element-added", self._on_element_added)
        if self.verbose:
            self._count_buffers(video_sink, "video")
            self._count_buffers(counted_sink, "audio")
        self.playbin = playbin
        self._bus = playbin.get_bus()
        if playbin.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
            raise PlaybackUnavailable("GStreamer could not start the pipeline")

    def _make_audio_sink(self, playbin: Any) -> Tuple[Any, Any]:
        """The sink for playbin's sound, and the element whose buffers are counted in the log."""
        gst = self.gst
        if self.keep_alive:
            try:
                made = self._make_keep_alive_sink(playbin)
                if made is not None:
                    self.sound_path = "always-on"
                    return made
            except Exception as error:
                print(f"The always-on sound output could not be set up ({error!r}); using the plain one", flush=True)
                self._close_output()
        direct = gst.parse_bin_from_description(
            f"audioconvert ! audioresample ! audio/x-raw,channels=2 ! {self._alsa_sink_description()}",
            True,
        )
        return direct, direct.get_by_name("hdmi") or direct

    def _alsa_sink_description(self, buffer_us: int = AUDIO_BUFFER_US, latency_us: int = AUDIO_LATENCY_US) -> str:
        return f'alsasink name=hdmi device="{self.audio_device}" buffer-time={buffer_us} latency-time={latency_us}'

    def _make_keep_alive_sink(self, playbin: Any) -> Optional[Tuple[Any, Any]]:
        """Start the pipeline that always plays to HDMI, and return a sink that feeds it (None when `inter` is missing).

        interaudiosrc makes silence whenever nothing is sent, so the sound device never goes idle. The video pipeline is
        told to use the sound device's clock, so picture and sound still keep time, and its audio is moved a little
        earlier by the delay the extra hop adds.
        """
        gst = self.gst
        if any(gst.ElementFactory.find(name) is None for name in INTER_ELEMENTS):
            print("GStreamer has no interaudio elements: using the plain sound output", flush=True)
            return None
        output = gst.parse_launch(self._output_description())
        hop = output.get_by_name("hop")
        for name, value in (("buffer-time", INTER_BUFFER_NS), ("latency-time", INTER_LATENCY_NS)):
            try:
                hop.set_property(name, value)
            except Exception as error:  # an older or newer element: keep its default
                print(f"interaudiosrc would not take {name}: {error!r}", flush=True)
        self._output = output
        self._output_bus = output.get_bus()
        if output.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
            raise PlaybackUnavailable("the always-on sound output would not start (is the HDMI sound device busy?)")
        output.get_state(gst.SECOND)  # wait for it, so it has a clock and the sound device is open
        clock = output.get_clock()
        if clock is not None:
            playbin.use_clock(clock)
        latency_ns = self._output_latency_ns(output)
        if latency_ns:
            playbin.set_property("av-offset", latency_ns)  # the sound leaves that much later than playbin plans for
        print(
            f"{stamp()} Always-on sound output started (extra delay {latency_ns / 1e6:.0f} ms, "
            f"picture and sound set to keep time to the sound device's clock"
            f"{', variant ' + '+'.join(self._output_variant()) if self._output_variant() else ''})",
            flush=True,
        )
        sink = gst.parse_bin_from_description(
            f"audioconvert ! audioresample ! {OUTPUT_CAPS} ! interaudiosink name=feed channel={KEEP_ALIVE_CHANNEL}",
            True,
        )
        return sink, output.get_by_name("hdmi") or sink

    def _output_variant(self) -> List[str]:
        return [word for word in os.environ.get(OUTPUT_VARIANT_ENV, "").lower().split("+") if word]

    def _output_description(self) -> str:
        """The always-on output pipeline, as a launch description."""
        variant = self._output_variant()
        sink = self._alsa_sink_description(OUTPUT_BUFFER_US, OUTPUT_LATENCY_US)
        if "nosync" in variant:
            sink += " sync=false"
        source = f"interaudiosrc name=hop channel={KEEP_ALIVE_CHANNEL} ! audioconvert ! audioresample ! {OUTPUT_CAPS}"
        if "plain" not in variant:
            return (
                f"audiomixer name=mix ! audioconvert ! audioresample ! {OUTPUT_CAPS} ! {sink} "
                f"audiotestsrc is-live=true wave=sine freq=50 volume={FILLER_VOLUME} samplesperbuffer=960 ! "
                f"{OUTPUT_CAPS} ! mix. {source} ! mix."
            )
        return f"{source} ! {sink}"

    def _output_latency_ns(self, output: Any) -> int:
        try:
            query = self.gst.Query.new_latency()
            if output.query(query):
                _live, minimum, _maximum = query.parse_latency()
                return max(0, int(minimum))
        except Exception as error:
            print(f"Could not ask the sound output for its delay: {error!r}", flush=True)
        return 0

    def _close_output(self) -> None:
        output, self._output, self._output_bus = self._output, None, None
        if output is not None:
            try:
                output.set_state(self.gst.State.NULL)
            except Exception:
                pass

    def _count_buffers(self, element: Any, kind: str) -> None:
        """For diagnosing: count the pictures and the sound buffers that really reach the sinks (the clock keeps
        running when a decoder stalls, so the position alone cannot tell)."""
        gst = self.gst
        try:
            pad = element.get_static_pad("sink")

            def probe(probed_pad: Any, info: Any, _data: Any) -> Any:
                if kind == "video":
                    self._video_buffers += 1
                else:
                    self._audio_buffers += 1
                    peak = self._buffer_peak(probed_pad, info)
                    if peak is not None:
                        self._peak_readable = True
                        self._audio_peak = max(self._audio_peak, peak)
                        with self._levels_lock:
                            self._levels.append((time.monotonic(), peak))
                return gst.PadProbeReturn.OK

            pad.add_probe(gst.PadProbeType.BUFFER, probe, None)
        except Exception as error:  # only a diagnostic: never stop the video for it
            print(f"Could not count the {kind} buffers: {error!r}", flush=True)

    def _buffer_peak(self, pad: Any, info: Any) -> Optional[float]:
        """How loud the sound in this buffer is, for the log: is what reaches the sound output sound, or silence?"""
        try:
            sample_format = pad.get_current_caps().get_structure(0).get_string("format")
            buffer = info.get_buffer()
            found, mapped = buffer.map(self.gst.MapFlags.READ)
            if not found:
                return None
            try:
                return peak_level(bytes(mapped.data), sample_format)
            finally:
                buffer.unmap(mapped)
        except Exception:  # a diagnostic only
            return None

    def take_audio_peak(self) -> Optional[float]:
        """The loudest sound since the last call (then reset), or None when levels cannot be read."""
        if not self.verbose or not self._peak_readable:
            return None
        peak, self._audio_peak = self._audio_peak, 0.0
        return peak

    def take_timeline(self) -> str:
        """Since the last call, one character per 100 ms: # sound reached the sound device, . only silence, space nothing."""
        now = time.monotonic()
        start, self._timeline_from = self._timeline_from, now
        bins = min(int((now - start) / TIMELINE_BIN_SECONDS), 100)
        if bins <= 0 or not self._peak_readable:
            return ""
        with self._levels_lock:
            entries = [(moment, peak) for moment, peak in self._levels if moment >= start]
        characters = []
        for index in range(bins):
            low = start + index * TIMELINE_BIN_SECONDS
            inside = [peak for moment, peak in entries if low <= moment < low + TIMELINE_BIN_SECONDS]
            characters.append(" " if not inside else "#" if max(inside) > TONE_LEVEL else ".")
        return "".join(characters)

    def audio_settings(self) -> str:
        if self.playbin is None:
            return ""
        try:
            return f"volume {float(self.playbin.get_property('volume')):.2f}, muted {bool(self.playbin.get_property('mute'))}"
        except Exception:
            return ""

    def counters(self) -> Dict[str, int]:
        if not self.verbose:
            return {}
        return {"video frames": self._video_buffers, "audio buffers": self._audio_buffers}

    def _on_element_added(self, _bin: Any, _sub_bin: Any, element: Any) -> None:
        """Called from GStreamer's threads for every element decodebin adds: note a software video decoder."""
        factory = element.get_factory()
        if factory is None:
            return
        klass = factory.get_klass() or ""
        name = factory.get_name() or ""
        if "Decoder" in klass and "Video" in klass and not (name.startswith("v4l2") and "dec" in name):
            self._events.append(("software_decoder", name))

    def poll(self) -> List[Event]:
        gst = self.gst
        events: List[Event] = []
        while self._events:
            events.append(self._events.popleft())
        if self._bus is None:
            return events
        wanted = gst.MessageType.ERROR | gst.MessageType.WARNING | gst.MessageType.EOS | gst.MessageType.STATE_CHANGED
        if self.verbose:
            wanted = wanted | gst.MessageType.QOS
        buses = [self._bus] + ([self._output_bus] if self._output_bus is not None else [])
        for bus in buses:
            self._drain(bus, wanted, events, gst)
        return events

    def _drain(self, bus: Any, wanted: Any, events: List[Event], gst: Any) -> None:
        output_bus = bus is self._output_bus
        while True:
            message = bus.pop_filtered(wanted)
            if message is None:
                break
            if output_bus and message.type not in (gst.MessageType.ERROR, gst.MessageType.WARNING):
                continue  # only what goes wrong with the sound output matters; its end of stream and states do not
            if message.type == gst.MessageType.ERROR:
                error, debug = message.parse_error()
                events.append(("error", f"{error.message} ({debug})" if debug else str(error.message)))
            elif message.type == gst.MessageType.WARNING:
                warning, debug = message.parse_warning()
                events.append(("warning", f"{warning.message} ({debug})" if debug else str(warning.message)))
            elif message.type == gst.MessageType.QOS:
                _format, processed, dropped = message.parse_qos_stats()
                if dropped:
                    events.append(("qos", processed, dropped))
            elif message.type == gst.MessageType.EOS:
                events.append(("eos",))
            elif message.type == gst.MessageType.STATE_CHANGED and message.src == self.playbin:
                _old, new, _pending = message.parse_state_changed()
                if new == gst.State.PLAYING and not self._reported_playing:
                    self._reported_playing = True
                    events.append(("playing",))

    def set_debug(self, on: bool) -> None:
        """GStreamer's debug lines for the sound output and state changes, on or off (they go to stderr, the log)."""
        gst = self.gst
        try:
            if on:
                gst.debug_set_active(True)
                gst.debug_set_threshold_from_string(DEBUG_CATEGORIES, False)
            else:
                gst.debug_set_active(True)
                gst.debug_set_threshold_from_string(QUIET_CATEGORIES, True)  # back to the few warnings that matter
        except Exception as error:  # a diagnostic only
            print(f"Could not change GStreamer's debug level: {error!r}", flush=True)

    def state_name(self) -> str:
        if self.playbin is None:
            return "closed"
        _result, state, _pending = self.playbin.get_state(0)
        return str(getattr(state, "value_nick", state))

    def position_seconds(self) -> Optional[float]:
        if self.playbin is None:
            return None
        found, position = self.playbin.query_position(self.gst.Format.TIME)
        return position / SECOND_NS if found else None

    def set_paused(self, paused: bool) -> None:
        self.playbin.set_state(self.gst.State.PAUSED if paused else self.gst.State.PLAYING)

    def seek_relative(self, seconds: float) -> None:
        gst = self.gst
        found, position = self.playbin.query_position(gst.Format.TIME)
        if not found:
            return
        target = max(0, int(position + seconds * SECOND_NS))
        found, duration = self.playbin.query_duration(gst.Format.TIME)
        if found and duration > 0:
            target = min(target, max(0, duration - SECOND_NS))
        # A skip lands on a key frame, and those can be more than 10 seconds apart. Taking the next one going forward and the
        # one before going back means every press moves on, also one right after another.
        snap = gst.SeekFlags.SNAP_AFTER if seconds > 0 else gst.SeekFlags.SNAP_BEFORE
        self.playbin.seek_simple(gst.Format.TIME, gst.SeekFlags.FLUSH | gst.SeekFlags.KEY_UNIT | snap, target)

    def set_volume(self, percent: int) -> None:
        self.playbin.set_property("volume", (percent / 100.0) ** 2)  # a squared curve sounds even; 100 is full volume

    def set_mute(self, muted: bool) -> None:
        self.playbin.set_property("mute", muted)

    def close(self) -> None:
        if self.playbin is not None:
            self.playbin.set_state(self.gst.State.NULL)
            self.playbin = None
        self._close_output()


# ---- the command line ------------------------------------------------------------------------------------------------


def load_gstreamer() -> Any:
    """The Gst module, or an exception (ImportError, ValueError) when PyGObject or GStreamer's typelib is missing."""
    import gi  # type: ignore[import-not-found]

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # type: ignore[import-not-found]

    return Gst


def main(
    argv: Optional[Sequence[str]] = None,
    loader: Callable[[], Any] = load_gstreamer,
    install_signals: bool = True,
) -> int:
    parser = argparse.ArgumentParser(description="Play one video on the TV with the hardware H.264 decoder.")
    parser.add_argument("--socket", default="", help="Unix socket to listen on for the display service's commands")
    parser.add_argument("--audio-device", default=DEFAULT_AUDIO_DEVICE)
    parser.add_argument("--start-timeout", type=float, default=START_TIMEOUT_SECONDS)
    parser.add_argument("--verbose", action="store_true", help="print how far the video has got every few seconds")
    parser.add_argument(
        "--debug-windows",
        action="store_true",
        help="with --verbose, also log GStreamer's sound-output debug lines for 8 s after each command (heavy)",
    )
    parser.add_argument(
        "--no-keepalive",
        action="store_true",
        help="play the sound straight to the sound device (it is then stopped and restarted by every pause and seek)",
    )
    parser.add_argument("file")
    args = parser.parse_args(argv)

    playback: Any = None
    server: Any = NullServer()
    try:
        gst = loader()
        keep_alive = not args.no_keepalive and os.environ.get(KEEP_ALIVE_ENV, "1") != "0"
        playback = GstPlayback(gst, args.file, args.audio_device, verbose=args.verbose, keep_alive=keep_alive)
        playback.start()
        server = UnixServer(args.socket) if args.socket else NullServer()
    except Exception as error:  # a missing module, a refusing decoder, or a mistake in this file: the session falls back
        print(f"GStreamer cannot play this here: {error!r}", flush=True)
        if playback is not None:
            try:
                playback.close()
            except Exception:
                pass
        return EXIT_FALLBACK

    debug_windows = args.debug_windows or os.environ.get(DEBUG_WINDOWS_ENV, "") == "1"
    helper = Helper(playback, server, start_timeout=args.start_timeout, verbose=args.verbose, debug_windows=debug_windows)
    if install_signals:  # a stop request (the session's SIGTERM, or Ctrl-C by hand) ends the video cleanly
        signal.signal(signal.SIGTERM, lambda *_: setattr(helper, "stop_requested", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(helper, "stop_requested", True))
    try:
        code = helper.run()
        print(f"The video player is done (exit code {code})", flush=True)
        return code
    except Exception as error:
        print(f"The video player failed: {error!r}", flush=True)
        return EXIT_ERROR if helper.picture else EXIT_FALLBACK
    finally:
        try:
            playback.close()
        finally:
            server.close()


if __name__ == "__main__":
    sys.exit(main())
