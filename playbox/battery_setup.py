from __future__ import annotations

import html
from dataclasses import replace

from .battery import (
    BATTERY_MODE_GAUGE,
    BATTERY_MODE_NONE,
    BATTERY_MODE_PIN,
    BATTERY_MODE_WITTY,
    BATTERY_MODES,
    FREE_GPIO_PINS,
    LOW_IDLE_OFF_SECONDS,
    LOW_MAX_VOLUME_PERCENT,
    BatteryStatus,
)
from .config import AppConfig, load_config, save_config
from .real_off import read_status as read_real_off_status, summary_text as real_off_summary


# Header position of each pin the low-battery signal may use.
GPIO_PHYSICAL_PINS = {4: 7, 17: 11, 22: 15, 27: 13}
MODE_LABELS = {
    BATTERY_MODE_NONE: "None (power supply or USB power bank)",
    BATTERY_MODE_GAUGE: "Fuel gauge on I2C (MAX17048 / MAX17043 family)",
    BATTERY_MODE_PIN: "Low-battery signal pin",
    BATTERY_MODE_WITTY: "Witty Pi 4 L3V7 power board",
}

# What the player does while the battery is low.
LOW_BATTERY_RULES = (
    f"The volume goes no higher than {LOW_MAX_VOLUME_PERCENT}%, and the player turns itself off after "
    f"{int(LOW_IDLE_OFF_SECONDS // 60)} minutes without playing."
)


def battery_config_from_fields(fields: dict[str, list[str]]) -> dict[str, object]:
    """Parse the battery form into AppConfig field values; raises ValueError for bad input."""

    def one(name: str) -> str:
        return fields.get(name, [""])[0].strip()

    mode = one("battery_mode")
    if mode not in BATTERY_MODES:
        raise ValueError("Choose a battery sensor type.")
    try:
        pin = int(one("battery_gpio_pin"))
    except ValueError:
        raise ValueError("Choose a pin for the low-battery signal.") from None
    if pin not in FREE_GPIO_PINS:
        raise ValueError("That pin is already used by the player. Choose one of the pins in the list.")
    try:
        low = int(one("battery_low_percent"))
        critical = int(one("battery_critical_percent"))
    except ValueError:
        raise ValueError("Battery levels must be whole numbers.") from None
    if not 5 <= low <= 50:
        raise ValueError("The low-battery warning level must be between 5% and 50%.")
    if not 1 <= critical < low:
        raise ValueError("The shut-down level must be at least 1% and lower than the warning level.")
    return {
        "battery_mode": mode,
        "battery_gpio_pin": pin,
        "battery_gpio_active_low": one("battery_gpio_active_low") != "0",
        "battery_low_percent": low,
        "battery_critical_percent": critical,
    }


def save_battery_settings(values: dict[str, object]) -> AppConfig:
    updated = replace(load_config(), **values)
    save_config(updated)
    return updated


def battery_status_text(config: AppConfig, status: BatteryStatus | None) -> tuple[str, bool]:
    """Describe the battery for the setup page. The flag is False when attention is needed."""
    settings = config.battery_settings
    if not settings.enabled:
        return "No battery sensor is set up. The player runs from its power supply or a USB power bank.", True
    if status is None:
        return "Waiting for a reading from the battery sensor. If this does not change, check the wiring.", False
    if status.plugged_in:
        return "Plugged in: charging, or full. The level shows when the charger is unplugged.", True
    detail = ""
    if status.percent is not None:
        detail = f"{level_text(status)}"
        if status.voltage is not None:
            detail += f" ({status.voltage:.2f} V)"
    if status.critical:
        return f"Battery empty{': ' + detail if detail else ''}. The player is shutting down.", False
    if status.low:
        return f"Battery low{': ' + detail if detail else ''}. Please charge it. {LOW_BATTERY_RULES}", False
    if status.percent is None:
        return "Battery OK. The low-battery signal is not active.", True
    return f"Battery {detail}.", True


def level_text(status: BatteryStatus) -> str:
    """The power board only measures the voltage, which says much less than a gauge does, so its level is called "about"."""
    return f"{'about ' if status.mode == BATTERY_MODE_WITTY else ''}{status.percent}%"


