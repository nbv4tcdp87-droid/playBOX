from __future__ import annotations

import contextlib
import io
import os
import threading
import unittest
from unittest.mock import MagicMock, patch

from playbox import display_service, witty_pi
from playbox.battery import BATTERY_MODE_WITTY, BatterySettings, BatteryWatcher, WittySensor
from playbox.config import AppConfig
from playbox.gpio_edges import FLAG_INPUT, FLAG_OUTPUT, GPIO_V2_LINE_SET_VALUES_IOCTL, LineEvent
from playbox.rotary_ui import TwoLineFrame
from playbox.witty_pi import (
    LEVELS,
    ButtonWatcher,
    LevelMeter,
    NotAWittyPi,
    PowerBoard,
    WittyBoard,
    level_for_volts,
    send_sys_up,
)
from tests.fake_witty import FakeWitty
from tests.test_loop_performance import LoopCase

MAKERS_DELAY = 70  # tenths of a second, the firmware's default power cut delay


def quietly(action):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = action()
    return result, output.getvalue()


def board_on(fake: FakeWitty) -> WittyBoard:
    return WittyBoard(bus_factory=lambda _bus: fake, sleep=lambda _seconds: None)


class WittyBoardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeWitty()

    def test_another_chip_at_the_address_is_refused(self) -> None:
        for firmware_id in (0x00, 0x26, 0x36):  # nothing useful, and the two sister boards without a battery
            fake = FakeWitty(firmware_id=firmware_id)
            with self.assertRaises(NotAWittyPi):
                board_on(fake)
            self.assertEqual(fake.closed, 1)

    def test_a_missing_board_is_an_error_and_releases_the_bus(self) -> None:
        self.fake.failures = 99
        with self.assertRaises(OSError):
            board_on(self.fake)
        self.assertEqual(self.fake.closed, 1)

    def test_a_transfer_that_fails_is_tried_again(self) -> None:
        board = board_on(self.fake)
        self.fake.failures = 2
        self.assertEqual(board.read(12), 8)
        self.fake.failures = 3
        with self.assertRaises(OSError):
            board.read(12)

    def test_settings_are_written_once_and_only_when_they_differ(self) -> None:
        board = board_on(self.fake)

        self.assertEqual(board.apply_settings(), [21, 22])  # its own low-battery figure was already right
        self.assertEqual(self.fake.writes, [(21, 250), (22, 0)])
        self.assertEqual(board.apply_settings(), [])
        self.assertEqual(len(self.fake.writes), 2)

    def test_volts_come_from_two_registers(self) -> None:
        self.fake.battery_volts = 3.07
        self.assertAlmostEqual(board_on(self.fake).volts(), 3.07)
        self.fake.battery_volts = 0.4
        with self.assertRaises(ValueError):
            board_on(self.fake).volts()

    def test_calibration_keeps_the_correction_signed(self) -> None:
        board = board_on(self.fake)
        self.fake.battery_volts = 3.90
        self.assertEqual(board.calibrate(3.95), (20, 25))
        self.assertEqual(board.calibrate(3.60), (25, -5))
        self.assertEqual(self.fake.registers[24], 251)
        self.assertEqual(board.calibrate(3.92), (-5, -3))
        with self.assertRaises(ValueError):
            board.calibrate(12.0)


class LevelTest(unittest.TestCase):
    def test_the_table_only_goes_up(self) -> None:
        self.assertEqual(sorted(LEVELS), list(LEVELS))
        self.assertEqual([level for _volts, level in LEVELS], sorted(level for _volts, level in LEVELS))

    def test_ends_and_middle(self) -> None:
        self.assertEqual((level_for_volts(2.9), level_for_volts(3.22), level_for_volts(4.15), level_for_volts(4.4)), (0, 0, 100, 100))
        self.assertAlmostEqual(level_for_volts(3.79), 50)
        self.assertAlmostEqual(level_for_volts(3.86), 65)

    def test_a_jumping_reading_does_not_move_the_level(self) -> None:
        meter = LevelMeter()
        shown = [meter.update(3.85 + (0.03 if n % 2 else -0.03)) for n in range(200)]
        self.assertLessEqual(len(set(shown[20:])), 1, shown)

    def test_a_falling_battery_reaches_empty(self) -> None:
        meter = LevelMeter()
        shown = [meter.update(4.15 - n * 0.001) for n in range(900)]
        self.assertEqual(shown[0], 100)
        self.assertEqual(shown, sorted(shown, reverse=True))
        self.assertLessEqual(shown[-1], 5)


class SensorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeWitty()
        self.watcher = BatteryWatcher(sensor_factory=lambda _settings: WittySensor(board_on(self.fake)), wall_clock=lambda: 1000.0)
        self.watcher.configure(BatterySettings(mode=BATTERY_MODE_WITTY))

    def run_for(self, start: float, seconds: float):
        updates = [self.watcher.poll(start + n) for n in range(int(seconds))]
        return updates

    def test_on_battery_it_has_a_level(self) -> None:
        status = self.watcher.poll(0.0).status
        self.assertEqual((status.mode, status.percent, status.voltage, status.plugged_in, status.low), ("witty", 70, 3.9, False, False))

    def test_plugged_in_there_is_no_level_no_warning_and_no_shutdown(self) -> None:
        self.fake.registers[7] = 0
        updates = self.run_for(0, 120)
        self.assertTrue(all(update.status.plugged_in and update.status.percent is None for update in updates))
        self.assertFalse(any(update.announce_low or update.shutdown for update in updates))

    def test_an_empty_battery_shuts_down_and_plugging_in_stops_that(self) -> None:
        self.fake.battery_volts = 3.3
        self.assertTrue(any(update.shutdown for update in self.run_for(0, 40)))

        self.watcher.rearm()
        self.run_for(100, 15)
        self.fake.registers[7] = 0
        plugged = self.run_for(115, 60)
        self.assertFalse(any(update.shutdown for update in plugged))
        self.assertFalse(plugged[-1].status.low)
        self.assertLessEqual([update.status.low for update in plugged].index(False), 5)  # no two-minute wait

    def test_the_level_starts_again_after_charging(self) -> None:
        self.fake.battery_volts = 3.7
        self.run_for(0, 10)
        self.fake.registers[7] = 0
        self.run_for(10, 10)
        self.fake.registers[7], self.fake.battery_volts = 2, 4.2
        self.assertEqual(self.run_for(20, 6)[-1].status.percent, 100)


class PinTest(unittest.TestCase):
    def test_the_kernel_call_that_drives_a_pin(self) -> None:
        self.assertEqual(GPIO_V2_LINE_SET_VALUES_IOCTL, 0xC010B40F)

    def test_sys_up_is_two_pulses_and_then_the_pin_is_an_input_again(self) -> None:
        log: list = []

        def lines(offsets, flags):
            log.append(("ask", offsets, "out" if flags & FLAG_OUTPUT else "in" if flags & FLAG_INPUT else "?"))
            made = MagicMock()
            made.set_all.side_effect = lambda high: log.append(high)
            made.close.side_effect = lambda: log.append("close")
            return made

        send_sys_up(lines, sleep=lambda _seconds: None)

        self.assertEqual(log, [("ask", [17], "out"), True, False, True, False, "close", ("ask", [17], "in"), "close"])

    def test_the_button_thread_reports_an_edge_and_stops(self) -> None:
        read, write = os.pipe()
        self.addCleanup(os.close, write)
        lines = MagicMock(fd=read)
        lines.read_events.side_effect = lambda: [LineEvent(0, False, 4)] if os.read(read, 1) else []
        lines.close.side_effect = lambda: os.close(read)
        pressed = threading.Event()
        watcher = ButtonWatcher(pressed.set, lambda _offsets, _flags: lines)

        os.write(write, b"x")
        self.assertTrue(pressed.wait(2.0))
        watcher.close()
        self.assertFalse(watcher._thread.is_alive())
        lines.close.assert_called_once()


class PowerBoardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.time = 0.0
        self.fake = FakeWitty(lambda: self.time)
        self.asked = 0
        self.buttons: list[MagicMock] = []
        self.power = PowerBoard(self.find, self.button, self.fake.sys_up, lambda: self.time)

    def find(self) -> WittyBoard:
        self.asked += 1
        return board_on(self.fake)

    def button(self, on_press) -> MagicMock:
        self.fake.on_button = on_press
        self.buttons.append(MagicMock())
        return self.buttons[-1]

    def poll_at(self, seconds: float) -> str:
        self.time = seconds
        reason, self.said = quietly(lambda: self.power.poll(seconds))
        if self.power._sender is not None:
            self.power._sender.join()
        return reason

    def test_it_does_nothing_until_it_is_chosen(self) -> None:
        self.poll_at(60)
        self.assertEqual((self.asked, self.buttons, self.fake.system_up), (0, [], False))
        self.assertFalse(self.power.holds_power_off)

    def test_without_the_board_no_pin_is_touched_and_it_is_said_once(self) -> None:
        self.power.configure(True)
        self.fake.failures = 10_000
        said = []
        for second in range(60, 120):
            self.poll_at(second)
            said.append(self.said)
        self.assertEqual(self.asked, 4)  # every 15 s
        self.assertEqual("".join(said).count("not ready"), 1)
        self.assertEqual(self.buttons, [])
        self.assertFalse(self.fake.system_up)
        self.assertFalse(self.power.holds_power_off)

    def test_the_board_is_set_up_and_told_that_the_pi_is_up_after_half_a_minute(self) -> None:
        self.power.configure(True)
        self.poll_at(15)
        self.assertEqual(self.fake.registers[21], 250)
        self.assertTrue(self.power.holds_power_off)
        self.assertFalse(self.fake.system_up)
        self.poll_at(31)
        self.assertTrue(self.fake.system_up)
        self.assertFalse(self.power.holds_power_off)

    def test_a_press_and_a_flat_battery_are_told_apart(self) -> None:
        self.power.configure(True)
        self.poll_at(31)
        self.assertEqual(self.poll_at(40), "")
        self.fake.press()
        self.assertEqual(self.poll_at(41), "button")
        self.assertEqual(self.poll_at(42), "")
        self.fake.press(reason=4)
        self.assertEqual(self.poll_at(43), "battery")

    def test_a_press_still_counts_when_the_bus_fails(self) -> None:
        self.power.configure(True)
        self.poll_at(31)
        self.fake.press()
        self.fake.failures = 99
        self.assertEqual(self.poll_at(32), "button")

    def test_choosing_something_else_lets_go_of_everything(self) -> None:
        self.power.configure(True)
        self.poll_at(31)
        self.power.configure(False)
        self.buttons[0].close.assert_called_once()
        self.assertEqual(self.fake.closed, 1)
        self.assertEqual(self.poll_at(60), "")


