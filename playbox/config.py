from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .battery import (
    BATTERY_MODE_NONE,
    BATTERY_MODES,
    DEFAULT_CRITICAL_PERCENT,
    DEFAULT_GPIO_PIN,
    DEFAULT_LOW_PERCENT,
    FREE_GPIO_PINS,
    BatterySettings,
)
from .schedule import QuietHours, quiet_hours_from_json
from .storage import ensure_storage_directory, finalize_storage_file


CONFIG_DIR = Path.home() / ".config" / "playbox"
CONFIG_PATH = CONFIG_DIR / "config.json"
SCREEN_SAVER_PLAYBOX = "playbox"
SCREEN_SAVER_CLOCK = "clock"
SCREEN_SAVER_MODES = (SCREEN_SAVER_PLAYBOX, SCREEN_SAVER_CLOCK)  # the logo, or the clock
LIBRARY_SORT_TITLE = "title"
LIBRARY_SORT_AUTHOR = "author"
LIBRARY_SORT_MODES = (LIBRARY_SORT_TITLE, LIBRARY_SORT_AUTHOR)
DEFAULT_SLEEP_TIMER_MINUTES = 30
MIN_SLEEP_TIMER_MINUTES = 1
MAX_SLEEP_TIMER_MINUTES = 240
# Auto-clean: when the card runs low, the downloaded copies of books that were listened to all the
# way through are removed (see auto_clean.py). The setup page offers these amounts of free space.
AUTO_CLEAN_MIN_FREE_GB_CHOICES = (2, 3, 5, 10)
DEFAULT_AUTO_CLEAN_MIN_FREE_GB = 3
_CONFIG_LOCK = threading.RLock()

MAX_VOLUME_CHOICES = tuple(range(100, 15, -5))  # 100 (no limit) down to 20


@dataclass(frozen=True)
class PodcastConfig:
    url: str
    title: str = ""
    author: str = ""
    feed_url: str = ""
    book_id: str = ""


def default_podcasts() -> list[PodcastConfig]:
    return []


@dataclass
class AppConfig:
    server_url: str = ""
    token: str = ""
    refresh_token: str = ""
    library_id: str = ""
    username: str = ""
    jellyfin_url: str = ""
    jellyfin_token: str = ""
    jellyfin_user_id: str = ""
    jellyfin_username: str = ""
    jellyfin_device_id: str = ""  # tells the server's list of signed-in devices one player from another
    navidrome_url: str = ""
    navidrome_username: str = ""
    navidrome_salt: str = ""  # the token is the MD5 sum of the password and this
    navidrome_token: str = ""
    control_click_enabled: bool = True
    max_volume_percent: int = MAX_VOLUME_CHOICES[0]  # the loudest the Volume knob and the web slider will go
    spoken_navigation_enabled: bool = False
    library_sort_mode: str = LIBRARY_SORT_TITLE
    screen_saver_mode: str = SCREEN_SAVER_PLAYBOX
    sleep_timer_enabled: bool = False
    sleep_timer_minutes: int = DEFAULT_SLEEP_TIMER_MINUTES
    nfc_enabled: bool = False
    # TV mode: a parent can switch games and video off from the setup page; they then cannot be started from the menu or a card.
    games_enabled: bool = True
    video_enabled: bool = True
    # Off by default: removing something from the player is never a surprise a parent did not ask for.
    auto_clean_enabled: bool = False
    auto_clean_min_free_gb: int = DEFAULT_AUTO_CLEAN_MIN_FREE_GB
    podcasts: list[PodcastConfig] = field(default_factory=default_podcasts)
    quiet_hours: QuietHours = field(default_factory=QuietHours)
    quiet_password: str = ""  # a hash of the password that switches quiet hours on and off at the player (quiet_password.py)
    battery_mode: str = BATTERY_MODE_NONE
    battery_gpio_pin: int = DEFAULT_GPIO_PIN
    battery_gpio_active_low: bool = True
    battery_low_percent: int = DEFAULT_LOW_PERCENT
    battery_critical_percent: int = DEFAULT_CRITICAL_PERCENT

    @property
    def is_ready(self) -> bool:
        return bool(self.server_url.strip() and self.token.strip())

    @property
    def jellyfin_ready(self) -> bool:
        return bool(self.jellyfin_url and self.jellyfin_token and self.jellyfin_user_id)

    @property
    def navidrome_ready(self) -> bool:
        return bool(self.navidrome_url and self.navidrome_username and self.navidrome_token)

    @property
    def battery_settings(self) -> BatterySettings:
        low = valid_battery_low_percent(self.battery_low_percent)
        return BatterySettings(
            mode=valid_battery_mode(self.battery_mode),
            gpio_pin=valid_battery_gpio_pin(self.battery_gpio_pin),
            gpio_active_low=bool(self.battery_gpio_active_low),
            low_percent=low,
            critical_percent=valid_battery_critical_percent(self.battery_critical_percent, low),
        )


