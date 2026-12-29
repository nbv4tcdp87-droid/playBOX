"""The real display loop with a battery that runs low."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from playbox import display_service
from playbox.battery import BatteryReading, BatteryWatcher
from playbox.config import AppConfig
from playbox.epaper import LOW_BATTERY_OFF_FRAME
from playbox.player_control import WebPlayerCommand
from playbox.rotary_ui import TwoLineFrame
from tests.test_loop_performance import LoopCase

LOW_AT = 20.0


class LowBatteryLoopTest(LoopCase):
    run_seconds = 340.0

    def setUp(self) -> None:
        super().setUp()
        self.config = AppConfig(battery_mode="pin")
        self.signal = lambda seconds: seconds >= LOW_AT and seconds % 7 < 3  # comes and goes, as a real one does
        self.off: list[tuple[str, float]] = []
        self.commands: list[WebPlayerCommand] = []
        self.volumes: list[tuple[float, int]] = []
        self.playback.set_volume_state.side_effect = lambda percent, muted: self.volumes.append((self.clock.elapsed(), percent))

        def poweroff(reason):
            self.off.append((reason, self.clock.elapsed()))
            self.shutdown.requested = True

        def commands():
            taken, self.commands = self.commands, []
            return taken

        sensor = MagicMock()
        sensor.read.side_effect = lambda: BatteryReading(pin_asserted=self.signal(self.clock.elapsed()))
        for patcher in (
            patch.object(display_service, "BatteryWatcher", lambda: BatteryWatcher(sensor_factory=lambda _settings: sensor)),
            patch.object(display_service, "request_poweroff", side_effect=poweroff),
            patch.object(display_service, "consume_web_player_commands", side_effect=commands),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, action: str, value: int = 0) -> None:
        self.commands = [WebPlayerCommand(action, value)]

    def play(self, playing: bool = True) -> None:
        self.playback.is_playing = playing

    def test_left_alone_it_turns_itself_off_after_five_minutes(self) -> None:
        self.run_loop()
        self.assertEqual([reason for reason, _at in self.off], ["battery-low"])
        self.assertAlmostEqual(self.off[0][1], LOW_AT + 300, delta=8)  # and 3 s of "Shutting down"
        self.assertIn(LOW_BATTERY_OFF_FRAME, self.display.frames)

    def test_it_also_does_when_the_signal_clears_because_the_player_was_paused(self) -> None:
        self.signal = lambda seconds: LOW_AT <= seconds < LOW_AT + 5
        self.run_loop()
        self.assertEqual([reason for reason, _at in self.off], ["battery-low"])

    def test_while_playing_it_stays_on_and_the_wait_starts_at_the_pause(self) -> None:
        # The reminder comes ten minutes after the first warning, in the middle of the wait, and must not start it again.
        self.clock.run_seconds = 730.0
        self.play()
        self.clock.at(420, lambda: self.play(False))
        self.run_loop()
        self.assertEqual([reason for reason, _at in self.off], ["battery-low"])
        self.assertAlmostEqual(self.off[0][1], 720, delta=8)

    def test_with_a_good_battery_it_stays_on(self) -> None:
        self.signal = lambda _seconds: False
        self.run_loop()
        self.assertEqual(self.off, [])
        self.assertNotIn(30, [percent for _at, percent in self.volumes])

    def test_the_volume_drops_to_30_and_goes_no_higher(self) -> None:
        self.clock.run_seconds = 80.0
        self.play()
        self.clock.at(40, lambda: self.send("volume", 80))
        self.clock.at(60, lambda: self.send("volume", 10))
        self.run_loop()
        self.assertEqual({percent for at, percent in self.volumes if at < LOW_AT}, {50})
        later = [percent for at, percent in self.volumes if at >= LOW_AT + 2]
        self.assertEqual((max(later), later[-1]), (30, 10))
        self.assertIn(TwoLineFrame("Battery low", "Please charge soon"), self.display.frames)

    def test_the_owners_lower_limit_stays(self) -> None:
        self.clock.run_seconds = 60.0
        self.config = AppConfig(battery_mode="pin", max_volume_percent=20)
        self.play()
        self.run_loop()
        self.assertEqual(max(percent for _at, percent in self.volumes), 20)
