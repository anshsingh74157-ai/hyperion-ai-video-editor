"""
Phase 13F — Background Render Queue Panel.
Tracks queued, rendering, paused, failed, canceled, interrupted & verified completed exports
with live progress, stage telemetry, ETA, play-export, open-folder, and QC report inspection.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config.settings import get_settings
from ui.components import LatticeLoader, StatefulButton
from ui.theme import CONTROL_H, PALETTE, SPACING
from ui.workers.export_workers import RenderQueueJob, RenderQueueManager


def _fmt_duration(sec: Optional[float]) -> str:
    if sec is None or sec < 0:
        return "--:--"
    total = int(round(sec))
    mins, rem = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


class RenderQueuePanel(QWidget):
    """Interactive background export queue dock widget."""

    play_export_requested = Signal(str)     # output file path

    def __init__(self, queue_manager: RenderQueueManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.queue_manager = queue_manager
        self._row_by_job_id: dict[str, int] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # Top toolbar
        top = QHBoxLayout()
        self.start_btn = StatefulButton("Start Queue", role="primaryButton")
        self.pause_btn = QPushButton("Pause Queue")
        self.cancel_btn = QPushButton("Cancel Job")
        self.cancel_btn.setObjectName("dangerButton")
        self.retry_btn = QPushButton("Retry")
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("dangerButton")
        self.play_btn = QPushButton("Play Export")
        self.play_btn.setObjectName("cyprusButton")
        self.open_folder_btn = QPushButton("Open Folder")
        self.report_btn = QPushButton("QC Report")

        top.setSpacing(SPACING["xs"])
        for b in (
            self.start_btn,
            self.pause_btn,
            self.cancel_btn,
            self.retry_btn,
            self.remove_btn,
            self.play_btn,
            self.open_folder_btn,
            self.report_btn,
        ):
            b.setFixedHeight(CONTROL_H["sm"])
            top.addWidget(b)
        top.addStretch(1)

        nv_ready = get_settings().is_nvenc_available()
        self.hw_badge = QLabel(
            f"GPU: {'RTX NVENC (1 concurrent)' if nv_ready else 'CPU Fallback (1 concurrent)'}"
        )
        self.hw_badge.setObjectName("badgeSuccess" if nv_ready else "badgeWarning")
        top.addWidget(self.hw_badge)
        root.addLayout(top)

        # Active progress bar banner (paired with lightweight LatticeLoader)
        prog_row = QHBoxLayout()
        self.queue_loader = LatticeLoader(pattern="sweep", grid=4, cell_size=3, gap=1, hide_when_idle=True, show_timer=True)
        prog_row.addWidget(self.queue_loader)
        self.active_stage_lbl = QLabel("Render Queue Idle")
        self.active_progress_bar = QProgressBar()
        self.active_progress_bar.setRange(0, 100)
        self.active_progress_bar.setValue(0)
        self.active_progress_bar.setFixedHeight(16)
        prog_row.addWidget(self.active_stage_lbl, 1)
        prog_row.addWidget(self.active_progress_bar, 1)
        root.addLayout(prog_row)

        # Jobs Table
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Project", "Format", "Status", "Progress", "Stage", "Elapsed / ETA", "Output"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        # Wire UI controls
        self.start_btn.clicked.connect(self.queue_manager.start)
        self.pause_btn.clicked.connect(self.queue_manager.pause)
        self.cancel_btn.clicked.connect(self._cancel_selected)
        self.retry_btn.clicked.connect(self._retry_selected)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.play_btn.clicked.connect(self._play_selected)
        self.open_folder_btn.clicked.connect(self._open_selected_folder)
        self.report_btn.clicked.connect(self._show_selected_report)
        self.table.itemSelectionChanged.connect(self._update_button_states)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._play_selected())

        self.queue_manager.queue_changed.connect(self.refresh_table)
        self.queue_manager.job_updated.connect(self._on_job_updated)

        self.refresh_table()

    def _selected_job(self) -> Optional[RenderQueueJob]:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        jid = item.data(Qt.ItemDataRole.UserRole)
        return self.queue_manager.get_job(str(jid)) if jid else None

    def refresh_table(self) -> None:
        selected = self._selected_job()
        sel_id = selected.job_id if selected else None

        self.table.setRowCount(len(self.queue_manager.jobs))
        self._row_by_job_id.clear()

        for row_idx, job in enumerate(self.queue_manager.jobs):
            self._row_by_job_id[job.job_id] = row_idx
            self._populate_row(row_idx, job)
            if sel_id and job.job_id == sel_id:
                self.table.selectRow(row_idx)

        self._refresh_banner()
        self._update_button_states()

    def _on_job_updated(self, job_id: str) -> None:
        row_idx = self._row_by_job_id.get(job_id)
        job = self.queue_manager.get_job(job_id)
        if row_idx is None or job is None or row_idx >= self.table.rowCount():
            self.refresh_table()
            return
        self._populate_row(row_idx, job)
        self._refresh_banner()
        self._update_button_states()

    def _populate_row(self, row_idx: int, job: RenderQueueJob) -> None:
        w, h = job.export_config.resolve_dimensions()
        fmt = f"{w}x{h} {job.export_config.video_codec.upper()}/{job.export_config.audio_codec.upper()}"
        out_name = Path(job.output_path).name if job.output_path else "-"
        time_txt = f"{_fmt_duration(job.elapsed_sec)} / ETA {_fmt_duration(job.eta_sec)}"

        cols = [
            job.project_name,
            fmt,
            job.status,
            f"{job.progress_pct:.0f}%",
            job.stage,
            time_txt,
            out_name,
        ]
        status_colors = {
            "Completed": QColor(PALETTE["success_text"]),
            "Rendering": QColor(PALETTE["accent_text"]),
            "Failed": QColor(PALETTE["danger_text"]),
            "Canceled": QColor(PALETTE["danger"]),
            "Paused": QColor(PALETTE["warning_text"]),
            "Interrupted": QColor(PALETTE["warning_text"]),
            "Queued": QColor(PALETTE["text_secondary"]),
        }
        for col_idx, val in enumerate(cols):
            it = self.table.item(row_idx, col_idx)
            if it is None:
                it = QTableWidgetItem(val)
                self.table.setItem(row_idx, col_idx, it)
            else:
                it.setText(val)
            if col_idx == 0:
                it.setData(Qt.ItemDataRole.UserRole, job.job_id)
            elif col_idx == 2:
                it.setForeground(status_colors.get(job.status, QColor(PALETTE["text_primary"])))
            if job.error_message and col_idx in (2, 4):
                it.setToolTip(job.error_message)

    def _refresh_banner(self) -> None:
        active = next((j for j in self.queue_manager.jobs if j.status == "Rendering"), None)
        if active:
            self.queue_loader.start("Rendering")
            if not self.start_btn.is_loading():
                self.start_btn.set_loading("Rendering")
            self.active_stage_lbl.setText(
                f"Rendering {Path(active.output_path or active.project_name).name}: "
                f"{active.stage} (ETA {_fmt_duration(active.eta_sec)})"
            )
            self.active_progress_bar.setValue(int(round(active.progress_pct)))
        elif self.queue_manager.is_paused():
            self.queue_loader.reset()
            if self.start_btn.is_loading():
                self.start_btn.reset_state()
            self.active_stage_lbl.setText("Render Queue Paused")
        else:
            queued = sum(1 for j in self.queue_manager.jobs if j.status == "Queued")
            done = sum(1 for j in self.queue_manager.jobs if j.status == "Completed")
            failed = sum(1 for j in self.queue_manager.jobs if j.status == "Failed")
            if failed > 0 and queued == 0:
                self.queue_loader.fail("Errors")
                self.start_btn.set_error("Errors", auto_reset_ms=2500)
            elif done > 0 and queued == 0:
                self.queue_loader.finish("Complete")
                self.start_btn.set_success("Complete")
            else:
                self.queue_loader.reset()
                if self.start_btn.is_loading():
                    self.start_btn.reset_state()
            self.active_stage_lbl.setText(f"Queue Ready — {queued} queued, {done} completed")
            self.active_progress_bar.setValue(100 if (done > 0 and queued == 0) else 0)

    def _update_button_states(self) -> None:
        job = self._selected_job()
        has_job = job is not None
        self.cancel_btn.setEnabled(has_job and job.status in ("Rendering", "Queued", "Paused", "Interrupted"))
        self.retry_btn.setEnabled(has_job and job.status in ("Failed", "Canceled", "Interrupted"))
        self.remove_btn.setEnabled(has_job and job.status != "Rendering")
        completed_exists = bool(job and job.output_path and Path(job.output_path).exists() and job.status == "Completed")
        self.play_btn.setEnabled(completed_exists)
        self.open_folder_btn.setEnabled(bool(job and job.output_path))
        self.report_btn.setEnabled(bool(job and job.audit_report is not None))

    def _cancel_selected(self) -> None:
        job = self._selected_job()
        if job:
            self.queue_manager.cancel_job(job.job_id)

    def _retry_selected(self) -> None:
        job = self._selected_job()
        if job:
            self.queue_manager.retry_job(job.job_id, auto_start=True)

    def _remove_selected(self) -> None:
        job = self._selected_job()
        if job:
            self.queue_manager.remove_job(job.job_id)

    def _play_selected(self) -> None:
        job = self._selected_job()
        if job and job.output_path and Path(job.output_path).exists():
            self.play_export_requested.emit(job.output_path)

    def _open_selected_folder(self) -> None:
        job = self._selected_job()
        if not job or not job.output_path:
            return
        target = Path(job.output_path).resolve()
        if os.name == "nt":
            if target.exists():
                subprocess.Popen(["explorer", "/select,", str(target)])
            elif target.parent.exists():
                os.startfile(str(target.parent))  # type: ignore[attr-defined]

    def _show_selected_report(self) -> None:
        job = self._selected_job()
        if not job or job.audit_report is None:
            return
        rep = job.audit_report
        msg = (
            f"Export File: {rep.file_path}\n"
            f"Passed QC Audit: {'YES' if rep.passed_audit else 'NO'}\n"
            f"Resolution: {rep.resolution_str} | FPS: {rep.fps:.2f}\n"
            f"Duration: {rep.duration_seconds:.2f}s | A/V Sync Drift: {rep.av_sync_diff_sec:.3f}s\n"
            f"Codecs: Video={rep.video_codec or '-'} | Audio={rep.audio_codec or '-'}\n"
            f"Loudness: {rep.integrated_lufs} LUFS | True Peak: {rep.true_peak_db} dBTP | Clipping: {rep.clipping_detected}\n"
            f"Black Frame Segments: {rep.black_frame_segments} | Missing Assets: {len(rep.missing_assets)}\n"
            f"File Size: {rep.file_size_bytes / (1024 * 1024):.2f} MB\n"
        )
        if rep.audit_errors:
            msg += "\nAudit Issues:\n- " + "\n- ".join(rep.audit_errors)
        QMessageBox.information(self, f"Export Quality Control Report — {job.project_name}", msg)
