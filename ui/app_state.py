"""
UI state controller, persistent studio preferences & workspace layout persistence (Phase 13A).
Completely decoupled from FFmpeg rendering pipelines: reads/writes Phase 11/12 CreativeProject JSON cleanly.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field
from PySide6.QtCore import QObject, Signal

from config.settings import Settings, get_settings
from core.creative_timeline import (
    CreativeProject,
    MediaBinAsset,
    create_creative_project,
    load_creative_timeline,
    save_creative_timeline,
)
from core.export_manager import detect_missing_media, relink_media
from core.project_manager import (
    create_recovery_snapshot,
    create_revision_backup,
    duplicate_project_file,
    list_recovery_snapshots,
    rename_project_file,
    restore_recovery_snapshot,
)
from ui.workers.media_workers import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    BackgroundTaskManager,
)


class StudioPreferences(BaseModel):
    """Persistent desktop studio settings + window/dock layout state (never stores secret keys)."""
    enable_nvenc: bool = True
    nvenc_preset: str = "p4"
    whisper_model: str = "base"
    whisper_compute_type: str = "int8"
    gemini_allow_api: bool = False  # Strictly disabled by default; requires explicit user opt-in
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_daily_call_limit: int = 20
    default_aspect_ratio: str = "16:9"
    default_quality: str = "1080p"
    preview_height: int = 480
    autosave_interval_sec: int = 60
    autosave_dir: Optional[str] = None
    autosave_retention: int = 10
    default_exports_dir: Optional[str] = None
    external_ffmpeg_path: Optional[str] = None
    external_ffprobe_path: Optional[str] = None
    recent_projects: list[str] = Field(default_factory=list)
    last_opened_project: Optional[str] = None
    window_geometry_b64: Optional[str] = None
    window_state_b64: Optional[str] = None

    def apply_to_engine_settings(self, engine_settings: Optional[Settings] = None) -> Settings:
        """Synchronize runtime Settings instance with persisted UI preferences safely."""
        cfg = engine_settings or get_settings()
        cfg.enable_nvenc = bool(self.enable_nvenc)
        cfg.nvenc_preset = self.nvenc_preset or "p4"
        cfg.whisper_model = self.whisper_model or "base"
        cfg.whisper_compute_type = self.whisper_compute_type or "int8"
        cfg.gemini_allow_api = bool(self.gemini_allow_api)
        cfg.gemini_model = self.gemini_model or "gemini-3.5-flash-lite"
        cfg.gemini_daily_call_limit = max(1, int(self.gemini_daily_call_limit))
        cfg.preview_height = max(240, int(self.preview_height))
        cfg.refresh_ffmpeg_binaries(self.external_ffmpeg_path, self.external_ffprobe_path)
        return cfg

    def effective_autosave_dir(self) -> Path:
        if self.autosave_dir:
            p = Path(self.autosave_dir)
            get_settings().assert_safe_destination(p)
            p.mkdir(parents=True, exist_ok=True)
            return p
        settings = get_settings()
        d = settings.autosaves_dir if settings.packaged_mode else (settings.projects_dir / ".recovery")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def effective_exports_dir(self) -> Path:
        if self.default_exports_dir:
            p = Path(self.default_exports_dir)
            get_settings().assert_safe_destination(p)
            p.mkdir(parents=True, exist_ok=True)
            return p
        return get_settings().exports_dir


class StudioController(QObject):
    """Coordinates active CreativeProject state, recents, settings & layout persistence."""

    project_changed = Signal(object)       # Emits Optional[CreativeProject]
    media_bin_changed = Signal()
    asset_updated = Signal(int)          # Emits asset_id
    dirty_changed = Signal(bool)
    preferences_changed = Signal(object)   # Emits StudioPreferences
    recent_projects_changed = Signal(list)
    status_message_changed = Signal(str)
    import_progress = Signal(int, int, str)
    import_finished = Signal(int, int, int)
    import_error = Signal(str, str)
    proxy_progress = Signal(str, int, float)
    proxy_finished = Signal(str, int, str)

    MAX_RECENT = 10

    def __init__(self, state_file: Optional[Path] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.engine_settings = get_settings()
        self.state_file = (
            Path(state_file)
            if state_file
            else self.engine_settings.state_file
        )
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.engine_settings.assert_safe_destination(self.state_file)

        self.preferences = self._load_preferences()
        self.preferences.apply_to_engine_settings(self.engine_settings)

        self.active_project: Optional[CreativeProject] = None
        self.active_project_path: Optional[Path] = None
        self.dirty: bool = False
        self.task_manager = BackgroundTaskManager(max_workers=2, parent=self)

    def _load_preferences(self) -> StudioPreferences:
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                return StudioPreferences(**data)
            except Exception:
                pass
        return StudioPreferences()

    def save_preferences(self) -> Path:
        self.engine_settings.assert_safe_destination(self.state_file)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.preferences.model_dump(mode="json"), indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)
        return self.state_file

    def update_preferences(self, updated: StudioPreferences) -> None:
        # Preserve persisted recents and layout unless explicitly replaced
        updated.recent_projects = list(self.preferences.recent_projects)
        updated.last_opened_project = self.preferences.last_opened_project
        updated.window_geometry_b64 = self.preferences.window_geometry_b64
        updated.window_state_b64 = self.preferences.window_state_b64
        self.preferences = updated
        self.preferences.apply_to_engine_settings(self.engine_settings)
        self.save_preferences()
        self.preferences_changed.emit(self.preferences)
        self.status_message_changed.emit("Application settings saved.")

    def push_recent_project(self, path: Path) -> None:
        resolved = str(Path(path).resolve())
        norm = resolved.lower() if os.name == "nt" else resolved
        cleaned = [
            p for p in self.preferences.recent_projects
            if (p.lower() if os.name == "nt" else p) != norm
        ]
        cleaned.insert(0, resolved)
        self.preferences.recent_projects = cleaned[: self.MAX_RECENT]
        self.preferences.last_opened_project = resolved
        self.save_preferences()
        self.recent_projects_changed.emit(list(self.preferences.recent_projects))

    def remove_recent_project(self, path: Union[str, Path]) -> None:
        resolved = str(Path(path).resolve())
        norm = resolved.lower() if os.name == "nt" else resolved
        self.preferences.recent_projects = [
            p for p in self.preferences.recent_projects
            if (p.lower() if os.name == "nt" else p) != norm
        ]
        if self.preferences.last_opened_project:
            last_norm = self.preferences.last_opened_project.lower() if os.name == "nt" else self.preferences.last_opened_project
            if last_norm == norm:
                self.preferences.last_opened_project = (
                    self.preferences.recent_projects[0] if self.preferences.recent_projects else None
                )
        self.save_preferences()
        self.recent_projects_changed.emit(list(self.preferences.recent_projects))

    def mark_dirty(self, is_dirty: bool = True) -> None:
        if self.dirty != bool(is_dirty):
            self.dirty = bool(is_dirty)
            self.dirty_changed.emit(self.dirty)

    def new_project(
        self,
        project_name: str,
        aspect_ratio: Optional[str] = None,
        quality: Optional[str] = None,
        fps: float = 30.0,
        target_lufs: float = -14.0,
        output_path: Optional[Path] = None,
        overwrite: bool = False,
    ) -> CreativeProject:
        proj = create_creative_project(
            project_name=project_name.strip(),
            aspect_ratio=aspect_ratio or self.preferences.default_aspect_ratio,
            quality=quality or self.preferences.default_quality,
            fps=fps,
            target_lufs=target_lufs,
            output_path=output_path,
            overwrite=overwrite,
        )
        self.active_project = proj
        self.active_project_path = proj.timeline_path
        self.dirty = False
        if proj.timeline_path:
            self.push_recent_project(proj.timeline_path)
        self.dirty_changed.emit(False)
        self.project_changed.emit(self.active_project)
        self.status_message_changed.emit(f"Created project '{proj.project_name}' ({proj.aspect_ratio}, {proj.quality}).")
        return proj

    def open_project(self, path: Path) -> CreativeProject:
        proj = load_creative_timeline(path)
        if not proj.media_bin and (proj.clips or proj.overlays or proj.audio_tracks):
            self._seed_media_bin_from_timeline(proj)
        self.active_project = proj
        self.active_project_path = proj.timeline_path or Path(path).resolve()
        self.dirty = False
        self.push_recent_project(self.active_project_path)
        self.dirty_changed.emit(False)
        self.project_changed.emit(self.active_project)
        self.media_bin_changed.emit()
        self.status_message_changed.emit(
            f"Opened '{proj.project_name}' — {len(proj.clips)} clip(s), {len(proj.media_bin)} media asset(s), {proj.aspect_ratio}"
        )
        return proj

    def _seed_media_bin_from_timeline(self, project: CreativeProject) -> None:
        """Populate MediaBinAsset entries cleanly when loading legacy Phase 11/12 timelines."""
        seen_paths: set[str] = set()
        next_id = 1
        candidates: list[tuple[Path, str, str]] = []
        for c in project.clips:
            candidates.append((Path(c.source_path), "video", "Video"))
        for ov in project.overlays:
            ext = Path(ov.source_path).suffix.lower()
            mtype = "image" if ext in IMAGE_EXTENSIONS else "video"
            candidates.append((Path(ov.source_path), mtype, "B-Roll" if ov.kind == "broll" else "Images"))
        for at in project.audio_tracks:
            candidates.append((Path(at.source_path), "audio", "Audio"))

        for p, mtype, folder in candidates:
            key = str(p.resolve()).lower() if os.name == "nt" else str(p.resolve())
            if key in seen_paths:
                continue
            seen_paths.add(key)
            fsize = p.stat().st_size if p.exists() else 0
            project.media_bin.append(
                MediaBinAsset(
                    id=next_id,
                    file_path=p,
                    file_name=p.name,
                    media_type=mtype,  # type: ignore[arg-type]
                    folder=folder,
                    file_size_bytes=fsize,
                    usable=p.exists(),
                    issues=[] if p.exists() else ["Source file not found on disk"],
                )
            )
            next_id += 1

    def save_project(self, target_path: Optional[Path] = None) -> Path:
        if self.active_project is None:
            raise RuntimeError("No active project to save.")
        save_dest = Path(target_path) if target_path else self.active_project_path
        if save_dest and Path(save_dest).exists():
            create_revision_backup(
                save_dest,
                recovery_dir=self.preferences.effective_autosave_dir(),
                retention=self.preferences.autosave_retention,
            )
        written = save_creative_timeline(self.active_project, path=save_dest, overwrite=True)
        self.active_project_path = written
        self.push_recent_project(written)
        self.dirty = False
        self.dirty_changed.emit(False)
        self.project_changed.emit(self.active_project)
        self.status_message_changed.emit(f"Saved project to {written.name}.")
        return written

    def save_project_as(self, target_path: Path) -> Path:
        return self.save_project(target_path=Path(target_path))

    def rename_active_project(self, new_name: str) -> Path:
        if self.active_project is None:
            raise RuntimeError("No active project to rename.")
        proj, written = rename_project_file(self.active_project, self.active_project_path, new_name)
        self.active_project = proj
        self.active_project_path = written
        self.push_recent_project(written)
        self.dirty = False
        self.dirty_changed.emit(False)
        self.project_changed.emit(self.active_project)
        self.status_message_changed.emit(f"Renamed project to '{proj.project_name}' ({written.name}).")
        return written

    def duplicate_active_project(self, new_name: Optional[str] = None) -> tuple[CreativeProject, Path]:
        if self.active_project is None:
            raise RuntimeError("No active project to duplicate.")
        if self.dirty or self.active_project_path is None:
            self.save_project()
        proj, written = duplicate_project_file(self.active_project_path, new_name=new_name)
        self.push_recent_project(written)
        self.status_message_changed.emit(f"Duplicated project to '{written.name}'.")
        return proj, written

    def create_autosave_snapshot(self) -> Optional[Path]:
        if self.active_project is None:
            return None
        snap = create_recovery_snapshot(
            self.active_project,
            original_path=self.active_project_path,
            recovery_dir=self.preferences.effective_autosave_dir(),
            retention=self.preferences.autosave_retention,
        )
        self.status_message_changed.emit(f"Autosave snapshot updated ({snap.name}).")
        return snap

    def list_recovery_snapshots(self, project_name: Optional[str] = None) -> list[dict]:
        return list_recovery_snapshots(
            project_name=project_name,
            recovery_dir=self.preferences.effective_autosave_dir(),
            include_revisions=True,
        )

    def restore_snapshot(self, snapshot_path: Union[str, Path]) -> CreativeProject:
        proj, orig_path = restore_recovery_snapshot(snapshot_path)
        self.active_project = proj
        self.active_project_path = orig_path
        if not proj.media_bin and (proj.clips or proj.overlays or proj.audio_tracks):
            self._seed_media_bin_from_timeline(proj)
        self.dirty = True
        self.dirty_changed.emit(True)
        self.project_changed.emit(self.active_project)
        self.media_bin_changed.emit()
        self.status_message_changed.emit(f"Restored recovery snapshot for '{proj.project_name}'.")
        return proj

    def get_missing_media(self) -> list[dict[str, str]]:
        if self.active_project is None:
            return []
        missing = detect_missing_media(self.active_project)
        for a in self.active_project.media_bin:
            if not Path(a.file_path).exists():
                missing.append({"kind": "media_bin", "id": str(a.id), "path": str(a.file_path)})
        return missing

    def relink_missing_media(self, path_mapping: dict[str, Union[str, Path]]) -> int:
        if self.active_project is None:
            return 0
        count = relink_media(self.active_project, path_mapping)
        norm_map = {str(Path(k)): Path(v).resolve() for k, v in path_mapping.items() if Path(v).exists()}
        raw_map = {str(k): Path(v).resolve() for k, v in path_mapping.items() if Path(v).exists()}
        combined = {**raw_map, **norm_map}
        for a in self.active_project.media_bin:
            k = str(a.file_path)
            if k in combined or str(Path(k)) in combined:
                new_p = combined.get(k) or combined[str(Path(k))]
                a.file_path = new_p
                a.file_name = new_p.name
                a.usable = new_p.exists()
                a.issues = [] if a.usable else ["Source file not found on disk"]
                count += 1
        if count > 0:
            self.mark_dirty(True)
            self.project_changed.emit(self.active_project)
            self.media_bin_changed.emit()
            self.status_message_changed.emit(f"Relinked {count} media reference(s).")
        return count

    def update_project_properties(
        self,
        *,
        project_name: str,
        aspect_ratio: str,
        quality: str,
        fps: float,
        target_lufs: float,
    ) -> CreativeProject:
        if self.active_project is None:
            raise RuntimeError("No active project.")
        self.engine_settings.resolve_canvas_dimensions(aspect_ratio=aspect_ratio, quality=quality)
        self.active_project.project_name = project_name.strip() or self.active_project.project_name
        self.active_project.aspect_ratio = aspect_ratio
        self.active_project.quality = quality
        self.active_project.fps = float(fps)
        self.active_project.target_lufs = float(target_lufs)
        self.mark_dirty(True)
        self.project_changed.emit(self.active_project)
        self.status_message_changed.emit(f"Updated project properties ({aspect_ratio}, {quality}, {fps:.2f} fps).")
        return self.active_project

    def close_project(self) -> None:
        self.active_project = None
        self.active_project_path = None
        self.dirty = False
        self.dirty_changed.emit(False)
        self.project_changed.emit(None)
        self.status_message_changed.emit("Closed project.")

    def save_window_layout(self, geometry_bytes: bytes, state_bytes: bytes) -> None:
        self.preferences.window_geometry_b64 = base64.b64encode(geometry_bytes).decode("ascii")
        self.preferences.window_state_b64 = base64.b64encode(state_bytes).decode("ascii")
        self.save_preferences()

    def load_window_layout_bytes(self) -> tuple[Optional[bytes], Optional[bytes]]:
        geom = (
            base64.b64decode(self.preferences.window_geometry_b64)
            if self.preferences.window_geometry_b64
            else None
        )
        state = (
            base64.b64decode(self.preferences.window_state_b64)
            if self.preferences.window_state_b64
            else None
        )
        return geom, state

    def clear_window_layout(self) -> None:
        self.preferences.window_geometry_b64 = None
        self.preferences.window_state_b64 = None
        self.save_preferences()

    # ---- Phase 13B: Media Bin, Folders, Asynchronous Import & Proxies ----
    def _ensure_active_project_for_media(self) -> CreativeProject:
        if self.active_project is None:
            return self.new_project("studio_project")
        return self.active_project

    def existing_sha256_map(self) -> dict[str, str]:
        if self.active_project is None:
            return {}
        return {a.sha256: a.file_name for a in self.active_project.media_bin if a.sha256}

    def get_asset_by_id(self, asset_id: int) -> Optional[MediaBinAsset]:
        if self.active_project is None:
            return None
        for a in self.active_project.media_bin:
            if a.id == asset_id:
                return a
        return None

    def create_media_folder(self, folder_name: str) -> bool:
        clean = (folder_name or "").strip()
        if not clean:
            return False
        proj = self._ensure_active_project_for_media()
        if any(f.lower() == clean.lower() for f in proj.media_folders):
            return False
        proj.media_folders.append(clean)
        self.mark_dirty(True)
        self.media_bin_changed.emit()
        self.status_message_changed.emit(f"Created Media Bin folder '{clean}'.")
        return True

    def add_media_bin_asset(self, asset: MediaBinAsset) -> tuple[bool, Optional[MediaBinAsset]]:
        proj = self._ensure_active_project_for_media()
        norm_new = str(Path(asset.file_path).resolve()).lower() if os.name == "nt" else str(Path(asset.file_path).resolve())
        for existing in proj.media_bin:
            norm_ex = str(Path(existing.file_path).resolve()).lower() if os.name == "nt" else str(Path(existing.file_path).resolve())
            if norm_ex == norm_new or (asset.sha256 and existing.sha256 == asset.sha256):
                return False, existing

        next_id = max((a.id for a in proj.media_bin), default=0) + 1
        asset.id = next_id
        if asset.folder and not any(f.lower() == asset.folder.lower() for f in proj.media_folders):
            proj.media_folders.append(asset.folder)
        proj.media_bin.append(asset)
        self.mark_dirty(True)
        self.media_bin_changed.emit()
        return True, asset

    def remove_media_bin_assets(self, asset_ids: list[int]) -> int:
        """Remove selected items from the project Media Bin WITHOUT deleting original files."""
        if self.active_project is None or not asset_ids:
            return 0
        id_set = set(asset_ids)
        before = len(self.active_project.media_bin)
        self.active_project.media_bin = [a for a in self.active_project.media_bin if a.id not in id_set]
        removed = before - len(self.active_project.media_bin)
        if removed > 0:
            self.mark_dirty(True)
            self.media_bin_changed.emit()
            self.status_message_changed.emit(
                f"Removed {removed} asset(s) from project Media Bin (original files untouched)."
            )
        return removed

    def move_assets_to_folder(self, asset_ids: list[int], folder_name: str) -> int:
        if self.active_project is None or not folder_name.strip():
            return 0
        target = folder_name.strip()
        if not any(f.lower() == target.lower() for f in self.active_project.media_folders):
            self.active_project.media_folders.append(target)
        id_set = set(asset_ids)
        moved = 0
        for a in self.active_project.media_bin:
            if a.id in id_set:
                a.folder = target
                moved += 1
        if moved > 0:
            self.mark_dirty(True)
            self.media_bin_changed.emit()
            self.status_message_changed.emit(f"Moved {moved} asset(s) to '{target}'.")
        return moved

    def set_asset_prefer_proxy(self, asset_id: int, prefer_proxy: bool) -> Optional[MediaBinAsset]:
        asset = self.get_asset_by_id(asset_id)
        if asset is None:
            return None
        asset.prefer_proxy = bool(prefer_proxy)
        self.mark_dirty(True)
        self.asset_updated.emit(asset.id)
        self.media_bin_changed.emit()
        return asset

    def import_media_paths(self, raw_paths: list[Path], target_folder: Optional[str] = None) -> bool:
        """Launch background MediaImportWorker to ingest files without blocking GUI."""
        self._ensure_active_project_for_media()
        worker = self.task_manager.start_import_batch(
            raw_paths=raw_paths,
            existing_sha256_to_name=self.existing_sha256_map(),
            target_folder=target_folder,
        )
        if worker is None:
            self.status_message_changed.emit("No new supported media files found (or import already running).")
            return False

        worker.signals.progress.connect(self.import_progress.emit)
        worker.signals.asset_ready.connect(self._on_worker_asset_ready)
        worker.signals.duplicate_skipped.connect(
            lambda fn, orig: self.status_message_changed.emit(f"Skipped duplicate '{fn}' (matches '{orig}').")
        )
        worker.signals.file_failed.connect(self.import_error.emit)
        worker.signals.batch_finished.connect(
            lambda _key, imp, dup, err: self._on_import_batch_finished(imp, dup, err)
        )
        self.task_manager.submit_import_worker(worker)
        return True

    def _on_worker_asset_ready(self, bin_asset: MediaBinAsset, _job_key: str) -> None:
        self.add_media_bin_asset(bin_asset)

    def _on_import_batch_finished(self, imported: int, duplicates: int, errors: int) -> None:
        self.import_finished.emit(imported, duplicates, errors)
        self.status_message_changed.emit(
            f"Import complete: {imported} added, {duplicates} duplicate(s) skipped, {errors} failed."
        )

    def request_proxy_generation(self, asset_ids: list[int], height: int = 480) -> int:
        """Submit asynchronous FFmpeg proxy generation jobs for selected video assets."""
        if self.active_project is None:
            return 0
        submitted = 0
        for aid in asset_ids:
            asset = self.get_asset_by_id(aid)
            if asset is None or asset.media_type != "video" or not asset.usable:
                continue
            worker = self.task_manager.create_proxy_worker(
                source_path=asset.file_path,
                sha256=asset.sha256,
                height=height,
            )
            if worker is None:
                continue
            asset.proxy_status = "generating"
            self.asset_updated.emit(asset.id)
            worker.signals.progress.connect(self.proxy_progress.emit)
            worker.signals.completed.connect(self._on_proxy_completed)
            worker.signals.failed.connect(self._on_proxy_failed)
            worker.signals.canceled.connect(self._on_proxy_canceled)
            self.task_manager.submit_proxy_worker(worker)
            submitted += 1

        if submitted:
            self.media_bin_changed.emit()
            self.status_message_changed.emit(f"Queued {height}p proxy generation for {submitted} video(s)...")
        return submitted

    def _on_proxy_completed(self, src_str: str, height: int, proxy_path_str: str) -> None:
        if self.active_project is None:
            return
        norm = str(Path(src_str).resolve()).lower() if os.name == "nt" else str(Path(src_str).resolve())
        for a in self.active_project.media_bin:
            ex = str(Path(a.file_path).resolve()).lower() if os.name == "nt" else str(Path(a.file_path).resolve())
            if ex == norm:
                a.proxy_paths[str(height)] = proxy_path_str
                a.proxy_status = f"ready ({height}p)"
                a.prefer_proxy = True
                self.mark_dirty(True)
                self.asset_updated.emit(a.id)
        self.media_bin_changed.emit()
        self.proxy_finished.emit(src_str, height, proxy_path_str)
        self.status_message_changed.emit(f"Proxy ready ({height}p): {Path(proxy_path_str).name}")

    def _on_proxy_failed(self, src_str: str, height: int, err: str) -> None:
        if self.active_project is None:
            return
        norm = str(Path(src_str).resolve()).lower() if os.name == "nt" else str(Path(src_str).resolve())
        for a in self.active_project.media_bin:
            ex = str(Path(a.file_path).resolve()).lower() if os.name == "nt" else str(Path(a.file_path).resolve())
            if ex == norm:
                a.proxy_status = "failed"
                self.asset_updated.emit(a.id)
        self.media_bin_changed.emit()
        self.import_error.emit(Path(src_str).name, f"Proxy ({height}p) failed: {err}")

    def _on_proxy_canceled(self, src_str: str, _height: int) -> None:
        if self.active_project is None:
            return
        norm = str(Path(src_str).resolve()).lower() if os.name == "nt" else str(Path(src_str).resolve())
        for a in self.active_project.media_bin:
            ex = str(Path(a.file_path).resolve()).lower() if os.name == "nt" else str(Path(a.file_path).resolve())
            if ex == norm:
                a.proxy_status = "ready" if a.proxy_paths else "canceled"
                self.asset_updated.emit(a.id)
        self.media_bin_changed.emit()

    def cancel_background_tasks(self, wait_ms: int = 5000) -> None:
        self.task_manager.cancel_all(wait_ms=wait_ms)
