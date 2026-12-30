from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Union

from .audio import step_volume
from .config import LIBRARY_SORT_AUTHOR, LIBRARY_SORT_TITLE, valid_library_sort_mode
from .models import MUSIC_ID_PREFIX, Book, Chapter, PlaybackSession, is_music_id
from .music_menu import LEAVE, LOAD, START, MusicChoice, MusicMenu
from .player_state import LastPlaybackState
from .quiet_password import PASSWORD_LENGTH
from .tv_catalog import SYSTEMS, TvCatalog, TvItem


BLUETOOTH_DEVICE_NAME_MAX_CHARS = 20
SETTINGS_MENU_OPTION = "Settings"
DEVICES_OPTION = "Devices"
QUIET_HOURS_OPTION = "Quiet hours"
FORGET_OPTION = "Forget"
# What the knob offers for each digit of the password. "Back", one step left of 0, takes back a digit or leaves.
PASSWORD_CHOICES = (*"0123456789", "Back")
# TV mode (games and video on a TV) is one entry in the menu; its own screens spell things out.
TV_MENU_OPTION = "TV"
MUSIC_MENU_OPTION = "Music"
TV_MENU_OPTIONS = ("Back", "Games", "Video", "Pad")
TV_ITEM_TITLE_MAX_CHARS = 44


class Screen(str, Enum):
    LIBRARY = "library"
    STARTUP_RESUME = "startup_resume"
    RESUME_CHOICE = "resume_choice"
    PLAYING = "playing"
    SLEEP_CONFIRM = "sleep_confirm"
    MENU = "menu"
    SETTINGS = "settings"
    BLUETOOTH_DEVICES = "bluetooth_devices"  # what a search found, to pair with
    PAIRED_DEVICES = "paired_devices"
    FORGET_DEVICE = "forget_device"
    QUIET_PASSWORD = "quiet_password"
    TV_MENU = "tv_menu"
    TV_SYSTEMS = "tv_systems"
    TV_LIST = "tv_list"
    MUSIC = "music"


TV_SCREENS = (Screen.TV_MENU, Screen.TV_SYSTEMS, Screen.TV_LIST)
SETTINGS_SCREENS = (
    Screen.SETTINGS,
    Screen.BLUETOOTH_DEVICES,
    Screen.PAIRED_DEVICES,
    Screen.FORGET_DEVICE,
    Screen.QUIET_PASSWORD,
)


SCREENS_THAT_NEED_NO_BOOKS = (
    Screen.STARTUP_RESUME,
    Screen.PLAYING,
    Screen.SLEEP_CONFIRM,
    Screen.MENU,
    *SETTINGS_SCREENS,
    *TV_SCREENS,
    Screen.MUSIC,
)


class CommandType(str, Enum):
    PLAY_BOOK = "play_book"
    PAUSE_PLAYBACK = "pause_playback"
    TOGGLE_PLAYBACK = "toggle_playback"
    SEEK_CHAPTER = "seek_chapter"
    HOME = "home"
    VOLUME_DELTA = "volume_delta"
    TOGGLE_MUTE = "toggle_mute"
    SHOW_IP = "show_ip"
    CLEAR_LAST_PLAYBACK = "clear_last_playback"
    SET_BLUETOOTH_ENABLED = "set_bluetooth_enabled"
    START_BLUETOOTH_SCAN = "start_bluetooth_scan"
    PAIR_BLUETOOTH_DEVICE = "pair_bluetooth_device"
    UNPAIR_BLUETOOTH_DEVICE = "unpair_bluetooth_device"
    CONFIRM_STILL_LISTENING = "confirm_still_listening"
    LOAD_PAIRED_DEVICES = "load_paired_devices"
    FORGET_BLUETOOTH_DEVICE = "forget_bluetooth_device"
    SWITCH_QUIET_HOURS = "switch_quiet_hours"
    REFRESH_TV_CATALOG = "refresh_tv_catalog"
    START_TV = "start_tv"
    LOAD_MUSIC = "load_music"


@dataclass(frozen=True)
class MenuCommand:
    type: CommandType
    book_id: str = ""
    start_over: bool = False
    resume_time: float = 0
    chapter_index: int = 0
    seek_time: float = 0
    volume_delta: int = 0
    display_seconds: int = 0
    bluetooth_enabled: bool = False
    bluetooth_device_address: str = ""
    bluetooth_device_name: str = ""
    tv_kind: str = ""
    tv_system: str = ""
    tv_title: str = ""
    tv_path: str = ""
    bluetooth_kind: str = ""
    music_target: str = ""
    password: str = field(default="", repr=False)  # never in the log


@dataclass(frozen=True)
class TwoLineFrame:
    top: str
    bottom: str
    muted: bool = False
    bluetooth_connected: bool = False


@dataclass(frozen=True)
class HomeFrame:
    title: str
    author: str
    series_position: str = ""
    title_scroll_px: int = 0
    title_scrolling: bool = False
    section_letter: str = ""
    section_letter_fill: int = 0
    muted: bool = False
    bluetooth_connected: bool = False
    is_podcast: bool = False

    @property
    def top(self) -> str:
        return self.title

    @property
    def bottom(self) -> str:
        return author_line(self.author)


@dataclass(frozen=True)
class SplashFrame:
    text: str

    @property
    def top(self) -> str:
        return self.text

    @property
    def bottom(self) -> str:
        return ""


BRAND_WORD = "playBOX"  # the player's name; the screens show the logo, this is its text stand-in


@dataclass(frozen=True)
class ScreenSaverFrame:
    frame_index: int
    mode: str = "playbox"  # the saved screen saver style: "playbox" is the logo, "clock" is the clock
    clock_text: str = ""

    @property
    def top(self) -> str:
        return "Screen saver"

    @property
    def bottom(self) -> str:
        return ""


@dataclass(frozen=True)
class VolumeFrame:
    percent: int
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return "Muted" if self.is_muted else "Volume"

    @property
    def bottom(self) -> str:
        return volume_bar(self.percent)

    @property
    def is_muted(self) -> bool:
        return self.muted or self.percent <= 0


