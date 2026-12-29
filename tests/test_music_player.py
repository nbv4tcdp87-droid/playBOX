"""Music on the player itself: the Music menu, what an album is played as, cards, pausing, and the cover."""
from __future__ import annotations

import queue
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from playbox import cover_art, display_service, music_library, music_store
from playbox.config import AppConfig, load_config, save_config
from playbox.local_media import build_local_session
from playbox.models import AudioTrack, Book, Chapter, PlaybackSession, is_music_id
from playbox.music_menu import LEAVE, LOAD, START, MusicChoice, MusicMenu
from playbox.navidrome import NavidromeError, ServerUnreachable
from playbox.nfc_cards import NfcCard
from playbox.playback import GStreamerPlayback
from playbox.player_control import PlayNowRequest
from playbox.player_state import LastPlaybackState
from playbox.rotary_ui import ApplianceMenu, CommandType, PlayingFrame, Screen, TvListFrame, TvMenuFrame, TwoLineFrame
from playbox.schedule import QuietStatus

from tests.fake_navidrome import song
from tests.test_navidrome import ALBUM, OTHER, PLAYLIST, MusicTestCase
from tests.test_playback import FakeClient, FakeGst, FakePlaybin

ALBUM_CHOICE = MusicChoice("Big Album - The Band", ALBUM)


class FakePlayback:
    def __init__(self, quiet: QuietStatus | None = None) -> None:
        self.session = None
        self.is_playing = False
        self._quiet = quiet or QuietStatus()

    def quiet_status(self) -> QuietStatus:
        return self._quiet

    def start(self, session, client) -> None:
        self.session, self.client, self.is_playing = session, client, True


class MusicMenuTest(unittest.TestCase):
    def test_from_the_top_to_playing_an_album(self) -> None:
        menu = MusicMenu()
        self.assertEqual([choice.label for choice in menu.page.choices], ["Back", "Playlists", "Artists", "Albums"])
        menu.turn(1)
        menu.turn(1)
        menu.turn(1)  # a row of buttons ends at its last
        self.assertEqual(menu.click(), (LOAD, "albums"))
        self.assertTrue(menu.loaded("albums", (ALBUM_CHOICE, MusicChoice("Zebra", OTHER))))
        self.assertEqual((menu.page.title, menu.spoken), ("Albums", "Big Album - The Band"))
        menu.turn(-1)
        menu.turn(-1)  # a list goes round
        self.assertEqual(menu.spoken, "Zebra")
        menu.turn(-1)
        self.assertEqual(menu.click(), ("", ""))
        self.assertEqual([choice.label for choice in menu.page.choices], ["Back", "Play", "Shuffle"])
        self.assertEqual(menu.click(), (START, ALBUM))
        menu.turn(1)
        action, target = menu.click()
        self.assertRegex(target, rf"^{ALBUM}:\d+$")
        self.assertEqual(action, START)

    def test_back_goes_up_one_page_at_a_time_and_then_out(self) -> None:
        menu = MusicMenu()
        menu.click()
        menu.loaded("playlists", (MusicChoice("Bedtime", PLAYLIST),))
        menu.click()
        for title in ("Bedtime", "Playlists", "Music"):
            self.assertEqual(menu.page.title, title)
            menu.page.index = 0
            left = menu.click()
        self.assertEqual(left, (LEAVE, ""))

    def test_a_long_list_opens_by_its_letters(self) -> None:
        menu = MusicMenu()
        menu.click()
        menu.loaded("playlists", (MusicChoice("B (1)", inside=(MusicChoice("Bedtime", PLAYLIST),)),))
        menu.click()
        self.assertEqual((menu.page.title, menu.spoken), ("Playlists: B", "Bedtime"))

    def test_something_named_back_is_not_the_way_back(self) -> None:
        menu = MusicMenu()
        menu.click()
        menu.loaded("playlists", (MusicChoice("Back", PLAYLIST),))
        menu.click()
        self.assertEqual(len(menu.pages), 3)

    def test_an_answer_nobody_waits_for_any_more_is_dropped(self) -> None:
        menu = MusicMenu()
        menu.click()
        menu.turn(1)  # nothing to turn while it is looking
        menu.click()  # changed their mind
        self.assertFalse(menu.loaded("playlists", (ALBUM_CHOICE,)))
        self.assertEqual((len(menu.pages), menu.page.index), (1, 1))
        menu.click()
        self.assertTrue(menu.loaded("playlists", ()))  # an empty list is not opened
        self.assertEqual((len(menu.pages), menu.waiting_for), (1, None))


