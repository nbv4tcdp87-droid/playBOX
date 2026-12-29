"""Can stop the setup page while a game or video plays, and starts it again afterwards. Off unless asked for.

The Pi Zero 2 W has 512 MB of memory, and an emulator or a video player wants most of what is left. The setup web page
(which also looks after Wi-Fi and the setup hotspot) and the proxy that answers on port 80 are two small Python programs
that use some of it. Since 11 December 2026 they are LEFT RUNNING during a game or video, so the player can be controlled
remotely at all times (the page refuses the heavy jobs itself while something plays: see `tv_activity`). Setting
`PLAYBOX_TV_STOP_SETUP_PAGE=1` in the display service's environment brings the old behaviour back: they are stopped for
the game's duration and started again when it ends.

Stopping a system service needs root, and the display service runs as the player's user. The installer (`--with-tv`) allows
that user to run exactly these `systemctl start` and `systemctl stop` commands, and nothing else, through sudo. Without
that permission nothing is stopped and TV mode works as before.

Safety: a marker file records what was stopped. If the display service is restarted or crashes while a game is running,
the next start reads the marker and starts the services again (this also puts back what an earlier version stopped).
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Callable, Sequence

from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file

# Stopped in this order; started again in the opposite order (the page first, then the proxy in front of it).
STOPPABLE_UNITS = (
    "playbox-port80-forward.service",
    "playbox-setup.service",
)
SYSTEMCTL = "/usr/bin/systemctl"
MARKER_NAME = "tv-services-paused.json"
COMMAND_TIMEOUT_SECONDS = 30.0
STOP_SETUP_PAGE_ENV = "PLAYBOX_TV_STOP_SETUP_PAGE"  # "1" stops the setup page during TV mode
_LOCK = threading.Lock()

Runner = Callable[[Sequence[str]], int]


def run_command(argv: Sequence[str]) -> int:
    try:
        return subprocess.run(
            list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT_SECONDS
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def marker_path() -> Path:
    configured = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    return (Path(configured).expanduser() if configured else STATE_DIR) / MARKER_NAME


def is_active(unit: str, runner: Runner = run_command) -> bool:
    return runner(["systemctl", "is-active", "--quiet", unit]) == 0


def control(action: str, unit: str, runner: Runner = run_command) -> bool:
    return runner(["sudo", "-n", SYSTEMCTL, action, unit]) == 0


def read_marker() -> list[str]:
    try:
        data = json.loads(marker_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    units = data.get("units") if isinstance(data, dict) else None
    return [unit for unit in units if unit in STOPPABLE_UNITS] if isinstance(units, list) else []


def write_marker(units: list[str]) -> None:
    path = marker_path()
    try:
        if units:
            ensure_storage_directory(path.parent)
            path.write_text(json.dumps({"units": units}), encoding="utf-8")
            finalize_storage_file(path)
        else:
            path.unlink(missing_ok=True)
    except OSError as error:
        print(f"Could not record the stopped services: {error}")


def pause_background_services(runner: Runner = run_command, environ: dict | None = None) -> list[str]:
    """Stop the setup page and its port 80 proxy, when asked to. Returns the units that were stopped (empty if none)."""
    if (environ if environ is not None else os.environ).get(STOP_SETUP_PAGE_ENV, "") != "1":
        return []
    with _LOCK:
        stopped: list[str] = []
        for unit in STOPPABLE_UNITS:
            if not is_active(unit, runner):
                continue
            # The marker is written BEFORE stopping, so a crash in between still leads to a restart.
            write_marker([*stopped, unit])
            if control("stop", unit, runner):
                stopped.append(unit)
            else:
                print(f"Could not stop {unit} for TV mode (is the sudo rule from the installer in place?)")
                write_marker(stopped)
        return stopped


def resume_background_services(runner: Runner = run_command) -> list[str]:
    """Start again whatever pause_background_services stopped. Returns the units that were started."""
    with _LOCK:
        units = read_marker()
        started: list[str] = []
        failed: list[str] = []
        for unit in reversed(STOPPABLE_UNITS):
            if unit not in units:
                continue
            if control("start", unit, runner):
                started.append(unit)
            else:
                failed.append(unit)
                print(f"Could not start {unit} again after TV mode")
        write_marker(failed)
        return started


def pause_in_background(runner: Runner = run_command) -> threading.Thread:
    """pause_background_services on its own thread, so the service loop keeps listening to the knobs."""
    thread = threading.Thread(target=lambda: pause_background_services(runner), daemon=True)
    thread.start()
    return thread


def resume_in_background(runner: Runner = run_command) -> threading.Thread:
    thread = threading.Thread(target=lambda: resume_background_services(runner), daemon=True)
    thread.start()
    return thread