@dataclass(frozen=True)
class PlayingFrame:
    chapter_text: str
    remaining_text: str
    actions: tuple[str, str, str, str]
    selected_index: int
    title_scroll_px: int = 0
    muted: bool = False
    bluetooth_connected: bool = False
    # Where the listener is in the book: "Chapter 3 of 12". Both stay 0 for a book with one chapter or none.
    chapter_number: int = 0
    chapter_total: int = 0
    # A black and white picture of the book's cover (see cover_art.py), or "" when it has none.
    cover_path: str = ""
    # The book's own name, written above the chapter's position and title. Only set for a book with chapters: a book
    # with one has nothing but its name to show, and that is already the chapter text.
    book_title: str = ""

    @property
    def top(self) -> str:
        return f"{self.chapter_text} {self.remaining_text}".strip()

    @property
    def bottom(self) -> str:
        parts = list(self.actions)
        parts[self.selected_index] = f"[{parts[self.selected_index]}]"
        return " ".join(parts)


@dataclass(frozen=True)
class SleepConfirmFrame:
    countdown_seconds: int
    options: tuple[str, ...] = ("Yes",)
    selected_index: int = 0
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return f"Are you still listening? {max(0, self.countdown_seconds)}"

    @property
    def bottom(self) -> str:
        return "[Yes]"


@dataclass(frozen=True)
class ResumeChoiceFrame:
    title: str
    selected_index: int = 0
    options: tuple[str, ...] = ("Continue", "Start over")
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return self.title

    @property
    def bottom(self) -> str:
        parts = list(self.options)
        parts[self.selected_index] = f"[{parts[self.selected_index]}]"
        return " ".join(parts)


@dataclass(frozen=True)
class StartupResumeFrame:
    title: str
    selected_index: int = 0
    options: tuple[str, str] = ("Continue", "Home")
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return f"You were listening to {self.title}"

    @property
    def bottom(self) -> str:
        parts = list(self.options)
        parts[self.selected_index] = f"[{parts[self.selected_index]}]"
        return " ".join(parts)


@dataclass(frozen=True)
class MenuFrame:
    """A title and a row of buttons (two rows when they do not fit): the menu, its Settings, TV and Music, and questions."""

    title: str
    options: tuple[str, ...]
    selected_index: int = 1
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return self.title

    @property
    def bottom(self) -> str:
        parts = list(self.options)
        parts[self.selected_index] = f"[{parts[self.selected_index]}]"
        return " ".join(parts)


@dataclass(frozen=True)
class PasswordFrame:
    """The password for quiet hours, one digit at a time. Digits that are already entered are not shown."""

    entered: int
    choice: str
    length: int = PASSWORD_LENGTH
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return "Password"

    @property
    def bottom(self) -> str:
        return " ".join((*("*" * self.entered), f"[{self.choice}]", *("_" * (self.length - self.entered - 1))))


@dataclass(frozen=True)
class BluetoothDevicesFrame:
    device_name: str
    selected_index: int
    total_count: int
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return "Bluetooth Devices"

    @property
    def bottom(self) -> str:
        suffix = f" {self.selected_index + 1}/{self.total_count}" if self.total_count else ""
        return f"{shorten_device_name(self.device_name)}{suffix}".strip()


@dataclass(frozen=True)
class TvListFrame(BluetoothDevicesFrame):
    """A list of systems, games, videos or music. Drawn like the Bluetooth device list (a title and one entry)."""

    title: str = "Games"

    @property
    def top(self) -> str:
        return self.title

    @property
    def bottom(self) -> str:
        suffix = f" {self.selected_index + 1}/{self.total_count}" if self.total_count else ""
        return f"{shorten_device_name(self.device_name, TV_ITEM_TITLE_MAX_CHARS)}{suffix}".strip()


@dataclass(frozen=True)
class WifiSetupFrame:
    ssid: str
    url: str
    muted: bool = False
    bluetooth_connected: bool = False

    @property
    def top(self) -> str:
        return f"Connect to {self.ssid}"

    @property
    def bottom(self) -> str:
        return f"Browse to {self.url}"


DisplayFrame = Union[
    TwoLineFrame,
    HomeFrame,
    SplashFrame,
    ScreenSaverFrame,
    VolumeFrame,
    PlayingFrame,
    SleepConfirmFrame,
    ResumeChoiceFrame,
    StartupResumeFrame,
    MenuFrame,
    PasswordFrame,
    BluetoothDevicesFrame,
    TvListFrame,
    WifiSetupFrame,
]


PLAYING_ACTIONS = ["Home", "Prev", "Play", "Next"]
# What the menu says above its buttons while one of these is selected.
MENU_TITLES = {
    MUSIC_MENU_OPTION: "Albums and playlists",
    TV_MENU_OPTION: "Games and video",
    SETTINGS_MENU_OPTION: "Bluetooth and quiet hours",
}
PLAYING_PLAY_INDEX = 2
VOLUME_OVERLAY_SECONDS = 3
PLAYING_TITLE_WIDTH = 18
HOME_RETURN_TIMEOUT_SECONDS = 5.0
SECTION_LETTER_HOLD_SECONDS = 1.0
SECTION_LETTER_FADE_SECONDS = 0.8
SECTION_LETTER_MAX_FILL = 255
IGNORED_TITLE_PREFIX_WORDS = {"a", "the"}
POWER_OFF_RESUME_REWIND_SECONDS = 10.0
BOOK_TITLE_SPEECH_DELAY_SECONDS = 0.45


@dataclass(frozen=True)
class SpokenSelection:
    text: str
    delay_seconds: float = 0.0