class ApplianceMenuTest(unittest.TestCase):
    def setUp(self) -> None:
        self.menu = ApplianceMenu([])
        self.menu.set_music_enabled(True)

    def open(self) -> None:
        self.menu.open_bluetooth_menu(True, False)
        self.menu.bluetooth_index = self.menu.bluetooth_options.index("Music")
        self.menu.click_nav()

    def test_music_is_in_the_menu_only_when_there_can_be_any(self) -> None:
        self.assertEqual(self.menu.bluetooth_options, ("Back", "Disable", "Pair", "Music", "TV", "Power"))
        self.open()
        self.menu.set_music_enabled(False)
        self.assertEqual((self.menu.screen, "Music" in self.menu.bluetooth_options), (Screen.LIBRARY, False))

    def test_the_screens_and_commands_on_the_way_to_an_album(self) -> None:
        self.open()
        self.assertEqual(self.menu.render(), TvMenuFrame(enabled=True, selected_index=1, options=("Back", "Playlists", "Artists", "Albums"), title="Music"))
        command = self.menu.click_nav()[0]
        self.assertEqual((command.type, command.music_target), (CommandType.LOAD_MUSIC, "playlists"))
        self.assertEqual(self.menu.render(), TwoLineFrame("Playlists", "Looking..."))
        self.assertIsNone(self.menu.spoken_selection())
        self.assertTrue(self.menu.show_music("playlists", (MusicChoice("Bedtime", PLAYLIST),)))
        self.assertEqual(self.menu.render(), TvListFrame("Bedtime", 1, 2, title="Playlists"))
        self.assertEqual(self.menu.spoken_selection().text, "Bedtime")
        self.menu.click_nav()
        command = self.menu.click_nav()[0]
        self.assertEqual((command.type, command.book_id, command.start_over), (CommandType.PLAY_BOOK, "music:playlist:pl1", True))

    def test_holding_the_knob_leaves_music_and_a_late_answer_does_not_bring_it_back(self) -> None:
        self.open()
        self.menu.click_nav()
        self.menu.hold_nav()
        self.assertEqual(self.menu.screen, Screen.LIBRARY)
        self.assertFalse(self.menu.show_music("playlists", (ALBUM_CHOICE,)))

    def test_a_rebuilt_list_of_books_does_not_close_the_music_menu(self) -> None:
        self.menu.set_books([Book("b", "Book", "", 1, "")])
        self.open()
        self.menu.replace_books([])
        self.assertEqual(self.menu.screen, Screen.MUSIC)

    def test_a_song_shows_its_own_time_and_music_goes_on_exactly_where_it_was(self) -> None:
        songs = [Chapter(1, "One", 0, 60), Chapter(2, "Two", 60, 200)]
        tracks = [AudioTrack(1, 0, 60, "file:///1", "One"), AudioTrack(2, 60, 140, "file:///2", "Two")]
        self.menu.set_session(PlaybackSession("x", "music:album:a", "Album", "", 200, 70, "", tracks, songs))
        frame = self.menu.render()
        self.assertIsInstance(frame, PlayingFrame)
        self.assertEqual((frame.chapter_text, frame.remaining_text, frame.book_title), ("Two", "-2:10", "Album"))
        self.menu.session.library_item_id = "book"
        self.assertEqual(self.menu.render().remaining_text, "-2:10")
        self.menu.current_time = 10
        self.assertEqual(self.menu.render().remaining_text, "-3:10")
        for item, wanted in (("music:album:a", 100), ("book", 90)):
            self.menu.set_startup_resume(LastPlaybackState(book_id=item, title="T", current_time=100))
            self.assertEqual(self.menu.click_nav()[0].resume_time, wanted)


