"""The low-power NFC reader: the chip polls by itself (InAutoPoll) and the Pi reads one status byte every so often.

Why: the classic poll (read_passive_target) leaves the chip scanning, radio on, after the host stops waiting, so with a new poll every
0.42 s the radio was on nearly all the time. Measured on the real chip on 12 December 2026: the chip answered a one-shot InAutoPoll in
76 ms and left its radio off on an empty reader; the raw answer for a card was `01 10 09 01 00 04 08 04 bb113754`.
The chip here is a fake that records the commands it is sent.
"""
from __future__ import annotations

import io
import os
import queue
import threading
import time
import unittest
from unittest.mock import patch

from playbox import display_service, nfc_reader
from playbox.appliance_io import InputEvent
from playbox.config import AppConfig
from playbox.nfc_reader import (
    ACTIVE_CHECK_SECONDS,
    ACTIVE_PERIOD,
    IDLE_AFTER_SECONDS,
    IDLE_CHECK_SECONDS,
    IDLE_PERIOD,
    MAX_STATUS_ERRORS,
    RESTART_SECONDS,
    AutoPollUnavailable,
    NfcReader,
    Pn532AutoPollSource,
    default_source,
    parse_auto_poll_uid,
)

from tests.test_loop_performance import LoopCase
from tests.test_tv_service import KnobLoop

RADIO_OFF = ("call", 0x32, [0x01, 0x00])
CARD_ANSWER = bytes.fromhex("0110090100040804bb113754")  # what the real chip sent for the user's card


def poll(period: int) -> tuple:
    return ("send", 0x60, [0xFF, period, 0x10])


class FakeBus:
    def __init__(self, chip: "FakeChip") -> None:
        self.chip = chip

    def __enter__(self) -> "FakeBus":
        return self

    def __exit__(self, *args) -> bool:
        return False

    def readinto(self, buffer: bytearray) -> None:
        if self.chip.status_error:
            raise OSError(121, "Remote I/O error")
        buffer[0] = 1 if self.chip.answer is not None else 0


class FakeChip:
    def __init__(self, accepts: bool = True) -> None:
        self.commands: list[tuple] = []
        self.answer: bytes | None = None
        self.accepts = accepts
        self.status_error = False
        self._i2c = FakeBus(self)

    def call_function(self, command, response_length=0, params=b"", timeout=1):
        self.commands.append(("call", command, list(params)))
        return b""

    def send_command(self, command, params=b"", timeout=1) -> bool:
        self.commands.append(("send", command, list(params)))
        return self.accepts

    def process_response(self, command, response_length=0, timeout=1):
        self.commands.append(("response", command))
        answer, self.answer = self.answer, None
        return answer

    def power_down(self) -> bool:
        self.commands.append(("power_down",))
        return True


class FakeBusDriver:
    def __init__(self, log: list[tuple]) -> None:
        self.log = log

    def deinit(self) -> None:
        self.log.append(("deinit",))


class AnswerTest(unittest.TestCase):
    def test_the_real_answer_for_the_users_card_gives_its_uid(self) -> None:
        self.assertEqual(parse_auto_poll_uid(CARD_ANSWER), bytes.fromhex("bb113754"))

    def test_a_seven_byte_uid_is_read_whole(self) -> None:
        uid = bytes.fromhex("04a1b2c3d4e5f6")
        answer = bytes([1, 0x10, 12, 1, 0x00, 0x44, 0x00, 7]) + uid

        self.assertEqual(parse_auto_poll_uid(answer), uid)

    def test_no_target_or_an_answer_too_short_to_hold_one_is_no_card(self) -> None:
        for answer in (None, b"", bytes([0]), bytes([1]), bytes([1, 0x10, 9, 1, 0, 4]), bytes([1, 0x10, 9, 1, 0, 4, 8, 0]), bytes([1, 0x10, 9, 1, 0, 4, 8, 4, 0xAA])):
            with self.subTest(answer=answer):
                self.assertIsNone(parse_auto_poll_uid(answer))


