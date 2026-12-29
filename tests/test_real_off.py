from __future__ import annotations

import io
import struct
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playbox import real_off
from playbox.real_off import (
    ConfigOverlay,
    RealOffStatus,
    parse_config,
    pin_level,
    read_config,
    read_status,
    report,
    running_overlay,
    summary_text,
)

GOOD_CONFIG = """\
# For more options see the docs
dtparam=audio=on

[cm4]
dtoverlay=gpio-poweroff,gpiopin=4

[all]
dtoverlay=vc4-kms-v3d
dtoverlay=gpio-poweroff,gpiopin=27
"""


def completed(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["pinctrl"], 0, stdout=stdout, stderr="")


def pinctrl_runner(level: str):
    text = {"low": "27: op dl pd | lo // GPIO27 = output\n", "high": "27: op dh pd | hi // GPIO27 = output\n"}[level]
    return lambda *args, **kwargs: completed(text)


class ParseConfigTest(unittest.TestCase):
    def test_no_line(self) -> None:
        self.assertEqual(parse_config("dtparam=audio=on\n"), ConfigOverlay())

    def test_line_for_the_player_and_the_other_models_section_is_ignored(self) -> None:
        overlay = parse_config(GOOD_CONFIG)
        self.assertTrue(overlay.present)
        self.assertEqual(overlay.gpio, 27)
        self.assertEqual(overlay.problems, ())

    def test_line_before_any_section_applies(self) -> None:
        self.assertEqual(parse_config("dtoverlay=gpio-poweroff,gpiopin=27\n").gpio, 27)

    def test_pi02_section_applies_but_other_sections_do_not(self) -> None:
        self.assertEqual(parse_config("[pi02]\ndtoverlay=gpio-poweroff,gpiopin=27\n").gpio, 27)
        self.assertFalse(parse_config("[pi5]\ndtoverlay=gpio-poweroff,gpiopin=27\n").present)
        self.assertFalse(parse_config("[cm4]\ndtoverlay=gpio-poweroff,gpiopin=27\n").present)

    def test_commented_line_is_ignored(self) -> None:
        self.assertFalse(parse_config("#dtoverlay=gpio-poweroff,gpiopin=27\n").present)

    def test_other_parameters_are_fine(self) -> None:
        overlay = parse_config("dtoverlay=gpio-poweroff,gpiopin=27,timeout_ms=5000\n")
        self.assertEqual((overlay.gpio, overlay.problems), (27, ()))

    def test_without_gpiopin_it_drives_the_volume_button(self) -> None:
        overlay = parse_config("dtoverlay=gpio-poweroff\n")
        self.assertTrue(overlay.present)
        self.assertEqual(overlay.gpio, 26)
        self.assertTrue(any("Volume knob" in problem for problem in overlay.problems))

    def test_active_low_is_flagged(self) -> None:
        overlay = parse_config("dtoverlay=gpio-poweroff,gpiopin=27,active_low\n")
        self.assertTrue(any("active_low" in problem for problem in overlay.problems))

    def test_unreadable_pin_is_flagged(self) -> None:
        overlay = parse_config("dtoverlay=gpio-poweroff,gpiopin=abc\n")
        self.assertTrue(any("unreadable" in problem for problem in overlay.problems))

    def test_a_different_overlay_is_not_this_one(self) -> None:
        self.assertFalse(parse_config("dtoverlay=gpio-shutdown,gpio_pin=27\n").present)

    def test_read_config_takes_the_first_readable_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.txt"
            path.write_text(GOOD_CONFIG, encoding="utf-8")
            overlay = read_config([str(Path(folder) / "missing.txt"), str(path)])
            self.assertEqual(overlay.gpio, 27)
            self.assertIsNone(read_config([str(Path(folder) / "missing.txt")]))


