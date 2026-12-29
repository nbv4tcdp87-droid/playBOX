"""The Cards tab: one sub-tab per kind of media, a Reassign button on every card, and cards that can be chosen without a tap."""
from __future__ import annotations

import re
from unittest.mock import patch

from playbox import nfc_cards
from playbox.config import AppConfig
from playbox.nfc_cards import ACTION_ABS, ACTION_GAME, ACTION_LOCAL, ACTION_MUSIC, ACTION_VIDEO, NfcCard
from playbox.nfc_setup import CARD_KINDS, CARDS_CSS, CARDS_JS, card_kind, render_cards_card
from tests.test_nfc_tv_cards import CardFolders
from tests.test_setup_tv_upload import TOKEN, ServerTestCase


class CardKindTests(CardFolders):
    def test_each_action_belongs_to_one_sub_tab(self) -> None:
        self.assertEqual(card_kind(ACTION_LOCAL), "audiobooks")
        self.assertEqual(card_kind(ACTION_ABS), "audiobooks")
        self.assertEqual(card_kind(ACTION_MUSIC), "music")
        self.assertEqual(card_kind(ACTION_GAME), "games")
        self.assertEqual(card_kind(ACTION_VIDEO), "video")
        self.assertEqual(card_kind("nonsense"), "audiobooks")
        self.assertEqual([key for key, _label, _actions in CARD_KINDS], ["audiobooks", "music", "games", "video"])

    def test_every_card_action_has_a_sub_tab(self) -> None:
        covered = {action for _key, _label, actions in CARD_KINDS for action in actions}
        self.assertEqual(covered, set(nfc_cards.CARD_ACTIONS))


