"""The setup page's "Manage media" tab: pick Audiobooks, Music, Games or Video, and see only that kind of media.

Each item can be renamed, removed or downloaded (what "download" means depends on the kind, and the page says so):
  audiobooks  Audiobookshelf books: download to the player for offline listening, or remove that copy. Books are
              named on the Audiobookshelf server, so they have no rename here. Preloaded audio: rename, remove,
              download to your computer.
  music       albums and playlists: download from Navidrome to the player, or remove that copy.
  games, video  rename, remove, download to your computer.

The choice of kind is made in the browser (the other kinds are hidden, not reloaded), and is remembered.
"""
from __future__ import annotations

import html
from pathlib import Path

from . import music_store, tv_catalog
from .config import AppConfig
from .jellyfin_ui import render_jellyfin_card
from .local_media import AUDIO_EXTENSIONS
from .media_manage import (
    MAX_AUDIO_UPLOAD_BYTES,
    LocalAudioEntry,
    StorageUsage,
    cards_using,
    is_arcade_path,
)
from .navidrome_ui import render_navidrome_card
from .nfc_cards import ACTION_ABS, ACTION_GAME, ACTION_LOCAL, ACTION_MUSIC, ACTION_VIDEO, NfcCard
from .web_common import format_file_size, format_limit, render_csrf_input

MEDIA_TYPES = (("audiobooks", "Audiobooks"), ("music", "Music"), ("games", "Games"), ("video", "Video"), ("podcasts", "Podcasts"))
DEFAULT_MEDIA_TYPE = "audiobooks"
MEDIA_CSS = """
    .media-picker {
      display: flex;
      gap: 4px;
      padding: 4px;
      border: 1px solid #cfd9d6;
      border-radius: 8px;
      background: #f8faf9;
    }
    .media-choice {
      width: auto;
      flex: 1 1 0;
      min-height: 44px;
      margin: 0;
      padding: 8px 6px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: #586467;
      font-size: 0.92rem;
      font-weight: 750;
      cursor: pointer;
    }
    .media-choice:hover { background: #e9efed; color: #1f292b; }
    .media-choice.is-active { background: #234f50; color: #fff; box-shadow: 0 2px 7px rgba(26, 58, 59, 0.2); }

    .media-row { grid-template-columns: auto minmax(0, 1fr); gap: 8px 14px; }
    .media-row > .row-actions { grid-column: 2; justify-content: flex-start; }
    .row-check { display: flex; align-items: center; width: 22px; }
    .row-check input { width: 20px; min-height: 20px; margin: 0; accent-color: #2e7d79; }
    .list-tools {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 8px 10px;
      align-items: center;
      margin: 10px 0 0;
    }
    .list-tools input[type=search], .list-tools select { margin-top: 0; min-height: 40px; }
    .list-tools .select-all { margin: 0; display: flex; gap: 8px; align-items: center; font-weight: 700; font-size: 0.9rem; }
    .list-tools .select-all input { width: 18px; min-height: 18px; margin: 0; }
    .list-tools form { margin: 0; justify-self: end; }
    .list-tools form button { margin: 0; }
    .list-tools form button:disabled { cursor: default; opacity: 0.5; }
    .no-matches { margin: 8px 0 0; }
    .storage-bar {
      display: flex;
      height: 16px;
      margin: 10px 0 8px;
      overflow: hidden;
      border-radius: 8px;
      background: #e3e9e7;
    }
    .storage-bar span { display: block; height: 100%; }
    .seg-audio { background: #2e7d79; }
    .seg-music { background: #a96bb0; }
    .seg-games { background: #e8ad55; }
    .seg-video { background: #6a8fd8; }
    .seg-other { background: #9aa6a4; }
    .storage-legend { display: flex; flex-wrap: wrap; gap: 4px 16px; margin: 0; padding: 0; list-style: none; font-size: 0.88rem; color: #3b4749; }
    .storage-legend li { display: flex; align-items: center; gap: 6px; }
    .storage-legend .dot { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
    .media-status { margin: 0; }
    .media-status[hidden] { display: none; }
    .upload-folder { margin-top: 12px; }
    .upload-folder input { margin-top: 6px; }
    .media-section { margin-top: 14px; display: grid; gap: 14px; }
    .media-section[hidden] { display: none; }
    .media-row > div:first-child { min-width: 0; overflow-wrap: anywhere; }
    .row-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; align-items: center; }
    .row-actions form { margin: 0; }
    .row-actions button, .row-actions .button-link { margin: 0; }
    .button-link {
      display: inline-flex;
      align-items: center;
      box-sizing: border-box;
      min-height: 36px;
      padding: 8px 12px;
      border-radius: 8px;
      background: #e8eeec;
      color: #20242a;
      font-weight: 800;
      text-decoration: none;
      white-space: nowrap;
    }
    .button-link:hover { background: #dce6e2; }
    .rename-form {
      grid-column: 1 / -1;
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      gap: 8px;
      align-items: center;
    }
    .rename-form[hidden] { display: none; }
    .rename-form input { margin-top: 0; }
    .rename-form button { margin: 0; }
    .rename-form .hint { margin: 0; white-space: nowrap; }
    .used-by { color: #7a5b00; }
    .section-note { margin: 0 0 4px; }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
    }
    @media (max-width: 680px) {
      .media-row { gap: 8px 10px; }
      .list-tools { grid-template-columns: 1fr; }
      .list-tools form { justify-self: stretch; }
      .list-tools form button { width: 100%; }
      .row-actions { justify-content: flex-start; gap: 6px; }
      .row-actions .small-button, .row-actions .button-link { padding: 8px 9px; font-size: 0.88rem; }
      .rename-form { grid-template-columns: 1fr 1fr; }
      .rename-form input { grid-column: 1 / -1; }
      .rename-form .hint { grid-column: 1 / -1; white-space: normal; }
    }
"""

