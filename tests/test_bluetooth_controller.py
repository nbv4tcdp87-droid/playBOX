"""Pairing a Bluetooth game controller or remote: the scan finds them, and pairing leaves the audio output alone."""
from __future__ import annotations

import unittest

from playbox.bluetooth_audio import (
    BluetoothDevice,
    CommandResult,
    controller_candidates,
    controller_device_info,
    controller_device_name,
    pair_bluetooth_device,
    scan_bluetooth_devices,
)
from tests.test_bluetooth_audio import FakeBluetoothctl

PAD = "55:66:77:88:99:AA"
KEYBOARD = "66:77:88:99:AA:BB"
SPEAKER = "22:33:44:55:66:77"
HID = "UUID: Human Interface Device (00001124-0000-1000-8000-00805f9b34fb)"
INFO = {
    PAD: f"Name: Wireless Controller\nConnected: no\n{HID}\nIcon: input-gaming",
    KEYBOARD: f"Name: Desk Keyboard\nConnected: no\n{HID}\nIcon: input-keyboard",
}


class FakeControllerBluetoothctl(FakeBluetoothctl):
    def __call__(self, args, timeout: float) -> CommandResult:
        args = tuple(args)
        if len(args) == 2 and args[1] in INFO:
            self.calls.append(args)
            if args[0] == "info":
                return CommandResult(0, INFO[args[1]])
            if args[0] == "pair":
                return CommandResult(0, "Pairing successful")
            if args[0] == "trust":
                return CommandResult(0, "trust succeeded")
            if args[0] == "connect":
                return CommandResult(0, "Connection successful")
        return super().__call__(args, timeout)


def scanner(devices):
    return lambda _seconds, _runner: devices


class ControllerRecognitionTest(unittest.TestCase):
    def test_info_with_the_hid_profile_and_a_gaming_icon_is_a_controller(self) -> None:
        self.assertTrue(controller_device_info(INFO[PAD]))
        self.assertTrue(controller_device_info("Icon: input-joystick"))

    def test_keyboards_mice_and_speakers_are_not(self) -> None:
        self.assertFalse(controller_device_info(INFO[KEYBOARD]))
        self.assertFalse(controller_device_info("Name: Speaker\nUUID: Audio Sink"))

    def test_names_that_say_controller_count_even_without_info(self) -> None:
        for name in ("Pro Controller", "8BitDo SN30 Pro", "DUALSHOCK 4 Wireless Controller", "Xbox Wireless Controller", "TV Remote"):
            with self.subTest(name=name):
                self.assertTrue(controller_device_name(name))
        self.assertFalse(controller_device_name("Bose Speaker"))

    def test_candidates_are_picked_from_a_mixed_list(self) -> None:
        runner = FakeControllerBluetoothctl()
        found = controller_candidates([BluetoothDevice(KEYBOARD, "Desk Keyboard"), BluetoothDevice(PAD, "Wireless Controller")], runner)
        self.assertEqual([device.address for device in found], [PAD])


class ControllerScanAndPairTest(unittest.TestCase):
    def test_a_controller_scan_lists_only_controllers_and_is_marked_as_one(self) -> None:
        runner = FakeControllerBluetoothctl()
        result = scan_bluetooth_devices(
            0.1, runner, scanner([BluetoothDevice(SPEAKER, "Kitchen Speaker"), BluetoothDevice(PAD, "Wireless Controller"), BluetoothDevice(KEYBOARD, "Desk Keyboard")]),
            kind="controller",
        )
        self.assertTrue(result.success)
        self.assertEqual(result.kind, "controller")
        self.assertEqual(result.message, "Choose a controller")
        self.assertEqual([device.address for device in result.devices], [PAD])

    def test_an_unrecognised_name_is_still_offered_when_no_controller_is_recognised(self) -> None:
        runner = FakeControllerBluetoothctl()
        result = scan_bluetooth_devices(0.1, runner, scanner([BluetoothDevice(SPEAKER, "Kitchen Speaker")]), kind="controller")
        self.assertTrue(result.success)
        self.assertEqual([device.address for device in result.devices], [SPEAKER])

    def test_nothing_nearby_says_no_controller_found(self) -> None:
        runner = FakeControllerBluetoothctl()
        result = scan_bluetooth_devices(0.1, runner, scanner([]), kind="controller")
        self.assertFalse(result.success)
        self.assertEqual((result.message, result.kind), ("No controller found", "controller"))

    def test_an_audio_scan_is_unchanged_and_marked_as_audio(self) -> None:
        runner = FakeControllerBluetoothctl()
        result = scan_bluetooth_devices(0.1, runner, scanner([BluetoothDevice(SPEAKER, "22:33:44:55:66:77")]))
        self.assertEqual((result.kind, result.message), ("audio", "Choose a device"))

    def test_pairing_a_controller_pairs_trusts_connects_and_is_marked_as_one(self) -> None:
        runner = FakeControllerBluetoothctl()
        result = pair_bluetooth_device(BluetoothDevice(PAD, "Wireless Controller"), runner, kind="controller")
        self.assertTrue(result.success)
        self.assertEqual((result.kind, result.device_name), ("controller", "Wireless Controller"))
        for command in ("pair", "trust", "connect"):
            self.assertIn((command, PAD), runner.calls)

    def test_pairing_defaults_to_audio(self) -> None:
        runner = FakeControllerBluetoothctl()
        self.assertEqual(pair_bluetooth_device(BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Headphones"), runner).kind, "audio")


if __name__ == "__main__":
    unittest.main()
