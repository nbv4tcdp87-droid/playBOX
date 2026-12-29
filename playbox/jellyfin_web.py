"""What the setup page's Jellyfin card asks for: signing in, listing videos, downloading them.

Every answer is JSON. The player asks the server on the page's behalf, so the sign-in never reaches the browser.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable

from . import jellyfin_store
from .config import load_config, save_config
from .jellyfin import FOLDER_TYPES, PAGE_SIZE, JellyfinClient, JellyfinError, clean_server_url, new_device_id, running_seconds, valid_item_id
from .jellyfin_downloads import VideoDownloads, default_client, place_on_player, shown_title, size_note
from .media_server import MediaServerError, MediaServerWeb, one, start_of_page

MAX_SEARCH_CHARS = 100


class JellyfinWeb(MediaServerWeb):
    def __init__(
        self,
        downloads: VideoDownloads,
        client_type: Callable[..., JellyfinClient] = JellyfinClient,
        client_loader: Callable[[], JellyfinClient] = default_client,
    ) -> None:
        super().__init__(downloads)
        self.client_type = client_type
        self.client_loader = client_loader

    # -- signing in ---------------------------------------------------------------------------------------------

    def sign_in(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        address = clean_server_url(one(fields, "server_url"))
        username = one(fields, "username")
        if not username:
            raise JellyfinError("Type your Jellyfin username.")
        client = self.client_type(address, device_id=load_config().jellyfin_device_id or new_device_id())
        # The password exactly as typed: it may start or end with a space, and a Jellyfin user may have none.
        signed_in = client.sign_in(username, fields.get("password", [""])[0])
        save_config(
            replace(
                load_config(),
                jellyfin_url=client.server_url,
                jellyfin_token=signed_in.token,
                jellyfin_user_id=signed_in.user_id,
                jellyfin_username=signed_in.username,
                jellyfin_device_id=client.device_id,
            )
        )
        return {}

    def sign_out(self, _fields: dict[str, list[str]]) -> dict[str, Any]:
        self.downloads.cancel_all()
        try:
            self.client_loader().sign_out()
        except MediaServerError as error:  # an unreachable server must not keep the player signed in
            print(f"Jellyfin was not told about the sign-out: {error}")
        save_config(replace(load_config(), jellyfin_token="", jellyfin_user_id="", jellyfin_username=""))
        return {}

    # -- the list -----------------------------------------------------------------------------------------------

    def items(self, query: dict[str, list[str]]) -> dict[str, Any]:
        client = self.client_loader()
        words, parent = one(query, "q")[:MAX_SEARCH_CHARS], one(query, "parent")
        start = start_of_page(query)
        if words:
            listing = client.search(words, start)
        elif parent:
            if not valid_item_id(parent):
                raise JellyfinError("That is not a folder on the server.")
            listing = client.browse(parent, start)
        else:
            listing = client.libraries()
        stored = jellyfin_store.on_player()
        return {
            "items": [_entry(item, stored, client.device_id, with_show=bool(words)) for item in listing.entries],
            "more": start + PAGE_SIZE < listing.total,
        }

    # -- downloads ----------------------------------------------------------------------------------------------

    def download(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        item_id = one(fields, "item_id")
        item = self.client_loader().item(item_id)
        if place_on_player(item, jellyfin_store.on_player()):
            raise JellyfinError(f"{shown_title(item)} is already on the player.")
        self.downloads.enqueue(item_id, shown_title(item))
        return self.status({})


def _entry(item: dict[str, Any], stored: dict[str, str], device_id: str, with_show: bool) -> dict[str, Any]:
    """One row of the list, as the page needs it."""
    title = str(item.get("Name") or "Untitled")
    if item.get("Type") in FOLDER_TYPES:
        return {"id": item["Id"], "open": True, "title": title, "note": str(item.get("ProductionYear") or "")}
    if item.get("Type") == "Episode":
        number = item.get("IndexNumber")
        title = shown_title(item) if with_show else f"{number}. {title}" if number is not None else title
    minutes = round(running_seconds(item) / 60)
    notes = [str(item.get("ProductionYear") or "") if item.get("Type") != "Episode" else "", f"{minutes} min" if minutes else "", size_note(item, device_id)]
    return {
        "id": item["Id"],
        "download": True,
        "title": title,
        "note": " \u00b7 ".join(note for note in notes if note),
        "stored": bool(place_on_player(item, stored)),
    }
