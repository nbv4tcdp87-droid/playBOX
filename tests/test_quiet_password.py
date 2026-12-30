"""Quiet hours switched at the player with a password, and the paired devices: the logic, the real loop, the setup page."""
from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

from playbox import display_service
from playbox.appliance_io import InputEvent
from playbox.bluetooth_audio import BluetoothDevice
from playbox.config import AppConfig, load_config, save_config
from playbox.display_service import PairedDevicesResult, paired_devices_result, switch_quiet_hours
from playbox.quiet_password import (
    MAX_WRONG_TRIES,
    WAIT_AFTER_WRONG_TRIES_SECONDS,
    PasswordTries,
    hash_password,
    password_matches,
    valid_password,
)
from playbox.rotary_ui import MenuFrame, PasswordFrame, TvListFrame, TwoLineFrame
from playbox.schedule import QuietDay, QuietHours, QuietStatus, default_quiet_days
from playbox.schedule_setup import save_quiet_hours, save_quiet_password
from tests.test_loop_performance import LoopCase
from tests.test_manage_media_server import TOKEN, MediaServerCase
from tests.test_tv_service import KnobLoop

WEDNESDAY_NOON = datetime(2026, 12, 30, 12, 0)
WEDNESDAY_NIGHT = datetime(2026, 12, 30, 21, 0)


def every_night() -> QuietHours:
    return QuietHours(False, {key: QuietDay(True, "20:00", "05:00") for key in default_quiet_days()})


class PasswordTest(unittest.TestCase):
    def test_only_four_plain_digits_are_a_password(self) -> None:
        self.assertTrue(valid_password("0000"))
        for bad in ("", "123", "12345", "12a4", "12 4", "1234\n", "١٢٣٤"):
            self.assertFalse(valid_password(bad), repr(bad))
            self.assertRaises(ValueError, hash_password, bad)

    def test_the_hash_hides_the_password_and_differs_each_time(self) -> None:
        first, second = hash_password("4072"), hash_password("4072")
        self.assertNotIn("4072", first.split("$")[0])
        self.assertNotEqual(first, second)
        self.assertTrue(password_matches("4072", first) and password_matches("4072", second))
        self.assertFalse(password_matches("4073", first))

    def test_nothing_matches_when_no_password_or_a_broken_one_is_saved(self) -> None:
        for saved in ("", "4072", "pbkdf2_sha256$x$y$z", "pbkdf2_sha256$0$a$b", "a$b$c$d$e", "md5$1$a$b", "pbkdf2_sha256$99999999999$a$b"):
            self.assertFalse(password_matches("4072", saved), saved)
            self.assertFalse(password_matches("", saved), saved)

    def test_a_pause_after_five_wrong_tries_in_a_row(self) -> None:
        tries = PasswordTries()
        for _ in range(MAX_WRONG_TRIES - 1):
            tries.note(False, 100.0)
        tries.note(True, 100.0)  # a right one starts the count again
        for _ in range(MAX_WRONG_TRIES - 1):
            tries.note(False, 100.0)
        self.assertEqual(tries.seconds_to_wait(100.0), 0.0)
        tries.note(False, 100.0)
        self.assertEqual(tries.seconds_to_wait(100.0), WAIT_AFTER_WRONG_TRIES_SECONDS)
        self.assertEqual(tries.seconds_to_wait(100.0 + WAIT_AFTER_WRONG_TRIES_SECONDS), 0.0)


class SwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        save_config(AppConfig(server_url="http://books", token="t", quiet_hours=every_night(), quiet_password=hash_password("4072")))
        self.tries = PasswordTries()

    def switch(self, password: str, now: float = 0.0, clock: datetime = WEDNESDAY_NOON):
        with patch("builtins.print"):
            return switch_quiet_hours(password, self.tries, now, clock)

    def test_the_right_password_switches_them_on_and_then_off(self) -> None:
        self.assertEqual(self.switch("4072"), TwoLineFrame("Quiet hours on", "Next at 8:00 PM"))
        self.assertTrue(load_config().quiet_hours.enabled)
        self.assertEqual(self.switch("4072"), TwoLineFrame("Quiet hours off", "Playback is allowed"))
        self.assertEqual(load_config(), replace(load_config(), server_url="http://books", token="t", quiet_hours=every_night()))

    def test_switched_on_during_quiet_time_it_says_until_when(self) -> None:
        self.assertEqual(self.switch("4072", clock=WEDNESDAY_NIGHT), TwoLineFrame("Quiet time", "Play again at 5:00 AM"))

    def test_switched_on_with_no_days_chosen_it_says_so(self) -> None:
        save_config(replace(load_config(), quiet_hours=QuietHours()))
        self.assertEqual(self.switch("4072"), TwoLineFrame("Quiet hours on", "No days are chosen yet"))

    def test_a_wrong_password_changes_nothing_and_five_mean_a_wait(self) -> None:
        for _ in range(MAX_WRONG_TRIES):
            self.assertEqual(self.switch("1111"), TwoLineFrame("Wrong password", "Nothing was changed"))
        self.assertEqual(self.switch("4072", now=1.0), TwoLineFrame("Too many tries", "Wait 5 minutes"))
        self.assertEqual(self.switch("4072", now=250.0), TwoLineFrame("Too many tries", "Wait 1 minute"))
        self.assertFalse(load_config().quiet_hours.enabled)
        self.assertEqual(self.switch("4072", now=301.0).top, "Quiet hours on")

    def test_a_password_that_was_removed_meanwhile_no_longer_works(self) -> None:
        save_quiet_password("")
        self.assertEqual(self.switch("4072").top, "Wrong password")

    def test_a_full_card_is_reported(self) -> None:
        with patch.object(display_service, "save_config", side_effect=OSError("no space")):
            self.assertEqual(self.switch("4072"), TwoLineFrame("Could not save", "Nothing was changed"))

    def test_saving_the_hours_on_the_page_keeps_the_password(self) -> None:
        save_quiet_hours(QuietHours(True))
        self.assertTrue(password_matches("4072", load_config().quiet_password))