class SourceTest(unittest.TestCase):
    def make(self, accepts: bool = True, now: list[float] | None = None):
        chip = FakeChip(accepts)
        clock = now if now is not None else [0.0]
        source = Pn532AutoPollSource(pn532=chip, i2c=FakeBusDriver(chip.commands), clock=lambda: clock[0])
        return source, chip, clock

    def test_starting_switches_the_radio_off_and_starts_the_chips_own_polling(self) -> None:
        _source, chip, _clock = self.make()

        self.assertEqual(chip.commands, [RADIO_OFF, poll(ACTIVE_PERIOD)])

    def test_a_chip_that_will_not_poll_by_itself_is_reported_so_the_classic_way_can_be_used(self) -> None:
        with self.assertRaises(AutoPollUnavailable):
            self.make(accepts=False)

    def test_with_nothing_waiting_a_check_costs_one_status_read_and_sends_nothing(self) -> None:
        source, chip, _clock = self.make()
        chip.commands.clear()

        for _ in range(20):
            self.assertIsNone(source.read_uid(0.1))

        self.assertEqual(chip.commands, [])

    def test_a_card_is_read_then_the_radio_is_switched_off_and_the_poll_started_again(self) -> None:
        source, chip, _clock = self.make()
        chip.commands.clear()
        chip.answer = CARD_ANSWER

        uid = source.read_uid(0.1)

        self.assertEqual(uid, bytes.fromhex("bb113754"))
        self.assertEqual(chip.commands, [("response", 0x60), RADIO_OFF, poll(ACTIVE_PERIOD)])  # a poll that found a card leaves the radio on

    def test_an_answer_with_no_card_in_it_is_no_card_and_the_poll_goes_on(self) -> None:
        source, chip, _clock = self.make()
        chip.commands.clear()
        chip.answer = bytes([0])

        self.assertIsNone(source.read_uid(0.1))
        self.assertEqual(chip.commands[-2:], [RADIO_OFF, poll(ACTIVE_PERIOD)])

    def test_going_idle_slows_both_the_chips_period_and_the_checks_and_waking_restores_them(self) -> None:
        source, chip, _clock = self.make()
        self.assertEqual(source.rest_seconds, ACTIVE_CHECK_SECONDS)
        chip.commands.clear()

        source.set_idle(True)
        self.assertEqual(source.rest_seconds, IDLE_CHECK_SECONDS)
        self.assertIsNone(source.read_uid(0.1))  # the new period is sent at the next check
        self.assertEqual(chip.commands, [RADIO_OFF, poll(IDLE_PERIOD)])

        chip.commands.clear()
        source.set_idle(True)  # no change: nothing to send
        source.read_uid(0.1)
        self.assertEqual(chip.commands, [])
        source.set_idle(False)
        source.read_uid(0.1)
        self.assertEqual(source.rest_seconds, ACTIVE_CHECK_SECONDS)
        self.assertEqual(chip.commands, [RADIO_OFF, poll(ACTIVE_PERIOD)])

    def test_the_poll_is_started_again_every_minute_in_case_the_chip_lost_it(self) -> None:
        source, chip, clock = self.make()
        chip.commands.clear()
        clock[0] = RESTART_SECONDS - 1
        source.read_uid(0.1)
        self.assertEqual(chip.commands, [])

        clock[0] = RESTART_SECONDS + 1
        source.read_uid(0.1)

        self.assertEqual(chip.commands, [RADIO_OFF, poll(ACTIVE_PERIOD)])

    def test_status_reads_that_fail_are_no_card_until_too_many_in_a_row(self) -> None:
        source, chip, _clock = self.make()
        chip.status_error = True

        for _ in range(MAX_STATUS_ERRORS - 1):
            self.assertIsNone(source.read_uid(0.1))
        with self.assertRaises(OSError):
            source.read_uid(0.1)

    def test_one_good_status_read_clears_the_count_of_failures(self) -> None:
        source, chip, _clock = self.make()
        chip.status_error = True
        for _ in range(MAX_STATUS_ERRORS - 1):
            source.read_uid(0.1)
        chip.status_error = False
        source.read_uid(0.1)
        chip.status_error = True

        for _ in range(MAX_STATUS_ERRORS - 1):
            self.assertIsNone(source.read_uid(0.1))

    def test_close_switches_the_radio_off_puts_the_chip_to_sleep_then_releases_the_bus(self) -> None:
        source, chip, _clock = self.make()
        chip.commands.clear()

        source.close()

        self.assertEqual(chip.commands, [RADIO_OFF, ("power_down",), ("deinit",)])

    def test_close_goes_on_when_the_chip_will_not_answer(self) -> None:
        source, chip, _clock = self.make()

        def broken(*args, **kwargs):
            raise RuntimeError("bus error")

        chip.call_function = broken
        chip.power_down = broken
        chip.commands.clear()

        with patch("builtins.print"):
            source.close()

        self.assertEqual(chip.commands, [("deinit",)])


