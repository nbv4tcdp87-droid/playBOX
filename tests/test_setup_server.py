from __future__ import annotations

import io
import tempfile
from pathlib import Path
import re
import threading
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playbox import __version__, setup_server
from playbox.config import (
    LIBRARY_SORT_AUTHOR,
    LIBRARY_SORT_TITLE,
    SCREEN_SAVER_CLOCK,
    AppConfig,
    PodcastConfig,
)
from playbox.bluetooth_audio import BluetoothDevice
from playbox.player_control import WebPlayerStatus
from playbox.schedule_setup import (
    overview_quiet_note,
    quiet_hours_from_fields,
    render_hours_card,
    save_quiet_hours,
)
from playbox.setup_server import (
    PAGE,
    MAX_POST_BODY_BYTES,
    SYSTEM_ACTION_DELAY_SECONDS,
    WIFI_CHANGE_DELAY_SECONDS,
    audiobookshelf_status,
    bluetooth_status,
    login_and_refresh_player,
    login_username,
    player_status_event_signature,
    player_status_payload,
    player_status_sse,
    render_health_page,
    render_podcasts_card,
    render_player_status_value,
    render_system_card,
    render_settings_card,
    render_status_panel,
    render_wifi_card,
    restore_device_defaults,
    schedule_system_reboot,
    schedule_system_reset,
    schedule_system_shutdown,
    schedule_wifi_forget,
    save_click_setting,
    render_sound_card,
    save_library_sort_setting,
    save_podcast_settings,
    save_screen_saver_setting,
    save_sleep_timer_setting,
    save_spoken_navigation_setting,
    saved_username,
    SetupHandler,
)
from playbox.wifi import SETUP_HOTSPOT_SSID, WifiStatus


class FakeAudiobookshelfClient:
    token = "token"
    refresh_token = "refresh-token"

    def __init__(self, _server_url: str, _token: str) -> None:
        pass

    @classmethod
    def login(cls, _server_url: str, _username: str, _password: str):
        return cls(_server_url, cls.token), {"user": {"username": "playbox"}}

    def choose_library_id(self, _library_id: str = "") -> str:
        return "library-1"

    def get_current_user(self) -> dict:
        return {"user": {"username": "playbox"}}


