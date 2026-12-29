"""Talking to a Navidrome music server: signing in, listing its music, and getting a song in a form the player can play.

Navidrome speaks the Subsonic API. Every request carries the user name, a random "salt" and the MD5 sum of the password
followed by that salt (the "token"), which is what the player keeps instead of the password. An error comes back as an
ordinary answer (HTTP 200) that says "failed" inside, also where a song was asked for.

Checked against Navidrome 0.66.0 on 24 December 2026.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field, replace
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from .config import load_config
from .media_server import OPENER, MediaServerError, clean_server_url as clean_media_server_url

API_VERSION = "1.16.1"
CLIENT_NAME = "playBOX"
REQUEST_TIMEOUT_SECONDS = 15
STREAM_TIMEOUT_SECONDS = 60  # the first bytes of a conversion can take a while on a small server
PAGE_SIZE = 40
ALBUMS_PER_REQUEST = 500  # the most the server gives at once
MAX_ALBUMS = 5000
COVER_PIXELS = 400

ALBUM, PLAYLIST = "album", "playlist"
# What the player's GStreamer plays as it is.
PLAYABLE = {"mp3": ".mp3", "m4a": ".m4a", "aac": ".aac", "ogg": ".ogg", "oga": ".oga", "opus": ".opus", "flac": ".flac", "wav": ".wav"}
# A download that would take more room than this is converted: lossless music is about five times the size, and no better
# on the player's small speaker.
MAX_ORIGINAL_KBPS = 330
CONVERTED_KBPS = 192

_ID = r"[A-Za-z0-9_-]{1,64}"
_COLLECTION_ID = re.compile(rf"(?:{ALBUM}|{PLAYLIST}):{_ID}")
_WRONG_SIGN_IN, _NOT_ALLOWED, _NOT_FOUND = 40, 50, 70


class NavidromeError(MediaServerError):
    pass


class SignInRefused(NavidromeError):
    pass


class NotThere(NavidromeError):
    pass


class ServerUnreachable(NavidromeError):
    pass


@dataclass(frozen=True)
class SignIn:
    username: str
    salt: str
    token: str


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    artist: str = ""
    seconds: float = 0.0
    suffix: str = ""  # the original's file type
    kbps: int = 0
    size: int = 0
    album: str = ""
    album_id: str = ""

    @property
    def playable(self) -> bool:
        return self.suffix in PLAYABLE

    @property
    def keep_original(self) -> bool:
        return self.playable and self.size > 0 and self.kbps <= MAX_ORIGINAL_KBPS

    @property
    def download_size(self) -> int:
        """Bytes on the player: exact for an original, about right for a conversion."""
        return self.size if self.keep_original else int(self.seconds * CONVERTED_KBPS * 1000 / 8 * 1.02)


@dataclass(frozen=True)
class Collection:
    """An album or a playlist. `id` starts with which of the two it is, as in "album:abc"."""

    id: str
    title: str
    artist: str = ""
    artist_id: str = ""
    year: int = 0
    song_count: int = 0
    seconds: float = 0.0
    changed: str = ""  # when a playlist was last changed
    cover: str = ""
    songs: tuple[Song, ...] = field(default_factory=tuple)

    @property
    def is_playlist(self) -> bool:
        return self.id.startswith(f"{PLAYLIST}:")


@dataclass(frozen=True)
class Artist:
    id: str
    name: str
    album_count: int = 0


def clean_server_url(text: str) -> str:
    return clean_media_server_url(text, "/app", 4533)


def valid_id(text: object) -> bool:
    return isinstance(text, str) and re.fullmatch(_ID, text) is not None


def valid_collection_id(text: object) -> bool:
    return isinstance(text, str) and _COLLECTION_ID.fullmatch(text) is not None


def token_for(password: str, salt: str) -> str:
    return hashlib.md5((password + salt).encode("utf-8")).hexdigest()  # what the Subsonic API prescribes


class NavidromeClient:
    def __init__(self, server_url: str, username: str = "", salt: str = "", token: str = "") -> None:
        self.server_url = server_url.rstrip("/")
        self.username = username
        self.salt = salt
        self.token = token

    def _fields(self, values: dict[str, Any]) -> str:
        sign_in = {"u": self.username, "s": self.salt, "t": self.token, "v": API_VERSION, "c": CLIENT_NAME, "f": "json"}
        return urlencode({**sign_in, **values})

    def _open(self, method: str, values: dict[str, Any], timeout: float):
        """The server's answer, still open. The sign-in travels in the body, so it is not in the server's access log."""
        request = Request(f"{self.server_url}/rest/{method}.view", data=self._fields(values).encode("utf-8"), headers={"User-Agent": CLIENT_NAME})
        try:
            return OPENER.open(request, timeout=timeout)
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise NavidromeError("That address answers, but not like a Navidrome server.") from error
            if error.code == 429:
                raise NavidromeError("Navidrome is busy. Try again in a moment.") from error
            raise NavidromeError(f"Navidrome answered with an error ({error.code}).") from error
        except TimeoutError as error:
            raise ServerUnreachable("Navidrome took too long to answer.") from error
        except (URLError, OSError, HTTPException) as error:
            cause = getattr(error, "reason", None) or error
            raise ServerUnreachable(f"Could not reach Navidrome: {getattr(cause, 'strerror', None) or cause}") from error

    def call(self, method: str, **values: Any) -> dict[str, Any]:
        with self._open(method, values, REQUEST_TIMEOUT_SECONDS) as response:
            try:
                return _checked(response.read())
            except (OSError, HTTPException) as error:
                raise ServerUnreachable("The connection to Navidrome was lost.") from error

    # -- signing in ---------------------------------------------------------------------------------------------

    def sign_in(self, username: str, password: str) -> SignIn:
        """Check a name and password with the server. The password is not kept, nor sent as it is."""
        salt = secrets.token_hex(8)
        signed_in = SignIn(username, salt, token_for(password, salt))
        try:
            NavidromeClient(self.server_url, signed_in.username, signed_in.salt, signed_in.token).call("ping")
        except SignInRefused as error:
            raise NavidromeError("Navidrome did not accept that username and password.") from error
        return signed_in

    # -- what is on the server ------------------------------------------------------------------------------------

    def playlists(self) -> list[Collection]:
        return [_playlist(entry) for entry in _entries(self.call("getPlaylists"), "playlists", "playlist")]

    def artists(self) -> list[Artist]:
        groups = _entries(self.call("getArtists"), "artists", "index")
        found = [_artist(entry) for group in groups for entry in _entries({"group": group}, "group", "artist")]
        return [artist for artist in found if artist.album_count]

    def artist_albums(self, artist_id: str) -> list[Collection]:
        if not valid_id(artist_id):
            raise NotThere("That is not an artist on the server.")
        return [_album(entry) for entry in _entries(self.call("getArtist", id=artist_id), "artist", "album")]

    def albums(self, start: int = 0, count: int = PAGE_SIZE, newest: bool = False) -> list[Collection]:
        kind = "newest" if newest else "alphabeticalByName"
        return [_album(entry) for entry in _entries(self.call("getAlbumList2", type=kind, size=count, offset=start), "albumList2", "album")]

    def all_albums(self) -> list[Collection]:
        found: list[Collection] = []
        while len(found) < MAX_ALBUMS:
            page = self.albums(len(found), ALBUMS_PER_REQUEST)
            found += page
            if len(page) < ALBUMS_PER_REQUEST:
                break
        return found

    def search(self, words: str) -> tuple[list[Artist], list[Collection], list[Song]]:
        answer = self.call("search3", query=words, artistCount=10, albumCount=PAGE_SIZE, songCount=PAGE_SIZE)
        key = "searchResult3"
        return (
            [_artist(entry) for entry in _entries(answer, key, "artist")],
            [_album(entry) for entry in _entries(answer, key, "album")],
            [_song(entry) for entry in _entries(answer, key, "song")],
        )

    def collection(self, collection_id: str) -> Collection:
        """An album or playlist with its songs."""
        if not valid_collection_id(collection_id):
            raise NotThere("That is not an album or playlist on the server.")
        kind, item_id = collection_id.split(":", 1)
        if kind == PLAYLIST:
            answer = self.call("getPlaylist", id=item_id)
            found, songs = _playlist(_object(answer, "playlist")), _entries(answer, "playlist", "entry")
        else:
            answer = self.call("getAlbum", id=item_id)
            found, songs = _album(_object(answer, "album")), _entries(answer, "album", "song")
        return replace(found, id=collection_id, songs=tuple(_song(entry) for entry in songs))

    # -- getting a song -------------------------------------------------------------------------------------------

    def open_song(self, song: Song):
        """The song's file, in the form it is kept in on the player."""
        values = {"format": "raw"} if song.keep_original else {"format": "mp3", "maxBitRate": CONVERTED_KBPS}
        return self._open_file("stream", {"id": song.id, **values})

    def open_cover(self, cover: str):
        return self._open_file("getCoverArt", {"id": cover, "size": COVER_PIXELS})

    def _open_file(self, method: str, values: dict[str, Any]):
        response = self._open(method, values, STREAM_TIMEOUT_SECONDS)
        if response.headers.get_content_type() in ("application/json", "application/xml", "text/xml"):  # an error, not a file
            with response:
                _checked(response.read())
            raise NavidromeError("Navidrome sent something this player does not understand.")
        return response

    def song_url(self, song: Song) -> str:
        """An address that plays the song straight from the server. It holds the sign-in: never print or store it.

        The original whenever it plays, however big it is: only an original can be paused and wound back.
        """
        values = {"format": "raw"} if song.playable else {"format": "mp3", "maxBitRate": CONVERTED_KBPS}
        return f"{self.server_url}/rest/stream.view?{self._fields({'id': song.id, **values})}"

    def cover_url(self, cover: str) -> str:
        return f"{self.server_url}/rest/getCoverArt.view?{self._fields({'id': cover, 'size': COVER_PIXELS})}" if cover else ""


