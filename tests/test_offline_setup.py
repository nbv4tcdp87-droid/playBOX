from __future__ import annotations

import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playbox.config import AppConfig
from playbox.downloads import STATE_DOWNLOADING, STATE_FAILED, STATE_QUEUED, DownloadState
from playbox.models import Book
from playbox.offline_library import DownloadedItem, LocalItem
from playbox.offline_setup import format_size, render_offline_card
from playbox.player_control import WebPlayerStatus
from playbox.setup_server import SetupHandler
from playbox.wifi import WifiStatus


CONFIG = AppConfig(server_url="https://books.example.com", token="token")
BOOKS = [
    Book("abs-1", "Alpha", "Ann", 100.0, ""),
    Book("abs-2", "Beta", "Bob", 100.0, ""),
    Book("abs-3", "Gamma", "", 100.0, ""),
    Book("podcast:daily", "A Podcast", "", 0.0, ""),
]


class FakeManager:
    def __init__(self, states: dict[str, DownloadState] | None = None) -> None:
        self._states = states or {}

    def states(self) -> dict[str, DownloadState]:
        return self._states

    def active(self) -> bool:
        return any(state.active for state in self._states.values())


def render(manager=None, downloads=None, local_items=None, config=CONFIG, free=20_000_000_000) -> str:
    with patch("playbox.offline_setup.load_cached_books", return_value=BOOKS):
        return render_offline_card(
            config,
            "<csrf>",
            manager or FakeManager(),
            downloads or {},
            local_items or [],
            free=free,
        )


class OfflineCardTest(unittest.TestCase):
    def test_sizes_are_readable(self) -> None:
        self.assertEqual(format_size(18_240_000_000), "18.2 GB")
        self.assertEqual(format_size(850_000_000), "850 MB")

    def test_each_book_shows_its_state_and_the_right_button(self) -> None:
        manager = FakeManager(
            {
                "abs-2": DownloadState(STATE_DOWNLOADING, "File 2 of 7"),
                "abs-3": DownloadState(STATE_FAILED, "Not enough free space on the player."),
            }
        )
        downloads = {"abs-1": DownloadedItem("abs-1", "Alpha", "Ann", 100.0)}

        card = render(manager, downloads)

        self.assertIn("On this player", card)
        self.assertIn('action="/offline/remove"', card)
        self.assertIn("File 2 of 7", card)
        self.assertIn("Failed: Not enough free space on the player.", card)
        self.assertIn(">Retry<", card)
        # abs-1 can be removed, abs-3 retried, abs-2 (busy) has no button; abs-1 also has a tick box for "Remove selected"
        self.assertEqual(card.count('name="item_id"'), 3)
        self.assertEqual(card.count('data-row-check'), 1)
        self.assertNotIn("A Podcast", card)

    def test_not_stored_books_offer_a_download(self) -> None:
        card = render()

        self.assertEqual(card.count('action="/offline/download"'), 3)
        self.assertIn("Not on this player", card)
        self.assertIn('value="abs-1"', card)
        self.assertNotIn("window.location.reload", card)

    def test_page_refreshes_itself_while_a_download_is_running(self) -> None:
        card = render(FakeManager({"abs-1": DownloadState(STATE_QUEUED, "Waiting for its turn")}))

        self.assertIn("window.location.reload", card)

    def test_stored_books_the_server_no_longer_lists_can_still_be_removed(self) -> None:
        downloads = {"gone-9": DownloadedItem("gone-9", "Old Book", "Someone", 10.0)}

        card = render(downloads=downloads)

        self.assertIn("Old Book", card)
        self.assertIn('value="gone-9"', card)

    def test_a_stored_copy_the_server_dropped_says_so(self) -> None:
        downloads = {
            "abs-1": DownloadedItem("abs-1", "Alpha", "Ann", 100.0),
            "gone-9": DownloadedItem("gone-9", "Old Book", "Someone", 10.0),
        }

        card = render(downloads=downloads)

        self.assertEqual(card.count("No longer on your server"), 1)
        self.assertGreater(card.index("No longer on your server"), card.index("Old Book"))

    def test_with_no_list_from_the_server_nothing_is_called_gone(self) -> None:
        with patch("playbox.offline_setup.load_cached_books", return_value=[]):
            card = render_offline_card(
                CONFIG, "<csrf>", FakeManager(), {"abs-1": DownloadedItem("abs-1", "Alpha", "Ann", 100.0)}, [], free=1
            )

        self.assertNotIn("No longer on your server", card)

    def test_books_are_listed_alphabetically_and_escaped(self) -> None:
        books = [Book("b", "Zed <b>bold</b>", "", 1.0, ""), Book("a", "Alpha", "", 1.0, "")]
        with patch("playbox.offline_setup.load_cached_books", return_value=books):
            card = render_offline_card(CONFIG, "", FakeManager(), {}, [], free=1)

        self.assertLess(card.index("Alpha"), card.index("Zed &lt;b&gt;bold&lt;/b&gt;"))
        self.assertNotIn("<b>bold</b>", card)

    def test_explains_what_to_do_when_there_is_no_library_yet(self) -> None:
        with patch("playbox.offline_setup.load_cached_books", return_value=[]):
            waiting = render_offline_card(CONFIG, "", FakeManager(), {}, [], free=1)
            not_logged_in = render_offline_card(AppConfig(), "", FakeManager(), {}, [], free=1)

        self.assertIn("has not loaded your Audiobookshelf library yet", waiting)
        self.assertIn("Log the player in", not_logged_in)

    def test_shows_free_space_and_preloaded_items(self) -> None:
        card = render(local_items=[LocalItem("local:A", "A"), LocalItem("local:B", "B")], free=18_240_000_000)

        self.assertIn("<strong>18.2 GB</strong>", card)
        self.assertIn("2 preloaded items", card)
        self.assertIn("1 preloaded item in", render(local_items=[LocalItem("local:A", "A")]))