class ApplianceMenu:
    def __init__(
        self,
        books: list[Book] | None = None,
        library_sort_mode: str = LIBRARY_SORT_TITLE,
    ) -> None:
        self.books = books or []
        self.library_sort_mode = valid_library_sort_mode(library_sort_mode)
        self.screen = Screen.LIBRARY
        self.book_index = 0
        self.resume_choice_index = 0
        self.startup_resume_state: LastPlaybackState | None = None
        self.startup_resume_index = 0
        self.home_return_elapsed = 0.0
        self.sleep_confirm_seconds = 30
        self.bluetooth_enabled = True
        self.bluetooth_connected = False
        self.menu_index = 1
        self.menu_return_screen = Screen.LIBRARY
        self.settings_index = 2
        self.paired_devices: list[tuple[str, str, bool]] | None = None  # (address, name, connected); None while they are looked up
        self.paired_device_index = 0
        self.forget_index = 0
        self.quiet_hours_enabled = False
        self.quiet_password_set = False
        self.password_digits = ""
        self.password_choice_index = 0
        self.bluetooth_devices: list[tuple[str, str]] = []
        self.bluetooth_device_index = 0
        self.bluetooth_scan_kind = "audio"
        self.tv_catalog = TvCatalog()
        self.tv_games_enabled = True
        self.tv_video_enabled = True
        self.tv_menu_index = 1
        self.tv_system_index = 0
        self.tv_item_index = 0
        self.tv_list_kind = "game"
        self.tv_list_system = ""
        self.music_enabled = False
        self.music = MusicMenu()
        self.session: PlaybackSession | None = None
        self.cover_path = ""
        self.current_time = 0.0
        self.is_playing = False
        self.playing_action_index = PLAYING_PLAY_INDEX
        self.volume_percent = 50
        self.volume_overlay_remaining = 0
        self.title_scroll_position = 0
        self._title_scroll_elapsed = 0.0
        self._title_scroll_subject = ""
        self.section_letter = ""
        self.section_letter_fill = 0
        self._section_letter_elapsed = 0.0

    def set_books(self, books: list[Book]) -> None:
        self.books = books
        self.book_index = min(self.book_index, max(0, len(books) - 1))
        if not books:
            self.clear_section_letter()
            self.screen = Screen.LIBRARY

    def replace_books(self, books: list[Book]) -> bool:
        """Swap in a rebuilt list without disturbing what the user is doing. Returns True if it changed.

        The same book stays selected. An emptied list normally sends the menu back to the library,
        but that must not wipe the resume prompt, the playing screen, or an open menu just because
        the list was rebuilt (for example while Wi-Fi is still connecting at boot).
        """
        if books == self.books:
            return False
        screen = self.screen
        selected = self.books[self.book_index].id if self.books and self.book_index < len(self.books) else ""
        self.set_books(books)
        if selected:
            self.book_index = next((index for index, book in enumerate(books) if book.id == selected), self.book_index)
        if not books and screen in SCREENS_THAT_NEED_NO_BOOKS:
            self.screen = screen
        return True

    def set_library_sort_mode(self, mode: str) -> None:
        self.library_sort_mode = valid_library_sort_mode(mode)
        self.clear_section_letter()

    def reset_to_library(self) -> None:
        self.session = None
        self.cover_path = ""
        self.current_time = 0.0
        self.is_playing = False
        self.book_index = min(self.book_index, max(0, len(self.books) - 1))
        self.playing_action_index = PLAYING_PLAY_INDEX
        self.startup_resume_state = None
        self.startup_resume_index = 0
        self.resume_choice_index = 0
        self.home_return_elapsed = 0.0
        self.sleep_confirm_seconds = 30
        self.screen = Screen.LIBRARY
        self.reset_title_scroll()
        self.clear_section_letter()

    def set_session(self, session: PlaybackSession, is_playing: bool = True, cover_path: str = "") -> None:
        self.session = session
        self.cover_path = cover_path
        self.current_time = session.current_time
        self.is_playing = is_playing
        self.playing_action_index = PLAYING_PLAY_INDEX
        self.reset_title_scroll()
        self.screen = Screen.PLAYING

    def set_startup_resume(self, state: LastPlaybackState | None) -> None:
        self.startup_resume_state = state if state and state.is_ready else None
        self.startup_resume_index = 0
        if self.startup_resume_state is not None:
            self.screen = Screen.STARTUP_RESUME

    def update_playback(self, current_time: float, is_playing: bool) -> None:
        self.current_time = max(0, current_time)
        self.is_playing = is_playing

    def note_input_activity(self) -> None:
        self.home_return_elapsed = 0.0

    def rotate_nav(self, steps: int) -> list[MenuCommand]:
        if steps == 0:
            return []
        direction = 1 if steps > 0 else -1
        for _ in range(abs(steps)):
            self.rotate_nav_once(direction)
        return []

    def rotate_nav_once(self, direction: int) -> None:
        if self.screen == Screen.LIBRARY:
            self.book_index = wrap_index(self.book_index + direction, len(self.books))
            self.show_section_letter()
        elif self.screen == Screen.STARTUP_RESUME:
            self.startup_resume_index = clamp(self.startup_resume_index + direction, 0, 1)
        elif self.screen == Screen.RESUME_CHOICE:
            self.resume_choice_index = clamp(
                self.resume_choice_index + direction,
                0,
                len(self.resume_options) - 1,
            )
        elif self.screen == Screen.PLAYING:
            self.playing_action_index = clamp(
                self.playing_action_index + direction,
                0,
                len(PLAYING_ACTIONS) - 1,
            )
        elif self.screen == Screen.MENU:
            self.menu_index = clamp(self.menu_index + direction, 0, len(self.menu_options) - 1)
        elif self.screen == Screen.SETTINGS:
            self.settings_index = clamp(self.settings_index + direction, 0, len(self.settings_options) - 1)
        elif self.screen == Screen.PAIRED_DEVICES:
            self.paired_device_index = clamp(self.paired_device_index + direction, 0, len(self.paired_devices or ()))
        elif self.screen == Screen.FORGET_DEVICE:
            self.forget_index = clamp(self.forget_index + direction, 0, 1)
        elif self.screen == Screen.QUIET_PASSWORD:
            self.password_choice_index = wrap_index(self.password_choice_index + direction, len(PASSWORD_CHOICES))
        elif self.screen == Screen.BLUETOOTH_DEVICES:
            self.bluetooth_device_index = clamp(
                self.bluetooth_device_index + direction,
                0,
                max(0, len(self.bluetooth_device_options) - 1),
            )
        elif self.screen == Screen.TV_MENU:
            self.tv_menu_index = clamp(self.tv_menu_index + direction, 0, len(self.tv_menu_options) - 1)
        elif self.screen == Screen.TV_SYSTEMS:
            self.tv_system_index = clamp(self.tv_system_index + direction, 0, len(self.tv_system_options) - 1)
        elif self.screen == Screen.TV_LIST:
            self.tv_item_index = wrap_index(self.tv_item_index + direction, len(self.tv_item_options))
        elif self.screen == Screen.MUSIC:
            self.music.turn(direction)

    def click_nav(self) -> list[MenuCommand]:
        if self.screen == Screen.LIBRARY:
            if self.books:
                self.resume_choice_index = self.default_resume_choice_index
                self.screen = Screen.RESUME_CHOICE
            return []

        if self.screen == Screen.STARTUP_RESUME:
            state = self.startup_resume_state
            self.startup_resume_state = None
            self.screen = Screen.LIBRARY
            if self.startup_resume_index == 1 or state is None:
                return [MenuCommand(CommandType.CLEAR_LAST_PLAYBACK)]
            return [
                MenuCommand(
                    CommandType.PLAY_BOOK,
                    book_id=state.book_id,
                    start_over=False,
                    resume_time=state.current_time if is_music_id(state.book_id) else power_off_resume_time(state.current_time),
                )
            ]

        if self.screen == Screen.RESUME_CHOICE:
            book = self.books[self.book_index]
            choice = self.resume_options[self.resume_choice_index]
            if choice == "Home":
                self.screen = Screen.LIBRARY
                return [MenuCommand(CommandType.HOME)]
            start_over = choice in ("Start", "Start over")
            resume_time = 0 if start_over else book.current_time
            return [
                MenuCommand(
                    CommandType.PLAY_BOOK,
                    book_id=book.id,
                    start_over=start_over,
                    resume_time=resume_time,
                )
            ]

        if self.screen == Screen.PLAYING:
            action = self.playing_action
            if action == "Home":
                self.screen = Screen.LIBRARY
                return [MenuCommand(CommandType.HOME)]
            if action == "Prev":
                return self.jump_chapter(-1)
            if action == "Next":
                return self.jump_chapter(1)
            return [MenuCommand(CommandType.TOGGLE_PLAYBACK)]

        if self.screen == Screen.SLEEP_CONFIRM:
            self.screen = Screen.PLAYING if self.session is not None else Screen.LIBRARY
            return [MenuCommand(CommandType.CONFIRM_STILL_LISTENING)]

        if self.screen == Screen.MENU:
            option = self.menu_options[self.menu_index]
            if option == TV_MENU_OPTION:
                self.open_tv_menu()
                return [MenuCommand(CommandType.REFRESH_TV_CATALOG)]
            if option == MUSIC_MENU_OPTION:
                self.music.open()
                self.screen = Screen.MUSIC
            elif option == SETTINGS_MENU_OPTION:
                self.settings_index = 2 if self.bluetooth_enabled else 1  # Pair, or Enable when Bluetooth is off
                self.screen = Screen.SETTINGS
            else:
                self.close_menu()
            return []

        if self.screen == Screen.SETTINGS:
            return self.click_settings()

        if self.screen == Screen.PAIRED_DEVICES:
            if self.paired_devices is None or self.paired_device_index == 0:
                self.screen = Screen.SETTINGS
                return []
            self.forget_index = 0
            self.screen = Screen.FORGET_DEVICE
            return []

        if self.screen == Screen.FORGET_DEVICE:
            self.screen = Screen.PAIRED_DEVICES
            if self.forget_index == 0:
                return []
            address, name, _connected = self.chosen_paired_device
            self.paired_devices = None  # looked up again once it is forgotten
            return [
                MenuCommand(
                    CommandType.FORGET_BLUETOOTH_DEVICE,
                    bluetooth_device_address=address,
                    bluetooth_device_name=name,
                )
            ]

        if self.screen == Screen.QUIET_PASSWORD:
            return self.click_password()

        if self.screen in TV_SCREENS:
            return self.click_tv()

        if self.screen == Screen.MUSIC:
            return self.click_music()

        if self.screen == Screen.BLUETOOTH_DEVICES:
            address, name = self.bluetooth_device_options[self.bluetooth_device_index]
            controller = self.bluetooth_scan_kind == "controller"
            if not address:
                self.screen = Screen.TV_MENU if controller else Screen.SETTINGS
                return []
            return [
                MenuCommand(
                    CommandType.PAIR_BLUETOOTH_DEVICE,
                    bluetooth_device_address=address,
                    bluetooth_device_name=name,
                    bluetooth_kind="controller" if controller else "",
                )
            ]

        return []

    def rotate_volume(self, steps: int) -> list[MenuCommand]:
        if steps == 0:
            return []
        self.volume_percent = step_volume(self.volume_percent, steps)
        self.volume_overlay_remaining = VOLUME_OVERLAY_SECONDS
        return [MenuCommand(CommandType.VOLUME_DELTA, volume_delta=steps)]

    def click_volume(self) -> list[MenuCommand]:
        return [MenuCommand(CommandType.TOGGLE_MUTE)]

    def hold_volume(self) -> list[MenuCommand]:
        return [MenuCommand(CommandType.SHOW_IP, display_seconds=5)]

    def hold_nav(self, bluetooth_enabled: bool = True, bluetooth_connected: bool = False) -> list[MenuCommand]:
        if self.screen == Screen.SLEEP_CONFIRM:
            return []
        if self.screen in TV_SCREENS or self.screen == Screen.MUSIC:
            self.screen = Screen.LIBRARY
            return []
        self.open_menu(bluetooth_enabled, bluetooth_connected)
        return [MenuCommand(CommandType.PAUSE_PLAYBACK)]

    def open_menu(self, bluetooth_enabled: bool = True, bluetooth_connected: bool = False) -> None:
        if self.screen != Screen.MENU and self.screen not in SETTINGS_SCREENS:
            self.menu_return_screen = self.screen
        self.bluetooth_enabled = bluetooth_enabled
        self.bluetooth_connected = bluetooth_connected
        self.password_digits = ""
        self.menu_index = 1
        self.screen = Screen.MENU

    def set_bluetooth_enabled(self, enabled: bool) -> None:
        self.bluetooth_enabled = enabled
        if not enabled:
            self.bluetooth_connected = False

    def set_bluetooth_connected(self, connected: bool) -> None:
        self.bluetooth_connected = connected

    def set_bluetooth_devices(self, devices: list[tuple[str, str]]) -> None:
        self.bluetooth_devices = devices
        self.bluetooth_device_index = 1 if devices else 0
        self.screen = Screen.BLUETOOTH_DEVICES

    def close_menu(self) -> None:
        self.screen = self.menu_return_screen

    # --- settings: Bluetooth, the paired devices, and quiet hours behind a password ---

    def click_settings(self) -> list[MenuCommand]:
        option = self.settings_options[self.settings_index]
        if option == "Back":
            self.screen = Screen.MENU
        elif option in ("Enable", "Disable"):
            self.bluetooth_enabled = option == "Enable"
            return [MenuCommand(CommandType.SET_BLUETOOTH_ENABLED, bluetooth_enabled=self.bluetooth_enabled)]
        elif option == "Pair":
            self.bluetooth_scan_kind = "audio"
            commands = []
            if not self.bluetooth_enabled:
                self.bluetooth_enabled = True
                commands.append(MenuCommand(CommandType.SET_BLUETOOTH_ENABLED, bluetooth_enabled=True))
            commands.append(MenuCommand(CommandType.START_BLUETOOTH_SCAN))
            return commands
        elif option == "Unpair":
            return [MenuCommand(CommandType.UNPAIR_BLUETOOTH_DEVICE)]
        elif option == DEVICES_OPTION:
            self.paired_devices = None
            self.paired_device_index = 0
            self.screen = Screen.PAIRED_DEVICES
            return [MenuCommand(CommandType.LOAD_PAIRED_DEVICES)]
        elif option == QUIET_HOURS_OPTION:
            self.password_digits = ""
            self.password_choice_index = 0
            self.screen = Screen.QUIET_PASSWORD
        return []

    def set_paired_devices(self, devices: list[tuple[str, str, bool]]) -> None:
        """What a lookup found. While the player asks "Forget ...?" the list stays, so the question keeps its device."""
        if self.screen == Screen.FORGET_DEVICE:
            return
        first = self.paired_devices is None
        self.paired_devices = devices
        self.paired_device_index = min(1 if first else self.paired_device_index, len(devices))

    @property
    def chosen_paired_device(self) -> tuple[str, str, bool]:
        return (self.paired_devices or [])[self.paired_device_index - 1]

    def set_quiet_hours(self, enabled: bool, password_set: bool) -> None:
        self.quiet_hours_enabled = enabled
        self.quiet_password_set = password_set

    def click_password(self) -> list[MenuCommand]:
        choice = PASSWORD_CHOICES[self.password_choice_index]
        self.password_choice_index = 0
        if not self.quiet_password_set or choice == "Back" and not self.password_digits:
            self.password_digits = ""
            self.screen = Screen.SETTINGS
            return []
        if choice == "Back":
            self.password_digits = self.password_digits[:-1]
            return []
        self.password_digits += choice
        if len(self.password_digits) < PASSWORD_LENGTH:
            return []
        password, self.password_digits = self.password_digits, ""
        self.screen = Screen.SETTINGS
        return [MenuCommand(CommandType.SWITCH_QUIET_HOURS, password=password)]

    def render_settings(self) -> DisplayFrame:
        if self.screen == Screen.PAIRED_DEVICES:
            if self.paired_devices is None:
                return TwoLineFrame("Paired devices", "Looking...")
            if not self.paired_devices:
                return TwoLineFrame("Paired devices", "None yet")
            _address, name, connected = self.chosen_paired_device if self.paired_device_index else ("", "Back", False)
            title = "Connected now" if connected else "Paired devices"
            return TvListFrame(name, self.paired_device_index, len(self.paired_devices) + 1, title=title)
        if self.screen == Screen.FORGET_DEVICE:
            return MenuFrame(f"Forget {self.chosen_paired_device[1]}?", ("Cancel", FORGET_OPTION), self.forget_index)
        if self.screen == Screen.QUIET_PASSWORD:
            if not self.quiet_password_set:
                return TwoLineFrame("No password yet", "Choose one on the setup page")
            return PasswordFrame(len(self.password_digits), PASSWORD_CHOICES[self.password_choice_index])
        option = self.settings_options[self.settings_index]
        if option == "Back":
            title = SETTINGS_MENU_OPTION
        elif option == DEVICES_OPTION:
            title = "Paired devices"
        elif option == QUIET_HOURS_OPTION:
            title = f"Quiet hours {'on' if self.quiet_hours_enabled else 'off'}"
        else:
            title = f"Bluetooth {'on' if self.bluetooth_enabled else 'off'}"
        return MenuFrame(title, self.settings_options, self.settings_index)

    def render(self) -> DisplayFrame:
        if self.volume_overlay_remaining > 0:
            return self.render_volume()

        if self.screen == Screen.LIBRARY:
            if not self.books:
                return TwoLineFrame("No books", "Check connection")
            book = self.books[self.book_index]
            return HomeFrame(
                book.display_title,
                book.author,
                series_position=book.series_position,
                section_letter=self.section_letter,
                section_letter_fill=self.section_letter_fill,
                is_podcast=book_is_podcast(book),
            )

        if self.screen == Screen.STARTUP_RESUME and self.startup_resume_state is not None:
            return StartupResumeFrame(
                self.startup_resume_state.title,
                selected_index=self.startup_resume_index,
            )

        if self.screen == Screen.RESUME_CHOICE:
            book = self.books[self.book_index]
            return ResumeChoiceFrame(book.display_title, self.resume_choice_index, self.resume_options)

        if self.screen == Screen.PLAYING and self.session:
            return PlayingFrame(
                chapter_text=self.playing_chapter_text,
                remaining_text=self.remaining_text,
                actions=self.playing_actions,
                selected_index=self.playing_action_index,
                title_scroll_px=self.title_scroll_position,
                chapter_number=self.current_chapter_index + 1 if len(self.chapters) > 1 else 0,
                chapter_total=len(self.chapters) if len(self.chapters) > 1 else 0,
                cover_path=self.cover_path,
                book_title=self.session.title if len(self.chapters) > 1 else "",
            )

        if self.screen == Screen.SLEEP_CONFIRM:
            return SleepConfirmFrame(self.sleep_confirm_seconds)

        if self.screen == Screen.MENU:
            return MenuFrame(
                MENU_TITLES.get(self.menu_options[self.menu_index], "Menu"),
                self.menu_options,
                self.menu_index,
            )

        if self.screen == Screen.BLUETOOTH_DEVICES:
            options = self.bluetooth_device_options
            index = min(self.bluetooth_device_index, max(0, len(options) - 1))
            _address, name = options[index]
            if self.bluetooth_scan_kind == "controller":
                return TvListFrame(name, index, len(options), title="Controllers")
            return BluetoothDevicesFrame(name, index, len(options))

        if self.screen in SETTINGS_SCREENS:
            return self.render_settings()

        if self.screen in TV_SCREENS:
            return self.render_tv()

        if self.screen == Screen.MUSIC:
            return self.render_music()

        return TwoLineFrame("Loading", "")

    def spoken_selection(self) -> SpokenSelection | None:
        if self.screen == Screen.LIBRARY:
            if not self.books:
                return None
            return SpokenSelection(
                self.books[self.book_index].display_title,
                delay_seconds=BOOK_TITLE_SPEECH_DELAY_SECONDS,
            )
        if self.screen == Screen.STARTUP_RESUME and self.startup_resume_state is not None:
            return SpokenSelection(("Continue", "Home")[self.startup_resume_index])
        if self.screen == Screen.RESUME_CHOICE:
            return SpokenSelection(self.resume_options[self.resume_choice_index])
        if self.screen == Screen.PLAYING and self.session is not None:
            return SpokenSelection(spoken_playing_action(self.playing_actions[self.playing_action_index]))
        if self.screen == Screen.SLEEP_CONFIRM:
            return SpokenSelection("Yes")
        if self.screen == Screen.MENU:
            return SpokenSelection(self.menu_options[self.menu_index])
        if self.screen == Screen.SETTINGS:
            return SpokenSelection(self.settings_options[self.settings_index])
        if self.screen == Screen.PAIRED_DEVICES and self.paired_devices:
            return SpokenSelection(self.chosen_paired_device[1] if self.paired_device_index else "Back")
        if self.screen == Screen.FORGET_DEVICE:
            return SpokenSelection(("Cancel", FORGET_OPTION)[self.forget_index])
        # Screen.QUIET_PASSWORD says nothing: whoever is in the room would hear the password.
        if self.screen == Screen.BLUETOOTH_DEVICES:
            options = self.bluetooth_device_options
            index = min(self.bluetooth_device_index, max(0, len(options) - 1))
            return SpokenSelection(options[index][1])
        if self.screen == Screen.TV_MENU:
            return SpokenSelection(self.tv_menu_options[min(self.tv_menu_index, len(self.tv_menu_options) - 1)])
        if self.screen == Screen.TV_SYSTEMS:
            return SpokenSelection(self.tv_system_options[self.tv_system_index][1])
        if self.screen == Screen.TV_LIST:
            return SpokenSelection(self.tv_item_options[self.tv_item_index][1])
        if self.screen == Screen.MUSIC and self.music.spoken:
            return SpokenSelection(self.music.spoken)
        return None

    @property
    def menu_options(self) -> tuple[str, ...]:
        # The TV entry goes when a parent has switched both games and video off.
        tv = (TV_MENU_OPTION,) if self.tv_games_enabled or self.tv_video_enabled else ()
        music = (MUSIC_MENU_OPTION,) if self.music_enabled else ()
        return ("Back", *music, *tv, SETTINGS_MENU_OPTION)

    @property
    def settings_options(self) -> tuple[str, ...]:
        return (
            "Back",
            "Disable" if self.bluetooth_enabled else "Enable",
            "Unpair" if self.bluetooth_connected else "Pair",
            DEVICES_OPTION,
            QUIET_HOURS_OPTION,
        )

    @property
    def tv_menu_options(self) -> tuple[str, ...]:
        return (
            "Back",
            *(("Games",) if self.tv_games_enabled else ()),
            *(("Video",) if self.tv_video_enabled else ()),
            "Pad",
        )

    def set_tv_enabled(self, games: bool, video: bool) -> None:
        """Hide what the setup page has switched off, and step out of a screen that has just become unavailable."""
        if (games, video) == (self.tv_games_enabled, self.tv_video_enabled):
            return
        self.tv_games_enabled, self.tv_video_enabled = games, video
        self.menu_index = min(self.menu_index, len(self.menu_options) - 1)
        self.tv_menu_index = min(self.tv_menu_index, len(self.tv_menu_options) - 1)
        if self.screen in TV_SCREENS and not (games or video):
            self.screen = Screen.LIBRARY
        elif self.screen == Screen.TV_SYSTEMS and not games:
            self.screen = Screen.TV_MENU
        elif self.screen == Screen.TV_LIST and (self.tv_list_kind == "video" and not video or self.tv_list_kind == "game" and not games):
            self.screen = Screen.TV_MENU

    # --- music: albums and playlists, on the player or streamed from Navidrome ---

    def set_music_enabled(self, enabled: bool) -> None:
        """Music is offered once the player is signed in to Navidrome, or has music stored on it."""
        if enabled == self.music_enabled:
            return
        self.music_enabled = enabled
        self.menu_index = min(self.menu_index, len(self.menu_options) - 1)
        if self.screen == Screen.MUSIC:
            self.screen = Screen.LIBRARY

    def click_music(self) -> list[MenuCommand]:
        action, target = self.music.click()
        if action == LEAVE:
            self.screen = Screen.MENU
        elif action == LOAD:
            return [MenuCommand(CommandType.LOAD_MUSIC, music_target=target)]
        elif action == START:
            return [MenuCommand(CommandType.PLAY_BOOK, book_id=f"{MUSIC_ID_PREFIX}{target}", start_over=True)]
        return []

    def show_music(self, target: str, choices: tuple[MusicChoice, ...]) -> bool:
        """Open a list the Music menu asked for. False when nobody is waiting for it any more."""
        return self.screen == Screen.MUSIC and self.music.loaded(target, choices)

    def render_music(self) -> DisplayFrame:
        if self.music.waiting_for is not None:
            return TwoLineFrame(self.music.waiting_for.label, "Looking...")
        page = self.music.page
        if page.buttons:
            return MenuFrame(page.title, tuple(choice.label for choice in page.choices), page.index)
        return TvListFrame(page.chosen.label, page.index, len(page.choices), title=page.title)

    # --- TV mode: games and videos played on a TV through the Pi's HDMI port ---

    def open_tv_menu(self) -> None:
        self.tv_menu_index = 1
        self.screen = Screen.TV_MENU

    def return_to_tv_menu(self) -> None:
        self.screen = Screen.TV_MENU

    def set_tv_catalog(self, catalog: TvCatalog) -> None:
        self.tv_catalog = catalog
        self.tv_system_index = clamp(self.tv_system_index, 0, len(self.tv_system_options) - 1)
        self.tv_item_index = clamp(self.tv_item_index, 0, len(self.tv_item_options) - 1)

    @property
    def tv_system_options(self) -> list[tuple[str, str]]:
        """(key, label) for Back and each system that has games."""
        games = self.tv_catalog.games
        return [("", "Back"), *((system.key, f"{system.name} ({len(games[system.key])})") for system in self.tv_catalog.systems_with_games)]

    @property
    def tv_list_items(self) -> list[TvItem]:
        if self.tv_list_kind == "video":
            return list(self.tv_catalog.videos)
        return list(self.tv_catalog.games.get(self.tv_list_system, []))

    @property
    def tv_item_options(self) -> list[tuple[TvItem | None, str]]:
        return [(None, "Back"), *((item, item.title) for item in self.tv_list_items)]

    @property
    def tv_list_title(self) -> str:
        if self.tv_list_kind == "video":
            return "Video"
        system = SYSTEMS.get(self.tv_list_system)
        return system.name if system else "Games"

    def click_tv(self) -> list[MenuCommand]:
        if self.screen == Screen.TV_MENU:
            option = self.tv_menu_options[min(self.tv_menu_index, len(self.tv_menu_options) - 1)]
            if option == "Back":
                self.screen = Screen.MENU
            elif option == "Games":
                self.tv_system_index = 1 if self.tv_catalog.systems_with_games else 0
                self.screen = Screen.TV_SYSTEMS
            elif option == "Pad":
                self.bluetooth_scan_kind = "controller"
                return [MenuCommand(CommandType.START_BLUETOOTH_SCAN, bluetooth_kind="controller")]
            else:
                self.tv_list_kind = "video"
                self.tv_list_system = ""
                self.tv_item_index = 1 if self.tv_catalog.videos else 0
                self.screen = Screen.TV_LIST
            return []
        if self.screen == Screen.TV_SYSTEMS:
            key = self.tv_system_options[self.tv_system_index][0]
            if not key:
                self.screen = Screen.TV_MENU
                return []
            self.tv_list_kind = "game"
            self.tv_list_system = key
            self.tv_item_index = 1 if self.tv_list_items else 0
            self.screen = Screen.TV_LIST
            return []
        item = self.tv_item_options[self.tv_item_index][0]
        if item is None:
            self.screen = Screen.TV_SYSTEMS if self.tv_list_kind == "game" else Screen.TV_MENU
            return []
        self.screen = Screen.LIBRARY
        return [
            MenuCommand(
                CommandType.START_TV,
                tv_kind=item.kind,
                tv_system=item.system,
                tv_title=item.title,
                tv_path=item.path,
            )
        ]

    def render_tv(self) -> DisplayFrame:
        if self.screen == Screen.TV_MENU:
            return MenuFrame(MENU_TITLES[TV_MENU_OPTION], self.tv_menu_options, min(self.tv_menu_index, len(self.tv_menu_options) - 1))
        if self.screen == Screen.TV_SYSTEMS:
            options = self.tv_system_options
            if len(options) == 1:
                return TwoLineFrame("No games yet", "Add them on the setup page")
            index = min(self.tv_system_index, len(options) - 1)
            return TvListFrame(options[index][1], index, len(options), title="Games")
        options = self.tv_item_options
        if len(options) == 1:
            if self.tv_list_kind == "video":
                return TwoLineFrame("No videos yet", "Add them on the setup page")
            return TwoLineFrame(f"No {self.tv_list_title} games", "Add them on the setup page")
        index = min(self.tv_item_index, len(options) - 1)
        return TvListFrame(options[index][1], index, len(options), title=self.tv_list_title)

    @property
    def bluetooth_device_options(self) -> list[tuple[str, str]]:
        return [("", "Back"), *self.bluetooth_devices]

    def render_volume(self) -> VolumeFrame:
        return VolumeFrame(self.volume_percent, muted=self.volume_percent <= 0)

    def tick_overlay(self, seconds: int = 1) -> None:
        self.volume_overlay_remaining = max(0, self.volume_overlay_remaining - seconds)

    def tick_title_scroll(self, steps: int = 1) -> None:
        if self.screen != Screen.PLAYING or not self.session:
            return
        self.title_scroll_position = max(0, self.title_scroll_position + steps)

    def tick_home_return_timeout(
        self,
        elapsed_seconds: float,
        timeout_seconds: float = HOME_RETURN_TIMEOUT_SECONDS,
    ) -> bool:
        if self.screen != Screen.LIBRARY or self.session is None or not self.is_playing:
            self.home_return_elapsed = 0.0
            return False
        self.home_return_elapsed += max(0.0, elapsed_seconds)
        if self.home_return_elapsed < timeout_seconds:
            return False
        self.home_return_elapsed = 0.0
        self.playing_action_index = PLAYING_PLAY_INDEX
        self.reset_title_scroll()
        self.screen = Screen.PLAYING
        return True

    def show_sleep_confirmation(self, countdown_seconds: int = 30) -> None:
        self.sleep_confirm_seconds = max(0, countdown_seconds)
        self.playing_action_index = PLAYING_PLAY_INDEX
        self.screen = Screen.SLEEP_CONFIRM

    def update_sleep_confirmation(self, countdown_seconds: int) -> None:
        if self.screen == Screen.SLEEP_CONFIRM:
            self.sleep_confirm_seconds = max(0, countdown_seconds)

    def dismiss_sleep_confirmation(self) -> None:
        if self.screen == Screen.SLEEP_CONFIRM:
            self.screen = Screen.PLAYING if self.session is not None else Screen.LIBRARY

    def tick_section_letter(
        self,
        elapsed_seconds: float,
        hold_seconds: float = SECTION_LETTER_HOLD_SECONDS,
        fade_seconds: float = SECTION_LETTER_FADE_SECONDS,
    ) -> None:
        if not self.section_letter:
            return

        self._section_letter_elapsed += max(0.0, elapsed_seconds)
        if self._section_letter_elapsed <= hold_seconds:
            self.section_letter_fill = SECTION_LETTER_MAX_FILL
            return

        if fade_seconds <= 0:
            self.clear_section_letter()
            return

        fade_elapsed = self._section_letter_elapsed - hold_seconds
        if fade_elapsed >= fade_seconds:
            self.clear_section_letter()
            return

        progress = fade_elapsed / fade_seconds
        self.section_letter_fill = round(SECTION_LETTER_MAX_FILL * (1.0 - progress))

    def update_title_scroll(
        self,
        elapsed_seconds: float,
        delay_seconds: float,
        pixels_per_second: float,
    ) -> None:
        if self.screen != Screen.PLAYING or not self.session:
            self.reset_title_scroll()
            return

        chapter_text = self.playing_chapter_text
        if chapter_text != self._title_scroll_subject:
            self.reset_title_scroll(chapter_text)

        self._title_scroll_elapsed += max(0.0, elapsed_seconds)
        if self._title_scroll_elapsed < delay_seconds:
            self.title_scroll_position = 0
            return

        active_seconds = self._title_scroll_elapsed - delay_seconds
        self.title_scroll_position = max(0, round(active_seconds * pixels_per_second))

    def reset_title_scroll(self, subject: str = "") -> None:
        self.title_scroll_position = 0
        self._title_scroll_elapsed = 0.0
        self._title_scroll_subject = subject

    def show_section_letter(self) -> None:
        if not self.books:
            self.clear_section_letter()
            return
        book = self.books[self.book_index]
        self.section_letter = (
            author_section_letter(book.author)
            if self.library_sort_mode == LIBRARY_SORT_AUTHOR
            else title_section_letter(book.display_title)
        )
        self.section_letter_fill = SECTION_LETTER_MAX_FILL
        self._section_letter_elapsed = 0.0

    def clear_section_letter(self) -> None:
        self.section_letter = ""
        self.section_letter_fill = 0
        self._section_letter_elapsed = 0.0

    def jump_chapter(self, direction: int) -> list[MenuCommand]:
        """Go straight to the previous or next chapter. Nothing happens before the first or after the last, but in a book
        with one chapter (or none listed) "previous" goes back to the beginning."""
        if not self.session:
            return []
        if len(self.chapters) <= 1:
            if direction >= 0:
                return []
            self.current_time = 0.0
            return [MenuCommand(CommandType.SEEK_CHAPTER, chapter_index=0, seek_time=0.0)]
        current_index = self.current_chapter_index
        next_index = min(max(current_index + direction, 0), len(self.chapters) - 1)
        if next_index == current_index:
            return []
        chapter = self.chapters[next_index]
        self.current_time = chapter.start
        return [MenuCommand(CommandType.SEEK_CHAPTER, chapter_index=next_index, seek_time=chapter.start)]

    @property
    def chapters(self) -> list[Chapter]:
        if not self.session:
            return []
        return self.session.chapters

    @property
    def current_chapter_index(self) -> int:
        for index, chapter in enumerate(self.chapters):
            if chapter.start <= self.current_time < chapter.end:
                return index
        return max(0, len(self.chapters) - 1)

    @property
    def current_chapter(self) -> Chapter:
        if not self.chapters:
            return Chapter(index=1, title="Chapter", start=0, end=0)
        return self.chapters[self.current_chapter_index]

    @property
    def playing_action(self) -> str:
        return PLAYING_ACTIONS[self.playing_action_index]

    @property
    def action_row(self) -> str:
        actions = list(self.playing_actions)
        actions[self.playing_action_index] = f"[{actions[self.playing_action_index]}]"
        return " ".join(actions)

    @property
    def playing_actions(self) -> tuple[str, str, str, str]:
        actions = PLAYING_ACTIONS.copy()
        actions[PLAYING_PLAY_INDEX] = "Pause" if self.is_playing else "Play"
        return tuple(actions)

    @property
    def playing_chapter_text(self) -> str:
        if not self.session:
            return ""
        return self.current_chapter.title

    @property
    def remaining_text(self) -> str:
        if not self.session:
            return ""
        # What is left of a book, but of the song that plays.
        end = self.current_chapter.end if self.session.is_music else self.session.duration
        remaining = max(0, end - self.current_time)
        return f"-{format_time(remaining)}"

    @property
    def resume_options(self) -> tuple[str, ...]:
        if not self.books:
            return ("Home",)
        if self.books[self.book_index].has_play_history:
            return ("Home", "Continue", "Start over")
        return ("Home", "Start")

    @property
    def default_resume_choice_index(self) -> int:
        return 1 if len(self.resume_options) > 1 else 0


