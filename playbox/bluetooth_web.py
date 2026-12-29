"""What the setup page's Bluetooth tab talks to: paired devices, pairing mode, forgetting, the controller test and
the button-mapping wizard.

Everything here is JSON. The slow actions (pairing takes up to about 30 seconds, forgetting up to about 15) run in a
background thread and the page polls for the outcome, because the port 80 forwarder gives up on a request after 10
seconds. Only one of those actions runs at a time.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from . import bluetooth_manage, gamepad_test, known_pads, pad_mapper, pad_maps, retroarch_pad

STATUS_OK = 200
STATUS_BAD_REQUEST = 400
STATUS_NOT_FOUND = 404
# The player remembers the controllers it sees (see `known_pads`) so one switched on after a game has started still
# works. These are the moments the setup page's Bluetooth tab gets to see them.
REMEMBER_EVERY_SECONDS = 30.0  # while the tab keeps listing devices
AFTER_PAIRING_SECONDS = 20.0  # a freshly paired pad takes a few seconds to appear as a controller
AFTER_PAIRING_STEP_SECONDS = 1.0


class BackgroundJob:
    """One slow Bluetooth action at a time, with a result the page can poll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "idle"
        self._kind = ""
        self._ok = False
        self._message = ""
        self._thread: threading.Thread | None = None

    def start(self, kind: str, action: Callable[[], dict[str, Any]]) -> bool:
        with self._lock:
            if self._state == "running":
                return False
            self._state, self._kind, self._ok, self._message = "running", kind, False, ""

        def run() -> None:
            try:
                result = action()
                ok = bool(result.get("ok"))
                message = str(result.get("message", ""))
            except Exception as error:  # the page must always get an answer
                print(f"Bluetooth {kind} failed: {error!r}", flush=True)
                ok, message = False, "Something went wrong. Try again."
            with self._lock:
                self._state, self._ok, self._message = "done", ok, message

        thread = threading.Thread(target=run, name=f"bluetooth-{kind}", daemon=True)
        self._thread = thread
        thread.start()
        return True

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self._state, "kind": self._kind, "ok": self._ok, "message": self._message}

    def wait(self, timeout: float = 5.0) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True


