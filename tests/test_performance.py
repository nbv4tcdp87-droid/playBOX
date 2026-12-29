"""Tests for the changes that keep a single-core Pi Zero from running out of CPU.

See docs/stress-test.md. Each class covers one of them.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playbox import appliance_io, downloads, local_media
from playbox.appliance_io import (
    display_safe_text,
    text_bbox,
    text_width,
)
from playbox.diagnostics import LoopStats, LoopTimer, load_loop_stats, percentile
from playbox.downloads import DownloadManager, lower_thread_priority, pace_while_playing
from playbox.local_media import copy_download
from playbox.local_progress import LocalProgressStore
from playbox.offline_library import OfflineCatalog
from playbox.player_control import (
    StatusPublisher,
    WebPlayerStatus,
    commands_path,
    consume_web_player_commands,
    queue_web_player_command,
)


class CountingDraw:
    def __init__(self) -> None:
        self.calls = 0

    def textbbox(self, position, text, font=None):
        self.calls += 1
        return (1, 2, 1 + 6 * len(text), 14)


class TextCachingTest(unittest.TestCase):
    def test_a_string_is_measured_once_per_font(self) -> None:
        draw = CountingDraw()
        small, large = object(), object()

        for _ in range(5):
            self.assertEqual(text_bbox(draw, "Chapter 3", small), (1, 2, 55, 14))
        text_bbox(draw, "Chapter 3", large)
        text_bbox(draw, "Chapter 4", small)

        self.assertEqual(draw.calls, 3)

    def test_text_width_uses_the_cache(self) -> None:
        draw = CountingDraw()
        font = object()

        widths = [text_width(draw, "abc", font) for _ in range(3)]

        self.assertEqual(widths, [18, 18, 18])
        self.assertEqual(draw.calls, 1)

    def test_each_drawing_surface_has_its_own_cache(self) -> None:
        first, second = CountingDraw(), CountingDraw()
        font = object()

        text_bbox(first, "abc", font)
        text_bbox(second, "abc", font)

        self.assertEqual((first.calls, second.calls), (1, 1))

    def test_the_cache_does_not_grow_without_limit(self) -> None:
        draw = CountingDraw()
        font = object()

        with patch.object(appliance_io, "_TEXT_BBOX_CACHE_LIMIT", 4):
            for number in range(10):
                text_bbox(draw, f"title {number}", font)

        cache = draw.__dict__[appliance_io._TEXT_BBOX_CACHE_ATTRIBUTE]
        self.assertLessEqual(len(cache), 4)

    def test_a_surface_that_cannot_hold_a_cache_is_measured_every_time(self) -> None:
        class Slotted:
            __slots__ = ("calls",)

            def __init__(self) -> None:
                self.calls = 0

            def textbbox(self, position, text, font=None):
                self.calls += 1
                return (0, 0, 5, 5)

        draw = Slotted()

        text_bbox(draw, "abc", object())
        text_bbox(draw, "abc", object())

        self.assertEqual(draw.calls, 2)

    def test_mock_drawing_surfaces_still_work(self) -> None:
        draw = Mock()
        draw.textbbox.return_value = (0, 0, 10, 12)

        self.assertEqual(text_width(draw, "hi", object()), 10)

    def test_plain_ascii_text_is_returned_untouched(self) -> None:
        text = "Plain ASCII - nothing to change"

        self.assertIs(display_safe_text(text), text)

    def test_other_text_is_still_cleaned_up(self) -> None:
        self.assertEqual(display_safe_text("It’s “fine”…"), 'It\'s "fine"...')
        self.assertEqual(display_safe_text("Dragon�s"), "Dragon's")
        self.assertEqual(display_safe_text("What�"), "What?")


class StatusPublisherTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 100.0
        self.saved: list[WebPlayerStatus] = []
        self.publisher = StatusPublisher(clock=lambda: self.now, save=self.saved.append)

    def playing(self, position: float, **changes) -> WebPlayerStatus:
        values = dict(title="Book", author="Me", current_time=position, duration=3600.0, is_playing=True, volume_percent=50)
        values.update(changes)
        return WebPlayerStatus(**values)

    def test_the_first_status_is_always_written(self) -> None:
        self.assertTrue(self.publisher.publish(self.playing(1.0)))
        self.assertEqual(len(self.saved), 1)

    def test_a_moving_position_is_written_once_a_second(self) -> None:
        self.publisher.publish(self.playing(0.0))
        written = 0
        for step in range(1, 101):  # ten seconds of screen refreshes, 0.1 s apart
            self.now += 0.1
            written += self.publisher.publish(self.playing(step * 0.1))

        self.assertEqual(written, 9)
        self.assertEqual(len(self.saved), 10)

    def test_a_change_to_anything_but_the_position_is_written_at_once(self) -> None:
        self.publisher.publish(self.playing(5.0))
        for changes in ({"is_playing": False}, {"volume_percent": 55}, {"muted": True}, {"title": "Another"}, {"duration": 10.0}):
            self.now += 0.05
            self.assertTrue(self.publisher.publish(self.playing(5.0, **changes)), changes)

    def test_an_unchanged_status_is_only_refreshed_every_few_seconds(self) -> None:
        paused = self.playing(5.0, is_playing=False)
        self.publisher.publish(paused)

        self.now += 4.0
        self.assertFalse(self.publisher.publish(paused))
        self.now += 1.5
        self.assertTrue(self.publisher.publish(paused))

    def test_force_writes_even_an_unchanged_status(self) -> None:
        status = self.playing(5.0)
        self.publisher.publish(status)

        self.assertTrue(self.publisher.publish(status, force=True))
        self.assertEqual(len(self.saved), 2)

    def test_a_skipped_status_does_not_postpone_the_next_write(self) -> None:
        self.publisher.publish(self.playing(0.0))
        self.now += 0.9
        self.assertFalse(self.publisher.publish(self.playing(0.9)))
        self.now += 0.2

        self.assertTrue(self.publisher.publish(self.playing(1.1)))


class ConsumeCommandsWhenIdleTest(unittest.TestCase):
    """The loop asks for web commands about seven times a second; with none waiting that must not touch the disk."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"PLAYBOX_STATE_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_file_means_no_commands_and_no_file_is_made(self) -> None:
        self.assertEqual(consume_web_player_commands(), [])

        self.assertFalse(commands_path().exists())

    def test_an_emptied_file_is_not_read_or_rewritten(self) -> None:
        queue_web_player_command("pause")
        consume_web_player_commands()  # leaves "[]" behind
        before = commands_path().stat().st_mtime_ns

        with patch("playbox.player_control.write_command_data", side_effect=AssertionError("wrote")), patch(
            "playbox.player_control.read_command_data", side_effect=AssertionError("read")
        ):
            for _ in range(50):
                self.assertEqual(consume_web_player_commands(), [])

        self.assertEqual(commands_path().stat().st_mtime_ns, before)

    def test_a_command_queued_after_quiet_passes_is_still_found_once(self) -> None:
        for _ in range(5):
            consume_web_player_commands()
        queue_web_player_command("volume", 25)

        commands = consume_web_player_commands()

        self.assertEqual([(c.action, c.value) for c in commands], [("volume", 25)])
        self.assertEqual(commands_path().read_text(encoding="utf-8"), "[]")
        self.assertEqual(consume_web_player_commands(), [])

    def test_two_commands_queued_together_both_come_out(self) -> None:
        queue_web_player_command("pause")
        queue_web_player_command("play")

        self.assertEqual([c.action for c in consume_web_player_commands()], ["pause", "play"])

    def test_a_corrupt_file_is_cleared_rather_than_kept_for_ever(self) -> None:
        commands_path().write_text("{not json at all", encoding="utf-8")

        self.assertEqual(consume_web_player_commands(), [])

        self.assertEqual(commands_path().read_text(encoding="utf-8"), "[]")


