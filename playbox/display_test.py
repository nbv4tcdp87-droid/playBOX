from __future__ import annotations

import argparse
import time

from .epaper import DEFAULT_BUSY_PIN, DEFAULT_ROTATION, DEFAULT_SPEED_HZ, EpaperDisplay
from .rotary_ui import HomeFrame, TwoLineFrame, VolumeFrame, WifiSetupFrame
from .wifi import SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL


def run_epaper_test(args: argparse.Namespace) -> None:
    """Draw a few screens, the first with a full refresh (a flash) and the rest as partial ones, and report how long each took."""
    display = EpaperDisplay(
        spi_bus=args.spi_bus,
        spi_device=args.spi_device,
        dc_pin=args.dc_pin,
        reset_pin=args.reset_pin,
        busy_pin=args.busy_pin,
        max_speed_hz=args.speed or DEFAULT_SPEED_HZ,
        rotation=args.epaper_rotation,
    )
    frames = [
        ("full refresh: the screen flashes", TwoLineFrame("e-paper test", "Waveshare 2.13 inch V4")),
        ("partial refresh", WifiSetupFrame(SETUP_HOTSPOT_SSID, SETUP_HOTSPOT_URL)),
        ("partial refresh", HomeFrame("The Hobbit", "J.R.R. Tolkien")),
        ("partial refresh", VolumeFrame(40)),
        ("partial refresh", TwoLineFrame("Pins", "DC24 RST25 BUSY23 CS8")),
    ]
    try:
        for label, frame in frames:
            started = time.monotonic()
            display.show(frame)
            drawn = display.wait_until_drawn(timeout=60)
            took = time.monotonic() - started
            print(f"{label}: {'drawn' if drawn else 'NOT drawn (see the messages above)'} in {took:.1f} s")
            if not drawn:
                break
            time.sleep(args.pause)
        print("If the picture is upside down, run again with --epaper-rotation 0 (and use the same option in the service).")
    finally:
        display.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Show a simple test pattern on the e-paper display.")
    parser.add_argument("--spi-bus", type=int, default=0)
    parser.add_argument("--spi-device", type=int, default=0)
    parser.add_argument("--dc-pin", type=int, default=24)
    parser.add_argument("--reset-pin", type=int, default=25)
    parser.add_argument("--busy-pin", type=int, default=DEFAULT_BUSY_PIN)
    parser.add_argument("--speed", type=int, default=None)
    parser.add_argument("--epaper-rotation", type=int, choices=(0, 180), default=DEFAULT_ROTATION)
    parser.add_argument("--pause", type=float, default=3.0, help="seconds to leave each picture on")
    run_epaper_test(parser.parse_args())


if __name__ == "__main__":
    main()