MEDIA_JS = r"""
    var mediaChoices = document.querySelectorAll("[data-media-choice]");
    var mediaSections = document.querySelectorAll("[data-media-section]");
    var mediaStorageKey = "playbox-media-type";
    function showMediaType(name, moveFocus) {
      var known = false;
      mediaChoices.forEach(function(choice) {
        if (choice.getAttribute("data-media-choice") === name) { known = true; }
      });
      if (!known) { name = "audiobooks"; }
      mediaChoices.forEach(function(choice) {
        var active = choice.getAttribute("data-media-choice") === name;
        choice.classList.toggle("is-active", active);
        choice.setAttribute("aria-checked", active ? "true" : "false");
        choice.setAttribute("tabindex", active ? "0" : "-1");
        if (active && moveFocus) { choice.focus(); }
      });
      mediaSections.forEach(function(section) {
        section.hidden = section.getAttribute("data-media-section") !== name;
      });
      try { window.localStorage.setItem(mediaStorageKey, name); } catch (error) {}
    }
    mediaChoices.forEach(function(choice, index) {
      choice.addEventListener("click", function() {
        showMediaType(choice.getAttribute("data-media-choice"), false);
      });
      choice.addEventListener("keydown", function(event) {
        var next = index;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") { next = (index + 1) % mediaChoices.length; }
        else if (event.key === "ArrowLeft" || event.key === "ArrowUp") { next = (index - 1 + mediaChoices.length) % mediaChoices.length; }
        else { return; }
        event.preventDefault();
        showMediaType(mediaChoices[next].getAttribute("data-media-choice"), true);
      });
    });
    if (mediaChoices.length) {
      var savedMedia = "audiobooks";
      try { savedMedia = window.localStorage.getItem(mediaStorageKey) || "audiobooks"; } catch (error) {}
      showMediaType(savedMedia, false);
    }
    document.querySelectorAll("[data-rename-toggle]").forEach(function(button) {
      button.addEventListener("click", function() {
        var form = document.getElementById(button.getAttribute("data-rename-toggle"));
        if (!form) { return; }
        form.hidden = !form.hidden;
        button.setAttribute("aria-expanded", form.hidden ? "false" : "true");
        if (!form.hidden) {
          var field = form.querySelector("input[name=new_name]");
          if (field) { field.focus(); field.select(); }
        }
      });
    });
    document.querySelectorAll("form[data-confirm]").forEach(function(form) {
      form.addEventListener("submit", function(event) {
        if (window.playboxUploading) {
          // Submitting reloads the page, and the reload would cancel the upload that is running in it.
          window.alert("An upload is still running. Removing something now would reload this page and cancel it. Wait until the upload has finished.");
          event.preventDefault();
          return;
        }
        if (!window.confirm(form.getAttribute("data-confirm"))) { event.preventDefault(); }
      });
    });

    function showMediaStatus(text, bad) {
      var box = document.querySelector("[data-media-status]");
      if (!box) { return; }
      box.textContent = text;
      box.className = "message media-status" + (bad ? " error" : "");
      box.hidden = !text;
      if (text) { window.clearTimeout(showMediaStatus.timer); showMediaStatus.timer = window.setTimeout(function() { box.hidden = true; }, 9000); }
    }
    function postFields(path, fields, done) {
      var request = new XMLHttpRequest();
      fields.csrf_token = csrfToken;
      request.open("POST", path, true);
      request.setRequestHeader("Content-Type", "application/x-www-form-urlencoded");
      request.onreadystatechange = function() {
        if (request.readyState !== 4) { return; }
        var data = null;
        try { data = JSON.parse(request.responseText); } catch (error) {}
        done(request.status, data);
      };
      request.send(encodeForm(fields));
    }
    document.querySelectorAll("[data-play-now]").forEach(function(button) {
      button.addEventListener("click", function() {
        var label = button.getAttribute("data-play-label") || "it";
        button.disabled = true;
        showMediaStatus("Sending " + label + " to the player...", false);
        postFields("/media/play", {kind: button.getAttribute("data-play-kind"), target: button.getAttribute("data-play-target")}, function(status, data) {
          button.disabled = false;
          showMediaStatus((data && data.message) || "The player did not answer.", !(data && data.ok));
        });
      });
    });
    // The Make card buttons and the Cards tab's own script are in nfc_setup.CARDS_JS.
    document.querySelectorAll("[data-list-tools]").forEach(function(tools) {
      var name = tools.getAttribute("data-list-tools");
      var scope = document.querySelector('[data-list-scope="' + name + '"]');
      if (!scope) { return; }
      var search = tools.querySelector("[data-list-search]");
      var sort = tools.querySelector("[data-list-sort]");
      var all = tools.querySelector("[data-select-all]");
      var bulk = tools.querySelector("[data-bulk-remove]");
      var none = scope.querySelector("[data-no-matches]");
      var sortKey = "playbox-sort-" + name;
      function rows() { return Array.prototype.slice.call(scope.querySelectorAll("[data-row]")); }
      function checks(row) { return row.querySelector("[data-row-check]"); }
      function compare(kind) {
        return function(a, b) {
          var byName = a.getAttribute("data-name").localeCompare(b.getAttribute("data-name"), undefined, {numeric: true});
          if (kind === "size") { return (Number(b.getAttribute("data-size")) - Number(a.getAttribute("data-size"))) || byName; }
          if (kind === "new") { return (Number(b.getAttribute("data-time")) - Number(a.getAttribute("data-time"))) || byName; }
          return byName;
        };
      }
      function refreshCount() {
        var selected = rows().filter(function(row) { return !row.hidden && checks(row) && checks(row).checked; }).length;
        var boxes = rows().filter(function(row) { return !row.hidden && checks(row); });
        if (bulk) {
          bulk.disabled = selected === 0;
          bulk.textContent = "Remove selected" + (selected ? " (" + selected + ")" : "");
        }
        if (all) { all.checked = boxes.length > 0 && selected === boxes.length; all.disabled = boxes.length === 0; }
      }
      function apply() {
        var words = search ? search.value.toLowerCase().split(/\s+/).filter(Boolean) : [];
        var shown = 0;
        rows().forEach(function(row) {
          var text = row.getAttribute("data-name");
          var match = words.every(function(word) { return text.indexOf(word) !== -1; });
          row.hidden = !match;
          if (match) { shown += 1; } else if (checks(row)) { checks(row).checked = false; }
        });
        scope.querySelectorAll("[data-sort-list]").forEach(function(list) {
          var items = Array.prototype.slice.call(list.children).filter(function(child) { return child.hasAttribute("data-row"); });
          items.sort(compare(sort ? sort.value : "name"));
          items.forEach(function(item) { list.appendChild(item); });
        });
        if (none) { none.hidden = shown > 0 || rows().length === 0; }
        refreshCount();
      }
      if (sort) {
        try { var savedSort = window.localStorage.getItem(sortKey); if (savedSort) { sort.value = savedSort; } } catch (error) {}
        sort.addEventListener("change", function() {
          try { window.localStorage.setItem(sortKey, sort.value); } catch (error) {}
          apply();
        });
      }
      if (search) { search.addEventListener("input", apply); }
      if (all) {
        all.addEventListener("change", function() {
          rows().forEach(function(row) { if (!row.hidden && checks(row)) { checks(row).checked = all.checked; } });
          refreshCount();
        });
      }
      scope.addEventListener("change", function(event) {
        if (event.target && event.target.hasAttribute && event.target.hasAttribute("data-row-check")) { refreshCount(); }
      });
      if (bulk && bulk.form) {
        bulk.form.addEventListener("submit", function(event) {
          var count = rows().filter(function(row) { return !row.hidden && checks(row) && checks(row).checked; }).length;
          if (!count || !window.confirm("Remove " + count + " selected item" + (count === 1 ? "" : "s") + " from the player? This cannot be undone.")) {
            event.preventDefault();
          }
        });
      }
      apply();
    });
"""


