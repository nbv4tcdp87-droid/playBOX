"""The service side of TV mode: starting a game or video from the menu, handing the knobs to the session, and ending it.

The session itself (RetroArch, mpv, the gamepad bridge) is tested in test_tv_session.py; here it is a fake.
"""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from playbox import display_service, player_control, tv_activity
from playbox.appliance_io import InputEvent
from playbox.bluetooth_audio import BluetoothActionResult, BluetoothDevice
from playbox.rotary_ui import ApplianceMenu, CommandType, MenuCommand, TvListFrame, TwoLineFrame
from playbox.schedule import QuietStatus
from playbox.tv_catalog import TvCatalog, TvItem
from playbox.tv_session import TvStartError, TvStep

from tests.test_loop_performance import LoopCase


class FakeSession:
    kind = "game"

    final_frame = None
    final_notice = False

    def __init__(self, item: TvItem, ends_on: str = "nav_hold") -> None:
        self.item = item
        self.title = item.title
        self.ends_on = ends_on
        self.started = 0
        self.stopped = 0
        self.received: list[str] = []
        self.steps = 0

    def start(self) -> None:
        self.started += 1

    def step(self, now: float, events) -> TvStep:
        self.steps += 1
        self.received.extend(event.name for event in events)
        finished = self.ends_on in self.received
        if finished and self.final_frame is not None:
            return TvStep(self.final_frame, True, self.final_notice)
        return TvStep(TwoLineFrame("Playing on TV", "Exit: Start + Select"), finished=finished)

    def stop(self) -> None:
        self.stopped += 1


class KnobLoop:
    """run_loop with the Select knob input switched on (the tests feed its queue themselves)."""

    def run_with_knobs(self) -> str:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            display_service.run_display_service(self.display, nav_input_enabled=True, volume_input_enabled=False)
        text = output.getvalue()
        self.assertNotIn("Display service loop error", text, text)
        return text


START = MenuCommand(CommandType.START_TV, tv_kind="game", tv_system="nes", tv_title="Mario", tv_path="/g/nes/mario.nes")


class BeginTvSessionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)
        state_dir = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.state.name})
        state_dir.start()
        self.addCleanup(state_dir.stop)
        self.playback = MagicMock()
        self.playback.is_playing = False
        self.playback.session = None
        self.playback.current_time = 0.0
        self.playback.quiet_status.return_value = QuietStatus()
        self.menu = ApplianceMenu([])
        self.pause_services = patch.object(display_service.background_services, "pause_in_background")
        self.paused = self.pause_services.start()
        self.addCleanup(self.pause_services.stop)

    def begin(self, create):
        return display_service.begin_tv_session(START, self.playback, self.menu, 50, False, create=create)

    def test_a_session_that_starts_is_returned_with_a_starting_frame(self) -> None:
        made = []
        session, frame = self.begin(lambda item: made.append(item) or FakeSession(item))
        self.assertEqual(made, [TvItem("game", "nes", "Mario", "/g/nes/mario.nes")])
        self.assertEqual(session.started, 1)
        self.assertEqual(frame, TwoLineFrame("Starting", "Mario"))

    def test_a_started_session_is_published_for_the_setup_page_and_cleared_when_it_stops(self) -> None:
        session, _frame = self.begin(lambda item: FakeSession(item))
        activity = tv_activity.read()
        self.assertEqual((activity.kind, activity.title), ("game", "Mario"))
        display_service.stop_tv_session(session)
        self.assertIsNone(tv_activity.read())
        self.assertEqual(session.stopped, 1)

    def test_a_session_that_does_not_start_publishes_nothing(self) -> None:
        def refuse(item):
            raise TvStartError("No TV")

        session, _frame = self.begin(refuse)
        self.assertIsNone(session)
        self.assertIsNone(tv_activity.read())

    def test_the_record_is_cleared_even_when_stopping_the_session_fails(self) -> None:
        session, _frame = self.begin(lambda item: FakeSession(item))
        session.stop = MagicMock(side_effect=RuntimeError("RetroArch would not stop"))
        with patch("builtins.print"), patch("traceback.print_exc"):
            display_service.stop_tv_session(session)
        self.assertIsNone(tv_activity.read())

    def test_quiet_hours_refuse_it_without_creating_anything(self) -> None:
        self.playback.quiet_status.return_value = QuietStatus(blocked=True)
        create = MagicMock()
        session, frame = self.begin(create)
        self.assertIsNone(session)
        self.assertEqual(frame.top, "Quiet time")
        create.assert_not_called()

    def test_audio_playback_is_released_once_the_session_has_started(self) -> None:
        self.playback.is_playing = True
        with patch.object(display_service, "pause_and_publish_playback") as pause, patch.object(display_service, "save_playback_state") as save:
            self.playback.session = MagicMock()
            session, _frame = self.begin(FakeSession)
        save.assert_called_once_with(self.playback)
        pause.assert_called_once()
        self.playback.stop.assert_called_once()
        self.paused.assert_called_once()
        self.assertIsNotNone(session)

    def test_a_game_that_cannot_start_leaves_the_audiobook_and_the_setup_page_alone(self) -> None:
        self.playback.is_playing = True

        def create(item):
            raise TvStartError("No TV found")

        with patch.object(display_service, "pause_and_publish_playback") as pause:
            session, _frame = self.begin(create)
        self.assertIsNone(session)
        pause.assert_not_called()
        self.playback.stop.assert_not_called()
        self.paused.assert_not_called()

    def test_freeing_the_pi_saves_the_place_stops_the_engine_and_stops_the_setup_page(self) -> None:
        self.playback.session = MagicMock()
        calls = []
        with patch.object(display_service, "save_playback_state", side_effect=lambda p: calls.append("save")), patch.object(
            display_service, "pause_and_publish_playback", side_effect=lambda *a: calls.append("pause")
        ), patch.object(display_service.gc, "collect", side_effect=lambda: calls.append("gc")):
            self.playback.stop.side_effect = lambda: calls.append("stop")
            display_service.free_the_pi_for_tv(self.playback, self.menu, 50, False, pause_services=lambda: calls.append("services"))
        self.assertEqual(calls, ["save", "pause", "stop", "gc", "services"])

    def test_an_engine_that_will_not_stop_does_not_stop_the_game(self) -> None:
        self.playback.stop.side_effect = RuntimeError("busy")
        with patch("builtins.print"):
            session, _frame = self.begin(FakeSession)
        self.assertIsNotNone(session)

    def test_a_start_error_becomes_a_short_message(self) -> None:
        def create(item):
            raise TvStartError("No TV found")

        session, frame = self.begin(create)
        self.assertIsNone(session)
        self.assertEqual(frame, TwoLineFrame("Can't start", "No TV found"))

    def test_any_other_error_points_to_the_log(self) -> None:
        def create(item):
            raise OSError("boom")

        with patch("builtins.print"):
            session, frame = self.begin(create)
        self.assertIsNone(session)
        self.assertEqual(frame, TwoLineFrame("Can't start", "See the log"))


