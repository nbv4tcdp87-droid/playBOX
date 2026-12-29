from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import CONFIG_DIR
from .player_control import STATE_DIR
from .storage import ensure_storage_directory, finalize_storage_file


ACTION_LOCAL = "local"
ACTION_ABS = "abs"
# A card can also start a game or a video on the TV; its target is the file's place inside ~/playbox-games or ~/playbox-videos.
ACTION_GAME = "game"
ACTION_VIDEO = "video"
# An album or playlist, on the player or streamed from Navidrome; its target is "album:<id>" or "playlist:<id>".
ACTION_MUSIC = "music"
CARD_ACTIONS = (ACTION_LOCAL, ACTION_ABS, ACTION_MUSIC, ACTION_GAME, ACTION_VIDEO)
TV_CARD_ACTIONS = (ACTION_GAME, ACTION_VIDEO)
RECENT_SCAN_SECONDS = 120
_CARDS_LOCK = threading.RLock()


@dataclass(frozen=True)
class NfcCard:
    uid: str
    label: str = ""
    action: str = ACTION_LOCAL
    target: str = ""


def normalize_uid(value: object) -> str:
    """Return an uppercase hex UID with no separators, or "" when invalid."""
    text = str(value or "").strip().upper().replace(":", "").replace("-", "").replace(" ", "")
    if not text or len(text) % 2 or any(char not in "0123456789ABCDEF" for char in text):
        return ""
    return text


def cards_path() -> Path:
    configured = os.environ.get("PLAYBOX_NFC_CARDS_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    # The setup server runs as root, where "home" is not the player's home, so follow the same
    # directory override that config.json uses.
    configured_dir = os.environ.get("PLAYBOX_CONFIG_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else CONFIG_DIR
    return base / "nfc-cards.json"


def last_scan_path() -> Path:
    configured_dir = os.environ.get("PLAYBOX_STATE_DIR", "").strip()
    base = Path(configured_dir).expanduser() if configured_dir else STATE_DIR
    return base / "nfc-last-scan.json"


def load_cards() -> list[NfcCard]:
    with _CARDS_LOCK:
        try:
            data = json.loads(cards_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    cards: list[NfcCard] = []
    seen: set[str] = set()
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        uid = normalize_uid(item.get("uid"))
        action = str(item.get("action", ""))
        target = str(item.get("target", "")).strip()
        if not uid or uid in seen or action not in CARD_ACTIONS or not target:
            continue
        seen.add(uid)
        cards.append(NfcCard(uid=uid, label=str(item.get("label", "")).strip(), action=action, target=target))
    return cards


def save_cards(cards: list[NfcCard]) -> None:
    with _CARDS_LOCK:
        path = cards_path()
        ensure_storage_directory(path.parent)
        temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temporary_path.write_text(json.dumps([asdict(card) for card in cards], indent=2), encoding="utf-8")
            finalize_storage_file(temporary_path)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def card_for_uid(uid: str) -> NfcCard | None:
    normalized = normalize_uid(uid)
    return next((card for card in load_cards() if card.uid == normalized), None)


def upsert_card(card: NfcCard) -> None:
    uid = normalize_uid(card.uid)
    if not uid:
        raise ValueError("Card UID must be hexadecimal.")
    if card.action not in CARD_ACTIONS:
        raise ValueError("Unknown card action.")
    if not card.target.strip():
        raise ValueError("Choose something for this card to play.")
    saved = NfcCard(uid=uid, label=card.label.strip(), action=card.action, target=card.target.strip())
    cards = load_cards()
    if any(existing.uid == uid for existing in cards):
        cards = [saved if existing.uid == uid else existing for existing in cards]  # a reassigned card keeps its place
    else:
        cards.append(saved)
    save_cards(cards)


def delete_card(uid: str) -> None:
    normalized = normalize_uid(uid)
    save_cards([card for card in load_cards() if card.uid != normalized])


def record_scan(uid: str, now: float | None = None) -> None:
    path = last_scan_path()
    ensure_storage_directory(path.parent)
    path.write_text(json.dumps({"uid": normalize_uid(uid), "at": now if now is not None else time.time()}), encoding="utf-8")
    finalize_storage_file(path)


def recent_scan(now: float | None = None, max_age: float = RECENT_SCAN_SECONDS) -> str:
    """UID of the most recent scan, for the setup page's "assign this card" flow."""
    try:
        data = json.loads(last_scan_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    age = (now if now is not None else time.time()) - float(data.get("at") or 0)
    return normalize_uid(data.get("uid")) if 0 <= age <= max_age else ""


def recent_scan_info(now: float | None = None, max_age: float = RECENT_SCAN_SECONDS) -> tuple[str, float, float]:
    """(UID, seconds since it was scanned, the player's time of the scan) of the latest scan, or ("", 0.0, 0.0) when there
    is none or it is old. The page tells a new tap from one it has already shown by the scan time, which it only compares
    with another one from the player (the player's clock and the browser's can differ)."""
    try:
        data = json.loads(last_scan_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", 0.0, 0.0
    at = float(data.get("at") or 0)
    age = (now if now is not None else time.time()) - at
    if not 0 <= age <= max_age:
        return "", 0.0, 0.0
    return normalize_uid(data.get("uid")), round(age, 1), at