class LibraryTest(MusicTestCase):
    def labels(self, target: str) -> list[str]:
        return [choice.label for choice in music_library.menu_choices(target)]

    def unplug(self) -> None:
        save_config(replace(load_config(), navidrome_url="http://127.0.0.1:9"))

    def test_online_the_menu_lists_the_server(self) -> None:
        self.assertEqual(self.labels("playlists"), ["Bedtime"])  # not the empty one
        self.assertEqual(self.labels("artists"), ["The Band", "Someone Else"])  # by B and S
        self.assertEqual(self.labels("albums"), ["Big Album - The Band", "The Other Album - Someone Else"])
        self.assertEqual([choice.target for choice in music_library.menu_choices("artist:ar1")], [ALBUM])

    def test_offline_it_lists_the_player(self) -> None:
        self.download(ALBUM)
        self.unplug()
        self.assertEqual((self.labels("albums"), self.labels("artists"), self.labels("artist:ar1")), (["Big Album - The Band"], ["The Band"], ["Big Album"]))
        with self.assertRaises(ServerUnreachable):
            self.labels("playlists")
        save_config(AppConfig())  # signed out: what is stored is all there is
        self.assertEqual((self.labels("albums"), self.labels("playlists")), (["Big Album - The Band"], []))
        music_store.remove(ALBUM)
        with self.assertRaises(NavidromeError):
            self.labels("albums")

    def test_music_is_offered_when_signed_in_or_stored(self) -> None:
        self.assertEqual((music_library.music_available(True), music_library.music_available(False)), (True, False))
        self.download(PLAYLIST)
        self.assertTrue(music_library.music_available(False))

    def test_many_entries_are_grouped_by_letter(self) -> None:
        names = [f"{letter}{number:02d}" for letter in "BA" for number in range(20)] + ["The Zoo", "10 Songs", "9 Songs"]
        groups = music_library.by_letter([MusicChoice(name, ALBUM) for name in names])
        self.assertEqual([group.label for group in groups], ["# (2)", "A (20)", "B (20)", "Z (1)"])
        self.assertEqual([choice.label for choice in groups[0].inside], ["9 Songs", "10 Songs"])
        self.assertEqual(len(music_library.by_letter([MusicChoice(f"A{n}", ALBUM) for n in range(40)])), 40)  # one letter: no groups

    def test_an_album_on_the_player_plays_from_its_files_without_the_server(self) -> None:
        self.download(ALBUM)
        self.unplug()
        session = music_library.music_session("music:album:al1")
        self.assertTrue(session.is_music and session.cover_url.startswith("file:"))
        self.assertTrue(all(track.url.startswith("file:") for track in session.tracks))
        self.assertEqual([chapter.title for chapter in session.chapters], ["First Song", "Lossless Song", "Shared Song"])
        self.assertEqual([(track.start_offset, track.duration) for track in session.tracks], [(0, 11), (11, 11), (22, 11)])
        self.assertEqual((session.title, session.author, session.duration, session.chapters[-1].end), ("Big Album", "The Band", 33, 33))

    def test_an_album_on_the_server_is_streamed_except_for_the_songs_that_are_here(self) -> None:
        self.download(PLAYLIST)
        session = music_library.music_session("music:album:al2")
        self.assertEqual([track.url.split(":")[0] for track in session.tracks], ["file", "http"])
        self.assertEqual([track.seekable for track in session.tracks], [True, False])  # the odd one is converted on the way
        self.assertEqual([chapter.title for chapter in music_library.music_session("music:playlist:pl1").chapters], ["Shared Song - Someone Else", "First Song - The Band"])

    def test_a_shuffled_playlist_has_the_same_order_after_a_restart(self) -> None:
        self.server.songs = {f"t{n}": song(f"t{n}", f"Song {n}", seconds=1) for n in range(20)}
        self.server.playlists["pl1"]["songs"] = list(self.server.songs)
        orders = [[track.title for track in music_library.music_session(f"music:playlist:pl1:{seed}").tracks] for seed in (7, 7, 8)]
        self.assertEqual(orders[0], orders[1])
        self.assertNotEqual(orders[0], orders[2])
        self.assertEqual(sorted(orders[0]), sorted(orders[2]))

    def test_missing_songs_are_streamed_or_left_out(self) -> None:
        self.download(ALBUM)
        (music_store.songs_folder() / "s1.mp3").unlink()
        self.assertEqual([track.url[:4] for track in music_library.music_session("music:album:al1").tracks], ["http", "file", "file"])
        self.unplug()
        self.assertEqual([track.title for track in music_library.music_session("music:album:al1").tracks], ["Lossless Song", "Shared Song"])

    def test_what_cannot_be_played_says_why(self) -> None:
        for item in ("music:", "music:album:../x", "music:artist:a", "book", "music:playlist:pl0", "music:album:nope"):
            with self.assertRaises(NavidromeError, msg=item):
                music_library.music_session(item)
        self.assertTrue(is_music_id("music:album:a") and not is_music_id("local:music"))


