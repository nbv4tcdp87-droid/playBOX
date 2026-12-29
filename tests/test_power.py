from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox.power import (
    SHUTDOWN_DISPLAY_SECONDS,
    SHUTDOWN_GIVE_UP_SECONDS,
    ShutdownController,
    request_poweroff,
    shutdown_request_path,
    system_is_shutting_down,
)


class ShutdownControllerTest(unittest.TestCase):
    def test_sequence_waits_for_the_message_then_requests_once(self) -> None:
        controller = ShutdownController()
        self.assertFalse(controller.active)

        self.assertTrue(controller.begin("knob", now=100.0))
        self.assertTrue(controller.active)
        self.assertFalse(controller.ready_to_request(100.0 + SHUTDOWN_DISPLAY_SECONDS - 0.1))
        self.assertTrue(controller.ready_to_request(100.0 + SHUTDOWN_DISPLAY_SECONDS))

        controller.mark_requested(104.0)
        self.assertFalse(controller.ready_to_request(110.0))
        self.assertFalse(controller.gave_up(104.0 + SHUTDOWN_GIVE_UP_SECONDS - 1))
        self.assertTrue(controller.gave_up(104.0 + SHUTDOWN_GIVE_UP_SECONDS))

    def test_a_second_trigger_does_not_restart_the_sequence(self) -> None:
        controller = ShutdownController()
        controller.begin("battery", now=10.0)

        self.assertFalse(controller.begin("web", now=11.0))
        self.assertEqual((controller.reason, controller.started_at), ("battery", 10.0))

    def test_reset_returns_to_idle(self) -> None:
        controller = ShutdownController()
        controller.begin("web", now=1.0)
        controller.mark_requested(5.0)

        controller.reset()

        self.assertFalse(controller.active)
        self.assertFalse(controller.gave_up(1000.0))
        self.assertTrue(controller.begin("knob", now=2000.0))


class RequestPoweroffTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_file_lives_in_the_state_directory(self) -> None:
        self.assertEqual(shutdown_request_path(), Path(self.tmp.name) / "shutdown-request")

    def test_request_writes_the_reason_for_the_systemd_path_unit(self) -> None:
        with patch("playbox.power.os.geteuid", return_value=1000):
            with patch("playbox.power.subprocess.run") as run:
                request_poweroff("battery", now=123.0)

        data = json.loads(shutdown_request_path().read_text(encoding="utf-8"))
        self.assertEqual((data["reason"], data["requested_at"]), ("battery", 123.0))
        # The root-side handler checks these two, so a stray touch of the file can do nothing.
        self.assertIsInstance(data["boot_id"], str)
        self.assertLessEqual(abs(data["monotonic"] - time.monotonic()), 5.0)
        run.assert_not_called()

    def test_request_powers_off_directly_when_running_as_root(self) -> None:
        with patch("playbox.power.os.geteuid", return_value=0):
            with patch("playbox.power.subprocess.run") as run:
                request_poweroff("web")

        run.assert_called_once_with(["systemctl", "--no-block", "poweroff"], check=False)
        self.assertTrue(shutdown_request_path().exists())

    def test_environment_can_point_the_request_somewhere_else(self) -> None:
        elsewhere = Path(self.tmp.name) / "elsewhere" / "request"
        with patch.dict(os.environ, {"PLAYBOX_SHUTDOWN_REQUEST_PATH": str(elsewhere)}):
            self.assertEqual(shutdown_request_path(), elsewhere)


class SystemShuttingDownTest(unittest.TestCase):
    def runner(self, stdout: str = "", error: Exception | None = None):
        def run(args, **kwargs):
            if error is not None:
                raise error
            return type("Result", (), {"stdout": stdout})()

        return run

    def test_stopping_means_the_shutdown_is_under_way(self) -> None:
        self.assertTrue(system_is_shutting_down(self.runner("stopping\n")))

    def test_anything_else_means_it_is_not(self) -> None:
        for state in ("running\n", "degraded\n", "starting\n", ""):
            self.assertFalse(system_is_shutting_down(self.runner(state)), state)

    def test_not_being_able_to_ask_means_it_is_not(self) -> None:
        self.assertFalse(system_is_shutting_down(self.runner(error=FileNotFoundError("no systemctl"))))
        import subprocess

        self.assertFalse(system_is_shutting_down(self.runner(error=subprocess.TimeoutExpired("systemctl", 3))))


class DeployUnitsTest(unittest.TestCase):
    """The installer ships a root-owned path unit; keep it in step with where the player writes."""

    deploy = Path(__file__).resolve().parent.parent / "deploy"

    def test_path_unit_watches_the_file_the_player_writes(self) -> None:
        text = (self.deploy / "playbox-poweroff.path").read_text(encoding="utf-8")

        watched = [line.split("=", 1)[1] for line in text.splitlines() if line.startswith("PathChanged=")]
        self.assertEqual(len(watched), 1)
        default = shutdown_request_path().relative_to(Path.home())
        self.assertTrue(watched[0].endswith("/" + default.as_posix()), (watched[0], default))
        self.assertIn("Unit=playbox-poweroff.service", text)
        # A file left behind must never power the player off at boot.
        self.assertNotIn("PathExists", "\n".join(line for line in text.splitlines() if not line.startswith("#")))

    def test_service_only_powers_off(self) -> None:
        text = (self.deploy / "playbox-poweroff.service").read_text(encoding="utf-8")

        self.assertIn("Type=oneshot", text)
        self.assertIn("ExecStart=/usr/bin/python3 /usr/local/sbin/playbox-poweroff /home/playbox/", text)
        self.assertTrue(text.rstrip().endswith("/.local/state/playbox/shutdown-request"))

    def test_root_setup_service_knows_where_the_media_folder_is(self) -> None:
        text = (self.deploy / "playbox-setup-system.service").read_text(encoding="utf-8")

        self.assertIn("Environment=PLAYBOX_MEDIA_DIR=/home/playbox/playbox-media", text)
        self.assertIn("Environment=PLAYBOX_STATE_DIR=/home/playbox/.local/state/playbox", text)


if __name__ == "__main__":
    unittest.main()
