"""The "Free up space automatically" card in the Audiobooks part of Manage media.

It shows the switch, how much space to keep free, what could be removed right now, and a Clean up now button.
`preview` is what `auto_clean.preview()` returns; this module only draws it.
"""
from __future__ import annotations

import html
from typing import Any

from .config import AppConfig
from .web_common import format_file_size

AUTO_CLEAN_GB_CHOICES = (2, 3, 5, 10)
SHOWN_TITLES = 5


def render_auto_clean_card(config: AppConfig, csrf_input: str, preview: dict[str, Any]) -> str:
    enabled = bool(config.auto_clean_enabled)
    minimum = int(config.auto_clean_min_free_gb)
    toggle_class = " is-on" if enabled else ""
    toggle_label = "Turn automatic clean-up off" if enabled else "Turn automatic clean-up on"
    options = "".join(
        f'<option value="{gigabytes}"{" selected" if gigabytes == minimum else ""}>{gigabytes} GB</option>'
        for gigabytes in AUTO_CLEAN_GB_CHOICES
    )
    candidates = list(preview.get("candidates", []))
    protected = list(preview.get("protected", []))
    free = int(preview.get("free_bytes", 0))

    if candidates:
        names = ", ".join(html.escape(str(item.get("title", ""))) for item in candidates[:SHOWN_TITLES])
        more = f" and {len(candidates) - SHOWN_TITLES} more" if len(candidates) > SHOWN_TITLES else ""
        count = len(candidates)
        status = (
            f"Right now {count} finished book{'s' if count != 1 else ''} "
            f"({format_file_size(int(preview.get('total_bytes', 0)))}) could be removed: {names}{more}."
        )
    else:
        status = "No finished downloads to remove right now."
    kept = ""
    if protected:
        count = len(protected)
        kept = (
            f' {count} finished book{"s are" if count != 1 else " is"} kept because an NFC card plays '
            f'{"them" if count != 1 else "it"} or {"they are" if count != 1 else "it is"} playing now.'
        )
    clean_button = (
        f"""
      <form method="post" action="/offline/clean-now" data-confirm="Remove the {len(candidates)} finished book{'s' if len(candidates) != 1 else ''} listed from the player now? They stay on your Audiobookshelf server.">
        {csrf_input}
        <button class="small-button secondary" type="submit" data-tv-heavy{"" if candidates else " disabled"}>Clean up now</button>
      </form>"""
    )
    return f"""
    <section class="card" aria-labelledby="auto-clean-heading">
      <h2 id="auto-clean-heading">Free up space automatically</h2>
      <div class="settings-row">
        <div>
          <div class="setting-name">Remove finished books when space runs low</div>
          <div class="hint">{"On" if enabled else "Off"}</div>
        </div>
        <form class="toggle-form" method="post" action="/settings/auto-clean">
          {csrf_input}
          <input type="hidden" name="enabled" value="{"0" if enabled else "1"}">
          <button class="toggle-button{toggle_class}" type="submit" aria-pressed="{str(enabled).lower()}">
            <span class="sr-only">{toggle_label}</span>
          </button>
        </form>
      </div>
      <form class="select-form" method="post" action="/settings/auto-clean">
        {csrf_input}
        <label for="auto-clean-min-free">Keep at least this much free</label>
        <select id="auto-clean-min-free" class="settings-select" name="min_free_gb">{options}</select>
        <button class="small-button secondary" type="submit">Save</button>
      </form>
      <p class="hint">When free space falls below that, or when a download or upload needs room, the player removes the downloaded copy of books you have listened to all the way through, oldest first. The books stay on your Audiobookshelf server. Books that an NFC card plays are kept (a card would need Wi-Fi to play a book that was removed), and so is the book that is playing.</p>
      <p class="hint">Free space now: <strong>{format_file_size(free)}</strong>. {status}{kept}</p>
      <div class="row-actions">{clean_button}</div>
    </section>
    """
