"""What the setup page's Navidrome card asks for: signing in, listing music, downloading albums and playlists."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable

from . import music_store
from .config import load_config, save_config
from .media_server import MediaServerWeb, one, start_of_page
from .music_downloads import MusicDownloads
from .navidrome import PAGE_SIZE, Artist, Collection, NavidromeClient, NavidromeError, Song, clean_server_url, default_client, valid_collection_id

MAX_SEARCH_CHARS = 100
PLAYLISTS, ARTISTS, ALBUMS, NEWEST = "playlists", "artists", "albums", "newest"
TOP = ((PLAYLISTS, "Playlists"), (ARTISTS, "Artists"), (ALBUMS, "Albums"), (NEWEST, "Recently added"))


class NavidromeWeb(MediaServerWeb):
    def __init__(
        self,
        downloads: MusicDownloads,
        client_type: Callable[..., NavidromeClient] = NavidromeClient,
        client_loader: Callable[[], NavidromeClient] = default_client,
    ) -> None:
        super().__init__(downloads)
        self.client_type = client_type
        self.client_loader = client_loader

    # -- signing in ---------------------------------------------------------------------------------------------

    def sign_in(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        address = clean_server_url(one(fields, "server_url"))
        username = one(fields, "username")
        if not username:
            raise NavidromeError("Type your Navidrome username.")
        client = self.client_type(address)
        signed_in = client.sign_in(username, fields.get("password", [""])[0])  # exactly as typed: it may end in a space
        save_config(
            replace(
                load_config(),
                navidrome_url=client.server_url,
                navidrome_username=signed_in.username,
                navidrome_salt=signed_in.salt,
                navidrome_token=signed_in.token,
            )
        )
        return {}

    def sign_out(self, _fields: dict[str, list[str]]) -> dict[str, Any]:
        self.downloads.cancel_all()
        save_config(replace(load_config(), navidrome_username="", navidrome_salt="", navidrome_token=""))
        return {}

    # -- the list -----------------------------------------------------------------------------------------------

    def items(self, query: dict[str, list[str]]) -> dict[str, Any]:
        client = self.client_loader()
        words, parent, start = one(query, "q")[:MAX_SEARCH_CHARS], one(query, "parent"), start_of_page(query)
        if words:
            return {"items": self._search(client, words), "more": False}
        if not parent:
            return {"items": [{"id": key, "open": True, "title": title} for key, title in TOP], "more": False}
        if parent in (ALBUMS, NEWEST):
            albums = client.albums(start, PAGE_SIZE, newest=parent == NEWEST)
            return {"items": _collection_rows(albums), "more": len(albums) == PAGE_SIZE}
        if parent == PLAYLISTS:
            rows = _collection_rows(client.playlists())
        elif parent == ARTISTS:
            rows = [_artist_row(artist) for artist in client.artists()]
        elif parent.startswith("artist:"):
            rows = _collection_rows(client.artist_albums(parent.split(":", 1)[1]), with_artist=False)
        elif valid_collection_id(parent):
            found = client.collection(parent)
            rows = [_song_row(song, number, found) for number, song in enumerate(found.songs, start=1)]
        else:
            raise NavidromeError("That is not on the server.")
        return {"items": rows[start : start + PAGE_SIZE], "more": start + PAGE_SIZE < len(rows)}

    @staticmethod
    def _search(client: NavidromeClient, words: str) -> list[dict[str, Any]]:
        artists, albums, songs = client.search(words)
        playlists = [playlist for playlist in client.playlists() if words.casefold() in playlist.title.casefold()]
        found = [{"title": song.title, "note": _joined(song.artist, song.album), **_opens_album(song)} for song in songs]
        return [*_collection_rows(playlists), *(_artist_row(artist) for artist in artists), *_collection_rows(albums), *found]

    # -- downloads ----------------------------------------------------------------------------------------------

    def download(self, fields: dict[str, list[str]]) -> dict[str, Any]:
        found = self.client_loader().collection(one(fields, "item_id"))
        self.downloads.enqueue(found.id, found.title)
        return self.status({})


def _joined(*notes: str) -> str:
    return " \u00b7 ".join(note for note in notes if note)


def _clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02d}"


def _collection_rows(collections: list[Collection], with_artist: bool = True) -> list[dict[str, Any]]:
    return [_collection_row(collection, with_artist) for collection in collections]


def _collection_row(collection: Collection, with_artist: bool) -> dict[str, Any]:
    minutes = round(collection.seconds / 60)
    songs = f"{collection.song_count} song{'' if collection.song_count == 1 else 's'}"
    kind = "Playlist" if collection.is_playlist else collection.artist if with_artist else ""
    stored = music_store.load(collection.id)
    outdated = stored is not None and (not stored.complete or (collection.is_playlist and stored.changed != collection.changed))
    return {
        "id": collection.id,
        "open": True,
        "title": collection.title,
        "note": _joined(kind, str(collection.year or ""), songs, f"{minutes} min" if minutes else ""),
        "download": collection.song_count > 0,
        "stored": stored is not None and not outdated,
        "update": outdated,
    }


def _artist_row(artist: Artist) -> dict[str, Any]:
    note = f"{artist.album_count} album{'' if artist.album_count == 1 else 's'}" if artist.album_count else "Artist"
    return {"id": f"artist:{artist.id}", "open": True, "title": artist.name, "note": note}


def _song_row(song: Song, number: int, collection: Collection) -> dict[str, Any]:
    artist = song.artist if collection.is_playlist or song.artist != collection.artist else ""
    return {"title": f"{number}. {song.title}", "note": _joined(artist, _clock(song.seconds) if song.seconds else "")}


def _opens_album(song: Song) -> dict[str, Any]:
    target = f"album:{song.album_id}"
    return {"open": target, "opens": song.album or "Album"} if valid_collection_id(target) else {}
