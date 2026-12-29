"""The button-mapping wizard: what each question accepts, what it refuses, and what gets saved.

No real evdev: a fake module hands out fake controllers whose events the test feeds by hand, and the reader is driven one
round at a time (`threaded=False`) on a fake clock, like tests/test_gamepad_test.py (whose fakes this reuses).
"""
from __future__ import annotations

import unittest
from typing import Any, Dict, List, Optional, Tuple

from playbox import gamepad_test as gt
from playbox import pad_mapper as pmap
from playbox import pad_maps

try:
    from tests.test_gamepad_test import ABS, KEY, FakeClock, FakeDevice, FakeEvdev, RawEvent
except ImportError:  # run from inside tests/
    from test_gamepad_test import ABS, KEY, FakeClock, FakeDevice, FakeEvdev, RawEvent

PATH = "/dev/input/event2"

# The real 8BitDo Ultimate 2C over Bluetooth (what the user's Pi reported): 16 buttons, a centred Z/RZ right stick,
# analogue triggers on BRAKE/GAS that rest at 0, and a hat D-pad.
EIGHTBITDO_KEYS = list(range(0x130, 0x140))
ABS_X, ABS_Y, ABS_Z, ABS_RZ, ABS_GAS, ABS_BRAKE, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x02, 0x05, 0x09, 0x0A, 0x10, 0x11
EIGHTBITDO_AXES = {
    ABS_X: (0, 255, 128), ABS_Y: (0, 255, 128), ABS_Z: (0, 255, 128), ABS_RZ: (0, 255, 128),
    ABS_GAS: (0, 255, 0), ABS_BRAKE: (0, 255, 0), ABS_HAT0X: (-1, 1, 0), ABS_HAT0Y: (-1, 1, 0),
}


class PadDevice(FakeDevice):
    """A fake controller that also reports its USB/Bluetooth ids, as the real one does."""

    def __init__(self, name: str, keys: List[int], axes: Optional[Dict[int, Tuple[int, int, int]]] = None,
                 vendor: int = 11720, product: int = 12315) -> None:
        super().__init__(name, keys, axes)
        self.info = type("Info", (), {"vendor": vendor, "product": product})()


def eightbitdo() -> PadDevice:
    return PadDevice("8BitDo Ultimate 2C Wireless", EIGHTBITDO_KEYS, EIGHTBITDO_AXES)


class Harness:
    def __init__(self, device: Optional[PadDevice] = None, **kwargs: Any) -> None:
        self.clock = FakeClock()
        self.evdev = FakeEvdev()
        self.device = device or eightbitdo()
        self.evdev.devices[PATH] = self.device
        self.saved: List[Tuple[Any, ...]] = []
        self.save_error: Optional[Exception] = None
        self.mapper = pmap.ButtonMapper(
            loader=lambda: self.evdev, clock=self.clock, selector=self.evdev.selector, threaded=False,
            saver=self.save, **kwargs,
        )
        self.snapshot = self.mapper.start(PATH)

    def save(self, vendor: int, product: int, name: str, controls: Dict[str, Any]) -> None:
        if self.save_error is not None:
            raise self.save_error
        self.saved.append((vendor, product, name, controls))

    def feed(self, *events: Tuple[int, int, int], advance: float = 0.0) -> Dict[str, Any]:
        self.device.pending.extend(RawEvent(*event) for event in events)
        self.clock.now += advance
        self.mapper.poll_once()
        self.snapshot = self.mapper.snapshot()
        return self.snapshot

    # one press and release, the way a person does it
    def key(self, code: int) -> Dict[str, Any]:
        return self.feed((KEY, code, 1), (KEY, code, 0))

    def hat(self, code: int, direction: int) -> Dict[str, Any]:
        return self.feed((ABS, code, direction), (ABS, code, 0))

    def push(self, code: int, high: bool = True) -> Dict[str, Any]:
        low, top, start = self.device.axes[code]
        return self.feed((ABS, code, top if high else low), (ABS, code, start))

    @property
    def current(self) -> str:
        return self.mapper.snapshot()["current"]  # fresh: skip(), back() and friends do not go through feed()


