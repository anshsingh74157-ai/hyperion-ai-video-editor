"""
Reproducible Phase 14C Windows Installer Build Script (Inno Setup 6).

Compiles `packaging/installer.iss` from the verified Phase 14B portable build
to produce `release/installer/AI Video Editor Setup.exe` and writes metrics to
`release/installer/installer_build_report.json`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORTABLE_EXE = ROOT / "release" / "portable" / "AI Video Editor" / "AI Video Editor.exe"
ISS_PATH = ROOT / "packaging" / "installer.iss"
OUT_EXE = ROOT / "release" / "installer" / "AI Video Editor Setup.exe"
REPORT_PATH = ROOT / "release" / "installer" / "installer_build_report.json"


def find_iscc() -> Path:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    which_hit = shutil.which("iscc")
    if which_hit:
        return Path(which_hit).resolve()
    raise FileNotFoundError("Inno Setup 6 ISCC.exe not found. Install JRSoftware.InnoSetup.")


def main() -> int:
    if not PORTABLE_EXE.is_file():
        print(f"ERROR: Verified Phase 14B portable executable missing: {PORTABLE_EXE}")
        return 1
    if not ISS_PATH.is_file():
        print(f"ERROR: Missing Inno Setup script: {ISS_PATH}")
        return 1

    iscc = find_iscc()
    ver_proc = subprocess.run([str(iscc), "/?"], capture_output=True, text=True, check=False)
    iscc_banner = (ver_proc.stdout or ver_proc.stderr or "").splitlines()[:3]

    OUT_EXE.parent.mkdir(parents=True, exist_ok=True)
    if OUT_EXE.exists():
        OUT_EXE.unlink()

    t0 = time.time()
    proc = subprocess.run(
        [str(iscc), str(ISS_PATH)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    duration = time.time() - t0
    if proc.returncode != 0 or not OUT_EXE.is_file():
        print(proc.stdout)
        print(proc.stderr)
        print(f"ERROR: ISCC compilation failed with exit code {proc.returncode}")
        return proc.returncode or 1

    size_bytes = OUT_EXE.stat().st_size
    report = {
        "iscc_path": str(iscc),
        "iscc_banner": iscc_banner,
        "iss_path": str(ISS_PATH),
        "installer_exe": str(OUT_EXE),
        "installer_size_bytes": size_bytes,
        "installer_size_mb": round(size_bytes / (1024 * 1024), 2),
        "build_duration_sec": round(duration, 2),
        "signed": False,
        "compiler_stdout_tail": (proc.stdout or "").splitlines()[-15:],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Installer built cleanly in {duration:.2f}s -> {OUT_EXE} ({report['installer_size_mb']} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
