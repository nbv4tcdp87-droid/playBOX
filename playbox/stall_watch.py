"""Notice when the display loop stops making progress and leave evidence in the log.

On 12 December 2026 a shutdown from the setup page left the e-paper on the playing screen, the Pi was
powered off twelve seconds later by the setup page's own fallback timer, and nothing in the log said
why: the display loop had stopped, but a loop that has stopped cannot write about it. This watcher
lives in a thread of its own. The loop calls beat() once per pass; when no beat has come for
STALL_SECONDS, the watcher prints what every thread is doing (faulthandler's traceback of all threads),
which names the call the loop is stuck in. It prints again every REPEAT_SECONDS while the stall lasts
and says so when the loop runs again.

It costs one wake-up every POLL_SECONDS and one clock read per loop pass.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
from typing import Callable

STALL_SECONDS = 10.0
REPEAT_SECONDS = 60.0
POLL_SECONDS = 5.0


def dump_all_threads() -> None:
    """Write every thread's stack to the log (standard error is the log file under systemd)."""
    try:
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    except (AttributeError, OSError, ValueError, RuntimeError) as error:
        print(f"The thread dump could not be written: {error}", flush=True)


class StallWatch:
    def __init__(
        self,
        stall_seconds: float = STALL_SECONDS,
        repeat_seconds: float = REPEAT_SECONDS,
        poll_seconds: float = POLL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        dump: Callable[[], None] = dump_all_threads,
        say: Callable[[str], None] | None = None,
    ) -> None:
        self.stall_seconds = stall_seconds
        self.repeat_seconds = repeat_seconds
        self.poll_seconds = poll_seconds
        self.clock = clock
        self.dump = dump
        self.say = say or (lambda text: print(text, flush=True))
        self.last_beat = clock()
        self.stalled_since: float | None = None
        self.last_report = 0.0
        self.stalls = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        """The loop is alive. One float store: this runs on every pass."""
        self.last_beat = self.clock()

    def check(self) -> None:
        """One look at the loop; the watcher thread calls this every poll_seconds."""
        now = self.clock()
        silent_for = now - self.last_beat
        if silent_for < self.stall_seconds:
            if self.stalled_since is not None:
                self.say(f"The display loop is running again after about {now - self.stalled_since:.0f} s.")
                self.stalled_since = None
            return
        if self.stalled_since is None:
            self.stalled_since = self.last_beat
            self.stalls += 1
            self.last_report = now
            self.say(
                f"The display loop has not run for {silent_for:.0f} s (stall number {self.stalls}); "
                "what every thread is doing:"
            )
            self.dump()
        elif now - self.last_report >= self.repeat_seconds:
            self.last_report = now
            self.say(f"The display loop has still not run after {now - self.stalled_since:.0f} s; what every thread is doing:")
            self.dump()

    def start(self) -> None:
        if self._thread is not None:
            return
        self.last_beat = self.clock()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="stall-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            try:
                self.check()
            except Exception as error:  # a watcher that dies would leave the next stall unrecorded
                print(f"The stall watcher failed: {error}", flush=True)
