"""
Environment and dependency verification helper for AI Video Editor.
Checks virtual environment activation, all packages declared in requirements.txt,
core CLI/engine imports, and FFmpeg/FFprobe availability.
"""

from __future__ import annotations

import importlib
import importlib.metadata as importlib_metadata
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


# Map PyPI distribution names to Python import module names where they differ
DIST_TO_IMPORT: dict[str, str] = {
    "pydantic": "pydantic",
    "python-dotenv": "dotenv",
    "tqdm": "tqdm",
    "numpy": "numpy",
    "faster-whisper": "faster_whisper",
    "ctranslate2": "ctranslate2",
    "av": "av",
    "google-genai": "google.genai",
    "pyside6": "PySide6.QtMultimedia",
}


def parse_requirements_file(req_path: Path) -> list[str]:
    """Parse distribution names cleanly from requirements.txt."""
    if not req_path.exists():
        return list(DIST_TO_IMPORT.keys())

    packages: list[str] = []
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)", line)
        if match:
            packages.append(match.group(1))
    return packages


def verify_environment(project_root: Path | None = None) -> dict[str, Any]:
    """
    Inspect the active Python interpreter, virtual environment status,
    requirements.txt package installations, and FFmpeg tooling.
    """
    root = Path(project_root).resolve() if project_root else Path(__file__).resolve().parent.parent
    req_file = root / "requirements.txt"
    expected_venv = (root / ".venv").resolve()

    active_prefix = Path(sys.prefix).resolve()
    base_prefix = Path(sys.base_prefix).resolve()
    in_venv = active_prefix != base_prefix
    in_project_venv = active_prefix == expected_venv

    req_dists = parse_requirements_file(req_file)
    seen_lower = {p.lower() for p in req_dists}
    for dist in DIST_TO_IMPORT:
        if dist.lower() not in seen_lower:
            req_dists.append(dist)
            seen_lower.add(dist.lower())

    package_results: list[dict[str, Any]] = []
    missing_packages: list[str] = []

    for dist_name in req_dists:
        import_name = DIST_TO_IMPORT.get(dist_name.lower(), dist_name.replace("-", "_"))
        installed_version: str | None = None
        import_ok = False
        error_msg: str | None = None

        try:
            installed_version = importlib_metadata.version(dist_name)
        except importlib_metadata.PackageNotFoundError:
            installed_version = None

        try:
            importlib.import_module(import_name)
            import_ok = True
        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"

        ok = bool(installed_version) and import_ok
        if not ok:
            missing_packages.append(dist_name)

        package_results.append({
            "package": dist_name,
            "import_name": import_name,
            "version": installed_version,
            "ok": ok,
            "error": error_msg,
        })

    from config.runtime_paths import is_packaged_mode, resolve_ffmpeg_binary, windows_subprocess_flags

    resolved_ffmpeg = resolve_ffmpeg_binary("ffmpeg")
    resolved_ffprobe = resolve_ffmpeg_binary("ffprobe")
    ffmpeg_path = resolved_ffmpeg if (Path(resolved_ffmpeg).is_file() or shutil.which(resolved_ffmpeg)) else shutil.which("ffmpeg")
    ffprobe_path = resolved_ffprobe if (Path(resolved_ffprobe).is_file() or shutil.which(resolved_ffprobe)) else shutil.which("ffprobe")
    nvenc_ok = False
    if ffmpeg_path:
        try:
            res = subprocess.run(
                [ffmpeg_path, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                check=False,
                creationflags=windows_subprocess_flags(),
            )
            nvenc_ok = "h264_nvenc" in res.stdout
        except Exception:
            nvenc_ok = False

    env_ready = True if is_packaged_mode() else in_venv
    all_ok = (
        len(missing_packages) == 0
        and env_ready
        and bool(ffmpeg_path)
        and bool(ffprobe_path)
    )

    return {
        "project_root": str(root),
        "python_executable": str(Path(sys.executable).resolve()),
        "python_version": sys.version.split()[0],
        "in_venv": in_venv,
        "in_project_venv": in_project_venv,
        "expected_venv": str(expected_venv),
        "packages": package_results,
        "missing_packages": missing_packages,
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_path": ffprobe_path,
        "nvenc_available": nvenc_ok,
        "all_ok": all_ok,
    }


def print_environment_report(report: dict[str, Any]) -> None:
    """Print a concise human-readable verification report."""
    print("\n" + "=" * 64)
    print("AI VIDEO EDITOR - ENVIRONMENT & DEPENDENCY CHECK")
    print("=" * 64)
    print(f"Python Executable: {report['python_executable']} (v{report['python_version']})")
    print(f"Virtual Env Active:{' YES' if report['in_venv'] else ' NO'} (project .venv match: {report['in_project_venv']})")
    print(f"FFmpeg Binary:     {report['ffmpeg_path'] or 'MISSING'}")
    print(f"FFprobe Binary:    {report['ffprobe_path'] or 'MISSING'}")
    print(f"NVIDIA NVENC:      {'ENABLED' if report['nvenc_available'] else 'DISABLED / UNAVAILABLE'}")
    print("-" * 64)
    for pkg in report["packages"]:
        status = "PASS" if pkg["ok"] else "MISSING"
        ver = pkg["version"] or "not installed"
        err = f" ({pkg['error']})" if pkg["error"] else ""
        print(f"  [{status}] {pkg['package']:<16} import={pkg['import_name']:<16} version={ver}{err}")
    print("=" * 64)
    if report["all_ok"]:
        print("STATUS: ALL ENVIRONMENT CHECKS PASSED\n")
    else:
        print("STATUS: ENVIRONMENT ISSUES DETECTED")
        if not report["in_venv"]:
            print("  -> Activate .venv: .\\.venv\\Scripts\\Activate.ps1")
        if report["missing_packages"]:
            print(f"  -> Install into .venv: .\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        print()
