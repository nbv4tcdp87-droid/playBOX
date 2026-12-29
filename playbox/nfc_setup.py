from __future__ import annotations

import html
from dataclasses import replace

from . import music_store
from .config import AppConfig, load_config, save_config
from .library_cache import load_cached_books
from .local_media import list_media_choices, media_root
from .models import natural_key
from .navidrome import valid_collection_id
from .nfc_cards import (
    ACTION_ABS,
    ACTION_GAME,
    ACTION_LOCAL,
    ACTION_MUSIC,
    ACTION_VIDEO,
    TV_CARD_ACTIONS,
    NfcCard,
    load_cards,
    recent_scan_info,
    upsert_card,
)
from .tv_catalog import SYSTEMS, item_for_target, relative_target, scan_catalog


def save_nfc_enabled(enabled: bool) -> AppConfig:
    updated = replace(load_config(), nfc_enabled=enabled)
    save_config(updated)
    return updated


def save_card_from_fields(fields: dict[str, list[str]]) -> NfcCard:
    def one(name: str) -> str:
        return fields.get(name, [""])[0].strip()

    action = one("action")
    if action == ACTION_ABS:
        target = one("abs_target")
    elif action == ACTION_GAME:
        target = one("game_target")
    elif action == ACTION_VIDEO:
        target = one("video_target")
    elif action == ACTION_MUSIC:
        target = one("music_target")
    else:
        target = one("local_target")
    if action in TV_CARD_ACTIONS and target and item_for_target(action, target) is None:
        raise ValueError("That game or video is not stored on the player.")
    if action == ACTION_MUSIC and target and not valid_collection_id(target):
        raise ValueError("That is not an album or playlist.")
    card = NfcCard(uid=one("uid"), label=one("label"), action=action, target=target)
    upsert_card(card)
    return card


# The Cards tab has one sub-tab per kind of media, like the Manage media tab. A card's kind follows what it plays.
CARD_KINDS = (
    ("audiobooks", "Audiobooks", (ACTION_LOCAL, ACTION_ABS)),
    ("music", "Music", (ACTION_MUSIC,)),
    ("games", "Games", (ACTION_GAME,)),
    ("video", "Video", (ACTION_VIDEO,)),
)
DEFAULT_CARD_KIND = "audiobooks"
EMPTY_CARD_NOTES = {
    "audiobooks": "No audiobook cards yet. A card can play preloaded audio or an Audiobookshelf book.",
    "music": "No music cards yet. A card can play an album or playlist that is on the player.",
    "games": "No game cards yet.",
    "video": "No video cards yet.",
}


def card_kind(action: str) -> str:
    """Which sub-tab a card belongs to."""
    for key, _label, actions in CARD_KINDS:
        if action in actions:
            return key
    return DEFAULT_CARD_KIND