def wrap_index(index: int, count: int) -> int:
    if count <= 0:
        return 0
    return index % count


def clamp(value: int, minimum: int, maximum: int) -> int:
    return min(max(value, minimum), maximum)


def volume_bar(percent: int, width: int = 12) -> str:
    percent = clamp(percent, 0, 100)
    filled = round((percent / 100) * width)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def author_line(author: str) -> str:
    author = author.strip()
    return f"By {author}" if author else ""


def spoken_playing_action(action: str) -> str:
    return {
        "Prev": "Previous chapter",
        "Next": "Next chapter",
    }.get(action, action)


def shorten_device_name(name: str, max_chars: int = BLUETOOTH_DEVICE_NAME_MAX_CHARS) -> str:
    clean = " ".join(name.split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 3)].rstrip() + "..."


def title_section_letter(title: str) -> str:
    words = title_words(title)
    for word in words:
        if word.lower() not in IGNORED_TITLE_PREFIX_WORDS:
            return section_letter_for_word(word)
    if words:
        return section_letter_for_word(words[0])
    return "#"


def title_sort_text(title: str) -> str:
    words = title_words(title)
    sortable_words = list(words)
    while sortable_words and sortable_words[0].lower() in IGNORED_TITLE_PREFIX_WORDS:
        sortable_words.pop(0)
    if not sortable_words:
        sortable_words = words
    return " ".join(sortable_words).casefold()


