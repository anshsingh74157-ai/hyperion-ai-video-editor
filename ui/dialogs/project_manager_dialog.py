"""
Phase 13F — Unified Project Manager, Missing Media Relinker, Recovery & Portable Packaging Dialog.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.export_manager import estimate_package_size_bytes
from core.project_manager import discover_projects, duplicate_project_file
from ui.app_state import StudioController
from ui.workers.export_workers import PackageProjectThread


class ProjectManagerDialog(QDialog):
    """Manage recent/saved projects, missing media relinking, recovery snapshots, and packaging."""

    def __init__(
        self,
        controller: StudioController,
        initial_tab: int = 0,
        parent=None,
    ):
        super().__init__(parent)
        self.controller = controller
        self._pkg_thread: Optional[PackageProjectThread] = None

        self.setWindowTitle("HYPERION — Project Manager, Relinking & Recovery")
        self.resize(780, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        hdr = QLabel("Project Manager, Relinking & Recovery")
        hdr.setObjectName("dialogTitle")
        sub = QLabel("Manage saved timelines, repair missing media links, restore snapshots & package portable copies.")
        sub.setObjectName("mutedText")
        root.addWidget(hdr)
        root.addWidget(sub)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_projects_tab(), "Projects")
        self.tabs.addTab(self._build_relink_tab(), "Missing Media & Relink")
        self.tabs.addTab(self._build_recovery_tab(), "Autosave & Recovery")
        self.tabs.addTab(self._build_package_tab(), "Package Project")

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("ghostButton")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

        self.tabs.setCurrentIndex(max(0, min(initial_tab, self.tabs.count() - 1)))
        self.refresh_all()

    # ---- Tab 0: Projects ----
    def _build_projects_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search projects by name or path...")
        self.search_edit.textChanged.connect(self.refresh_projects_table)
        top.addWidget(self.search_edit, 1)
        browse_btn = QPushButton("Open File...")
        browse_btn.clicked.connect(self._browse_open_project)
        top.addWidget(browse_btn)
        lay.addLayout(top)

        self.projects_table = QTableWidget(0, 5)
        self.projects_table.setHorizontalHeaderLabels(["Project Name", "Aspect", "Quality", "Clips", "Path"])
        self.projects_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.projects_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.projects_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.projects_table.verticalHeader().setVisible(False)
        hdr = self.projects_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.projects_table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected_project())
        lay.addWidget(self.projects_table, 1)

        btns = QHBoxLayout()
        open_btn = QPushButton("Open Selected")
        open_btn.setObjectName("primaryButton")
        dup_btn = QPushButton("Duplicate")
        ren_btn = QPushButton("Rename Active...")
        rem_btn = QPushButton("Remove from Recents")
        open_btn.clicked.connect(self._open_selected_project)
        dup_btn.clicked.connect(self._duplicate_selected_project)
        ren_btn.clicked.connect(self._rename_active_project)
        rem_btn.clicked.connect(self._remove_selected_recent)
        for b in (open_btn, dup_btn, ren_btn, rem_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)
        return w

    def refresh_projects_table(self) -> None:
        rows = discover_projects(
            recent_paths=self.controller.preferences.recent_projects,
            query=self.search_edit.text(),
        )
        self.projects_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [
                r["project_name"] + ("" if r["exists"] else " [Missing File]"),
                r["aspect_ratio"],
                r["quality"],
                str(r["clip_count"]),
                r["path"],
            ]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, r)
                self.projects_table.setItem(i, c, it)

    def _selected_project_row(self) -> Optional[dict]:
        row = self.projects_table.currentRow()
        if row < 0:
            return None
        it = self.projects_table.item(row, 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _browse_open_project(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Open CreativeProject Timeline",
            str(self.controller.engine_settings.projects_dir),
            "Project Timelines (*.json)",
        )
        if chosen:
            self.controller.open_project(Path(chosen))
            self.refresh_all()

    def _open_selected_project(self) -> None:
        row = self._selected_project_row()
        if not row:
            return
        p = Path(row["path"])
        if not p.exists():
            QMessageBox.warning(self, "Project Not Found", f"File no longer exists on disk:\n{p}")
            return
        self.controller.open_project(p)
        self.refresh_all()

    def _duplicate_selected_project(self) -> None:
        row = self._selected_project_row()
        if not row:
            return
        p = Path(row["path"])
        if not p.exists():
            return
        new_name, ok = QInputDialog.getText(
            self, "Duplicate Project", "New project copy name:", text=f"{row['project_name']}_copy"
        )
        if ok and new_name.strip():
            _, written = duplicate_project_file(p, new_name=new_name.strip())
            self.controller.push_recent_project(written)
            self.refresh_projects_table()

    def _rename_active_project(self) -> None:
        if self.controller.active_project is None:
            QMessageBox.information(self, "No Active Project", "Open or create a project first.")
            return
        new_name, ok = QInputDialog.getText(
            self, "Rename Active Project", "New project name:", text=self.controller.active_project.project_name
        )
        if ok and new_name.strip():
            self.controller.rename_active_project(new_name.strip())
            self.refresh_projects_table()

    def _remove_selected_recent(self) -> None:
        row = self._selected_project_row()
        if not row:
            return
        self.controller.remove_recent_project(row["path"])
        self.refresh_projects_table()

    # ---- Tab 1: Missing Media & Relinking ----
    def _build_relink_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        self.relink_status_lbl = QLabel()
        lay.addWidget(self.relink_status_lbl)

        self.missing_table = QTableWidget(0, 3)
        self.missing_table.setHorizontalHeaderLabels(["Type", "ID", "Missing Path"])
        self.missing_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.missing_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.missing_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.missing_table.verticalHeader().setVisible(False)
        hdr = self.missing_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.missing_table, 1)

        btns = QHBoxLayout()
        relink_one = QPushButton("Relink Selected File...")
        relink_one.setObjectName("primaryButton")
        relink_dir = QPushButton("Auto-Match From Folder...")
        relink_one.clicked.connect(self._relink_selected_file)
        relink_dir.clicked.connect(self._relink_from_folder)
        btns.addWidget(relink_one)
        btns.addWidget(relink_dir)
        btns.addStretch(1)
        lay.addLayout(btns)
        return w

    def refresh_missing_table(self) -> None:
        missing = self.controller.get_missing_media()
        self.missing_table.setRowCount(len(missing))
        if missing:
            self.relink_status_lbl.setText(f"WARNING: {len(missing)} offline/missing media reference(s) detected.")
            self.relink_status_lbl.setObjectName("badgeWarning")
        else:
            self.relink_status_lbl.setText("All referenced project media assets are online.")
            self.relink_status_lbl.setObjectName("badgeSuccess")
        self.relink_status_lbl.style().unpolish(self.relink_status_lbl)
        self.relink_status_lbl.style().polish(self.relink_status_lbl)

        for i, m in enumerate(missing):
            for c, val in enumerate((m["kind"], m["id"], m["path"])):
                it = QTableWidgetItem(val)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, m)
                self.missing_table.setItem(i, c, it)

    def _relink_selected_file(self) -> None:
        row = self.missing_table.currentRow()
        if row < 0:
            return
        it = self.missing_table.item(row, 0)
        info = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not info:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            f"Locate replacement for {Path(info['path']).name}",
            str(self.controller.engine_settings.input_dir),
            "All Files (*.*)",
        )
        if chosen:
            self.controller.relink_missing_media({info["path"]: Path(chosen)})
            self.refresh_missing_table()

    def _relink_from_folder(self) -> None:
        missing = self.controller.get_missing_media()
        if not missing:
            return
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing Moved Assets")
        if not folder:
            return
        root_dir = Path(folder)
        by_name = {p.name.lower(): p for p in root_dir.rglob("*") if p.is_file()}
        mapping = {}
        for m in missing:
            fname = Path(m["path"]).name.lower()
            if fname in by_name:
                mapping[m["path"]] = by_name[fname]
        if mapping:
            count = self.controller.relink_missing_media(mapping)
            QMessageBox.information(self, "Relink Complete", f"Matched and relinked {count} reference(s).")
            self.refresh_missing_table()
        else:
            QMessageBox.information(self, "No Matches", "No matching filenames were found in that folder.")

    # ---- Tab 2: Autosave & Recovery ----
    def _build_recovery_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        self.recovery_table = QTableWidget(0, 5)
        self.recovery_table.setHorizontalHeaderLabels(["Project", "Type", "Clips", "Saved At", "Snapshot File"])
        self.recovery_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.recovery_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.recovery_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.recovery_table.verticalHeader().setVisible(False)
        hdr = self.recovery_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.recovery_table, 1)

        btns = QHBoxLayout()
        snap_btn = QPushButton("Create Recovery Snapshot Now")
        restore_btn = QPushButton("Restore Selected Version")
        restore_btn.setObjectName("primaryButton")
        snap_btn.clicked.connect(self._create_snapshot_now)
        restore_btn.clicked.connect(self._restore_selected_snapshot)
        btns.addWidget(snap_btn)
        btns.addWidget(restore_btn)
        btns.addStretch(1)
        lay.addLayout(btns)
        return w

    def refresh_recovery_table(self) -> None:
        snaps = self.controller.list_recovery_snapshots()
        self.recovery_table.setRowCount(len(snaps))
        for i, s in enumerate(snaps):
            vals = [s["project_name"], s["kind"], str(s["clip_count"]), s["saved_at"], s["file_name"]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, s)
                self.recovery_table.setItem(i, c, it)

    def _create_snapshot_now(self) -> None:
        if self.controller.active_project is None:
            QMessageBox.information(self, "No Active Project", "Open or create a project first.")
            return
        self.controller.create_autosave_snapshot()
        self.refresh_recovery_table()

    def _restore_selected_snapshot(self) -> None:
        row = self.recovery_table.currentRow()
        if row < 0:
            return
        it = self.recovery_table.item(row, 0)
        snap = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not snap:
            return
        self.controller.restore_snapshot(snap["snapshot_path"])
        QMessageBox.information(
            self,
            "Version Restored",
            f"Restored '{snap['project_name']}' ({snap['saved_at']}). Save the project when ready.",
        )
        self.refresh_all()

    # ---- Tab 3: Portable Packaging ----
    def _build_package_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        self.pkg_summary_lbl = QLabel()
        self.pkg_summary_lbl.setWordWrap(True)
        lay.addWidget(self.pkg_summary_lbl)

        dest_row = QHBoxLayout()
        self.pkg_dest_edit = QLineEdit(str(self.controller.engine_settings.output_dir / "packages"))
        browse_pkg = QPushButton("Browse...")
        browse_pkg.clicked.connect(self._browse_pkg_dest)
        dest_row.addWidget(QLabel("Destination:"))
        dest_row.addWidget(self.pkg_dest_edit, 1)
        dest_row.addWidget(browse_pkg)
        lay.addLayout(dest_row)

        self.pkg_zip_checkbox = QCheckBox("Also create portable .zip archive")
        self.pkg_zip_checkbox.setChecked(True)
        lay.addWidget(self.pkg_zip_checkbox)

        self.pkg_btn = QPushButton("Collect Media & Package Project")
        self.pkg_btn.setObjectName("primaryButton")
        self.pkg_btn.clicked.connect(self._run_package)
        lay.addWidget(self.pkg_btn)

        self.pkg_result_lbl = QLabel("")
        self.pkg_result_lbl.setWordWrap(True)
        lay.addWidget(self.pkg_result_lbl)
        lay.addStretch(1)
        return w

    def refresh_package_tab(self) -> None:
        proj = self.controller.active_project
        if proj is None:
            self.pkg_summary_lbl.setText("Open a project to inspect referenced media for packaging.")
            self.pkg_btn.setEnabled(False)
            return
        total_bytes, files = estimate_package_size_bytes(proj)
        mb = total_bytes / (1024 * 1024)
        self.pkg_summary_lbl.setText(
            f"Project '{proj.project_name}' references {len(files)} existing media/LUT/subtitle file(s) "
            f"(total size ~{mb:.2f} MB). Source files remain read-only and untouched."
        )
        self.pkg_btn.setEnabled(True)

    def _browse_pkg_dest(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Package Output Folder", self.pkg_dest_edit.text())
        if chosen:
            self.pkg_dest_edit.setText(chosen)

    def _run_package(self) -> None:
        proj = self.controller.active_project
        if proj is None:
            return
        total_bytes, files = estimate_package_size_bytes(proj)
        mb = total_bytes / (1024 * 1024)
        ans = QMessageBox.question(
            self,
            "Confirm Project Asset Copy",
            f"Copy {len(files)} referenced file(s) (~{mb:.2f} MB) into portable package at:\n"
            f"{self.pkg_dest_edit.text().strip()}?\n\nOriginals remain untouched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self.pkg_btn.setEnabled(False)
        self.pkg_result_lbl.setText("Packaging project in background...")
        self._pkg_thread = PackageProjectThread(
            proj.model_copy(deep=True),
            destination_dir=Path(self.pkg_dest_edit.text().strip()),
            create_zip=self.pkg_zip_checkbox.isChecked(),
            parent=self,
        )
        self._pkg_thread.completed.connect(self._on_package_done)
        self._pkg_thread.failed.connect(self._on_package_failed)
        self._pkg_thread.start()

    def _on_package_done(self, info: dict) -> None:
        self.pkg_btn.setEnabled(True)
        txt = f"Packaged to: {info['package_dir']} ({len(info['assets_copied'])} asset(s) collected)."
        if info.get("zip_path"):
            txt += f"\nZIP Archive: {info['zip_path']}"
        self.pkg_result_lbl.setText(txt)

    def _on_package_failed(self, err: str) -> None:
        self.pkg_btn.setEnabled(True)
        self.pkg_result_lbl.setText(f"Packaging failed: {err}")

    def refresh_all(self) -> None:
        self.refresh_projects_table()
        self.refresh_missing_table()
        self.refresh_recovery_table()
        self.refresh_package_tab()
