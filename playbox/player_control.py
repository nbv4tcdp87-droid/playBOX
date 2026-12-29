from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable

from .storage import ensure_storage_directory, finalize_storage_file


STATE_DIR = Path.home() / ".local" / "state" / "playbox"
STATUS_PATH = STATE_DIR / "web-player-status.json"
COMMANDS_PATH = STATE_DIR / "web-player-commands.json"
# The setup page's "Play now" button has a file of its own: one request, replaced by the next. It is not a
# line in the commands list because the display service polls the list by reading and rewriting it, while this
# one is polled with a single stat and only read when it has changed (see PlayNowWatcher).
PLAY_NOW_PATH = STATE_DIR / "web-play-now.json"
# What a request can ask for: preloaded audio, an Audiobookshelf book, an album or playlist, a game or a video on the TV.
PLAY_NOW_KINDS = ("audio", "book", "music", "game", "video")
# A request that has waited longer than this is not acted on: the person who pressed the button has moved on.
PLAY_NOW_MAX_AGE_SECONDS = 30.0
MAX_PLAY_NOW_TARGET_CHARS = 1024
# Audiobookshelf ids are letters, digits, "_" and "-" (the same rule local_media.download_dir_for_item applies).
_BOOK_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PLAY_NOW_LOCK = threading.Lock()


@dataclass(frozen=True)
class WebPlayerStatus:
    title: str = ""
    author: str = ""
    current_time: float = 0
    duration: float = 0
    is_playing: bool = False
    volume_percent: int = 50
    muted: bool = False
    updated_at: float = 0

    @property
    def has_session(self) -> bool:
        return bool(self.title.strip())


@dataclass(frozen=True)
class WebPlayerCommand:
    action: str
    value: int | None = None
    id: str = ""
    created_at: float = 0


@dataclass(frozen=True)
class PlayNowRequest:
    """Start this item now, as if a card for it had been tapped. `id` only ever goes up."""

    id: int
    kind: str
    target: str
    created_at: float


def save_web_player_status(status: WebPlayerStatus) -> None:
    path = status_path()
    ensure_storage_directory(path.parent)
    data = asdict(status)
    data["updated_at"] = time.time()
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    finalize_storage_file(path)


class StatusPublisher:
    """Saves the web player status, but not more often than it can have changed.

    The display service used to rewrite the status file on every screen refresh, a few times a
    second. The setup page adds the status's age to the playing position, so a position written once
    a second is as good, and every write is a file rewrite on the SD card and some work for a slow
    CPU. A change to anything but the position (title, playing or paused, volume, mute) is written at
    once, and so is anything the caller forces, such as the result of a button press.
    """

    def __init__(
        self,
        moving_seconds: float = 1.0,
        idle_seconds: float = 5.0,
        clock=time.monotonic,
        save=None,
    ) -> None:
        self.moving_seconds = moving_seconds
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.save = save or save_web_player_status
        self._last: WebPlayerStatus | None = None
        self._last_at = 0.0

    def publish(self, status: WebPlayerStatus, force: bool = False) -> bool:
        """Save the status if it is due. Returns True when it was written."""
        now = self.clock()
        last = self._last
        if not force and last is not None:
            if status == last:
                due = self.idle_seconds
            elif replace(status, current_time=last.current_time) == last:
                due = self.moving_seconds
            else:
                due = 0.0
            if now - self._last_at < due:
                return False
        self.save(status)
        self._last = status
        self._last_at = now
        return True


def load_web_player_status() -> WebPlayerStatus:
    try:
        data = json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return WebPlayerStatus()

    return WebPlayerStatus(
        title=str(data.get("title", "")),
        author=str(data.get("author", "")),
        current_time=float(data.get("current_time") or 0),
        duration=float(data.get("duration") or 0),
        is_playing=bool(data.get("is_playing")),
        volume_percent=clamp_int(data.get("volume_percent"), 0, 100, 50),
        muted=bool(data.get("muted")),
        updated_at=float(data.get("updated_at") or 0),
    )


def queue_web_player_command(action: str, value: int | None = None) -> WebPlayerCommand:
    command = WebPlayerCommand(
        action=action,
        value=value,
        id=uuid.uuid4().hex,
        created_at=time.time(),
    )
    commands = read_command_data()
    commands.append(asdict(command))
    write_command_data(commands)
    return command


# A web command older than this was left behind while the display service was not running (a crash, or the player was
# powered off before it could act). Running it at the next start would, for "shutdown", switch the player off again
# the moment it came back, so it is dropped.
STALE_WEB_COMMAND_SECONDS = 120.0


# What an emptied command file holds: json.dumps([]), two bytes. Anything a command was added to is longer.
EMPTY_COMMAND_FILE_BYTES = 2


def consume_web_player_commands(now: float | None = None) -> list[WebPlayerCommand]:
    # The display service calls this on every pass of its loop, about seven times a second, so the usual answer
    # (nothing waiting) must cost one stat and no write: it used to read the file and write "[]" back every time,
    # which kept the SD card and the CPU busy all day on a player nobody was touching. A file caught half-written
    # by the setup page looks empty here and is picked up on the next pass.
    try:
        if commands_path().stat().st_size <= EMPTY_COMMAND_FILE_BYTES:
            return []
    except OSError:
        return []
    moment = time.time() if now is None else now
    commands = [
        WebPlayerCommand(
            action=str(item.get("action", "")),
            value=item.get("value") if isinstance(item.get("value"), int) else None,
            id=str(item.get("id", "")),
            created_at=float(item.get("created_at") or 0),
        )
        for item in read_command_data()
        if isinstance(item, dict)
    ]
    write_command_data([])
    return [
        command
        for command in commands
        if command.action and not (command.created_at and moment - command.created_at > STALE_WEB_COMMAND_SECONDS)
    ]


