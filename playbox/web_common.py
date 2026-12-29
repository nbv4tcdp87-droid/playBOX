"""Small helpers the setup page's pieces share."""
from __future__ import annotations

import html

CSRF_FIELD_NAME = "csrf_token"


def render_csrf_input(csrf_token: str) -> str:
    return (
        f'<input type="hidden" name="{CSRF_FIELD_NAME}" '
        f'value="{html.escape(csrf_token, quote=True)}">'
    )


def format_file_size(size: int) -> str:
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.1f} GB"
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.0f} KB"
    return f"{size} bytes"


def format_limit(size: int) -> str:
    return f"{size // 2**30} GB" if size >= 2**30 else f"{size // 2**20} MB"
