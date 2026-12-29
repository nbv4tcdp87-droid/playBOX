from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from playbox.config import AppConfig, load_config, save_config
from playbox.schedule import (
    DAY_KEYS,
    QuietDay,
    QuietHours,
    QuietHoursGuard,
    clock_text,
    default_quiet_days,
    format_clock,
    format_moment,
    next_quiet_start,
    parse_clock,
    quiet_hours_from_json,
    quiet_status,
)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """October 2026 moment. The 4th is a Sunday, so day 4 = Sunday, 5 = Monday ... 10 = Saturday, 11 = Sunday."""
    return datetime(2026, 10, day, hour, minute)


def hours_for(*days: str, start: str = "20:00", end: str = "05:00", enabled: bool = True) -> QuietHours:
    schedule = default_quiet_days()
    for key in days:
        schedule[key] = QuietDay(True, start, end)
    return QuietHours(enabled, schedule)


# 8 PM to 5 AM, Sunday through Thursday nights.
SCHOOL_NIGHTS = hours_for("sun", "mon", "tue", "wed", "thu")


class ClockTextTest(unittest.TestCase):
    def test_parse_clock_accepts_html_time_values_and_rejects_the_rest(self) -> None:
        self.assertEqual(parse_clock("20:00"), 1200)
        self.assertEqual(parse_clock("5:07"), 307)
        self.assertEqual(parse_clock("00:00"), 0)
        self.assertEqual(parse_clock("23:59:30"), 1439)
        for bad in ("", "24:00", "12:60", "noon", "1200", None, "12:5"):
            self.assertIsNone(parse_clock(bad), bad)

    def test_clock_formats(self) -> None:
        self.assertEqual(clock_text(307), "05:07")
        self.assertEqual(format_clock(0), "12:00 AM")
        self.assertEqual(format_clock(12 * 60), "12:00 PM")
        self.assertEqual(format_clock(17 * 60 + 5), "5:05 PM")
        self.assertEqual(format_clock(5 * 60), "5:00 AM")

    def test_format_moment_adds_the_weekday_only_when_a_day_or_more_away(self) -> None:
        now = at(4, 20, 30)  # Sunday 8:30 PM
        self.assertEqual(format_moment(at(5, 5), now), "5:00 AM")
        self.assertEqual(format_moment(at(6, 5), now), "Tue 5:00 AM")
        self.assertEqual(format_moment(at(5, 5), now, always_include_day=True), "Mon 5:00 AM")


class QuietDayTest(unittest.TestCase):
    def test_invalid_times_fall_back_to_defaults(self) -> None:
        day = QuietDay(True, "soon", "25:00")
        self.assertEqual((day.start, day.end), ("20:00", "05:00"))

    def test_length_wraps_past_midnight_and_equal_times_mean_a_full_day(self) -> None:
        self.assertEqual(QuietDay(True, "20:00", "05:00").length_minutes, 9 * 60)
        self.assertEqual(QuietDay(True, "12:00", "13:30").length_minutes, 90)
        self.assertEqual(QuietDay(True, "06:00", "06:00").length_minutes, 24 * 60)


