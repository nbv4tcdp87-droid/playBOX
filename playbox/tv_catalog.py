"""Games and videos stored on the player for TV mode: where they live, what counts as one, how they are named.

Games live in `~/playbox-games/<system>/` (one folder per system: nes, snes, arcade) and videos in `~/playbox-videos/`.
`PLAYBOX_GAMES_DIR` and `PLAYBOX_VIDEOS_DIR` move them. Nothing here starts anything: the player's menu lists
what `scan_catalog` finds, the setup page uploads into the same folders, and `tv_session` plays them.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".mkv", ".avi", ".mov", ".webm"})
MAX_GAME_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_VIDEO_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024
# An upload is refused when it would leave less than this free on the card.
MIN_FREE_BYTES_AFTER_UPLOAD = 1024 * 1024 * 1024
MAX_FILE_NAME_CHARS = 120
SCAN_DEPTH_GAMES = 2
SCAN_DEPTH_VIDEOS = 3
VIDEO_KEY = "video"


@dataclass(frozen=True)
class TvSystem:
    key: str
    name: str  # shown on the e-paper
    folder: str
    extensions: frozenset[str]
    core_file: str  # the libretro core that plays it
    retropie_package: str  # the RetroPie-Setup package that installs that core
    # The left analog stick also works the D-pad (the joystick of a joystick game). On by default: none of these systems'
    # pads has an analog stick of its own, so a game never reads it, and a pad with one would otherwise do nothing there.
    stick_as_dpad: bool = True


SYSTEMS: dict[str, TvSystem] = {
    "nes": TvSystem(
        "nes", "NES", "nes",
        frozenset({".nes", ".fds", ".unf", ".unif", ".zip"}),
        "fceumm_libretro.so", "lr-fceumm",
    ),
    "snes": TvSystem(
        "snes", "SNES", "snes",
        frozenset({".sfc", ".smc", ".fig", ".swc", ".zip"}),
        "snes9x2005_libretro.so", "lr-snes9x2005",
    ),
    "arcade": TvSystem(
        "arcade", "Arcade", "arcade",
        frozenset({".zip"}),
        "fbneo_libretro.so", "lr-fbneo",
    ),
}

# Arcade ROM sets are named after the machine (pacman.zip); these are the ones people ask for first.
ARCADE_TITLES = {
    "pacman": "Pac-Man",
    "puckman": "Puck Man",
    "pacplus": "Pac-Man Plus",
    "mspacman": "Ms. Pac-Man",
    "galaga": "Galaga",
    "galagamw": "Galaga (Midway)",
    "galaxian": "Galaxian",
    "dkong": "Donkey Kong",
    "dkongjr": "Donkey Kong Jr.",
    "digdug": "Dig Dug",
    "xevious": "Xevious",
    "frogger": "Frogger",
    "centiped": "Centipede",
    "bublbobl": "Bubble Bobble",
    "mario": "Mario Bros.",
    "1942": "1942",
    "invaders": "Space Invaders",
}


@dataclass(frozen=True)
class TvItem:
    kind: str  # "game" or "video"
    system: str  # a SYSTEMS key for a game, "" for a video
    title: str
    path: str

    @property
    def system_name(self) -> str:
        return SYSTEMS[self.system].name if self.system in SYSTEMS else ""


@dataclass(frozen=True)
class TvCatalog:
    games: dict[str, list[TvItem]] = field(default_factory=dict)
    videos: list[TvItem] = field(default_factory=list)

    @property
    def systems_with_games(self) -> list[TvSystem]:
        return [system for key, system in SYSTEMS.items() if self.games.get(key)]

    @property
    def game_count(self) -> int:
        return sum(len(items) for items in self.games.values())

    @property
    def is_empty(self) -> bool:
        return self.game_count == 0 and not self.videos


def games_root() -> Path:
    configured = os.environ.get("PLAYBOX_GAMES_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "playbox-games"


def videos_root() -> Path:
    configured = os.environ.get("PLAYBOX_VIDEOS_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "playbox-videos"


def system_dir(system_key: str, root: Path | None = None) -> Path:
    return (root or games_root()) / SYSTEMS[system_key].folder


_TAG_PATTERN = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def clean_title(stem: str, system_key: str = "") -> str:
    """A file name as a title: no tags like (USA) or [!], underscores as spaces; arcade set names as machine names."""
    if system_key == "arcade" and stem.lower() in ARCADE_TITLES:
        return ARCADE_TITLES[stem.lower()]
    title = _TAG_PATTERN.sub("", stem.replace("_", " "))
    title = re.sub(r"\s+", " ", title).strip(" -")
    return title or stem.strip() or "Untitled"


def _walk(folder: Path, depth: int) -> list[Path]:
    found: list[Path] = []
    try:
        entries = sorted(folder.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return found
    for path in entries:
        if path.name.startswith("."):
            continue
        try:
            if path.is_file():
                found.append(path)
            elif path.is_dir() and depth > 1:
                found.extend(_walk(path, depth - 1))
        except OSError:
            continue
    return found


def game_item(path: Path, system_key: str) -> TvItem:
    return TvItem("game", system_key, clean_title(path.stem, system_key), str(path))


def video_item(path: Path, root: Path) -> TvItem:
    """A video as the menu lists it: its clean name, with the folder it sits in ahead of it ("Show: ep1")."""
    title = clean_title(path.stem)
    try:
        parent = path.parent.relative_to(root)
    except ValueError:
        parent = Path(".")
    if str(parent) != ".":
        title = f"{clean_title(str(parent).replace(os.sep, ' - '))}: {title}"
    return TvItem("video", "", title, str(path))


def scan_games(root: Path | None = None) -> dict[str, list[TvItem]]:
    root = root or games_root()
    games: dict[str, list[TvItem]] = {}
    for key, system in SYSTEMS.items():
        items = [
            game_item(path, key)
            for path in _walk(root / system.folder, SCAN_DEPTH_GAMES)
            if path.suffix.lower() in system.extensions
        ]
        items.sort(key=lambda item: (item.title.casefold(), item.path))
        if items:
            games[key] = items
    return games


def scan_videos(root: Path | None = None) -> list[TvItem]:
    root = root or videos_root()
    items: list[TvItem] = []
    for path in _walk(root, SCAN_DEPTH_VIDEOS):
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        items.append(video_item(path, root))
    items.sort(key=lambda item: (item.title.casefold(), item.path))
    return items


def scan_catalog(games: Path | None = None, videos: Path | None = None) -> TvCatalog:
    return TvCatalog(scan_games(games), scan_videos(videos))


def relative_target(item: TvItem, games: Path | None = None, videos: Path | None = None) -> str:
    """The item's place inside its folder ("nes/mario.nes"), which is what an NFC card stores, so a card survives moving the folders."""
    root = (videos or videos_root()) if item.kind == "video" else (games or games_root())
    try:
        return Path(item.path).relative_to(root).as_posix()
    except ValueError:
        return Path(item.path).name


