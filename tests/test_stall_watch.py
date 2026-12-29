from __future__ import annotations

import io
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from playbox import display_service, stall_watch
from playbox.stall_watch import StallWatch

try:
    from test_loop_performance import LoopCase  # when run with "unittest discover -s tests"
except ImportError:  # pragma: no cover
    from tests.test_loop_performance import LoopCase


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Recorder:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.dumps = 0

    def say(self, text: str) -> None:
        self.said.append(text)

    def dump(self) -> None:
        self.dumps += 1


class StallRulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.log = Recorder()
        self.watch = StallWatch(
            stall_seconds=10.0, repeat_seconds=60.0, clock=self.clock, dump=self.log.dump, say=self.log.say
        )

    def advance(self, seconds: float, beat: bool = False) -> None:
        self.clock.now += seconds
        if beat:
            self.watch.beat()
        self.watch.check()

    def test_a_loop_that_keeps_beating_is_never_reported(self) -> None:
        for _ in range(100):
            self.advance(5.0, beat=True)

        self.assertEqual(self.log.said, [])
        self.assertEqual(self.log.dumps, 0)

    def test_a_slow_pass_under_the_limit_is_not_a_stall(self) -> None:
        self.advance(9.9)

        self.assertEqual(self.log.dumps, 0)

    def test_ten_silent_seconds_write_one_report_with_every_threads_stack(self) -> None:
        self.advance(10.0)

        self.assertEqual(self.log.dumps, 1)
        self.assertEqual(len(self.log.said), 1)
        self.assertIn("has not run for 10 s", self.log.said[0])
        self.assertIn("stall number 1", self.log.said[0])

    def test_checking_again_during_the_same_stall_does_not_repeat_the_report(self) -> None:
        self.advance(10.0)
        self.advance(5.0)
        self.advance(5.0)

        self.assertEqual(self.log.dumps, 1)

    def test_a_stall_that_goes_on_is_reported_again_after_a_minute(self) -> None:
        self.advance(10.0)
        self.advance(59.0)
        self.assertEqual(self.log.dumps, 1)

        self.advance(1.0)

        self.assertEqual(self.log.dumps, 2)
        self.assertIn("still not run after 70 s", self.log.said[-1])

    def test_the_log_says_when_the_loop_runs_again(self) -> None:
        self.advance(15.0)

        self.advance(1.0, beat=True)

        self.assertIn("running again after about 16 s", self.log.said[-1])
        self.assertIsNone(self.watch.stalled_since)

    def test_a_second_stall_after_a_recovery_is_a_new_report(self) -> None:
        self.advance(15.0)
        self.advance(1.0, beat=True)

        self.advance(12.0)

        self.assertEqual(self.log.dumps, 2)
        self.assertIn("stall number 2", self.log.said[-1])


class DumpTest(unittest.TestCase):
    def test_the_dump_names_the_threads_and_goes_to_the_log_file(self) -> None:
        with tempfile.TemporaryFile(mode="w+") as log:
            with patch.object(stall_watch.sys, "stderr", log):
                stall_watch.dump_all_threads()
            log.seek(0)
            text = log.read()

        self.assertIn("most recent call first", text)
        self.assertIn("stall_watch.py", text)  # this very call is on the dumping thread's stack

    def test_a_log_that_cannot_take_a_dump_does_not_stop_the_watcher(self) -> None:
        output = io.StringIO()
        with patch.object(stall_watch.sys, "stderr", io.StringIO()), patch("sys.stdout", output):
            stall_watch.dump_all_threads()

        self.assertIn("could not be written", output.getvalue())


class ThreadTest(unittest.TestCase):
    def test_the_thread_finds_a_stall_by_itself_and_stops_on_request(self) -> None:
        reported = threading.Event()
        watch = StallWatch(
            stall_seconds=0.05,
            repeat_seconds=60.0,
            poll_seconds=0.01,
            dump=reported.set,
            say=lambda text: None,
        )

        watch.start()
        try:
            self.assertTrue(reported.wait(timeout=5.0), "the watcher never reported a loop that never beat")
        finally:
            watch.stop()

        self.assertFalse(any(t.name == "stall-watch" for t in threading.enumerate()))

    def test_a_loop_that_beats_keeps_the_thread_quiet(self) -> None:
        reported = threading.Event()
        watch = StallWatch(stall_seconds=0.5, poll_seconds=0.01, dump=reported.set, say=lambda text: None)
        stop_beating = threading.Event()

        def beat() -> None:
            while not stop_beating.wait(0.02):
                watch.beat()

        beater = threading.Thread(target=beat, daemon=True)
        watch.start()
        beater.start()
        try:
            self.assertFalse(reported.wait(timeout=0.8))
        finally:
            stop_beating.set()
            beater.join()
            watch.stop()

    def test_stopping_twice_is_harmless(self) -> None:
        watch = StallWatch(poll_seconds=0.01)
        watch.start()
        watch.stop()
        watch.stop()


class FakeWatch:
    """Records what the display loop does with its watcher."""

    instances: list["FakeWatch"] = []

    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.beats = 0
        FakeWatch.instances.append(self)

    def start(self) -> None:
        self.started = True

    def beat(self) -> None:
        self.beats += 1

    def stop(self) -> None:
        self.stopped = True


class LoopUsesTheWatchTest(LoopCase):
    run_seconds = 20.0

    def test_the_loop_starts_the_watch_beats_every_pass_and_stops_it(self) -> None:
        FakeWatch.instances = []
        with patch.object(display_service, "StallWatch", FakeWatch):
            self.run_loop()

        (watch,) = FakeWatch.instances
        self.assertTrue(watch.started)
        self.assertTrue(watch.stopped)
        self.assertGreater(watch.beats, 100)  # about seven passes a second for twenty seconds

    def test_the_watch_is_stopped_even_when_the_loop_is_interrupted(self) -> None:
        FakeWatch.instances = []
        real_show = self.display.show

        def show(frame) -> None:
            if FakeWatch.instances and FakeWatch.instances[0].beats >= 3:
                raise KeyboardInterrupt  # not an Exception: the loop's own error handler does not catch it
            real_show(frame)

        self.display.show = show
        with patch.object(display_service, "StallWatch", FakeWatch):
            with self.assertRaises(KeyboardInterrupt):
                self.run_loop()

        (watch,) = FakeWatch.instances
        self.assertTrue(watch.started)
        self.assertTrue(watch.stopped)


if __name__ == "__main__":
    unittest.main()
