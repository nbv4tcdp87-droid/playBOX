from __future__ import annotations

import argparse
import faulthandler
import gc
import hashlib
import math
import queue
import signal
import threading
import time
import traceback
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable

from .api import AudiobookshelfClient, AudiobookshelfError, client_from_config
from .appliance_io import (
    AmpShutdownPin,
    InputEvent,
    Ky040Pins,
    NavigationRotaryInput,
    StatusIcons,
    TextDisplay,
    VolumeRotaryInput,
)
from .epaper import (
    DEFAULT_BUSY_PIN,
    DEFAULT_PARTIALS_PER_FULL,
    DEFAULT_ROTATION,
    DEFAULT_SPEED_HZ,
    LOW_BATTERY_OFF_FRAME,
    EpaperDisplay,
)
from .battery import (
    BATTERY_MODE_WITTY,
    READ_INTERVAL_SECONDS,
    BatteryStatus,
    BatteryWatcher,
    LowBatteryIdleTimer,
    publish_battery_status,
    volume_limit,
)
from .audio import (
    DEFAULT_MIXER_CONTROLS,
    AudioError,
    VolumeState,
    change_volume,
    play_boot_chime,
    play_control_click,
    step_volume,
    toggle_mute,
)
from .bluetooth_audio import (
    BluetoothActionResult,
    KIND_AUDIO,
    KIND_CONTROLLER,
    BluetoothDevice,
    connected_bluetooth_audio_device,
    pair_bluetooth_device,
    preferred_bluetooth_alsa_device,
    scan_bluetooth_devices,
    set_bluetooth_power,
    unpair_connected_bluetooth_audio_device,
)
from .bluetooth_links import BluetoothLinks, BluetoothStatusResult, LeadKeeper, bluetooth_status
from .config import (
    LIBRARY_SORT_AUTHOR,
    LIBRARY_SORT_TITLE,
    SCREEN_SAVER_PLAYBOX,
    SCREEN_SAVER_CLOCK,
    AppConfig,
    load_config,
    save_config,
)
from .library_cache import load_cached_books
from .library_cache import cached_books_fetched_at
from .local_media import (
    LocalMediaError,
    cached_download_session,
    download_abs_item,
    is_local_item_id,
    library_session,
    local_item_id,
    preloaded_session,
    retry_while_busy,
)
from .local_progress import LocalProgressClient, LocalProgressStore, ProgressSyncer
from .offline_library import OfflineCatalog, compose_library, replace_menu_books
from .diagnostics import LoopTimer
from .media_server import MediaServerError
from .models import Book, is_music_id, natural_key
from .music_menu import MusicChoice
from .navidrome import NotThere, ServerUnreachable
from .nfc_cards import (
    ACTION_ABS,
    ACTION_GAME,
    ACTION_LOCAL,
    ACTION_MUSIC,
    ACTION_VIDEO,
    TV_CARD_ACTIONS,
    NfcCard,
    card_for_uid,
)
from .nfc_reader import NfcReader
from .network import get_lan_ip
from .player_control import (
    PlayNowRequest,
    PlayNowWatcher,
    StatusPublisher,
    WebPlayerStatus,
    consume_web_player_commands,
)
from .player_state import clear_last_playback, load_player_state, save_last_playback
from . import background_services, cover_art, music_library, tv_activity
from .renamed_books import save_library
from .tv_catalog import TvItem, item_for_target, scan_catalog
from .power import ShutdownController, request_poweroff, system_is_shutting_down
from .stall_watch import StallWatch
from .podcast import (
    PodcastError,
    PodcastProgressClient,
    latest_podcast_session,
    podcast_by_book_id,
    podcast_books,
)
from .playback import GStreamerPlayback, PlaybackBlockedError, PlaybackError
from .quiet_password import PasswordTries, password_matches
from .rotary_ui import (
    ApplianceMenu,
    CommandType,
    DisplayFrame,
    HomeFrame,
    MenuCommand,
    Screen,
    ScreenSaverFrame,
    SplashFrame,
    BRAND_WORD,
    SpokenSelection,
    TwoLineFrame,
    VolumeFrame,
    WifiSetupFrame,
    author_sort_text,
    book_is_podcast,
    title_sort_text,
)
from .schedule import QuietStatus, format_moment, next_quiet_start, quiet_status
from .spoken_navigation import SpokenNavigationFeedback
from .wifi import SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL, WifiStatus, wifi_status
from .witty_pi import PowerBoard


# While a game or video is playing on the TV the service only listens, a few times a second.
TV_STEP_SECONDS = 0.25
DEFAULT_REFRESH_SECONDS = 0.14
DEFAULT_STATUS_REFRESH_SECONDS = 2.0
# Once Wi-Fi is connected, asking NetworkManager about it (a slow nmcli process the loop waits for)
# is needed far less often than while the player is still trying to get online.
DEFAULT_CONNECTED_STATUS_REFRESH_SECONDS = 10.0
DEFAULT_SPLASH_SECONDS = 0.5
DEFAULT_STARTUP_NETWORK_GRACE_SECONDS = 30.0
DEFAULT_HOME_REFRESH_SECONDS = 60.0
DEFAULT_TITLE_SCROLL_DELAY_SECONDS = 2.0
DEFAULT_TITLE_SCROLL_PX_PER_SECOND = 16.0
DEFAULT_TITLE_SCROLL_LOOP_PAUSE_SECONDS = 2.0
DEFAULT_VOLUME_OVERLAY_SECONDS = 3.0
DEFAULT_IP_OVERLAY_SECONDS = 5.0
DEFAULT_SCREEN_SAVER_IDLE_SECONDS = 300.0
DEFAULT_SCREEN_SAVER_FRAMES_PER_SECOND = 8.0
DEFAULT_UNMUTE_VOLUME_PERCENT = 10
DEFAULT_PLAYBACK_STATE_SAVE_SECONDS = 5.0
DEFAULT_CONTROL_CLICK_MIN_INTERVAL_SECONDS = 0.045
DEFAULT_SLEEP_CONFIRM_SECONDS = 30
# The menu's list is rebuilt when what it is made from changes (the server's list, what is stored on
# the player, where listening stopped, the sort order). This is how long it may go without a rebuild
# anyway, which is also how often unsent listening progress is offered to the syncer.
LIBRARY_RECOMPOSE_SECONDS = 15.0
DEFAULT_RUNTIME_CONFIG_REFRESH_SECONDS = 1.0
DEFAULT_WAKE_INPUT_QUIET_SECONDS = 0.35
VOLUME_STEP_PERCENT = 5
BOOK_LOADING_FRAME = TwoLineFrame("Grabbing that book", "from the shelf...")
MUSIC_LOADING_FRAME = TwoLineFrame("Getting the music", "ready...")
LOADING_FRAMES = (BOOK_LOADING_FRAME, MUSIC_LOADING_FRAME)
SHUTTING_DOWN_FRAME = TwoLineFrame("Shutting down", "Please wait...")
SHUTDOWN_FAILED_FRAME = TwoLineFrame("Could not shut down", "Use the setup page")
BATTERY_SHUTDOWN_FRAME = TwoLineFrame("Battery empty", "Shutting down...")
BLUETOOTH_PAIRING_FRAME = TwoLineFrame("Pair Bluetooth", "Put device in pair mode")
# Longer than the longest search (DEFAULT_PAIR_SCAN_SECONDS and the questions between its rounds): the result replaces it.
BLUETOOTH_SEARCH_OVERLAY_SECONDS = 120.0
BLUETOOTH_POWER_FRAME = TwoLineFrame("Bluetooth", "Updating...")


class PlaybackCommandResult:
    def __init__(
        self,
        session=None,
        client=None,
        error_frame: DisplayFrame | None = None,
        cover_path: str = "",
    ) -> None:
        self.session = session
        self.client = client
        self.error_frame = error_frame
        self.cover_path = cover_path  # the black and white cover for the playing screen, "" when the book has none


class BookLoadResult:
    def __init__(
        self,
        books: list[Book] | None = None,
        error_frame: DisplayFrame | None = None,
        generation: int = 0,
    ) -> None:
        self.books = books
        self.error_frame = error_frame
        self.generation = generation


@dataclass(frozen=True)
class MusicListResult:
    """What is in a list of the Music menu, or what to show instead."""

    target: str
    choices: tuple[MusicChoice, ...] = ()
    error_frame: DisplayFrame | None = None


@dataclass(frozen=True)
class PairedDevicesResult:
    """The paired devices after a lookup, or after one was forgotten (then `frame` says how that went)."""

    devices: tuple[tuple[str, str, bool], ...] = ()  # address, name, connected
    frame: DisplayFrame | None = None
    sound_output_gone: bool = False  # the forgotten device is the one the sound went to


@dataclass
class ListeningSleepTimer:
    listened_seconds: float = 0.0
    session_id: str = ""
    prompt_deadline: float = 0.0
    sleeping: bool = False
    sleep_started_at: float = 0.0

    @property
    def prompt_active(self) -> bool:
        return self.prompt_deadline > 0

    def update(
        self,
        now: float,
        elapsed_seconds: float,
        enabled: bool,
        minutes: int,
        session_id: str,
        is_playing: bool,
    ) -> str:
        if not enabled or not session_id:
            was_active = self.prompt_active or self.sleeping
            self.reset(session_id)
            return "cancel" if was_active else ""

        if session_id != self.session_id:
            self.reset(session_id)

        if self.sleeping:
            return ""

        if self.prompt_active:
            if now >= self.prompt_deadline:
                self.prompt_deadline = 0.0
                self.sleeping = True
                self.sleep_started_at = now
                return "sleep"
            return ""

        if is_playing:
            self.listened_seconds += max(0.0, elapsed_seconds)
        if self.listened_seconds < max(1, minutes) * 60:
            return ""

        self.prompt_deadline = now + DEFAULT_SLEEP_CONFIRM_SECONDS
        return "prompt"

    def countdown_seconds(self, now: float) -> int:
        if not self.prompt_active:
            return 0
        return max(0, math.ceil(self.prompt_deadline - now))

    def confirm(self) -> None:
        self.listened_seconds = 0.0
        self.prompt_deadline = 0.0
        self.sleeping = False
        self.sleep_started_at = 0.0

    def wake(self) -> bool:
        if not self.sleeping:
            return False
        self.confirm()
        return True

    def reset(self, session_id: str = "") -> None:
        self.listened_seconds = 0.0
        self.session_id = session_id
        self.prompt_deadline = 0.0
        self.sleeping = False
        self.sleep_started_at = 0.0


def bluetooth_result_frame(result: BluetoothActionResult) -> DisplayFrame:
    if result.kind == KIND_CONTROLLER:
        if result.success and result.devices:
            return TwoLineFrame("Choose controller", "Scroll and click")
        if result.success and result.device_name:
            return TwoLineFrame("Controller paired", result.device_name)
        return TwoLineFrame("Controller failed", result.message)
    if result.success and result.devices:
        return TwoLineFrame("Choose device", "Scroll and click")
    if result.success and result.connected is False:
        return TwoLineFrame("Bluetooth unpaired", "Internal speaker")
    if result.success and result.device_name:
        return TwoLineFrame("Paired Successfully!", result.device_name)
    if result.success:
        return TwoLineFrame("Bluetooth", "On" if result.enabled else "Off")
    return TwoLineFrame("Bluetooth failed", result.message)


def bluetooth_scanning_frame(now: float) -> TwoLineFrame:
    dots = "." * ((int(now * 2) % 3) + 1)
    return TwoLineFrame("Put your device in pairing mode", f"Searching{dots}")


def bluetooth_pairing_frame(frame: TwoLineFrame, now: float) -> TwoLineFrame:
    dots = "." * ((int(now * 2) % 3) + 1)
    return replace(frame, top=f"Pairing{dots}")


class Shutdown:
    requested = False

    def request(self, _signum: int, _frame: object) -> None:
        self.requested = True


class ControlClickFeedback:
    def __init__(self, min_interval_seconds: float = DEFAULT_CONTROL_CLICK_MIN_INTERVAL_SECONDS) -> None:
        self.min_interval_seconds = min_interval_seconds
        self.last_click_at = 0.0

    def click(self, volume_percent: int, muted: bool) -> None:
        if muted or volume_percent <= 0:
            return
        now = time.monotonic()
        if now - self.last_click_at < self.min_interval_seconds:
            return
        self.last_click_at = now
        play_control_click(volume_percent)


def enable_stack_dump_signal() -> None:
    try:
        faulthandler.register(signal.SIGUSR1, all_threads=True)
        print("Stack dump enabled on SIGUSR1")
    except Exception as error:
        print(f"Stack dump signal could not be enabled: {error}")


def frame_for_wifi_status(status: WifiStatus, lan_ip: str | None = None) -> DisplayFrame:
    if status.connected and status.ssid == SETUP_HOTSPOT_SSID:
        return setup_frame()

    if status.connected:
        return setup_address_frame(lan_ip)

    return setup_frame()


def splash_frame() -> SplashFrame:
    return SplashFrame(BRAND_WORD)


def setup_frame() -> WifiSetupFrame:
    return WifiSetupFrame(SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL)


def setup_address_frame(lan_ip: str | None = None) -> TwoLineFrame:
    ip = lan_ip or get_lan_ip()
    if ip == "IP unavailable":
        return TwoLineFrame("Wi-Fi connected", "Open setup page")
    return TwoLineFrame("Setup address", f"http://{ip}")


def frame_for_boot_state(
    status: WifiStatus,
    home_frame: DisplayFrame | None = None,
    lan_ip: str | None = None,
    startup_waiting: bool = False,
    offline_ready: bool = False,
) -> DisplayFrame:
    if startup_waiting and not status.connected:
        return splash_frame()
    if not status.connected or status.ssid == SETUP_HOTSPOT_SSID:
        # With audio stored on the player there is something to play without a network.
        if offline_ready and home_frame is not None:
            return home_frame
        return setup_frame()
    return home_frame or setup_address_frame(lan_ip)