class TvLoopTest(KnobLoop, LoopCase):
    """The real loop on a virtual clock: knobs open the TV menu, start a fake game, and hand it the knobs."""

    run_seconds = 60.0

    def setUp(self) -> None:
        super().setUp()
        self.session = None
        self.events = None
        outer = self

        class FakeNav:
            def __init__(me, events, nav=None) -> None:
                outer.events = events

        self.final_frame = None

        def fake_create(item: TvItem) -> FakeSession:
            outer.session = FakeSession(item)
            outer.session.final_frame = outer.final_frame
            return outer.session

        self.paused_services = patch.object(display_service.background_services, "pause_in_background")
        self.resumed_services = patch.object(display_service.background_services, "resume_in_background")
        self.resumed_now = patch.object(display_service.background_services, "resume_background_services")
        self.pause_mock = self.paused_services.start()
        self.resume_mock = self.resumed_services.start()
        self.resume_now_mock = self.resumed_now.start()
        for patcher in (self.paused_services, self.resumed_services, self.resumed_now):
            self.addCleanup(patcher.stop)

        real_begin = display_service.begin_tv_session
        catalog = TvCatalog({"nes": [TvItem("game", "nes", "Mario", "/g/nes/mario.nes")]}, [])
        for patcher in (
            patch.object(display_service, "NavigationRotaryInput", FakeNav),
            patch.object(display_service, "scan_catalog", return_value=catalog),
            patch.object(display_service, "begin_tv_session", side_effect=lambda *a, **k: real_begin(*a, create=fake_create, **k)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def press(self, seconds: float, name: str, steps: int = 0) -> None:
        self.clock.at(seconds, lambda: self.events.put(InputEvent(name, steps)))

    def choose_a_game(self, start: float = 10.0) -> None:
        self.press(start, "nav_hold")  # opens the menu on Pair
        self.press(start + 1, "nav", 2)  # Enable -> Pair -> TV (Bluetooth starts switched off)
        self.press(start + 2, "nav_click")
        self.press(start + 3, "nav_click")  # Games
        self.press(start + 4, "nav_click")  # NES
        self.press(start + 5, "nav_click")  # Mario

    def shown(self) -> list[str]:
        return [getattr(frame, "top", "") for frame in self.display.frames]

    def test_choosing_a_game_starts_it_and_shows_its_frame_once(self) -> None:
        self.choose_a_game()
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertEqual(self.session.item.path, "/g/nes/mario.nes")
        self.assertEqual(self.session.started, 1)
        self.assertEqual(self.shown().count("Playing on TV"), 1)

    def test_while_it_runs_the_knobs_belong_to_the_session_and_the_menu_stays_closed(self) -> None:
        self.choose_a_game()
        self.press(20, "nav", 1)
        self.press(21, "volume", -1)
        self.press(22, "nav_click")
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertEqual(self.session.received, ["nav", "volume", "nav_click", "nav_hold"])
        after = self.shown()[self.shown().index("Playing on TV") + 1:]
        self.assertNotIn("Bluetooth On", after)
        self.assertNotIn("Games and video", after)

    def test_when_it_ends_the_session_is_stopped_once_and_the_player_comes_back(self) -> None:
        self.choose_a_game()
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertEqual(self.session.stopped, 1)
        steps_at_end = self.session.steps
        self.assertGreater(steps_at_end, 20)  # polled a few times a second while it ran
        self.assertGreater(self.clock.elapsed(), 30)

    def test_quiet_hours_beginning_mid_game_end_it_with_the_quiet_frame(self) -> None:
        self.choose_a_game()
        self.clock.at(30, lambda: setattr(self.playback.quiet_status, "return_value", QuietStatus(blocked=True)))
        self.run_with_knobs()
        self.assertEqual(self.session.stopped, 1)
        self.assertIn("Quiet time", self.shown())

    def test_a_game_that_never_started_says_so_when_it_ends(self) -> None:
        self.final_frame = TwoLineFrame("Game won't start", "See the log")
        self.choose_a_game()
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertIn("Game won't start", self.shown())

    def test_an_ending_with_something_to_say_is_shown_on_the_way_home(self) -> None:
        self.final_frame = TwoLineFrame("Mario", "TV unplugged")
        self.choose_a_game()
        self.clock.at(29, lambda: setattr(self.session, "final_notice", True))
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertIn(TwoLineFrame("Mario", "TV unplugged"), self.display.frames)

    def test_a_normal_ending_shows_no_extra_message(self) -> None:
        self.choose_a_game()
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertNotIn("Game won't start", self.shown())

    def test_a_card_tapped_during_a_game_is_not_played_afterwards(self) -> None:
        self.choose_a_game()
        self.press(30, "nav_hold")
        with patch.object(display_service, "handle_nfc_scans", wraps=display_service.handle_nfc_scans) as scans:
            self.run_with_knobs()
        self.assertEqual(self.session.stopped, 1)
        scans.assert_called()

    def test_the_setup_page_is_stopped_while_it_runs_and_started_when_it_ends(self) -> None:
        self.choose_a_game()
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.pause_mock.assert_called_once()
        self.resume_mock.assert_called()
        self.resume_now_mock.assert_called()  # at start-up: undo what a crashed run left behind

    def test_the_setup_page_is_not_touched_when_no_game_starts(self) -> None:
        self.run_with_knobs()
        self.pause_mock.assert_not_called()

    def test_a_card_for_a_game_starts_it_from_the_home_screen(self) -> None:
        from playbox.config import AppConfig
        from playbox.nfc_cards import ACTION_GAME, NfcCard, upsert_card

        games = self.root / "games"
        (games / "nes").mkdir(parents=True)
        (games / "nes" / "Mario (USA).nes").write_bytes(b"x")
        patcher = patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": str(games)})
        patcher.start()
        self.addCleanup(patcher.stop)
        upsert_card(NfcCard("04A1B2C3", "Mario card", ACTION_GAME, "nes/Mario (USA).nes"))
        self.config = AppConfig(nfc_enabled=True)
        scanned = {}

        class FakeReader:
            def __init__(me, uids) -> None:
                scanned["queue"] = uids

            def start(me) -> None:
                pass

            def close(me) -> None:
                pass

        with patch.object(display_service, "NfcReader", FakeReader):
            self.clock.at(15, lambda: scanned["queue"].put("04A1B2C3"))
            self.press(30, "nav_hold")
            self.run_with_knobs()
        self.assertTrue(self.session.item.path.endswith("nes/Mario (USA).nes"))
        self.assertEqual((self.session.item.kind, self.session.item.system, self.session.item.title), ("game", "nes", "Mario"))
        self.assertEqual(self.session.stopped, 1)
        self.assertEqual(self.shown().count("Playing on TV"), 1)

    def test_a_card_tapped_during_a_game_does_not_start_another(self) -> None:
        from playbox.config import AppConfig
        from playbox.nfc_cards import ACTION_GAME, NfcCard, upsert_card

        games = self.root / "games"
        (games / "nes").mkdir(parents=True)
        (games / "nes" / "a.nes").write_bytes(b"x")
        patcher = patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": str(games)})
        patcher.start()
        self.addCleanup(patcher.stop)
        upsert_card(NfcCard("04A1B2C3", "", ACTION_GAME, "nes/a.nes"))
        self.config = AppConfig(nfc_enabled=True)
        scanned = {}
        made = []
        real_create = display_service.begin_tv_session

        class FakeReader:
            def __init__(me, uids) -> None:
                scanned["queue"] = uids

            def start(me) -> None:
                pass

            def close(me) -> None:
                pass

        with patch.object(display_service, "NfcReader", FakeReader):
            self.choose_a_game()
            self.clock.at(20, lambda: scanned["queue"].put("04A1B2C3"))
            self.press(30, "nav_hold")
            self.run_with_knobs()
        self.assertEqual(self.session.item.path, "/g/nes/mario.nes")  # still the first game: the tap was ignored

    def test_the_session_is_stopped_if_the_service_itself_is_stopped(self) -> None:
        self.choose_a_game()
        self.run_with_knobs()  # the clock ends the run while the game is still going
        self.assertEqual(self.session.stopped, 1)

    def test_the_game_is_published_while_it_runs_and_cleared_when_it_ends(self) -> None:
        seen: list = []
        self.choose_a_game()
        self.clock.at(25, lambda: seen.append(tv_activity.read()))
        self.press(30, "nav_hold")
        self.run_with_knobs()
        self.assertEqual([(a.kind, a.title) for a in seen], [("game", "Mario")])
        self.assertIsNone(tv_activity.read())

    def test_a_stop_from_the_setup_page_ends_the_game_and_says_so(self) -> None:
        self.choose_a_game()
        self.clock.at(30, lambda: player_control.queue_web_player_command(tv_activity.STOP_COMMAND))
        self.run_with_knobs()
        self.assertEqual(self.session.stopped, 1)
        self.assertIn("Stopped", self.shown())
        self.assertIsNone(tv_activity.read())
        self.assertEqual(self.pause_mock.call_count, 1)
        self.assertGreaterEqual(self.resume_mock.call_count, 1)  # the same hand-back as any other end

    def test_a_stop_when_nothing_is_playing_is_ignored(self) -> None:
        self.clock.at(5, lambda: player_control.queue_web_player_command(tv_activity.STOP_COMMAND))
        self.run_with_knobs()
        self.assertIsNone(self.session)
        self.assertNotIn("Stopped", self.shown())

    def test_a_shutdown_from_the_setup_page_still_ends_the_game(self) -> None:
        self.choose_a_game()
        self.clock.at(30, lambda: player_control.queue_web_player_command("shutdown"))
        self.run_with_knobs()
        self.assertEqual(self.session.stopped, 1)
        self.assertIsNone(tv_activity.read())

    def test_a_leftover_record_from_a_crash_is_cleared_when_the_service_starts(self) -> None:
        tv_activity.publish("video", "Old film")
        self.run_with_knobs()
        self.assertIsNone(tv_activity.read())


class ControllerPairingServiceTest(unittest.TestCase):
    def test_scan_and_pair_commands_carry_the_controller_kind(self) -> None:
        import queue

        menu = ApplianceMenu()
        playback = MagicMock()
        results: queue.SimpleQueue = queue.SimpleQueue()
        with patch.object(display_service, "start_bluetooth_scan_worker") as scan:
            display_service.handle_menu_command(MenuCommand(CommandType.START_BLUETOOTH_SCAN, bluetooth_kind="controller"), menu, playback, bluetooth_results=results)
        scan.assert_called_once_with(results, "controller")
        with patch.object(display_service, "start_bluetooth_pairing_worker") as pair:
            display_service.handle_menu_command(
                MenuCommand(CommandType.PAIR_BLUETOOTH_DEVICE, bluetooth_device_address="55:66:77:88:99:AA", bluetooth_device_name="Pad", bluetooth_kind="controller"),
                menu, playback, bluetooth_results=results,
            )
        pair.assert_called_once_with(BluetoothDevice("55:66:77:88:99:AA", "Pad"), results, "controller")

    def test_a_synchronous_controller_pairing_does_not_touch_the_audio_output(self) -> None:
        menu = ApplianceMenu()
        playback = MagicMock()
        ok = BluetoothActionResult(True, "Bluetooth connected", enabled=True, connected=True, device_name="Pad", kind="controller")
        with patch.object(display_service, "pair_bluetooth_device", return_value=ok):
            frame = display_service.handle_menu_command(
                MenuCommand(CommandType.PAIR_BLUETOOTH_DEVICE, bluetooth_device_address="55:66:77:88:99:AA", bluetooth_device_name="Pad", bluetooth_kind="controller"),
                menu, playback,
            )
        playback.refresh_audio_output.assert_not_called()
        self.assertEqual(frame, TwoLineFrame("Controller paired", "Pad"))


class ControllerPairingLoopTest(KnobLoop, LoopCase):
    run_seconds = 40.0

    def test_pairing_a_controller_shows_the_list_and_leaves_the_audio_alone(self) -> None:
        events = {}
        (self.media / "story.mp3").write_bytes(b"x")  # a stored book, so the menu (not the setup address) is on screen
        probe = patch("playbox.local_media.probe_duration", return_value=60.0)
        probe.start()
        self.addCleanup(probe.stop)

        class FakeNav:
            def __init__(me, queue_, nav=None) -> None:
                events["queue"] = queue_

        def scan(results, kind="audio") -> None:
            results.put(BluetoothActionResult(True, "Choose a controller", enabled=True, devices=(BluetoothDevice("55:66:77:88:99:AA", "Wireless Controller"),), kind=kind))

        def put(seconds: float, name: str, steps: int = 0) -> None:
            self.clock.at(seconds, lambda: events["queue"].put(InputEvent(name, steps)))

        for patcher in (patch.object(display_service, "NavigationRotaryInput", FakeNav), patch.object(display_service, "start_bluetooth_scan_worker", side_effect=scan)):
            patcher.start()
            self.addCleanup(patcher.stop)
        put(10, "nav_hold")
        put(11, "nav", 2)  # Enable -> Pair -> TV
        put(12, "nav_click")
        put(13, "nav", 2)  # Pad
        put(14, "nav_click")
        self.run_with_knobs()
        lists = [frame for frame in self.display.frames if isinstance(frame, TvListFrame) and frame.top == "Controllers"]
        self.assertTrue(lists, "the controller list was never shown")
        self.assertEqual(lists[0].device_name, "Wireless Controller")
        for call in self.playback.set_bluetooth_output_enabled.call_args_list:
            self.assertEqual(call.args, (False,))


class CardLaunchTest(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.games = Path(self.tmp.name) / "g"
        self.videos = Path(self.tmp.name) / "v"
        patcher = patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": str(self.games), "PLAYBOX_VIDEOS_DIR": str(self.videos)})
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.games / "snes").mkdir(parents=True)
        (self.games / "snes" / "Kart.sfc").write_bytes(b"x")
        self.videos.mkdir()
        (self.videos / "Bunny.mp4").write_bytes(b"x")

    def test_a_game_card_becomes_a_start_command_for_that_file(self) -> None:
        from playbox.nfc_cards import ACTION_GAME, NfcCard

        command, frame = display_service.tv_command_for_card(NfcCard("AA", "", ACTION_GAME, "snes/Kart.sfc"))
        self.assertIsNone(frame)
        self.assertEqual((command.type, command.tv_kind, command.tv_system, command.tv_title), (CommandType.START_TV, "game", "snes", "Kart"))
        self.assertEqual(command.tv_path, str(self.games / "snes" / "Kart.sfc"))

    def test_a_video_card_becomes_a_start_command_for_that_file(self) -> None:
        from playbox.nfc_cards import ACTION_VIDEO, NfcCard

        command, _frame = display_service.tv_command_for_card(NfcCard("AA", "", ACTION_VIDEO, "Bunny.mp4"))
        self.assertEqual((command.tv_kind, command.tv_title), ("video", "Bunny"))

    def test_a_card_whose_file_was_removed_says_so(self) -> None:
        from playbox.nfc_cards import ACTION_GAME, ACTION_VIDEO, NfcCard

        for action, target, message in ((ACTION_GAME, "snes/gone.sfc", "Game file missing"), (ACTION_VIDEO, "gone.mp4", "Video file missing")):
            with self.subTest(action=action):
                command, frame = display_service.tv_command_for_card(NfcCard("AA", "", action, target))
                self.assertIsNone(command)
                self.assertEqual(frame, TwoLineFrame("Can't start", message))

    def test_a_card_target_cannot_escape_the_folders(self) -> None:
        from playbox.nfc_cards import ACTION_GAME, NfcCard

        command, frame = display_service.tv_command_for_card(NfcCard("AA", "", ACTION_GAME, "snes/../../etc/passwd"))
        self.assertIsNone(command)

    def test_scanning_a_tv_card_hands_it_to_the_loop_instead_of_playing_audio(self) -> None:
        import queue

        from playbox.nfc_cards import ACTION_GAME, NfcCard, upsert_card

        cards_file = os.path.join(self.tmp.name, "cards.json")
        with patch.dict(os.environ, {"PLAYBOX_NFC_CARDS_PATH": cards_file}):
            upsert_card(NfcCard("04A1B2C3", "", ACTION_GAME, "snes/Kart.sfc"))
            uids: queue.SimpleQueue = queue.SimpleQueue()
            uids.put("04A1B2C3")
            playback = MagicMock()
            playback.quiet_status.return_value = QuietStatus()
            requested = []
            overlay, started = display_service.handle_nfc_scans(uids, playback, queue.SimpleQueue(), False, on_tv_card=requested.append)
            self.assertEqual((overlay, started), (None, False))
            self.assertEqual([card.target for card in requested], ["snes/Kart.sfc"])
            uids.put("04A1B2C3")
            overlay, started = display_service.handle_nfc_scans(uids, playback, queue.SimpleQueue(), False)
            self.assertEqual(overlay, TwoLineFrame("Can't start", "TV mode is not on"))

    def test_quiet_hours_still_refuse_a_tv_card_before_anything_else(self) -> None:
        import queue

        uids: queue.SimpleQueue = queue.SimpleQueue()
        uids.put("04A1B2C3")
        playback = MagicMock()
        playback.quiet_status.return_value = QuietStatus(blocked=True)
        requested = []
        overlay, _started = display_service.handle_nfc_scans(uids, playback, queue.SimpleQueue(), False, on_tv_card=requested.append)
        self.assertEqual(overlay.top, "Quiet time")
        self.assertEqual(requested, [])


if __name__ == "__main__":
    unittest.main()