def _escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def render_cards_card(config: AppConfig, csrf_input: str) -> str:
    cards = load_cards()
    books = {book.id: book.display_title for book in load_cached_books(config)}
    media_choices = list_media_choices()
    music = {entry.id: entry.title for entry in music_store.collections()}
    catalog = scan_catalog()
    scanned, _age, scanned_at = recent_scan_info()
    # A card that is already set up is not filled in by itself: saving the form would silently change what it plays.
    fill = "" if any(card.uid == scanned for card in cards) else scanned

    def describe(card: NfcCard) -> str:
        if card.action == ACTION_ABS:
            return f"Audiobookshelf: {books.get(card.target, card.target)}"
        if card.action in TV_CARD_ACTIONS:
            item = item_for_target(card.action, card.target)
            what = "Game" if card.action == ACTION_GAME else "Video"
            if item is None:
                return f"{what} on the TV: {card.target} (not on the player)"
            return f"{what} on the TV: {(item.system_name + ': ') if item.system_name else ''}{item.title}"
        if card.action == ACTION_MUSIC:
            kind = "Playlist" if card.target.startswith("playlist:") else "Album"
            return f"{kind}: {music[card.target]}" if card.target in music else f"{kind} on Navidrome (not on the player)"
        return f"Preloaded: {card.target}"

    def title_of(card: NfcCard) -> str:
        """What the picker list shows for a target the player no longer has: nothing is preselected for it."""
        return card.label or card.uid

    toggle_value = "0" if config.nfc_enabled else "1"
    toggle_class = " is-on" if config.nfc_enabled else ""
    toggle_label = "Disable NFC reader" if config.nfc_enabled else "Enable NFC reader"
    local_options = "".join(f'<option value="{_escape(c)}">{html.escape(c)}</option>' for c in media_choices)
    abs_options = "".join(
        f'<option value="{_escape(book_id)}">{html.escape(title)}</option>'
        for book_id, title in sorted(books.items(), key=lambda item: natural_key(item[1]))
    )
    game_options = "".join(
        f'<optgroup label="{_escape(SYSTEMS[key].name)}">'
        + "".join(
            f'<option value="{_escape(relative_target(item))}">{html.escape(item.title)}</option>' for item in items
        )
        + "</optgroup>"
        for key, items in catalog.games.items()
    )
    video_options = "".join(
        f'<option value="{_escape(relative_target(item))}">{html.escape(item.title)}</option>' for item in catalog.videos
    )
    music_options = "".join(f'<option value="{_escape(key)}">{html.escape(title)}</option>' for key, title in music.items())
    pickers = {
        ACTION_LOCAL: ("Preloaded audio", "local_target", local_options),
        ACTION_ABS: ("Audiobookshelf book", "abs_target", abs_options),
        ACTION_MUSIC: ("Album or playlist", "music_target", music_options),
        ACTION_GAME: ("Game on the TV", "game_target", game_options),
        ACTION_VIDEO: ("Video on the TV", "video_target", video_options),
    }
    plays_names = {
        ACTION_LOCAL: "Preloaded audio file or folder",
        ACTION_ABS: "Audiobookshelf book (downloaded)",
        ACTION_MUSIC: "Album or playlist",
        ACTION_GAME: "Game on the TV",
        ACTION_VIDEO: "Video on the TV",
    }

    def target_label(action: str) -> str:
        label, name, options = pickers[action]
        return (
            f'<label data-target-for="{action}">{label} '
            f'<select class="settings-select" name="{name}"><option value="">&mdash;</option>{options}</select></label>'
        )

    def plays_select(actions: tuple[str, ...], selected: str = "") -> str:
        return (
            '<label>Plays <select class="settings-select" name="action" data-action-select>'
            + "".join(
                f'<option value="{action}"{" selected" if action == selected else ""}>{plays_names[action]}</option>'
                for action in actions
            )
            + "</select></label>"
        )

    existing_options = "".join(
        f'<option value="{_escape(card.uid)}" data-label="{_escape(card.label)}" data-plays="{_escape(describe(card))}">'
        f"{html.escape(title_of(card))} &middot; {html.escape(card.uid)}</option>"
        for card in cards
    )

    def card_row(card: NfcCard) -> str:
        confirm = f"Remove the card {title_of(card)}? Tapping it will no longer play anything."
        return f"""
        <div class="card-item" data-card-row>
          <div class="settings-row">
            <div>
              <div class="setting-name">{html.escape(title_of(card))}</div>
              <div class="hint">{html.escape(card.uid)} &middot; {html.escape(describe(card))}</div>
            </div>
            <div class="row-actions">
              <button class="small-button secondary" type="button" data-reassign aria-expanded="false"
                data-uid="{_escape(card.uid)}" data-label="{_escape(card.label)}" data-action="{_escape(card.action)}"
                data-target="{_escape(card.target)}" aria-label="Reassign {_escape(title_of(card))} to something else">Reassign</button>
              <form method="post" action="/cards/delete" data-confirm="{_escape(confirm)}">
                {csrf_input}
                <input type="hidden" name="uid" value="{_escape(card.uid)}">
                <button class="small-button secondary" type="submit" aria-label="Remove {_escape(title_of(card))}">Remove</button>
              </form>
            </div>
          </div>
        </div>"""

    def add_form(kind: str, actions: tuple[str, ...]) -> str:
        if len(actions) > 1:
            plays = plays_select(actions, actions[0])
        else:
            plays = f'<input type="hidden" name="action" value="{actions[0]}">'
        return f"""
      <h3>Add a card or change what one plays</h3>
      <p class="hint">Tap the card on the reader to fill in its ID, or choose a card you already have: no tap is needed to change what an existing card plays.</p>
      <form class="card-form" method="post" action="/cards/save" data-card-form data-card-kind="{kind}">
        {csrf_input}
        <p class="hint" data-card-prefill-note aria-live="polite" hidden></p>
        <label>Card <select class="settings-select" data-card-existing>
          <option value="">New card: tap it on the reader, or type its ID</option>{existing_options}
        </select></label>
        <label>Card ID <input name="uid" value="{_escape(fill)}" placeholder="04A1B2C3" required data-scanned="{_escape(fill)}"></label>
        <label>Name <input name="label" placeholder="Bedtime story"></label>
        {plays}
        {"".join(target_label(action) for action in actions)}
        <button class="podcast-save-button" type="submit">Save card</button>
      </form>"""

    def section(kind: str, label: str, actions: tuple[str, ...]) -> str:
        mine = [card for card in cards if card.action in actions]
        rows = "".join(card_row(card) for card in mine) or f'<p class="hint">{html.escape(EMPTY_CARD_NOTES[kind])}</p>'
        return f"""
      <div data-card-kind-section="{kind}"{"" if kind == DEFAULT_CARD_KIND else " hidden"}>
        <div class="settings-list" data-card-list>{rows}</div>{add_form(kind, actions)}
      </div>"""

    picker = "".join(
        f'<button type="button" class="media-choice{" is-active" if key == DEFAULT_CARD_KIND else ""}" role="radio" '
        f'aria-checked="{"true" if key == DEFAULT_CARD_KIND else "false"}" data-card-kind-choice="{key}">'
        f"{label} ({sum(1 for card in cards if card.action in actions)})</button>"
        for key, label, actions in CARD_KINDS
    )
    reassign_form = f"""
      <form class="card-form reassign-form" method="post" action="/cards/save" data-reassign-form hidden>
        {csrf_input}
        <input type="hidden" name="uid" value="">
        <p class="hint" data-reassign-note aria-live="polite"></p>
        <label>Name <input name="label" placeholder="Bedtime story"></label>
        {plays_select(tuple(pickers))}
        {"".join(target_label(action) for action in pickers)}
        <div class="row-actions">
          <button class="podcast-save-button" type="submit">Reassign card</button>
          <button class="small-button secondary" type="button" data-reassign-cancel>Cancel</button>
        </div>
      </form>"""
    scanned_note = (
        f"Last card scanned: <strong>{html.escape(fill)}</strong>. It is filled in below."
        if fill
        else "Hold a card to the reader and its ID fills in below by itself."
    )
    return f"""
    <section class="card" aria-labelledby="cards-heading">
      <h2 id="cards-heading">NFC Cards</h2>
      <div class="settings-row">
        <div><div class="setting-name">NFC reader (PN532 on I2C)</div></div>
        <form class="toggle-form" method="post" action="/settings/nfc">
          {csrf_input}
          <input type="hidden" name="enabled" value="{toggle_value}">
          <button class="toggle-button{toggle_class}" type="submit" aria-pressed="{str(config.nfc_enabled).lower()}">
            <span class="sr-only">{toggle_label}</span>
          </button>
        </form>
      </div>
      <p class="hint">Tap a card to play its audio, or to start a game or video on the TV (see TV mode in the docs). Preloaded audio is read from <code>{html.escape(str(media_root()))}</code>; Audiobookshelf books are downloaded on first tap and then play from the player's storage.</p>
      <p class="hint" data-scanned-note data-scan-at="{scanned_at}" aria-live="polite">{scanned_note}</p>
      <div class="media-picker" role="radiogroup" aria-label="Kind of media a card plays">{picker}</div>
      {"".join(section(key, label, actions) for key, label, actions in CARD_KINDS)}
      {reassign_form}
    </section>
    """


