"""The optional real power-off.

Without it, "Power off" halts the Pi but the PowerBoost keeps feeding it 5 V, so a battery drains
flat. With a soft-latch power switch (a Pololu #2808, see docs/battery.md) the Pi tells the switch to
cut the power itself: Linux's `gpio-poweroff` overlay drives one GPIO high for 100 ms at the very end
of a power-off (after the filesystems are unmounted), the switch turns off, the PowerBoost's EN pin
falls to ground and the whole player is dead.

The overlay must only be enabled once that switch is wired. With nothing to cut the power, a
power-off leaves the kernel waiting with a BUG message and a higher current draw, and the Pi never
reaches the quiet halted state. So the installer adds the line only for `--real-off`, and this module
reads back what is set up so the setup page and `python -m playbox.real_off` can say so.
"""

from __future__ import annotations

import struct
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .battery import BATTERY_MODE_PIN, FREE_GPIO_PINS

# The pin the installer uses, and the header position of it (wire 5 in docs/battery.md).
DEFAULT_GPIO = 27
GPIO_PHYSICAL_PINS = {4: 7, 17: 11, 22: 15, 27: 13}
OVERLAY_NAME = "gpio-poweroff"
# What the overlay drives when the line has no gpiopin=: the Volume knob's button.
OVERLAY_DEFAULT_GPIO = 26

CONFIG_PATHS = ("/boot/firmware/config.txt", "/boot/config.txt")
DEVICE_TREE = "/proc/device-tree"

# config.txt sections whose lines apply to a Pi Zero 2 W. Anything else ([cm4], [pi5], ...) does not.
APPLIES_HERE = {"", "all", "pi02"}

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class ConfigOverlay:
    """What config.txt says about the gpio-poweroff overlay."""

    present: bool = False
    gpio: int | None = None
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class RealOffStatus:
    configured: bool
    config_gpio: int | None
    running: bool | None  # the running kernel has the overlay's node; None = could not look
    running_gpio: int | None
    level: str | None  # "low", "high" or None (not readable)
    problems: tuple[str, ...] = field(default=())

    @property
    def gpio(self) -> int | None:
        return self.running_gpio if self.running_gpio is not None else self.config_gpio

    @property
    def ok(self) -> bool:
        return not self.problems


def parse_config(text: str) -> ConfigOverlay:
    """Find the gpio-poweroff line that applies to this Pi in the text of config.txt."""
    section = ""
    found: ConfigOverlay | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section not in APPLIES_HERE:
            continue
        key, _, value = line.partition("=")
        if key.strip() != "dtoverlay":
            continue
        parts = [part.strip() for part in value.split(",")]
        if parts[0] != OVERLAY_NAME:
            continue
        gpio = OVERLAY_DEFAULT_GPIO
        problems: list[str] = []
        explicit = False
        for part in parts[1:]:
            name, _, setting = part.partition("=")
            if name.strip() == "gpiopin":
                try:
                    gpio = int(setting.strip())
                    explicit = True
                except ValueError:
                    problems.append(f"config.txt has an unreadable gpiopin ({part!r}).")
            elif name.strip() == "active_low":
                problems.append(
                    "config.txt sets active_low, but the Pololu switch needs the default: the pin low "
                    "until the power-off, then a high pulse."
                )
        if not explicit:
            problems.append(
                f"config.txt has {OVERLAY_NAME} without gpiopin=, so it drives GPIO{OVERLAY_DEFAULT_GPIO}, "
                "the Volume knob's button, instead of the OFF wire."
            )
        found = ConfigOverlay(True, gpio, tuple(problems))
    return found if found is not None else ConfigOverlay()


def read_config(paths: Iterable[str] = CONFIG_PATHS) -> ConfigOverlay | None:
    """The overlay as config.txt has it, or None when there is no readable config.txt (not a Pi)."""
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        return parse_config(text)
    return None


def running_overlay(device_tree: str = DEVICE_TREE) -> tuple[bool | None, int | None]:
    """Whether the running kernel loaded the overlay, and the pin it drives.

    The overlay adds a node whose `compatible` is "gpio-poweroff"; its `gpios` property is three
    big-endian numbers (controller, pin, flags). Returns (None, None) when the device tree cannot be
    read (not a Pi).
    """
    root = Path(device_tree)
    try:
        nodes = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return None, None
    for node in nodes:
        try:
            compatible = (node / "compatible").read_bytes()
        except OSError:
            continue
        if OVERLAY_NAME.encode() not in compatible.split(b"\0"):
            continue
        try:
            raw = (node / "gpios").read_bytes()
            gpio: int | None = struct.unpack(">3I", raw[:12])[1] if len(raw) >= 12 else None
        except (OSError, struct.error):
            gpio = None
        return True, gpio
    return False, None


