"""The setup page's Manage media tab (Games and Video): listing, removing, and uploading games and videos.

Every test here talks to a real setup server on 127.0.0.1 (an ephemeral port) with the games and videos folders
pointed at temporary directories, so the streaming, the status codes and the clean-up are the real thing.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from playbox import setup_server, tv_catalog
from playbox.config import AppConfig
from playbox.player_control import WebPlayerStatus
from playbox.manage_media_ui import render_games_section, render_video_section
from playbox.setup_server import (
    MAX_POST_BODY_BYTES,
    PAGE,
    SetupHandler,
)
from playbox.wifi import WifiStatus

TOKEN = "tv-test-token"
GIGABYTE = 1024 * 1024 * 1024


def render_games_card(token: str, config: AppConfig | None = None) -> str:
    """The Games and Video sections of the Manage media tab, as one string (the tests look at both)."""
    config = config or AppConfig()
    return render_games_section(token, tv_catalog.scan_games(), config, []) + render_video_section(
        token, tv_catalog.scan_videos(), config, []
    )


def wait_for(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class ServerTestCase(unittest.TestCase):
    """A real setup server, temporary folders, and helpers to talk to it."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.games = self.root / "games"
        self.videos = self.root / "videos"
        env = patch.dict(
            os.environ,
            {
                "PLAYBOX_GAMES_DIR": str(self.games),
                "PLAYBOX_VIDEOS_DIR": str(self.videos),
                "PLAYBOX_CONFIG_DIR": str(self.root / "config"),
                "PLAYBOX_STATE_DIR": str(self.root / "state"),
                "PLAYBOX_MEDIA_DIR": str(self.root / "media"),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PLAYBOX_STORAGE_OWNER", None)
        for patcher in (
            # The card has plenty of room unless a test says otherwise.
            patch.object(tv_catalog, "free_bytes", return_value=50 * GIGABYTE),
            patch.object(SetupHandler, "log_message", lambda *args, **kwargs: None),
            patch("playbox.setup_server.load_config", return_value=AppConfig()),
            patch("playbox.setup_server.wifi_status", return_value=WifiStatus(connected=True, ssid="Home")),
            patch("playbox.setup_server.audiobookshelf_status", return_value=(False, "Not configured")),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), SetupHandler)
        self.httpd.csrf_token = TOKEN
        self.port = self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self._stop_server, thread)

    def _stop_server(self, thread: threading.Thread) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        thread.join(timeout=5)

    # -- helpers -----------------------------------------------------------------------------------------------

    def put(
        self,
        name: str,
        body: bytes = b"data",
        kind: str = "game",
        system: str = "nes",
        token: str | None = TOKEN,
        connection: http.client.HTTPConnection | None = None,
        extra_query: dict | None = None,
    ) -> tuple[int, dict, dict]:
        query = {"kind": kind, "system": system, "name": name}
        query.update(extra_query or {})
        headers = {} if token is None else {"X-CSRF-Token": token}
        owned = connection is None
        connection = connection or http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request("PUT", "/tv/upload?" + urlencode(query), body=body, headers=headers)
            response = connection.getresponse()
            data = json.loads(response.read().decode("utf-8"))
            return response.status, data, dict(response.getheaders())
        finally:
            if owned:
                connection.close()

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read().decode("utf-8", "replace"), dict(response.getheaders())
        finally:
            connection.close()

    def post_form(self, path: str, fields: dict) -> tuple[int, str, dict]:
        body = urlencode(fields).encode("utf-8")
        return self.request(
            "POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"}
        )

    def raw_socket(self) -> socket.socket:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=15)
        self.addCleanup(sock.close)
        return sock

    def upload_head(self, length: int | None, name: str, extra: str = "", token: str | None = TOKEN) -> bytes:
        lines = [
            f"PUT /tv/upload?{urlencode({'kind': 'game', 'system': 'nes', 'name': name})} HTTP/1.1",
            "Host: 127.0.0.1",
        ]
        if token is not None:
            lines.append(f"X-CSRF-Token: {token}")
        if length is not None:
            lines.append(f"Content-Length: {length}")
        if extra:
            lines.append(extra)
        return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")

    @staticmethod
    def read_reply(sock: socket.socket) -> tuple[int, dict]:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1").split("\r\n")
        status = int(lines[0].split()[1])
        length = 0
        for line in lines[1:]:
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1])
        while len(rest) < length:
            chunk = sock.recv(65536)
            if not chunk:
                break
            rest += chunk
        return status, json.loads(rest.decode("utf-8")) if rest else {}

    def files_under_root(self) -> list[str]:
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file())

    def folder_files(self, *parts: str) -> list[str]:
        folder = self.root.joinpath(*parts)
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def stored(self, system: str, name: str) -> Path:
        return self.games / system / name

    def page(self) -> str:
        status, body, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        return body


