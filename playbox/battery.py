from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Protocol

from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file


BATTERY_MODE_NONE = "none"
BATTERY_MODE_GAUGE = "gauge"
BATTERY_MODE_PIN = "pin"
BATTERY_MODE_WITTY = "witty"  # the Witty Pi 4 L3V7 power board, see witty_pi.py
BATTERY_MODES = (BATTERY_MODE_NONE, BATTERY_MODE_GAUGE, BATTERY_MODE_PIN, BATTERY_MODE_WITTY)

DEFAULT_LOW_PERCENT = 15
DEFAULT_CRITICAL_PERCENT = 5
# GPIOs that are neither used by this build's wiring nor claimed by SPI, I2C, the UART, or the I2S
# controller (which takes the whole group GPIO 18-21, including 20, once the amplifier is set up).
# GPIO 23 is not free: it is the e-paper display's BUSY line (epaper.DEFAULT_BUSY_PIN).
FREE_GPIO_PINS = (4, 17, 22, 27)
DEFAULT_GPIO_PIN = 17

GAUGE_I2C_ADDRESS = 0x36
GAUGE_VCELL_REGISTER = 0x02
GAUGE_SOC_REGISTER = 0x04
GAUGE_VOLTS_PER_COUNT = 78.125e-6

READ_INTERVAL_SECONDS = 5.0
RETRY_INTERVAL_SECONDS = 15.0
# A fuel gauge reading this low must hold before shutting down, so one bad sample cannot do it.
CRITICAL_HOLD_SECONDS = 20.0
PIN_CRITICAL_HOLD_SECONDS = 10.0
LOW_REMINDER_SECONDS = 600.0
# Near its limit a battery wavers: loud moments pull the voltage under the warning level and quiet ones let it back up, and a
# low-battery signal goes on and off with it. The battery counts as low until it has been fine for this long without a break.
# Longer than LOW_IDLE_OFF_SECONDS: a paused player draws so little that the signal clears, and it must still turn itself off.
LOW_CLEAR_SECONDS = 600.0
# What the player does to last longer while the battery is low.
LOW_MAX_VOLUME_PERCENT = 30
LOW_IDLE_OFF_SECONDS = 300.0
# The published status counts as current for this long after it was written.
STATUS_FRESH_SECONDS = 30.0
STATUS_FILE_NAME = "battery-status.json"


@dataclass(frozen=True)
class BatterySettings:
    mode: str = BATTERY_MODE_NONE
    gpio_pin: int = DEFAULT_GPIO_PIN
    gpio_active_low: bool = True
    low_percent: int = DEFAULT_LOW_PERCENT
    critical_percent: int = DEFAULT_CRITICAL_PERCENT

    @property
    def enabled(self) -> bool:
        if self.mode in (BATTERY_MODE_GAUGE, BATTERY_MODE_WITTY):
            return True
        return self.mode == BATTERY_MODE_PIN and self.gpio_pin in FREE_GPIO_PINS

    @property
    def sensor_key(self) -> tuple:
        """Settings that need a new sensor object when they change (not the thresholds)."""
        if self.mode == BATTERY_MODE_PIN:
            return (self.mode, self.gpio_pin, self.gpio_active_low)
        return (self.mode,)


@dataclass(frozen=True)
class BatteryReading:
    percent: float | None = None
    voltage: float | None = None
    pin_asserted: bool | None = None
    plugged_in: bool = False


@dataclass(frozen=True)
class BatteryStatus:
    mode: str
    percent: int | None
    voltage: float | None
    low: bool
    # The empty level has held long enough that the player is shutting down.
    critical: bool
    updated_at: float
    # Running from the charger. Only a power board can tell, and it cannot see the battery meanwhile, so there is no percent.
    plugged_in: bool = False


@dataclass(frozen=True)
class BatteryUpdate:
    status: BatteryStatus | None = None
    announce_low: bool = False
    shutdown: bool = False


class Sensor(Protocol):
    def read(self) -> BatteryReading: ...

    def close(self) -> None: ...


class GaugeSensor:
    """MAX17040/17043/17048-family LiPo fuel gauge on the Pi's I2C bus (address 0x36).

    Voltage and state of charge are big-endian 16-bit registers; one count of the voltage register
    is 78.125 microvolts and the charge register is percent in 1/256ths.
    """

    def __init__(self, bus_number: int = 1, bus_factory: Callable[[int], object] | None = None) -> None:
        if bus_factory is None:
            try:
                from smbus2 import SMBus  # type: ignore[import-not-found]
            except ImportError:
                from smbus import SMBus  # type: ignore[import-not-found]
            bus_factory = SMBus
        self.bus = bus_factory(bus_number)

    def read_register(self, register: int) -> int:
        raw = self.bus.read_word_data(GAUGE_I2C_ADDRESS, register)
        return ((raw & 0xFF) << 8) | (raw >> 8)

    def read(self) -> BatteryReading:
        voltage = self.read_register(GAUGE_VCELL_REGISTER) * GAUGE_VOLTS_PER_COUNT
        percent = self.read_register(GAUGE_SOC_REGISTER) / 256.0
        if not 2.0 <= voltage <= 5.0:
            raise ValueError(f"Battery gauge reported an impossible voltage ({voltage:.2f} V)")
        return BatteryReading(percent=min(100.0, percent), voltage=voltage)

    def close(self) -> None:
        close = getattr(self.bus, "close", None)
        if close is not None:
            close()