def load_home_frame(
    config: AppConfig | None = None,
    client_factory=AudiobookshelfClient,
    lan_ip: str | None = None,
) -> DisplayFrame:
    if config is None:
        config = load_config()
    if not config.is_ready:
        return setup_address_frame(lan_ip)

    try:
        return home_frame_for_books(load_library_books(config, client_factory))
    except AudiobookshelfError:
        return TwoLineFrame("Books unavailable", "Check setup")


def load_library_books(
    config: AppConfig | None = None,
    client_factory=AudiobookshelfClient,
) -> list[Book]:
    config = config or load_config()
    if not config.is_ready:
        return []

    client = client_from_config(config, client_factory)
    library_id = client.choose_library_id(config.library_id)
    return sorted_books_for_menu(
        [*client.get_books(library_id), *podcast_books(config.podcasts)],
        config.library_sort_mode,
    )


def sorted_books_for_menu(
    books: list[Book],
    sort_mode: str = LIBRARY_SORT_TITLE,
) -> list[Book]:
    return sorted(books, key=lambda book: book_menu_sort_key(book, sort_mode))


def book_menu_sort_key(
    book: Book,
    sort_mode: str = LIBRARY_SORT_TITLE,
) -> tuple:
    title = book.display_title
    if sort_mode == LIBRARY_SORT_AUTHOR:
        return (
            author_sort_text(book.author) or "\uffff",
            book.author.casefold(),
            natural_key(title_sort_text(title)),
            natural_key(title),
        )
    return (natural_key(title_sort_text(title)), natural_key(title), book.author.casefold(), "")


def book_load_result(
    config: AppConfig,
    client_factory=AudiobookshelfClient,
    lan_ip: str | None = None,
) -> BookLoadResult:
    if not config.is_ready:
        return BookLoadResult(error_frame=setup_address_frame(lan_ip))

    try:
        return BookLoadResult(books=load_library_books(config, client_factory))
    except AudiobookshelfError as error:
        print(f"Book refresh failed: {error}")
        return BookLoadResult(error_frame=TwoLineFrame("Books unavailable", "Check setup"))


def start_book_load_worker(
    config: AppConfig,
    results: queue.SimpleQueue[BookLoadResult],
    client_factory=AudiobookshelfClient,
    generation: int = 0,
    cache_writer: Callable[[AppConfig, list[Book]], None] | None = None,
) -> None:
    def run() -> None:
        try:
            result = book_load_result(config, client_factory)
            result.generation = generation
            if result.books is not None and cache_writer is not None:
                cache_writer(config, result.books)
            results.put(result)
        except Exception:
            print("Book refresh worker failed:")
            traceback.print_exc()
            results.put(BookLoadResult(error_frame=TwoLineFrame("Books unavailable", "Check setup"), generation=generation))

    threading.Thread(target=run, daemon=True).start()


def start_bluetooth_status_worker(
    results: queue.SimpleQueue[BluetoothStatusResult],
    links: frozenset[str] = frozenset(),
    status_loader: Callable[[frozenset[str]], BluetoothStatusResult] = bluetooth_status,
) -> None:
    def run() -> None:
        try:
            results.put(status_loader(links))
        except Exception:
            print("Bluetooth status worker failed:")
            traceback.print_exc()

    threading.Thread(target=run, daemon=True).start()


def paired_devices_result(forget: BluetoothDevice | None = None) -> PairedDevicesResult:
    """Forget one device if asked to, then list what is paired. Slow (bluetoothctl): for a worker thread."""
    from .bluetooth_manage import bluetooth_state, forget_device, list_paired_devices  # only needed in this menu

    frame: DisplayFrame | None = None
    sound_output_gone = False
    if forget is not None:
        speaker = connected_bluetooth_audio_device()
        answer = forget_device(forget.address)
        sound_output_gone = answer["ok"] and speaker is not None and speaker.address.upper() == forget.address.upper()
        frame = TwoLineFrame("Forgotten" if answer["ok"] else "Could not forget", forget.name)
    devices = tuple((row["address"], row["name"], row["connected"]) for row in list_paired_devices())
    if not devices and frame is None and not bluetooth_state()["available"]:
        frame = TwoLineFrame("Bluetooth failed", "It is not answering")
    return PairedDevicesResult(devices, frame, sound_output_gone)


def start_paired_devices_worker(results: queue.SimpleQueue[PairedDevicesResult], forget: BluetoothDevice | None = None) -> None:
    def run() -> None:
        try:
            results.put(paired_devices_result(forget))
        except Exception:
            print("Paired devices worker failed:")
            traceback.print_exc()
            results.put(PairedDevicesResult(frame=TwoLineFrame("Bluetooth failed", "Try again")))

    threading.Thread(target=run, daemon=True).start()


def switch_quiet_hours(password: str, tries: PasswordTries, now: float, clock: datetime | None = None) -> DisplayFrame:
    """Switch quiet hours on or off, whichever they are not, if the password is right. Returns what to show."""
    wait = tries.seconds_to_wait(now)
    if wait > 0:
        minutes = max(1, math.ceil(wait / 60))
        return TwoLineFrame("Too many tries", f"Wait {minutes} minute{'' if minutes == 1 else 's'}")
    config = load_config()
    right = password_matches(password, config.quiet_password)
    tries.note(right, now)
    if not right:
        return TwoLineFrame("Wrong password", "Nothing was changed")
    hours = replace(config.quiet_hours, enabled=not config.quiet_hours.enabled)
    try:
        save_config(replace(config, quiet_hours=hours))
    except OSError as error:
        print(f"Quiet hours could not be saved: {error}")
        return TwoLineFrame("Could not save", "Nothing was changed")
    print(f"Quiet hours switched {'on' if hours.enabled else 'off'} at the player", flush=True)
    if not hours.enabled:
        return TwoLineFrame("Quiet hours off", "Playback is allowed")
    clock = clock or datetime.now()
    status = quiet_status(hours, clock)
    if status.blocked:
        return quiet_frame(status, clock)
    start = next_quiet_start(hours, clock)
    return TwoLineFrame("Quiet hours on", f"Next at {format_moment(start, clock)}" if start else "No days are chosen yet")


def home_frame_for_books(books: list[Book]) -> DisplayFrame:
    if not books:
        return TwoLineFrame("No books", "Check library")
    book = books[0]
    return HomeFrame(
        book.display_title,
        book.author,
        series_position=book.series_position,
        is_podcast=book_is_podcast(book),
    )


def scrolled_home_frame(
    frame: DisplayFrame,
    elapsed_seconds: float,
    delay_seconds: float = DEFAULT_TITLE_SCROLL_DELAY_SECONDS,
    pixels_per_second: float = DEFAULT_TITLE_SCROLL_PX_PER_SECOND,
    loop_pause_seconds: float = DEFAULT_TITLE_SCROLL_LOOP_PAUSE_SECONDS,
) -> DisplayFrame:
    if not isinstance(frame, HomeFrame) or elapsed_seconds < delay_seconds:
        return frame
    active_seconds = elapsed_seconds - delay_seconds
    loop_pause_px = round(loop_pause_seconds * pixels_per_second)
    raw_scroll_px = round(active_seconds * pixels_per_second)
    if loop_pause_px and raw_scroll_px % loop_pause_px == 0:
        scroll_px = raw_scroll_px
    else:
        scroll_px = raw_scroll_px
    return HomeFrame(
        title=frame.title,
        author=frame.author,
        series_position=frame.series_position,
        title_scroll_px=scroll_px,
        title_scrolling=True,
        section_letter=frame.section_letter,
        section_letter_fill=frame.section_letter_fill,
        muted=frame.muted,
        bluetooth_connected=frame.bluetooth_connected,
        is_podcast=frame.is_podcast,
    )


def refresh_home_cache(
    cached_home_frame: DisplayFrame | None,
    next_home_frame: DisplayFrame,
    home_frame_loaded_at: float,
    now: float,
) -> tuple[DisplayFrame, float]:
    if same_home_cache_subject(cached_home_frame, next_home_frame):
        return next_home_frame, home_frame_loaded_at
    return next_home_frame, now


def same_home_cache_subject(frame: DisplayFrame | None, next_frame: DisplayFrame) -> bool:
    if isinstance(frame, HomeFrame) and isinstance(next_frame, HomeFrame):
        return (
            frame.title == next_frame.title
            and frame.author == next_frame.author
            and frame.series_position == next_frame.series_position
            and frame.is_podcast == next_frame.is_podcast
        )
    return frame == next_frame


def volume_frame_for_state(state: VolumeState) -> VolumeFrame:
    return VolumeFrame(state.percent, muted=state.muted or state.percent <= 0)


def frame_with_mute_indicator(frame: DisplayFrame, muted: bool) -> DisplayFrame:
    if not muted or isinstance(frame, VolumeFrame):
        return frame
    if hasattr(frame, "muted"):
        return replace(frame, muted=True)
    return frame


def frame_with_status_indicators(
    frame: DisplayFrame,
    muted: bool,
    bluetooth_connected: bool,
) -> DisplayFrame:
    if hasattr(frame, "bluetooth_connected"):
        frame = replace(frame, bluetooth_connected=bluetooth_connected)
    return frame_with_mute_indicator(frame, muted)


def is_bluetooth_pairing_overlay(frame: DisplayFrame | None) -> bool:
    return isinstance(frame, TwoLineFrame) and frame.top.startswith("Pairing")


def screen_saver_is_active(now: float, last_input_at: float, idle_seconds: float) -> bool:
    return idle_seconds > 0 and now - last_input_at >= idle_seconds


def screen_saver_frame(
    now: float,
    last_input_at: float,
    frames_per_second: float = DEFAULT_SCREEN_SAVER_FRAMES_PER_SECOND,
    mode: str = SCREEN_SAVER_PLAYBOX,
) -> ScreenSaverFrame:
    elapsed = max(0.0, now - last_input_at)
    if mode == SCREEN_SAVER_CLOCK:
        return ScreenSaverFrame(
            frame_index=int(elapsed * frames_per_second),
            mode=mode,
            clock_text=clock_screen_saver_text(),
        )
    return ScreenSaverFrame(frame_index=int(elapsed * frames_per_second), mode=SCREEN_SAVER_PLAYBOX)


def clock_screen_saver_text(now: datetime | None = None) -> str:
    current = now or datetime.now()
    return current.strftime("%I:%M %p").lstrip("0")


def input_activity_seen(
    overlay: DisplayFrame | None,
    menu_changed: bool,
    commands: list[MenuCommand],
    pause_playback: bool,
) -> bool:
    return overlay is not None or menu_changed or bool(commands) or pause_playback


def consume_screen_saver_wake_input(
    events: queue.SimpleQueue[InputEvent],
    screen_saver_visible: bool,
    now: float,
    quiet_until: float,
    quiet_seconds: float = DEFAULT_WAKE_INPUT_QUIET_SECONDS,
) -> tuple[bool, float]:
    if not screen_saver_visible and now >= quiet_until:
        return False, quiet_until

    consumed = False
    while True:
        try:
            events.get_nowait()
            consumed = True
        except queue.Empty:
            break

    if consumed:
        quiet_until = now + quiet_seconds
    return screen_saver_visible and consumed, quiet_until


def drain_input_events(events: queue.SimpleQueue[InputEvent]) -> None:
    while True:
        try:
            events.get_nowait()
        except queue.Empty:
            return


def effective_muted(percent: int, muted: bool) -> bool:
    return muted or percent <= 0


def set_amp_shutdown(amp_shutdown, muted: bool, volume_percent: int) -> bool:
    shutdown = effective_muted(volume_percent, muted)
    if amp_shutdown is not None:
        amp_shutdown.set_shutdown(shutdown)
    return shutdown


