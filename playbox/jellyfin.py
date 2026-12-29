"""Talking to a Jellyfin server: signing in, listing its videos, and getting one in a form this player can play.

The player's hardware decodes 8-bit H.264 up to 1920x1080 at 30 pictures a second, and nothing else smoothly. Jellyfin's
"Download" only hands out the original file, so a video that does not fit is asked for as a stream, which the server
converts while it sends it (`plan_download`). A video that already fits is copied as it is: quicker, and no loss.

Checked against Jellyfin 12.4.0 on 24 December 2026.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request

from . import __version__
from .media_server import OPENER, MediaServerError, clean_server_url as clean_media_server_url

REQUEST_TIMEOUT_SECONDS = 15
# The first bytes of a conversion can take a while on a small server.
STREAM_TIMEOUT_SECONDS = 60
PAGE_SIZE = 40
TICKS_PER_SECOND = 10_000_000

MAX_WIDTH, MAX_HEIGHT = 1920, 1080
MAX_FRAME_RATE = 30
MAX_LEVEL = 42
# Asked for less than the original has, Jellyfin also shrinks the picture: to 1280x720 at 6 Mbit/s, not at 6.1.
MAX_VIDEO_BITS_PER_SECOND = 6_100_000
MIN_VIDEO_BITS_PER_SECOND = 1_500_000
# H.264 needs about twice the bits of these for the same picture, and hardly more than any other.
LEAN_CODECS = frozenset({"hevc", "h265", "av1", "vp9"})
AUDIO_BITS_PER_SECOND = 160_000
# An original that would play but is far bigger than its conversion is converted anyway: the player's card is small.
MAX_ORIGINAL_BITS_PER_SECOND = 10_000_000
ORIGINAL_CONTAINERS = {"mkv": ".mkv", "matroska": ".mkv", "mp4": ".mp4", "m4v": ".mp4", "mov": ".mp4"}
ORIGINAL_SOUND = frozenset({"aac", "mp3", "ac3", "eac3"})
ORIGINAL_PROFILES = frozenset({"", "baseline", "constrained baseline", "main", "high"})

FOLDER_TYPES = frozenset({"CollectionFolder", "UserView", "Folder", "Series", "Season", "BoxSet"})
VIDEO_TYPES = frozenset({"Movie", "Episode", "Video", "MusicVideo"})
_ITEM_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")


class JellyfinError(MediaServerError):
    pass


class SignInExpired(JellyfinError):
    pass


@dataclass(frozen=True)
class SignIn:
    token: str
    user_id: str
    username: str


@dataclass(frozen=True)
class DownloadPlan:
    original: bool  # copied as it is, or converted by the server
    path: str
    query: dict[str, Any]
    extension: str
    seconds: float  # how long the video is
    size: int  # bytes: exact for an original, about the most for a conversion
    session: str = ""


@dataclass(frozen=True)
class Listing:
    entries: list[dict[str, Any]] = field(default_factory=list)
    total: int = 0


def clean_server_url(text: str) -> str:
    return clean_media_server_url(text, "/web", 8096)


def valid_item_id(item_id: str) -> bool:
    return bool(_ITEM_ID.match(item_id))


def new_device_id() -> str:
    return f"playbox-{uuid.uuid4().hex}"


class JellyfinClient:
    def __init__(self, server_url: str, token: str = "", user_id: str = "", device_id: str = "") -> None:
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.user_id = user_id
        self.device_id = device_id or "playbox"

    def _headers(self) -> dict[str, str]:
        parts = {"Client": "playBOX", "Device": "playBOX", "DeviceId": self.device_id, "Version": __version__}
        if self.token:
            parts["Token"] = self.token
        return {
            "Authorization": "MediaBrowser " + ", ".join(f'{key}="{quote(value)}"' for key, value in parts.items()),
            "Content-Type": "application/json",
            "Accept": "*/*",
        }

    def open(self, path: str, query: dict[str, Any] | None = None, method: str = "GET", body: Any = None, timeout: float = REQUEST_TIMEOUT_SECONDS):
        """The server's answer, still open. The caller closes it."""
        url = self.server_url + path + (f"?{urlencode(query)}" if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        try:
            return OPENER.open(Request(url, data=data, method=method, headers=self._headers()), timeout=timeout)
        except HTTPError as error:
            error.close()
            if error.code == 401:
                raise SignInExpired("Jellyfin no longer accepts this player's sign-in. Sign out, then connect it again.") from error
            if error.code == 403:
                raise JellyfinError("Jellyfin does not allow this user to do that. Check the user in Jellyfin's Dashboard.") from error
            if error.code == 404:
                raise JellyfinError("Jellyfin does not have that any more.") from error
            raise JellyfinError(f"Jellyfin answered with an error ({error.code}).") from error
        except TimeoutError as error:
            raise JellyfinError("Jellyfin took too long to answer.") from error
        except (URLError, OSError, HTTPException) as error:
            cause = getattr(error, "reason", None) or error
            raise JellyfinError(f"Could not reach Jellyfin: {getattr(cause, 'strerror', None) or cause}") from error

    def call(self, path: str, query: dict[str, Any] | None = None, method: str = "GET", body: Any = None) -> Any:
        with self.open(path, query, method, body) as response:
            try:
                text = response.read()
                return json.loads(text) if text else None
            except (OSError, HTTPException) as error:
                raise JellyfinError("The connection to Jellyfin was lost.") from error
            except ValueError as error:
                raise JellyfinError("That address answers, but not like a Jellyfin server.") from error

    # -- signing in ---------------------------------------------------------------------------------------------

    def sign_in(self, username: str, password: str) -> SignIn:
        """Exchange a name and password for a token. The password goes to the server and is not kept."""
        try:
            result = self.call("/Users/AuthenticateByName", method="POST", body={"Username": username, "Pw": password})
        except SignInExpired as error:
            raise JellyfinError("Jellyfin did not accept that username and password.") from error
        user = result.get("User") or {} if isinstance(result, dict) else {}
        if not user.get("Id") or not result.get("AccessToken"):
            raise JellyfinError("That address answers, but not like a Jellyfin server.")
        return SignIn(str(result["AccessToken"]), str(user["Id"]), str(user.get("Name") or username))

    def sign_out(self) -> None:
        self.open("/Sessions/Logout", method="POST").close()

    # -- what is on the server ------------------------------------------------------------------------------------

    def libraries(self) -> Listing:
        return self._listing(self.call("/UserViews", {"userId": self.user_id}))

    def browse(self, parent_id: str, start: int = 0) -> Listing:
        """What is in a library, folder, show or season, a page at a time."""
        return self._items(parentId=parent_id, startIndex=start, sortBy="IsFolder,ParentIndexNumber,IndexNumber,SortName")

    def search(self, words: str, start: int = 0) -> Listing:
        return self._items(searchTerm=words, recursive="true", startIndex=start, includeItemTypes="Movie,Series,Episode,Video")

    def _items(self, **query: Any) -> Listing:
        common = {"userId": self.user_id, "limit": PAGE_SIZE, "fields": "MediaSources", "enableImages": "false"}
        return self._listing(self.call("/Items", {**common, **query}))

    def item(self, item_id: str) -> dict[str, Any]:
        if not valid_item_id(item_id):
            raise JellyfinError("That is not a video on the server.")
        found = self.call(f"/Items/{item_id}", {"userId": self.user_id})
        if not isinstance(found, dict) or found.get("Type") not in VIDEO_TYPES:
            raise JellyfinError("That is not a video on the server.")
        return found

    @staticmethod
    def _listing(answer: Any) -> Listing:
        if not isinstance(answer, dict) or not isinstance(answer.get("Items"), list):
            raise JellyfinError("Jellyfin sent a list this player does not understand.")
        entries = [
            entry
            for entry in answer["Items"]
            if isinstance(entry, dict)
            and valid_item_id(str(entry.get("Id", "")))
            and entry.get("CollectionType") not in ("music", "books", "playlists", "livetv", "photos")
            and (entry.get("Type") in VIDEO_TYPES or entry.get("Type") in FOLDER_TYPES)
        ]
        return Listing(entries, int(answer.get("TotalRecordCount") or len(entries)))

    # -- getting a video ------------------------------------------------------------------------------------------

    def open_download(self, plan: DownloadPlan):
        return self.open(plan.path, plan.query, timeout=STREAM_TIMEOUT_SECONDS)

    def stop_conversion(self, plan: DownloadPlan) -> None:
        """Tell the server not to go on converting something nobody is waiting for. Only a favour: it finds out by itself."""
        if plan.original:
            return
        try:
            self.open("/Videos/ActiveEncodings", {"deviceId": self.device_id, "playSessionId": plan.session}, method="DELETE").close()
        except JellyfinError as error:
            print(f"Jellyfin was not told to stop converting: {error}")


# ---- how to get a video ----------------------------------------------------------------------------------------------


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def media_source(item: dict[str, Any]) -> dict[str, Any]:
    sources = item.get("MediaSources")
    return sources[0] if isinstance(sources, list) and sources and isinstance(sources[0], dict) else {}


def _streams(source: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [stream for stream in source.get("MediaStreams") or [] if isinstance(stream, dict) and stream.get("Type") == kind]


def running_seconds(item: dict[str, Any]) -> float:
    return _number(media_source(item).get("RunTimeTicks") or item.get("RunTimeTicks")) / TICKS_PER_SECOND


def original_extension(source: dict[str, Any]) -> str:
    """The file extension to store the original under, or "" when this player could not play it well."""
    pictures = _streams(source, "Video")
    if len(pictures) != 1:
        return ""
    video = pictures[0]
    sound = _streams(source, "Audio")
    chosen = source.get("DefaultAudioStreamIndex")
    if sound and (
        str(sound[0].get("Codec") or "").lower() not in ORIGINAL_SOUND
        # The player plays the first sound track; when Jellyfin would choose another, only a conversion has the right one.
        or (len(sound) > 1 and chosen is not None and chosen != sound[0].get("Index"))
    ):
        return ""
    fits = (
        str(video.get("Codec") or "").lower() == "h264"
        and int(_number(video.get("BitDepth")) or 8) == 8
        and str(video.get("Profile") or "").lower() in ORIGINAL_PROFILES
        and 0 < _number(video.get("Width")) <= MAX_WIDTH
        and 0 < _number(video.get("Height")) <= MAX_HEIGHT
        and _number(video.get("Level")) <= MAX_LEVEL
        and _number(video.get("RealFrameRate") or video.get("AverageFrameRate")) <= MAX_FRAME_RATE + 0.5
        and not video.get("IsInterlaced")
        and not video.get("IsAnamorphic")
        and _number(source.get("Bitrate")) <= MAX_ORIGINAL_BITS_PER_SECOND
        and _number(source.get("Size")) > 0
    )
    if not fits:
        return ""
    containers = str(source.get("Container") or "").lower().split(",")
    return next((ORIGINAL_CONTAINERS[name] for name in containers if name in ORIGINAL_CONTAINERS), "")


def conversion_bitrate(source: dict[str, Any]) -> int:
    """How many bits a second of video to ask for: enough to look like the original, and no more, for the card's sake."""
    video = next(iter(_streams(source, "Video")), {})
    original = _number(video.get("BitRate") or source.get("Bitrate"))
    if not original:
        return MAX_VIDEO_BITS_PER_SECOND
    wanted = original * (2.0 if str(video.get("Codec") or "").lower() in LEAN_CODECS else 1.2)
    return int(min(max(wanted, MIN_VIDEO_BITS_PER_SECOND), MAX_VIDEO_BITS_PER_SECOND))


def plan_download(item: dict[str, Any], device_id: str) -> DownloadPlan:
    source = media_source(item)
    seconds = running_seconds(item)
    if not _streams(source, "Video") or seconds <= 0:
        raise JellyfinError("Jellyfin has no video file for that.")
    common = {"mediaSourceId": source.get("Id") or item["Id"], "deviceId": device_id}
    extension = original_extension(source)
    if extension:
        query = {**common, "static": "true"}
        return DownloadPlan(True, f"/Videos/{item['Id']}/stream", query, extension, seconds, int(_number(source.get("Size"))))
    session = uuid.uuid4().hex
    bitrate = conversion_bitrate(source)
    query = {
        **common,
        "playSessionId": session,
        "static": "false",
        "context": "Streaming",
        "videoCodec": "h264",
        "profile": "high",
        "level": "41",
        "maxVideoBitDepth": 8,
        "maxWidth": MAX_WIDTH,
        "maxHeight": MAX_HEIGHT,
        "maxFramerate": MAX_FRAME_RATE,
        "videoBitRate": bitrate,
        "audioCodec": "aac",
        "audioChannels": 2,
        "audioBitRate": AUDIO_BITS_PER_SECOND,
    }
    if source.get("DefaultAudioStreamIndex") is not None and _streams(source, "Audio"):
        query["audioStreamIndex"] = source["DefaultAudioStreamIndex"]
    size = int((bitrate * 1.08 + AUDIO_BITS_PER_SECOND) * seconds / 8)  # encoders overshoot a little
    return DownloadPlan(False, f"/Videos/{item['Id']}/stream.mp4", query, ".mp4", seconds, size, session)
