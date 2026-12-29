"""Where the playBOX pictures are: 1-bit PNGs for the e-paper screens, made from the black versions of the logo."""
from __future__ import annotations

from pathlib import Path

ASSET_DIR = Path(__file__).resolve().parent / "assets"
BOOT_LOGO_FILE = "playbox-boot-logo.png"  # 232 x 61, 1 bit: the cube and the word playBOX, black on white
SHUTDOWN_ICON_FILE = "playbox-icon-1bit.png"  # 92 x 104, 1 bit: the cube, black on white
