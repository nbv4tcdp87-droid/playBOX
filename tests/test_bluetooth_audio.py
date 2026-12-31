from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import bluetooth_audio
from playbox.bluetooth_audio import (
    CLASSIC_ROUND_SECONDS,
    DEFAULT_PAIR_SCAN_SECONDS,
    BluetoothDevice,
    CommandResult,
    audio_candidates,
    bluetooth_powered,
    connection_successful,
    connected_bluetooth_audio_device,
    enrich_device_name,
    named_devices,
    pair_bluetooth_audio_device,
    pair_bluetooth_device,
    paired_bluetooth_audio_device,
    parse_bluetooth_devices,
    run_timed_scan,
    scan_bluetooth_devices,
    scan_for_devices,
    set_bluetooth_power,
    unpair_connected_bluetooth_audio_device,
)


class FakeBluetoothctl:
    def __init__(self) -> None:
        self.powered = False
        self.calls: list[tuple[str, ...]] = []
        self.device_outputs: list[str] = ["Device AA:BB:CC:DD:EE:FF Test Headphones"]
        self.removed_devices: set[str] = set()

    def __call__(self, args, _timeout: float) -> CommandResult:
        args = tuple(args)
        self.calls.append(args)
        if args == ("show",):
            return CommandResult(0, f"Powered: {'yes' if self.powered else 'no'}")
        if args == ("power", "on"):
            self.powered = True
            return CommandResult(0, "Changing power on succeeded")
        if args == ("power", "off"):
            self.powered = False
            return CommandResult(0, "Changing power off succeeded")
        if args in {
            ("agent", "on"),
            ("agent", "NoInputNoOutput"),
            ("default-agent",),
            ("pairable", "on"),
            ("scan", "off"),
        }:
            return CommandResult(0, "")
        if args == ("scan", "on"):
            return CommandResult(0, "Discovery started")
        if args == ("devices",):
            if len(self.device_outputs) > 1:
                return CommandResult(0, self.device_outputs.pop(0))
            return CommandResult(0, self.device_outputs[0])
        if args == ("devices", "Connected"):
            return CommandResult(0, "Device AA:BB:CC:DD:EE:FF Test Headphones")
        if args == ("info", "AA:BB:CC:DD:EE:FF"):
            if "AA:BB:CC:DD:EE:FF" in self.removed_devices:
                return CommandResult(1, "Device AA:BB:CC:DD:EE:FF not available")
            return CommandResult(
                0,
                "\n".join(
                    [
                        "Name: Test Headphones",
                        "Connected: yes",
                        "UUID: Audio Sink",
                    ]
                ),
            )
        if args == ("info", "22:33:44:55:66:77"):
            return CommandResult(
                0,
                "\n".join(
                    [
                        "Name: Portable Speaker",
                        "Alias: Kitchen Speaker",
                        "Connected: no",
                        "UUID: Audio Sink",
                    ]
                ),
            )
        if args == ("info", "33:44:55:66:77:88"):
            return CommandResult(
                0,
                "\n".join(
                    [
                        "Name: ProSmart 236142E",
                        "Connected: no",
                        "UUID: Audio Sink",
                    ]
                ),
            )
        if args == ("info", "44:55:66:77:88:99"):
            return CommandResult(
                0,
                "\n".join(
                    [
                        "Name: Bose SoundLink Wireless Mobile speaker",
                        "Connected: no",
                        "UUID: Audio Sink",
                    ]
                ),
            )
        if args == ("pair", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "Pairing successful")
        if args == ("trust", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "trust succeeded")
        if args == ("untrust", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "untrust succeeded")
        if args == ("unblock", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "unblock succeeded")
        if args == ("connect", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "Connection successful")
        if args == ("disconnect", "AA:BB:CC:DD:EE:FF"):
            return CommandResult(0, "Successful disconnected")
        if args == ("remove", "AA:BB:CC:DD:EE:FF"):
            self.removed_devices.add("AA:BB:CC:DD:EE:FF")
            return CommandResult(0, "Device has been removed")
        return CommandResult(1, "unexpected command")


