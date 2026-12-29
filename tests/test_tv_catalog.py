import tempfile
import unittest
from pathlib import Path

from playbox import tv_catalog as catalog


def touch(path: Path, size: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class TitleTests(unittest.TestCase):
    def test_tags_and_underscores_are_removed(self) -> None:
        self.assertEqual(catalog.clean_title("Super_Mario_Bros._(USA)_[!]"), "Super Mario Bros.")
        self.assertEqual(catalog.clean_title("Zelda (U) (V1.1)"), "Zelda")

    def test_arcade_machine_names_become_titles(self) -> None:
        self.assertEqual(catalog.clean_title("pacman", "arcade"), "Pac-Man")
        self.assertEqual(catalog.clean_title("GALAGA", "arcade"), "Galaga")
        self.assertEqual(catalog.clean_title("unknownset", "arcade"), "unknownset")

    def test_a_name_that_is_all_tags_keeps_the_original(self) -> None:
        self.assertEqual(catalog.clean_title("(USA)"), "(USA)")


class ScanTests(unittest.TestCase):
    def test_games_are_found_per_system_and_sorted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            touch(root / "nes" / "b_game.nes")
            touch(root / "nes" / "A Game (USA).NES")
            touch(root / "nes" / "readme.txt")
            touch(root / "nes" / ".hidden.nes")
            touch(root / "snes" / "Kart.sfc")
            touch(root / "arcade" / "galaga.zip")
            touch(root / "arcade" / "pacman.zip")
            games = catalog.scan_games(root)
        self.assertEqual([item.title for item in games["nes"]], ["A Game", "b game"])
        self.assertEqual([item.title for item in games["snes"]], ["Kart"])
        self.assertEqual([item.title for item in games["arcade"]], ["Galaga", "Pac-Man"])
        self.assertTrue(all(item.kind == "game" for items in games.values() for item in items))

    def test_a_missing_folder_means_no_games(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(catalog.scan_games(Path(tmp) / "nope"), {})

    def test_games_in_a_subfolder_are_found_but_not_deeper_than_two_levels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            touch(root / "nes" / "Mine" / "one.nes")
            touch(root / "nes" / "Mine" / "Deeper" / "two.nes")
            games = catalog.scan_games(root)
        self.assertEqual([item.title for item in games["nes"]], ["one"])

    def test_videos_are_found_with_their_folder_in_the_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            touch(root / "Movie One.mp4")
            touch(root / "Show" / "ep1.mkv")
            touch(root / "notes.txt")
            touch(root / ".trash.mp4")
            videos = catalog.scan_videos(root)
        self.assertEqual([item.title for item in videos], ["Movie One", "Show: ep1"])
        self.assertTrue(all(item.kind == "video" and item.system == "" for item in videos))

    def test_catalog_summaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            games, videos = Path(tmp) / "g", Path(tmp) / "v"
            self.assertTrue(catalog.scan_catalog(games, videos).is_empty)
            touch(games / "snes" / "a.smc")
            touch(videos / "m.mp4")
            found = catalog.scan_catalog(games, videos)
        self.assertFalse(found.is_empty)
        self.assertEqual(found.game_count, 1)
        self.assertEqual([system.key for system in found.systems_with_games], ["snes"])

    def test_roots_follow_the_environment(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"PLAYBOX_GAMES_DIR": "/data/g", "PLAYBOX_VIDEOS_DIR": "/data/v"}):
            self.assertEqual(catalog.games_root(), Path("/data/g"))
            self.assertEqual(catalog.videos_root(), Path("/data/v"))
            self.assertEqual(catalog.system_dir("nes"), Path("/data/g/nes"))


class HdmiTests(unittest.TestCase):
    def test_connected_when_any_hdmi_port_says_so(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp)
            (drm / "card0-HDMI-A-1").mkdir()
            (drm / "card0-HDMI-A-1" / "status").write_text("disconnected\n")
            self.assertFalse(catalog.hdmi_connected(drm))
            (drm / "card0-HDMI-A-1" / "status").write_text("connected\n")
            self.assertTrue(catalog.hdmi_connected(drm))

    def test_no_drm_folder_means_no_tv(self) -> None:
        self.assertFalse(catalog.hdmi_connected(Path("/nonexistent/drm")))


class UploadNameTests(unittest.TestCase):
    nes = catalog.SYSTEMS["nes"].extensions

    def test_plain_names_pass(self) -> None:
        self.assertEqual(catalog.safe_upload_name("Super Mario (USA).nes", self.nes), "Super Mario (USA).nes")

    def test_paths_are_reduced_to_the_file_name(self) -> None:
        self.assertEqual(catalog.safe_upload_name("../../etc/evil.nes", self.nes), "evil.nes")
        self.assertEqual(catalog.safe_upload_name("C:\\games\\game.nes", self.nes), "game.nes")

    def test_odd_characters_are_replaced_and_leading_dots_dropped(self) -> None:
        self.assertEqual(catalog.safe_upload_name(".bashrc.nes", self.nes), "bashrc.nes")
        self.assertEqual(catalog.safe_upload_name("a<b>c.nes", self.nes), "a_b_c.nes")

    def test_wrong_or_missing_extensions_are_refused(self) -> None:
        for name in ("game.exe", "game", ".nes", "", "game.nes.sh"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                catalog.safe_upload_name(name, self.nes)

    def test_long_names_are_shortened_but_keep_the_extension(self) -> None:
        name = catalog.safe_upload_name("a" * 300 + ".nes", self.nes)
        self.assertLessEqual(len(name), catalog.MAX_FILE_NAME_CHARS)
        self.assertTrue(name.endswith(".nes"))

    def test_upload_directories(self) -> None:
        self.assertEqual(catalog.upload_directory("game", "snes", Path("/g"), Path("/v")), Path("/g/snes"))
        self.assertEqual(catalog.upload_directory("video", "", Path("/g"), Path("/v")), Path("/v"))
        for kind, system in (("game", "gba"), ("music", ""), ("game", "")):
            with self.subTest(kind=kind, system=system), self.assertRaises(ValueError):
                catalog.upload_directory(kind, system, Path("/g"), Path("/v"))

    def test_allowed_extensions_by_kind(self) -> None:
        self.assertIn(".mp4", catalog.allowed_extensions("video"))
        self.assertIn(".sfc", catalog.allowed_extensions("game", "snes"))
        with self.assertRaises(ValueError):
            catalog.allowed_extensions("game", "dreamcast")


class RemoveTests(unittest.TestCase):
    def test_only_files_inside_the_two_folders_can_be_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            games, videos = Path(tmp) / "g", Path(tmp) / "v"
            game = touch(games / "nes" / "a.nes")
            video = touch(videos / "m.mp4")
            outside = touch(Path(tmp) / "other" / "x.nes")
            self.assertFalse(catalog.remove_item(outside, games, videos))
            self.assertTrue(outside.exists())
            self.assertFalse(catalog.remove_item(games / "nes" / ".." / ".." / "other" / "x.nes", games, videos))
            self.assertTrue(catalog.remove_item(game, games, videos))
            self.assertTrue(catalog.remove_item(video, games, videos))
            self.assertFalse(game.exists() or video.exists())
            self.assertFalse(catalog.remove_item(game, games, videos))


class RoomTests(unittest.TestCase):
    def test_room_check_uses_the_free_space_of_the_nearest_existing_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "not" / "made" / "yet"
            self.assertGreater(catalog.free_bytes(target), 0)
            self.assertFalse(catalog.has_room_for(target, 10**18))


if __name__ == "__main__":
    unittest.main()
