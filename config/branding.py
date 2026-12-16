"""
Centralized HYPERION product branding definitions (UI Upgrade 3).

User-facing product identity is HYPERION (AI Video Editor).
Internal user-data storage folder remains "AI Video Editor" (%LOCALAPPDATA%\\AI Video Editor\\)
to preserve seamless compatibility with existing projects, settings, caches, and logs.
"""

from __future__ import annotations

from typing import Optional

PRODUCT_NAME = "HYPERION"
PRODUCT_TAGLINE = "AI Video Editor"
PRODUCT_VERSION = "1.0.0"
PRODUCT_FULL_TITLE = f"{PRODUCT_NAME} — {PRODUCT_TAGLINE}"
PRODUCT_ORG_NAME = "AI Video Editor"  # Preserved internal org key for settings compatibility
DATA_DIR_NAME = "AI Video Editor"     # Preserved %LOCALAPPDATA% folder name (never auto-rename)


def format_window_title(
    project_name: Optional[str] = None,
    *,
    dirty: bool = False,
    aspect_ratio: Optional[str] = None,
    quality: Optional[str] = None,
) -> str:
    """Return consistent HYPERION window title across all workspace states."""
    if not project_name:
        return f"{PRODUCT_NAME} — No Project"
    dirty_mark = " *" if dirty else ""
    meta = f" [{aspect_ratio} | {quality}]" if (aspect_ratio and quality) else ""
    return f"{project_name}{dirty_mark}{meta} — {PRODUCT_NAME}"
