"""What the player's two media servers, Jellyfin (videos) and Navidrome (music), have in common: tidying the address
that was typed, asking the server for something, the queue of downloads, and answering the setup page.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from . import auto_clean, tv_catalog
from .downloads import IDLE_EXIT_SECONDS, lower_thread_priority
from .local_media import copy_download, expected_length
from .web_common import format_file_size

QUEUED, WORKING, DONE, FAILED = "queued", "working", "done", "failed"
CHECK_SECONDS = 2.0  # how often the progress and the free space are looked at

Answer = tuple[int, dict[str, Any]]


class MediaServerError(RuntimeError):
    """Something the person at the setup page should be told, in words they can act on."""


class DownloadCancelled(Exception):
    pass


# ---- the server's address ----------------------------------------------------------------------------------------------


class _NoRedirects(HTTPRedirectHandler):
    """A redirect would carry the sign-in along to wherever it points, so the person is told the address instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise MediaServerError(f"The server sends visitors on to {newurl.split('?')[0]}. Use that address instead.")


OPENER = build_opener(_NoRedirects)


def clean_server_url(text: str, browser_path: str, port: int) -> str:
    """What was typed or pasted as the address of the server itself. Raises MediaServerError.

    `browser_path` is where the server's own web page lives ("/web"): an address copied from the browser ends in it.
    """
    text = text.strip()
    if text and "://" not in text:
        text = "http://" + text
    refusal = f"That is not a server address. It looks like http://192.168.1.20:{port}."
    try:
        parts = urlsplit(text)
        typed_port = parts.port
    except ValueError as error:
        raise MediaServerError(refusal) from error
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise MediaServerError(refusal)
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    path = re.sub(rf"{re.escape(browser_path)}(/.*)?$", "", parts.path).rstrip("/")
    return f"{parts.scheme}://{host}{f':{typed_port}' if typed_port else ''}{quote(path, safe='/%')}"


# ---- downloads -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Download:
    item_id: str
    title: str
    state: str
    message: str = ""
    percent: int = 0

    @property
    def active(self) -> bool:
        return self.state in (QUEUED, WORKING)


class WatchedStream:
    """The server's answer, with a look at the cancel button, the free space and the progress on the way through."""

    def __init__(self, response: Any, look: Callable[[int], None]) -> None:
        self.response = response
        self.look = look
        self.received = 0

    def read(self, size: int) -> bytes:
        self.look(self.received)
        data = self.response.read(size)
        self.received += len(data)
        return data