class BluetoothAudioTest(unittest.TestCase):
    def test_parse_bluetooth_devices_reads_scan_and_device_lines(self) -> None:
        devices = parse_bluetooth_devices(
            "\n".join(
                [
                    "[\x1b[0;93mCHG\x1b[0m] Device aa:bb:cc:dd:ee:ff RSSI: -72",
                    "[\x1b[0;92mNEW\x1b[0m] Device aa:bb:cc:dd:ee:ff AA-BB-CC-DD-EE-FF",
                    "[\x1b[0;93mCHG\x1b[0m] Device aa:bb:cc:dd:ee:ff ManufacturerData Key: 0x004c",
                    "[\x1b[0;93mCHG\x1b[0m] Device aa:bb:cc:dd:ee:ff Name: Test Headphones",
                    "Device 11:22:33:44:55:66 Other Device",
                ]
            )
        )

        self.assertEqual(devices[0], BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Headphones"))
        self.assertEqual(devices[1], BluetoothDevice("11:22:33:44:55:66", "Other Device"))

    def test_bluetooth_power_helpers_use_bluetoothctl(self) -> None:
        runner = FakeBluetoothctl()

        self.assertFalse(bluetooth_powered(runner))
        result = set_bluetooth_power(True, runner)

        self.assertTrue(result.success)
        self.assertTrue(result.enabled)
        self.assertTrue(bluetooth_powered(runner))

    def test_audio_candidates_accept_uuid_or_name_matches(self) -> None:
        runner = FakeBluetoothctl()
        devices = [
            BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Headphones"),
            BluetoothDevice("11:22:33:44:55:66", "Keyboard"),
        ]

        candidates = audio_candidates(devices, runner)

        self.assertEqual(candidates, [devices[0]])

    def test_named_devices_filters_address_only_entries(self) -> None:
        devices = named_devices(
            [
                BluetoothDevice("AA:BB:CC:DD:EE:FF", "AA:BB:CC:DD:EE:FF"),
                BluetoothDevice("11:22:33:44:55:66", "11-22-33-44-55-66"),
                BluetoothDevice("22:33:44:55:66:77", "Bose Speaker"),
            ]
        )

        self.assertEqual(devices, [BluetoothDevice("22:33:44:55:66:77", "Bose Speaker")])

    def test_connection_success_requires_connect_not_just_pair(self) -> None:
        self.assertFalse(connection_successful("Pairing successful"))
        self.assertTrue(connection_successful("Connection successful"))
        self.assertTrue(connection_successful("Connected: yes"))

    def test_enrich_device_name_replaces_mac_name_with_alias(self) -> None:
        runner = FakeBluetoothctl()

        device = enrich_device_name(BluetoothDevice("22:33:44:55:66:77", "22:33:44:55:66:77"), runner)

        self.assertEqual(device, BluetoothDevice("22:33:44:55:66:77", "Kitchen Speaker"))

    def test_pair_bluetooth_audio_device_scans_pairs_trusts_and_connects(self) -> None:
        runner = FakeBluetoothctl()

        result = pair_bluetooth_audio_device(
            scan_seconds=0.1,
            runner=runner,
            scanner=lambda _seconds, _runner: [BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Headphones")],
        )

        self.assertTrue(result.success)
        self.assertEqual(result.device_name, "Test Headphones")
        self.assertIn(("pair", "AA:BB:CC:DD:EE:FF"), runner.calls)
        self.assertIn(("trust", "AA:BB:CC:DD:EE:FF"), runner.calls)
        self.assertIn(("connect", "AA:BB:CC:DD:EE:FF"), runner.calls)

    def test_scan_bluetooth_devices_returns_devices_without_pairing(self) -> None:
        runner = FakeBluetoothctl()

        result = scan_bluetooth_devices(
            scan_seconds=0.1,
            runner=runner,
            scanner=lambda _seconds, _runner: [BluetoothDevice("22:33:44:55:66:77", "22:33:44:55:66:77")],
        )

        self.assertTrue(result.success)
        self.assertEqual(result.message, "Choose a device")
        self.assertEqual(result.devices, (BluetoothDevice("22:33:44:55:66:77", "Kitchen Speaker"),))
        self.assertNotIn(("pair", "22:33:44:55:66:77"), runner.calls)

    def test_scan_bluetooth_devices_prefers_audio_devices_when_available(self) -> None:
        runner = FakeBluetoothctl()

        result = scan_bluetooth_devices(
            scan_seconds=0.1,
            runner=runner,
            scanner=lambda _seconds, _runner: [
                BluetoothDevice("11:22:33:44:55:66", "Keyboard"),
                BluetoothDevice("22:33:44:55:66:77", "Bose Speaker"),
            ],
        )

        self.assertTrue(result.success)
        self.assertEqual(result.devices, (BluetoothDevice("22:33:44:55:66:77", "Bose Speaker"),))

    def test_scan_bluetooth_devices_sorts_speaker_names_before_uuid_only_audio_devices(self) -> None:
        runner = FakeBluetoothctl()

        result = scan_bluetooth_devices(
            scan_seconds=0.1,
            runner=runner,
            scanner=lambda _seconds, _runner: [
                BluetoothDevice("33:44:55:66:77:88", "ProSmart 236142E"),
                BluetoothDevice("44:55:66:77:88:99", "Bose SoundLink Wireless Mobile speaker"),
            ],
        )

        self.assertTrue(result.success)
        self.assertEqual(
            result.devices,
            (
                BluetoothDevice("44:55:66:77:88:99", "Bose SoundLink Wireless Mobile speaker"),
                BluetoothDevice("33:44:55:66:77:88", "ProSmart 236142E"),
            ),
        )

    def test_a_search_goes_on_for_a_second_round_because_the_first_to_answer_may_be_a_neighbours(self) -> None:
        runner = FakeBluetoothctl()
        calls = []

        def scanner(seconds, _runner):
            calls.append(seconds)
            if len(calls) == 1:
                return [BluetoothDevice("33:44:55:66:77:88", "ProSmart 236142E")]
            return [BluetoothDevice("44:55:66:77:88:99", "Bose SoundLink Wireless Mobile speaker")]

        result = scan_bluetooth_devices(runner=runner, scanner=scanner)

        self.assertTrue(result.success)
        self.assertEqual(calls, [CLASSIC_ROUND_SECONDS] * 2)
        self.assertEqual(
            result.devices,
            (
                BluetoothDevice("44:55:66:77:88:99", "Bose SoundLink Wireless Mobile speaker"),
                BluetoothDevice("33:44:55:66:77:88", "ProSmart 236142E"),
            ),
        )

    def headphones_search(self, heard_in_round: int) -> tuple:
        """The menu's search with headphones that answer late and a controller that was paired long ago."""
        headphones, pad = "FC:F1:52:00:00:01", "E4:17:D8:00:00:01"

        class Runner(FakeBluetoothctl):
            def __call__(self, args, timeout: float) -> CommandResult:
                if tuple(args) == ("info", headphones):  # no profiles yet, and a name that does not say what it is
                    return CommandResult(0, "Name: MDR-ZX770BN\nClass: 0x00240404\nIcon: audio-headset\nPaired: no\nConnected: no")
                if tuple(args) == ("info", pad):
                    return CommandResult(0, "Name: 8BitDo Ultimate 2C\nIcon: input-gaming\nPaired: yes\nConnected: no")
                return super().__call__(args, timeout)

        rounds = []

        def scan(seconds, _runner, transport):
            rounds.append((transport, seconds))
            found = [BluetoothDevice(pad, "8BitDo Ultimate 2C")]
            return found + ([BluetoothDevice(headphones, "MDR-ZX770BN")] if len(rounds) == heard_in_round else [])

        with patch("playbox.bluetooth_audio.scan_for_devices", scan), patch("builtins.print"):
            result = scan_bluetooth_devices(runner=Runner())
        return result, rounds

    def test_headphones_that_answer_late_are_found_with_full_length_classic_rounds(self) -> None:
        for heard, expected in ((1, 2), (2, 2), (4, 4)):
            with self.subTest(heard_in_round=heard):
                result, rounds = self.headphones_search(heard)
                self.assertEqual([device.name for device in result.devices], ["MDR-ZX770BN"])
                self.assertEqual(rounds, [("bredr", CLASSIC_ROUND_SECONDS)] * expected)
        self.assertGreater(CLASSIC_ROUND_SECONDS, 10.24)  # one whole classic search

    def test_a_search_that_hears_nothing_new_ends_and_does_not_offer_a_paired_controller(self) -> None:
        result, rounds = self.headphones_search(99)
        self.assertEqual((result.success, result.message), (False, "No devices found"))
        self.assertEqual(sum(seconds for _transport, seconds in rounds), DEFAULT_PAIR_SCAN_SECONDS)

    def test_a_controller_search_looks_for_both_kinds(self) -> None:
        rounds = []

        def scan(_seconds, _runner, transport):
            rounds.append(transport)
            return []

        with patch("playbox.bluetooth_audio.scan_for_devices", scan), patch("builtins.print"):
            scan_bluetooth_devices(runner=FakeBluetoothctl(), kind="controller")
        self.assertEqual(rounds[:4], ["le", "bredr", "le", "bredr"])

    def test_a_scan_asks_for_its_kind_of_device_and_can_be_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "bluetoothctl"
            script.write_text('#!/bin/sh\necho "$@" > "$0.args"\necho "[NEW] Device FC:F1:52:00:00:01 MDR-ZX770BN"\n[ "$4" = le ] && exec sleep 30\nexit 0\n')
            script.chmod(0o755)
            with patch.dict(os.environ, {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}):
                output = run_timed_scan(13.0, "bredr")
                self.assertEqual(Path(f"{script}.args").read_text().split(), ["--timeout", "13", "scan", "bredr"])
                self.assertEqual([device.name for device in parse_bluetooth_devices(output)], ["MDR-ZX770BN"])
                stop = threading.Event()
                threading.Timer(0.3, stop.set).start()
                started = time.monotonic()
                run_timed_scan(30.0, "le", stop)
                self.assertLess(time.monotonic() - started, 5)

    def test_pair_bluetooth_device_pairs_selected_device(self) -> None:
        runner = FakeBluetoothctl()

        result = pair_bluetooth_device(BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Speaker"), runner)

        self.assertTrue(result.success)
        self.assertEqual(result.device_name, "Test Speaker")
        self.assertIn(("pair", "AA:BB:CC:DD:EE:FF"), runner.calls)

    def test_pair_bluetooth_device_still_tries_connect_when_pair_fails(self) -> None:
        class ConnectAfterPairFailure(FakeBluetoothctl):
            def __call__(self, args, timeout: float) -> CommandResult:
                if tuple(args) == ("pair", "AA:BB:CC:DD:EE:FF"):
                    self.calls.append(tuple(args))
                    return CommandResult(1, "Failed to pair")
                return super().__call__(args, timeout)

        runner = ConnectAfterPairFailure()

        result = pair_bluetooth_device(BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Speaker"), runner)

        self.assertTrue(result.success)
        self.assertIn(("connect", "AA:BB:CC:DD:EE:FF"), runner.calls)

    def test_pair_bluetooth_device_retries_connect(self) -> None:
        class ConnectOnSecondAttempt(FakeBluetoothctl):
            def __init__(self) -> None:
                super().__init__()
                self.connect_attempts = 0

            def __call__(self, args, timeout: float) -> CommandResult:
                if tuple(args) == ("connect", "AA:BB:CC:DD:EE:FF"):
                    self.calls.append(tuple(args))
                    self.connect_attempts += 1
                    if self.connect_attempts == 1:
                        return CommandResult(1, "Connection failed")
                    return CommandResult(0, "Connection successful")
                return super().__call__(args, timeout)

        runner = ConnectOnSecondAttempt()

        result = pair_bluetooth_device(BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Speaker"), runner)

        self.assertTrue(result.success)
        self.assertEqual(runner.connect_attempts, 2)

    def test_scan_for_devices_keeps_scanning_until_audio_device_is_found(self) -> None:
        runner = FakeBluetoothctl()
        runner.device_outputs = [
            "Device 11:22:33:44:55:66 Keyboard",
            "Device 11:22:33:44:55:66 Keyboard\nDevice AA:BB:CC:DD:EE:FF Test Speaker",
        ]

        with patch(
            "playbox.bluetooth_audio.run_timed_scan",
            return_value="Device AA:BB:CC:DD:EE:FF Test Speaker",
        ):
            devices = scan_for_devices(5, runner)

        self.assertIn(BluetoothDevice("AA:BB:CC:DD:EE:FF", "Test Speaker"), devices)

    def test_connected_bluetooth_audio_device_returns_connected_headphones(self) -> None:
        runner = FakeBluetoothctl()

        device = connected_bluetooth_audio_device(runner)

        self.assertIsNotNone(device)
        self.assertEqual(device.name, "Test Headphones")

    def test_unpair_connected_bluetooth_audio_device_disconnects_without_forgetting_device(self) -> None:
        runner = FakeBluetoothctl()

        result = unpair_connected_bluetooth_audio_device(runner)

        self.assertTrue(result.success)
        self.assertFalse(result.connected)
        self.assertEqual(result.device_name, "Test Headphones")
        self.assertIn(("untrust", "AA:BB:CC:DD:EE:FF"), runner.calls)
        self.assertIn(("unblock", "AA:BB:CC:DD:EE:FF"), runner.calls)
        self.assertIn(("disconnect", "AA:BB:CC:DD:EE:FF"), runner.calls)
        self.assertNotIn(("remove", "AA:BB:CC:DD:EE:FF"), runner.calls)

    def test_paired_bluetooth_audio_device_finds_remembered_audio_device(self) -> None:
        class PairedButDisconnected(FakeBluetoothctl):
            def __call__(self, args, timeout: float) -> CommandResult:
                if tuple(args) == ("devices", "Connected"):
                    self.calls.append(tuple(args))
                    return CommandResult(0, "")
                if tuple(args) == ("info", "AA:BB:CC:DD:EE:FF"):
                    self.calls.append(tuple(args))
                    return CommandResult(
                        0,
                        "\n".join(
                            [
                                "Name: Test Headphones",
                                "Connected: no",
                                "Paired: yes",
                                "Trusted: yes",
                                "UUID: Audio Sink",
                            ]
                        ),
                    )
                return super().__call__(args, timeout)

        runner = PairedButDisconnected()

        device = paired_bluetooth_audio_device(runner)

        self.assertIsNotNone(device)
        self.assertEqual(device.name, "Test Headphones")



class PairingErrorTest(unittest.TestCase):
    ADDRESS = "AA:BB:CC:DD:EE:FF"

    def pair(self, pair_result: CommandResult) -> tuple:
        """Pair with a BlueZ that forgets the device when pairing fails. Returns the message and how often it connected."""
        connects = []

        def runner(args, _timeout) -> CommandResult:
            if args[0] == "pair":
                return pair_result
            connects.extend([1] if args[0] == "connect" else [])
            return CommandResult(1, f"Device {self.ADDRESS} not available")

        with patch("builtins.print"):
            return bluetooth_audio.pair_bluetooth_device(BluetoothDevice(self.ADDRESS, "AirPods"), runner).message, len(connects)

    def test_the_reason_pairing_failed_is_told_not_what_came_after(self) -> None:
        trying = f"Attempting to pair with {self.ADDRESS}\n"
        for code, output, message in (
            (124, "bluetoothctl timed out", "It did not answer"),
            (0, trying, "It did not answer"),  # bluetoothctl's own --timeout ends without an error
            (1, trying + "Failed to pair: org.bluez.Error.ConnectionAttemptFailed", "It did not answer"),
            (1, trying + "Failed to pair: org.bluez.Error.AuthenticationTimeout", "It did not answer"),
            (1, trying + "Failed to pair: org.bluez.Error.AuthenticationFailed", "It refused to pair"),
            (1, f"Device {self.ADDRESS} not available", "It is not nearby any more"),
            (1, trying + "Failed to pair: something new", "Failed to pair: something new"),
        ):
            with self.subTest(output=output):
                self.assertEqual(self.pair(CommandResult(code, output)), (message, 1))


if __name__ == "__main__":
    unittest.main()
