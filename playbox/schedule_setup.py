from __future__ import annotations

import html
from dataclasses import replace
from datetime import datetime

from .config import AppConfig, load_config, save_config
from .quiet_password import PASSWORD_LENGTH, hash_password
from .schedule import (
    DAY_KEYS,
    DAY_NAMES,
    QuietDay,
    QuietHours,
    default_quiet_days,
    format_moment,
    next_quiet_start,
    normalized_clock,
    parse_clock,
    quiet_status,
)


# The week is shown Sunday first.
DISPLAY_DAY_KEYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def quiet_hours_from_fields(fields: dict[str, list[str]]) -> QuietHours:
    """Build the schedule from the Hours form; raises ValueError naming the first bad time."""

    def one(name: str) -> str:
        return fields.get(name, [""])[0].strip()

    defaults = default_quiet_days()
    days: dict[str, QuietDay] = {}
    for key in DAY_KEYS:
        enabled = one(f"{key}_enabled") == "1"
        start, end = one(f"{key}_start"), one(f"{key}_end")
        if enabled:
            for label, value in (("start", start), ("end", end)):
                if parse_clock(value) is None:
                    raise ValueError(f"{DAY_NAMES[key]}: enter a valid {label} time.")
        # A day that is switched off keeps its times only if they are usable.
        days[key] = QuietDay(
            enabled=enabled,
            start=normalized_clock(start, defaults[key].start),
            end=normalized_clock(end, defaults[key].end),
        )
    return QuietHours(enabled=one("schedule_enabled") == "1", days=days)


def save_quiet_hours(hours: QuietHours) -> AppConfig:
    updated = replace(load_config(), quiet_hours=hours)
    save_config(updated)
    return updated


def save_quiet_password(password: str) -> AppConfig:
    """Keep a new password, or none when it is empty. Raises ValueError when it is not made of four digits."""
    updated = replace(load_config(), quiet_password=hash_password(password) if password else "")
    save_config(updated)
    return updated


def quiet_status_message(hours: QuietHours, now: datetime) -> str:
    if not hours.enabled:
        return "Quiet hours are off. Playback is allowed at any time."
    status = quiet_status(hours, now)
    if status.blocked:
        if status.until is None:
            return "Quiet time is active. Playback is turned off."
        return f"Quiet time is active. Playback is off until {format_moment(status.until, now, always_include_day=True)}."
    upcoming = next_quiet_start(hours, now)
    if upcoming is None:
        return "Playback is allowed. No days have quiet hours selected."
    return f"Playback is allowed now. Quiet time next starts {format_moment(upcoming, now, always_include_day=True)}."


def overview_quiet_note(hours: QuietHours, now: datetime) -> str:
    """Short status-row text shown on the Overview tab, or "" when quiet hours are not in effect."""
    status = quiet_status(hours, now)
    if not status.blocked:
        return ""
    if status.until is None:
        return "Playback is turned off"
    return f"Playback is off until {format_moment(status.until, now, always_include_day=True)}"


def render_hours_card(config: AppConfig, csrf_input: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    hours = config.quiet_hours
    rows = "".join(render_day_row(key, hours.days[key]) for key in DISPLAY_DAY_KEYS)
    clock_text = format_moment(now, now, always_include_day=True)
    zone = now.astimezone().tzname() or ""
    return f"""
    <section class="card" aria-labelledby="hours-heading">
      <h2 id="hours-heading">Hours of operation</h2>
      <p class="hint">Choose the times when playback is <strong>not</strong> allowed. During quiet time the player pauses, ignores play requests from the knobs, web page, and NFC cards, and stays silent. Playback does not restart by itself when quiet time ends.</p>
      <p class="hours-status" aria-live="polite">{html.escape(quiet_status_message(hours, now))}</p>
      <form method="post" action="/settings/hours">
        {csrf_input}
        <label class="hours-master">
          <input type="checkbox" name="schedule_enabled" value="1"{" checked" if hours.enabled else ""}>
          <span>Enforce quiet hours</span>
        </label>
        <div class="hours-list">{rows}</div>
        <p class="hint">A quiet time belongs to the day it starts and runs into the next morning when the end is earlier than the start, so Sunday 8:00 PM to 5:00 AM covers Sunday night through Monday at 5:00 AM. Use the same start and end time to block a whole day.</p>
        <button class="podcast-save-button" type="submit">Save Hours</button>
      </form>
      <p class="hint">The player's clock reads {html.escape(clock_text)}{html.escape(f" ({zone})" if zone else "")}. Quiet hours follow that clock; if it is wrong, set the time zone on the player with <code>sudo raspi-config</code> (Localisation Options, Timezone).</p>
    </section>
    """


def render_day_row(key: str, day: QuietDay) -> str:
    name = DAY_NAMES[key]
    return f"""
        <div class="hours-row">
          <label class="hours-day">
            <input type="checkbox" name="{key}_enabled" value="1"{" checked" if day.enabled else ""}>
            <span>{name}</span>
          </label>
          <div class="hours-times">
            <span>No playback from</span>
            <input type="time" name="{key}_start" value="{day.start}" aria-label="{name} quiet time starts">
            <span>to</span>
            <input type="time" name="{key}_end" value="{day.end}" aria-label="{name} quiet time ends">
          </div>
        </div>"""


def render_quiet_password_card(config: AppConfig, csrf_input: str) -> str:
    saved = bool(config.quiet_password)
    remove = f"""
        <form method="post" action="/settings/quiet-password">
          {csrf_input}
          <input type="hidden" name="action" value="remove">
          <button class="small-button secondary" type="submit">Remove password</button>
        </form>""" if saved else ""
    return f"""
    <section class="card" aria-labelledby="quiet-password-heading">
      <h2 id="quiet-password-heading">Password for the player</h2>
      <p class="hint">With this password, quiet hours can be switched on and off at the player: hold the Select knob, then choose <strong>Settings</strong> and <strong>Quiet hours</strong>. Without a password they can only be changed on this page.</p>
      <p class="hours-status">{"A password is set." if saved else "No password is set."}</p>
      <div class="quiet-password-forms">
        <form class="select-form" method="post" action="/settings/quiet-password">
          {csrf_input}
          <input type="hidden" name="action" value="save">
          <input class="quiet-password-input" type="password" name="password" inputmode="numeric" pattern="[0-9]{{{PASSWORD_LENGTH}}}" maxlength="{PASSWORD_LENGTH}" autocomplete="new-password" required placeholder="{PASSWORD_LENGTH} digits" title="{PASSWORD_LENGTH} digits" aria-label="{"New password" if saved else "Password"}, {PASSWORD_LENGTH} digits">
          <button class="small-button secondary" type="submit">{"Change password" if saved else "Save password"}</button>
        </form>{remove}
      </div>
      <p class="hint">After five wrong tries in a row the player asks to wait five minutes.</p>
    </section>
    """