class PinSensor:
    """A digital low-battery output, such as a charger board's LBO pin or a gauge's alert pin."""

    def __init__(self, pin: int, active_low: bool = True, device_factory: Callable[..., object] | None = None) -> None:
        if device_factory is None:
            # Read only, so a plain kernel input: gpiozero's DigitalInputDevice would start lgpio's 1,800-a-second polling thread.
            from .gpio_edges import open_level_input

            device_factory = open_level_input
        # An active-low output idles high, so use the Pi's pull-up; active-high idles low.
        self.device = device_factory(pin, pull_up=active_low)

    def read(self) -> BatteryReading:
        return BatteryReading(pin_asserted=bool(self.device.is_active))

    def close(self) -> None:
        self.device.close()


class WittySensor:
    """The battery as the Witty Pi 4 L3V7 sees it: its voltage, turned into a rough level, or that it is plugged in."""

    def __init__(self, board=None) -> None:
        from .witty_pi import LevelMeter, WittyBoard

        self.board = WittyBoard() if board is None else board
        self.meter = LevelMeter()

    def read(self) -> BatteryReading:
        if self.board.on_usb():
            self.meter.reset()  # what it measures now is the charger, and the battery comes back fuller
            return BatteryReading(plugged_in=True)
        volts = self.board.volts()
        return BatteryReading(percent=self.meter.update(volts), voltage=volts)

    def close(self) -> None:
        self.board.close()


def create_sensor(settings: BatterySettings) -> Sensor | None:
    if not settings.enabled:
        return None
    if settings.mode == BATTERY_MODE_WITTY:
        return WittySensor()
    if settings.mode == BATTERY_MODE_GAUGE:
        return GaugeSensor()
    return PinSensor(settings.gpio_pin, settings.gpio_active_low)