class DownloadQueue:
    """Downloads one item at a time, in the background of the setup page. A server's own class fills in `fetch`."""

    server_name = "The server"

    def __init__(
        self,
        client_loader: Callable[[], Any],
        pace: Callable[[], float | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client_loader = client_loader
        self.pace = pace
        self.clock = clock
        self._downloads: dict[str, Download] = {}  # in the order they were asked for
        self._cancelled: set[str] = set()
        self._pending: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._looked_at: float | None = None

    def fetch(self, item_id: str) -> str:
        """Download the item and return what to say about it. Raises MediaServerError or DownloadCancelled."""
        raise NotImplementedError

    def after_cancel(self) -> None:
        """Called when a download was cancelled or cleared away, for a server whose items can be half there."""

    def enqueue(self, item_id: str, title: str) -> bool:
        """Queue an item. False when it is already waiting or coming in."""
        with self._lock:
            current = self._downloads.pop(item_id, None)
            if current is not None and current.active:
                self._downloads[item_id] = current
                return False
            self._cancelled.discard(item_id)
            self._downloads[item_id] = Download(item_id, title, QUEUED, "Waiting for its turn")
            self._pending.put(item_id)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name=f"{self.server_name}-downloads", daemon=True)
                self._worker.start()
        return True

    def cancel(self, item_id: str) -> bool:
        """Stop a download that is waiting or coming in, or clear away one that has ended."""
        with self._lock:
            current = self._downloads.get(item_id)
            if current is None:
                return False
            if current.state == WORKING:
                self._cancelled.add(item_id)
                self._downloads[item_id] = replace(current, message="Stopping")
                return True
            del self._downloads[item_id]  # the worker passes over an id that is not waiting any more
        self.after_cancel()
        return True

    def cancel_all(self) -> None:
        for download in self.list():
            self.cancel(download.item_id)

    def list(self) -> list[Download]:
        with self._lock:
            return list(self._downloads.values())

    @property
    def busy(self) -> bool:
        return any(download.active for download in self.list())

    def wait_until_idle(self, timeout: float = 5.0) -> bool:
        """For tests: wait until nothing is waiting or coming in."""
        end = time.monotonic() + timeout
        while self.busy:
            if time.monotonic() >= end:
                return False
            time.sleep(0.01)
        return True

    def say(self, item_id: str, message: str, percent: int = 0) -> None:
        with self._lock:
            current = self._downloads.get(item_id)
            if current is not None and item_id not in self._cancelled:
                self._downloads[item_id] = replace(current, state=WORKING, message=message, percent=percent)

    def check_cancelled(self, item_id: str) -> None:
        if item_id in self._cancelled:
            raise DownloadCancelled

    @staticmethod
    def check_room(root: Path, size: int, exact: bool = True) -> None:
        if not tv_catalog.has_room_for(root, size):
            auto_clean.make_room(needed_bytes=size)  # does nothing unless "free up space automatically" is on
        if not tv_catalog.has_room_for(root, size):
            spare = max(0, tv_catalog.free_bytes(root) - tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD)
            raise MediaServerError(
                f"Not enough room: it needs {'' if exact else 'up to '}{format_file_size(size)} and the player can take {format_file_size(spare)} more."
            )

    @staticmethod
    def check_not_full(path: Path) -> None:
        if tv_catalog.free_bytes(path) < tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD:
            raise MediaServerError("The player ran low on free space, so the download was stopped.")

    def copy(self, item_id: str, response: Any, output: Any, on_progress: Callable[[int], None]) -> int:
        """Copy the server's answer to a file. `on_progress(bytes so far)` is called every CHECK_SECONDS."""
        self._looked_at = None

        def look(received: int) -> None:
            self.check_cancelled(item_id)
            now = self.clock()
            if self._looked_at is None or now - self._looked_at >= CHECK_SECONDS:
                self._looked_at = now
                on_progress(received)

        expected = expected_length(response)
        copy_download(WatchedStream(response, look), output, self.pace)
        written = output.tell()
        if expected is not None and written != expected:
            raise MediaServerError("The download was cut short.")
        return written

    def _end(self, item_id: str, state: str, message: str) -> None:
        with self._lock:
            self._cancelled.discard(item_id)  # it ended before the cancel was seen
            current = self._downloads.get(item_id)
            if current is not None:
                self._downloads[item_id] = replace(current, state=state, message=message, percent=100 if state == DONE else 0)

    def _run(self) -> None:
        lower_thread_priority()
        while True:
            try:
                item_id = self._pending.get(timeout=IDLE_EXIT_SECONDS)
            except queue.Empty:
                with self._lock:
                    if self._pending.empty():
                        self._worker = None
                        return
                continue
            with self._lock:
                waiting = self._downloads.get(item_id)
                wanted = waiting is not None and waiting.state == QUEUED
            if wanted:
                self._download(item_id)

    def _download(self, item_id: str) -> None:
        self.say(item_id, "Starting")
        try:
            message = self.fetch(item_id)
        except DownloadCancelled:
            with self._lock:
                self._downloads.pop(item_id, None)
                self._cancelled.discard(item_id)
            self.after_cancel()
        except MediaServerError as error:
            print(f"{self.server_name} download {item_id} failed: {error}")
            self._end(item_id, FAILED, str(error))
        except Exception as error:  # a download must never take the setup page down
            print(f"{self.server_name} download {item_id} failed: {type(error).__name__}")
            text = f"The connection to {self.server_name} was lost." if connection_lost(error) else "The download could not be completed."
            self._end(item_id, FAILED, text)
        else:
            self._end(item_id, DONE, message)


def connection_lost(error: BaseException) -> bool:
    return isinstance(error, (ConnectionError, TimeoutError)) or type(error).__name__ == "IncompleteRead"


# ---- answering the setup page --------------------------------------------------------------------------------------------


class MediaServerWeb:
    """The requests of one server's card on the setup page. Every answer is JSON.

    The player asks the server on the page's behalf, so the sign-in never reaches the browser.
    """

    def __init__(self, downloads: DownloadQueue) -> None:
        self.downloads = downloads
        self.gets: dict[str, Callable[[dict[str, list[str]]], dict[str, Any]]] = {"items": self.items, "status": self.status}
        self.posts: dict[str, Callable[[dict[str, list[str]]], dict[str, Any]]] = {
            "sign-in": self.sign_in,
            "sign-out": self.sign_out,
            "download": self.download,
            "cancel": self.cancel,
        }

    def get(self, path: str, query: dict[str, list[str]]) -> Answer:
        return self._answer(self.gets.get(path.rsplit("/", 1)[-1]), query)

    def post(self, path: str, fields: dict[str, list[str]]) -> Answer:
        return self._answer(self.posts.get(path.rsplit("/", 1)[-1]), fields)

    @staticmethod
    def _answer(action: Callable[[dict[str, list[str]]], dict[str, Any]] | None, fields: dict[str, list[str]]) -> Answer:
        if action is None:
            return 404, {"ok": False, "message": "Not found."}
        try:
            return 200, {"ok": True, **action(fields)}
        except MediaServerError as error:
            return 200, {"ok": False, "message": str(error)}

    def sign_in(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        raise NotImplementedError

    def sign_out(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        raise NotImplementedError

    def items(self, query: dict[str, list[str]]) -> dict[str, Any]:
        raise NotImplementedError

    def download(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        raise NotImplementedError

    def status(self, _query: dict[str, list[str]]) -> dict[str, Any]:
        return {
            "downloads": [
                {"id": item.item_id, "title": item.title, "state": item.state, "message": item.message, "percent": item.percent}
                for item in self.downloads.list()
            ]
        }

    def cancel(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        self.downloads.cancel(one(fields, "item_id"))
        return self.status({})


def one(fields: dict[str, list[str]], name: str) -> str:
    return fields.get(name, [""])[0].strip()


def start_of_page(query: dict[str, list[str]]) -> int:
    try:
        return max(0, int(one(query, "start") or 0))
    except ValueError:
        return 0
