"""TV sessions: the game half (RetroArch) and the parts every session shares. The video half is test_tv_video_session.py.

Nothing here starts a real process or opens a real socket: Popen, the clock, the UDP socket and the HDMI check are fakes.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from unittest import mock

from playbox import known_pads, pad_maps, retroarch_pad, tv_catalog
from playbox import tv_session as tvs
from playbox.appliance_io import InputEvent
from playbox.rotary_ui import TwoLineFrame
from playbox.tv_catalog import TvItem


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeProcess:
    def __init__(self, argv: List[str], kwargs: Dict[str, Any], clock: FakeClock, exits_on: Optional[set] = None) -> None:
        self.argv = argv
        self.kwargs = kwargs
        self.clock = clock
        self.returncode: Optional[int] = None
        self.exits_on = {"terminate", "kill"} if exits_on is None else exits_on
        self.signals: List[str] = []
        self.signal_times: Dict[str, float] = {}
        self.pid = 4242

    def poll(self) -> Optional[int]:
        return self.returncode

    def terminate(self) -> None:
        self._signal("terminate", -15)

    def kill(self) -> None:
        self._signal("kill", -9)

    def _signal(self, name: str, code: int) -> None:
        self.signals.append(name)
        self.signal_times[name] = self.clock.now
        if name in self.exits_on and self.returncode is None:
            self.returncode = code


class FakePopen:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.created: List[FakeProcess] = []
        self.error: Optional[Exception] = None
        self.exits_on: Optional[set] = None

    def __call__(self, argv: List[str], **kwargs: Any) -> FakeProcess:
        if self.error is not None:
            raise self.error
        process = FakeProcess(list(argv), kwargs, self.clock, None if self.exits_on is None else set(self.exits_on))
        self.created.append(process)
        return process

    @property
    def last(self) -> FakeProcess:
        return self.created[-1]


class FakeUdp:
    def __init__(self) -> None:
        self.sent: List[tuple] = []
        self.replies: deque = deque()
        self.send_error: Optional[Exception] = None
        self.closed = False
        self.on_send: Optional[Callable[[bytes], None]] = None

    def sendto(self, data: bytes, address: tuple) -> None:
        if self.send_error is not None:
            raise self.send_error
        self.sent.append((data, address))
        if self.on_send is not None:
            self.on_send(data)

    def recvfrom(self, size: int):
        if not self.replies:
            raise BlockingIOError()
        return self.replies.popleft(), ("127.0.0.1", 55355)

    def close(self) -> None:
        self.closed = True

    def payloads(self) -> List[bytes]:
        return [data for data, _ in self.sent]


def make_executable(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def parse_config(text: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            key, _, value = line.partition(" = ")
            values[key] = value.strip('"')
    return values


class SessionCase(unittest.TestCase):
    """A temp folder with a fake emulator, core and ROM, plus the fakes."""

    SYSTEM = "nes"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        # The tests must not depend on the sound cards or pads of the machine they run on.
        patcher = mock.patch.object(tvs, "ASOUND_CARDS_PATH", str(self.tmp / "no-asound-cards"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.maps_path = self.tmp / "config" / "pad-maps.json"  # not the real one in the user's home
        patcher = mock.patch.object(pad_maps, "maps_path", return_value=self.maps_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.known_path = self.tmp / "config" / "known-pads.json"  # nor the real list of controllers seen
        patcher = mock.patch.object(known_pads, "known_pads_path", return_value=self.known_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = self.tmp / "state"
        self.clock = FakeClock()
        self.popen = FakePopen(self.clock)
        self.udp = FakeUdp()
        self.retroarch = make_executable(self.tmp / "ra" / "retroarch")
        self.cores = self.tmp / "cores"
        system = tv_catalog.SYSTEMS[self.SYSTEM]
        self.core = self.cores / system.core_file
        self.core.parent.mkdir(parents=True)
        self.core.write_bytes(b"core")
        self.rom = self.tmp / "games" / self.SYSTEM / "Mario Bros.nes"
        self.rom.parent.mkdir(parents=True)
        self.rom.write_bytes(b"rom")
        self.item = TvItem("game", self.SYSTEM, "Mario Bros", str(self.rom))
        self.sessions: List[tvs.TvSession] = []

    def tearDown(self) -> None:
        for session in self.sessions:
            session.stop()

    def make(self, item: Optional[TvItem] = None, **overrides: Any) -> tvs.GameSession:
        options: Dict[str, Any] = dict(
            popen=self.popen,
            hdmi_check=lambda: True,
            clock=self.clock,
            sleep=self.clock.sleep,
            state_dir=self.state,
            environ={},
            retroarch_candidates=[self.retroarch],
            core_dir_patterns=[str(self.cores)],
            main_config=None,
            udp_factory=lambda: self.udp,
            pad_reader=lambda: [],
        )
        options.update(overrides)
        session = tvs.create_session(item or self.item, **options)
        self.sessions.append(session)
        return session  # type: ignore[return-value]


BITDO = retroarch_pad.PadInfo(
    "8BitDo Ultimate 2C Wireless", 11720, 12315, frozenset(range(0x130, 0x140)),
    {0: (0, 255), 1: (0, 255), 2: (0, 255), 5: (0, 255), 9: (0, 255), 10: (0, 255), 16: (-1, 1), 17: (-1, 1)},
)


class KnownControllerTests(SessionCase):
    """A controller switched on after the game started finds its profile already written."""

    def profiles(self) -> List[str]:
        return sorted(path.name for path in (self.state / "tv" / "autoconfig").glob("*.cfg"))

    def test_a_controller_connected_at_launch_is_remembered(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()
        self.assertEqual([pad.name for pad in known_pads.load_known(self.known_path)], ["8BitDo Ultimate 2C Wireless"])

    def test_the_next_game_has_its_profile_even_when_the_controller_is_off(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()
        self.popen.created.clear()
        second = self.make(pad_reader=lambda: [])
        second.start()
        self.assertEqual(self.profiles(), ["8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg"])
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        self.assertEqual(values["joypad_autoconfig_dir"], str(self.state / "tv" / "autoconfig"))

    def test_a_controller_that_was_never_seen_has_no_profile(self) -> None:
        self.make(pad_reader=lambda: []).start()
        self.assertEqual(self.profiles(), [])
        self.assertNotIn("joypad_autoconfig_dir", parse_config((self.state / "tv" / "retroarch.cfg").read_text()))

    def test_a_saved_map_applies_to_a_known_controller_that_is_off(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()
        pad_maps.save_pad_map(11720, 12315, "8BitDo", {"b": {"t": "key", "code": 0x133}})
        self.make(pad_reader=lambda: []).start()
        text = (self.state / "tv" / "autoconfig" / "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg").read_text()
        self.assertEqual(parse_config(text)["input_b_btn"], "3")  # the person's own map, for a pad that is not connected

    def test_the_connected_one_and_the_remembered_ones_are_each_written_once(self) -> None:
        other = retroarch_pad.PadInfo("Other Pad", 1, 2, frozenset({0x130, 0x131, 0x13A, 0x13B}), {16: (-1, 1), 17: (-1, 1)})
        self.make(pad_reader=lambda: [other]).start()
        self.make(pad_reader=lambda: [BITDO]).start()
        self.assertEqual(self.profiles(), ["8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg", "Other_Pad_0001_0002.cfg"])

    def test_a_game_starts_even_if_the_list_of_controllers_cannot_be_read_or_written(self) -> None:
        with mock.patch.object(known_pads, "_save", side_effect=OSError("read-only")), self.assertLogs("playbox.known_pads", "WARNING"):
            self.make(pad_reader=lambda: [BITDO]).start()
        self.assertEqual(len(self.popen.created), 1)
        self.assertEqual(self.profiles(), ["8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg"])  # this launch's pad still gets its profile

    def test_the_stick_bindings_are_in_the_profile_of_a_console_game_too(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()  # an NES game
        text = (self.state / "tv" / "autoconfig" / "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg").read_text()
        self.assertEqual(parse_config(text)["input_up_axis"], "-1")


class ArcadeStickProfileTests(SessionCase):
    SYSTEM = "arcade"

    def test_the_profile_binds_the_directions_to_the_left_stick_in_an_arcade_game(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()
        values = parse_config((self.state / "tv" / "autoconfig" / "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg").read_text())
        self.assertEqual((values["input_up_axis"], values["input_down_axis"]), ("-1", "+1"))
        self.assertEqual((values["input_left_axis"], values["input_right_axis"]), ("-0", "+0"))
        self.assertEqual(values["input_up_btn"], "h0up")  # the D-pad still works

    def test_a_remembered_controller_that_is_off_gets_them_too(self) -> None:
        self.make(pad_reader=lambda: [BITDO]).start()
        self.make(pad_reader=lambda: []).start()
        values = parse_config((self.state / "tv" / "autoconfig" / "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg").read_text())
        self.assertEqual(values["input_up_axis"], "-1")


class ArcadeJoystickTests(SessionCase):
    """In an arcade game (Pac-Man, Galaga ...) the left analog stick works the joystick, like the D-pad does."""

    SYSTEM = "arcade"

    def written(self) -> dict:
        return parse_config((self.state / "tv" / "retroarch.cfg").read_text())

    def test_every_player_gets_the_left_stick_as_the_joystick(self) -> None:
        self.make().start()
        values = self.written()
        for player in range(1, 5):
            self.assertEqual(values[f"input_player{player}_analog_dpad_mode"], "1", player)  # 1 = left analog stick
        self.assertNotIn("input_player5_analog_dpad_mode", values)

    def test_the_rest_of_the_config_is_the_same(self) -> None:
        self.make().start()
        values = self.written()
        self.assertEqual(values["video_driver"], "gl")
        self.assertEqual(values["input_quit_gamepad_combo"], "4")
        self.assertEqual(values["input_joypad_driver"], "udev")

    def test_a_system_can_still_switch_it_off(self) -> None:
        import dataclasses

        off = dataclasses.replace(tv_catalog.SYSTEMS["arcade"], stick_as_dpad=False)
        with mock.patch.dict(tv_catalog.SYSTEMS, {"arcade": off}):
            self.make(pad_reader=lambda: [BITDO]).start()
        self.assertFalse([key for key in self.written() if key.endswith("_analog_dpad_mode")])
        profile = (self.state / "tv" / "autoconfig" / "8BitDo_Ultimate_2C_Wireless_2dc8_301b.cfg").read_text()
        self.assertNotIn("input_up_axis", profile)

    def test_the_config_text_function_takes_it_as_a_switch(self) -> None:
        off = parse_config(tvs.retroarch_config_text("dev", "/s", "/t"))
        on = parse_config(tvs.retroarch_config_text("dev", "/s", "/t", left_stick_as_dpad=True))
        self.assertFalse([key for key in off if key.endswith("_analog_dpad_mode")])
        self.assertEqual(sorted(key for key in on if key.endswith("_analog_dpad_mode")), [f"input_player{n}_analog_dpad_mode" for n in range(1, 5)])
        self.assertEqual({key: value for key, value in on.items() if not key.endswith("_analog_dpad_mode")}, off)

    def test_every_older_system_has_the_left_stick_as_the_d_pad(self) -> None:
        self.assertEqual({key for key, system in tv_catalog.SYSTEMS.items() if system.stick_as_dpad}, {"nes", "snes", "arcade"})


class GameStartErrorTests(SessionCase):
    def test_no_tv(self) -> None:
        session = self.make(hdmi_check=lambda: False)
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "No TV found")
        self.assertEqual(self.popen.created, [])

    def test_no_emulator(self) -> None:
        session = self.make(retroarch_candidates=[str(self.tmp / "missing"), self.core.as_posix()])  # not executable
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "No emulator")
        self.assertEqual(self.popen.created, [])

    def test_no_core(self) -> None:
        self.core.unlink()
        session = self.make()
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "No core for NES")

    def test_the_missing_core_message_names_the_system(self) -> None:
        for key, system in tv_catalog.SYSTEMS.items():
            item = TvItem("game", key, "Game", str(self.rom))
            session = self.make(item=item, core_dir_patterns=[str(self.tmp / "empty")])
            with self.assertRaises(tvs.TvStartError) as caught:
                session.start()
            self.assertEqual(str(caught.exception), f"No core for {system.name}")

    def test_game_file_missing(self) -> None:
        self.rom.unlink()
        session = self.make()
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "Game file missing")
        self.assertEqual(self.popen.created, [])

    def test_a_system_the_player_does_not_know(self) -> None:
        session = self.make(item=TvItem("game", "gba", "Game", str(self.rom)))
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "Unknown system")

    def test_the_process_cannot_be_launched(self) -> None:
        self.popen.error = PermissionError(13, "denied")
        session = self.make()
        with self.assertRaises(tvs.TvStartError) as caught:
            session.start()
        self.assertEqual(str(caught.exception), "Emulator won't start")
        session.stop()  # nothing to stop, nothing to break

    def test_every_message_fits_the_two_line_display(self) -> None:
        messages = ["No TV found", "No emulator", "Game file missing", "Unknown system", "Emulator won't start",
                    "No video player", "Video file missing", "Video won't start", "Can't write settings",
                    "Game won't start", tvs.HINT_PANEL_TEXT, "Stopping...", "Finished"]
        messages += [f"No core for {system.name}" for system in tv_catalog.SYSTEMS.values()]
        for message in messages:
            self.assertLessEqual(len(message), 28, message)

    def test_a_failed_start_checks_before_it_writes_anything(self) -> None:
        self.core.unlink()
        session = self.make()
        with self.assertRaises(tvs.TvStartError):
            session.start()
        self.assertFalse(self.state.exists())


class FindingThingsTests(SessionCase):
    def test_retropie_layout(self) -> None:
        root = self.tmp / "opt" / "retropie" / "libretrocores" / "lr-fceumm"
        root.mkdir(parents=True)
        (root / "fceumm_libretro.so").write_bytes(b"x")
        session = self.make(core_dir_patterns=[str(self.tmp / "opt" / "retropie" / "libretrocores" / "{package}")])
        self.assertEqual(session.find_core(tv_catalog.SYSTEMS["nes"]), str(root / "fceumm_libretro.so"))

    def test_each_system_uses_its_own_retropie_package(self) -> None:
        base = self.tmp / "opt"
        for system in tv_catalog.SYSTEMS.values():
            (base / system.retropie_package).mkdir(parents=True)
            (base / system.retropie_package / system.core_file).write_bytes(b"x")
        session = self.make(core_dir_patterns=[str(base / "{package}")])
        for system in tv_catalog.SYSTEMS.values():
            self.assertEqual(session.find_core(system), str(base / system.retropie_package / system.core_file))

    def test_debian_layout_with_a_glob(self) -> None:
        folder = self.tmp / "usr" / "lib" / "arm-linux-gnueabihf" / "libretro"
        folder.mkdir(parents=True)
        (folder / "fbneo_libretro.so").write_bytes(b"x")
        session = self.make(core_dir_patterns=[str(self.tmp / "usr" / "lib" / "*" / "libretro")])
        self.assertEqual(session.find_core(tv_catalog.SYSTEMS["arcade"]), str(folder / "fbneo_libretro.so"))

    def test_the_environment_override_is_searched_first(self) -> None:
        other = self.tmp / "my-cores"
        other.mkdir()
        (other / "fceumm_libretro.so").write_bytes(b"x")
        session = self.make(core_dir_patterns=None, environ={tvs.LIBRETRO_DIR_ENV: str(other)})
        self.assertEqual(session.find_core(tv_catalog.SYSTEMS["nes"]), str(other / "fceumm_libretro.so"))

    def test_the_default_search_covers_both_layouts(self) -> None:
        patterns = " ".join(tvs.LIBRETRO_DIR_PATTERNS)
        self.assertIn("/opt/retropie/libretrocores/{package}", patterns)
        self.assertIn("/usr/lib/*/libretro", patterns)
        self.assertIn("/opt/retropie/emulators/retroarch/bin/retroarch", tvs.RETROARCH_CANDIDATES)
        self.assertIn("/usr/bin/retroarch", tvs.RETROARCH_CANDIDATES)

    def test_the_binary_override_wins_over_the_standard_places(self) -> None:
        mine = make_executable(self.tmp / "mine" / "retroarch")
        session = self.make(retroarch_candidates=None, environ={tvs.RETROARCH_PATH_ENV: mine})
        self.assertEqual(session.find_retroarch(), mine)

    def test_a_binary_override_that_is_not_there_falls_through(self) -> None:
        session = self.make(retroarch_candidates=None, environ={tvs.RETROARCH_PATH_ENV: "/nowhere/retroarch"})
        found = session.find_retroarch()
        self.assertTrue(found is None or found in tvs.RETROARCH_CANDIDATES)  # the real machine may have a RetroArch

    def test_a_core_that_is_a_folder_is_not_a_core(self) -> None:
        self.core.unlink()
        self.core.mkdir()
        self.assertIsNone(self.make().find_core(tv_catalog.SYSTEMS["nes"]))


class GameLaunchTests(SessionCase):
    def test_command_line_and_process_options(self) -> None:
        main = self.tmp / "retropie-retroarch.cfg"
        main.write_text("")
        session = self.make(main_config=str(main))
        session.start()
        process = self.popen.last
        self.assertEqual(process.argv, [
            self.retroarch, "-L", str(self.core), "--config", str(main),
            f"--appendconfig={self.state / 'tv' / 'retroarch.cfg'}", "-f", "-v", str(self.rom),
        ])
        self.assertTrue(process.kwargs["start_new_session"])
        self.assertEqual(process.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(process.kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(Path(process.kwargs["stdout"].name), self.state / "tv" / "retroarch.log")

    def test_without_a_retropie_config_there_is_no_main_config_argument(self) -> None:
        self.make(main_config=str(self.tmp / "absent.cfg")).start()
        self.assertNotIn("--config", self.popen.last.argv)

    def test_the_log_starts_with_the_command_line(self) -> None:
        session = self.make()
        session.start()
        text = (self.state / "tv" / "retroarch.log").read_text()
        self.assertTrue(text.startswith("$ "))
        self.assertIn(str(self.rom), text)

    def test_the_written_config(self) -> None:
        self.make().start()
        path = self.state / "tv" / "retroarch.cfg"
        values = parse_config(path.read_text())
        self.assertEqual(values["video_driver"], "gl")
        self.assertEqual(values["video_context_driver"], "kms")
        self.assertEqual(values["video_fullscreen"], "true")
        self.assertEqual(values["audio_driver"], "alsa")
        self.assertEqual(values["audio_device"], "sysdefault:CARD=vc4hdmi")
        self.assertEqual(values["input_quit_gamepad_combo"], "4")  # Start + Select
        self.assertEqual(values["quit_press_twice"], "false")
        self.assertEqual(values["network_cmd_enable"], "true")
        self.assertEqual(values["network_cmd_port"], "55355")
        self.assertEqual(values["network_cmd_bind_address"], "127.0.0.1")
        self.assertEqual(values["config_save_on_exit"], "false")
        self.assertEqual(values["savefile_directory"], str(self.state / "tv" / "saves"))
        self.assertEqual(values["savestate_directory"], str(self.state / "tv" / "states"))
        self.assertTrue((self.state / "tv" / "saves").is_dir())
        self.assertTrue((self.state / "tv" / "states").is_dir())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_the_audio_device_can_be_changed_with_the_environment(self) -> None:
        self.make(environ={tvs.AUDIO_DEVICE_ENV: "plughw:CARD=vc4hdmi1,DEV=0"}).start()
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        self.assertEqual(values["audio_device"], "plughw:CARD=vc4hdmi1,DEV=0")

    def test_the_hdmi_sound_card_is_found_by_its_id(self) -> None:
        cards = self.tmp / "cards"
        cards.write_text(
            " 0 [MAX98357A      ]: simple-card - MAX98357A\n                      MAX98357A\n"
            " 1 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0\n                      vc4-hdmi-0\n"
        )
        with mock.patch.object(tvs, "ASOUND_CARDS_PATH", str(cards)):
            self.assertEqual(tvs.audio_device({}), "sysdefault:CARD=vc4hdmi0")
        cards.write_text(" 0 [Headphones     ]: bcm2835_headphonjack - bcm2835 Headphones\n")
        with mock.patch.object(tvs, "ASOUND_CARDS_PATH", str(cards)):
            self.assertEqual(tvs.audio_device({}), "sysdefault:CARD=vc4hdmi")  # none listed: the Zero 2 W's name

    def test_profiles_for_the_connected_pads_are_written_and_used(self) -> None:
        pad = retroarch_pad.PadInfo("Test pad", 1, 2, frozenset({0x130, 0x131}), {})
        self.make(pad_reader=lambda: [pad]).start()
        folder = self.state / "tv" / "autoconfig"
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        self.assertEqual(values["joypad_autoconfig_dir"], str(folder))
        files = list(folder.glob("*.cfg"))
        self.assertEqual(len(files), 1)
        self.assertIn('input_b_btn = "0"', files[0].read_text())

    def test_a_map_made_on_the_setup_page_is_what_retroarch_gets(self) -> None:
        pad = retroarch_pad.PadInfo("Test pad", 1, 2, frozenset({0x130, 0x131, 0x137}), {})
        pad_maps.save_pad_map(1, 2, "Test pad", {"b": {"t": "key", "code": 0x137}}, self.maps_path)
        self.make(pad_reader=lambda: [pad]).start()
        profile = next((self.state / "tv" / "autoconfig").glob("*.cfg")).read_text()
        self.assertIn('input_b_btn = "2"', profile)  # BTN_TR is the third button this pad has
        self.assertNotIn("input_a_btn", profile)

    def test_the_layout_chosen_on_the_setup_page_is_used(self) -> None:
        pad = retroarch_pad.PadInfo("Test pad", 1, 2, frozenset({0x130, 0x131}), {})
        pad_maps.set_layout(pad_maps.LAYOUT_XBOX, self.maps_path)
        self.make(pad_reader=lambda: [pad]).start()
        profile = next((self.state / "tv" / "autoconfig").glob("*.cfg")).read_text()
        self.assertIn('input_a_btn = "0"', profile)
        self.assertIn('input_b_btn = "1"', profile)

    def test_a_damaged_map_file_means_the_automatic_profile(self) -> None:
        pad = retroarch_pad.PadInfo("Test pad", 1, 2, frozenset({0x130, 0x131}), {})
        self.maps_path.parent.mkdir(parents=True)
        self.maps_path.write_text("{ not json")
        self.make(pad_reader=lambda: [pad]).start()
        profile = next((self.state / "tv" / "autoconfig").glob("*.cfg")).read_text()
        self.assertIn('input_b_btn = "0"', profile)

    def test_with_no_pad_retroarch_keeps_its_own_profile_folder(self) -> None:
        self.make().start()
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        self.assertNotIn("joypad_autoconfig_dir", values)

    def test_a_pad_that_cannot_be_read_does_not_stop_the_game(self) -> None:
        def broken() -> List[Any]:
            raise RuntimeError("no permission")

        with self.assertLogs("playbox.tv_session", level="WARNING"):
            self.make(pad_reader=broken).start()
        self.assertEqual(len(self.popen.created), 1)
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        self.assertNotIn("joypad_autoconfig_dir", values)

    def test_the_config_is_rewritten_for_every_game(self) -> None:
        session = self.make()
        session.start()
        path = self.state / "tv" / "retroarch.cfg"
        path.write_text('video_driver = "vulkan"\n')
        session.stop()
        self.make().start()
        self.assertEqual(parse_config(path.read_text())["video_driver"], "gl")

    def test_a_console_game_gets_the_left_stick_as_the_d_pad_too(self) -> None:
        self.make().start()  # an NES game: Pac-Man and the others on a console are joystick games as well
        values = parse_config((self.state / "tv" / "retroarch.cfg").read_text())
        for player in range(1, 5):
            self.assertEqual(values[f"input_player{player}_analog_dpad_mode"], "1")

    def test_starting_twice_launches_once(self) -> None:
        session = self.make()
        session.start()
        session.start()
        self.assertEqual(len(self.popen.created), 1)

    def test_the_frame_is_the_title_and_how_to_exit(self) -> None:
        session = self.make()
        session.start()
        self.assertEqual((session.kind, session.title), ("game", "Mario Bros"))
        step = session.step(0.0, [])
        self.assertEqual(step.frame, TwoLineFrame("Mario Bros", "Exit: Start + Select"))
        self.assertFalse(step.finished)

    def test_the_frame_object_stays_the_same_until_something_changes(self) -> None:
        session = self.make()
        session.start()
        frames = [session.step(t * 0.25, []).frame for t in range(8)]
        self.assertTrue(all(frame is frames[0] for frame in frames))

    def test_the_knobs_do_not_play_the_game(self) -> None:
        session = self.make()
        session.start()
        events = [InputEvent("nav", 1), InputEvent("nav_click"), InputEvent("volume", 1), InputEvent("volume_click"),
                  InputEvent("show_ip")]
        step = session.step(0.0, events)
        self.assertFalse(step.finished)
        self.assertEqual(self.popen.last.signals, [])
        self.assertNotIn(b"QUIT", self.udp.payloads())


class HdmiUnplugTests(SessionCase):
    """Pulling the HDMI cable closes the game. The port is a fake: `self.plugged` says what it reads."""

    def setUp(self) -> None:
        super().setUp()
        self.plugged = True
        self.looks = 0

    def port(self) -> bool:
        self.looks += 1
        return self.plugged

    def running(self) -> tvs.TvSession:
        session = self.make(hdmi_check=self.port)
        session.start()
        session.step(0.0, [])
        self.looks = 0
        return session

    def quits_politely(self) -> None:
        def quit_on_request(data: bytes) -> None:
            if data == b"QUIT":
                self.popen.last.returncode = 0

        self.udp.on_send = quit_on_request

    def steps(self, session: tvs.TvSession, start: float, until: float) -> tvs.TvStep:
        now = start
        step = session.step(now, [])
        while now < until and not step.finished:
            now += 0.25
            step = session.step(now, [])
        return step

    def test_unplugging_closes_the_game_the_polite_way_and_says_why(self) -> None:
        self.quits_politely()
        session = self.running()
        self.plugged = False
        step = self.steps(session, 1.0, 12.0)
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Mario Bros", "TV unplugged"), True, notice=True))
        self.assertIn(b"QUIT", self.udp.payloads())  # RetroArch writes its saves on this, not on a kill
        self.assertEqual(self.popen.last.signals, [])

    def test_one_look_without_a_tv_is_not_enough(self) -> None:
        session = self.running()
        self.plugged = False
        self.assertEqual(self.steps(session, 1.0, 7.75).frame.bottom, "Exit: Start + Select")
        self.assertNotIn(b"QUIT", self.udp.payloads())
        session.step(8.0, [])
        self.assertIn(b"QUIT", self.udp.payloads())

    def test_misses_with_the_tv_back_in_between_never_add_up(self) -> None:
        session = self.running()
        for look in range(1, 11):
            self.plugged = look % 2 == 0
            session.step(look * 4.0, [])
        self.assertNotIn(b"QUIT", self.udp.payloads())

    def test_the_port_is_read_every_four_seconds_not_at_every_step(self) -> None:
        session = self.running()
        self.steps(session, 0.25, 20.0)
        self.assertEqual(self.looks, 5)

    def test_a_game_that_dies_because_the_cable_went_says_so(self) -> None:
        session = self.running()
        self.plugged = False
        self.popen.last.returncode = 1  # before the next look, and soon after the start
        step = session.step(0.5, [])
        self.assertEqual(step.frame, TwoLineFrame("Mario Bros", "TV unplugged"))
        self.assertTrue(step.notice)

    def test_a_game_that_ends_with_the_tv_there_says_finished(self) -> None:
        session = self.running()
        self.popen.last.returncode = 0
        step = session.step(10.0, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Mario Bros", "Finished"), True))


class ExitHintTests(SessionCase):
    ADDRESS = ("127.0.0.1", 55355)

    def run_steps(self, session: tvs.TvSession, until: float, interval: float = 0.25, start: float = 0.0) -> None:
        now = start
        while now <= until + 1e-9:
            session.step(now, [])
            now += interval

    def test_the_status_is_polled_until_content_is_loaded(self) -> None:
        session = self.make()
        session.start()
        self.run_steps(session, 3.0)
        polls = [data for data in self.udp.payloads() if data == b"GET_STATUS"]
        self.assertEqual(len(polls), 4)  # at 0, 1, 2 and 3 seconds
        self.assertEqual([data for data in self.udp.payloads() if data.startswith(b"SHOW_MSG")], [])

    def test_the_hint_is_shown_twice_once_the_game_runs(self) -> None:
        session = self.make()
        session.start()
        self.run_steps(session, 1.0)
        self.udp.replies.append(b"GET_STATUS PLAYING nes,Mario Bros,crc32=00000000")
        self.run_steps(session, 20.0, start=1.25)
        shown = [(data, address) for data, address in self.udp.sent if data.startswith(b"SHOW_MSG")]
        self.assertEqual(shown, [(b"SHOW_MSG Exit: hold Start + Select", self.ADDRESS)] * 2)
        polls_after = [data for data in self.udp.payloads() if data == b"GET_STATUS"]
        self.assertEqual(len(polls_after), 2)  # 0 s and 1 s; none once it was playing

    def test_the_hint_times_follow_the_first_playing_reply(self) -> None:
        session = self.make()
        session.start()
        self.run_steps(session, 2.0)
        self.udp.replies.append(b"GET_STATUS PAUSED nes,Mario Bros,crc32=00000000")
        times = []
        now = 2.25
        while now < 14.0:
            before = len([d for d in self.udp.payloads() if d.startswith(b"SHOW_MSG")])
            session.step(now, [])
            if len([d for d in self.udp.payloads() if d.startswith(b"SHOW_MSG")]) > before:
                times.append(now)
            now += 0.25
        self.assertEqual(times, [2.75, 10.25])  # reply seen at 2.25: +0.5 s and +8 s

    def test_contentless_replies_do_not_count(self) -> None:
        session = self.make()
        session.start()
        self.udp.replies.extend([b"GET_STATUS CONTENTLESS", b"garbage"])
        self.run_steps(session, 5.0)
        self.assertEqual([d for d in self.udp.payloads() if d.startswith(b"SHOW_MSG")], [])

    def test_if_no_status_ever_arrives_the_hint_is_sent_blindly_after_twelve_seconds(self) -> None:
        session = self.make()
        session.start()
        self.run_steps(session, 11.75)
        self.assertEqual([d for d in self.udp.payloads() if d.startswith(b"SHOW_MSG")], [])
        self.run_steps(session, 30.0, start=12.0)
        shown = [d for d in self.udp.payloads() if d.startswith(b"SHOW_MSG")]
        self.assertEqual(len(shown), 2)

    def test_a_closed_port_does_not_matter(self) -> None:
        self.udp.send_error = ConnectionRefusedError()
        session = self.make()
        session.start()
        self.run_steps(session, 20.0)  # no exception

    def test_without_a_udp_socket_the_game_still_runs_and_stops_by_signal(self) -> None:
        def broken() -> Any:
            raise OSError("no sockets")

        with self.assertLogs("playbox.tv_session", level="WARNING"):
            session = self.make(udp_factory=broken)
            session.start()
        self.run_steps(session, 15.0)
        session.stop()
        self.assertEqual(self.popen.last.signals, ["terminate"])  # no polite quit possible: straight to SIGTERM


class GameStopTests(SessionCase):
    def test_select_held_stops_the_game_without_blocking(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        step = session.step(10.0, [InputEvent("nav_hold")])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Mario Bros", "Stopping..."), False))
        self.assertEqual(self.udp.payloads().count(b"QUIT"), 1)
        self.assertEqual(self.popen.last.signals, [])

    def test_the_game_that_obeys_quit_ends_the_session(self) -> None:
        session = self.make()
        session.start()
        self.udp.on_send = lambda data: setattr(self.popen.last, "returncode", 0) if data == b"QUIT" else None
        session.step(0.0, [])
        step = session.step(5.0, [InputEvent("nav_hold")])
        self.assertTrue(step.finished)  # it exited as soon as the quit went out
        self.assertEqual(step.frame, TwoLineFrame("Mario Bros", "Stopped"))
        self.assertEqual(self.popen.last.signals, [])

    def test_escalation_quit_then_sigterm_after_three_seconds_then_sigkill_two_seconds_later(self) -> None:
        self.popen.exits_on = {"kill"}  # a game that ignores both quit and SIGTERM
        session = self.make()
        session.start()
        session.step(0.0, [])
        results = {}
        now = 50.0
        step = session.step(now, [InputEvent("nav_hold")])
        while not step.finished and now < 60:
            signals_before = list(self.popen.last.signals)
            now += 0.25
            step = session.step(now, [])
            if self.popen.last.signals != signals_before:
                results[self.popen.last.signals[-1]] = now
        self.assertEqual(self.popen.last.signals, ["terminate", "kill"])
        self.assertEqual(results, {"terminate": 53.0, "kill": 55.0})
        self.assertEqual(self.udp.payloads().count(b"QUIT"), 2)  # a second one half a second later, then silence
        self.assertTrue(step.finished)
        self.assertEqual(step.frame, TwoLineFrame("Mario Bros", "Stopped"))

    def test_a_game_that_exits_on_sigterm_is_not_killed(self) -> None:
        self.popen.exits_on = {"terminate", "kill"}
        session = self.make()
        session.start()
        session.step(0.0, [])
        session.step(10.0, [InputEvent("nav_hold")])
        for now in (10.25, 10.5, 11.0, 12.0, 13.0, 13.25):
            step = session.step(now, [])
        self.assertTrue(step.finished)
        self.assertEqual(self.popen.last.signals, ["terminate"])

    def test_stop_blocks_until_the_ladder_has_run_and_orders_the_signals(self) -> None:
        self.popen.exits_on = {"kill"}
        session = self.make()
        session.start()
        began = self.clock.now
        session.stop()
        process = self.popen.last
        self.assertEqual(process.signals, ["terminate", "kill"])
        self.assertAlmostEqual(process.signal_times["terminate"] - began, 3.0, delta=0.1)
        self.assertAlmostEqual(process.signal_times["kill"] - began, 5.0, delta=0.1)
        self.assertEqual(self.udp.payloads().count(b"QUIT"), 2)
        self.assertTrue(self.udp.closed)

    def test_stop_asks_nicely_first_and_leaves_a_game_that_quits_alone(self) -> None:
        self.udp.on_send = lambda data: setattr(self.popen.last, "returncode", 0) if data == b"QUIT" else None
        session = self.make()
        session.start()
        session.stop()
        self.assertEqual(self.popen.last.signals, [])
        self.assertEqual(self.udp.payloads(), [b"QUIT"])

    def test_stop_gives_up_on_a_process_that_survives_everything(self) -> None:
        self.popen.exits_on = set()
        session = self.make()
        session.start()
        began = self.clock.now
        with self.assertLogs("playbox.tv_session", level="WARNING"):
            session.stop()
        self.assertLess(self.clock.now - began, 8.0)
        self.assertEqual(self.popen.last.signals, ["terminate", "kill"])
        self.popen.last.returncode = -9  # so tearDown's stop() has nothing left to do

    def test_stop_is_idempotent(self) -> None:
        session = self.make()
        session.start()
        session.stop()
        signals = list(self.popen.last.signals)
        sent = list(self.udp.sent)
        session.stop()
        session.stop()
        self.assertEqual(self.popen.last.signals, signals)
        self.assertEqual(self.udp.sent, sent)

    def test_stop_before_start_is_harmless(self) -> None:
        self.make().stop()

    def test_stop_after_the_game_ended_signals_nothing(self) -> None:
        session = self.make()
        session.start()
        self.popen.last.returncode = 0
        self.assertTrue(session.step(5.0, []).finished)
        session.stop()
        self.assertEqual(self.popen.last.signals, [])
        self.assertEqual(self.udp.payloads().count(b"QUIT"), 0)

    def test_stop_in_the_middle_of_a_step_driven_stop_restarts_the_ladder_on_its_own_clock(self) -> None:
        self.popen.exits_on = {"kill"}
        session = self.make()
        session.start()
        session.step(9000.0, [InputEvent("nav_hold")])  # the service's clock is a different one
        began = self.clock.now
        session.stop()
        self.assertAlmostEqual(self.popen.last.signal_times["terminate"] - began, 3.0, delta=0.1)

    def test_the_log_file_is_closed_when_the_session_is_cleaned_up(self) -> None:
        session = self.make()
        session.start()
        handle = self.popen.last.kwargs["stdout"]
        session.stop()
        self.assertTrue(handle.closed)


class GameExitTests(SessionCase):
    def test_a_game_that_ends_by_itself_finishes_the_session(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        self.popen.last.returncode = 0
        step = session.step(300.0, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Mario Bros", "Finished"), True))

    def test_the_player_quitting_with_start_select_looks_the_same(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        self.popen.last.returncode = 0  # RetroArch handled its own quit combo
        self.assertTrue(session.step(42.0, []).finished)

    def test_a_failure_within_three_seconds_is_a_game_that_will_not_start(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        self.popen.last.returncode = 1
        step = session.step(2.75, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Game won't start", "See the log"), True))

    def test_a_failure_right_at_the_first_step_counts_too(self) -> None:
        session = self.make()
        session.start()
        self.popen.last.returncode = 3
        step = session.step(500.0, [])
        self.assertEqual(step.frame, TwoLineFrame("Game won't start", "See the log"))

    def test_a_failure_later_is_just_the_end(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        self.popen.last.returncode = 139  # a crash after a minute of play
        step = session.step(60.0, [])
        self.assertEqual(step, tvs.TvStep(TwoLineFrame("Mario Bros", "Finished"), True))

    def test_the_end_is_remembered_and_cleans_up(self) -> None:
        session = self.make()
        session.start()
        session.step(0.0, [])
        handle = self.popen.last.kwargs["stdout"]
        self.popen.last.returncode = 0
        first = session.step(1.0, [])
        again = session.step(2.0, [InputEvent("nav_hold")])
        self.assertEqual(first, again)
        self.assertTrue(handle.closed)
        self.assertTrue(self.udp.closed)

    def test_a_nonzero_exit_after_our_own_stop_is_not_a_failed_start(self) -> None:
        session = self.make()
        session.start()
        step = session.step(0.0, [InputEvent("nav_hold")])
        self.assertFalse(step.finished)
        self.popen.last.returncode = -15
        step = session.step(0.5, [])
        self.assertEqual(step.frame, TwoLineFrame("Mario Bros", "Stopped"))

    def test_a_step_before_start_is_a_finished_session(self) -> None:
        step = self.make().step(0.0, [])
        self.assertTrue(step.finished)


class CreateSessionTests(SessionCase):
    def test_a_game_item_makes_a_game_session(self) -> None:
        self.assertIsInstance(self.make(), tvs.GameSession)

    def test_a_video_item_makes_a_video_session(self) -> None:
        item = TvItem("video", "", "Movie", str(self.rom))
        session = tvs.create_session(item, popen=self.popen)
        self.assertIsInstance(session, tvs.VideoSession)
        self.assertEqual((session.kind, session.title), ("video", "Movie"))

    def test_an_unknown_kind_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            tvs.create_session(TvItem("music", "", "Song", "/x"))

    def test_an_option_the_kind_does_not_have_is_an_error_not_silently_dropped(self) -> None:
        with self.assertRaises(TypeError):
            tvs.create_session(self.item, gamepad_factory=lambda put: None)

    def test_the_state_folder_follows_the_environment(self) -> None:
        folder = self.tmp / "elsewhere"
        session = self.make(state_dir=None, environ={tvs.STATE_DIR_ENV: str(folder)})
        self.assertEqual(session.tv_dir(), folder / "tv")

    def test_the_session_has_the_interface_the_service_uses(self) -> None:
        for name in ("kind", "title", "start", "step", "stop"):
            self.assertTrue(hasattr(tvs.TvSession, name), name)
        step = tvs.TvStep(TwoLineFrame("a", "b"))
        self.assertFalse(step.finished)
        self.assertTrue(issubclass(tvs.TvStartError, RuntimeError))


if __name__ == "__main__":
    unittest.main()
