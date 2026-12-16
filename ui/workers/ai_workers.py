"""
Asynchronous Phase 13E Gemini AI Planning & Isolated Proposal Preview Workers.
Runs Gemini API calls / offline planning + FFmpeg isolated previews off the Qt GUI thread.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Optional
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot

from config.settings import get_settings
from core.ai_assistant import AIEditProposal, apply_actions_to_project, plan_ai_edits, revise_ai_proposal
from core.creative_engine import render_creative_project
from core.creative_timeline import CreativeProject


class _AIPlanSignals(QObject):
    status = Signal(str, str)      # request_id, human status stage
    ready = Signal(str, object)    # request_id, AIEditProposal
    failed = Signal(str, str)      # request_id, error_msg
    canceled = Signal(str)         # request_id
    job_done = Signal(str)


class AIPlanWorker(QRunnable):
    """Runs natural-language editing planning (`plan_ai_edits` / `revise_ai_proposal`) in QThreadPool."""

    def __init__(
        self,
        request_id: str,
        instruction: str,
        project_snapshot: CreativeProject,
        *,
        selected_keys: list[tuple[str, int]],
        playhead_sec: float,
        category_hint: str = "auto",
        allow_api: Optional[bool] = None,
        previous_proposal: Optional[AIEditProposal] = None,
        include_frame_context: bool = False,
        model_override: Optional[str] = None,
        thinking_level: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        client_factory=None,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.request_id = request_id
        self.instruction = instruction
        self.project_snapshot = project_snapshot
        self.selected_keys = list(selected_keys)
        self.playhead_sec = float(playhead_sec)
        self.category_hint = category_hint
        self.allow_api = allow_api
        self.previous_proposal = previous_proposal
        self.include_frame_context = include_frame_context
        self.model_override = model_override
        self.thinking_level = thinking_level
        self.attachments = list(attachments or [])
        self.client_factory = client_factory
        self._canceled = threading.Event()
        self.signals = _AIPlanSignals()

    def cancel(self) -> None:
        self._canceled.set()

    def run(self) -> None:
        try:
            if self._canceled.is_set():
                self.signals.canceled.emit(self.request_id)
                return

            self.signals.status.emit(self.request_id, "Analyzing project context...")
            self.signals.status.emit(self.request_id, "Generating suggestions...")

            if self.previous_proposal is not None:
                prop = revise_ai_proposal(
                    self.instruction,
                    self.previous_proposal,
                    self.project_snapshot,
                    selected_keys=self.selected_keys,
                    playhead_sec=self.playhead_sec,
                    allow_api=self.allow_api,
                    include_frame_context=self.include_frame_context,
                    model_override=self.model_override,
                    thinking_level=self.thinking_level,
                    attachments=self.attachments,
                    cancel_event=self._canceled,
                    client_factory=self.client_factory,
                )
            else:
                prop = plan_ai_edits(
                    self.instruction,
                    self.project_snapshot,
                    selected_keys=self.selected_keys,
                    playhead_sec=self.playhead_sec,
                    category_hint=self.category_hint,
                    allow_api=self.allow_api,
                    include_frame_context=self.include_frame_context,
                    model_override=self.model_override,
                    thinking_level=self.thinking_level,
                    attachments=self.attachments,
                    cancel_event=self._canceled,
                    client_factory=self.client_factory,
                )

            if self._canceled.is_set():
                self.signals.canceled.emit(self.request_id)
                return
            self.signals.ready.emit(self.request_id, prop)
        except Exception as exc:
            self.signals.failed.emit(self.request_id, str(exc))
        finally:
            self.signals.job_done.emit(self.request_id)


class _ProposalPreviewSignals(QObject):
    ready = Signal(str, str)   # request_id, preview_video_path
    failed = Signal(str, str)  # request_id, error_msg
    job_done = Signal(str)


class AIProposalPreviewWorker(QRunnable):
    """Renders an isolated low-res preview video of pending AI actions without modifying the project."""

    def __init__(
        self,
        request_id: str,
        isolated_preview_project: CreativeProject,
        actions_hash: str,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.request_id = request_id
        self.isolated_preview_project = isolated_preview_project
        self.actions_hash = actions_hash
        self._canceled = threading.Event()
        self.signals = _ProposalPreviewSignals()

    def cancel(self) -> None:
        self._canceled.set()

    def run(self) -> None:
        settings = get_settings()
        try:
            if self._canceled.is_set():
                return
            seq_dir = settings.previews_dir / "sequences"
            seq_dir.mkdir(parents=True, exist_ok=True)
            out_path = seq_dir / f"ai_prop_{self.actions_hash}_preview.mp4"
            if out_path.exists() and out_path.stat().st_size > 2048:
                self.signals.ready.emit(self.request_id, str(out_path))
                return
            rendered = render_creative_project(
                self.isolated_preview_project,
                aspect_ratio=self.isolated_preview_project.aspect_ratio,
                quality="preview",
                output_path=out_path,
                overwrite=True,
            )
            if self._canceled.is_set():
                return
            self.signals.ready.emit(self.request_id, str(rendered))
        except Exception as exc:
            self.signals.failed.emit(self.request_id, str(exc))
        finally:
            self.signals.job_done.emit(self.request_id)


class AIWorkerPool(QObject):
    """Manages async AI planning & proposal preview rendering cleanly with cancellation."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self._lock = threading.Lock()
        self._active: dict[str, QRunnable] = {}

    @Slot(str)
    def _on_done(self, req_id: str) -> None:
        with self._lock:
            self._active.pop(req_id, None)

    def submit_plan(self, worker: AIPlanWorker) -> None:
        worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        with self._lock:
            self._active[worker.request_id] = worker
        self.pool.start(worker)

    def submit_proposal_preview(
        self,
        request_id: str,
        preview_project_copy: CreativeProject,
        proposal: AIEditProposal,
    ) -> Optional[AIProposalPreviewWorker]:
        proj_copy = preview_project_copy.model_copy(deep=True)
        changed, _notes = apply_actions_to_project(
            proj_copy, proposal.actions, execute_heavy_subtitles_or_silence=False
        )
        if not changed and not proj_copy.clips:
            return None
        key_raw = json.dumps(
            {
                "actions": [a.model_dump(mode="json") for a in proposal.actions],
                "ar": proj_copy.aspect_ratio,
                "clips": [c.model_dump(mode="json") for c in proj_copy.clips],
            },
            sort_keys=True,
        )
        h = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:16]
        worker = AIProposalPreviewWorker(request_id, proj_copy, h)
        worker.signals.job_done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        with self._lock:
            self._active[request_id] = worker
        self.pool.start(worker)
        return worker

    def cancel_all(self) -> None:
        with self._lock:
            items = list(self._active.values())
        for w in items:
            if hasattr(w, "cancel"):
                w.cancel()

    def wait_for_done(self, timeout_ms: int = 5000) -> None:
        self.pool.waitForDone(timeout_ms)