class WholePlayerTest(LoopCase):
    """The real display loop with the board's firmware rules on the other end, from "wants off" to the power cut."""

    run_seconds = 240.0
    linux_needs = 18.0  # from systemd being asked until the Pi has halted: longer than the maker's 7 s

    def setUp(self) -> None:
        super().setUp()
        self.config = AppConfig(battery_mode="witty")
        self.boot = self.clock.elapsed
        self.fake = FakeWitty(self.clock.elapsed)
        self.fake.set_txd(True)
        self.asked_at: float | None = None
        self.halted_at: float | None = None

        def button(on_press):
            self.fake.on_button = on_press
            return MagicMock()

        def made():
            power = PowerBoard(lambda: board_on(self.fake), button, self.fake.sys_up, lambda: self.boot() + 10.0)
            real = power._arm_when_due

            def arm_and_wait():
                real()
                if power._sender is not None:
                    power._sender.join()

            power._arm_when_due = arm_and_wait
            return power

        def poweroff(reason):
            self.asked_at, self.reason = self.clock.elapsed(), reason
            self.clock.at(self.asked_at + self.linux_needs, self.halt)

        for patcher in (
            patch.object(display_service, "PowerBoard", made),
            patch.object(display_service, "request_poweroff", side_effect=poweroff),
            patch.object(display_service, "system_is_shutting_down", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def halt(self) -> None:
        self.halted_at = self.clock.elapsed()
        self.fake.tick()
        self.power_when_halted = self.fake.power
        self.fake.set_txd(False)

    def finish(self) -> str:
        text = self.run_loop()
        self.clock.now += 60
        self.fake.tick()
        return text

    def test_the_button_shuts_down_cleanly_before_the_power_goes(self) -> None:
        self.clock.at(60, self.fake.press)
        self.finish()

        self.assertEqual(self.reason, "button")
        self.assertIn(TwoLineFrame("Shutting down", "Please wait..."), self.display.frames)
        self.assertTrue(self.power_when_halted, "the power went before the Pi had finished")
        self.assertFalse(self.fake.power)
        self.assertAlmostEqual(self.fake.power_cut_at, 85, delta=0.5)

    def test_the_makers_own_delay_would_have_cut_it_off(self) -> None:
        with patch.object(witty_pi, "SETTINGS", {21: MAKERS_DELAY}):
            self.clock.at(60, self.fake.press)
            self.finish()
        self.assertFalse(self.power_when_halted)

    def test_a_power_off_from_the_player_ends_with_the_power_cut(self) -> None:
        self.clock.at(60, lambda: self.start_from_web())
        self.finish()

        self.assertEqual(self.reason, "web")
        self.assertTrue(self.power_when_halted)
        self.assertFalse(self.fake.power)
        self.assertAlmostEqual(self.fake.power_cut_at, self.halted_at + 25, delta=0.5)

    def test_switched_off_right_after_the_start_it_waits_until_the_board_listens(self) -> None:
        self.clock.at(3, self.fake.press)
        self.finish()

        self.assertGreaterEqual(self.asked_at, 19.9)  # 30 s after Linux started
        self.assertTrue(self.power_when_halted)
        self.assertFalse(self.fake.power)

    def test_the_boards_own_low_battery_signal_says_battery_empty(self) -> None:
        self.clock.at(60, lambda: self.fake.press(reason=4))
        self.finish()

        self.assertEqual(self.reason, "battery")
        self.assertIn(TwoLineFrame("Battery empty", "Shutting down..."), self.display.frames)
        self.assertFalse(self.fake.power)

    def test_the_first_builds_player_never_looks_for_a_board(self) -> None:
        self.config = AppConfig(battery_mode="pin")
        self.clock.at(60, self.fake.press)
        self.finish()
        self.assertIsNone(self.asked_at)
        self.assertEqual((self.fake.writes, self.fake.system_up), ([], False))

    def start_from_web(self) -> None:
        from playbox.player_control import WebPlayerCommand

        commands = [[WebPlayerCommand("shutdown")]]
        patcher = patch.object(display_service, "consume_web_player_commands", side_effect=lambda: commands.pop() if commands else [])
        patcher.start()
        self.addCleanup(patcher.stop)


class RestartTest(unittest.TestCase):
    def test_a_restart_keeps_the_power_and_the_board_is_told_again(self) -> None:
        now = [100.0]
        fake = FakeWitty(lambda: now[0])
        fake.registers[21] = 250
        fake.sys_up()

        fake.set_txd(False)  # the old system is gone
        now[0] += 4
        fake.set_txd(True)  # the boot firmware has read config.txt
        now[0] += 12
        fake.sys_up()  # a player that starts this fast would not be heard ...
        self.assertFalse(fake.system_up)
        now[0] += witty_pi.ARM_AFTER_UPTIME_SECONDS - 12
        fake.sys_up()  # ... so it waits until Linux has been up for half a minute
        self.assertTrue(fake.power)
        self.assertTrue(fake.system_up)


class CommandLineTest(unittest.TestCase):
    def run_main(self, fake: FakeWitty, *argv: str) -> tuple[int, str]:
        with patch.object(witty_pi, "WittyBoard", lambda: board_on(fake)):
            return quietly(lambda: witty_pi.main(list(argv)))

    def test_report(self) -> None:
        code, text = self.run_main(FakeWitty())
        self.assertEqual(code, 0)
        self.assertIn("On battery: 3.90 V, about 70%", text)
        self.assertIn("power cut delay: 70 (the player will set 250)", text)

    def test_meter_needs_the_battery(self) -> None:
        fake = FakeWitty()
        fake.registers[7] = 0
        self.assertEqual(self.run_main(fake, "--meter", "3.9")[0], 1)
        self.assertEqual(fake.writes, [])
        fake.registers[7] = 2
        code, text = self.run_main(fake, "--meter", "3.95")
        self.assertEqual((code, fake.registers[24]), (0, 25))
        self.assertIn("from +0.20 V to +0.25 V", text)

    def test_no_board(self) -> None:
        fake = FakeWitty()
        fake.failures = 99
        code, text = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("No Witty Pi 4 L3V7 was found", text)


if __name__ == "__main__":
    unittest.main()
