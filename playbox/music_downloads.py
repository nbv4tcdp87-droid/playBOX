"""Copying albums and playlists from Navidrome onto the player, one at a time, in the background of the setup page."""
from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from . import music_store
from .local_media import CONTENT_TYPE_EXTENSIONS, make_owned_directory
from .media_manage import clear_size_cache
from .media_server import DownloadQueue, MediaServerError
from .navidrome import PLAYABLE, Collection, NavidromeClient, NavidromeError, NotThere, Song, default_client
from .storage import finalize_storage_file

MAX_COVER_BYTES = 8 * 1024 * 1024


class MusicDownloads(DownloadQueue):
    server_name = "Navidrome"

    def __init__(self, client_loader: Callable[[], NavidromeClient] = default_client, **options: Any) -> None:
        super().__init__(client_loader, **options)

    def after_cancel(self) -> None:
        if not self.busy:  # songs of an album that is still coming in belong to nothing yet
            music_store.sweep()
            clear_size_cache()

    def fetch(self, item_id: str) -> str:
        client = self.client_loader()
        collection = client.collection(item_id)
        if not collection.songs:
            raise NavidromeError("There are no songs in it.")
        songs = list({song.id: song for song in collection.songs}.values())
        missing = [song for song in songs if music_store.find_song(song.id) is None]
        folder = music_store.songs_folder()
        self.check_room(folder, sum(song.download_size for song in missing), exact=all(song.keep_original for song in missing))
        make_owned_directory(folder)
        gone: list[Song] = []
        for number, song in enumerate(missing):
            try:
                self._fetch_song(client, item_id, song, number, len(missing))
            except NotThere:  # one song that has left the server must not cost the person the whole playlist
                gone.append(song)
        files = {song.id: path.name for song in songs if (path := music_store.find_song(song.id)) is not None}
        if not files:
            raise NavidromeError("The server no longer has its songs.")
        self.check_cancelled(item_id)
        self._fetch_cover(client, collection)
        kept = tuple(song for song in collection.songs if song.id in files)
        music_store.save(replace(collection, songs=kept), files)
        music_store.sweep()  # what an updated playlist no longer has
        clear_size_cache()
        count = f"{len(files)} song{'' if len(files) == 1 else 's'} on this player"
        return f"{count}. {len(gone)} could not be found on the server." if gone else count

    def _fetch_song(self, client: NavidromeClient, item_id: str, song: Song, number: int, count: int) -> None:
        def on_progress(received: int) -> None:
            self.check_not_full(part)
            share = min(1.0, received / song.download_size) if song.download_size else 0.0
            percent = min(99, int((number + share) / count * 100))
            self.say(item_id, f"Song {number + 1} of {count}: {song.title}", percent)

        folder = music_store.songs_folder()
        part = folder / f"{song.id}{music_store.PART_SUFFIX}"
        try:
            with client.open_song(song) as response, part.open("wb") as output:
                # The server may be set up to send another type than the one that was asked for.
                sent = response.headers.get_content_type()
                self.copy(item_id, response, output, on_progress)
            extension = PLAYABLE[song.suffix] if song.keep_original else CONTENT_TYPE_EXTENSIONS.get(sent, ".mp3")
            check_whole(part, song, extension)
            finalize_storage_file(part, 0o644)
            os.replace(part, folder / f"{song.id}{extension}")
        finally:
            part.unlink(missing_ok=True)

    @staticmethod
    def _fetch_cover(client: NavidromeClient, collection: Collection) -> None:
        if not collection.cover:
            return
        try:
            with client.open_cover(collection.cover) as response:
                picture = response.read(MAX_COVER_BYTES + 1)
            if 0 < len(picture) <= MAX_COVER_BYTES:
                music_store.save_cover(collection.id, picture)
        except (MediaServerError, OSError) as error:  # the music plays without it
            print(f"The cover of {collection.id} could not be fetched: {type(error).__name__}")


def check_whole(path: Path, song: Song, extension: str) -> None:
    """A conversion that broke off half way can look like one that ended, so its length is compared with the song's."""
    size = path.stat().st_size
    if song.keep_original:
        if size != song.size:
            raise NavidromeError(f"{song.title} did not arrive whole.")
        return
    if size == 0:
        raise NavidromeError(f"Navidrome could not convert {song.title}.")
    if extension == ".mp3" and song.seconds:
        got = mp3_seconds(path)
        if got < song.seconds * 0.97 - 3:
            raise NavidromeError(f"Navidrome stopped converting {song.title} before the end.")


# MPEG audio, layer III: bit rates in kbit/s by the header's index, for version 1 and for versions 2 and 2.5.
_KBPS_1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_KBPS_2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def mp3_seconds(path: Path) -> float:
    """How long an MP3 file plays, by stepping from frame to frame (a song has about 10,000)."""
    data = path.read_bytes()
    place = 0
    if data[:3] == b"ID3" and len(data) > 10:
        place = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9])
    seconds = 0.0
    while place + 4 <= len(data):
        second, third = data[place + 1], data[place + 2]
        version, rate_index = second >> 3 & 3, third >> 2 & 3
        kbps = (_KBPS_1 if version == 3 else _KBPS_2)[third >> 4]
        if data[place] != 0xFF or second & 0xE0 != 0xE0 or second >> 1 & 3 != 1 or version == 1 or rate_index == 3 or not kbps:
            following = data.find(b"\xff", place + 1)  # not a frame: look for the next one
            if following < 0:
                break
            place = following
            continue
        rate = _RATES[version][rate_index]
        samples = 1152 if version == 3 else 576
        place += samples // 8 * kbps * 1000 // rate + (third >> 1 & 1)
        seconds += samples / rate
    return seconds
