"""Worst-case stress test for a running playBOX. See docs/stress-test.md.

Run it on the Pi, with the player's services running:

    bash scripts/stress-test.sh --download-url http://MAC-ADDRESS:8000/big.bin

The test does not change the player. It adds the load a real worst case would have (a download
coming in over Wi-Fi onto the SD card, the setup page being used, a timer standing in for the audio
output's need to be scheduled on time) while the player does its own work (decoding the audio that
is playing, the display loop and its clock screen saver, the NFC and battery threads, NetworkManager,
...), watches what the board does, and says whether it coped.

Start something playing first, ideally a 320 kb/s MP3 (`--make-audio` can make one), and let the
screen saver clock take over the display. Nothing here needs more than the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import platform
import queue
import shutil
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .diagnostics import LoopStats, load_loop_stats, percentile
from .player_control import WebPlayerStatus, load_web_player_status

DEFAULT_MINUTES = 15.0
SAMPLE_SECONDS = 5.0
WEB_PROBE_SECONDS = 10.0
NMCLI_PROBE_SECONDS = 30.0
DEFAULT_WEB_URL = "http://127.0.0.1:47831/"
JITTER_INTERVAL_SECONDS = 0.010
DOWNLOAD_CHUNK_BYTES = 64 * 1024
DEFAULT_MAX_DOWNLOAD_MB = 200
DEFAULT_AUDIO_MINUTES = 40.0
DISPLAY_SERVICE_LABEL = "playbox.display_service"
STATUS_FRESH_SECONDS = 15.0

# Pass / warn limits. The audio output has about 0.2 s buffered in ALSA's mixer and another 0.2 s in
# GStreamer's sink, and the decoder is a couple of seconds ahead of both, so a normal-priority
# process that is kept waiting longer than a few hundred milliseconds is the audible kind of trouble.
CPU_SPARE_PASS = 25.0
CPU_SPARE_WARN = 10.0
JITTER_P99_PASS_MS = 50.0
JITTER_MAX_PASS_MS = 150.0
JITTER_MAX_WARN_MS = 300.0
LOOP_P95_PASS_MS = 500.0
LOOP_MAX_PASS_MS = 1500.0
LOOP_P95_WARN_MS = 1000.0
LOOP_MAX_WARN_MS = 3000.0
PLAYBACK_RATE_PASS = 0.97
PLAYBACK_RATE_WARN = 0.90
MEMORY_PASS_MB = 100.0
MEMORY_WARN_MB = 50.0
SWAP_WARN_MB = 100.0
TEMPERATURE_PASS_C = 70.0
TEMPERATURE_WARN_C = 80.0
NMCLI_PASS_SECONDS = 0.5
NMCLI_WARN_SECONDS = 1.0
WEB_PASS_SECONDS = 3.0
WEB_WARN_SECONDS = 8.0
IOWAIT_WARN_PERCENT = 10.0

THROTTLE_FLAGS = {
    0x1: "under-voltage now",
    0x2: "arm frequency capped now",
    0x4: "throttled now",
    0x8: "soft temperature limit now",
    0x10000: "under-voltage has occurred",
    0x20000: "arm frequency capping has occurred",
    0x40000: "throttling has occurred",
    0x80000: "soft temperature limit has occurred",
}
UNDER_VOLTAGE_FLAGS = 0x1 | 0x10000


# --------------------------------------------------------------------------------------- readings


@dataclass(frozen=True)
class Paths:
    """Where the readings come from (the real ones, except in tests)."""

    proc: Path = Path("/proc")
    thermal: Path = Path("/sys/class/thermal/thermal_zone0/temp")
    throttled: Path = Path("/sys/devices/platform/soc/soc:firmware/get_throttled")


@dataclass(frozen=True)
class CpuTimes:
    total: int
    idle: int
    iowait: int
    softirq: int


def read_cpu_times(proc: Path) -> dict[str, CpuTimes]:
    """The 'cpu' line (all cores) and each 'cpuN' line of /proc/stat, in clock ticks."""
    times: dict[str, CpuTimes] = {}
    for line in (proc / "stat").read_text(encoding="utf-8").splitlines():
        if not line.startswith("cpu"):
            break
        name, *numbers = line.split()
        values = [int(number) for number in numbers] + [0] * 8
        # user nice system idle iowait irq softirq steal. Guest time is already counted in user.
        times[name] = CpuTimes(sum(values[:8]), values[3], values[4], values[6])
    return times


def cpu_shares(before: CpuTimes, after: CpuTimes) -> tuple[float, float, float]:
    """(busy, iowait, softirq) as percentages between two readings.

    Waiting for the SD card is spare CPU, not busy CPU, so it is reported on its own.
    """
    total = after.total - before.total
    if total <= 0:
        return 0.0, 0.0, 0.0
    spare = (after.idle - before.idle) + (after.iowait - before.iowait)
    return (
        100.0 * (total - spare) / total,
        100.0 * (after.iowait - before.iowait) / total,
        100.0 * (after.softirq - before.softirq) / total,
    )


def parse_stat(text: str) -> tuple[str, int]:
    """(name, user + system clock ticks) from a /proc/<pid>/stat line. The name may hold spaces and brackets."""
    start = text.index("(")
    end = text.rindex(")")
    fields = text[end + 2 :].split()
    return text[start + 1 : end], int(fields[11]) + int(fields[12])


def process_label(cmdline: str, comm: str) -> str:
    """A readable name: the module for `python -m module`, the script for `python script.py`, else the program."""
    parts = [part for part in cmdline.split("\0") if part]
    if not parts:
        return f"[{comm}]"  # a kernel thread: [ksoftirqd/0], [kworker/0:1], [mmcqd/0]
    program = os.path.basename(parts[0])
    if program.startswith("python"):
        for index, part in enumerate(parts[1:], start=1):
            if part == "-m" and index + 1 < len(parts):
                return parts[index + 1]
            if not part.startswith("-"):
                return os.path.basename(part)
    return program or comm


def read_process_ticks(proc: Path, labels: dict[int, tuple[str, str]]) -> dict[int, tuple[str, int]]:
    """{pid: (label, user + system ticks)} for every process; `labels` remembers each pid's name."""
    found: dict[int, tuple[str, int]] = {}
    try:
        entries = os.listdir(proc)
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            comm, ticks = parse_stat((proc / entry / "stat").read_text(encoding="utf-8", errors="replace"))
            known = labels.get(pid)
            if known is None or known[0] != comm:
                cmdline = (proc / entry / "cmdline").read_bytes().decode("utf-8", errors="replace")
                known = (comm, process_label(cmdline, comm))
                labels[pid] = known
        except (OSError, ValueError, IndexError):
            continue
        found[pid] = (known[1], ticks)
    return found


