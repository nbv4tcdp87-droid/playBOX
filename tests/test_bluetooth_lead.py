"""The Pi, not the headphones, sets the timing of Bluetooth sound: the root helper, its sudo rule, and when the player asks."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import re
import struct
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from playbox import bluetooth_links
from playbox.bluetooth_links import LEAD_PROGRAM, LEAD_QUICK_TRIES, LeadKeeper, ask_to_lead

PROJECT = Path(__file__).resolve().parents[1]
HEADPHONES = "FC:F1:52:00:00:01"
# As hcitool prints it on the Pi (BlueZ 5.66), and with the words older versions use.
FOLLOWS = f"Connections:\n\t> ACL {HEADPHONES} handle 11 state 1 lm PERIPHERAL AUTH ENCRYPT \n"
LEADS = FOLLOWS.replace("PERIPHERAL", "CENTRAL")
CONTROLLER = "\t< LE E4:17:D8:00:00:02 handle 64 state 1 lm PERIPHERAL AUTH ENCRYPT \n"


def load_helper():
    loader = importlib.machinery.SourceFileLoader("bluetooth_lead", str(PROJECT / "deploy" / "playbox-bluetooth-lead"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("bluetooth_lead", loader))
    loader.exec_module(module)
    return module


helper = load_helper()


class HelperTest(unittest.TestCase):
    def run_helper(self, *listings: str, argv=("playbox-bluetooth-lead",)) -> tuple:
        """`listings` are the answers to `hcitool con`, one after the other."""
        asked, answers = [], list(listings)

        def run(arguments):
            asked.append(arguments)
            return answers.pop(0) if arguments == ["con"] else ""

        with patch.object(helper, "run", side_effect=run), redirect_stderr(io.StringIO()):
            return helper.main(list(argv)), [arguments for arguments in asked if arguments != ["con"]]

    def test_only_classic_connections_the_device_leads_are_changed(self) -> None:
        self.assertEqual(helper.led_by_the_device(FOLLOWS + CONTROLLER), [HEADPHONES])
        self.assertEqual(helper.led_by_the_device(FOLLOWS.replace("PERIPHERAL", "SLAVE")), [HEADPHONES])
        self.assertEqual(helper.led_by_the_device(LEADS + CONTROLLER), [])
        self.assertEqual(helper.led_by_the_device(LEADS.replace("CENTRAL", "MASTER")), [])
        self.assertEqual(helper.led_by_the_device("Connections:\n"), [])

    def test_it_asks_and_then_looks_whether_it_worked(self) -> None:
        self.assertEqual(self.run_helper(FOLLOWS, LEADS), (0, [["sr", HEADPHONES, "master"]]))
        self.assertEqual(self.run_helper(FOLLOWS, FOLLOWS), (1, [["sr", HEADPHONES, "master"]]))
        self.assertEqual(self.run_helper(LEADS, LEADS), (0, []))

    def test_it_takes_no_arguments_and_survives_a_missing_tool(self) -> None:
        self.assertEqual(self.run_helper(argv=("playbox-bluetooth-lead", "con")), (2, []))
        for error in (FileNotFoundError("hcitool"), subprocess.TimeoutExpired("hcitool", 15)):
            with patch.object(helper, "run", side_effect=error), redirect_stderr(io.StringIO()):
                self.assertEqual(helper.main(["playbox-bluetooth-lead"]), 1)

    def test_the_sudo_rule_allows_that_program_only_without_arguments(self) -> None:
        text = (PROJECT / "deploy" / "playbox-bluetooth-sudoers").read_text(encoding="utf-8")
        rules = [line for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(rules, [f'playbox ALL=(root) NOPASSWD: {LEAD_PROGRAM} ""'])
        with patch.object(bluetooth_links.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(ask_to_lead(), 0)
        self.assertEqual(run.call_args.args[0], ["sudo", "-n", LEAD_PROGRAM])

    def test_the_installer_and_the_push_script_both_install_it(self) -> None:
        for script in ("install-raspberry-pi.sh", "push-to-pi.sh"):
            text = (PROJECT / "scripts" / script).read_text(encoding="utf-8")
            self.assertRegex(text, rf"install -o root -g root -m 0755 \S*playbox-bluetooth-lead\S* {re.escape(LEAD_PROGRAM)}")
            self.assertRegex(text, r"install .*-m 0440 \S+ /etc/sudoers\.d/playbox-bluetooth")
            self.assertIn("visudo -cf", text)


def kernel_answer(*connections: tuple):
    """An ioctl that fills in the list as the kernel does: (kind, state, mode) for each connection."""

    def ioctl(_handle, code, request) -> int:
        assert code == bluetooth_links.HCIGETCONNLIST
        struct.pack_into("=HH", request, 0, 0, len(connections))
        for index, (kind, state, mode) in enumerate(connections):
            bluetooth_links.CONNECTION.pack_into(request, 4 + 16 * index, 11 + index, bytes(6), kind, 0, state, mode)
        return 0

    return ioctl


class WhoLeadsTest(unittest.TestCase):
    def ask_kernel(self, *connections: tuple):
        with patch.object(bluetooth_links.fcntl, "ioctl", side_effect=kernel_answer(*connections)):
            return bluetooth_links.pi_leads(MagicMock())

    def test_only_classic_connections_that_are_up_count(self) -> None:
        self.assertEqual(bluetooth_links.CONNECTION.size, 16)  # struct hci_conn_info
        leads, follows, controller, coming_up = (1, 1, 0x7), (1, 1, 0x6), (0x80, 1, 0x6), (1, 5, 0x6)
        self.assertIs(self.ask_kernel(leads), True)
        self.assertIs(self.ask_kernel(follows), False)
        self.assertIs(self.ask_kernel(leads, controller, coming_up), True)
        self.assertIs(self.ask_kernel(controller, follows), False)
        self.assertIsNone(self.ask_kernel(controller))
        self.assertIsNone(self.ask_kernel())

    def test_a_system_that_does_not_say_is_not_an_error(self) -> None:
        self.assertIsNone(bluetooth_links.pi_leads(MagicMock(side_effect=OSError("not supported"))))
        with patch.object(bluetooth_links.fcntl, "ioctl", side_effect=OSError("no adapter")):
            self.assertIsNone(bluetooth_links.pi_leads(MagicMock()))


class KeeperTest(unittest.TestCase):
    def setUp(self) -> None:
        self.leads, self.answer, self.installed = True, 0, True
        self.asked, self.looks, self.now = [], 0, 1000.0
        self.keeper = LeadKeeper(self.look, self.ask, lambda: self.installed, lambda work: work())
        self.said = io.StringIO()

    def look(self):
        self.looks += 1
        return self.leads

    def ask(self) -> int:
        self.asked.append(self.now)
        self.leads = self.answer == 0
        return self.answer

    def play(self, seconds: float) -> None:
        end = self.now + seconds
        with redirect_stdout(self.said):
            while self.now < end:
                self.keeper.look(self.now)
                self.now += 0.1

    def test_nothing_is_asked_while_the_pi_leads_and_it_looks_every_two_seconds(self) -> None:
        self.play(60)
        self.assertEqual(self.asked, [])
        self.assertLessEqual(self.looks, 31)

    def test_a_lead_lost_when_the_sound_starts_is_taken_back_within_seconds(self) -> None:
        self.play(3)
        for _pause_and_play in range(6):
            self.leads, lost = False, self.now
            before = len(self.asked)
            self.play(30)
            self.assertEqual(len(self.asked), before + 1)
            self.assertLess(self.asked[-1] - lost, 2.2)
        self.assertIn("The Pi took over", self.said.getvalue())

    def test_headphones_that_insist_are_asked_once_a_minute(self) -> None:
        self.leads, self.answer = False, 1
        self.play(20)
        self.assertEqual(len(self.asked), LEAD_QUICK_TRIES)
        self.play(300)
        self.assertLessEqual(len(self.asked), LEAD_QUICK_TRIES + 5)
        self.assertGreater(len(self.asked), LEAD_QUICK_TRIES + 2)

    def test_one_question_at_a_time(self) -> None:
        waiting = []
        self.keeper = LeadKeeper(self.look, self.ask, lambda: True, waiting.append)
        self.leads = False
        self.play(30)
        self.assertEqual(len(waiting), 1)

    def test_nothing_connected_or_unknown_is_left_alone(self) -> None:
        self.leads = None
        self.play(30)
        self.assertEqual(self.asked, [])

    def test_a_missing_helper_is_mentioned_once(self) -> None:
        self.leads, self.installed = False, False
        self.play(60)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.said.getvalue().count("not installed"), 1)

    def test_a_sudo_that_does_not_answer_counts_as_a_refusal(self) -> None:
        for error in (FileNotFoundError("sudo"), subprocess.TimeoutExpired("sudo", 60)):
            with patch.object(bluetooth_links.subprocess, "run", side_effect=error):
                self.assertEqual(ask_to_lead(), 1)


if __name__ == "__main__":
    unittest.main()