CARDS_CSS = """
    .card-item { border-bottom: 1px solid #dfe6e3; }
    .card-item:last-child { border-bottom: 0; }
    .card-item > .settings-row { border-bottom: 0; }
    .card-item .row-actions { flex-wrap: nowrap; }
    .reassign-form { margin: 0; padding: 12px 14px 14px; background: #f4f8f7; border-top: 1px solid #dfe6e3; }
    .reassign-form[hidden], [data-card-kind-section][hidden], .card-form label[hidden] { display: none; }
    @media (max-width: 560px) {
      .card-item > .settings-row { grid-template-columns: 1fr; gap: 8px; }
      .card-item .row-actions { justify-content: flex-start; }
    }
"""

CARDS_JS = """
    (function() {
      var kindChoices = document.querySelectorAll("[data-card-kind-choice]");
      var kindSections = document.querySelectorAll("[data-card-kind-section]");
      var kindKey = "playbox-card-kind";
      var kindOfAction = {local: "audiobooks", abs: "audiobooks", music: "music", game: "games", video: "video"};
      var targetField = {local: "local_target", abs: "abs_target", music: "music_target", game: "game_target", video: "video_target"};
      var reassignForm = document.querySelector("[data-reassign-form]");
      if (!kindChoices.length) { return; }

      function closeReassign() {
        if (!reassignForm) { return; }
        reassignForm.hidden = true;
        document.querySelectorAll("[data-reassign]").forEach(function(button) { button.setAttribute("aria-expanded", "false"); });
      }
      function showCardKind(name, moveFocus) {
        var known = false;
        kindChoices.forEach(function(choice) { if (choice.getAttribute("data-card-kind-choice") === name) { known = true; } });
        if (!known) { name = "audiobooks"; }
        kindChoices.forEach(function(choice) {
          var active = choice.getAttribute("data-card-kind-choice") === name;
          choice.classList.toggle("is-active", active);
          choice.setAttribute("aria-checked", active ? "true" : "false");
          choice.setAttribute("tabindex", active ? "0" : "-1");
          if (active && moveFocus) { choice.focus(); }
        });
        kindSections.forEach(function(section) { section.hidden = section.getAttribute("data-card-kind-section") !== name; });
        closeReassign();
        try { window.localStorage.setItem(kindKey, name); } catch (error) {}
      }
      kindChoices.forEach(function(choice, index) {
        choice.addEventListener("click", function() { showCardKind(choice.getAttribute("data-card-kind-choice"), false); });
        choice.addEventListener("keydown", function(event) {
          var next = index;
          if (event.key === "ArrowRight" || event.key === "ArrowDown") { next = (index + 1) % kindChoices.length; }
          else if (event.key === "ArrowLeft" || event.key === "ArrowUp") { next = (index - 1 + kindChoices.length) % kindChoices.length; }
          else { return; }
          event.preventDefault();
          showCardKind(kindChoices[next].getAttribute("data-card-kind-choice"), true);
        });
      });

      // Show only the list that belongs to the chosen "Plays" value.
      function showTargetPicker(form) {
        var select = form.querySelector("[data-action-select]");
        var action = select ? select.value : "";
        form.querySelectorAll("[data-target-for]").forEach(function(label) {
          label.hidden = !!action && label.getAttribute("data-target-for") !== action;
        });
      }
      document.querySelectorAll("[data-card-form], [data-reassign-form]").forEach(function(form) {
        var select = form.querySelector("[data-action-select]");
        if (select) { select.addEventListener("change", function() { showTargetPicker(form); }); }
        showTargetPicker(form);
      });
      function clearTargets(form) {
        Object.keys(targetField).forEach(function(action) {
          var select = form.querySelector("[name=" + targetField[action] + "]");
          if (select) { select.value = ""; }
        });
      }
      // Choose `target` in the list for `action`; with addIfMissing, a target the list does not have is added.
      function chooseTarget(form, action, target, label, addIfMissing) {
        var select = form.querySelector("[name=" + targetField[action] + "]");
        if (!select) { return; }
        var found = false;
        for (var i = 0; i < select.options.length; i += 1) {
          if (select.options[i].value === target) { found = true; }
        }
        if (!found && addIfMissing) {
          var extra = document.createElement("option");
          extra.value = target;
          extra.textContent = label || target;
          select.appendChild(extra);
          found = true;
        }
        select.value = found ? target : "";
      }

      // Reassign: the one shared form moves into the card's row, filled in with what the card plays now.
      document.querySelectorAll("[data-reassign]").forEach(function(button) {
        button.addEventListener("click", function() {
          if (!reassignForm) { return; }
          var wasOpen = !reassignForm.hidden && button.getAttribute("aria-expanded") === "true";
          closeReassign();
          if (wasOpen) { return; }
          var row = button.closest("[data-card-row]");
          var action = button.getAttribute("data-action");
          var name = button.getAttribute("data-label") || button.getAttribute("data-uid");
          reassignForm.querySelector("[name=uid]").value = button.getAttribute("data-uid");
          reassignForm.querySelector("[name=label]").value = button.getAttribute("data-label") || "";
          reassignForm.querySelector("[data-action-select]").value = action;
          clearTargets(reassignForm);
          chooseTarget(reassignForm, action, button.getAttribute("data-target"), "", false);
          showTargetPicker(reassignForm);
          reassignForm.querySelector("[data-reassign-note]").textContent =
            "Choose what " + name + " plays from now on. The card does not need to be tapped.";
          row.appendChild(reassignForm);
          reassignForm.hidden = false;
          button.setAttribute("aria-expanded", "true");
          var picker = reassignForm.querySelector("[name=" + targetField[action] + "]");
          if (picker) { picker.focus(); }
        });
      });
      if (reassignForm) {
        reassignForm.querySelector("[data-reassign-cancel]").addEventListener("click", closeReassign);
      }

      // Pick a card you already have instead of tapping one: its ID and name fill in.
      document.querySelectorAll("[data-card-existing]").forEach(function(select) {
        select.addEventListener("change", function() {
          var form = select.closest("form");
          var uid = form.querySelector("[name=uid]");
          var label = form.querySelector("[name=label]");
          var note = form.querySelector("[data-card-prefill-note]");
          var option = select.options[select.selectedIndex];
          if (select.value) {
            uid.value = select.value;
            label.value = option.getAttribute("data-label") || "";
            note.textContent = "This card plays: " + option.getAttribute("data-plays") + ". Saving replaces that.";
            note.hidden = false;
          } else {
            uid.value = uid.getAttribute("data-scanned") || "";
            label.value = form.getAttribute("data-prefill-label") || "";
            note.hidden = !form.getAttribute("data-prefill-label");
          }
        });
      });

      // Make card on the Manage media tab: open the right sub-tab with the form filled in.
      function fillCardForm(action, target, label) {
        var kind = kindOfAction[action] || "audiobooks";
        showCardKind(kind, false);
        var section = document.querySelector('[data-card-kind-section="' + kind + '"]');
        var form = section && section.querySelector("[data-card-form]");
        if (!form) { return; }
        var actionSelect = form.querySelector("[data-action-select]");
        if (actionSelect) { actionSelect.value = action; showTargetPicker(form); }
        clearTargets(form);
        chooseTarget(form, action, target, label, true);
        form.querySelector("[data-card-existing]").value = "";
        var uid = form.querySelector("[name=uid]");
        uid.value = uid.getAttribute("data-scanned") || "";
        form.querySelector("[name=label]").value = label || "";
        form.setAttribute("data-prefill-label", label || "");
        var note = form.querySelector("[data-card-prefill-note]");
        note.textContent = "Filled in for " + (label || target) + ". " + (uid.value ? "Check the card ID, then save." : "Tap the card on the reader and its ID fills in by itself, or choose a card you already have, then save.");
        note.hidden = false;
        activateTab("cards", false);
        form.scrollIntoView({block: "start"});
        (uid.value ? form.querySelector("button[type=submit]") : uid).focus();
      }
      document.querySelectorAll("[data-make-card]").forEach(function(button) {
        button.addEventListener("click", function() {
          fillCardForm(button.getAttribute("data-card-action"), button.getAttribute("data-card-target"), button.getAttribute("data-card-label"));
        });
      });
      // A card tapped on the reader fills in the add forms of this tab, without reloading the page.
      var scanNote = document.querySelector("[data-scanned-note]");
      var shownScanAt = scanNote ? Number(scanNote.getAttribute("data-scan-at")) : 0;
      var scanRequest = null;
      function showScannedCard(scanned) {
        var alreadySetUp = false;
        document.querySelectorAll("[data-card-form]").forEach(function(form) {
          var select = form.querySelector("[data-card-existing]");
          var uid = form.querySelector("[name=uid]");
          var label = form.querySelector("[name=label]");
          var note = form.querySelector("[data-card-prefill-note]");
          var madeFor = form.getAttribute("data-prefill-label") || "";
          var nameCameFromCard = select.value !== "";
          var known = null;
          Array.prototype.forEach.call(select.options, function(option) { if (option.value === scanned) { known = option; } });
          alreadySetUp = Boolean(known);
          uid.value = scanned;
          uid.setAttribute("data-scanned", known ? "" : scanned);
          select.value = known ? scanned : "";
          if (nameCameFromCard || !label.value) { label.value = madeFor || (known ? known.getAttribute("data-label") || "" : ""); }
          if (known) {
            note.textContent = "This card plays: " + known.getAttribute("data-plays") + ". Saving replaces that.";
          } else if (madeFor) {
            note.textContent = "Filled in for " + madeFor + ". Check the card ID, then save.";
          } else {
            note.textContent = "New card. Choose what it plays, then save.";
          }
          note.hidden = false;
        });
        if (scanNote) {
          scanNote.textContent = "Last card scanned: " + scanned + (alreadySetUp ? ", which is already set up." : ". It is filled in below.");
        }
      }
      window.setInterval(function() {
        var panel = document.getElementById("panel-cards");
        if (!panel || panel.hidden || document.hidden || scanRequest) { return; }
        scanRequest = new XMLHttpRequest();
        scanRequest.open("GET", "/cards/last-scan?_=" + Date.now(), true);
        scanRequest.timeout = 8000;
        scanRequest.onloadend = function() {
          var request = scanRequest;
          scanRequest = null;
          if (request.status !== 200) { return; }
          try {
            var data = JSON.parse(request.responseText);
            if (data.uid && data.at !== shownScanAt) {
              shownScanAt = data.at;
              showScannedCard(data.uid);
            }
          } catch (error) {}
        };
        scanRequest.send();
      }, 1500);

      // The sub-tab last used, or the one a save just came from (the page comes back to #cards-<kind>).
      var wanted = "audiobooks";
      try { wanted = window.localStorage.getItem(kindKey) || "audiobooks"; } catch (error) {}
      var hashMatch = /^#cards-(audiobooks|music|games|video)$/.exec(window.location.hash || "");
      showCardKind(hashMatch ? hashMatch[1] : wanted, false);
      if (hashMatch) {
        window.setTimeout(function() {
          activateTab("cards", false);
          // Used once: left in the address, it would bring every later reload back to this tab.
          window.history.replaceState(null, "", window.location.pathname + window.location.search);
        }, 0);
      }
    })();
"""