ROWS = [
    {"address": "11:22:33:44:55:66", "name": "8BitDo Pro 2", "connected": False},
    {"address": "AA:BB:CC:DD:EE:FF", "name": "Speaker", "connected": True},
]
DEVICES = (("11:22:33:44:55:66", "8BitDo Pro 2", False), ("AA:BB:CC:DD:EE:FF", "Speaker", True))
SPEAKER = BluetoothDevice("AA:BB:CC:DD:EE:FF", "Speaker")


class PairedDevicesWorkerTest(unittest.TestCase):
    def look(self, forget=None, rows=ROWS, ok=True, available=True, speaker=SPEAKER) -> PairedDevicesResult:
        with patch("playbox.bluetooth_manage.list_paired_devices", return_value=rows), \
             patch("playbox.bluetooth_manage.forget_device", return_value={"ok": ok, "message": ""}) as self.forget, \
             patch("playbox.bluetooth_manage.bluetooth_state", return_value={"available": available, "powered": available}), \
             patch.object(display_service, "connected_bluetooth_audio_device", return_value=speaker):
            return paired_devices_result(forget)

    def test_looking_forgets_nothing(self) -> None:
        self.assertEqual(self.look(), PairedDevicesResult(DEVICES))
        self.forget.assert_not_called()

    def test_forgetting_a_controller_leaves_the_sound_alone(self) -> None:
        result = self.look(BluetoothDevice("11:22:33:44:55:66", "8BitDo Pro 2"))
        self.forget.assert_called_once_with("11:22:33:44:55:66")
        self.assertEqual((result.frame, result.sound_output_gone), (TwoLineFrame("Forgotten", "8BitDo Pro 2"), False))

    def test_forgetting_the_speaker_in_use_brings_the_sound_back(self) -> None:
        self.assertTrue(self.look(SPEAKER).sound_output_gone)
        self.assertFalse(self.look(SPEAKER, ok=False).sound_output_gone)
        self.assertEqual(self.look(SPEAKER, ok=False).frame, TwoLineFrame("Could not forget", "Speaker"))

    def test_none_paired_and_no_answer_are_told_apart(self) -> None:
        self.assertEqual(self.look(rows=[]), PairedDevicesResult())
        self.assertEqual(self.look(rows=[], available=False).frame, TwoLineFrame("Bluetooth failed", "It is not answering"))