class OfflineCatalogVersionTest(unittest.TestCase):
    def test_version_only_goes_up_when_a_scan_finds_something_new(self) -> None:
        items_a = [Mock(name="a")]
        with (
            patch("playbox.offline_library.scan_local_items", return_value=[]) as local,
            patch("playbox.offline_library.scan_downloads", return_value={}),
        ):
            catalog = OfflineCatalog(refresh_seconds=10.0)
            self.assertEqual(catalog.version, 0)

            catalog.refresh(0.0)
            self.assertEqual(catalog.version, 0)  # an empty library is what it started as

            catalog.refresh(10.0)
            self.assertEqual(catalog.version, 0)

            local.return_value = items_a
            catalog.refresh(20.0)
            self.assertEqual(catalog.version, 1)

            catalog.refresh(30.0)
            self.assertEqual(catalog.version, 1)

    def test_a_new_download_counts_as_a_change(self) -> None:
        with (
            patch("playbox.offline_library.scan_local_items", return_value=[]),
            patch("playbox.offline_library.scan_downloads", return_value={}) as downloads_scan,
        ):
            catalog = OfflineCatalog(refresh_seconds=10.0)
            catalog.refresh(0.0)
            downloads_scan.return_value = {"li_1": object()}
            catalog.refresh(10.0)

        self.assertEqual(catalog.version, 1)