def read_thread_ticks(proc: Path, pid: int) -> dict[int, tuple[str, int]]:
    """{tid: (thread name, user + system ticks)} for one process."""
    found: dict[int, tuple[str, int]] = {}
    task_dir = proc / str(pid) / "task"
    try:
        entries = os.listdir(task_dir)
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            found[int(entry)] = parse_stat((task_dir / entry / "stat").read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError, IndexError):
            continue
    return found


AUDIO_THREAD_PREFIXES = ("queue", "multiqueue", "decodebin", "avdec", "audio", "alsa", "mpg123", "faad", "typefind", "playsink", "playbin", "uridecodebin", "gst")


def thread_group(name: str) -> str:
    """GStreamer's streaming threads are named after their element (queue0:src, avdec_mp3float0, alsasink0:sink)."""
    if ":" in name or name.startswith(AUDIO_THREAD_PREFIXES):
        return "audio pipeline"
    if name.startswith("python"):
        return "python"
    return "other"


def read_meminfo(proc: Path) -> dict[str, int]:
    """/proc/meminfo in kB."""
    values: dict[str, int] = {}
    try:
        for line in (proc / "meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            number = rest.split()
            if number and number[0].isdigit():
                values[key] = int(number[0])
    except OSError:
        pass
    return values


def read_temperature(path: Path) -> float | None:
    try:
        return int(path.read_text(encoding="utf-8").strip()) / 1000.0
    except (OSError, ValueError):
        return None


def read_throttled(path: Path, runner=subprocess.run, which=shutil.which) -> int | None:
    """The Pi firmware's throttling flags: from the sysfs file, or from `vcgencmd get_throttled`."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ""
        if which("vcgencmd"):
            try:
                text = runner(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5, check=False).stdout
            except (OSError, subprocess.SubprocessError):
                text = ""
    text = text.strip().replace("throttled=", "")
    if text.lower().startswith("0x"):
        text = text[2:]
    try:
        return int(text, 16)
    except ValueError:
        return None


def describe_throttled(value: int | None) -> list[str]:
    return [meaning for flag, meaning in THROTTLE_FLAGS.items() if value and value & flag]


@dataclass
class Sample:
    at: float
    wall: float
    core_busy: list[float]
    busy: float
    iowait: float
    softirq: float
    load1: float
    mem_available_mb: float | None
    swap_used_mb: float | None
    temp_c: float | None
    throttled: int | None
    processes: dict[str, float]
    display_threads: dict[str, float]
    is_playing: bool | None
    position: float | None
    status_updated_at: float | None


class Sampler:
    """Takes a reading of the whole board; each sample covers the time since the one before it."""

    def __init__(
        self,
        paths: Paths,
        ticks_per_second: int,
        status_loader: Callable[[], WebPlayerStatus] = load_web_player_status,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.paths = paths
        self.ticks_per_second = ticks_per_second
        self.status_loader = status_loader
        self.wall_clock = wall_clock
        self._labels: dict[int, tuple[str, str]] = {}
        self._cpu: dict[str, CpuTimes] | None = None
        self._processes: dict[int, tuple[str, int]] = {}
        self._threads: dict[int, tuple[str, int]] = {}
        self._at = 0.0

    def sample(self, now: float) -> Sample | None:
        """The first call only takes the starting reading and returns None."""
        proc = self.paths.proc
        cpu = read_cpu_times(proc)
        processes = read_process_ticks(proc, self._labels)
        display_pid = next((pid for pid, (label, _ticks) in processes.items() if label == DISPLAY_SERVICE_LABEL), None)
        threads = read_thread_ticks(proc, display_pid) if display_pid is not None else {}
        before_cpu, before_processes, before_threads, before_at = self._cpu, self._processes, self._threads, self._at
        self._cpu, self._processes, self._threads, self._at = cpu, processes, threads, now
        elapsed = now - before_at
        if before_cpu is None or elapsed <= 0:
            return None

        core_busy = [cpu_shares(before_cpu[name], cpu[name])[0] for name in sorted(cpu) if name != "cpu" and name in before_cpu]
        busy, iowait, softirq = cpu_shares(before_cpu["cpu"], cpu["cpu"]) if "cpu" in cpu and "cpu" in before_cpu else (0.0, 0.0, 0.0)
        if not core_busy:
            core_busy = [busy]

        def percent(delta_ticks: int) -> float:
            return 100.0 * delta_ticks / (self.ticks_per_second * elapsed)

        by_label: dict[str, float] = {}
        for pid, (label, ticks) in processes.items():
            if pid in before_processes:
                by_label[label] = by_label.get(label, 0.0) + percent(max(0, ticks - before_processes[pid][1]))
        by_group: dict[str, float] = {}
        for tid, (name, ticks) in threads.items():
            if tid in before_threads:
                group = thread_group(name)
                by_group[group] = by_group.get(group, 0.0) + percent(max(0, ticks - before_threads[tid][1]))

        meminfo = read_meminfo(proc)
        available = meminfo.get("MemAvailable")
        swap_used = meminfo["SwapTotal"] - meminfo["SwapFree"] if "SwapTotal" in meminfo and "SwapFree" in meminfo else None
        try:
            load1 = float((proc / "loadavg").read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            load1 = 0.0
        status = self.status_loader()
        return Sample(
            at=now,
            wall=self.wall_clock(),
            core_busy=core_busy,
            busy=busy,
            iowait=iowait,
            softirq=softirq,
            load1=load1,
            mem_available_mb=None if available is None else available / 1024.0,
            swap_used_mb=None if swap_used is None else swap_used / 1024.0,
            temp_c=read_temperature(self.paths.thermal),
            throttled=read_throttled(self.paths.throttled),
            processes=by_label,
            display_threads=by_group,
            is_playing=status.is_playing,
            position=status.current_time,
            status_updated_at=status.updated_at,
        )


# ---------------------------------------------------------------------------------------- the load


def jitter_probe(interval: float, stop, results) -> None:
    """Sleep a short time over and over and note how late each wake-up is.

    This stands in for the audio output thread, which has to be scheduled on time to keep the sound
    smooth. It runs as its own process at ordinary priority, like the real one.
    """
    delays_ms: list[float] = []
    while not stop.is_set():
        started = time.monotonic()
        time.sleep(interval)
        delays_ms.append(max(0.0, time.monotonic() - started - interval) * 1000.0)
    results.put(delays_ms)


def download_load(url: str, directory: str, kbps: int, max_bytes: int, stop, results) -> None:
    """Download `url` to the SD card, again and again, the way a real book download would.

    The file never grows past `max_bytes` (it starts over), and is deleted at the end.
    """
    path = Path(directory) / f".stress-download-{os.getpid()}.part"
    path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    errors = 0
    started = time.monotonic()
    try:
        while not stop.is_set():
            written = 0
            try:
                with urllib.request.urlopen(url, timeout=30) as response, path.open("wb") as output:
                    while not stop.is_set():
                        data = response.read(DOWNLOAD_CHUNK_BYTES)
                        if not data:
                            break
                        output.write(data)
                        total += len(data)
                        written += len(data)
                        if written >= max_bytes:
                            output.seek(0)
                            output.truncate()
                            written = 0
                        if kbps > 0:
                            ahead = total / (kbps * 1000.0) - (time.monotonic() - started)
                            if ahead > 0:
                                time.sleep(ahead)
            except Exception:
                errors += 1
                time.sleep(2.0)
    finally:
        path.unlink(missing_ok=True)
        results.put({"bytes": total, "seconds": time.monotonic() - started, "errors": errors})


class LoadProcess:
    """A load generator running in its own process (so it does not share this one's interpreter lock)."""

    def __init__(self, target, *args) -> None:
        context = multiprocessing.get_context("spawn")
        self.stop = context.Event()
        self.results = context.Queue()
        self.process = context.Process(target=target, args=(*args, self.stop, self.results), daemon=True)

    def start(self) -> None:
        self.process.start()

    def finish(self, timeout: float = 30.0):
        self.stop.set()
        try:
            result = self.results.get(timeout=timeout)
        except queue.Empty:
            result = None
        self.process.join(5.0)
        if self.process.is_alive():
            self.process.terminate()
        return result


def time_web_request(url: str, timeout: float = 30.0) -> float | None:
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            response.read()
    except Exception:
        return None
    return time.monotonic() - started


def time_nmcli(runner=subprocess.run, which=shutil.which) -> tuple[float, float] | None:
    """(seconds, CPU seconds) for the Wi-Fi query the display loop runs, or None if there is no nmcli."""
    if which("nmcli") is None:
        return None
    import resource

    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    try:
        runner(["nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list"], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    wall = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return wall, (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)


# ------------------------------------------------------------------------------------- test audio

MP3_BITRATES_KBPS = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
MP3_SAMPLE_RATES = (44100, 48000, 32000, 0)


def describe_mp3(path: Path) -> dict | None:
    """Bit rate and sample rate of an MPEG-1 Layer III file, from its first frame header."""
    try:
        with path.open("rb") as handle:
            data = handle.read(1 << 20)
    except OSError:
        return None
    start = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        start = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9])
    for index in range(start, len(data) - 3):
        if data[index] != 0xFF or data[index + 1] & 0xE0 != 0xE0:
            continue
        version = (data[index + 1] >> 3) & 3
        layer = (data[index + 1] >> 1) & 3
        bitrate = MP3_BITRATES_KBPS[data[index + 2] >> 4]
        rate = MP3_SAMPLE_RATES[(data[index + 2] >> 2) & 3]
        if version == 3 and layer == 1 and bitrate and rate:
            return {"bitrate_kbps": bitrate, "sample_rate": rate, "channels": 1 if data[index + 3] >> 6 == 3 else 2}
    return None


class AudioToolError(RuntimeError):
    pass


def make_test_audio(
    path: Path,
    minutes: float = DEFAULT_AUDIO_MINUTES,
    runner=subprocess.run,
    which=shutil.which,
    unit_seconds: int = 60,
) -> dict:
    """Write a long 320 kb/s constant-bit-rate MP3 of quiet noise, the hardest ordinary audio to play.

    One minute is encoded (with ffmpeg, or with lame) and its bytes are repeated: MP3 frames
    can simply be joined end to end. Noise gives the decoder real work, unlike silence or a tone.
    """
    unit = path.with_suffix(".unit.mp3")
    wav = path.with_suffix(".unit.wav")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if which("ffmpeg"):
            command = [
                "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", f"anoisesrc=color=pink:amplitude=0.05:sample_rate=44100:duration={unit_seconds}",
                "-ac", "2", "-c:a", "libmp3lame", "-b:a", "320k", "-write_xing", "0", "-write_id3v2", "0", str(unit),
            ]
        elif which("lame"):
            write_noise_wav(wav, unit_seconds)
            command = ["lame", "--silent", "-b", "320", "--cbr", "-q", "7", "-t", str(wav), str(unit)]
        else:
            raise AudioToolError(
                "Neither ffmpeg nor lame is installed here. Install one (sudo apt install lame), or make the file on another "
                "computer: ffmpeg -f lavfi -i anoisesrc=color=pink:amplitude=0.05:duration=60 -ac 2 -c:a libmp3lame -b:a 320k "
                "-write_xing 0 -write_id3v2 0 unit.mp3, then join copies of it (cat unit.mp3 unit.mp3 ... > stress-320k.mp3)."
            )
        result = runner(command, capture_output=True, text=True, check=False)
        if getattr(result, "returncode", 0) != 0 or not unit.exists():
            raise AudioToolError(f"{command[0]} failed: {(getattr(result, 'stderr', '') or '').strip()[:200]}")
        copies = max(1, math.ceil(minutes * 60.0 / unit_seconds))
        block = unit.read_bytes()
        with path.open("wb") as output:
            for _ in range(copies):
                output.write(block)
    finally:
        unit.unlink(missing_ok=True)
        wav.unlink(missing_ok=True)
    info = describe_mp3(path) or {}
    info.update({"path": str(path), "minutes": copies * unit_seconds / 60.0, "megabytes": round(path.stat().st_size / 1e6, 1)})
    return info


def write_noise_wav(path: Path, seconds: int) -> None:
    """Quiet stereo noise at 44.1 kHz for lame to encode: a two-second block, repeated."""
    import random

    generator = random.Random(320)
    block = bytearray()
    for _ in range(44100 * 2):
        sample = generator.randint(-1500, 1500)
        block += sample.to_bytes(2, "little", signed=True) * 2
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(44100)
        for _ in range(max(1, seconds // 2)):
            output.writeframes(bytes(block))


# ---------------------------------------------------------------------------------------- verdicts

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"


@dataclass
class Check:
    name: str
    status: str
    summary: str
    advice: str = ""


def worst_status(checks: list[Check]) -> str:
    statuses = {check.status for check in checks}
    return FAIL if FAIL in statuses else WARN if WARN in statuses else PASS


def check_cpu(samples: list[Sample]) -> Check:
    name = "CPU headroom"
    if not samples:
        return Check(name, SKIP, "no samples were taken")
    cores = max(len(sample.core_busy) for sample in samples)
    averages = [statistics.mean(s.core_busy[i] for s in samples if i < len(s.core_busy)) for i in range(cores)]
    busiest = max(averages)
    spare = 100.0 - busiest
    iowait = statistics.mean(s.iowait for s in samples)
    p95_busy = percentile(sorted(s.busy for s in samples), 0.95)
    status = PASS if spare >= CPU_SPARE_PASS else WARN if spare >= CPU_SPARE_WARN else FAIL
    summary = f"busiest core {busiest:.0f}% busy on average, {spare:.0f}% spare (whole-board busy peaks at {p95_busy:.0f}%, 95th percentile)"
    advice = ""
    if status != PASS:
        advice = "The CPU is the limit. See the list of who used it below; a Pi Zero 2 W has four faster cores."
    if iowait > IOWAIT_WARN_PERCENT:
        summary += f"; the CPU waited on storage {iowait:.0f}% of the time"
        advice += " Waiting on storage this much means the SD card is the bottleneck: use a good A1/A2 card."
        if status == PASS:
            status = WARN
    return Check(name, status, summary, advice.strip())


def check_jitter(delays_ms: list[float] | None) -> Check:
    name = "Audio scheduling"
    if not delays_ms:
        return Check(name, SKIP, "the scheduling probe returned nothing")
    ordered = sorted(delays_ms)
    p50, p99, worst = percentile(ordered, 0.5), percentile(ordered, 0.99), ordered[-1]
    status = PASS if p99 <= JITTER_P99_PASS_MS and worst <= JITTER_MAX_PASS_MS else WARN if worst <= JITTER_MAX_WARN_MS else FAIL
    summary = f"a 10 ms timer was late by {p50:.1f} ms typically, {p99:.0f} ms at the 99th percentile, {worst:.0f} ms at worst ({len(ordered):,} wake-ups)"
    advice = "" if status == PASS else "Something kept an ordinary-priority process waiting; the audio output has only about 0.4 s of buffer. Listen for dropouts."
    return Check(name, status, summary, advice)


def check_ui_loop(windows: list[LoopStats]) -> Check:
    name = "Display loop"
    if not windows:
        return Check(name, SKIP, "the display service published no loop timing (is it running, and up to date?)")
    p95, worst = max(w.p95_ms for w in windows), max(w.max_ms for w in windows)
    average = statistics.mean(w.avg_ms for w in windows)
    if p95 <= LOOP_P95_PASS_MS and worst <= LOOP_MAX_PASS_MS:
        status = PASS
    elif p95 <= LOOP_P95_WARN_MS and worst <= LOOP_MAX_WARN_MS:
        status = WARN
    else:
        status = FAIL
    summary = f"the screen refreshed every {average:.0f} ms on average; 95% of refreshes were within {p95:.0f} ms in the worst stretch; the longest gap was {worst:.0f} ms"
    advice = "" if status == PASS else "The knobs and screen will feel laggy. Nominal is about 200-300 ms; see who used the CPU below."
    return Check(name, status, summary, advice)


def check_playback(samples: list[Sample]) -> Check:
    name = "Playback"
    if not samples:
        return Check(name, SKIP, "no samples were taken")
    latest = samples[-1]
    if latest.status_updated_at and latest.wall - latest.status_updated_at > STATUS_FRESH_SECONDS:
        return Check(name, FAIL, f"the display service stopped publishing its status ({latest.wall - latest.status_updated_at:.0f} s without an update)", "Is the display service still running? See `journalctl -u playbox-display`.")
    paused = [s for s in samples if s.is_playing is False]
    if paused:
        return Check(name, FAIL, f"playback stopped or paused during the test ({len(paused)} of {len(samples)} samples), so it did not test what it should", "Start a long book and run the test again.")
    fresh = [s for s in samples if s.position is not None and s.status_updated_at]
    if len(fresh) < 2 or fresh[-1].status_updated_at - fresh[0].status_updated_at < 5:
        return Check(name, SKIP, "not enough player status updates to measure the playing position")
    advanced = fresh[-1].position - fresh[0].position
    elapsed = fresh[-1].status_updated_at - fresh[0].status_updated_at
    rate = advanced / elapsed
    status = PASS if rate >= PLAYBACK_RATE_PASS else WARN if rate >= PLAYBACK_RATE_WARN else FAIL
    summary = f"the book advanced {advanced:.0f} s in {elapsed:.0f} s ({rate:.2f}x real time)"
    return Check(name, status, summary, "" if status == PASS else "Playback fell behind real time, which means it stalled. Check the audio file and the card.")


def check_memory(samples: list[Sample]) -> Check:
    name = "Memory"
    available = [s.mem_available_mb for s in samples if s.mem_available_mb is not None]
    if not available:
        return Check(name, SKIP, "no memory readings")
    lowest = min(available)
    swap = max((s.swap_used_mb or 0.0) for s in samples)
    status = PASS if lowest >= MEMORY_PASS_MB else WARN if lowest >= MEMORY_WARN_MB else FAIL
    if swap >= SWAP_WARN_MB and status == PASS:
        status = WARN
    summary = f"at least {lowest:.0f} MB available throughout, up to {swap:.0f} MB of swap in use"
    return Check(name, status, summary, "" if status == PASS else "Memory is tight; swapping to the SD card will stall everything.")


def check_temperature(samples: list[Sample]) -> Check:
    name = "Temperature"
    temperatures = [s.temp_c for s in samples if s.temp_c is not None]
    if not temperatures:
        return Check(name, SKIP, "no temperature reading")
    hottest = max(temperatures)
    status = PASS if hottest < TEMPERATURE_PASS_C else WARN if hottest < TEMPERATURE_WARN_C else FAIL
    return Check(name, status, f"peaked at {hottest:.1f} C", "" if status == PASS else "The CPU slows itself down at 80 C. A small heatsink or some airflow in the case helps.")


def check_throttling(samples: list[Sample]) -> Check:
    name = "Power and throttling"
    seen = 0
    readings = [s.throttled for s in samples if s.throttled is not None]
    if not readings:
        return Check(name, SKIP, "the firmware's throttling flags could not be read")
    for value in readings:
        seen |= value
    if not seen:
        return Check(name, PASS, "no under-voltage or throttling reported")
    meanings = ", ".join(describe_throttled(seen))
    if seen & UNDER_VOLTAGE_FLAGS:
        return Check(name, FAIL, f"the firmware reported: {meanings}", "The power supply (or the USB-C breakout or wiring) cannot deliver enough current. Fix this before anything else.")
    return Check(name, WARN, f"the firmware reported: {meanings}")


def check_nmcli(runs: list[tuple[float, float]]) -> Check:
    name = "Wi-Fi status query"
    if not runs:
        return Check(name, SKIP, "nmcli is not available here")
    average = statistics.mean(wall for wall, _cpu in runs)
    worst = max(wall for wall, _cpu in runs)
    cpu = statistics.mean(cpu for _wall, cpu in runs)
    status = PASS if average <= NMCLI_PASS_SECONDS else WARN if average <= NMCLI_WARN_SECONDS else FAIL
    summary = f"nmcli took {average:.2f} s on average ({worst:.2f} s at worst, {cpu:.2f} s of CPU); the display loop waits for it every 10 s"
    return Check(name, status, summary, "" if status == PASS else "The screen stops updating for this long each time the player asks about Wi-Fi.")


def check_web(times: list[float], failures: int) -> Check:
    name = "Setup page"
    if not times and not failures:
        return Check(name, SKIP, "the setup page was not tested")
    if not times:
        return Check(name, FAIL, f"the setup page never answered ({failures} tries)", "Is the setup service running?")
    ordered = sorted(times)
    p95, worst = percentile(ordered, 0.95), ordered[-1]
    status = PASS if p95 <= WEB_PASS_SECONDS and not failures else WARN if p95 <= WEB_WARN_SECONDS and failures <= len(times) * 0.2 else FAIL
    summary = f"answered in {statistics.median(ordered):.2f} s typically, {worst:.2f} s at worst, {failures} failed of {len(times) + failures}"
    return Check(name, status, summary, "" if status == PASS else "The setup page is slow while everything else is busy.")


@dataclass
class Report:
    started: str
    minutes: float
    scenario: list[str]
    checks: list[Check]
    verdict: str
    cpu_by_process: list[tuple[str, float]]
    display_threads: dict[str, float]
    kernel_overhead: float
    download: dict | None
    environment: dict

    def as_dict(self) -> dict:
        data = asdict(self)
        data["checks"] = [asdict(check) for check in self.checks]
        return data


def average_by_key(samples: list[Sample], attribute: str) -> dict[str, float]:
    totals: dict[str, float] = {}
    for sample in samples:
        for key, value in getattr(sample, attribute).items():
            totals[key] = totals.get(key, 0.0) + value
    return {key: total / len(samples) for key, total in totals.items()} if samples else {}


def build_report(
    samples: list[Sample],
    jitter_ms: list[float] | None,
    loop_windows: list[LoopStats],
    web_times: list[float],
    web_failures: int,
    nmcli_runs: list[tuple[float, float]],
    download: dict | None,
    minutes: float,
    scenario: list[str],
    environment: dict,
    started: str = "",
) -> Report:
    checks = [
        check_cpu(samples),
        check_jitter(jitter_ms),
        check_ui_loop(loop_windows),
        check_playback(samples),
        check_nmcli(nmcli_runs),
        check_web(web_times, web_failures),
        check_memory(samples),
        check_temperature(samples),
        check_throttling(samples),
    ]
    by_process = average_by_key(samples, "processes")
    busy = statistics.mean(sum(s.core_busy) for s in samples) if samples else 0.0
    accounted = sum(by_process.values())
    return Report(
        started=started,
        minutes=minutes,
        scenario=scenario,
        checks=checks,
        verdict=worst_status(checks),
        cpu_by_process=sorted(by_process.items(), key=lambda item: item[1], reverse=True)[:8],
        display_threads=average_by_key(samples, "display_threads"),
        kernel_overhead=max(0.0, busy - accounted),
        download=download,
        environment=environment,
    )


VERDICT_TEXT = {
    PASS: "PASS: this board handled the worst case with room to spare.",
    WARN: "WARN: it coped, but with little margin or a rough patch. Read the notes above.",
    FAIL: "FAIL: this board did not cope with the worst case. Read the notes above.",
}


def format_report(report: Report) -> str:
    lines = ["", "=" * 78, f"playBOX stress test: {report.minutes:g} minutes", "=" * 78, "Scenario:"]
    lines += [f"  - {item}" for item in report.scenario]
    lines.append("")
    for check in report.checks:
        lines.append(f"{check.status:5s} {check.name}: {check.summary}")
        if check.advice:
            lines.append(f"      -> {check.advice}")
    lines += ["", "Who used the CPU (average, as a share of one core):"]
    for name, percent in report.cpu_by_process:
        lines.append(f"  {percent:5.1f}%  {name}")
    if report.display_threads:
        parts = ", ".join(f"{group} {percent:.1f}%" for group, percent in sorted(report.display_threads.items(), key=lambda item: -item[1]))
        lines.append(f"  of the display service, by thread: {parts}")
    lines.append(f"  {report.kernel_overhead:5.1f}%  kernel and interrupts (Wi-Fi driver, network stack, SD card, SPI)")
    if report.download:
        megabytes = report.download["bytes"] / 1e6
        seconds = max(report.download["seconds"], 1e-6)
        lines.append(f"\nThe download load moved {megabytes:.0f} MB ({megabytes / seconds:.2f} MB/s), {report.download['errors']} errors.")
    lines += ["", VERDICT_TEXT[report.verdict], "This test cannot hear the audio: listen for dropouts and watch whether the knobs and screen keep up.", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------------- orchestration


@dataclass
class Options:
    minutes: float = DEFAULT_MINUTES
    interval: float = SAMPLE_SECONDS
    download_url: str = ""
    download_kbps: int = 0
    download_dir: Path | None = None
    max_download_mb: int = DEFAULT_MAX_DOWNLOAD_MB
    web_url: str = DEFAULT_WEB_URL
    wait_for_playback: float = 180.0
    report_path: Path | None = None
    paths: Paths = field(default_factory=Paths)


class NotReady(RuntimeError):
    """The test cannot start (not on Linux, nothing playing, not enough free space)."""


def media_directory() -> Path:
    configured = os.environ.get("PLAYBOX_MEDIA_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "playbox-media"


def nearest_existing(path: Path) -> Path:
    """The path itself, or the closest parent that exists (for asking how much space is free there)."""
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def ticks_per_second() -> int:
    try:
        return os.sysconf("SC_CLK_TCK")
    except (AttributeError, ValueError, OSError):
        return 100


def board_description(paths: Paths) -> dict:
    model = ""
    try:
        model = Path("/proc/device-tree/model").read_text(encoding="utf-8").strip("\0\n ")
    except OSError:
        pass
    return {
        "board": model or platform.machine(),
        "cores": len([name for name in read_cpu_times(paths.proc) if name != "cpu"]),
        "kernel": platform.release(),
        "python": platform.python_version(),
    }


def wait_for_playing(options: Options, status_loader, clock, sleep, log, wall_clock=time.time) -> WebPlayerStatus:
    deadline = clock() + options.wait_for_playback
    announced = False
    while True:
        status = status_loader()
        if status.is_playing and wall_clock() - status.updated_at <= STATUS_FRESH_SECONDS:
            return status
        if clock() >= deadline:
            raise NotReady(
                "Nothing is playing. Start a long book (ideally the 320 kb/s test file) with the knob or an NFC card, then run the test again."
            )
        if not announced:
            log(f"Waiting up to {options.wait_for_playback:g} s for something to start playing. Pick the 320 kb/s test file from the library, or tap its NFC card.")
            announced = True
        sleep(2.0)


def run_stress_test(
    options: Options,
    status_loader: Callable[[], WebPlayerStatus] = load_web_player_status,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    start_jitter: Callable[[], LoadProcess] | None = None,
    start_download: Callable[[Options], LoadProcess] | None = None,
    web_timer: Callable[[str], float | None] = time_web_request,
    nmcli_timer: Callable[[], tuple[float, float] | None] = time_nmcli,
    loop_stats_loader: Callable[[], LoopStats | None] = load_loop_stats,
    wall_clock: Callable[[], float] = time.time,
) -> Report:
    paths = options.paths
    if not (paths.proc / "stat").exists():
        raise NotReady("This test measures a running player and needs Linux (/proc). Run it on the Raspberry Pi.")
    environment = board_description(paths)
    if options.download_url:
        directory = options.download_dir or media_directory() / ".stress-download"
        needed = options.max_download_mb * 1_000_000 + 500_000_000
        if shutil.disk_usage(nearest_existing(directory)).free < needed:
            raise NotReady(f"Not enough free space for the download load (needs about {needed // 1_000_000} MB free). Lower --max-download-mb.")

    first_status = wait_for_playing(options, status_loader, clock, sleep, log, wall_clock) if options.wait_for_playback > 0 else status_loader()
    log(f"Playing: {first_status.title or '(unnamed)'}. Running for {options.minutes:g} minutes on {environment['board']} ({environment['cores']} core(s)).")

    jitter = (start_jitter or (lambda: LoadProcess(jitter_probe, JITTER_INTERVAL_SECONDS)))()
    download = None
    if options.download_url:
        download = (start_download or default_start_download)(options)
    scenario = [
        f"playing: {first_status.title or '(unnamed)'}",
        "the display loop running (the clock screen saver, if the screen has been idle for 5 minutes)",
        f"a download from {options.download_url} onto the SD card" + (f" limited to {options.download_kbps} kB/s" if options.download_kbps else " at full Wi-Fi speed") if options.download_url else "no download load (--download-url was not given)",
        f"the setup page fetched every {WEB_PROBE_SECONDS:g} s" if options.web_url else "the setup page was not tested",
        f"the Wi-Fi status query timed every {NMCLI_PROBE_SECONDS:g} s",
    ]
    started_at = time.strftime("%Y-%m-%d %H:%M:%S")
    sampler = Sampler(paths, ticks_per_second(), status_loader, wall_clock)
    samples: list[Sample] = []
    loop_windows: list[LoopStats] = []
    web_times: list[float] = []
    web_failures = 0
    nmcli_runs: list[tuple[float, float]] = []
    jitter_result = None
    download_result = None
    begin = clock()
    next_web = begin + WEB_PROBE_SECONDS
    next_nmcli = begin + NMCLI_PROBE_SECONDS
    last_window_time = 0.0
    try:
        jitter.start()
        if download is not None:
            download.start()
        sampler.sample(begin)
        while clock() - begin < options.minutes * 60.0:
            sleep(options.interval)
            now = clock()
            sample = sampler.sample(now)
            if sample is not None:
                samples.append(sample)
                log(live_line(now - begin, sample))
            window = loop_stats_loader()
            if window is not None and window.updated_at != last_window_time:
                last_window_time = window.updated_at
                loop_windows.append(window)
            if options.web_url and now >= next_web:
                next_web = now + WEB_PROBE_SECONDS
                seconds = web_timer(options.web_url)
                if seconds is None:
                    web_failures += 1
                else:
                    web_times.append(seconds)
            if now >= next_nmcli:
                next_nmcli = now + NMCLI_PROBE_SECONDS
                timing = nmcli_timer()
                if timing is not None:
                    nmcli_runs.append(timing)
    except KeyboardInterrupt:
        log("Stopped early; reporting what was measured.")
    finally:
        jitter_result = jitter.finish()
        if download is not None:
            download_result = download.finish()
    return build_report(
        samples,
        jitter_result,
        loop_windows,
        web_times,
        web_failures,
        nmcli_runs,
        download_result,
        round((clock() - begin) / 60.0, 1),
        scenario,
        environment,
        started_at,
    )


def default_start_download(options: Options) -> LoadProcess:
    directory = options.download_dir or media_directory() / ".stress-download"
    return LoadProcess(download_load, options.download_url, str(directory), options.download_kbps, options.max_download_mb * 1_000_000)


def live_line(elapsed: float, sample: Sample) -> str:
    temperature = "" if sample.temp_c is None else f"  {sample.temp_c:.0f} C"
    memory = "" if sample.mem_available_mb is None else f"  {sample.mem_available_mb:.0f} MB free"
    playing = "" if sample.is_playing is None else ("  playing" if sample.is_playing else "  NOT PLAYING")
    return f"{int(elapsed) // 60:2d}:{int(elapsed) % 60:02d}  cpu {sample.busy:3.0f}% busy  softirq {sample.softirq:2.0f}%  io-wait {sample.iowait:2.0f}%{memory}{temperature}{playing}"


# ------------------------------------------------------------------------------------------- CLI


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stress-test a running playBOX in a worst case: audio playing, a download coming in, "
        "the screen saver clock on, the setup page in use. Start something playing first (see docs/stress-test.md).",
    )
    parser.add_argument("--minutes", type=float, default=DEFAULT_MINUTES, help="how long to run (default %(default)g)")
    parser.add_argument("--interval", type=float, default=SAMPLE_SECONDS, help="seconds between readings (default %(default)g)")
    parser.add_argument("--download-url", default="", help="a large file to download over and over, e.g. one served by `python3 -m http.server` on another computer")
    parser.add_argument("--download-kbps", type=int, default=0, help="limit the download to this many kB/s (default: full speed)")
    parser.add_argument("--download-dir", type=Path, default=None, help="where the download is written (default: a hidden folder in the media folder)")
    parser.add_argument("--max-download-mb", type=int, default=DEFAULT_MAX_DOWNLOAD_MB, help="the download file starts over at this size (default %(default)d)")
    parser.add_argument("--web-url", default=DEFAULT_WEB_URL, help="the setup page to fetch now and then; '' skips it")
    parser.add_argument("--wait-for-playback", type=float, default=180.0, help="seconds to wait for you to start playback; 0 does not wait (default %(default)g)")
    parser.add_argument("--report", type=Path, default=None, help="write the full report here as JSON (default: ~/playbox-stress-report.json)")
    parser.add_argument("--make-audio", type=Path, default=None, metavar="PATH", help="instead of testing, make a long 320 kb/s test MP3 at PATH (needs ffmpeg or lame)")
    parser.add_argument("--audio-minutes", type=float, default=DEFAULT_AUDIO_MINUTES, help="length of the file --make-audio makes (default %(default)g)")
    parser.add_argument("--check-audio", type=Path, default=None, metavar="PATH", help="instead of testing, print an MP3 file's bit rate")
    parser.add_argument("--proc-root", type=Path, default=None, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check_audio is not None:
        info = describe_mp3(args.check_audio)
        print(json.dumps(info) if info else f"{args.check_audio} does not start with an MPEG-1 Layer III frame.")
        return 0 if info else 1
    if args.make_audio is not None:
        try:
            info = make_test_audio(args.make_audio, args.audio_minutes)
        except AudioToolError as error:
            print(error)
            return 3
        print(f"Wrote {info['path']}: {info.get('bitrate_kbps', '?')} kb/s, {info['minutes']:g} minutes, {info['megabytes']} MB.")
        print("It shows up in the player's library within about ten seconds. Delete it when you are done.")
        return 0
    options = Options(
        minutes=args.minutes,
        interval=args.interval,
        download_url=args.download_url,
        download_kbps=args.download_kbps,
        download_dir=args.download_dir,
        max_download_mb=args.max_download_mb,
        web_url=args.web_url,
        wait_for_playback=args.wait_for_playback,
        report_path=args.report,
        paths=Paths(proc=args.proc_root) if args.proc_root else Paths(),
    )
    try:
        report = run_stress_test(options)
    except NotReady as error:
        print(error)
        return 3
    print(format_report(report))
    report_path = options.report_path or Path.home() / "playbox-stress-report.json"
    try:
        report_path.write_text(json.dumps(report.as_dict(), indent=2), encoding="utf-8")
        print(f"Full report: {report_path}")
    except OSError as error:
        print(f"The report could not be saved: {error}")
    return {PASS: 0, WARN: 1, FAIL: 2}[report.verdict]


if __name__ == "__main__":
    sys.exit(main())
