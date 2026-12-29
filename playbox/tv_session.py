"""TV mode sessions: one game or one video on the TV, through the Pi's mini-HDMI output (picture and sound).

`create_session(item)` returns a `GameSession` (RetroArch, libretro cores, KMS/DRM video, no X) or a `VideoSession` (mpv,
DRM/KMS output, JSON IPC). The service calls `start()`, then `step(now, events)` about every 0.25 s until it reports
`finished`, and `stop()` on shutdown, quiet hours or a battery shutdown. `step()` never blocks: it polls the child process,
drains sockets without waiting and, when a stop is wanted, walks the stop ladder (polite quit, SIGTERM, SIGKILL) one step
per call. `stop()` is the blocking version of the same ladder.

Games are played with a gamepad that RetroArch reads itself; the knobs do nothing but the emergency exit (`nav_hold`, the
Select knob held 3 s). Videos are controlled with the knobs (a menu drawn over the picture) and with a Bluetooth/USB
gamepad or remote through `gamepad_input`.

Everything outside the player (the child process, sockets, clock, HDMI check, file search paths) can be replaced with
fakes through keyword options of `create_session`, which is how the tests run on a computer that has no Pi.
"""
from __future__ import annotations

import collections
import glob
import importlib.util
import json
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, NamedTuple, Optional, Sequence

from . import known_pads, pad_maps, player_control, retroarch_pad, tv_catalog
from .video_gst import stamp as log_stamp
from .appliance_io import InputEvent
from .gamepad_input import GamepadInput
from .rotary_ui import DisplayFrame, TwoLineFrame
from .storage import ensure_storage_directory, finalize_storage_file

log = logging.getLogger(__name__)

# Stop ladder: ask politely, then SIGTERM, then SIGKILL.
QUIT_WAIT_SECONDS = 3.0
TERM_WAIT_SECONDS = 2.0
KILL_WAIT_SECONDS = 2.0
# RetroArch's "Analog to Digital Type" (input_playerN_analog_dpad_mode): 0 off, 1 left analog stick, 2 right analog stick.
ANALOG_DPAD_LEFT_STICK = 1
STICK_AS_DPAD_PLAYERS = 4  # arcade games have at most four joysticks
SECOND_QUIT_AFTER_SECONDS = 0.5  # RetroArch can need two quit requests close together; see retroarch_config_text
STOP_POLL_SECONDS = 0.05
# A child that fails this soon after it started failed to start (wrong core, no display, bad file).
START_FAIL_SECONDS = 3.0
HDMI_CHECK_SECONDS = 4.0  # how often a running game or video looks whether the TV is still there
HDMI_MISSES_TO_CLOSE = 2  # looks in a row without a TV before it is closed, so a TV that blinks the port does not end it
UNPLUGGED_TEXT = "TV unplugged"

# The HDMI sound card only takes raw HDMI audio frames, so `plughw:` (which cannot make them) fails with "Failed to set S16_LE
# format" in RetroArch and "Can't find appropriate sample format" in mpv. `sysdefault:` adds the conversion; checked on a
# real Pi Zero 2 W with a TV (the first word is clipped while the TV wakes its sound up).
DEFAULT_HDMI_CARD = "vc4hdmi"
AUDIO_DEVICE_TEMPLATE = "sysdefault:CARD={card}"
ASOUND_CARDS_PATH = "/proc/asound/cards"
HDMI_CARD_PATTERN = re.compile(r"^\s*\d+\s+\[(vc4hdmi\w*)\s*\]", re.MULTILINE)
AUDIO_DEVICE_ENV = "PLAYBOX_TV_AUDIO_DEVICE"
RETROARCH_PATH_ENV = "PLAYBOX_RETROARCH_PATH"
LIBRETRO_DIR_ENV = "PLAYBOX_LIBRETRO_DIR"
MPV_PATH_ENV = "PLAYBOX_MPV_PATH"
MPV_VO_ENV = "PLAYBOX_MPV_VO"
MPV_HWDEC_ENV = "PLAYBOX_MPV_HWDEC"
MPV_ARGS_ENV = "PLAYBOX_MPV_ARGS"
STATE_DIR_ENV = "PLAYBOX_STATE_DIR"

# Which program plays videos. "auto" (the default) uses GStreamer's hardware H.264 decoder (video_gst.py) and starts mpv
# instead when GStreamer cannot play the file; "mpv" never uses GStreamer; "gstreamer" never falls back.
VIDEO_ENGINE_ENV = "PLAYBOX_VIDEO_ENGINE"
ENGINE_AUTO = "auto"
ENGINE_GSTREAMER = "gstreamer"
ENGINE_MPV = "mpv"
GST_HARDWARE_DEVICE = "/dev/video10"  # the Pi's V4L2 H.264 decoder; without it GStreamer has nothing to offer
LOGGED_COMMANDS = ("cycle", "seek", "set_property", "quit")  # the ones worth a line in video.log
GST_START_WATCHDOG_SECONDS = 25.0  # a GStreamer player with no picture by then is stopped and mpv is used

RETROARCH_PORT = 55355
RETROARCH_HOST = "127.0.0.1"
RETROARCH_CANDIDATES = (
    "/opt/retropie/emulators/retroarch/bin/retroarch",  # RetroPie-Setup
    "/usr/bin/retroarch",  # Debian / Raspberry Pi OS package
    "/usr/local/bin/retroarch",
)
# `{package}` becomes the system's RetroPie-Setup package (lr-fceumm ...); the others are globs (Debian: /usr/lib/<arch>/libretro).
LIBRETRO_DIR_PATTERNS = (
    "/opt/retropie/libretrocores/{package}",
    "/usr/lib/*/libretro",
    "/usr/lib/libretro",
    "/usr/local/lib/libretro",
)
# RetroPie's own global RetroArch config (video_threaded, joypad and asset settings); used as the main config when present.
RETROPIE_MAIN_CONFIG = "/opt/retropie/configs/all/retroarch.cfg"
MPV_CANDIDATES = ("/usr/bin/mpv", "/usr/local/bin/mpv")

