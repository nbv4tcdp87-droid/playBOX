from __future__ import annotations

import html

from .config import AppConfig
from .downloads import STATE_FAILED, DownloadManager
from .library_cache import load_cached_books
from .local_media import free_bytes, media_root
from .models import Book, natural_key
from .manage_media_ui import NO_MATCHES, render_list_tools, render_row_check, row_attributes
from .nfc_cards import ACTION_ABS
from .offline_library import DownloadedItem, LocalItem


def format_size(size: int) -> str:
    gigabytes = size / 1_000_000_000
    if gigabytes >= 1:
        return f"{gigabytes:.1f} GB"
    return f"{size / 1_000_000:.0f} MB"


def listed_books(config: AppConfig) -> list[Book]:
    """Audiobookshelf books the player knows about (podcasts cannot be stored)."""
    return [book for book in load_cached_books(config) if not book.id.startswith("podcast:")]


# While books are downloading the page reloads to show how far they are. Only when the person is looking at this list and
# has nothing typed, ticked, chosen or open: a reload would throw that away (on the Cards tab it undid a card form every
# few seconds for as long as a book took).
DOWNLOAD_REFRESH_SCRIPT = """<script>
(function () {
  var card = document.querySelector('[aria-labelledby="offline-heading"]');
  window.setInterval(function () {
    if (!card || card.offsetParent === null || document.hidden || window.playboxUploading) { return; }
    var active = document.activeElement;
    if (active && /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName)) { return; }
    var filled = Array.prototype.some.call(document.querySelectorAll("input[type=search], input[type=file]"), function (input) {
      return input.value !== "";
    });
    if (filled || card.querySelector("input[type=checkbox]:checked") || document.querySelector(".rename-form:not([hidden])")) { return; }
    window.location.reload();
  }, 4000);
})();
</script>"""


def render_offline_card(
    config: AppConfig,
    csrf_input: str,
    manager: DownloadManager,
    downloads: dict[str, DownloadedItem],
    local_items: list[LocalItem],
    free: int | None = None,
    sizes: dict[str, tuple[int, float]] | None = None,
) -> str:
    """The Audiobookshelf books card. `sizes` maps a downloaded book's id to (bytes on the player, when it was stored),
    for the page's sort and search."""
    sizes = sizes or {}
    books = listed_books(config)
    states = manager.states()
    shown = {book.id for book in books}
    rows = [(book.id, book.display_title, book.author) for book in books]
    # Stored books the server no longer lists still need a way to be removed.
    rows.extend((item.item_id, item.title, item.author) for item in downloads.values() if item.item_id not in shown)
    rows.sort(key=lambda row: natural_key(row[1]))

    def render_row(item_id: str, title: str, author: str) -> str:
        state = states.get(item_id)
        size, stored_at = sizes.get(item_id, (0, 0.0))
        if item_id in downloads:
            size_text = f" &middot; {format_size(size)}" if size else ""
            status = f'<span class="ok">On this player</span>{size_text}'
            if books and item_id not in shown:  # with no list from the server there is nothing to say either way
                status += ' &middot; <span class="bad">No longer on your server</span>'
            button = ("/offline/remove", "Remove", "secondary")
        elif state is not None and state.active:
            status = f"{html.escape(state.message or 'Downloading')}"
            button = None
        elif state is not None and state.state == STATE_FAILED:
            status = f'<span class="bad">Failed: {html.escape(state.message)}</span>'
            button = ("/offline/download", "Retry", "secondary")
        else:
            status = "Not on this player"
            button = ("/offline/download", "Download", "secondary")
        form = ""
        if button is not None:
            action, label, css = button
            form = f"""
          <form method="post" action="{action}">
            {csrf_input}
            <input type="hidden" name="item_id" value="{html.escape(item_id, quote=True)}">
            <button class="small-button {css}" type="submit" data-tv-heavy>{label}</button>
          </form>"""
        quoted = html.escape(title, quote=True)
        play = (
            f'<button class="small-button secondary" type="button" data-play-now data-tv-heavy data-play-kind="book" '
            f'data-play-target="{html.escape(item_id, quote=True)}" data-play-label="{quoted}" '
            f'aria-label="Play {quoted} on the player now">Play now</button>'
        )
        card = (
            f'<button class="small-button secondary" type="button" data-make-card data-card-action="{ACTION_ABS}" '
            f'data-card-target="{html.escape(item_id, quote=True)}" data-card-label="{quoted}" '
            f'aria-label="Make an NFC card for {quoted}">Make card</button>'
        )
        by = f" &middot; {html.escape(author)}" if author else ""
        check = render_row_check("books", item_id if item_id in downloads else "", title, field="item_id")
        return f"""
        <div class="settings-row media-row" {row_attributes(title + " " + author, size, stored_at)}>
          {check}
          <div>
            <div class="setting-name">{html.escape(title)}</div>
            <div class="hint">{status}{by}</div>
          </div>
          <div class="row-actions">{play}{card}{form}</div>
        </div>"""

    tools = ""
    if rows:
        tools = render_list_tools("books", "books", "/offline/remove-many", "", csrf_input)
        listing = f'<div class="settings-list" data-sort-list>{"".join(render_row(*row) for row in rows)}</div>'
    elif config.is_ready:
        listing = '<p class="hint">The player has not loaded your Audiobookshelf library yet. Leave it on your home Wi-Fi for a minute, then reload this page.</p>'
    else:
        listing = '<p class="hint">Log the player in to Audiobookshelf (the Audiobookshelf card above) to download books.</p>'

    free_text = format_size(free_bytes() if free is None else free)
    preloaded = (
        f"{len(local_items)} preloaded item{'s' if len(local_items) != 1 else ''} in <code>{html.escape(str(media_root()))}</code> "
        "play without Wi-Fi too."
        if local_items
        else f"Audio files copied into <code>{html.escape(str(media_root()))}</code> also play without Wi-Fi."
    )
    refresh = DOWNLOAD_REFRESH_SCRIPT if manager.active() else ""
    return f"""
    <section class="card" aria-labelledby="offline-heading">
      <h2 id="offline-heading">Offline listening</h2>
      <p class="hint">Books stored on the player work with no Wi-Fi, for example away from home on a battery. Downloaded books show up in the player's library even when it is offline, and where you stopped is kept on the player and sent to Audiobookshelf when it can be reached. {preloaded}</p>
      <p class="hint">Free space on the player: <strong>{free_text}</strong>. Downloads are refused while less than 1.5 GB is free. Download copies a book onto the player; Remove deletes that copy (the book stays on your Audiobookshelf server). Books are named on the server, so they cannot be renamed here.</p>
      {tools}
      <div data-list-scope="books">{listing}{NO_MATCHES if rows else ""}</div>
      {refresh}
    </section>
    """
