"""The Navidrome card in the Music section of the setup page's "Manage media" tab."""
from __future__ import annotations

from .config import AppConfig
from .navidrome import CONVERTED_KBPS
from .server_card import ServerCard, render_server_card

NAVIDROME_CARD = ServerCard(
    key="navidrome",
    name="Navidrome",
    example="http://192.168.1.20:4533",
    intro="Play music from your own Navidrome server, and copy albums and playlists onto the player for when it has no Wi-Fi.",
    password_note=(
        "The password itself is neither stored nor sent: the player keeps a code made from it, which stops working when the password is changed. "
        "The player sees the playlists that user sees, so a user made for the children is a good choice."
    ),
    signed_in_note=(
        "All of it can be played from the player's own Music menu (hold the Select knob) while the player is online. Download copies an album or "
        f"playlist onto the player. Lossless music is converted to MP3 ({CONVERTED_KBPS} kbit/s) on the way, which takes about a fifth of the room."
    ),
    finished_note='<a href="/">Reload this page</a> to see finished music in the list below and make cards for it.',
    sign_out_question="Sign the player out of Navidrome? Music already on the player stays.",
    top="Music",
)


def render_navidrome_card(csrf_token: str, config: AppConfig) -> str:
    return render_server_card(NAVIDROME_CARD, csrf_token, config.navidrome_url, config.navidrome_username, config.navidrome_ready)