class CardsTabMarkupTests(CardFolders):
    def setUp(self) -> None:
        super().setUp()
        nfc_cards.upsert_card(NfcCard("AA11", "Blue card", ACTION_LOCAL, "Bedtime"))
        nfc_cards.upsert_card(NfcCard("BB22", "Red card", ACTION_GAME, "nes/Mario_(USA).nes"))
        nfc_cards.upsert_card(NfcCard("CC33", "Green card", ACTION_VIDEO, "Show/ep1.mkv"))
        nfc_cards.upsert_card(NfcCard("DD44", "Old card", ACTION_GAME, "nes/gone.nes"))
        nfc_cards.upsert_card(NfcCard("EE55", "Book card", ACTION_ABS, "li_1"))
        self.page = render_cards_card(AppConfig(), "<csrf>")

    def section(self, kind: str) -> str:
        match = re.search(rf'<div data-card-kind-section="{kind}"[^>]*>(.*?)(?=<div data-card-kind-section=|<form class="card-form reassign-form")', self.page, re.S)
        self.assertIsNotNone(match, kind)
        return match.group(1)

    def listing(self, kind: str) -> str:
        """Just the list of cards in a sub-tab (the add form below it offers every card to choose from)."""
        return self.section(kind).split("<h3>")[0]

    def test_there_is_a_sub_tab_for_each_kind_with_its_card_count(self) -> None:
        self.assertIn('data-card-kind-choice="audiobooks">Audiobooks (2)</button>', self.page)
        self.assertIn('data-card-kind-choice="games">Games (2)</button>', self.page)
        self.assertIn('data-card-kind-choice="video">Video (1)</button>', self.page)
        self.assertIn('role="radiogroup" aria-label="Kind of media a card plays"', self.page)

    def test_each_card_is_listed_only_in_the_sub_tab_of_what_it_plays(self) -> None:
        audio, games, video = self.listing("audiobooks"), self.listing("games"), self.listing("video")
        self.assertIn("Blue card", audio)
        self.assertIn("Book card", audio)
        self.assertNotIn("Red card", audio)
        self.assertIn("Red card", games)
        self.assertIn("Old card", games)
        self.assertNotIn("Blue card", games)
        self.assertIn("Green card", video)
        self.assertNotIn("Red card", video)

    def test_a_card_whose_file_is_gone_is_flagged_and_can_still_be_reassigned(self) -> None:
        games = self.listing("games")
        self.assertIn("nes/gone.nes (not on the player)", games)
        self.assertRegex(games, r'data-reassign[^>]*data-uid="DD44"')

    def test_every_card_has_reassign_and_remove_with_its_values(self) -> None:
        self.assertEqual(self.page.count("data-reassign aria-expanded"), 5)
        self.assertRegex(
            self.page,
            r'data-uid="BB22" data-label="Red card" data-action="game"\s+data-target="nes/Mario_\(USA\)\.nes"',
        )
        self.assertEqual(self.page.count('action="/cards/delete"'), 5)
        self.assertIn('data-confirm="Remove the card Red card?', self.page)

    def test_the_reassign_form_is_on_the_page_once_and_posts_to_the_same_save(self) -> None:
        self.assertEqual(self.page.count("data-reassign-form"), 1)
        form = re.search(r'<form class="card-form reassign-form".*?</form>', self.page, re.S).group(0)
        self.assertIn('action="/cards/save"', form)
        self.assertIn('name="uid"', form)
        for action in nfc_cards.CARD_ACTIONS:
            self.assertIn(f'<option value="{action}"', form)  # it can move a card to any kind
            self.assertIn(f'data-target-for="{action}"', form)
        self.assertIn("<csrf>", form)

    def test_each_sub_tab_has_its_own_add_form_with_only_its_own_pickers(self) -> None:
        audio, games, video = self.section("audiobooks"), self.section("games"), self.section("video")
        self.assertIn('data-card-form data-card-kind="audiobooks"', audio)
        self.assertIn('name="local_target"', audio)
        self.assertIn('name="abs_target"', audio)
        self.assertNotIn('name="game_target"', audio)
        self.assertIn('<select class="settings-select" name="action" data-action-select>', audio)  # preloaded or a book
        self.assertIn('<input type="hidden" name="action" value="music">', self.section("music"))
        self.assertIn('name="music_target"', self.section("music"))
        self.assertIn('<input type="hidden" name="action" value="game">', games)
        self.assertIn('name="game_target"', games)
        self.assertNotIn('name="video_target"', games)
        self.assertIn('<input type="hidden" name="action" value="video">', video)
        self.assertIn('name="video_target"', video)
        self.assertEqual(self.page.count("data-card-prefill-note"), 4)  # the Make card buttons look for it

    def test_an_existing_card_can_be_chosen_in_the_add_forms_without_a_tap(self) -> None:
        games = self.section("games")
        self.assertIn("<select class=\"settings-select\" data-card-existing>", games)
        for uid, name in (("AA11", "Blue card"), ("BB22", "Red card"), ("CC33", "Green card"), ("EE55", "Book card")):
            self.assertIn(f'<option value="{uid}" data-label="{name}"', games)
        self.assertIn('data-plays="Game on the TV: NES: Mario"', games)
        self.assertIn("New card: tap it on the reader, or type its ID", games)

    def test_only_the_first_sub_tab_is_open_until_the_script_chooses(self) -> None:
        self.assertNotIn('data-card-kind-section="audiobooks" hidden', self.page)
        self.assertIn('data-card-kind-section="games" hidden', self.page)
        self.assertIn('data-card-kind-section="video" hidden', self.page)

    def test_empty_sub_tabs_say_so(self) -> None:
        for card in nfc_cards.load_cards():
            nfc_cards.delete_card(card.uid)
        page = render_cards_card(AppConfig(), "")
        self.assertIn("No game cards yet.", page)
        self.assertIn("No video cards yet.", page)
        self.assertIn("No audiobook cards yet.", page)
        self.assertIn("Audiobooks (0)", page)
        self.assertNotIn("data-reassign aria-expanded", page)

    def test_names_are_escaped_everywhere(self) -> None:
        nfc_cards.upsert_card(NfcCard("FF66", '<b>"x"</b>', ACTION_VIDEO, "Show/ep1.mkv"))
        page = render_cards_card(AppConfig(), "")
        self.assertNotIn('<b>"x"</b>', page)
        self.assertIn("&lt;b&gt;&quot;x&quot;&lt;/b&gt;", page)

    def test_the_script_and_styles_are_part_of_the_tab(self) -> None:
        self.assertIn("data-card-kind-choice", CARDS_JS)
        self.assertIn("[data-reassign]", CARDS_JS)
        self.assertIn("[data-make-card]", CARDS_JS)
        self.assertIn("/cards/last-scan", CARDS_JS)
        self.assertIn("#cards-(audiobooks|music|games|video)", CARDS_JS)
        self.assertIn("window.history.replaceState", CARDS_JS)  # a later reload must not be sent back here
        self.assertIn(".reassign-form", CARDS_CSS)


class ReassignStorageTests(CardFolders):
    def test_a_reassigned_card_keeps_its_place_in_the_list(self) -> None:
        for uid, label in (("AA11", "one"), ("BB22", "two"), ("CC33", "three")):
            nfc_cards.upsert_card(NfcCard(uid, label, ACTION_LOCAL, "a.mp3"))
        nfc_cards.upsert_card(NfcCard("bb22", "two", ACTION_VIDEO, "Show/ep1.mkv"))
        cards = nfc_cards.load_cards()
        self.assertEqual([card.uid for card in cards], ["AA11", "BB22", "CC33"])
        self.assertEqual((cards[1].action, cards[1].target), (ACTION_VIDEO, "Show/ep1.mkv"))

    def test_a_new_card_is_added_at_the_end(self) -> None:
        nfc_cards.upsert_card(NfcCard("AA11", "one", ACTION_LOCAL, "a.mp3"))
        nfc_cards.upsert_card(NfcCard("BB22", "two", ACTION_LOCAL, "b.mp3"))
        self.assertEqual([card.uid for card in nfc_cards.load_cards()], ["AA11", "BB22"])


