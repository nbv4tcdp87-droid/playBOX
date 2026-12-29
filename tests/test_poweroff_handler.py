from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import power


def load_handler():
    path = Path(__file__).resolve().parent.parent / "deploy" / "playbox-poweroff"
    loader = importlib.machinery.SourceFileLoader("poweroff_handler", str(path))
    spec = importlib.util.spec_from_loader("poweroff_handler", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


handler = load_handler()
BOOT = "6f1b0b1e-boot-id"


class IsFreshTest(unittest.TestCase):
    def test_a_recent_request_from_this_boot_counts(self) -> None:
        request = {"boot_id": BOOT, "monotonic": 1000.0}

        self.assertTrue(handler.is_fresh(request, BOOT, 1000.0))
        self.assertTrue(handler.is_fresh(request, BOOT, 1000.0 + handler.MAX_AGE_SECONDS))

    def test_an_old_request_does_not(self) -> None:
        request = {"boot_id": BOOT, "monotonic": 1000.0}

        self.assertFalse(handler.is_fresh(request, BOOT, 1000.0 + handler.MAX_AGE_SECONDS + 1))

    def test_a_request_from_another_boot_does_not(self) -> None:
        self.assertFalse(handler.is_fresh({"boot_id": "other-boot", "monotonic": 1000.0}, BOOT, 1001.0))

    def test_a_request_from_the_future_does_not(self) -> None:
        self.assertFalse(handler.is_fresh({"boot_id": BOOT, "monotonic": 5000.0}, BOOT, 1000.0))

    def test_unknown_boot_never_powers_off(self) -> None:
        self.assertFalse(handler.is_fresh({"boot_id": "", "monotonic": 1000.0}, "", 1000.0))

    def test_malformed_requests_do_not(self) -> None:
        for request in ({}, {"boot_id": BOOT}, {"boot_id": BOOT, "monotonic": "soon"}, {"boot_id": BOOT, "monotonic": None}):
            self.assertFalse(handler.is_fresh(request, BOOT, 1000.0), request)


class LoadRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "shutdown-request"

    def test_reads_a_json_object(self) -> None:
        self.path.write_text(json.dumps({"boot_id": BOOT}), encoding="utf-8")

        self.assertEqual(handler.load_request(str(self.path)), {"boot_id": BOOT})

    def test_anything_else_is_ignored(self) -> None:
        self.assertIsNone(handler.load_request(str(self.path)))  # missing
        self.path.write_text("", encoding="utf-8")
        self.assertIsNone(handler.load_request(str(self.path)))  # empty (as the installer leaves it)
        self.path.write_text("[1, 2]", encoding="utf-8")
        self.assertIsNone(handler.load_request(str(self.path)))  # not an object
        self.path.write_bytes(b"\xff\xfe not text")
        self.assertIsNone(handler.load_request(str(self.path)))  # not UTF-8
        self.path.write_text(json.dumps({"pad": "x" * 10_000}), encoding="utf-8")
        self.assertIsNone(handler.load_request(str(self.path)))  # too big
        self.assertIsNone(handler.load_request(self.tmp.name))  # a directory


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "shutdown-request"

    def run_main(self, content: str | None, boot_id: str = BOOT, now: float = 1000.0) -> int:
        if content is not None:
            self.path.write_text(content, encoding="utf-8")
        with (
            patch.object(handler, "current_boot_id", return_value=boot_id),
            patch.object(handler.time, "monotonic", return_value=now),
            patch.object(handler.subprocess, "run") as run,
        ):
            self.assertEqual(handler.main(["handler", str(self.path)]), 0)
        return run.call_count

    def test_a_fresh_request_powers_off(self) -> None:
        request = json.dumps({"boot_id": BOOT, "monotonic": 990.0})

        with (
            patch.object(handler, "current_boot_id", return_value=BOOT),
            patch.object(handler.time, "monotonic", return_value=1000.0),
            patch.object(handler.subprocess, "run") as run,
        ):
            self.path.write_text(request, encoding="utf-8")
            handler.main(["handler", str(self.path)])

        run.assert_called_once_with(["/usr/bin/systemctl", "--no-block", "poweroff"], check=False)

    def test_touching_the_file_does_not_power_off(self) -> None:
        # What an installer's chown, a reset, or an editor leaves behind or does to the file.
        self.assertEqual(self.run_main(""), 0)
        self.assertEqual(self.run_main("{}"), 0)
        self.assertEqual(self.run_main(None), 0)  # same file again, unchanged
        self.path.unlink()
        self.assertEqual(self.run_main(None), 0)  # deleted

    def test_a_request_left_from_an_earlier_boot_is_ignored(self) -> None:
        request = json.dumps({"boot_id": "previous-boot", "monotonic": 999.0})

        self.assertEqual(self.run_main(request), 0)

    def test_an_old_request_is_ignored(self) -> None:
        request = json.dumps({"boot_id": BOOT, "monotonic": 10.0})

        self.assertEqual(self.run_main(request, now=1000.0), 0)

    def test_wrong_arguments_do_nothing(self) -> None:
        with patch.object(handler.subprocess, "run") as run:
            self.assertEqual(handler.main(["handler"]), 2)
        run.assert_not_called()


class RequestAndHandlerAgreeTest(unittest.TestCase):
    def test_what_the_player_writes_is_what_the_handler_accepts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"PLAYBOX_STATE_DIR": directory}):
                with patch.object(power, "current_boot_id", return_value=BOOT):
                    with patch("playbox.power.os.geteuid", return_value=1000):
                        power.request_poweroff("battery")
                request = handler.load_request(str(power.shutdown_request_path()))

        self.assertIsNotNone(request)
        self.assertTrue(handler.is_fresh(request, BOOT, __import__("time").monotonic()))
        self.assertFalse(handler.is_fresh(request, "another-boot", __import__("time").monotonic()))


if __name__ == "__main__":
    unittest.main()
