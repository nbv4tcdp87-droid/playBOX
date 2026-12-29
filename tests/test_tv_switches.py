"""Switching games and video off from the setup page: the setting, the menu, starting, a running session, and the page."""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from playbox import config as config_module
from playbox import display_service
from playbox.appliance_io import InputEvent
from playbox.config import AppConfig, load_config, save_config
from playbox.rotary_ui import ApplianceMenu, CommandType, MenuCommand, Screen, TwoLineFrame
from playbox.schedule import QuietStatus
from playbox import tv_catalog
from playbox.manage_media_ui import render_games_section, render_video_section
from playbox.setup_server import SetupHandler
from playbox.tv_catalog import TvCatalog, TvItem

from tests.test_tv_service import FakeSession, KnobLoop, START
from tests.test_loop_performance import LoopCase

CATALOG = TvCatalog({"nes": [TvItem("game", "nes", "Mario", "/g/nes/mario.nes")]}, [TvItem("video", "", "Movie", "/v/movie.mp4")])


def render_games_card(token: str, config: AppConfig | None = None) -> str:
    """The Games and Video sections of the Manage media tab, as one string (the tests look at both)."""
    config = config or AppConfig()
    return render_games_section(token, tv_catalog.scan_games(), config, []) + render_video_section(
        token, tv_catalog.scan_videos(), config, []
    )


class ConfigTests(unittest.TestCase):
    def test_both_are_on_by_default_and_for_an_old_config_file(self) -> None:
        self.assertTrue(AppConfig().games_enabled and AppConfig().video_enabled)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": tmp}):
            (Path(tmp) / "config.json").write_text('{"server_url": "http://x"}')
            loaded = load_config()
        self.assertTrue(loaded.games_enabled and loaded.video_enabled)

    def test_the_switches_survive_a_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"PLAYBOX_CONFIG_DIR": tmp}):
            save_config(AppConfig(games_enabled=False, video_enabled=True))
            loaded = load_config()
        self.assertEqual((loaded.games_enabled, loaded.video_enabled), (False, True))


class MenuTests(unittest.TestCase):
    def open_tv(self, menu: ApplianceMenu) -> None:
        menu.hold_nav(bluetooth_enabled=True)
        menu.rotate_nav(menu.bluetooth_options.index("TV") - menu.bluetooth_index)
        menu.click_nav()
        menu.set_tv_catalog(CATALOG)

    def test_the_default_menu_is_unchanged(self) -> None:
        menu = ApplianceMenu([])
        self.assertEqual(menu.bluetooth_options, ("Back", "Disable", "Pair", "TV", "Power"))
        self.assertEqual(menu.tv_menu_options, ("Back", "Games", "Video", "Pad"))

    def test_with_games_off_the_tv_menu_offers_video_first(self) -> None:
        menu = ApplianceMenu([])
        menu.set_tv_enabled(False, True)
        self.open_tv(menu)
        frame = menu.render()
        self.assertEqual(frame.options, ("Back", "Video", "Pad"))
        self.assertEqual(frame.options[frame.selected_index], "Video")
        self.assertEqual(menu.spoken_selection().text, "Video")
        command = None
        menu.click_nav()
        command = menu.click_nav()[0]
        self.assertEqual(command.tv_kind, "video")

    def test_with_video_off_there_is_no_video_entry(self) -> None:
        menu = ApplianceMenu([])
        menu.set_tv_enabled(True, False)
        self.assertEqual(menu.tv_menu_options, ("Back", "Games", "Pad"))

    def test_with_both_off_the_tv_entry_is_gone_from_the_hold_menu(self) -> None:
        menu = ApplianceMenu([])
        menu.set_tv_enabled(False, False)
        self.assertEqual(menu.bluetooth_options, ("Back", "Disable", "Pair", "Power"))
        menu.hold_nav(bluetooth_enabled=True)
        menu.rotate_nav(1)
        self.assertEqual(menu.spoken_selection().text, "Power off")

    def test_switching_off_what_is_open_steps_out(self) -> None:
        menu = ApplianceMenu([])
        self.open_tv(menu)
        menu.click_nav()  # Games -> systems
        self.assertEqual(menu.screen, Screen.TV_SYSTEMS)
        menu.set_tv_enabled(False, True)
        self.assertEqual(menu.screen, Screen.TV_MENU)
        menu.set_tv_enabled(False, False)
        self.assertEqual(menu.screen, Screen.LIBRARY)

    def test_a_video_list_closes_when_video_is_switched_off(self) -> None:
        menu = ApplianceMenu([])
        self.open_tv(menu)
        menu.rotate_nav(1)
        menu.click_nav()
        self.assertEqual(menu.screen, Screen.TV_LIST)
        menu.set_tv_enabled(True, False)
        self.assertEqual(menu.screen, Screen.TV_MENU)

    def test_the_selection_stays_in_range_when_entries_disappear(self) -> None:
        menu = ApplianceMenu([])
        menu.hold_nav(bluetooth_enabled=True)
        menu.rotate_nav(2)  # TV
        menu.rotate_nav(1)  # Power
        menu.set_tv_enabled(False, False)
        self.assertEqual(menu.render().options[menu.render().selected_index], "Power")


class StartingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.playback = MagicMock()
        self.playback.is_playing = False
        self.playback.session = None
        self.playback.current_time = 0.0
        self.playback.quiet_status.return_value = QuietStatus()
        patcher = patch.object(display_service.background_services, "pause_in_background")
        patcher.start()
        self.addCleanup(patcher.stop)

    def begin(self, command: MenuCommand, config: AppConfig | None):
        made = []
        result = display_service.begin_tv_session(
            command, self.playback, ApplianceMenu([]), 50, False, create=lambda item: made.append(item) or FakeSession(item), config=config
        )
        return result, made

    def test_a_game_is_refused_when_games_are_off_and_nothing_is_created(self) -> None:
        (session, frame), made = self.begin(START, AppConfig(games_enabled=False))
        self.assertIsNone(session)
        self.assertEqual(frame, TwoLineFrame("Can't start", "Games are turned off"))
        self.assertEqual(made, [])
        self.playback.stop.assert_not_called()

    def test_a_video_is_refused_when_video_is_off_but_a_game_still_starts(self) -> None:
        video = MenuCommand(CommandType.START_TV, tv_kind="video", tv_title="Movie", tv_path="/v/movie.mp4")
        (session, frame), _ = self.begin(video, AppConfig(video_enabled=False))
        self.assertIsNone(session)
        self.assertEqual(frame, TwoLineFrame("Can't start", "Video is turned off"))
        (session, _frame), _ = self.begin(START, AppConfig(video_enabled=False))
        self.assertIsNotNone(session)

    def test_everything_starts_when_both_are_on(self) -> None:
        for config in (None, AppConfig()):
            (session, _frame), _ = self.begin(START, config)
            self.assertIsNotNone(session)

    def test_a_card_for_a_game_is_refused_the_same_way(self) -> None:
        from playbox.nfc_cards import ACTION_GAME, NfcCard

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": tmp}):
            (Path(tmp) / "nes").mkdir()
            (Path(tmp) / "nes" / "a.nes").write_bytes(b"x")
            command, _frame = display_service.tv_command_for_card(NfcCard("AA", "", ACTION_GAME, "nes/a.nes"))
        (session, frame), _ = self.begin(command, AppConfig(games_enabled=False))
        self.assertEqual((session, frame.bottom), (None, "Games are turned off"))


class RunningSessionTests(KnobLoop, LoopCase):
    run_seconds = 60.0

    def test_switching_games_off_while_one_runs_stops_it(self) -> None:
        outer = self
        created = []

        class FakeNav:
            def __init__(me, events, nav=None) -> None:
                outer.events = events

        def create(item):
            created.append(FakeSession(item))
            return created[-1]

        real_begin = display_service.begin_tv_session
        catalog = CATALOG
        for patcher in (
            patch.object(display_service, "NavigationRotaryInput", FakeNav),
            patch.object(display_service, "scan_catalog", return_value=catalog),
            patch.object(display_service, "begin_tv_session", side_effect=lambda *a, **k: real_begin(*a, create=create, **k)),
            patch.object(display_service.background_services, "pause_in_background"),
            patch.object(display_service.background_services, "resume_in_background"),
            patch.object(display_service.background_services, "resume_background_services"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        def press(seconds, name, steps=0):
            self.clock.at(seconds, lambda: self.events.put(InputEvent(name, steps)))

        press(10, "nav_hold")
        press(11, "nav", 2)
        press(12, "nav_click")
        press(13, "nav_click")
        press(14, "nav_click")
        press(15, "nav_click")
        self.clock.at(30, lambda: setattr(self, "config", AppConfig(games_enabled=False)))
        self.run_with_knobs()
        self.assertEqual(created[0].stopped, 1)
        tops = [getattr(frame, "top", "") for frame in self.display.frames]
        self.assertIn("Turned off", tops)
        self.assertLess(self.clock.elapsed(), 61)


class WebTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {"PLAYBOX_CONFIG_DIR": self.tmp.name, "PLAYBOX_GAMES_DIR": self.tmp.name + "/g", "PLAYBOX_VIDEOS_DIR": self.tmp.name + "/v"}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, body: bytes) -> SetupHandler:
        handler = object.__new__(SetupHandler)
        handler.server = SimpleNamespace(csrf_token="tok")
        handler.path = "/settings/tv"
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.redirect_home = Mock()
        handler.send_page = Mock()
        handler.send_csrf_error = Mock()
        handler.do_POST()
        return handler

    def test_the_card_shows_two_switches_with_their_state(self) -> None:
        page = render_games_card("tok")
        self.assertEqual(page.count('action="/settings/tv"'), 2)
        self.assertIn("Games on the TV", page)
        self.assertIn("Video on the TV", page)
        self.assertEqual(page.count('aria-pressed="true"'), 2)
        off = render_games_card("tok", config=AppConfig(games_enabled=False))
        self.assertEqual(off.count('aria-pressed="false"'), 1)
        self.assertIn("Off: cannot be started from the player&#x27;s menu or an NFC card", off)
        self.assertIn('<input type="hidden" name="enabled" value="1">', off)

    def test_posting_the_switch_saves_it_and_goes_home(self) -> None:
        handler = self.post(b"csrf_token=tok&kind=games&enabled=0")
        handler.redirect_home.assert_called_once()
        self.assertEqual((load_config().games_enabled, load_config().video_enabled), (False, True))
        self.post(b"csrf_token=tok&kind=video&enabled=0")
        self.post(b"csrf_token=tok&kind=games&enabled=1")
        self.assertEqual((load_config().games_enabled, load_config().video_enabled), (True, False))

    def test_an_unknown_kind_changes_nothing(self) -> None:
        handler = self.post(b"csrf_token=tok&kind=music&enabled=0")
        handler.redirect_home.assert_not_called()
        self.assertEqual(handler.send_page.call_args.kwargs.get("is_error"), True)
        self.assertTrue(load_config().games_enabled and load_config().video_enabled)

    def test_a_wrong_token_changes_nothing(self) -> None:
        handler = self.post(b"csrf_token=nope&kind=games&enabled=0")
        handler.send_csrf_error.assert_called_once()
        self.assertTrue(load_config().games_enabled)


if __name__ == "__main__":
    unittest.main()
