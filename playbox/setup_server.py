from __future__ import annotations

import argparse
import errno
import hmac
import html
import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from . import __version__, auto_clean, music_store, play_now, tv_catalog
from .api import AudiobookshelfClient, AudiobookshelfError, client_from_config
from .bluetooth_audio import connected_bluetooth_audio_device
from .config import (
    LIBRARY_SORT_AUTHOR,
    LIBRARY_SORT_TITLE,
    MAX_SLEEP_TIMER_MINUTES,
    MAX_VOLUME_CHOICES,
    MIN_SLEEP_TIMER_MINUTES,
    SCREEN_SAVER_PLAYBOX,
    SCREEN_SAVER_CLOCK,
    AppConfig,
    PodcastConfig,
    load_config,
    save_config,
    valid_library_sort_mode,
    valid_max_volume_percent,
    valid_screen_saver_mode,
    valid_sleep_timer_minutes,
)
from .library_cache import clear_cached_books
from .player_state import clear_last_playback
from .power import shutdown_request_path
from .storage import finalize_storage_file
from . import tv_activity
from .player_control import WebPlayerStatus, load_web_player_status, queue_web_player_command
from .local_media import AUDIO_EXTENSIONS, download_dir_for_item, free_bytes, make_owned_directory, media_root, remove_download
from .nfc_cards import ACTION_ABS, delete_card, load_cards, normalize_uid, recent_scan_info
from .offline_library import scan_downloads, scan_local_items
from .manage_media_ui import MEDIA_CSS, MEDIA_JS, render_manage_media, render_tv_switch
from .media_manage import (
    MAX_AUDIO_UPLOAD_BYTES,
    MediaError,
    audio_folders,
    audio_upload_directory,
    clear_size_cache,
    content_disposition,
    local_audio_entries,
    local_audio_for_download,
    remove_local_audio,
    remove_many,
    remove_stored_tv_file,
    rename_local_audio,
    rename_tv_file,
    safe_audio_name,
    storage_usage,
    stored_tv_files,
    tree_size,
    tv_file_for_download,
    write_folder_zip,
)
from .auto_clean_ui import AUTO_CLEAN_GB_CHOICES, render_auto_clean_card
from .bluetooth_web import default_bluetooth_web
from .bluetooth_ui import BLUETOOTH_CSS, BLUETOOTH_JS, render_bluetooth_panel
from .jellyfin_downloads import VideoDownloads, remove_stale_parts
from .jellyfin_web import JellyfinWeb
from .music_downloads import MusicDownloads
from .navidrome_web import NavidromeWeb
from .server_card import SERVER_CARD_CSS, SERVER_CARD_JS
from .web_common import CSRF_FIELD_NAME, format_file_size, format_limit, render_csrf_input
from .offline_setup import listed_books, render_offline_card
from .nfc_setup import CARDS_CSS, CARDS_JS, card_kind, render_cards_card, save_card_from_fields, save_nfc_enabled
from .podcast import PodcastError, resolve_podcast_config
from .battery import load_battery_status, volume_limit
from .downloads import DownloadManager, pace_while_playing
from .battery_setup import (
    battery_config_from_fields,
    battery_real_off_note,
    overview_battery_note,
    render_battery_card,
    save_battery_settings,
)
from .quiet_password import PASSWORD_LENGTH, valid_password
from .schedule_setup import (
    overview_quiet_note,
    quiet_hours_from_fields,
    render_hours_card,
    render_quiet_password_card,
    save_quiet_hours,
    save_quiet_password,
)
from .wifi import (
    SETUP_HOTSPOT_SSID,
    SETUP_HOTSPOT_URL,
    WifiError,
    WifiStatus,
    connect_wifi,
    ensure_wifi_or_hotspot,
    forget_all_wifi_connections_and_start_hotspot,
    forget_current_wifi_and_start_hotspot,
    wifi_status,
)


DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 47831
WIFI_CHANGE_DELAY_SECONDS = 5.0
SYSTEM_ACTION_DELAY_SECONDS = 3.0


def pace_downloads(
    audiobook_pace: Callable[[], float | None] | None = None,
    tv_reader: Callable[[], object] = tv_activity.read,
    clock: Callable[[], float] = time.monotonic,
    recheck_seconds: float = 2.0,
) -> Callable[[], float | None]:
    """The speed limit for downloads: a trickle while a game or video plays, else what the audiobook pacing says."""
    inner = audiobook_pace if audiobook_pace is not None else pace_while_playing()
    checked_at: float | None = None
    tv_busy = False

    def pace() -> float | None:
        nonlocal checked_at, tv_busy
        now = clock()
        if checked_at is None or now - checked_at >= recheck_seconds:
            tv_busy = tv_reader() is not None
            checked_at = now
        return TV_BUSY_DOWNLOAD_BYTES_PER_SECOND if tv_busy else inner()

    return pace


DOWNLOADS = DownloadManager(pace=pace_downloads())
MEDIA_SERVERS = {
    "jellyfin": JellyfinWeb(VideoDownloads(pace=pace_downloads())),
    "navidrome": NavidromeWeb(MusicDownloads(pace=pace_downloads())),
}
# The display service normally powers the player off a few seconds after it sees the web
# request. This is the backup if it is not running.
WEB_SHUTDOWN_FALLBACK_SECONDS = 12.0
PLAYER_EVENT_POLL_SECONDS = 0.25
PLAYER_EVENT_TIME_SECONDS = 1.0
PLAYER_EVENT_HEARTBEAT_SECONDS = 10.0
MAX_POST_BODY_BYTES = 64 * 1024
CSRF_HEADER_NAME = "X-CSRF-Token"
# Game and video uploads are streamed to disk in pieces this size; a file is never held in memory.
UPLOAD_CHUNK_BYTES = 256 * 1024
# A browser that sends nothing for this long is dropped, so a stalled upload cannot hold a thread forever.
UPLOAD_SOCKET_TIMEOUT_SECONDS = 60.0
# When an upload is refused before its body is read, up to this much of it is read and thrown away so the
# browser can still see the reason instead of a reset connection.
UPLOAD_DRAIN_LIMIT_BYTES = 1024 * 1024
# While a game or video plays the page stays up (so the player can be controlled remotely at all times) but refuses
# these heavy jobs, which would make it stutter. Everything else, including Reboot, Shut down and Stop, still works.
# The paths answered with JSON (their page script reads it) are listed apart from those answered with a page.
TV_BUSY_REFUSED_POSTS = frozenset(
    {
        "/offline/download",
        "/offline/clean-now",
        "/media/play",
        "/jellyfin/download",
        "/navidrome/download",
        "/bluetooth/pairing/start",
        "/bluetooth/pair",
        "/bluetooth/test/start",
        "/bluetooth/mapping/start",
    }
)
TV_BUSY_JSON_POSTS = frozenset({"/media/play", "/jellyfin/download", "/navidrome/download"})
# A download that was already running when the game or video began crawls instead of stopping.
TV_BUSY_DOWNLOAD_BYTES_PER_SECOND = 16 * 1024
UPLOAD_DRAIN_TIMEOUT_SECONDS = 1.0
# Downloads of stored games, videos and audio are sent in pieces this size.
DOWNLOAD_CHUNK_BYTES = 64 * 1024
UPLOAD_TEMP_PREFIX = ".upload-"
UPLOAD_TEMP_SUFFIX = ".part"
_TV_UPLOAD_LOCK = threading.Lock()
ASSET_DIR = Path(__file__).resolve().parent / "assets"
# The pictures the pages use: URL path -> (file in assets/, content type). Nothing else in that folder is served.
PAGE_ASSETS = {
    "/assets/playbox-logo.svg": ("playbox-logo.svg", "image/svg+xml"),  # the cube and the word, in the page header
    "/assets/playbox-icon.svg": ("playbox-icon.svg", "image/svg+xml"),  # the cube alone, the browser tab's icon
}


PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="playbox-csrf-token" content="{csrf_token}">
  <title>playBOX</title>
  <link rel="icon" type="image/svg+xml" href="/assets/playbox-icon.svg">
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      margin: 0;
      min-height: 100vh;
      background: #edf1ef;
      color: #1f292b;
    }}
    main {{
      width: min(92vw, 780px);
      margin: 28px auto 48px;
    }}
    .app-header {{
      display: flex;
      justify-content: space-between;
      gap: 24px;
      align-items: center;
      padding: 0 2px;
    }}
    .app-brand {{
      display: flex;
      align-items: center;
      gap: 14px;
      min-width: 0;
    }}
    .app-logo {{
      display: block;
      width: auto;
      height: 54px;
      max-width: 100%;
    }}
    .app-intro {{
      max-width: 500px;
      margin: 0;
      font-size: 0.95rem;
    }}
    .tabs {{
      display: flex;
      gap: 4px;
      margin-top: 22px;
      padding: 4px;
      overflow-x: auto;
      border: 1px solid #cfd9d6;
      border-radius: 8px;
      background: #f8faf9;
      scrollbar-width: none;
    }}
    .tabs::-webkit-scrollbar {{ display: none; }}
    .tab-button {{
      width: auto;
      min-width: 68px;
      min-height: 42px;
      flex: 1 0 auto;
      margin: 0;
      padding: 8px 4px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: #586467;
      font-size: 0.8rem;
      font-weight: 750;
      cursor: pointer;
    }}
    .tab-button:hover {{
      background: #e9efed;
      color: #1f292b;
    }}
    .tab-button.is-active {{
      background: #234f50;
      color: #fff;
      box-shadow: 0 2px 7px rgba(26, 58, 59, 0.2);
    }}
    .tab-button:focus-visible,
    button:focus-visible,
    input:focus-visible,
    select:focus-visible {{
      outline: 3px solid #e8ad55;
      outline-offset: 2px;
    }}
    .tab-panel {{
      margin-top: 14px;
    }}
    .tab-panel[hidden] {{
      display: none;
    }}
    .connection-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }}
    .card {{
      background: #fff;
      border: 1px solid #d7dfdc;
      border-radius: 8px;
      padding: 24px;
      margin: 0;
      box-shadow: 0 10px 28px rgba(30, 49, 48, 0.09);
    }}
    h1 {{ margin: 0; font-size: 1.75rem; line-height: 1.15; }}
    h2 {{ margin: 0 0 14px; font-size: 1.05rem; }}
    p {{ color: #5d686b; line-height: 1.45; }}
    label {{ display: block; margin-top: 16px; font-weight: 700; }}
    input {{
      box-sizing: border-box;
      width: 100%;
      min-height: 44px;
      margin-top: 6px;
      padding: 8px 10px;
      border: 1px solid #b9c5c2;
      border-radius: 6px;
      font: inherit;
    }}
    button {{
      width: 100%;
      min-height: 48px;
      margin-top: 22px;
      border: 0;
      border-radius: 6px;
      background: #2e7d79;
      color: #fff;
      font: inherit;
      font-weight: 800;
      cursor: pointer;
    }}
    button:hover {{
      background: #256c68;
    }}
    button:disabled {{
      cursor: wait;
      opacity: 0.65;
    }}
    .playback-form button {{
      margin-top: 12px;
    }}
    .volume-form {{
      margin-top: 12px;
      display: grid;
      grid-template-columns: 28px 1fr 52px;
      gap: 10px;
      align-items: center;
    }}
    .volume-icon {{
      color: #20242a;
      font-size: 1.2rem;
      text-align: center;
      line-height: 1;
    }}
    .volume-percent {{
      color: #20242a;
      font-weight: 800;
      text-align: left;
      white-space: nowrap;
    }}
    .volume-slider {{
      padding: 0;
      margin-top: 0;
      min-height: 44px;
      border: 0;
      border-radius: 0;
      accent-color: #2e7d79;
    }}
    .message {{
      padding: 12px;
      border-radius: 6px;
      margin: 16px 0 0;
      background: #eef7f5;
      color: #164b47;
    }}
    .error {{
      background: #fbebeb;
      color: #842020;
    }}
    .tv-banner {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 12px;
      justify-content: space-between;
      background: #fff4d6;
      color: #5a4300;
      border: 1px solid #e8cf86;
    }}
    .tv-banner[hidden] {{
      display: none;
    }}
    .tv-banner form {{
      margin: 0;
    }}
    .tv-banner button {{
      margin: 0;
    }}
    body:not(.tv-busy) .tv-busy-note {{
      display: none;
    }}
    body.tv-busy [data-tv-heavy] {{
      opacity: 0.45;
      pointer-events: none;
    }}
    .hint {{
      font-size: 0.92rem;
    }}
    .settings-list {{
      margin-top: 12px;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      overflow: hidden;
    }}
    .settings-row {{
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 16px;
      align-items: center;
      padding: 12px;
      border-top: 1px solid #dfe6e3;
    }}
    .settings-row:first-child {{ border-top: 0; }}
    .setting-name {{
      font-weight: 800;
    }}
    .setting-state {{
      color: #59616d;
      font-size: 0.88rem;
      margin-top: 3px;
    }}
    .toggle-form {{
      margin: 0;
    }}
    .toggle-button {{
      position: relative;
      width: 54px;
      height: 30px;
      min-height: 30px;
      margin: 0;
      padding: 0;
      display: block;
      box-sizing: border-box;
      border-radius: 999px;
      background: #a9aea9;
      overflow: hidden;
    }}
    .toggle-button::after {{
      content: "";
      position: absolute;
      top: 4px;
      left: 4px;
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background: #fff;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.28);
    }}
    .toggle-button.is-on {{
      background: #2e7d79;
    }}
    .toggle-button.is-on::after {{
      left: 28px;
    }}
    .select-form {{
      display: flex;
      gap: 8px;
      align-items: center;
      margin: 0;
    }}
    .select-form button,
    .quiet-password-forms button {{
      margin-top: 0;
    }}
    .settings-select {{
      min-width: 150px;
      border: 1px solid #d8d0c5;
      border-radius: 8px;
      padding: 8px 10px;
      background: #fff;
      color: #1f2933;
      font: inherit;
    }}
    .screen-saver-settings-form {{
      grid-column: 1 / -1;
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 0.8fr) auto;
      gap: 8px;
      align-items: end;
      margin: 2px 0 0;
    }}
    .screen-saver-settings-form label {{
      margin: 0;
      color: #59616d;
      font-size: 0.82rem;
    }}
    .screen-saver-settings-form .settings-select {{
      width: 100%;
      min-width: 0;
      margin-top: 4px;
    }}
    .settings-number {{
      width: 76px;
      min-height: 38px;
      margin: 0;
      padding: 7px 8px;
    }}
    .sleep-timer-content {{
      min-width: 0;
    }}
    .sleep-timer-duration-form {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin: 10px 0 0;
      color: #59616d;
      font-size: 0.88rem;
    }}
    .sleep-timer-duration-form .settings-number {{
      width: 68px;
    }}
    .small-button {{
      width: auto;
      min-height: 36px;
      padding: 8px 12px;
      border-radius: 8px;
      white-space: nowrap;
    }}
    .secondary {{
      background: #e8eeec;
      color: #20242a;
    }}
    .secondary:hover {{
      background: #dce6e2;
    }}
    .podcast-form {{
      margin-top: 12px;
    }}
    .podcast-table {{
      display: grid;
      gap: 10px;
    }}
    .podcast-row {{
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 10px;
      align-items: end;
      padding: 10px;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      background: #f8faf9;
    }}
    .podcast-row input {{
      margin-top: 0;
    }}
    .podcast-meta {{
      color: #59616d;
      font-size: 0.84rem;
      margin-top: 5px;
    }}
    .podcast-actions {{
      display: flex;
      gap: 10px;
      align-items: center;
      justify-content: space-between;
      margin-top: 12px;
    }}
    .podcast-actions button {{
      margin-top: 0;
    }}
    .podcast-save-button {{
      width: auto;
      min-width: 132px;
    }}
    .system-actions {{
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      overflow: hidden;
    }}
    .system-version {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: 16px;
      margin-bottom: 16px;
      padding: 14px 16px;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      background: #f8faf9;
    }}
    .system-version-label {{
      color: #59616d;
      font-size: 0.9rem;
    }}
    .system-version-number {{
      display: block;
      margin-top: 2px;
      font-size: 1.05rem;
    }}
    .system-action {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 14px;
      align-items: center;
      padding: 16px;
      border-top: 1px solid #dfe6e3;
    }}
    .system-action:first-child {{
      border-top: 0;
    }}
    .system-action h3 {{
      margin: 0;
      font-size: 1rem;
    }}
    .system-action p {{
      margin: 5px 0 0;
      font-size: 0.9rem;
    }}
    .system-action > button {{
      width: auto;
      min-width: 112px;
      min-height: 40px;
      margin: 0;
      padding: 8px 14px;
    }}
    .danger-button {{
      background: #a33a3a;
    }}
    .danger-button:hover {{
      background: #872f2f;
    }}
    .confirmation-panel {{
      grid-column: 1 / -1;
      padding: 14px;
      border: 1px solid #e5c6c6;
      border-radius: 6px;
      background: #fff7f7;
    }}
    .confirmation-panel[hidden] {{
      display: none;
    }}
    .confirmation-panel strong {{
      display: block;
    }}
    .confirmation-actions {{
      display: flex;
      justify-content: flex-end;
      gap: 8px;
      margin-top: 12px;
    }}
    .confirmation-actions form {{
      margin: 0;
    }}
    .confirmation-actions button {{
      width: auto;
      min-width: 96px;
      min-height: 38px;
      margin: 0;
      padding: 8px 12px;
    }}
    .sr-only {{
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }}
    .status {{
      display: grid;
      grid-template-columns: 1fr;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      overflow: hidden;
    }}
    .status-row {{
      display: grid;
      grid-template-columns: minmax(140px, 180px) minmax(0, 1fr);
      gap: 16px;
      align-items: start;
      padding: 14px 16px;
      border-top: 1px solid #dfe6e3;
    }}
    .status-row:first-child {{ border-top: 0; }}
    .status-row:last-child {{
      padding: 16px;
    }}
    .status-label {{
      color: #59616d;
      font-size: 0.88rem;
    }}
    .status-value {{
      min-width: 0;
      overflow-wrap: anywhere;
    }}
    .status-value strong {{
      font-weight: 800;
    }}
    .now-playing-title {{
      font-weight: 800;
    }}
    .now-playing-meta {{
      color: #59616d;
      font-size: 0.92rem;
      margin-top: 4px;
    }}
    .card-form .settings-select {{
      width: 100%;
      min-height: 44px;
      margin-top: 6px;
    }}
    .hours-status {{
      margin: 0 0 4px;
      padding: 10px 12px;
      border-radius: 6px;
      background: #eef7f5;
      color: #164b47;
      font-weight: 700;
    }}
    .hours-master {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin-top: 14px;
    }}
    .hours-master input,
    .hours-day input {{
      width: 22px;
      min-height: 22px;
      margin: 0;
      flex: 0 0 auto;
    }}
    .quiet-password-forms {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
    }}
    .quiet-password-forms form {{
      margin: 0;
    }}
    .quiet-password-input {{
      width: 8em;
    }}
    .hours-list {{
      margin-top: 12px;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      overflow: hidden;
    }}
    .hours-row {{
      display: grid;
      grid-template-columns: 150px 1fr;
      gap: 12px;
      align-items: center;
      padding: 10px 12px;
      border-top: 1px solid #dfe6e3;
    }}
    .hours-row:first-child {{ border-top: 0; }}
    .hours-day {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin: 0;
    }}
    .hours-times {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      color: #59616d;
      font-size: 0.92rem;
    }}
    .hours-times input {{
      width: auto;
      min-height: 38px;
      margin: 0;
    }}
    .hours-row:has(.hours-day input:not(:checked)) .hours-times {{
      opacity: 0.45;
    }}
    .tv-heading {{
      margin: 20px 0 6px;
      font-size: 0.95rem;
    }}
    .tv-upload {{
      margin-top: 14px;
      padding: 4px 14px 14px;
      border: 1px solid #dfe6e3;
      border-radius: 8px;
      background: #f8faf9;
    }}
    .tv-row > div {{
      min-width: 0;
      overflow-wrap: anywhere;
    }}
    .tv-file {{
      margin-top: 12px;
    }}
    .tv-file-name {{
      font-weight: 700;
      overflow-wrap: anywhere;
    }}
    .tv-file progress {{
      display: block;
      width: 100%;
      height: 12px;
      margin-top: 4px;
      accent-color: #2e7d79;
    }}
    .hidden {{ display: none; }}
    .ok {{ color: #176c4f; }}
    .bad {{ color: #9b2c2c; }}
    code {{ background: #f1f1f1; padding: 2px 4px; border-radius: 4px; overflow-wrap: anywhere; }}
    @media (max-width: 680px) {{
      main {{
        width: min(94vw, 520px);
        margin-top: 20px;
      }}
      .app-header {{
        display: block;
      }}
      .app-intro {{
        margin-top: 8px;
      }}
      .connection-grid {{
        grid-template-columns: 1fr;
      }}
      .card {{
        padding: 18px;
      }}
      .status {{
        grid-template-columns: 1fr;
      }}
      .status-row,
      .status-row:first-child {{
        grid-template-columns: 1fr;
        gap: 3px;
        border-top: 1px solid #dfe6e3;
      }}
      .status-row:first-child {{
        border-top: 0;
      }}
      .screen-saver-settings-form {{
        grid-template-columns: 1fr;
      }}
      .podcast-row {{
        grid-template-columns: 1fr;
      }}
      .hours-row {{
        grid-template-columns: 1fr;
        gap: 6px;
      }}
      .hours-times {{
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
        gap: 8px;
      }}
      .hours-times > span:first-child {{
        grid-column: 1 / -1;
      }}
      .hours-times input {{
        width: 100%;
        min-width: 0;
      }}
      .podcast-row .small-button {{
        width: 100%;
      }}
      .system-action {{
        grid-template-columns: 1fr;
      }}
      .system-action > button {{
        width: 100%;
      }}
      .system-version {{
        grid-template-columns: 1fr;
      }}
      .confirmation-actions {{
        display: grid;
        grid-template-columns: 1fr 1fr;
      }}
      .confirmation-actions button {{
        width: 100%;
      }}
    }}
    {extra_css}
  </style>
</head>
<body{body_class}>
  <main>
    <header class="app-header">
      <div class="app-brand">
        <h1><img class="app-logo" src="/assets/playbox-logo.svg" width="205" height="54" alt="playBOX"></h1>
      </div>
    </header>
    {message}
    {tv_banner}
    <nav class="tabs" role="tablist" aria-label="Player administration">
      <button class="tab-button is-active" id="tab-overview" type="button" role="tab" aria-selected="true" aria-controls="panel-overview" data-tab-target="overview">Overview</button>
      <button class="tab-button" id="tab-parental" type="button" role="tab" aria-selected="false" aria-controls="panel-parental" tabindex="-1" data-tab-target="parental">Parental controls</button>
      <button class="tab-button" id="tab-cards" type="button" role="tab" aria-selected="false" aria-controls="panel-cards" tabindex="-1" data-tab-target="cards">Cards</button>
      <button class="tab-button" id="tab-media" type="button" role="tab" aria-selected="false" aria-controls="panel-media" tabindex="-1" data-tab-target="media">Manage media</button>
      <button class="tab-button" id="tab-bluetooth" type="button" role="tab" aria-selected="false" aria-controls="panel-bluetooth" tabindex="-1" data-tab-target="bluetooth">Bluetooth</button>
      <button class="tab-button" id="tab-system" type="button" role="tab" aria-selected="false" aria-controls="panel-system" tabindex="-1" data-tab-target="system">System</button>
    </nav>
    <div class="tab-panel" id="panel-overview" role="tabpanel" aria-labelledby="tab-overview" data-tab-panel="overview">
      {status_panel}
    </div>
    <div class="tab-panel" id="panel-parental" role="tabpanel" aria-labelledby="tab-parental" data-tab-panel="parental" hidden>
      {sound_card}
      {hours_card}
      {quiet_password_card}
    </div>
    <div class="tab-panel" id="panel-cards" role="tabpanel" aria-labelledby="tab-cards" data-tab-panel="cards" hidden>
      {cards_card}
    </div>
    <div class="tab-panel" id="panel-media" role="tabpanel" aria-labelledby="tab-media" data-tab-panel="media" hidden>
      {manage_media}
    </div>
    <div class="tab-panel" id="panel-bluetooth" role="tabpanel" aria-labelledby="tab-bluetooth" data-tab-panel="bluetooth" hidden>
      {bluetooth_panel}
    </div>
    <div class="tab-panel" id="panel-system" role="tabpanel" aria-labelledby="tab-system" data-tab-panel="system" hidden>
      {wifi_card}
      {system_card}
      {battery_card}
      {auto_clean_card}
    </div>
  </main>
  <script>
    var volumeSlider = document.querySelector("[data-volume-slider]");
    var volumePercent = document.querySelector("[data-volume-percent]");
    var playbackForm = document.querySelector("[data-playback-form]");
    var podcastRows = document.querySelector("[data-podcast-rows]");
    var addPodcastRowButton = document.querySelector("[data-add-podcast-row]");
    var tabButtons = document.querySelectorAll("[data-tab-target]");
    var tabPanels = document.querySelectorAll("[data-tab-panel]");
    var confirmationTriggers = document.querySelectorAll("[data-confirm-trigger]");
    var confirmationPanels = document.querySelectorAll("[data-confirm-panel]");
    var volumeTimer = null;
    var latestPlayerStatus = null;
    var pendingPlaybackAction = null;
    var sseStatusReceived = false;
    var sseFallbackTimer = null;
    var fallbackPollTimer = null;
    var tabStorageKey = "playbox-admin-tab";
    var csrfToken = document.querySelector('meta[name="playbox-csrf-token"]').getAttribute("content");
    function tabExists(tabName) {{
      return Boolean(document.querySelector('[data-tab-target="' + tabName + '"]'));
    }}
    function activateTab(tabName, moveFocus) {{
      if (!tabExists(tabName)) {{
        tabName = "overview";
      }}
      tabButtons.forEach(function(button) {{
        var active = button.getAttribute("data-tab-target") === tabName;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-selected", active ? "true" : "false");
        button.setAttribute("tabindex", active ? "0" : "-1");
        if (active && moveFocus) {{
          button.focus();
        }}
      }});
      tabPanels.forEach(function(panel) {{
        panel.hidden = panel.getAttribute("data-tab-panel") !== tabName;
      }});
      try {{
        window.localStorage.setItem(tabStorageKey, tabName);
      }} catch (error) {{}}
    }}
    var tabAliases = {{offline: "media", games: "media", settings: "media", connections: "system", hours: "parental", podcasts: "media"}};
    var defaultTab = "{default_tab}";
    function savedTab() {{
      var saved = "";
      try {{
        saved = window.localStorage.getItem(tabStorageKey) || "";
      }} catch (error) {{}}
      return tabAliases[saved] || saved || defaultTab;
    }}
    tabButtons.forEach(function(button, index) {{
      button.addEventListener("click", function() {{
        activateTab(button.getAttribute("data-tab-target"), false);
      }});
      button.addEventListener("keydown", function(event) {{
        var nextIndex = index;
        if (event.key === "ArrowRight") {{
          nextIndex = (index + 1) % tabButtons.length;
        }} else if (event.key === "ArrowLeft") {{
          nextIndex = (index - 1 + tabButtons.length) % tabButtons.length;
        }} else if (event.key === "Home") {{
          nextIndex = 0;
        }} else if (event.key === "End") {{
          nextIndex = tabButtons.length - 1;
        }} else {{
          return;
        }}
        event.preventDefault();
        activateTab(tabButtons[nextIndex].getAttribute("data-tab-target"), true);
      }});
    }});
    activateTab(savedTab(), false);
    function closeConfirmation(panelName, restoreFocus) {{
      var panel = document.querySelector('[data-confirm-panel="' + panelName + '"]');
      var trigger = document.querySelector('[data-confirm-trigger="' + panelName + '"]');
      if (panel) {{
        panel.hidden = true;
      }}
      if (trigger) {{
        trigger.setAttribute("aria-expanded", "false");
        if (restoreFocus) {{
          trigger.focus();
        }}
      }}
    }}
    confirmationTriggers.forEach(function(trigger) {{
      trigger.addEventListener("click", function() {{
        var panelName = trigger.getAttribute("data-confirm-trigger");
        confirmationPanels.forEach(function(panel) {{
          closeConfirmation(panel.getAttribute("data-confirm-panel"), false);
        }});
        var panel = document.querySelector('[data-confirm-panel="' + panelName + '"]');
        if (!panel) {{
          return;
        }}
        panel.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        var cancelButton = panel.querySelector("[data-confirm-cancel]");
        if (cancelButton) {{
          cancelButton.focus();
        }}
      }});
    }});
    document.querySelectorAll("[data-confirm-cancel]").forEach(function(button) {{
      button.addEventListener("click", function() {{
        var panel = button.closest("[data-confirm-panel]");
        if (panel) {{
          closeConfirmation(panel.getAttribute("data-confirm-panel"), true);
        }}
      }});
    }});
    function encodeForm(fields) {{
      var parts = [];
      for (var key in fields) {{
        if (Object.prototype.hasOwnProperty.call(fields, key)) {{
          parts.push(encodeURIComponent(key) + "=" + encodeURIComponent(fields[key]));
        }}
      }}
      return parts.join("&");
    }}
    function postPlayer(fields, callback) {{
      var request = new XMLHttpRequest();
      fields["{csrf_field_name}"] = csrfToken;
      request.open("POST", "/player", true);
      request.setRequestHeader("Content-Type", "application/x-www-form-urlencoded");
      request.setRequestHeader("X-Requested-With", "fetch");
      request.onreadystatechange = function() {{
        if (request.readyState === 4 && callback) {{
          callback(request.status);
        }}
      }};
      request.send(encodeForm(fields));
    }}
    function sendVolume(value) {{
      postPlayer({{action: "volume", volume: value}});
    }}
    var tvBusyText = "";
    function applyTvState(tv) {{
      var busy = !!(tv && tv.kind);
      tvBusyText = busy ? (tv.busy || tv.text || "") : "";
      document.body.classList.toggle("tv-busy", busy);
      var banner = document.querySelector("[data-tv-banner]");
      if (banner) {{
        banner.hidden = !busy;
        var text = banner.querySelector("[data-tv-banner-text]");
        if (text && busy) {{
          text.textContent = tv.text || "Something is playing on the TV.";
        }}
      }}
    }}
    function applyPlayerStatus(status) {{
      applyTvState(status.tv);
      latestPlayerStatus = status;
      var playerContainer = document.querySelector("[data-now-playing]");
      var title = document.querySelector("[data-now-playing-title]");
      var meta = document.querySelector("[data-now-playing-meta]");
      var actionInput = document.querySelector("[data-playback-action]");
      var actionButton = document.querySelector("[data-playback-button]");
      var playbackForm = document.querySelector("[data-playback-form]");
      var volumeForm = document.querySelector("[data-volume-form]");
      if (!status.hasSession) {{
        pendingPlaybackAction = null;
        if (playerContainer) {{
          playerContainer.setAttribute("data-has-session", "0");
        }}
        if (title) {{
          title.textContent = "Nothing playing";
        }}
        if (meta) {{
          meta.textContent = "";
        }}
        if (playbackForm) {{
          playbackForm.classList.add("hidden");
        }}
        if (volumeForm) {{
          volumeForm.classList.add("hidden");
        }}
        return;
      }}
      if (playerContainer) {{
        playerContainer.setAttribute("data-has-session", "1");
      }}
      if (playbackForm) {{
        playbackForm.classList.remove("hidden");
      }}
      if (volumeForm) {{
        volumeForm.classList.remove("hidden");
      }}
      if (title) {{
        title.textContent = status.title;
      }}
      renderLivePlayerTime();
      if (actionInput && actionButton) {{
        if (pendingPlaybackAction) {{
          var pendingReached = pendingPlaybackAction === "play" ? status.isPlaying : !status.isPlaying;
          if (pendingReached) {{
            pendingPlaybackAction = null;
            actionButton.disabled = false;
          }}
        }}
        if (pendingPlaybackAction) {{
          actionButton.disabled = true;
          actionButton.textContent = pendingPlaybackAction === "play" ? "Playing..." : "Pausing...";
        }} else {{
          actionInput.value = status.isPlaying ? "pause" : "play";
          actionButton.textContent = status.isPlaying ? "Pause" : "Play";
          actionButton.disabled = false;
        }}
      }}
      if (volumeSlider && volumePercent && document.activeElement !== volumeSlider) {{
        volumeSlider.value = status.volumePercent;
        volumePercent.textContent = status.volumePercent + "%";
      }}
    }}
    function twoDigit(value) {{
      value = String(value);
      return value.length < 2 ? "0" + value : value;
    }}
    function formatDuration(seconds) {{
      seconds = Math.max(0, Math.floor(seconds || 0));
      var hours = Math.floor(seconds / 3600);
      var minutes = Math.floor((seconds % 3600) / 60);
      var secs = seconds % 60;
      if (hours) {{
        return hours + ":" + twoDigit(minutes) + ":" + twoDigit(secs);
      }}
      return minutes + ":" + twoDigit(secs);
    }}
    function liveTimeInfo(status) {{
      var currentTime = Number(status.currentTime || 0);
      var duration = Number(status.duration || 0);
      if (status.isPlaying) {{
        var updatedAt = Number(status.updatedAt || 0);
        if (updatedAt > 0) {{
          currentTime += Math.max(0, Date.now() / 1000 - updatedAt);
        }}
      }}
      if (duration > 0) {{
        currentTime = Math.min(currentTime, duration);
        return formatDuration(currentTime) + " / " + formatDuration(duration);
      }}
      return formatDuration(currentTime);
    }}
    function renderLivePlayerTime() {{
      var meta = document.querySelector("[data-now-playing-meta]");
      if (!meta || !latestPlayerStatus || !latestPlayerStatus.hasSession) {{
        return;
      }}
      meta.textContent = latestPlayerStatus.state + " · " + liveTimeInfo(latestPlayerStatus);
    }}
    function setPendingPlayback(action) {{
      var actionInput = document.querySelector("[data-playback-action]");
      var actionButton = document.querySelector("[data-playback-button]");
      pendingPlaybackAction = action;
      if (actionInput && actionButton) {{
        actionButton.disabled = true;
        actionButton.textContent = action === "play" ? "Playing..." : "Pausing...";
      }}
    }}
    function refreshPlayerStatus() {{
      var request = new XMLHttpRequest();
      request.open("GET", "/player/status?_=" + Date.now(), true);
      request.onreadystatechange = function() {{
        if (request.readyState !== 4) {{
          return;
        }}
        if (request.status >= 200 && request.status < 300) {{
          try {{
            var status = JSON.parse(request.responseText);
            applyPlayerStatus(status);
          }} catch (error) {{}}
        }}
      }};
      request.send();
    }}
    function startFallbackPolling() {{
      if (fallbackPollTimer) {{
        return;
      }}
      fallbackPollTimer = window.setInterval(refreshPlayerStatus, 1000);
      refreshPlayerStatus();
    }}
    function startPlayerEventStream() {{
      if (!window.EventSource) {{
        startFallbackPolling();
        return false;
      }}
      try {{
        var source = new EventSource("/player/events");
        source.onmessage = function(event) {{
          try {{
            applyPlayerStatus(JSON.parse(event.data));
            sseStatusReceived = true;
            if (sseFallbackTimer) {{
              window.clearTimeout(sseFallbackTimer);
              sseFallbackTimer = null;
            }}
          }} catch (error) {{
            // Keep the fallback polling running.
          }}
        }};
        source.onerror = function() {{
          if (sseFallbackTimer) {{
            window.clearTimeout(sseFallbackTimer);
          }}
          sseFallbackTimer = window.setTimeout(function() {{
            if (!sseStatusReceived) {{
              startFallbackPolling();
            }}
          }}, 4000);
        }};
        return true;
      }} catch (error) {{
        startFallbackPolling();
        return false;
      }}
    }}
    function sendPlayerAction(action) {{
      postPlayer({{action: action}}, function() {{
          window.setTimeout(refreshPlayerStatus, 250);
          window.setTimeout(refreshPlayerStatus, 750);
      }});
    }}
    function addPodcastRow(value) {{
      if (!podcastRows) {{
        return;
      }}
      var row = document.createElement("div");
      row.className = "podcast-row";
      var inputWrap = document.createElement("div");
      var input = document.createElement("input");
      input.name = "podcast_url";
      input.type = "url";
      input.placeholder = "https://podcasts.apple.com/...";
      input.value = value || "";
      var meta = document.createElement("div");
      meta.className = "podcast-meta";
      meta.textContent = "Paste a show link from podcasts.apple.com";
      var remove = document.createElement("button");
      remove.className = "small-button secondary";
      remove.type = "button";
      remove.textContent = "Remove";
      remove.setAttribute("data-remove-podcast-row", "1");
      inputWrap.appendChild(input);
      inputWrap.appendChild(meta);
      row.appendChild(inputWrap);
      row.appendChild(remove);
      podcastRows.appendChild(row);
      attachPodcastRemoveButtons();
      input.focus();
    }}
    function attachPodcastRemoveButtons() {{
      var buttons = document.querySelectorAll("[data-remove-podcast-row]");
      buttons.forEach(function(button) {{
        if (button.getAttribute("data-bound") === "1") {{
          return;
        }}
        button.setAttribute("data-bound", "1");
        button.addEventListener("click", function() {{
          var row = button.closest(".podcast-row");
          if (row) {{
            row.remove();
          }}
          if (podcastRows && !podcastRows.querySelector(".podcast-row")) {{
            addPodcastRow("");
          }}
        }});
      }});
    }}
    if (playbackForm) {{
      playbackForm.addEventListener("submit", function(event) {{
        event.preventDefault();
        var actionInput = document.querySelector("[data-playback-action]");
        var actionButton = document.querySelector("[data-playback-button]");
        if (!actionInput) {{
          return;
        }}
        setPendingPlayback(actionInput.value);
        sendPlayerAction(actionInput.value);
      }});
    }}
    if (volumeSlider && volumePercent) {{
      volumeSlider.addEventListener("input", function() {{
        volumePercent.textContent = volumeSlider.value + "%";
        window.clearTimeout(volumeTimer);
        volumeTimer = window.setTimeout(function() {{
          sendVolume(volumeSlider.value);
        }}, 120);
      }});
      volumeSlider.addEventListener("change", function() {{
        window.clearTimeout(volumeTimer);
        sendVolume(volumeSlider.value);
      }});
    }}
    if (addPodcastRowButton) {{
      addPodcastRowButton.addEventListener("click", function() {{
        addPodcastRow("");
      }});
    }}
    // An upload runs inside this page, so anything that reloads or leaves the page (Remove, Rename, a link, the back
    // button) cancels it and the player throws away the half-saved file. The browser asks first while one is running.
    window.addEventListener("beforeunload", function(event) {{
      if (window.playboxUploading) {{
        event.preventDefault();
        event.returnValue = "";
      }}
    }});
    function initTvUpload(tvBox) {{
    function addTvRow(name) {{
      var row = document.createElement("div");
      var title = document.createElement("div");
      var bar = document.createElement("progress");
      var note = document.createElement("div");
      row.className = "tv-file";
      title.className = "tv-file-name";
      title.textContent = name;
      bar.max = 100;
      bar.value = 0;
      note.className = "hint";
      row.appendChild(title);
      row.appendChild(bar);
      row.appendChild(note);
      tvBox.querySelector("[data-tv-progress]").appendChild(row);
      return {{bar: bar, note: note}};
    }}
    function uploadTvFile(file, kind, system, done) {{
      var row = addTvRow(file.name);
      var limit = Number(tvBox.getAttribute("data-max-" + kind));
      var spare = Number(tvBox.getAttribute("data-spare-" + kind));
      var request = new XMLHttpRequest();
      function finish(ok, text) {{
        row.note.textContent = text;
        row.note.className = ok ? "hint ok" : "hint bad";
        done(ok);
      }}
      if (document.body.classList.contains("tv-busy")) {{
        finish(false, tvBusyText || "Uploads are switched off while something plays on the TV.");
        return;
      }}
      if (file.size > limit) {{
        finish(false, "Too big: the size limits are listed above.");
        return;
      }}
      if (file.size > spare) {{
        finish(false, "Not enough free space on the player.");
        return;
      }}
      request.open("PUT", "/tv/upload?kind=" + kind + "&system=" + encodeURIComponent(system) + "&name=" + encodeURIComponent(file.name), true);
      request.setRequestHeader("X-CSRF-Token", csrfToken);
      request.upload.onprogress = function(event) {{
        if (event.lengthComputable) {{
          row.bar.value = event.loaded * 100 / event.total;
          row.note.textContent = event.loaded < event.total ? Math.round(row.bar.value) + "%" : "Saving...";
        }}
      }};
      request.onload = function() {{
        var reply = {{}};
        try {{
          reply = JSON.parse(request.responseText);
        }} catch (error) {{}}
        var ok = request.status === 200 && reply.ok === true;
        row.bar.value = ok ? 100 : 0;
        if (ok) {{
          tvBox.setAttribute("data-spare-" + kind, spare - file.size);
        }}
        finish(ok, reply.message || "The player did not accept the file (error " + request.status + ").");
      }};
      request.onerror = function() {{
        finish(false, "The connection to the player was lost.");
      }};
      request.send(file);
    }}
    function startTvUploads() {{
      var picker = tvBox.querySelector("[data-tv-files]");
      var button = tvBox.querySelector("[data-tv-start]");
      var folderField = tvBox.querySelector("[data-tv-folder]");
      var where = folderField ? ["audio", folderField.value.trim()] : tvBox.querySelector("[data-tv-destination]").value.split(":");
      var files = Array.prototype.slice.call(picker.files);
      var failed = 0;
      if (!files.length) {{
        return;
      }}
      button.disabled = true;
      window.playboxUploading = true;
      (function next() {{
        var file = files.shift();
        if (file) {{
          uploadTvFile(file, where[0], where[1], function(ok) {{
            failed += ok ? 0 : 1;
            next();
          }});
          return;
        }}
        picker.value = "";
        button.disabled = false;
        window.playboxUploading = false;
        if (failed) {{
          tvBox.querySelector("[data-tv-done]").hidden = false;
        }} else {{
          window.setTimeout(function() {{ window.location.reload(); }}, 1000);
        }}
      }})();
    }}
      tvBox.querySelector("[data-tv-start]").addEventListener("click", startTvUploads);
    }}
    document.querySelectorAll("[data-tv-upload]").forEach(initTvUpload);
    {extra_js}
    attachPodcastRemoveButtons();
    startPlayerEventStream();
    refreshPlayerStatus();
    window.setInterval(renderLivePlayerTime, 1000);
  </script>
</body>
</html>
"""


HEALTH_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>playBOX health</title>
  <link rel="icon" type="image/svg+xml" href="/assets/playbox-icon.svg">
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      margin: 0;
      min-height: 100vh;
      background: #f3f0e8;
      color: #20242a;
      display: grid;
      place-items: center;
    }}
    main {{
      width: min(92vw, 560px);
      background: #fff;
      border: 1px solid #d9d3c7;
      border-radius: 8px;
      padding: 24px;
      box-shadow: 0 18px 48px rgba(0, 0, 0, 0.12);
    }}
    h1 {{ margin: 0 0 18px; font-size: 1.5rem; }}
    .health-logo {{ display: block; height: 46px; width: auto; max-width: 100%; margin-bottom: 14px; }}
    .row {{
      border-top: 1px solid #eee7dc;
      padding: 16px 0;
    }}
    .label {{
      color: #59616d;
      font-size: 0.92rem;
      margin-bottom: 4px;
    }}
    .value {{ font-size: 1.1rem; }}
    .value strong {{ font-weight: 800; }}
    .ok {{ color: #176c4f; }}
    .bad {{ color: #9b2c2c; }}
    code {{ background: #f1f1f1; padding: 2px 4px; border-radius: 4px; overflow-wrap: anywhere; }}
  </style>
</head>
<body>
  <main>
    <img class="health-logo" src="/assets/playbox-logo.svg" width="175" height="46" alt="playBOX">
    <h1>Player health</h1>
    <div class="row">
      <div class="label">Wi-Fi</div>
      <div class="value {wifi_class}">{wifi_value}</div>
    </div>
    <div class="row">
      <div class="label">Audiobookshelf</div>
      <div class="value {abs_class}">{abs_value}</div>
    </div>
    <div class="row">
      <div class="label">Software Version</div>
      <div class="value"><strong>v{version}</strong></div>
    </div>
    <div class="row">
      <div class="label">Setup Page</div>
      <div class="value"><a href="/">Open setup</a></div>
    </div>
  </main>
</body>
</html>
"""


class SetupHandler(BaseHTTPRequestHandler):
    server_version = f"playBOX/{__version__}"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in PAGE_ASSETS:
            self.send_page_asset(path)
            return
        if path == "/player/events":
            self.send_player_events()
            return
        if path == "/player/status":
            self.send_player_status_json()
            return
        if path == "/health":
            self.send_health_page()
            return
        if path == "/cards/last-scan":
            uid, age, at = recent_scan_info()
            self.send_json({"uid": uid, "age": age, "at": at})
            return
        if path.startswith("/bluetooth/"):
            activity = tv_activity.read()
            if activity is not None:
                # Each of these asks the Bluetooth stack or the controller, and the page asks every second or so.
                self.send_json({"ok": False, "busy": True, "message": tv_activity.busy_message(activity)}, 409)
                return
            status, data = default_bluetooth_web().get(path)
            self.send_json(data, status)
            return
        server = MEDIA_SERVERS.get(path.split("/")[1])
        if server is not None:
            status, data = server.get(path, parse_qs(urlparse(self.path).query))
            self.send_json(data, status)
            return
        if path == "/media/download":
            activity = tv_activity.read()
            if activity is not None:
                self.send_request_error(409, tv_activity.busy_message(activity))
                return
            self.send_media_download(parse_qs(urlparse(self.path).query))
            return
        if path != "/":
            self.send_error(404)
            return
        self.send_page()

    def send_page_asset(self, path: str) -> None:
        file_name, content_type = PAGE_ASSETS[path]
        body = (ASSET_DIR / file_name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        # One handler object serves every request on a keep-alive connection, so the form cache
        # from an earlier POST must not leak into this one.
        self._post_fields = None
        path = urlparse(self.path).path
        handlers = {
            "/wifi": self.handle_wifi_post,
            "/wifi/forget": self.handle_forget_wifi_post,
            "/player": self.handle_player_post,
            "/settings/click": self.handle_click_setting_post,
            "/settings/max-volume": self.handle_max_volume_setting_post,
            "/settings/spoken-navigation": self.handle_spoken_navigation_setting_post,
            "/settings/library-order": self.handle_library_sort_setting_post,
            "/settings/screensaver": self.handle_screen_saver_setting_post,
            "/settings/sleep": self.handle_sleep_setting_post,
            "/podcasts": self.handle_podcasts_post,
            "/settings/nfc": self.handle_nfc_setting_post,
            "/settings/tv": self.handle_tv_setting_post,
            "/settings/hours": self.handle_hours_post,
            "/settings/quiet-password": self.handle_quiet_password_post,
            "/settings/battery": self.handle_battery_post,
            "/offline/download": self.handle_offline_download_post,
            "/offline/remove": self.handle_offline_remove_post,
            "/cards/save": self.handle_card_save_post,
            "/cards/delete": self.handle_card_delete_post,
            "/tv/delete": self.handle_tv_delete_post,
            "/bluetooth/pairing/start": self.handle_bluetooth_post,
            "/bluetooth/pairing/stop": self.handle_bluetooth_post,
            "/bluetooth/pair": self.handle_bluetooth_post,
            "/bluetooth/forget": self.handle_bluetooth_post,
            "/bluetooth/test/start": self.handle_bluetooth_post,
            "/bluetooth/test/stop": self.handle_bluetooth_post,
            "/bluetooth/mapping/start": self.handle_bluetooth_post,
            "/bluetooth/mapping/skip": self.handle_bluetooth_post,
            "/bluetooth/mapping/back": self.handle_bluetooth_post,
            "/bluetooth/mapping/finish": self.handle_bluetooth_post,
            "/bluetooth/mapping/save": self.handle_bluetooth_post,
            "/bluetooth/mapping/cancel": self.handle_bluetooth_post,
            "/bluetooth/mapping/reset": self.handle_bluetooth_post,
            "/bluetooth/mapping/layout": self.handle_bluetooth_post,
            "/media/play": self.handle_media_play_post,
            **{f"/{name}/{action}": self.handle_media_server_post for name, server in MEDIA_SERVERS.items() for action in server.posts},
            "/settings/auto-clean": self.handle_auto_clean_setting_post,
            "/offline/clean-now": self.handle_clean_now_post,
            "/media/remove-many": self.handle_media_remove_many_post,
            "/offline/remove-many": self.handle_offline_remove_many_post,
            "/media/rename": self.handle_media_rename_post,
            "/media/remove": self.handle_media_remove_post,
            "/tv/stop": self.handle_tv_stop_post,
            "/system/reboot": self.handle_system_reboot_post,
            "/system/shutdown": self.handle_system_shutdown_post,
            "/system/reset": self.handle_system_reset_post,
            "/login": self.handle_login_post,
        }
        handler = handlers.get(path)
        if handler is None:
            self.send_error(404)
            return

        fields = self.post_fields()
        if fields is None:
            return
        submitted_token = one(fields, CSRF_FIELD_NAME)
        if not submitted_token or not hmac.compare_digest(submitted_token, self.csrf_token()):
            self.send_csrf_error()
            return
        if path in TV_BUSY_REFUSED_POSTS:
            activity = tv_activity.read()
            if activity is not None:
                self.refuse_while_tv_busy(activity, as_json=path in TV_BUSY_JSON_POSTS or path.startswith("/bluetooth/"))
                return
        handler()

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/tv/upload":
            # Anything else answers PUT as it always has: not supported.
            self.send_error(501, "Unsupported method ('PUT')")
            return
        self.handle_tv_upload(parse_qs(parsed.query))

    def handle_tv_upload(self, query: dict[str, list[str]]) -> None:
        """Store one game or video sent as the raw body of a PUT, streamed to disk and renamed into place."""
        sock = getattr(self, "connection", None)
        previous_timeout = sock.gettimeout() if sock is not None else None
        try:
            if sock is not None:
                sock.settimeout(UPLOAD_SOCKET_TIMEOUT_SECONDS)
            try:
                status, message, name, unread = self.receive_tv_upload(query)
            except OSError:
                # The browser went away. Whatever was written has already been deleted.
                self.close_connection = True
                return
            except Exception as error:  # the browser always gets an answer, never a dropped connection
                print(f"Upload failed: {error!r}")
                status, message, name, unread = 500, "The player could not save the file.", "", 0
            if status != 200:
                if sock is not None:
                    sock.settimeout(UPLOAD_DRAIN_TIMEOUT_SECONDS)
                self.discard_request_body(unread)
            try:
                self.send_upload_result(status, status == 200, message, name, close=status != 200)
            except OSError:
                self.close_connection = True
        finally:
            if sock is not None:
                try:
                    sock.settimeout(previous_timeout)
                except OSError:
                    pass

    def receive_tv_upload(self, query: dict[str, list[str]]) -> tuple[int, str, str, int]:
        """Check the request, then stream its body. Returns (status, message, name, unread body bytes)."""
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else 0
        except ValueError:
            length = -1
        unread = max(length, 0)
        token = self.headers.get(CSRF_HEADER_NAME, "")
        expected = self.csrf_token()
        if not token or not expected or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
            return 403, "This page has expired. Reload the playBOX setup page, then try again.", "", unread
        if raw_length is None or self.headers.get("Transfer-Encoding"):
            return 411, "The upload must say how big it is (Content-Length).", "", 0
        if length < 0:
            return 400, "Invalid request length.", "", 0
        if length == 0:
            return 400, "That file is empty.", "", 0
        activity = tv_activity.read()
        if activity is not None:
            return 409, tv_activity.busy_message(activity), "", unread

        kind = one(query, "kind")
        system = one(query, "system")
        if kind == "audio":
            # Audio goes into the media folder; `system` carries the folder name (empty: a book of its own).
            allowed = AUDIO_EXTENSIONS
            try:
                destination = audio_upload_directory(system)
                name = safe_audio_name(one(query, "name"))
            except (MediaError, ValueError) as error:
                return 400, f"{error}. Use one of: {', '.join(sorted(allowed))}.", "", length
            limit = MAX_AUDIO_UPLOAD_BYTES
        else:
            try:
                destination = tv_catalog.upload_directory(kind, system)
                allowed = tv_catalog.allowed_extensions(kind, system)
            except ValueError as error:
                return 400, f"{error}. Choose NES, SNES, Arcade, Video or Audio.", "", length
            try:
                name = tv_catalog.safe_upload_name(one(query, "name"), allowed)
            except ValueError as error:
                return 400, f"{error}. Use one of: {', '.join(sorted(allowed))}.", "", length
            limit = tv_catalog.max_upload_bytes(kind)
        if length > limit:
            return 413, f"{name} is bigger than the {format_limit(limit)} allowed for this kind of file.", name, length
        if not tv_catalog.has_room_for(destination, length):
            auto_clean.make_room(needed_bytes=length)  # does nothing unless "free up space automatically" is on
        if not tv_catalog.has_room_for(destination, length):
            return (
                507,
                f"There is not enough free space on the player for {name}. "
                f"At least {format_limit(tv_catalog.MIN_FREE_BYTES_AFTER_UPLOAD)} must stay free.",
                name,
                length,
            )
        if not _TV_UPLOAD_LOCK.acquire(blocking=False):
            return 429, "Another upload is still running. Wait for it to finish, then try again.", name, length
        try:
            return self.store_tv_upload(destination, name, length)
        finally:
            _TV_UPLOAD_LOCK.release()

    def store_tv_upload(self, destination: Path, name: str, length: int) -> tuple[int, str, str, int]:
        created_folder = not destination.exists()
        try:
            make_owned_directory(destination)
            remove_stale_upload_files(destination)
            target = destination / name
            if target.exists() and not target.is_file():
                return 400, f"{name} is a folder on the player, not a file.", name, length
            replacing = target.exists()
            handle, temporary_name = tempfile.mkstemp(
                prefix=UPLOAD_TEMP_PREFIX, suffix=UPLOAD_TEMP_SUFFIX, dir=destination
            )
        except OSError as error:
            print(f"Upload could not start: {error}")
            return 500, f"The player could not make room for {name}.", name, length
        temporary = Path(temporary_name)
        remaining = length
        try:
            with os.fdopen(handle, "wb") as output:
                buffer = memoryview(bytearray(min(UPLOAD_CHUNK_BYTES, length)))
                while remaining:
                    count = self.rfile.readinto(buffer[: min(len(buffer), remaining)])
                    if not count:
                        raise ConnectionResetError("The browser stopped sending the file.")
                    output.write(buffer[:count])
                    remaining -= count
                output.flush()
                os.fsync(output.fileno())
            finalize_storage_file(temporary, 0o644)
            os.replace(temporary, target)
        except socket.timeout:
            return 408, f"The upload of {name} stalled and was stopped. Try again.", name, 0
        except OSError as error:
            if isinstance(error, ConnectionError):
                raise  # nobody is left to answer; the temporary file is removed below
            print(f"Upload failed: {error}")
            if error.errno == errno.ENOSPC:
                return 507, f"The player ran out of space while saving {name}.", name, remaining
            return 500, f"The player could not save {name}.", name, remaining
        finally:
            temporary.unlink(missing_ok=True)
            if created_folder:
                try:
                    destination.rmdir()  # a folder this upload made and then failed to fill is not left behind
                except OSError:
                    pass
        clear_size_cache()
        return 200, f"{'Replaced' if replacing else 'Added'} {name}.", name, 0

    def discard_request_body(self, remaining: int) -> None:
        """Read and drop a refused upload's unread body, up to a small limit, so the reply is not lost in a reset."""
        remaining = min(remaining, UPLOAD_DRAIN_LIMIT_BYTES)
        try:
            while remaining > 0:
                data = self.rfile.read(min(remaining, UPLOAD_CHUNK_BYTES))
                if not data:
                    return
                remaining -= len(data)
        except OSError:
            return

    def send_upload_result(self, status: int, ok: bool, message: str, name: str = "", close: bool = False) -> None:
        body = json.dumps({"ok": ok, "message": message, "name": name}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def refuse_while_tv_busy(self, activity: tv_activity.TvActivity, as_json: bool) -> None:
        message = tv_activity.busy_message(activity)
        if as_json:
            self.send_json({"ok": False, "busy": True, "message": message}, 409)
        else:
            self.send_page(message=html.escape(message), is_error=True)

    def handle_tv_stop_post(self) -> None:
        """The banner's Stop button: ask the display service to end the game or video on the TV."""
        activity = tv_activity.read()
        if activity is None:
            self.send_page(message="Nothing is playing on the TV.")
            return
        try:
            queue_web_player_command(tv_activity.STOP_COMMAND)
        except OSError:
            self.send_page(message="The player could not be reached. Try again in a moment.", is_error=True)
            return
        self.send_page(message=f"Stopping the {activity.noun}. The player goes back to its home screen in a moment.")

    def handle_tv_delete_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        kind = fields.get("kind", [""])[0]
        relative = fields.get("path", [""])[0]
        if not remove_stored_tv_file(kind, relative):
            self.send_page(message="That file is not stored on the player.", is_error=True)
            return
        self.redirect_home()

    def handle_bluetooth_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        flat = {name: values[0] for name, values in fields.items() if values}
        status, data = default_bluetooth_web().post(urlparse(self.path).path, flat)
        self.send_json(data, status)

    def handle_media_server_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        path = urlparse(self.path).path
        status, data = MEDIA_SERVERS[path.split("/")[1]].post(path, fields)
        self.send_json(data, status)

    def handle_media_rename_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        kind = one(fields, "kind")
        relative = fields.get("path", [""])[0]
        typed = fields.get("new_name", [""])[0]
        try:
            if kind in ("game", "video"):
                result = rename_tv_file(kind, relative, typed)
            elif kind == "audio":
                result = rename_local_audio(relative, typed)
            else:
                raise MediaError("Unknown kind of media.")
        except MediaError as error:
            self.send_page(message=html.escape(str(error)), is_error=True)
            return
        cards = result.cards_updated
        note = f" {cards} NFC card{'s' if cards != 1 else ''} now play{'' if cards != 1 else 's'} the new name." if cards else ""
        self.send_page(
            message=(
                f"Renamed {html.escape(Path(result.old_relative).name)} to "
                f"{html.escape(Path(result.new_relative).name)}.{note}"
            )
        )

    def handle_media_remove_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        kind = one(fields, "kind")
        relative = fields.get("path", [""])[0]
        if kind in ("game", "video"):
            removed = remove_stored_tv_file(kind, relative)
        elif kind == "audio":
            removed = remove_local_audio(relative)
        elif kind == "music":
            stored = music_store.load(relative)
            removed = music_store.remove(relative)
            relative = stored.title if stored is not None else relative
        else:
            removed = False
        if not removed:
            self.send_page(message="That is not stored on the player.", is_error=True)
            return
        self.send_page(message=f"Removed {html.escape(relative if kind == 'music' else Path(relative).name)} from the player.")

    def handle_media_play_post(self) -> None:
        """"Play now": ask the player (the display service) to start an item, as if its NFC card had been tapped."""
        fields = self.post_fields()
        if fields is None:
            return
        result = play_now.request_play(one(fields, "kind"), fields.get("target", [""])[0])
        self.send_json({"ok": bool(result.get("ok")), "message": str(result.get("message", ""))})

    def handle_auto_clean_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        enabled = None
        minimum = None
        if "enabled" in fields:
            enabled = one(fields, "enabled") == "1"
        if "min_free_gb" in fields:
            try:
                minimum = int(one(fields, "min_free_gb"))
            except ValueError:
                minimum = None
            if minimum not in AUTO_CLEAN_GB_CHOICES:
                self.send_page(message="Choose one of the amounts in the list.", is_error=True)
                return
        save_auto_clean_setting(enabled, minimum)
        self.redirect_home()

    def handle_clean_now_post(self) -> None:
        if self.post_fields() is None:
            return
        result = auto_clean.clean_now()
        removed = list(result.get("removed", []))
        if not removed:
            self.send_page(message="There were no finished downloads to remove.")
            return
        freed = format_file_size(int(result.get("freed_bytes", 0)))
        names = ", ".join(html.escape(str(title)) for title in removed[:5])
        more = f" and {len(removed) - 5} more" if len(removed) > 5 else ""
        self.send_page(
            message=f"Removed {len(removed)} finished book{'s' if len(removed) != 1 else ''} ({freed}): {names}{more}."
        )

    def handle_media_remove_many_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        kind = one(fields, "kind")
        removed, failed = remove_many(kind, fields.get("path", []))
        self.send_page(**self.bulk_result_message(removed, failed))

    def handle_offline_remove_many_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        stored = scan_downloads()
        removed = failed = 0
        for item_id in dict.fromkeys(fields.get("item_id", [])):
            if item_id in stored:
                remove_download(item_id)
                removed += 1
            else:
                failed += 1
        clear_size_cache()
        self.send_page(**self.bulk_result_message(removed, failed))

    @staticmethod
    def bulk_result_message(removed: int, failed: int) -> dict:
        if not removed and not failed:
            return {"message": "Nothing was selected.", "is_error": True}
        text = f"Removed {removed} item{'s' if removed != 1 else ''} from the player."
        if failed:
            text += f" {failed} could not be removed (already gone, or not stored on the player)."
        return {"message": text, "is_error": removed == 0}

    def send_media_download(self, query: dict[str, list[str]]) -> None:
        """Send a stored game, video or audio to the browser as a download: a file as it is, a folder as a zip."""
        kind = one(query, "kind")
        relative = query.get("path", [""])[0]
        path = None
        if kind in ("game", "video"):
            path = tv_file_for_download(kind, relative)
        elif kind == "audio":
            path = local_audio_for_download(relative)
        if path is None or not path.exists():
            self.send_error(404, "That is not stored on the player.")
            return
        try:
            if path.is_dir():
                self.send_folder_zip(path)
            else:
                self.send_stored_file(path)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True  # the browser stopped the download

    def send_stored_file(self, path: Path) -> None:
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", content_disposition(path.name))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while True:
                chunk = handle.read(DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def send_folder_zip(self, folder: Path) -> None:
        # A zip is written as it is sent, so its length is not known up front: the connection ends it.
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", content_disposition(folder.name + ".zip"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        write_folder_zip(folder, self.wfile)

    def csrf_token(self) -> str:
        return getattr(getattr(self, "server", None), "csrf_token", "")

    def post_fields(self) -> dict[str, list[str]] | None:
        cached = getattr(self, "_post_fields", None)
        if cached is not None:
            return cached
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except (TypeError, ValueError):
            self.send_request_error(400, "Invalid request length.")
            return None
        if length < 0:
            self.send_request_error(400, "Invalid request length.")
            return None
        if length > MAX_POST_BODY_BYTES:
            self.send_request_error(413, "Request is too large.")
            return None
        try:
            body = self.rfile.read(length).decode("utf-8")
        except UnicodeDecodeError:
            self.send_request_error(400, "Request must use UTF-8 text.")
            return None
        fields = parse_qs(body, keep_blank_values=True)
        self._post_fields = fields
        return fields

    def handle_wifi_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        ssid = one(fields, "wifi_ssid")
        password = one(fields, "wifi_password")

        if not ssid:
            self.send_page(message="Wi-Fi network name is required.", is_error=True)
            return

        schedule_wifi_connect(ssid, password)
        self.send_page(
            message=(
                "Wi-Fi change submitted. The player will switch networks in a moment. "
                "Hold the volume knob for 3 seconds to show the new setup address (keep holding to 5 seconds and the player powers off)."
            )
        )

    def handle_forget_wifi_post(self) -> None:
        schedule_wifi_forget()
        self.send_page(
            message=(
                f"Wi-Fi forget submitted. In about 5 seconds, connect to "
                f"{html.escape(SETUP_HOTSPOT_SSID)}, then browse to {html.escape(SETUP_HOTSPOT_URL)}."
            )
        )

    def handle_login_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        server_url = one(fields, "server_url")
        username = one(fields, "username")
        password = one(fields, "password")

        try:
            saved_config = login_and_refresh_player(server_url, username, password)
        except AudiobookshelfError as error:
            self.send_page(
                message=f"Login failed: {html.escape(str(error))}",
                is_error=True,
                server_url=server_url,
                library_id="",
            )
            return

        self.send_page(
            message="Player login saved. You can close this page and restart the player.",
            server_url=saved_config.server_url,
            library_id=saved_config.library_id,
        )

    def handle_player_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        action = one(fields, "action")

        if action in {"play", "pause"}:
            queue_web_player_command(action)
            self.send_player_command_response()
            return

        if action == "volume":
            try:
                volume = min(max(int(one(fields, "volume")), 0), 100)
            except ValueError:
                self.send_page(message="Volume must be between 0 and 100.", is_error=True)
                return
            queue_web_player_command("volume", volume)
            self.send_player_command_response()
            return

        self.send_page(message="Unknown player command.", is_error=True)

    def handle_max_volume_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        try:
            percent = int(one(fields, "max_volume_percent"))
        except ValueError:
            percent = None
        if percent not in MAX_VOLUME_CHOICES:
            self.send_page(message="Choose one of the volumes in the list.", is_error=True)
            return
        save_max_volume_setting(percent)
        self.redirect_home()

    def handle_click_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        enabled = one(fields, "enabled") == "1"
        save_click_setting(enabled)
        self.redirect_home()

    def handle_spoken_navigation_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        enabled = one(fields, "enabled") == "1"
        save_spoken_navigation_setting(enabled)
        self.redirect_home()

    def handle_library_sort_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        save_library_sort_setting(one(fields, "library_sort_mode"))
        self.redirect_home()

    def handle_screen_saver_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        save_screen_saver_setting(valid_screen_saver_mode(one(fields, "screen_saver_mode")))
        self.redirect_home()

    def handle_nfc_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        save_nfc_enabled(one(fields, "enabled") == "1")
        self.redirect_home()

    def handle_tv_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        kind = one(fields, "kind")
        enabled = one(fields, "enabled") == "1"
        if kind not in ("games", "video"):
            self.send_page(message="Unknown setting.", is_error=True)
            return
        config = load_config()
        save_config(replace(config, games_enabled=enabled) if kind == "games" else replace(config, video_enabled=enabled))
        self.redirect_home()

    def handle_hours_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        try:
            hours = quiet_hours_from_fields(fields)
        except ValueError as error:
            self.send_page(message=html.escape(str(error)), is_error=True)
            return
        save_quiet_hours(hours)
        self.redirect_home()

    def handle_quiet_password_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        password = one(fields, "password")
        if one(fields, "action") == "remove":
            password = ""
        elif not valid_password(password):
            self.send_page(message=f"The password must be {PASSWORD_LENGTH} digits.", is_error=True)
            return
        save_quiet_password(password)
        self.redirect_home()

    def handle_battery_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        try:
            values = battery_config_from_fields(fields)
        except ValueError as error:
            self.send_page(message=html.escape(str(error)), is_error=True)
            return
        save_battery_settings(values)
        self.redirect_home()

    def handle_offline_download_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        item_id = one(fields, "item_id")
        if item_id not in {book.id for book in listed_books(load_config())}:
            self.send_page(message="That book is not in the player's library.", is_error=True)
            return
        DOWNLOADS.enqueue(item_id)
        self.redirect_home()

    def handle_offline_remove_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        item_id = one(fields, "item_id")
        if item_id not in scan_downloads():
            self.send_page(message="That book is not stored on the player.", is_error=True)
            return
        remove_download(item_id)
        self.redirect_home()

    def handle_card_save_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        try:
            card = save_card_from_fields(fields)
        except ValueError as error:
            self.send_page(message=html.escape(str(error)), is_error=True)
            return
        if card.action == ACTION_ABS and card.target in {book.id for book in listed_books(load_config())}:
            activity = tv_activity.read()
            if activity is not None:
                # The card is saved; its book is fetched the first time it is tapped, not while the TV is busy.
                self.send_page(
                    message=(
                        "Card saved. Its book is not downloaded while a "
                        f"{activity.noun} is playing on the TV: it downloads the first time the card is tapped."
                    )
                )
                return
            DOWNLOADS.enqueue(card.target)
        self.redirect_home(f"#cards-{card_kind(card.action)}")  # the page opens on the sub-tab the card is now in

    def handle_card_delete_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        removed = next((card for card in load_cards() if card.uid == normalize_uid(one(fields, "uid"))), None)
        delete_card(one(fields, "uid"))
        self.redirect_home(f"#cards-{card_kind(removed.action)}" if removed is not None else "")

    def handle_sleep_setting_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        if "enabled" in fields:
            save_sleep_timer_setting(enabled=one(fields, "enabled") == "1")
            self.redirect_home()
            return
        try:
            minutes = int(one(fields, "minutes"))
        except ValueError:
            self.send_page(message="Sleep timer must be a whole number of minutes.", is_error=True)
            return
        save_sleep_timer_setting(minutes=minutes)
        self.redirect_home()

    def handle_podcasts_post(self) -> None:
        fields = self.post_fields()
        if fields is None:
            return
        urls = fields.get("podcast_url", [])
        try:
            save_podcast_settings(urls)
        except PodcastError as error:
            self.send_page(message=f"Podcast save failed: {html.escape(str(error))}", is_error=True)
            return
        self.redirect_home()

    def handle_system_reboot_post(self) -> None:
        self.send_page(message="Rebooting the playBOX. It will be available again shortly.")
        schedule_system_reboot()

    def handle_system_shutdown_post(self) -> None:
        queue_web_player_command("shutdown")
        self.send_page(
            message=(
                "Shutting down the playBOX. Wait for the screen to go dark before "
                "unplugging it or switching off its battery."
            )
        )
        schedule_system_shutdown()

    def handle_system_reset_post(self) -> None:
        restore_device_defaults()
        self.send_page(
            message=(
                f"Default settings restored. In about 5 seconds, connect to "
                f"{html.escape(SETUP_HOTSPOT_SSID)}, then browse to {html.escape(SETUP_HOTSPOT_URL)}."
            )
        )
        schedule_system_reset()

    def send_page(
        self,
        message: str = "",
        is_error: bool = False,
        server_url: str | None = None,
        library_id: str | None = None,
    ) -> None:
        config = load_config()
        message_html = ""
        if message:
            css_class = "message error" if is_error else "message"
            message_html = f'<div class="{css_class}">{message}</div>'

        wifi = wifi_status()
        csrf_token = self.csrf_token()
        tv_now = tv_activity.read()
        battery_status = load_battery_status()
        battery_note, battery_ok = overview_battery_note(config, battery_status)
        cards = load_cards()
        csrf_input = render_csrf_input(csrf_token)
        downloaded = scan_downloads()
        downloaded_sizes = downloaded_book_sizes(downloaded)
        needs_wifi = not wifi.connected or wifi.ssid == SETUP_HOTSPOT_SSID
        body = PAGE.format(
            status_panel=render_status_panel(
                wifi,
                audiobookshelf_status(),
                load_web_player_status(),
                bluetooth_status(),
                csrf_token,
                quiet_note=overview_quiet_note(config.quiet_hours, datetime.now()),
                battery_note=battery_note,
                battery_ok=battery_ok,
                max_volume=volume_limit(config.max_volume_percent, battery_status),
            ),
            battery_card=render_battery_card(config, csrf_input, battery_status, real_off_note=battery_real_off_note(config)),
            manage_media=render_manage_media(
                csrf_token,
                config,
                html.escape(server_url if server_url is not None else config.server_url),
                render_offline_card(config, csrf_input, DOWNLOADS, downloaded, scan_local_items(), sizes=downloaded_sizes),
                local_audio_entries(cards=cards),
                render_settings_card(config, csrf_token),
                render_podcasts_card(config, csrf_token),
                tv_catalog.scan_games(),
                tv_catalog.scan_videos(),
                cards,
                str(media_root()),
                usage=storage_usage(),
                audio_folders=audio_folders(),
                audio_free=free_bytes(),
            ),
            auto_clean_card=render_auto_clean_card(config, csrf_input, auto_clean.preview(config)),
            bluetooth_panel=render_bluetooth_panel(csrf_token),
            hours_card=render_hours_card(config, csrf_input),
            quiet_password_card=render_quiet_password_card(config, csrf_input),
            cards_card=render_cards_card(config, csrf_input),
            wifi_card=render_wifi_card(wifi, csrf_token),
            sound_card=render_sound_card(config, csrf_token),
            system_card=render_system_card(csrf_token),
            message=message_html,
            tv_banner=render_tv_banner(tv_now, render_csrf_input(csrf_token)),
            body_class=' class="tv-busy"' if tv_now is not None else "",
            csrf_token=html.escape(csrf_token, quote=True),
            csrf_field_name=CSRF_FIELD_NAME,
            default_tab="system" if needs_wifi else "overview",
            extra_css=MEDIA_CSS + CARDS_CSS + BLUETOOTH_CSS + SERVER_CARD_CSS,
            extra_js=MEDIA_JS + CARDS_JS + BLUETOOTH_JS + SERVER_CARD_JS,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_csrf_error(self) -> None:
        self.send_request_error(
            403,
            "This page has expired. Reload the playBOX setup page, then try again.",
        )

    def send_request_error(self, status: int, message: str) -> None:
        body = (
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>playBOX</title>"
            '<link rel="icon" type="image/svg+xml" href="/assets/playbox-icon.svg">'
            "</head><body><main>"
            '<h1><img src="/assets/playbox-logo.svg" width="175" height="46" alt="playBOX"></h1>'
            f"<p>{html.escape(message)}</p>"
            '<p><a href="/">Reload setup page</a></p></main></body></html>'
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect_home(self, fragment: str = "") -> None:
        self.send_response(303)
        self.send_header("Location", "/" + fragment)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_player_command_response(self) -> None:
        if self.headers.get("X-Requested-With") == "fetch":
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.redirect_home()

    def send_text(self, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_player_status_json(self) -> None:
        self.send_json(player_status_payload(load_web_player_status(), tv_activity.read()))

    def send_player_events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        last_payload = ""
        last_signature = ""
        last_sent = 0.0
        last_heartbeat = time.monotonic()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        while True:
            payload = player_status_payload(load_web_player_status(), tv_activity.read())
            payload_json = json.dumps(payload, separators=(",", ":"))
            signature = player_status_event_signature(payload)
            now = time.monotonic()
            should_send = not last_payload
            should_send = should_send or signature != last_signature
            should_send = should_send or (payload_json != last_payload and now - last_sent >= PLAYER_EVENT_TIME_SECONDS)
            if should_send:
                try:
                    self.wfile.write(player_status_sse(payload_json))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    return
                last_payload = payload_json
                last_signature = signature
                last_sent = now
                last_heartbeat = now
            elif now - last_heartbeat >= PLAYER_EVENT_HEARTBEAT_SECONDS:
                try:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    return
                last_heartbeat = now
            time.sleep(PLAYER_EVENT_POLL_SECONDS)

    def send_health_page(self) -> None:
        wifi = wifi_status()
        abs_status = audiobookshelf_status()
        body = render_health_page(wifi, abs_status).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")


def one(fields: dict[str, list[str]], name: str) -> str:
    return fields.get(name, [""])[0].strip()


def downloaded_book_sizes(downloaded: dict) -> dict[str, tuple[int, float]]:
    """(bytes on the player, when it was stored) for each downloaded book, for the books list's sort."""
    sizes: dict[str, tuple[int, float]] = {}
    for item_id in downloaded:
        folder = download_dir_for_item(item_id)
        try:
            stored_at = folder.stat().st_mtime
        except OSError:
            stored_at = 0.0
        sizes[item_id] = (tree_size(folder), stored_at)
    return sizes


def remove_stale_upload_files(folder: Path) -> None:
    """Delete half-written uploads left by a crash or power cut. Only called while no upload is running."""
    for path in folder.glob(f"{UPLOAD_TEMP_PREFIX}*{UPLOAD_TEMP_SUFFIX}"):
        try:
            path.unlink()
        except OSError:
            pass


def schedule_wifi_connect(ssid: str, password: str) -> None:
    def worker() -> None:
        try:
            print(f"Wi-Fi connection starting for {ssid}", flush=True)
            connect_wifi(ssid, password)
            print(f"Wi-Fi connection complete for {ssid}", flush=True)
        except WifiError as error:
            print(f"Wi-Fi connection failed: {error}", flush=True)

    timer = threading.Timer(WIFI_CHANGE_DELAY_SECONDS, worker)
    timer.daemon = True
    timer.start()


def schedule_wifi_forget(delay_seconds: float = WIFI_CHANGE_DELAY_SECONDS) -> None:
    def worker() -> None:
        try:
            print(f"Wi-Fi forget starting; switching to {SETUP_HOTSPOT_SSID}", flush=True)
            forget_current_wifi_and_start_hotspot()
            print(f"Wi-Fi forget complete; {SETUP_HOTSPOT_SSID} should be active", flush=True)
        except WifiError as error:
            print(f"Wi-Fi forget failed: {error}", flush=True)

    timer = threading.Timer(delay_seconds, worker)
    timer.daemon = True
    timer.start()


SystemCommandRunner = Callable[[list[str]], subprocess.CompletedProcess]


def run_system_command(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, check=True, text=True)


def schedule_system_reboot(
    delay_seconds: float = SYSTEM_ACTION_DELAY_SECONDS,
    runner: SystemCommandRunner = run_system_command,
) -> None:
    def worker() -> None:
        try:
            print("System reboot starting", flush=True)
            runner(["systemctl", "reboot"])
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"System reboot failed: {error}", flush=True)

    timer = threading.Timer(delay_seconds, worker)
    timer.daemon = True
    timer.start()


def player_asked_for_shutdown(since: float) -> bool:
    """True when the display service has written its power-off request since `since` (wall clock)."""
    try:
        return shutdown_request_path().stat().st_mtime >= since
    except OSError:
        return False


def schedule_system_shutdown(
    delay_seconds: float = WEB_SHUTDOWN_FALLBACK_SECONDS,
    runner: SystemCommandRunner = run_system_command,
) -> None:
    scheduled_at = time.time()

    def worker() -> None:
        try:
            # The normal path is the display service (it shows "Shutting down", then asks the power-off helper).
            # This timer only matters when it did not; the log says which happened, because a player that is stuck
            # leaves the screen unchanged and nothing else records it.
            if player_asked_for_shutdown(scheduled_at - 1.0):
                print("System shutdown starting (the player had asked for it)", flush=True)
            else:
                print(
                    f"System shutdown starting: the player did NOT ask for it within {delay_seconds:.0f} s, "
                    "so this fallback timer does it (look for a stall report in the display log)",
                    flush=True,
                )
            runner(["systemctl", "poweroff"])
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"System shutdown failed: {error}", flush=True)

    timer = threading.Timer(delay_seconds, worker)
    timer.daemon = True
    timer.start()


def restore_device_defaults() -> AppConfig:
    for server in MEDIA_SERVERS.values():
        server.downloads.cancel_all()
    config = AppConfig()
    save_config(config)
    clear_cached_books()
    clear_last_playback()
    queue_web_player_command("refresh_library")
    return config


def schedule_system_reset(delay_seconds: float = WIFI_CHANGE_DELAY_SECONDS) -> None:
    def worker() -> None:
        try:
            print(f"System reset starting; switching to {SETUP_HOTSPOT_SSID}", flush=True)
            forget_all_wifi_connections_and_start_hotspot()
            print(f"System reset complete; {SETUP_HOTSPOT_SSID} should be active", flush=True)
        except WifiError as error:
            print(f"System reset Wi-Fi change failed: {error}", flush=True)

    timer = threading.Timer(delay_seconds, worker)
    timer.daemon = True
    timer.start()


def login_and_refresh_player(server_url: str, username: str, password: str) -> AppConfig:
    existing_config = load_config()
    client, login_data = AudiobookshelfClient.login(server_url, username, password)
    resolved_library_id = str(login_data.get("userDefaultLibraryId") or "")
    if not resolved_library_id:
        resolved_library_id = client.choose_library_id()
    config = replace(
        existing_config,
        server_url=server_url.strip(),
        token=client.token,
        refresh_token=getattr(client, "refresh_token", ""),
        library_id=resolved_library_id,
        username=login_username(login_data, username),
    )
    save_config(config)
    queue_web_player_command("pause")
    queue_web_player_command("refresh_library")
    return config


def save_auto_clean_setting(enabled: bool | None = None, min_free_gb: int | None = None) -> AppConfig:
    config = load_config()
    updates: dict = {}
    if enabled is not None:
        updates["auto_clean_enabled"] = enabled
    if min_free_gb is not None:
        updates["auto_clean_min_free_gb"] = min_free_gb
    updated = replace(config, **updates)
    save_config(updated)
    return updated


def save_max_volume_setting(percent: int) -> AppConfig:
    updated = replace(load_config(), max_volume_percent=valid_max_volume_percent(percent))
    save_config(updated)
    return updated


def save_click_setting(enabled: bool) -> AppConfig:
    config = load_config()
    updated = replace(
        config,
        control_click_enabled=enabled,
    )
    save_config(updated)
    return updated


def save_spoken_navigation_setting(enabled: bool) -> AppConfig:
    config = load_config()
    updated = replace(config, spoken_navigation_enabled=enabled)
    save_config(updated)
    return updated


def save_library_sort_setting(mode: str) -> AppConfig:
    config = load_config()
    updated = replace(config, library_sort_mode=valid_library_sort_mode(mode))
    save_config(updated)
    queue_web_player_command("resort_library")
    return updated


def save_screen_saver_setting(mode: str) -> AppConfig:
    config = load_config()
    updated = replace(config, screen_saver_mode=valid_screen_saver_mode(mode))
    save_config(updated)
    return updated


def save_sleep_timer_setting(
    enabled: bool | None = None,
    minutes: int | None = None,
) -> AppConfig:
    config = load_config()
    updated = replace(
        config,
        sleep_timer_enabled=config.sleep_timer_enabled if enabled is None else enabled,
        sleep_timer_minutes=(
            config.sleep_timer_minutes
            if minutes is None
            else valid_sleep_timer_minutes(minutes)
        ),
    )
    save_config(updated)
    return updated


def save_podcast_settings(urls: list[str]) -> AppConfig:
    podcasts = [resolve_podcast_config(url) for url in normalized_podcast_urls(urls)]
    config = load_config()
    updated = replace(config, podcasts=podcasts)
    save_config(updated)
    queue_web_player_command("refresh_library")
    return updated


def normalized_podcast_urls(urls: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for url in urls:
        clean_url = url.strip()
        if not clean_url:
            continue
        key = clean_url.lower()
        if key in seen:
            continue
        normalized.append(clean_url)
        seen.add(key)
    return normalized


def audiobookshelf_status() -> tuple[bool, str]:
    config = load_config()
    if not config.is_ready:
        return False, "Not configured"

    try:
        client = client_from_config(config, AudiobookshelfClient)
        client.choose_library_id(config.library_id)
        username = saved_username(config.username)
        if not username:
            username = login_username(client.get_current_user(), "")
            if username:
                save_config(replace(config, username=username))
    except AudiobookshelfError as error:
        return False, str(error)

    if username:
        return True, f"Logged in to {config.server_url} as {username}"
    return True, f"Logged in to {config.server_url}"


def bluetooth_status() -> tuple[bool, str]:
    device = connected_bluetooth_audio_device()
    if device is None:
        return False, "Not connected"
    return True, f"Connected to {device.name}"


def render_health_page(wifi: WifiStatus, abs_status: tuple[bool, str]) -> str:
    abs_ok, abs_message = abs_status
    return HEALTH_PAGE.format(
        wifi_class="ok" if wifi.connected else "bad",
        wifi_value=render_wifi_status_value(wifi),
        abs_class="ok" if abs_ok else "bad",
        abs_value=render_audiobookshelf_status_value(abs_message),
        version=html.escape(__version__),
    )


def render_status_panel(
    wifi: WifiStatus,
    abs_status: tuple[bool, str],
    player_status: WebPlayerStatus | None = None,
    bt_status: tuple[bool, str] = (False, "Not connected"),
    csrf_token: str = "",
    quiet_note: str = "",
    battery_note: str = "",
    battery_ok: bool = True,
    max_volume: int = 100,
) -> str:
    abs_ok, abs_message = abs_status
    bt_ok, bt_message = bt_status
    player_status = player_status or WebPlayerStatus()
    return """
    <section class="card" aria-labelledby="status-heading">
      <h2 id="status-heading">Status</h2>
      <div class="status" aria-label="Player status">
        <div class="status-row">
          <div class="status-label">Wi-Fi</div>
          <div class="status-value {wifi_class}">{wifi_value}</div>
        </div>
        <div class="status-row">
          <div class="status-label">Audiobookshelf</div>
          <div class="status-value {abs_class}">{abs_value}</div>
        </div>
        <div class="status-row">
          <div class="status-label">Bluetooth</div>
          <div class="status-value {bt_class}">{bt_value}</div>
        </div>
        {battery_row}
        {quiet_row}
        <div class="status-row">
          <div class="status-label">Currently Playing</div>
          {player_value}
        </div>
      </div>
    </section>
    """.format(
        wifi_class="ok" if wifi.connected else "bad",
        wifi_value=render_wifi_status_value(wifi),
        abs_class="ok" if abs_ok else "bad",
        abs_value=render_audiobookshelf_status_value(abs_message),
        bt_class="ok" if bt_ok else "bad",
        bt_value=render_bluetooth_status_value(bt_message),
        player_value=render_player_status_value(player_status, csrf_token, max_volume),
        battery_row=(
            f'<div class="status-row"><div class="status-label">Battery</div>'
            f'<div class="status-value {"ok" if battery_ok else "bad"}">{html.escape(battery_note)}</div></div>'
            if battery_note
            else ""
        ),
        quiet_row=(
            '<div class="status-row"><div class="status-label">Quiet hours</div>'
            f'<div class="status-value bad">{html.escape(quiet_note)}</div></div>'
            if quiet_note
            else ""
        ),
    )


def render_sound_card(config: AppConfig, csrf_token: str = "") -> str:
    options = "".join(
        f'<option value="{percent}"{" selected" if percent == config.max_volume_percent else ""}>'
        f'{"No limit" if percent == 100 else f"{percent}%"}</option>'
        for percent in MAX_VOLUME_CHOICES
    )
    return f"""
    <section class="card" aria-labelledby="sound-heading">
      <h2 id="sound-heading">Sound</h2>
      <div class="settings-row">
        <div class="setting-name">Maximum volume</div>
        <form class="select-form" method="post" action="/settings/max-volume">
          {render_csrf_input(csrf_token)}
          <select class="settings-select" name="max_volume_percent" aria-label="Maximum volume">
            {options}
          </select>
          <button class="small-button secondary" type="submit">Save</button>
        </form>
      </div>
      <p class="hint">The Volume knob and this page stop here. It does not change video or game sound on a TV.</p>
    </section>
    """


def render_system_card(csrf_token: str = "") -> str:
    return """
    <section class="card" aria-labelledby="system-heading">
      <h2 id="system-heading">System</h2>
      <div class="system-version">
        <div>
          <span class="system-version-label">Software Version</span>
          <strong class="system-version-number">v{version}</strong>
        </div>
      </div>
      <div class="system-actions">
        <div class="system-action">
          <div>
            <h3>Reboot</h3>
            <p>Restart the playBOX without changing its settings.</p>
          </div>
          <button class="secondary" type="button" aria-expanded="false" aria-controls="confirm-reboot" data-confirm-trigger="reboot">Reboot</button>
          <div class="confirmation-panel" id="confirm-reboot" data-confirm-panel="reboot" hidden>
            <strong>Are you sure you want to reboot?</strong>
            <p>Playback will stop while the device restarts.</p>
            <div class="confirmation-actions">
              <button class="secondary" type="button" data-confirm-cancel>Cancel</button>
              <form method="post" action="/system/reboot">
                {csrf_input}
                <button type="submit">Reboot</button>
              </form>
            </div>
          </div>
        </div>
        <div class="system-action">
          <div>
            <h3>Shut Down</h3>
            <p>Safely power off the playBOX before unplugging it or switching off its battery.</p>
          </div>
          <button class="secondary" type="button" aria-expanded="false" aria-controls="confirm-shutdown" data-confirm-trigger="shutdown">Shut Down</button>
          <div class="confirmation-panel" id="confirm-shutdown" data-confirm-panel="shutdown" hidden>
            <strong>Are you sure you want to shut down?</strong>
            <p>The player turns off and has to be powered on by hand.</p>
            <div class="confirmation-actions">
              <button class="secondary" type="button" data-confirm-cancel>Cancel</button>
              <form method="post" action="/system/shutdown">
                {csrf_input}
                <button type="submit">Shut Down</button>
              </form>
            </div>
          </div>
        </div>
        <div class="system-action">
          <div>
            <h3>Restore Device to Default Settings</h3>
            <p>Clear this player and return it to Wi-Fi setup mode.</p>
          </div>
          <button class="danger-button" type="button" aria-expanded="false" aria-controls="confirm-restore" data-confirm-trigger="restore">Restore</button>
          <div class="confirmation-panel" id="confirm-restore" data-confirm-panel="restore" hidden>
            <strong>Are you sure you want to restore the device to default settings?</strong>
            <p>This clears the Audiobookshelf login, listening state, saved podcasts, and all saved Wi-Fi networks, and restores player settings to defaults. This cannot be undone.</p>
            <div class="confirmation-actions">
              <button class="secondary" type="button" data-confirm-cancel>Cancel</button>
              <form method="post" action="/system/reset">
                {csrf_input}
                <button class="danger-button" type="submit">Restore Device</button>
              </form>
            </div>
          </div>
        </div>
      </div>
    </section>
    """.format(version=html.escape(__version__), csrf_input=render_csrf_input(csrf_token))


def render_settings_card(config: AppConfig, csrf_token: str = "", heading_id: str = "settings-heading") -> str:
    csrf_input = render_csrf_input(csrf_token)
    enabled = config.control_click_enabled
    next_value = "0" if enabled else "1"
    toggle_class = " is-on" if enabled else ""
    aria_pressed = "true" if enabled else "false"
    button_label = "Disable control knob click sound" if enabled else "Enable control knob click sound"
    spoken_navigation_enabled = config.spoken_navigation_enabled
    spoken_navigation_next_value = "0" if spoken_navigation_enabled else "1"
    spoken_navigation_toggle_class = " is-on" if spoken_navigation_enabled else ""
    spoken_navigation_aria_pressed = "true" if spoken_navigation_enabled else "false"
    spoken_navigation_button_label = (
        "Disable spoken navigation" if spoken_navigation_enabled else "Enable spoken navigation"
    )
    sleep_enabled = config.sleep_timer_enabled
    sleep_next_value = "0" if sleep_enabled else "1"
    sleep_toggle_class = " is-on" if sleep_enabled else ""
    sleep_aria_pressed = "true" if sleep_enabled else "false"
    sleep_button_label = "Disable sleep timer" if sleep_enabled else "Enable sleep timer"
    sleep_duration_controls = ""
    if sleep_enabled:
        sleep_duration_controls = """
          <form class="sleep-timer-duration-form" method="post" action="/settings/sleep">
            {csrf_input}
            <span>Ask after</span>
            <input class="settings-number" name="minutes" type="number" min="{sleep_min}" max="{sleep_max}" step="1" value="{sleep_minutes}" aria-label="Sleep timer minutes">
            <span>minutes of listening</span>
            <button class="small-button secondary" type="submit">Save</button>
          </form>
        """.format(
            sleep_minutes=config.sleep_timer_minutes,
            sleep_min=MIN_SLEEP_TIMER_MINUTES,
            sleep_max=MAX_SLEEP_TIMER_MINUTES,
            csrf_input=csrf_input,
        )
    return """
    <section class="card" aria-labelledby="{heading_id}">
      <h2 id="{heading_id}">Listening settings</h2>
      <div class="settings-list">
        <div class="settings-row">
          <div>
            <div class="setting-name">Control knob click sound</div>
          </div>
          <form class="toggle-form" method="post" action="/settings/click">
            {csrf_input}
            <input type="hidden" name="enabled" value="{next_value}">
            <button class="toggle-button{toggle_class}" type="submit" aria-pressed="{aria_pressed}">
              <span class="sr-only">{button_label}</span>
            </button>
          </form>
        </div>
        <div class="settings-row">
          <div>
            <div class="setting-name">Spoken navigation</div>
          </div>
          <form class="toggle-form" method="post" action="/settings/spoken-navigation">
            {csrf_input}
            <input type="hidden" name="enabled" value="{spoken_navigation_next_value}">
            <button class="toggle-button{spoken_navigation_toggle_class}" type="submit" aria-pressed="{spoken_navigation_aria_pressed}">
              <span class="sr-only">{spoken_navigation_button_label}</span>
            </button>
          </form>
        </div>
        <div class="settings-row">
          <div>
            <div class="setting-name">Library order</div>
          </div>
          <form class="select-form" method="post" action="/settings/library-order">
            {csrf_input}
            <select class="settings-select" name="library_sort_mode" aria-label="Library order">
              {library_sort_options}
            </select>
            <button class="small-button secondary" type="submit">Save</button>
          </form>
        </div>
        <div class="settings-row screen-saver-row">
          <div>
            <div class="setting-name">Screen saver</div>
          </div>
          <form class="screen-saver-settings-form" method="post" action="/settings/screensaver">
            {csrf_input}
            <label>
              Style
              <select class="settings-select" name="screen_saver_mode" aria-label="Screen saver style">
                {screen_saver_options}
              </select>
            </label>
            <button class="small-button secondary" type="submit">Save</button>
          </form>
        </div>
        <div class="settings-row">
          <div class="sleep-timer-content">
            <div class="setting-name">Sleep timer</div>
            {sleep_duration_controls}
          </div>
          <form class="toggle-form" method="post" action="/settings/sleep">
            {csrf_input}
            <input type="hidden" name="enabled" value="{sleep_next_value}">
            <button class="toggle-button{sleep_toggle_class}" type="submit" aria-pressed="{sleep_aria_pressed}">
              <span class="sr-only">{sleep_button_label}</span>
            </button>
          </form>
        </div>
      </div>
    </section>
    """.format(
        next_value=next_value,
        toggle_class=toggle_class,
        aria_pressed=aria_pressed,
        button_label=button_label,
        spoken_navigation_next_value=spoken_navigation_next_value,
        spoken_navigation_toggle_class=spoken_navigation_toggle_class,
        spoken_navigation_aria_pressed=spoken_navigation_aria_pressed,
        spoken_navigation_button_label=spoken_navigation_button_label,
        library_sort_options=render_library_sort_options(config.library_sort_mode),
        screen_saver_options=render_screen_saver_options(config.screen_saver_mode),
        sleep_next_value=sleep_next_value,
        sleep_toggle_class=sleep_toggle_class,
        sleep_aria_pressed=sleep_aria_pressed,
        sleep_button_label=sleep_button_label,
        sleep_duration_controls=sleep_duration_controls,
        csrf_input=csrf_input,
        heading_id=heading_id,
    )


def render_podcasts_card(config: AppConfig, csrf_token: str = "") -> str:
    rows = [render_podcast_row(index, podcast) for index, podcast in enumerate(config.podcasts)]
    rows.append(render_podcast_row(len(rows), None))
    return """
    <section class="card" aria-labelledby="podcasts-heading">
      <h2 id="podcasts-heading">Podcasts</h2>
      <p class="hint">Paste the show link from podcasts.apple.com. RSS feed URLs also work. The player will show each podcast as a title and play the latest episode.</p>
      <form class="podcast-form" method="post" action="/podcasts">
        {csrf_input}
        <div class="podcast-table" data-podcast-rows>
          {rows}
        </div>
        <div class="podcast-actions">
          <button class="small-button secondary" type="button" data-add-podcast-row>Add row</button>
          <button class="podcast-save-button" type="submit">Save Podcasts</button>
        </div>
      </form>
    </section>
    """.format(rows="\n".join(rows), csrf_input=render_csrf_input(csrf_token))


def render_podcast_row(index: int, podcast: PodcastConfig | None) -> str:
    podcast = podcast or PodcastConfig(url="")
    metadata = podcast_metadata_label(podcast)
    return """
    <div class="podcast-row">
      <div>
        <label class="sr-only" for="podcast_url_{index}">Podcast URL</label>
        <input id="podcast_url_{index}" name="podcast_url" type="url" value="{url}" placeholder="https://podcasts.apple.com/...">
        <div class="podcast-meta">{metadata}</div>
      </div>
      <button class="small-button secondary" type="button" data-remove-podcast-row>Remove</button>
    </div>
    """.format(
        index=index,
        url=html.escape(podcast.url),
        metadata=html.escape(metadata),
    )


def podcast_metadata_label(podcast: PodcastConfig) -> str:
    if podcast.title and podcast.author:
        return f"{podcast.title} by {podcast.author}"
    if podcast.title:
        return podcast.title
    return "Paste a show link from podcasts.apple.com"


def render_screen_saver_options(selected_mode: str) -> str:
    options = (
        (SCREEN_SAVER_PLAYBOX, "playBOX logo"),
        (SCREEN_SAVER_CLOCK, "Digital clock"),
    )
    return "\n".join(
        '<option value="{value}"{selected}>{label}</option>'.format(
            value=html.escape(value),
            selected=" selected" if value == selected_mode else "",
            label=html.escape(label),
        )
        for value, label in options
    )


def render_library_sort_options(selected_mode: str) -> str:
    options = (
        (LIBRARY_SORT_TITLE, "Title"),
        (LIBRARY_SORT_AUTHOR, "Author (last name)"),
    )
    return "\n".join(
        '<option value="{value}"{selected}>{label}</option>'.format(
            value=value,
            selected=" selected" if value == selected_mode else "",
            label=label,
        )
        for value, label in options
    )


def render_player_status_value(status: WebPlayerStatus, csrf_token: str = "", max_volume: int = 100) -> str:
    volume = min(max(status.volume_percent, 0), max_volume)
    state = "Playing" if status.is_playing else "Paused"
    if status.muted or volume <= 0:
        state = "Muted"
    button_action = "pause" if status.is_playing else "play"
    button_text = "Pause" if status.is_playing else "Play"
    title = html.escape(status.title) if status.has_session else "Nothing playing"
    meta = f"{html.escape(state)} · {html.escape(render_time_info(status))}" if status.has_session else ""
    hidden_class = "" if status.has_session else " hidden"
    return """
    <div class="status-value" data-now-playing data-has-session="{has_session}">
      <div class="now-playing-title" data-now-playing-title>{title}</div>
      <div class="now-playing-meta" data-now-playing-meta>{meta}</div>
      <form class="playback-form{hidden_class}" data-playback-form method="post" action="/player">
        {csrf_input}
        <input data-playback-action type="hidden" name="action" value="{button_action}">
        <button data-playback-button type="submit">{button_text}</button>
      </form>
      <form class="volume-form{hidden_class}" data-volume-form method="post" action="/player">
        {csrf_input}
        <input type="hidden" name="action" value="volume">
        <div class="volume-icon" aria-hidden="true">&#128266;</div>
        <input class="volume-slider" data-volume-slider aria-label="Volume" name="volume" type="range" min="0" max="{max_volume}" value="{volume}">
        <div class="volume-percent" data-volume-percent>{volume}%</div>
      </form>
    </div>
    """.format(
        has_session="1" if status.has_session else "0",
        title=title,
        meta=meta,
        hidden_class=hidden_class,
        volume=volume,
        max_volume=max_volume,
        button_action=button_action,
        button_text=button_text,
        csrf_input=render_csrf_input(csrf_token),
    )


def render_time_info(status: WebPlayerStatus) -> str:
    if status.duration <= 0:
        return format_duration(status.current_time)
    return f"{format_duration(status.current_time)} / {format_duration(status.duration)}"


def render_tv_banner(activity: tv_activity.TvActivity | None, csrf_input: str) -> str:
    """The notice at the top of every tab while a game or video plays, with the button that stops it.

    It is always in the page (hidden when nothing plays) so the page script can show it the moment something starts.
    """
    text = html.escape(activity.describe()) if activity is not None else ""
    hidden = "" if activity is not None else " hidden"
    return (
        f'<div class="message tv-banner" data-tv-banner role="status"{hidden}>'
        f'<span><strong data-tv-banner-text>{text}</strong> '
        "Uploads and other heavy jobs are switched off until it ends. Reboot and Shut down still work.</span>"
        f'<form method="post" action="/tv/stop">{csrf_input}<button type="submit">Stop it</button></form>'
        "</div>"
    )


def tv_payload(activity: tv_activity.TvActivity | None) -> dict | None:
    """What the page needs to show its "playing on the TV" banner and grey out the heavy jobs, or None."""
    if activity is None:
        return None
    return {
        "kind": activity.kind,
        "title": activity.title,
        "text": activity.describe(),
        "busy": tv_activity.busy_message(activity),
    }


def player_status_payload(status: WebPlayerStatus, activity: tv_activity.TvActivity | None = None) -> dict:
    volume = min(max(status.volume_percent, 0), 100)
    state = "Playing" if status.is_playing else "Paused"
    if status.muted or volume <= 0:
        state = "Muted"
    return {
        "tv": tv_payload(activity),
        "hasSession": status.has_session,
        "title": status.title,
        "state": state,
        "timeInfo": render_time_info(status),
        "currentTime": max(0, status.current_time),
        "duration": max(0, status.duration),
        "updatedAt": status.updated_at,
        "isPlaying": status.is_playing,
        "volumePercent": volume,
    }


def player_status_event_signature(payload: dict) -> str:
    important = {
        "hasSession": payload.get("hasSession"),
        "title": payload.get("title"),
        "state": payload.get("state"),
        "isPlaying": payload.get("isPlaying"),
        "volumePercent": payload.get("volumePercent"),
        "duration": payload.get("duration"),
        "tv": payload.get("tv"),
    }
    return json.dumps(important, sort_keys=True, separators=(",", ":"))


def player_status_sse(payload_json: str) -> bytes:
    return f"data: {payload_json}\n\n".encode("utf-8")


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def render_wifi_status_value(wifi: WifiStatus) -> str:
    if wifi.connected and wifi.ssid:
        return f"Connected to <strong>{html.escape(wifi.ssid)}</strong>"
    return html.escape(wifi.message or "Unknown")


def render_audiobookshelf_status_value(message: str) -> str:
    prefix = "Logged in to "
    if not message.startswith(prefix):
        return html.escape(message)

    login_target = message[len(prefix) :]
    if " as " in login_target:
        server_url, username = login_target.rsplit(" as ", 1)
        return (
            f"Logged in to <strong>{html.escape(server_url)}</strong> "
            f"as <strong>{html.escape(username)}</strong>"
        )
    return f"Logged in to <strong>{html.escape(login_target)}</strong>"


def render_bluetooth_status_value(message: str) -> str:
    prefix = "Connected to "
    if message.startswith(prefix):
        device_name = message[len(prefix) :]
        return f"Connected to <strong>{html.escape(device_name)}</strong>"
    return html.escape(message)


def render_wifi_card(wifi: WifiStatus, csrf_token: str = "") -> str:
    if wifi.connected and wifi.ssid and wifi.ssid != SETUP_HOTSPOT_SSID:
        return """
        <section class="card" aria-labelledby="wifi-heading">
          <h2 id="wifi-heading">Wi-Fi</h2>
          <p class="hint">Connected to <strong>{ssid}</strong>.</p>
          <p class="hint">Forgetting this network will make the device form its own open Wi-Fi network. Connect to <code>{hotspot_ssid}</code>, then browse to <code>{hotspot_url}</code>.</p>
          <form method="post" action="/wifi/forget">
            {csrf_input}
            <button type="submit">Forget this WiFi network</button>
          </form>
        </section>
        """.format(
            ssid=html.escape(wifi.ssid),
            hotspot_ssid=html.escape(SETUP_HOTSPOT_SSID),
            hotspot_url=html.escape(SETUP_HOTSPOT_URL),
            csrf_input=render_csrf_input(csrf_token),
        )

    return """
    <section class="card" aria-labelledby="wifi-heading">
      <h2 id="wifi-heading">Wi-Fi</h2>
      <p class="hint">Connect to the open Wi-Fi network <code>{hotspot_ssid}</code>, then browse to <code>{hotspot_url}</code>.</p>
      <form method="post" action="/wifi">
        {csrf_input}
        <label for="wifi_ssid">Wi-Fi network name</label>
        <input id="wifi_ssid" name="wifi_ssid" autocomplete="off" required>

        <label for="wifi_password">Wi-Fi password</label>
        <input id="wifi_password" name="wifi_password" type="password" autocomplete="current-password">

        <button type="submit">Connect to Wi-Fi</button>
      </form>
    </section>
    """.format(
        hotspot_ssid=html.escape(SETUP_HOTSPOT_SSID),
        hotspot_url=html.escape(SETUP_HOTSPOT_URL),
        csrf_input=render_csrf_input(csrf_token),
    )


def login_username(login_data: dict, fallback: str) -> str:
    user = login_data.get("user") or {}
    candidates = [
        user.get("username"),
        user.get("name"),
        user.get("displayName"),
        login_data.get("username"),
        login_data.get("name"),
        login_data.get("displayName"),
        fallback,
    ]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def saved_username(username: str) -> str:
    username = username.strip()
    if username.lower() == "unknown user":
        return ""
    return username


def run_setup_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    server = ThreadingHTTPServer((host, port), SetupHandler)
    server.csrf_token = secrets.token_urlsafe(32)
    auto_clean.AUTO_CLEANER.start()
    remove_stale_parts()  # half a film from before a restart
    music_store.sweep()  # and the songs of an album that never got finished
    print(f"Setup page listening on http://{host}:{port}")
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the playBOX for Audiobookshelf setup page.")
    parser.add_argument(
        "--ensure-wifi",
        action="store_true",
        help="Start the setup hotspot if no Wi-Fi connection is active.",
    )
    args = parser.parse_args()
    if args.ensure_wifi:
        try:
            print(ensure_wifi_or_hotspot())
        except WifiError as error:
            print(f"Wi-Fi setup mode could not start: {error}")
    run_setup_server()


if __name__ == "__main__":
    main()
