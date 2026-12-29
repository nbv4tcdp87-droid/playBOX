"""The Manage media tab through a real setup server: renaming, removing and downloading stored media."""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlencode

from playbox import tv_catalog
from playbox.config import AppConfig
from playbox.media_manage import clear_size_cache as media_manage_clear
from playbox.nfc_cards import ACTION_GAME, ACTION_LOCAL, NfcCard, load_cards, save_cards
from tests.test_setup_tv_upload import TOKEN, ServerTestCase, wait_for


class MediaServerCase(ServerTestCase):
    @property
    def media(self) -> Path:
        return self.root / "media"

    def write(self, path: Path, data: bytes = b"data") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def rename(self, kind: str, path: str, new_name: str, token: str = TOKEN):
        return self.post_form("/media/rename", {"csrf_token": token, "kind": kind, "path": path, "new_name": new_name})

    def remove(self, kind: str, path: str, token: str = TOKEN):
        return self.post_form("/media/remove", {"csrf_token": token, "kind": kind, "path": path})

    def download(self, kind: str, path: str):
        return self.request("GET", f"/media/download?kind={kind}&path={quote(path)}")


class RenameRouteTests(MediaServerCase):
    def test_renaming_a_game_renames_the_file_and_tells_you_about_the_cards(self) -> None:
        self.write(self.games / "nes" / "mario.nes")
        save_cards([NfcCard("AA11", "Mario", ACTION_GAME, "nes/mario.nes")])

        status, body, _ = self.rename("game", "nes/mario.nes", "Super Mario")

        self.assertEqual(status, 200)
        self.assertIn("Renamed mario.nes to Super Mario.nes.", body)
        self.assertIn("1 NFC card now plays the new name.", body)
        self.assertTrue((self.games / "nes" / "Super Mario.nes").is_file())
        self.assertFalse((self.games / "nes" / "mario.nes").exists())
        self.assertEqual(load_cards()[0].target, "nes/Super Mario.nes")

    def test_renaming_preloaded_audio_works_and_the_page_shows_the_new_name(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3")
        status, body, _ = self.rename("audio", "Bedtime", "Night Stories")
        self.assertEqual(status, 200)
        self.assertIn("Renamed Bedtime to Night Stories.", body)
        self.assertTrue((self.media / "Night Stories" / "one.mp3").is_file())
        self.assertIn('<div class="setting-name">Night Stories</div>', self.page())

    def test_a_refused_rename_says_why_and_changes_nothing(self) -> None:
        self.write(self.games / "arcade" / "pacman.zip")
        self.write(self.games / "nes" / "a.nes")
        self.write(self.games / "nes" / "b.nes")
        for kind, path, name, message in (
            ("game", "arcade/pacman.zip", "Pac-Man", "Arcade games are found by their file name"),
            ("game", "nes/a.nes", "b", "There is already a file called b.nes"),
            ("game", "nes/missing.nes", "c", "That file is not stored on the player."),
            ("game", "../x.nes", "c", "That file is not stored on the player."),
            ("music", "a", "c", "Unknown kind of media."),
        ):
            with self.subTest(path=path):
                status, body, _ = self.rename(kind, path, name)
                self.assertEqual(status, 200)
                self.assertIn(message, body)
        self.assertEqual(self.folder_files("games", "nes"), ["a.nes", "b.nes"])
        self.assertEqual(self.folder_files("games", "arcade"), ["pacman.zip"])

    def test_a_rename_without_the_page_token_is_refused(self) -> None:
        self.write(self.games / "nes" / "a.nes")
        status, _, _ = self.rename("game", "nes/a.nes", "b", token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual(self.folder_files("games", "nes"), ["a.nes"])


class RemoveRouteTests(MediaServerCase):
    def test_remove_works_for_each_kind_and_says_so(self) -> None:
        self.write(self.games / "nes" / "a.nes")
        self.write(self.videos / "clip.mp4")
        self.write(self.media / "song.mp3")
        for kind, path in (("game", "nes/a.nes"), ("video", "clip.mp4"), ("audio", "song.mp3")):
            with self.subTest(kind=kind):
                status, body, _ = self.remove(kind, path)
                self.assertEqual(status, 200)
                self.assertIn(f"Removed {Path(path).name} from the player.", body)
        self.assertEqual(self.files_under_root(), [])

    def test_remove_refuses_what_is_not_stored_and_a_bad_token(self) -> None:
        outside = self.write(self.root / "outside.nes")
        for kind, path in (("game", "../outside.nes"), ("audio", "../outside.nes"), ("music", "x")):
            with self.subTest(kind=kind):
                status, body, _ = self.remove(kind, path)
                self.assertEqual(status, 200)
                self.assertIn("That is not stored on the player.", body)
        self.assertTrue(outside.exists())
        self.write(self.games / "nes" / "a.nes")
        self.assertEqual(self.remove("game", "nes/a.nes", token="wrong")[0], 403)
        self.assertEqual(self.folder_files("games", "nes"), ["a.nes"])

    def test_the_page_warns_which_card_uses_what_is_being_removed(self) -> None:
        self.write(self.games / "nes" / "mario.nes")
        save_cards([NfcCard("AA11", "Mario card", ACTION_GAME, "nes/mario.nes")])
        page = self.page()
        self.assertIn("Used by NFC card: Mario card", page)
        self.assertIn("The NFC card Mario card plays it, and it will stop working.", page)


class DownloadRouteTests(MediaServerCase):
    def test_a_game_is_sent_as_it_is_with_its_name(self) -> None:
        self.write(self.games / "nes" / "Mario (USA).nes", b"rom-bytes" * 100)
        connection_status, body, headers = self.download("game", "nes/Mario (USA).nes")
        self.assertEqual(connection_status, 200)
        self.assertEqual(headers["Content-Length"], str(len(b"rom-bytes" * 100)))
        self.assertIn("attachment;", headers["Content-Disposition"])
        self.assertIn("Mario%20%28USA%29.nes", headers["Content-Disposition"])
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(len(body), len(b"rom-bytes" * 100))

    def test_a_large_file_arrives_whole(self) -> None:
        payload = bytes(range(256)) * 4096 + b"tail"  # a little over 1 MB, several pieces
        self.write(self.videos / "Shows" / "ep1.mkv", payload)
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request("GET", "/media/download?kind=video&path=Shows/ep1.mkv")
            response = connection.getresponse()
            data = response.read()
        finally:
            connection.close()
        self.assertEqual(response.status, 200)
        self.assertEqual(data, payload)

    def test_a_folder_of_audio_is_sent_as_a_zip(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3", b"one")
        self.write(self.media / "Bedtime" / "two.mp3", b"two" * 500)
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request("GET", "/media/download?kind=audio&path=Bedtime")
            response = connection.getresponse()
            data = response.read()
            headers = dict(response.getheaders())
        finally:
            connection.close()
        self.assertEqual(response.status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("Bedtime.zip", headers["Content-Disposition"])
        self.assertEqual(headers["Connection"], "close")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Bedtime/one.mp3", "Bedtime/two.mp3"])
            self.assertEqual(archive.read("Bedtime/two.mp3"), b"two" * 500)

    def test_only_stored_media_can_be_downloaded(self) -> None:
        self.write(self.root / "outside.nes", b"secret")
        self.write(self.media / "notes.txt", b"private")
        self.write(self.media / "ok.mp3", b"audio")
        for kind, path in (
            ("game", "../outside.nes"),
            ("game", "nes/missing.nes"),
            ("audio", "../outside.nes"),
            ("audio", "notes.txt"),
            ("video", "/etc/passwd"),
            ("music", "ok.mp3"),
            ("audio", ""),
        ):
            with self.subTest(kind=kind, path=path):
                status, body, _ = self.download(kind, path)
                self.assertEqual(status, 404)
                self.assertNotIn("secret", body)
                self.assertNotIn("private", body)
        self.assertEqual(self.download("audio", "ok.mp3")[0], 200)


class PageStructureTests(MediaServerCase):
    def test_the_audiobooks_section_holds_login_library_preloaded_audio_and_listening_settings(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3")
        page = self.page()
        audio = page.split('data-media-section="audiobooks"', 1)[1].split('data-media-section="games"', 1)[0]
        self.assertIn('id="audiobookshelf-heading">Audiobookshelf</h2>', audio)
        self.assertIn('action="/login"', audio)
        self.assertIn('id="offline-heading"', audio)
        self.assertIn('id="preloaded-heading">Preloaded audio</h2>', audio)
        self.assertIn('id="settings-heading">Listening settings</h2>', audio)
        self.assertIn('action="/settings/sleep"', audio)
        # The Audiobookshelf login is no longer a card of its own on the Setup tab.
        self.assertEqual(page.count('action="/login"'), 1)

    def test_wifi_and_automatic_clean_up_are_on_the_system_tab_and_listening_settings_have_no_tab_of_their_own(self) -> None:
        page = self.page()
        system = page.split('data-tab-panel="system"', 1)[1]
        self.assertIn('id="wifi-heading">Wi-Fi</h2>', system)
        self.assertIn('action="/system/reboot"', system)
        self.assertIn('id="auto-clean-heading">Free up space automatically</h2>', system)
        self.assertNotIn('data-tab-target="settings"', page)
        self.assertNotIn('data-tab-panel="settings"', page)
        # the listening settings live in the Audiobooks part of Manage media, once
        self.assertEqual(page.count('id="settings-heading"'), 1)
        audio = page.split('data-media-section="audiobooks"', 1)[1].split('data-media-section="games"', 1)[0]
        self.assertIn('id="settings-heading">Listening settings</h2>', audio)
        self.assertNotIn("auto-clean-heading", audio)

    def test_every_form_field_id_on_the_page_is_unique(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3")
        self.write(self.games / "nes" / "a.nes")
        page = self.page()
        ids = re.findall(r'\sid="([^"]+)"', page)
        duplicates = sorted({name for name in ids if ids.count(name) > 1})
        self.assertEqual(duplicates, [])

    def test_the_first_visit_opens_the_system_tab_only_when_wifi_needs_setting_up(self) -> None:
        self.assertIn('var defaultTab = "overview";', self.page())

class AudioUploadTests(MediaServerCase):
    def test_a_file_goes_to_the_top_level_or_into_a_named_folder(self) -> None:
        status, reply, _ = self.put("Story One.MP3", b"audio" * 100, kind="audio", system="")
        self.assertEqual((status, reply["ok"]), (200, True))
        self.assertTrue((self.media / "Story One.mp3").is_file())
        status, reply, _ = self.put("01 Intro.mp3", b"a", kind="audio", system="Bedtime Stories")
        self.assertEqual((status, reply["ok"]), (200, True))
        self.assertTrue((self.media / "Bedtime Stories" / "01 Intro.mp3").is_file())
        page = self.page()
        self.assertIn('<div class="setting-name">Bedtime Stories</div>', page)
        self.assertIn('<div class="setting-name">Story One</div>', page)

    def test_the_same_name_replaces_the_file(self) -> None:
        self.put("a.mp3", b"one", kind="audio", system="")
        status, reply, _ = self.put("a.mp3", b"twotwo", kind="audio", system="")
        self.assertEqual((status, reply["message"]), (200, "Replaced a.mp3."))
        self.assertEqual((self.media / "a.mp3").read_bytes(), b"twotwo")

    def test_refused_uploads_leave_nothing_behind(self) -> None:
        for name, folder, message in (
            ("notes.txt", "", "That file type is not supported here"),
            ("movie.mp4", "Bedtime", "That file type is not supported here"),
            ("a.mp3", "///", "Type a new name"),
        ):
            with self.subTest(name=name, folder=folder):
                status, reply, _ = self.put(name, b"x", kind="audio", system=folder)
                self.assertEqual((status, reply["ok"]), (400, False))
                self.assertIn(message, reply["message"])
        self.assertEqual(self.files_under_root(), [])
        self.assertFalse((self.media / "Bedtime").exists())

    def test_a_file_over_the_limit_or_without_room_is_refused_with_a_reason(self) -> None:
        with mock.patch("playbox.setup_server.MAX_AUDIO_UPLOAD_BYTES", 10):
            status, reply, _ = self.put("big.mp3", b"x" * 11, kind="audio", system="Folder")
        self.assertEqual(status, 413)
        self.assertIn("bigger than", reply["message"])
        with mock.patch.object(tv_catalog, "free_bytes", return_value=100):
            status, reply, _ = self.put("tight.mp3", b"x" * 11, kind="audio", system="Folder")
        self.assertEqual(status, 507)
        self.assertFalse((self.media / "Folder").exists())

    def test_a_folder_made_for_an_upload_that_the_browser_abandons_is_removed(self) -> None:
        sock = self.raw_socket()
        head = (
            "PUT /tv/upload?kind=audio&system=Half&name=half.mp3 HTTP/1.1\r\nHost: x\r\n"
            f"X-CSRF-Token: {TOKEN}\r\nContent-Length: 1000000\r\n\r\n"
        ).encode("ascii")
        sock.sendall(head + b"x" * 1000)
        sock.close()
        def nothing_left() -> bool:
            try:
                return not (self.media / "Half").exists() and self.files_under_root() == []
            except OSError:  # the server thread is still deleting what the abandoned upload made
                return False

        self.assertTrue(wait_for(nothing_left))

    def test_the_page_offers_the_audio_upload_with_the_existing_folders_to_pick_from(self) -> None:
        (self.media / "Existing").mkdir(parents=True)
        page = self.page()
        card = page.split('id="audio-upload-heading"', 1)[1].split("</section>", 1)[0]
        for text in ('data-tv-folder', 'list="audio-folders"', '<option value="Existing">', 'data-max-audio="2147483648"', "01, 02, 03"):
            self.assertIn(text, card)


class BulkRemoveTests(MediaServerCase):
    def post_many(self, path: str, fields: list[tuple[str, str]]):
        body = urlencode([("csrf_token", TOKEN)] + fields).encode("utf-8")
        return self.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})

    def test_several_games_are_removed_at_once(self) -> None:
        for name in ("a.nes", "b.nes", "c.nes"):
            self.write(self.games / "nes" / name)
        status, body, _ = self.post_many("/media/remove-many", [("kind", "game"), ("path", "nes/a.nes"), ("path", "nes/c.nes"), ("path", "nes/gone.nes")])
        self.assertEqual(status, 200)
        self.assertIn("Removed 2 items from the player. 1 could not be removed", body)
        self.assertEqual(self.folder_files("games", "nes"), ["b.nes"])

    def test_nothing_selected_says_so_and_changes_nothing(self) -> None:
        self.write(self.media / "a.mp3")
        status, body, _ = self.post_many("/media/remove-many", [("kind", "audio")])
        self.assertIn("Nothing was selected.", body)
        self.assertTrue((self.media / "a.mp3").exists())

    def test_it_needs_the_token(self) -> None:
        self.write(self.media / "a.mp3")
        body = urlencode([("csrf_token", "wrong"), ("kind", "audio"), ("path", "a.mp3")]).encode()
        status, _, _ = self.request("POST", "/media/remove-many", body, {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 403)
        self.assertTrue((self.media / "a.mp3").exists())

    def test_downloaded_books_can_be_removed_together_and_unknown_ones_are_not_touched(self) -> None:
        from playbox.offline_library import DownloadedItem

        stored = {"b1": DownloadedItem("b1", "One", "", 1.0), "b2": DownloadedItem("b2", "Two", "", 1.0)}
        with mock.patch("playbox.setup_server.scan_downloads", return_value=stored), \
             mock.patch("playbox.setup_server.remove_download") as remove:
            status, body, _ = self.post_many("/offline/remove-many", [("item_id", "b1"), ("item_id", "b2"), ("item_id", "../../etc")])
        self.assertEqual(status, 200)
        self.assertEqual(sorted(call.args[0] for call in remove.call_args_list), ["b1", "b2"])
        self.assertIn("Removed 2 items", body)


class ListToolsAndStorageTests(MediaServerCase):
    def test_each_list_has_search_sort_select_and_a_remove_selected_form(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3", b"x" * 2000)
        self.write(self.games / "nes" / "a.nes", b"x" * 100)
        self.write(self.videos / "v.mp4", b"x" * 100)
        page = self.page()
        for scope in ("audio", "games", "video"):
            with self.subTest(scope=scope):
                self.assertIn(f'data-list-tools="{scope}"', page)
                self.assertIn(f'data-list-scope="{scope}"', page)
                self.assertIn(f'id="bulk-{scope}"', page)
        self.assertIn('data-row data-name="bedtime bedtime"', page)
        self.assertIn('data-size="2000"', page)
        self.assertIn('form="bulk-audio" data-row-check', page)
        self.assertIn('value="size">Largest first', page)

    def test_an_empty_section_has_no_tools(self) -> None:
        page = self.page()
        self.assertNotIn('data-list-tools="games"', page)
        self.assertNotIn('data-list-tools="video"', page)

    def test_the_storage_bar_shows_each_kind_and_what_is_free(self) -> None:
        self.write(self.media / "a.mp3", b"x" * 3_000_000)
        self.write(self.games / "nes" / "a.nes", b"x" * 1_000_000)
        media_manage_clear()
        page = self.page()
        card = page.split('id="storage-heading"', 1)[1].split("</section>", 1)[0]
        self.assertIn("Audiobooks and audio 3.0 MB", card)
        self.assertIn("Games 1.0 MB", card)
        self.assertIn('class="seg-audio"', card)
        self.assertIn("free of", card)
        self.assertIn('role="img"', card)


class CardAndPlayButtonTests(MediaServerCase):
    def test_every_kind_of_item_has_make_card_and_play_now_with_the_right_values(self) -> None:
        self.write(self.media / "Bedtime" / "one.mp3")
        self.write(self.games / "nes" / "Mario (USA).nes")
        self.write(self.videos / "clip.mp4")
        page = self.page()
        self.assertIn('data-card-action="local" data-card-target="Bedtime" data-card-label="Bedtime"', page)
        self.assertIn('data-card-action="game" data-card-target="nes/Mario (USA).nes"', page)
        self.assertIn('data-card-action="video" data-card-target="clip.mp4"', page)
        self.assertIn('data-play-kind="audio" data-play-target="Bedtime"', page)
        self.assertIn('data-play-kind="game" data-play-target="nes/Mario (USA).nes"', page)
        self.assertIn('data-play-kind="video" data-play-target="clip.mp4"', page)
        self.assertIn("data-card-form", page)
        self.assertIn("data-card-prefill-note", page)

    def test_the_last_scan_endpoint_gives_the_card_and_how_long_ago(self) -> None:
        from playbox import nfc_cards

        status, body, _ = self.request("GET", "/cards/last-scan")
        self.assertEqual(json.loads(body), {"uid": "", "age": 0.0, "at": 0.0})
        nfc_cards.record_scan("04aabbcc")
        status, body, headers = self.request("GET", "/cards/last-scan")
        data = json.loads(body)
        self.assertEqual(data["uid"], "04AABBCC")
        self.assertLess(data["age"], 5)
        self.assertEqual(headers["Cache-Control"], "no-store")
        nfc_cards.record_scan("04aabbcc", now=data["at"] + 0.001)  # the same card tapped again is a new tap
        self.assertNotEqual(json.loads(self.request("GET", "/cards/last-scan")[1])["at"], data["at"])
        nfc_cards.record_scan("04aabbcc", now=1.0)  # long ago
        self.assertEqual(json.loads(self.request("GET", "/cards/last-scan")[1])["uid"], "")

class PlayNowRouteTests(MediaServerCase):
    def test_play_now_passes_the_item_to_the_player_and_answers_in_json(self) -> None:
        with mock.patch("playbox.setup_server.play_now.request_play", return_value={"ok": True, "message": "Sent to the player."}) as request:
            status, body, headers = self.post_form("/media/play", {"csrf_token": TOKEN, "kind": "game", "target": "nes/mario.nes"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "message": "Sent to the player."})
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        request.assert_called_once_with("game", "nes/mario.nes")

    def test_a_refusal_comes_back_as_not_ok_with_the_reason(self) -> None:
        with mock.patch("playbox.setup_server.play_now.request_play", return_value={"ok": False, "message": "Games are turned off."}):
            status, body, _ = self.post_form("/media/play", {"csrf_token": TOKEN, "kind": "game", "target": "x"})
        self.assertEqual((status, json.loads(body)["ok"], json.loads(body)["message"]), (200, False, "Games are turned off."))

    def test_it_needs_the_page_token(self) -> None:
        with mock.patch("playbox.setup_server.play_now.request_play") as request:
            status, _, _ = self.post_form("/media/play", {"csrf_token": "wrong", "kind": "audio", "target": "a.mp3"})
        self.assertEqual(status, 403)
        request.assert_not_called()


class AutoCleanRouteTests(MediaServerCase):
    def post(self, path: str, fields: dict):
        return self.post_form(path, dict(fields, csrf_token=TOKEN))

    def test_the_card_is_on_the_system_tab_with_its_controls(self) -> None:
        page = self.page()
        system = page.split('data-tab-panel="system"', 1)[1]
        card = system.split('id="auto-clean-heading"', 1)[1].split("</section>", 1)[0]
        for text in ("Remove finished books when space runs low", 'action="/settings/auto-clean"', 'name="min_free_gb"',
                     'action="/offline/clean-now"', "NFC card plays", "Clean up now"):
            self.assertIn(text, card)
        for gigabytes in ("2 GB", "3 GB", "5 GB", "10 GB"):
            self.assertIn(f">{gigabytes}</option>", card)

    def test_the_switch_and_the_amount_are_saved(self) -> None:
        saved = []
        with mock.patch("playbox.setup_server.save_config", side_effect=saved.append), \
             mock.patch("playbox.setup_server.load_config", return_value=AppConfig()):
            self.assertEqual(self.post("/settings/auto-clean", {"enabled": "1"})[0], 303)
            self.assertEqual(self.post("/settings/auto-clean", {"min_free_gb": "5"})[0], 303)
        self.assertTrue(saved[0].auto_clean_enabled)
        self.assertEqual(saved[1].auto_clean_min_free_gb, 5)

    def test_an_amount_that_is_not_in_the_list_is_refused(self) -> None:
        with mock.patch("playbox.setup_server.save_config") as save:
            status, body, _ = self.post("/settings/auto-clean", {"min_free_gb": "1"})
            self.assertIn("Choose one of the amounts in the list.", body)
            self.post("/settings/auto-clean", {"min_free_gb": "lots"})
        save.assert_not_called()

    def test_clean_up_now_reports_what_was_removed(self) -> None:
        with mock.patch("playbox.setup_server.auto_clean.clean_now", return_value={"removed": ["Book A", "Book <B>"], "freed_bytes": 1_500_000_000}):
            status, body, _ = self.post("/offline/clean-now", {})
        self.assertEqual(status, 200)
        self.assertIn("Removed 2 finished books (1.5 GB): Book A, Book &lt;B&gt;.", body)
        with mock.patch("playbox.setup_server.auto_clean.clean_now", return_value={"removed": [], "freed_bytes": 0}):
            self.assertIn("no finished downloads to remove", self.post("/offline/clean-now", {})[1])

    def test_clean_up_now_needs_the_token(self) -> None:
        with mock.patch("playbox.setup_server.auto_clean.clean_now") as clean:
            status, _, _ = self.post_form("/offline/clean-now", {"csrf_token": "wrong"})
        self.assertEqual(status, 403)
        clean.assert_not_called()

    def test_an_upload_that_would_be_refused_for_space_first_asks_for_room(self) -> None:
        with mock.patch.object(tv_catalog, "has_room_for", side_effect=[False, True]), \
             mock.patch("playbox.setup_server.auto_clean.make_room") as make_room:
            status, reply, _ = self.put("a.mp3", b"x" * 50, kind="audio", system="")
        self.assertEqual((status, reply["ok"]), (200, True))
        make_room.assert_called_once_with(needed_bytes=50)

    def test_an_upload_is_still_refused_when_making_room_does_not_help(self) -> None:
        with mock.patch.object(tv_catalog, "has_room_for", return_value=False), \
             mock.patch("playbox.setup_server.auto_clean.make_room") as make_room:
            status, reply, _ = self.put("a.mp3", b"x" * 50, kind="audio", system="")
        self.assertEqual((status, reply["ok"]), (507, False))
        make_room.assert_called_once()
        self.assertEqual(self.files_under_root(), [])

