from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from playbox.appliance_io import (
    BATTERY_ICON_WIDTH,
    OFFLINE_ICON_WIDTH,
    STATUS_ICON_GAP,
    StatusIcons,
)
from playbox.epaper import EpaperDisplay
from playbox.battery import (
    BATTERY_MODE_GAUGE,
    BATTERY_MODE_NONE,
    BATTERY_MODE_PIN,
    CRITICAL_HOLD_SECONDS,
    LOW_CLEAR_SECONDS,
    LOW_IDLE_OFF_SECONDS,
    LOW_MAX_VOLUME_PERCENT,
    LOW_REMINDER_SECONDS,
    PIN_CRITICAL_HOLD_SECONDS,
    READ_INTERVAL_SECONDS,
    RETRY_INTERVAL_SECONDS,
    STATUS_FRESH_SECONDS,
    BatteryReading,
    BatterySettings,
    BatteryStatus,
    BatteryWatcher,
    GaugeSensor,
    LowBatteryIdleTimer,
    PinSensor,
    battery_status_path,
    load_battery_status,
    publish_battery_status,
    volume_limit,
)
from playbox.config import (
    AppConfig,
    load_config,
    save_config,
    valid_battery_critical_percent,
    valid_battery_gpio_pin,
    valid_battery_low_percent,
    valid_battery_mode,
)
from playbox.display_service import (
    BATTERY_SHUTDOWN_FRAME,
    SHUTTING_DOWN_FRAME,
    battery_low_frame,
    shutdown_frame,
    status_icons_for,
)


class FakeBus:
    """SMBus stand-in: words come back low byte first, as SMBus delivers them."""

    def __init__(self, registers: dict[int, int]) -> None:
        self.registers = registers
        self.closed = False

    def read_word_data(self, _address: int, register: int) -> int:
        value = self.registers[register]
        return ((value & 0xFF) << 8) | (value >> 8)

    def close(self) -> None:
        self.closed = True


def gauge_registers(volts: float, percent: float) -> dict[int, int]:
    return {0x02: round(volts / 78.125e-6), 0x04: round(percent * 256)}


class ScriptedSensor:
    def __init__(self, readings: list[BatteryReading | Exception]) -> None:
        self.readings = readings
        self.closed = False

    def read(self) -> BatteryReading:
        item = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def gauge(percent: float, volts: float = 3.8) -> BatteryReading:
    return BatteryReading(percent=percent, voltage=volts)


GAUGE_SETTINGS = BatterySettings(mode=BATTERY_MODE_GAUGE)
PIN_SETTINGS = BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=17)


def make_watcher(settings: BatterySettings, sensor) -> tuple[BatteryWatcher, list[BatterySettings]]:
    created: list[BatterySettings] = []

    def factory(received: BatterySettings):
        created.append(received)
        return sensor

    watcher = BatteryWatcher(sensor_factory=factory, wall_clock=lambda: 1000.0)
    watcher.configure(settings)
    return watcher, created


class GaugeSensorTest(unittest.TestCase):
    def test_reads_percent_and_voltage_from_big_endian_registers(self) -> None:
        bus = FakeBus(gauge_registers(3.85, 62.5))
        sensor = GaugeSensor(bus_factory=lambda _number: bus)

        reading = sensor.read()

        self.assertAlmostEqual(reading.percent, 62.5, places=2)
        self.assertAlmostEqual(reading.voltage, 3.85, places=3)

    def test_percent_never_exceeds_one_hundred(self) -> None:
        sensor = GaugeSensor(bus_factory=lambda _number: FakeBus(gauge_registers(4.2, 100.4)))

        self.assertEqual(sensor.read().percent, 100.0)

    def test_an_impossible_voltage_means_the_gauge_is_not_really_there(self) -> None:
        for volts in (0.0, 1.0, 7.0):
            sensor = GaugeSensor(bus_factory=lambda _number, v=volts: FakeBus(gauge_registers(v, 50)))
            with self.assertRaises(ValueError):
                sensor.read()

    def test_close_releases_the_bus(self) -> None:
        bus = FakeBus(gauge_registers(3.8, 50))
        GaugeSensor(bus_factory=lambda _number: bus).close()

        self.assertTrue(bus.closed)


