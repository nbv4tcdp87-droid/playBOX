from __future__ import annotations

import re
from dataclasses import dataclass


def natural_key(text: str) -> tuple:
    """A sort key that reads numbers as numbers, ignoring case: "Books 9-16" comes before "Books 17-24"."""
    parts = re.split(r"(\d+)", text.casefold())  # text and digits alternate, so keys always compare like with like
    return tuple(int(part) if index % 2 else part for index, part in enumerate(parts))


MUSIC_ID_PREFIX = "music:"


def is_music_id(item_id: str) -> bool:
    """Whether this names an album or playlist, and not a book or a podcast."""
    return item_id.startswith(MUSIC_ID_PREFIX)


@dataclass
class Book:
    id: str
    title: str
    author: str
    duration: float
    cover_url: str
    current_time: float = 0
    progress: float = 0
    series_name: str = ""
    series_sequence: str = ""
    series_total: int = 0

    @property
    def has_play_history(self) -> bool:
        return self.current_time >= 5 and self.progress < 0.995

    @property
    def display_title(self) -> str:
        """The title with its series in front, unless the title already starts with the series name."""
        title = self.title.strip()
        series = self.series_name.strip()
        opening = title.casefold()
        name = series.casefold()
        # Whole words only: "Dunes of Mars" does not start with the series "Dune".
        if not series or (opening.startswith(name) and not opening[len(name) : len(name) + 1].isalnum()):
            return title
        return f"{series}: {title}"

    @property
    def series_position(self) -> str:
        if not self.series_sequence or self.series_total < 2:
            return ""
        return f"{self.series_sequence}/{self.series_total}"


@dataclass
class AudioTrack:
    index: int
    start_offset: float
    duration: float
    url: str
    title: str
    seekable: bool = True  # False for a song the server converts while it sends it: it only runs forwards


@dataclass
class Chapter:
    index: int
    title: str
    start: float
    end: float


@dataclass
class PlaybackSession:
    id: str
    library_item_id: str
    title: str
    author: str
    duration: float
    current_time: float
    cover_url: str
    tracks: list[AudioTrack]
    chapters: list[Chapter]

    @property
    def is_music(self) -> bool:
        return is_music_id(self.library_item_id)