def load_config() -> AppConfig:
    with _CONFIG_LOCK:
        path = config_path()
        if not path.exists():
            return AppConfig()

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return AppConfig()

    return AppConfig(
        server_url=str(data.get("server_url", "")),
        token=str(data.get("token", "")),
        refresh_token=str(data.get("refresh_token", "")),
        library_id=str(data.get("library_id", "")),
        username=str(data.get("username", "")),
        jellyfin_url=str(data.get("jellyfin_url", "")),
        jellyfin_token=str(data.get("jellyfin_token", "")),
        jellyfin_user_id=str(data.get("jellyfin_user_id", "")),
        jellyfin_username=str(data.get("jellyfin_username", "")),
        jellyfin_device_id=str(data.get("jellyfin_device_id", "")),
        navidrome_url=str(data.get("navidrome_url", "")),
        navidrome_username=str(data.get("navidrome_username", "")),
        navidrome_salt=str(data.get("navidrome_salt", "")),
        navidrome_token=str(data.get("navidrome_token", "")),
        control_click_enabled=bool(data.get("control_click_enabled", True)),
        max_volume_percent=valid_max_volume_percent(data.get("max_volume_percent", MAX_VOLUME_CHOICES[0])),
        spoken_navigation_enabled=bool(data.get("spoken_navigation_enabled", False)),
        library_sort_mode=valid_library_sort_mode(str(data.get("library_sort_mode", ""))),
        screen_saver_mode=valid_screen_saver_mode(str(data.get("screen_saver_mode", ""))),
        sleep_timer_enabled=bool(data.get("sleep_timer_enabled", False)),
        sleep_timer_minutes=valid_sleep_timer_minutes(data.get("sleep_timer_minutes")),
        nfc_enabled=bool(data.get("nfc_enabled", False)),
        games_enabled=bool(data.get("games_enabled", True)),
        video_enabled=bool(data.get("video_enabled", True)),
        auto_clean_enabled=bool(data.get("auto_clean_enabled", False)),
        auto_clean_min_free_gb=valid_auto_clean_min_free_gb(data.get("auto_clean_min_free_gb")),
        podcasts=podcast_configs_from_json(data["podcasts"]) if "podcasts" in data else default_podcasts(),
        quiet_hours=quiet_hours_from_json(data.get("quiet_hours")),
        quiet_password=str(data.get("quiet_password", "")),
        battery_mode=valid_battery_mode(data.get("battery_mode")),
        battery_gpio_pin=valid_battery_gpio_pin(data.get("battery_gpio_pin")),
        battery_gpio_active_low=bool(data.get("battery_gpio_active_low", True)),
        battery_low_percent=valid_battery_low_percent(data.get("battery_low_percent")),
        battery_critical_percent=valid_battery_critical_percent(
            data.get("battery_critical_percent"),
            valid_battery_low_percent(data.get("battery_low_percent")),
        ),
    )