class CardsServerTests(ServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.videos / "Show").mkdir(parents=True)
        (self.videos / "Show" / "ep1.mkv").write_bytes(b"x")
        (self.games / "nes").mkdir(parents=True)
        (self.games / "nes" / "Mario (USA).nes").write_bytes(b"x")
        nfc_cards.upsert_card(NfcCard("AA11", "Blue card", ACTION_LOCAL, "Bedtime"))
        nfc_cards.upsert_card(NfcCard("BB22", "Red card", ACTION_GAME, "nes/Mario (USA).nes"))

    def save(self, **fields) -> tuple[int, str, dict]:
        return self.post_form("/cards/save", {"csrf_token": TOKEN, **fields})

    def test_reassigning_a_card_to_another_kind_saves_it_and_opens_that_sub_tab(self) -> None:
        status, _body, headers = self.save(uid="AA11", label="Blue card", action="video", video_target="Show/ep1.mkv")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/#cards-video")
        card = nfc_cards.card_for_uid("AA11")
        self.assertEqual((card.action, card.target, card.label), (ACTION_VIDEO, "Show/ep1.mkv", "Blue card"))

    def test_reassigning_within_a_kind_goes_back_to_that_sub_tab(self) -> None:
        status, _body, headers = self.save(uid="BB22", label="Red card", action="game", game_target="nes/Mario (USA).nes")
        self.assertEqual((status, headers["Location"]), (303, "/#cards-games"))

    def test_an_audio_card_goes_back_to_the_audiobooks_sub_tab(self) -> None:
        status, _body, headers = self.save(uid="CC33", label="New", action="local", local_target="Stories")
        self.assertEqual((status, headers["Location"]), (303, "/#cards-audiobooks"))

    def test_reassigning_to_something_that_is_gone_is_refused_and_changes_nothing(self) -> None:
        status, body, _headers = self.save(uid="AA11", label="Blue card", action="video", video_target="gone.mp4")
        self.assertEqual(status, 200)
        self.assertIn("not stored on the player", body)
        self.assertEqual(nfc_cards.card_for_uid("AA11").action, ACTION_LOCAL)

    def test_reassigning_without_choosing_anything_is_refused(self) -> None:
        status, body, _headers = self.save(uid="AA11", label="Blue card", action="video", video_target="")
        self.assertEqual(status, 200)
        self.assertIn("Choose something", body)
        self.assertEqual(nfc_cards.card_for_uid("AA11").action, ACTION_LOCAL)

    def test_removing_a_card_comes_back_to_its_sub_tab(self) -> None:
        status, _body, headers = self.post_form("/cards/delete", {"csrf_token": TOKEN, "uid": "BB22"})
        self.assertEqual((status, headers["Location"]), (303, "/#cards-games"))
        self.assertIsNone(nfc_cards.card_for_uid("BB22"))

    def test_removing_a_card_that_is_not_there_still_comes_back_home(self) -> None:
        status, _body, headers = self.post_form("/cards/delete", {"csrf_token": TOKEN, "uid": "9999"})
        self.assertEqual((status, headers["Location"]), (303, "/"))

    def test_the_page_carries_the_tab_and_its_script_and_not_the_old_form_script(self) -> None:
        page = self.page()
        self.assertIn('data-card-kind-choice="games"', page)
        self.assertIn("function showCardKind", page)
        self.assertIn("data-reassign-form", page)
        self.assertEqual(page.count("function fillCardForm"), 1)  # moved, not duplicated
        self.assertEqual(page.count('"/cards/last-scan?_="'), 1)



class ScannedCardTests(CardFolders):
    """What the tab shows for the card last held to the reader."""

    def tab(self) -> str:
        return render_cards_card(AppConfig(), "")

    def test_a_new_card_is_filled_in(self) -> None:
        nfc_cards.record_scan("04aa11")

        page = self.tab()

        self.assertIn('name="uid" value="04AA11"', page)
        self.assertIn("Last card scanned: <strong>04AA11</strong>", page)

    def test_a_card_that_is_already_set_up_is_not_filled_in(self) -> None:
        nfc_cards.upsert_card(NfcCard("04AA11", "Cartoon", ACTION_VIDEO, "clip.mp4"))
        nfc_cards.record_scan("04aa11")

        page = self.tab()

        self.assertNotIn('name="uid" value="04AA11" placeholder', page)
        self.assertIn('data-scanned=""', page)
        self.assertIn("Hold a card to the reader", page)

    def test_the_page_carries_the_time_of_the_scan_it_showed(self) -> None:
        nfc_cards.record_scan("04aa11")

        at = nfc_cards.recent_scan_info()[2]

        self.assertIn(f'data-scan-at="{at}"', self.tab())

    def test_no_reload_is_asked_for(self) -> None:
        self.assertNotIn("Reload", self.tab())

if __name__ == "__main__":
    import unittest

    unittest.main()