class PinSensorTest(unittest.TestCase):
    def test_active_low_pins_use_the_pull_up(self) -> None:
        created: list[tuple] = []

        def factory(pin, pull_up):
            created.append((pin, pull_up))
            return Mock(is_active=True)

        self.assertTrue(PinSensor(17, active_low=True, device_factory=factory).read().pin_asserted)
        PinSensor(22, active_low=False, device_factory=factory)

        self.assertEqual(created, [(17, True), (22, False)])

    def test_reports_not_asserted_when_the_pin_is_idle(self) -> None:
        sensor = PinSensor(17, device_factory=lambda pin, pull_up: Mock(is_active=False))

        self.assertFalse(sensor.read().pin_asserted)


class BatterySettingsTest(unittest.TestCase):
    def test_pin_mode_needs_one_of_the_free_pins(self) -> None:
        self.assertTrue(BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=17).enabled)
        self.assertFalse(BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=12).enabled)
        self.assertTrue(GAUGE_SETTINGS.enabled)
        self.assertFalse(BatterySettings().enabled)

    def test_thresholds_do_not_change_which_sensor_is_needed(self) -> None:
        a = BatterySettings(mode=BATTERY_MODE_GAUGE, low_percent=15)
        b = BatterySettings(mode=BATTERY_MODE_GAUGE, low_percent=30)
        pin = BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=17)

        self.assertEqual(a.sensor_key, b.sensor_key)
        self.assertNotEqual(a.sensor_key, pin.sensor_key)
        self.assertNotEqual(pin.sensor_key, BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=22).sensor_key)
        self.assertNotEqual(pin.sensor_key, BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=17, gpio_active_low=False).sensor_key)


class BatteryWatcherGaugeTest(unittest.TestCase):
    def test_disabled_watcher_never_touches_a_sensor(self) -> None:
        watcher, created = make_watcher(BatterySettings(), ScriptedSensor([gauge(50)]))

        self.assertEqual(watcher.poll(0.0).status, None)
        self.assertEqual(created, [])

    def test_a_healthy_battery_has_no_warning(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(62.4)]))

        update = watcher.poll(0.0)

        self.assertEqual((update.status.percent, update.status.low, update.status.critical), (62, False, False))
        self.assertFalse(update.announce_low)
        self.assertFalse(update.shutdown)

    def test_reads_are_spaced_out(self) -> None:
        sensor = ScriptedSensor([gauge(60), gauge(50)])
        watcher, _ = make_watcher(GAUGE_SETTINGS, sensor)

        self.assertEqual(watcher.poll(0.0).status.percent, 60)
        self.assertEqual(watcher.poll(READ_INTERVAL_SECONDS - 0.1).status.percent, 60)
        self.assertEqual(watcher.poll(READ_INTERVAL_SECONDS).status.percent, 50)

    def test_low_battery_is_announced_then_reminded(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(14)]))

        first = watcher.poll(0.0)
        quiet = watcher.poll(60.0)
        reminder = watcher.poll(LOW_REMINDER_SECONDS)

        self.assertTrue(first.announce_low)
        self.assertTrue(first.status.low)
        self.assertFalse(quiet.announce_low)
        self.assertTrue(reminder.announce_low)

    def test_recovering_resets_the_warning(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(14), gauge(60), gauge(60), gauge(13)]))

        watcher.poll(0.0)
        self.assertTrue(watcher.poll(10.0).status.low)  # not for good yet
        self.assertFalse(watcher.poll(10.0 + LOW_CLEAR_SECONDS).status.low)
        self.assertTrue(watcher.poll(20.0 + LOW_CLEAR_SECONDS).announce_low)

    def test_empty_battery_shuts_down_only_after_holding(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(4)]))

        started = watcher.poll(0.0)
        early = watcher.poll(CRITICAL_HOLD_SECONDS - READ_INTERVAL_SECONDS)
        held = watcher.poll(CRITICAL_HOLD_SECONDS)
        again = watcher.poll(CRITICAL_HOLD_SECONDS + READ_INTERVAL_SECONDS)

        self.assertFalse(started.shutdown)
        self.assertFalse(early.shutdown)
        self.assertTrue(held.shutdown)
        self.assertTrue(held.status.critical)
        self.assertFalse(again.shutdown)

    def test_one_low_sample_does_not_shut_down(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(3), gauge(40), gauge(40)]))

        watcher.poll(0.0)
        watcher.poll(READ_INTERVAL_SECONDS)
        later = watcher.poll(CRITICAL_HOLD_SECONDS + 10)

        self.assertFalse(later.shutdown)
        self.assertFalse(later.status.critical)

    def test_thresholds_come_from_the_settings(self) -> None:
        settings = BatterySettings(mode=BATTERY_MODE_GAUGE, low_percent=30, critical_percent=10)
        watcher, _ = make_watcher(settings, ScriptedSensor([gauge(25)]))

        update = watcher.poll(0.0)

        self.assertTrue(update.status.low)
        self.assertFalse(watcher.poll(100.0).shutdown)

    def test_failed_read_hides_the_level_and_retries_with_a_new_sensor(self) -> None:
        sensors = [ScriptedSensor([OSError("i2c")]), ScriptedSensor([gauge(55)])]
        created: list[int] = []

        def factory(_settings):
            created.append(1)
            return sensors[len(created) - 1]

        watcher = BatteryWatcher(sensor_factory=factory, wall_clock=lambda: 1000.0)
        watcher.configure(GAUGE_SETTINGS)

        failed = watcher.poll(0.0)
        waiting = watcher.poll(READ_INTERVAL_SECONDS)
        recovered = watcher.poll(RETRY_INTERVAL_SECONDS + 1)

        self.assertIsNone(failed.status)
        self.assertIsNone(waiting.status)
        self.assertEqual(recovered.status.percent, 55)
        self.assertTrue(sensors[0].closed)
        self.assertEqual(len(created), 2)

    def test_sensor_that_cannot_start_is_retried_later(self) -> None:
        attempts: list[float] = []

        def factory(_settings):
            attempts.append(1)
            raise OSError("no such device")

        watcher = BatteryWatcher(sensor_factory=factory)
        watcher.configure(GAUGE_SETTINGS)

        watcher.poll(0.0)
        watcher.poll(READ_INTERVAL_SECONDS)
        watcher.poll(RETRY_INTERVAL_SECONDS + 1)

        self.assertEqual(len(attempts), 2)

    def test_changing_the_sensor_type_starts_fresh(self) -> None:
        first = ScriptedSensor([gauge(4)])
        watcher, _ = make_watcher(GAUGE_SETTINGS, first)
        watcher.poll(0.0)

        watcher.configure(PIN_SETTINGS)

        self.assertTrue(first.closed)
        self.assertIsNone(watcher.status)
        self.assertIsNone(watcher.critical_since)

    def test_changing_only_thresholds_keeps_the_sensor(self) -> None:
        sensor = ScriptedSensor([gauge(50)])
        watcher, created = make_watcher(GAUGE_SETTINGS, sensor)
        watcher.poll(0.0)

        watcher.configure(BatterySettings(mode=BATTERY_MODE_GAUGE, low_percent=40))

        self.assertFalse(sensor.closed)
        self.assertEqual(len(created), 1)