def render_media_picker() -> str:
    choices = "".join(
        f'<button type="button" class="media-choice{" is-active" if key == DEFAULT_MEDIA_TYPE else ""}" role="radio" '
        f'aria-checked="{"true" if key == DEFAULT_MEDIA_TYPE else "false"}" data-media-choice="{key}">{label}</button>'
        for key, label in MEDIA_TYPES
    )
    return f'<div class="media-picker" role="radiogroup" aria-label="Kind of media to manage">{choices}</div>'


def _url_quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="/")


def row_attributes(search_text: str, size: int = 0, modified: float = 0.0) -> str:
    """The data the page's search and sort read from a row (all lower case for searching)."""
    return (
        f'data-row data-name="{html.escape(search_text.casefold(), quote=True)}" '
        f'data-size="{max(0, int(size))}" data-time="{max(0, int(modified))}"'
    )


def render_row_check(scope: str, value: str, label: str, field: str = "path") -> str:
    """The tick box that selects a row for "Remove selected" (tied to the section's own form, not to the row)."""
    if not value:
        return '<span class="row-check"></span>'
    return (
        f'<span class="row-check"><input type="checkbox" name="{field}" value="{html.escape(value, quote=True)}" '
        f'form="bulk-{scope}" data-row-check aria-label="Select {html.escape(label, quote=True)}"></span>'
    )


