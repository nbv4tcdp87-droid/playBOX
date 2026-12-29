"""NFC cards that start a game or a video on the TV: what is stored, what the setup page offers, and what it refuses."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox import nfc_cards, tv_catalog
from playbox.config import AppConfig
from playbox.nfc_cards import ACTION_GAME, ACTION_LOCAL, ACTION_VIDEO, NfcCard
from playbox.nfc_setup import render_cards_card, save_card_from_fields


class CardFolders(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.games, self.videos = root / "games", root / "videos"
        env = {
            "PLAYBOX_GAMES_DIR": str(self.games),
            "PLAYBOX_VIDEOS_DIR": str(self.videos),
            "PLAYBOX_NFC_CARDS_PATH": str(root / "cards.json"),
            "PLAYBOX_CONFIG_DIR": str(root / "config"),
            "PLAYBOX_STATE_DIR": str(root / "state"),
            "PLAYBOX_MEDIA_DIR": str(root / "media"),
        }
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.games / "nes").mkdir(parents=True)
        (self.games / "arcade").mkdir()
        (self.games / "nes" / "Mario_(USA).nes").write_bytes(b"x")
        (self.games / "arcade" / "galaga.zip").write_bytes(b"x")
        (self.videos / "Show").mkdir(parents=True)
        (self.videos / "Show" / "ep1.mkv").write_bytes(b"x")
        (self.videos / "Bunny <b>.mp4").write_bytes(b"x")


class TargetTests(CardFolders):
    def test_an_item_and_its_target_find_each_other(self) -> None:
        catalog = tv_catalog.scan_catalog()
        for item in [*catalog.games["nes"], *catalog.games["arcade"], *catalog.videos]:
            with self.subTest(item=item.title):
                target = tv_catalog.relative_target(item)
                again = tv_catalog.item_for_target(item.kind, target)
                self.assertEqual(again, item)

    def test_unsafe_or_wrong_targets_find_nothing(self) -> None:
        for kind, target in (
            ("game", "../x.nes"), ("game", "nes/../../x.nes"), ("game", "/etc/passwd"), ("game", "nes"), ("game", "nes/missing.nes"),
            ("game", "gba/a.gba"), ("game", "nes/Mario_(USA).txt"), ("game", ".hidden/a.nes"), ("video", "Show/ep1.nes"), ("video", ""),
            ("video", "Show"), ("photo", "a.mp3"),
        ):
            with self.subTest(kind=kind, target=target):
                self.assertIsNone(tv_catalog.item_for_target(kind, target))

    def test_a_game_must_sit_in_the_folder_of_its_system(self) -> None:
        (self.games / "snes").mkdir()
        (self.games / "snes" / "a.nes").write_bytes(b"x")  # a .nes file in the SNES folder is not a SNES game
        self.assertIsNone(tv_catalog.item_for_target("game", "snes/a.nes"))


class CardStorageTests(CardFolders):
    def test_game_and_video_cards_are_saved_and_loaded(self) -> None:
        nfc_cards.upsert_card(NfcCard("04A1B2C3", "Mario", ACTION_GAME, "nes/Mario_(USA).nes"))
        nfc_cards.upsert_card(NfcCard("04D4E5F6", "", ACTION_VIDEO, "Show/ep1.mkv"))
        cards = {card.uid: card for card in nfc_cards.load_cards()}
        self.assertEqual((cards["04A1B2C3"].action, cards["04A1B2C3"].target), (ACTION_GAME, "nes/Mario_(USA).nes"))
        self.assertEqual(cards["04D4E5F6"].action, ACTION_VIDEO)
        self.assertEqual(nfc_cards.card_for_uid("04:a1:b2:c3").label, "Mario")

    def test_an_unknown_action_is_still_refused(self) -> None:
        with self.assertRaises(ValueError):
            nfc_cards.upsert_card(NfcCard("04A1B2C3", "", "photo", "x"))


class SetupPageTests(CardFolders):
    def fields(self, **values):
        return {name: [value] for name, value in values.items()}

    def test_saving_a_game_card_checks_the_file_exists(self) -> None:
        card = save_card_from_fields(self.fields(uid="04A1B2C3", label="Mario", action=ACTION_GAME, game_target="nes/Mario_(USA).nes"))
        self.assertEqual((card.action, card.target), (ACTION_GAME, "nes/Mario_(USA).nes"))
        with self.assertRaises(ValueError):
            save_card_from_fields(self.fields(uid="04A1B2C4", action=ACTION_GAME, game_target="nes/gone.nes"))
        with self.assertRaises(ValueError):
            save_card_from_fields(self.fields(uid="04A1B2C4", action=ACTION_VIDEO, video_target="../x.mp4"))

    def test_saving_a_video_card_and_choosing_nothing(self) -> None:
        card = save_card_from_fields(self.fields(uid="04A1B2C3", action=ACTION_VIDEO, video_target="Show/ep1.mkv"))
        self.assertEqual(card.target, "Show/ep1.mkv")
        with self.assertRaises(ValueError):
            save_card_from_fields(self.fields(uid="04A1B2C5", action=ACTION_GAME, game_target=""))

    def test_the_card_form_offers_games_by_system_and_videos_with_names_escaped(self) -> None:
        page = render_cards_card(AppConfig(), "")
        self.assertIn(f'<option value="{ACTION_GAME}">Game on the TV</option>', page)
        self.assertIn(f'<option value="{ACTION_VIDEO}">Video on the TV</option>', page)
        self.assertIn('<optgroup label="NES">', page)
        self.assertIn('<optgroup label="Arcade">', page)
        self.assertIn('<option value="nes/Mario_(USA).nes">Mario</option>', page)
        self.assertIn(">Galaga</option>", page)
        self.assertIn("Bunny &lt;b&gt;", page)
        self.assertNotIn("Bunny <b>", page)

    def test_a_saved_card_is_described_by_its_title_and_a_missing_file_is_flagged(self) -> None:
        nfc_cards.upsert_card(NfcCard("04A1B2C3", "Mario", ACTION_GAME, "nes/Mario_(USA).nes"))
        nfc_cards.upsert_card(NfcCard("04D4E5F6", "Old", ACTION_VIDEO, "gone.mp4"))
        page = render_cards_card(AppConfig(), "")
        self.assertIn("Game on the TV: NES: Mario", page)
        self.assertIn("Video on the TV: gone.mp4 (not on the player)", page)

    def test_the_old_card_kinds_still_save(self) -> None:
        card = save_card_from_fields(self.fields(uid="04A1B2C3", action=ACTION_LOCAL, local_target="Bedtime"))
        self.assertEqual((card.action, card.target), (ACTION_LOCAL, "Bedtime"))


if __name__ == "__main__":
    unittest.main()