# What a person presses on the 8BitDo for each control, in the wizard's order.
FULL_RUN: List[Tuple[str, str, int, int]] = [
    ("up", "hat", ABS_HAT0Y, -1), ("down", "hat", ABS_HAT0Y, 1), ("left", "hat", ABS_HAT0X, -1), ("right", "hat", ABS_HAT0X, 1),
    ("b", "key", 0x130, 0), ("a", "key", 0x131, 0), ("y", "key", 0x133, 0), ("x", "key", 0x134, 0),
    ("l", "key", 0x136, 0), ("r", "key", 0x137, 0), ("select", "key", 0x13A, 0), ("start", "key", 0x13B, 0),
    ("l2", "axis", ABS_BRAKE, 1), ("r2", "axis", ABS_GAS, 1), ("l3", "key", 0x13D, 0), ("r3", "key", 0x13E, 0),
    ("lx", "axis", ABS_X, 1), ("ly", "axis", ABS_Y, 1), ("rx", "axis", ABS_Z, 1), ("ry", "axis", ABS_RZ, 1),
]


def answer(h: Harness, kind: str, code: int, direction: int) -> Dict[str, Any]:
    if kind == "key":
        return h.key(code)
    if kind == "hat":
        return h.hat(code, direction)
    return h.push(code, direction > 0)


def answer_up_to(h: Harness, control_id: str) -> None:
    """Answer every question before `control_id`."""
    for step_id, kind, code, direction in FULL_RUN:
        if step_id == control_id:
            return
        assert h.current == step_id, (h.current, step_id)
        answer(h, kind, code, direction)
    raise AssertionError(control_id)


class WalkthroughTests(unittest.TestCase):
    def test_the_full_run_ends_in_review_and_saves_what_was_pressed(self) -> None:
        h = Harness()
        self.assertEqual((h.snapshot["state"], h.current), ("running", "up"))
        for step_id, kind, code, direction in FULL_RUN:
            self.assertEqual(h.current, step_id)
            answer(h, kind, code, direction)
        self.assertEqual((h.snapshot["state"], h.current), ("review", ""))
        self.assertTrue(h.snapshot["can_save"])
        saved = h.mapper.save()
        self.assertEqual(saved["state"], "saved")
        self.assertIn("8BitDo Ultimate 2C Wireless", saved["message"])
        vendor, product, name, controls = h.saved[0]
        self.assertEqual((vendor, product, name), (11720, 12315, "8BitDo Ultimate 2C Wireless"))
        self.assertEqual(controls["up"], {"t": "hat", "code": ABS_HAT0Y, "dir": -1})
        self.assertEqual(controls["right"], {"t": "hat", "code": ABS_HAT0X, "dir": 1})
        self.assertEqual(controls["b"], {"t": "key", "code": 0x130})
        self.assertEqual(controls["l2"], {"t": "axis", "code": ABS_BRAKE, "dir": 1})
        self.assertEqual(controls["lx"], {"t": "axis", "code": ABS_X, "dir": 1})
        self.assertEqual(controls["rx"], {"t": "axis", "code": ABS_Z, "dir": 1})  # the 8BitDo's right stick is Z/RZ
        self.assertEqual(set(controls), set(pad_maps.CONTROL_IDS))

    def test_a_saved_map_is_one_the_store_accepts(self) -> None:
        h = Harness()
        for step_id, kind, code, direction in FULL_RUN:
            answer(h, kind, code, direction)
        h.mapper.save()
        for control_id, entry in h.saved[0][3].items():
            self.assertEqual(pad_maps.clean_control(control_id, entry), entry, control_id)

    def test_the_snapshot_lists_every_step_with_what_was_captured(self) -> None:
        h = Harness()
        answer_up_to(h, "a")
        steps = {step["id"]: step for step in h.snapshot["steps"]}
        self.assertEqual(len(steps), len(pad_maps.PAD_CONTROLS))
        self.assertEqual((steps["up"]["state"], steps["up"]["captured"]), ("done", "ABS_HAT0Y -"))
        self.assertEqual((steps["b"]["state"], steps["b"]["captured"]), ("done", "BTN_SOUTH"))
        self.assertEqual((steps["a"]["state"], steps["a"]["captured"]), ("current", ""))
        self.assertEqual(steps["start"]["state"], "todo")
        self.assertEqual(h.snapshot["prompt"], "A")
        self.assertIn("A", h.snapshot["hint"])

    def test_the_state_is_idle_with_no_mapping(self) -> None:
        snapshot = pmap.ButtonMapper(loader=lambda: None, threaded=False).snapshot()
        self.assertEqual((snapshot["state"], snapshot["steps"], snapshot["can_save"]), ("idle", [], False))


