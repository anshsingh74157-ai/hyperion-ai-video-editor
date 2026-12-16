"""
Phase 13F — Background Render Queue, Verified Export Worker & Portable Packaging Worker.
Hardware-safe sequential GPU dispatch (1 NVENC session at a time for RTX 3050 4GB VRAM),
non-corrupting cancellation, elapsed/ETA tracking, and interrupted-job recovery persistence.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from config.settings import get_settings
from core.creative_timeline import CreativeProject
from core.export_manager import (
    ExportAuditReport,
    ExportConfig,
    export_verified_production,
    package_project,
)
from core.ffmpeg_runner import FFmpegCanceledError
from core.project_manager import load_interrupted_queue_jobs, save_queue_state


@dataclass
class RenderQueueJob:
    job_id: str
    project_name: str
    project_snapshot: dict[str, Any]
    project_file_path: Optional[str]
    export_config: ExportConfig
    approved: bool = False
    status: str = "Queued"      # Queued | Rendering | Completed | Failed | Canceled | Paused | Interrupted
    progress_pct: float = 0.0
    stage: str = "Waiting in queue"
    elapsed_sec: float = 0.0
    eta_sec: Optional[float] = None
    output_path: Optional[str] = None
    error_message: Optional[str] = None
    audit_report: Optional[ExportAuditReport] = None
    created_at: float = field(default_factory=time.time)

    def to_persist_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_name": self.project_name,
            "project_snapshot": self.project_snapshot,
            "project_file_path": self.project_file_path,
            "export_config": self.export_config.model_dump(mode="json"),
            "approved": self.approved,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "stage": self.stage,
            "output_path": self.output_path,
            "error_message": self.error_message,
            "created_at": self.created_at,
        }

    @classmethod
    def from_persist_dict(cls, data: dict[str, Any]) -> "RenderQueueJob":
        cfg = ExportConfig(**data["export_config"])
        status = data.get("status", "Interrupted")
        if status in ("Rendering", "Queued", "Paused"):
            status = "Interrupted"
        return cls(
            job_id=str(data.get("job_id") or uuid.uuid4().hex[:10]),
            project_name=str(data.get("project_name") or "project"),
            project_snapshot=dict(data.get("project_snapshot") or {}),
            project_file_path=data.get("project_file_path"),
            export_config=cfg,
            approved=bool(data.get("approved", False)),
            status=status,
            progress_pct=0.0,
            stage="Interrupted before completion (ready to retry)",
            output_path=data.get("output_path"),
            error_message=data.get("error_message"),
            created_at=float(data.get("created_at") or time.time()),
        )


class ExportJobThread(QThread):
    """Runs one verified ExportConfig render cleanly off the GUI thread."""

    job_progress = Signal(str, float, str, float, object)  # job_id, pct, stage, elapsed, eta_or_None
    job_completed = Signal(str, object)                    # job_id, ExportAuditReport
    job_failed = Signal(str, str)                          # job_id, error
    job_canceled = Signal(str)                             # job_id

    def __init__(self, job: RenderQueueJob, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.job = job
        self.cancel_event = threading.Event()
        self._start_time = 0.0

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        self._start_time = time.monotonic()
        try:
            project = CreativeProject(**self.job.project_snapshot)

            def _on_progress(pct: float, stage: str) -> None:
                elapsed = max(0.0, time.monotonic() - self._start_time)
                eta: Optional[float] = None
                if pct >= 3.0 and pct < 99.5:
                    total_est = elapsed / (pct / 100.0)
                    eta = max(0.0, total_est - elapsed)
                self.job_progress.emit(self.job.job_id, float(pct), str(stage), elapsed, eta)

            audit = export_verified_production(
                project,
                approved=self.job.approved,
                export_config=self.job.export_config,
                progress_callback=_on_progress,
                cancel_event=self.cancel_event,
            )
            if not audit.passed_audit:
                reasons = "; ".join(audit.audit_errors) or "Mandatory quality control audit failed."
                self.job.audit_report = audit
                self.job.output_path = str(audit.file_path)
                self.job_failed.emit(self.job.job_id, f"Quality control failed: {reasons}")
                return
            self.job_completed.emit(self.job.job_id, audit)
        except FFmpegCanceledError:
            self.job_canceled.emit(self.job.job_id)
        except Exception as exc:
            if self.cancel_event.is_set():
                self.job_canceled.emit(self.job.job_id)
            else:
                self.job_failed.emit(self.job.job_id, str(exc))


class RenderQueueManager(QObject):
    """
    Coordinates sequential background video exports (max 1 NVENC job at a time),
    live progress/ETA emission, safe cancellation, retries, and crash persistence.
    """

    queue_changed = Signal()
    job_updated = Signal(str)              # job_id
    job_finished = Signal(str, object)     # job_id, ExportAuditReport
    job_failed = Signal(str, str)          # job_id, error_msg

    def __init__(self, recovery_dir: Optional[Path] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.recovery_dir = recovery_dir
        self.jobs: list[RenderQueueJob] = []
        self._active_thread: Optional[ExportJobThread] = None
        self._paused: bool = False
        self._shutting_down: bool = False

    def set_recovery_dir(self, recovery_dir: Optional[Path]) -> None:
        self.recovery_dir = recovery_dir

    def is_paused(self) -> bool:
        return self._paused

    def is_rendering(self) -> bool:
        return self._active_thread is not None and self._active_thread.isRunning()

    def get_job(self, job_id: str) -> Optional[RenderQueueJob]:
        for j in self.jobs:
            if j.job_id == job_id:
                return j
        return None

    def enqueue(
        self,
        project: CreativeProject,
        export_config: ExportConfig,
        *,
        approved: bool = False,
        project_file_path: Optional[Path] = None,
        auto_start: bool = False,
    ) -> RenderQueueJob:
        snap = project.model_dump(mode="json")
        target_name = export_config.filename
        if not target_name:
            tw, th = export_config.resolve_dimensions()
            ext = ".mov" if export_config.audio_codec.lower() == "wav" else ".mp4"
            target_name = f"{project.project_name}_{tw}x{th}_{export_config.quality}{ext}"
        cfg_copy = export_config.model_copy(deep=True)
        cfg_copy.filename = target_name
        out_dir = Path(cfg_copy.output_dir) if cfg_copy.output_dir else get_settings().exports_dir
        preview_target = out_dir / target_name

        job = RenderQueueJob(
            job_id=uuid.uuid4().hex[:10],
            project_name=project.project_name,
            project_snapshot=snap,
            project_file_path=str(project_file_path) if project_file_path else None,
            export_config=cfg_copy,
            approved=bool(approved or project.approval_status == "APPROVED"),
            status="Paused" if self._paused else "Queued",
            stage="Paused" if self._paused else "Queued",
            output_path=str(preview_target),
        )
        self.jobs.append(job)
        self._persist_state()
        self.queue_changed.emit()
        if auto_start and not self._paused:
            self.start()
        return job

    def start(self) -> None:
        self._paused = False
        for j in self.jobs:
            if j.status == "Paused":
                j.status = "Queued"
                j.stage = "Queued"
        self._persist_state()
        self.queue_changed.emit()
        self._dispatch_next()

    def pause(self) -> None:
        """
        Safely pause pending queue dispatch. If a job is actively encoding on GPU/CPU,
        queue pauses cleanly after the current job finishes to avoid NVENC handle corruption.
        """
        self._paused = True
        for j in self.jobs:
            if j.status == "Queued":
                j.status = "Paused"
                j.stage = "Paused in queue"
        self._persist_state()
        self.queue_changed.emit()

    def cancel_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if job is None:
            return False
        if self._active_thread and self._active_thread.job.job_id == job_id and self._active_thread.isRunning():
            job.stage = "Canceling safely..."
            self._active_thread.request_cancel()
            self.job_updated.emit(job_id)
            return True
        if job.status in ("Queued", "Paused", "Interrupted"):
            job.status = "Canceled"
            job.stage = "Canceled by user"
            self._persist_state()
            self.job_updated.emit(job_id)
            self.queue_changed.emit()
            return True
        return False

    def retry_job(self, job_id: str, auto_start: bool = True) -> bool:
        job = self.get_job(job_id)
        if job is None or job.status not in ("Failed", "Canceled", "Interrupted"):
            return False
        job.status = "Queued" if not self._paused else "Paused"
        job.progress_pct = 0.0
        job.elapsed_sec = 0.0
        job.eta_sec = None
        job.error_message = None
        job.stage = "Queued for retry"
        self._persist_state()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        if auto_start and not self._paused:
            self.start()
        return True

    def remove_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if job is None or job.status == "Rendering":
            return False
        self.jobs = [j for j in self.jobs if j.job_id != job_id]
        self._persist_state()
        self.queue_changed.emit()
        return True

    def restore_interrupted_jobs(self) -> int:
        raw_jobs = load_interrupted_queue_jobs(self.recovery_dir)
        restored = 0
        existing_ids = {j.job_id for j in self.jobs}
        for item in raw_jobs:
            try:
                job = RenderQueueJob.from_persist_dict(item)
                if job.job_id not in existing_ids:
                    self.jobs.append(job)
                    restored += 1
            except Exception:
                continue
        if restored:
            self.queue_changed.emit()
        return restored

    def _dispatch_next(self) -> None:
        if self._shutting_down or self._paused or self.is_rendering():
            return
        next_job = next((j for j in self.jobs if j.status == "Queued"), None)
        if next_job is None:
            return
        next_job.status = "Rendering"
        next_job.progress_pct = 1.0
        next_job.stage = "Starting render..."
        next_job.error_message = None
        self._persist_state()

        worker = ExportJobThread(next_job, parent=self)
        self._active_thread = worker
        worker.job_progress.connect(self._on_worker_progress)
        worker.job_completed.connect(self._on_worker_completed)
        worker.job_failed.connect(self._on_worker_failed)
        worker.job_canceled.connect(self._on_worker_canceled)
        worker.finished.connect(lambda w=worker: self._on_thread_finished(w))
        self.job_updated.emit(next_job.job_id)
        self.queue_changed.emit()
        worker.start()

    @Slot(str, float, str, float, object)
    def _on_worker_progress(self, job_id: str, pct: float, stage: str, elapsed: float, eta: object) -> None:
        job = self.get_job(job_id)
        if job is None or job.status != "Rendering":
            return
        job.progress_pct = pct
        job.stage = stage
        job.elapsed_sec = elapsed
        job.eta_sec = float(eta) if eta is not None else None
        self.job_updated.emit(job_id)

    @Slot(str, object)
    def _on_worker_completed(self, job_id: str, audit: ExportAuditReport) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        job.status = "Completed"
        job.progress_pct = 100.0
        job.stage = f"Verified ({audit.resolution_str}, sync {audit.av_sync_diff_sec:.3f}s)"
        job.eta_sec = 0.0
        job.output_path = str(audit.file_path)
        job.audit_report = audit
        self._persist_state()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        self.job_finished.emit(job_id, audit)

    @Slot(str, str)
    def _on_worker_failed(self, job_id: str, error: str) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        job.status = "Failed"
        job.stage = "Failed"
        job.error_message = error
        job.eta_sec = None
        self._persist_state()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()
        self.job_failed.emit(job_id, error)

    @Slot(str)
    def _on_worker_canceled(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        job.status = "Interrupted" if self._shutting_down else "Canceled"
        job.stage = "Interrupted on close (retryable)" if self._shutting_down else "Canceled safely"
        job.eta_sec = None
        self._persist_state()
        self.job_updated.emit(job_id)
        self.queue_changed.emit()

    def _on_thread_finished(self, worker: ExportJobThread) -> None:
        if self._active_thread is worker:
            self._active_thread = None
        worker.deleteLater()
        if not self._shutting_down and not self._paused:
            QTimer.singleShot(50, self._dispatch_next)

    def _persist_state(self) -> None:
        try:
            save_queue_state([j.to_persist_dict() for j in self.jobs], recovery_dir=self.recovery_dir)
        except Exception:
            pass

    def shutdown(self, wait_ms: int = 8000) -> None:
        """Persist active/queued jobs cleanly and stop worker thread safely before exit."""
        self._shutting_down = True
        for j in self.jobs:
            if j.status in ("Rendering", "Queued", "Paused"):
                j.status = "Interrupted"
        self._persist_state()
        if self._active_thread and self._active_thread.isRunning():
            self._active_thread.request_cancel()
            self._active_thread.wait(wait_ms)


class PackageProjectThread(QThread):
    """Packages project JSON and media files into a portable directory/ZIP in background."""

    completed = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        project: CreativeProject,
        destination_dir: Path,
        create_zip: bool = True,
        overwrite: bool = False,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.project = project
        self.destination_dir = Path(destination_dir)
        self.create_zip = create_zip
        self.overwrite = overwrite

    def run(self) -> None:
        try:
            res = package_project(
                self.project,
                destination_dir=self.destination_dir,
                create_zip=self.create_zip,
                overwrite=self.overwrite,
            )
            self.completed.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))
