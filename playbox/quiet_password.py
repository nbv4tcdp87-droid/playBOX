"""The password that lets a parent switch quiet hours on and off at the player itself.

It is chosen on the setup page (Parental controls) and typed with the Select knob, so it is four digits. Only a salted
hash of it is kept in the settings. Four digits can be guessed by anyone who has the settings file; what this keeps out
is a child at the knob, and for that a pause after a few wrong tries does more than a longer password.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets


PASSWORD_LENGTH = 4
HASH_ROUNDS = 60_000  # checked in the display loop, so it has to stay well under a second on a Pi Zero 2 W
MAX_WRONG_TRIES = 5
WAIT_AFTER_WRONG_TRIES_SECONDS = 300.0
_PASSWORD_PATTERN = re.compile(rf"[0-9]{{{PASSWORD_LENGTH}}}")


def valid_password(password: str) -> bool:
    return _PASSWORD_PATTERN.fullmatch(password) is not None


def hash_password(password: str) -> str:
    if not valid_password(password):
        raise ValueError(f"The password must be {PASSWORD_LENGTH} digits.")
    salt = secrets.token_hex(16)
    return f"pbkdf2_sha256${HASH_ROUNDS}${salt}${_digest(password, salt, HASH_ROUNDS)}"


def password_matches(password: str, saved: str) -> bool:
    try:
        kind, rounds, salt, digest = saved.split("$")
        if kind != "pbkdf2_sha256" or not 0 < int(rounds) <= 10_000_000:
            return False
        return hmac.compare_digest(_digest(password, salt, int(rounds)), digest)
    except (ValueError, TypeError):  # no password saved, or a line somebody edited by hand
        return False


def _digest(password: str, salt: str, rounds: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), rounds).hex()


class PasswordTries:
    """Counts wrong tries, and makes whoever is guessing wait."""

    def __init__(self) -> None:
        self.wrong = 0
        self.wait_until = 0.0

    def seconds_to_wait(self, now: float) -> float:
        return max(0.0, self.wait_until - now)

    def note(self, right: bool, now: float) -> None:
        self.wrong = 0 if right else self.wrong + 1
        if self.wrong >= MAX_WRONG_TRIES:
            self.wrong = 0
            self.wait_until = now + WAIT_AFTER_WRONG_TRIES_SECONDS
