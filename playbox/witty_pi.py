"""The Witty Pi 4 L3V7 power board: charger, 5 V supply, on/off button and a real power-off on one board.

It replaces the PowerBoost, the low-battery diode and the latching button of the first build (docs/witty-pi-wiring.md). The
player talks to it only while "Witty Pi 4 L3V7" is chosen on the Battery card, and only after the chip at its address has
said that it is one: until then none of its pins is touched, because the first build uses GPIO17 for something else.

The registers and the behaviour below were read in the maker's firmware (revision 8), scripts and manual on 27 December
2026 (github.com/uugear/Witty-Pi-4). NOTHING here has run on a real board yet. What matters:

- SYS_UP (GPIO17): two short high pulses tell the board that the Pi is up. Only after them does it watch for a power-off,
  and it ignores them while its light is on (3 s after a button press) or while it is counting down to a power cut.
- TXD (GPIO14): high while the Pi is up. When it falls the board waits "power cut delay" and cuts the power, or, if the pin
  is high again by then, takes it for a restart and starts over, waiting for SYS_UP. The pin does not have to be the serial
  port: the installer's `gpio=14=op,dh` line has the Pi's boot firmware drive it high, and a Pi that has halted or is
  restarting lets it fall. That leaves the serial port off and Bluetooth as it was.
- The button (GPIO4) is pulled low by a press. Once SYS_UP has been given, a press also starts the countdown, and at its end
  the power goes whether the Pi has finished shutting down or not. The maker's 5 or 7 s is too short for that, so the player
  sets the longest it can be.
- When the battery is nearly flat the board presses its own button, for a few microseconds only (so the pin's edge has to be
  caught by the kernel, without debouncing), and says why in a register. The player normally shuts down well before that.

The maker's own software (its wittypi service) does the same work and must not run beside this.
"""

from __future__ import annotations

import os
import select
import sys
import threading
import time
from typing import Callable

from .gpio_edges import FLAG_BIAS_PULL_DOWN, FLAG_BIAS_PULL_UP, FLAG_EDGE_FALLING, FLAG_INPUT, FLAG_OUTPUT, request_lines

I2C_BUS = 1
I2C_ADDRESS = 0x08
FIRMWARE_ID = 0x37  # the L3V7; its two sisters (0x26, 0x36) have no battery

REG_ID = 0
REG_VOLTS = 1  # reading it makes the board measure; the hundredths are then in the next register
REG_VOLTS_HUNDREDTHS = 2
REG_POWER_MODE = 7  # 0: USB is plugged in; anything else: running from the battery
REG_ACTION_REASON = 11
REG_FIRMWARE_REVISION = 12
REG_LOW_VOLTAGE = 19  # tenths of a volt, 255 is off
REG_POWER_CUT_DELAY = 21  # tenths of a second
REG_ON_WITH_USB = 22  # not 0: plugging the charger in switches the player on
REG_VOLTS_ADJUST = 24  # signed hundredths of a volt

REASON_LOW_VOLTAGE = 4

# What the player needs the board to be set to. The board keeps these itself, so they are only written when they differ.
# - 25 s to shut down before the power goes, the most the maker's own menu allows.
# - Its own low-battery shutdown at 3.1 V, the maker's figure: a backstop for a player that has stopped working.
# - Charging a switched-off player leaves it off, as it did with the first build.
SETTINGS = {REG_POWER_CUT_DELAY: 250, REG_LOW_VOLTAGE: 31, REG_ON_WITH_USB: 0}

BUTTON_GPIO = 4
SYS_UP_GPIO = 17
SYS_UP_PULSE_SECONDS = 0.1
# After a restart the board is still counting (25 s from the moment the old system let go of TXD) and would miss SYS_UP.
# By the time Linux has been up this long, that is over; so is the light after a button press.
ARM_AFTER_UPTIME_SECONDS = 30.0
RETRY_SECONDS = 15.0
READ_ATTEMPTS = 3
READ_PAUSE_SECONDS = 0.02