# RetroArch's network command interface: plain UDP datagrams, one command per datagram, no trailing newline.
HINT_TV_TEXT = "Exit: hold Start + Select"
HINT_PANEL_TEXT = "Exit: Start + Select"
STATUS_POLL_SECONDS = 1.0
HINT_REPEAT_AFTER_SECONDS = 8.0
HINT_FIRST_DELAY_SECONDS = 0.5
HINT_BLIND_AFTER_SECONDS = 12.0  # no status reply by now: assume RetroArch is up and send the hint anyway

# Video menu.
MENU_LABELS = ("Play/Pause", "Back 1m", "Back 10s", "Fwd 10s", "Fwd 1m", "Stop")
MENU_SEEK_SECONDS = {1: -60, 2: -10, 3: 10, 4: 60}
MENU_HIDE_SECONDS = 6.0
HINT_SECONDS = 5.0
TOAST_SECONDS = 1.5
VOLUME_STEP = 5
BRIDGE_SEEK_SECONDS = 10
VIDEO_HINT_TEXT = "Turn the Select knob for controls. Hold it to exit."
# The GStreamer player draws nothing on the picture, so the menu, the notes and the hint are on the e-paper instead.
EPAPER_TOAST_SECONDS = 3.0
EPAPER_HINT_TEXT = "Turn for menu, hold to exit"
IPC_RETRY_SECONDS = 0.5
IPC_GIVE_UP_SECONDS = 30.0
MENU_OVERLAY_ID = 1
MESSAGE_OVERLAY_ID = 2
OVERLAY_WIDTH = 1280
OVERLAY_HEIGHT = 720
PAUSE_PROPERTY_ID = 1
VO_PROPERTY_ID = 2


class TvStartError(RuntimeError):
    """The game or video cannot be started. str(error) is a short message for the 2-line e-paper (28 characters at most)."""


class TvStep(NamedTuple):
    frame: DisplayFrame  # what the e-paper should show now
    finished: bool = False  # the game or video ended or was stopped
    notice: bool = False  # the frame says why it ended: show it on the way home


class TvSession:
    """What the service uses. `kind` is "game" or "video"; `title` is shown on the e-paper."""

    kind: str = ""
    title: str = ""

    def start(self) -> None:
        raise NotImplementedError

    def step(self, now: float, events: Sequence[InputEvent]) -> TvStep:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError


def default_state_dir(environ: Any = None) -> Path:
    environ = os.environ if environ is None else environ
    configured = str(environ.get(STATE_DIR_ENV, "")).strip()
    return Path(configured).expanduser() if configured else player_control.STATE_DIR


def hdmi_card_id() -> str:
    """The id of the HDMI sound card as the kernel lists it (vc4hdmi on a Zero 2 W, vc4hdmi0 / vc4hdmi1 on bigger Pis)."""
    try:
        with open(ASOUND_CARDS_PATH, encoding="utf-8", errors="replace") as handle:
            match = HDMI_CARD_PATTERN.search(handle.read())
    except OSError:
        return DEFAULT_HDMI_CARD
    return match.group(1) if match else DEFAULT_HDMI_CARD


def audio_device(environ: Any = None) -> str:
    environ = os.environ if environ is None else environ
    return str(environ.get(AUDIO_DEVICE_ENV, "")).strip() or AUDIO_DEVICE_TEMPLATE.format(card=hdmi_card_id())


def retroarch_config_text(
    device: str, saves_dir: str, states_dir: str, autoconfig_dir: str = "", left_stick_as_dpad: bool = False
) -> str:
    """The small RetroArch config appended (--appendconfig) to whatever RetroArch loads; it wins over everything else.

    `autoconfig_dir` is the folder with the button profiles the player wrote for the connected pads (see retroarch_pad);
    without it RetroArch looks in its own folder, which on a RetroPie install is empty.

    `left_stick_as_dpad` is for joystick games (arcade): RetroArch's "Analog to Digital Type" is set to the left analog
    stick for every player, so the stick works the joystick (the D-pad inputs the game reads) as well as the D-pad does.
    """
    lines = [
        "# Written by playBOX before every game and replaced each time: change settings elsewhere.",
        # Picture: the KMS/DRM context needs no X; "gl" is OpenGL ES 2 on the Pi's VC4 driver.
        'video_driver = "gl"',
        'video_context_driver = "kms"',
        'video_fullscreen = "true"',
        'video_threaded = "true"',
        # Sound: straight to the HDMI audio card through ALSA's format-converting plug layer.
        'audio_driver = "alsa"',
        'audio_enable = "true"',
        f'audio_device = "{device}"',
        # Gamepads: udev driver (Bluetooth pads need it); Start + Select together quits, with no "press again" prompt.
        'input_joypad_driver = "udev"',
        'input_autodetect_enable = "true"',
        *([f'joypad_autoconfig_dir = "{autoconfig_dir}"'] if autoconfig_dir else []),
        'input_quit_gamepad_combo = "4"',
        'quit_press_twice = "false"',
        *(
            [f'input_player{player}_analog_dpad_mode = "{ANALOG_DPAD_LEFT_STICK}"' for player in range(1, STICK_AS_DPAD_PLAYERS + 1)]
            if left_stick_as_dpad
            else []
        ),
        # The player asks RetroArch to show the exit hint and to quit through this UDP interface.
        'network_cmd_enable = "true"',
        f'network_cmd_port = "{RETROARCH_PORT}"',
        # Only newer RetroArch builds know this key (older ones listen on every interface); harmless in older ones.
        f'network_cmd_bind_address = "{RETROARCH_HOST}"',
        # Keep every game starting the same way and keep the user's own config untouched.
        'config_save_on_exit = "false"',
        f'savefile_directory = "{saves_dir}"',
        f'savestate_directory = "{states_dir}"',
    ]
    return "\n".join(lines) + "\n"


