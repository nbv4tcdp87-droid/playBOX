"""A small stand-in for a Navidrome server on 127.0.0.1, answering the way Navidrome 0.66 does.

Errors come with HTTP 200, empty lists are left out, and a conversion has no Content-Length.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

USERNAME, PASSWORD = "kids", " pass word& "
SAMPLES_PER_FRAME, RATE = 1152, 44100
JPEG = base64.b64decode(  # a 1 x 1 picture
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
    "wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)


def mp3(seconds: float, kbps: int = 192) -> bytes:
    """Silence, more or less: MPEG 1 layer III frames with empty insides."""
    index = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320).index(kbps)
    size = 144 * kbps * 1000 // RATE
    frame = bytes((0xFF, 0xFB, index << 4, 0xC0)) + bytes(size - 4)
    return frame * round(seconds * RATE / SAMPLES_PER_FRAME)


def song(song_id: str, title: str, artist: str = "The Band", seconds: int = 10, suffix: str = "mp3", kbps: int = 192, **more) -> dict:
    body = mp3(seconds, kbps) if suffix == "mp3" else (b"%s original " % suffix.encode()) * (kbps * 10)
    return {"id": song_id, "title": title, "artist": artist, "duration": seconds, "suffix": suffix, "bitRate": kbps, "size": len(body), "body": body, **more}


class FakeNavidrome(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.requests: list[tuple[str, dict, str]] = []  # method, parameters, the address as it was asked for
        self.hold: threading.Event | None = None  # a song waits for this after its first piece
        self.cut = 1.0  # how much of a song is sent
        self.password = PASSWORD
        self.songs = {
            entry["id"]: entry
            for entry in (
                song("s1", "First Song", albumId="al1", album="Big Album"),
                song("s2", "Lossless Song", suffix="flac", kbps=900, albumId="al1", album="Big Album"),
                song("s3", "Shared Song", albumId="al2", album="The Other Album", artist="Someone Else"),
                song("s4", "Odd Song", suffix="wma", kbps=128, albumId="al2", album="The Other Album"),
            )
        }
        self.albums = {
            "al1": {"id": "al1", "name": "Big Album", "artist": "The Band", "artistId": "ar1", "year": 1999, "coverArt": "al-al1", "songs": ["s1", "s2", "s3"]},
            "al2": {"id": "al2", "name": "The Other Album", "artist": "Someone Else", "artistId": "ar2", "songs": ["s3", "s4"]},
        }
        self.playlists = {
            "pl1": {"id": "pl1", "name": "Bedtime", "changed": "2026-12-01T10:00:00Z", "coverArt": "pl-pl1", "songs": ["s3", "s1"]},
            "pl0": {"id": "pl0", "name": "Empty One", "changed": "2026-12-01T10:00:00Z", "songs": []},
        }

    def asked(self, method: str) -> list[dict]:
        return [values for name, values, _address in self.requests if name == method]

    def listed(self, entry: dict, songs: str = "") -> dict:
        found = [{key: value for key, value in self.songs[name].items() if key != "body"} for name in entry["songs"] if name in self.songs]
        shown = {key: value for key, value in entry.items() if key != "songs"}
        shown.update({"songCount": len(entry["songs"]), "duration": sum(one["duration"] for one in found)})
        if songs and found:
            shown[songs] = found
        return shown


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: FakeNavidrome

    def log_message(self, *_args) -> None:
        pass

    def answer(self, status: str = "ok", **data) -> None:
        self.send({"subsonic-response": {"status": status, "version": "1.16.1", "type": "navidrome", "openSubsonic": True, **data}})

    def refuse(self, code: int, message: str) -> None:
        self.answer("failed", error={"code": code, "message": message})

    def send(self, data: dict) -> None:
        self.file(json.dumps(data).encode(), "application/json")

    def file(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parts = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        given = parse_qs(parts.query, keep_blank_values=True)
        given.update(parse_qs(self.rfile.read(length).decode(), keep_blank_values=True))
        values = {key: entry[0] for key, entry in given.items()}
        if not parts.path.startswith("/rest/"):
            return self.file(b"<html>Not here</html>", "text/html")
        method = parts.path[len("/rest/") :].replace(".view", "")
        self.server.requests.append((method, values, self.path))
        wanted = hashlib.md5((self.server.password + values.get("s", "")).encode()).hexdigest()
        if values.get("u") != USERNAME or values.get("t") != wanted:
            return self.refuse(40, "Wrong username or password")
        getattr(self, f"on_{method}", lambda _values: self.refuse(0, "No such method"))(values)

    do_POST = do_GET

    def on_ping(self, _values: dict) -> None:
        self.answer()

    def on_getPlaylists(self, _values: dict) -> None:
        self.answer(playlists={"playlist": [self.server.listed(entry) for entry in self.server.playlists.values()]} if self.server.playlists else {})

    def on_getPlaylist(self, values: dict) -> None:
        self.one(self.server.playlists, values, "playlist", "entry")

    def on_getAlbum(self, values: dict) -> None:
        self.one(self.server.albums, values, "album", "song")

    def one(self, entries: dict, values: dict, name: str, songs: str) -> None:
        entry = entries.get(values.get("id", ""))
        if entry is None:
            return self.refuse(70, f"{name} not found")
        self.answer(**{name: self.server.listed(entry, songs)})

    def on_getArtists(self, _values: dict) -> None:
        artists = [{"id": "ar1", "name": "The Band", "albumCount": 1}, {"id": "ar2", "name": "Someone Else", "albumCount": 1}, {"id": "ar3", "name": "Only a Guest", "albumCount": 0}]
        self.answer(artists={"ignoredArticles": "The", "index": [{"name": one["name"][0], "artist": [one]} for one in artists]})

    def on_getArtist(self, values: dict) -> None:
        self.answer(artist={"id": values["id"], "name": "x", "album": [self.server.listed(entry) for entry in self.server.albums.values() if entry["artistId"] == values["id"]]})

    def on_getAlbumList2(self, values: dict) -> None:
        start, size = int(values.get("offset", 0)), int(values["size"])
        found = sorted(self.server.albums.values(), key=lambda entry: entry["name"])[start : start + size]
        self.answer(albumList2={"album": [self.server.listed(entry) for entry in found]} if found else {})

    def on_search3(self, values: dict) -> None:
        words = values["query"].casefold()
        songs = [{key: value for key, value in entry.items() if key != "body"} for entry in self.server.songs.values() if words in entry["title"].casefold()]
        albums = [self.server.listed(entry) for entry in self.server.albums.values() if words in entry["name"].casefold()]
        self.answer(searchResult3={**({"song": songs} if songs else {}), **({"album": albums} if albums else {})})

    def on_getCoverArt(self, _values: dict) -> None:
        self.file(JPEG, "image/jpeg")

    def on_stream(self, values: dict) -> None:
        entry = self.server.songs.get(values.get("id", ""))
        if entry is None:
            return self.refuse(70, "data not found")
        raw = values.get("format") == "raw"
        body = entry["body"] if raw else mp3(entry["duration"], int(values["maxBitRate"]))
        kept = body[: int(len(body) * self.server.cut)]
        self.send_response(200)
        self.send_header("Content-Type", {"mp3": "audio/mpeg", "flac": "audio/flac"}.get(entry["suffix"], "audio/x-other") if raw else "audio/mpeg")
        if raw:
            self.send_header("Content-Length", str(len(kept)))
        else:
            self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        half = len(kept) // 2
        try:
            for index, piece in enumerate((kept[:half], kept[half:])):
                if index and self.server.hold is not None:
                    self.server.hold.wait(10)
                if raw:
                    self.wfile.write(piece)
                elif piece:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                self.wfile.flush()
            if not raw:
                self.wfile.write(b"0\r\n\r\n")
        except OSError:  # the player hung up
            self.close_connection = True


if __name__ == "__main__":  # to try the setup page against: python -m tests.fake_navidrome 47841
    import sys

    FakeNavidrome(int(sys.argv[1])).serve_forever()
