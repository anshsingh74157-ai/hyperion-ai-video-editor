"""
Reproducible Phase 14B Portable Windows Build Script.

Builds `release/portable/AI Video Editor/` strictly from isolated `.build_venv`
using `pyside6-deploy` + `pysidedeploy.spec`, applies `packaging/asset_whitelist.json`,
excludes all secrets/dev artifacts/GPLv3 FFmpeg binaries, and emits a build report JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_PYTHON = ROOT / ".build_venv" / "Scripts" / "python.exe"
DEPLOY_SCRIPT = BUILD_PYTHON.parent.parent / "Lib" / "site-packages" / "PySide6" / "scripts" / "deploy.py"
SPEC_FILE = ROOT / "pysidedeploy.spec"
WHITELIST_FILE = ROOT / "packaging" / "asset_whitelist.json"
ICON_GEN = ROOT / "packaging" / "create_icon.py"
ICON_PATH = ROOT / "packaging" / "app_icon.ico"
RELEASE_ROOT = ROOT / "release" / "portable"
FINAL_DIR = RELEASE_ROOT / "AI Video Editor"


def _copy_whitelisted_assets(dest_root: Path) -> list[str]:
    cfg = json.loads(WHITELIST_FILE.read_text(encoding="utf-8"))
    copied: list[str] = []
    for item in cfg["whitelisted_files"]:
        src = ROOT / item["source"]
        dst = dest_root / item["dest"]
        if not src.is_file():
            raise FileNotFoundError(f"Whitelisted asset missing: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(item["dest"])

    for meta_src, meta_dest in [
        (ROOT / "packaging" / "NOTICE.txt", dest_root / "NOTICE.txt"),
        (ROOT / "FFMPEG_DISTRIBUTION_DECISION.md", dest_root / "FFMPEG_DISTRIBUTION_DECISION.md"),
        (WHITELIST_FILE, dest_root / "asset_whitelist.json"),
    ]:
        shutil.copy2(meta_src, meta_dest)
        copied.append(meta_dest.name)
    return copied


def _sanitize_portable_dir(dest_root: Path) -> None:
    forbidden_exact = {
        ".env",
        ".venv",
        ".build_venv",
        "tests",
        "input",
        "output",
        "previews",
        "ffmpeg.exe",
        "ffprobe.exe",
        "warm_amber_test.cube",
    }
    forbidden_globs = [
        "*_1.wav",
        "*_2.wav",
        "*_3.wav",
        "*Qt6WebEngine*",
        "*Qt6Pdf*",
        ".env*",
        "api_usage.json",
    ]
    violations: list[str] = []
    for p in dest_root.rglob("*"):
        name_l = p.name.lower()
        if name_l in forbidden_exact:
            violations.append(str(p.relative_to(dest_root)))
        if p.name in {"FFmpeg", "FFprobe"} and p.is_dir():
            violations.append(str(p.relative_to(dest_root)))
        for pat in forbidden_globs:
            if p.match(pat):
                violations.append(str(p.relative_to(dest_root)))
    if violations:
        raise RuntimeError(f"Sanitization failed — forbidden items present: {violations}")


def _compute_metrics(dest_root: Path, build_sec: float) -> dict:
    files = [p for p in dest_root.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    exe_path = dest_root / "AI Video Editor.exe"
    largest = sorted(files, key=lambda x: x.stat().st_size, reverse=True)[:15]
    return {
        "portable_dir": str(dest_root),
        "exe_path": str(exe_path),
        "exe_size_bytes": exe_path.stat().st_size if exe_path.is_file() else 0,
        "exe_size_mb": round((exe_path.stat().st_size / (1024 * 1024)), 2) if exe_path.is_file() else 0.0,
        "total_files": len(files),
        "total_size_bytes": total_bytes,
        "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        "build_duration_sec": round(build_sec, 2),
        "largest_dependencies": [
            {
                "path": str(p.relative_to(dest_root)),
                "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            }
            for p in largest
        ],
    }


def build(dry_run: bool = False) -> int:
    if not BUILD_PYTHON.is_file():
        print(f"ERROR: Isolated build environment missing: {BUILD_PYTHON}")
        return 1
    if not SPEC_FILE.is_file():
        print(f"ERROR: Missing spec file: {SPEC_FILE}")
        return 1

    # 1. Ensure clean studio .ico exists
    subprocess.run([str(BUILD_PYTHON), str(ICON_GEN)], check=True, cwd=str(ROOT))
    if not ICON_PATH.is_file():
        print(f"ERROR: Failed to generate {ICON_PATH}")
        return 1

    # 2. Clean previous staging / target dirs cleanly
    dist_stage_app = RELEASE_ROOT / "AI Video Editor.dist"
    dist_stage_stem = RELEASE_ROOT / "app.dist"
    deployment_tmp = ROOT / "deployment"
    if not dry_run:
        for old_dir in (FINAL_DIR, dist_stage_app, dist_stage_stem, deployment_tmp):
            if old_dir.exists():
                shutil.rmtree(old_dir, ignore_errors=False)
        RELEASE_ROOT.mkdir(parents=True, exist_ok=True)

    # 3. Invoke pyside6-deploy using isolated .build_venv Python
    deploy_exe = BUILD_PYTHON.parent / "pyside6-deploy.exe"
    cmd = [
        str(deploy_exe),
        "-c",
        str(SPEC_FILE),
        "--force",
        "--no-install",
        "--no-warn",
        "--extra-ignore-dirs",
        ".venv,.build_venv,tests,input,output,previews,release,packaging,build",
    ]
    if dry_run:
        cmd.append("--dry-run")

    print("Executing:", " ".join(cmd))
    t0 = time.time()
    env = os.environ.copy()
    # Keep build deterministic & ensure .build_venv scripts/tools take priority
    env["PATH"] = f"{BUILD_PYTHON.parent};{env.get('PATH', '')}"
    res = subprocess.run(cmd, cwd=str(ROOT), env=env, check=False)
    build_sec = time.time() - t0
    if res.returncode != 0:
        print(f"ERROR: pyside6-deploy failed with exit code {res.returncode}")
        return res.returncode

    if dry_run:
        print("Dry run finished cleanly.")
        return 0

    # 4. Promote <title>.dist -> release/portable/AI Video Editor/
    produced_dir = dist_stage_app if dist_stage_app.exists() else dist_stage_stem
    if not produced_dir.exists():
        print(f"ERROR: Expected Nuitka dist output missing under {RELEASE_ROOT}")
        return 1

    shutil.move(str(produced_dir), str(FINAL_DIR))

    # pyside6-deploy calls cleanup() for ROOT/deployment; double-ensure clean repo root
    if deployment_tmp.exists():
        shutil.rmtree(deployment_tmp, ignore_errors=True)

    # 5. Copy whitelisted bundled assets + legal notices (ZERO FFmpeg, ZERO .env, ZERO test artifacts)
    copied = _copy_whitelisted_assets(FINAL_DIR)
    print(f"Copied {len(copied)} whitelisted assets/notices into {FINAL_DIR}")

    # 6. Strict post-build audit
    _sanitize_portable_dir(FINAL_DIR)

    metrics = _compute_metrics(FINAL_DIR, build_sec=build_sec)
    metrics["copied_assets"] = copied
    report_path = RELEASE_ROOT / "portable_build_report.json"
    report_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"Build completed cleanly in {build_sec:.2f}s -> {FINAL_DIR}")
    print(f"Total size: {metrics['total_size_mb']} MB across {metrics['total_files']} files")
    print(f"Build report saved: {report_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Phase 14B standalone portable Windows app")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved pyside6-deploy/Nuitka command only")
    args = parser.parse_args()
    return build(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
