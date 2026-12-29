"""What the TV is doing right now, shared between the display service (which runs it) and the setup page (a process of its own).

While a game or video plays the setup page stays up, so the player can be controlled from a phone or computer at all
times: restarted, shut down, or told to stop what is on the TV. But the Pi Zero 2 W has little to spare, so the page
refuses the heavy jobs (uploads, big downloads, Bluetooth scans and the like) until the game or video ends. To know when
that is, the display service leaves a small file here when a session starts and removes it when it ends, and the page
reads it.

A file can outlive what wrote it (a crash, the power going), so a record only counts while the display service that wrote
it is still running in the same boot. The display service also removes any old record when it starts.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file

ACTIVITY_NAME = "tv-activity.json"
BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
# The web command that asks the display service to end a game or video (see player_control.queue_web_player_command).
STOP_COMMAND = "stop_tv"
KINDS = ("game", "video")


@dataclass(frozen=True)
class TvActivity:
    kind: str  # "game" or "video"
    title: str
    since: float = 0.0

    @property
    def noun(self) -> str:
        return "game" if self.kind == "game" else "video"

    def describe(self) -> str:
        """For the page: "A video is playing on the TV: Toy Story 2." """
        shown = f": {self.title.strip()}" if self.title.strip() else ""
        sentence = f"A {self.noun} is playing on the TV{shown}"
        return sentence if sentence.endswith((".", "!", "?")) else sentence + "."  # "Super Mario Bros." needs no second dot


def busy_message(activity: TvActivity) -> str:
    """Why a heavy job is refused right now, in words for the person at the page."""
    return (
        f"{activity.describe()} Uploads, big downloads and other heavy jobs are switched off until it ends, "
        "so it does not stutter. Press Stop at the top of the page, or wait until it is over."
    )


def activity_path() -> Path:
    configured = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    return (Path(configured).expanduser() if configured else STATE_DIR) / ACTIVITY_NAME


def current_boot_id() -> str:
    try:
        return BOOT_ID_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""  # not Linux (a development machine): boots cannot be told apart


def pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, it is just not ours
    except OSError:
        return False
    return True


def publish(kind: str, title: str, pid: int | None = None, now: float | None = None) -> None:
    """Record that a game or video has started. Never raises: this is bookkeeping, and the game must start regardless."""
    path = activity_path()
    record = {
        "kind": kind if kind in KINDS else "video",
        "title": str(title)[:200],
        "pid": os.getpid() if pid is None else pid,
        "boot_id": current_boot_id(),
        "since": time.time() if now is None else now,
    }
    try:
        ensure_storage_directory(path.parent)
        path.write_text(json.dumps(record), encoding="utf-8")
        finalize_storage_file(path)
    except OSError as error:
        print(f"Could not record what the TV is doing: {error}")


def clear() -> None:
    try:
        activity_path().unlink(missing_ok=True)
    except OSError as error:
        print(f"Could not clear the TV record: {error}")


def read(
    is_running: Callable[[int], bool] = pid_is_running,
    boot_id: Callable[[], str] = current_boot_id,
) -> TvActivity | None:
    """The game or video playing now, or None (nothing is playing, or the record is a leftover)."""
    try:
        data = json.loads(activity_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        return None
    recorded_boot = str(data.get("boot_id") or "")
    now_boot = boot_id()
    if recorded_boot and now_boot and recorded_boot != now_boot:
        return None  # written before the last restart of the whole Pi
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    if not is_running(pid):
        return None  # the display service that wrote it is gone
    try:
        since = float(data.get("since") or 0.0)
    except (TypeError, ValueError):
        since = 0.0
    return TvActivity(kind=str(data["kind"]), title=str(data.get("title") or ""), since=since)