def render_list_tools(scope: str, noun: str, bulk_action: str, bulk_kind: str, csrf_input: str) -> str:
    """Search, sort, "select all shown" and "Remove selected" for the list(s) inside `data-list-scope="<scope>"`."""
    kind_field = f'<input type="hidden" name="kind" value="{bulk_kind}">' if bulk_kind else ""
    return f"""
      <div class="list-tools" data-list-tools="{scope}">
        <div>
          <label class="sr-only" for="search-{scope}">Search {html.escape(noun)}</label>
          <input id="search-{scope}" type="search" placeholder="Search {html.escape(noun)}" autocomplete="off" data-list-search>
        </div>
        <div>
          <label class="sr-only" for="sort-{scope}">Sort {html.escape(noun)} by</label>
          <select id="sort-{scope}" class="settings-select" data-list-sort>
            <option value="name">Name, A to Z</option>
            <option value="size">Largest first</option>
            <option value="new">Newest first</option>
          </select>
        </div>
        <label class="select-all"><input type="checkbox" data-select-all> Select all shown</label>
        <form id="bulk-{scope}" method="post" action="{bulk_action}">
          {csrf_input}
          {kind_field}
          <button class="small-button secondary" type="submit" disabled data-bulk-remove>Remove selected</button>
        </form>
      </div>"""


NO_MATCHES = '<p class="hint no-matches" data-no-matches hidden>Nothing matches your search.</p>'


def render_row_actions(
    csrf_input: str,
    kind: str,
    path: str,
    title: str,
    rename_id: str | None,
    download: bool = True,
    confirm: str = "",
    remove_action: str = "/media/remove",
    play: tuple[str, str] | None = None,
    card: tuple[str, str, str] | None = None,
) -> str:
    """Play now, Make card, Rename, Download and Remove for one row, plus the hidden rename form Rename opens.

    `play` is (kind, target) for the player's "Play now"; `card` is (action, target, label) for "Make card".
    """
    quoted_title = html.escape(title, quote=True)
    parts = []
    if play is not None:
        parts.append(
            f'<button class="small-button secondary" type="button" data-play-now data-tv-heavy data-play-kind="{html.escape(play[0], quote=True)}" '
            f'data-play-target="{html.escape(play[1], quote=True)}" data-play-label="{quoted_title}" '
            f'aria-label="Play {quoted_title} on the player now">Play now</button>'
        )
    if card is not None:
        parts.append(
            f'<button class="small-button secondary" type="button" data-make-card data-card-action="{html.escape(card[0], quote=True)}" '
            f'data-card-target="{html.escape(card[1], quote=True)}" data-card-label="{html.escape(card[2], quote=True)}" '
            f'aria-label="Make an NFC card for {quoted_title}">Make card</button>'
        )
    if rename_id:
        parts.append(
            f'<button class="small-button secondary" type="button" data-rename-toggle="{rename_id}" '
            f'aria-expanded="false" aria-label="Rename {quoted_title}">Rename</button>'
        )
    if download:
        href = f"/media/download?kind={kind}&amp;path={html.escape(_url_quote(path), quote=True)}"
        parts.append(
            f'<a class="button-link" href="{href}" download data-tv-heavy aria-label="Download {quoted_title} to your computer">Download</a>'
        )
    parts.append(
        f"""<form method="post" action="{remove_action}" data-confirm="{html.escape(confirm, quote=True)}">
            {csrf_input}
            <input type="hidden" name="kind" value="{kind}">
            <input type="hidden" name="path" value="{html.escape(path, quote=True)}">
            <button class="small-button secondary" type="submit" aria-label="Remove {quoted_title}">Remove</button>
          </form>"""
    )
    return f'<div class="row-actions">{"".join(parts)}</div>'


def render_rename_form(csrf_input: str, kind: str, path: str, rename_id: str, current: str, keep: str) -> str:
    note = f'<span class="hint">{html.escape(keep)} is kept</span>' if keep else '<span class="hint"></span>'
    return f"""
        <form class="rename-form" id="{rename_id}" method="post" action="/media/rename" hidden>
          {csrf_input}
          <input type="hidden" name="kind" value="{kind}">
          <input type="hidden" name="path" value="{html.escape(path, quote=True)}">
          <label class="sr-only" for="{rename_id}-name">New name</label>
          <input id="{rename_id}-name" name="new_name" value="{html.escape(current, quote=True)}" maxlength="120" required autocomplete="off">
          {note}
          <button class="small-button" type="submit">Save name</button>
        </form>"""


