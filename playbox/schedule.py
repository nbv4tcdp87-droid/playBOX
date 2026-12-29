from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Callable


# Monday-first, matching date.weekday().
DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
    "sun": "Sunday",
}
WEEKDAY_ABBREVIATIONS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DEFAULT_QUIET_START = "20:00"
DEFAULT_QUIET_END = "05:00"
MINUTES_PER_DAY = 24 * 60
MAX_CHAINED_WINDOWS = 16
_CLOCK_PATTERN = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")


def parse_clock(value: object) -> int | None:
    """Minutes after midnight for "H:MM" or "HH:MM" (an optional ":SS" is ignored), else None."""
    match = _CLOCK_PATTERN.match(str(value or "").strip())
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def clock_text(minutes: int) -> str:
    """"HH:MM" as used in config and in HTML time inputs."""
    hour, minute = divmod(minutes % MINUTES_PER_DAY, 60)
    return f"{hour:02d}:{minute:02d}"


def format_clock(minutes: int) -> str:
    """12-hour display such as "5:00 AM"."""
    hour, minute = divmod(minutes % MINUTES_PER_DAY, 60)
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def normalized_clock(value: object, fallback: str) -> str:
    minutes = parse_clock(value)
    return clock_text(minutes) if minutes is not None else fallback


@dataclass(frozen=True)
class QuietDay:
    """One day's quiet window. It starts on this day and, when the end is at or before the start,
    runs into the next day; equal start and end block a full 24 hours."""

    enabled: bool = False
    start: str = DEFAULT_QUIET_START
    end: str = DEFAULT_QUIET_END

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", normalized_clock(self.start, DEFAULT_QUIET_START))
        object.__setattr__(self, "end", normalized_clock(self.end, DEFAULT_QUIET_END))

    @property
    def start_minutes(self) -> int:
        return parse_clock(self.start) or 0

    @property
    def length_minutes(self) -> int:
        return (parse_clock(self.end) - self.start_minutes) % MINUTES_PER_DAY or MINUTES_PER_DAY


def default_quiet_days() -> dict[str, QuietDay]:
    return {key: QuietDay() for key in DAY_KEYS}


@dataclass(frozen=True)
class QuietHours:
    enabled: bool = False
    days: dict[str, QuietDay] = field(default_factory=default_quiet_days)


def quiet_hours_from_json(value: object) -> QuietHours:
    if not isinstance(value, dict):
        return QuietHours()
    days = default_quiet_days()
    saved_days = value.get("days")
    if isinstance(saved_days, dict):
        for key in DAY_KEYS:
            saved = saved_days.get(key)
            if isinstance(saved, dict):
                days[key] = QuietDay(
                    enabled=bool(saved.get("enabled", False)),
                    start=str(saved.get("start", DEFAULT_QUIET_START)),
                    end=str(saved.get("end", DEFAULT_QUIET_END)),
                )
    return QuietHours(enabled=bool(value.get("enabled", False)), days=days)


@dataclass(frozen=True)
class QuietStatus:
    blocked: bool = False
    # When playback is allowed again; None when blocked around the clock with no end in sight.
    until: datetime | None = None


def window_start(owner: datetime, day: QuietDay) -> datetime:
    return datetime.combine(owner.date(), time(day.start_minutes // 60, day.start_minutes % 60))


def windows_covering(hours: QuietHours, moment: datetime) -> list[tuple[datetime, datetime]]:
    """Quiet windows containing `moment` (naive local time). A window lasts at most 24 hours, so only
    the ones starting today or yesterday can cover it."""
    covering = []
    for days_back in (0, 1):
        owner = moment - timedelta(days=days_back)
        day = hours.days[DAY_KEYS[owner.weekday()]]
        if not day.enabled:
            continue
        start = window_start(owner, day)
        end = start + timedelta(minutes=day.length_minutes)
        if start <= moment < end:
            covering.append((start, end))
    return covering


def quiet_status(hours: QuietHours, now: datetime) -> QuietStatus:
    if not hours.enabled:
        return QuietStatus()
    moment = now
    for _ in range(MAX_CHAINED_WINDOWS):
        covering = windows_covering(hours, moment)
        if not covering:
            return QuietStatus(True, moment) if moment != now else QuietStatus()
        # Back-to-back or overlapping windows (for example two all-day blocks) form one stretch.
        moment = max(end for _start, end in covering)
    return QuietStatus(True, None)


def next_quiet_start(hours: QuietHours, now: datetime) -> datetime | None:
    if not hours.enabled:
        return None
    starts = []
    for days_ahead in range(8):
        owner = now + timedelta(days=days_ahead)
        day = hours.days[DAY_KEYS[owner.weekday()]]
        if day.enabled and window_start(owner, day) > now:
            starts.append(window_start(owner, day))
    return min(starts) if starts else None


def format_moment(moment: datetime, now: datetime, always_include_day: bool = False) -> str:
    """"5:00 AM" when it is less than a day away, otherwise "Mon 5:00 AM"."""
    clock = format_clock(moment.hour * 60 + moment.minute)
    if always_include_day or moment - now >= timedelta(hours=24):
        return f"{WEEKDAY_ABBREVIATIONS[moment.weekday()]} {clock}"
    return clock


class QuietHoursGuard:
    """Holds the schedule the player currently enforces and answers "is playback allowed right now?".

    The loop swaps in a new immutable QuietHours whenever the saved config changes; readers on other
    threads see either the old or the new one. The clock is read on every query.
    """

    def __init__(
        self,
        hours: QuietHours | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.hours = hours or QuietHours()
        self.clock = clock

    def update(self, hours: QuietHours) -> None:
        self.hours = hours

    def status(self) -> QuietStatus:
        return quiet_status(self.hours, self.clock())
