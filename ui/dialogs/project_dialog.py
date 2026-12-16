"""Project creation & CreativeProject property dialogs (Phase 13A)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

from config.settings import get_settings
from ui.components import GlideSelect, JellyRadio
from ui.theme import CONTROL_H


class _BaseProjectFormDialog(QDialog):
    """Shared form layout for New Project and Project Properties dialogs."""

    def __init__(
        self,
        *,
        title: str,
        initial_name: str = "studio_project",
        aspect_ratio: str = "16:9",
        quality: str = "1080p",
        fps: float = 30.0,
        target_lufs: float = -14.0,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        self.settings = get_settings()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel(title)
        hdr.setObjectName("dialogTitle")
        root.addWidget(hdr)

        subtitle = QLabel("Configures a non-destructive CreativeProject timeline JSON.")
        subtitle.setObjectName("mutedText")
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit(initial_name)
        self.name_edit.setPlaceholderText("e.g. food_commercial_v1")
        form.addRow("Project Name:", self.name_edit)

        self.aspect_combo = QComboBox()
        self.aspect_combo.addItem("16:9 — Landscape Widescreen", "16:9")
        self.aspect_combo.addItem("9:16 — Vertical Shorts / Reels", "9:16")
        idx = self.aspect_combo.findData(aspect_ratio)
        if idx >= 0:
            self.aspect_combo.setCurrentIndex(idx)
        self.aspect_combo.setVisible(False)
        self.aspect_radio = JellyRadio(
            [
                {"value": "16:9", "label": "16:9 Landscape"},
                {"value": "9:16", "label": "9:16 Vertical"},
            ],
            default_value=str(self.aspect_combo.currentData()),
            size="md",
            gap=5,
            aria_label="Project Aspect Ratio",
        )
        self.aspect_radio.changed.connect(
            lambda v, _i: self.aspect_combo.setCurrentIndex(max(0, self.aspect_combo.findData(v)))
        )
        form.addRow("Aspect Ratio:", self.aspect_radio)

        self.quality_combo = QComboBox()
        self.quality_combo.addItem("Preview (480p Fast Proxy)", "preview")
        self.quality_combo.addItem("1080p Full HD (Recommended)", "1080p")
        self.quality_combo.addItem("4K UHD (Native >=2560px source)", "4k")
        qidx = self.quality_combo.findData(quality)
        if qidx >= 0:
            self.quality_combo.setCurrentIndex(qidx)
        self.quality_select = GlideSelect.from_combo(
            self.quality_combo,
            tags={"preview": "Fast", "1080p": "Recommended", "4k": "Master"},
            size="md",
            menu_width=240,
            aria_label="Target Quality",
        )
        form.addRow("Target Quality:", self.quality_select)

        self.fps_combo = QComboBox()
        for val in (24.0, 25.0, 30.0, 60.0):
            self.fps_combo.addItem(f"{val:.0f} fps", val)
        fidx = self.fps_combo.findData(float(fps))
        if fidx >= 0:
            self.fps_combo.setCurrentIndex(fidx)
        else:
            self.fps_combo.setCurrentIndex(2)
        self.fps_combo.setVisible(False)
        self.fps_radio = JellyRadio(
            [
                {"value": "24.0", "label": "24 fps"},
                {"value": "25.0", "label": "25 fps"},
                {"value": "30.0", "label": "30 fps"},
                {"value": "60.0", "label": "60 fps"},
            ],
            default_value=str(float(self.fps_combo.currentData())),
            size="md",
            gap=5,
            aria_label="Timeline Frame Rate",
        )
        self.fps_radio.changed.connect(
            lambda v, _i: self.fps_combo.setCurrentIndex(max(0, self.fps_combo.findData(float(v))))
        )
        form.addRow("Timeline Frame Rate:", self.fps_radio)

        self.lufs_spin = QDoubleSpinBox()
        self.lufs_spin.setRange(-24.0, -9.0)
        self.lufs_spin.setSingleStep(0.5)
        self.lufs_spin.setDecimals(1)
        self.lufs_spin.setValue(float(target_lufs))
        self.lufs_spin.setSuffix(" LUFS")
        form.addRow("Target Loudness:", self.lufs_spin)

        self.resolution_preview = QLabel()
        self.resolution_preview.setObjectName("badgeInfo")
        form.addRow("Output Canvas:", self.resolution_preview)

        root.addLayout(form)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setObjectName("primaryButton")
        self.buttons.accepted.connect(self._on_accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        self.aspect_combo.currentIndexChanged.connect(self._refresh_resolution_label)
        self.quality_combo.currentIndexChanged.connect(self._refresh_resolution_label)
        self._refresh_resolution_label()

    def _refresh_resolution_label(self) -> None:
        aspect = self.aspect_combo.currentData()
        quality = self.quality_combo.currentData()
        w, h = self.settings.resolve_canvas_dimensions(aspect_ratio=aspect, quality=quality)
        self.resolution_preview.setText(f"{w} x {h} px ({aspect}, {quality})")

    def _on_accept(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Invalid Project Name", "Please enter a non-empty project name.")
            self.name_edit.setFocus()
            return
        self.accept()

    def values(self) -> dict:
        return {
            "project_name": self.name_edit.text().strip(),
            "aspect_ratio": str(self.aspect_combo.currentData()),
            "quality": str(self.quality_combo.currentData()),
            "fps": float(self.fps_combo.currentData()),
            "target_lufs": float(self.lufs_spin.value()),
        }


class NewProjectDialog(_BaseProjectFormDialog):
    """Modal dialog for creating a fresh Phase 11/12/13 CreativeProject timeline."""

    def __init__(
        self,
        *,
        default_aspect_ratio: str = "16:9",
        default_quality: str = "1080p",
        parent=None,
    ):
        super().__init__(
            title="New AI Video Project",
            initial_name="studio_project",
            aspect_ratio=default_aspect_ratio,
            quality=default_quality,
            fps=30.0,
            target_lufs=-14.0,
            parent=parent,
        )


class ProjectPropertiesDialog(_BaseProjectFormDialog):
    """Modal dialog for editing active CreativeProject canvas/audio properties."""

    def __init__(
        self,
        *,
        project_name: str,
        aspect_ratio: str,
        quality: str,
        fps: float,
        target_lufs: float,
        timeline_path: Optional[Path] = None,
        parent=None,
    ):
        super().__init__(
            title="Project Properties",
            initial_name=project_name,
            aspect_ratio=aspect_ratio,
            quality=quality,
            fps=fps,
            target_lufs=target_lufs,
            parent=parent,
        )
        if timeline_path:
            path_lbl = QLabel(f"Timeline JSON: {timeline_path}")
            path_lbl.setObjectName("mutedText")
            path_lbl.setWordWrap(True)
            self.layout().insertWidget(self.layout().count() - 1, path_lbl)