def _is_executable_file(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


class _ProcessSession(TvSession):
    """A session that is one child process: launch, watch, stop ladder, clean-up. Subclasses fill in the specifics."""

    FAIL_TOP = "Won't start"
    LAUNCH_ERROR = "Won't start"
    LOG_NAME = "tv.log"

    def __init__(
        self,
        item: tv_catalog.TvItem,
        popen: Optional[Callable[..., Any]] = None,
        hdmi_check: Optional[Callable[[], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        state_dir: Optional[Path] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> None:
        self.item = item
        self.title = item.title
        self._popen = popen or subprocess.Popen
        self._hdmi_check = hdmi_check
        self._clock = clock
        self._sleep = sleep
        self._environ: Any = os.environ if environ is None else environ
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._proc: Any = None
        self._log_handle: Any = None
        self._first_step: Optional[float] = None
        self._result: Optional[TvStep] = None
        self._cleaned = False
        self._stopping_since: Optional[float] = None
        self._terminated_at: Optional[float] = None
        self._killed_at: Optional[float] = None
        self._polite = False
        self._second_quit_sent = False
        self._next_hdmi_check = 0.0
        self._hdmi_misses = 0
        self._unplugged = False

    # ---- paths -------------------------------------------------------------------------------------------------------

    def tv_dir(self) -> Path:
        base = self._state_dir if self._state_dir is not None else default_state_dir(self._environ)
        return base / "tv"

    def _ensure_dir(self, path: Path) -> Path:
        ensure_storage_directory(path)
        return path

    # ---- lifecycle ---------------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._proc is not None:
            return
        if not self._tv_connected():
            raise TvStartError("No TV found")
        argv = self._prepare()
        log_path = self._ensure_dir(self.tv_dir()) / self.LOG_NAME
        try:
            self._log_handle = open(log_path, "wb")
            finalize_storage_file(log_path)
            self._log_handle.write(("$ " + shlex.join(argv) + "\n").encode("utf-8", "replace"))
            self._log_handle.flush()
        except OSError:
            self._log_handle = None  # a full card must not stop the game; the child then logs to nowhere
        self._spawn(argv)
        self._launched()

    def _spawn(self, argv: List[str]) -> None:
        """Start the child process (its output goes to the log). Raises TvStartError when it cannot be launched."""
        try:
            self._proc = self._popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=self._log_handle if self._log_handle is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=self._child_environment(),
                close_fds=True,
            )
        except OSError as error:
            self._release()
            self._close_log()
            raise TvStartError(self.LAUNCH_ERROR) from error

    def _note_in_log(self, text: str) -> None:
        """One line in the child's log, from the player itself (what it decided and why)."""
        if self._log_handle is None:
            return
        try:
            self._log_handle.write((text.rstrip("\n") + "\n").encode("utf-8", "replace"))
            self._log_handle.flush()
        except OSError:
            pass

    def step(self, now: float, events: Sequence[InputEvent]) -> TvStep:
        if self._result is not None:
            return self._result
        if self._proc is None:
            self._result = TvStep(TwoLineFrame(self.title, "Stopped"), True)
            return self._result
        if self._first_step is None:
            self._first_step = now
        code = self._proc.poll()
        if code is not None:
            return self._finish(now, code)
        if self._stopping_since is None and self._tv_gone(now):
            self._unplugged = True
            self._note_in_log("The TV is no longer on the HDMI port, so this is being closed.")
            self._begin_stop(now)
        if self._stopping_since is None:
            self._tick(now, list(events))
        if self._stopping_since is not None:
            self._advance_stop(now)
            code = self._proc.poll()
            if code is not None:
                return self._finish(now, code)
            return TvStep(TwoLineFrame(self.title, "Stopping..."), False)
        return TvStep(self._frame(), False)

    # ---- the TV ------------------------------------------------------------------------------------------------------

    def _tv_connected(self) -> bool:
        return (self._hdmi_check or tv_catalog.hdmi_connected)()

    def _tv_gone(self, now: float) -> bool:
        """True once HDMI_MISSES_TO_CLOSE looks in a row have found the port empty."""
        if now < self._next_hdmi_check:
            return False
        self._next_hdmi_check = now + HDMI_CHECK_SECONDS
        self._hdmi_misses = 0 if self._tv_connected() else self._hdmi_misses + 1
        return self._hdmi_misses >= HDMI_MISSES_TO_CLOSE

    def stop(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            began = self._clock()
            self._stopping_since = None
            self._terminated_at = None
            self._killed_at = None
            self._second_quit_sent = False
            self._begin_stop(began)
            give_up = began + QUIT_WAIT_SECONDS + TERM_WAIT_SECONDS + KILL_WAIT_SECONDS
            while proc.poll() is None:
                now = self._clock()
                self._advance_stop(now)
                if proc.poll() is not None:
                    break
                if now >= give_up:
                    log.warning("TV session %s did not end after SIGKILL", self.title)
                    break
                self._sleep(STOP_POLL_SECONDS)
        self._cleanup()
        if self._result is None and self._proc is not None:
            self._result = TvStep(TwoLineFrame(self.title, "Stopped"), True)

    # ---- the stop ladder ---------------------------------------------------------------------------------------------

    def _begin_stop(self, now: float) -> None:
        if self._stopping_since is not None:
            return
        self._stopping_since = now
        self._polite = self._polite_quit(now)

    def _advance_stop(self, now: float) -> None:
        began = self._stopping_since
        if began is None or self._proc is None or self._proc.poll() is not None:
            return
        elapsed = now - began
        if self._terminated_at is None:
            if self._polite:
                if not self._second_quit_sent and elapsed >= SECOND_QUIT_AFTER_SECONDS:
                    self._second_quit_sent = True
                    self._polite_quit(now)
                if elapsed < QUIT_WAIT_SECONDS:
                    return
            self._terminated_at = now
            try:
                self._proc.terminate()
            except OSError:
                pass
            return
        if self._killed_at is None and now - self._terminated_at >= TERM_WAIT_SECONDS:
            self._killed_at = now
            try:
                self._proc.kill()
            except OSError:
                pass

    def _finish(self, now: float, code: int) -> TvStep:
        stopped = self._stopping_since is not None
        started = self._first_step if self._first_step is not None else now
        if not stopped and not self._tv_connected():
            self._unplugged = True  # it died because the TV went, before the next look at the port
        failed_to_start = code != 0 and not stopped and now - started <= START_FAIL_SECONDS
        self._cleanup()
        if self._unplugged:
            frame = TwoLineFrame(self.title, UNPLUGGED_TEXT)
        elif failed_to_start:
            frame = TwoLineFrame(self.FAIL_TOP, "See the log")
        elif stopped:
            frame = TwoLineFrame(self.title, "Stopped")
        else:
            frame = TwoLineFrame(self.title, "Finished")
        self._result = TvStep(frame, True, notice=self._unplugged)
        return self._result

    def _cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        try:
            self._release()
        except Exception:
            log.exception("TV session clean-up failed")
        self._close_log()

    def _close_log(self) -> None:
        handle, self._log_handle = self._log_handle, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    # ---- hooks for the two kinds -------------------------------------------------------------------------------------

    def _prepare(self) -> List[str]:
        """Check everything and return the command line. Raises TvStartError with a short message."""
        raise NotImplementedError

    def _child_environment(self) -> Dict[str, str]:
        return dict(self._environ)

    def _launched(self) -> None:
        """The child exists: start helpers (sockets, threads)."""

    def _tick(self, now: float, events: List[InputEvent]) -> None:
        """Handle events and timers while the child runs. Call self._begin_stop(now) to end the session."""

    def _frame(self) -> DisplayFrame:
        raise NotImplementedError

    def _polite_quit(self, now: float) -> bool:
        """Ask the child to quit by its own interface. True if the request could be sent (so waiting for it makes sense)."""
        return False

    def _release(self) -> None:
        """Close sockets, threads and temporary files."""


# =====================================================================================================================
# Games
# =====================================================================================================================


class GameSession(_ProcessSession):
    """RetroArch with the system's libretro core, KMS video and HDMI sound. A gamepad plays; the knobs only exit."""

    kind = "game"
    FAIL_TOP = "Game won't start"
    LAUNCH_ERROR = "Emulator won't start"
    LOG_NAME = "retroarch.log"

    def __init__(
        self,
        item: tv_catalog.TvItem,
        retroarch_candidates: Optional[Sequence[str]] = None,
        core_dir_patterns: Optional[Sequence[str]] = None,
        main_config: Optional[str] = RETROPIE_MAIN_CONFIG,
        udp_factory: Optional[Callable[[], Any]] = None,
        pad_reader: Optional[Callable[[], Sequence[retroarch_pad.PadInfo]]] = None,
        **common: Any,
    ) -> None:
        super().__init__(item, **common)
        self._retroarch_candidates = retroarch_candidates
        self._core_dir_patterns = core_dir_patterns
        self._main_config = main_config
        self._udp_factory = udp_factory or _udp_socket
        self._pad_reader = pad_reader or retroarch_pad.connected_pads
        self._udp: Any = None
        self._playing_at: Optional[float] = None
        self._hint_times: List[float] = []
        self._next_status_poll = 0.0
        self._frame_cache = TwoLineFrame(self.title, HINT_PANEL_TEXT)

    # ---- finding things ----------------------------------------------------------------------------------------------

    def find_retroarch(self) -> Optional[str]:
        if self._retroarch_candidates is not None:
            candidates = list(self._retroarch_candidates)
        else:
            candidates = [str(self._environ.get(RETROARCH_PATH_ENV, "")).strip(), *RETROARCH_CANDIDATES]
        return next((path for path in candidates if _is_executable_file(path)), None)

    def find_core(self, system: tv_catalog.TvSystem) -> Optional[str]:
        if self._core_dir_patterns is not None:
            patterns = list(self._core_dir_patterns)
        else:
            override = str(self._environ.get(LIBRETRO_DIR_ENV, "")).strip()
            patterns = ([override] if override else []) + list(LIBRETRO_DIR_PATTERNS)
        for pattern in patterns:
            for folder in sorted(glob.glob(pattern.replace("{package}", system.retropie_package))):
                candidate = os.path.join(folder, system.core_file)
                if os.path.isfile(candidate):
                    return candidate
        return None

    def _prepare(self) -> List[str]:
        system = tv_catalog.SYSTEMS.get(self.item.system)
        if system is None:
            raise TvStartError("Unknown system")
        retroarch = self.find_retroarch()
        if retroarch is None:
            raise TvStartError("No emulator")
        core = self.find_core(system)
        if core is None:
            raise TvStartError(f"No core for {system.name}"[:28])
        if not os.path.isfile(self.item.path):
            raise TvStartError("Game file missing")
        try:
            config_path = self.write_config()
        except OSError as error:
            raise TvStartError("Can't write settings") from error
        argv = [retroarch, "-L", core]
        if self._main_config and os.path.isfile(self._main_config):
            argv += ["--config", self._main_config]
        argv += [f"--appendconfig={config_path}", "-f", "-v", self.item.path]
        return argv

    def write_config(self) -> Path:
        tv_dir = self._ensure_dir(self.tv_dir())
        saves = self._ensure_dir(tv_dir / "saves")
        states = self._ensure_dir(tv_dir / "states")
        system = tv_catalog.SYSTEMS.get(self.item.system)
        stick_as_dpad = bool(system and system.stick_as_dpad)
        autoconfig = self._write_pad_profiles(tv_dir / "autoconfig", stick_as_dpad)
        path = tv_dir / "retroarch.cfg"
        path.write_text(
            retroarch_config_text(
                audio_device(self._environ),
                str(saves),
                str(states),
                autoconfig,
                left_stick_as_dpad=stick_as_dpad,
            ),
            encoding="utf-8",
        )
        finalize_storage_file(path)
        return path

    def _write_pad_profiles(self, folder: Path, stick_as_dpad: bool = False) -> str:
        """Write a RetroArch button profile for each controller the player knows; the folder's name, or "" when none.

        That is every connected controller and every one seen before (see `known_pads`), so a pad that is switched on
        after the game has started finds its profile waiting. Best effort: a game must start even if the pads cannot be
        read (RetroArch then uses its own folder).
        """
        try:
            connected = list(self._pad_reader())
            known_pads.remember(connected)
            pads = known_pads.with_known(connected)
            if not pads:
                return ""
            written = retroarch_pad.write_profiles(
                self._ensure_dir(folder), pads, pad_maps.load_maps(), stick_as_dpad=stick_as_dpad
            )
        except Exception:
            log.warning("Could not write the controller profiles for RetroArch", exc_info=True)
            return ""
        return str(folder) if written else ""

    # ---- running -----------------------------------------------------------------------------------------------------

    def _launched(self) -> None:
        try:
            self._udp = self._udp_factory()
        except OSError:
            log.warning("No UDP socket for RetroArch's command interface; the exit hint and polite quit are unavailable")
            self._udp = None

    def _tick(self, now: float, events: List[InputEvent]) -> None:
        if any(event.name == "nav_hold" for event in events):  # the knobs do nothing else in a game
            self._begin_stop(now)
            return
        self._service_hint(now)

    def _frame(self) -> DisplayFrame:
        return self._frame_cache

    def _service_hint(self, now: float) -> None:
        start = self._first_step if self._first_step is not None else now
        elapsed = now - start
        if self._playing_at is None:
            if self._read_status_replies():
                self._playing_at = now
            elif elapsed >= HINT_BLIND_AFTER_SECONDS:
                self._playing_at = now
            elif now >= self._next_status_poll:
                self._next_status_poll = now + STATUS_POLL_SECONDS
                self._send_udp(b"GET_STATUS")
            if self._playing_at is not None:
                self._hint_times = [self._playing_at + HINT_FIRST_DELAY_SECONDS,
                                    self._playing_at + HINT_REPEAT_AFTER_SECONDS]
        while self._hint_times and now >= self._hint_times[0]:
            self._hint_times.pop(0)
            self._send_udp(("SHOW_MSG " + HINT_TV_TEXT).encode("ascii"))

    def _read_status_replies(self) -> bool:
        """True if a reply says content is loaded (playing or paused)."""
        if self._udp is None:
            return False
        seen = False
        for _ in range(8):
            try:
                data, _address = self._udp.recvfrom(2048)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            text = bytes(data).decode("utf-8", "replace").strip()
            if text.startswith("GET_STATUS PLAYING") or text.startswith("GET_STATUS PAUSED"):
                seen = True
        return seen

    def _send_udp(self, data: bytes) -> bool:
        if self._udp is None:
            return False
        try:
            self._udp.sendto(data, (RETROARCH_HOST, RETROARCH_PORT))
        except OSError:
            return False  # nothing listens yet (RetroArch is still starting) or the socket broke
        return True

    def _polite_quit(self, now: float) -> bool:
        return self._send_udp(b"QUIT")

    def _release(self) -> None:
        udp, self._udp = self._udp, None
        if udp is not None:
            try:
                udp.close()
            except OSError:
                pass


def _udp_socket() -> Any:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((RETROARCH_HOST, 0))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


# =====================================================================================================================
# Videos
# =====================================================================================================================


def _ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def menu_overlay(selected: int) -> str:
    """The control menu as one ASS line: six labels in a row at the bottom, the chosen one gold in brackets."""
    cells = []
    for index, label in enumerate(MENU_LABELS):
        if index == selected:
            cells.append(r"{\b1\1c&H00D7FF&}[ " + label + r" ]{\b0\1c&HFFFFFF&}")
        else:
            cells.append(label)
    spacing = r"\h\h\h"
    return r"{\an2\pos(640,676)\fs34\bord3\shad1\1c&HFFFFFF&\3c&H000000&}" + spacing.join(cells)


def message_overlay(text: str) -> str:
    return r"{\an8\pos(640,36)\fs38\bord3\shad1\1c&HFFFFFF&\3c&H000000&}" + _ass_text(text)


def _seek_label(seconds: int) -> str:
    amount = abs(seconds)
    span = "1 min" if amount == 60 else f"{amount} s" if amount < 60 else f"{amount // 60} min"
    return f"{'Back' if seconds < 0 else 'Forward'} {span}"


def _gstreamer_available() -> bool:
    """Can video_gst.py possibly work here: PyGObject is installed and the Pi's hardware H.264 decoder device exists."""
    return importlib.util.find_spec("gi") is not None and os.path.exists(GST_HARDWARE_DEVICE)


def _connect_unix(path: str) -> Any:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(path)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


class VideoSession(_ProcessSession):
    """A video on the TV: GStreamer's hardware H.264 decoder (video_gst.py), or mpv when that cannot play the file.

    Both are driven through the same JSON IPC socket. The knobs, a gamepad or a remote control a menu: on the e-paper
    always, and drawn over the picture by mpv when mpv is the one playing (GStreamer's hardware path draws nothing).
    """

    kind = "video"
    FAIL_TOP = "Video won't start"
    LAUNCH_ERROR = "Video won't start"
    LOG_NAME = "video.log"

    def __init__(
        self,
        item: tv_catalog.TvItem,
        mpv_candidates: Optional[Sequence[str]] = None,
        ipc_connect: Optional[Callable[[str], Any]] = None,
        gamepad_factory: Optional[Callable[[Callable[[InputEvent], None]], Any]] = None,
        ipc_dir: Optional[Path] = None,
        gst_available: Optional[Callable[[], bool]] = None,
        **common: Any,
    ) -> None:
        super().__init__(item, **common)
        self._gst_available = gst_available or _gstreamer_available
        self._engine = ""
        self._fallback_argv: Optional[List[str]] = None
        self._picture_shown = False
        self._watchdog_fired = False
        self._now = 0.0
        self._epaper_toast_until = 0.0
        self._mpv_candidates = mpv_candidates
        self._ipc_connect = ipc_connect or _connect_unix
        self._gamepad_factory = gamepad_factory or (lambda put: GamepadInput(put))
        self._ipc_dir = Path(ipc_dir) if ipc_dir is not None else None
        self._made_ipc_dir = False
        self._socket_path = ""
        self._sock: Any = None
        self._ipc_given_up = False
        self._rx = b""
        self._tx = b""
        self._next_connect = 0.0
        self._bridge: Any = None
        self._bridge_events: Deque[InputEvent] = collections.deque()
        # What the TV shows and what mpv plays.
        self._selected = 0
        self._menu_until: Optional[float] = None  # menu visible while now < this
        self._hint_until = 0.0
        self._toast: str = ""
        self._toast_until = 0.0
        self._volume = 100
        self._muted = False
        self._paused: Optional[bool] = None
        self._sent_menu: Optional[str] = None
        self._sent_message: Optional[str] = None
        self._hint_started = False
        self._frame_cache: Dict[str, TwoLineFrame] = {}

    # ---- starting ----------------------------------------------------------------------------------------------------

    def find_mpv(self) -> Optional[str]:
        if self._mpv_candidates is not None:
            candidates = list(self._mpv_candidates)
        else:
            candidates = [str(self._environ.get(MPV_PATH_ENV, "")).strip(), shutil.which("mpv") or "", *MPV_CANDIDATES]
        return next((path for path in candidates if _is_executable_file(path)), None)

    def _make_ipc_path(self) -> str:
        if self._ipc_dir is not None:
            folder = self._ipc_dir
            folder.mkdir(parents=True, exist_ok=True)
        else:
            try:
                folder = Path(tempfile.mkdtemp(prefix="ipc-", dir=str(self._ensure_dir(self.tv_dir()))))
            except OSError:
                folder = Path(tempfile.mkdtemp(prefix="playbox-tv-"))
            if len(str(folder / "mpv.sock")) > 100:  # sockaddr_un.sun_path is about 108 bytes
                shutil.rmtree(folder, ignore_errors=True)
                folder = Path(tempfile.mkdtemp(prefix="playbox-tv-"))
            self._made_ipc_dir = True
        return str(folder / "mpv.sock")

    def mpv_arguments(self, mpv: str, socket_path: str) -> List[str]:
        environ = self._environ
        video_output = str(environ.get(MPV_VO_ENV, "")).strip() or "gpu,drm"
        hwdec = str(environ.get(MPV_HWDEC_ENV, "")).strip() or "auto-safe"
        extra = shlex.split(str(environ.get(MPV_ARGS_ENV, "")))
        return [
            mpv,
            "--no-config",
            "--msg-level=all=info",
            f"--input-ipc-server={socket_path}",
            f"--vo={video_output}",
            "--gpu-context=drm",
            "--profile=sw-fast",
            f"--hwdec={hwdec}",
            "--fs",
            f"--audio-device=alsa/{audio_device(environ)}",
            "--audio-channels=stereo",
            "--volume=100",
            "--volume-max=100",
            "--osd-level=0",
            "--no-osc",
            "--no-ytdl",
            "--no-input-default-bindings",
            "--no-input-terminal",
            *extra,
            "--",
            self.item.path,
        ]

    def gstreamer_arguments(self, socket_path: str) -> List[str]:
        return [
            sys.executable, "-m", "playbox.video_gst",
            "--socket", socket_path,
            "--audio-device", audio_device(self._environ),
            "--verbose",  # timestamps, how long each command took and whether picture and sound keep moving: in video.log
            *(["--debug-windows"] if str(self._environ.get("PLAYBOX_VIDEO_DEBUG", "")) == "1" else []),
            "--", self.item.path,
        ]

    def _engine_choice(self) -> str:
        wanted = str(self._environ.get(VIDEO_ENGINE_ENV, "")).strip().lower()
        return wanted if wanted in (ENGINE_GSTREAMER, ENGINE_MPV) else ENGINE_AUTO

    def _prepare(self) -> List[str]:
        wanted = self._engine_choice()
        mpv = self.find_mpv()
        use_gstreamer = wanted != ENGINE_MPV and bool(self._gst_available())
        if (wanted == ENGINE_GSTREAMER and not use_gstreamer) or (not use_gstreamer and mpv is None):
            raise TvStartError("No video player")
        if not os.path.isfile(self.item.path):
            raise TvStartError("Video file missing")
        try:
            self._socket_path = self._make_ipc_path()
        except OSError as error:
            raise TvStartError("Can't write settings") from error
        if use_gstreamer:
            self._engine = ENGINE_GSTREAMER
            if mpv is not None and wanted == ENGINE_AUTO:
                self._fallback_argv = self.mpv_arguments(mpv, self._socket_path)
            return self.gstreamer_arguments(self._socket_path)
        self._engine = ENGINE_MPV
        return self.mpv_arguments(mpv or "", self._socket_path)

    def _launched(self) -> None:
        try:
            self._bridge = self._gamepad_factory(self._bridge_events.append)
            self._bridge.start()
        except Exception:
            log.exception("Gamepad input could not start; the knobs still work")
            self._bridge = None

    # ---- each step ---------------------------------------------------------------------------------------------------

    def _tick(self, now: float, events: List[InputEvent]) -> None:
        self._now = now
        self._watch_gstreamer_start(now)
        self._service_ipc(now)
        batch = list(events)
        while self._bridge_events:
            batch.append(self._bridge_events.popleft())
        for event in batch:
            self._note_in_log(f"{log_stamp()} input {event.name} {event.steps}")
            self._handle_event(event, now)
            if self._stopping_since is not None:
                return
        if self._menu_until is not None and now >= self._menu_until:
            self._menu_until = None
        self._sync_overlays(now)

    def _frame(self) -> DisplayFrame:
        """What the e-paper shows: the menu while it is open, then a note, the hint, and else playing or paused."""
        now = self._now
        paused = bool(self._paused)
        if not self._menu_hidden(now):
            label = MENU_LABELS[self._selected]
            if self._selected == 0:
                label = "Play" if paused else "Pause"
            return self._frame_for(f"[ {label} ]")
        if now < self._epaper_toast_until:
            return self._frame_for(self._toast)
        if now < self._hint_until:
            return self._frame_for(EPAPER_HINT_TEXT)
        return self._frame_for("Paused" if paused else "Playing")

    def _frame_for(self, bottom: str) -> TwoLineFrame:
        """One frame object per line of text, so an unchanged screen is the very same object (cheap to compare)."""
        frame = self._frame_cache.get(bottom)
        if frame is None:
            frame = self._frame_cache[bottom] = TwoLineFrame(self.title, bottom)
        return frame

    # ---- GStreamer first, mpv when it cannot play the file -------------------------------------------------------------

    def _watch_gstreamer_start(self, now: float) -> None:
        """A GStreamer player that has shown no picture for a long time is stuck: stop it, and `_finish` starts mpv."""
        if (
            self._engine != ENGINE_GSTREAMER
            or self._picture_shown
            or self._watchdog_fired
            or self._first_step is None
            or now - self._first_step < GST_START_WATCHDOG_SECONDS
        ):
            return
        self._watchdog_fired = True
        log.warning("The GStreamer player showed no picture in %.0f s; stopping it", GST_START_WATCHDOG_SECONDS)
        try:
            self._proc.kill()
        except OSError:
            pass

    def _finish(self, now: float, code: int) -> TvStep:
        if self._should_fall_back(code) and self._start_mpv_instead(now, code):
            return TvStep(self._frame(), False)
        return super()._finish(now, code)

    def _should_fall_back(self, code: int) -> bool:
        """GStreamer ended without ever showing a picture (not because the person stopped it): mpv can try."""
        return (
            self._engine == ENGINE_GSTREAMER
            and self._fallback_argv is not None
            and self._stopping_since is None
            and not self._picture_shown
            and code != 0
            and self._tv_connected()  # with no TV, mpv would have nothing to show it on
        )

    def _start_mpv_instead(self, now: float, code: int) -> bool:
        argv, self._fallback_argv = self._fallback_argv, None
        if argv is None:
            return False
        self._note_in_log(
            f"The GStreamer player ended (code {code}) before showing a picture, so mpv is used instead.\n$ "
            + shlex.join(argv)
        )
        self._drop_ipc("switching to mpv")
        self._ipc_given_up = False
        self._next_connect = 0.0
        try:
            os.unlink(self._socket_path)  # the dead player's socket, so the new connection waits for mpv's own
        except OSError:
            pass
        self._engine = ENGINE_MPV
        self._first_step = now
        self._paused = None
        self._hint_started = False
        self._sent_menu = None
        self._sent_message = None
        try:
            self._spawn(argv)
        except TvStartError:
            return False
        return True

    def _handle_event(self, event: InputEvent, now: float) -> None:
        name = event.name
        if name in ("nav_hold", "exit"):
            self._begin_stop(now)
        elif name == "nav":
            if self._menu_hidden(now):
                self._show_menu(now)
            elif event.steps:
                self._selected = min(max(self._selected + event.steps, 0), len(MENU_LABELS) - 1)
                self._menu_until = now + MENU_HIDE_SECONDS
        elif name == "nav_click":
            if self._menu_hidden(now):
                self._show_menu(now)
            else:
                self._menu_until = now + MENU_HIDE_SECONDS
                self._run_menu_item(self._selected, now)
        elif name == "volume":
            self._change_volume(event.steps, now)
        elif name == "volume_click":
            self._toggle_mute(now)
        elif name == "pause_toggle":
            self._send(["cycle", "pause"])
        elif name == "seek":
            if event.steps:
                self._seek(event.steps * BRIDGE_SEEK_SECONDS, now)

    def _menu_hidden(self, now: float) -> bool:
        return self._menu_until is None or now >= self._menu_until

    def _show_menu(self, now: float) -> None:
        self._selected = 0
        self._menu_until = now + MENU_HIDE_SECONDS
        self._hint_until = 0.0  # the hint has done its job

    def _run_menu_item(self, index: int, now: float) -> None:
        if index == 0:
            self._send(["cycle", "pause"])
        elif index in MENU_SEEK_SECONDS:
            self._seek(MENU_SEEK_SECONDS[index], now)
        else:
            self._begin_stop(now)

    def _seek(self, seconds: int, now: float) -> None:
        self._send(["seek", seconds, "relative"])
        self._show_toast(_seek_label(seconds), now)

    def _change_volume(self, steps: int, now: float) -> None:
        if not steps:
            return
        self._volume = min(max(self._volume + steps * VOLUME_STEP, 0), 100)
        self._send(["set_property", "volume", self._volume])
        if self._muted:  # turning the knob up is asking for sound
            self._muted = False
            self._send(["set_property", "mute", False])
        self._show_toast(f"Volume {self._volume}", now)

    def _toggle_mute(self, now: float) -> None:
        self._muted = not self._muted
        self._send(["set_property", "mute", self._muted])
        self._show_toast("Muted" if self._muted else f"Volume {self._volume}", now)

    def _show_toast(self, text: str, now: float) -> None:
        self._toast = text
        self._toast_until = now + TOAST_SECONDS
        self._epaper_toast_until = now + EPAPER_TOAST_SECONDS

    def _sync_overlays(self, now: float) -> None:
        if self._sock is None or self._engine == ENGINE_GSTREAMER:
            return  # GStreamer's hardware path draws nothing on the picture: the e-paper has the menu
        menu = menu_overlay(self._selected) if not self._menu_hidden(now) else None
        if now < self._toast_until:
            message: Optional[str] = self._toast
        elif now < self._hint_until:
            message = VIDEO_HINT_TEXT
        else:
            message = None
        if menu != self._sent_menu:
            self._sent_menu = menu
            self._set_overlay(MENU_OVERLAY_ID, menu)
        if message != self._sent_message:
            self._sent_message = message
            self._set_overlay(MESSAGE_OVERLAY_ID, None if message is None else message_overlay(message))

    def _set_overlay(self, overlay_id: int, data: Optional[str]) -> None:
        if data is None:
            self._send(["osd-overlay", overlay_id, "none", ""])
        else:
            self._send(["osd-overlay", overlay_id, "ass-events", data, OVERLAY_WIDTH, OVERLAY_HEIGHT])

    # ---- mpv's JSON IPC ----------------------------------------------------------------------------------------------

    def _service_ipc(self, now: float) -> None:
        if self._sock is None:
            if self._ipc_given_up or now < self._next_connect:
                return
            self._try_connect(now)
        if self._sock is not None:
            self._flush()
            self._read(now)

    def _try_connect(self, now: float) -> None:
        try:
            sock = self._ipc_connect(self._socket_path)
        except OSError:
            self._next_connect = now + IPC_RETRY_SECONDS
            started = self._first_step if self._first_step is not None else now
            if now - started >= IPC_GIVE_UP_SECONDS:
                self._ipc_given_up = True
                log.warning("mpv's control socket never appeared: the menu will not work on this video")
            return
        self._sock = sock
        # mpv pushes changes: no polling. `vo-configured` turns true when the first picture is on the TV.
        self._send(["observe_property", PAUSE_PROPERTY_ID, "pause"])
        self._send(["observe_property", VO_PROPERTY_ID, "vo-configured"])

    def _send(self, command: List[Any]) -> bool:
        if self._sock is None:
            if command[0] in LOGGED_COMMANDS:
                self._note_in_log(f"{log_stamp()} not sent (no connection yet) {json.dumps(command)}")
            return False
        if command[0] in LOGGED_COMMANDS:
            self._note_in_log(f"{log_stamp()} sent {json.dumps(command)}")
        self._tx += (json.dumps({"command": command}, separators=(",", ":")) + "\n").encode("ascii")
        if len(self._tx) > 256 * 1024:
            self._drop_ipc("mpv stopped reading commands")
            return False
        self._flush()
        return self._sock is not None

    def _flush(self) -> None:
        while self._tx and self._sock is not None:
            try:
                sent = self._sock.send(self._tx)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                self._drop_ipc("send failed")
                return
            if sent <= 0:
                return
            self._tx = self._tx[sent:]

    def _read(self, now: float) -> None:
        for _ in range(16):
            if self._sock is None:
                return
            try:
                data = self._sock.recv(65536)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                self._drop_ipc("receive failed")
                return
            if not data:
                self._drop_ipc("mpv closed the socket")
                return
            self._rx += data
            while b"\n" in self._rx:
                line, _, self._rx = self._rx.partition(b"\n")
                self._handle_line(line, now)

    def _handle_line(self, line: bytes, now: float) -> None:
        try:
            message = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        if message.get("event") != "property-change":
            return
        name = message.get("name")
        if name == "pause":
            paused = bool(message.get("data"))
            if self._paused is not None and paused != self._paused:
                self._show_toast("Paused" if paused else "Playing", now)
            self._paused = paused
        elif name == "vo-configured" and message.get("data") is True:
            self._picture_shown = True
            if not self._hint_started:
                self._hint_started = True  # the picture is up: show how to get the menu, once
                if self._menu_hidden(now):
                    self._hint_until = now + HINT_SECONDS

    def _drop_ipc(self, reason: str) -> None:
        log.debug("mpv IPC closed: %s", reason)
        sock, self._sock = self._sock, None
        self._tx = b""
        self._rx = b""
        self._ipc_given_up = True  # mpv is going away or is not listening: do not reconnect to a dead socket
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _polite_quit(self, now: float) -> bool:
        return self._send(["quit"])

    def _release(self) -> None:
        bridge, self._bridge = self._bridge, None
        if bridge is not None:
            try:
                bridge.close()
            except Exception:
                log.exception("Gamepad input did not close cleanly")
        if self._sock is not None:
            self._drop_ipc("session ended")
        if self._made_ipc_dir and self._socket_path:
            shutil.rmtree(os.path.dirname(self._socket_path), ignore_errors=True)


def create_session(item: tv_catalog.TvItem, **options: Any) -> TvSession:
    """The right session for a catalog item. `options` replace the real world with fakes (popen, hdmi_check, clock, ...)."""
    if item.kind == "game":
        return GameSession(item, **options)
    if item.kind == "video":
        return VideoSession(item, **options)
    raise ValueError(f"Unknown TV item kind: {item.kind!r}")