class DisplayServiceTest(MusicTestCase):
    def play(self, book_id: str, **more) -> tuple:
        playback = FakePlayback(more.pop("quiet", None))
        command = display_service.MenuCommand(CommandType.PLAY_BOOK, book_id=book_id, **more)
        return display_service.play_book_command_result(command, playback), playback

    def test_an_album_starts_from_the_menu_and_goes_on_after_a_restart(self) -> None:
        result, playback = self.play("music:album:al1", start_over=True)
        self.assertIsNone(result.error_frame)
        self.assertEqual((playback.session.current_time, playback.session.library_item_id), (0, "music:album:al1"))
        playback.client.update_progress("music:album:al1", 5, 10)  # kept nowhere
        self.assertEqual(self.play("music:album:al1", resume_time=15)[1].session.current_time, 15)
        self.assertEqual(self.play("music:album:al1", resume_time=9999)[1].session.current_time, 0)

    def test_the_screen_says_what_went_wrong(self) -> None:
        self.assertEqual(self.play("music:album:nope")[0].error_frame, TwoLineFrame("Could not play", "The server no longer has it"))
        self.server.password = "new"
        self.assertEqual(self.play("music:album:al1")[0].error_frame, TwoLineFrame("Could not play", "Check Music on the setup page"))
        save_config(replace(load_config(), navidrome_url="http://127.0.0.1:9"))
        self.assertEqual(self.play("music:album:al1")[0].error_frame, display_service.NOT_DOWNLOADED_FRAME)
        blocked = QuietStatus(blocked=True)
        self.assertEqual(self.play("music:album:al1", quiet=blocked)[0].error_frame, display_service.quiet_frame(blocked))

    def test_music_has_its_own_loading_screen(self) -> None:
        for item, frame in (("music:album:al1", display_service.MUSIC_LOADING_FRAME), ("book-1", display_service.BOOK_LOADING_FRAME)):
            with patch.object(display_service, "start_play_book_worker"):
                command = display_service.MenuCommand(CommandType.PLAY_BOOK, book_id=item)
                self.assertEqual(display_service.handle_menu_command(command, ApplianceMenu([]), FakePlayback(), queue.SimpleQueue()), frame)

    def test_a_card_plays_an_album_from_its_beginning(self) -> None:
        playback, results = FakePlayback(), queue.SimpleQueue()
        card = NfcCard("AA11", "Moon", "music", PLAYLIST)
        started = display_service.start_card_request(lambda: card, playback, results, False, None, None)
        self.assertEqual(started, (display_service.MUSIC_LOADING_FRAME, True))
        self.assertIsNone(results.get(timeout=5).error_frame)
        self.assertEqual((playback.session.library_item_id, playback.session.current_time), ("music:playlist:pl1", 0))
        self.assertEqual(display_service.start_card_request(lambda: card, playback, results, False, None, None), (None, False))  # tapped again

    def test_play_now_starts_music_and_leaves_it_alone_when_it_plays_already(self) -> None:
        playback, results = FakePlayback(), queue.SimpleQueue()
        request = PlayNowRequest(1, "music", ALBUM, 0.0)
        self.assertEqual(display_service.handle_play_now(request, playback, results, False), (display_service.MUSIC_LOADING_FRAME, True))
        results.get(timeout=5)
        self.assertEqual(display_service.handle_play_now(request, playback, results, False), (None, False))

    def test_the_lists_come_back_with_something_to_show_whatever_happens(self) -> None:
        results: queue.SimpleQueue = queue.SimpleQueue()
        display_service.start_music_list_worker("albums", results)
        self.assertEqual(len(results.get(timeout=5).choices), 2)
        self.server.playlists.clear()
        self.assertEqual(display_service.music_list_result("playlists").error_frame.top, "Nothing here yet")
        with patch.object(music_library, "menu_choices", side_effect=RuntimeError("bug")):
            self.assertEqual(display_service.music_list_result("albums").error_frame.top, "No music")
        save_config(replace(load_config(), navidrome_url="http://127.0.0.1:9"))
        self.assertEqual(display_service.music_list_result("albums").error_frame.top, "Can't reach the server")


