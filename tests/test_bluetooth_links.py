"""Headphones that connect or disconnect while the player runs, from the setup page or by being switched on or off."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playbox import display_service
from playbox.bluetooth_audio import BluetoothDevice
from playbox.bluetooth_links import (
    KNOWN_AS_AUDIO_SECONDS,
    LOOK_SECONDS,
    SOUND_WAIT_SECONDS,
    BluetoothLinks,
    BluetoothStatusResult,
    bluealsa_output_ready,
    bluetooth_status,
    read_links,
)
from playbox.rotary_ui import TwoLineFrame
from tests.test_loop_performance import LoopCase

HEADPHONES = BluetoothDevice("FC:F1:52:00:00:01", "MDR-ZX770BN")
LINK = frozenset({"hci0:11"})
PAD_TOO = frozenset({"hci0:11", "hci0:64"})


class LinksTest(unittest.TestCase):
    def test_only_connections_are_read_not_the_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("hci0", "hci0:11"):
                (Path(folder) / name).mkdir()
            self.assertEqual(read_links(folder), LINK)
        self.assertEqual(read_links("/nowhere/at/all"), frozenset())

    def test_it_looks_every_two_seconds_and_reports_changes_only(self) -> None:
        seen = [frozenset()]
        reads = []
        links = BluetoothLinks(read=lambda: reads.append(1) or seen[0])
        self.assertTrue(links.changed(100.0))  # the first look: what is already connected has to be asked
        self.assertFalse(links.changed(100.1))
        self.assertEqual(len(reads), 1)
        self.assertFalse(links.changed(100.0 + LOOK_SECONDS))
        seen[0] = LINK
        self.assertTrue(links.changed(100.0 + 2 * LOOK_SECONDS))
        self.assertEqual(links.current, LINK)
        self.assertFalse(links.changed(100.0 + 3 * LOOK_SECONDS))
        seen[0] = frozenset()
        self.assertTrue(links.changed(100.0 + 4 * LOOK_SECONDS))


class StatusTest(unittest.TestCase):
    def ask(self, links=LINK, powered=True, devices=(HEADPHONES,), ready=(True,)) -> tuple:
        """`devices` and `ready` are the answers one after the other; the last one stays."""
        slept, answers, readies = [], list(devices), list(ready)
        take = lambda items: items.pop(0) if len(items) > 1 else items[0]
        result = bluetooth_status(links, lambda: powered, lambda: take(answers), lambda _address: take(readies), slept.append)
        return result, len(slept)

    def test_headphones_count_once_their_sound_output_is_there(self) -> None:
        self.assertEqual(self.ask(), (BluetoothStatusResult(True, True, "MDR-ZX770BN", LINK), 0))
        result, waited = self.ask(devices=(None, HEADPHONES), ready=(False, False, True))
        self.assertTrue(result.connected)
        self.assertEqual(waited, 3)

    def test_an_output_that_never_comes_leaves_the_sound_on_the_speaker(self) -> None:
        result, waited = self.ask(ready=(False,))
        self.assertEqual((result.enabled, result.connected, waited), (True, False, SOUND_WAIT_SECONDS))

    def test_a_controller_is_given_up_on_soon_and_nothing_connected_at_once(self) -> None:
        self.assertEqual(self.ask(devices=(None,)), (BluetoothStatusResult(True, False, "", LINK), KNOWN_AS_AUDIO_SECONDS))
        self.assertEqual(self.ask(links=frozenset(), devices=(None,)), (BluetoothStatusResult(True, False), 0))
        self.assertEqual(self.ask(powered=False), (BluetoothStatusResult(False, False, "", LINK), 0))

    def test_the_output_is_looked_for_in_what_bluealsa_lists(self) -> None:
        listing = "bluealsa:SRV=org.bluealsa,DEV=FC:F1:52:00:00:01,PROFILE=a2dp\n    MDR-ZX770BN, trusted audio-headset, playback\n"
        with patch("playbox.bluetooth_links.subprocess.run", return_value=SimpleNamespace(stdout=listing)):
            self.assertTrue(bluealsa_output_ready("fc:f1:52:00:00:01"))
            self.assertFalse(bluealsa_output_ready("AA:BB:CC:00:00:01"))
        with patch("playbox.bluetooth_links.subprocess.run", side_effect=FileNotFoundError):
            self.assertTrue(bluealsa_output_ready(HEADPHONES.address))
        with patch("playbox.bluetooth_links.subprocess.run", side_effect=subprocess.TimeoutExpired("x", 5)):
            self.assertFalse(bluealsa_output_ready(HEADPHONES.address))


class PlayerLoopTest(LoopCase):
    """The whole main loop, with the connections changing under it."""

    run_seconds = 60.0

    def setUp(self) -> None:
        super().setUp()
        self.links = frozenset()
        self.audio = False  # whether headphones are among the connections
        self.playback.audio_output_device = ""
        self.playback.lose_bluetooth_output.side_effect = lambda: setattr(self.playback, "audio_output_device", "")
        self.playback.refresh_audio_output.side_effect = lambda: setattr(self.playback, "audio_output_device", "headphones")
        self.asked = []
        self.lead_looks = []

        def worker(results, links=frozenset()) -> None:
            self.asked.append(links)
            results.put(BluetoothStatusResult(True, self.audio, "MDR-ZX770BN" if self.audio else "", links))

        for patcher in (
            patch.object(display_service, "BluetoothLinks", lambda: BluetoothLinks(read=lambda: self.links)),
            patch.object(display_service, "start_bluetooth_status_worker", side_effect=worker),
            patch.object(display_service, "LeadKeeper", lambda: SimpleNamespace(look=self.lead_looks.append)),
            patch.object(display_service, "run_playback_action", side_effect=lambda action, _label: action()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def shown(self) -> list:
        return [(frame.top, frame.bottom) for frame in self.display.frames if isinstance(frame, TwoLineFrame)]

    def at(self, seconds: float, links: frozenset, audio: bool) -> None:
        self.clock.at(seconds, lambda: self.__dict__.update(links=links, audio=audio))

    def test_headphones_get_the_sound_when_they_connect_and_give_it_back_when_they_go(self) -> None:
        self.at(20.0, LINK, True)
        self.at(40.0, frozenset(), False)
        text = self.run_loop()
        self.assertEqual(self.asked, [frozenset(), LINK, frozenset()])
        self.playback.set_bluetooth_output_enabled.assert_called_once_with(True)
        self.playback.refresh_audio_output.assert_called_once_with()
        self.playback.lose_bluetooth_output.assert_called_once_with()
        self.assertIn(("Bluetooth connected", "MDR-ZX770BN"), self.shown())
        self.assertIn(("Bluetooth disconnected", "Sound is on the speaker"), self.shown())
        self.assertIn("Bluetooth sound output connected: MDR-ZX770BN", text)

    def test_a_controller_that_connects_does_not_interrupt_the_sound(self) -> None:
        self.links, self.audio = LINK, True
        self.at(20.0, PAD_TOO, True)
        self.at(40.0, LINK, True)
        self.run_loop()
        self.assertEqual(self.asked, [LINK, PAD_TOO, LINK])
        self.playback.refresh_audio_output.assert_called_once_with()
        self.playback.lose_bluetooth_output.assert_not_called()
        # Headphones that were on before the player started are used, but that is no news.
        self.assertNotIn("Bluetooth connected", [top for top, _bottom in self.shown()])

    def test_who_has_the_timing_is_looked_at_only_while_headphones_play(self) -> None:
        self.playback.is_playing = False
        self.at(20.0, LINK, True)
        self.clock.at(30.0, lambda: setattr(self.playback, "is_playing", True))
        self.at(40.0, frozenset(), False)
        self.clock.at(10.0, lambda: self.assertEqual(self.lead_looks, []))
        start = []
        self.clock.at(30.0, lambda: start.append((len(self.lead_looks), self.clock.now)))
        self.run_loop()
        self.assertEqual(start[0][0], 0)  # connected but paused
        self.assertGreater(len(self.lead_looks), 5)
        self.assertGreaterEqual(min(self.lead_looks), start[0][1])
        self.assertLess(max(self.lead_looks), start[0][1] + 14.0)  # and not after they have gone

    def test_an_answer_about_connections_that_have_changed_since_is_not_used(self) -> None:
        def slow_worker(results, links=frozenset()) -> None:
            self.asked.append(links)
            if links:  # it says "connected", but only after the headphones have gone
                self.clock.at(30.0, lambda: results.put(BluetoothStatusResult(True, True, "MDR-ZX770BN", links)))
            else:
                results.put(BluetoothStatusResult(True, False, "", links))

        self.at(20.0, LINK, True)
        self.at(25.0, frozenset(), False)
        with patch.object(display_service, "start_bluetooth_status_worker", side_effect=slow_worker):
            self.run_loop()
        self.assertEqual(len(self.asked), 3)
        self.playback.set_bluetooth_output_enabled.assert_not_called()


if __name__ == "__main__":
    unittest.main()