def used_by_note(labels: tuple[str, ...]) -> str:
    if not labels:
        return ""
    names = ", ".join(html.escape(label) for label in labels[:3])
    more = f" and {len(labels) - 3} more" if len(labels) > 3 else ""
    return f' &middot; <span class="used-by">Used by NFC card: {names}{more}</span>'


def confirm_remove_text(title: str, labels: tuple[str, ...], extra: str = "") -> str:
    text = f"Remove {title} from the player? {extra}".strip()
    if labels:
        text += f" The NFC card {labels[0]} plays it, and it will stop working."
    return text


def render_tv_manage_row(
    item: tv_catalog.TvItem,
    kind: str,
    root: Path,
    shown_below: Path,
    csrf_input: str,
    cards: list[NfcCard],
    index: int,
) -> str:
    path = Path(item.path)
    try:
        relative = path.relative_to(root).as_posix()
        shown = path.relative_to(shown_below).as_posix()
    except ValueError:
        relative, shown = path.name, path.name
    size = modified = 0
    try:
        info = path.stat()
        size, modified = info.st_size, info.st_mtime
        size_text = f" &middot; {format_file_size(size)}"
    except OSError:
        size_text = ""
    action = ACTION_GAME if kind == "game" else ACTION_VIDEO
    labels = cards_using(action, relative, cards)
    rename_ok = not (kind == "game" and is_arcade_path(relative))
    rename_id = f"rename-{kind}-{index}" if rename_ok else None
    actions = render_row_actions(
        csrf_input,
        kind,
        relative,
        item.title,
        rename_id,
        confirm=confirm_remove_text(item.title, labels),
        play=(kind, relative),
        card=(action, relative, item.title),
    )
    form = render_rename_form(csrf_input, kind, relative, rename_id, path.stem, path.suffix) if rename_id else ""
    arcade_note = (
        ' &middot; <span class="hint">Arcade games are found by file name, so they cannot be renamed.</span>'
        if not rename_ok
        else ""
    )
    scope = "games" if kind == "game" else "video"
    return f"""
        <div class="settings-row media-row tv-row" {row_attributes(item.title + " " + shown, size, modified)}>
          {render_row_check(scope, relative, item.title)}
          <div>
            <div class="setting-name">{html.escape(item.title)}</div>
            <div class="hint">{html.escape(shown)}{size_text}{used_by_note(labels)}{arcade_note}</div>
          </div>
          {actions}{form}
        </div>"""


def render_tv_switch(csrf_input: str, kind: str, name: str, enabled: bool) -> str:
    """One on/off switch row (kind is "games" or "video"), drawn like the NFC reader's."""
    toggle_class = " is-on" if enabled else ""
    label = f"Turn {name} off" if enabled else f"Turn {name} on"
    state = "On" if enabled else "Off: cannot be started from the player's menu or an NFC card"
    return f"""
      <div class="settings-row">
        <div><div class="setting-name">{html.escape(name)}</div><div class="hint">{html.escape(state)}</div></div>
        <form class="toggle-form" method="post" action="/settings/tv">
          {csrf_input}
          <input type="hidden" name="kind" value="{kind}">
          <input type="hidden" name="enabled" value="{"0" if enabled else "1"}">
          <button class="toggle-button{toggle_class}" type="submit" aria-pressed="{str(enabled).lower()}">
            <span class="sr-only">{html.escape(label)}</span>
          </button>
        </form>
      </div>"""


def _upload_box(kind: str, destination_html: str, accepted_html: str, game_free: int, video_free: int, audio_free: int = 0) -> str:
    reserve = tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD
    return f"""
      <div class="tv-upload card-form" data-tv-heavy data-tv-upload data-max-game="{tv_catalog.max_upload_bytes("game")}" data-max-video="{tv_catalog.max_upload_bytes("video")}" data-max-audio="{MAX_AUDIO_UPLOAD_BYTES}" data-spare-game="{max(0, game_free - reserve)}" data-spare-video="{max(0, video_free - reserve)}" data-spare-audio="{max(0, audio_free - reserve)}">
        {destination_html}
        <label for="tv-files-{kind}">Files (you can choose several)</label>
        <input id="tv-files-{kind}" type="file" multiple data-tv-files>
        <button type="button" data-tv-start>Upload</button>
        <div data-tv-progress aria-live="polite"></div>
        <p class="hint" data-tv-done hidden>Some files were not added. Reload this page to see the updated list.</p>
      </div>
      <p class="hint"><strong>What the player accepts</strong><br>{accepted_html}</p>"""


