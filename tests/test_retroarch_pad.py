"""The RetroArch button profiles the player writes for the connected game controllers."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

from playbox import pad_maps
from playbox import retroarch_pad as rp
from playbox.retroarch_pad import PadInfo


def parse(text: str) -> Dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, _, value = line.partition(" = ")
        values[key] = value.strip('"')
    return values


# What the real 8BitDo Ultimate 2C (Bluetooth) reports on the user's Pi: 16 buttons 0x130..0x13f, four stick axes, two
# analogue triggers and a D-pad hat.
EIGHTBITDO = PadInfo(
    "8BitDo Ultimate 2C Wireless",
    11720,
    12315,
    frozenset(range(0x130, 0x140)),
    {0: (0, 255), 1: (0, 255), 2: (0, 255), 5: (0, 255), 9: (0, 255), 10: (0, 255), 16: (-1, 1), 17: (-1, 1)},
)

# The Microsoft X-Box 360 pad (xpad driver): 11 buttons, six axes, a hat, no digital triggers.
XBOX_360 = PadInfo(
    "Microsoft X-Box 360 pad",
    1118,
    654,
    frozenset({0x130, 0x131, 0x133, 0x134, 0x136, 0x137, 0x13A, 0x13B, 0x13C, 0x13D, 0x13E}),
    {0: (-32768, 32767), 1: (-32768, 32767), 2: (0, 255), 3: (-32768, 32767), 4: (-32768, 32767), 5: (0, 255),
     16: (-1, 1), 17: (-1, 1)},
)


class NumberingTests(unittest.TestCase):
    def test_buttons_are_numbered_in_code_order_from_btn_misc(self) -> None:
        self.assertEqual(rp.button_indexes({0x137, 0x130, 0x131}), {0x130: 0, 0x131: 1, 0x137: 2})

    def test_a_pad_with_sixteen_buttons_numbers_select_ten(self) -> None:
        indexes = rp.button_indexes(range(0x130, 0x140))
        self.assertEqual((indexes[0x130], indexes[0x13A], indexes[0x13E]), (0, 10, 14))

    def test_arrow_keys_are_scanned_before_the_gamepad_buttons(self) -> None:
        indexes = rp.button_indexes({0x67, 0x6C, 0x130})
        self.assertEqual((indexes[0x67], indexes[0x6C], indexes[0x130]), (0, 1, 2))

    def test_low_key_codes_come_after_the_gamepad_buttons(self) -> None:
        indexes = rp.button_indexes({0x1E, 0x130})  # KEY_A, BTN_SOUTH
        self.assertEqual((indexes[0x130], indexes[0x1E]), (0, 1))

    def test_at_most_sixty_four_buttons(self) -> None:
        self.assertEqual(len(rp.button_indexes(range(0x100, 0x2FF))), 64)

    def test_axes_are_numbered_in_code_order_without_the_hats(self) -> None:
        self.assertEqual(rp.axis_indexes(EIGHTBITDO.axes), {0: 0, 1: 1, 2: 2, 5: 3, 9: 4, 10: 5})

    def test_a_flat_axis_has_no_number(self) -> None:
        self.assertEqual(rp.axis_indexes({0: (0, 255), 1: (0, 0), 2: (0, 255)}), {0: 0, 2: 1})


class ProfileTests(unittest.TestCase):
    def test_the_8bitdo_matches_libretros_own_profile(self) -> None:
        # libretro's 8BitDo_Ultimate_2C_Wireless_Controller_BT.cfg for the udev driver.
        values = rp.profile_for(EIGHTBITDO)
        for key, expected in {
            "input_b_btn": "0", "input_a_btn": "1", "input_y_btn": "3", "input_x_btn": "4",
            "input_select_btn": "10", "input_start_btn": "11",
            "input_l_btn": "6", "input_r_btn": "7", "input_l2_btn": "8", "input_r2_btn": "9",
            "input_l3_btn": "13", "input_r3_btn": "14",
            "input_up_btn": "h0up", "input_down_btn": "h0down", "input_left_btn": "h0left", "input_right_btn": "h0right",
            "input_l_x_plus_axis": "+0", "input_l_x_minus_axis": "-0", "input_l_y_plus_axis": "+1",
            "input_l_y_minus_axis": "-1", "input_r_x_plus_axis": "+2", "input_r_x_minus_axis": "-2",
            "input_r_y_plus_axis": "+3", "input_r_y_minus_axis": "-3",
        }.items():
            self.assertEqual(values.get(key), expected, key)
        self.assertNotIn("input_l2_axis", values)  # the pad has the trigger buttons, so those are used

    def test_the_xbox_360_pad_matches_libretros_own_profile(self) -> None:
        # libretro's "Microsoft X-Box 360 pad.cfg" for the udev driver.
        values = rp.profile_for(XBOX_360)
        for key, expected in {
            "input_b_btn": "0", "input_a_btn": "1", "input_y_btn": "2", "input_x_btn": "3",
            "input_select_btn": "6", "input_start_btn": "7", "input_l_btn": "4", "input_r_btn": "5",
            "input_l3_btn": "9", "input_r3_btn": "10",
            "input_l2_axis": "+2", "input_r2_axis": "+5",
            "input_l_x_plus_axis": "+0", "input_l_y_plus_axis": "+1",
            "input_r_x_plus_axis": "+3", "input_r_y_plus_axis": "+4",
            "input_up_btn": "h0up", "input_right_btn": "h0right",
        }.items():
            self.assertEqual(values.get(key), expected, key)
        self.assertNotIn("input_l2_btn", values)

    def test_the_menu_button_is_left_unmapped(self) -> None:
        # The player has no use for RetroArch's own menu on a TV without a keyboard, and Start + Select quits.
        self.assertFalse([key for key in rp.profile_for(EIGHTBITDO) if "menu" in key])

    def test_sony_and_nintendo_pads_swap_the_left_and_top_buttons(self) -> None:
        keys = frozenset({0x130, 0x131, 0x133, 0x134})
        xbox = rp.profile_for(PadInfo("P", 0x045E, 1, keys, {}))
        sony = rp.profile_for(PadInfo("P", rp.SONY_VENDOR, 1, keys, {}))
        nintendo = rp.profile_for(PadInfo("P", rp.NINTENDO_VENDOR, 1, keys, {}))
        self.assertEqual((xbox["input_y_btn"], xbox["input_x_btn"]), ("2", "3"))
        self.assertEqual((sony["input_y_btn"], sony["input_x_btn"]), ("3", "2"))
        self.assertEqual(sony, nintendo)

    def test_a_pad_with_dpad_buttons_and_no_hat(self) -> None:
        keys = frozenset({0x130, 0x131, 0x220, 0x221, 0x222, 0x223})
        values = rp.profile_for(PadInfo("Buttons", 1, 1, keys, {}))
        self.assertEqual((values["input_up_btn"], values["input_down_btn"]), ("2", "3"))
        self.assertEqual((values["input_left_btn"], values["input_right_btn"]), ("4", "5"))

    def test_gas_and_brake_are_the_triggers_when_there_are_no_trigger_buttons(self) -> None:
        keys = frozenset(set(range(0x130, 0x140)) - {0x138, 0x139})
        values = rp.profile_for(PadInfo("X1", 1, 1, keys, EIGHTBITDO.axes))
        self.assertEqual((values["input_l2_axis"], values["input_r2_axis"]), ("+5", "+4"))  # brake, gas

    def test_z_and_rz_are_the_right_stick_when_there_is_no_rx_ry(self) -> None:
        values = rp.profile_for(EIGHTBITDO)
        self.assertEqual(values["input_r_x_plus_axis"], "+2")  # ABS_Z is the third axis of this pad

    def test_a_pad_without_sticks_has_only_buttons(self) -> None:
        values = rp.profile_for(PadInfo("Arcade", 1, 1, frozenset({0x130, 0x131}), {}))
        self.assertEqual(values, {"input_b_btn": "0", "input_a_btn": "1"})

    def test_the_text_names_the_pad_and_the_driver(self) -> None:
        values = parse(rp.profile_text(EIGHTBITDO))
        self.assertEqual(values["input_driver"], "udev")
        self.assertEqual(values["input_device"], "8BitDo Ultimate 2C Wireless")
        self.assertEqual(values["input_vendor_id"], "11720")
        self.assertEqual(values["input_product_id"], "12315")
        self.assertEqual(values["input_b_btn"], "0")

    def test_quotes_and_line_breaks_in_a_name_cannot_break_the_file(self) -> None:
        text = rp.profile_text(PadInfo('Evil "pad"\ninput_b_btn = "9"', 1, 2, frozenset({0x130}), {}))
        self.assertEqual(parse(text)["input_b_btn"], "0")
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("input_b_btn")]), 1)

    def test_the_file_name_is_safe(self) -> None:
        self.assertEqual(rp.profile_file_name(EIGHTBITDO), "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg")
        self.assertEqual(rp.profile_file_name(PadInfo("../../etc/x", 1, 2, frozenset(), {})), "etc_x_0001_0002.cfg")


class WritingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def test_one_file_per_pad_with_private_permissions(self) -> None:
        written = rp.write_profiles(self.folder, [EIGHTBITDO, XBOX_360])
        self.assertEqual(sorted(path.name for path in written), sorted(path.name for path in self.folder.glob("*.cfg")))
        self.assertEqual(len(written), 2)
        for path in written:
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_old_profiles_are_replaced(self) -> None:
        (self.folder / "old.cfg").write_text("input_driver = \"udev\"\n")
        (self.folder / "notes.txt").write_text("keep")
        rp.write_profiles(self.folder, [EIGHTBITDO])
        self.assertFalse((self.folder / "old.cfg").exists())
        self.assertTrue((self.folder / "notes.txt").exists())


class FakeAbsInfo:
    def __init__(self, low: int, high: int) -> None:
        self.min, self.max = low, high


class FakeDevice:
    def __init__(self, path: str, name: str, vendor: int, product: int, keys: List[int], axes: Dict[int, Any]) -> None:
        self.path, self.name = path, name
        self.info = type("Info", (), {"vendor": vendor, "product": product})()
        self._caps = {1: list(keys), 3: [(code, FakeAbsInfo(*span)) for code, span in axes.items()]}
        self.closed = False

    def capabilities(self) -> Dict[int, Any]:
        return self._caps

    def close(self) -> None:
        self.closed = True


class FakeEvdev:
    def __init__(self, devices: List[FakeDevice]) -> None:
        self.devices = {device.path: device for device in devices}

    def list_devices(self) -> List[str]:
        return list(self.devices)

    def InputDevice(self, path: str) -> FakeDevice:  # noqa: N802 - the real module's name
        if path not in self.devices:
            raise OSError("gone")
        return self.devices[path]


class ConnectedPadTests(unittest.TestCase):
    def pad_device(self, path: str = "/dev/input/event2", name: str = "8BitDo Ultimate 2C Wireless") -> FakeDevice:
        return FakeDevice(path, name, 11720, 12315, sorted(EIGHTBITDO.keys), EIGHTBITDO.axes)

    def test_reads_the_name_ids_buttons_and_axes(self) -> None:
        pads = rp.connected_pads(lambda: FakeEvdev([self.pad_device()]))
        self.assertEqual(pads, [EIGHTBITDO])

    def test_other_input_devices_are_ignored(self) -> None:
        keyboard = FakeDevice("/dev/input/event0", "vc4-hdmi", 0, 0, [0x1E], {})
        pads = rp.connected_pads(lambda: FakeEvdev([keyboard, self.pad_device("/dev/input/event2")]))
        self.assertEqual([pad.name for pad in pads], ["8BitDo Ultimate 2C Wireless"])

    def test_two_of_the_same_model_make_one_profile(self) -> None:
        devices = [self.pad_device("/dev/input/event2"), self.pad_device("/dev/input/event3")]
        self.assertEqual(len(rp.connected_pads(lambda: FakeEvdev(devices))), 1)

    def test_every_device_is_closed(self) -> None:
        device = self.pad_device()
        rp.connected_pads(lambda: FakeEvdev([device]))
        self.assertTrue(device.closed)

    def test_without_evdev_there_are_no_pads(self) -> None:
        self.assertEqual(rp.connected_pads(lambda: None), [])

    def test_a_device_that_cannot_be_opened_is_skipped(self) -> None:
        evdev = FakeEvdev([self.pad_device("/dev/input/event2")])
        evdev.devices.pop("/dev/input/event2")
        evdev.list_devices = lambda: ["/dev/input/event2"]  # type: ignore[method-assign]
        self.assertEqual(rp.connected_pads(lambda: evdev), [])


# What the wizard saves for the 8BitDo when a person answers every question with the obvious button.
EIGHTBITDO_MAP = {
    "up": {"t": "hat", "code": 17, "dir": -1}, "down": {"t": "hat", "code": 17, "dir": 1},
    "left": {"t": "hat", "code": 16, "dir": -1}, "right": {"t": "hat", "code": 16, "dir": 1},
    "b": {"t": "key", "code": 0x130}, "a": {"t": "key", "code": 0x131}, "y": {"t": "key", "code": 0x133},
    "x": {"t": "key", "code": 0x134}, "l": {"t": "key", "code": 0x136}, "r": {"t": "key", "code": 0x137},
    "select": {"t": "key", "code": 0x13A}, "start": {"t": "key", "code": 0x13B},
    "l2": {"t": "axis", "code": 10, "dir": 1}, "r2": {"t": "axis", "code": 9, "dir": 1},
    "l3": {"t": "key", "code": 0x13D}, "r3": {"t": "key", "code": 0x13E},
    "lx": {"t": "axis", "code": 0, "dir": 1}, "ly": {"t": "axis", "code": 1, "dir": 1},
    "rx": {"t": "axis", "code": 2, "dir": 1}, "ry": {"t": "axis", "code": 5, "dir": 1},
}


class SavedMapTests(unittest.TestCase):
    def test_a_map_of_the_obvious_buttons_gives_the_numbers_libretros_profile_has(self) -> None:
        values = rp.profile_from_controls(EIGHTBITDO, EIGHTBITDO_MAP)
        for key, expected in {
            "input_b_btn": "0", "input_a_btn": "1", "input_y_btn": "3", "input_x_btn": "4",
            "input_l_btn": "6", "input_r_btn": "7", "input_select_btn": "10", "input_start_btn": "11",
            "input_l3_btn": "13", "input_r3_btn": "14",
            "input_up_btn": "h0up", "input_down_btn": "h0down", "input_left_btn": "h0left", "input_right_btn": "h0right",
            "input_l_x_plus_axis": "+0", "input_l_x_minus_axis": "-0", "input_l_y_plus_axis": "+1",
            "input_r_x_plus_axis": "+2", "input_r_y_plus_axis": "+3", "input_r_y_minus_axis": "-3",
            "input_l2_axis": "+5", "input_r2_axis": "+4",  # BRAKE and GAS are the fifth and sixth axes of this pad
        }.items():
            self.assertEqual(values.get(key), expected, key)

    def test_a_different_choice_is_followed_not_the_automatic_one(self) -> None:
        controls = {**EIGHTBITDO_MAP, "b": {"t": "key", "code": 0x137}, "l": {"t": "key", "code": 0x130}}
        values = rp.profile_from_controls(EIGHTBITDO, controls)
        self.assertEqual((values["input_b_btn"], values["input_l_btn"]), ("7", "0"))

    def test_an_axis_pushed_the_other_way_is_turned_round(self) -> None:
        controls = {"lx": {"t": "axis", "code": 0, "dir": -1}, "ly": {"t": "axis", "code": 1, "dir": 1}}
        values = rp.profile_from_controls(EIGHTBITDO, controls)
        self.assertEqual((values["input_l_x_plus_axis"], values["input_l_x_minus_axis"]), ("-0", "+0"))
        self.assertEqual((values["input_l_y_plus_axis"], values["input_l_y_minus_axis"]), ("+1", "-1"))

    def test_a_dpad_on_a_stick_axis_and_a_trigger_button(self) -> None:
        controls = {"up": {"t": "axis", "code": 1, "dir": -1}, "l2": {"t": "key", "code": 0x138}}
        values = rp.profile_from_controls(EIGHTBITDO, controls)
        self.assertEqual(values["input_up_axis"], "-1")
        self.assertEqual(values["input_l2_btn"], "8")

    def test_a_second_hat_is_hat_one(self) -> None:
        pad = PadInfo("Two hats", 1, 2, frozenset({0x130}), {0x12: (-1, 1), 0x13: (-1, 1)})
        values = rp.profile_from_controls(pad, {"left": {"t": "hat", "code": 0x12, "dir": -1}})
        self.assertEqual(values["input_left_btn"], "h1left")

    def test_only_what_the_person_answered_is_written(self) -> None:
        values = rp.profile_from_controls(EIGHTBITDO, {"b": {"t": "key", "code": 0x130}})
        self.assertEqual(values, {"input_b_btn": "0"})

    def test_a_control_this_pad_does_not_have_is_left_out(self) -> None:
        controls = {"b": {"t": "key", "code": 0x2C0}, "lx": {"t": "axis", "code": 7, "dir": 1}, "up": {"t": "hat", "code": 0x12, "dir": -1}}
        self.assertEqual(rp.profile_from_controls(EIGHTBITDO, controls), {})

    def test_the_profile_text_prefers_the_map_over_the_automatic_profile(self) -> None:
        text = parse(rp.profile_text(EIGHTBITDO, controls={"b": {"t": "key", "code": 0x137}}))
        self.assertEqual(text["input_b_btn"], "7")
        self.assertNotIn("input_a_btn", text)  # not filled in from the automatic profile


class LayoutTests(unittest.TestCase):
    def test_the_default_is_the_super_nintendo_positions(self) -> None:
        values = rp.profile_for(EIGHTBITDO)
        self.assertEqual((values["input_b_btn"], values["input_a_btn"], values["input_y_btn"], values["input_x_btn"]), ("0", "1", "3", "4"))

    def test_the_xbox_layout_keeps_the_letters_on_the_buttons(self) -> None:
        values = rp.profile_for(EIGHTBITDO, pad_maps.LAYOUT_XBOX)
        self.assertEqual((values["input_a_btn"], values["input_b_btn"], values["input_x_btn"], values["input_y_btn"]), ("0", "1", "3", "4"))

    def test_the_layout_does_not_touch_anything_but_the_face_buttons(self) -> None:
        nintendo = rp.profile_for(EIGHTBITDO)
        xbox = rp.profile_for(EIGHTBITDO, pad_maps.LAYOUT_XBOX)
        for key in set(nintendo) - {"input_a_btn", "input_b_btn", "input_x_btn", "input_y_btn"}:
            self.assertEqual(nintendo[key], xbox[key], key)

    def test_sony_pads_keep_their_swap_in_the_xbox_layout_too(self) -> None:
        keys = frozenset({0x130, 0x131, 0x133, 0x134})
        sony = rp.profile_for(PadInfo("P", rp.SONY_VENDOR, 1, keys, {}), pad_maps.LAYOUT_XBOX)
        self.assertEqual((sony["input_x_btn"], sony["input_y_btn"]), ("3", "2"))


class WriteWithMapsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def read(self, pad: PadInfo) -> Dict[str, str]:
        return parse((self.folder / rp.profile_file_name(pad)).read_text())

    def test_a_model_with_a_map_gets_it_and_the_others_get_the_automatic_profile(self) -> None:
        maps = pad_maps.PadMaps(pads={pad_maps.pad_key(11720, 12315): {"name": "8BitDo", "controls": {"b": {"t": "key", "code": 0x137}}}})
        other = PadInfo("Other pad", 1, 2, frozenset({0x130, 0x131}), {})
        rp.write_profiles(self.folder, [EIGHTBITDO, other], maps)
        self.assertEqual(self.read(EIGHTBITDO)["input_b_btn"], "7")
        self.assertEqual(self.read(other)["input_b_btn"], "0")

    def test_the_layout_applies_to_pads_without_a_map(self) -> None:
        rp.write_profiles(self.folder, [EIGHTBITDO], pad_maps.PadMaps(layout=pad_maps.LAYOUT_XBOX))
        values = self.read(EIGHTBITDO)
        self.assertEqual((values["input_a_btn"], values["input_b_btn"]), ("0", "1"))

    def test_without_any_maps_it_is_the_automatic_profile_as_before(self) -> None:
        rp.write_profiles(self.folder, [EIGHTBITDO])
        self.assertEqual(self.read(EIGHTBITDO)["input_b_btn"], "0")


if __name__ == "__main__":
    unittest.main()


class StickAsDpadTests(unittest.TestCase):
    """For a joystick game the D-pad directions are also bound to the left stick."""

    def test_the_four_directions_follow_where_the_left_stick_is_bound(self) -> None:
        lines = rp.with_stick_as_dpad(rp.profile_for(EIGHTBITDO))
        self.assertEqual(
            {key: lines[key] for key in ("input_up_axis", "input_down_axis", "input_left_axis", "input_right_axis")},
            {"input_up_axis": "-1", "input_down_axis": "+1", "input_left_axis": "-0", "input_right_axis": "+0"},
        )

    def test_the_dpad_itself_still_works(self) -> None:
        lines = rp.with_stick_as_dpad(rp.profile_for(EIGHTBITDO))
        for direction in ("up", "down", "left", "right"):
            self.assertEqual(lines[f"input_{direction}_btn"], f"h0{direction}")  # both bindings side by side

    def test_nothing_else_changes(self) -> None:
        before = rp.profile_for(EIGHTBITDO)
        after = rp.with_stick_as_dpad(before)
        self.assertEqual({key: value for key, value in after.items() if not key.endswith("_axis") or key[6:].split("_")[0] not in ("up", "down", "left", "right")}, before)
        self.assertNotIn("input_up_axis", before)  # the input was not changed in place

    def test_a_pad_without_a_left_stick_gets_nothing(self) -> None:
        no_stick = PadInfo("Button pad", 1, 2, frozenset({0x130, 0x131}), {})
        self.assertEqual(rp.with_stick_as_dpad(rp.profile_for(no_stick)), rp.profile_for(no_stick))

    def test_an_axis_a_person_mapped_to_a_direction_is_kept(self) -> None:
        lines = {"input_l_x_plus_axis": "+0", "input_l_x_minus_axis": "-0", "input_l_y_plus_axis": "+1",
                 "input_l_y_minus_axis": "-1", "input_up_axis": "+3"}
        merged = rp.with_stick_as_dpad(lines)
        self.assertEqual(merged["input_up_axis"], "+3")
        self.assertEqual(merged["input_down_axis"], "+1")

    def test_a_saved_wizard_map_gets_it_too(self) -> None:
        controls = {"lx": {"t": "axis", "code": 0, "dir": 1}, "ly": {"t": "axis", "code": 1, "dir": 1}}
        text = rp.profile_text(EIGHTBITDO, controls=controls, stick_as_dpad=True)
        values = parse(text)
        self.assertEqual((values["input_up_axis"], values["input_down_axis"]), ("-1", "+1"))
        self.assertEqual((values["input_left_axis"], values["input_right_axis"]), ("-0", "+0"))

    def test_it_is_off_by_default_and_in_the_written_files_only_when_asked(self) -> None:
        self.assertNotIn("input_up_axis", rp.profile_text(EIGHTBITDO))
        with tempfile.TemporaryDirectory() as folder:
            (path,) = rp.write_profiles(Path(folder), [EIGHTBITDO])
            self.assertNotIn("input_up_axis", path.read_text())
            (path,) = rp.write_profiles(Path(folder), [EIGHTBITDO], stick_as_dpad=True)
            values = parse(path.read_text())
            self.assertEqual(values["input_up_axis"], "-1")
            self.assertEqual(values["input_up_btn"], "h0up")