class BluetoothWeb:
    def __init__(
        self,
        pairing: Any = None,
        test: Any = None,
        job: BackgroundJob | None = None,
        mapper: Any = None,
        pad_reader: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._pad_reader = pad_reader if pad_reader is not None else retroarch_pad.connected_pads
        self._clock = clock
        self._sleep = sleep
        self._last_remembered: float | None = None
        self.pairing = pairing if pairing is not None else bluetooth_manage.PairingMode()
        self.test = test if test is not None else gamepad_test.GamepadTest()
        self.mapper = mapper if mapper is not None else pad_mapper.ButtonMapper()
        self.job = job if job is not None else BackgroundJob()

    # --- remembering controllers -----------------------------------------------------------------------------------

    def remember_pads(self, only_if_due: bool = False) -> int:
        """Note the controllers that are connected right now. Returns how many there were. Never raises."""
        now = self._clock()
        if only_if_due and self._last_remembered is not None and now - self._last_remembered < REMEMBER_EVERY_SECONDS:
            return 0
        self._last_remembered = now
        try:
            pads = list(self._pad_reader())
            known_pads.remember(pads)
            return len(pads)
        except Exception as error:  # bookkeeping: the page must work without it
            print(f"Could not note the connected controllers: {error!r}", flush=True)
            return 0

    def _remember_after_pairing(self) -> None:
        """A paired pad connects a moment later: watch for it so it is known before its first game."""
        waited = 0.0
        while waited <= AFTER_PAIRING_SECONDS:
            if self.remember_pads():
                return
            self._sleep(AFTER_PAIRING_STEP_SECONDS)
            waited += AFTER_PAIRING_STEP_SECONDS

    def _pair_and_remember(self, address: str) -> dict[str, Any]:
        result = self.pairing.pair(address)
        if result.get("ok"):
            threading.Thread(target=self._remember_after_pairing, name="bluetooth-remember-pads", daemon=True).start()
        return result

    # --- GET -----------------------------------------------------------------------------------------------------

    def get(self, path: str) -> tuple[int, dict[str, Any]]:
        if path == "/bluetooth/devices":
            self.remember_pads(only_if_due=True)
            return STATUS_OK, {
                "state": bluetooth_manage.bluetooth_state(),
                "devices": bluetooth_manage.list_paired_devices(),
                "job": self.job.status(),
            }
        if path == "/bluetooth/pairing":
            status = dict(self.pairing.status())
            status["job"] = self.job.status()
            return STATUS_OK, status
        if path == "/bluetooth/test":
            snapshot = self.test.snapshot()
            payload: dict[str, Any] = {
                "evdev": gamepad_test.evdev_available(),
                "test": snapshot,
                "summary": gamepad_test.describe_result(snapshot),
            }
            # Looking for controllers opens each input device, so it is only done while no test is running.
            payload["gamepads"] = [] if snapshot.get("state") == "running" else gamepad_test.list_gamepads()
            if snapshot.get("state") != "running":
                self.remember_pads(only_if_due=True)
            return STATUS_OK, payload
        if path == "/bluetooth/mapping":
            snapshot = self.mapper.snapshot()
            maps = pad_maps.load_maps()
            busy = snapshot.get("state") in (pad_mapper.STATE_RUNNING, pad_mapper.STATE_REVIEW)
            return STATUS_OK, {
                "evdev": gamepad_test.evdev_available(),
                "mapping": snapshot,
                "layout": maps.layout,
                "saved": [
                    {"key": key, "name": entry.get("name", "") or key, "controls": len(entry.get("controls", {}))}
                    for key, entry in sorted(maps.pads.items())
                ],
                # Looking for controllers opens each input device, so it is only done between mappings.
                "gamepads": [] if busy else gamepad_test.list_gamepads(),
            }
        return STATUS_NOT_FOUND, {"ok": False, "message": "Not found."}

    # --- POST ----------------------------------------------------------------------------------------------------

    def post(self, path: str, fields: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if path == "/bluetooth/pairing/start":
            started = self.pairing.start()
            status = dict(self.pairing.status())
            status["ok"] = True
            status["started"] = bool(started)
            return STATUS_OK, status
        if path == "/bluetooth/pairing/stop":
            self.pairing.stop()
            status = dict(self.pairing.status())
            status["ok"] = True
            return STATUS_OK, status
        if path == "/bluetooth/pair":
            address = bluetooth_manage.normalize_address(fields.get("address", ""))
            if not address:
                return STATUS_BAD_REQUEST, {"ok": False, "message": "That is not a Bluetooth address."}
            started = self.job.start("pair", lambda: self._pair_and_remember(address))
            return STATUS_OK, self._job_started(started)
        if path == "/bluetooth/forget":
            address = bluetooth_manage.normalize_address(fields.get("address", ""))
            if not address:
                return STATUS_BAD_REQUEST, {"ok": False, "message": "That is not a Bluetooth address."}
            self.test.stop()  # a controller being forgotten cannot be under test or being mapped
            self.mapper.cancel()
            started = self.job.start("forget", lambda: bluetooth_manage.forget_device(address))
            return STATUS_OK, self._job_started(started)
        if path == "/bluetooth/test/start":
            device_path = fields.get("path", "")
            known = {item["path"] for item in gamepad_test.list_gamepads()}
            if device_path not in known:
                return STATUS_BAD_REQUEST, {"ok": False, "message": "That controller is not connected any more."}
            self.mapper.cancel()
            self.remember_pads()
            snapshot = self.test.start(device_path)
            running = snapshot.get("state") == "running"
            return STATUS_OK, {"ok": running, "message": "" if running else snapshot.get("message", ""), "test": snapshot}
        if path == "/bluetooth/test/stop":
            self.test.stop()
            return STATUS_OK, {"ok": True, "test": self.test.snapshot()}
        if path.startswith("/bluetooth/mapping/"):
            return self._post_mapping(path, fields)
        return STATUS_NOT_FOUND, {"ok": False, "message": "Not found."}

    def _post_mapping(self, path: str, fields: dict[str, str]) -> tuple[int, dict[str, Any]]:
        action = path.rsplit("/", 1)[-1]
        if action == "start":
            device_path = fields.get("path", "")
            known = {item["path"] for item in gamepad_test.list_gamepads()}
            if device_path not in known:
                return STATUS_BAD_REQUEST, {"ok": False, "message": "That controller is not connected any more."}
            self.test.stop()  # the test and the wizard would both be reading the same controller
            self.remember_pads()
            snapshot = self.mapper.start(device_path)
            running = snapshot.get("state") == pad_mapper.STATE_RUNNING
            return STATUS_OK, {"ok": running, "message": "" if running else snapshot.get("message", ""), "mapping": snapshot}
        if action in ("skip", "back", "finish", "cancel"):
            snapshot = getattr(self.mapper, action)()
            return STATUS_OK, {"ok": True, "message": "", "mapping": snapshot}
        if action == "save":
            snapshot = self.mapper.save()
            saved = snapshot.get("state") == pad_mapper.STATE_SAVED
            return STATUS_OK, {"ok": saved, "message": snapshot.get("message", "") if saved else snapshot.get("note", ""), "mapping": snapshot}
        if action == "reset":
            key = fields.get("key", "")
            try:
                removed = pad_maps.forget_pad_map(key)
            except OSError:
                return STATUS_OK, {"ok": False, "message": "The player could not change its saved controller maps."}
            message = "That controller uses the automatic mapping again." if removed else "That controller already uses the automatic mapping."
            return STATUS_OK, {"ok": True, "message": message}
        if action == "layout":
            layout = fields.get("layout", "")
            try:
                changed = pad_maps.set_layout(layout)
            except OSError:
                return STATUS_OK, {"ok": False, "message": "The player could not save that choice."}
            if not changed:
                return STATUS_BAD_REQUEST, {"ok": False, "message": "That is not a button layout."}
            return STATUS_OK, {"ok": True, "message": "Saved. The next game you start uses this layout.", "layout": layout}
        return STATUS_NOT_FOUND, {"ok": False, "message": "Not found."}

    def _job_started(self, started: bool) -> dict[str, Any]:
        status = self.job.status()
        status["started"] = started
        if not started:
            status["message"] = "Another Bluetooth action is still running. Wait for it to finish."
            status["ok"] = False
        else:
            status["ok"] = True
        return status


_DEFAULT: BluetoothWeb | None = None
_DEFAULT_LOCK = threading.Lock()


def default_bluetooth_web() -> BluetoothWeb:
    """The one set of Bluetooth state (a scan in progress, a test in progress) shared by every request."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = BluetoothWeb()
        return _DEFAULT
