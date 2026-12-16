"""
Centralized runtime path, FFmpeg binary, and subprocess hardening utilities.

Separates bundled read-only application resources from writable per-user data
under %LOCALAPPDATA%\\AI Video Editor\\ when running in packaged mode, while
preserving original repository-relative paths in development mode.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

APP_DIR_NAME = "AI Video Editor"

_CONFIGURED_FFMPEG_BIN: Optional[str] = None
_CONFIGURED_FFPROBE_BIN: Optional[str] = None


def set_configured_ffmpeg_paths(
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
) -> None:
    """Register user-configured external FFmpeg / FFprobe binary paths and clear caches."""
    global _CONFIGURED_FFMPEG_BIN, _CONFIGURED_FFPROBE_BIN
    _CONFIGURED_FFMPEG_BIN = str(ffmpeg_path).strip() if ffmpeg_path and str(ffmpeg_path).strip() else None
    _CONFIGURED_FFPROBE_BIN = str(ffprobe_path).strip() if ffprobe_path and str(ffprobe_path).strip() else None
    resolve_ffmpeg_binary.cache_clear()


def is_packaged_mode() -> bool:
    """Return True when running as a packaged executable or simulated packaged mode."""
    env_flag = os.environ.get("AI_VEDITOR_PACKAGED", "").strip().lower()
    if env_flag in ("1", "true", "yes"):
        return True
    if env_flag in ("0", "false", "no"):
        return False
    if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS") or "__compiled__" in globals():
        return True
    return False


def get_repo_root() -> Path:
    """Return the source repository root directory in development mode."""
    return Path(__file__).resolve().parent.parent


def get_bundle_dir() -> Path:
    """
    Return the read-only application bundle directory.

    In packaged mode this is the directory containing the executable (or
    AI_VEDITOR_BUNDLE_DIR when overridden for tests). In development mode
    this is the repository root.
    """
    override = os.environ.get("AI_VEDITOR_BUNDLE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_packaged_mode():
        if hasattr(sys, "_MEIPASS"):
            return Path(getattr(sys, "_MEIPASS")).resolve()
        return Path(sys.executable).resolve().parent
    return get_repo_root()


def get_user_data_dir() -> Path:
    """
    Return the writable per-user data directory in packaged mode, or the
    repository root in development mode.
    """
    override = os.environ.get("AI_VEDITOR_USER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_packaged_mode():
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            base = Path(local_app_data).expanduser()
        else:
            base = Path.home() / "AppData" / "Local"
        return (base / APP_DIR_NAME).resolve()
    return get_repo_root()


def get_user_env_file() -> Path:
    """
    Return the authorized .env path for the current runtime mode.

    In packaged mode, ONLY %LOCALAPPDATA%\\AI Video Editor\\.env is permitted
    so arbitrary working directories or install folders are never loaded.
    In development mode, returns <repo_root>/.env.
    """
    if is_packaged_mode():
        return get_user_data_dir() / ".env"
    return get_repo_root() / ".env"


def _probe_override_candidate(raw: Optional[str], normalized: str) -> Optional[str]:
    if not raw:
        return None
    p = Path(raw).expanduser()
    if p.is_file():
        return str(p.resolve())
    if p.is_dir():
        for name in (f"{normalized}.exe", normalized):
            cand = p / name
            if cand.is_file():
                return str(cand.resolve())
    return None


@lru_cache(maxsize=8)
def resolve_ffmpeg_binary(tool_name: str = "ffmpeg") -> str:
    """
    Resolve ffmpeg or ffprobe cleanly for packaged and development execution.

    Search order:
    1. Explicit user-configured external path (StudioPreferences / set_configured_ffmpeg_paths)
       or AI_VEDITOR_FFMPEG_BIN / AI_VEDITOR_FFPROBE_BIN env overrides (plus sibling binary).
    2. Bundled path under <bundle_dir>/FFmpeg/ffmpeg.exe or <bundle_dir>/FFprobe/ffprobe.exe.
    3. Sibling binary directly inside <bundle_dir>.
    4. System PATH discovery (shutil.which).
    5. Fallback tool_name string so downstream availability checks can detect missing binaries.
    """
    normalized = tool_name.lower().removesuffix(".exe")

    if normalized == "ffmpeg":
        for raw in (_CONFIGURED_FFMPEG_BIN, os.environ.get("AI_VEDITOR_FFMPEG_BIN", "").strip()):
            hit = _probe_override_candidate(raw, "ffmpeg")
            if hit:
                return hit
    elif normalized == "ffprobe":
        for raw in (_CONFIGURED_FFPROBE_BIN, os.environ.get("AI_VEDITOR_FFPROBE_BIN", "").strip()):
            hit = _probe_override_candidate(raw, "ffprobe")
            if hit:
                return hit
        # Also inspect sibling directory of configured ffmpeg binary
        for raw_ff in (_CONFIGURED_FFMPEG_BIN, os.environ.get("AI_VEDITOR_FFMPEG_BIN", "").strip()):
            if raw_ff:
                ff_p = Path(raw_ff).expanduser()
                parent = ff_p if ff_p.is_dir() else ff_p.parent
                hit = _probe_override_candidate(str(parent), "ffprobe")
                if hit:
                    return hit

    bundle_dir = get_bundle_dir()

    if normalized == "ffmpeg":
        sub_candidates = [
            bundle_dir / "FFmpeg" / "ffmpeg.exe",
            bundle_dir / "FFmpeg" / "ffmpeg",
            bundle_dir / "ffmpeg.exe",
            bundle_dir / "ffmpeg",
        ]
    elif normalized == "ffprobe":
        sub_candidates = [
            bundle_dir / "FFprobe" / "ffprobe.exe",
            bundle_dir / "FFprobe" / "ffprobe",
            bundle_dir / "FFmpeg" / "ffprobe.exe",
            bundle_dir / "FFmpeg" / "ffprobe",
            bundle_dir / "ffprobe.exe",
            bundle_dir / "ffprobe",
        ]
    else:
        sub_candidates = [bundle_dir / f"{normalized}.exe", bundle_dir / normalized]

    for candidate in sub_candidates:
        if candidate.is_file():
            return str(candidate.resolve())

    which_hit = shutil.which(normalized) or shutil.which(tool_name)
    if which_hit:
        return which_hit
    return tool_name


def get_ffmpeg_availability() -> dict:
    """
    Inspect current FFmpeg & FFprobe usability without launching subprocesses or throwing.
    """
    ff_raw = resolve_ffmpeg_binary("ffmpeg")
    fp_raw = resolve_ffmpeg_binary("ffprobe")
    ff_ok = Path(ff_raw).is_file() or bool(shutil.which(ff_raw))
    fp_ok = Path(fp_raw).is_file() or bool(shutil.which(fp_raw))
    both_ok = ff_ok and fp_ok
    if both_ok:
        msg = f"FFmpeg ready ({ff_raw})"
    elif not ff_ok and not fp_ok:
        msg = (
            "FFmpeg and FFprobe were not found on PATH or in Settings. "
            "Configure an external FFmpeg installation in File -> Studio Settings to import, preview, or export video."
        )
    else:
        missing = "FFmpeg" if not ff_ok else "FFprobe"
        msg = (
            f"{missing} was not found. Configure both external FFmpeg and FFprobe binaries in "
            "File -> Studio Settings."
        )
    return {
        "ffmpeg_available": ff_ok,
        "ffprobe_available": fp_ok,
        "both_available": both_ok,
        "ffmpeg_path": ff_raw if ff_ok else None,
        "ffprobe_path": fp_raw if fp_ok else None,
        "message": msg,
    }


def windows_subprocess_flags() -> int:
    """
    Return CREATE_NO_WINDOW on Windows so GUI/worker FFmpeg & FFprobe subprocesses
    do not flash console windows, without affecting stdout/stderr pipes.
    """
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def reset_runtime_caches(clear_configured_ffmpeg: bool = False) -> None:
    """Clear cached binary paths (used after env overrides in tests)."""
    if clear_configured_ffmpeg:
        set_configured_ffmpeg_paths(None, None)
    resolve_ffmpeg_binary.cache_clear()
