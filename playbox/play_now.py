"""The setup page's "Play now" button: check what it asked for, then hand it to the display service.

A parent can start any stored item on the player right away, as a preview, from the setup page: preloaded audio, an
Audiobookshelf book, an album or playlist, a game or a video. The page runs as root in a process of its own and the player's screen, sound and
TV belong to the display service, so this only checks the request and leaves it in a small file (see
`player_control.queue_play_now`). The display service then starts the item the way a tap of an NFC card for it would,
with the same checks (quiet hours, the games and video switches, a TV on the HDMI port), so the two cannot drift apart.

Everything arrives from a web form, so nothing here is believed: the kind must be one of the five, an audio item,
album or playlist must be one the player lists, a game or video must be a stored file, and a book id must look like an id. The display service
checks again before it acts.
"""
from __future__ import annotations

from datetime import datetime

from . import music_store, tv_catalog
from .config import AppConfig, load_config
from .media_manage import listed_local_paths
from .player_control import PLAY_NOW_KINDS, queue_play_now, valid_book_id
from .schedule import format_moment, quiet_status

# Plain words for a parent. The page shows them as they are (after escaping), so no jargon and no markup.
UNKNOWN_KIND = "That kind of item can't be played from here."
NO_BOOK_CHOSEN = "Choose a book to play."
BAD_BOOK = "That book can't be played from here."
NOT_ON_PLAYER = {
    "audio": "That audio isn't on the player any more. Reload the page and try again.",
    "music": "That music isn't on the player any more. Reload the page and try again.",
    "game": "That game isn't on the player any more. Reload the page and try again.",
    "video": "That video isn't on the player any more. Reload the page and try again.",
}
TURNED_OFF = {
    "game": "Games are turned off. Turn on Games on the TV in Manage media to play one.",
    "video": "Video is turned off. Turn on Video on the TV in Manage media to play one.",
}
QUIET_UNTIL = "Quiet hours are on until {moment}."
QUIET_ALL_DAY = "Quiet hours are on, so nothing can play right now."
NOT_SENT = "The player could not be reached. Try again in a moment."
SENT = {
    "audio": "Sent to the player. It will start in a moment.",
    "book": "Sent to the player. If the book is not stored on the player yet, it is downloaded first, which can take a few minutes.",
    "music": "Sent to the player. It will start in a moment.",
    "game": "Sent to the player. A TV must be connected to its HDMI port.",
    "video": "Sent to the player. A TV must be connected to its HDMI port.",
}


def request_play(kind: str, target: str) -> dict:
    """Ask the player to start an item now. Returns {"ok": bool, "message": str}; the message is for the person who pressed.

    `kind` is "audio" (`target` is the item's place in the media folder, exactly as the Manage media tab lists it and as a
    card stores it), "book" (an Audiobookshelf library item id), "music" ("album:<id>" or "playlist:<id>"), "game" (a path below the games folder, such as
    "nes/mario.nes") or "video" (a path below the videos folder). "ok" only means the request was left for the player:
    whether the item then plays is up to the player, which shows its own reason on its screen when it cannot (no TV, a
    missing file, a book that has to be downloaded first and no network).
    """
    refusal = refusal_for(kind, target, load_config())
    if refusal:
        return {"ok": False, "message": refusal}
    try:
        queue_play_now(kind, target)
    except (OSError, ValueError):
        return {"ok": False, "message": NOT_SENT}
    return {"ok": True, "message": SENT[kind]}


def refusal_for(kind: object, target: object, config: AppConfig, now: datetime | None = None) -> str:
    """Why the request cannot be sent, in words for the page, or "" when it can."""
    if not isinstance(kind, str) or kind not in PLAY_NOW_KINDS:
        return UNKNOWN_KIND
    if kind in TURNED_OFF and not tv_kind_enabled(kind, config):
        return TURNED_OFF[kind]
    problem = problem_with_target(kind, target)
    if problem:
        return problem
    return quiet_hours_message(config, now)


def tv_kind_enabled(kind: str, config: AppConfig) -> bool:
    return config.games_enabled if kind == "game" else config.video_enabled


def problem_with_target(kind: str, target: object) -> str:
    if not isinstance(target, str):
        return BAD_BOOK if kind == "book" else NOT_ON_PLAYER[kind]
    if kind == "book":
        if not target.strip():
            return NO_BOOK_CHOSEN
        return "" if valid_book_id(target) else BAD_BOOK
    if kind == "audio":
        # Only what the player itself lists, by exactly the string it lists it under: a path the form made up, or one
        # that climbs out of the media folder, is never in that list.
        return "" if target in listed_local_paths() else NOT_ON_PLAYER[kind]
    if kind == "music":
        return "" if music_store.load(target) is not None else NOT_ON_PLAYER[kind]
    return "" if tv_catalog.item_for_target(kind, target) is not None else NOT_ON_PLAYER[kind]


def quiet_hours_message(config: AppConfig, now: datetime | None = None) -> str:
    """The reason playback is refused right now, or "" outside quiet hours. The player refuses too; this tells the parent first."""
    moment = now or datetime.now()
    status = quiet_status(config.quiet_hours, moment)
    if not status.blocked:
        return ""
    if status.until is None:
        return QUIET_ALL_DAY
    return QUIET_UNTIL.format(moment=format_moment(status.until, moment))
