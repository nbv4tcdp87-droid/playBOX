from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file


LOOP_STATS_NAME = "loop-stats.json"
# How much of the display loop's history each published sample covers.
LOOP_STATS_WINDOW_SECONDS = 5.0
# Longer than this between two screen refreshes is a stall, not a slow loop (the service was
# suspended, the clock was set, ...), and would only distort the statistics.
MAX_PLAUSIBLE_PERIOD_SECONDS = 30.0


@dataclass(frozen=True)
class LoopStats:
    """How long the display loop took between screen refreshes over the last few seconds."""

    updated_at: float
    window_seconds: float
    iterations: int
    avg_ms: float
    p95_ms: float
    max_ms: float


def loop_stats_path() -> Path:
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / LOOP_STATS_NAME


def publish_loop_stats(stats: LoopStats) -> None:
    path = loop_stats_path()
    ensure_storage_directory(path.parent)
    path.write_text(json.dumps(asdict(stats)), encoding="utf-8")
    finalize_storage_file(path)


def load_loop_stats(now: float | None = None, max_age_seconds: float = 30.0) -> LoopStats | None:
    """The latest published sample, or None if there is none or it is stale."""
    try:
        data = json.loads(loop_stats_path().read_text(encoding="utf-8"))
        stats = LoopStats(
            updated_at=float(data["updated_at"]),
            window_seconds=float(data["window_seconds"]),
            iterations=int(data["iterations"]),
            avg_ms=float(data["avg_ms"]),
            p95_ms=float(data["p95_ms"]),
            max_ms=float(data["max_ms"]),
        )
    except (OSError, KeyError, TypeError, ValueError):
        return None
    current = time.time() if now is None else now
    return stats if 0 <= current - stats.updated_at <= max_age_seconds else None


def percentile(sorted_values: list[float], fraction: float) -> float:
    """The value below which `fraction` of the (already sorted) values fall."""
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, int(round(fraction * (len(sorted_values) - 1)))))
    return sorted_values[index]


class LoopTimer:
    """Collects the time between display loop iterations and publishes a summary every few seconds.

    On a fast board the loop runs every 0.14 s plus its own work. On a slow one the work stretches
    that, and so does everything the loop waits for; this is how the stress test (and anyone
    curious) can see by how much without attaching a debugger.
    """

    def __init__(
        self,
        window_seconds: float = LOOP_STATS_WINDOW_SECONDS,
        publish: Callable[[LoopStats], None] = publish_loop_stats,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.window_seconds = window_seconds
        self.publish = publish
        self.wall_clock = wall_clock
        self._periods: list[float] = []
        self._window_started: float | None = None

    def record(self, period_seconds: float, now: float) -> LoopStats | None:
        """Note one iteration (`now` is the monotonic time it started). Returns a sample when one was published."""
        if self._window_started is None:
            self._window_started = now
        if 0.0 < period_seconds <= MAX_PLAUSIBLE_PERIOD_SECONDS:
            self._periods.append(period_seconds)
        if now - self._window_started < self.window_seconds:
            return None
        periods = sorted(self._periods)
        self._periods = []
        elapsed = now - self._window_started
        self._window_started = now
        if not periods:
            return None
        stats = LoopStats(
            updated_at=self.wall_clock(),
            window_seconds=round(elapsed, 2),
            iterations=len(periods),
            avg_ms=round(1000.0 * sum(periods) / len(periods), 1),
            p95_ms=round(1000.0 * percentile(periods, 0.95), 1),
            max_ms=round(1000.0 * periods[-1], 1),
        )
        try:
            self.publish(stats)
        except OSError as error:
            print(f"Loop timing could not be saved: {error}")
        return stats
