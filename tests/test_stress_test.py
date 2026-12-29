from __future__ import annotations

import io
import json
import os
import queue
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playbox import stress_test as st
from playbox.diagnostics import LoopStats
from playbox.player_control import WebPlayerStatus
from playbox.stress_test import (
    FAIL,
    PASS,
    SKIP,
    WARN,
    AudioToolError,
    Options,
    Paths,
    Sample,
    Sampler,
)

HZ = 100


class FakeProc:
    """A /proc and /sys tree on disk that a test can move forward in time."""

    def __init__(self, root: Path, cores: int = 1) -> None:
        self.root = root
        self.proc = root / "proc"
        self.cores = cores
        # user nice system idle iowait irq softirq steal, per core
        self.cpu = [[0] * 8 for _ in range(cores)]
        self.processes: dict[int, dict] = {}
        self.meminfo = {"MemTotal": 480_000, "MemAvailable": 300_000, "SwapTotal": 102_400, "SwapFree": 102_400}
        self.temperature_millidegrees = 52_000
        self.throttled_hex = "0"
        self.proc.mkdir(parents=True)
        self.write()

    @property
    def paths(self) -> Paths:
        return Paths(proc=self.proc, thermal=self.root / "temp", throttled=self.root / "throttled")

    def add_process(self, pid: int, comm: str, cmdline: list[str], threads: dict[int, str] | None = None) -> None:
        self.processes[pid] = {"comm": comm, "cmdline": cmdline, "ticks": 0, "threads": {tid: [name, 0] for tid, name in (threads or {}).items()}}

    def burn(self, pid: int, ticks: int, thread: int | None = None) -> None:
        process = self.processes[pid]
        process["ticks"] += ticks
        if thread is not None:
            process["threads"][thread][1] += ticks

    def advance(self, seconds: float, busy: float = 0.0, softirq: float = 0.0, iowait: float = 0.0) -> None:
        ticks = int(seconds * HZ)
        for core in self.cpu:
            soft = int(ticks * softirq)
            wait = int(ticks * iowait)
            used = int(ticks * busy)
            core[0] += used - soft
            core[6] += soft
            core[4] += wait
            core[3] += ticks - used - wait

    @staticmethod
    def stat_line(pid: int, comm: str, ticks: int) -> str:
        return f"{pid} ({comm}) S 1 1 1 0 -1 0 0 0 0 0 {ticks} 0 0 0 20 0 1 0 100 1000 100\n"

    def write(self) -> None:
        total = [sum(column) for column in zip(*self.cpu)]
        lines = ["cpu  " + " ".join(str(value) for value in total) + " 0 0"]
        lines += [f"cpu{index}  " + " ".join(str(value) for value in core) + " 0 0" for index, core in enumerate(self.cpu)]
        lines += ["intr 12345", "ctxt 999"]
        (self.proc / "stat").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (self.proc / "meminfo").write_text("".join(f"{key}:   {value} kB\n" for key, value in self.meminfo.items()), encoding="utf-8")
        (self.proc / "loadavg").write_text("0.52 0.40 0.30 1/100 1234\n", encoding="utf-8")
        (self.root / "temp").write_text(f"{self.temperature_millidegrees}\n", encoding="utf-8")
        (self.root / "throttled").write_text(f"{self.throttled_hex}\n", encoding="utf-8")
        for pid, process in self.processes.items():
            directory = self.proc / str(pid)
            (directory / "task").mkdir(parents=True, exist_ok=True)
            (directory / "stat").write_text(self.stat_line(pid, process["comm"], process["ticks"]), encoding="utf-8")
            (directory / "cmdline").write_bytes("\0".join(process["cmdline"]).encode() + (b"\0" if process["cmdline"] else b""))
            for tid, (name, ticks) in process["threads"].items():
                task = directory / "task" / str(tid)
                task.mkdir(exist_ok=True)
                (task / "stat").write_text(self.stat_line(tid, name, ticks), encoding="utf-8")


def sample(**changes) -> Sample:
    values = dict(
        at=0.0,
        wall=1000.0,
        core_busy=[40.0],
        busy=40.0,
        iowait=0.0,
        softirq=1.0,
        load1=0.5,
        mem_available_mb=250.0,
        swap_used_mb=0.0,
        temp_c=55.0,
        throttled=0,
        processes={},
        display_threads={},
        is_playing=True,
        position=100.0,
        status_updated_at=1000.0,
    )
    values.update(changes)
    return Sample(**values)


class ReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeProc(Path(self.tmp.name), cores=2)

    def test_cpu_lines_are_read_for_the_board_and_each_core(self) -> None:
        self.fake.advance(10, busy=0.5, softirq=0.1, iowait=0.2)
        self.fake.write()

        times = st.read_cpu_times(self.fake.proc)

        self.assertEqual(sorted(times), ["cpu", "cpu0", "cpu1"])
        self.assertEqual(times["cpu0"].total, 1000)
        self.assertEqual(times["cpu0"].softirq, 100)
        self.assertEqual(times["cpu"].total, 2000)

    def test_waiting_for_storage_counts_as_spare_not_busy(self) -> None:
        before = st.CpuTimes(total=1000, idle=400, iowait=100, softirq=20)
        after = st.CpuTimes(total=2000, idle=700, iowait=300, softirq=70)

        busy, iowait, softirq = st.cpu_shares(before, after)

        self.assertAlmostEqual(busy, 50.0)  # 1000 ticks passed, 300 idle + 200 waiting
        self.assertAlmostEqual(iowait, 20.0)
        self.assertAlmostEqual(softirq, 5.0)

    def test_no_time_passing_is_no_load(self) -> None:
        same = st.CpuTimes(100, 50, 0, 0)

        self.assertEqual(st.cpu_shares(same, same), (0.0, 0.0, 0.0))

    def test_stat_names_with_spaces_and_brackets_do_not_confuse_the_fields(self) -> None:
        line = "4321 (my (odd) name) S 1 1 1 0 -1 0 0 0 0 0 150 25 0 0 20 0 1"

        self.assertEqual(st.parse_stat(line), ("my (odd) name", 175))

    def test_labels_name_the_python_module_or_script(self) -> None:
        self.assertEqual(st.process_label("/usr/bin/python3\0-m\0playbox.display_service\0--x\0", "python3"), "playbox.display_service")
        self.assertEqual(st.process_label("/usr/bin/python3\0-u\0/home/playbox/tool.py\0", "python3"), "tool.py")
        self.assertEqual(st.process_label("/usr/sbin/NetworkManager\0--no-daemon\0", "NetworkManager"), "NetworkManager")
        self.assertEqual(st.process_label("", "ksoftirqd/0"), "[ksoftirqd/0]")

    def test_processes_are_read_with_their_labels_and_pid_reuse_is_noticed(self) -> None:
        self.fake.add_process(10, "python3", ["/usr/bin/python3", "-m", "playbox.display_service"])
        self.fake.add_process(11, "NetworkManager", ["/usr/sbin/NetworkManager"])
        self.fake.burn(10, 250)
        self.fake.write()
        labels: dict = {}

        found = st.read_process_ticks(self.fake.proc, labels)

        self.assertEqual(found[10], ("playbox.display_service", 250))
        self.assertEqual(found[11][0], "NetworkManager")
        self.fake.processes[10]["comm"] = "newcomer"
        self.fake.processes[10]["cmdline"] = ["/bin/newcomer"]
        self.fake.write()
        self.assertEqual(st.read_process_ticks(self.fake.proc, labels)[10][0], "newcomer")

    def test_threads_are_grouped_into_audio_pipeline_and_python(self) -> None:
        for name in ("queue0:src", "multiqueue0:src", "avdec_mp3float0", "alsasink0:sink", "decodebin3-0"):
            self.assertEqual(st.thread_group(name), "audio pipeline", name)
        self.assertEqual(st.thread_group("python3"), "python")
        self.assertEqual(st.thread_group("gmain"), "other")

    def test_memory_temperature_and_throttle_readings(self) -> None:
        self.assertEqual(st.read_meminfo(self.fake.proc)["MemAvailable"], 300_000)
        self.assertEqual(st.read_temperature(self.fake.paths.thermal), 52.0)
        self.fake.throttled_hex = "50005"
        self.fake.write()
        self.assertEqual(st.read_throttled(self.fake.paths.throttled), 0x50005)
        self.assertIsNone(st.read_temperature(self.fake.root / "missing"))

    def test_throttle_flags_fall_back_to_vcgencmd(self) -> None:
        runner = lambda *args, **kwargs: SimpleNamespace(stdout="throttled=0x50000\n")  # noqa: E731

        value = st.read_throttled(Path("/nonexistent/get_throttled"), runner=runner, which=lambda name: "/usr/bin/vcgencmd")

        self.assertEqual(value, 0x50000)
        self.assertIsNone(st.read_throttled(Path("/nonexistent/get_throttled"), which=lambda name: None))

    def test_throttle_flags_are_described(self) -> None:
        self.assertEqual(st.describe_throttled(0), [])
        self.assertEqual(st.describe_throttled(0x50005), ["under-voltage now", "throttled now", "under-voltage has occurred", "throttling has occurred"])


class SamplerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeProc(Path(self.tmp.name), cores=1)
        self.fake.add_process(10, "python3", ["python3", "-m", "playbox.display_service"], threads={10: "python3", 11: "queue0:src", 12: "avdec_mp3float0"})
        self.fake.add_process(11, "NetworkManager", ["/usr/sbin/NetworkManager"])
        self.fake.write()
        self.status = WebPlayerStatus(title="Book", is_playing=True, current_time=100.0, updated_at=1000.0)
        self.sampler = Sampler(self.fake.paths, HZ, lambda: self.status, lambda: 1005.0)

    def test_the_first_reading_is_only_a_starting_point(self) -> None:
        self.assertIsNone(self.sampler.sample(0.0))

    def test_a_sample_shows_cpu_processes_threads_memory_and_playback(self) -> None:
        self.sampler.sample(0.0)
        self.fake.advance(5.0, busy=0.4, softirq=0.1, iowait=0.05)
        self.fake.burn(10, 150, thread=10)  # python
        self.fake.burn(10, 50, thread=11)  # audio pipeline
        self.fake.burn(10, 20, thread=12)  # audio pipeline
        self.fake.burn(11, 25)
        self.fake.processes[10]["ticks"] = 220
        self.fake.write()

        result = self.sampler.sample(5.0)

        self.assertAlmostEqual(result.busy, 40.0 + 0.0, delta=1.0)
        self.assertAlmostEqual(result.softirq, 10.0, delta=1.0)
        self.assertAlmostEqual(result.iowait, 5.0, delta=1.0)
        self.assertAlmostEqual(result.processes["playbox.display_service"], 44.0, delta=0.1)
        self.assertAlmostEqual(result.processes["NetworkManager"], 5.0, delta=0.1)
        self.assertAlmostEqual(result.display_threads["python"], 30.0, delta=0.1)
        self.assertAlmostEqual(result.display_threads["audio pipeline"], 14.0, delta=0.1)
        self.assertAlmostEqual(result.mem_available_mb, 300_000 / 1024, delta=0.1)
        self.assertEqual(result.swap_used_mb, 0.0)
        self.assertEqual((result.temp_c, result.throttled, result.load1), (52.0, 0, 0.52))
        self.assertEqual((result.is_playing, result.position, result.wall), (True, 100.0, 1005.0))

    def test_a_process_that_started_during_the_interval_is_not_counted_against_nothing(self) -> None:
        self.sampler.sample(0.0)
        self.fake.add_process(12, "python3", ["python3", "late.py"])
        self.fake.burn(12, 400)
        self.fake.advance(5.0, busy=0.4)
        self.fake.write()

        result = self.sampler.sample(5.0)

        self.assertNotIn("late.py", result.processes)

    def test_each_core_is_reported(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake = FakeProc(Path(tmp.name), cores=4)
        sampler = Sampler(fake.paths, HZ, lambda: WebPlayerStatus(), lambda: 0.0)
        sampler.sample(0.0)
        fake.cpu[0][0] += 450
        fake.cpu[0][3] += 50
        for core in fake.cpu[1:]:
            core[3] += 500
        fake.write()

        result = sampler.sample(5.0)

        self.assertEqual(len(result.core_busy), 4)
        self.assertAlmostEqual(result.core_busy[0], 90.0, delta=0.5)
        self.assertAlmostEqual(result.busy, 22.5, delta=0.5)


class CheckTest(unittest.TestCase):
    def test_cpu_headroom_limits(self) -> None:
        self.assertEqual(st.check_cpu([sample(core_busy=[60.0])]).status, PASS)
        self.assertEqual(st.check_cpu([sample(core_busy=[80.0])]).status, WARN)
        self.assertEqual(st.check_cpu([sample(core_busy=[95.0])]).status, FAIL)
        self.assertEqual(st.check_cpu([]).status, SKIP)

    def test_cpu_check_looks_at_the_busiest_core(self) -> None:
        result = st.check_cpu([sample(core_busy=[95.0, 5.0, 5.0, 5.0], busy=27.5)])

        self.assertEqual(result.status, FAIL)

    def test_waiting_on_the_card_is_called_out(self) -> None:
        result = st.check_cpu([sample(core_busy=[40.0], iowait=30.0)])

        self.assertEqual(result.status, WARN)
        self.assertIn("SD card", result.advice)

    def test_scheduling_delay_limits(self) -> None:
        good = [1.0] * 1000
        self.assertEqual(st.check_jitter(good).status, PASS)
        self.assertEqual(st.check_jitter(good + [200.0]).status, WARN)
        self.assertEqual(st.check_jitter(good + [500.0]).status, FAIL)
        self.assertEqual(st.check_jitter([60.0] * 1000).status, WARN)  # steadily late is not smooth either
        self.assertEqual(st.check_jitter(None).status, SKIP)

    def loop(self, p95: float, worst: float) -> LoopStats:
        return LoopStats(updated_at=1.0, window_seconds=5.0, iterations=20, avg_ms=250.0, p95_ms=p95, max_ms=worst)

    def test_display_loop_limits(self) -> None:
        self.assertEqual(st.check_ui_loop([self.loop(300, 600)]).status, PASS)
        self.assertEqual(st.check_ui_loop([self.loop(300, 600), self.loop(800, 2000)]).status, WARN)
        self.assertEqual(st.check_ui_loop([self.loop(1500, 2000)]).status, FAIL)
        self.assertEqual(st.check_ui_loop([]).status, SKIP)

    def playing(self, seconds: int, rate: float = 1.0, **changes) -> list[Sample]:
        return [
            sample(at=float(second), wall=1000.0 + second, position=100.0 + second * rate, status_updated_at=1000.0 + second, **changes)
            for second in range(0, seconds, 5)
        ]

    def test_playback_that_keeps_real_time_passes(self) -> None:
        self.assertEqual(st.check_playback(self.playing(120)).status, PASS)

    def test_playback_that_falls_behind_is_caught(self) -> None:
        self.assertEqual(st.check_playback(self.playing(120, rate=0.93)).status, WARN)
        self.assertEqual(st.check_playback(self.playing(120, rate=0.5)).status, FAIL)

    def test_a_paused_player_means_the_test_did_not_test_playback(self) -> None:
        samples = self.playing(60)
        samples[3].is_playing = False

        self.assertEqual(st.check_playback(samples).status, FAIL)

    def test_a_display_service_that_stopped_publishing_is_caught(self) -> None:
        samples = self.playing(60)
        samples[-1].wall += 120

        result = st.check_playback(samples)

        self.assertEqual(result.status, FAIL)
        self.assertIn("stopped publishing", result.summary)

    def test_too_few_status_updates_is_not_a_verdict(self) -> None:
        self.assertEqual(st.check_playback(self.playing(5)).status, SKIP)

    def test_memory_limits(self) -> None:
        self.assertEqual(st.check_memory([sample(mem_available_mb=200.0)]).status, PASS)
        self.assertEqual(st.check_memory([sample(mem_available_mb=80.0)]).status, WARN)
        self.assertEqual(st.check_memory([sample(mem_available_mb=30.0)]).status, FAIL)
        self.assertEqual(st.check_memory([sample(mem_available_mb=200.0, swap_used_mb=150.0)]).status, WARN)
        self.assertEqual(st.check_memory([sample(mem_available_mb=None)]).status, SKIP)

    def test_temperature_limits(self) -> None:
        self.assertEqual(st.check_temperature([sample(temp_c=60.0)]).status, PASS)
        self.assertEqual(st.check_temperature([sample(temp_c=75.0)]).status, WARN)
        self.assertEqual(st.check_temperature([sample(temp_c=82.0)]).status, FAIL)
        self.assertEqual(st.check_temperature([sample(temp_c=None)]).status, SKIP)

    def test_under_voltage_is_a_failure_and_other_throttling_a_warning(self) -> None:
        self.assertEqual(st.check_throttling([sample(throttled=0)]).status, PASS)
        self.assertEqual(st.check_throttling([sample(throttled=0), sample(throttled=0x10000)]).status, FAIL)
        self.assertEqual(st.check_throttling([sample(throttled=0x40000)]).status, WARN)
        self.assertEqual(st.check_throttling([sample(throttled=None)]).status, SKIP)

    def test_wifi_query_limits(self) -> None:
        self.assertEqual(st.check_nmcli([(0.2, 0.1), (0.3, 0.1)]).status, PASS)
        self.assertEqual(st.check_nmcli([(0.8, 0.5)]).status, WARN)
        self.assertEqual(st.check_nmcli([(1.5, 0.9)]).status, FAIL)
        self.assertEqual(st.check_nmcli([]).status, SKIP)

    def test_setup_page_limits(self) -> None:
        self.assertEqual(st.check_web([0.4] * 20, 0).status, PASS)
        self.assertEqual(st.check_web([5.0] * 20, 0).status, WARN)
        self.assertEqual(st.check_web([0.4] * 20, 3).status, WARN)
        self.assertEqual(st.check_web([], 5).status, FAIL)
        self.assertEqual(st.check_web([], 0).status, SKIP)

    def test_the_overall_verdict_is_the_worst_check(self) -> None:
        passing, warning, failing, skipped = (st.Check("a", status, "") for status in (PASS, WARN, FAIL, SKIP))

        self.assertEqual(st.worst_status([passing, skipped]), PASS)
        self.assertEqual(st.worst_status([passing, warning]), WARN)
        self.assertEqual(st.worst_status([warning, failing, passing]), FAIL)


class ReportTest(unittest.TestCase):
    def build(self, samples: list[Sample]) -> st.Report:
        return st.build_report(
            samples, [1.0] * 500, [], [0.3] * 5, 0, [(0.2, 0.1)], {"bytes": 50_000_000, "seconds": 100.0, "errors": 0},
            15.0, ["playing: Book"], {"board": "Raspberry Pi Zero W", "cores": 1}, "2026-11-25 10:00:00",
        )

    def samples(self, busy: float = 40.0) -> list[Sample]:
        return [
            sample(
                at=float(second), wall=1000.0 + second, core_busy=[busy], busy=busy, position=100.0 + second, status_updated_at=1000.0 + second,
                processes={"playbox.display_service": 25.0, "NetworkManager": 3.0, "tool.py": 1.0},
                display_threads={"audio pipeline": 14.0, "python": 11.0},
            )
            for second in range(0, 120, 5)
        ]

    def test_a_comfortable_run_passes_and_accounts_for_the_cpu(self) -> None:
        report = self.build(self.samples(busy=40.0))

        self.assertEqual(report.verdict, PASS)
        self.assertEqual(report.cpu_by_process[0], ("playbox.display_service", 25.0))
        self.assertAlmostEqual(report.kernel_overhead, 40.0 - 29.0)
        self.assertEqual(report.display_threads["audio pipeline"], 14.0)

    def test_an_overloaded_run_fails(self) -> None:
        self.assertEqual(self.build(self.samples(busy=97.0)).verdict, FAIL)

    def test_the_text_report_says_what_happened_and_what_it_cannot_know(self) -> None:
        text = st.format_report(self.build(self.samples()))

        self.assertIn("PASS: this board handled the worst case", text)
        self.assertIn("CPU headroom", text)
        self.assertIn("audio pipeline 14.0%", text)
        self.assertIn("The download load moved 50 MB", text)
        self.assertIn("cannot hear the audio", text)

    def test_the_report_can_be_saved_as_json(self) -> None:
        data = self.build(self.samples()).as_dict()

        self.assertEqual(json.loads(json.dumps(data))["verdict"], PASS)
        self.assertEqual(data["checks"][0]["name"], "CPU headroom")


def mp3_frame(bitrate_index: int, rate_index: int = 0, version: int = 3, layer: int = 1, mode: int = 0) -> bytes:
    return bytes([0xFF, 0xE0 | (version << 3) | (layer << 1) | 1, (bitrate_index << 4) | (rate_index << 2), mode << 6]) + bytes(1000)


class AudioTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_bit_rate_is_read_from_the_first_frame(self) -> None:
        path = self.root / "a.mp3"
        path.write_bytes(mp3_frame(14))

        self.assertEqual(st.describe_mp3(path), {"bitrate_kbps": 320, "sample_rate": 44100, "channels": 2})

    def test_an_id3_tag_is_skipped(self) -> None:
        path = self.root / "tagged.mp3"
        tag = b"ID3\x04\x00\x00\x00\x00\x00\x20" + bytes(32)  # 32 bytes of tag, in sync-safe bytes
        path.write_bytes(tag + mp3_frame(9, rate_index=1))

        self.assertEqual(st.describe_mp3(path), {"bitrate_kbps": 128, "sample_rate": 48000, "channels": 2})

    def test_files_that_are_not_mpeg1_layer3_are_not_described(self) -> None:
        path = self.root / "other.mp3"
        path.write_bytes(mp3_frame(14, version=2))
        self.assertIsNone(st.describe_mp3(path))
        path.write_bytes(b"RIFF" + bytes(500))
        self.assertIsNone(st.describe_mp3(path))
        self.assertIsNone(st.describe_mp3(self.root / "missing.mp3"))

    def fake_encoder(self, calls: list):
        def run(command, **kwargs):
            calls.append(command)
            Path(command[-1]).write_bytes(mp3_frame(14) * 3)
            return SimpleNamespace(returncode=0, stderr="")

        return run

    def test_ffmpeg_makes_the_unit_which_is_repeated_to_the_length_asked_for(self) -> None:
        calls: list = []
        target = self.root / "media" / "stress.mp3"

        info = st.make_test_audio(target, minutes=5, runner=self.fake_encoder(calls), which=lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None, unit_seconds=60)

        command = calls[0]
        self.assertEqual(command[0], "ffmpeg")
        self.assertIn("320k", command)
        self.assertIn("anoisesrc=color=pink:amplitude=0.05:sample_rate=44100:duration=60", command)
        self.assertEqual(target.stat().st_size, len(mp3_frame(14)) * 3 * 5)
        self.assertEqual((info["bitrate_kbps"], info["minutes"]), (320, 5.0))
        self.assertEqual(sorted(path.name for path in target.parent.iterdir()), ["stress.mp3"])  # scratch files are gone

    def test_lame_is_used_when_ffmpeg_is_missing(self) -> None:
        calls: list = []
        target = self.root / "stress.mp3"

        st.make_test_audio(target, minutes=1, runner=self.fake_encoder(calls), which=lambda name: "/usr/bin/lame" if name == "lame" else None, unit_seconds=2)

        self.assertEqual(calls[0][:5], ["lame", "--silent", "-b", "320", "--cbr"])
        self.assertTrue(target.exists())
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["stress.mp3"])

    def test_without_an_encoder_it_says_how_to_make_the_file_elsewhere(self) -> None:
        with self.assertRaises(AudioToolError) as caught:
            st.make_test_audio(self.root / "stress.mp3", runner=self.fake_encoder([]), which=lambda name: None)

        self.assertIn("apt install lame", str(caught.exception))
        self.assertIn("anoisesrc", str(caught.exception))

    def test_an_encoder_that_fails_leaves_nothing_behind(self) -> None:
        def failing(command, **kwargs):
            return SimpleNamespace(returncode=1, stderr="no libmp3lame")

        with self.assertRaises(AudioToolError) as caught:
            st.make_test_audio(self.root / "stress.mp3", runner=failing, which=lambda name: "/usr/bin/ffmpeg")

        self.assertIn("no libmp3lame", str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])