def overview_battery_note(config: AppConfig, status: BatteryStatus | None) -> tuple[str, bool]:
    """Status-row text for the Overview tab, or "" when there is no battery sensor."""
    if not config.battery_settings.enabled:
        return "", True
    if status is None:
        return "No reading", False
    text, ok = battery_status_text(config, status)
    if status.plugged_in:
        return "Plugged in", ok
    if status.percent is not None and not status.critical:
        return (level_text(status) + (" - low" if status.low else ""), ok)
    return text.split(".")[0], ok


def battery_real_off_note(config: AppConfig) -> tuple[str, bool]:
    """What the Battery card says about the optional real power-off (docs/battery.md)."""
    settings = config.battery_settings
    if settings.mode == BATTERY_MODE_WITTY:
        if read_real_off_status().configured:
            return "The power board cuts the power itself. Take the dtoverlay=gpio-poweroff line out of config.txt.", False
        return "The power board cuts the power about 25 seconds after a power-off.", True
    pin = settings.gpio_pin if settings.mode == BATTERY_MODE_PIN else None
    return real_off_summary(read_real_off_status(battery_pin=pin))


def render_battery_card(
    config: AppConfig,
    csrf_input: str,
    status: BatteryStatus | None,
    real_off_note: tuple[str, bool] | None = None,
) -> str:
    settings = config.battery_settings
    status_text, ok = battery_status_text(config, status)
    mode_options = "".join(
        f'<option value="{mode}"{" selected" if mode == settings.mode else ""}>{html.escape(MODE_LABELS[mode])}</option>'
        for mode in BATTERY_MODES
    )
    pin_options = "".join(
        f'<option value="{pin}"{" selected" if pin == settings.gpio_pin else ""}>GPIO{pin} (header pin {GPIO_PHYSICAL_PINS[pin]})</option>'
        for pin in FREE_GPIO_PINS
    )
    polarity_options = "".join(
        f'<option value="{value}"{" selected" if (value == "1") == settings.gpio_active_low else ""}>{label}</option>'
        for value, label in (
            ("1", "Pin goes low when the battery is low"),
            ("0", "Pin goes high when the battery is low"),
        )
    )
    real_off_html = ""
    if real_off_note is not None:
        note_text, note_ok = real_off_note
        real_off_html = f'<p class="hint{"" if note_ok else " error"}">{html.escape(note_text)}</p>'
    return f"""
    <section class="card" aria-labelledby="battery-heading">
      <h2 id="battery-heading">Battery</h2>
      <p class="hours-status{"" if ok else " error"}" aria-live="polite">{html.escape(status_text)}</p>
      <p class="hint">Only needed when the player runs from a LiPo battery with a fuel gauge, a low-battery signal or a power board. A plain USB power bank has no sensor, so use Shut Down before unplugging it. The player warns when the battery is low and shuts itself down cleanly when it is nearly empty. While the battery is low: {html.escape(LOW_BATTERY_RULES)}</p>
      <form class="card-form" method="post" action="/settings/battery">
        {csrf_input}
        <label>Battery sensor <select class="settings-select" name="battery_mode">{mode_options}</select></label>
        <label>Low-battery signal pin <select class="settings-select" name="battery_gpio_pin">{pin_options}</select></label>
        <label>Signal polarity <select class="settings-select" name="battery_gpio_active_low">{polarity_options}</select></label>
        <label>Warn at (%) <input name="battery_low_percent" type="number" min="5" max="50" step="1" value="{settings.low_percent}"></label>
        <label>Shut down at (%) <input name="battery_critical_percent" type="number" min="1" max="49" step="1" value="{settings.critical_percent}"></label>
        <button class="podcast-save-button" type="submit">Save Battery Settings</button>
      </form>
      <p class="hint">The pin and polarity only apply to a low-battery signal. With a fuel gauge the percentages set when the player warns and when it shuts down; with a signal pin the player shuts down about ten seconds after the pin goes active. A power board works out the level from the battery's voltage, so it is only rough.</p>
      {real_off_html}
    </section>
    """