def render_games_section(
    csrf_token: str,
    games: dict[str, list[tv_catalog.TvItem]],
    config: AppConfig,
    cards: list[NfcCard],
) -> str:
    csrf_input = render_csrf_input(csrf_token)
    games_root = tv_catalog.games_root()
    game_free = tv_catalog.free_bytes(games_root)
    reserve = tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD
    sections = []
    options = []
    accepted = []
    counter = 0
    for key, system in tv_catalog.SYSTEMS.items():
        folder = games_root / system.folder
        rows = []
        for item in games.get(key, []):
            rows.append(render_tv_manage_row(item, "game", games_root, folder, csrf_input, cards, counter))
            counter += 1
        name = html.escape(system.name)
        listing = (
            f'<div class="settings-list" data-sort-list>{"".join(rows)}</div>'
            if rows
            else f'<p class="hint">No {name} games on the player yet.</p>'
        )
        sections.append(f'<h3 class="tv-heading">{name} games</h3>{listing}')
        options.append(f'<option value="game:{key}">{name}</option>')
        if key != "arcade":
            accepted.append(f"{name}: {html.escape(' '.join(sorted(system.extensions)))}")
    destination = f"""<label for="tv-destination-game">Add to</label>
        <select id="tv-destination-game" class="settings-select" data-tv-destination>
          {"".join(options)}
        </select>"""
    accepted_html = (
        "<br>".join(accepted)
        + "<br>Arcade: a ROM set as a <code>.zip</code> named for the machine, such as <code>pacman.zip</code> or "
        "<code>galaga.zip</code>. It must be the set version the arcade emulator (FinalBurn Neo) expects."
        f"<br>Games can be up to {format_limit(tv_catalog.max_upload_bytes('game'))}."
    )
    has_games = any(games.get(key) for key in tv_catalog.SYSTEMS)
    tools = render_list_tools("games", "games", "/media/remove-many", "game", csrf_input) if has_games else ""
    return f"""
    <section class="card" aria-labelledby="games-heading">
      <h2 id="games-heading">Games</h2>
      {render_tv_switch(csrf_input, "games", "Games on the TV", config.games_enabled)}
      <p class="hint">Games stored on the player can be played on a TV plugged into its HDMI port. A file with the same name as one already stored replaces it.</p>
      <p class="hint">Free space on the player: <strong>{format_file_size(game_free)}</strong>. An upload is refused if it would leave less than {format_limit(reserve)} free.</p>
      {_upload_box("game", destination, accepted_html, game_free, game_free)}
      {tools}
      <div data-list-scope="games">{"".join(sections)}{NO_MATCHES}</div>
    </section>
    """


def render_video_section(
    csrf_token: str,
    videos: list[tv_catalog.TvItem],
    config: AppConfig,
    cards: list[NfcCard],
) -> str:
    csrf_input = render_csrf_input(csrf_token)
    videos_root = tv_catalog.videos_root()
    video_free = tv_catalog.free_bytes(videos_root)
    reserve = tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD
    rows = [
        render_tv_manage_row(item, "video", videos_root, videos_root, csrf_input, cards, index)
        for index, item in enumerate(videos)
    ]
    listing = (
        f'<div class="settings-list" data-sort-list>{"".join(rows)}</div>'
        if rows
        else '<p class="hint">No videos on the player yet.</p>'
    )
    destination = '<input type="hidden" value="video:" data-tv-destination>'
    accepted_html = (
        f"Video: {html.escape(' '.join(sorted(tv_catalog.VIDEO_EXTENSIONS)))}"
        f"<br>Videos can be up to {format_limit(tv_catalog.max_upload_bytes('video'))}. "
        "Small H.264 files (480p to 720p) play best on this player."
    )
    tools = render_list_tools("video", "videos", "/media/remove-many", "video", csrf_input) if videos else ""
    return f"""
    <section class="card" aria-labelledby="video-heading">
      <h2 id="video-heading">Video</h2>
      {render_tv_switch(csrf_input, "video", "Video on the TV", config.video_enabled)}
      <p class="hint">Videos stored on the player can be played on a TV plugged into its HDMI port. A file with the same name as one already stored replaces it.</p>
      <p class="hint">Free space on the player: <strong>{format_file_size(video_free)}</strong>. An upload is refused if it would leave less than {format_limit(reserve)} free.</p>
      {_upload_box("video", destination, accepted_html, video_free, video_free)}
      {tools}
      <div data-list-scope="video"><h3 class="tv-heading">Videos</h3>{listing}{NO_MATCHES}</div>
    </section>
    """