class QuietStatusTest(unittest.TestCase):
    def test_sunday_to_thursday_nights_example(self) -> None:
        cases = [
            (at(4, 19, 59), False),  # Sunday just before 8 PM
            (at(4, 20, 0), True),  # Sunday 8 PM
            (at(5, 4, 59), True),  # Monday morning
            (at(5, 5, 0), False),  # Monday 5 AM: allowed again
            (at(5, 12, 0), False),  # Monday noon
            (at(8, 23, 0), True),  # Thursday night
            (at(9, 4, 0), True),  # Friday early morning belongs to Thursday night
            (at(9, 5, 0), False),
            (at(9, 20, 0), False),  # Friday night is free
            (at(10, 3, 0), False),  # Saturday early morning follows Friday night
            (at(10, 23, 0), False),  # Saturday night is free
            (at(11, 3, 0), False),  # Sunday early morning follows Saturday night
        ]
        for moment, blocked in cases:
            self.assertEqual(quiet_status(SCHOOL_NIGHTS, moment).blocked, blocked, moment)

    def test_blocked_status_says_when_playback_returns(self) -> None:
        self.assertEqual(quiet_status(SCHOOL_NIGHTS, at(4, 21)).until, at(5, 5))
        self.assertEqual(quiet_status(SCHOOL_NIGHTS, at(5, 2)).until, at(5, 5))
        self.assertEqual(quiet_status(SCHOOL_NIGHTS, at(8, 22)).until, at(9, 5))

    def test_master_switch_off_never_blocks(self) -> None:
        hours = hours_for("sun", "mon", enabled=False)
        self.assertFalse(quiet_status(hours, at(4, 22)).blocked)

    def test_a_same_day_window(self) -> None:
        hours = hours_for("tue", start="12:00", end="13:00")
        self.assertFalse(quiet_status(hours, at(6, 11, 59)).blocked)
        status = quiet_status(hours, at(6, 12, 30))
        self.assertEqual((status.blocked, status.until), (True, at(6, 13)))
        self.assertFalse(quiet_status(hours, at(6, 13)).blocked)

    def test_back_to_back_all_day_blocks_form_one_stretch(self) -> None:
        hours = hours_for("sun", "mon", start="00:00", end="00:00")
        status = quiet_status(hours, at(4, 12))
        self.assertEqual((status.blocked, status.until), (True, at(6, 0)))

    def test_overlapping_windows_use_the_latest_end(self) -> None:
        hours = QuietHours(
            True,
            {
                **default_quiet_days(),
                "mon": QuietDay(True, "20:00", "05:00"),
                "tue": QuietDay(True, "02:00", "10:00"),
            },
        )
        status = quiet_status(hours, at(6, 3))
        self.assertEqual((status.blocked, status.until), (True, at(6, 10)))

    def test_every_day_blocked_all_day_never_ends(self) -> None:
        hours = hours_for(*DAY_KEYS, start="00:00", end="00:00")
        status = quiet_status(hours, at(4, 12))
        self.assertEqual((status.blocked, status.until), (True, None))

    def test_next_quiet_start(self) -> None:
        self.assertEqual(next_quiet_start(SCHOOL_NIGHTS, at(4, 10)), at(4, 20))
        self.assertEqual(next_quiet_start(SCHOOL_NIGHTS, at(5, 12)), at(5, 20))
        self.assertEqual(next_quiet_start(SCHOOL_NIGHTS, at(9, 21)), at(11, 20))  # Friday night -> Sunday
        self.assertIsNone(next_quiet_start(hours_for(), at(4, 10)))
        self.assertIsNone(next_quiet_start(hours_for("sun", enabled=False), at(4, 10)))

    def test_guard_follows_its_clock_and_updates(self) -> None:
        now = [at(4, 19)]
        guard = QuietHoursGuard(SCHOOL_NIGHTS, clock=lambda: now[0])
        self.assertFalse(guard.status().blocked)
        now[0] = at(4, 21)
        self.assertTrue(guard.status().blocked)
        guard.update(QuietHours())
        self.assertFalse(guard.status().blocked)
        self.assertFalse(QuietHoursGuard().status().blocked)


class StoredScheduleTest(unittest.TestCase):
    def test_json_parsing_is_forgiving(self) -> None:
        self.assertEqual(quiet_hours_from_json(None), QuietHours())
        self.assertEqual(quiet_hours_from_json("nope"), QuietHours())
        hours = quiet_hours_from_json(
            {"enabled": True, "days": {"sun": {"enabled": True, "start": "21:30", "end": "junk"}, "bad": 1, "mon": 5}}
        )
        self.assertTrue(hours.enabled)
        self.assertEqual(hours.days["sun"], QuietDay(True, "21:30", "05:00"))
        self.assertEqual(hours.days["mon"], QuietDay())
        self.assertEqual(set(hours.days), set(DAY_KEYS))

    def test_config_round_trips_quiet_hours(self) -> None:
        config = AppConfig(quiet_hours=SCHOOL_NIGHTS)
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(config)
                loaded = load_config()
        self.assertEqual(loaded.quiet_hours, SCHOOL_NIGHTS)

    def test_config_without_quiet_hours_loads_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig())
                loaded = load_config()
        self.assertFalse(loaded.quiet_hours.enabled)
        self.assertFalse(any(day.enabled for day in loaded.quiet_hours.days.values()))


if __name__ == "__main__":
    unittest.main()
