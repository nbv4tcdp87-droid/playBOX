"""The Jellyfin card in the Video section of the setup page's "Manage media" tab."""
from __future__ import annotations

from .config import AppConfig
from .server_card import ServerCard, render_server_card

JELLYFIN_CARD = ServerCard(
    key="jellyfin",
    name="Jellyfin",
    example="http://192.168.1.20:8096",
    intro="Copy films and shows from your own Jellyfin server onto the player. Your server converts them to a form the player plays well.",
    password_note=(
        "The password is sent only to your Jellyfin server. This player stores the returned user token. "
        "It sees what that user sees, so a user made for the children is a good choice."
    ),
    signed_in_note=(
        "Download copies a video onto the player. Your server converts it on the way if the player could not play it as it is "
        "(to H.264, 1920x1080 at most). A film takes 10 to 20 minutes or more."
    ),
    finished_note=(
        'Finished videos are in the player\'s TV menu. <a href="/">Reload this page</a> to see them in the list below and make cards for them.'
    ),
    sign_out_question="Sign the player out of Jellyfin? Videos already on the player stay.",
    top="Libraries",
)


def render_jellyfin_card(csrf_token: str, config: AppConfig) -> str:
    return render_server_card(JELLYFIN_CARD, csrf_token, config.jellyfin_url, config.jellyfin_username, config.jellyfin_ready)