def item_for_target(kind: str, target: str, games: Path | None = None, videos: Path | None = None) -> TvItem | None:
    """The stored game or video a card's target names, or None if it is gone, unsafe or not a playable type."""
    clean = target.replace("\\", "/").strip().strip("/")
    parts = clean.split("/")
    if not clean or any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return None
    if kind == "video":
        root = videos or videos_root()
        path = root / clean
        if path.suffix.lower() not in VIDEO_EXTENSIONS or not inside(path, root) or not path.is_file():
            return None
        return video_item(path, root)
    if kind == "game" and len(parts) >= 2:
        system_key = next((key for key, system in SYSTEMS.items() if system.folder == parts[0]), "")
        root = games or games_root()
        path = root / clean
        if not system_key or path.suffix.lower() not in SYSTEMS[system_key].extensions:
            return None
        if not inside(path, root) or not path.is_file():
            return None
        return game_item(path, system_key)
    return None


def hdmi_connected(drm_dir: Path = Path("/sys/class/drm")) -> bool:
    """True when a TV or monitor is plugged into an HDMI port (the kernel reports `connected`)."""
    try:
        statuses = list(drm_dir.glob("card*-HDMI-A-*/status"))
    except OSError:
        return False
    for status in statuses:
        try:
            if status.read_text().strip() == "connected":
                return True
        except OSError:
            continue
    return False


def allowed_extensions(kind: str, system_key: str = "") -> frozenset[str]:
    if kind == "video":
        return VIDEO_EXTENSIONS
    if system_key not in SYSTEMS:
        raise ValueError("Unknown system")
    return SYSTEMS[system_key].extensions


def max_upload_bytes(kind: str) -> int:
    return MAX_VIDEO_UPLOAD_BYTES if kind == "video" else MAX_GAME_UPLOAD_BYTES


_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9 ._()\[\]&'+,!-]")


def safe_upload_name(name: str, allowed: frozenset[str]) -> str:
    """A name that is safe to create on disk: a plain file name with an allowed extension. Raises ValueError."""
    base = name.replace("\\", "/").split("/")[-1]
    base = "".join(char for char in base if char.isprintable())
    base = _UNSAFE_NAME_CHARS.sub("_", base).lstrip(". ").rstrip(" .")
    suffix = Path(base).suffix.lower()
    if not base or suffix not in allowed:
        raise ValueError("That file type is not supported here")
    stem = base[: -len(suffix)] if suffix else base
    if len(base) > MAX_FILE_NAME_CHARS:
        stem = stem[: MAX_FILE_NAME_CHARS - len(suffix)]
        base = stem + suffix
    return base


def upload_directory(kind: str, system_key: str = "", games: Path | None = None, videos: Path | None = None) -> Path:
    """The folder an upload belongs in. Raises ValueError for an unknown kind or system."""
    if kind == "video":
        return videos or videos_root()
    if kind == "game" and system_key in SYSTEMS:
        return system_dir(system_key, games)
    raise ValueError("Unknown system")


def free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def has_room_for(path: Path, size: int) -> bool:
    return free_bytes(path) - size >= MIN_FREE_BYTES_AFTER_UPLOAD


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def remove_item(path: Path, games: Path | None = None, videos: Path | None = None) -> bool:
    """Delete a stored game or video. Only files inside the two folders can be removed. Returns True if one was removed."""
    for root in (games or games_root(), videos or videos_root()):
        if inside(path, root) and path.is_file():
            path.unlink()
            return True
    return False