def save_config(config: AppConfig) -> None:
    with _CONFIG_LOCK:
        path = config_path()
        temporary_path = path.with_name(
            f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        ensure_storage_directory(path.parent)
        try:
            temporary_path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
            finalize_storage_file(temporary_path)
            temporary_path.replace(path)
            finalize_storage_file(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def saved_auth_tokens(server_url: str, username: str) -> tuple[str, str]:
    with _CONFIG_LOCK:
        config = load_config()
        if not same_login(config, server_url, username):
            return "", ""
        return config.token, config.refresh_token


def update_auth_tokens(
    server_url: str,
    username: str,
    token: str,
    refresh_token: str,
) -> bool:
    with _CONFIG_LOCK:
        config = load_config()
        if not same_login(config, server_url, username):
            return False
        if config.token == token and config.refresh_token == refresh_token:
            return True
        save_config(replace(config, token=token, refresh_token=refresh_token))
        return True


def same_login(config: AppConfig, server_url: str, username: str) -> bool:
    configured_server = config.server_url.strip().rstrip("/").casefold()
    expected_server = server_url.strip().rstrip("/").casefold()
    configured_username = config.username.strip().casefold()
    expected_username = username.strip().casefold()
    return configured_server == expected_server and configured_username == expected_username


def config_path() -> Path:
    configured_path = os.environ.get("PLAYBOX_CONFIG_PATH", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()

    configured_dir = os.environ.get("PLAYBOX_CONFIG_DIR", "").strip()
    if configured_dir:
        return Path(configured_dir).expanduser() / "config.json"

    return CONFIG_PATH


def valid_battery_mode(value: object) -> str:
    return value if value in BATTERY_MODES else BATTERY_MODE_NONE


def valid_battery_gpio_pin(value: object) -> int:
    try:
        pin = int(value)
    except (TypeError, ValueError):
        return DEFAULT_GPIO_PIN
    return pin if pin in FREE_GPIO_PINS else DEFAULT_GPIO_PIN


def valid_battery_low_percent(value: object) -> int:
    try:
        percent = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LOW_PERCENT
    return min(max(percent, 5), 50)


def valid_battery_critical_percent(value: object, low_percent: int) -> int:
    try:
        percent = int(value)
    except (TypeError, ValueError):
        percent = DEFAULT_CRITICAL_PERCENT
    return min(max(percent, 1), max(1, low_percent - 1))


def valid_screen_saver_mode(value: str) -> str:
    return value if value in SCREEN_SAVER_MODES else SCREEN_SAVER_PLAYBOX


def valid_library_sort_mode(value: str) -> str:
    return value if value in LIBRARY_SORT_MODES else LIBRARY_SORT_TITLE




def valid_max_volume_percent(value: object) -> int:
    """The nearest choice at or below `value`, so a hand-edited number never makes the limit louder than written."""
    try:
        percent = int(value)
    except (TypeError, ValueError, OverflowError):  # JSON can hold Infinity
        return MAX_VOLUME_CHOICES[0]
    return next((choice for choice in MAX_VOLUME_CHOICES if choice <= percent), MAX_VOLUME_CHOICES[-1])


def valid_sleep_timer_minutes(value: object) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SLEEP_TIMER_MINUTES
    return min(max(minutes, MIN_SLEEP_TIMER_MINUTES), MAX_SLEEP_TIMER_MINUTES)


def valid_auto_clean_min_free_gb(value: object) -> int:
    try:
        gigabytes = int(value)
    except (TypeError, ValueError, OverflowError):  # JSON can hold Infinity
        return DEFAULT_AUTO_CLEAN_MIN_FREE_GB
    return gigabytes if gigabytes in AUTO_CLEAN_MIN_FREE_GB_CHOICES else DEFAULT_AUTO_CLEAN_MIN_FREE_GB


def podcast_configs_from_json(value: object) -> list[PodcastConfig]:
    if not isinstance(value, list):
        return default_podcasts()

    podcasts: list[PodcastConfig] = []
    for item in value:
        if isinstance(item, str):
            url = item.strip()
            if url:
                podcasts.append(PodcastConfig(url=url))
            continue
        if not isinstance(item, dict):
            continue
        podcast = PodcastConfig(
            url=str(item.get("url", "")).strip(),
            title=str(item.get("title", "")).strip(),
            author=str(item.get("author", "")).strip(),
            feed_url=str(item.get("feed_url", "")).strip(),
            book_id=str(item.get("book_id", "")).strip(),
        )
        if podcast.url or podcast.feed_url:
            podcasts.append(podcast)
    return podcasts