class PausingTest(unittest.TestCase):
    def playback(self, item_id: str, seekable: bool = True) -> GStreamerPlayback:
        playback = GStreamerPlayback()
        playback.Gst, playback.playbin, playback.client = FakeGst(), FakePlaybin(), FakeClient()
        tracks = [AudioTrack(1, 0, 60, "file:///1", "One", seekable), AudioTrack(2, 60, 60, "file:///2", "Two")]
        playback.session = PlaybackSession("x", item_id, "", "", 120, 0, "", tracks, [])
        playback.current_time, playback.is_playing = 50, True
        return playback

    def pause_and_resume(self, playback: GStreamerPlayback, seconds: float) -> None:
        with patch("playbox.playback.time.sleep"), patch("playbox.playback.time.monotonic", side_effect=[100.0, *[100.0 + seconds] * 9]):
            playback.pause(sync=False)
            playback.playbin.messages.append(SimpleNamespace(type=FakeGst.MessageType.EOS))  # it ran on in silence, to its end
            playback.resume(sync=False)

    def test_a_track_that_ended_during_the_pause_is_not_skipped(self) -> None:
        for item in ("music:album:a", "book"):
            playback = self.playback(item)
            self.pause_and_resume(playback, 5)
            playback.handle_bus_messages()
            self.assertEqual((playback.track_index, playback.current_time), (0, 50), item)

    def test_a_track_that_ends_while_it_plays_still_leads_to_the_next(self) -> None:
        playback = self.playback("music:album:a")
        playback.playbin.messages.append(SimpleNamespace(type=FakeGst.MessageType.EOS))
        with patch.object(playback, "load_current_track"):
            playback.handle_bus_messages()
        self.assertEqual((playback.track_index, playback.current_time), (1, 60))

    def test_music_is_not_wound_back_after_a_long_pause_as_a_book_is(self) -> None:
        for item, wanted in (("music:album:a", 50), ("book", 42)):
            playback = self.playback(item)
            self.pause_and_resume(playback, 600)
            self.assertEqual(playback.current_time, wanted)

    def test_a_song_that_cannot_be_wound_back_is_really_paused(self) -> None:
        playback = self.playback("music:album:a", seekable=False)
        with patch("playbox.playback.time.sleep"):
            playback.pause(sync=False)
            self.assertEqual((playback.playbin.states, playback.soft_paused), ([FakeGst.State.PAUSED], False))
            playback.resume(sync=False)
        self.assertEqual((playback.playbin.states[-1], playback.playbin.seeks), (FakeGst.State.PLAYING, []))

    def test_a_song_that_cannot_be_wound_back_starts_again_instead(self) -> None:
        playback = self.playback("music:album:a", seekable=False)
        with patch.object(playback, "configure_audio_sink"), patch.object(playback, "request_progress_sync"):
            playback.seek_global(0)  # Prev, or a start in the middle of it after a restart
            self.assertEqual((playback.playbin.states, playback.playbin.seeks), ([FakeGst.State.NULL, FakeGst.State.PAUSED, FakeGst.State.PLAYING], []))
            playback.current_time = 50
            playback.load_current_track()
            self.assertEqual((playback.current_time, playback.playbin.seeks), (0, []))
            playback.seek_global(70)  # the next song is an ordinary one
        self.assertEqual((playback.track_index, playback.playbin.seeks[-1][2]), (1, 10))


class CoverTest(MusicTestCase):
    def picture(self) -> bytes:
        import io

        from PIL import Image

        buffer = io.BytesIO()
        Image.linear_gradient("L").save(buffer, "PNG")
        return buffer.getvalue()

    def test_the_cover_comes_from_the_player_or_from_the_server(self) -> None:
        try:
            picture = self.picture()
        except ImportError:
            self.skipTest("Pillow is not installed")
        fetched: list[str] = []

        def fetch(url: str) -> bytes:
            fetched.append(url)
            return picture

        covers = {seed: cover_art.prepare_cover(music_library.music_session(f"music:album:al1{seed}"), fetch=fetch) for seed in ("", ":1", ":2")}
        self.assertEqual((len(set(covers.values())), len(fetched)), (1, 1))  # shuffled or not, it is one cover
        self.assertIn("getCoverArt", fetched[0])
        self.download(ALBUM)
        music_store.save_cover(ALBUM, picture)
        stored = cover_art.prepare_cover(music_library.music_session("music:album:al1"), fetch=fetch)
        self.assertTrue(stored and stored != covers[""])
        self.assertEqual(len(fetched), 1)

    def test_a_book_without_a_cover_still_has_none(self) -> None:
        self.assertEqual(cover_art.prepare_cover(build_local_session("x", "book", "T", [], [])), "")


if __name__ == "__main__":
    unittest.main()