def restored_audible_volume_state(mixer_controls: tuple[str, ...]) -> VolumeState:
    steps = max(1, DEFAULT_UNMUTE_VOLUME_PERCENT // VOLUME_STEP_PERCENT)
    try:
        state = change_volume(steps, controls=mixer_controls)
    except AudioError:
        return VolumeState(percent=DEFAULT_UNMUTE_VOLUME_PERCENT, muted=False)
    if effective_muted(state.percent, state.muted):
        return VolumeState(percent=DEFAULT_UNMUTE_VOLUME_PERCENT, muted=False)
    return state


def software_volume_state_for_event(
    event: InputEvent,
    fallback_percent: int,
    fallback_muted: bool,
    max_percent: int = 100,
) -> VolumeState:
    if event.name == "volume":
        return VolumeState(
            percent=min(step_volume(fallback_percent, event.steps), max_percent),
            muted=False,
        )

    if event.name == "volume_click":
        if effective_muted(fallback_percent, fallback_muted):
            return VolumeState(
                percent=fallback_percent if fallback_percent > 0 else DEFAULT_UNMUTE_VOLUME_PERCENT,
                muted=False,
            )
        return VolumeState(percent=fallback_percent, muted=True)

    return VolumeState(percent=fallback_percent, muted=fallback_muted)


def unmute_for_audible_playback_commands(
    commands: list[MenuCommand],
    fallback_percent: int,
    fallback_muted: bool,
    mixer_controls: tuple[str, ...] = DEFAULT_MIXER_CONTROLS,
    software_volume_only: bool = False,
    max_percent: int = 100,
) -> tuple[list[MenuCommand], int, bool, bool, bool]:
    if not effective_muted(fallback_percent, fallback_muted):
        return commands, fallback_percent, fallback_muted, False, False

    audible_command_types = {CommandType.PLAY_BOOK, CommandType.TOGGLE_PLAYBACK}
    if not any(command.type in audible_command_types for command in commands):
        return commands, fallback_percent, fallback_muted, False, False

    if software_volume_only:
        state = VolumeState(
            percent=fallback_percent if fallback_percent > 0 else DEFAULT_UNMUTE_VOLUME_PERCENT,
            muted=False,
        )
    else:
        state = restored_audible_volume_state(mixer_controls)

    resume_from_muted_play = any(command.type == CommandType.TOGGLE_PLAYBACK for command in commands)
    filtered_commands = [command for command in commands if command.type != CommandType.TOGGLE_PLAYBACK]
    return filtered_commands, min(state.percent, max_percent), state.muted, True, resume_from_muted_play


def run_playback_action(action, label: str) -> None:
    def run() -> None:
        try:
            action()
        except Exception:
            print(f"Playback {label} failed:")
            traceback.print_exc()

    threading.Thread(target=run, daemon=True).start()


def quiet_frame(status: QuietStatus, now: datetime | None = None) -> TwoLineFrame:
    if status.until is None:
        return TwoLineFrame("Quiet time", "Playback is turned off")
    return TwoLineFrame("Quiet time", f"Play again at {format_moment(status.until, now or datetime.now())}")


def enforce_quiet_hours(
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
    reported_attempts: int,
    now: datetime | None = None,
) -> tuple[DisplayFrame | None, int]:
    """Pause playback that is running during quiet hours.

    Returns the "Quiet time" frame to show when playback was just paused, or when a start or resume
    was refused since `reported_attempts`, plus the refusal count to carry into the next call.
    """
    status = playback.quiet_status()
    stopped = False
    if status.blocked and playback.is_playing:
        pause_and_publish_playback(playback, menu, volume_percent, muted)
        stopped = True
    refused = playback.quiet_blocked_attempts != reported_attempts
    frame = quiet_frame(status, now) if status.blocked and (stopped or refused) else None
    return frame, playback.quiet_blocked_attempts


def save_playback_state(playback: GStreamerPlayback) -> bool:
    if playback.session is None or playback.session.library_item_id.startswith("nfc:"):
        return False
    save_last_playback(
        playback.session.library_item_id,
        playback.session.title,
        playback.current_time,
    )
    return True


def poll_playback_safely(playback: GStreamerPlayback) -> DisplayFrame | None:
    try:
        playback.poll()
    except PlaybackError as error:
        print(f"Playback poll failed: {error}")
        return TwoLineFrame("Playback stopped", "Check audio")
    return None


def web_status_for_playback(
    playback: GStreamerPlayback,
    volume_percent: int,
    muted: bool,
) -> WebPlayerStatus:
    if playback.session is None:
        return WebPlayerStatus(volume_percent=volume_percent, muted=muted or volume_percent <= 0)
    return WebPlayerStatus(
        title=playback.session.title,
        author=playback.session.author,
        current_time=playback.current_time,
        duration=playback.session.duration,
        is_playing=playback.is_playing,
        volume_percent=volume_percent,
        muted=muted or volume_percent <= 0,
    )


STATUS_PUBLISHER = StatusPublisher()


def publish_web_player_status(
    playback: GStreamerPlayback,
    volume_percent: int,
    muted: bool,
    force: bool = False,
) -> None:
    """Share the playback state with the setup page. The screen refresh calls this several times a
    second and the position only needs saving once a second; whatever follows a button press passes
    force=True so the page sees it at once."""
    STATUS_PUBLISHER.publish(web_status_for_playback(playback, volume_percent, muted), force=force)


def pause_and_publish_playback(
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
) -> None:
    if playback.is_playing:
        playback.pause(sync=True)
    playback.is_playing = False
    menu.update_playback(playback.current_time, False)
    publish_web_player_status(playback, volume_percent, muted, force=True)


def shutdown_frame(reason: str) -> TwoLineFrame:
    if reason == "battery-low":
        return LOW_BATTERY_OFF_FRAME
    return BATTERY_SHUTDOWN_FRAME if reason == "battery" else SHUTTING_DOWN_FRAME


def battery_low_frame(status: BatteryStatus) -> TwoLineFrame:
    if status.percent is None:
        return TwoLineFrame("Battery low", "Please charge soon")
    return TwoLineFrame("Battery low", f"{status.percent}% - please charge")


def status_icons_for(battery: BatteryStatus | None, offline: bool = False) -> StatusIcons:
    # A battery that only has a low-battery signal has nothing to show until it is low.
    show_battery = battery is not None and (battery.percent is not None or battery.low or battery.plugged_in)
    return StatusIcons(
        battery_visible=show_battery,
        battery_percent=battery.percent if battery is not None else None,
        offline=offline,
        plugged_in=battery is not None and battery.plugged_in,
    )


def begin_shutdown(
    controller: ShutdownController,
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
    reason: str,
    now: float,
) -> bool:
    """Pause playback, remember where it was, and start the shutdown sequence.

    Returns False when a shutdown is already under way.
    """
    if not controller.begin(reason, now):
        return False
    print(f"Shutdown started ({reason}): pausing playback and showing the shutdown screen", flush=True)
    pause_and_publish_playback(playback, menu, volume_percent, muted)
    save_playback_state(playback)
    return True


def take_input_events(events: queue.SimpleQueue[InputEvent]) -> list[InputEvent]:
    taken: list[InputEvent] = []
    while True:
        try:
            taken.append(events.get_nowait())
        except queue.Empty:
            return taken


def begin_tv_session(
    command: MenuCommand,
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
    create: Callable[[TvItem], object] | None = None,
    config: AppConfig | None = None,
):
    """Start the game or video the user chose on the TV menu.

    Returns (session, frame). The session is None when it could not start; then the frame says why. Quiet hours
    refuse it like they refuse playback. Audiobook playback is paused first, because the TV takes over the player.
    """
    status = playback.quiet_status()
    if status.blocked:
        return None, quiet_frame(status)
    if config is not None:
        if command.tv_kind == "game" and not config.games_enabled:
            return None, TwoLineFrame("Can't start", "Games are turned off")
        if command.tv_kind == "video" and not config.video_enabled:
            return None, TwoLineFrame("Can't start", "Video is turned off")
    from .tv_session import TvStartError, create_session  # only needed when TV mode is used

    item = TvItem(command.tv_kind, command.tv_system, command.tv_title, command.tv_path)
    try:
        session = (create or create_session)(item)
        session.start()
    except TvStartError as error:
        return None, TwoLineFrame("Can't start", str(error))
    except Exception as error:
        print(f"TV mode could not start {item.title!r}: {error}")
        return None, TwoLineFrame("Can't start", "See the log")
    free_the_pi_for_tv(playback, menu, volume_percent, muted)
    tv_activity.publish(item.kind, item.title)  # the setup page reads this: it stays up but refuses heavy jobs meanwhile
    return session, TwoLineFrame("Starting", item.title)


def tv_kinds_turned_off(config: AppConfig) -> set[str]:
    """Which of "game" and "video" a parent has switched off on the setup page."""
    return {kind for kind, enabled in (("game", config.games_enabled), ("video", config.video_enabled)) if not enabled}


def free_the_pi_for_tv(
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
    pause_services: Callable[[], object] | None = None,
) -> None:
    """Close what a game or video does not need, so the emulator or player gets the memory and the processor.

    The audiobook is remembered and its sound pipeline is torn down (not just paused), and the setup page with its
    port 80 proxy is stopped until TV mode ends. The NFC reader keeps running on purpose: a card sits in the case's
    slot, and a reader that was switched off would see it as a new tap the moment the game ended.
    """
    if playback.session is not None:
        save_playback_state(playback)
    pause_and_publish_playback(playback, menu, volume_percent, muted)
    try:
        playback.stop()
    except Exception as error:
        print(f"Audiobook playback could not be released for TV mode: {error}")
    gc.collect()
    (pause_services or background_services.pause_in_background)()


def tv_command_for_card(card: NfcCard) -> tuple[MenuCommand | None, DisplayFrame | None]:
    """The command that starts the game or video a card names, or the frame that says it is gone."""
    item = item_for_target(card.action, card.target)
    if item is None:
        return None, TwoLineFrame("Can't start", "Game file missing" if card.action == ACTION_GAME else "Video file missing")
    return (
        MenuCommand(CommandType.START_TV, tv_kind=item.kind, tv_system=item.system, tv_title=item.title, tv_path=item.path),
        None,
    )


def stop_tv_session(session) -> None:
    if session is None:
        return
    try:
        session.stop()
    except Exception:
        print("TV session could not be stopped cleanly:")
        traceback.print_exc()
    finally:
        tv_activity.clear()


def handle_web_player_commands(
    playback: GStreamerPlayback,
    menu: ApplianceMenu,
    volume_percent: int,
    muted: bool,
    on_shutdown: Callable[[str], None] | None = None,
    max_percent: int = 100,
) -> tuple[int, bool, bool, bool]:
    changed = False
    refresh_library = False
    for command in consume_web_player_commands():
        if command.action == "shutdown":
            if on_shutdown is not None:
                on_shutdown("web")
            continue

        if command.action == tv_activity.STOP_COMMAND:
            continue  # a stop for a game or video that has already ended: nothing to do

        if command.action == "refresh_library":
            if playback.is_playing:
                playback.pause(sync=True)
            playback.stop()
            clear_last_playback()
            menu.set_books([])
            menu.reset_to_library()
            changed = True
            refresh_library = True
            continue

        if command.action == "resort_library":
            selected_book_id = menu.books[menu.book_index].id if menu.books else ""
            sort_mode = load_config().library_sort_mode
            menu.set_library_sort_mode(sort_mode)
            menu.set_books(sorted_books_for_menu(menu.books, sort_mode))
            if selected_book_id:
                menu.book_index = next(
                    (index for index, book in enumerate(menu.books) if book.id == selected_book_id),
                    menu.book_index,
                )
            changed = True
            continue

        if command.action == "pause":
            if playback.is_playing:
                playback.pause(sync=True)
                menu.update_playback(playback.current_time, playback.is_playing)
                changed = True
            continue

        if command.action == "play":
            if playback.session is not None and not playback.is_playing:
                if volume_percent <= 0:
                    volume_percent = min(DEFAULT_UNMUTE_VOLUME_PERCENT, max_percent)
                muted = False
                playback.resume(sync=False, percent=volume_percent, muted=muted)
                menu.update_playback(playback.current_time, playback.is_playing)
                changed = True
            continue

        if command.action == "volume" and command.value is not None:
            was_effectively_muted = effective_muted(volume_percent, muted)
            volume_percent = min(max(command.value, 0), max_percent)
            muted = volume_percent <= 0
            playback.set_volume_state(volume_percent, muted)
            if volume_percent <= 0 and playback.is_playing:
                playback.pause(sync=False)
                menu.update_playback(playback.current_time, playback.is_playing)
            elif was_effectively_muted and volume_percent > 0:
                muted = False
                playback.set_volume_state(volume_percent, muted)
            changed = True
    return volume_percent, muted, changed, refresh_library


def run_display_service(
    display: TextDisplay,
    refresh_seconds: float = DEFAULT_REFRESH_SECONDS,
    status_refresh_seconds: float = DEFAULT_STATUS_REFRESH_SECONDS,
    splash_seconds: float = DEFAULT_SPLASH_SECONDS,
    startup_network_grace_seconds: float = DEFAULT_STARTUP_NETWORK_GRACE_SECONDS,
    home_refresh_seconds: float = DEFAULT_HOME_REFRESH_SECONDS,
    nav_input_enabled: bool = True,
    nav_pins: Ky040Pins = Ky040Pins(clk=5, dt=6, sw=13, reversed=True),
    volume_input_enabled: bool = True,
    volume_pins: Ky040Pins = Ky040Pins(clk=12, dt=16, sw=26, reversed=True),
    mixer_controls: tuple[str, ...] = DEFAULT_MIXER_CONTROLS,
    screen_saver_idle_seconds: float = DEFAULT_SCREEN_SAVER_IDLE_SECONDS,
    screen_saver_frames_per_second: float = DEFAULT_SCREEN_SAVER_FRAMES_PER_SECOND,
    amp_shutdown_pin: int | None = None,
    software_volume_only: bool = True,
    connected_status_refresh_seconds: float = DEFAULT_CONNECTED_STATUS_REFRESH_SECONDS,
) -> None:
    enable_stack_dump_signal()
    shutdown = Shutdown()
    signal.signal(signal.SIGTERM, shutdown.request)
    signal.signal(signal.SIGINT, shutdown.request)
    playback = GStreamerPlayback()
    spoken_navigation = SpokenNavigationFeedback(playback.set_spoken_navigation_ducked)
    amp_shutdown: AmpShutdownPin | None = None
    nfc_reader: NfcReader | None = None
    battery_watcher = BatteryWatcher()
    power_board = PowerBoard()
    stall_watch: StallWatch | None = None
    service_started_at = time.monotonic()

    try:
        display.show(splash_frame())
        sleep_until_shutdown(shutdown, splash_seconds)

        events: queue.SimpleQueue[InputEvent] = queue.SimpleQueue()
        nav_input: NavigationRotaryInput | None = None
        if nav_input_enabled:
            try:
                nav_input = NavigationRotaryInput(events, nav=nav_pins)
                print(
                    "Navigation rotary enabled on "
                    f"CLK GPIO{nav_pins.clk}, DT GPIO{nav_pins.dt}, SW GPIO{nav_pins.sw}, "
                    f"reversed={nav_pins.reversed}"
                )
            except Exception as error:
                print(f"Navigation rotary could not start: {error}")

        volume_input: VolumeRotaryInput | None = None
        if volume_input_enabled:
            try:
                volume_input = VolumeRotaryInput(events, volume=volume_pins)
                print(
                    "Volume rotary enabled on "
                    f"CLK GPIO{volume_pins.clk}, DT GPIO{volume_pins.dt}, SW GPIO{volume_pins.sw}"
                )
            except Exception as error:
                print(f"Volume rotary could not start: {error}")

        software_volume = 50
        software_muted = False
        control_click_feedback = ControlClickFeedback()
        if software_volume_only:
            print("Software-only volume control enabled")
        if amp_shutdown_pin is not None:
            try:
                amp_shutdown = AmpShutdownPin(amp_shutdown_pin)
                set_amp_shutdown(amp_shutdown, muted=False, volume_percent=software_volume)
                print(f"MAX98357 amp shutdown enabled on GPIO{amp_shutdown_pin}")
            except Exception as error:
                amp_shutdown = None
                print(f"MAX98357 amp shutdown could not start: {error}")

        startup_config = load_config()
        runtime_config = startup_config
        playback.quiet_guard.update(startup_config.quiet_hours)
        # What the server last listed. The menu shows this plus whatever is stored on the player.
        remote_books = load_cached_books(startup_config)
        menu = ApplianceMenu(
            sorted_books_for_menu(remote_books, startup_config.library_sort_mode),
            library_sort_mode=startup_config.library_sort_mode,
        )
        offline_catalog = OfflineCatalog()
        progress_syncer = ProgressSyncer(LOCAL_PROGRESS, progress_sync_client)
        library_dirty = True
        last_library_compose = 0.0
        last_library_inputs: tuple | None = None
        previous_wifi_ready: bool | None = None
        offline_icon = False
        menu.set_bluetooth_enabled(False)
        menu.set_bluetooth_connected(False)
        menu.set_tv_enabled(startup_config.games_enabled, startup_config.video_enabled)
        menu.set_music_enabled(music_library.music_available(startup_config.navidrome_ready))
        menu.set_startup_resume(load_player_state())
        books_error_frame: DisplayFrame | None = None
        cached_home_frame: DisplayFrame | None = None
        cached_status: WifiStatus | None = None
        home_frame_loaded_at = 0.0
        last_home_load = 0.0
        book_refresh_started = False
        book_load_in_progress = False
        book_load_generation = 0
        last_status_load = 0.0
        overlay_frame: DisplayFrame | None = None
        overlay_until = 0.0
        playback_loading = False
        loading_frame = BOOK_LOADING_FRAME  # what is shown while playback_loading
        bluetooth_enabled = False
        bluetooth_connected = False
        bluetooth_pairing_in_progress = False
        playback_results: queue.SimpleQueue[PlaybackCommandResult] = queue.SimpleQueue()
        music_results: queue.SimpleQueue[MusicListResult] = queue.SimpleQueue()
        nfc_uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        quiet_blocked = False
        reported_quiet_attempts = 0
        shutdown_ctl = ShutdownController()
        battery_watcher.configure(startup_config.battery_settings)
        power_board.configure(startup_config.battery_settings.mode == BATTERY_MODE_WITTY)
        battery_announce_frame: DisplayFrame | None = None
        low_battery_timer = LowBatteryIdleTimer()
        last_battery_publish = -READ_INTERVAL_SECONDS
        book_load_results: queue.SimpleQueue[BookLoadResult] = queue.SimpleQueue()
        bluetooth_results: queue.SimpleQueue[BluetoothActionResult] = queue.SimpleQueue()
        bluetooth_status_results: queue.SimpleQueue[BluetoothStatusResult] = queue.SimpleQueue()
        bluetooth_links = BluetoothLinks()
        bluetooth_lead = LeadKeeper()
        bluetooth_known = False  # whether the first answer is in: what is connected at the start is not news
        paired_devices_results: queue.SimpleQueue[PairedDevicesResult] = queue.SimpleQueue()
        password_tries = PasswordTries()
        menu.set_quiet_hours(startup_config.quiet_hours.enabled, bool(startup_config.quiet_password))
        last_input_at = last_used_at = time.monotonic()
        battery_warned_at = 0.0
        last_loop_at = last_input_at
        loop_timer = LoopTimer()
        last_runtime_config_load = last_input_at
        sleep_timer = ListeningSleepTimer()
        screen_saver_visible = False
        wake_input_quiet_until = 0.0
        paused_for_mute = False
        last_playback_volume_state: tuple[int, bool] | None = None
        last_playback_state_save = 0.0
        boot_chime_played = False
        tv_session = None
        tv_last_frame: DisplayFrame | None = None
        tv_card_requests: list[NfcCard] = []
        play_now_watcher = PlayNowWatcher(clock=time.time)
        background_services.resume_background_services()  # a crash in the middle of a game must not leave the setup page off
        tv_activity.clear()  # nor a leftover "a video is playing" that would make the page refuse uploads for good
        stall_watch = StallWatch()  # writes every thread's stack to the log when this loop stops for 10 s
        stall_watch.start()
        while not shutdown.requested:
            stall_watch.beat()
            try:
                now = time.monotonic()
                full_loop_elapsed = max(0.0, now - last_loop_at)
                loop_elapsed = min(full_loop_elapsed, 1.0)
                last_loop_at = now
                loop_timer.record(full_loop_elapsed, now)
                board_wants_off = power_board.poll(now)
                if board_wants_off:
                    begin_shutdown(shutdown_ctl, playback, menu, software_volume, software_muted, board_wants_off, now)
                if shutdown_ctl.active:
                    if tv_session is not None:
                        stop_tv_session(tv_session)
                        tv_session = None
                        background_services.resume_in_background()
                    drain_input_events(events)
                    spoken_navigation.cancel()
                    screen_saver_visible = False
                    if shutdown_ctl.gave_up(now) and system_is_shutting_down():
                        shutdown_ctl.mark_requested(now)  # on its way down, only slowly: keep waiting
                    if shutdown_ctl.gave_up(now):
                        print("Shutdown request was not carried out")
                        if shutdown_ctl.reason == "battery":
                            battery_watcher.rearm()  # still empty: try again rather than wait for it to recover
                        shutdown_ctl.reset()
                        overlay_frame = SHUTDOWN_FAILED_FRAME
                        overlay_until = now + DEFAULT_IP_OVERLAY_SECONDS
                    else:
                        display.show(shutdown_frame(shutdown_ctl.reason))
                        if shutdown_ctl.ready_to_request(now) and not power_board.holds_power_off:
                            try:
                                request_poweroff(shutdown_ctl.reason)
                                print(f"Asked systemd to power off ({shutdown_ctl.reason})", flush=True)
                            except OSError as error:
                                print(f"Shutdown request could not be written: {error}")
                            shutdown_ctl.mark_requested(now)
                        sleep_until_shutdown(shutdown, refresh_seconds)
                        continue
                if now - last_runtime_config_load >= DEFAULT_RUNTIME_CONFIG_REFRESH_SECONDS:
                    runtime_config = load_config()
                    last_runtime_config_load = now
                    menu.set_tv_enabled(runtime_config.games_enabled, runtime_config.video_enabled)
                    menu.set_music_enabled(music_library.music_available(runtime_config.navidrome_ready))
                    playback.quiet_guard.update(runtime_config.quiet_hours)
                    menu.set_quiet_hours(runtime_config.quiet_hours.enabled, bool(runtime_config.quiet_password))
                    battery_watcher.configure(runtime_config.battery_settings)
                    power_board.configure(runtime_config.battery_settings.mode == BATTERY_MODE_WITTY)
                quiet_blocked = playback.quiet_status().blocked
                battery_update = battery_watcher.poll(now)
                max_volume = volume_limit(runtime_config.max_volume_percent, battery_update.status)
                software_volume = min(software_volume, max_volume)
                display.set_status(status_icons_for(battery_update.status, offline=offline_icon))
                if now - last_battery_publish >= READ_INTERVAL_SECONDS:
                    last_battery_publish = now
                    try:
                        publish_battery_status(battery_update.status)
                    except OSError as error:
                        print(f"Battery status could not be published: {error}")
                if battery_update.announce_low and battery_update.status is not None:
                    battery_announce_frame = battery_low_frame(battery_update.status)
                if battery_update.shutdown:
                    begin_shutdown(shutdown_ctl, playback, menu, software_volume, software_muted, "battery", now)
                if last_input_at != battery_warned_at:
                    last_used_at = last_input_at  # the warning wakes the screen, but nobody touched the player
                if low_battery_timer.poll(
                    battery_update.status is not None and battery_update.status.low,
                    playback.is_playing or playback_loading or tv_session is not None,
                    last_used_at,
                    now,
                ):
                    begin_shutdown(shutdown_ctl, playback, menu, software_volume, software_muted, "battery-low", now)
                if volume_input is not None and volume_input.power_off_requested.is_set():
                    volume_input.power_off_requested.clear()
                    begin_shutdown(shutdown_ctl, playback, menu, software_volume, software_muted, "knob", now)
                if tv_session is not None:
                    # A game or video is on the TV: the session owns the knobs and the display until it ends.
                    last_input_at = now
                    while not nfc_uids.empty():
                        nfc_uids.get_nowait()  # a card tapped meanwhile must not start a book afterwards
                    stop_asked_from_web = False
                    for web_command in consume_web_player_commands():
                        if web_command.action == "shutdown":
                            begin_shutdown(shutdown_ctl, playback, menu, software_volume, software_muted, "web", now)
                        elif web_command.action == tv_activity.STOP_COMMAND:
                            stop_asked_from_web = True
                    play_now_watcher.poll()  # "Play now" while a game runs is dropped, like a card tapped meanwhile
                    tv_events = take_input_events(events)
                    ended_frame: DisplayFrame | None = None
                    if shutdown_ctl.active or battery_update.shutdown:
                        stop_tv_session(tv_session)
                        tv_session = None
                    elif stop_asked_from_web:
                        stop_tv_session(tv_session)
                        tv_session = None
                        ended_frame = TwoLineFrame("Stopped", "From the setup page")
                    elif quiet_blocked:
                        stop_tv_session(tv_session)
                        tv_session = None
                        ended_frame = quiet_frame(playback.quiet_status())
                    elif tv_session.kind in tv_kinds_turned_off(runtime_config):
                        turned_off_kind = tv_session.kind
                        stop_tv_session(tv_session)
                        tv_session = None
                        ended_frame = TwoLineFrame(
                            "Turned off", "Games are turned off" if turned_off_kind == "game" else "Video is turned off"
                        )
                    else:
                        try:
                            tv_step = tv_session.step(now, tv_events)
                        except Exception:
                            print("TV session failed:")
                            traceback.print_exc()
                            stop_tv_session(tv_session)
                            tv_session = None
                            ended_frame = TwoLineFrame("TV stopped", "See the log")
                        else:
                            if tv_step.finished:
                                if tv_step.notice or getattr(tv_step.frame, "bottom", "") == "See the log":
                                    ended_frame = tv_step.frame  # say why (never started, TV unplugged), then go home
                                stop_tv_session(tv_session)
                                tv_session = None
                            elif tv_step.frame != tv_last_frame:
                                tv_last_frame = tv_step.frame
                                display.show(frame_with_status_indicators(tv_step.frame, False, bluetooth_connected))
                    if tv_session is None:
                        tv_last_frame = None
                        background_services.resume_in_background()
                        menu.reset_to_library()
                        cached_home_frame = None
                        home_frame_loaded_at = now
                        library_dirty = True
                        overlay_frame = ended_frame
                        overlay_until = now + 4.0 if ended_frame is not None else 0.0
                        drain_input_events(events)
                    sleep_until_shutdown(shutdown, TV_STEP_SECONDS)
                    continue
                woke_screen_saver, wake_input_quiet_until = consume_screen_saver_wake_input(
                    events,
                    screen_saver_visible,
                    now,
                    wake_input_quiet_until,
                )
                suppress_wake_input = woke_screen_saver or now < wake_input_quiet_until
                if woke_screen_saver:
                    screen_saver_visible = False
                    last_input_at = now
                    if sleep_timer.wake():
                        menu.dismiss_sleep_confirmation()
                if suppress_wake_input:
                    overlay = None
                    menu_changed = False
                    commands = []
                    pause_playback = False
                    resume_playback = False
                else:
                    (
                        overlay,
                        software_volume,
                        software_muted,
                        menu_changed,
                        commands,
                        pause_playback,
                        resume_playback,
                    ) = handle_oled_input_events(
                        events,
                        menu,
                        mixer_controls=mixer_controls,
                        fallback_percent=software_volume,
                        fallback_muted=software_muted,
                        software_volume_only=software_volume_only,
                        bluetooth_enabled=bluetooth_enabled,
                        bluetooth_connected=bluetooth_connected,
                        max_volume_percent=max_volume,
                        control_click_feedback=(
                            lambda: control_click_feedback.click(software_volume, software_muted)
                            if load_config().control_click_enabled and not quiet_blocked
                            else None
                        ),
                        spoken_navigation_feedback=(
                            lambda selection: spoken_navigation.request(
                                selection.text,
                                delay_seconds=selection.delay_seconds,
                                volume_percent=software_volume,
                                muted=software_muted,
                            )
                            if runtime_config.spoken_navigation_enabled and not quiet_blocked
                            else None
                        ),
                        spoken_navigation_cancel=(
                            spoken_navigation.cancel
                            if runtime_config.spoken_navigation_enabled
                            else None
                        ),
                    )
                commands, software_volume, software_muted, unmuted_for_play, resume_from_muted_play = (
                    unmute_for_audible_playback_commands(
                        commands,
                        software_volume,
                        software_muted,
                        mixer_controls=mixer_controls,
                        software_volume_only=software_volume_only,
                        max_percent=max_volume,
                    )
                )
                if unmuted_for_play:
                    resume_playback = resume_playback or resume_from_muted_play
                    menu_changed = True
                while True:
                    try:
                        playback_result = playback_results.get_nowait()
                    except queue.Empty:
                        break
                    playback_loading = False
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                    if playback_result.error_frame is not None:
                        overlay = playback_result.error_frame
                    elif playback_result.session is not None:
                        menu.set_session(
                            playback_result.session,
                            is_playing=playback.is_playing,
                            cover_path=playback_result.cover_path,
                        )
                        if save_playback_state(playback):
                            last_playback_state_save = now
                while True:
                    try:
                        music_result = music_results.get_nowait()
                    except queue.Empty:
                        break
                    if menu.show_music(music_result.target, music_result.choices):
                        overlay = music_result.error_frame or overlay
                        menu_changed = True
                while True:
                    try:
                        book_result = book_load_results.get_nowait()
                    except queue.Empty:
                        break
                    if book_result.generation != book_load_generation:
                        continue
                    book_load_in_progress = False
                    cached_home_frame = None
                    home_frame_loaded_at = now
                    if book_result.books is not None:
                        remote_books = book_result.books
                        library_dirty = True
                        books_error_frame = (
                            None
                            if book_result.books
                            else TwoLineFrame("No books", "Check library")
                        )
                    elif book_result.error_frame is not None and not menu.books:
                        books_error_frame = book_result.error_frame
                if bluetooth_links.changed(now):
                    start_bluetooth_status_worker(bluetooth_status_results, bluetooth_links.current)
                if bluetooth_connected and playback.is_playing:
                    bluetooth_lead.look(now)
                while not bluetooth_pairing_in_progress:  # pairing at the player says itself how it went
                    try:
                        status_result = bluetooth_status_results.get_nowait()
                    except queue.Empty:
                        break
                    if status_result.links != bluetooth_links.current:
                        continue  # something connected or disconnected since: that has its own worker
                    was_connected = bluetooth_connected
                    if bluetooth_known and (status_result.enabled, status_result.connected) == (bluetooth_enabled, was_connected):
                        # Nothing new for the menu (a controller, or headphones that were paired at the player).
                        if was_connected and not playback.audio_output_device:
                            playback.set_bluetooth_output_enabled(True)
                            run_playback_action(playback.refresh_audio_output, "Bluetooth audio output refresh")
                        continue
                    bluetooth_enabled = status_result.enabled
                    bluetooth_connected = status_result.connected
                    menu.set_bluetooth_enabled(bluetooth_enabled)
                    menu.set_bluetooth_connected(bluetooth_connected)
                    if bluetooth_connected:
                        print(f"Bluetooth sound output connected: {status_result.name}")
                        playback.set_bluetooth_output_enabled(True)
                        run_playback_action(playback.refresh_audio_output, "Bluetooth audio output refresh")
                    elif was_connected:
                        print("Bluetooth sound output disconnected")
                        try:
                            playback.lose_bluetooth_output()
                        except PlaybackError as error:
                            print(f"Could not go back to the speaker: {error}")
                    menu_changed = True
                    if bluetooth_known and bluetooth_connected:
                        overlay = TwoLineFrame("Bluetooth connected", status_result.name)
                    elif was_connected:
                        overlay = TwoLineFrame("Bluetooth disconnected", "Sound is on the speaker")
                    bluetooth_known = True
                while True:
                    try:
                        bluetooth_result = bluetooth_results.get_nowait()
                    except queue.Empty:
                        break
                    if bluetooth_result.kind == KIND_CONTROLLER:
                        # A game controller is not a speaker: pairing it must not change where the sound goes.
                        if bluetooth_result.enabled is not None:
                            bluetooth_enabled = bluetooth_result.enabled
                            menu.set_bluetooth_enabled(bluetooth_enabled)
                        menu_changed = True
                        bluetooth_pairing_in_progress = False
                        if bluetooth_result.devices:
                            menu.set_bluetooth_devices(
                                [(device.address, device.name) for device in bluetooth_result.devices]
                            )
                            overlay = None
                        else:
                            if bluetooth_result.success:
                                menu.return_to_tv_menu()
                            overlay = bluetooth_result_frame(bluetooth_result)
                        continue
                    bluetooth_enabled = bluetooth_result.enabled if bluetooth_result.enabled is not None else bluetooth_enabled
                    if bluetooth_result.connected is not None:
                        bluetooth_connected = bluetooth_result.connected
                    elif bluetooth_result.enabled is False:
                        bluetooth_connected = False
                    menu.set_bluetooth_enabled(bluetooth_enabled)
                    menu.set_bluetooth_connected(bluetooth_connected)
                    playback.set_bluetooth_output_enabled(bluetooth_connected)
                    menu_changed = True
                    bluetooth_pairing_in_progress = False
                    if bluetooth_result.devices:
                        menu.set_bluetooth_devices(
                            [(device.address, device.name) for device in bluetooth_result.devices]
                        )
                        overlay = None
                    else:
                        if (
                            bluetooth_result.success
                            and bluetooth_result.device_name
                            and bluetooth_result.connected is not False
                        ):
                            bluetooth_connected = True
                            menu.set_bluetooth_connected(True)
                            menu.close_menu()
                        overlay = bluetooth_result_frame(bluetooth_result)
                    if bluetooth_result.success:
                        run_playback_action(playback.refresh_audio_output, "Bluetooth audio output refresh")
                while True:
                    try:
                        paired_result = paired_devices_results.get_nowait()
                    except queue.Empty:
                        break
                    menu.set_paired_devices(list(paired_result.devices))
                    overlay = paired_result.frame or overlay
                    menu_changed = True
                    if paired_result.sound_output_gone:
                        bluetooth_connected = False
                        menu.set_bluetooth_connected(False)
                        playback.set_bluetooth_output_enabled(False)
                        run_playback_action(playback.refresh_audio_output, "Bluetooth audio output refresh")
                playback_volume_state = (software_volume, software_muted)
                if playback_volume_state != last_playback_volume_state and not resume_playback:
                    if unmuted_for_play:
                        playback.set_volume_state(software_volume, software_muted)
                    else:
                        run_playback_action(
                            lambda percent=software_volume, muted=software_muted: playback.set_volume_state(
                                percent, muted
                            ),
                            "volume update",
                        )
                    last_playback_volume_state = playback_volume_state
                try:
                    set_amp_shutdown(amp_shutdown, software_muted, software_volume)
                except Exception as error:
                    amp_shutdown = None
                    print(f"MAX98357 amp shutdown control failed: {error}")
                input_activity = input_activity_seen(
                    overlay,
                    menu_changed,
                    commands,
                    pause_playback or resume_playback,
                )
                if input_activity:
                    last_input_at = now
                    note_nfc_activity = getattr(nfc_reader, "note_activity", None)
                    if note_nfc_activity is not None:
                        note_nfc_activity()  # the card reader polls at the quicker rate while the player is being used
                    menu.note_input_activity()
                    if sleep_timer.wake():
                        menu.dismiss_sleep_confirmation()
                        menu_changed = True
                menu.tick_section_letter(loop_elapsed)
                if pause_playback and not resume_playback:
                    paused_for_mute = paused_for_mute or playback.is_playing
                    playback.is_playing = False
                    run_playback_action(lambda: playback.pause(sync=False), "mute pause")
                    menu.update_playback(playback.current_time, playback.is_playing)
                    publish_web_player_status(playback, software_volume, software_muted, force=True)
                    menu_changed = True
                elif resume_playback:
                    if paused_for_mute and not playback.is_playing:
                        run_playback_action(
                            lambda percent=software_volume, muted=software_muted: playback.resume(
                                sync=False,
                                percent=percent,
                                muted=muted,
                            ),
                            "mute resume",
                        )
                        last_playback_volume_state = playback_volume_state
                        menu.update_playback(playback.current_time, True)
                        publish_web_player_status(playback, software_volume, software_muted, force=True)
                        menu_changed = True
                    elif unmuted_for_play:
                        playback.set_volume_state(software_volume, software_muted)
                        last_playback_volume_state = playback_volume_state
                    paused_for_mute = False
                elif unmuted_for_play:
                    paused_for_mute = False
                if menu_changed:
                    overlay_frame = None
                    cached_home_frame = None
                    home_frame_loaded_at = now
                for command in commands:
                    if command.type == CommandType.LOAD_PAIRED_DEVICES:
                        start_paired_devices_worker(paired_devices_results)
                        menu_changed = True
                        continue
                    if command.type == CommandType.FORGET_BLUETOOTH_DEVICE:
                        start_paired_devices_worker(
                            paired_devices_results,
                            forget=BluetoothDevice(command.bluetooth_device_address, command.bluetooth_device_name),
                        )
                        menu_changed = True
                        continue
                    if command.type == CommandType.SWITCH_QUIET_HOURS:
                        overlay = switch_quiet_hours(command.password, password_tries, now)
                        runtime_config = load_config()  # in force at once, not at the next look at the settings
                        playback.quiet_guard.update(runtime_config.quiet_hours)
                        menu.set_quiet_hours(runtime_config.quiet_hours.enabled, bool(runtime_config.quiet_password))
                        menu_changed = True
                        continue
                    if command.type == CommandType.REFRESH_TV_CATALOG:
                        menu.set_tv_catalog(scan_catalog())
                        menu_changed = True
                        continue
                    if command.type == CommandType.START_TV:
                        if tv_session is None:
                            spoken_navigation.cancel()
                            tv_session, tv_start_frame = begin_tv_session(
                                command, playback, menu, software_volume, software_muted, config=runtime_config
                            )
                            tv_last_frame = None
                            if tv_start_frame is not None:
                                overlay = tv_start_frame
                        menu_changed = True
                        continue
                    if command.type == CommandType.LOAD_MUSIC:
                        start_music_list_worker(command.music_target, music_results)
                        menu_changed = True
                        continue
                    if command.type == CommandType.CONFIRM_STILL_LISTENING:
                        sleep_timer.confirm()
                    command_overlay = handle_menu_command(command, menu, playback, playback_results, bluetooth_results)
                    if command.type in (
                        CommandType.PAUSE_PLAYBACK,
                        CommandType.TOGGLE_PLAYBACK,
                        CommandType.SEEK_CHAPTER,
                        CommandType.HOME,
                        CommandType.CONFIRM_STILL_LISTENING,
                    ):
                        publish_web_player_status(playback, software_volume, software_muted, force=True)
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                    if command.type == CommandType.PAIR_BLUETOOTH_DEVICE:
                        bluetooth_pairing_in_progress = True
                    if command_overlay is not None:
                        overlay = command_overlay
                    if command_overlay in LOADING_FRAMES:
                        playback_loading = True
                        loading_frame = command_overlay
                web_volume, web_muted, web_changed, web_refresh_library = handle_web_player_commands(
                    playback,
                    menu,
                    software_volume,
                    software_muted,
                    on_shutdown=lambda reason: begin_shutdown(
                        shutdown_ctl, playback, menu, software_volume, software_muted, reason, now
                    ),
                    max_percent=max_volume,
                )
                if web_changed:
                    software_volume = web_volume
                    software_muted = web_muted
                    last_playback_volume_state = (software_volume, software_muted)
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                    if playback.is_playing and (sleep_timer.prompt_active or sleep_timer.sleeping):
                        sleep_timer.confirm()
                        menu.dismiss_sleep_confirmation()
                        last_input_at = now
                if web_refresh_library:
                    remote_books = []
                    library_dirty = True
                    book_load_generation += 1
                    book_refresh_started = False
                    book_load_in_progress = False
                    books_error_frame = None
                    last_home_load = 0.0
                    playback_loading = False
                if runtime_config.nfc_enabled and nfc_reader is None:
                    nfc_reader = NfcReader(nfc_uids)
                    nfc_reader.start()
                elif not runtime_config.nfc_enabled and nfc_reader is not None:
                    nfc_reader.close()
                    nfc_reader = None
                nfc_overlay, nfc_started_load = handle_nfc_scans(
                    nfc_uids, playback, playback_results, playback_loading, on_tv_card=tv_card_requests.append
                )
                play_now = play_now_watcher.poll()
                if play_now is not None:
                    # The setup page's "Play now" button goes the way a card tap does, from here on: the same
                    # worker, loading screen, TV hand-over, quiet-hours and games/video checks.
                    play_now_overlay, play_now_started_load = handle_play_now(
                        play_now,
                        playback,
                        playback_results,
                        playback_loading or nfc_started_load,
                        on_tv_card=tv_card_requests.append,
                    )
                    if play_now_overlay is not None:
                        nfc_overlay = play_now_overlay
                    nfc_started_load = nfc_started_load or play_now_started_load
                if nfc_overlay is not None:
                    overlay = nfc_overlay
                    last_input_at = now
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                if nfc_started_load:
                    playback_loading = True
                    loading_frame = nfc_overlay or BOOK_LOADING_FRAME
                if tv_card_requests:
                    requested_card = tv_card_requests[-1]
                    tv_card_requests.clear()
                    card_command, card_frame = tv_command_for_card(requested_card)
                    if card_command is None:
                        overlay = card_frame
                    elif tv_session is None:
                        spoken_navigation.cancel()
                        tv_session, card_start_frame = begin_tv_session(
                            card_command, playback, menu, software_volume, software_muted, config=runtime_config
                        )
                        tv_last_frame = None
                        if card_start_frame is not None:
                            overlay = card_start_frame
                    last_input_at = now
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                quiet_overlay, reported_quiet_attempts = enforce_quiet_hours(
                    playback,
                    menu,
                    software_volume,
                    software_muted,
                    reported_quiet_attempts,
                )
                if quiet_overlay is not None:
                    overlay = quiet_overlay
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                if battery_announce_frame is not None:
                    overlay = battery_announce_frame
                    battery_announce_frame = None
                    last_input_at = battery_warned_at = now
                    menu_changed = True
                    cached_home_frame = None
                    home_frame_loaded_at = now
                if runtime_config.spoken_navigation_enabled and not quiet_blocked:
                    speech_output_device = playback.audio_output_device
                    if (
                        bluetooth_connected
                        and not speech_output_device
                        and spoken_navigation.ready_to_start
                    ):
                        speech_output_device = preferred_bluetooth_alsa_device()
                    spoken_navigation.poll(speech_output_device)
                else:
                    spoken_navigation.cancel()
                if overlay is not None:
                    overlay_frame = overlay
                    overlay_seconds = (
                        BLUETOOTH_SEARCH_OVERLAY_SECONDS
                        if overlay == BLUETOOTH_PAIRING_FRAME
                        else 60.0
                        if overlay in LOADING_FRAMES
                        or is_bluetooth_pairing_overlay(overlay)
                        else DEFAULT_IP_OVERLAY_SECONDS
                        if isinstance(overlay, TwoLineFrame)
                        else DEFAULT_VOLUME_OVERLAY_SECONDS
                    )
                    overlay_until = now + overlay_seconds
                if playback_loading and (overlay_frame is None or overlay_frame in LOADING_FRAMES):
                    # Held up for as long as the load runs: a book that is still being downloaded takes minutes, and
                    # letting this 60 seconds run out showed the screen underneath for a moment before it came back.
                    overlay_frame = loading_frame
                    overlay_until = now + 60.0

                session_id = ""
                if playback.session is not None:
                    session_id = playback.session.id or playback.session.library_item_id
                sleep_event = sleep_timer.update(
                    now=now,
                    elapsed_seconds=full_loop_elapsed,
                    enabled=runtime_config.sleep_timer_enabled,
                    minutes=runtime_config.sleep_timer_minutes,
                    session_id=session_id,
                    is_playing=playback.is_playing,
                )
                if sleep_event == "prompt":
                    pause_and_publish_playback(
                        playback,
                        menu,
                        software_volume,
                        software_muted,
                    )
                    menu.show_sleep_confirmation(sleep_timer.countdown_seconds(now))
                    overlay_frame = None
                    overlay_until = 0.0
                    last_input_at = now
                    menu_changed = True
                elif sleep_event == "sleep":
                    pause_and_publish_playback(
                        playback,
                        menu,
                        software_volume,
                        software_muted,
                    )
                    menu.dismiss_sleep_confirmation()
                    menu_changed = True
                elif sleep_event == "cancel":
                    menu.dismiss_sleep_confirmation()
                    if playback.session is not None and not playback.is_playing:
                        playback.resume(sync=False)
                        menu.update_playback(playback.current_time, playback.is_playing)
                    menu_changed = True
                if sleep_timer.prompt_active:
                    menu.update_sleep_confirmation(sleep_timer.countdown_seconds(now))

                status_interval = (
                    connected_status_refresh_seconds
                    if cached_status is not None
                    and cached_status.connected
                    and cached_status.ssid != SETUP_HOTSPOT_SSID
                    else status_refresh_seconds
                )
                if cached_status is None or now - last_status_load >= status_interval:
                    cached_status = wifi_status()
                    last_status_load = now
                status = cached_status
                startup_waiting = now - service_started_at < startup_network_grace_seconds

                if overlay_frame is not None and now < overlay_until:
                    if bluetooth_pairing_in_progress and is_bluetooth_pairing_overlay(overlay_frame):
                        overlay_until = now + 60.0
                    visible_overlay = (
                        bluetooth_scanning_frame(now)
                        if overlay_frame == BLUETOOTH_PAIRING_FRAME
                        else bluetooth_pairing_frame(overlay_frame, now)
                        if bluetooth_pairing_in_progress and is_bluetooth_pairing_overlay(overlay_frame)
                        else overlay_frame
                    )
                    screen_saver_visible = False
                    display.show(
                        frame_with_status_indicators(
                            visible_overlay,
                            software_muted or software_volume <= 0,
                            bluetooth_connected,
                        )
                    )
                    sleep_until_shutdown(shutdown, refresh_seconds)
                    continue
                overlay_frame = None

                wifi_ready = status.connected and status.ssid != SETUP_HOTSPOT_SSID
                if wifi_ready != previous_wifi_ready:
                    previous_wifi_ready = wifi_ready
                    library_dirty = True
                offline_catalog.refresh(now)
                # Rebuilding the list (and sorting it) is real work for a slow CPU, so only do it when
                # something it is made from has changed, or after a while in case something was missed.
                library_inputs = (
                    offline_catalog.version,
                    LOCAL_PROGRESS.signature(),
                    runtime_config.library_sort_mode,
                )
                if library_inputs != last_library_inputs or now - last_library_compose >= LIBRARY_RECOMPOSE_SECONDS:
                    library_dirty = True
                if library_dirty:
                    library_dirty = False
                    last_library_compose = now
                    last_library_inputs = library_inputs
                    local_progress = LOCAL_PROGRESS.load()
                    # Listening done while the server could not be reached goes up once it can.
                    progress_syncer.maybe_sync(now, wifi_ready and runtime_config.is_ready, local_progress)
                    composed = sorted_books_for_menu(
                        compose_library(
                            remote_books,
                            wifi_ready,
                            offline_catalog.local_items,
                            offline_catalog.downloads,
                            local_progress,
                            cached_books_fetched_at(),
                        ),
                        runtime_config.library_sort_mode,
                    )
                    if replace_menu_books(menu, composed):
                        cached_home_frame = None
                        home_frame_loaded_at = now
                # Stored audio can be played with no network, so the player stays usable then.
                # With music and no books that goes for everything but the (empty) list of books, which gives way to how
                # to set up the Wi-Fi.
                offline_ready = not wifi_ready and (
                    bool(menu.books) or playback.session is not None or (menu.music_enabled and menu.screen != Screen.LIBRARY)
                )
                offline_icon = offline_ready
                if wifi_ready or offline_ready:
                    if playback.session is not None and not playback_loading:
                        playback_error_frame = poll_playback_safely(playback)
                        if playback_error_frame is not None:
                            overlay_frame = playback_error_frame
                            overlay_until = now + DEFAULT_IP_OVERLAY_SECONDS
                            menu_changed = True
                            cached_home_frame = None
                            home_frame_loaded_at = now
                            screen_saver_visible = False
                            display.show(
                                frame_with_status_indicators(
                                    overlay_frame,
                                    software_muted or software_volume <= 0,
                                    bluetooth_connected,
                                )
                            )
                            sleep_until_shutdown(shutdown, refresh_seconds)
                            continue
                        menu.update_playback(playback.current_time, playback.is_playing)
                        if now - last_playback_state_save >= DEFAULT_PLAYBACK_STATE_SAVE_SECONDS:
                            if save_playback_state(playback):
                                last_playback_state_save = now
                        menu.update_title_scroll(
                            loop_elapsed,
                            delay_seconds=DEFAULT_TITLE_SCROLL_DELAY_SECONDS,
                            pixels_per_second=DEFAULT_TITLE_SCROLL_PX_PER_SECOND,
                        )
                        if menu.tick_home_return_timeout(loop_elapsed):
                            cached_home_frame = None
                            home_frame_loaded_at = now
                    if not wifi_ready:
                        book_refresh_started = False
                    if (
                        wifi_ready
                        and not book_load_in_progress
                        and (not book_refresh_started or now - last_home_load >= home_refresh_seconds)
                    ):
                        last_home_load = now
                        book_refresh_started = True
                        config = load_config()
                        if not config.is_ready:
                            books_error_frame = setup_address_frame()
                        else:
                            book_load_in_progress = True
                            menu.set_library_sort_mode(config.library_sort_mode)
                            start_book_load_worker(
                                config,
                                book_load_results,
                                generation=book_load_generation,
                                cache_writer=save_library,
                            )

                    no_books = bool(books_error_frame) and not menu.books and menu.screen == Screen.LIBRARY
                    next_home_frame = books_error_frame if no_books else menu.render()
                    cached_home_frame, home_frame_loaded_at = refresh_home_cache(
                        cached_home_frame,
                        next_home_frame,
                        home_frame_loaded_at,
                        now,
                    )
                    home_frame = scrolled_home_frame(cached_home_frame, now - home_frame_loaded_at)
                    frame = frame_for_boot_state(
                        status,
                        home_frame,
                        startup_waiting=startup_waiting,
                        offline_ready=offline_ready,
                    )
                else:
                    books_error_frame = None
                    book_refresh_started = False
                    cached_home_frame = None
                    frame = frame_for_boot_state(status, startup_waiting=startup_waiting)
                if not boot_chime_played and not isinstance(frame, SplashFrame):
                    boot_chime_played = True
                    if not quiet_blocked:
                        play_boot_chime()
                normal_screen_saver_active = screen_saver_is_active(
                    now,
                    last_input_at,
                    screen_saver_idle_seconds,
                ) and not sleep_timer.prompt_active
                screen_saver_active = sleep_timer.sleeping or normal_screen_saver_active
                if screen_saver_active:
                    screen_saver_mode = runtime_config.screen_saver_mode
                    screen_saver_started_at = (
                        sleep_timer.sleep_started_at
                        if sleep_timer.sleeping
                        else last_input_at
                    )
                    frame = screen_saver_frame(
                        now,
                        screen_saver_started_at,
                        screen_saver_frames_per_second,
                        mode=screen_saver_mode,
                    )
                screen_saver_visible = screen_saver_active
                publish_web_player_status(playback, software_volume, software_muted)
                display.show(
                    frame_with_status_indicators(
                        frame,
                        software_muted or software_volume <= 0,
                        bluetooth_connected,
                    )
                )
                sleep_until_shutdown(shutdown, refresh_seconds)
            except Exception:
                print("Display service loop error:")
                traceback.print_exc()
                try:
                    screen_saver_visible = False
                    display.show(TwoLineFrame("Display error", "See log"))
                except Exception:
                    print("The error frame could not be displayed:")
                traceback.print_exc()
                sleep_until_shutdown(shutdown, 5.0)
    finally:
        if stall_watch is not None:
            stall_watch.stop()
        if tv_session is not None:
            stop_tv_session(tv_session)
            background_services.resume_background_services()
        battery_watcher.close()
        power_board.close()
        if nfc_reader is not None:
            nfc_reader.close()
        spoken_navigation.close()
        if amp_shutdown is not None:
            amp_shutdown.close()
        playback.stop()
        display.close()


def handle_input_events(
    events: queue.SimpleQueue[InputEvent],
    mixer_controls: tuple[str, ...] = DEFAULT_MIXER_CONTROLS,
) -> tuple[DisplayFrame | None, int, bool]:
    return handle_input_events_with_fallback(events, mixer_controls=mixer_controls)


def handle_oled_input_events(
    events: queue.SimpleQueue[InputEvent],
    menu: ApplianceMenu,
    mixer_controls: tuple[str, ...] = DEFAULT_MIXER_CONTROLS,
    fallback_percent: int = 50,
    fallback_muted: bool = False,
    software_volume_only: bool = False,
    bluetooth_enabled: bool = True,
    bluetooth_connected: bool = False,
    control_click_feedback: Callable[[], None] | None = None,
    spoken_navigation_feedback: Callable[[SpokenSelection], None] | None = None,
    spoken_navigation_cancel: Callable[[], None] | None = None,
    max_volume_percent: int = 100,
) -> tuple[DisplayFrame | None, int, bool, bool, list[MenuCommand], bool, bool]:
    frame: DisplayFrame | None = None
    menu_changed = False
    commands = []
    pause_playback = False
    resume_playback = False
    while True:
        try:
            event = events.get_nowait()
        except queue.Empty:
            return frame, fallback_percent, fallback_muted, menu_changed, commands, pause_playback, resume_playback

        if event.name == "nav":
            if event.steps and control_click_feedback is not None:
                control_click_feedback()
            previous_selection = menu.spoken_selection()
            menu.rotate_nav(event.steps)
            speak_changed_selection(menu, previous_selection, spoken_navigation_feedback)
            menu_changed = True
            continue

        if event.name == "nav_click":
            if control_click_feedback is not None:
                control_click_feedback()
            print("Navigation click received")
            if spoken_navigation_cancel is not None:
                spoken_navigation_cancel()
            previous_selection = menu.spoken_selection()
            commands.extend(menu.click_nav())
            speak_changed_selection(menu, previous_selection, spoken_navigation_feedback)
            menu_changed = True
            continue

        if event.name == "nav_hold":
            print("Navigation hold received")
            if spoken_navigation_cancel is not None:
                spoken_navigation_cancel()
            previous_selection = menu.spoken_selection()
            commands.extend(
                menu.hold_nav(
                    bluetooth_enabled=bluetooth_enabled,
                    bluetooth_connected=bluetooth_connected,
                )
            )
            speak_changed_selection(menu, previous_selection, spoken_navigation_feedback)
            menu_changed = True
            continue

        was_effectively_muted = effective_muted(fallback_percent, fallback_muted)
        if software_volume_only and event.name in {"volume", "volume_click"}:
            state = software_volume_state_for_event(event, fallback_percent, fallback_muted, max_volume_percent)
            fallback_percent = state.percent
            fallback_muted = state.muted
            frame = volume_frame_for_state(state)
            pause_playback = pause_playback or (not was_effectively_muted and frame.is_muted)
            resume_playback = resume_playback or (was_effectively_muted and not frame.is_muted)
            continue

        try:
            if event.name == "volume":
                state = change_volume(event.steps, controls=mixer_controls)
                state = replace(state, percent=min(state.percent, max_volume_percent))
                fallback_percent = state.percent
                fallback_muted = state.muted
                frame = volume_frame_for_state(state)
                pause_playback = pause_playback or (not was_effectively_muted and frame.is_muted)
                resume_playback = resume_playback or (was_effectively_muted and not frame.is_muted)
            elif event.name == "volume_click":
                state = toggle_mute(controls=mixer_controls)
                if was_effectively_muted and effective_muted(state.percent, state.muted):
                    state = restored_audible_volume_state(mixer_controls)
                state = replace(state, percent=min(state.percent, max_volume_percent))
                fallback_percent = state.percent
                fallback_muted = state.muted
                frame = volume_frame_for_state(state)
                pause_playback = pause_playback or (not was_effectively_muted and frame.is_muted)
                resume_playback = resume_playback or (was_effectively_muted and not frame.is_muted)
            elif event.name == "show_ip":
                frame = setup_address_frame()
        except AudioError as error:
            print(f"Volume control failed: {error}")
            if event.name == "volume":
                fallback_percent = min(step_volume(fallback_percent, event.steps), max_volume_percent)
                fallback_muted = False
                frame = VolumeFrame(fallback_percent, muted=fallback_percent <= 0)
                pause_playback = pause_playback or (not was_effectively_muted and frame.is_muted)
                resume_playback = resume_playback or (was_effectively_muted and not frame.is_muted)
            elif event.name == "volume_click":
                if was_effectively_muted and fallback_percent <= 0:
                    fallback_percent = min(DEFAULT_UNMUTE_VOLUME_PERCENT, max_volume_percent)
                    fallback_muted = False
                else:
                    fallback_muted = not fallback_muted
                frame = VolumeFrame(fallback_percent, muted=fallback_muted or fallback_percent <= 0)
                pause_playback = pause_playback or (not was_effectively_muted and frame.is_muted)
                resume_playback = resume_playback or (was_effectively_muted and not frame.is_muted)
            elif event.name == "show_ip":
                frame = setup_address_frame()


def speak_changed_selection(
    menu: ApplianceMenu,
    previous_selection: SpokenSelection | None,
    feedback: Callable[[SpokenSelection], None] | None,
) -> None:
    if feedback is None:
        return
    selection = menu.spoken_selection()
    if selection is not None and selection != previous_selection:
        feedback(selection)


def handle_menu_command(
    command: MenuCommand,
    menu: ApplianceMenu,
    playback: GStreamerPlayback,
    playback_results: queue.SimpleQueue[PlaybackCommandResult] | None = None,
    bluetooth_results: queue.SimpleQueue[BluetoothActionResult] | None = None,
) -> DisplayFrame | None:
    if command.type == CommandType.PLAY_BOOK:
        if should_return_to_active_session(command, playback):
            menu.set_session(playback.session, is_playing=playback.is_playing)
            menu.update_playback(playback.current_time, playback.is_playing)
            return None

        if playback_results is not None:
            start_play_book_worker(command, playback, playback_results)
            return MUSIC_LOADING_FRAME if is_music_id(command.book_id) else BOOK_LOADING_FRAME

        try:
            result = play_book_command_result(command, playback)
            if result.error_frame is not None:
                return result.error_frame
            session = result.session
            if session is None:
                return TwoLineFrame("Could not play", "Check setup")
            menu.set_session(session, is_playing=True)
            return None
        except (AudiobookshelfError, PlaybackError) as error:
            print(f"Playback failed: {error}")
            return TwoLineFrame("Could not play", "Check setup")

    if command.type == CommandType.PAUSE_PLAYBACK:
        if playback.is_playing:
            playback.pause(sync=True)
            menu.update_playback(playback.current_time, playback.is_playing)
        return None

    if command.type == CommandType.TOGGLE_PLAYBACK:
        playback.toggle()
        menu.update_playback(playback.current_time, playback.is_playing)
        return None

    if command.type == CommandType.SEEK_CHAPTER:
        playback.seek_global(command.seek_time)
        if not playback.is_playing:
            playback.resume(sync=False)
        menu.update_playback(playback.current_time, playback.is_playing)
        return None

    if command.type == CommandType.CONFIRM_STILL_LISTENING:
        if playback.session is not None and not playback.is_playing:
            playback.resume(sync=False)
        menu.update_playback(playback.current_time, playback.is_playing)
        return None

    if command.type == CommandType.HOME:
        return None

    if command.type == CommandType.CLEAR_LAST_PLAYBACK:
        clear_last_playback()
        return None

    if command.type == CommandType.SET_BLUETOOTH_ENABLED:
        menu.set_bluetooth_enabled(command.bluetooth_enabled)
        if bluetooth_results is not None:
            start_bluetooth_power_worker(command.bluetooth_enabled, bluetooth_results)
            return BLUETOOTH_POWER_FRAME
        result = set_bluetooth_power(command.bluetooth_enabled)
        menu.set_bluetooth_enabled(result.enabled if result.enabled is not None else command.bluetooth_enabled)
        if result.success:
            playback.refresh_audio_output()
        return bluetooth_result_frame(result)

    if command.type == CommandType.START_BLUETOOTH_SCAN:
        kind = command.bluetooth_kind or KIND_AUDIO
        if bluetooth_results is not None:
            start_bluetooth_scan_worker(bluetooth_results, kind)
            return BLUETOOTH_PAIRING_FRAME
        result = scan_bluetooth_devices(kind=kind)
        menu.set_bluetooth_enabled(result.enabled if result.enabled is not None else True)
        if result.devices:
            menu.set_bluetooth_devices([(device.address, device.name) for device in result.devices])
            return None
        return bluetooth_result_frame(result)

    if command.type == CommandType.PAIR_BLUETOOTH_DEVICE:
        device = BluetoothDevice(command.bluetooth_device_address, command.bluetooth_device_name)
        kind = command.bluetooth_kind or KIND_AUDIO
        if bluetooth_results is not None:
            start_bluetooth_pairing_worker(device, bluetooth_results, kind)
            return TwoLineFrame("Pairing", command.bluetooth_device_name)
        result = pair_bluetooth_device(device, kind=kind)
        menu.set_bluetooth_enabled(result.enabled if result.enabled is not None else True)
        if result.success and kind == KIND_AUDIO:
            playback.refresh_audio_output()
        return bluetooth_result_frame(result)

    if command.type == CommandType.UNPAIR_BLUETOOTH_DEVICE:
        if bluetooth_results is not None:
            start_bluetooth_unpair_worker(bluetooth_results)
            return TwoLineFrame("Unpairing", "Bluetooth device")
        result = unpair_connected_bluetooth_audio_device()
        if result.connected is not None:
            menu.set_bluetooth_connected(result.connected)
        if result.success:
            playback.refresh_audio_output()
        return bluetooth_result_frame(result)

    return None


def safe_playback_result(start: Callable[[], PlaybackCommandResult]) -> PlaybackCommandResult:
    """Run a playback start on a worker thread. Whatever goes wrong, a result must come back, or
    the player would sit on "Grabbing that book" forever."""
    try:
        result = start()
    except Exception:
        print("Playback worker failed:")
        traceback.print_exc()
        return PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Something went wrong"))
    if result.session is not None:
        # The audio is already playing; the cover is made here, on the worker, so the screen gets it together with the
        # chapter and a slow server or a big picture never holds up the knobs.
        result.cover_path = cover_art.prepare_cover_safely(result.session, result.client)
    return result


def start_play_book_worker(
    command: MenuCommand,
    playback: GStreamerPlayback,
    playback_results: queue.SimpleQueue[PlaybackCommandResult],
) -> None:
    def run() -> None:
        playback_results.put(safe_playback_result(lambda: play_book_command_result(command, playback)))

    threading.Thread(target=run, daemon=True).start()


def start_bluetooth_power_worker(
    enabled: bool,
    bluetooth_results: queue.SimpleQueue[BluetoothActionResult],
) -> None:
    def run() -> None:
        try:
            bluetooth_results.put(set_bluetooth_power(enabled))
        except Exception:
            print("Bluetooth power worker failed:")
            traceback.print_exc()
            bluetooth_results.put(BluetoothActionResult(False, "Bluetooth error", enabled=None))

    threading.Thread(target=run, daemon=True).start()


def start_bluetooth_pairing_worker(
    device: BluetoothDevice,
    bluetooth_results: queue.SimpleQueue[BluetoothActionResult],
    kind: str = KIND_AUDIO,
) -> None:
    def run() -> None:
        try:
            bluetooth_results.put(pair_bluetooth_device(device, kind=kind))
        except Exception:
            print("Bluetooth pairing worker failed:")
            traceback.print_exc()
            bluetooth_results.put(BluetoothActionResult(False, "Pairing error", enabled=True, kind=kind))

    threading.Thread(target=run, daemon=True).start()


def start_bluetooth_unpair_worker(
    bluetooth_results: queue.SimpleQueue[BluetoothActionResult],
) -> None:
    def run() -> None:
        try:
            bluetooth_results.put(unpair_connected_bluetooth_audio_device())
        except Exception:
            print("Bluetooth unpair worker failed:")
            traceback.print_exc()
            bluetooth_results.put(BluetoothActionResult(False, "Unpairing error", enabled=True, connected=True))

    threading.Thread(target=run, daemon=True).start()


def start_bluetooth_scan_worker(
    bluetooth_results: queue.SimpleQueue[BluetoothActionResult],
    kind: str = KIND_AUDIO,
) -> None:
    def run() -> None:
        try:
            bluetooth_results.put(scan_bluetooth_devices(kind=kind))
        except Exception:
            print("Bluetooth scan worker failed:")
            traceback.print_exc()
            bluetooth_results.put(BluetoothActionResult(False, "Scan error", enabled=True, kind=kind))

    threading.Thread(target=run, daemon=True).start()


def play_book_command_result(command: MenuCommand, playback: GStreamerPlayback) -> PlaybackCommandResult:
    quiet = playback.quiet_status()
    if quiet.blocked:
        return PlaybackCommandResult(error_frame=quiet_frame(quiet))
    if is_music_id(command.book_id):
        return start_music(command.book_id, 0.0 if command.start_over else command.resume_time, playback)
    try:
        config = load_config()
        podcast = podcast_by_book_id(command.book_id, config.podcasts)
        if podcast is not None:
            session = latest_podcast_session(
                podcast,
                resume_time=command.resume_time,
                start_over=command.start_over,
            )
            client = PodcastProgressClient()
            playback.start(session, client)
            return PlaybackCommandResult(session=session, client=client)

        start_time = 0.0 if command.start_over else command.resume_time
        if is_local_item_id(command.book_id):
            return start_stored_session(library_session(command.book_id), start_time, playback)

        stored = cached_download_session(command.book_id)
        if stored is not None:
            stored.id = command.book_id
            remote = client_from_config(config, AudiobookshelfClient) if config.is_ready else None
            return start_stored_session(stored, start_time, playback, remote)

        if not config.is_ready:
            return PlaybackCommandResult(error_frame=setup_address_frame())
        client = client_from_config(config, AudiobookshelfClient)
        session = client.start_playback(
            command.book_id,
            start_over=command.start_over,
            resume_time=command.resume_time,
        )
        playback.start(session, client)
        return PlaybackCommandResult(session=session, client=client)
    except PlaybackBlockedError as error:
        return PlaybackCommandResult(error_frame=quiet_frame(error.status))
    except LocalMediaError as error:
        print(f"Playback failed: {error}")
        return PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Audio file missing"))
    except AudiobookshelfError as error:
        print(f"Playback failed: {error}")
        if is_connection_error(error):
            return PlaybackCommandResult(error_frame=NOT_DOWNLOADED_FRAME)
        return PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Check setup"))
    except (PlaybackError, PodcastError) as error:
        print(f"Playback failed: {error}")
        return PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Check setup"))


NFC_UNKNOWN_CARD_FRAME = TwoLineFrame("Unknown card", "Add it in setup")
NOT_DOWNLOADED_FRAME = TwoLineFrame("Can't reach the server", "Not stored on this player")
LOCAL_PROGRESS = LocalProgressStore()


def progress_sync_client() -> AudiobookshelfClient:
    config = load_config()
    if not config.is_ready:
        raise AudiobookshelfError("Audiobookshelf is not set up.")
    return client_from_config(config, AudiobookshelfClient)


def is_connection_error(error: Exception) -> bool:
    message = str(error)
    return message.startswith(("Could not reach Audiobookshelf", "Audiobookshelf request timed out"))


def start_stored_session(session, start_time: float, playback: GStreamerPlayback, remote=None) -> PlaybackCommandResult:
    """Play audio that is stored on the player, remembering the place locally and mirroring it to
    Audiobookshelf (`remote`) whenever the server can be reached."""
    session.current_time = max(0.0, start_time)
    client = LocalProgressClient(LOCAL_PROGRESS, remote)
    playback.start(session, client)
    return PlaybackCommandResult(session=session, client=client)


def start_music(item_id: str, start_time: float, playback: GStreamerPlayback, session_id: str = "") -> PlaybackCommandResult:
    """Play an album or playlist. Where it was stopped is kept only for "Continue" at the next start, not per album."""
    try:
        session = music_library.music_session(item_id)
        session.id = session_id or item_id
        session.current_time = start_time if 0 < start_time < session.duration else 0.0
        client = PodcastProgressClient()
        playback.start(session, client)
        return PlaybackCommandResult(session=session, client=client)
    except PlaybackBlockedError as error:
        return PlaybackCommandResult(error_frame=quiet_frame(error.status))
    except (MediaServerError, PlaybackError) as error:
        print(f"Music playback failed: {error}")
        return PlaybackCommandResult(error_frame=music_error_frame(error))


def music_error_frame(error: Exception) -> DisplayFrame:
    if isinstance(error, ServerUnreachable):
        return NOT_DOWNLOADED_FRAME
    if isinstance(error, NotThere):
        return TwoLineFrame("Could not play", "The server no longer has it")
    return TwoLineFrame("Could not play", "Check Music on the setup page")


def music_list_result(target: str) -> MusicListResult:
    try:
        choices = music_library.menu_choices(target)
    except ServerUnreachable as error:
        print(f"The Music menu could not be filled: {error}")
        return MusicListResult(target, error_frame=TwoLineFrame("Can't reach the server", "No music on this player"))
    except Exception as error:  # whatever it is, the menu must stop waiting
        print(f"The Music menu could not be filled: {type(error).__name__}: {error}")
        return MusicListResult(target, error_frame=TwoLineFrame("No music", "Check Music on the setup page"))
    if not choices:
        return MusicListResult(target, error_frame=TwoLineFrame("Nothing here yet", "Add music to Navidrome"))
    return MusicListResult(target, choices)


def start_music_list_worker(target: str, results: queue.SimpleQueue[MusicListResult]) -> None:
    threading.Thread(target=lambda: results.put(music_list_result(target)), daemon=True).start()


def handle_nfc_scans(
    uids: queue.SimpleQueue[str],
    playback: GStreamerPlayback,
    playback_results: queue.SimpleQueue[PlaybackCommandResult],
    playback_loading: bool,
    on_tv_card: Callable[[NfcCard], None] | None = None,
) -> tuple[DisplayFrame | None, bool]:
    """Act on the newest scanned card. Returns (overlay to show, whether a playback load started).

    A card for a game or video is not played here: it is handed to `on_tv_card`, because starting it takes over the
    knobs and the display, which only the service loop can do.
    """
    uid = ""
    while True:
        try:
            uid = uids.get_nowait()
        except queue.Empty:
            break
    if not uid:
        return None, False
    return start_card_request(
        lambda: card_for_uid(uid), playback, playback_results, playback_loading, on_tv_card, NFC_UNKNOWN_CARD_FRAME
    )


def start_card_request(
    find_card: Callable[[], NfcCard | None],
    playback: GStreamerPlayback,
    playback_results: queue.SimpleQueue[PlaybackCommandResult],
    playback_loading: bool,
    on_tv_card: Callable[[NfcCard], None] | None,
    unknown_frame: DisplayFrame | None,
) -> tuple[DisplayFrame | None, bool]:
    """What happens when something asks for a card's item to start: a tap of the card, or the setup page's "Play now".

    Returns (overlay to show, whether a playback load started). Nothing starts while another load is running, or
    in quiet hours (checked before the card is looked up, so a refused tap costs no file read). `find_card` runs only
    after those checks. Audio is loaded on a worker thread; a game or video goes to `on_tv_card`.
    """
    if playback_loading:
        return None, False
    quiet = playback.quiet_status()
    if quiet.blocked:
        return quiet_frame(quiet), False
    card = find_card()
    if card is None:
        return unknown_frame, False
    if card.action in TV_CARD_ACTIONS:
        if on_tv_card is None:
            return TwoLineFrame("Can't start", "TV mode is not on"), False
        on_tv_card(card)
        return None, False
    if playback.session is not None and playback.is_playing and playback.session.id.endswith(f":{card.uid}"):
        return None, False
    threading.Thread(
        target=lambda: playback_results.put(safe_playback_result(lambda: play_card_result(card, playback))),
        daemon=True,
    ).start()
    return MUSIC_LOADING_FRAME if card.action == ACTION_MUSIC else BOOK_LOADING_FRAME, True


PLAY_NOW_ACTIONS = {"audio": ACTION_LOCAL, "book": ACTION_ABS, "music": ACTION_MUSIC, "game": ACTION_GAME, "video": ACTION_VIDEO}
PLAY_NOW_UID_PREFIX = "PLAYNOW-"


def card_for_play_now(request: PlayNowRequest) -> NfcCard | None:
    """The card a "Play now" request stands in for, or None for a kind this player does not know.

    Its uid names the item, not the button, so that pressing "Play now" on the item that is playing is the same as
    tapping its card again (nothing happens), while another item replaces it. The prefix has letters outside
    hexadecimal, so it can never be the uid of a real card.
    """
    action = PLAY_NOW_ACTIONS.get(request.kind)
    if action is None:
        return None
    digest = hashlib.sha256(f"{request.kind}\0{request.target}".encode("utf-8")).hexdigest()[:12].upper()
    return NfcCard(uid=f"{PLAY_NOW_UID_PREFIX}{digest}", label="", action=action, target=request.target)


def play_now_item_is_playing(request: PlayNowRequest, playback: GStreamerPlayback) -> bool:
    """Whether the item is playing right now, however it was started (a card, the menu or an earlier "Play now").

    A card only knows its own tap; this also catches the same item started another way, so the setup page's button
    does not restart what is already playing.
    """
    session = playback.session
    if session is None or not playback.is_playing:
        return False
    if request.kind == "audio":
        return session.library_item_id == local_item_id(request.target)
    if request.kind == "book":
        return session.library_item_id == request.target
    if request.kind == "music":
        return session.library_item_id == music_library.music_item_id(request.target)
    return False


def handle_play_now(
    request: PlayNowRequest,
    playback: GStreamerPlayback,
    playback_results: queue.SimpleQueue[PlaybackCommandResult],
    playback_loading: bool,
    on_tv_card: Callable[[NfcCard], None] | None = None,
) -> tuple[DisplayFrame | None, bool]:
    """Start what the setup page's "Play now" button asked for, exactly as a tap of a card for it would."""
    if play_now_item_is_playing(request, playback):
        return None, False
    return start_card_request(
        lambda: card_for_play_now(request), playback, playback_results, playback_loading, on_tv_card, None
    )


def play_card_result(card: NfcCard, playback: GStreamerPlayback) -> PlaybackCommandResult:
    if card.action == ACTION_MUSIC:
        return start_music(music_library.music_item_id(card.target), 0.0, playback, f"nfc-music:{card.target}:{card.uid}")
    try:
        remote = None
        if card.action == ACTION_ABS:
            config = load_config()
            if config.is_ready:
                remote = client_from_config(config, AudiobookshelfClient)
            session = cached_download_session(card.target)
            if session is None:
                if remote is None:
                    return PlaybackCommandResult(error_frame=setup_address_frame())
                # The setup page may be downloading it right now (saving the card starts that): wait for it, still on
                # "Grabbing that book", and play it when it is stored, instead of failing.
                session = retry_while_busy(lambda: download_abs_item(remote, card.target))
            session.id = f"nfc-abs:{card.target}:{card.uid}"
        else:
            session = preloaded_session(card.uid, card.label, card.target)
        return start_stored_session(session, LOCAL_PROGRESS.resume_time(session.library_item_id), playback, remote)
    except PlaybackBlockedError as error:
        return PlaybackCommandResult(error_frame=quiet_frame(error.status))
    except (AudiobookshelfError, LocalMediaError, PlaybackError) as error:
        print(f"Card playback failed: {error}")
        return PlaybackCommandResult(error_frame=TwoLineFrame("Could not play", "Check card setup"))


def should_return_to_active_session(command: MenuCommand, playback: GStreamerPlayback) -> bool:
    return (
        not command.start_over
        and playback.session is not None
        and playback.is_playing
        and playback.session.library_item_id == command.book_id
    )


def handle_input_events_with_fallback(
    events: queue.SimpleQueue[InputEvent],
    mixer_controls: tuple[str, ...] = DEFAULT_MIXER_CONTROLS,
    fallback_percent: int = 50,
    fallback_muted: bool = False,
) -> tuple[DisplayFrame | None, int, bool]:
    frame: DisplayFrame | None = None
    while True:
        try:
            event = events.get_nowait()
        except queue.Empty:
            return frame, fallback_percent, fallback_muted

        try:
            if event.name == "volume":
                state = change_volume(event.steps, controls=mixer_controls)
                fallback_percent = state.percent
                fallback_muted = state.muted
                frame = volume_frame_for_state(state)
            elif event.name == "volume_click":
                was_effectively_muted = effective_muted(fallback_percent, fallback_muted)
                state = toggle_mute(controls=mixer_controls)
                if was_effectively_muted and effective_muted(state.percent, state.muted):
                    state = restored_audible_volume_state(mixer_controls)
                fallback_percent = state.percent
                fallback_muted = state.muted
                frame = volume_frame_for_state(state)
            elif event.name == "show_ip":
                frame = setup_address_frame()
        except AudioError as error:
            print(f"Volume control failed: {error}")
            if event.name == "volume":
                fallback_percent = step_volume(fallback_percent, event.steps)
                fallback_muted = False
                frame = VolumeFrame(fallback_percent, muted=fallback_percent <= 0)
            elif event.name == "volume_click":
                if effective_muted(fallback_percent, fallback_muted) and fallback_percent <= 0:
                    fallback_percent = DEFAULT_UNMUTE_VOLUME_PERCENT
                    fallback_muted = False
                else:
                    fallback_muted = not fallback_muted
                frame = VolumeFrame(fallback_percent, muted=fallback_muted or fallback_percent <= 0)
            elif event.name == "show_ip":
                frame = setup_address_frame()


def sleep_until_shutdown(shutdown: Shutdown, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not shutdown.requested and time.monotonic() < deadline:
        time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))


