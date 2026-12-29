from __future__ import annotations

import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from playbox import audio
from playbox.audio import (
    BOOT_CHIME_SAMPLE_RATE,
    CONTROL_CLICK_LEVEL,
    change_volume,
    control_click_level,
    ensure_boot_chime_wav,
    parse_amixer_volume,
    parse_pactl_muted,
    parse_pactl_volume,
    output_level,
    parse_wpctl_volume,
    play_control_click,
    step_volume,
    toggle_mute,
)


class FakeRunner:
    def __init__(self, stdout: str = "", fail_prefixes: tuple[tuple[str, ...], ...] = ()) -> None:
        self.stdout = stdout
        self.fail_prefixes = fail_prefixes
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(args)
        for prefix in self.fail_prefixes:
            if tuple(args[: len(prefix)]) == prefix:
                raise subprocess.CalledProcessError(returncode=1, cmd=args, stderr="not available")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout=self.stdout, stderr="")


class SoftwareVolumeTest(unittest.TestCase):
    def test_turning_down_passes_through_two_quiet_levels_before_silence(self) -> None:
        percent, seen = 15, []
        for _ in range(6):
            percent = step_volume(percent, -1)
            seen.append(percent)
        self.assertEqual(seen, [10, 5, 2, 1, 0, 0])

    def test_turning_up_from_silence_takes_the_same_levels(self) -> None:
        percent, seen = 0, []
        for _ in range(4):
            percent = step_volume(percent, 1)
            seen.append(percent)
        self.assertEqual(seen, [1, 2, 5, 10])

    def test_several_detents_at_once_move_as_far_as_one_at_a_time(self) -> None:
        self.assertEqual(step_volume(10, -2), 2)
        self.assertEqual(step_volume(0, 3), 5)
        self.assertEqual(step_volume(95, 5), 100)

    def test_a_level_set_from_the_setup_page_steps_as_before(self) -> None:
        self.assertEqual(step_volume(37, -1), 32)
        self.assertEqual(step_volume(37, 1), 42)
        self.assertEqual(step_volume(8, -1), 5)
        self.assertEqual(step_volume(3, 1), 5)

    def test_the_quiet_level_is_ten_decibels_under_five_percent(self) -> None:
        self.assertAlmostEqual(20 * math.log10(output_level(2) / output_level(5)), -10, delta=0.2)

    def test_from_five_percent_up_the_level_is_unchanged(self) -> None:
        for percent in (5, 10, 50, 100):
            self.assertAlmostEqual(output_level(percent), percent / 100)

    def test_every_percent_is_louder_than_the_one_below(self) -> None:
        levels = [output_level(percent) for percent in range(101)]
        self.assertEqual(levels[0], 0)
        self.assertTrue(all(low < high for low, high in zip(levels, levels[1:])))


def peak(path: Path) -> int:
    """The loudest sample in a 16-bit mono WAV."""
    with wave.open(str(path), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
    return max(abs(int.from_bytes(frames[i : i + 2], "little", signed=True)) for i in range(0, len(frames), 2))


class QuietSoundsTest(unittest.TestCase):
    """The knob click follows the volume, and the boot chime is half as loud as it was."""

    def click(self, percent: int) -> int:
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(audio, "CONTROL_CLICK_WAV_PATH", Path(directory) / "click.wav"):
                with patch.object(audio.subprocess, "Popen") as popen:
                    play_control_click(percent)
            if not popen.called:
                return 0
            return peak(Path(popen.call_args.args[0][-1]))

    def test_the_click_gets_quieter_with_the_volume(self) -> None:
        peaks = [self.click(percent) for percent in (50, 20, 10, 5, 2, 1)]
        self.assertEqual(peaks, sorted(peaks, reverse=True))
        self.assertEqual(len(set(peaks)), 6)
        self.assertGreater(peaks[-1], 0)

    def test_the_click_follows_the_book_below_half_volume(self) -> None:
        for percent in (25, 10, 5, 2):
            self.assertAlmostEqual(control_click_level(percent) / control_click_level(50), output_level(percent) / output_level(50))

    def test_the_click_is_never_louder_than_it_was(self) -> None:
        self.assertEqual(control_click_level(50), CONTROL_CLICK_LEVEL)
        self.assertEqual(self.click(100), self.click(50))

    def test_silent_volume_has_no_click(self) -> None:
        self.assertEqual(self.click(0), 0)

    def test_the_boot_chime_is_ten_decibels_under_what_it_was(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chime.wav"
            ensure_boot_chime_wav(path)
            loudest = peak(path)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chime.wav"
            with patch.object(audio, "BOOT_CHIME_LEVEL", 0.13):
                ensure_boot_chime_wav(path)
            before = peak(path)
        self.assertAlmostEqual(20 * math.log10(loudest / before), -10, delta=0.2)


class AudioTest(unittest.TestCase):
    def test_boot_chime_is_a_short_nonempty_mono_wav(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "boot-chime.wav"

            ensure_boot_chime_wav(path)

            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), BOOT_CHIME_SAMPLE_RATE)
                self.assertGreater(wav.getnframes(), BOOT_CHIME_SAMPLE_RATE // 2)
                self.assertLess(wav.getnframes(), BOOT_CHIME_SAMPLE_RATE)
                self.assertTrue(any(wav.readframes(wav.getnframes())))

    def test_parse_amixer_volume_reads_last_percent_and_mute_state(self) -> None:
        output = "Front Left: Playback 65 [65%] [on]\nFront Right: Playback 65 [65%] [off]\n"

        state = parse_amixer_volume(output)

        self.assertEqual(state.percent, 65)
        self.assertTrue(state.muted)

    def test_parse_wpctl_volume_reads_percent_and_mute_state(self) -> None:
        state = parse_wpctl_volume("Volume: 0.42 [MUTED]\n")

        self.assertEqual(state.percent, 42)
        self.assertTrue(state.muted)

    def test_parse_pactl_volume_and_mute(self) -> None:
        state = parse_pactl_volume("Volume: front-left: 49152 / 75% / -8.00 dB\n")

        self.assertEqual(state.percent, 75)
        self.assertTrue(parse_pactl_muted("Mute: yes\n"))

    def test_change_volume_prefers_wpctl(self) -> None:
        runner = FakeRunner("Volume: 0.55\n")

        state = change_volume(2, runner=runner)

        self.assertEqual(
            runner.calls[0],
            ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"],
        )
        self.assertEqual(state.percent, 55)

    def test_change_volume_falls_back_to_amixer_step_and_unmute(self) -> None:
        runner = FakeRunner(
            "Front Left: Playback 55 [55%] [on]\n",
            fail_prefixes=(("wpctl",), ("pactl",)),
        )

        state = change_volume(2, controls=("Master",), runner=runner)

        self.assertIn(["amixer", "sset", "Master", "10%+", "unmute"], runner.calls)
        self.assertIn(["amixer", "sget", "Master"], runner.calls)
        self.assertEqual(state.percent, 55)

    def test_toggle_mute_falls_back_to_amixer_toggle(self) -> None:
        runner = FakeRunner(
            "Front Left: Playback 50 [50%] [off]\n",
            fail_prefixes=(("wpctl",), ("pactl",)),
        )

        state = toggle_mute(controls=("Master",), runner=runner)

        self.assertIn(["amixer", "sset", "Master", "toggle"], runner.calls)
        self.assertTrue(state.muted)


if __name__ == "__main__":
    unittest.main()
