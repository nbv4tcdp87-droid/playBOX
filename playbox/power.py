from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file


SHUTDOWN_REQUEST_NAME = "shutdown-request"
# How long "Shutting down" stays on screen before systemd is asked to power off.
SHUTDOWN_DISPLAY_SECONDS = 3.0
# A real shutdown stops this service within seconds. Still running this long after the
# request means nothing acted on it.
SHUTDOWN_GIVE_UP_SECONDS = 30.0


def shutdown_request_path() -> Path:
    configured = os.environ.get("PLAYBOX_SHUTDOWN_REQUEST_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / SHUTDOWN_REQUEST_NAME


def current_boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def system_is_shutting_down(runner=subprocess.run) -> bool:
    """True while systemd is on its way down. A slow shutdown is not a failed one."""
    try:
        result = runner(
            ["systemctl", "is-system-running"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.stdout.strip() == "stopping"


def request_poweroff(reason: str, now: float | None = None) -> None:
    """Ask for the player to be powered off.

    The display service runs as an ordinary user, so it cannot power the Pi off itself. It writes
    this file instead, and a root-owned systemd path unit (playbox-poweroff.path)
    watching it runs deploy/playbox-poweroff, which powers off only for a request
    that is fresh and from this boot (so installs, resets, or anything else that merely touches the
    file cannot power the player off). When already running as root, power off directly.
    """
    path = shutdown_request_path()
    ensure_storage_directory(path.parent)
    path.write_text(
        json.dumps(
            {
                "reason": reason,
                "requested_at": time.time() if now is None else now,
                "boot_id": current_boot_id(),
                "monotonic": time.monotonic(),
            }
        ),
        encoding="utf-8",
    )
    finalize_storage_file(path)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        subprocess.run(["systemctl", "--no-block", "poweroff"], check=False)


@dataclass
class ShutdownController:
    """Tracks one shutdown from "button pressed" to "systemd has been asked"."""

    reason: str = ""
    started_at: float = 0.0
    requested_at: float = 0.0

    @property
    def active(self) -> bool:
        return bool(self.reason)

    def begin(self, reason: str, now: float) -> bool:
        """Start shutting down. Returns False when a shutdown is already under way."""
        if self.active:
            return False
        self.reason = reason
        self.started_at = now
        self.requested_at = 0.0
        return True

    def ready_to_request(self, now: float) -> bool:
        return self.active and self.requested_at == 0.0 and now - self.started_at >= SHUTDOWN_DISPLAY_SECONDS

    def mark_requested(self, now: float) -> None:
        self.requested_at = now

    def gave_up(self, now: float) -> bool:
        return self.requested_at > 0.0 and now - self.requested_at >= SHUTDOWN_GIVE_UP_SECONDS

    def reset(self) -> None:
        self.reason = ""
        self.started_at = 0.0
        self.requested_at = 0.0