class LocalProgressSignatureTest(unittest.TestCase):
    def test_signature_follows_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalProgressStore(Path(directory) / "progress.json")
            self.assertIsNone(store.signature())

            store.save("li_1", 10.0, 100.0, now=1.0)
            first = store.signature()
            self.assertIsNotNone(first)
            self.assertEqual(store.signature(), first)

            store.save("li_1", 20.0, 100.0, now=2.0)
            os.utime(store.path, ns=(first[0] + 5_000_000, first[0] + 5_000_000))  # a coarse clock may tie
            self.assertNotEqual(store.signature(), first)


class FakeSource(io.RawIOBase):
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.position = 0
        self.reads: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.reads.append(size)
        chunk = self.data[self.position : self.position + size]
        self.position += len(chunk)
        return chunk


class CopyDownloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def copy(self, data: bytes, pace) -> bytes:
        target = io.BytesIO()
        copy_download(FakeSource(data), target, pace, clock=self.clock, sleep=self.sleep)
        return target.getvalue()

    def test_without_pace_it_is_a_plain_copy(self) -> None:
        data = os.urandom(300_000)
        source, target = FakeSource(data), io.BytesIO()

        copy_download(source, target, None, clock=self.clock, sleep=self.sleep)

        self.assertEqual(target.getvalue(), data)
        self.assertEqual(self.sleeps, [])

    def test_a_limit_stretches_the_copy_to_the_time_it_should_take(self) -> None:
        data = os.urandom(400_000)

        copied = self.copy(data, lambda: 100_000)

        self.assertEqual(copied, data)
        # 4 seconds of data, less the half second that may be caught up at full speed.
        self.assertAlmostEqual(self.now, 4.0, delta=0.05)  # 400,000 bytes at 100,000 bytes a second
        self.assertTrue(all(sleep < 1.0 for sleep in self.sleeps))

    def test_paced_reads_are_small_pieces(self) -> None:
        source = FakeSource(os.urandom(100_000))

        copy_download(source, io.BytesIO(), lambda: 50_000, clock=self.clock, sleep=self.sleep)

        self.assertTrue(all(size == local_media.DOWNLOAD_PACED_CHUNK_BYTES for size in source.reads))

    def test_no_limit_from_pace_means_full_speed(self) -> None:
        data = os.urandom(300_000)
        source = FakeSource(data)

        target = io.BytesIO()
        copy_download(source, target, lambda: None, clock=self.clock, sleep=self.sleep)

        self.assertEqual(target.getvalue(), data)
        self.assertEqual(self.sleeps, [])
        self.assertTrue(all(size == local_media.DOWNLOAD_CHUNK_BYTES for size in source.reads))

    def test_the_limit_can_change_while_the_file_comes_in(self) -> None:
        data = os.urandom(400_000)
        limits = iter([None] + [64_000] * 100)  # the first piece at full speed, the rest slowed

        copied = self.copy(data, lambda: next(limits))

        self.assertEqual(copied, data)
        slowed = len(data) - local_media.DOWNLOAD_CHUNK_BYTES
        self.assertAlmostEqual(self.now, slowed / 64_000, delta=0.1)

    def test_a_network_slower_than_the_limit_is_never_slept_for(self) -> None:
        data = os.urandom(200_000)
        source = FakeSource(data)
        target = io.BytesIO()

        def slow_clock() -> float:  # the network is slower than the limit, so time passes between reads
            self.now += 0.5
            return self.now

        copy_download(source, target, lambda: 1_000_000, clock=slow_clock, sleep=self.sleep)

        self.assertEqual(target.getvalue(), data)
        self.assertEqual(self.sleeps, [])


class PaceWhilePlayingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.mono = 0.0
        self.wall = 5000.0
        self.status = WebPlayerStatus(is_playing=True, updated_at=4999.0)
        self.loads = 0

    def loader(self) -> WebPlayerStatus:
        self.loads += 1
        return self.status

    def pace(self):
        return pace_while_playing(
            rate=123_000,
            status_loader=self.loader,
            wall_clock=lambda: self.wall,
            clock=lambda: self.mono,
            recheck_seconds=2.0,
        )

    def test_slows_down_while_playing(self) -> None:
        self.assertEqual(self.pace()(), 123_000)

    def test_full_speed_when_paused(self) -> None:
        self.status = WebPlayerStatus(is_playing=False, updated_at=4999.0)

        self.assertIsNone(self.pace()())

    def test_a_status_nobody_is_refreshing_does_not_count_as_playing(self) -> None:
        self.status = WebPlayerStatus(is_playing=True, updated_at=self.wall - 60.0)

        self.assertIsNone(self.pace()())

    def test_the_status_is_only_read_every_couple_of_seconds(self) -> None:
        pace = self.pace()

        for _ in range(50):
            pace()
        self.assertEqual(self.loads, 1)

        self.mono += 2.5
        self.status = WebPlayerStatus(is_playing=False, updated_at=4999.0)
        self.assertIsNone(pace())
        self.assertEqual(self.loads, 2)


