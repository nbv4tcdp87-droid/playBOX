"""The Bluetooth tab's JSON side: routes, the one-slow-action-at-a-time job, and the checks on what the browser sends."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from playbox import bluetooth_manage, bluetooth_web, gamepad_test, known_pads, pad_maps
from playbox.retroarch_pad import PadInfo
from playbox.bluetooth_web import BackgroundJob, BluetoothWeb
from tests.test_setup_tv_upload import TOKEN, ServerTestCase

PAD = {"path": "/dev/input/event5", "name": "Test Pad", "connected": True}


class FakePairing:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.paired: list[str] = []
        self.gate: threading.Event | None = None

    def start(self) -> bool:
        self.started += 1
        return True

    def stop(self) -> None:
        self.stopped += 1

    def status(self) -> dict:
        return {"state": "idle", "seconds_left": 0, "message": "", "devices": []}

    def pair(self, address: str) -> dict:
        if self.gate is not None:
            self.gate.wait(5)
        self.paired.append(address)
        return {"ok": True, "message": "Paired and connected"}


class FakeTest:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped = 0
        self.state = "idle"
        self.fail_with = ""

    def start(self, path: str, seconds: float = 120) -> dict:
        self.started.append(path)
        self.state = self.fail_with and "error" or "running"
        snapshot = self.snapshot()
        if self.fail_with:
            snapshot["message"] = self.fail_with
        return snapshot

    def stop(self) -> dict:
        self.stopped += 1
        self.state = "idle"
        return self.snapshot()

    def snapshot(self) -> dict:
        return {"state": self.state, "controls": [], "log": [], "unknown_events": [], "all_required_seen": False}


class FakeMapper:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.state = "idle"
        self.fail_with = ""

    def snapshot(self) -> dict:
        return {"state": self.state, "message": self.fail_with, "note": "could not save" if self.state == "review" else "", "steps": []}

    def start(self, path: str) -> dict:
        self.calls.append(f"start {path}")
        self.state = "error" if self.fail_with else "running"
        return self.snapshot()

    def _simple(self, name: str) -> dict:
        self.calls.append(name)
        return self.snapshot()

    def skip(self) -> dict:
        return self._simple("skip")

    def back(self) -> dict:
        return self._simple("back")

    def finish(self) -> dict:
        return self._simple("finish")

    def cancel(self) -> dict:
        self.state = "idle"
        return self._simple("cancel")

    def save(self) -> dict:
        self.calls.append("save")
        if self.state == "review":
            self.state = "saved"
        return self.snapshot()


def make_web() -> tuple[BluetoothWeb, FakePairing, FakeTest]:
    pairing, test = FakePairing(), FakeTest()
    return BluetoothWeb(pairing=pairing, test=test, mapper=FakeMapper(), pad_reader=lambda: []), pairing, test


class BackgroundJobTest(unittest.TestCase):
    def test_a_job_reports_running_then_its_result(self) -> None:
        gate = threading.Event()
        job = BackgroundJob()

        def action() -> dict:
            gate.wait(5)
            return {"ok": True, "message": "Forgot Pad"}

        self.assertEqual(job.status()["state"], "idle")
        self.assertTrue(job.start("forget", action))
        self.assertEqual(job.status()["state"], "running")
        self.assertFalse(job.start("pair", lambda: {"ok": True}))  # one at a time
        gate.set()
        self.assertTrue(job.wait(5))
        self.assertEqual(job.status(), {"state": "done", "kind": "forget", "ok": True, "message": "Forgot Pad"})
        self.assertTrue(job.start("pair", lambda: {"ok": False, "message": "No"}))
        job.wait(5)
        self.assertEqual((job.status()["kind"], job.status()["ok"]), ("pair", False))

    def test_a_job_that_crashes_still_ends_with_a_message(self) -> None:
        job = BackgroundJob()

        def action() -> dict:
            raise RuntimeError("boom")

        with mock.patch("builtins.print"):
            job.start("pair", action)
            job.wait(5)
        status = job.status()
        self.assertEqual((status["state"], status["ok"]), ("done", False))
        self.assertIn("Something went wrong", status["message"])


class RoutesTest(unittest.TestCase):
    def test_get_routes_return_the_shapes_the_page_reads(self) -> None:
        web, _, _ = make_web()
        with mock.patch.object(bluetooth_manage, "bluetooth_state", return_value={"available": True, "powered": True}), \
             mock.patch.object(bluetooth_manage, "list_paired_devices", return_value=[{"address": "AA:BB:CC:DD:EE:FF", "name": "Pad"}]), \
             mock.patch.object(gamepad_test, "evdev_available", return_value=True), \
             mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, devices = web.get("/bluetooth/devices")
            self.assertEqual(status, 200)
            self.assertEqual(devices["state"], {"available": True, "powered": True})
            self.assertEqual(devices["devices"][0]["name"], "Pad")
            self.assertEqual(devices["job"]["state"], "idle")
            status, pairing = web.get("/bluetooth/pairing")
            self.assertEqual((status, pairing["state"], pairing["job"]["state"]), (200, "idle", "idle"))
            status, test = web.get("/bluetooth/test")
            self.assertEqual(status, 200)
            self.assertEqual(test["gamepads"], [PAD])
            self.assertTrue(test["evdev"])
            self.assertEqual(test["test"]["state"], "idle")
        self.assertEqual(web.get("/bluetooth/nothing")[0], 404)

    def test_controllers_are_not_listed_while_a_test_is_running(self) -> None:
        web, _, test = make_web()
        test.state = "running"
        with mock.patch.object(gamepad_test, "list_gamepads", side_effect=AssertionError("must not open devices")):
            status, payload = web.get("/bluetooth/test")
        self.assertEqual((status, payload["gamepads"]), (200, []))

    def test_pairing_start_and_stop_reach_the_scan(self) -> None:
        web, pairing, _ = make_web()
        status, started = web.post("/bluetooth/pairing/start", {})
        self.assertEqual((status, started["ok"], started["started"], pairing.started), (200, True, True, 1))
        web.post("/bluetooth/pairing/stop", {})
        self.assertEqual(pairing.stopped, 1)

    def test_pairing_a_device_runs_in_the_background_and_a_second_one_is_refused(self) -> None:
        web, pairing, _ = make_web()
        pairing.gate = threading.Event()
        status, first = web.post("/bluetooth/pair", {"address": "aa:bb:cc:dd:ee:ff"})
        self.assertEqual((status, first["started"], first["state"]), (200, True, "running"))
        status, second = web.post("/bluetooth/pair", {"address": "11:22:33:44:55:66"})
        self.assertEqual((status, second["ok"], second["started"]), (200, False, False))
        self.assertIn("still running", second["message"])
        pairing.gate.set()
        web.job.wait(5)
        self.assertEqual(pairing.paired, ["AA:BB:CC:DD:EE:FF"])
        self.assertEqual(web.get("/bluetooth/pairing")[1]["job"]["message"], "Paired and connected")

    def test_a_bad_address_is_refused_before_anything_runs(self) -> None:
        web, pairing, _ = make_web()
        for address in ("", "nonsense", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:FF; reboot", "../../etc"):
            for path in ("/bluetooth/pair", "/bluetooth/forget"):
                with self.subTest(address=address, path=path):
                    status, reply = web.post(path, {"address": address})
                    self.assertEqual((status, reply["ok"]), (400, False))
        self.assertEqual(pairing.paired, [])
        self.assertEqual(web.job.status()["state"], "idle")

    def test_forgetting_ends_a_controller_test_first(self) -> None:
        web, _, test = make_web()
        with mock.patch.object(bluetooth_manage, "forget_device", return_value={"ok": True, "message": "Forgot Pad"}):
            status, reply = web.post("/bluetooth/forget", {"address": "AA:BB:CC:DD:EE:FF"})
            web.job.wait(5)
        self.assertEqual((status, reply["started"]), (200, True))
        self.assertEqual(test.stopped, 1)
        self.assertEqual(web.job.status()["message"], "Forgot Pad")

    def test_a_test_only_starts_on_a_controller_that_is_really_connected(self) -> None:
        web, _, test = make_web()
        with mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, refused = web.post("/bluetooth/test/start", {"path": "/dev/input/event0"})
            self.assertEqual((status, refused["ok"]), (400, False))
            status, bad = web.post("/bluetooth/test/start", {"path": "/dev/sda"})
            self.assertEqual(status, 400)
            self.assertEqual(test.started, [])
            status, ok = web.post("/bluetooth/test/start", {"path": PAD["path"]})
            self.assertEqual((status, ok["ok"]), (200, True))
            self.assertEqual(test.started, [PAD["path"]])
            web.post("/bluetooth/test/stop", {})
            self.assertEqual(test.stopped, 1)

    def test_a_test_that_cannot_start_says_why(self) -> None:
        web, _, test = make_web()
        test.fail_with = "No permission to read the controller."
        with mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, reply = web.post("/bluetooth/test/start", {"path": PAD["path"]})
        self.assertEqual((status, reply["ok"], reply["message"]), (200, False, "No permission to read the controller."))


class MappingRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.web, _, self.test = make_web()
        self.mapper = self.web.mapper
        self.maps = {}
        patcher = mock.patch.object(pad_maps, "load_maps", side_effect=lambda *a, **k: pad_maps.PadMaps(layout="xbox", pads=self.maps))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_get_gives_the_wizard_the_saved_maps_the_layout_and_the_controllers(self) -> None:
        self.maps["2dc8:301b"] = {"name": "8BitDo", "controls": {"b": {"t": "key", "code": 304}, "a": {"t": "key", "code": 305}}}
        with mock.patch.object(gamepad_test, "evdev_available", return_value=True), \
             mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, data = self.web.get("/bluetooth/mapping")
        self.assertEqual(status, 200)
        self.assertEqual(data["layout"], "xbox")
        self.assertEqual(data["saved"], [{"key": "2dc8:301b", "name": "8BitDo", "controls": 2}])
        self.assertEqual(data["gamepads"], [PAD])
        self.assertEqual((data["evdev"], data["mapping"]["state"]), (True, "idle"))

    def test_controllers_are_not_listed_while_a_mapping_runs(self) -> None:
        self.mapper.state = "running"
        with mock.patch.object(gamepad_test, "list_gamepads", side_effect=AssertionError("must not open devices")):
            status, data = self.web.get("/bluetooth/mapping")
        self.assertEqual((status, data["gamepads"]), (200, []))

    def test_start_needs_a_connected_controller_and_stops_a_running_test(self) -> None:
        with mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, reply = self.web.post("/bluetooth/mapping/start", {"path": "/dev/input/event9"})
            self.assertEqual((status, reply["ok"]), (400, False))
            self.assertEqual(self.mapper.calls, [])
            status, reply = self.web.post("/bluetooth/mapping/start", {"path": PAD["path"]})
        self.assertEqual((status, reply["ok"], reply["mapping"]["state"]), (200, True, "running"))
        self.assertEqual(self.mapper.calls, [f"start {PAD['path']}"])
        self.assertEqual(self.test.stopped, 1)

    def test_a_start_that_fails_says_why(self) -> None:
        self.mapper.fail_with = "No permission to read the controller."
        with mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            status, reply = self.web.post("/bluetooth/mapping/start", {"path": PAD["path"]})
        self.assertEqual((status, reply["ok"], reply["message"]), (200, False, "No permission to read the controller."))

    def test_skip_back_finish_and_cancel_reach_the_wizard(self) -> None:
        for action in ("skip", "back", "finish", "cancel"):
            status, reply = self.web.post(f"/bluetooth/mapping/{action}", {})
            self.assertEqual((status, reply["ok"]), (200, True), action)
        self.assertEqual(self.mapper.calls, ["skip", "back", "finish", "cancel"])

    def test_save_reports_whether_it_worked(self) -> None:
        self.mapper.state = "running"
        status, reply = self.web.post("/bluetooth/mapping/save", {})
        self.assertEqual((status, reply["ok"]), (200, False))
        self.mapper.state = "review"
        status, reply = self.web.post("/bluetooth/mapping/save", {})
        self.assertEqual((status, reply["ok"], reply["mapping"]["state"]), (200, True, "saved"))

    def test_reset_goes_back_to_the_automatic_mapping(self) -> None:
        with mock.patch.object(pad_maps, "forget_pad_map", return_value=True) as forget:
            status, reply = self.web.post("/bluetooth/mapping/reset", {"key": "2dc8:301b"})
        forget.assert_called_once_with("2dc8:301b")
        self.assertEqual((status, reply["ok"]), (200, True))
        self.assertIn("automatic", reply["message"])

    def test_reset_when_the_file_cannot_be_written(self) -> None:
        with mock.patch.object(pad_maps, "forget_pad_map", side_effect=OSError("read-only")):
            status, reply = self.web.post("/bluetooth/mapping/reset", {"key": "2dc8:301b"})
        self.assertEqual((status, reply["ok"]), (200, False))

    def test_the_layout_must_be_a_known_one(self) -> None:
        with mock.patch.object(pad_maps, "set_layout", return_value=True) as set_layout:
            status, reply = self.web.post("/bluetooth/mapping/layout", {"layout": "xbox"})
        set_layout.assert_called_once_with("xbox")
        self.assertEqual((status, reply["ok"], reply["layout"]), (200, True, "xbox"))
        with mock.patch.object(pad_maps, "set_layout", return_value=False):
            status, reply = self.web.post("/bluetooth/mapping/layout", {"layout": "sideways"})
        self.assertEqual((status, reply["ok"]), (400, False))

    def test_an_unknown_mapping_action_is_not_found(self) -> None:
        self.assertEqual(self.web.post("/bluetooth/mapping/explode", {})[0], 404)

    def test_forgetting_a_controller_and_starting_a_test_both_stop_a_mapping(self) -> None:
        self.mapper.state = "running"
        with mock.patch.object(bluetooth_manage, "forget_device", return_value={"ok": True, "message": ""}):
            self.web.post("/bluetooth/forget", {"address": "AA:BB:CC:DD:EE:FF"})
            self.web.job.wait()
        self.assertIn("cancel", self.mapper.calls)
        self.mapper.calls.clear()
        with mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD]):
            self.web.post("/bluetooth/test/start", {"path": PAD["path"]})
        self.assertIn("cancel", self.mapper.calls)


class ServerRoutesTest(ServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.web, self.pairing, self.test = make_web()
        patcher = mock.patch("playbox.setup_server.default_bluetooth_web", return_value=self.web)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post_json(self, path: str, fields: dict) -> tuple[int, dict]:
        status, body, _ = self.post_form(path, fields)
        return status, json.loads(body) if body.startswith("{") else {}

    def test_get_returns_json_and_is_never_cached(self) -> None:
        status, body, headers = self.request("GET", "/bluetooth/pairing")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(body)["state"], "idle")
        self.assertEqual(self.request("GET", "/bluetooth/unknown")[0], 404)

    def test_every_post_needs_the_pages_token(self) -> None:
        for path in (
            "/bluetooth/pairing/start",
            "/bluetooth/pairing/stop",
            "/bluetooth/pair",
            "/bluetooth/forget",
            "/bluetooth/test/start",
            "/bluetooth/test/stop",
            "/bluetooth/mapping/start",
            "/bluetooth/mapping/skip",
            "/bluetooth/mapping/back",
            "/bluetooth/mapping/finish",
            "/bluetooth/mapping/save",
            "/bluetooth/mapping/cancel",
            "/bluetooth/mapping/reset",
            "/bluetooth/mapping/layout",
        ):
            with self.subTest(path=path):
                status, _, _ = self.post_form(path, {"address": "AA:BB:CC:DD:EE:FF", "path": "/dev/input/event5"})
                self.assertEqual(status, 403)
                status, _, _ = self.post_form(path, {"csrf_token": "wrong", "address": "AA:BB:CC:DD:EE:FF"})
                self.assertEqual(status, 403)
        self.assertEqual(self.pairing.started, 0)
        self.assertEqual(self.pairing.paired, [])
        self.assertEqual(self.test.started, [])
        self.assertEqual(self.web.mapper.calls, [])

    def test_a_post_with_the_token_reaches_the_bluetooth_code_and_answers_in_json(self) -> None:
        status, reply = self.post_json("/bluetooth/pairing/start", {"csrf_token": TOKEN})
        self.assertEqual((status, reply["started"]), (200, True))
        self.assertEqual(self.pairing.started, 1)
        status, reply = self.post_json("/bluetooth/pair", {"csrf_token": TOKEN, "address": "not-an-address"})
        self.assertEqual((status, reply["ok"]), (400, False))

    def test_the_bluetooth_tab_is_on_the_page(self) -> None:
        page = self.page()
        panel = page.split('data-tab-panel="bluetooth"', 1)[1].split('data-tab-panel="system"', 1)[0]
        for text in (
            "Paired devices", "Enter pairing mode", "Test a controller", "data-bt-test-start", "data-bt-paired",
            "Map a controller's buttons", "data-bt-map-start", "data-bt-map-save", "data-bt-layout-pick",
            'value="nintendo"', 'value="xbox"',
        ):
            self.assertIn(text, panel)
        # Device names are drawn as text by the script, never inserted as markup.
        self.assertNotIn("innerHTML", page.split("data-bt-panel", 1)[1])


if __name__ == "__main__":
    unittest.main()


PAD_INFO = PadInfo("8BitDo Ultimate 2C Wireless", 11720, 12315, frozenset(range(0x130, 0x140)), {0: (0, 255), 16: (-1, 1)})


class RememberControllersTests(unittest.TestCase):
    """The tab notes the controllers it sees, so a pad switched on after a game has started has its profile waiting."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "known-pads.json"
        patcher = mock.patch.object(known_pads, "known_pads_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = [1000.0]
        self.connected: list = []
        self.reads = 0

        def reader() -> list:
            self.reads += 1
            return list(self.connected)

        self.web = BluetoothWeb(
            pairing=FakePairing(), test=FakeTest(), mapper=FakeMapper(), pad_reader=reader,
            clock=lambda: self.now[0], sleep=lambda seconds: None,
        )
        self.gamepads = mock.patch.object(gamepad_test, "list_gamepads", return_value=[PAD])
        self.gamepads.start()
        self.addCleanup(self.gamepads.stop)
        self.devices = mock.patch.object(bluetooth_manage, "list_paired_devices", return_value=[])
        self.devices.start()
        self.addCleanup(self.devices.stop)
        state = mock.patch.object(bluetooth_manage, "bluetooth_state", return_value={"available": True, "powered": True})
        state.start()
        self.addCleanup(state.stop)

    def names(self) -> list[str]:
        return [pad.name for pad in known_pads.load_known(self.path)]

    def test_listing_the_devices_notes_a_connected_controller(self) -> None:
        self.connected = [PAD_INFO]
        self.web.get("/bluetooth/devices")
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])

    def test_it_looks_at_most_every_half_minute_while_the_tab_keeps_asking(self) -> None:
        for _ in range(10):
            self.web.get("/bluetooth/devices")
            self.now[0] += 5
        self.assertEqual(self.reads, 2)  # at 1000 s and again once 30 s had passed
        self.connected = [PAD_INFO]
        self.now[0] += 31
        self.web.get("/bluetooth/devices")
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])

    def test_the_controller_test_and_the_mapping_wizard_note_it_at_once(self) -> None:
        self.connected = [PAD_INFO]
        self.web.post("/bluetooth/test/start", {"path": PAD["path"]})
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])
        known_pads.forget(11720, 12315, self.path)
        self.web.post("/bluetooth/mapping/start", {"path": PAD["path"]})
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])

    def test_the_test_and_mapping_lists_note_it_too_when_nothing_is_running(self) -> None:
        self.connected = [PAD_INFO]
        self.web.get("/bluetooth/test")
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])

    def test_a_freshly_paired_controller_is_noted_once_it_shows_up(self) -> None:
        appears_after = [3]  # the pad appears as an input device on the fourth look

        def reader() -> list:
            appears_after[0] -= 1
            return [PAD_INFO] if appears_after[0] < 0 else []

        self.web._pad_reader = reader
        self.web._remember_after_pairing()
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])
        self.assertEqual(appears_after[0], -1)  # it stopped looking as soon as it had found one

    def test_it_gives_up_looking_after_twenty_seconds(self) -> None:
        looks = []
        self.web._pad_reader = lambda: looks.append(1) or []
        self.web._remember_after_pairing()
        self.assertEqual(len(looks), int(bluetooth_web.AFTER_PAIRING_SECONDS / bluetooth_web.AFTER_PAIRING_STEP_SECONDS) + 1)
        self.assertEqual(self.names(), [])

    def test_pairing_through_the_page_starts_the_watch_and_a_failed_pairing_does_not(self) -> None:
        self.connected = [PAD_INFO]
        self.web.post("/bluetooth/pair", {"address": "AA:BB:CC:DD:EE:FF"})
        self.web.job.wait(5)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not self.names():
            time.sleep(0.01)
        self.assertEqual(self.names(), ["8BitDo Ultimate 2C Wireless"])
        known_pads.forget(11720, 12315, self.path)
        self.web.pairing.pair = lambda address: {"ok": False, "message": "No"}
        self.web.post("/bluetooth/pair", {"address": "AA:BB:CC:DD:EE:00"})
        self.web.job.wait(5)
        time.sleep(0.1)
        self.assertEqual(self.names(), [])

    def test_a_reader_that_breaks_never_breaks_the_page(self) -> None:
        def boom() -> list:
            raise RuntimeError("evdev blew up")

        self.web._pad_reader = boom
        with mock.patch("builtins.print"):
            status, data = self.web.get("/bluetooth/devices")
        self.assertEqual(status, 200)
        self.assertIn("devices", data)
