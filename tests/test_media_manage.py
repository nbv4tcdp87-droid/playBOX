from __future__ import annotations

import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from playbox import media_manage
from playbox.local_progress import LocalProgressStore
from playbox.media_manage import MediaError
from playbox.nfc_cards import ACTION_GAME, ACTION_LOCAL, ACTION_VIDEO, NfcCard, load_cards, save_cards


class NonSeekableWriter:
    """Like the socket a download is written to: bytes go in, nothing can be read back or sought."""

    def __init__(self) -> None:
        self.data = bytearray()

    def write(self, chunk: bytes) -> int:
        self.data.extend(chunk)
        return len(chunk)

    def flush(self) -> None:
        pass


class MediaManageCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.games = base / "games"
        self.videos = base / "videos"
        self.media = base / "media"
        for folder in (self.games / "nes", self.games / "snes", self.games / "arcade", self.videos, self.media):
            folder.mkdir(parents=True)
        patcher = mock.patch.dict(
            os.environ,
            {
                "PLAYBOX_NFC_CARDS_PATH": str(base / "cards.json"),
                "PLAYBOX_LOCAL_PROGRESS_PATH": str(base / "progress.json"),
                "PLAYBOX_STATE_DIR": str(base / "state"),
                "PLAYBOX_CONFIG_DIR": str(base / "config"),
                "PLAYBOX_MEDIA_DIR": str(base / "media"),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.progress = LocalProgressStore()

    def put(self, path: Path, data: bytes = b"data") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class RenameGameAndVideoTest(MediaManageCase):
    def test_rename_keeps_the_extension_and_moves_the_cards_with_it(self) -> None:
        self.put(self.games / "nes" / "mario.nes")
        save_cards([NfcCard("AA11", "Mario", ACTION_GAME, "nes/mario.nes"), NfcCard("BB22", "Other", ACTION_GAME, "nes/zelda.nes")])

        result = media_manage.rename_tv_file("game", "nes/mario.nes", "Super Mario", self.games, self.videos)

        self.assertEqual(result.new_relative, "nes/Super Mario.nes")
        self.assertEqual(result.cards_updated, 1)
        self.assertTrue((self.games / "nes" / "Super Mario.nes").is_file())
        self.assertFalse((self.games / "nes" / "mario.nes").exists())
        targets = {card.uid: card.target for card in load_cards()}
        self.assertEqual(targets, {"AA11": "nes/Super Mario.nes", "BB22": "nes/zelda.nes"})

    def test_typing_the_extension_does_not_double_it(self) -> None:
        self.put(self.games / "snes" / "a.sfc")
        result = media_manage.rename_tv_file("game", "snes/a.sfc", "Kirby.sfc", self.games, self.videos)
        self.assertEqual(result.new_relative, "snes/Kirby.sfc")

    def test_unsafe_characters_are_replaced_like_an_upload(self) -> None:
        self.put(self.videos / "a.mp4")
        result = media_manage.rename_tv_file("video", "a.mp4", "movie: part 1?", self.games, self.videos)
        self.assertEqual(result.new_relative, "movie_ part 1_.mp4")

    def test_a_video_in_a_folder_stays_in_its_folder(self) -> None:
        self.put(self.videos / "Shows" / "ep1.mkv")
        save_cards([NfcCard("CC33", "Show", ACTION_VIDEO, "Shows/ep1.mkv")])
        result = media_manage.rename_tv_file("video", "Shows/ep1.mkv", "Episode 1", self.games, self.videos)
        self.assertEqual(result.new_relative, "Shows/Episode 1.mkv")
        self.assertEqual(load_cards()[0].target, "Shows/Episode 1.mkv")

    def test_arcade_games_cannot_be_renamed(self) -> None:
        self.put(self.games / "arcade" / "pacman.zip")
        with self.assertRaisesRegex(MediaError, "Arcade games"):
            media_manage.rename_tv_file("game", "arcade/pacman.zip", "Pac-Man", self.games, self.videos)
        self.assertTrue((self.games / "arcade" / "pacman.zip").is_file())

    def test_refused_cases_leave_everything_as_it_was(self) -> None:
        self.put(self.games / "nes" / "a.nes")
        self.put(self.games / "nes" / "b.nes")
        for relative, typed, message in (
            ("nes/a.nes", "b", "already a file called"),
            ("nes/a.nes", "a", "already its name"),
            ("nes/a.nes", "  .. ", "Type a new name"),
            ("nes/missing.nes", "c", "not stored"),
            ("../outside.nes", "c", "not stored"),
            ("nes/../nes/a.nes", "c", "not stored"),
        ):
            with self.subTest(relative=relative, typed=typed):
                with self.assertRaisesRegex(MediaError, message):
                    media_manage.rename_tv_file("game", relative, typed, self.games, self.videos)
        self.assertEqual(sorted(path.name for path in (self.games / "nes").iterdir()), ["a.nes", "b.nes"])

    def test_remove_only_removes_listed_files(self) -> None:
        self.put(self.games / "nes" / "a.nes")
        outside = self.put(Path(self.temp.name) / "outside.nes")
        self.assertFalse(media_manage.remove_stored_tv_file("game", "../outside.nes", self.games, self.videos))
        self.assertTrue(outside.exists())
        self.assertTrue(media_manage.remove_stored_tv_file("game", "nes/a.nes", self.games, self.videos))
        self.assertFalse((self.games / "nes" / "a.nes").exists())

    def test_download_path_is_only_a_listed_file(self) -> None:
        self.put(self.videos / "a.mp4")
        self.assertEqual(media_manage.tv_file_for_download("video", "a.mp4", self.games, self.videos), self.videos / "a.mp4")
        self.assertIsNone(media_manage.tv_file_for_download("video", "../x.mp4", self.games, self.videos))


class PreloadedAudioTest(MediaManageCase):
    def test_entries_list_files_and_folders_with_sizes_and_cards(self) -> None:
        self.put(self.media / "Bedtime" / "one.mp3", b"x" * 10)
        self.put(self.media / "Bedtime" / "two.mp3", b"x" * 20)
        self.put(self.media / "song.mp3", b"x" * 5)
        save_cards([NfcCard("AA11", "Sleepy", ACTION_LOCAL, "Bedtime/one.mp3")])

        entries = {entry.relative: entry for entry in media_manage.local_audio_entries(self.media)}

        self.assertEqual(set(entries), {"Bedtime", "song.mp3"})
        self.assertTrue(entries["Bedtime"].is_folder)
        self.assertEqual((entries["Bedtime"].size, entries["Bedtime"].files), (30, 2))
        self.assertEqual(entries["Bedtime"].cards, ("Sleepy",))
        self.assertFalse(entries["song.mp3"].is_folder)
        self.assertEqual(entries["song.mp3"].title, "song")

    def test_rename_a_folder_moves_cards_and_listening_progress(self) -> None:
        self.put(self.media / "Bedtime" / "one.mp3")
        save_cards([NfcCard("AA11", "Sleepy", ACTION_LOCAL, "Bedtime/one.mp3"), NfcCard("BB22", "Whole", ACTION_LOCAL, "Bedtime")])
        self.progress.save("local:Bedtime", 120.0, 600.0, now=1000.0)

        result = media_manage.rename_local_audio("Bedtime", "Night Stories", self.media, self.progress)

        self.assertEqual(result.new_relative, "Night Stories")
        self.assertEqual(result.cards_updated, 2)
        self.assertTrue((self.media / "Night Stories" / "one.mp3").is_file())
        self.assertEqual({card.uid: card.target for card in load_cards()}, {"AA11": "Night Stories/one.mp3", "BB22": "Night Stories"})
        self.assertIsNone(self.progress.get("local:Bedtime"))
        self.assertEqual(self.progress.get("local:Night Stories").current_time, 120.0)

    def test_rename_a_file_keeps_its_extension_and_accents(self) -> None:
        self.put(self.media / "story.m4a")
        result = media_manage.rename_local_audio("story.m4a", "Les Misérables", self.media, self.progress)
        self.assertEqual(result.new_relative, "Les Misérables.m4a")
        self.assertTrue((self.media / "Les Misérables.m4a").is_file())

    def test_rename_refuses_a_clash_a_path_and_something_unlisted(self) -> None:
        self.put(self.media / "a.mp3")
        self.put(self.media / "b.mp3")
        self.put(self.media / "notes.txt")
        for relative, typed, message in (
            ("a.mp3", "b", "already something called"),
            ("a.mp3", "a", "already its name"),
            ("a.mp3", "///", "Type a new name"),
            ("notes.txt", "c", "not stored"),
            ("../a.mp3", "c", "not stored"),
        ):
            with self.subTest(relative=relative, typed=typed):
                with self.assertRaisesRegex(MediaError, message):
                    media_manage.rename_local_audio(relative, typed, self.media, self.progress)
        self.assertEqual(sorted(path.name for path in self.media.iterdir()), ["a.mp3", "b.mp3", "notes.txt"])

    def test_a_typed_path_cannot_move_the_item(self) -> None:
        self.put(self.media / "a.mp3")
        result = media_manage.rename_local_audio("a.mp3", "../../etc/passwd", self.media, self.progress)
        self.assertEqual(result.new_relative, "etcpasswd.mp3")
        self.assertTrue((self.media / "etcpasswd.mp3").is_file())

    def test_remove_a_folder_leaves_folders_inside_it_and_forgets_progress(self) -> None:
        self.put(self.media / "Series" / "intro.mp3")
        self.put(self.media / "Series" / "cover.jpg")
        self.put(self.media / "Series" / "Book1" / "ch1.mp3")
        self.progress.save("local:Series", 1.0, 10.0, now=1.0)
        self.progress.save("local:Series/Book1", 2.0, 10.0, now=2.0)

        self.assertTrue(media_manage.remove_local_audio("Series", self.media, self.progress))

        self.assertFalse((self.media / "Series" / "intro.mp3").exists())
        self.assertFalse((self.media / "Series" / "cover.jpg").exists())
        self.assertTrue((self.media / "Series" / "Book1" / "ch1.mp3").is_file())
        self.assertIsNone(self.progress.get("local:Series"))
        self.assertIsNotNone(self.progress.get("local:Series/Book1"))

    def test_remove_a_plain_folder_removes_the_folder(self) -> None:
        self.put(self.media / "Old" / "a.mp3")
        self.assertTrue(media_manage.remove_local_audio("Old", self.media, self.progress))
        self.assertFalse((self.media / "Old").exists())

    def test_remove_refuses_what_is_not_listed(self) -> None:
        outside = self.put(Path(self.temp.name) / "secret.mp3")
        self.assertFalse(media_manage.remove_local_audio("../secret.mp3", self.media, self.progress))
        self.assertTrue(outside.exists())

    def test_folder_zip_is_readable_from_a_stream_that_cannot_seek(self) -> None:
        self.put(self.media / "Bedtime" / "one.mp3", b"one")
        self.put(self.media / "Bedtime" / "two.mp3", b"two" * 1000)
        self.put(self.media / "Bedtime" / ".hidden", b"no")
        writer = NonSeekableWriter()

        media_manage.write_folder_zip(self.media / "Bedtime", writer)

        with zipfile.ZipFile(io.BytesIO(bytes(writer.data))) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Bedtime/one.mp3", "Bedtime/two.mp3"])
            self.assertEqual(archive.read("Bedtime/two.mp3"), b"two" * 1000)
            self.assertEqual(archive.testzip(), None)

    def test_content_disposition_keeps_the_real_name(self) -> None:
        value = media_manage.content_disposition('Les Misérables "1".mp3')
        self.assertTrue(value.startswith("attachment; "))
        self.assertIn("filename*=UTF-8''Les%20Mis%C3%A9rables%20%221%22.mp3", value)
        self.assertNotIn("é", value)
        self.assertNotIn('"1"', value)


class UploadHelpersTest(MediaManageCase):
    def test_audio_goes_to_the_media_folder_or_one_folder_in_it(self) -> None:
        self.assertEqual(media_manage.audio_upload_directory("", self.media), self.media)
        self.assertEqual(media_manage.audio_upload_directory("   ", self.media), self.media)
        self.assertEqual(media_manage.audio_upload_directory("Bedtime Stories", self.media), self.media / "Bedtime Stories")
        # a typed path cannot leave the media folder or make a nested one
        self.assertEqual(media_manage.audio_upload_directory("../../etc", self.media), self.media / "etc")
        with self.assertRaises(MediaError):
            media_manage.audio_upload_directory("///", self.media)

    def test_audio_file_names_are_cleaned_and_must_be_audio(self) -> None:
        self.assertEqual(media_manage.safe_audio_name("Ch 1: Intro?.MP3"), "Ch 1 Intro.mp3")
        self.assertEqual(media_manage.safe_audio_name("a/b/Les Misérables.m4b"), "Les Misérables.m4b")
        self.assertEqual(media_manage.safe_audio_name("..\\x\\song.flac"), "song.flac")
        for bad in ("notes.txt", "movie.mp4", "noextension", ".mp3", "???.mp3"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    media_manage.safe_audio_name(bad)

    def test_existing_folders_are_suggested_without_hidden_ones(self) -> None:
        (self.media / "Zed").mkdir()
        (self.media / "alpha").mkdir()
        (self.media / ".abs-downloads").mkdir()
        self.put(self.media / "file.mp3")
        self.assertEqual(media_manage.audio_folders(self.media), ["alpha", "Zed"])
        self.assertEqual(media_manage.audio_folders(self.media / "missing"), [])


class RemoveManyTest(MediaManageCase):
    def test_each_named_item_goes_and_repeats_count_once(self) -> None:
        self.put(self.games / "nes" / "a.nes")
        self.put(self.games / "nes" / "b.nes")
        removed, failed = media_manage.remove_many(
            "game", ["nes/a.nes", "nes/a.nes", "nes/b.nes", "nes/missing.nes", "../x.nes"], self.games, self.videos
        )
        self.assertEqual((removed, failed), (2, 2))
        self.assertEqual(list((self.games / "nes").iterdir()), [])

    def test_preloaded_audio_and_an_unknown_kind(self) -> None:
        self.put(self.media / "a.mp3")
        self.put(self.media / "Folder" / "b.mp3")
        self.assertEqual(media_manage.remove_many("audio", ["a.mp3", "Folder"]), (2, 0))
        self.assertEqual(media_manage.remove_many("music", ["x"]), (0, 1))

    def test_only_a_limited_number_is_taken_per_request(self) -> None:
        names = [f"{index}.mp3" for index in range(media_manage.MAX_BULK_ITEMS + 5)]
        removed, failed = media_manage.remove_many("audio", names)
        self.assertEqual(removed + failed, media_manage.MAX_BULK_ITEMS)


class StorageTest(MediaManageCase):
    def test_sizes_are_added_up_below_each_folder_and_cached_for_a_moment(self) -> None:
        self.put(self.media / "a.mp3", b"x" * 1000)
        self.put(self.media / ".abs-downloads" / "id" / "1.mp3", b"x" * 500)
        self.put(self.games / "nes" / "g.nes", b"x" * 200)
        self.put(self.videos / "v.mp4", b"x" * 300)
        media_manage.clear_size_cache()
        usage = media_manage.storage_usage(self.media, self.games, self.videos)
        self.assertEqual((usage.audio, usage.games, usage.videos), (1500, 200, 300))
        self.assertGreater(usage.total, usage.free)
        self.assertGreaterEqual(usage.other, 0)
        self.put(self.videos / "more.mp4", b"x" * 1000)
        self.assertEqual(media_manage.storage_usage(self.media, self.games, self.videos).videos, 300)  # still cached
        media_manage.clear_size_cache()
        self.assertEqual(media_manage.storage_usage(self.media, self.games, self.videos).videos, 1300)

    def test_a_missing_folder_counts_as_nothing_and_symlinks_are_not_followed(self) -> None:
        media_manage.clear_size_cache()
        self.assertEqual(media_manage.tree_size(self.media / "nowhere"), 0)
        outside = self.put(Path(self.temp.name) / "outside" / "big.bin", b"x" * 5000)
        (self.media / "link").symlink_to(outside.parent)
        self.put(self.media / "a.mp3", b"x" * 10)
        media_manage.clear_size_cache()
        self.assertEqual(media_manage.tree_size(self.media), 10)

    def test_renaming_or_removing_clears_the_cache_so_the_page_is_not_stale(self) -> None:
        self.put(self.media / "a.mp3", b"x" * 100)
        media_manage.clear_size_cache()
        self.assertEqual(media_manage.tree_size(self.media), 100)
        media_manage.remove_local_audio("a.mp3", self.media, self.progress)
        self.assertEqual(media_manage.tree_size(self.media), 0)


class ProgressRenameTest(MediaManageCase):
    def test_rename_follows_folder_boundaries(self) -> None:
        for item_id in ("local:Series", "local:Series/Book", "local:SeriesTwo", "abs-id"):
            self.progress.save(item_id, 1.0, 10.0, now=1.0)

        self.assertEqual(self.progress.rename_items("local:Series", "local:Saga"), 2)
        self.assertEqual(sorted(self.progress.load()), ["abs-id", "local:Saga", "local:Saga/Book", "local:SeriesTwo"])
        self.assertEqual(self.progress.rename_items("local:nothing", "local:x"), 0)
        self.assertEqual(self.progress.rename_items("local:Saga", "local:Saga"), 0)


if __name__ == "__main__":
    unittest.main()