def create_display(args: argparse.Namespace) -> TextDisplay:
    print(f"Display: Waveshare 2.13 inch e-Paper HAT (V4) on DC GPIO{args.dc_pin}, RST GPIO{args.reset_pin}, BUSY GPIO{args.busy_pin}")
    return EpaperDisplay(
        spi_bus=args.spi_bus,
        spi_device=args.spi_device,
        dc_pin=args.dc_pin,
        reset_pin=args.reset_pin,
        busy_pin=args.busy_pin,
        max_speed_hz=args.speed or DEFAULT_SPEED_HZ,
        rotation=args.epaper_rotation,
        partials_per_full=args.epaper_partials_per_full,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the playBOX for Audiobookshelf display and control service.")
    parser.add_argument("--spi-bus", type=int, default=0)
    parser.add_argument("--spi-device", type=int, default=0)
    parser.add_argument("--dc-pin", type=int, default=24)
    parser.add_argument("--reset-pin", type=int, default=25)
    parser.add_argument("--busy-pin", type=int, default=DEFAULT_BUSY_PIN, help="e-paper only")
    parser.add_argument("--speed", type=int, default=None, help="SPI speed in Hz (default 2 MHz)")
    parser.add_argument(
        "--epaper-rotation",
        type=int,
        choices=(0, 180),
        default=DEFAULT_ROTATION,
        help="180 (the default) for the panel as the playBOX case holds it, 0 for the HAT's own way up",
    )
    parser.add_argument(
        "--epaper-partials-per-full",
        type=int,
        default=DEFAULT_PARTIALS_PER_FULL,
        help="partial (flash-free) refreshes between full ones; Waveshare recommends about 5",
    )
    parser.add_argument("--refresh-seconds", type=float, default=DEFAULT_REFRESH_SECONDS)
    parser.add_argument("--status-refresh-seconds", type=float, default=DEFAULT_STATUS_REFRESH_SECONDS)
    parser.add_argument(
        "--connected-status-refresh-seconds",
        type=float,
        default=DEFAULT_CONNECTED_STATUS_REFRESH_SECONDS,
    )
    parser.add_argument("--splash-seconds", type=float, default=DEFAULT_SPLASH_SECONDS)
    parser.add_argument(
        "--startup-network-grace-seconds",
        type=float,
        default=DEFAULT_STARTUP_NETWORK_GRACE_SECONDS,
    )
    parser.add_argument("--home-refresh-seconds", type=float, default=DEFAULT_HOME_REFRESH_SECONDS)
    parser.add_argument("--no-nav-input", action="store_true")
    parser.add_argument("--nav-clk-pin", type=int, default=5)
    parser.add_argument("--nav-dt-pin", type=int, default=6)
    parser.add_argument("--nav-sw-pin", type=int, default=13)
    nav_direction = parser.add_mutually_exclusive_group()
    nav_direction.add_argument("--nav-normal-direction", dest="nav_reversed", action="store_false")
    nav_direction.add_argument("--nav-reversed", dest="nav_reversed", action="store_true")
    parser.set_defaults(nav_reversed=True)
    parser.add_argument("--no-volume-input", action="store_true")
    parser.add_argument("--volume-clk-pin", type=int, default=12)
    parser.add_argument("--volume-dt-pin", type=int, default=16)
    parser.add_argument("--volume-sw-pin", type=int, default=26)
    parser.add_argument("--volume-normal-direction", action="store_true")
    parser.add_argument("--mixer-control", action="append", default=None)
    parser.add_argument("--system-volume-control", action="store_true")
    parser.add_argument("--amp-shutdown-pin", type=int, default=None)
    parser.add_argument("--screen-saver-idle-seconds", type=float, default=DEFAULT_SCREEN_SAVER_IDLE_SECONDS)
    parser.add_argument("--screen-saver-fps", type=float, default=DEFAULT_SCREEN_SAVER_FRAMES_PER_SECOND)
    parser.add_argument("--no-screen-saver", action="store_true")
    # Players installed before the boot splash was removed still start this service with these two options.
    parser.add_argument("--boot-splash-handoff-path", default="", help=argparse.SUPPRESS)
    parser.add_argument("--boot-splash-handoff-settle-seconds", type=float, default=0.0, help=argparse.SUPPRESS)
    return parser


def main() -> None:
    args = build_parser().parse_args()

    display = create_display(args)
    run_display_service(
        display,
        refresh_seconds=args.refresh_seconds,
        status_refresh_seconds=args.status_refresh_seconds,
        connected_status_refresh_seconds=args.connected_status_refresh_seconds,
        splash_seconds=args.splash_seconds,
        startup_network_grace_seconds=args.startup_network_grace_seconds,
        home_refresh_seconds=args.home_refresh_seconds,
        nav_input_enabled=not args.no_nav_input,
        nav_pins=Ky040Pins(
            clk=args.nav_clk_pin,
            dt=args.nav_dt_pin,
            sw=args.nav_sw_pin,
            reversed=args.nav_reversed,
        ),
        volume_input_enabled=not args.no_volume_input,
        volume_pins=Ky040Pins(
            clk=args.volume_clk_pin,
            dt=args.volume_dt_pin,
            sw=args.volume_sw_pin,
            reversed=not args.volume_normal_direction,
        ),
        mixer_controls=tuple(args.mixer_control or DEFAULT_MIXER_CONTROLS),
        screen_saver_idle_seconds=0.0 if args.no_screen_saver else args.screen_saver_idle_seconds,
        screen_saver_frames_per_second=args.screen_saver_fps,
        amp_shutdown_pin=args.amp_shutdown_pin,
        software_volume_only=not args.system_volume_control,
    )


if __name__ == "__main__":
    main()
