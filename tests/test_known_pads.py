"""The controllers the player remembers, so one that is switched on after a game has started still has its profile."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from playbox import known_pads
from playbox.retroarch_pad import PadInfo

KEYS = frozenset({0x130, 0x131, 0x136, 0x137, 0x13A, 0x13B, 0x13C})
AXES = {0: (-32768, 32767), 1: (-32768, 32767), 16: (-1, 1), 17: (-1, 1)}
EIGHTBITDO = PadInfo("8BitDo Ultimate 2C Wireless", 0x2DC8, 0x301B, KEYS, AXES)
XBOX = PadInfo("Xbox Wireless Controller", 0x045E, 0x02FD, KEYS, {0: (-32768, 32767)})


class KnownPadsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "config" / "known-pads.json"

    def test_nothing_is_known_at_first(self) -> None:
        self.assertEqual(known_pads.load_known(self.path), [])
        self.assertEqual(known_pads.with_known([], self.path), [])

    def test_a_pad_is_remembered_with_everything_its_profile_needs(self) -> None:
        self.assertTrue(known_pads.remember([EIGHTBITDO], self.path, now=100.0))
        (pad,) = known_pads.load_known(self.path)
        self.assertEqual(pad, EIGHTBITDO)  # name, ids, keys and axes with their ranges, exactly
        self.assertIsInstance(pad.keys, frozenset)
        self.assertEqual(pad.axes[16], (-1, 1))

    def test_the_file_is_private_and_atomic(self) -> None:
        known_pads.remember([EIGHTBITDO], self.path, now=100.0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual([name for name in os.listdir(self.path.parent) if name != "known-pads.json"], [])

    def test_remembering_the_same_pad_again_does_not_rewrite_the_file(self) -> None:
        known_pads.remember([EIGHTBITDO], self.path, now=100.0)
        before = self.path.read_text()
        with mock.patch.object(known_pads, "_save") as save:
            self.assertFalse(known_pads.remember([EIGHTBITDO], self.path, now=200.0))
        save.assert_not_called()
        self.assertEqual(self.path.read_text(), before)

    def test_the_seen_time_is_refreshed_only_now_and_then(self) -> None:
        known_pads.remember([EIGHTBITDO], self.path, now=100.0)
        self.assertTrue(known_pads.remember([EIGHTBITDO], self.path, now=100.0 + known_pads.REFRESH_SECONDS + 1))
        self.assertEqual(json.loads(self.path.read_text())["pads"]["2dc8:301b"]["seen"], 100.0 + known_pads.REFRESH_SECONDS + 1)

    def test_a_changed_report_replaces_the_old_one(self) -> None:
        known_pads.remember([EIGHTBITDO], self.path, now=100.0)
        changed = EIGHTBITDO._replace(keys=KEYS | {0x13D}, axes={0: (-100, 100)})
        self.assertTrue(known_pads.remember([changed], self.path, now=101.0))
        (pad,) = known_pads.load_known(self.path)
        self.assertEqual((pad.keys, pad.axes), (changed.keys, changed.axes))

    def test_two_models_are_kept_apart_and_the_newest_comes_first(self) -> None:
        known_pads.remember([EIGHTBITDO], self.path, now=100.0)
        known_pads.remember([XBOX], self.path, now=200.0)
        self.assertEqual([pad.name for pad in known_pads.load_known(self.path)], ["Xbox Wireless Controller", "8BitDo Ultimate 2C Wireless"])

    def test_with_known_lists_the_connected_pads_first_then_the_others_once(self) -> None:
        known_pads.remember([EIGHTBITDO, XBOX], self.path, now=100.0)
        connected_xbox = XBOX._replace(name="Xbox Wireless Controller (now)")
        pads = known_pads.with_known([connected_xbox], self.path)
        self.assertEqual([pad.name for pad in pads], ["Xbox Wireless Controller (now)", "8BitDo Ultimate 2C Wireless"])
        # a known model that is connected is never added a second time
        self.assertEqual(sum(1 for pad in pads if (pad.vendor, pad.product) == (XBOX.vendor, XBOX.product)), 1)

    def test_only_a_dozen_are_kept_and_the_oldest_go(self) -> None:
        for number in range(known_pads.MAX_KNOWN_PADS + 3):
            known_pads.remember([PadInfo(f"Pad {number}", 1, number, KEYS, {})], self.path, now=float(number))
        names = [pad.name for pad in known_pads.load_known(self.path)]
        self.assertEqual(len(names), known_pads.MAX_KNOWN_PADS)
        self.assertIn(f"Pad {known_pads.MAX_KNOWN_PADS + 2}", names)
        self.assertNotIn("Pad 0", names)

    def test_a_damaged_file_means_none_known_and_is_replaced_by_the_next_save(self) -> None:
        self.path.parent.mkdir(parents=True)
        for text in ("not json", "[]", json.dumps({"pads": []}), json.dumps({"pads": {"x": {"name": "n"}}})):
            self.path.write_text(text)
            self.assertEqual(known_pads.load_known(self.path), [], text)
        known_pads.remember([EIGHTBITDO], self.path, now=1.0)
        self.assertEqual(len(known_pads.load_known(self.path)), 1)

    def test_bad_entries_are_skipped_but_good_ones_survive(self) -> None:
        good = known_pads._entry_for(EIGHTBITDO, 5.0)
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"pads": {
            "2dc8:301b": good,
            "bad:1": {"name": "x", "vendor": 1, "product": 2, "keys": ["a"], "axes": {}},
            "bad:2": {"name": "", "vendor": 1, "product": 2, "keys": [304], "axes": {}},
            "bad:3": {"name": "x", "vendor": 99999999, "product": 2, "keys": [304], "axes": {}},
            "bad:4": {"name": "x", "vendor": 1, "product": 2, "keys": [304], "axes": {"0": "wide"}},
        }}))
        self.assertEqual([pad.name for pad in known_pads.load_known(self.path)], ["8BitDo Ultimate 2C Wireless"])

    def test_remembering_never_raises(self) -> None:
        with mock.patch.object(known_pads, "_save", side_effect=OSError("read-only")), self.assertLogs("playbox.known_pads", "WARNING"):
            self.assertFalse(known_pads.remember([EIGHTBITDO], self.path))
        self.assertFalse(known_pads.remember([], self.path))  # nothing to remember is not a write

    def test_forgetting_a_model(self) -> None:
        known_pads.remember([EIGHTBITDO, XBOX], self.path, now=100.0)
        self.assertTrue(known_pads.forget(0x2DC8, 0x301B, self.path))
        self.assertFalse(known_pads.forget(0x2DC8, 0x301B, self.path))
        self.assertEqual([pad.name for pad in known_pads.load_known(self.path)], ["Xbox Wireless Controller"])

    def test_the_file_sits_next_to_the_other_settings(self) -> None:
        with mock.patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": self.tmp.name}):
            self.assertEqual(known_pads.known_pads_path().name, "known-pads.json")
            self.assertEqual(known_pads.known_pads_path().parent, Path(self.tmp.name))


if __name__ == "__main__":
    unittest.main()
