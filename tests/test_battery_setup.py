from __future__ import annotations

import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playbox.battery import BatteryStatus
from playbox.battery_setup import (
    LOW_BATTERY_RULES,
    battery_config_from_fields,
    battery_real_off_note,
    battery_status_text,
    overview_battery_note,
    render_battery_card,
    save_battery_settings,
)
from playbox.config import AppConfig
from playbox.player_control import WebPlayerStatus
from playbox.setup_server import SetupHandler, render_status_panel
from playbox.wifi import WifiStatus


def form(**overrides: str) -> dict[str, list[str]]:
    values = {
        "battery_mode": "gauge",
        "battery_gpio_pin": "17",
        "battery_gpio_active_low": "1",
        "battery_low_percent": "15",
        "battery_critical_percent": "5",
        **overrides,
    }
    return {key: [value] for key, value in values.items()}


def status(percent: int | None = 62, low: bool = False, critical: bool = False, mode: str = "gauge") -> BatteryStatus:
    return BatteryStatus(mode, percent, 3.87 if percent is not None else None, low, critical, 1.0)


GAUGE_CONFIG = AppConfig(battery_mode="gauge")
PIN_CONFIG = AppConfig(battery_mode="pin", battery_gpio_pin=22)


class BatteryFormTest(unittest.TestCase):
    def test_valid_form_becomes_config_values(self) -> None:
        values = battery_config_from_fields(form(battery_mode="pin", battery_gpio_pin="22", battery_gpio_active_low="0"))

        self.assertEqual(
            values,
            {
                "battery_mode": "pin",
                "battery_gpio_pin": 22,
                "battery_gpio_active_low": False,
                "battery_low_percent": 15,
                "battery_critical_percent": 5,
            },
        )

    def test_bad_input_is_rejected_with_a_reason(self) -> None:
        cases = [
            (form(battery_mode="nuclear"), "sensor type"),
            (form(battery_gpio_pin="12"), "already used"),
            (form(battery_gpio_pin=""), "Choose a pin"),
            (form(battery_low_percent="abc"), "whole numbers"),
            (form(battery_low_percent="2"), "between 5% and 50%"),
            (form(battery_low_percent="80"), "between 5% and 50%"),
            (form(battery_critical_percent="15"), "lower than the warning"),
            (form(battery_critical_percent="0"), "at least 1%"),
        ]
        for fields, reason in cases:
            with self.assertRaisesRegex(ValueError, reason):
                battery_config_from_fields(fields)

    def test_saving_keeps_the_rest_of_the_config(self) -> None:
        config = AppConfig(server_url="https://books.example.com", token="token")
        values = battery_config_from_fields(form())

        with (
            patch("playbox.battery_setup.load_config", return_value=config),
            patch("playbox.battery_setup.save_config") as save_config,
        ):
            updated = save_battery_settings(values)

        self.assertEqual(updated.battery_mode, "gauge")
        self.assertEqual(updated.server_url, "https://books.example.com")
        save_config.assert_called_once_with(updated)


