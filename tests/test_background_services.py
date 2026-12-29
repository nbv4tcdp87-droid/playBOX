"""Stopping the setup page and its port 80 proxy while a game or video is on the TV, and starting them again."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import background_services as bg

PROXY, SETUP = bg.STOPPABLE_UNITS


class FakeSystem:
    def __init__(self, active=(PROXY, SETUP), refuse=()) -> None:
        self.active = set(active)
        self.refuse = set(refuse)
        self.calls: list[list[str]] = []

    def __call__(self, argv) -> int:
        argv = list(argv)
        self.calls.append(argv)
        if argv[:3] == ["systemctl", "is-active", "--quiet"]:
            return 0 if argv[3] in self.active else 3
        assert argv[:3] == ["sudo", "-n", bg.SYSTEMCTL], argv
        action, unit = argv[3], argv[4]
        if unit in self.refuse:
            return 1
        (self.active.discard if action == "stop" else self.active.add)(unit)
        return 0

    def actions(self) -> list[tuple[str, str]]:
        return [(call[3], call[4]) for call in self.calls if call[0] == "sudo"]


class BackgroundServicesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Stopping the setup page is off by default now; these tests are about what happens when it is switched on.
        patcher = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.tmp.name, bg.STOP_SETUP_PAGE_ENV: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.marker = Path(self.tmp.name) / bg.MARKER_NAME

    def test_pausing_stops_the_proxy_then_the_page_and_records_both(self) -> None:
        system = FakeSystem()
        stopped = bg.pause_background_services(system)
        self.assertEqual(stopped, [PROXY, SETUP])
        self.assertEqual(system.actions(), [("stop", PROXY), ("stop", SETUP)])
        self.assertEqual(json.loads(self.marker.read_text())["units"], [PROXY, SETUP])

    def test_resuming_starts_the_page_before_the_proxy_and_removes_the_record(self) -> None:
        system = FakeSystem()
        bg.pause_background_services(system)
        system.calls.clear()
        started = bg.resume_background_services(system)
        self.assertEqual(started, [SETUP, PROXY])
        self.assertEqual(system.actions(), [("start", SETUP), ("start", PROXY)])
        self.assertFalse(self.marker.exists())
        self.assertEqual(system.active, {PROXY, SETUP})

    def test_a_unit_that_was_not_running_is_left_alone_and_not_started_later(self) -> None:
        system = FakeSystem(active=(SETUP,))
        self.assertEqual(bg.pause_background_services(system), [SETUP])
        system.calls.clear()
        self.assertEqual(bg.resume_background_services(system), [SETUP])
        self.assertEqual(system.actions(), [("start", SETUP)])

    def test_without_the_sudo_rule_nothing_is_stopped_and_nothing_is_recorded(self) -> None:
        system = FakeSystem(refuse=(PROXY, SETUP))
        with patch("builtins.print"):
            self.assertEqual(bg.pause_background_services(system), [])
        self.assertFalse(self.marker.exists())
        system.calls.clear()
        self.assertEqual(bg.resume_background_services(system), [])
        self.assertEqual(system.actions(), [])

    def test_a_crash_between_stopping_and_resuming_is_undone_by_the_next_start(self) -> None:
        system = FakeSystem()
        bg.pause_background_services(system)
        self.assertTrue(self.marker.exists())
        restarted = FakeSystem(active=())  # a new process, a new service loop: all it has is the marker
        self.assertEqual(bg.resume_background_services(restarted), [SETUP, PROXY])

    def test_the_marker_is_written_before_a_stop_so_even_an_interrupted_stop_is_undone(self) -> None:
        seen = []

        def system(argv):
            argv = list(argv)
            if argv[:3] == ["systemctl", "is-active", "--quiet"]:
                return 0
            seen.append(json.loads(self.marker.read_text())["units"])
            return 0

        bg.pause_background_services(system)
        self.assertEqual(seen, [[PROXY], [PROXY, SETUP]])

    def test_a_unit_that_fails_to_start_again_stays_in_the_record(self) -> None:
        system = FakeSystem()
        bg.pause_background_services(system)
        system.refuse = {SETUP}
        with patch("builtins.print"):
            self.assertEqual(bg.resume_background_services(system), [PROXY])
        self.assertEqual(json.loads(self.marker.read_text())["units"], [SETUP])

    def test_only_known_units_in_the_record_are_ever_started(self) -> None:
        self.marker.write_text(json.dumps({"units": ["ssh.service", SETUP]}))
        system = FakeSystem(active=())
        self.assertEqual(bg.resume_background_services(system), [SETUP])
        self.assertEqual(system.actions(), [("start", SETUP)])

    def test_a_damaged_record_means_nothing_to_start(self) -> None:
        self.marker.write_text("not json")
        system = FakeSystem(active=())
        self.assertEqual(bg.resume_background_services(system), [])
        self.assertEqual(system.calls, [])

    def test_nothing_is_stopped_unless_asked_for(self) -> None:
        """The setup page stays up during a game or video so the player can be controlled remotely at all times."""
        for environment in ({}, {bg.STOP_SETUP_PAGE_ENV: ""}, {bg.STOP_SETUP_PAGE_ENV: "0"}, {bg.STOP_SETUP_PAGE_ENV: "yes"}):
            system = FakeSystem()
            self.assertEqual(bg.pause_background_services(system, environ=environment), [], environment)
            self.assertEqual(system.calls, [], environment)
            self.assertFalse(self.marker.exists())
        system = FakeSystem()
        self.assertEqual(bg.pause_background_services(system, environ={bg.STOP_SETUP_PAGE_ENV: "1"}), [PROXY, SETUP])

    def test_an_old_record_is_still_resumed_when_stopping_is_off(self) -> None:
        """An earlier version may have stopped the page: the next start must still put it back."""
        self.marker.write_text(json.dumps({"units": [SETUP]}))
        system = FakeSystem(active=())
        with patch.dict(os.environ, {bg.STOP_SETUP_PAGE_ENV: ""}):
            self.assertEqual(bg.resume_background_services(system), [SETUP])

    def test_only_the_four_commands_the_sudo_rule_allows_are_ever_run_with_sudo(self) -> None:
        system = FakeSystem()
        bg.pause_background_services(system)
        bg.resume_background_services(system)
        rule = (Path(__file__).resolve().parents[1] / "deploy" / "playbox-tv-sudoers").read_text()
        for call in system.calls:
            if call[0] == "sudo":
                self.assertIn(" ".join(call[3:]), rule.replace(",", ""), call)

    def test_the_background_threads_do_the_same_work(self) -> None:
        system = FakeSystem()
        bg.pause_in_background(system).join(5)
        self.assertEqual(system.active, set())
        bg.resume_in_background(system).join(5)
        self.assertEqual(system.active, {PROXY, SETUP})


if __name__ == "__main__":
    unittest.main()