class ChoosingTheSourceTest(unittest.TestCase):
    def test_the_low_power_reader_is_the_default(self) -> None:
        marker = object()
        with patch.dict(os.environ, {}, clear=False), patch.object(nfc_reader, "Pn532AutoPollSource", return_value=marker), patch("builtins.print"):
            os.environ.pop("PLAYBOX_NFC_POLL", None)
            self.assertIs(default_source(), marker)

    def test_the_environment_brings_back_the_classic_poll(self) -> None:
        marker = object()
        with patch.dict(os.environ, {"PLAYBOX_NFC_POLL": "classic"}), patch.object(nfc_reader, "Pn532I2cSource", return_value=marker), patch.object(
            nfc_reader, "Pn532AutoPollSource", side_effect=AssertionError("must not be tried")
        ):
            self.assertIs(default_source(), marker)

    def test_a_chip_that_will_not_poll_by_itself_falls_back_to_the_classic_poll(self) -> None:
        marker = object()
        with patch.dict(os.environ, {}, clear=False), patch.object(nfc_reader, "Pn532AutoPollSource", side_effect=AutoPollUnavailable("no")), patch.object(
            nfc_reader, "Pn532I2cSource", return_value=marker
        ), patch("builtins.print"):
            os.environ.pop("PLAYBOX_NFC_POLL", None)
            self.assertIs(default_source(), marker)

    def test_a_reader_that_is_not_there_is_an_error_not_a_fallback(self) -> None:
        with patch.dict(os.environ, {}, clear=False), patch.object(nfc_reader, "Pn532AutoPollSource", side_effect=OSError("no I2C device")), patch.object(
            nfc_reader, "Pn532I2cSource", side_effect=AssertionError("must not be tried")
        ):
            os.environ.pop("PLAYBOX_NFC_POLL", None)
            with self.assertRaises(OSError):
                default_source()