def render_local_audio_card(csrf_token: str, entries: list[LocalAudioEntry], media_folder: str) -> str:
    csrf_input = render_csrf_input(csrf_token)
    rows = []
    for index, entry in enumerate(entries):
        kind = "audio"
        rename_id = f"rename-audio-{index}"
        count = f"{entry.files} file{'s' if entry.files != 1 else ''}" if entry.is_folder else "1 file"
        detail = f"{'Folder' if entry.is_folder else 'File'} &middot; {count} &middot; {format_file_size(entry.size)}"
        extra = "Everything in that folder goes." if entry.is_folder else ""
        actions = render_row_actions(
            csrf_input,
            kind,
            entry.relative,
            entry.title,
            rename_id,
            confirm=confirm_remove_text(entry.title, entry.cards, extra),
            play=("audio", entry.relative),
            card=(ACTION_LOCAL, entry.relative, entry.title),
        )
        keep = "" if entry.is_folder else Path(entry.relative).suffix
        current = Path(entry.relative).name if entry.is_folder else Path(entry.relative).stem
        form = render_rename_form(csrf_input, kind, entry.relative, rename_id, current, keep)
        shown = html.escape(entry.relative) if "/" in entry.relative else ""
        where = f" &middot; {shown}" if shown else ""
        rows.append(
            f"""
        <div class="settings-row media-row" {row_attributes(entry.title + " " + entry.relative, entry.size, entry.modified)}>
          {render_row_check("audio", entry.relative, entry.title)}
          <div>
            <div class="setting-name">{html.escape(entry.title)}</div>
            <div class="hint">{detail}{where}{used_by_note(entry.cards)}</div>
          </div>
          {actions}{form}
        </div>"""
        )
    listing = (
        f'<div class="settings-list" data-sort-list>{"".join(rows)}</div>'
        if rows
        else f'<p class="hint">No preloaded audio yet. Add some with the form above, or copy audio files or folders of audio into <code>{html.escape(media_folder)}</code> on the player.</p>'
    )
    tools = render_list_tools("audio", "preloaded audio", "/media/remove-many", "audio", csrf_input) if rows else ""
    return f"""
    <section class="card" aria-labelledby="preloaded-heading">
      <h2 id="preloaded-heading">Preloaded audio</h2>
      <p class="hint">Audio files and folders of audio in <code>{html.escape(media_folder)}</code>. They play without Wi-Fi and can be given to an NFC card. Renaming keeps the cards that play it and where you stopped. Download gives you the file, or a zip for a folder.</p>
      {tools}
      <div data-list-scope="audio">{listing}{NO_MATCHES}</div>
    </section>
    """


def render_music_card(csrf_token: str, collections: list[music_store.StoredCollection], cards: list[NfcCard]) -> str:
    csrf_input = render_csrf_input(csrf_token)
    rows = []
    for entry in collections:
        size = music_store.size_of(entry)
        labels = cards_using(ACTION_MUSIC, entry.id, cards)
        kind = "Playlist" if entry.id.startswith("playlist:") else "Album"
        count = f"{len(entry.songs)} song{'' if len(entry.songs) == 1 else 's'}"
        detail = " &middot; ".join(html.escape(part) for part in (kind, entry.artist, count, format_file_size(size)) if part)
        actions = render_row_actions(
            csrf_input,
            "music",
            entry.id,
            entry.title,
            rename_id=None,
            download=False,
            confirm=confirm_remove_text(entry.title, labels, "It stays on your Navidrome server."),
            play=("music", entry.id),
            card=(ACTION_MUSIC, entry.id, entry.title),
        )
        rows.append(
            f"""
        <div class="settings-row media-row" {row_attributes(entry.title + " " + entry.artist, size, entry.added)}>
          {render_row_check("music", entry.id, entry.title)}
          <div>
            <div class="setting-name">{html.escape(entry.title)}</div>
            <div class="hint">{detail}{used_by_note(labels)}</div>
          </div>
          {actions}
        </div>"""
        )
    listing = f'<div class="settings-list" data-sort-list>{"".join(rows)}</div>' if rows else '<p class="hint">No music on the player yet. Download an album or playlist above.</p>'
    tools = render_list_tools("music", "music", "/media/remove-many", "music", csrf_input) if rows else ""
    return f"""
    <section class="card" aria-labelledby="music-heading">
      <h2 id="music-heading">Music on the player</h2>
      <p class="hint">These albums and playlists play without Wi-Fi: from the player's Music menu (hold the Select knob), or with an NFC card.</p>
      {tools}
      <div data-list-scope="music">{listing}{NO_MATCHES}</div>
    </section>
    """