def read_command_data() -> list[dict[str, Any]]:
    try:
        data = json.loads(commands_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def write_command_data(commands: list[dict[str, Any]]) -> None:
    path = commands_path()
    ensure_storage_directory(path.parent)
    path.write_text(json.dumps(commands, indent=2), encoding="utf-8")
    finalize_storage_file(path)


def valid_book_id(text: object) -> bool:
    return isinstance(text, str) and _BOOK_ID_PATTERN.fullmatch(text) is not None


def valid_play_now_target(kind: object, target: object) -> bool:
    """Whether `target` is shaped like something `kind` can name. The strings come from a web form, so this keeps
    odd ones out of the file; whether the item is really there is checked by the code that plays it."""
    if kind not in PLAY_NOW_KINDS or not isinstance(target, str):
        return False
    if not target or len(target) > MAX_PLAY_NOW_TARGET_CHARS or "\x00" in target:
        return False
    if kind == "book":
        return valid_book_id(target)
    # audio, game and video are places inside a folder: never absolute, never a way out of it
    return not target.startswith(("/", "\\")) and ".." not in target.replace("\\", "/").split("/")


def parse_play_now(data: object) -> PlayNowRequest | None:
    """The request a file holds, or None when it is not a well-formed one."""
    if not isinstance(data, dict):
        return None
    kind, target = data.get("kind"), data.get("target")
    request_id, created_at = data.get("id"), data.get("created_at")
    if not valid_play_now_target(kind, target):
        return None
    if isinstance(request_id, bool) or not isinstance(request_id, int) or request_id <= 0:
        return None
    if isinstance(created_at, bool) or not isinstance(created_at, (int, float)) or not math.isfinite(created_at):
        return None
    return PlayNowRequest(id=request_id, kind=str(kind), target=str(target), created_at=float(created_at))


def read_play_now(path: Path | None = None) -> PlayNowRequest | None:
    try:
        data = json.loads((path or play_now_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return parse_play_now(data)


def queue_play_now(kind: str, target: str, now: float | None = None) -> PlayNowRequest:
    """Leave a "Play now" request for the display service. Raises ValueError for a kind or target that cannot be one.

    The file is replaced in one step (written beside it, then renamed), so the display service never reads half
    of one. Like the other files the setup page writes it is handed to the player's user, because the page runs as root.
    The id is the time in nanoseconds, but always one more than the request it replaces, so it never goes back even
    if the clock does.
    """
    if not valid_play_now_target(kind, target):
        raise ValueError("That cannot be played from here.")
    path = play_now_path()
    created_at = time.time() if now is None else now
    with _PLAY_NOW_LOCK:
        previous = read_play_now(path)
        request_id = max(int(created_at * 1_000_000_000), (previous.id if previous else 0) + 1)
        request = PlayNowRequest(id=request_id, kind=kind, target=target, created_at=created_at)
        ensure_storage_directory(path.parent)
        temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temporary_path.write_text(json.dumps(asdict(request)), encoding="utf-8")
            finalize_storage_file(temporary_path)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
    return request


class PlayNowWatcher:
    """Hands the display service each "Play now" request once, if it is fresh.

    Its cost matters: poll() runs on every pass of a loop that has a single slow core. When nothing is waiting it
    is one `stat`; the file is opened only when its size, time or identity has changed. A request is acted on
    when it is new (its id is above the last one seen), was made after this service started (what is in the file
    from before a restart or reboot is old news, so a button pressed while the player was off does not start
    something at the next boot) and is not older than `max_age` seconds.
    """

    def __init__(
        self,
        path: Path | None = None,
        clock: Callable[[], float] = time.time,
        max_age: float = PLAY_NOW_MAX_AGE_SECONDS,
    ) -> None:
        self.path = path or play_now_path()
        self.clock = clock
        self.max_age = max_age
        self.started_at = clock()
        self._signature: tuple[int, int, int] | None = None
        self._last_id = 0

    def poll(self) -> PlayNowRequest | None:
        try:
            info = os.stat(self.path)
        except OSError:
            self._signature = None
            return None
        signature = (info.st_mtime_ns, info.st_size, info.st_ino)
        if signature == self._signature:
            return None
        self._signature = signature
        request = read_play_now(self.path)
        if request is None or request.id <= self._last_id:
            return None
        self._last_id = request.id
        if request.created_at < self.started_at or self.clock() - request.created_at > self.max_age:
            return None
        return request


def status_path() -> Path:
    configured_path = os.environ.get("PLAYBOX_WEB_STATUS_PATH", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    if configured_dir:
        return Path(configured_dir).expanduser() / STATUS_PATH.name
    return STATUS_PATH


def commands_path() -> Path:
    configured_path = os.environ.get("PLAYBOX_WEB_COMMANDS_PATH", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    if configured_dir:
        return Path(configured_dir).expanduser() / COMMANDS_PATH.name
    return COMMANDS_PATH


def play_now_path() -> Path:
    configured_path = os.environ.get("PLAYBOX_WEB_PLAY_NOW_PATH", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    if configured_dir:
        return Path(configured_dir).expanduser() / PLAY_NOW_PATH.name
    return PLAY_NOW_PATH


def clamp_int(value: object, minimum: int, maximum: int, fallback: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return fallback
    return min(max(parsed, minimum), maximum)