class UploadAcceptedTests(ServerTestCase):
    def test_each_kind_of_file_is_stored_in_its_own_folder(self) -> None:
        cases = [
            ("game", "nes", "Mario (USA).nes", self.games / "nes"),
            ("game", "snes", "Kart.sfc", self.games / "snes"),
            ("game", "arcade", "pacman.zip", self.games / "arcade"),
            ("video", "", "Movie One.mp4", self.videos),
        ]
        for kind, system, name, folder in cases:
            with self.subTest(name=name):
                body = name.encode() * 50
                status, reply, headers = self.put(name, body, kind=kind, system=system)
                self.assertEqual(status, 200, reply)
                self.assertEqual(reply, {"ok": True, "message": f"Added {name}.", "name": name})
                self.assertTrue(headers["Content-Type"].startswith("application/json"))
                self.assertEqual((folder / name).read_bytes(), body)
                self.assertEqual(oct((folder / name).stat().st_mode & 0o777), "0o644")
                self.assertEqual([path.name for path in folder.iterdir()], [name])  # no temporary file left
        catalog = tv_catalog.scan_catalog()
        self.assertEqual([item.title for item in catalog.games["nes"]], ["Mario"])
        self.assertEqual([item.title for item in catalog.games["arcade"]], ["Pac-Man"])
        self.assertEqual([item.title for item in catalog.videos], ["Movie One"])

    def test_a_large_body_is_written_in_pieces_and_arrives_intact(self) -> None:
        body = bytes(range(256)) * (3 * 1024 * 1024 // 256) + b"tail"  # 3 MB: twelve chunks of 256 KB
        self.assertGreater(len(body), 10 * setup_server.UPLOAD_CHUNK_BYTES)
        status, reply, _ = self.put("Big.sfc", body, system="snes")
        self.assertEqual(status, 200, reply)
        self.assertEqual(self.stored("snes", "Big.sfc").read_bytes(), body)

    def test_the_body_is_never_read_in_one_piece(self) -> None:
        sizes: list[int] = []
        original = setup_server.SetupHandler.store_tv_upload

        def spying(handler, destination, name, length):
            real = handler.rfile

            class Spy:
                def readinto(self, buffer):
                    sizes.append(len(buffer))
                    return real.readinto(buffer)

            handler.rfile = Spy()
            try:
                return original(handler, destination, name, length)
            finally:
                handler.rfile = real

        with patch.object(setup_server, "UPLOAD_CHUNK_BYTES", 1000), patch.object(
            SetupHandler, "store_tv_upload", spying
        ):
            status, reply, _ = self.put("Chunks.nes", b"z" * 5500)
        self.assertEqual(status, 200, reply)
        self.assertGreaterEqual(len(sizes), 6)  # 5,500 bytes in pieces of at most 1,000
        self.assertLessEqual(max(sizes), 1000)

    def test_several_uploads_share_one_connection(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        self.addCleanup(connection.close)
        for index in range(3):
            status, reply, _ = self.put(f"Game {index}.nes", b"abc" * index + b"!", connection=connection)
            self.assertEqual(status, 200, reply)
        self.assertEqual(self.folder_files("games", "nes"), ["Game 0.nes", "Game 1.nes", "Game 2.nes"])

    def test_the_name_is_cleaned_and_the_cleaned_name_is_reported(self) -> None:
        status, reply, _ = self.put("Zelda: Link's <Quest>?.NES", b"rom")
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["name"], "Zelda_ Link's _Quest__.NES")
        self.assertTrue(self.stored("nes", reply["name"]).is_file())

    def test_the_files_are_given_to_the_configured_owner(self) -> None:
        owned: list[Path] = []
        with patch("playbox.storage.apply_configured_owner", side_effect=owned.append), patch(
            "playbox.local_media.apply_configured_owner", side_effect=owned.append
        ):
            status, reply, _ = self.put("Mine.nes", b"rom")
        self.assertEqual(status, 200, reply)
        self.assertIn(self.games / "nes", owned)  # the folders created on the way
        self.assertTrue(
            any(path.parent == self.games / "nes" and path.suffix == ".part" for path in owned),
            owned,
        )  # the file itself, before it is renamed into place


class ReplaceTests(ServerTestCase):
    def test_a_file_with_the_same_name_is_replaced_and_the_reply_says_so(self) -> None:
        self.assertEqual(self.put("Same.nes", b"old")[1]["message"], "Added Same.nes.")
        status, reply, _ = self.put("Same.nes", b"brand new")
        self.assertEqual(status, 200)
        self.assertEqual(reply["message"], "Replaced Same.nes.")
        self.assertEqual(self.stored("nes", "Same.nes").read_bytes(), b"brand new")
        self.assertEqual(self.folder_files("games", "nes"), ["Same.nes"])

    def test_the_old_file_stays_until_the_new_one_is_complete(self) -> None:
        self.put("Keep.nes", b"old rom")
        sock = self.raw_socket()
        sock.sendall(self.upload_head(1_000_000, "Keep.nes") + b"n" * 100_000)
        # While the new one is only partly here, the old one is still the real file and the new bytes are hidden.
        self.assertTrue(wait_for(lambda: any(n.startswith(".upload-") for n in self.folder_files("games", "nes"))))
        self.assertEqual(self.stored("nes", "Keep.nes").read_bytes(), b"old rom")
        self.assertEqual([item.title for item in tv_catalog.scan_games()["nes"]], ["Keep"])
        sock.close()
        self.assertTrue(wait_for(lambda: self.folder_files("games", "nes") == ["Keep.nes"]))
        self.assertEqual(self.stored("nes", "Keep.nes").read_bytes(), b"old rom")

    def test_a_folder_with_that_name_is_not_replaced(self) -> None:
        (self.games / "nes" / "Folder.nes").mkdir(parents=True)
        status, reply, _ = self.put("Folder.nes", b"rom")
        self.assertEqual(status, 400)
        self.assertFalse(reply["ok"])
        self.assertTrue((self.games / "nes" / "Folder.nes").is_dir())
        self.assertEqual(self.folder_files("games", "nes"), ["Folder.nes"])

    def test_a_half_written_file_from_an_earlier_crash_is_cleaned_up(self) -> None:
        folder = self.games / "nes"
        folder.mkdir(parents=True)
        (folder / ".upload-crashed.part").write_bytes(b"x" * 1000)
        (folder / ".hidden-keep.txt").write_bytes(b"not an upload")
        self.assertEqual(self.put("New.nes", b"rom")[0], 200)
        self.assertEqual(self.folder_files("games", "nes"), [".hidden-keep.txt", "New.nes"])


class UploadRefusedTests(ServerTestCase):
    def assertNothingStored(self) -> None:
        self.assertEqual(self.files_under_root(), [])

    def test_a_wrong_csrf_header_is_refused_before_anything_is_written(self) -> None:
        for token in ("wrong-token", "", None, "tv-test-token-and-more", "t\u00f6ken"):
            with self.subTest(token=token):
                status, reply, headers = self.put("Mario.nes", b"rom", token=token)
                self.assertEqual(status, 403)
                self.assertFalse(reply["ok"])
                self.assertIn("expired", reply["message"])
                self.assertEqual(headers.get("Connection"), "close")
        self.assertNothingStored()
        self.assertFalse(self.games.exists())

    def test_the_csrf_form_field_is_not_enough_for_an_upload(self) -> None:
        status, reply, _ = self.put("Mario.nes", b"rom", token=None, extra_query={"csrf_token": TOKEN})
        self.assertEqual(status, 403)
        self.assertNothingStored()

    def test_a_missing_content_length_is_411(self) -> None:
        for extra in ("", "Transfer-Encoding: chunked"):
            with self.subTest(extra=extra):
                sock = self.raw_socket()
                sock.sendall(self.upload_head(None, "Mario.nes", extra=extra))
                status, reply = self.read_reply(sock)
                self.assertEqual(status, 411)
                self.assertFalse(reply["ok"])
                self.assertIn("Content-Length", reply["message"])
        self.assertNothingStored()

    def test_a_bad_content_length_is_400(self) -> None:
        for length in ("abc", "-5", "0"):
            with self.subTest(length=length):
                sock = self.raw_socket()
                sock.sendall(self.upload_head(None, "Mario.nes", extra=f"Content-Length: {length}"))
                status, reply = self.read_reply(sock)
                self.assertEqual(status, 400)
                self.assertFalse(reply["ok"])
        self.assertNothingStored()

    def test_an_empty_file_is_refused(self) -> None:
        status, reply, _ = self.put("Empty.nes", b"")
        self.assertEqual(status, 400)
        self.assertIn("empty", reply["message"])
        self.assertNothingStored()

    def test_a_file_over_the_limit_is_413_and_the_reply_still_arrives(self) -> None:
        with patch.object(tv_catalog, "max_upload_bytes", lambda kind: 10):
            self.assertEqual(self.put("Ten.nes", b"x" * 10)[0], 200)
            status, reply, headers = self.put("Big.nes", b"x" * 200_000)
        self.assertEqual(status, 413)
        self.assertFalse(reply["ok"])
        self.assertIn("Big.nes", reply["message"])
        self.assertEqual(headers.get("Connection"), "close")
        self.assertEqual(self.folder_files("games", "nes"), ["Ten.nes"])

    def test_videos_and_games_have_their_own_limits(self) -> None:
        limits = {"game": 5, "video": 50}
        with patch.object(tv_catalog, "max_upload_bytes", lambda kind: limits[kind]):
            self.assertEqual(self.put("Six.nes", b"x" * 6)[0], 413)
            self.assertEqual(self.put("Six.mp4", b"x" * 6, kind="video", system="")[0], 200)
            self.assertEqual(self.put("Fifty one.mp4", b"x" * 51, kind="video", system="")[0], 413)
        self.assertEqual(self.folder_files("videos"), ["Six.mp4"])

    def test_the_real_size_limits_are_what_the_catalog_says(self) -> None:
        sock = self.raw_socket()
        too_big = tv_catalog.MAX_GAME_UPLOAD_BYTES + 1
        sock.sendall(self.upload_head(too_big, "Huge.nes"))  # headers only: the body is never sent
        with patch.object(setup_server, "UPLOAD_DRAIN_TIMEOUT_SECONDS", 0.1):
            status, reply = self.read_reply(sock)
        self.assertEqual(status, 413)
        self.assertIn("256 MB", reply["message"])
        self.assertNothingStored()

    def test_a_bad_extension_is_400_with_the_accepted_ones_listed(self) -> None:
        cases = [
            ("game", "nes", "virus.exe", [".nes"]),
            ("game", "nes", "notes.txt", [".nes"]),
            ("game", "nes", "noextension", [".nes"]),
            ("game", "nes", "photo.sfc", [".nes"]),  # a SNES file sent to the NES folder
            ("game", "arcade", "pacman.nes", [".zip"]),
            ("video", "", "Movie.exe", [".mp4"]),
            ("video", "", "Game.nes", [".mp4"]),
        ]
        for kind, system, name, expected in cases:
            with self.subTest(name=name):
                status, reply, _ = self.put(name, b"data", kind=kind, system=system)
                self.assertEqual(status, 400)
                self.assertFalse(reply["ok"])
                self.assertIn("not supported", reply["message"])
                for extension in expected:
                    self.assertIn(extension, reply["message"])
        self.assertNothingStored()

    def test_an_unknown_system_or_kind_is_400(self) -> None:
        cases = [
            ("game", "gba"),
            ("game", ""),
            ("game", "../nes"),
            ("game", "NES"),
            ("movie", "nes"),
            ("", ""),
        ]
        for kind, system in cases:
            with self.subTest(kind=kind, system=system):
                status, reply, _ = self.put("Mario.nes", b"data", kind=kind, system=system)
                self.assertEqual(status, 400)
                self.assertFalse(reply["ok"])
                self.assertIn("Unknown system", reply["message"])
        self.assertNothingStored()

    def test_missing_query_values_are_400(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        self.addCleanup(connection.close)
        connection.request("PUT", "/tv/upload", body=b"data", headers={"X-CSRF-Token": TOKEN})
        response = connection.getresponse()
        self.assertEqual(response.status, 400)
        response.read()
        self.assertNothingStored()

    def test_names_that_try_to_leave_the_folder_are_flattened_into_it(self) -> None:
        names = [
            "../../evil.nes",
            "..\\..\\evil2.nes",
            "/etc/passwd.nes",
            "a/../../b.nes",
            "C:\\Windows\\win.nes",
            "..%2F..%2Fenc.nes",
            "nul\x00.nes",
            "tab\t.nes",
            "  spaced .nes",
        ]
        for name in names:
            with self.subTest(name=name):
                status, reply, _ = self.put(name, b"rom")
                self.assertEqual(status, 200, reply)
                self.assertNotIn("/", reply["name"])
                self.assertNotIn("\\", reply["name"])
                self.assertFalse(reply["name"].startswith("."))
        self.assertEqual(
            [path for path in self.files_under_root() if not path.startswith(os.path.join("games", "nes") + os.sep)],
            [],
        )
        self.assertEqual(len(self.folder_files("games", "nes")), len(names))
        self.assertFalse((self.root / "evil.nes").exists())
        self.assertFalse((self.games / "evil.nes").exists())

    def test_names_with_nothing_usable_are_refused(self) -> None:
        for name in ("..", ".", ".nes", "...", "/", "folder/", "", "   "):
            with self.subTest(name=name):
                status, reply, _ = self.put(name, b"rom")
                self.assertEqual(status, 400, (name, reply))
                self.assertFalse(reply["ok"])
        self.assertNothingStored()

    def test_a_very_long_name_is_shortened_not_refused(self) -> None:
        status, reply, _ = self.put("a" * 400 + ".nes", b"rom")
        self.assertEqual(status, 200, reply)
        self.assertLessEqual(len(reply["name"]), tv_catalog.MAX_FILE_NAME_CHARS)
        self.assertTrue(reply["name"].endswith(".nes"))

    def test_no_room_is_507_with_a_clear_message(self) -> None:
        with patch.object(tv_catalog, "has_room_for", return_value=False):
            status, reply, headers = self.put("Mario.nes", b"rom")
        self.assertEqual(status, 507)
        self.assertFalse(reply["ok"])
        self.assertIn("not enough free space", reply["message"])
        self.assertIn("At least 1 GB must stay free", reply["message"])
        self.assertEqual(headers.get("Connection"), "close")
        self.assertNothingStored()

    def test_the_room_check_leaves_the_reserve_free(self) -> None:
        reserve = tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD
        with patch.object(tv_catalog, "free_bytes", return_value=reserve + 10):
            self.assertEqual(self.put("Fits.nes", b"x" * 10)[0], 200)
            self.assertEqual(self.put("Tight.nes", b"x" * 11)[0], 507)
        self.assertEqual(self.folder_files("games", "nes"), ["Fits.nes"])

    def test_running_out_of_space_while_writing_is_507_and_cleans_up(self) -> None:
        def full_disk(*args, **kwargs):
            raise OSError(28, "No space left on device")

        with patch("playbox.setup_server.os.fsync", full_disk), patch(
            "playbox.setup_server.print", create=True
        ):
            status, reply, _ = self.put("Mario.nes", b"rom" * 1000)
        self.assertEqual(status, 507)
        self.assertIn("ran out of space", reply["message"])
        self.assertEqual(self.folder_files("games", "nes"), [])

    def test_a_failure_while_saving_is_500_and_cleans_up(self) -> None:
        with patch("playbox.setup_server.finalize_storage_file", side_effect=KeyError("playbox")), patch(
            "playbox.setup_server.print", create=True
        ):
            status, reply, _ = self.put("Mario.nes", b"rom")
        self.assertEqual(status, 500)
        self.assertFalse(reply["ok"])
        self.assertEqual(self.folder_files("games", "nes"), [])


class AbortAndStallTests(ServerTestCase):
    def test_a_client_that_hangs_up_mid_body_leaves_no_file_behind(self) -> None:
        sock = self.raw_socket()
        sock.sendall(self.upload_head(2_000_000, "Half.nes") + b"h" * 300_000)
        folder = self.games / "nes"
        self.assertTrue(wait_for(lambda: any(n.startswith(".upload-") for n in self.folder_files("games", "nes"))))
        sock.close()
        self.assertTrue(wait_for(lambda: self.folder_files("games", "nes") == []), self.folder_files("games", "nes"))
        self.assertFalse((folder / "Half.nes").exists())
        # The server is still fine and the upload lock was let go.
        self.assertTrue(wait_for(lambda: not setup_server._TV_UPLOAD_LOCK.locked()))
        self.assertEqual(self.put("After.nes", b"rom")[0], 200)

    def test_a_client_that_hangs_up_after_a_partial_header_body_is_cleaned_up_too(self) -> None:
        sock = self.raw_socket()
        sock.sendall(self.upload_head(1000, "Tiny.nes") + b"x" * 10)
        sock.shutdown(socket.SHUT_WR)  # clean close with a short body
        status = 429
        deadline = time.monotonic() + 5
        while status == 429 and time.monotonic() < deadline:  # busy only while the server is still cleaning up
            status = self.put("After.nes", b"rom")[0]
            time.sleep(0.02)
        self.assertEqual(status, 200)
        self.assertEqual(self.folder_files("games", "nes"), ["After.nes"])

    def test_a_stalled_upload_times_out_and_cleans_up(self) -> None:
        with patch.object(setup_server, "UPLOAD_SOCKET_TIMEOUT_SECONDS", 0.3):
            sock = self.raw_socket()
            sock.sendall(self.upload_head(1_000_000, "Stuck.nes") + b"s" * 1000)
            status, reply = self.read_reply(sock)  # the server gives up and says so
        self.assertEqual(status, 408)
        self.assertFalse(reply["ok"])
        self.assertIn("stalled", reply["message"])
        self.assertEqual(self.folder_files("games", "nes"), [])
        self.assertEqual(self.put("After.nes", b"rom")[0], 200)

    def test_the_socket_timeout_is_set_only_for_uploads(self) -> None:
        seen: list[float | None] = []
        original = SetupHandler.receive_tv_upload

        def spying(handler, query):
            seen.append(handler.connection.gettimeout())
            return original(handler, query)

        with patch.object(SetupHandler, "receive_tv_upload", spying):
            self.assertEqual(self.put("Timed.nes", b"rom")[0], 200)
        self.assertEqual(seen, [setup_server.UPLOAD_SOCKET_TIMEOUT_SECONDS])
        self.assertIsNone(SetupHandler.timeout)  # other routes keep their own behaviour

    def test_only_one_upload_runs_at_a_time(self) -> None:
        sock = self.raw_socket()
        sock.sendall(self.upload_head(1_000_000, "First.nes") + b"f" * 1000)
        self.assertTrue(wait_for(lambda: any(n.startswith(".upload-") for n in self.folder_files("games", "nes"))))
        status, reply, headers = self.put("Second.nes", b"rom")
        self.assertEqual(status, 429)
        self.assertIn("Another upload", reply["message"])
        self.assertEqual(headers.get("Connection"), "close")
        sock.close()
        self.assertTrue(wait_for(lambda: not setup_server._TV_UPLOAD_LOCK.locked()))
        self.assertEqual(self.folder_files("games", "nes"), [])
        self.assertEqual(self.put("Second.nes", b"rom")[0], 200)


class DeleteTests(ServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        for name, kind, system in (
            ("Mario.nes", "game", "nes"),
            ("Kart.sfc", "game", "snes"),
            ("pacman.zip", "game", "arcade"),
            ("Movie.mp4", "video", ""),
        ):
            self.assertEqual(self.put(name, b"rom", kind=kind, system=system)[0], 200)

    def delete(self, kind: str, path: str, token: str | None = TOKEN) -> tuple[int, str, dict]:
        fields = {"kind": kind, "path": path}
        if token is not None:
            fields["csrf_token"] = token
        return self.post_form("/tv/delete", fields)

    def test_delete_removes_one_game_or_video_and_returns_to_the_page(self) -> None:
        for kind, path, gone in (
            ("game", "nes/Mario.nes", self.games / "nes" / "Mario.nes"),
            ("game", "arcade/pacman.zip", self.games / "arcade" / "pacman.zip"),
            ("video", "Movie.mp4", self.videos / "Movie.mp4"),
        ):
            with self.subTest(path=path):
                status, _, headers = self.delete(kind, path)
                self.assertEqual(status, 303)
                self.assertEqual(headers["Location"], "/")
                self.assertFalse(gone.exists())
        self.assertTrue((self.games / "snes" / "Kart.sfc").exists())
        self.assertEqual(self.folder_files("games", "nes"), [])

    def test_delete_needs_the_csrf_token(self) -> None:
        for token in (None, "wrong"):
            status, body, _ = self.delete("game", "nes/Mario.nes", token=token)
            self.assertEqual(status, 403)
        self.assertTrue((self.games / "nes" / "Mario.nes").exists())

    def test_delete_cannot_escape_the_two_folders(self) -> None:
        outside = self.root / "outside.nes"
        outside.write_bytes(b"precious")
        (self.root / "sibling").mkdir()
        (self.root / "sibling" / "other.mp4").write_bytes(b"precious")
        (self.games / "nes" / "link.nes").symlink_to(outside)
        (self.games / "nes" / "notes.txt").write_bytes(b"not a game")
        (self.games / "nes" / ".hidden.nes").write_bytes(b"hidden")
        attempts = [
            ("game", "../outside.nes"),
            ("game", "nes/../../outside.nes"),
            ("game", str(outside)),
            ("game", "/etc/passwd"),
            ("game", "../sibling/other.mp4"),
            ("game", "nes/../nes/Mario.nes"),  # inside, but not the listed spelling
            ("game", "nes/link.nes"),  # a link out of the folder
            ("game", "nes/notes.txt"),  # not a game the catalog lists
            ("game", "nes/.hidden.nes"),
            ("game", "nes"),  # a folder
            ("game", "nes/"),
            ("game", ""),
            ("game", "."),
            ("game", "nes/Mario.nes\x00.txt"),
            ("video", "../games/nes/Mario.nes"),
            ("video", "nes/Mario.nes"),  # the right file, the wrong kind
            ("game", "Movie.mp4"),  # a video named as a game
            ("movie", "Movie.mp4"),
            ("", "Movie.mp4"),
        ]
        for kind, path in attempts:
            with self.subTest(kind=kind, path=path):
                status, body, _ = self.delete(kind, path)
                self.assertEqual(status, 200)
                self.assertIn("That file is not stored on the player.", body)
        self.assertEqual(outside.read_bytes(), b"precious")
        self.assertEqual((self.root / "sibling" / "other.mp4").read_bytes(), b"precious")
        self.assertEqual((self.games / "nes" / "Mario.nes").read_bytes(), b"rom")
        self.assertTrue((self.games / "nes" / "notes.txt").exists())
        self.assertTrue((self.games / "nes" / ".hidden.nes").exists())
        self.assertTrue((self.videos / "Movie.mp4").exists())

    def test_deleting_a_file_in_a_subfolder_uses_its_listed_path(self) -> None:
        sub = self.games / "nes" / "Mine"
        sub.mkdir()
        (sub / "One.nes").write_bytes(b"rom")
        self.assertIn('value="nes/Mine/One.nes"', self.page())
        self.assertEqual(self.delete("game", "nes/Mine/One.nes")[0], 303)
        self.assertFalse((sub / "One.nes").exists())

    def test_the_delete_route_is_not_reachable_without_a_post(self) -> None:
        status, _, _ = self.request("GET", "/tv/delete")
        self.assertEqual(status, 404)


class TabTests(ServerTestCase):
    def test_the_page_has_the_manage_media_tab_with_games_and_video_sections(self) -> None:
        page = self.page()
        self.assertIn('data-tab-target="media">Manage media</button>', page)
        self.assertIn('data-tab-panel="media" hidden', page)
        for old in ('data-tab-target="games"', 'data-tab-target="offline"', 'data-tab-target="connections"'):
            self.assertNotIn(old, page)
        for kind in ("audiobooks", "games", "video", "podcasts"):
            self.assertIn(f'data-media-choice="{kind}"', page)
            self.assertIn(f'data-media-section="{kind}"', page)
        self.assertIn('id="games-heading">Games</h2>', page)
        self.assertIn('id="video-heading">Video</h2>', page)

    def test_an_empty_card_says_so_and_shows_free_space_and_what_is_accepted(self) -> None:
        card = render_games_card("tok")
        for text in (
            "No NES games on the player yet.",
            "No SNES games on the player yet.",
            "No Arcade games on the player yet.",
            "No videos on the player yet.",
            "Free space on the player: <strong>53.7 GB</strong>",
            "less than 1 GB free",
            "pacman.zip",
            "galaga.zip",
            "FinalBurn Neo",
            ".nes",
            ".sfc",
            ".mp4",
            "256 MB",
            "8 GB",
        ):
            self.assertIn(text, card)
        self.assertEqual(card.count('action="/media/remove"'), 0)

    def test_the_card_lists_titles_file_names_and_sizes_with_a_remove_button(self) -> None:
        folder = self.games / "nes"
        folder.mkdir(parents=True)
        (folder / "Super_Mario_Bros._(USA).nes").write_bytes(b"x" * 40_960)
        (self.games / "arcade").mkdir()
        (self.games / "arcade" / "pacman.zip").write_bytes(b"x" * 3_500_000)
        self.videos.mkdir()
        (self.videos / "Big Movie.mp4").write_bytes(b"x" * 2_300_000)
        card = render_games_card("tok")
        self.assertIn('<div class="setting-name">Super Mario Bros.</div>', card)
        self.assertIn("Super_Mario_Bros._(USA).nes &middot; 41 KB", card)
        self.assertIn('<div class="setting-name">Pac-Man</div>', card)
        self.assertIn("pacman.zip &middot; 3.5 MB", card)
        self.assertIn('<div class="setting-name">Big Movie</div>', card)
        self.assertIn("Big Movie.mp4 &middot; 2.3 MB", card)
        self.assertEqual(card.count('action="/media/remove"'), 3)
        # two on/off switches, the three Remove forms, a Rename form for each row but the arcade game, and the
        # "Remove selected" form of each section
        self.assertEqual(card.count('name="csrf_token" value="tok"'), 9)
        self.assertEqual(card.count('action="/media/remove-many"'), 2)
        self.assertEqual(card.count('action="/media/rename"'), 2)
        self.assertIn("Arcade games are found by file name, so they cannot be renamed.", card)
        self.assertIn("/media/download?kind=game&amp;path=nes/Super_Mario_Bros._%28USA%29.nes", card)
        self.assertIn("/media/download?kind=video&amp;path=Big%20Movie.mp4", card)
        self.assertIn('name="kind" value="game"', card)
        self.assertIn('name="kind" value="video"', card)
        self.assertIn('name="path" value="nes/Super_Mario_Bros._(USA).nes"', card)
        self.assertIn('name="path" value="arcade/pacman.zip"', card)
        self.assertIn('name="path" value="Big Movie.mp4"', card)
        self.assertIn("No SNES games on the player yet.", card)

    def test_the_whole_page_lists_the_stored_files(self) -> None:
        self.put("Listed.sfc", b"rom", system="snes")
        self.put("Clip.mp4", b"vid", kind="video", system="")
        page = self.page()
        self.assertIn("Listed.sfc &middot; 3 bytes", page)
        self.assertIn("Clip.mp4 &middot; 3 bytes", page)

    def test_file_names_are_escaped_everywhere_they_appear(self) -> None:
        folder = self.games / "nes"
        folder.mkdir(parents=True)
        for name in ("<script>one;.nes", '"><img src=x onerror=boom>.nes', "a&b.nes"):
            (folder / name).write_bytes(b"rom")
        self.videos.mkdir()
        (self.videos / "<script>two;.mp4").write_bytes(b"vid")
        page = self.page()
        self.assertNotIn("<script>one;", page)
        self.assertNotIn("<script>two;", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;script&gt;one;.nes", page)
        self.assertIn("&lt;script&gt;two;.mp4", page)
        self.assertIn('value="nes/&quot;&gt;&lt;img src=x onerror=boom&gt;.nes"', page)
        self.assertIn("a&amp;b.nes", page)
        # The Remove buttons name the file in an attribute, so that is escaped too.
        self.assertIn('aria-label="Remove &lt;script&gt;one;"', page)
        self.assertIn('aria-label="Remove &lt;script&gt;two;"', page)

    def test_every_post_form_in_the_card_carries_the_csrf_token(self) -> None:
        self.put("One.nes", b"rom")
        self.put("Clip.mp4", b"vid", kind="video", system="")
        page = self.page()
        forms = re.findall(r'<form\b[^>]*action="/media/(?:remove|rename|remove-many)"[^>]*>(.*?)</form>', page, flags=re.DOTALL)
        # a Remove and a Rename form for each of the two files, and a "Remove selected" form for games and for video
        self.assertEqual(len(forms), 6)
        for form in forms:
            self.assertIn(f'name="csrf_token" value="{TOKEN}"', form)
        for remove in re.findall(r'<form\b[^>]*action="/media/remove"[^>]*>', page):
            self.assertIn("data-confirm=", remove)

    def test_the_upload_controls_and_script_are_on_the_page(self) -> None:
        page = self.page()
        for text in (
            'data-tv-upload data-max-game="268435456" data-max-video="8589934592"',
            'data-spare-game="',
            'value="game:nes">NES</option>',
            'value="game:snes">SNES</option>',
            'value="game:arcade">Arcade</option>',
            '<input type="hidden" value="video:" data-tv-destination>',
            'type="file" multiple data-tv-files',
            "data-tv-start",
            "data-tv-progress",
            'request.open("PUT", "/tv/upload?kind="',
            'request.setRequestHeader("X-CSRF-Token", csrfToken)',
            "request.upload.onprogress",
            "request.send(file)",
        ):
            self.assertIn(text, page)
        self.assertIn("/tv/upload", PAGE)
        self.assertIn('document.querySelectorAll("[data-tv-upload]").forEach(initTvUpload)', PAGE)

    def test_leaving_the_page_while_an_upload_runs_is_guarded(self) -> None:
        # Remove and Rename submit a form, which reloads the page and cancels the upload running inside it.
        page = self.page()
        for text in (
            "window.playboxUploading = true;",
            "window.playboxUploading = false;",
            'window.addEventListener("beforeunload"',
            "if (window.playboxUploading) {",
            "An upload is still running. Removing something now would reload this page and cancel it.",
        ):
            self.assertIn(text, page)
        # The flag goes up before the first file is sent and down after the last one, before the page reloads itself.
        self.assertLess(page.index("window.playboxUploading = true;"), page.index("uploadTvFile(file, where[0], where[1]"))
        self.assertLess(page.index("window.playboxUploading = false;"), page.index("window.location.reload(); }, 1000)"))

    def test_the_spare_space_in_the_card_is_free_space_minus_the_reserve(self) -> None:
        with patch.object(tv_catalog, "free_bytes", return_value=tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD + 5000):
            card = render_games_card("tok")
        self.assertIn('data-spare-game="5000" data-spare-video="5000"', card)
        with patch.object(tv_catalog, "free_bytes", return_value=100):
            card = render_games_card("tok")
        self.assertIn('data-spare-game="0" data-spare-video="0"', card)

    def test_a_different_volume_for_videos_shows_both_free_spaces(self) -> None:
        def free(path: Path) -> int:
            return 2_000_000_000 if Path(path) == self.videos else 9_000_000_000

        with patch.object(tv_catalog, "free_bytes", free):
            card = render_games_card("tok")
        games_part, video_part = card.split('aria-labelledby="video-heading"')
        self.assertIn("Free space on the player: <strong>9.0 GB</strong>", games_part)
        self.assertIn("Free space on the player: <strong>2.0 GB</strong>", video_part)


class OtherRoutesUnchangedTests(ServerTestCase):
    def raw_post_head(self, length: int) -> bytes:
        return (
            f"POST /settings/click HTTP/1.1\r\nHost: x\r\nContent-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {length}\r\n\r\n"
        ).encode("ascii")

    def test_a_form_post_over_64_kb_is_still_refused_with_413(self) -> None:
        sock = self.raw_socket()
        sock.sendall(self.raw_post_head(MAX_POST_BODY_BYTES + 1))
        data = b""
        while b"</html>" not in data:  # the connection stays open, so read until the page is complete
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        data = data.decode("utf-8")
        self.assertTrue(data.startswith("HTTP/1.1 413"), data)
        self.assertIn("Request is too large.", data)

    def test_a_form_post_of_exactly_64_kb_is_still_read(self) -> None:
        fields = urlencode({"csrf_token": TOKEN, "kind": "game", "path": "nes/none.nes"})
        padding = "&pad=" + "a" * (MAX_POST_BODY_BYTES - len(fields) - 5)
        body = (fields + padding).encode("ascii")
        self.assertEqual(len(body), MAX_POST_BODY_BYTES)
        status, text, _ = self.request("POST", "/tv/delete", body, {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 200)
        self.assertIn("That file is not stored on the player.", text)

    def test_a_form_post_without_the_token_is_still_403(self) -> None:
        status, text, _ = self.post_form("/settings/click", {"enabled": "1"})
        self.assertEqual(status, 403)
        self.assertIn("This page has expired", text)

    def test_unknown_posts_are_still_404_including_the_upload_path(self) -> None:
        for path in ("/nope", "/tv/upload", "/tv"):
            status, _, _ = self.post_form(path, {"csrf_token": TOKEN})
            self.assertEqual(status, 404, path)

    def test_a_put_anywhere_else_is_still_unsupported(self) -> None:
        for path in ("/", "/wifi", "/tv", "/tv/delete", "/player/status"):
            status, body, headers = self.request("PUT", path, b"data", {"X-CSRF-Token": TOKEN})
            self.assertEqual(status, 501, path)
            self.assertIn("Unsupported method", body)
        self.assertEqual(self.files_under_root(), [])

    def test_gets_are_unchanged(self) -> None:
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        self.assertEqual(self.request("GET", "/tv/upload")[0], 404)
        self.assertEqual(self.request("GET", "/assets/playbox-logo.svg")[0], 200)
        self.assertEqual(self.request("GET", "/assets/playbox-icon.svg")[0], 200)
        self.assertEqual(self.request("GET", "/assets/chapter-logo.png")[0], 404)
        self.assertEqual(self.request("GET", "/assets/../setup_server.py")[0], 404)
        self.assertEqual(self.request("GET", "/player/status")[0], 200)

    def test_other_options_and_methods_are_not_opened_up(self) -> None:
        for method in ("OPTIONS", "DELETE", "PATCH"):
            status, _, _ = self.request(method, "/tv/upload", headers={"X-CSRF-Token": TOKEN})
            self.assertEqual(status, 501, method)


if __name__ == "__main__":
    unittest.main()