class RunningOverlayTest(unittest.TestCase):
    def make_tree(self, folder: str, pin: int | None) -> None:
        root = Path(folder)
        (root / "aliases").mkdir()
        (root / "aliases" / "serial0").write_text("x")
        (root / "soc").mkdir()
        (root / "soc" / "compatible").write_bytes(b"simple-bus\0")
        if pin is not None:
            node = root / "power_ctrl"
            node.mkdir()
            (node / "compatible").write_bytes(b"gpio-poweroff\0")
            (node / "gpios").write_bytes(struct.pack(">3I", 1, pin, 0))

    def test_finds_the_node_and_its_pin(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.make_tree(folder, 27)
            self.assertEqual(running_overlay(folder), (True, 27))

    def test_no_node(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.make_tree(folder, None)
            self.assertEqual(running_overlay(folder), (False, None))

    def test_no_device_tree(self) -> None:
        self.assertEqual(running_overlay("/nonexistent/device-tree"), (None, None))

    def test_node_without_a_readable_pin(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.make_tree(folder, 27)
            (Path(folder) / "power_ctrl" / "gpios").write_bytes(b"\0\0")
            self.assertEqual(running_overlay(folder), (True, None))


class PinLevelTest(unittest.TestCase):
    def test_reads_low_and_high(self) -> None:
        self.assertEqual(pin_level(27, pinctrl_runner("low")), "low")
        self.assertEqual(pin_level(27, pinctrl_runner("high")), "high")

    def test_unreadable_output_is_none(self) -> None:
        self.assertIsNone(pin_level(27, lambda *a, **k: completed("nonsense\n")))

    def test_missing_pinctrl_is_none(self) -> None:
        def missing(*args, **kwargs):
            raise FileNotFoundError("pinctrl")

        self.assertIsNone(pin_level(27, missing))


class ReadStatusTest(unittest.TestCase):
    def status(self, *, config: str | None, pin: int | None, level: str = "low", battery_pin: int | None = None) -> RealOffStatus:
        with tempfile.TemporaryDirectory() as folder:
            config_path = Path(folder) / "config.txt"
            if config is not None:
                config_path.write_text(config, encoding="utf-8")
            tree = Path(folder) / "dt"
            tree.mkdir()
            if pin is not None:
                node = tree / "power_ctrl"
                node.mkdir()
                (node / "compatible").write_bytes(b"gpio-poweroff\0")
                (node / "gpios").write_bytes(struct.pack(">3I", 1, pin, 0))
            return read_status(
                config_paths=[str(config_path)],
                device_tree=str(tree),
                runner=pinctrl_runner(level),
                battery_pin=battery_pin,
            )

    def test_not_set_up_is_fine(self) -> None:
        status = self.status(config="dtparam=audio=on\n", pin=None)
        self.assertTrue(status.ok)
        self.assertFalse(status.configured)
        self.assertIsNone(status.level)
        text, good = summary_text(status)
        self.assertTrue(good)
        self.assertIn("not set up", text)

    def test_set_up_and_running(self) -> None:
        status = self.status(config=GOOD_CONFIG, pin=27)
        self.assertTrue(status.ok, status.problems)
        self.assertEqual((status.configured, status.running, status.gpio, status.level), (True, True, 27, "low"))
        text, good = summary_text(status)
        self.assertTrue(good)
        self.assertIn("GPIO27", text)
        self.assertIn("header pin 13", text)

    def test_configured_but_not_restarted(self) -> None:
        status = self.status(config=GOOD_CONFIG, pin=None)
        self.assertFalse(status.ok)
        self.assertIn("restart", status.problems[0])

    def test_running_but_removed_from_config(self) -> None:
        status = self.status(config="dtparam=audio=on\n", pin=27)
        self.assertFalse(status.ok)
        self.assertIn("no longer", status.problems[0])

    def test_config_and_running_pin_disagree(self) -> None:
        status = self.status(config=GOOD_CONFIG, pin=22)
        self.assertFalse(status.ok)
        self.assertTrue(any("GPIO27" in problem and "GPIO22" in problem for problem in status.problems))

    def test_a_pin_the_build_uses_is_refused(self) -> None:
        status = self.status(config="dtoverlay=gpio-poweroff\n", pin=26)
        self.assertFalse(status.ok)
        self.assertTrue(any("used by something else" in problem for problem in status.problems))

    def test_clash_with_the_low_battery_pin(self) -> None:
        status = self.status(config=GOOD_CONFIG, pin=27, battery_pin=27)
        self.assertFalse(status.ok)
        self.assertTrue(any("low-battery pin" in problem for problem in status.problems))
        self.assertTrue(self.status(config=GOOD_CONFIG, pin=27, battery_pin=17).ok)

    def test_pin_reading_high_while_running_is_a_problem(self) -> None:
        status = self.status(config=GOOD_CONFIG, pin=27, level="high")
        self.assertFalse(status.ok)
        self.assertIn("HIGH", status.problems[0])

    def test_no_config_file_and_no_device_tree(self) -> None:
        status = read_status(config_paths=["/nonexistent/config.txt"], device_tree="/nonexistent/dt")
        self.assertTrue(status.ok)
        self.assertIsNone(status.running)
        self.assertFalse(status.configured)

    def test_configured_and_waiting_for_a_restart_message(self) -> None:
        text, good = summary_text(RealOffStatus(True, 27, None, None, None))
        self.assertTrue(good)
        self.assertIn("next restart", text)


class ReportTest(unittest.TestCase):
    def test_report_lines(self) -> None:
        lines = report(RealOffStatus(True, 27, True, 27, "low"))
        self.assertEqual(lines[0], "config.txt: gpio-poweroff on GPIO27")
        self.assertIn("running system: overlay loaded, driving GPIO27", lines)
        self.assertIn("GPIO27 now reads LOW (low is right until a power-off)", lines)
        self.assertTrue(lines[-1].startswith("Real power-off is on"))

    def test_report_for_a_player_without_it(self) -> None:
        lines = report(RealOffStatus(False, None, False, None, None))
        self.assertIn("config.txt: no gpio-poweroff line (install with --real-off once the switch is wired)", lines)
        self.assertIn("running system: overlay not loaded", lines)

    def test_report_off_a_pi(self) -> None:
        lines = report(RealOffStatus(False, None, None, None, None))
        self.assertTrue(any("not a Pi" in line for line in lines))

    def test_main_exit_code_follows_the_problems(self) -> None:
        for problems, code in (((), 0), (("something is wrong",), 1)):
            status = RealOffStatus(True, 27, True, 27, "low", problems)
            out = io.StringIO()
            with patch.object(real_off, "read_status", return_value=status), redirect_stdout(out):
                self.assertEqual(real_off.main([]), code)
            self.assertIn("config.txt: gpio-poweroff on GPIO27", out.getvalue())

    def test_main_passes_the_low_battery_pin(self) -> None:
        seen = {}

        def fake_status(**kwargs):
            seen.update(kwargs)
            return RealOffStatus(False, None, None, None, None)

        battery = SimpleNamespace(mode="pin", gpio_pin=17)
        with patch.object(real_off, "read_status", side_effect=fake_status), patch(
            "playbox.config.load_config", return_value=SimpleNamespace(battery_settings=battery)
        ), redirect_stdout(io.StringIO()):
            real_off.main([])
        self.assertEqual(seen["battery_pin"], 17)


if __name__ == "__main__":
    unittest.main()