def handler_with_body(body: bytes) -> SetupHandler:
    handler = object.__new__(SetupHandler)
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.redirect_home = Mock()
    handler.send_page = Mock()
    return handler


class OfflineRoutesTest(unittest.TestCase):
    def test_download_queues_a_listed_book(self) -> None:
        handler = handler_with_body(b"item_id=abs-2")

        with (
            patch("playbox.setup_server.load_config", return_value=CONFIG),
            patch("playbox.setup_server.listed_books", return_value=BOOKS),
            patch("playbox.setup_server.DOWNLOADS") as downloads,
        ):
            handler.handle_offline_download_post()

        downloads.enqueue.assert_called_once_with("abs-2")
        handler.redirect_home.assert_called_once_with()

    def test_download_refuses_ids_the_player_does_not_know(self) -> None:
        handler = handler_with_body(b"item_id=..%2F..%2Fetc")

        with (
            patch("playbox.setup_server.load_config", return_value=CONFIG),
            patch("playbox.setup_server.listed_books", return_value=BOOKS),
            patch("playbox.setup_server.DOWNLOADS") as downloads,
        ):
            handler.handle_offline_download_post()

        downloads.enqueue.assert_not_called()
        self.assertTrue(handler.send_page.call_args.kwargs["is_error"])

    def test_remove_deletes_only_stored_books(self) -> None:
        stored = {"abs-1": DownloadedItem("abs-1", "Alpha", "Ann", 100.0)}
        handler = handler_with_body(b"item_id=abs-1")

        with (
            patch("playbox.setup_server.scan_downloads", return_value=stored),
            patch("playbox.setup_server.remove_download") as remove,
        ):
            handler.handle_offline_remove_post()

        remove.assert_called_once_with("abs-1")
        handler.redirect_home.assert_called_once_with()

        refused = handler_with_body(b"item_id=abs-2")
        with (
            patch("playbox.setup_server.scan_downloads", return_value=stored),
            patch("playbox.setup_server.remove_download") as remove_again,
        ):
            refused.handle_offline_remove_post()

        remove_again.assert_not_called()
        self.assertTrue(refused.send_page.call_args.kwargs["is_error"])

    def test_saving_an_audiobookshelf_card_starts_its_download(self) -> None:
        handler = handler_with_body(b"uid=0102&label=Story&action=abs&abs_target=abs-1")

        with (
            patch("playbox.setup_server.load_config", return_value=CONFIG),
            patch("playbox.setup_server.listed_books", return_value=BOOKS),
            patch("playbox.nfc_setup.upsert_card"),
            patch("playbox.setup_server.tv_activity.read", return_value=None),
            patch("playbox.setup_server.DOWNLOADS") as downloads,
        ):
            handler.handle_card_save_post()

        downloads.enqueue.assert_called_once_with("abs-1")

    def test_saving_a_preloaded_card_downloads_nothing(self) -> None:
        handler = handler_with_body(b"uid=0102&label=Story&action=local&local_target=Bedtime")

        with (
            patch("playbox.setup_server.load_config", return_value=CONFIG),
            patch("playbox.setup_server.listed_books", return_value=BOOKS),
            patch("playbox.nfc_setup.upsert_card"),
            patch("playbox.setup_server.DOWNLOADS") as downloads,
        ):
            handler.handle_card_save_post()

        downloads.enqueue.assert_not_called()

    def test_routes_are_registered_and_the_page_has_the_tab(self) -> None:
        handler = object.__new__(SetupHandler)
        handler.server = SimpleNamespace(csrf_token="token")
        handler.path = "/offline/download"
        body = b"csrf_token=token&item_id=abs-1"
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.handle_offline_download_post = Mock()

        handler.do_POST()

        handler.handle_offline_download_post.assert_called_once_with()

        page_handler = object.__new__(SetupHandler)
        page_handler.send_response = Mock()
        page_handler.send_header = Mock()
        page_handler.end_headers = Mock()
        page_handler.wfile = io.BytesIO()
        with (
            patch("playbox.setup_server.load_config", return_value=AppConfig()),
            patch("playbox.setup_server.wifi_status", return_value=WifiStatus(connected=True, ssid="Home")),
            patch("playbox.setup_server.audiobookshelf_status", return_value=(True, "ok")),
            patch("playbox.setup_server.load_web_player_status", return_value=WebPlayerStatus()),
            patch("playbox.setup_server.bluetooth_status", return_value=(False, "Not connected")),
        ):
            page_handler.send_page()

        page = page_handler.wfile.getvalue().decode("utf-8")
        self.assertIn('data-tab-target="media">Manage media</button>', page)
        self.assertIn('id="offline-heading"', page)


if __name__ == "__main__":
    unittest.main()