# A LiPo cell's voltage at each charge level with the player running: the usual resting figures less 0.05 V for the load.
LEVELS = (
    (3.22, 0), (3.56, 5), (3.64, 10), (3.66, 15), (3.68, 20), (3.72, 30), (3.75, 40), (3.79, 50), (3.82, 60), (3.90, 70),
    (3.97, 80), (4.06, 90), (4.15, 100),
)
LEVEL_STEP = 5
AVERAGE_WEIGHT = 0.1  # one reading every 5 s: about a minute until a change has mostly come through


class NotAWittyPi(Exception):
    """Something else, or nothing, answers at the board's address."""


class WittyBoard:
    def __init__(
        self,
        bus_factory: Callable[[int], object] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if bus_factory is None:
            try:
                from smbus2 import SMBus  # type: ignore[import-not-found]
            except ImportError:
                from smbus import SMBus  # type: ignore[import-not-found]
            bus_factory = SMBus
        self._sleep = sleep
        self._bus = bus_factory(I2C_BUS)
        try:
            found = self.read(REG_ID)
        except Exception:
            self.close()
            raise
        if found != FIRMWARE_ID:
            self.close()
            raise NotAWittyPi(f"the chip at I2C address 0x{I2C_ADDRESS:02x} says 0x{found:02x}, not a Witty Pi 4 L3V7")

    def _retry(self, action: Callable[[], int | None]) -> int | None:
        """The board's small processor now and then misses its turn on the bus; the maker's scripts try again as well."""
        for attempt in range(READ_ATTEMPTS):
            try:
                return action()
            except OSError:
                if attempt == READ_ATTEMPTS - 1:
                    raise
                self._sleep(READ_PAUSE_SECONDS)
        return None

    def read(self, register: int) -> int:
        return int(self._retry(lambda: self._bus.read_byte_data(I2C_ADDRESS, register)) or 0)

    def write(self, register: int, value: int) -> None:
        self._retry(lambda: self._bus.write_byte_data(I2C_ADDRESS, register, value))

    def on_usb(self) -> bool:
        return self.read(REG_POWER_MODE) == 0

    def volts(self) -> float:
        whole = self.read(REG_VOLTS)
        volts = whole + self.read(REG_VOLTS_HUNDREDTHS) / 100
        if not 2.0 <= volts <= 6.5:
            raise ValueError(f"The power board reported an impossible voltage ({volts:.2f} V)")
        return volts

    def pressed_by_low_voltage(self) -> bool:
        return self.read(REG_ACTION_REASON) == REASON_LOW_VOLTAGE

    def apply_settings(self) -> list[int]:
        """Bring the board's settings in line; the registers that had to be changed."""
        changed = []
        for register, value in SETTINGS.items():
            if self.read(register) != value:
                self.write(register, value)
                if self.read(register) != value:
                    raise OSError(f"The power board did not keep the setting in register {register}")
                changed.append(register)
        return changed

    def calibrate(self, metered_volts: float) -> tuple[int, int]:
        """Make the board agree with a meter held to the battery; the old and the new correction in hundredths of a volt."""
        old = self.read(REG_VOLTS_ADJUST)
        old = old - 256 if old > 127 else old
        new = old + round((metered_volts - self.volts()) * 100)
        if not -100 <= new <= 100:
            raise ValueError("That is too far from what the board measures. Check the meter and the battery's plug.")
        self.write(REG_VOLTS_ADJUST, new & 0xFF)
        return old, new

    def close(self) -> None:
        close = getattr(self._bus, "close", None)
        if close is not None:
            close()


def level_for_volts(volts: float) -> float:
    if volts <= LEVELS[0][0]:
        return 0.0
    for (low_volts, low), (high_volts, high) in zip(LEVELS, LEVELS[1:]):
        if volts <= high_volts:
            return low + (high - low) * (volts - low_volts) / (high_volts - low_volts)
    return 100.0


class LevelMeter:
    """Turns voltage readings into a charge level that holds still.

    The board measures in steps of 0.06 V and the voltage dips whenever the player works harder, so readings are averaged,
    and the level moves in steps of five and only once the average is really past the one that is shown.
    """

    def __init__(self) -> None:
        self.average: float | None = None
        self.shown: int | None = None

    def reset(self) -> None:
        self.average = None
        self.shown = None

    def update(self, volts: float) -> int:
        self.average = volts if self.average is None else self.average + AVERAGE_WEIGHT * (volts - self.average)
        level = level_for_volts(self.average)
        if self.shown is None or abs(level - self.shown) >= LEVEL_STEP - 1:
            self.shown = LEVEL_STEP * round(level / LEVEL_STEP)
        return self.shown


def uptime_seconds() -> float:
    with open("/proc/uptime", encoding="ascii") as handle:
        return float(handle.read().split()[0])


def send_sys_up(lines_factory: Callable[..., object] = request_lines, sleep: Callable[[float], None] = time.sleep) -> None:
    """Tell the board that the Pi is up: high, low, high, low, as the maker's daemon does, then let go of the pin (the board
    drives its light over the same wire)."""
    lines = lines_factory([SYS_UP_GPIO], FLAG_OUTPUT)
    try:
        for high in (True, False, True, False):
            lines.set_all(high)
            sleep(SYS_UP_PULSE_SECONDS)
    finally:
        lines.close()
        # Letting go of an output does not make every kernel turn it back into an input; asking for one does.
        lines_factory([SYS_UP_GPIO], FLAG_INPUT | FLAG_BIAS_PULL_DOWN).close()


class ButtonWatcher:
    """Notices the board's button going low. One thread that sleeps until the kernel has an edge."""

    def __init__(self, on_press: Callable[[], None], lines_factory: Callable[..., object] = request_lines) -> None:
        self.on_press = on_press
        self._lines = lines_factory([BUTTON_GPIO], FLAG_INPUT | FLAG_EDGE_FALLING | FLAG_BIAS_PULL_UP)
        self._wake_read, self._wake_write = os.pipe()
        self._thread = threading.Thread(target=self._run, name="power-button", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        poller = select.poll()
        poller.register(self._lines.fd, select.POLLIN)
        poller.register(self._wake_read, select.POLLIN)
        while True:
            for fd, _mask in poller.poll():
                if fd == self._wake_read:
                    return
                if self._lines.read_events():
                    self.on_press()

    def close(self) -> None:
        os.write(self._wake_write, b"x")
        self._thread.join(timeout=2.0)
        self._lines.close()
        os.close(self._wake_read)
        os.close(self._wake_write)


class PowerBoard:
    """The player's side of the board: finds it, sets it up, says the Pi is up, and listens to its button.

    poll() is called from the display loop and never waits for anything but the I2C bus.
    """

    def __init__(
        self,
        board_factory: Callable[[], WittyBoard] = WittyBoard,
        button_factory: Callable[[Callable[[], None]], object] = ButtonWatcher,
        send_up: Callable[[], None] = send_sys_up,
        uptime: Callable[[], float] = uptime_seconds,
    ) -> None:
        self._board_factory, self._button_factory = board_factory, button_factory
        self._send_up, self._uptime = send_up, uptime
        self.enabled = False
        self.board: WittyBoard | None = None
        self._button = None
        self._pressed = threading.Event()
        self._sender: threading.Thread | None = None
        self._armed = False
        self._tried_at: float | None = None
        self._last_problem = ""

    def configure(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.close()
            self.enabled = enabled

    def close(self) -> None:
        if self._button is not None:
            self._button.close()
        if self.board is not None:
            self.board.close()
        self._button = self.board = self._sender = self._tried_at = None
        self._armed = False
        self._last_problem = ""
        self._pressed.clear()

    def poll(self, now: float) -> str:
        """Why the board wants the player off: "button", "battery", or "" while it does not."""
        if not self.enabled:
            return ""
        if self.board is None:
            self._find(now)
            if self.board is None:
                return ""
        self._arm_when_due()
        if not self._pressed.is_set():
            return ""
        self._pressed.clear()
        try:
            return "battery" if self.board.pressed_by_low_voltage() else "button"
        except OSError:
            return "button"

    @property
    def holds_power_off(self) -> bool:
        """True while a power-off should wait: the board has not been told that the Pi is up, so it would not notice the Pi
        going down and would keep feeding it. That is only in the first half minute after a start."""
        return self.board is not None and (not self._armed or (self._sender is not None and self._sender.is_alive()))

    def _find(self, now: float) -> None:
        if self._tried_at is not None and now - self._tried_at < RETRY_SECONDS:
            return
        self._tried_at = now
        board = None
        try:
            board = self._board_factory()
            changed = board.apply_settings()
            self._button = self._button_factory(self._pressed.set)
        except Exception as error:
            if board is not None:
                board.close()
            if str(error) != self._last_problem:  # it is tried again every 15 s; say it once
                self._last_problem = str(error)
                print(f"The power board is not ready: {error}", flush=True)
            return
        self.board = board
        self._last_problem = ""
        print(f"Power board found{f'; set registers {changed}' if changed else ''}", flush=True)

    def _arm_when_due(self) -> None:
        if self._armed or self._uptime() < ARM_AFTER_UPTIME_SECONDS:
            return
        self._armed = True
        self._sender = threading.Thread(target=self._say_up, name="sys-up", daemon=True)
        self._sender.start()

    def _say_up(self) -> None:
        try:
            self._send_up()
            print("Told the power board that the player is up", flush=True)
        except OSError as error:
            print(f"The power board could not be told that the player is up ({error}): it will not cut the power", flush=True)


def report(board: WittyBoard) -> list[str]:
    volts, on_usb = board.volts(), board.on_usb()
    lines = [f"Witty Pi 4 L3V7 found, firmware revision {board.read(REG_FIRMWARE_REVISION)}"]
    if on_usb:
        lines.append(f"Plugged in: {volts:.2f} V from the charger")
    else:
        lines.append(f"On battery: {volts:.2f} V, about {level_for_volts(volts):.0f}%")
    adjust = board.read(REG_VOLTS_ADJUST)
    lines.append(f"Voltage correction: {(adjust - 256 if adjust > 127 else adjust) / 100:+.2f} V")
    names = {REG_POWER_CUT_DELAY: "power cut delay", REG_LOW_VOLTAGE: "own low-battery shutdown", REG_ON_WITH_USB: "start when plugged in"}
    for register, wanted in SETTINGS.items():
        value = board.read(register)
        lines.append(f"{names[register]}: {value}" + ("" if value == wanted else f" (the player will set {wanted})"))
    return lines


def main(argv: list[str]) -> int:
    """`python3 -m playbox.witty_pi` shows what the board says; `--meter 3.92` corrects its voltage to a meter's reading."""
    if argv and (len(argv) != 2 or argv[0] != "--meter"):
        print("usage: python3 -m playbox.witty_pi [--meter VOLTS]", file=sys.stderr)
        return 2
    try:
        board = WittyBoard()
    except Exception as error:
        print(f"No Witty Pi 4 L3V7 was found: {error}")
        return 1
    try:
        if argv:
            if board.on_usb():
                print("Unplug the charger first: the board only measures the battery while it runs from it.")
                return 1
            old, new = board.calibrate(float(argv[1]))
            print(f"Voltage correction changed from {old / 100:+.2f} V to {new / 100:+.2f} V")
        print("\n".join(report(board)))
        return 0
    except (OSError, ValueError) as error:
        print(f"That did not work: {error}")
        return 1
    finally:
        board.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