class BatteryRearmTest(unittest.TestCase):
    def test_a_shutdown_that_was_not_carried_out_can_be_decided_again(self) -> None:
        watcher, _ = make_watcher(GAUGE_SETTINGS, ScriptedSensor([gauge(3)]))
        watcher.poll(0.0)
        self.assertTrue(watcher.poll(CRITICAL_HOLD_SECONDS).shutdown)
        self.assertFalse(watcher.poll(CRITICAL_HOLD_SECONDS + READ_INTERVAL_SECONDS).shutdown)

        watcher.rearm()

        later = CRITICAL_HOLD_SECONDS + 2 * READ_INTERVAL_SECONDS
        self.assertFalse(watcher.poll(later).shutdown)  # the hold starts over
        self.assertTrue(watcher.poll(later + CRITICAL_HOLD_SECONDS).shutdown)

    def test_gpio_20_is_not_offered_because_the_audio_controller_owns_it(self) -> None:
        from playbox.battery import FREE_GPIO_PINS

        self.assertNotIn(20, FREE_GPIO_PINS)
        self.assertFalse(BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=20).enabled)

    def test_the_epaper_busy_pin_is_not_offered(self) -> None:
        from playbox.battery import FREE_GPIO_PINS
        from playbox.battery_setup import GPIO_PHYSICAL_PINS
        from playbox.epaper import DEFAULT_BUSY_PIN, DEFAULT_DC_PIN, DEFAULT_RESET_PIN

        for pin in (DEFAULT_BUSY_PIN, DEFAULT_DC_PIN, DEFAULT_RESET_PIN):
            self.assertNotIn(pin, FREE_GPIO_PINS)
        self.assertFalse(BatterySettings(mode=BATTERY_MODE_PIN, gpio_pin=DEFAULT_BUSY_PIN).enabled)
        self.assertEqual(set(GPIO_PHYSICAL_PINS), set(FREE_GPIO_PINS))