class LowerThreadPriorityTest(unittest.TestCase):
    def test_lowers_the_priority_on_linux(self) -> None:
        nice = Mock()
        with patch.object(downloads, "sys", SimpleNamespace(platform="linux")), patch.object(downloads, "os", SimpleNamespace(nice=nice)):
            lower_thread_priority()

        nice.assert_called_once_with(downloads.DOWNLOAD_THREAD_NICE)

    def test_leaves_other_systems_alone(self) -> None:
        nice = Mock()
        with patch.object(downloads, "sys", SimpleNamespace(platform="darwin")), patch.object(downloads, "os", SimpleNamespace(nice=nice)):
            lower_thread_priority()

        nice.assert_not_called()

    def test_a_refusal_is_not_an_error(self) -> None:
        nice = Mock(side_effect=PermissionError)
        with patch.object(downloads, "sys", SimpleNamespace(platform="linux")), patch.object(downloads, "os", SimpleNamespace(nice=nice)):
            lower_thread_priority()

        nice.assert_called_once()


class DownloadManagerPaceTest(unittest.TestCase):
    def run_one(self, **manager_options) -> dict:
        seen: dict = {}

        def downloader(client, item_id, on_progress=None, **options):
            seen.update(options)

        manager = DownloadManager(
            client_loader=lambda: object(),
            downloader=downloader,
            free_space=lambda: 10**12,
            **manager_options,
        )
        with patch("playbox.downloads.cached_download_session", return_value=None):
            manager.enqueue("li_1")
            self.assertTrue(manager.wait_until_idle())
        return seen

    def test_downloaders_that_know_nothing_of_pacing_are_called_as_before(self) -> None:
        self.assertEqual(self.run_one(), {})

    def test_the_pace_function_is_handed_to_the_downloader(self) -> None:
        pace = lambda: 1.0  # noqa: E731

        self.assertEqual(self.run_one(pace=pace), {"pace": pace})


class LoopTimerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.published: list[LoopStats] = []
        self.timer = LoopTimer(window_seconds=5.0, publish=self.published.append, wall_clock=lambda: 1234.0)

    def run_window(self, periods: list[float]) -> None:
        now = 0.0
        for period in periods:
            now += period
            self.timer.record(period, now)

    def test_publishes_one_summary_per_window(self) -> None:
        self.run_window([0.25] * 42)  # a little over ten seconds

        self.assertEqual(len(self.published), 2)
        first = self.published[0]
        self.assertEqual((first.iterations, first.avg_ms, first.max_ms), (21, 250.0, 250.0))
        self.assertEqual(first.updated_at, 1234.0)

    def test_summary_shows_the_slow_iterations(self) -> None:
        self.run_window([0.2] * 17 + [1.5] + [0.2] * 2)

        stats = self.published[0]
        self.assertEqual((stats.iterations, stats.max_ms, stats.avg_ms), (20, 1500.0, 265.0))
        self.assertEqual(stats.p95_ms, 200.0)  # one slow iteration in twenty is not the 95th percentile

    def test_nothing_is_published_before_the_window_is_over(self) -> None:
        self.run_window([0.25] * 10)

        self.assertEqual(self.published, [])

    def test_implausible_periods_are_left_out(self) -> None:
        self.run_window([0.25] * 19 + [3600.0] + [0.25])

        self.assertEqual(self.published[0].max_ms, 250.0)

    def test_a_failed_save_does_not_stop_the_loop(self) -> None:
        def broken(stats) -> None:
            raise OSError("disk full")

        timer = LoopTimer(window_seconds=1.0, publish=broken)
        now = 0.0
        for _ in range(10):
            now += 0.25
            timer.record(0.25, now)

    def test_percentile_of_nothing_is_zero(self) -> None:
        self.assertEqual(percentile([], 0.95), 0.0)
        self.assertEqual(percentile([5.0], 0.95), 5.0)
        self.assertEqual(percentile([1.0, 2.0, 3.0, 4.0, 100.0], 0.5), 3.0)

    def test_published_stats_can_be_read_back_while_fresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"PLAYBOX_STATE_DIR": directory}):
            timer = LoopTimer(window_seconds=1.0)
            now = 0.0
            for _ in range(12):
                now += 0.25
                timer.record(0.25, now)

            fresh = load_loop_stats()
            self.assertIsNotNone(fresh)
            self.assertEqual(fresh.avg_ms, 250.0)
            self.assertIsNone(load_loop_stats(now=fresh.updated_at + 120.0))

            (Path(directory) / "loop-stats.json").write_text("not json", encoding="utf-8")
            self.assertIsNone(load_loop_stats())

    def test_nothing_to_read_means_none(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"PLAYBOX_STATE_DIR": directory}):
            self.assertIsNone(load_loop_stats())


if __name__ == "__main__":
    unittest.main()