class BatteryTextTest(unittest.TestCase):
    def test_without_a_sensor_it_says_so(self) -> None:
        text, ok = battery_status_text(AppConfig(), None)

        self.assertIn("No battery sensor", text)
        self.assertTrue(ok)
        self.assertEqual(overview_battery_note(AppConfig(), None), ("", True))

    def test_waiting_for_a_reading_needs_attention(self) -> None:
        text, ok = battery_status_text(GAUGE_CONFIG, None)

        self.assertIn("check the wiring", text)
        self.assertFalse(ok)
        self.assertEqual(overview_battery_note(GAUGE_CONFIG, None), ("No reading", False))

    def test_gauge_levels(self) -> None:
        self.assertEqual(battery_status_text(GAUGE_CONFIG, status(62)), ("Battery 62% (3.87 V).", True))
        low_text, low_ok = battery_status_text(GAUGE_CONFIG, status(12, low=True))
        self.assertEqual((low_text, low_ok), (f"Battery low: 12% (3.87 V). Please charge it. {LOW_BATTERY_RULES}", False))
        empty_text, empty_ok = battery_status_text(GAUGE_CONFIG, status(4, low=True, critical=True))
        self.assertEqual((empty_text, empty_ok), ("Battery empty: 4% (3.87 V). The player is shutting down.", False))

    def test_pin_signal(self) -> None:
        ok_text, ok = battery_status_text(PIN_CONFIG, status(None, mode="pin"))
        low_text, low_ok = battery_status_text(PIN_CONFIG, status(None, low=True, mode="pin"))

        self.assertEqual((ok_text, ok), ("Battery OK. The low-battery signal is not active.", True))
        self.assertEqual((low_text, low_ok), (f"Battery low. Please charge it. {LOW_BATTERY_RULES}", False))

    def test_a_power_board_gives_a_rough_level_or_says_it_is_plugged_in(self) -> None:
        config = AppConfig(battery_mode="witty")
        level = status(60, mode="witty")
        self.assertEqual(battery_status_text(config, level), ("Battery about 60% (3.87 V).", True))
        self.assertEqual(overview_battery_note(config, level), ("about 60%", True))
        plugged_in = BatteryStatus("witty", None, None, False, False, 1.0, plugged_in=True)
        self.assertTrue(battery_status_text(config, plugged_in)[0].startswith("Plugged in"))
        self.assertEqual(overview_battery_note(config, plugged_in), ("Plugged in", True))

    def test_with_a_power_board_the_page_does_not_say_real_power_off_is_missing(self) -> None:
        config = AppConfig(battery_mode="witty")
        for configured, good in ((False, True), (True, False)):
            with patch("playbox.battery_setup.read_real_off_status", return_value=SimpleNamespace(configured=configured)):
                text, ok = battery_real_off_note(config)
            self.assertEqual(ok, good)
            self.assertIn("The power board cuts the power", text)

    def test_the_page_says_what_changes_while_the_battery_is_low(self) -> None:
        self.assertEqual(
            LOW_BATTERY_RULES,
            "The volume goes no higher than 30%, and the player turns itself off after 5 minutes without playing.",
        )

    def test_overview_note_is_short(self) -> None:
        self.assertEqual(overview_battery_note(GAUGE_CONFIG, status(62)), ("62%", True))
        self.assertEqual(overview_battery_note(GAUGE_CONFIG, status(12, low=True)), ("12% - low", False))
        self.assertEqual(overview_battery_note(PIN_CONFIG, status(None, low=True, mode="pin")), ("Battery low", False))
        self.assertEqual(overview_battery_note(PIN_CONFIG, status(None, mode="pin")), ("Battery OK", True))


class BatteryCardTest(unittest.TestCase):
    def test_card_shows_the_saved_settings(self) -> None:
        config = AppConfig(
            battery_mode="pin",
            battery_gpio_pin=22,
            battery_gpio_active_low=False,
            battery_low_percent=25,
            battery_critical_percent=8,
        )

        card = render_battery_card(config, "<input type=hidden>", status(None, mode="pin"))

        self.assertIn('<option value="pin" selected>', card)
        self.assertIn('<option value="22" selected>GPIO22 (header pin 15)</option>', card)
        self.assertIn('<option value="0" selected>Pin goes high when the battery is low</option>', card)
        self.assertIn('name="battery_low_percent" type="number" min="5" max="50" step="1" value="25"', card)
        self.assertIn('name="battery_critical_percent" type="number" min="1" max="49" step="1" value="8"', card)
        self.assertIn('action="/settings/battery"', card)
        self.assertNotIn(">GPIO12", card)

    def test_attention_state_is_styled_as_an_error(self) -> None:
        card = render_battery_card(GAUGE_CONFIG, "", status(10, low=True))

        self.assertIn('class="hours-status error"', card)
        self.assertNotIn('class="hours-status error"', render_battery_card(GAUGE_CONFIG, "", status(80)))

    def test_real_off_note_is_optional_and_shown_when_given(self) -> None:
        self.assertNotIn("Real power-off", render_battery_card(GAUGE_CONFIG, "", status(80)))
        card = render_battery_card(GAUGE_CONFIG, "", status(80), real_off_note=("Real power-off is on: GPIO27.", True))
        self.assertIn('<p class="hint">Real power-off is on: GPIO27.</p>', card)
        bad = render_battery_card(GAUGE_CONFIG, "", status(80), real_off_note=("GPIO27 reads <HIGH>.", False))
        self.assertIn('<p class="hint error">GPIO27 reads &lt;HIGH&gt;.</p>', bad)

    def test_the_page_note_asks_the_real_off_module_with_the_low_battery_pin(self) -> None:
        from playbox import battery_setup

        with patch.object(battery_setup, "read_real_off_status") as read:
            read.return_value = SimpleNamespace(problems=(), configured=False, running=False, gpio=None)
            note, ok = battery_setup.battery_real_off_note(PIN_CONFIG)
        read.assert_called_once_with(battery_pin=22)
        self.assertTrue(ok)
        self.assertIn("not set up", note)
        with patch.object(battery_setup, "read_real_off_status") as read:
            read.return_value = SimpleNamespace(problems=(), configured=False, running=False, gpio=None)
            battery_setup.battery_real_off_note(GAUGE_CONFIG)
        read.assert_called_once_with(battery_pin=None)


