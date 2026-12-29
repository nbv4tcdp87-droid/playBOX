"""The Music screens of the player's menu: Playlists, Artists and Albums, down to one album or playlist.

A stack of pages: choosing something opens a page on top, and Back (always the first entry) takes it off again. What is in
a list comes from the display service (`music_library.py` asks the server or looks on the player), so a page that has
been asked for is waited for here, with the menu still working underneath.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

BACK, PLAY, SHUFFLE = "Back", "Play", "Shuffle"
# What a click asks of the menu's owner.
LEAVE, LOAD, START = "leave", "load", "start"


@dataclass(frozen=True)
class MusicChoice:
    label: str
    target: str = ""  # a list ("playlists", "artist:<id>") or something to play ("album:<id>")
    inside: tuple["MusicChoice", ...] = field(default_factory=tuple)  # a long list's entries under one letter


@dataclass
class MusicPage:
    title: str
    choices: tuple[MusicChoice, ...]
    buttons: bool = False  # a row of buttons, or a list with one entry on the screen at a time
    index: int = 1

    def turn(self, direction: int) -> None:
        last = len(self.choices) - 1
        if self.buttons:
            self.index = min(max(self.index + direction, 0), last)
        else:
            self.index = (self.index + direction) % (last + 1)

    @property
    def chosen(self) -> MusicChoice:
        return self.choices[self.index]


def page(title: str, choices: tuple[MusicChoice, ...], buttons: bool = False) -> MusicPage:
    return MusicPage(title, (MusicChoice(BACK), *choices), buttons)


def home_page() -> MusicPage:
    return page("Music", (MusicChoice("Playlists", "playlists"), MusicChoice("Artists", "artists"), MusicChoice("Albums", "albums")), buttons=True)


def is_playable(target: str) -> bool:
    return target.startswith(("album:", "playlist:"))


class MusicMenu:
    def __init__(self) -> None:
        self.pages: list[MusicPage] = [home_page()]
        self.waiting_for: MusicChoice | None = None

    def open(self) -> None:
        self.pages = [home_page()]
        self.waiting_for = None

    @property
    def page(self) -> MusicPage:
        return self.pages[-1]

    def turn(self, direction: int) -> None:
        if self.waiting_for is None:
            self.page.turn(direction)

    def click(self) -> tuple[str, str]:
        """(what to do, with what): leave the Music screens, load a list, start playing, or ("", "") for nothing more."""
        if self.waiting_for is not None:  # changed their mind
            self.waiting_for = None
            return "", ""
        chosen = self.page.chosen
        if chosen.label == BACK and not chosen.target and not chosen.inside:
            if len(self.pages) == 1:
                return LEAVE, ""
            self.pages.pop()
            return "", ""
        if chosen.inside:
            self.pages.append(page(f"{self.page.title}: {chosen.label.split(' ')[0]}", chosen.inside))
        elif not is_playable(chosen.target):
            self.waiting_for = chosen
            return LOAD, chosen.target
        elif self.page.buttons:
            shuffled = f":{random.randrange(1, 1_000_000)}" if chosen.label == SHUFFLE else ""
            return START, chosen.target + shuffled
        else:
            self.pages.append(page(chosen.label, (MusicChoice(PLAY, chosen.target), MusicChoice(SHUFFLE, chosen.target)), buttons=True))
        return "", ""

    def loaded(self, target: str, choices: tuple[MusicChoice, ...]) -> bool:
        """Open a list that was asked for. False when nobody is waiting for it any more. An empty one is not opened."""
        waiting = self.waiting_for
        if waiting is None or waiting.target != target:
            return False
        self.waiting_for = None
        if choices:
            self.pages.append(page(waiting.label, choices))
        return True

    @property
    def spoken(self) -> str:
        return self.page.chosen.label if self.waiting_for is None else ""