class VirtualRun(unittest.TestCase):
    """The whole test, on a virtual clock and a fake /proc, with the load generators faked."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeProc(Path(self.tmp.name), cores=1)
        self.fake.add_process(10, "python3", ["python3", "-m", "playbox.display_service"], threads={10: "python3", 11: "queue0:src"})
        self.fake.write()
        self.now = 5000.0
        self.busy = 0.4
        self.position_rate = 1.0
        self.playing = True
        self.log: list[str] = []
        self.started: list = []

    def clock(self) -> float:
        return self.now

    def wall(self) -> float:
        return 1_700_000_000.0 + self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.fake.advance(seconds, busy=self.busy, softirq=0.05)
        self.fake.burn(10, int(seconds * HZ * 0.25), thread=11)
        self.fake.write()

    def status(self) -> WebPlayerStatus:
        return WebPlayerStatus(title="Stress", is_playing=self.playing, current_time=100.0 + (self.now - 5000.0) * self.position_rate, updated_at=self.wall())

    def options(self, **changes) -> Options:
        values = dict(minutes=15.0, interval=5.0, web_url="http://example.test/", wait_for_playback=0.0, paths=self.fake.paths)
        values.update(changes)
        return Options(**values)

    class FakeLoad:
        def __init__(self, result) -> None:
            self.result = result
            self.started = False
            self.finished = False

        def start(self) -> None:
            self.started = True

        def finish(self):
            self.finished = True
            return self.result

    def run_it(self, options: Options, **overrides):
        jitter = self.FakeLoad([1.0] * 3000)
        download = self.FakeLoad({"bytes": 90_000_000, "seconds": 900.0, "errors": 0})
        self.loads = (jitter, download)
        arguments = dict(
            status_loader=self.status,
            clock=self.clock,
            sleep=self.sleep,
            log=self.log.append,
            start_jitter=lambda: jitter,
            start_download=lambda opts: download,
            web_timer=lambda url: 0.4,
            nmcli_timer=lambda: (0.3, 0.2),
            loop_stats_loader=lambda: LoopStats(updated_at=self.now, window_seconds=5.0, iterations=20, avg_ms=260.0, p95_ms=300.0, max_ms=420.0),
            wall_clock=self.wall,
        )
        arguments.update(overrides)
        return st.run_stress_test(options, **arguments)

    def test_a_comfortable_board_passes(self) -> None:
        report = self.run_it(self.options(download_url="http://example.test/big.bin"))

        self.assertEqual(report.verdict, PASS, [(c.name, c.status, c.summary) for c in report.checks])
        self.assertEqual(report.minutes, 15.0)
        self.assertTrue(all(load.started and load.finished for load in self.loads))
        self.assertEqual(report.download["bytes"], 90_000_000)
        self.assertGreater(len(self.log), 150)  # a line every five seconds
        self.assertAlmostEqual(report.display_threads["audio pipeline"], 25.0, delta=1.0)

    def test_an_overloaded_board_fails(self) -> None:
        self.busy = 0.97

        report = self.run_it(self.options())

        self.assertEqual(report.verdict, FAIL)
        self.assertEqual({c.name: c.status for c in report.checks}["CPU headroom"], FAIL)

    def test_playback_that_stalls_fails(self) -> None:
        self.position_rate = 0.4

        report = self.run_it(self.options())

        self.assertEqual({c.name: c.status for c in report.checks}["Playback"], FAIL)

    def test_no_download_url_means_no_download_load(self) -> None:
        report = self.run_it(self.options(), start_download=lambda opts: self.fail("a download was started"))

        self.assertIsNone(report.download)
        self.assertTrue(any("no download load" in line for line in report.scenario))

    def test_not_playing_and_not_waiting_is_reported_as_a_failed_playback_check(self) -> None:
        self.playing = False

        report = self.run_it(self.options())

        self.assertEqual({c.name: c.status for c in report.checks}["Playback"], FAIL)

    def test_waiting_for_playback_gives_up_with_instructions(self) -> None:
        self.playing = False

        with self.assertRaises(st.NotReady) as caught:
            self.run_it(self.options(wait_for_playback=10.0))

        self.assertIn("Start a long book", str(caught.exception))

    def test_waiting_for_playback_starts_as_soon_as_something_plays(self) -> None:
        self.playing = False
        calls = {"count": 0}

        def sleep(seconds: float) -> None:
            calls["count"] += 1
            if calls["count"] == 3:
                self.playing = True
            VirtualRun.sleep(self, seconds)

        report = self.run_it(self.options(wait_for_playback=60.0, minutes=1.0), sleep=sleep)

        self.assertTrue(any(line.startswith("Waiting up to 60") for line in self.log))
        self.assertEqual(report.verdict, PASS, [(c.name, c.status, c.summary) for c in report.checks])

    def test_without_proc_it_says_so(self) -> None:
        with self.assertRaises(st.NotReady) as caught:
            self.run_it(self.options(paths=Paths(proc=Path(self.tmp.name) / "nowhere")))

        self.assertIn("needs Linux", str(caught.exception))

    def test_an_interrupt_still_produces_a_report(self) -> None:
        calls = {"count": 0}

        def sleep(seconds: float) -> None:
            calls["count"] += 1
            if calls["count"] == 20:
                raise KeyboardInterrupt
            VirtualRun.sleep(self, seconds)

        report = self.run_it(self.options(), sleep=sleep)

        self.assertTrue(any("Stopped early" in line for line in self.log))
        self.assertLess(report.minutes, 15.0)
        self.assertTrue(self.loads[0].finished)  # the scheduling probe was stopped and collected
        self.assertFalse(self.loads[1].started)  # no download was asked for

    def test_the_web_page_and_wifi_query_are_probed_on_their_own_schedules(self) -> None:
        web, wifi = [], []

        report = self.run_it(
            self.options(minutes=5.0),
            web_timer=lambda url: web.append(url) or 0.4,
            nmcli_timer=lambda: wifi.append(1) or (0.3, 0.2),
        )

        self.assertTrue(28 <= len(web) <= 31)  # every 10 s for 5 minutes
        self.assertTrue(9 <= len(wifi) <= 11)  # every 30 s
        self.assertEqual({c.name: c.status for c in report.checks}["Setup page"], PASS)

    def test_the_setup_page_can_be_left_out(self) -> None:
        report = self.run_it(self.options(web_url=""), web_timer=lambda url: self.fail("the setup page was fetched"))

        self.assertEqual({c.name: c.status for c in report.checks}["Setup page"], SKIP)


class LoadGeneratorTest(unittest.TestCase):
    def test_the_jitter_probe_collects_delays_until_stopped(self) -> None:
        stop = threading.Event()
        results: queue.Queue = queue.Queue()
        thread = threading.Thread(target=st.jitter_probe, args=(0.002, stop, results))
        thread.start()
        time.sleep(0.15)
        stop.set()
        thread.join(5)

        delays = results.get(timeout=5)
        self.assertGreater(len(delays), 10)
        self.assertTrue(all(delay >= 0.0 for delay in delays))

    def test_the_download_load_writes_to_disk_stays_small_and_cleans_up(self) -> None:
        payload = os.urandom(200_000)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with tempfile.TemporaryDirectory() as directory:
            stop = threading.Event()
            results: queue.Queue = queue.Queue()
            thread = threading.Thread(
                target=st.download_load,
                args=(f"http://127.0.0.1:{server.server_address[1]}/big.bin", directory, 0, 100_000, stop, results),
            )
            thread.start()
            time.sleep(0.6)
            sizes = []
            for part in Path(directory).glob(".stress-download-*.part"):
                try:
                    sizes.append(part.stat().st_size)
                except FileNotFoundError:  # it started over at that moment
                    pass
            stop.set()
            thread.join(10)

            outcome = results.get(timeout=5)
            self.assertGreater(outcome["bytes"], 200_000)  # it went round more than once
            self.assertEqual(outcome["errors"], 0)
            self.assertTrue(sizes)
            self.assertTrue(all(size <= 100_000 + st.DOWNLOAD_CHUNK_BYTES for size in sizes))
            self.assertEqual(list(Path(directory).iterdir()), [])  # the file is deleted at the end

    def test_a_download_that_cannot_connect_is_counted_not_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stop = threading.Event()
            results: queue.Queue = queue.Queue()
            with patch.object(st.time, "sleep", lambda seconds: stop.set()):
                st.download_load("http://127.0.0.1:1/none", directory, 0, 1000, stop, results)

            self.assertEqual(results.get(timeout=5)["errors"], 1)

    def test_timing_the_wifi_query_needs_nmcli(self) -> None:
        self.assertIsNone(st.time_nmcli(which=lambda name: None))

        timing = st.time_nmcli(runner=lambda *a, **k: SimpleNamespace(returncode=0), which=lambda name: "/usr/bin/nmcli")

        self.assertIsNotNone(timing)
        self.assertGreaterEqual(timing[0], 0.0)

    def test_an_unreachable_web_page_counts_as_a_failure(self) -> None:
        self.assertIsNone(st.time_web_request("http://127.0.0.1:1/", timeout=1.0))


class CommandLineTest(unittest.TestCase):
    def run_main(self, *argv: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = st.main(list(argv))
        return code, output.getvalue()

    def test_check_audio_prints_the_bit_rate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.mp3"
            path.write_bytes(mp3_frame(14))

            code, text = self.run_main("--check-audio", str(path))

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["bitrate_kbps"], 320)

    def test_check_audio_on_something_else_says_so(self) -> None:
        code, text = self.run_main("--check-audio", "/nonexistent/file.mp3")

        self.assertEqual(code, 1)
        self.assertIn("does not start with", text)

    def test_make_audio_without_an_encoder_exits_with_the_could_not_run_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.object(st.shutil, "which", lambda name: None):
            code, text = self.run_main("--make-audio", str(Path(directory) / "x.mp3"))

        self.assertEqual(code, 3)
        self.assertIn("Install one", text)

    def test_a_run_that_cannot_start_exits_with_the_could_not_run_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            code, text = self.run_main("--proc-root", directory, "--minutes", "0.01")

        self.assertEqual(code, 3)
        self.assertIn("needs Linux", text)

    def test_exit_status_follows_the_verdict(self) -> None:
        for verdict, expected in ((PASS, 0), (WARN, 1), (FAIL, 2)):
            report = st.Report("", 1.0, [], [st.Check("x", verdict, "s")], verdict, [], {}, 0.0, None, {})
            with tempfile.TemporaryDirectory() as directory:
                report_path = Path(directory) / "r.json"
                with patch.object(st, "run_stress_test", return_value=report):
                    code, text = self.run_main("--report", str(report_path))

                self.assertEqual(code, expected)
                self.assertEqual(json.loads(report_path.read_text())["verdict"], verdict)


if __name__ == "__main__":
    unittest.main()