def default_client() -> NavidromeClient:
    config = load_config()
    if not config.navidrome_ready:
        raise NavidromeError("The player is not signed in to Navidrome.")
    return NavidromeClient(config.navidrome_url, config.navidrome_username, config.navidrome_salt, config.navidrome_token)


# ---- reading the answers ------------------------------------------------------------------------------------------------


def _checked(text: bytes) -> dict[str, Any]:
    try:
        answer = json.loads(text)
    except ValueError as error:
        raise NavidromeError("That address answers, but not like a Navidrome server.") from error
    answer = answer.get("subsonic-response") if isinstance(answer, dict) else None
    if not isinstance(answer, dict):
        raise NavidromeError("That address answers, but not like a Navidrome server.")
    if answer.get("status") == "ok":
        return answer
    problem = answer.get("error") if isinstance(answer.get("error"), dict) else {}
    code = problem.get("code")
    if code == _WRONG_SIGN_IN:
        raise SignInRefused("Navidrome no longer accepts this player's sign-in. Sign out, then sign in again.")
    if code == _NOT_ALLOWED:
        raise NavidromeError("Navidrome does not allow this user to do that.")
    if code == _NOT_FOUND:
        raise NotThere("Navidrome does not have that any more.")
    raise NavidromeError(f"Navidrome answered: {str(problem.get('message') or 'something went wrong')[:200]}")