def pin_level(gpio: int, runner: Runner = subprocess.run) -> str | None:
    """"low" or "high" from `pinctrl get N` (it prints for example `27: op dl pd | lo // GPIO27 = output`)."""
    try:
        result = runner(["pinctrl", "get", str(gpio)], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for token in result.stdout.split("|", 1)[-1].split():
        if token == "lo":
            return "low"
        if token == "hi":
            return "high"
    return None


def read_status(
    *,
    config_paths: Iterable[str] = CONFIG_PATHS,
    device_tree: str = DEVICE_TREE,
    runner: Runner = subprocess.run,
    battery_pin: int | None = None,
) -> RealOffStatus:
    """Gather what is set up. `battery_pin` is the low-battery pin in use, if any (it must not clash)."""
    overlay = read_config(config_paths)
    running, running_gpio = running_overlay(device_tree)
    problems: list[str] = list(overlay.problems) if overlay else []
    configured = bool(overlay and overlay.present)
    config_gpio = overlay.gpio if overlay and overlay.present else None

    if configured and running is False:
        problems.append("config.txt has the overlay but the running system does not: restart the Pi once.")
    if running and not configured and overlay is not None:
        problems.append("The overlay is running but config.txt no longer has it; it goes away at the next restart.")
    if configured and running and config_gpio is not None and running_gpio not in (None, config_gpio):
        problems.append(f"config.txt says GPIO{config_gpio} but the running system drives GPIO{running_gpio}: restart the Pi.")

    gpio = running_gpio if running_gpio is not None else config_gpio
    level: str | None = None
    if gpio is not None:
        if gpio not in FREE_GPIO_PINS:
            problems.append(f"GPIO{gpio} is used by something else in this build; the OFF wire belongs on GPIO{DEFAULT_GPIO}.")
        elif battery_pin is not None and gpio == battery_pin:
            problems.append(f"GPIO{gpio} is also the low-battery pin. Move the low-battery wire to another free pin.")
        if running:
            level = pin_level(gpio, runner)
            if level == "high":
                problems.append(
                    f"GPIO{gpio} reads HIGH while the player is running. It must stay low until the power-off, "
                    "or the switch would turn the player off at once."
                )
    return RealOffStatus(configured, config_gpio, running, running_gpio, level, tuple(problems))


def summary_text(status: RealOffStatus) -> tuple[str, bool]:
    """One sentence for the setup page and the command line, and whether it is good news."""
    if status.problems:
        return status.problems[0], False
    if status.configured and status.running:
        pin = status.gpio
        header = GPIO_PHYSICAL_PINS.get(pin, "?") if pin is not None else "?"
        return (
            f"Real power-off is on: a power-off ends with a pulse on GPIO{pin} (header pin {header}) "
            "that tells the power switch to cut the power.",
            True,
        )
    if status.configured:
        return "Real power-off is set in config.txt and starts at the next restart.", True
    return (
        "Real power-off is not set up: Power off halts the player but the battery keeps feeding it. "
        "See docs/battery.md, \"A real power-off\".",
        True,
    )


def report(status: RealOffStatus) -> list[str]:
    """The lines `python -m playbox.real_off` prints."""
    lines = []
    if status.configured:
        lines.append(f"config.txt: gpio-poweroff on GPIO{status.config_gpio}")
    else:
        lines.append("config.txt: no gpio-poweroff line (install with --real-off once the switch is wired)")
    if status.running is None:
        lines.append("running system: could not look (this is not a Pi, or /proc/device-tree is unreadable)")
    elif status.running:
        lines.append(f"running system: overlay loaded, driving GPIO{status.running_gpio}")
    else:
        lines.append("running system: overlay not loaded")
    if status.level is not None:
        lines.append(f"GPIO{status.gpio} now reads {status.level.upper()} (low is right until a power-off)")
    for problem in status.problems:
        lines.append(f"PROBLEM: {problem}")
    text, _ = summary_text(status)
    lines.append(text)
    return lines


def main(argv: list[str] | None = None) -> int:
    del argv
    battery_pin: int | None = None
    try:
        from .config import load_config

        battery = load_config().battery_settings
        if battery.mode == BATTERY_MODE_PIN:
            battery_pin = battery.gpio_pin
    except Exception:  # the check must still work when the player's settings cannot be read
        pass
    status = read_status(battery_pin=battery_pin)
    for line in report(status):
        print(line)
    return 0 if status.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