class LoopTest(KnobLoop, LoopCase):
    run_seconds = 60.0

    def setUp(self) -> None:
        super().setUp()
        (self.media / "story.mp3").write_bytes(b"x")  # a stored book, so the menu (not the setup address) is on screen
        self.config = AppConfig(quiet_hours=every_night(), quiet_password=hash_password("0120"))
        self.asked: list = []
        self.answers = [PairedDevicesResult(DEVICES)]
        events = {}
        self.events = events

        class FakeNav:
            def __init__(me, queue_, nav=None) -> None:
                events["queue"] = queue_

        def worker(results, forget=None) -> None:
            self.asked.append(forget)
            results.put(self.answers.pop(0))

        for patcher in (
            patch("playbox.local_media.probe_duration", return_value=60.0),
            patch.object(display_service, "NavigationRotaryInput", FakeNav),
            patch.object(display_service, "save_config", side_effect=lambda config: setattr(self, "config", config)),
            patch.object(display_service, "start_paired_devices_worker", side_effect=worker),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.at = 10.0
        self.do("hold", 1, "click")  # the menu, then Settings (Bluetooth is off, so Enable is selected)

    def do(self, *steps) -> None:
        """Turn the Select knob by a number of steps, "click" it or "hold" it, half a second apart."""
        for step in steps:
            name, count = ("nav", step) if isinstance(step, int) else (f"nav_{step}", 0)
            self.clock.at(self.at, lambda name=name, count=count: self.events["queue"].put(InputEvent(name, count)))
            self.at += 0.5

    def test_the_password_switches_quiet_hours_on_at_once(self) -> None:
        self.do(3, "click", "click", 1, "click", 2, "click", "click")
        text = self.run_with_knobs()
        self.assertTrue(self.config.quiet_hours.enabled)
        self.assertEqual(self.playback.quiet_guard.update.call_args.args[0], self.config.quiet_hours)
        for frame in (PasswordFrame(0, "0"), PasswordFrame(2, "2"), PasswordFrame(3, "0")):
            self.assertIn(frame, self.display.frames)
        self.assertTrue([f for f in self.display.frames if getattr(f, "top", "") in ("Quiet hours on", "Quiet time")])
        self.assertIn("Quiet hours switched on at the player", text)
        self.assertNotIn("0120", text)
        self.assertEqual(self.display.frames[-1], MenuFrame("Quiet hours on", ("Back", "Enable", "Pair", "Devices", "Quiet hours"), 4))

    def test_they_can_be_switched_off_in_the_middle_of_quiet_time(self) -> None:
        self.config = replace(self.config, quiet_hours=replace(self.config.quiet_hours, enabled=True))
        self.playback.quiet_status.return_value = QuietStatus(blocked=True, until=datetime(2026, 12, 31, 5, 0))
        self.do(3, "click", "click", 1, "click", 2, "click", "click")
        self.run_with_knobs()
        self.assertFalse(self.config.quiet_hours.enabled)
        self.assertIn(TwoLineFrame("Quiet hours off", "Playback is allowed"), self.display.frames)

    def test_a_wrong_password_leaves_them_as_they_were(self) -> None:
        self.do(3, "click", "click", "click", "click", "click")
        self.run_with_knobs()
        self.assertFalse(self.config.quiet_hours.enabled)
        self.assertIn(TwoLineFrame("Wrong password", "Nothing was changed"), self.display.frames)

    def test_devices_are_listed_and_the_speaker_in_use_is_forgotten(self) -> None:
        self.answers.append(PairedDevicesResult(DEVICES[:1], TwoLineFrame("Forgotten", "Speaker"), sound_output_gone=True))
        self.do(2, "click", 1, "click", 1, "click")
        self.run_with_knobs()
        self.assertEqual(self.asked, [None, SPEAKER])
        self.assertIn(TvListFrame("Speaker", 2, 3, title="Connected now"), self.display.frames)
        self.assertIn(MenuFrame("Forget Speaker?", ("Cancel", "Forget"), 1), self.display.frames)
        self.assertIn(TwoLineFrame("Forgotten", "Speaker"), self.display.frames)
        self.assertEqual(self.display.frames[-1], TvListFrame("8BitDo Pro 2", 1, 2, title="Paired devices"))
        self.playback.set_bluetooth_output_enabled.assert_called_with(False)
        self.playback.refresh_audio_output.assert_called_once_with()


class SetupPageTest(MediaServerCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = patch("playbox.setup_server.load_config", side_effect=load_config)  # the real one, in a temporary folder
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, **fields):
        return self.post_form("/settings/quiet-password", dict(fields, csrf_token=TOKEN))

    def card(self) -> str:
        parental = self.page().split('data-tab-panel="parental"', 1)[1].split('data-tab-panel="cards"', 1)[0]
        return parental.split('id="quiet-password-heading"', 1)[1].split("</section>", 1)[0]

    def test_a_password_is_chosen_changed_and_removed_on_the_parental_controls_tab(self) -> None:
        self.assertIn("No password is set.", self.card())
        self.assertNotIn("Remove password", self.card())

        self.assertEqual(self.post(action="save", password="4072")[0], 303)
        self.assertTrue(password_matches("4072", load_config().quiet_password))
        card = self.card()
        self.assertIn("A password is set.", card)
        self.assertIn("Change password", card)
        self.assertNotIn("4072", card)
        self.assertNotIn(load_config().quiet_password, self.page())

        self.post(action="save", password="9999")
        self.assertTrue(password_matches("9999", load_config().quiet_password))
        self.assertEqual(self.post(action="remove")[0], 303)
        self.assertEqual(load_config().quiet_password, "")

    def test_anything_but_four_digits_is_refused_and_the_old_password_stays(self) -> None:
        self.post(action="save", password="4072")
        for bad in ("", "12", "abcd", "12345"):
            _status, body, _headers = self.post(action="save", password=bad)
            self.assertIn("The password must be 4 digits.", body)
        self.assertTrue(password_matches("4072", load_config().quiet_password))

    def test_it_needs_the_page_token(self) -> None:
        self.assertEqual(self.post_form("/settings/quiet-password", {"csrf_token": "wrong", "action": "save", "password": "4072"})[0], 403)
        self.assertEqual(load_config().quiet_password, "")


if __name__ == "__main__":
    unittest.main()
