"""Downloads videos from Jellyfin into the videos folder, one at a time, in the background of the setup page.

A finished download is an ordinary video: the TV menu lists it, and the setup page can play, rename, remove or make a
card for it like one that was uploaded. While it is coming in it is a hidden file in the same folder, so nothing lists
or plays half a film.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

from . import jellyfin_store, tv_catalog
from .config import load_config
from .jellyfin import DownloadPlan, JellyfinClient, JellyfinError, plan_download
from .local_media import make_owned_directory
from .media_manage import clear_size_cache
from .media_server import DownloadQueue
from .mp4_finish import FragmentWatcher, finish_mp4
from .storage import finalize_storage_file
from .web_common import format_file_size

TEMP_PREFIX, TEMP_SUFFIX = ".jellyfin-", ".part"


def default_client() -> JellyfinClient:
    config = load_config()
    if not config.jellyfin_ready:
        raise JellyfinError("The player is not signed in to Jellyfin.")
    return JellyfinClient(config.jellyfin_url, config.jellyfin_token, config.jellyfin_user_id, config.jellyfin_device_id)


# ---- names ------------------------------------------------------------------------------------------------------------


def _plain(text: str) -> str:
    """Text as a file name on the player can have it: no accents, no marks that mean something in a path."""
    for old, new in (("\u2019", "'"), ("\u2018", "'"), ("\u2013", "-"), ("\u2014", "-"), ("\u2026", "..."), ("\u00df", "ss"), ("\u00e6", "ae"), ("\u00f8", "o")):
        text = text.replace(old, new)
    text = re.sub(r"\s*[(\[]([^)\]]*)[)\]]", r" - \1", text)  # the player's menu leaves out what is in brackets
    text = re.sub(r"\s*[:/\\|]\s*", " - ", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9 .&'+,!-]", "", text)
    return re.sub(r"\s+", " ", text).strip(" .-")


def stored_name(item: dict[str, Any], extension: str) -> str:
    """Where a video goes in the videos folder: "Title (1999).mp4", or "Show/S01E02 Title.mp4" for an episode."""
    title = _plain(str(item.get("Name") or "")) or f"Video {str(item.get('Id', ''))[:8]}"
    year, folder = item.get("ProductionYear"), ""
    if item.get("Type") == "Episode":
        folder = _plain(str(item.get("SeriesName") or ""))[:80].strip(" .-")
        season, number = item.get("ParentIndexNumber"), item.get("IndexNumber")
        if number is not None:
            title = f"S{int(season or 0):02d}E{int(number):02d} {title}"
    elif year:
        title = f"{title[:100]} ({int(year)})"
    name = tv_catalog.safe_upload_name(title + extension, frozenset({extension}))
    return f"{folder}/{name}" if folder else name


def shown_title(item: dict[str, Any]) -> str:
    title = str(item.get("Name") or "Untitled")
    if item.get("Type") == "Episode" and item.get("SeriesName"):
        season, number = item.get("ParentIndexNumber"), item.get("IndexNumber")
        episode = f" S{int(season or 0)} E{int(number)}" if number is not None else ""
        return f"{item['SeriesName']}{episode}: {title}"
    return title


def place_on_player(item: dict[str, Any], stored: dict[str, str]) -> str:
    """Where this video already is on the player, or "". A file with the same name that was uploaded counts too."""
    relative = stored.get(str(item.get("Id")), "")
    if relative:
        return relative
    root = tv_catalog.videos_root()
    taken = set(stored.values())
    names = (stored_name(item, extension) for extension in (".mp4", ".mkv", ".m4v"))
    return next((name for name in names if name not in taken and (root / name).is_file()), "")


# ---- downloading --------------------------------------------------------------------------------------------------------


class VideoDownloads(DownloadQueue):
    server_name = "Jellyfin"

    def __init__(self, client_loader: Callable[[], JellyfinClient] = default_client, **options: Any) -> None:
        super().__init__(client_loader, **options)

    def fetch(self, item_id: str) -> str:
        client = self.client_loader()
        item = client.item(item_id)
        plan = plan_download(item, client.device_id)
        root = tv_catalog.videos_root()
        relative = stored_name(item, plan.extension)
        target = root / relative
        if target.exists() or place_on_player(item, jellyfin_store.on_player()):
            raise JellyfinError("A video with that name is already on the player.")
        self.check_room(root, plan.size, plan.original)
        make_owned_directory(root)
        remove_stale_parts(root)
        part = root / f"{TEMP_PREFIX}{item_id}{TEMP_SUFFIX}"
        try:
            self._receive(client, plan, item_id, part)
            finalize_storage_file(part, 0o644)
            make_owned_directory(target.parent)
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
        jellyfin_store.remember(item_id, relative)
        clear_size_cache()
        return f"On this player: {relative}"

    def _receive(self, client: JellyfinClient, plan: DownloadPlan, item_id: str, part: Path) -> None:
        watcher = FragmentWatcher(part)

        def on_progress(received: int) -> None:
            self.check_not_full(part)
            share = received / plan.size if plan.original else watcher.seconds() / plan.seconds
            percent = min(99, int(share * 100))
            doing = "Downloading" if plan.original else "Converting and downloading"
            self.say(item_id, f"{doing}: {percent}% ({format_file_size(received)})", percent)

        self.say(item_id, "Waiting for Jellyfin")
        try:
            with client.open_download(plan) as response, part.open("wb") as output:
                self.copy(item_id, response, output, on_progress)
        except BaseException:
            client.stop_conversion(plan)
            raise
        if plan.original:
            return
        self.say(item_id, "Finishing the file", 99)
        try:
            got = finish_mp4(part)
        except Exception as error:  # whatever is wrong with the file, it is not one to keep
            print(f"Jellyfin video {item_id} could not be finished: {error!r}")
            raise JellyfinError("Jellyfin stopped converting before the end.") from error
        if got < plan.seconds * 0.97 - 15:  # the server ends the answer the same way when its converter fails part way
            raise JellyfinError(f"Jellyfin stopped converting after {got / 60:.0f} of {plan.seconds / 60:.0f} minutes.")


def remove_stale_parts(root: Path | None = None) -> None:
    """Delete half a film left by a restart or a power cut. Only called while nothing is coming in."""
    for path in (root or tv_catalog.videos_root()).glob(f"{TEMP_PREFIX}*{TEMP_SUFFIX}"):
        try:
            path.unlink()
        except OSError:
            pass


def size_note(item: dict[str, Any], device_id: str = "") -> str:
    """How much room a video takes, for the list."""
    try:
        plan = plan_download(item, device_id)
    except JellyfinError:
        return ""
    return format_file_size(plan.size) if plan.original else f"up to {format_file_size(plan.size)}, converted"

