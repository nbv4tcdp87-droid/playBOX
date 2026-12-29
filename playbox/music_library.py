"""Music for the player itself: the lists of its Music menu, and an album or playlist as something to play.

With the server in reach the lists are the server's; otherwise they show what is on the player. Songs that are on the
player are always played from there. Everything here may wait for the network, so it runs on the display service's
worker threads.
"""
from __future__ import annotations

import random
import re

from . import music_store
from .config import load_config
from .models import MUSIC_ID_PREFIX, AudioTrack, Chapter, PlaybackSession, is_music_id, natural_key
from .music_menu import MusicChoice
from .navidrome import NavidromeClient, NavidromeError, Song, default_client, valid_collection_id
from .rotary_ui import title_section_letter, title_sort_text

LONG_LIST = 24  # a longer list opens with its letters, to save turning the knob through all of it


# ---- the menu's lists ----------------------------------------------------------------------------------------------------


def music_available(signed_in: bool) -> bool:
    """Whether the player's menu should offer Music at all."""
    return signed_in or music_store.any_stored()


def menu_choices(target: str) -> tuple[MusicChoice, ...]:
    """What is in a list of the Music menu. Raises NavidromeError when there is neither a server nor stored music."""
    try:
        found = _from_server(default_client(), target)
    except NavidromeError as error:
        found = _from_player(target)
        if not found and not (music_store.any_stored() and not load_config().navidrome_ready):
            raise
        print(f"The Music menu shows what is on the player: {error}")
    return by_letter(found) if target in ("artists", "albums", "playlists") else tuple(found)


def _from_server(client: NavidromeClient, target: str) -> list[MusicChoice]:
    if target == "playlists":
        return [MusicChoice(entry.title, entry.id) for entry in client.playlists() if entry.song_count]
    if target == "artists":
        return [MusicChoice(artist.name, f"artist:{artist.id}") for artist in client.artists()]
    if target == "albums":
        return [MusicChoice(_with_artist(entry.title, entry.artist), entry.id) for entry in client.all_albums()]
    return [MusicChoice(entry.title, entry.id) for entry in client.artist_albums(target.split(":", 1)[1])]


def _from_player(target: str) -> list[MusicChoice]:
    stored = music_store.collections()
    albums = [entry for entry in stored if entry.id.startswith("album:")]
    if target == "playlists":
        return [MusicChoice(entry.title, entry.id) for entry in stored if entry.id.startswith("playlist:")]
    if target == "artists":
        return [MusicChoice(name, f"artist:{key}") for key, name in {entry.artist_id: entry.artist for entry in albums if entry.artist_id}.items()]
    if target == "albums":
        return [MusicChoice(_with_artist(entry.title, entry.artist), entry.id) for entry in albums]
    return [MusicChoice(entry.title, entry.id) for entry in albums if f"artist:{entry.artist_id}" == target]


def _with_artist(title: str, artist: str) -> str:
    return f"{title} - {artist}" if artist else title


def by_letter(choices: list[MusicChoice]) -> tuple[MusicChoice, ...]:
    """In alphabetical order, and under their first letters when there are many."""
    ordered = sorted(choices, key=lambda choice: natural_key(title_sort_text(choice.label)))
    if len(ordered) <= LONG_LIST:
        return tuple(ordered)
    letters: dict[str, list[MusicChoice]] = {}
    for choice in ordered:
        letters.setdefault(title_section_letter(choice.label), []).append(choice)
    if len(letters) == 1:
        return tuple(ordered)
    return tuple(MusicChoice(f"{letter} ({len(inside)})", inside=tuple(inside)) for letter, inside in letters.items())


# ---- something to play ---------------------------------------------------------------------------------------------------


def music_item_id(target: str) -> str:
    """How the player names an album or playlist it plays: "music:album:<id>", with ":<number>" after it when shuffled."""
    return f"{MUSIC_ID_PREFIX}{target}"


def music_session(item_id: str) -> PlaybackSession:
    """An album or playlist as one thing to play, each song a track and a chapter. Raises NavidromeError.

    The number at the end of a shuffled one sets its order, so that it goes on in the same order after a restart.
    """
    match = re.fullmatch(r"(\w+:[^:]+)(?::(\d+))?", item_id[len(MUSIC_ID_PREFIX) :]) if is_music_id(item_id) else None
    if match is None or not valid_collection_id(match[1]):
        raise NavidromeError("That is not an album or playlist.")
    target, seed = match[1], match[2]
    stored = music_store.load(target)
    client = None
    try:
        if stored is None or not stored.complete:
            client = default_client()
            title, artist, songs, cover = _online(client, target)
        else:
            title, artist, songs, cover = _stored(stored)
    except NavidromeError:
        if stored is None:
            raise
        title, artist, songs, cover = _stored(stored)
    if not songs:
        raise NavidromeError("There are no songs in it.")
    if seed:
        random.Random(int(seed)).shuffle(songs)
    session = PlaybackSession(item_id, item_id, title, artist, 0.0, 0.0, cover, [], [])
    for index, (song_title, seconds, url, seekable) in enumerate(songs, start=1):
        start, session.duration = session.duration, session.duration + seconds
        session.tracks.append(AudioTrack(index, start, seconds, url, song_title, seekable))
        session.chapters.append(Chapter(index, song_title, start, session.duration))
    return session


def _stored(stored: music_store.StoredCollection) -> tuple[str, str, list[tuple[str, float, str, bool]], str]:
    songs = [
        (_song_title(song.title, song.artist, stored.id), _length(song.seconds), path.resolve().as_uri(), True)
        for song in stored.songs
        if (path := music_store.song_path(song)) is not None
    ]
    cover = music_store.cover_path(stored.id)
    return stored.title, stored.artist, songs, cover.resolve().as_uri() if cover is not None else ""


def _online(client: NavidromeClient, target: str) -> tuple[str, str, list[tuple[str, float, str, bool]], str]:
    found = client.collection(target)

    def place(song: Song) -> tuple[str, bool]:
        path = music_store.find_song(song.id)
        return (path.resolve().as_uri(), True) if path is not None else (client.song_url(song), song.playable)

    songs = [(_song_title(song.title, song.artist, target), _length(song.seconds), *place(song)) for song in found.songs]
    return found.title, found.artist, songs, client.cover_url(found.cover)


def _song_title(title: str, artist: str, target: str) -> str:
    return _with_artist(title, artist) if target.startswith("playlist:") else title


def _length(seconds: float) -> float:
    """The server rounds lengths down; a song must not run past its own end, or the screen would name the next one."""
    return seconds + 1.0