def render_audio_upload_card(folders: list[str], free: int) -> str:
    """Add audio to the player from this page: into a folder (one book made of several files) or one file at a time."""
    reserve = tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD
    options = "".join(f'<option value="{html.escape(name, quote=True)}"></option>' for name in folders)
    destination = f"""
        <label for="audio-folder">Folder (leave empty to add each file as a book of its own)</label>
        <input id="audio-folder" class="upload-folder-input" type="text" list="audio-folders" maxlength="120" autocomplete="off" placeholder="For example: Bedtime Stories" data-tv-folder>
        <datalist id="audio-folders">{options}</datalist>"""
    accepted_html = (
        f"Audio: {html.escape(' '.join(sorted(AUDIO_EXTENSIONS)))}"
        f"<br>One file can be up to {format_limit(MAX_AUDIO_UPLOAD_BYTES)}. The files of one audiobook belong in one folder: "
        "the player treats a folder as a single book and plays its files in name order, so name them 01, 02, 03 ..."
    )
    return f"""
    <section class="card" aria-labelledby="audio-upload-heading">
      <h2 id="audio-upload-heading">Add audio</h2>
      <p class="hint">Send audio files from this phone or computer to the player's media folder. They play without Wi-Fi.</p>
      <p class="hint">Free space on the player: <strong>{format_file_size(free)}</strong>. An upload is refused if it would leave less than {format_limit(reserve)} free.</p>
      {_upload_box("audio", destination, accepted_html, free, free, free)}
    </section>
    """


def render_storage_card(usage: StorageUsage) -> str:
    """A bar of what fills the player's storage: audio, music, games, video, everything else (the system), and what is free."""
    if usage.total <= 0:
        return ""
    parts = (
        ("seg-audio", "Audiobooks and audio", usage.audio),
        ("seg-music", "Music", usage.music),
        ("seg-games", "Games", usage.games),
        ("seg-video", "Video", usage.videos),
        ("seg-other", "System and other", usage.other),
    )
    segments = []
    legend = []
    for css, label, size in parts:
        if size <= 0:
            continue
        percent = max(0.6, min(100.0, size * 100.0 / usage.total))
        segments.append(f'<span class="{css}" style="width: {percent:.2f}%"></span>')
        legend.append(f'<li><span class="dot {css}"></span>{html.escape(label)} {format_file_size(size)}</li>')
    used = usage.total - usage.free
    summary = (
        f"{format_file_size(used)} used of {format_file_size(usage.total)}; {format_file_size(usage.free)} free. "
        + "; ".join(f"{label} {format_file_size(size)}" for _css, label, size in parts if size > 0)
    )
    return f"""
    <section class="card" aria-labelledby="storage-heading">
      <h2 id="storage-heading">Storage</h2>
      <div class="storage-bar" role="img" aria-label="{html.escape(summary, quote=True)}">{"".join(segments)}</div>
      <ul class="storage-legend">{"".join(legend)}<li>{format_file_size(usage.free)} free of {format_file_size(usage.total)}</li></ul>
    </section>
    """


def render_abs_login_card(csrf_input: str, server_url: str) -> str:
    return f"""
      <section class="card" aria-labelledby="audiobookshelf-heading">
        <h2 id="audiobookshelf-heading">Audiobookshelf</h2>
        <p class="hint">The password is sent only to your Audiobookshelf server. This player stores the returned user token.</p>
        <form method="post" action="/login">
          {csrf_input}
          <label for="server_url">Audiobookshelf server URL</label>
          <input id="server_url" name="server_url" value="{server_url}" placeholder="https://books.example.com" required>

          <label for="username">Username</label>
          <input id="username" name="username" autocomplete="username" required>

          <label for="password">Password</label>
          <input id="password" name="password" type="password" autocomplete="current-password" required>

          <button type="submit">Log In Player</button>
        </form>
      </section>"""


def render_manage_media(
    csrf_token: str,
    config: AppConfig,
    server_url: str,
    offline_card: str,
    local_entries: list[LocalAudioEntry],
    listening_settings_card: str,
    podcasts_card: str,
    games: dict[str, list[tv_catalog.TvItem]],
    videos: list[tv_catalog.TvItem],
    cards: list[NfcCard],
    media_folder: str,
    usage: StorageUsage | None = None,
    audio_folders: list[str] | None = None,
    audio_free: int = 0,
) -> str:
    """The whole tab. `server_url` is already HTML-escaped; the cards passed in as strings are rendered elsewhere."""
    csrf_input = render_csrf_input(csrf_token)
    storage = render_storage_card(usage) if usage is not None else ""
    return f"""
    {storage}
    <p class="message media-status" data-media-status role="status" hidden></p>
    {render_media_picker()}
    <div class="media-section" data-media-section="audiobooks">
      {render_abs_login_card(csrf_input, server_url)}
      {render_audio_upload_card(audio_folders or [], audio_free)}
      {offline_card}
      {render_local_audio_card(csrf_token, local_entries, media_folder)}
      {listening_settings_card}
    </div>
    <div class="media-section" data-media-section="music" hidden>
      {render_navidrome_card(csrf_token, config)}
      {render_music_card(csrf_token, music_store.collections(), cards)}
    </div>
    <div class="media-section" data-media-section="games" hidden>
      {render_games_section(csrf_token, games, config, cards)}
    </div>
    <div class="media-section" data-media-section="video" hidden>
      {render_jellyfin_card(csrf_token, config)}
      {render_video_section(csrf_token, videos, config, cards)}
    </div>
    <div class="media-section" data-media-section="podcasts" hidden>
      {podcasts_card}
    </div>
    """