def _object(answer: dict[str, Any], name: str) -> dict[str, Any]:
    found = answer.get(name)
    return found if isinstance(found, dict) else {}


def _entries(answer: dict[str, Any], name: str, inner: str) -> list[dict[str, Any]]:
    """The list `inner` inside `name`. An empty one is left out by the server. Only entries with a usable id are kept."""
    found = _object(answer, name).get(inner)
    if not isinstance(found, list):
        return []
    return [entry for entry in found if isinstance(entry, dict) and (inner == "index" or valid_id(entry.get("id")))]


def _text(entry: dict[str, Any], name: str) -> str:
    return str(entry.get(name) or "").strip()


def _whole(entry: dict[str, Any], name: str) -> int:
    try:
        return max(0, int(entry.get(name) or 0))
    except (TypeError, ValueError):
        return 0


def _artist(entry: dict[str, Any]) -> Artist:
    return Artist(entry["id"], _text(entry, "name") or "Unknown", _whole(entry, "albumCount"))


def _album(entry: dict[str, Any]) -> Collection:
    return Collection(
        id=f"{ALBUM}:{entry.get('id', '')}",
        title=_text(entry, "name") or "Untitled",
        artist=_text(entry, "artist"),
        artist_id=_text(entry, "artistId"),
        year=_whole(entry, "year"),
        song_count=_whole(entry, "songCount"),
        seconds=_whole(entry, "duration"),
        cover=_text(entry, "coverArt"),
    )


def _playlist(entry: dict[str, Any]) -> Collection:
    return Collection(
        id=f"{PLAYLIST}:{entry.get('id', '')}",
        title=_text(entry, "name") or "Untitled",
        song_count=_whole(entry, "songCount"),
        seconds=_whole(entry, "duration"),
        changed=_text(entry, "changed"),
        cover=_text(entry, "coverArt"),
    )


def _song(entry: dict[str, Any]) -> Song:
    return Song(
        id=entry["id"],
        title=_text(entry, "title") or "Untitled",
        artist=_text(entry, "artist"),
        seconds=_whole(entry, "duration"),
        suffix=_text(entry, "suffix").lower(),
        kbps=_whole(entry, "bitRate"),
        size=_whole(entry, "size"),
        album=_text(entry, "album"),
        album_id=_text(entry, "albumId"),
    )
