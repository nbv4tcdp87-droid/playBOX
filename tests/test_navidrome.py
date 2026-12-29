"""Music from Navidrome: signing in, the setup page's list, downloads, and what is kept on the player."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from playbox import media_manage, music_store, nfc_cards, play_now, setup_server
from playbox.config import AppConfig, config_path, load_config, save_config
from playbox.manage_media_ui import render_music_card
from playbox.media_server import MediaServerError
from playbox.music_downloads import MusicDownloads, mp3_seconds
from playbox.navidrome import NavidromeClient, NavidromeError, NotThere, ServerUnreachable, SignInRefused, clean_server_url, valid_collection_id
from playbox.navidrome_ui import render_navidrome_card
from playbox.navidrome_web import NavidromeWeb
from playbox.nfc_setup import render_cards_card, save_card_from_fields
from playbox.tv_activity import TvActivity

from tests.fake_navidrome import PASSWORD, USERNAME, FakeNavidrome, mp3, song
from tests.test_setup_tv_upload import TOKEN, ServerTestCase, wait_for

ALBUM, OTHER, PLAYLIST = "album:al1", "album:al2", "playlist:pl1"


class MusicTestCase(unittest.TestCase):
    """Folders of its own, a stand-in server, and a player signed in to it."""

    signed_in = True

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        environment = {
            "PLAYBOX_CONFIG_DIR": str(self.root / "config"),
            "PLAYBOX_STATE_DIR": str(self.root / "state"),
            "PLAYBOX_MEDIA_DIR": str(self.root / "media"),
            "PLAYBOX_NFC_CARDS_PATH": "",
        }
        patcher = patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = FakeNavidrome()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.downloads = MusicDownloads()
        self.web = NavidromeWeb(self.downloads)
        if self.signed_in:
            self.assertEqual(self.sign_in(), {"ok": True})
            self.server.requests.clear()

    def sign_in(self, username: str = USERNAME, password: str = PASSWORD) -> dict:
        return self.post("sign-in", server_url=self.server.url + "/app/#/login", username=username, password=password)

    def post(self, action: str, **fields: str) -> dict:
        return self.web.post(f"/navidrome/{action}", {key: [value] for key, value in fields.items()})[1]

    def rows(self, **query: str) -> dict[str, dict]:
        data = self.web.get("/navidrome/items", {key: [value] for key, value in query.items()})[1]
        self.assertTrue(data["ok"], data)
        return {row["title"]: row for row in data["items"]}

    def download(self, item_id: str):
        self.downloads.enqueue(item_id, item_id)
        self.assertTrue(self.downloads.wait_until_idle())
        return next(entry for entry in self.downloads.list() if entry.item_id == item_id)

    def songs(self) -> list[str]:
        folder = music_store.songs_folder()
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


class AddressTest(unittest.TestCase):
    def test_what_people_paste_becomes_the_address_of_the_server(self) -> None:
        for typed, wanted in {
            "http://192.168.1.20:4533/": "http://192.168.1.20:4533",
            "192.168.1.20:4533/app/#/album": "http://192.168.1.20:4533",
            "https://music.example.org/nd/app/": "https://music.example.org/nd",
        }.items():
            self.assertEqual(clean_server_url(typed), wanted)
        with self.assertRaisesRegex(MediaServerError, ":4533"):
            clean_server_url("ftp://x")

    def test_only_an_album_or_playlist_id_can_name_one(self) -> None:
        self.assertTrue(valid_collection_id("album:3GxqP-_9") and valid_collection_id("playlist:a"))
        for text in ("", "album:", "artist:a", "album:../x", "album:a/b", "album:a:b", "album:a\n", "al1", None, 4):
            self.assertFalse(valid_collection_id(text), text)


class SignInTest(MusicTestCase):
    signed_in = False

    def test_signing_in_keeps_a_token_and_never_the_password(self) -> None:
        self.assertEqual(self.sign_in(), {"ok": True})
        config = load_config()
        self.assertTrue(config.navidrome_ready)
        self.assertEqual((config.navidrome_url, config.navidrome_username), (self.server.url, USERNAME))
        self.assertEqual(config.navidrome_token, hashlib.md5((PASSWORD + config.navidrome_salt).encode()).hexdigest())
        self.assertNotIn(PASSWORD.strip(), config_path().read_text())
        self.assertNotIn(PASSWORD.strip(), str(self.server.requests))
        self.assertEqual({address for _method, _values, address in self.server.requests}, {"/rest/ping.view"})  # nothing in the address

    def test_a_refused_sign_in_says_why_and_changes_nothing(self) -> None:
        for username, password, words in ((USERNAME, "wrong", "did not accept"), (USERNAME, "", "did not accept"), (" ", "x", "Type your")):
            answer = self.sign_in(username, password)
            self.assertFalse(answer["ok"])
            self.assertIn(words, answer["message"])
        self.assertFalse(load_config().navidrome_ready)

    def test_other_servers_and_no_server_are_told_apart(self) -> None:
        for address, words in ((self.server.url + "/elsewhere", "not like a Navidrome server"), ("http://127.0.0.1:9", "Could not reach Navidrome")):
            self.assertIn(words, self.post("sign-in", server_url=address, username="a", password="b")["message"])

    def test_signing_out_forgets_the_sign_in_and_keeps_the_address(self) -> None:
        self.sign_in()
        self.assertTrue(self.post("sign-out")["ok"])
        config = load_config()
        self.assertEqual((config.navidrome_url, config.navidrome_username, config.navidrome_salt, config.navidrome_token), (self.server.url, "", "", ""))
        self.assertIn("not signed in", str(self.web.get("/navidrome/items", {})))

    def test_a_changed_password_is_reported_as_such(self) -> None:
        self.sign_in()
        self.server.password = "new"
        self.assertIn("Sign out, then sign in again", str(self.web.get("/navidrome/items", {"parent": ["playlists"]})))


class ListTest(MusicTestCase):
    def test_the_top_leads_to_playlists_artists_and_albums(self) -> None:
        self.assertEqual([row["id"] for row in self.rows().values()], ["playlists", "artists", "albums", "newest"])
        playlists = self.rows(parent="playlists")
        self.assertEqual((playlists["Bedtime"]["id"], playlists["Bedtime"]["note"]), (PLAYLIST, "Playlist \u00b7 2 songs"))
        self.assertFalse(playlists["Empty One"]["download"])
        self.assertEqual(list(self.rows(parent="artists")), ["The Band", "Someone Else"])  # nobody without an album
        self.assertEqual([row["id"] for row in self.rows(parent="artist:ar1").values()], [ALBUM])
        self.assertIn("The Band \u00b7 1999 \u00b7 3 songs", self.rows(parent="albums")["Big Album"]["note"])

    def test_an_album_opens_to_its_songs(self) -> None:
        rows = self.rows(parent=ALBUM)
        self.assertEqual(list(rows), ["1. First Song", "2. Lossless Song", "3. Shared Song"])
        self.assertEqual((rows["1. First Song"]["note"], rows["3. Shared Song"]["note"]), ("0:10", "Someone Else \u00b7 0:10"))
        self.assertNotIn("download", rows["1. First Song"])

    def test_long_lists_come_in_pages(self) -> None:
        for number in range(50):
            self.server.albums[f"x{number}"] = {"id": f"x{number}", "name": f"Album {number:02d}", "artist": "A", "artistId": "ar9", "songs": ["s1"]}
            self.server.playlists[f"x{number}"] = {"id": f"x{number}", "name": f"List {number:02d}", "changed": "", "songs": ["s1"]}
        for parent, total in (("albums", 52), ("playlists", 52), ("artist:ar9", 50)):
            first = self.web.get("/navidrome/items", {"parent": [parent]})[1]
            second = self.web.get("/navidrome/items", {"parent": [parent], "start": ["40"]})[1]
            self.assertEqual((len(first["items"]), first["more"], len(second["items"]), second["more"]), (40, True, total - 40, False), parent)

    def test_search_finds_playlists_albums_and_songs(self) -> None:
        self.assertEqual(self.rows(q="bedt")["Bedtime"]["id"], PLAYLIST)
        self.assertEqual(self.rows(q="other")["The Other Album"]["id"], OTHER)
        found = self.rows(q="lossless")["Lossless Song"]
        self.assertEqual((found["open"], found["opens"]), (ALBUM, "Big Album"))  # a song opens the album it is on
        self.assertEqual(self.rows(q="zzz"), {})

    def test_what_is_not_there_is_refused_in_words(self) -> None:
        for parent in ("../x", "album:nope", "artist:../x", "secret"):
            self.assertFalse(self.web.get("/navidrome/items", {"parent": [parent]})[1]["ok"], parent)

    def test_the_list_knows_what_is_on_the_player_and_when_a_playlist_changed(self) -> None:
        self.assertEqual(self.download(PLAYLIST).state, "done")
        row = self.rows(parent="playlists")["Bedtime"]
        self.assertEqual((row["stored"], row["update"]), (True, False))
        self.server.playlists["pl1"].update(changed="2026-12-24T10:00:00Z", songs=["s1"])
        row = self.rows(parent="playlists")["Bedtime"]
        self.assertEqual((row["stored"], row["update"]), (False, True))
        self.download(PLAYLIST)
        self.assertEqual(self.songs(), ["s1.mp3"])  # the song that left the playlist left the player
        (music_store.songs_folder() / "s1.mp3").unlink()
        self.assertTrue(self.rows(parent="playlists")["Bedtime"]["update"])


class DownloadTest(MusicTestCase):
    def test_songs_are_copied_or_converted_and_the_album_remembers_their_order(self) -> None:
        result = self.download(ALBUM)
        self.assertEqual((result.state, result.message), ("done", "3 songs on this player"))
        self.assertEqual(self.songs(), ["s1.mp3", "s2.mp3", "s3.mp3"])
        self.assertEqual((music_store.songs_folder() / "s1.mp3").read_bytes(), self.server.songs["s1"]["body"])
        self.assertEqual([values["format"] for values in self.server.asked("stream")], ["raw", "mp3", "raw"])  # lossless is converted
        stored = music_store.load(ALBUM)
        self.assertEqual((stored.title, stored.artist, [entry.title for entry in stored.songs]), ("Big Album", "The Band", ["First Song", "Lossless Song", "Shared Song"]))
        self.assertTrue(stored.complete and music_store.cover_path(ALBUM).is_file())
        self.assertEqual((music_store.songs_folder() / "s2.mp3").stat().st_mode & 0o777, 0o644)

    def test_a_song_is_kept_once_and_goes_with_the_last_that_uses_it(self) -> None:
        self.download(ALBUM)
        self.server.requests.clear()
        self.download(PLAYLIST)
        self.assertEqual(self.server.asked("stream"), [])  # both of its songs were there
        self.assertTrue(music_store.remove(ALBUM))
        self.assertEqual(self.songs(), ["s1.mp3", "s3.mp3"])
        self.assertTrue(music_store.remove(PLAYLIST))
        self.assertEqual((self.songs(), music_store.any_stored(), music_store.remove(PLAYLIST)), ([], False, False))

    def test_a_song_that_broke_off_is_not_kept(self) -> None:
        self.server.cut = 0.5
        for item, words in ((ALBUM, "First Song did not arrive whole"), (OTHER, "First Song|Shared Song")):
            result = self.download(item)
            self.assertEqual(result.state, "failed")
            self.assertRegex(result.message, words)
        self.server.songs["s3"] = song("s3", "Shared Song", suffix="wma")
        self.assertIn("stopped converting", self.download(OTHER).message)
        self.assertEqual((self.songs(), music_store.collections()), ([], []))

    def test_after_a_failure_the_songs_that_arrived_are_not_fetched_again(self) -> None:
        lost = self.server.songs["s2"]["body"]
        self.server.songs["s2"].update(suffix="mp3", bitRate=192, body=lost, size=len(lost) + 1)
        self.assertEqual(self.download(ALBUM).state, "failed")
        self.assertEqual(self.songs(), ["s1.mp3"])
        self.server.songs["s2"]["size"] = len(lost)
        self.server.requests.clear()
        self.assertEqual(self.download(ALBUM).state, "done")
        self.assertEqual([values["id"] for values in self.server.asked("stream")], ["s2", "s3"])

    def test_a_song_that_left_the_server_does_not_stop_the_rest(self) -> None:
        listed = self.server.listed

        def with_a_ghost(entry: dict, songs: str = "") -> dict:
            shown = listed(entry, songs)
            shown.get(songs, []).append({"id": "ghost", "title": "Gone", "duration": 5, "suffix": "mp3", "size": 9, "bitRate": 128})
            return shown

        with patch.object(self.server, "listed", with_a_ghost):
            result = self.download(PLAYLIST)
        self.assertEqual((result.state, result.message), ("done", "2 songs on this player. 1 could not be found on the server."))
        self.assertEqual(len(music_store.load(PLAYLIST).songs), 2)

    def test_cancelling_leaves_nothing_behind(self) -> None:
        self.server.hold = threading.Event()
        self.downloads.enqueue(ALBUM, "Big Album")
        self.assertTrue(wait_for(lambda: self.server.asked("stream")))
        self.assertFalse(self.downloads.enqueue(ALBUM, "Big Album"))  # once is enough
        self.downloads.cancel(ALBUM)
        self.server.hold.set()
        self.assertTrue(self.downloads.wait_until_idle())
        self.assertTrue(wait_for(lambda: not self.songs()))
        self.assertEqual((self.downloads.list(), music_store.any_stored()), ([], False))

    def test_clearing_a_failure_does_not_touch_an_album_that_is_coming_in(self) -> None:
        self.download("album:nope")
        self.server.hold = threading.Event()
        self.downloads.enqueue(ALBUM, "Big Album")
        self.assertTrue(wait_for(lambda: self.server.asked("stream")))
        with patch.object(music_store, "sweep") as sweep:
            self.downloads.cancel("album:nope")
            sweep.assert_not_called()
        self.server.hold.set()
        self.assertTrue(self.downloads.wait_until_idle())
        self.assertEqual(len(self.songs()), 3)

    def test_a_full_card_is_noticed_before_the_first_song(self) -> None:
        with patch("playbox.tv_catalog.free_bytes", return_value=0):
            self.assertIn("Not enough room", self.download(ALBUM).message)
        self.assertEqual(self.server.asked("stream"), [])

    def test_an_empty_playlist_is_refused(self) -> None:
        self.assertIn("no songs", self.download("playlist:pl0").message)

    def test_downloading_from_the_page(self) -> None:
        self.assertFalse(self.post("download", item_id="../../x")["ok"])
        self.assertEqual(self.post("download", item_id=PLAYLIST)["downloads"][0]["title"], "Bedtime")
        self.assertTrue(self.downloads.wait_until_idle())
        self.assertEqual(self.web.get("/navidrome/status", {})[1]["downloads"][0]["state"], "done")


class ClientTest(MusicTestCase):
    def client(self) -> NavidromeClient:
        config = load_config()
        return NavidromeClient(config.navidrome_url, config.navidrome_username, config.navidrome_salt, config.navidrome_token)

    def test_an_error_in_place_of_a_song_is_not_taken_for_the_song(self) -> None:
        found = self.client().collection(ALBUM).songs[0]
        with self.assertRaises(NotThere):
            self.client().open_song(replace(found, id="nope"))
        self.server.password = "new"
        with self.assertRaises(SignInRefused):
            self.client().open_song(found)
        with self.assertRaises(ServerUnreachable):
            NavidromeClient("http://127.0.0.1:9").call("ping")

    def test_all_albums_are_fetched_page_by_page(self) -> None:
        with patch("playbox.navidrome.ALBUMS_PER_REQUEST", 1):
            self.assertEqual([album.id for album in self.client().all_albums()], [ALBUM, OTHER])

    def test_a_streamed_song_is_the_original_when_the_player_can_play_it(self) -> None:
        songs = self.client().collection(ALBUM).songs + self.client().collection(OTHER).songs
        formats = {song.id: ("format=raw" in self.client().song_url(song)) for song in songs}
        self.assertEqual(formats, {"s1": True, "s2": True, "s3": True, "s4": False})

    def test_nonsense_from_the_server_is_an_error_and_not_a_crash(self) -> None:
        for answer in ({}, {"subsonic-response": 4}, [], {"subsonic-response": {"status": "failed"}}, {"subsonic-response": {"status": "failed", "error": {"code": 0, "message": "<b>"}}}):
            with patch("tests.fake_navidrome._Handler.on_ping", lambda handler, _values, answer=answer: handler.send(answer)):
                with self.assertRaises(NavidromeError):
                    self.client().call("ping")
        with patch("tests.fake_navidrome._Handler.on_getPlaylists", lambda handler, _values: handler.answer(playlists={"playlist": [4, {"id": "../x"}, {"id": "ok"}]})):
            self.assertEqual([entry.id for entry in self.client().playlists()], ["playlist:ok"])


class Mp3LengthTest(unittest.TestCase):
    def seconds(self, data: bytes) -> float:
        with tempfile.NamedTemporaryFile() as file:
            file.write(data)
            file.flush()
            return mp3_seconds(Path(file.name))

    def test_the_length_is_counted_frame_by_frame(self) -> None:
        self.assertAlmostEqual(self.seconds(mp3(10)), 10, delta=0.05)
        self.assertAlmostEqual(self.seconds(mp3(5, 320) + mp3(5, 64)), 10, delta=0.05)  # a varying bit rate
        tag = b"ID3\x04\x00\x00\x00\x00\x02\x00" + bytes(256)
        self.assertAlmostEqual(self.seconds(tag + mp3(3)), 3, delta=0.05)
        self.assertEqual((self.seconds(b""), self.seconds(b"not music" * 100), self.seconds(b"\xff" * 1000)), (0, 0, 0))


class StoreTest(MusicTestCase):
    def test_names_that_are_no_album_never_reach_the_disk(self) -> None:
        for name in ("../../etc/passwd", "album:../x", "", "album"):
            self.assertIsNone(music_store.load(name))
            self.assertFalse(music_store.remove(name))
        self.assertIsNone(music_store.song_path(music_store.StoredSong("a", "b", file="../../config/config.json")))

    def test_a_damaged_list_is_skipped_and_costs_no_songs(self) -> None:
        self.download(ALBUM)
        self.download(OTHER)
        next(music_store.collections_folder().glob("album-al1.json")).write_text("{")
        self.assertEqual([entry.id for entry in music_store.collections()], [OTHER])
        music_store.sweep()
        self.assertEqual(len(self.songs()), 4)

    def test_leftovers_of_a_restart_are_swept(self) -> None:
        self.download(PLAYLIST)
        for name in ("s9.mp3", "s9.part"):
            (music_store.songs_folder() / name).write_bytes(b"x")
        music_store.sweep()
        self.assertEqual(self.songs(), ["s1.mp3", "s3.mp3"])

    def test_storage_counts_music_apart_from_audiobooks_and_the_player_does_not_list_it_as_one(self) -> None:
        self.download(PLAYLIST)
        (self.root / "media" / "story.mp3").write_bytes(b"x" * 1000)
        media_manage.clear_size_cache()
        usage = media_manage.storage_usage()
        self.assertGreater(usage.music, 400_000)
        self.assertEqual(usage.audio, 1000)
        self.assertEqual(list(media_manage.listed_local_paths()), ["story.mp3"])

    def test_removing_several_at_once(self) -> None:
        self.download(PLAYLIST)
        self.assertEqual(media_manage.remove_many("music", [PLAYLIST, "album:nope"]), (1, 1))


class PagesTest(MusicTestCase):
    def test_the_card_before_and_after_signing_in(self) -> None:
        page = render_navidrome_card("csrf", replace(AppConfig(), navidrome_url='http://x"<y'))
        self.assertIn(setup_server.CSRF_FIELD_NAME, page)
        self.assertIn("Navidrome server URL", page)
        self.assertNotIn('"<y', page)
        page = render_navidrome_card("csrf", replace(load_config(), navidrome_username="<b>Kids"))
        self.assertIn("Signed in as &lt;b&gt;Kids", page)
        self.assertNotIn(load_config().navidrome_token, page)
        self.assertNotIn(load_config().navidrome_salt, page)

    def test_music_on_the_player_can_be_played_carded_and_removed(self) -> None:
        self.server.playlists["pl1"]["name"] = 'Bed <i>"time"'
        self.download(PLAYLIST)
        nfc_cards.upsert_card(nfc_cards.NfcCard("AA11", "Moon card", "music", PLAYLIST))
        page = render_music_card("csrf", music_store.collections(), nfc_cards.load_cards())
        for text in ('data-play-kind="music" data-play-target="playlist:pl1"', 'data-card-action="music"', "Moon card", "Playlist &middot; 2 songs", 'action="/media/remove"'):
            self.assertIn(text, page)
        self.assertNotIn("<i>", page)
        self.assertNotIn("Rename", page)

    def test_a_card_for_music(self) -> None:
        self.download(PLAYLIST)
        fields = {"uid": ["04A1B2C3"], "label": ["Moon"], "action": ["music"], "music_target": [PLAYLIST]}
        self.assertEqual(save_card_from_fields(fields).target, PLAYLIST)
        page = render_cards_card(load_config(), "")
        self.assertIn("Playlist: Bedtime", page)
        self.assertIn('<option value="playlist:pl1">Bedtime</option>', page)
        for target in ("", "../x", "artist:a"):
            with self.assertRaises(ValueError):
                save_card_from_fields({**fields, "music_target": [target]})
        music_store.remove(PLAYLIST)
        self.assertIn("Playlist on Navidrome (not on the player)", render_cards_card(load_config(), ""))

    def test_play_now_takes_only_music_that_is_on_the_player(self) -> None:
        self.assertIn("isn't on the player", play_now.request_play("music", PLAYLIST)["message"])
        self.download(PLAYLIST)
        self.assertTrue(play_now.request_play("music", PLAYLIST)["ok"])
        self.assertFalse(play_now.request_play("music", "../x")["ok"])


class SetupPageTest(ServerTestCase):
    """The same through the setup page's own server."""

    def post(self, path: str, token: str | None = TOKEN, **fields: str):
        body = urlencode({**fields, **({setup_server.CSRF_FIELD_NAME: token} if token else {})}).encode()
        return self.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})

    def test_the_card_is_on_the_page_and_the_requests_reach_it(self) -> None:
        page = str(self.request("GET", "/"))
        self.assertIn("Navidrome server URL", page)
        self.assertIn("Music on the player", page)
        self.assertIn("not signed in", str(self.request("GET", "/navidrome/items")))
        self.assertIn("not a server address", str(self.post("/navidrome/sign-in", server_url="ftp://x", username="a")))
        self.assertIn("404", str(self.request("GET", "/navidrome/nonsense")))

    def test_requests_from_another_site_and_downloads_during_a_video_are_refused(self) -> None:
        with patch.object(setup_server.MEDIA_SERVERS["navidrome"], "post") as handler:
            for path in ("sign-in", "sign-out", "download", "cancel"):
                self.assertIn("403", str(self.post(f"/navidrome/{path}", token=None)))
            with patch("playbox.tv_activity.read", return_value=TvActivity("video", "Up!")):
                self.assertIn("409", str(self.post("/navidrome/download", item_id=ALBUM)))
        handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