class ReaderPacingTest(unittest.TestCase):
    def run_reader(self, source, seconds: float, clock=time.monotonic) -> queue.SimpleQueue:
        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        reader = NfcReader(uids, source_factory=lambda: source, clock=clock)
        with patch("builtins.print"):
            reader.start()
            time.sleep(seconds)
            reader.close()
        return uids

    def test_a_source_names_its_own_rest_between_checks(self) -> None:
        class Quick:
            rest_seconds = 0.002

            def __init__(self) -> None:
                self.calls = 0

            def read_uid(self, timeout):
                self.calls += 1
                return None

            def close(self) -> None:
                pass

        source = Quick()
        self.run_reader(source, 0.3)

        self.assertGreater(source.calls, 20)

    def test_a_classic_source_keeps_its_old_pace(self) -> None:
        class Classic:
            def __init__(self) -> None:
                self.calls = 0

            def read_uid(self, timeout):
                self.calls += 1
                return None

            def close(self) -> None:
                pass

        source = Classic()
        self.run_reader(source, 0.25)

        self.assertLessEqual(source.calls, 2)  # POLL_PAUSE_SECONDS = 0.30

    def test_the_reader_tells_the_source_when_it_has_been_idle_and_when_it_is_used_again(self) -> None:
        now = [0.0]
        seen: list[bool] = []

        class Recording:
            rest_seconds = 0.002

            def set_idle(self, idle: bool) -> None:
                seen.append(idle)

            def read_uid(self, timeout):
                return None

            def close(self) -> None:
                pass

        uids: queue.SimpleQueue[str] = queue.SimpleQueue()
        reader = NfcReader(uids, source_factory=lambda: Recording(), clock=lambda: now[0])
        with patch("builtins.print"):
            reader.start()
            time.sleep(0.05)
            self.assertEqual(set(seen), {False})  # just started: active
            now[0] = IDLE_AFTER_SECONDS + 1
            time.sleep(0.05)
            self.assertEqual(seen[-1], True)  # two minutes with nothing happening: idle
            reader.note_activity()
            time.sleep(0.05)
            self.assertEqual(seen[-1], False)  # a knob was turned: active again
            now[0] += IDLE_AFTER_SECONDS + 1
            time.sleep(0.05)
            self.assertEqual(seen[-1], True)
            reader.handle_uid(bytes.fromhex("04a1b2c3"))  # a card is activity too
            time.sleep(0.05)
            reader.close()

        self.assertEqual(seen[-1], False)

    def test_a_card_left_on_the_reader_is_still_reported_once(self) -> None:
        class Sticky:
            rest_seconds = 0.002

            def read_uid(self, timeout):
                return bytes.fromhex("bb113754")  # found again and again

            def close(self) -> None:
                pass

        uids = self.run_reader(Sticky(), 0.2)

        self.assertEqual(uids.get_nowait(), "BB113754")
        self.assertTrue(uids.empty())


class ActivityFromTheLoopTest(KnobLoop, LoopCase):
    """Any use of the player (here a knob) tells the card reader, so it polls at the quicker rate while someone is there."""

    run_seconds = 30.0

    def test_a_knob_turn_is_activity_for_the_card_reader(self) -> None:
        outer = self
        noted: list[float] = []
        self.config = AppConfig(nfc_enabled=True)

        class FakeNav:
            def __init__(me, events, nav=None) -> None:
                outer.events = events

        class FakeReader:
            def __init__(me, uids) -> None:
                pass

            def start(me) -> None:
                pass

            def note_activity(me) -> None:
                noted.append(outer.clock.elapsed())

            def close(me) -> None:
                pass

        self.clock.at(10, lambda: self.events.put(InputEvent("nav", 1)))
        with patch.object(display_service, "NavigationRotaryInput", FakeNav), patch.object(display_service, "NfcReader", FakeReader):
            self.run_with_knobs()

        self.assertTrue(any(9.9 <= seconds <= 11.0 for seconds in noted), noted)
        self.assertLessEqual(len(noted), 5)  # about the turn itself, not the passes of an idle loop

    def test_a_reader_without_the_method_is_no_problem(self) -> None:
        self.config = AppConfig(nfc_enabled=True)

        class OldReader:
            def __init__(me, uids) -> None:
                pass

            def start(me) -> None:
                pass

            def close(me) -> None:
                pass

        class FakeNav:
            def __init__(me, events, nav=None) -> None:
                self.events = events

        self.clock.at(10, lambda: self.events.put(InputEvent("nav", 1)))
        with patch.object(display_service, "NavigationRotaryInput", FakeNav), patch.object(display_service, "NfcReader", OldReader):
            self.run_with_knobs()


if __name__ == "__main__":
    unittest.main()