def author_sort_text(author: str) -> str:
    clean_author = " ".join(author.split())
    if not clean_author:
        return ""
    primary_author = re.split(r"\s*(?:,|;|&|\band\b)\s*", clean_author, maxsplit=1, flags=re.IGNORECASE)[0]
    name_parts = primary_author.split()
    if not name_parts:
        return ""
    last_name = name_parts[-1].strip(".,")
    given_names = " ".join(name_parts[:-1])
    return f"{last_name} {given_names}".strip().casefold()


def author_section_letter(author: str) -> str:
    sort_text = author_sort_text(author)
    return section_letter_for_word(sort_text) if sort_text else "#"


def title_words(title: str) -> list[str]:
    words: list[str] = []
    current: list[str] = []
    for character in title.strip():
        if character.isalnum():
            current.append(character)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def section_letter_for_word(word: str) -> str:
    first = word[0]
    if first.isdigit():
        return "#"
    return first.upper()


def book_is_podcast(book: Book) -> bool:
    return book.id.startswith("podcast:")


def power_off_resume_time(current_time: float) -> float:
    return max(0.0, current_time - POWER_OFF_RESUME_REWIND_SECONDS)


def marquee_text(text: str, width: int, position: int = 0, gap: int = 3) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    padded = text + " " * gap
    position = position % len(padded)
    doubled = padded + padded
    return doubled[position : position + width]


def marquee_cycle_length(text: str, width: int, gap: int = 3) -> int:
    if len(text) <= width:
        return 1
    return len(text) + gap


def format_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