class BatteryPageTest(unittest.TestCase):
    def test_overview_row_only_appears_with_a_note(self) -> None:
        wifi = WifiStatus(connected=True, ssid="Home WiFi")

        shown = render_status_panel(wifi, (True, "ok"), battery_note="62%", battery_ok=True)
        warned = render_status_panel(wifi, (True, "ok"), battery_note="12% - low", battery_ok=False)
        hidden = render_status_panel(wifi, (True, "ok"))

        self.assertIn('<div class="status-label">Battery</div>', shown)
        self.assertIn('class="status-value ok">62%', shown)
        self.assertIn('class="status-value bad">12% - low', warned)
        self.assertNotIn(">Battery<", hidden)

    def test_battery_post_saves_and_redirects(self) -> None:
        body = b"battery_mode=gauge&battery_gpio_pin=17&battery_gpio_active_low=1&battery_low_percent=20&battery_critical_percent=6"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_battery_settings") as save:
            handler.handle_battery_post()

        values = save.call_args.args[0]
        self.assertEqual((values["battery_mode"], values["battery_low_percent"], values["battery_critical_percent"]), ("gauge", 20, 6))
        handler.redirect_home.assert_called_once_with()

    def test_battery_post_with_bad_levels_shows_the_error(self) -> None:
        body = b"battery_mode=gauge&battery_gpio_pin=17&battery_gpio_active_low=1&battery_low_percent=10&battery_critical_percent=10"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()
        handler.send_page = Mock()

        with patch("playbox.setup_server.save_battery_settings") as save:
            handler.handle_battery_post()

        save.assert_not_called()
        handler.redirect_home.assert_not_called()
        self.assertTrue(handler.send_page.call_args.kwargs["is_error"])

    def full_page(self, battery: BatteryStatus) -> str:
        handler = object.__new__(SetupHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = io.BytesIO()
        handler.server = SimpleNamespace(csrf_token="token")

        with (
            patch("playbox.setup_server.load_config", return_value=GAUGE_CONFIG),
            patch("playbox.setup_server.wifi_status", return_value=WifiStatus(connected=True, ssid="Home WiFi")),
            patch("playbox.setup_server.audiobookshelf_status", return_value=(True, "ok")),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
            patch("playbox.setup_server.load_battery_status", return_value=battery),
        ):
            handler.send_page()

        return handler.wfile.getvalue().decode("utf-8")

    def test_the_volume_slider_stops_at_30_while_the_battery_is_low(self) -> None:
        slider = 'data-volume-slider aria-label="Volume" name="volume" type="range" min="0" max="{}"'
        self.assertIn(slider.format(30), self.full_page(status(12, low=True)))
        self.assertIn(slider.format(100), self.full_page(status(62)))

    def test_full_page_includes_the_battery_card_in_the_system_tab(self) -> None:
        page = self.full_page(status(62))
        system_panel = page[page.index('id="panel-system"') :]
        self.assertIn('id="battery-heading"', system_panel)
        self.assertIn("Battery 62% (3.87 V).", page)
        self.assertIn('<div class="status-label">Battery</div>', page)


if __name__ == "__main__":
    unittest.main()