class BatteryWatcherPinTest(unittest.TestCase):
    def test_idle_pin_means_all_good_and_no_percent(self) -> None:
        watcher, _ = make_watcher(PIN_SETTINGS, ScriptedSensor([BatteryReading(pin_asserted=False)]))

        update = watcher.poll(0.0)

        self.assertEqual((update.status.percent, update.status.low), (None, False))

    def test_asserted_pin_warns_then_shuts_down_after_holding(self) -> None:
        watcher, _ = make_watcher(PIN_SETTINGS, ScriptedSensor([BatteryReading(pin_asserted=True)]))

        first = watcher.poll(0.0)
        held = watcher.poll(PIN_CRITICAL_HOLD_SECONDS)

        self.assertTrue(first.announce_low)
        self.assertTrue(first.status.low)
        self.assertFalse(first.shutdown)
        self.assertTrue(held.shutdown)

    def test_a_wavering_signal_warns_once_every_ten_minutes_and_stays_low(self) -> None:
        # The first real run down to empty (27 December 2026): the signal came and went, and each time the warning came back.
        readings = [BatteryReading(pin_asserted=second % 7 < 3) for second in range(1300)]
        watcher, _ = make_watcher(PIN_SETTINGS, ScriptedSensor(readings))

        updates = [watcher.poll(float(second)) for second in range(1300)]

        self.assertEqual([second for second, update in enumerate(updates) if update.announce_low], [0, 600, 1200])
        self.assertTrue(all(update.status.low for update in updates))  # so the battery icon does not come and go either
        self.assertFalse(any(update.shutdown for update in updates))

    def test_after_charging_it_is_no_longer_low(self) -> None:
        readings = [BatteryReading(pin_asserted=second < 5) for second in range(700)]
        watcher, _ = make_watcher(PIN_SETTINGS, ScriptedSensor(readings))

        low = [watcher.poll(float(second)).status.low for second in range(700)]

        self.assertEqual(low.index(False), 5 + LOW_CLEAR_SECONDS)
        self.assertFalse(any(low[int(5 + LOW_CLEAR_SECONDS):]))

    def test_a_pin_that_clears_cancels_the_countdown(self) -> None:
        watcher, _ = make_watcher(
            PIN_SETTINGS,
            ScriptedSensor([BatteryReading(pin_asserted=True), BatteryReading(pin_asserted=False)]),
        )

        watcher.poll(0.0)
        watcher.poll(2.0)
        later = watcher.poll(PIN_CRITICAL_HOLD_SECONDS + 5)

        self.assertFalse(later.shutdown)


class LowBatteryModeTest(unittest.TestCase):
    def status(self, low: bool) -> BatteryStatus:
        return BatteryStatus(BATTERY_MODE_PIN, None, None, low, False, 1.0)

    def test_the_volume_limit_is_30_only_while_low_and_never_raises_the_owners(self) -> None:
        self.assertEqual(LOW_MAX_VOLUME_PERCENT, 30)
        self.assertEqual([volume_limit(limit, self.status(True)) for limit in (100, 30, 20)], [30, 30, 20])
        self.assertEqual([volume_limit(100, status) for status in (self.status(False), None)], [100, 100])

    def due(self, timer, seconds, low=True, playing=False, last_input_at=0.0) -> list[int]:
        return [second for second in seconds if timer.poll(low, playing, last_input_at, float(second))]

    def test_five_minutes_without_playing_and_again_if_the_power_off_failed(self) -> None:
        self.assertEqual(LOW_IDLE_OFF_SECONDS, 300)
        self.assertEqual(self.due(LowBatteryIdleTimer(), range(1000, 1700)), [1300, 1600])

    def test_playing_or_using_the_player_starts_the_wait_again(self) -> None:
        timer = LowBatteryIdleTimer()
        self.assertEqual(self.due(timer, range(0, 2000), playing=True), [])
        self.assertEqual(self.due(timer, range(2000, 2200)), [])
        self.assertEqual(self.due(timer, range(2200, 2600), last_input_at=2199.0), [2499])

    def test_a_battery_that_is_fine_never_turns_it_off(self) -> None:
        timer = LowBatteryIdleTimer()
        self.assertEqual(self.due(timer, range(0, 4000), low=False), [])
        self.assertEqual(self.due(timer, range(4000, 4299)), [])
        self.assertEqual(self.due(timer, range(4299, 5000), low=False), [])

    def test_a_paused_player_still_counts_as_low_when_the_signal_clears(self) -> None:
        # Paused, it draws less, the voltage recovers and the signal goes away; the wait must not be called off by that.
        self.assertGreater(LOW_CLEAR_SECONDS, LOW_IDLE_OFF_SECONDS)


class PublishedStatusTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def status(self, updated_at: float = 1000.0) -> BatteryStatus:
        return BatteryStatus(BATTERY_MODE_GAUGE, 62, 3.9, False, False, updated_at)

    def test_round_trip(self) -> None:
        publish_battery_status(self.status())

        self.assertEqual(load_battery_status(now=1005.0), self.status())

    def test_plugged_in_survives_the_file_and_an_older_file_has_none(self) -> None:
        publish_battery_status(BatteryStatus("witty", None, None, False, False, 1000.0, plugged_in=True))
        self.assertTrue(load_battery_status(now=1001.0).plugged_in)
        path = battery_status_path()
        path.write_text(path.read_text(encoding="utf-8").replace(', "plugged_in": true', ""), encoding="utf-8")
        self.assertFalse(load_battery_status(now=1001.0).plugged_in)

    def test_old_status_is_ignored(self) -> None:
        publish_battery_status(self.status())

        self.assertIsNone(load_battery_status(now=1000.0 + STATUS_FRESH_SECONDS + 1))

    def test_publishing_nothing_removes_the_status(self) -> None:
        publish_battery_status(self.status())
        publish_battery_status(None)

        self.assertIsNone(load_battery_status(now=1001.0))

    def test_missing_or_damaged_file_means_no_status(self) -> None:
        self.assertIsNone(load_battery_status(now=1.0))
        publish_battery_status(self.status())
        from playbox.battery import battery_status_path

        battery_status_path().write_text("{broken", encoding="utf-8")
        self.assertIsNone(load_battery_status(now=1001.0))


