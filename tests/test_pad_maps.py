"""The saved controller button maps: reading anything safely, replacing the file atomically, and the layout choice."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from playbox import pad_maps as pm


class MapsCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.path = self.folder / "pad-maps.json"

    def write(self, data: object) -> None:
        self.path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


CONTROLS = {
    "up": {"t": "hat", "code": 17, "dir": -1},
    "b": {"t": "key", "code": 304},
    "lx": {"t": "axis", "code": 0, "dir": 1},
}


class ControlTableTests(unittest.TestCase):
    def test_every_control_has_an_unique_id_and_a_known_kind(self) -> None:
        self.assertEqual(len(set(pm.CONTROL_IDS)), len(pm.PAD_CONTROLS))
        for control in pm.PAD_CONTROLS:
            self.assertTrue(set(control.accepts) <= set(pm.KINDS), control.id)
            self.assertTrue(control.hint and control.label, control.id)

    def test_what_a_game_needs_is_required_and_the_rest_can_be_skipped(self) -> None:
        self.assertEqual(
            set(pm.REQUIRED_IDS),
            {"up", "down", "left", "right", "b", "a", "select", "start"},
        )  # Start and Select together quit a game, so a map without them would be a trap
        for control_id in ("y", "x", "l", "r", "l2", "r2", "l3", "r3", "lx", "ly", "rx", "ry"):
            self.assertTrue(pm.CONTROLS_BY_ID[control_id].optional, control_id)

    def test_a_stick_question_only_takes_a_stick_and_a_button_question_only_a_button(self) -> None:
        self.assertEqual(pm.CONTROLS_BY_ID["lx"].accepts, (pm.KIND_AXIS,))
        self.assertEqual(pm.CONTROLS_BY_ID["b"].accepts, (pm.KIND_KEY,))
        self.assertIn(pm.KIND_HAT, pm.CONTROLS_BY_ID["up"].accepts)
        self.assertNotIn(pm.KIND_HAT, pm.CONTROLS_BY_ID["l2"].accepts)

    def test_the_key_is_the_two_ids_in_hex(self) -> None:
        self.assertEqual(pm.pad_key(11720, 12315), "2dc8:301b")


class ReadingTests(MapsCase):
    def test_a_missing_file_means_automatic(self) -> None:
        maps = pm.load_maps(self.path)
        self.assertEqual((maps.layout, maps.pads), (pm.LAYOUT_NINTENDO, {}))

    def test_a_damaged_file_means_automatic(self) -> None:
        for text in ("", "not json", "[]", "null", '{"pads": 3}', '{"layout": 5, "pads": []}'):
            with self.subTest(text=text):
                self.write(text)
                maps = pm.load_maps(self.path)
                self.assertEqual((maps.layout, maps.pads), (pm.LAYOUT_NINTENDO, {}))

    def test_an_unknown_layout_falls_back_to_the_default(self) -> None:
        self.write({"layout": "playstation", "pads": {}})
        self.assertEqual(pm.load_maps(self.path).layout, pm.LAYOUT_NINTENDO)

    def test_entries_that_do_not_fit_are_dropped_and_the_rest_kept(self) -> None:
        self.write({"layout": "xbox", "pads": {"2dc8:301b": {"name": "Pad", "controls": {
            **CONTROLS,
            "nonsense": {"t": "key", "code": 304},       # not a RetroPad control
            "a": {"t": "hat", "code": 17, "dir": 1},       # a hat cannot answer a button question
            "x": {"t": "key", "code": 5000},                # not a kernel key code
            "y": {"t": "key", "code": True},                # a boolean is not a code
            "l": {"t": "key"},                              # no code
            "r": "BTN_TR",                                  # not an object
            "ly": {"t": "axis", "code": 1, "dir": 0},       # an axis needs a side
        }}}})
        maps = pm.load_maps(self.path)
        self.assertEqual(maps.layout, "xbox")
        self.assertEqual(maps.pads["2dc8:301b"]["controls"], CONTROLS)

    def test_a_model_with_nothing_usable_is_dropped(self) -> None:
        self.write({"pads": {"1:2": {"name": "x", "controls": {"zzz": {"t": "key", "code": 1}}}, "3:4": "oops"}})
        self.assertEqual(pm.load_maps(self.path).pads, {})

    def test_a_file_with_far_too_many_models_is_cut_off(self) -> None:
        pads = {f"{n:04x}:0001": {"name": "p", "controls": {"b": {"t": "key", "code": 304}}} for n in range(40)}
        self.write({"pads": pads})
        self.assertEqual(len(pm.load_maps(self.path).pads), pm.MAX_PADS)

    def test_controls_for_finds_a_model_by_its_ids(self) -> None:
        pm.save_pad_map(11720, 12315, "8BitDo", CONTROLS, self.path)
        maps = pm.load_maps(self.path)
        self.assertEqual(maps.controls_for(11720, 12315), CONTROLS)
        self.assertIsNone(maps.controls_for(1, 2))


class WritingTests(MapsCase):
    def test_save_and_load_round_trip(self) -> None:
        pm.save_pad_map(11720, 12315, "8BitDo Ultimate 2C Wireless", CONTROLS, self.path)
        maps = pm.load_maps(self.path)
        self.assertEqual(maps.pads["2dc8:301b"], {"name": "8BitDo Ultimate 2C Wireless", "controls": CONTROLS})

    def test_saving_one_model_keeps_the_others_and_the_layout(self) -> None:
        pm.save_pad_map(1, 2, "First", {"b": {"t": "key", "code": 304}}, self.path)
        pm.set_layout(pm.LAYOUT_XBOX, self.path)
        pm.save_pad_map(3, 4, "Second", {"a": {"t": "key", "code": 305}}, self.path)
        maps = pm.load_maps(self.path)
        self.assertEqual(sorted(maps.pads), ["0001:0002", "0003:0004"])
        self.assertEqual(maps.layout, pm.LAYOUT_XBOX)

    def test_saving_a_model_again_replaces_its_map(self) -> None:
        pm.save_pad_map(1, 2, "Pad", {"b": {"t": "key", "code": 304}}, self.path)
        pm.save_pad_map(1, 2, "Pad", {"a": {"t": "key", "code": 305}}, self.path)
        self.assertEqual(pm.load_maps(self.path).pads["0001:0002"]["controls"], {"a": {"t": "key", "code": 305}})

    def test_nothing_to_save_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            pm.save_pad_map(1, 2, "Pad", {"zzz": {"t": "key", "code": 1}}, self.path)
        self.assertFalse(self.path.exists())

    def test_forget_goes_back_to_automatic_for_that_model_only(self) -> None:
        pm.save_pad_map(1, 2, "First", {"b": {"t": "key", "code": 304}}, self.path)
        pm.save_pad_map(3, 4, "Second", {"b": {"t": "key", "code": 304}}, self.path)
        self.assertTrue(pm.forget_pad_map("0001:0002", self.path))
        self.assertFalse(pm.forget_pad_map("0001:0002", self.path))
        self.assertEqual(list(pm.load_maps(self.path).pads), ["0003:0004"])

    def test_the_layout_must_be_a_known_one(self) -> None:
        self.assertTrue(pm.set_layout(pm.LAYOUT_XBOX, self.path))
        self.assertEqual(pm.load_maps(self.path).layout, pm.LAYOUT_XBOX)
        self.assertFalse(pm.set_layout("sideways", self.path))
        self.assertEqual(pm.load_maps(self.path).layout, pm.LAYOUT_XBOX)

    def test_the_file_is_private_and_no_temporary_file_is_left(self) -> None:
        pm.save_pad_map(1, 2, "Pad", CONTROLS, self.path)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["pad-maps.json"])

    def test_a_failed_write_leaves_the_old_file_alone(self) -> None:
        pm.save_pad_map(1, 2, "Pad", CONTROLS, self.path)
        before = self.path.read_text()
        with mock.patch("playbox.pad_maps.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                pm.save_pad_map(3, 4, "Other", CONTROLS, self.path)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["pad-maps.json"])

    def test_the_file_sits_next_to_the_players_settings(self) -> None:
        with mock.patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": str(self.folder), "PLAYBOX_CONFIG_PATH": ""}):
            self.assertEqual(pm.maps_path(), self.folder / "pad-maps.json")


if __name__ == "__main__":
    unittest.main()
