"""
Phase 13F — Project Lifecycle, Revision Backups, Autosave Snapshots, Crash Recovery
and Interrupted Render Queue State Management.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Union

from config.settings import get_settings
from core.creative_timeline import CreativeProject, load_creative_timeline, save_creative_timeline


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "project").strip()).strip("_")
    return cleaned or "project"


def default_recovery_dir() -> Path:
    s = get_settings()
    d = s.autosaves_dir if s.packaged_mode else (s.projects_dir / ".recovery")
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_revisions_dir(recovery_dir: Optional[Path] = None) -> Path:
    base = Path(recovery_dir) if recovery_dir else default_recovery_dir()
    d = base / "revisions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic_write_json(target: Path, payload: Any) -> Path:
    get_settings().assert_safe_destination(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def create_recovery_snapshot(
    project: CreativeProject,
    original_path: Optional[Union[str, Path]] = None,
    recovery_dir: Optional[Union[str, Path]] = None,
    retention: int = 10,
) -> Path:
    """
    Atomically write an autosave recovery snapshot without altering the primary project file.
    """
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    get_settings().assert_safe_destination(rec_dir)
    rec_dir.mkdir(parents=True, exist_ok=True)

    slug = _slugify(project.project_name)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    snap_path = rec_dir / f"{slug}__{stamp}.recovery.json"

    data = project.model_dump(mode="json")
    data["_recovery_meta"] = {
        "project_name": project.project_name,
        "original_path": str(Path(original_path).resolve()) if original_path else (
            str(project.timeline_path) if project.timeline_path else None
        ),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "clip_count": len(project.clips),
        "kind": "autosave",
    }
    _atomic_write_json(snap_path, data)
    _prune_snapshots(rec_dir, prefix=f"{slug}__", suffix=".recovery.json", retention=max(1, int(retention)))
    return snap_path


def create_revision_backup(
    project_path: Union[str, Path],
    recovery_dir: Optional[Union[str, Path]] = None,
    retention: int = 10,
) -> Optional[Path]:
    """Copy existing saved project JSON into `.recovery/revisions/` before overwriting."""
    src = Path(project_path).resolve()
    if not src.exists():
        return None
    rev_dir = default_revisions_dir(Path(recovery_dir) if recovery_dir else None)
    get_settings().assert_safe_destination(rev_dir)
    slug = _slugify(src.stem)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    dst = rev_dir / f"{slug}__{stamp}.revision.json"
    shutil.copy2(src, dst)
    _prune_snapshots(rev_dir, prefix=f"{slug}__", suffix=".revision.json", retention=max(1, int(retention)))
    return dst


def _prune_snapshots(folder: Path, prefix: str, suffix: str, retention: int) -> None:
    if not folder.exists():
        return
    matches = sorted(
        [p for p in folder.iterdir() if p.is_file() and p.name.startswith(prefix) and p.name.endswith(suffix)],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in matches[retention:]:
        try:
            old.unlink()
        except Exception:
            pass


def list_recovery_snapshots(
    project_name: Optional[str] = None,
    recovery_dir: Optional[Union[str, Path]] = None,
    include_revisions: bool = True,
) -> list[dict[str, Any]]:
    """Return newest-first autosave snapshots and revision backups."""
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    dirs_to_scan: list[tuple[Path, str]] = [(rec_dir, "autosave")]
    if include_revisions:
        dirs_to_scan.append((default_revisions_dir(rec_dir), "revision"))

    slug_filter = _slugify(project_name) if project_name else None
    results: list[dict[str, Any]] = []
    for folder, kind in dirs_to_scan:
        if not folder.exists():
            continue
        for item in folder.iterdir():
            if not item.is_file() or not item.name.endswith(".json"):
                continue
            if slug_filter and not item.name.lower().startswith(f"{slug_filter.lower()}__"):
                continue
            meta: dict[str, Any] = {}
            proj_name = item.name.split("__")[0]
            orig_path: Optional[str] = None
            clip_count = 0
            saved_at = datetime.fromtimestamp(item.stat().st_mtime).isoformat(timespec="seconds")
            try:
                raw = json.loads(item.read_text(encoding="utf-8"))
                meta = raw.get("_recovery_meta", {})
                proj_name = meta.get("project_name") or raw.get("project_name") or proj_name
                orig_path = meta.get("original_path") or raw.get("timeline_path")
                clip_count = int(meta.get("clip_count") or len(raw.get("clips", [])))
                saved_at = meta.get("saved_at") or saved_at
            except Exception:
                continue
            results.append({
                "snapshot_path": str(item.resolve()),
                "file_name": item.name,
                "project_name": proj_name,
                "original_path": orig_path,
                "clip_count": clip_count,
                "saved_at": saved_at,
                "mtime": item.stat().st_mtime,
                "kind": meta.get("kind") or kind,
                "size_bytes": item.stat().st_size,
            })

    results.sort(key=lambda r: r["mtime"], reverse=True)
    return results


def restore_recovery_snapshot(snapshot_path: Union[str, Path]) -> tuple[CreativeProject, Optional[Path]]:
    """Load a snapshot JSON into CreativeProject without clobbering disk files."""
    sp = Path(snapshot_path).resolve()
    if not sp.exists():
        raise FileNotFoundError(f"Recovery snapshot not found: {sp}")
    raw = json.loads(sp.read_text(encoding="utf-8"))
    meta = raw.pop("_recovery_meta", {}) if isinstance(raw, dict) else {}
    proj = load_creative_timeline(sp)
    orig = meta.get("original_path")
    orig_path = Path(orig).resolve() if orig else None
    if orig_path is not None:
        proj.timeline_path = orig_path
    return proj, orig_path


def rename_project_file(
    project: CreativeProject,
    current_path: Optional[Path],
    new_name: str,
) -> tuple[CreativeProject, Path]:
    """Rename active project and save cleanly to a matching new filename if needed."""
    clean = (new_name or "").strip()
    if not clean:
        raise ValueError("Project name cannot be empty.")
    project.project_name = clean
    base_dir = current_path.parent if current_path else get_settings().projects_dir
    get_settings().assert_safe_destination(base_dir)
    new_file = get_settings().get_safe_output_path(base_dir / f"{_slugify(clean)}_timeline.json", overwrite=False)
    saved = save_creative_timeline(project, path=new_file, overwrite=True)
    return project, saved


def duplicate_project_file(
    source_path: Union[str, Path],
    new_name: Optional[str] = None,
    dest_dir: Optional[Union[str, Path]] = None,
) -> tuple[CreativeProject, Path]:
    """Duplicate an existing saved project JSON under a fresh name without altering source media."""
    proj = load_creative_timeline(source_path)
    target_name = (new_name or f"{proj.project_name}_copy").strip()
    proj.project_name = target_name
    out_dir = Path(dest_dir).resolve() if dest_dir else Path(source_path).resolve().parent
    get_settings().assert_safe_destination(out_dir)
    target_file = get_settings().get_safe_output_path(out_dir / f"{_slugify(target_name)}_timeline.json", overwrite=False)
    saved = save_creative_timeline(proj, path=target_file, overwrite=True)
    return proj, saved


def discover_projects(
    recent_paths: Optional[list[str]] = None,
    extra_dirs: Optional[list[Union[str, Path]]] = None,
    query: str = "",
) -> list[dict[str, Any]]:
    """Collect project entries from recents and project directories, optionally filtered by query."""
    settings = get_settings()
    seen: dict[str, Path] = {}
    ordered: list[tuple[Path, bool]] = []

    for rp in (recent_paths or []):
        p = Path(rp)
        key = str(p).lower() if os.name == "nt" else str(p)
        if key not in seen:
            seen[key] = p
            ordered.append((p, True))

    scan_dirs = [settings.projects_dir] + [Path(d) for d in (extra_dirs or [])]
    for d in scan_dirs:
        if not d.exists():
            continue
        for item in d.glob("*.json"):
            if item.name.startswith(".") or item.name.endswith("_production_package.json") or item.name.endswith("_sound_plan.json"):
                continue
            key = str(item.resolve()).lower() if os.name == "nt" else str(item.resolve())
            if key not in seen:
                seen[key] = item.resolve()
                ordered.append((item.resolve(), False))

    q = (query or "").strip().lower()
    rows: list[dict[str, Any]] = []
    for p, is_recent in ordered:
        exists = p.exists()
        proj_name = p.stem
        aspect = "-"
        quality = "-"
        clips_count = 0
        modified = ""
        if exists:
            modified = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if "clips" not in raw or "project_name" not in raw:
                    continue
                proj_name = str(raw.get("project_name") or proj_name)
                aspect = str(raw.get("aspect_ratio") or "16:9")
                quality = str(raw.get("quality") or "1080p")
                clips_count = len(raw.get("clips", []))
            except Exception:
                continue
        elif not is_recent:
            continue

        if q and q not in proj_name.lower() and q not in str(p).lower():
            continue

        rows.append({
            "path": str(p),
            "project_name": proj_name,
            "aspect_ratio": aspect,
            "quality": quality,
            "clip_count": clips_count,
            "modified": modified,
            "exists": exists,
            "is_recent": is_recent,
        })
    return rows


def mark_session_active(active: bool, recovery_dir: Optional[Union[str, Path]] = None) -> None:
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    rec_dir.mkdir(parents=True, exist_ok=True)
    sentinel = rec_dir / ".session_active"
    if active:
        sentinel.write_text(datetime.now().isoformat(), encoding="utf-8")
    elif sentinel.exists():
        try:
            sentinel.unlink()
        except Exception:
            pass


def was_session_unclean(recovery_dir: Optional[Union[str, Path]] = None) -> bool:
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    return (rec_dir / ".session_active").exists()


def save_queue_state(jobs_data: list[dict[str, Any]], recovery_dir: Optional[Union[str, Path]] = None) -> Path:
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    return _atomic_write_json(rec_dir / ".queue_state.json", {"jobs": jobs_data, "updated_at": datetime.now().isoformat()})


def load_interrupted_queue_jobs(recovery_dir: Optional[Union[str, Path]] = None) -> list[dict[str, Any]]:
    rec_dir = Path(recovery_dir).resolve() if recovery_dir else default_recovery_dir()
    qf = rec_dir / ".queue_state.json"
    if not qf.exists():
        return []
    try:
        data = json.loads(qf.read_text(encoding="utf-8"))
        jobs = data.get("jobs", [])
        return [j for j in jobs if j.get("status") in ("Queued", "Rendering", "Interrupted", "Paused")]
    except Exception:
        return []
