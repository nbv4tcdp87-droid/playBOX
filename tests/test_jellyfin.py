"""Videos from Jellyfin, against a small stand-in server on 127.0.0.1 that answers the way Jellyfin 12.4 does."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from playbox import jellyfin_store, media_manage, setup_server, tv_catalog
from playbox.config import AppConfig, load_config, save_config
from playbox.jellyfin import JellyfinClient, JellyfinError, SignInExpired, clean_server_url, plan_download
from playbox.jellyfin_downloads import VideoDownloads, remove_stale_parts, stored_name
from playbox.jellyfin_ui import render_jellyfin_card
from playbox.jellyfin_web import JellyfinWeb
from playbox.media_server import MediaServerError
from playbox.mp4_finish import NotFragmented, finish_mp4
from playbox.tv_activity import TvActivity

from tests.test_mp4_finish import film
from tests.test_setup_tv_upload import TOKEN, ServerTestCase, wait_for

GIGABYTE = 1024**3
LIBRARY, SHOW, MOVIE, SMALL, EPISODE = ("a" * 32, "b" * 32, "c" * 32, "d" * 32, "e" * 32)
FILM_SECONDS = 5000 / 24000  # what tests.test_mp4_finish.film() holds
ORIGINAL = b"an original file " * 4000


def video(item_id: str, name: str, codec: str = "h264", kind: str = "Movie", seconds: float = FILM_SECONDS, **more) -> dict:
    """An item the way the server lists it. `video_`, `sound_` and `source_` arguments change one detail."""
    picture = {
        "Type": "Video", "Index": 0, "Codec": codec, "Width": 1920, "Height": 1080, "BitDepth": 8, "Level": 40, "Profile": "High",
        "RealFrameRate": 23.976, "BitRate": 4_000_000, "IsInterlaced": False, "IsAnamorphic": False,
    }
    sound = {"Type": "Audio", "Index": 1, "Codec": "aac", "Channels": 2}
    source = {"Id": item_id, "Container": "mkv", "Size": len(ORIGINAL), "Bitrate": 4_200_000, "DefaultAudioStreamIndex": 1}
    item = {"Id": item_id, "Name": name, "Type": kind, "IsFolder": False, "RunTimeTicks": int(seconds * 10_000_000)}
    for key, value in more.items():
        target, _, field = key.partition("_")
        {"video": picture, "sound": sound, "source": source}.get(target, item)[field or key] = value
    item["MediaSources"] = [{**source, "RunTimeTicks": item["RunTimeTicks"], "MediaStreams": [picture, sound]}]
    return item


class FakeJellyfin(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.token = "good-token"
        self.logins: list[dict] = []
        self.requests: list[tuple[str, str, dict, str]] = []  # method, path, query, Authorization
        self.stream = film()[0]
        self.hold: threading.Event | None = None  # a conversion waits for this after its first piece
        self.cut_original = False
        self.items = {
            MOVIE: video(MOVIE, "Big: The Film", "hevc", ProductionYear=1999, video_BitDepth=10),
            SMALL: video(SMALL, "Small Film", ProductionYear=2001),
            EPISODE: video(EPISODE, "Pilot", "hevc", "Episode", SeriesName="The Show", ParentIndexNumber=1, IndexNumber=2),
        }

    def paths(self, method: str = "GET") -> list[str]:
        return [path for verb, path, _query, _auth in self.requests if verb == method]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:
        pass

    def reply(self, data=None, status: int = 200, body: bytes | None = None) -> None:
        body = body if body is not None else json.dumps(data).encode() if data is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self) -> None:
        server: FakeJellyfin = self.server
        parts = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        auth = self.headers.get("Authorization", "")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        server.requests.append((self.command, parts.path, query, auth))
        if parts.path == "/Users/AuthenticateByName":
            server.logins.append(json.loads(body))
            if server.logins[-1]["Username"] == "blocked":
                return self.reply(status=403)
            if server.logins[-1] != {"Username": "kids", "Pw": " pass word& "}:
                return self.reply(status=401)
            return self.reply({"AccessToken": server.token, "User": {"Id": "user-1", "Name": "Kids <3"}})
        if f'Token="{server.token}"' not in auth:
            return self.reply(status=401)
        if self.command in ("DELETE", "POST"):
            return self.reply(status=204)
        if parts.path == "/UserViews":
            return self.reply({"Items": [
                {"Id": LIBRARY, "Name": "Films", "Type": "CollectionFolder", "CollectionType": "movies"},
                {"Id": "f" * 32, "Name": "Songs", "Type": "CollectionFolder", "CollectionType": "music"},
            ], "TotalRecordCount": 2})
        if parts.path == "/Items":
            return self.reply({"Items": [{"Id": SHOW, "Name": "The Show", "Type": "Series"}, *server.items.values()], "TotalRecordCount": 90})
        found = re.fullmatch(r"/Items/(\w+)", parts.path)
        if found:
            item = server.items.get(found[1])
            return self.reply(item) if item else self.reply(status=404)
        if parts.path.endswith("/stream") and query.get("static") == "true":
            if not server.cut_original:
                return self.reply(body=ORIGINAL)
            self.send_response(200)
            self.send_header("Content-Length", str(len(ORIGINAL)))
            self.end_headers()
            self.wfile.write(ORIGINAL[:100])
            self.close_connection = True
            return None
        if parts.path.endswith("/stream.mp4"):
            return self.convert(server)
        return self.reply(status=404)

    def convert(self, server: FakeJellyfin) -> None:
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for piece in (server.stream[:600], server.stream[600:]):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                self.wfile.flush()
                if server.hold is not None:
                    server.hold.wait(10)
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            self.close_connection = True

    do_GET = do_POST = do_DELETE = handle_any


class JellyfinTestCase(unittest.TestCase):
    """A stand-in server, and temporary folders for the player."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.videos = self.root / "videos"
        names = {"VIDEOS_DIR": "videos", "GAMES_DIR": "games", "CONFIG_DIR": "config", "STATE_DIR": "state", "MEDIA_DIR": "media"}
        for patcher in (
            patch.dict(os.environ, {f"PLAYBOX_{key}": str(self.root / value) for key, value in names.items()}),
            patch.object(tv_catalog, "free_bytes", return_value=50 * GIGABYTE),
            patch("builtins.print"),  # the service log
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("PLAYBOX_STORAGE_OWNER", None)
        self.jellyfin = FakeJellyfin()
        thread = threading.Thread(target=self.jellyfin.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.jellyfin.server_close)
        self.addCleanup(self.jellyfin.shutdown)
        self.client = JellyfinClient(self.jellyfin.url, "good-token", "user-1", "device-1")
        self.downloads = VideoDownloads(lambda: self.client)

    def download(self, item_id: str):
        self.downloads.enqueue(item_id, "A title")
        self.assertTrue(self.downloads.wait_until_idle())
        return next((item for item in self.downloads.list() if item.item_id == item_id), None)

    def converting(self) -> bool:
        return f"/Videos/{MOVIE}/stream.mp4" in self.jellyfin.paths()

    def files(self) -> list[str]:
        return sorted(str(path.relative_to(self.videos)) for path in self.videos.rglob("*") if path.is_file())


class AddressTest(unittest.TestCase):
    def test_what_people_paste_becomes_the_address_of_the_server(self) -> None:
        for typed, wanted in {
            "http://192.168.1.20:8096/": "http://192.168.1.20:8096",
            " 192.168.1.20:8096 ": "http://192.168.1.20:8096",
            "http://192.168.1.20:8096/web/#/home.html": "http://192.168.1.20:8096",
            "http://192.168.1.20:8096/web/index.html": "http://192.168.1.20:8096",
            "https://tv.example.org/jellyfin/": "https://tv.example.org/jellyfin",
            "http://[fe80::1]:8096": "http://[fe80::1]:8096",
        }.items():
            self.assertEqual(clean_server_url(typed), wanted)

    def test_anything_else_is_refused(self) -> None:
        for typed in ("", "   ", "ftp://server", "http://", "http://server:port", "http://name:secret@server", "file:///etc/passwd"):
            with self.assertRaises(MediaServerError, msg=typed):
                clean_server_url(typed)


class PlanTest(unittest.TestCase):
    """What is copied as it is and what the server must convert."""

    def original(self, codec: str = "h264", **more) -> bool:
        return plan_download(video(MOVIE, "Film", codec, **more), "device-1").original

    def test_a_video_the_player_can_play_is_copied_as_it_is(self) -> None:
        plan = plan_download(video(MOVIE, "Film"), "device-1")
        self.assertTrue(plan.original)
        self.assertEqual((plan.path, plan.query["static"], plan.extension, plan.size), (f"/Videos/{MOVIE}/stream", "true", ".mkv", len(ORIGINAL)))
        self.assertEqual(plan_download(video(MOVIE, "Film", source_Container="mov,mp4,m4a"), "x").extension, ".mp4")

    def test_anything_the_player_could_not_play_well_is_converted(self) -> None:
        self.assertFalse(self.original("hevc"))
        for name, value in {
            "video_BitDepth": 10, "video_Width": 3840, "video_Height": 1440, "video_Level": 51, "video_RealFrameRate": 59.94,
            "video_IsInterlaced": True, "video_IsAnamorphic": True, "video_Profile": "High 4:2:2", "sound_Codec": "dts",
            "source_Container": "avi", "source_Bitrate": 25_000_000, "source_Size": None,
        }.items():
            self.assertFalse(self.original(**{name: value}), name)

    def test_another_sound_track_than_the_first_needs_a_conversion_that_picks_it(self) -> None:
        item = video(MOVIE, "Film", source_DefaultAudioStreamIndex=2)
        item["MediaSources"][0]["MediaStreams"].append({"Type": "Audio", "Index": 2, "Codec": "aac"})
        plan = plan_download(item, "device-1")
        self.assertFalse(plan.original)
        self.assertEqual(plan.query["audioStreamIndex"], 2)

    def test_a_conversion_asks_for_what_the_player_can_play(self) -> None:
        query = plan_download(video(MOVIE, "Film", "hevc"), "device-1").query
        wanted = {"static": "false", "videoCodec": "h264", "audioCodec": "aac", "maxWidth": 1920, "maxHeight": 1080, "maxVideoBitDepth": 8, "maxFramerate": 30}
        self.assertEqual({key: query[key] for key in wanted}, wanted)

    def test_the_bits_asked_for_follow_the_original_within_limits(self) -> None:
        def rate(codec: str, bits: int | None) -> int:
            return plan_download(video(MOVIE, "Film", codec, video_BitRate=bits, sound_Codec="dts", source_Bitrate=None), "x").query["videoBitRate"]

        self.assertEqual(rate("hevc", 1_600_000), 3_200_000)
        self.assertEqual(rate("h264", 2_000_000), 2_400_000)
        self.assertEqual(rate("hevc", 200_000), 1_500_000)
        self.assertEqual(rate("hevc", 40_000_000), 6_100_000)  # below 6.1 Mbit/s Jellyfin would shrink the picture
        self.assertEqual(rate("hevc", None), 6_100_000)

    def test_an_item_without_a_video_file_is_refused(self) -> None:
        with self.assertRaises(JellyfinError):
            plan_download({"Id": MOVIE, "Name": "Missing", "Type": "Movie"}, "device-1")


class NameTest(unittest.TestCase):
    def test_films_and_episodes_get_names_the_menu_shows_well(self) -> None:
        self.assertEqual(stored_name(video(MOVIE, "Am\u00e9lie", ProductionYear=2001), ".mp4"), "Amelie (2001).mp4")
        self.assertEqual(stored_name(video(MOVIE, "Mission: Impossible \u2013 Two", ProductionYear=2000), ".mp4"), "Mission - Impossible - Two (2000).mp4")
        episode = video(EPISODE, "What\u2019s Up?", kind="Episode", SeriesName="The Show (US)", ParentIndexNumber=1, IndexNumber=2)
        self.assertEqual(stored_name(episode, ".mkv"), "The Show - US/S01E02 What's Up.mkv")

    def test_a_name_can_never_leave_the_videos_folder(self) -> None:
        for name in ("../../etc/passwd", "..", "/", "\u6620\u753b", ".hidden", "a" * 500):
            relative = stored_name(video(MOVIE, name, kind="Episode", SeriesName=name, IndexNumber=1), ".mp4")
            parts = Path(relative).parts
            self.assertLessEqual(len(parts), 2)
            self.assertFalse(any(part.startswith(".") for part in parts), relative)
            self.assertTrue(relative.endswith(".mp4") and len(parts[-1]) <= 200, relative)


class DownloadTest(JellyfinTestCase):
    def test_a_converted_video_arrives_whole_and_as_a_normal_mp4(self) -> None:
        result = self.download(MOVIE)
        self.assertEqual((result.state, result.percent), ("done", 100))
        self.assertEqual(self.files(), ["Big - The Film (1999).mp4"])
        path = self.videos / self.files()[0]
        with self.assertRaises(NotFragmented):
            finish_mp4(path)
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual([entry.title for entry in tv_catalog.scan_videos()], ["Big - The Film"])
        self.assertEqual(jellyfin_store.on_player(), {MOVIE: "Big - The Film (1999).mp4"})
        self.assertEqual(self.jellyfin.paths("DELETE"), [])

    def test_a_fitting_video_is_copied_byte_for_byte_and_an_episode_goes_in_its_shows_folder(self) -> None:
        self.assertEqual(self.download(SMALL).state, "done")
        self.assertEqual((self.videos / "Small Film (2001).mkv").read_bytes(), ORIGINAL)
        self.assertEqual(self.download(EPISODE).state, "done")
        self.assertIn("The Show/S01E02 Pilot.mp4", self.files())

    def test_a_conversion_that_stops_part_way_is_not_kept(self) -> None:
        self.jellyfin.items[MOVIE]["MediaSources"][0]["RunTimeTicks"] = 90 * 60 * 10_000_000
        result = self.download(MOVIE)
        self.assertEqual(result.state, "failed")
        self.assertIn("of 90 minutes", result.message)
        self.jellyfin.stream = self.jellyfin.stream[:-60]
        self.assertIn("before the end", self.download(MOVIE).message)
        self.jellyfin.stream = b""
        self.assertIn("before the end", self.download(MOVIE).message)
        self.assertEqual((self.files(), jellyfin_store.load()), ([], {}))

    def test_an_original_cut_short_is_not_kept(self) -> None:
        self.jellyfin.cut_original = True
        self.assertEqual(self.download(SMALL).state, "failed")
        self.assertEqual(self.files(), [])

    def test_a_full_card_is_noticed_before_and_during_a_download(self) -> None:
        with patch.object(tv_catalog, "free_bytes", return_value=GIGABYTE // 2):
            self.assertIn("Not enough room", self.download(MOVIE).message)
        self.assertFalse(self.converting())
        with patch.object(tv_catalog, "free_bytes", side_effect=lambda _path: GIGABYTE // 2 if self.converting() else 50 * GIGABYTE):
            self.assertIn("low on free space", self.download(MOVIE).message)
        self.assertEqual(self.files(), [])
        self.assertEqual(self.jellyfin.paths("DELETE"), ["/Videos/ActiveEncodings"])

    def test_an_existing_file_is_never_overwritten(self) -> None:
        self.videos.mkdir()
        mine = self.videos / "Big - The Film (1999).mp4"
        mine.write_bytes(b"uploaded earlier")
        self.assertIn("already on the player", self.download(MOVIE).message)
        self.assertEqual(mine.read_bytes(), b"uploaded earlier")

    def test_cancelling_stops_the_server_and_leaves_nothing_behind(self) -> None:
        self.jellyfin.hold = threading.Event()
        self.addCleanup(self.jellyfin.hold.set)
        self.downloads.clock = iter(range(0, 10_000, 5)).__next__  # every look counts
        self.downloads.enqueue(MOVIE, "Film")
        self.downloads.enqueue(EPISODE, "Episode")
        self.assertTrue(wait_for(self.converting))
        self.assertFalse(self.downloads.enqueue(MOVIE, "Film"))  # it is coming in already
        self.downloads.cancel_all()
        self.jellyfin.hold.set()
        self.assertTrue(self.downloads.wait_until_idle())
        self.assertEqual((self.downloads.list(), self.files()), ([], []))
        self.assertEqual(self.jellyfin.paths("DELETE"), ["/Videos/ActiveEncodings"])
        self.assertNotIn(f"/Items/{EPISODE}", self.jellyfin.paths())
        self.assertEqual(self.download(MOVIE).state, "done")  # and it can be asked for again

    def test_half_a_film_from_before_a_restart_is_cleared_away(self) -> None:
        self.videos.mkdir()
        (self.videos / f".jellyfin-{MOVIE}.part").write_bytes(b"half")
        (self.videos / "Mine.mp4").write_bytes(b"whole")
        self.assertEqual([entry.title for entry in tv_catalog.scan_videos()], ["Mine"])
        remove_stale_parts()
        self.assertEqual(self.files(), ["Mine.mp4"])

    def test_the_mark_follows_a_rename_and_goes_with_a_removed_video(self) -> None:
        self.download(MOVIE)
        media_manage.rename_tv_file("video", "Big - The Film (1999).mp4", "Another Name")
        self.assertEqual(list(jellyfin_store.on_player()), [MOVIE])
        renamed = self.videos / jellyfin_store.on_player()[MOVIE]
        self.assertIn("Another Name", renamed.name)
        renamed.unlink()
        self.assertEqual(jellyfin_store.on_player(), {})


class ClientTest(JellyfinTestCase):
    def test_problems_are_put_in_words(self) -> None:
        self.jellyfin.token = "another-token"
        with self.assertRaisesRegex(SignInExpired, "Sign out"):
            self.client.libraries()
        with self.assertRaisesRegex(JellyfinError, "Could not reach"):
            JellyfinClient("http://127.0.0.1:9").libraries()

    def test_the_sign_in_is_not_sent_on_to_another_address(self) -> None:
        class Elsewhere(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(302)
                self.send_header("Location", f"{other.jellyfin.url}/UserViews?secret=1")
                self.end_headers()

            do_POST = do_GET

            def log_message(self, *_args) -> None:
                pass

        other = self
        server = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with self.assertRaisesRegex(MediaServerError, "Use that address"):
            JellyfinClient(f"http://127.0.0.1:{server.server_address[1]}", "good-token").libraries()
        with self.assertRaisesRegex(MediaServerError, "Use that address"):
            JellyfinClient(f"http://127.0.0.1:{server.server_address[1]}").sign_in("kids", "secret")
        self.assertEqual(self.jellyfin.requests, [])


class WebTest(JellyfinTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.web = JellyfinWeb(self.downloads)

    def post(self, path: str, **fields: str) -> dict:
        status, data = self.web.post(path, {key: [value] for key, value in fields.items()})
        self.assertEqual(status, 200)
        return data

    def sign_in(self) -> None:
        save_config(replace(AppConfig(), jellyfin_url=self.jellyfin.url, jellyfin_token="good-token", jellyfin_user_id="user-1", jellyfin_device_id="device-1"))

    def test_signing_in_and_out_again(self) -> None:
        self.assertEqual(self.post("/jellyfin/sign-in", server_url=self.jellyfin.url + "/web/", username=" kids ", password=" pass word& "), {"ok": True})
        config = load_config()
        self.assertEqual((config.jellyfin_url, config.jellyfin_token, config.jellyfin_username), (self.jellyfin.url, "good-token", "Kids <3"))
        self.assertTrue(config.jellyfin_device_id)
        saved = "".join(path.read_text() for path in self.root.rglob("*") if path.is_file())
        self.assertNotIn("pass word", saved)  # only the token is kept
        page = render_jellyfin_card(TOKEN, config)
        self.assertIn("Kids &lt;3", page)
        self.assertNotIn("good-token", page)
        self.assertTrue(self.post("/jellyfin/sign-out")["ok"])
        self.assertIn("/Sessions/Logout", self.jellyfin.paths("POST"))
        self.assertEqual((load_config().jellyfin_token, load_config().jellyfin_url), ("", self.jellyfin.url))

    def test_a_refused_sign_in_says_why_and_changes_nothing(self) -> None:
        for username, password, words in (("kids", "wrong", "did not accept"), ("kids", "", "did not accept"), ("blocked", "x", "does not allow"), (" ", "x", "Type your")):
            answer = self.post("/jellyfin/sign-in", server_url=self.jellyfin.url, username=username, password=password)
            self.assertFalse(answer["ok"])
            self.assertIn(words, answer["message"])
        self.assertEqual([login["Pw"] for login in self.jellyfin.logins], ["wrong", "", "x"])
        self.assertFalse(load_config().jellyfin_ready)

    def test_signing_out_works_while_the_server_is_off(self) -> None:
        save_config(replace(AppConfig(), jellyfin_url="http://127.0.0.1:9", jellyfin_token="t", jellyfin_user_id="u"))
        self.assertTrue(self.post("/jellyfin/sign-out")["ok"])
        self.assertFalse(load_config().jellyfin_ready)

    def test_the_list_shows_folders_sizes_and_what_is_on_the_player(self) -> None:
        self.sign_in()
        self.assertEqual([item["title"] for item in self.web.get("/jellyfin/items", {})[1]["items"]], ["Films"])  # no music
        self.download(SMALL)
        _status, data = self.web.get("/jellyfin/items", {"parent": [LIBRARY], "start": ["40"]})
        rows = {row["title"]: row for row in data["items"]}
        self.assertEqual(list(rows), ["The Show", "Big: The Film", "Small Film", "2. Pilot"])
        self.assertTrue(rows["The Show"]["open"] and data["more"])
        self.assertIn("converted", rows["Big: The Film"]["note"])
        self.assertEqual((rows["Small Film"]["stored"], rows["Big: The Film"]["stored"]), (True, False))
        self.assertEqual(self.jellyfin.requests[-1][2]["startIndex"], "40")
        self.web.get("/jellyfin/items", {"q": ["the show & more"]})
        self.assertEqual(self.jellyfin.requests[-1][2]["searchTerm"], "the show & more")
        self.assertFalse(self.web.get("/jellyfin/items", {"parent": ["../Users"]})[1]["ok"])

    def test_downloading_from_the_page(self) -> None:
        self.assertIn("not signed in", self.post("/jellyfin/download", item_id=MOVIE)["message"])
        self.sign_in()
        self.assertFalse(self.post("/jellyfin/download", item_id="../../System/Shutdown")["ok"])
        self.assertEqual(self.post("/jellyfin/download", item_id=EPISODE)["downloads"][0]["title"], "The Show S1 E2: Pilot")
        self.assertTrue(self.downloads.wait_until_idle())
        self.assertEqual(self.web.get("/jellyfin/status", {})[1]["downloads"][0]["state"], "done")
        self.assertIn("already on the player", self.post("/jellyfin/download", item_id=EPISODE)["message"])
        self.assertEqual(self.post("/jellyfin/cancel", item_id=EPISODE)["downloads"], [])


class SetupPageTest(ServerTestCase):
    """The same through the setup page's own server."""

    def post(self, path: str, token: str | None = TOKEN, **fields: str):
        body = urlencode({**fields, **({setup_server.CSRF_FIELD_NAME: token} if token else {})}).encode()
        return self.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})

    def test_the_card_is_on_the_page_and_the_requests_reach_it(self) -> None:
        page = self.request("GET", "/")
        self.assertIn("Jellyfin server URL", str(page))
        self.assertIn("not signed in", str(self.request("GET", "/jellyfin/items")))
        self.assertIn("not a server address", str(self.post("/jellyfin/sign-in", server_url="ftp://x", username="a")))
        self.assertIn("404", str(self.request("GET", "/jellyfin/nonsense")))

    def test_a_request_from_another_site_is_refused(self) -> None:
        with patch.object(setup_server.MEDIA_SERVERS["jellyfin"], "post") as handler:
            for path in ("sign-in", "sign-out", "download", "cancel"):
                self.assertIn("403", str(self.post(f"/jellyfin/{path}", token=None)))
        handler.assert_not_called()

    def test_a_download_waits_until_the_game_or_video_is_over(self) -> None:
        with patch("playbox.tv_activity.read", return_value=TvActivity("video", "Up!")), patch.object(setup_server.MEDIA_SERVERS["jellyfin"], "post") as handler:
            self.post("/jellyfin/download", item_id=MOVIE)
        handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