class BatteryWatcher:
    """Reads the battery sensor and turns raw readings into warnings and a shutdown decision."""

    def __init__(
        self,
        sensor_factory: Callable[[BatterySettings], Sensor | None] = create_sensor,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.sensor_factory = sensor_factory
        self.wall_clock = wall_clock
        self.settings = BatterySettings()
        self.sensor: Sensor | None = None
        self.sensor_failed_at: float | None = None
        self.status: BatteryStatus | None = None
        self.last_read_at: float | None = None
        self.critical_since: float | None = None
        self.shutdown_sent = False
        self.last_announced_at: float | None = None
        self.low = False
        self.fine_since: float | None = None

    def configure(self, settings: BatterySettings) -> None:
        if settings.sensor_key != self.settings.sensor_key:
            self.close()
            self.status = None
            self.last_read_at = None
            self.sensor_failed_at = None
            self.critical_since = None
            self.shutdown_sent = False
            self.last_announced_at = None
            self.low = False
            self.fine_since = None
        self.settings = settings

    def rearm(self) -> None:
        """Allow another shutdown decision, for when the last one was not carried out."""
        self.shutdown_sent = False
        self.critical_since = None

    def close(self) -> None:
        if self.sensor is not None:
            try:
                self.sensor.close()
            except Exception as error:
                print(f"Battery sensor could not be closed: {error}")
            self.sensor = None

    def poll(self, now: float) -> BatteryUpdate:
        if not self.settings.enabled:
            return BatteryUpdate()
        interval = 1.0 if self.settings.mode == BATTERY_MODE_PIN else READ_INTERVAL_SECONDS
        if self.last_read_at is not None and now - self.last_read_at < interval:
            return BatteryUpdate(self.status)
        self.last_read_at = now
        reading = self.read_sensor(now)
        if reading is None:
            return BatteryUpdate(self.status)
        return self.evaluate(reading, now)

    def read_sensor(self, now: float) -> BatteryReading | None:
        if self.sensor is None:
            if self.sensor_failed_at is not None and now - self.sensor_failed_at < RETRY_INTERVAL_SECONDS:
                return None
            try:
                self.sensor = self.sensor_factory(self.settings)
            except Exception as error:
                print(f"Battery sensor could not start: {error}")
                self.sensor_failed_at = now
                return None
            self.sensor_failed_at = None
            if self.sensor is None:
                return None
        try:
            return self.sensor.read()
        except Exception as error:
            print(f"Battery reading failed: {error}")
            self.close()
            self.sensor_failed_at = now
            self.status = None
            self.critical_since = None
            return None

    def evaluate(self, reading: BatteryReading, now: float) -> BatteryUpdate:
        settings = self.settings
        if reading.pin_asserted is not None:
            low_now = critical_now = reading.pin_asserted
            hold = PIN_CRITICAL_HOLD_SECONDS
            percent = None
        else:
            percent = None if reading.percent is None else int(round(reading.percent))
            low_now = percent is not None and percent <= settings.low_percent
            critical_now = percent is not None and percent <= settings.critical_percent
            hold = CRITICAL_HOLD_SECONDS

        shutdown = False
        if critical_now:
            if self.critical_since is None:
                self.critical_since = now
            if not self.shutdown_sent and now - self.critical_since >= hold:
                self.shutdown_sent = True
                shutdown = True
        else:
            self.critical_since = None
            self.shutdown_sent = False

        low = self.settle_low(low_now, reading.plugged_in, now)
        announce = False
        if low and not self.shutdown_sent:
            if self.last_announced_at is None or now - self.last_announced_at >= LOW_REMINDER_SECONDS:
                self.last_announced_at = now
                announce = True
        elif not low:
            self.last_announced_at = None

        self.status = BatteryStatus(
            mode=settings.mode,
            percent=percent,
            voltage=reading.voltage,
            low=low,
            critical=self.shutdown_sent,
            updated_at=self.wall_clock(),
            plugged_in=reading.plugged_in,
        )
        return BatteryUpdate(self.status, announce_low=announce, shutdown=shutdown)

    def settle_low(self, low_now: bool, plugged_in: bool, now: float) -> bool:
        """Whether the battery counts as low: at once when it is, and until it has been fine for LOW_CLEAR_SECONDS (or is
        seen to be plugged in). Each change goes in the log with the time, which shows how long a battery lasts after the
        warning."""
        was_low = self.low
        if low_now:
            self.low, self.fine_since = True, None
        elif self.low:
            if self.fine_since is None:
                self.fine_since = now
            if plugged_in or now - self.fine_since >= LOW_CLEAR_SECONDS:
                self.low, self.fine_since = False, None
        if self.low != was_low:
            at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.wall_clock()))
            print(f"Battery {'low' if self.low else 'no longer low'} since {at}", flush=True)
        return self.low


def volume_limit(max_percent: int, status: BatteryStatus | None) -> int:
    """The loudest the player may be now: the limit from the setup page, or less while the battery is low."""
    return min(max_percent, LOW_MAX_VOLUME_PERCENT) if status is not None and status.low else max_percent


class LowBatteryIdleTimer:
    """Says when a player with a low battery has gone unused for LOW_IDLE_OFF_SECONDS and should turn itself off."""

    def __init__(self) -> None:
        self.unused_since: float | None = None

    def poll(self, low: bool, playing: bool, last_input_at: float, now: float) -> bool:
        if not low:
            self.unused_since = None
            return False
        if playing or self.unused_since is None:
            self.unused_since = now  # also when it has just become low: there is time to read the warning and plug it in
        self.unused_since = max(self.unused_since, last_input_at)
        if now - self.unused_since < LOW_IDLE_OFF_SECONDS:
            return False
        self.unused_since = now  # if the power-off fails, try again after as long
        return True


def battery_status_path() -> Path:
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / STATUS_FILE_NAME


def publish_battery_status(status: BatteryStatus | None) -> None:
    """Share the latest reading with the setup page, or remove it when there is no sensor."""
    path = battery_status_path()
    if status is None:
        path.unlink(missing_ok=True)
        return
    ensure_storage_directory(path.parent)
    path.write_text(json.dumps(asdict(status)), encoding="utf-8")
    finalize_storage_file(path)


def load_battery_status(now: float | None = None) -> BatteryStatus | None:
    try:
        data = json.loads(battery_status_path().read_text(encoding="utf-8"))
        status = BatteryStatus(
            mode=str(data["mode"]),
            percent=None if data.get("percent") is None else int(data["percent"]),
            voltage=None if data.get("voltage") is None else float(data["voltage"]),
            low=bool(data.get("low")),
            critical=bool(data.get("critical")),
            updated_at=float(data["updated_at"]),
            plugged_in=bool(data.get("plugged_in")),
        )
    except (OSError, KeyError, TypeError, ValueError):
        return None
    current = time.time() if now is None else now
    return status if 0 <= current - status.updated_at <= STATUS_FRESH_SECONDS else None