class BatteryConfigTest(unittest.TestCase):
    def test_validators_fall_back_to_safe_values(self) -> None:
        self.assertEqual(valid_battery_mode("gauge"), "gauge")
        self.assertEqual(valid_battery_mode("bogus"), BATTERY_MODE_NONE)
        self.assertEqual(valid_battery_gpio_pin(22), 22)
        self.assertEqual(valid_battery_gpio_pin(12), 17)
        self.assertEqual(valid_battery_gpio_pin("x"), 17)
        self.assertEqual(valid_battery_low_percent(200), 50)
        self.assertEqual(valid_battery_low_percent(1), 5)
        self.assertEqual(valid_battery_low_percent(None), 15)
        self.assertEqual(valid_battery_critical_percent(30, low_percent=15), 14)
        self.assertEqual(valid_battery_critical_percent(0, low_percent=15), 1)
        self.assertEqual(valid_battery_critical_percent(None, low_percent=15), 5)

    def test_settings_property_normalizes_the_config(self) -> None:
        config = AppConfig(battery_mode="pin", battery_gpio_pin=99, battery_low_percent=20, battery_critical_percent=50)

        settings = config.battery_settings

        self.assertEqual((settings.mode, settings.gpio_pin), ("pin", 17))
        self.assertEqual((settings.low_percent, settings.critical_percent), (20, 19))

    def test_config_round_trips_battery_settings(self) -> None:
        config = AppConfig(
            battery_mode="gauge",
            battery_gpio_pin=22,
            battery_gpio_active_low=False,
            battery_low_percent=25,
            battery_critical_percent=8,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(config)
                loaded = load_config()

        self.assertEqual(
            (loaded.battery_mode, loaded.battery_gpio_pin, loaded.battery_gpio_active_low),
            ("gauge", 22, False),
        )
        self.assertEqual((loaded.battery_low_percent, loaded.battery_critical_percent), (25, 8))

    def test_old_config_without_battery_settings_loads_as_no_battery(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig())
                loaded = load_config()

        self.assertEqual(loaded.battery_settings, BatterySettings())


class BatteryDisplayTest(unittest.TestCase):
    def test_low_battery_frame_names_the_level(self) -> None:
        status = BatteryStatus(BATTERY_MODE_GAUGE, 12, 3.5, True, False, 1.0)

        self.assertEqual(battery_low_frame(status).bottom, "12% - please charge")
        self.assertEqual(battery_low_frame(BatteryStatus(BATTERY_MODE_PIN, None, None, True, False, 1.0)).bottom, "Please charge soon")

    def test_battery_empty_shutdown_has_its_own_message(self) -> None:
        self.assertEqual(shutdown_frame("battery"), BATTERY_SHUTDOWN_FRAME)
        self.assertEqual(shutdown_frame("battery-low").bottom, "The battery is low")
        self.assertEqual(shutdown_frame("knob"), SHUTTING_DOWN_FRAME)
        self.assertEqual(shutdown_frame("web"), SHUTTING_DOWN_FRAME)

    def test_icons_show_a_gauge_level_but_a_pin_only_when_low(self) -> None:
        gauge_status = BatteryStatus(BATTERY_MODE_GAUGE, 80, 4.0, False, False, 1.0)
        pin_ok = BatteryStatus(BATTERY_MODE_PIN, None, None, False, False, 1.0)
        pin_low = BatteryStatus(BATTERY_MODE_PIN, None, None, True, False, 1.0)

        self.assertEqual(status_icons_for(gauge_status), StatusIcons(battery_visible=True, battery_percent=80))
        self.assertFalse(status_icons_for(pin_ok).battery_visible)
        self.assertEqual(status_icons_for(pin_low), StatusIcons(battery_visible=True, battery_percent=None))
        self.assertEqual(status_icons_for(None), StatusIcons())

    def make_display(self, icons: StatusIcons) -> EpaperDisplay:
        display = object.__new__(EpaperDisplay)
        display.draw = Mock()
        display._draw_icons = icons
        return display

    def test_top_right_text_makes_room_for_the_icons(self) -> None:
        none = self.make_display(StatusIcons())
        battery = self.make_display(StatusIcons(battery_visible=True, battery_percent=50))
        both = self.make_display(StatusIcons(battery_visible=True, battery_percent=50, offline=True))
        edge = none.width - none.margin

        self.assertEqual(none.content_right, edge)
        self.assertEqual(battery.content_right, edge - BATTERY_ICON_WIDTH - STATUS_ICON_GAP)
        self.assertEqual(
            both.content_right,
            edge - BATTERY_ICON_WIDTH - STATUS_ICON_GAP - OFFLINE_ICON_WIDTH - STATUS_ICON_GAP,
        )

    def test_battery_fill_follows_the_percent(self) -> None:
        for percent in (100, 50, 0):
            display = self.make_display(StatusIcons())
            display.draw_battery_icon(display.width - display.margin, percent)
            fills = [call for call in display.draw.rectangle.call_args_list if "fill" in call.kwargs and call.args[0][1] == 5]
            if percent == 0:
                self.assertEqual(fills, [], percent)
            else:
                (box,) = [call.args[0] for call in fills]
                self.assertEqual(box[2] - box[0] + 1, round(percent / 100 * 14), percent)

    def test_unknown_percent_draws_only_the_outline(self) -> None:
        display = self.make_display(StatusIcons())

        display.draw_battery_icon(display.width - display.margin, None)

        inner = [call for call in display.draw.rectangle.call_args_list if call.args[0][1] == 5]
        self.assertEqual(inner, [])

    def test_plugged_in_shows_the_battery_with_a_bolt(self) -> None:
        plugged_in = BatteryStatus("witty", None, None, False, False, 1.0, plugged_in=True)
        icons = status_icons_for(plugged_in)
        self.assertEqual((icons.battery_visible, icons.battery_percent, icons.plugged_in), (True, None, True))

        def ink(**options) -> int:
            display = EpaperDisplay.__new__(EpaperDisplay)
            display.draw = Mock()
            display.draw_battery_icon(100, None, **options)
            return display.draw.line.call_count

        self.assertEqual((ink(), ink(plugged_in=True)), (0, 3))

    def test_icons_are_drawn_right_to_left_in_the_corner(self) -> None:
        display = self.make_display(StatusIcons(battery_visible=True, battery_percent=50, offline=True))
        display.draw_battery_icon = Mock()
        display.draw_offline_icon = Mock()
        edge = display.width - display.margin

        display.draw_status_icons()

        display.draw_battery_icon.assert_called_once_with(edge, 50, False)
        display.draw_offline_icon.assert_called_once_with(edge - BATTERY_ICON_WIDTH - STATUS_ICON_GAP)


if __name__ == "__main__":
    unittest.main()