class WhatEachQuestionAcceptsTests(unittest.TestCase):
    def test_a_dpad_direction_has_to_be_the_one_asked_for(self) -> None:
        h = Harness()
        h.hat(ABS_HAT0X, 1)  # Right, when Up was asked
        self.assertEqual(h.current, "up")
        self.assertIn("That was Right", h.snapshot["note"])
        h.hat(ABS_HAT0Y, -1)
        self.assertEqual(h.current, "down")
        self.assertEqual(h.snapshot["note"], "")

    def test_a_stick_wobbling_during_a_button_question_is_ignored(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        h.push(ABS_X)
        h.push(ABS_Z, high=False)
        self.assertEqual((h.current, h.snapshot["note"]), ("b", ""))

    def test_a_button_during_a_stick_question_is_ignored(self) -> None:
        h = Harness()
        answer_up_to(h, "lx")
        h.key(0x130)
        h.hat(ABS_HAT0X, 1)
        self.assertEqual(h.current, "lx")

    def test_a_trigger_is_not_a_stick(self) -> None:
        h = Harness()
        answer_up_to(h, "lx")
        h.push(ABS_BRAKE)
        self.assertEqual(h.current, "lx")

    def test_a_stick_is_not_a_trigger(self) -> None:
        h = Harness()
        answer_up_to(h, "l2")
        h.push(ABS_X)
        self.assertEqual(h.current, "l2")
        h.push(ABS_BRAKE)
        self.assertEqual(h.current, "r2")

    def test_a_trigger_question_also_takes_a_trigger_button(self) -> None:
        h = Harness()
        answer_up_to(h, "l2")
        h.key(0x138)
        self.assertEqual(h.snapshot["steps"][12]["captured"], "BTN_TL2")

    def test_the_second_question_about_a_stick_must_move_a_different_axis(self) -> None:
        h = Harness()
        answer_up_to(h, "lx")
        h.push(ABS_X)
        h.push(ABS_X, high=False)  # "down" answered by moving the same axis the other way
        self.assertEqual(h.current, "ly")
        self.assertIn("same way", h.mapper.snapshot()["note"])
        h.push(ABS_Y)
        self.assertEqual(h.current, "rx")

    def test_the_same_push_twice_is_caught_as_already_used(self) -> None:
        h = Harness()
        answer_up_to(h, "lx")
        h.push(ABS_X)
        h.push(ABS_X)
        self.assertEqual(h.current, "ly")
        self.assertIn("already used for Left stick right", h.mapper.snapshot()["note"])

    def test_a_button_already_used_is_refused_with_a_note(self) -> None:
        h = Harness()
        answer_up_to(h, "a")
        h.key(0x130)  # B's button, when A was asked
        self.assertEqual(h.current, "a")
        self.assertIn("already used for B", h.snapshot["note"])
        h.key(0x131)
        self.assertEqual(h.current, "y")

    def test_the_press_just_counted_does_not_answer_the_next_question_until_let_go(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        h.feed((KEY, 0x130, 1))  # B pressed and still held
        self.assertEqual(h.current, "a")
        h.feed((KEY, 0x130, 1))  # a repeat of the same press
        self.assertEqual(h.current, "a")
        self.assertEqual(h.snapshot["note"], "")  # held, not a mistake
        h.feed((KEY, 0x130, 0))
        h.feed((KEY, 0x131, 1), (KEY, 0x131, 0))
        self.assertEqual(h.current, "y")

    def test_a_different_button_pressed_while_one_is_held_still_counts(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        h.feed((KEY, 0x130, 1))
        h.feed((KEY, 0x131, 1))
        self.assertEqual(h.current, "y")

    def test_the_kernels_auto_repeat_is_not_a_press(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        h.feed((KEY, 0x130, 2))
        self.assertEqual(h.current, "b")

    def test_a_pad_with_no_dpad_hat_can_use_a_stick_axis_for_the_dpad(self) -> None:
        axes = {ABS_X: (0, 255, 128), ABS_Y: (0, 255, 128)}
        h = Harness(PadDevice("Old Pad", [0x130, 0x131], axes))
        h.push(ABS_Y, high=False)  # up
        self.assertEqual(h.current, "down")
        self.assertEqual(h.snapshot["steps"][0]["captured"], "ABS_Y -")

    def test_a_pad_with_a_real_dpad_ignores_a_moving_stick_during_the_dpad_questions(self) -> None:
        h = Harness()
        h.push(ABS_X)
        self.assertEqual(h.current, "up")

    def test_a_pad_whose_dpad_is_four_buttons_takes_those(self) -> None:
        h = Harness(PadDevice("Button Pad", [0x130, 0x220, 0x221, 0x222, 0x223], {ABS_X: (0, 255, 128)}))
        h.push(ABS_X)  # a stick, not the D-pad
        self.assertEqual(h.current, "up")
        h.key(0x220)
        self.assertEqual(h.snapshot["steps"][0]["captured"], "BTN_DPAD_UP")


class SkipBackFinishTests(unittest.TestCase):
    def test_an_optional_question_can_be_skipped(self) -> None:
        h = Harness()
        answer_up_to(h, "y")
        self.assertTrue(h.snapshot["can_skip"])
        snapshot = h.mapper.skip()
        self.assertEqual(snapshot["current"], "x")
        steps = {step["id"]: step for step in snapshot["steps"]}
        self.assertEqual(steps["y"]["state"], "skipped")

    def test_a_required_question_cannot_be_skipped(self) -> None:
        h = Harness()
        self.assertFalse(h.snapshot["can_skip"])
        self.assertEqual(h.mapper.skip()["current"], "up")
        answer_up_to(h, "b")
        self.assertEqual(h.mapper.skip()["current"], "b")

    def test_back_takes_the_last_answer_back(self) -> None:
        h = Harness()
        self.assertFalse(h.snapshot["can_back"])
        answer_up_to(h, "y")
        snapshot = h.mapper.back()
        self.assertEqual(snapshot["current"], "a")
        steps = {step["id"]: step for step in snapshot["steps"]}
        self.assertEqual((steps["a"]["state"], steps["a"]["captured"]), ("current", ""))
        self.assertEqual(steps["b"]["state"], "done")
        # the same button can be used again now that its answer is gone
        h.key(0x131)
        self.assertEqual(h.current, "y")

    def test_back_undoes_a_skip(self) -> None:
        h = Harness()
        answer_up_to(h, "y")
        h.mapper.skip()
        snapshot = h.mapper.back()
        self.assertEqual(snapshot["current"], "y")
        self.assertEqual({s["id"]: s for s in snapshot["steps"]}["y"]["state"], "current")

    def test_finish_waits_until_the_required_controls_are_done(self) -> None:
        h = Harness()
        self.assertFalse(h.snapshot["can_finish"])
        self.assertEqual(h.mapper.finish()["state"], "running")
        answer_up_to(h, "y")
        for _ in range(4):  # y, x, l, r
            h.mapper.skip()
        self.assertEqual(h.current, "select")
        h.key(0x13A)
        self.assertFalse(h.snapshot["can_finish"])  # Start is still missing
        h.key(0x13B)
        self.assertTrue(h.snapshot["can_finish"])

    def test_finish_leaves_the_rest_unmapped_and_goes_to_review(self) -> None:
        h = Harness()
        answer_up_to(h, "y")
        for _ in range(4):
            h.mapper.skip()
        h.key(0x13A)
        h.key(0x13B)
        snapshot = h.mapper.finish()
        self.assertEqual(snapshot["state"], "review")
        self.assertTrue(snapshot["can_save"])
        self.assertFalse(snapshot["can_finish"])
        h.mapper.save()
        self.assertEqual(
            set(h.saved[0][3]),
            {"up", "down", "left", "right", "b", "a", "select", "start"},
        )

    def test_back_from_review_asks_the_last_question_again(self) -> None:
        h = Harness()
        for step_id, kind, code, direction in FULL_RUN:
            answer(h, kind, code, direction)
        snapshot = h.mapper.back()
        self.assertEqual((snapshot["state"], snapshot["current"]), ("running", "ry"))
        h.push(ABS_RZ)
        self.assertEqual(h.snapshot["state"], "review")


class SavingTests(unittest.TestCase):
    def reach_review(self, h: Harness) -> None:
        for step_id, kind, code, direction in FULL_RUN:
            answer(h, kind, code, direction)

    def test_nothing_is_saved_before_save_is_pressed_or_while_still_asking(self) -> None:
        h = Harness()
        self.assertEqual(h.mapper.save()["state"], "running")
        self.reach_review(h)
        self.assertEqual(h.saved, [])

    def test_a_save_that_fails_keeps_the_review_and_says_so(self) -> None:
        h = Harness()
        self.reach_review(h)
        h.save_error = OSError("disk full")
        with self.assertLogs("playbox.pad_mapper", level="ERROR"):
            snapshot = h.mapper.save()
        self.assertEqual(snapshot["state"], "review")
        self.assertIn("could not be saved", snapshot["note"])
        h.save_error = None
        self.assertEqual(h.mapper.save()["state"], "saved")

    def test_saving_closes_the_controller(self) -> None:
        h = Harness()
        self.reach_review(h)
        h.mapper.save()
        self.assertTrue(h.device.closed)

    def test_the_default_saver_writes_the_real_store(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pad-maps.json"
            with mock.patch.object(pad_maps, "maps_path", return_value=path):
                h = Harness()
                h.mapper._saver = pad_maps.save_pad_map  # what the default is
                self.reach_review(h)
                self.assertEqual(h.mapper.save()["state"], "saved")
                maps = pad_maps.load_maps(path)
            self.assertIn("2dc8:301b", maps.pads)


class EndingTests(unittest.TestCase):
    def test_cancel_forgets_everything_and_closes_the_controller(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        snapshot = h.mapper.cancel()
        self.assertEqual((snapshot["state"], snapshot["steps"]), ("idle", []))
        self.assertTrue(h.device.closed)
        self.assertEqual(h.saved, [])

    def test_it_stops_by_itself_after_a_while_without_an_answer(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        h.feed(advance=pmap.IDLE_SECONDS + 1)
        self.assertEqual(h.snapshot["state"], "idle")
        self.assertIn("Nothing was saved", h.snapshot["message"])
        self.assertTrue(h.device.closed)
        self.assertEqual(h.saved, [])

    def test_every_answer_gives_the_person_more_time(self) -> None:
        h = Harness()
        for _ in range(4):
            h.feed(advance=pmap.IDLE_SECONDS - 10)
            self.assertEqual(h.snapshot["state"], "running")
            answer(h, *FULL_RUN[_][1:])
        self.assertGreater(h.snapshot["seconds_left"], pmap.IDLE_SECONDS - 5)

    def test_review_waits_longer_than_a_question(self) -> None:
        h = Harness()
        for step_id, kind, code, direction in FULL_RUN:
            answer(h, kind, code, direction)
        h.feed(advance=pmap.IDLE_SECONDS + 30)
        self.assertEqual(h.snapshot["state"], "review")
        h.feed(advance=pmap.REVIEW_SECONDS)
        self.assertEqual(h.snapshot["state"], "idle")

    def test_an_unplugged_controller_ends_it_with_a_clear_message(self) -> None:
        h = Harness()
        h.device.unplugged = True
        h.mapper.poll_once()
        snapshot = h.mapper.snapshot()
        self.assertEqual(snapshot["state"], "error")
        self.assertIn("disconnected", snapshot["message"])
        self.assertIn("mapping", snapshot["message"])

    def test_starting_again_replaces_the_mapping_that_was_running(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        first = h.device
        h.device = eightbitdo()
        h.evdev.devices[PATH] = h.device
        snapshot = h.mapper.start(PATH)
        self.assertTrue(first.closed)
        self.assertEqual((snapshot["state"], snapshot["current"]), ("running", "up"))


class StartErrorTests(unittest.TestCase):
    def test_without_evdev(self) -> None:
        snapshot = pmap.ButtonMapper(loader=lambda: None, threaded=False).start(PATH)
        self.assertEqual(snapshot["state"], "error")
        self.assertIn("python3-evdev", snapshot["message"])

    def test_only_a_real_input_device_path_is_accepted(self) -> None:
        h = Harness()
        for bad in ("/etc/passwd", "/dev/input/event2; rm -rf /", "", "/dev/input/event", "/dev/input/mouse0"):
            with self.subTest(path=bad):
                snapshot = h.mapper.start(bad)
                self.assertEqual(snapshot["state"], "error")
                self.assertEqual(snapshot["message"], "That is not a controller.")

    def test_a_controller_that_is_not_there(self) -> None:
        h = Harness()
        self.assertIn("not connected any more", h.mapper.start("/dev/input/event9")["message"])

    def test_no_permission(self) -> None:
        h = Harness()
        h.evdev.open_errors[PATH] = PermissionError()
        self.assertEqual(h.mapper.start(PATH)["message"], "No permission to read the controller.")

    def test_it_never_grabs_the_controller(self) -> None:
        h = Harness()
        answer_up_to(h, "b")
        self.assertEqual(h.device.grab_calls, 0)


if __name__ == "__main__":
    unittest.main()