class SetupServerTest(unittest.TestCase):
    def test_health_page_shows_wifi_and_audiobookshelf_success(self) -> None:
        html = render_health_page(
            WifiStatus(connected=True, ssid="Home WiFi"),
            (True, "Logged in to https://books.example.com as playbox"),
        )

        self.assertNotIn("Setup Server", html)
        self.assertIn("Connected to <strong>Home WiFi</strong>", html)
        self.assertIn("Logged in to <strong>https://books.example.com</strong> as <strong>playbox</strong>", html)
        self.assertIn(f"<strong>v{__version__}</strong>", html)

    def test_health_page_is_branded_playbox(self) -> None:
        html = render_health_page(WifiStatus(connected=True, ssid="Home WiFi"), (True, "ok"))

        self.assertIn("<title>playBOX health</title>", html)
        self.assertIn('src="/assets/playbox-logo.svg"', html)
        self.assertIn('alt="playBOX"', html)
        self.assertIn('href="/assets/playbox-icon.svg"', html)
        self.assertNotIn("Audiobookshelf Player Health", html)

    def test_request_error_page_is_branded_playbox_and_escapes_the_message(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = io.BytesIO()

        handler.send_request_error(413, "Too big <b>&</b>")

        body = handler.wfile.getvalue().decode("utf-8")
        handler.send_response.assert_called_once_with(413)
        self.assertIn("<title>playBOX</title>", body)
        self.assertIn('src="/assets/playbox-logo.svg"', body)
        self.assertIn("Too big &lt;b&gt;&amp;&lt;/b&gt;", body)
        self.assertNotIn("Chapter", body)

    def test_health_page_shows_failures(self) -> None:
        html = render_health_page(
            WifiStatus(connected=False, message="Not connected"),
            (False, "Not configured"),
        )

        self.assertIn("Not connected", html)
        self.assertIn("Not configured", html)

    def test_status_panel_shows_same_status_on_main_page(self) -> None:
        html = render_status_panel(
            WifiStatus(connected=True, ssid="Home WiFi"),
            (True, "Logged in to https://books.example.com as playbox"),
            WebPlayerStatus(title="The Hobbit", current_time=60, duration=300, is_playing=True, volume_percent=45),
            (True, "Connected to Playroom Speaker"),
        )

        self.assertNotIn("Setup Server", html)
        self.assertIn("Connected to <strong>Home WiFi</strong>", html)
        self.assertIn("Logged in to <strong>https://books.example.com</strong> as <strong>playbox</strong>", html)
        self.assertIn("Bluetooth", html)
        self.assertIn("Connected to <strong>Playroom Speaker</strong>", html)
        self.assertNotIn("Software Version", html)
        self.assertIn("Currently Playing", html)
        self.assertIn("The Hobbit", html)
        self.assertIn("data-now-playing-title", html)
        self.assertIn("data-now-playing-meta", html)
        self.assertIn("data-playback-form", html)
        self.assertIn("data-playback-action", html)
        self.assertIn("data-playback-button", html)
        self.assertNotIn("data-live-source", html)
        self.assertIn('name="action" value="pause"', html)
        self.assertNotIn('name="action" value="play"', html)
        self.assertIn('class="volume-icon"', html)
        self.assertIn("&#128266;", html)
        self.assertIn('data-volume-percent>45%</div>', html)
        self.assertIn('data-volume-slider', html)
        self.assertIn('name="volume" type="range"', html)
        self.assertNotIn(">Set</button>", html)

    def test_status_categories_use_full_width_rows(self) -> None:
        self.assertIn("grid-template-columns: 1fr;", PAGE)
        self.assertIn("grid-template-columns: minmax(140px, 180px) minmax(0, 1fr);", PAGE)
        self.assertIn("overflow-wrap: anywhere;", PAGE)

    def test_saved_login_does_not_add_redundant_page_message(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = io.BytesIO()
        config = AppConfig(server_url="https://books.example.com", token="token", username="playbox")

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch(
                "playbox.setup_server.wifi_status",
                return_value=WifiStatus(connected=True, ssid="Home WiFi"),
            ),
            patch(
                "playbox.setup_server.audiobookshelf_status",
                return_value=(True, "Logged in to https://books.example.com as playbox"),
            ),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
        ):
            handler.send_page()

        page = handler.wfile.getvalue().decode("utf-8")
        self.assertNotIn("This player already has an Audiobookshelf login saved.", page)
        self.assertIn("Logged in to <strong>https://books.example.com</strong> as <strong>playbox</strong>", page)

    def test_status_panel_shows_bluetooth_disconnected_by_default(self) -> None:
        html = render_status_panel(
            WifiStatus(connected=True, ssid="Home WiFi"),
            (True, "Logged in to https://books.example.com as playbox"),
        )

        self.assertIn("Bluetooth", html)
        self.assertIn("Not connected", html)

    def test_bluetooth_status_reports_connected_device_name(self) -> None:
        with patch(
            "playbox.setup_server.connected_bluetooth_audio_device",
            return_value=BluetoothDevice("AA:BB:CC:DD:EE:FF", "Playroom Speaker"),
        ):
            self.assertEqual(bluetooth_status(), (True, "Connected to Playroom Speaker"))

    def test_bluetooth_status_reports_not_connected(self) -> None:
        with patch("playbox.setup_server.connected_bluetooth_audio_device", return_value=None):
            self.assertEqual(bluetooth_status(), (False, "Not connected"))

    def test_player_status_value_shows_nothing_playing_without_session(self) -> None:
        html = render_player_status_value(WebPlayerStatus())

        self.assertIn("Nothing playing", html)
        self.assertIn('data-has-session="0"', html)
        self.assertIn('class="playback-form hidden"', html)
        self.assertIn('class="volume-form hidden"', html)
        self.assertIn('action="/player"', html)

    def test_player_status_value_shows_play_button_when_paused(self) -> None:
        html = render_player_status_value(
            WebPlayerStatus(title="The Hobbit", current_time=60, duration=300, is_playing=False, volume_percent=45)
        )

        self.assertIn('name="action" value="play"', html)
        self.assertIn(">Play</button>", html)
        self.assertNotIn('name="action" value="pause"', html)

    def test_player_status_payload_reports_contextual_button_state(self) -> None:
        payload = player_status_payload(
            WebPlayerStatus(title="The Hobbit", current_time=60, duration=300, is_playing=False, volume_percent=45)
        )

        self.assertTrue(payload["hasSession"])
        self.assertEqual(payload["title"], "The Hobbit")
        self.assertEqual(payload["state"], "Paused")
        self.assertEqual(payload["timeInfo"], "1:00 / 5:00")
        self.assertEqual(payload["currentTime"], 60)
        self.assertEqual(payload["duration"], 300)
        self.assertIn("updatedAt", payload)
        self.assertFalse(payload["isPlaying"])
        self.assertEqual(payload["volumePercent"], 45)

    def test_player_status_sse_formats_status_event(self) -> None:
        event = player_status_sse('{"isPlaying":true}')

        self.assertEqual(event, b'data: {"isPlaying":true}\n\n')

    def test_setup_handler_uses_http11_for_sse(self) -> None:
        from playbox.setup_server import SetupHandler

        self.assertEqual(SetupHandler.protocol_version, "HTTP/1.1")
        self.assertEqual(SetupHandler.server_version, f"playBOX/{__version__}")

    def test_player_status_event_signature_ignores_live_time_only(self) -> None:
        paused = player_status_payload(
            WebPlayerStatus(title="The Hobbit", current_time=60, duration=300, is_playing=False, volume_percent=45)
        )
        later = dict(paused)
        later["currentTime"] = 61
        later["updatedAt"] = paused["updatedAt"] + 1
        playing = dict(paused)
        playing["isPlaying"] = True
        playing["state"] = "Playing"

        self.assertEqual(player_status_event_signature(paused), player_status_event_signature(later))
        self.assertNotEqual(player_status_event_signature(paused), player_status_event_signature(playing))

    def test_settings_card_toggles_control_click_sound(self) -> None:
        enabled = render_settings_card(AppConfig(control_click_enabled=True))
        disabled = render_settings_card(AppConfig(control_click_enabled=False))

        self.assertIn("<h2 id=\"settings-heading\">Listening settings</h2>", enabled)
        self.assertIn('class="settings-list"', enabled)
        self.assertIn('class="settings-row"', enabled)
        self.assertIn('class="setting-name">Control knob click sound</div>', enabled)
        self.assertNotIn('class="setting-name">Control knob click sound</div>\n            <div class="setting-state">', enabled)
        self.assertIn('class="toggle-button is-on"', enabled)
        self.assertIn('aria-pressed="true"', enabled)
        self.assertIn("Disable control knob click sound", enabled)
        self.assertIn('name="enabled" value="0"', enabled)
        self.assertIn('class="toggle-button"', disabled)
        self.assertIn('aria-pressed="false"', disabled)
        self.assertIn("Enable control knob click sound", disabled)
        self.assertIn('name="enabled" value="1"', disabled)
        self.assertIn('class="setting-name">Spoken navigation</div>', enabled)
        self.assertIn('action="/settings/spoken-navigation"', enabled)
        self.assertIn("Enable spoken navigation", enabled)
        spoken_enabled = render_settings_card(AppConfig(spoken_navigation_enabled=True))
        self.assertIn("Disable spoken navigation", spoken_enabled)
        self.assertIn('class="setting-name">Library order</div>', enabled)
        self.assertNotIn('class="setting-name">Library order</div>\n            <div class="setting-state">', enabled)
        self.assertIn('action="/settings/library-order"', enabled)
        self.assertIn('<option value="title" selected>Title</option>', enabled)

        author_order = render_settings_card(AppConfig(library_sort_mode=LIBRARY_SORT_AUTHOR))
        self.assertIn('<option value="author" selected>Author (last name)</option>', author_order)
        self.assertIn('class="setting-name">Screen saver</div>', enabled)
        self.assertNotIn('class="setting-name">Screen saver</div>\n            <div class="setting-state">', enabled)
        self.assertIn('action="/settings/screensaver"', enabled)
        self.assertNotIn("Dim level", enabled)
        self.assertNotIn("Book titles", enabled)
        self.assertIn('<option value="playbox" selected>playBOX logo</option>', enabled)

        clock = render_settings_card(AppConfig(screen_saver_mode=SCREEN_SAVER_CLOCK))
        self.assertIn('<option value="clock" selected>Digital clock</option>', clock)

        sleep_disabled = render_settings_card(AppConfig(sleep_timer_enabled=False, sleep_timer_minutes=45))
        self.assertIn('class="setting-name">Sleep timer</div>', sleep_disabled)
        self.assertNotIn('class="setting-name">Sleep timer</div>\n            <div class="setting-state">', sleep_disabled)
        self.assertNotIn('aria-label="Sleep timer minutes"', sleep_disabled)
        self.assertNotIn("minutes of listening", sleep_disabled)

        sleep_enabled = render_settings_card(AppConfig(sleep_timer_enabled=True, sleep_timer_minutes=45))
        self.assertIn('class="setting-name">Sleep timer</div>', sleep_enabled)
        self.assertNotIn('class="setting-name">Sleep timer</div>\n            <div class="setting-state">', sleep_enabled)
        self.assertIn('action="/settings/sleep"', sleep_enabled)
        self.assertIn("Ask after", sleep_enabled)
        self.assertIn('aria-label="Sleep timer minutes"', sleep_enabled)
        self.assertIn('value="45"', sleep_enabled)
        self.assertIn("minutes of listening", sleep_enabled)
        self.assertNotIn('class="setting-name">Listening time</div>', sleep_enabled)

    def test_save_click_setting_preserves_login_config(self) -> None:
        podcasts = [PodcastConfig(url="https://podcasts.apple.com/us/podcast/example/id123", title="Example")]
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            library_id="library-1",
            username="playbox",
            control_click_enabled=True,
            screen_saver_mode=SCREEN_SAVER_CLOCK,
            podcasts=podcasts,
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.save_config") as save_config,
        ):
            updated = save_click_setting(False)

        self.assertEqual(updated.server_url, config.server_url)
        self.assertEqual(updated.token, config.token)
        self.assertEqual(updated.library_id, config.library_id)
        self.assertEqual(updated.username, config.username)
        self.assertFalse(updated.control_click_enabled)
        self.assertEqual(updated.screen_saver_mode, SCREEN_SAVER_CLOCK)
        self.assertEqual(updated.podcasts, podcasts)
        save_config.assert_called_once_with(updated)

    def test_save_spoken_navigation_setting_preserves_other_config(self) -> None:
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            username="playbox",
            control_click_enabled=False,
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.save_config") as save_config,
        ):
            updated = save_spoken_navigation_setting(True)

        self.assertTrue(updated.spoken_navigation_enabled)
        self.assertFalse(updated.control_click_enabled)
        self.assertEqual(updated.server_url, config.server_url)
        save_config.assert_called_once_with(updated)

    def test_save_library_sort_setting_preserves_config_and_resorts_player(self) -> None:
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            username="playbox",
            library_sort_mode=LIBRARY_SORT_TITLE,
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.save_config") as save_config,
            patch("playbox.setup_server.queue_web_player_command") as queue_command,
        ):
            updated = save_library_sort_setting(LIBRARY_SORT_AUTHOR)

        self.assertEqual(updated.library_sort_mode, LIBRARY_SORT_AUTHOR)
        self.assertEqual(updated.server_url, config.server_url)
        self.assertEqual(updated.token, config.token)
        save_config.assert_called_once_with(updated)
        queue_command.assert_called_once_with("resort_library")

    def test_save_screen_saver_setting_preserves_login_config(self) -> None:
        podcasts = [PodcastConfig(url="https://podcasts.apple.com/us/podcast/example/id123", title="Example")]
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            library_id="library-1",
            username="playbox",
            control_click_enabled=False,
            podcasts=podcasts,
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.save_config") as save_config,
        ):
            updated = save_screen_saver_setting(SCREEN_SAVER_CLOCK)

        self.assertEqual(updated.server_url, config.server_url)
        self.assertEqual(updated.token, config.token)
        self.assertEqual(updated.library_id, config.library_id)
        self.assertEqual(updated.username, config.username)
        self.assertFalse(updated.control_click_enabled)
        self.assertEqual(updated.screen_saver_mode, SCREEN_SAVER_CLOCK)
        self.assertEqual(updated.podcasts, podcasts)
        save_config.assert_called_once_with(updated)

    def test_save_sleep_timer_setting_preserves_other_config(self) -> None:
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            username="playbox",
            screen_saver_mode=SCREEN_SAVER_CLOCK,
            sleep_timer_enabled=False,
            sleep_timer_minutes=30,
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.save_config") as save_config,
        ):
            enabled = save_sleep_timer_setting(enabled=True)
            updated = save_sleep_timer_setting(minutes=45)

        self.assertTrue(enabled.sleep_timer_enabled)
        self.assertEqual(enabled.sleep_timer_minutes, 30)
        self.assertFalse(updated.sleep_timer_enabled)
        self.assertEqual(updated.sleep_timer_minutes, 45)
        self.assertEqual(updated.server_url, config.server_url)
        self.assertEqual(updated.screen_saver_mode, SCREEN_SAVER_CLOCK)
        self.assertEqual(save_config.call_count, 2)

    def test_podcasts_card_shows_saved_podcasts_and_apple_instruction(self) -> None:
        html = render_podcasts_card(
            AppConfig(
                podcasts=[
                    PodcastConfig(
                        url="https://podcasts.apple.com/us/podcast/yoto-daily/id1635154611",
                        title="Yoto Daily",
                        author="Yoto",
                    )
                ]
            )
        )

        self.assertIn("<h2 id=\"podcasts-heading\">Podcasts</h2>", html)
        self.assertIn("Paste the show link from podcasts.apple.com", html)
        self.assertIn('action="/podcasts"', html)
        self.assertIn('name="podcast_url"', html)
        self.assertIn("Yoto Daily by Yoto", html)
        self.assertIn("Add row", html)
        self.assertIn("Save Podcasts", html)

    def test_save_podcast_settings_resolves_urls_preserves_login_and_refreshes_library(self) -> None:
        config = AppConfig(
            server_url="https://books.example.com",
            token="token",
            library_id="library-1",
            username="playbox",
            podcasts=[],
        )
        resolved = PodcastConfig(
            url="https://podcasts.apple.com/us/podcast/example/id123",
            title="Example",
            author="Parent",
            feed_url="https://feeds.example.com/example.xml",
            book_id="podcast:apple:123",
        )

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.resolve_podcast_config", return_value=resolved) as resolve_podcast,
            patch("playbox.setup_server.save_config") as save_config,
            patch("playbox.setup_server.queue_web_player_command") as queue_command,
        ):
            updated = save_podcast_settings(
                [
                    "",
                    "https://podcasts.apple.com/us/podcast/example/id123",
                    "https://podcasts.apple.com/us/podcast/example/id123",
                ]
            )

        resolve_podcast.assert_called_once_with("https://podcasts.apple.com/us/podcast/example/id123")
        self.assertEqual(updated.server_url, config.server_url)
        self.assertEqual(updated.username, config.username)
        self.assertEqual(updated.podcasts, [resolved])
        save_config.assert_called_once_with(updated)
        queue_command.assert_called_once_with("refresh_library")

    def test_click_setting_post_redirects_home_after_save(self) -> None:
        body = b"enabled=0"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_click_setting") as save_setting:
            handler.handle_click_setting_post()

        save_setting.assert_called_once_with(False)
        handler.redirect_home.assert_called_once_with()

    def max_volume_post(self, value: str):
        body = f"max_volume_percent={value}".encode()
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()
        handler.send_page = Mock()
        with patch("playbox.setup_server.save_max_volume_setting") as save_setting:
            handler.handle_max_volume_setting_post()
        return handler, save_setting

    def test_max_volume_post_saves_a_listed_volume(self) -> None:
        handler, save_setting = self.max_volume_post("60")

        save_setting.assert_called_once_with(60)
        handler.redirect_home.assert_called_once_with()

    def test_max_volume_post_refuses_anything_else(self) -> None:
        for value in ("63", "0", "200", "loud"):
            handler, save_setting = self.max_volume_post(value)

            save_setting.assert_not_called()
            self.assertTrue(handler.send_page.call_args.kwargs["is_error"], value)

    def test_the_sound_card_shows_the_chosen_limit(self) -> None:
        card = render_sound_card(AppConfig(max_volume_percent=60), "secret")

        self.assertIn('action="/settings/max-volume"', card)
        self.assertIn('<option value="60" selected>60%</option>', card)
        self.assertIn('<option value="100">No limit</option>', card)
        self.assertIn("secret", card)

    def test_the_volume_slider_stops_at_the_limit(self) -> None:
        status = WebPlayerStatus(volume_percent=90)

        panel = render_status_panel(WifiStatus(True, "Home", "1.2.3.4"), (True, "ok"), status, max_volume=60)

        self.assertIn('min="0" max="60" value="60"', panel)

    def test_spoken_navigation_setting_post_redirects_home_after_save(self) -> None:
        body = b"enabled=1"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_spoken_navigation_setting") as save_setting:
            handler.handle_spoken_navigation_setting_post()

        save_setting.assert_called_once_with(True)
        handler.redirect_home.assert_called_once_with()

    def test_library_sort_setting_post_redirects_home_after_save(self) -> None:
        body = b"library_sort_mode=author"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_library_sort_setting") as save_setting:
            handler.handle_library_sort_setting_post()

        save_setting.assert_called_once_with(LIBRARY_SORT_AUTHOR)
        handler.redirect_home.assert_called_once_with()

    def test_screen_saver_setting_post_redirects_home_after_save(self) -> None:
        body = b"screen_saver_mode=clock"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_screen_saver_setting") as save_setting:
            handler.handle_screen_saver_setting_post()

        save_setting.assert_called_once_with(SCREEN_SAVER_CLOCK)
        handler.redirect_home.assert_called_once_with()

    def test_sleep_timer_toggle_post_redirects_home_after_save(self) -> None:
        body = b"enabled=1"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_sleep_timer_setting") as save_setting:
            handler.handle_sleep_setting_post()

        save_setting.assert_called_once_with(enabled=True)
        handler.redirect_home.assert_called_once_with()

    def test_sleep_timer_minutes_post_redirects_home_after_save(self) -> None:
        body = b"minutes=45"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_sleep_timer_setting") as save_setting:
            handler.handle_sleep_setting_post()

        save_setting.assert_called_once_with(minutes=45)
        handler.redirect_home.assert_called_once_with()

    def test_podcasts_post_redirects_home_after_save(self) -> None:
        body = b"podcast_url=https%3A%2F%2Fpodcasts.apple.com%2Fus%2Fpodcast%2Fexample%2Fid123"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_podcast_settings") as save_podcasts:
            handler.handle_podcasts_post()

        save_podcasts.assert_called_once_with(["https://podcasts.apple.com/us/podcast/example/id123"])
        handler.redirect_home.assert_called_once_with()

    def test_system_reboot_post_responds_before_scheduling_reboot(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_page = Mock()

        with patch("playbox.setup_server.schedule_system_reboot") as schedule_reboot:
            handler.handle_system_reboot_post()

        handler.send_page.assert_called_once()
        schedule_reboot.assert_called_once_with()

    def test_system_reset_post_restores_defaults_and_schedules_setup_mode(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_page = Mock()

        with (
            patch("playbox.setup_server.restore_device_defaults") as restore_defaults,
            patch("playbox.setup_server.schedule_system_reset") as schedule_reset,
        ):
            handler.handle_system_reset_post()

        restore_defaults.assert_called_once_with()
        handler.send_page.assert_called_once()
        schedule_reset.assert_called_once_with()

    def test_redirect_home_sends_empty_303_response(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()

        handler.redirect_home()

        handler.send_response.assert_called_once_with(303)
        handler.send_header.assert_any_call("Location", "/")
        handler.send_header.assert_any_call("Content-Length", "0")
        handler.end_headers.assert_called_once_with()

    def test_audiobookshelf_form_does_not_show_library_id(self) -> None:
        self.assertNotIn("Library ID", PAGE)
        self.assertNotIn("library_id", PAGE)

    def test_admin_page_groups_controls_into_accessible_tabs(self) -> None:
        self.assertIn("<title>playBOX</title>", PAGE)
        self.assertIn('<h1><img class="app-logo" src="/assets/playbox-logo.svg"', PAGE)
        self.assertIn('alt="playBOX"', PAGE)
        self.assertIn('class="app-brand"', PAGE)
        self.assertIn('<link rel="icon" type="image/svg+xml" href="/assets/playbox-icon.svg">', PAGE)
        self.assertNotIn("chapter-logo", PAGE)
        self.assertNotIn("Administration", PAGE)
        self.assertIn('role="tablist"', PAGE)
        for tab_name in ("overview", "parental", "cards", "media", "bluetooth", "system"):
            self.assertIn(f'data-tab-target="{tab_name}"', PAGE)
            self.assertIn(f'data-tab-panel="{tab_name}"', PAGE)
        # Setup is gone (its Wi-Fi card is on System and its Audiobookshelf login is under Manage media),
        # and Offline and Games & video became Manage media.
        # The listening settings are in the Audiobooks part of Manage media, so they have no tab of their own.
        # Hours became Parental controls and Podcasts is a part of Manage media.
        for removed in ("connections", "offline", "games", "settings", "hours", "podcasts"):
            self.assertNotIn(f'data-tab-target="{removed}"', PAGE)
        self.assertIn('data-tab-target="media">Manage media</button>', PAGE)
        self.assertIn('data-tab-target="bluetooth">Bluetooth</button>', PAGE)
        self.assertIn('data-tab-target="system">System</button>', PAGE)
        self.assertNotIn('data-tab-target="reset"', PAGE)
        self.assertIn('aria-selected="true"', PAGE)
        self.assertIn('window.localStorage.setItem(tabStorageKey, tabName)', PAGE)
        self.assertIn('window.localStorage.getItem(tabStorageKey)', PAGE)
        self.assertIn('event.key === "ArrowRight"', PAGE)
        self.assertIn('event.key === "ArrowLeft"', PAGE)

    def test_rendered_admin_page_protects_every_post_form_with_csrf_token(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.server = SimpleNamespace(csrf_token="test-csrf-token")
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = io.BytesIO()

        with (
            patch("playbox.setup_server.load_config", return_value=AppConfig()),
            patch(
                "playbox.setup_server.wifi_status",
                return_value=WifiStatus(connected=True, ssid="Home WiFi"),
            ),
            patch("playbox.setup_server.audiobookshelf_status", return_value=(False, "Not configured")),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
        ):
            handler.send_page()

        page = handler.wfile.getvalue().decode("utf-8")
        forms = re.findall(r'<form\b[^>]*method="post"[^>]*>(.*?)</form>', page, flags=re.DOTALL)
        self.assertGreater(len(forms), 0)
        for form in forms:
            self.assertIn('name="csrf_token" value="test-csrf-token"', form)
        self.assertIn('meta name="playbox-csrf-token" content="test-csrf-token"', page)
        self.assertIn('fields["csrf_token"] = csrfToken', page)

    def test_post_dispatch_accepts_valid_csrf_token(self) -> None:
        body = b"csrf_token=test-csrf-token"
        handler = object.__new__(SetupHandler)
        handler.path = "/system/reset"
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.server = SimpleNamespace(csrf_token="test-csrf-token")
        handler.handle_system_reset_post = Mock()
        handler.send_csrf_error = Mock()

        handler.do_POST()

        handler.handle_system_reset_post.assert_called_once_with()
        handler.send_csrf_error.assert_not_called()

    def test_post_dispatch_rejects_missing_or_invalid_csrf_token(self) -> None:
        for body in (b"", b"csrf_token=wrong-token"):
            with self.subTest(body=body):
                handler = object.__new__(SetupHandler)
                handler.path = "/system/reset"
                handler.headers = {"Content-Length": str(len(body))}
                handler.rfile = io.BytesIO(body)
                handler.server = SimpleNamespace(csrf_token="test-csrf-token")
                handler.handle_system_reset_post = Mock()
                handler.send_csrf_error = Mock()

                handler.do_POST()

                handler.handle_system_reset_post.assert_not_called()
                handler.send_csrf_error.assert_called_once_with()

    def test_post_body_size_is_limited_before_reading(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(MAX_POST_BODY_BYTES + 1)}
        handler.rfile = io.BytesIO()
        handler.send_request_error = Mock()

        self.assertIsNone(handler.post_fields())

        handler.send_request_error.assert_called_once_with(413, "Request is too large.")

    def test_system_card_shows_version_and_uses_in_page_confirmations(self) -> None:
        html = render_system_card()

        self.assertIn('<h2 id="system-heading">System</h2>', html)
        self.assertIn("Software Version", html)
        self.assertIn(f'<strong class="system-version-number">v{__version__}</strong>', html)
        # This fork has no in-app updater: nothing about checking for or installing updates remains.
        self.assertNotIn("data-system-update", html)
        self.assertNotIn('data-confirm-trigger="update"', html)
        self.assertNotIn("/system/update", html)
        self.assertNotIn("Install Update", html)
        self.assertIn("Restore Device to Default Settings", html)
        self.assertIn('data-confirm-trigger="reboot"', html)
        self.assertIn('data-confirm-panel="reboot" hidden', html)
        self.assertIn("Are you sure you want to reboot?", html)
        self.assertIn('action="/system/reboot"', html)
        self.assertIn('data-confirm-trigger="restore"', html)
        self.assertIn('data-confirm-panel="restore" hidden', html)
        self.assertIn("Are you sure you want to restore the device to default settings?", html)
        self.assertIn('action="/system/reset"', html)
        self.assertNotIn("window.confirm", PAGE)
        for leftover in ("/system/update", "SystemUpdate", "softwareUpdate", "Finishing update", "Checking for updates"):
            self.assertNotIn(leftover, PAGE)
        self.assertNotIn("This player is running the latest stable version of Chapter.", PAGE)

    def test_logo_assets_are_served_as_cached_svg(self) -> None:
        for path in ("/assets/playbox-logo.svg", "/assets/playbox-icon.svg"):
            with self.subTest(path=path):
                handler = object.__new__(SetupHandler)
                handler.send_response = Mock()
                handler.send_header = Mock()
                handler.end_headers = Mock()
                handler.wfile = io.BytesIO()

                handler.send_page_asset(path)

                body = handler.wfile.getvalue()
                self.assertTrue(body.startswith(b"<svg"))
                handler.send_response.assert_called_once_with(200)
                handler.send_header.assert_any_call("Content-Type", "image/svg+xml")
                handler.send_header.assert_any_call("Cache-Control", "public, max-age=86400")
                handler.send_header.assert_any_call("Content-Length", str(len(body)))
                handler.end_headers.assert_called_once_with()

    def test_only_the_listed_pictures_are_served(self) -> None:
        self.assertEqual(sorted(setup_server.PAGE_ASSETS), ["/assets/playbox-icon.svg", "/assets/playbox-logo.svg"])
        for file_name, _type in setup_server.PAGE_ASSETS.values():
            self.assertTrue((setup_server.ASSET_DIR / file_name).is_file(), file_name)

    def test_admin_page_uses_sse_with_polling_fallback(self) -> None:
        self.assertIn('new EventSource("/player/events")', PAGE)
        self.assertIn("source.onmessage", PAGE)
        self.assertNotIn('addEventListener("status"', PAGE)
        self.assertNotIn("Live updates:", PAGE)
        self.assertNotIn("http-equiv=\"refresh\"", PAGE)
        self.assertNotIn("window.setInterval(refreshPlayerStatus, 5000)", PAGE)
        self.assertIn("fallbackPollTimer = window.setInterval(refreshPlayerStatus, 1000)", PAGE)
        self.assertIn("pendingPlaybackAction", PAGE)
        self.assertIn("setPendingPlayback", PAGE)
        self.assertNotIn("applyOptimisticPlayback", PAGE)

    def test_wifi_card_shows_forget_button_when_connected_to_home_wifi(self) -> None:
        html = render_wifi_card(WifiStatus(connected=True, ssid="Home WiFi"))

        self.assertIn("Connected to <strong>Home WiFi</strong>", html)
        self.assertIn("open Wi-Fi network", html)
        self.assertIn("Forget this WiFi network", html)
        self.assertNotIn("password", html.lower())
        self.assertNotIn('action="/wifi"', html)

    def test_wifi_card_shows_setup_form_when_on_setup_hotspot(self) -> None:
        html = render_wifi_card(WifiStatus(connected=True, ssid=SETUP_HOTSPOT_SSID))

        self.assertIn("open Wi-Fi network", html)
        self.assertIn("Connect to Wi-Fi", html)
        self.assertIn('action="/wifi"', html)
        self.assertNotIn("Forget this WiFi network", html)

    def test_wifi_forget_is_scheduled_after_five_second_response_window(self) -> None:
        timers = []

        class FakeTimer:
            def __init__(self, delay: float, callback) -> None:
                self.delay = delay
                self.callback = callback
                self.daemon = False
                self.started = False
                timers.append(self)

            def start(self) -> None:
                self.started = True

        with patch("playbox.setup_server.threading.Timer", FakeTimer):
            schedule_wifi_forget()

        self.assertEqual(len(timers), 1)
        self.assertEqual(timers[0].delay, WIFI_CHANGE_DELAY_SECONDS)
        self.assertTrue(timers[0].daemon)
        self.assertTrue(timers[0].started)

    def test_system_reboot_is_scheduled_after_response_window(self) -> None:
        timers = []
        commands = []

        class FakeTimer:
            def __init__(self, delay: float, callback) -> None:
                self.delay = delay
                self.callback = callback
                self.daemon = False
                timers.append(self)

            def start(self) -> None:
                pass

        with patch("playbox.setup_server.threading.Timer", FakeTimer):
            schedule_system_reboot(runner=lambda command: commands.append(command))

        self.assertEqual(timers[0].delay, SYSTEM_ACTION_DELAY_SECONDS)
        self.assertTrue(timers[0].daemon)
        timers[0].callback()
        self.assertEqual(commands, [["systemctl", "reboot"]])

    def test_system_reset_is_scheduled_after_response_window(self) -> None:
        timers = []

        class FakeTimer:
            def __init__(self, delay: float, callback) -> None:
                self.delay = delay
                self.callback = callback
                self.daemon = False
                timers.append(self)

            def start(self) -> None:
                pass

        with (
            patch("playbox.setup_server.threading.Timer", FakeTimer),
            patch(
                "playbox.setup_server.forget_all_wifi_connections_and_start_hotspot"
            ) as forget_wifi,
        ):
            schedule_system_reset()
            timers[0].callback()

        self.assertEqual(timers[0].delay, WIFI_CHANGE_DELAY_SECONDS)
        self.assertTrue(timers[0].daemon)
        forget_wifi.assert_called_once_with()

    def test_restore_device_defaults_clears_player_data_and_refreshes_library(self) -> None:
        with (
            patch("playbox.setup_server.save_config") as save_config,
            patch("playbox.setup_server.clear_cached_books") as clear_cache,
            patch("playbox.setup_server.clear_last_playback") as clear_playback,
            patch("playbox.setup_server.queue_web_player_command") as queue_command,
        ):
            config = restore_device_defaults()

        self.assertFalse(config.is_ready)
        self.assertTrue(config.control_click_enabled)
        self.assertFalse(config.sleep_timer_enabled)
        save_config.assert_called_once_with(config)
        clear_cache.assert_called_once_with()
        clear_playback.assert_called_once_with()
        queue_command.assert_called_once_with("refresh_library")

    def test_login_username_prefers_server_response(self) -> None:
        self.assertEqual(login_username({"user": {"username": "playbox"}}, "fallback"), "playbox")
        self.assertEqual(login_username({"user": {}}, "fallback"), "fallback")

    def test_login_and_refresh_player_saves_new_user_library_and_queues_refresh(self) -> None:
        with (
            patch(
                "playbox.setup_server.load_config",
                return_value=AppConfig(control_click_enabled=False, screen_saver_mode=SCREEN_SAVER_CLOCK),
            ),
            patch("playbox.setup_server.AudiobookshelfClient", FakeAudiobookshelfClient),
            patch("playbox.setup_server.save_config") as save_config,
            patch("playbox.setup_server.queue_web_player_command") as queue_command,
        ):
            config = login_and_refresh_player("https://books.example.com", "playbox", "password")

        self.assertEqual(config.server_url, "https://books.example.com")
        self.assertEqual(config.refresh_token, "refresh-token")
        self.assertEqual(config.library_id, "library-1")
        self.assertEqual(config.username, "playbox")
        self.assertFalse(config.control_click_enabled)
        self.assertEqual(config.screen_saver_mode, SCREEN_SAVER_CLOCK)
        save_config.assert_called_once_with(config)
        self.assertEqual(
            [call.args for call in queue_command.call_args_list],
            [("pause",), ("refresh_library",)],
        )

    def test_saved_username_treats_unknown_user_as_missing(self) -> None:
        self.assertEqual(saved_username("unknown user"), "")
        self.assertEqual(saved_username(" playbox "), "playbox")

    def test_audiobookshelf_status_recovers_missing_username(self) -> None:
        config = AppConfig(server_url="https://books.example.com", token="token", library_id="library-1")

        with (
            patch("playbox.setup_server.load_config", return_value=config),
            patch("playbox.setup_server.AudiobookshelfClient", FakeAudiobookshelfClient),
            patch("playbox.setup_server.save_config") as save_config,
        ):
            ok, message = audiobookshelf_status()

        self.assertTrue(ok)
        self.assertEqual(message, "Logged in to https://books.example.com as playbox")
        saved = save_config.call_args.args[0]
        self.assertEqual(saved.username, "playbox")


class HoursSetupTest(unittest.TestCase):
    SCHOOL_NIGHT_FIELDS = {
        "schedule_enabled": ["1"],
        **{f"{day}_enabled": ["1"] for day in ("sun", "mon", "tue", "wed", "thu")},
        **{f"{day}_start": ["20:00"] for day in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")},
        **{f"{day}_end": ["05:00"] for day in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")},
    }

    def test_form_builds_the_sunday_to_thursday_schedule(self) -> None:
        hours = quiet_hours_from_fields(self.SCHOOL_NIGHT_FIELDS)

        self.assertTrue(hours.enabled)
        self.assertEqual(
            [key for key, day in hours.days.items() if day.enabled],
            ["mon", "tue", "wed", "thu", "sun"],
        )
        self.assertEqual((hours.days["sun"].start, hours.days["sun"].end), ("20:00", "05:00"))

    def test_form_without_the_master_checkbox_turns_enforcement_off(self) -> None:
        fields = {key: value for key, value in self.SCHOOL_NIGHT_FIELDS.items() if key != "schedule_enabled"}

        self.assertFalse(quiet_hours_from_fields(fields).enabled)

    def test_bad_time_on_a_selected_day_is_rejected_by_name(self) -> None:
        fields = {**self.SCHOOL_NIGHT_FIELDS, "tue_start": [""]}

        with self.assertRaisesRegex(ValueError, "Tuesday: enter a valid start time"):
            quiet_hours_from_fields(fields)

    def test_bad_time_on_an_unselected_day_falls_back_to_the_default(self) -> None:
        fields = {**self.SCHOOL_NIGHT_FIELDS, "sat_end": ["not a time"]}

        self.assertEqual(quiet_hours_from_fields(fields).days["sat"].end, "05:00")

    def test_card_shows_saved_days_and_what_happens_right_now(self) -> None:
        config = AppConfig(quiet_hours=quiet_hours_from_fields(self.SCHOOL_NIGHT_FIELDS))

        sunday_evening = render_hours_card(config, "", now=datetime(2026, 10, 4, 21, 0))
        friday_evening = render_hours_card(config, "", now=datetime(2026, 10, 9, 21, 0))

        self.assertIn('name="schedule_enabled" value="1" checked', sunday_evening)
        self.assertIn('name="sun_enabled" value="1" checked', sunday_evening)
        self.assertIn('name="fri_enabled" value="1">', sunday_evening)
        self.assertIn("Quiet time is active. Playback is off until Mon 5:00 AM.", sunday_evening)
        self.assertIn("Playback is allowed now. Quiet time next starts Sun 8:00 PM.", friday_evening)
        self.assertIn("Sun 9:00 PM", sunday_evening)

    def test_card_for_the_default_config_is_off(self) -> None:
        card = render_hours_card(AppConfig(), "", now=datetime(2026, 10, 4, 21, 0))

        self.assertIn("Quiet hours are off. Playback is allowed at any time.", card)
        self.assertNotIn("checked", card)

    def test_hours_post_saves_and_redirects(self) -> None:
        body = "&".join(
            f"{key}={values[0].replace(':', '%3A')}" for key, values in self.SCHOOL_NIGHT_FIELDS.items()
        ).encode()
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()

        with patch("playbox.setup_server.save_quiet_hours") as save_hours:
            handler.handle_hours_post()

        saved = save_hours.call_args.args[0]
        self.assertTrue(saved.enabled)
        self.assertTrue(saved.days["thu"].enabled)
        self.assertFalse(saved.days["fri"].enabled)
        handler.redirect_home.assert_called_once_with()

    def test_hours_post_with_a_bad_time_shows_the_error_and_saves_nothing(self) -> None:
        body = b"schedule_enabled=1&mon_enabled=1&mon_start=&mon_end=05%3A00"
        handler = object.__new__(SetupHandler)
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()
        handler.send_page = Mock()

        with patch("playbox.setup_server.save_quiet_hours") as save_hours:
            handler.handle_hours_post()

        save_hours.assert_not_called()
        handler.redirect_home.assert_not_called()
        self.assertTrue(handler.send_page.call_args.kwargs["is_error"])
        self.assertIn("Monday", handler.send_page.call_args.kwargs["message"])

    def test_save_quiet_hours_keeps_the_rest_of_the_config(self) -> None:
        config = AppConfig(server_url="https://books.example.com", token="token", username="playbox")
        hours = quiet_hours_from_fields(self.SCHOOL_NIGHT_FIELDS)

        with (
            patch("playbox.schedule_setup.load_config", return_value=config),
            patch("playbox.schedule_setup.save_config") as save_config,
        ):
            updated = save_quiet_hours(hours)

        self.assertEqual(updated.quiet_hours, hours)
        self.assertEqual(updated.server_url, "https://books.example.com")
        save_config.assert_called_once_with(updated)

    def test_overview_shows_quiet_hours_only_while_they_are_in_effect(self) -> None:
        hours = quiet_hours_from_fields(self.SCHOOL_NIGHT_FIELDS)

        self.assertEqual(overview_quiet_note(hours, datetime(2026, 10, 4, 21, 0)), "Playback is off until Mon 5:00 AM")
        self.assertEqual(overview_quiet_note(hours, datetime(2026, 10, 9, 21, 0)), "")
        wifi = WifiStatus(connected=True, ssid="Home WiFi")
        quiet_panel = render_status_panel(wifi, (True, "ok"), quiet_note="Playback is off until Mon 5:00 AM")
        self.assertIn("Quiet hours", quiet_panel)
        self.assertIn("Playback is off until Mon 5:00 AM", quiet_panel)
        self.assertNotIn("Quiet hours", render_status_panel(wifi, (True, "ok")))

    def test_page_has_an_hours_tab_and_panel(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = io.BytesIO()

        with (
            patch("playbox.setup_server.load_config", return_value=AppConfig()),
            patch("playbox.setup_server.wifi_status", return_value=WifiStatus(connected=True, ssid="Home WiFi")),
            patch("playbox.setup_server.audiobookshelf_status", return_value=(True, "ok")),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
        ):
            handler.send_page()

        page = handler.wfile.getvalue().decode("utf-8")
        parental = page[page.index('data-tab-panel="parental"'):page.index('data-tab-panel="cards"')]
        self.assertIn('data-tab-target="parental">Parental controls</button>', page)
        self.assertIn('action="/settings/hours"', parental)
        self.assertIn('action="/settings/max-volume"', parental)
        self.assertEqual(page.count('action="/settings/max-volume"'), 1)
        self.assertNotIn('data-tab-target="hours"', page)
        self.assertNotIn('data-tab-target="podcasts"', page)
        media = page[page.index('data-media-section="podcasts"'):page.index('data-tab-panel="bluetooth"')]
        self.assertIn('action="/podcasts"', media)


class KeepAliveTest(unittest.TestCase):
    def test_each_post_on_one_connection_reads_its_own_form(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.server = SimpleNamespace(csrf_token="token")
        seen: list[dict[str, list[str]]] = []
        handler.handle_nfc_setting_post = lambda: seen.append(handler.post_fields())

        for body in (b"csrf_token=token&enabled=1", b"csrf_token=token&enabled=0"):
            handler.path = "/settings/nfc"
            handler.headers = {"Content-Length": str(len(body))}
            handler.rfile = io.BytesIO(body)
            handler.do_POST()

        self.assertEqual([fields["enabled"] for fields in seen], [["1"], ["0"]])


class ShutdownSetupTest(unittest.TestCase):
    def test_system_card_offers_a_confirmed_shutdown(self) -> None:
        card = render_system_card("token")

        self.assertIn('data-confirm-trigger="shutdown"', card)
        self.assertIn('data-confirm-panel="shutdown"', card)
        self.assertIn('action="/system/shutdown"', card)
        self.assertIn("Are you sure you want to shut down?", card)

    def test_shutdown_post_queues_the_command_and_arms_the_fallback(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.send_page = Mock()

        with (
            patch("playbox.setup_server.queue_web_player_command") as queue_command,
            patch("playbox.setup_server.schedule_system_shutdown") as schedule,
        ):
            handler.handle_system_shutdown_post()

        queue_command.assert_called_once_with("shutdown")
        schedule.assert_called_once_with()
        self.assertIn("Shutting down", handler.send_page.call_args.kwargs["message"])

    def test_shutdown_is_a_registered_post_route(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.server = SimpleNamespace(csrf_token="token")
        body = b"csrf_token=token"
        handler.path = "/system/shutdown"
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.handle_system_shutdown_post = Mock()

        handler.do_POST()

        handler.handle_system_shutdown_post.assert_called_once_with()

    def test_fallback_powers_off_after_the_delay(self) -> None:
        calls: list[list[str]] = []
        fired = threading.Event()

        def runner(args: list[str]) -> None:
            calls.append(args)
            fired.set()

        schedule_system_shutdown(delay_seconds=0, runner=runner)

        self.assertTrue(fired.wait(timeout=2))
        self.assertEqual(calls, [["systemctl", "poweroff"]])

    def fallback_log(self, request_file_written: bool) -> str:
        fired = threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "shutdown-request"
            output = io.StringIO()
            with patch("playbox.setup_server.shutdown_request_path", return_value=request), patch("sys.stdout", output):
                if request_file_written:
                    request.write_text("{}", encoding="utf-8")  # the display service wrote it after the page's POST
                schedule_system_shutdown(delay_seconds=0, runner=lambda args: fired.set())
                self.assertTrue(fired.wait(timeout=2))
        return output.getvalue()

    def test_the_log_says_the_player_had_asked_when_it_had(self) -> None:
        self.assertIn("the player had asked for it", self.fallback_log(request_file_written=True))

    def test_the_log_says_the_player_did_not_ask_when_it_did_not(self) -> None:
        log = self.fallback_log(request_file_written=False)

        self.assertIn("did NOT ask", log)
        self.assertIn("stall report in the display log", log)


class NoUpdaterTest(unittest.TestCase):
    """This fork is not compatible with the original project's releases, so it has no updater."""

    def test_update_routes_do_not_exist(self) -> None:
        get = object.__new__(SetupHandler)
        get.path = "/system/update/status"
        get.send_error = Mock()
        get.do_GET()
        get.send_error.assert_called_once_with(404)

        post = object.__new__(SetupHandler)
        post.server = SimpleNamespace(csrf_token="token")
        body = b"csrf_token=token"
        post.path = "/system/update"
        post.headers = {"Content-Length": str(len(body))}
        post.rfile = io.BytesIO(body)
        post.send_error = Mock()
        post.do_POST()
        post.send_error.assert_called_once_with(404)

    def test_the_updater_code_and_service_are_gone(self) -> None:
        import importlib.util
        from pathlib import Path

        self.assertIsNone(importlib.util.find_spec("playbox.software_update"))
        deploy = Path(__file__).resolve().parent.parent / "deploy"
        self.assertFalse((deploy / "playbox-update.service").exists())


if __name__ == "__main__":
    unittest.main()
