"""
Professional Tabbed Effects & Editing Inspector Panel (Phase 13D).
Controls Transform, Color Grading + .cube LUTs, Non-Destructive Effect Stack,
Audio Effects, Typography / Subtitles, Linear Keyframes, and Metadata Summary,
wired directly to `TimelineModel` (`QUndoStack`) & debounced background previews.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import get_settings
from core.color_enhancement import COLOR_PRESETS, import_lut, resolve_grade_config
from core.creative_timeline import (
    AudioEffectConfig,
    ClipTransformConfig,
    ColorGradeConfig,
    CreativeProject,
    MediaBinAsset,
    SubtitleStyleConfig,
)
from core.keyframes import EFFECT_CATALOG, evaluate_keyframes
from core.motion_graphics import TYPOGRAPHY_PRESETS
from core.subtitle_styler import STYLE_PRESETS
from ui.components import LatticeLoader, StatefulButton
from ui.theme import CONTROL_H, PALETTE
from ui.timeline.timeline_model import TimelineItemRef, TimelineModel
from ui.workers.timeline_workers import TimelineWorkerPool


def _make_scrollable_tab() -> tuple[QScrollArea, QWidget, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(6, 6, 6, 8)
    lay.setSpacing(6)
    scroll.setWidget(inner)
    return scroll, inner, lay


class _SliderSpinRow(QWidget):
    """Synchronized horizontal QSlider + numerical QDoubleSpinBox committing cleanly."""

    value_committed = Signal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        step: float = 0.05,
        decimals: int = 2,
        suffix: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._scale = int(round(1.0 / max(1e-4, step)))
        self._min = float(minimum)
        self._max = float(maximum)
        self._blocking = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(self._min * self._scale)), int(round(self._max * self._scale)))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(self._min, self._max)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(decimals)
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(68)
        self.spin.setStyleSheet("padding: 2px 4px;")

        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)

        self.slider.valueChanged.connect(self._on_slider_move)
        self.slider.sliderReleased.connect(self._emit_commit)
        self.spin.editingFinished.connect(self._on_spin_finished)

    def value(self) -> float:
        return float(self.spin.value())

    def setValue(self, val: float) -> None:
        self._blocking = True
        try:
            clamped = max(self._min, min(self._max, float(val)))
            self.spin.setValue(clamped)
            self.slider.setValue(int(round(clamped * self._scale)))
        finally:
            self._blocking = False

    def _on_slider_move(self, iv: int) -> None:
        if self._blocking:
            return
        self._blocking = True
        self.spin.setValue(iv / float(self._scale))
        self._blocking = False
        if not self.slider.isSliderDown():
            self._emit_commit()

    def _on_spin_finished(self) -> None:
        if self._blocking:
            return
        self._blocking = True
        self.slider.setValue(int(round(self.spin.value() * self._scale)))
        self._blocking = False
        self._emit_commit()

    def _emit_commit(self) -> None:
        self.value_committed.emit(float(self.spin.value()))


class _ColorSwatchButton(QPushButton):
    """Clickable hex color swatch opening QColorDialog."""

    color_changed = Signal(str)

    def __init__(self, initial_hex: str = "#FFFFFF", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._hex = initial_hex
        self.setFixedHeight(24)
        self.clicked.connect(self._pick_color)
        self._sync_style()

    def color_hex(self) -> str:
        return self._hex

    def set_color_hex(self, hex_str: str) -> None:
        clean = (hex_str or "#FFFFFF").strip()
        if not clean.startswith("#"):
            clean = f"#{clean}"
        self._hex = clean[:7].upper()
        self._sync_style()

    def _sync_style(self) -> None:
        c = QColor(self._hex)
        fg = PALETTE["brand_black"] if c.lightness() > 135 else PALETTE["brand_sand"]
        self.setText(self._hex)
        self.setStyleSheet(
            f"background-color: {self._hex}; color: {fg}; border: 1px solid {PALETTE['border_strong']}; font-family: Consolas;"
        )

    def _pick_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._hex), self, "Choose Color")
        if chosen.isValid():
            self.set_color_hex(chosen.name())
            self.color_changed.emit(self._hex)


class BeforeAfterCompareDialog(QDialog):
    """Resizable before/after comparison preview window showing ungraded vs graded frame."""

    def __init__(self, image_path: Path, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(f"Before / After Preview — {image_path.name}")
        self.resize(900, 380)
        lay = QVBoxLayout(self)
        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(str(image_path))
        if not pix.isNull():
            self.img_label.setPixmap(
                pix.scaled(860, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        else:
            self.img_label.setText(f"Could not load preview: {image_path}")
        lay.addWidget(self.img_label, 1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        lay.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)


class InspectorPanel(QWidget):
    """
    Right-top dockable Professional Editing Inspector (Phase 13D).
    Directly inspects & edits selected timeline items or project-wide properties with QUndoStack +
    debounced background preview refreshing.
    """

    edit_properties_requested = Signal()
    preview_refresh_requested = Signal()
    heavy_processing_changed = Signal(bool, str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._project: Optional[CreativeProject] = None
        self._model: Optional[TimelineModel] = None
        self._workers: Optional[TimelineWorkerPool] = None
        self._selected_asset: Optional[MediaBinAsset] = None
        self._selected_timeline_item: Optional[TimelineItemRef] = None
        self._selected_keys: list[tuple[str, int]] = []
        self._loading_ui: bool = False
        self._last_compare_image: Optional[Path] = None

        # Debounce preview renders cleanly so slider adjustments stay fluid
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(320)
        self._preview_timer.timeout.connect(self.preview_refresh_requested.emit)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # ---- Top Header Bar ----
        head = QHBoxLayout()
        head.setSpacing(4)
        self.target_badge = QLabel("NO PROJECT")
        self.target_badge.setObjectName("badgeWarning")
        head.addWidget(self.target_badge)

        self.heavy_loader = LatticeLoader(pattern="pulse", grid=4, cell_size=3, gap=1, hide_when_idle=True, show_timer=True)
        head.addWidget(self.heavy_loader)

        self.heavy_badge = QLabel("")
        self.heavy_badge.setObjectName("badgeCoral")
        self.heavy_badge.setVisible(False)
        head.addWidget(self.heavy_badge)
        head.addStretch(1)

        self.refresh_btn = StatefulButton("Preview", role="cyprusButton")
        self.refresh_btn.setFixedHeight(CONTROL_H["sm"])
        self.refresh_btn.setToolTip("Render updated sequence preview in background")
        self.refresh_btn.clicked.connect(self.preview_refresh_requested.emit)
        head.addWidget(self.refresh_btn)

        self.edit_btn = QPushButton("Project...")
        self.edit_btn.setFixedHeight(CONTROL_H["sm"])
        self.edit_btn.setEnabled(False)
        self.edit_btn.clicked.connect(self.edit_properties_requested.emit)
        head.addWidget(self.edit_btn)
        root.addLayout(head)

        # ---- Tabbed Controls (13D.10) ----
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setStyleSheet(
            "QTabBar::tab { padding: 4px 6px; font-size: 8pt; min-width: 0px; }"
        )
        root.addWidget(self.tabs, 1)

        self._build_transform_tab()
        self._build_color_tab()
        self._build_effects_tab()
        self._build_audio_tab()
        self._build_text_tab()
        self._build_keyframes_tab()
        self._build_info_tab()

        # Compact labels + descriptive tooltips so all 7 tabs remain legible without clipping
        _short_labels = ("Transform", "Color", "FX", "Audio", "Text", "Keys", "Info")
        _full_tips = ("Transform & Motion", "Color Grading & LUTs", "Video Effects", "Audio Controls", "Text & Subtitles", "Keyframes", "Media / Project Info")
        for idx, (lbl, tip) in enumerate(zip(_short_labels, _full_tips)):
            if idx < self.tabs.count():
                self.tabs.setTabText(idx, lbl)
                self.tabs.setTabToolTip(idx, tip)

        self.update_project(None)

    # ------------------------------------------------------------------
    # Binding & Context Switching
    # ------------------------------------------------------------------
    def bind_timeline(self, model: TimelineModel, workers: Optional[TimelineWorkerPool] = None) -> None:
        self._model = model
        self._workers = workers
        model.timeline_changed.connect(self._refresh_from_model)
        model.selection_changed.connect(self._on_model_selection_changed)
        model.playhead_changed.connect(self._on_playhead_changed)

    def update_project(self, project: Optional[CreativeProject]) -> None:
        self._project = project
        if project is None:
            self._preview_timer.stop()
        self.edit_btn.setEnabled(project is not None)
        self.refresh_btn.setEnabled(project is not None)
        self._sync_all_tabs()
        self._render_summary()

    def show_asset_metadata(self, asset: Optional[MediaBinAsset]) -> None:
        self._selected_asset = asset
        if asset is not None:
            self._selected_timeline_item = None
            self._selected_keys = []
        self._sync_all_tabs()
        self._render_summary()

    def show_timeline_item(self, item_ref: Optional[TimelineItemRef]) -> None:
        self._selected_timeline_item = item_ref
        if self._model is not None:
            self._selected_keys = list(self._model.selected_keys)
        elif item_ref is not None:
            self._selected_keys = [(item_ref.kind, item_ref.item_id)]
        else:
            self._selected_keys = []

        if item_ref is not None and not self._loading_ui:
            # Auto-switch helpful tab cleanly by item type
            if item_ref.kind == "audio":
                self.tabs.setCurrentIndex(3)
            elif item_ref.kind == "graphic":
                self.tabs.setCurrentIndex(4)
            elif item_ref.kind == "overlay" and self.tabs.currentIndex() in (3, 4):
                self.tabs.setCurrentIndex(0)

        self._sync_all_tabs()
        self._render_summary()

    def refresh_if_matching(self, asset: MediaBinAsset) -> None:
        if self._selected_asset and self._selected_asset.id == asset.id:
            self._selected_asset = asset
            self._render_summary()

    def _on_model_selection_changed(self, keys: list) -> None:
        self._selected_keys = list(keys)
        if self._model is not None and keys:
            self._selected_timeline_item = self._model.find_item(*keys[0])
        elif not keys:
            self._selected_timeline_item = None
        self._sync_all_tabs()
        self._render_summary()

    def _refresh_from_model(self) -> None:
        if self._model is not None and self._selected_timeline_item is not None:
            refreshed = self._model.find_item(
                self._selected_timeline_item.kind,
                self._selected_timeline_item.item_id,
            )
            self._selected_timeline_item = refreshed
        self._sync_all_tabs()
        self._render_summary()

    def _on_playhead_changed(self, _sec: float) -> None:
        self._refresh_keyframe_playhead_readout()

    def _schedule_live_preview(self, *, heavy: bool = False) -> None:
        if heavy:
            self.heavy_loader.start("FX")
            self.refresh_btn.set_loading("Rendering")
            self.heavy_badge.setText("Processing FX...")
            self.heavy_badge.setVisible(True)
            self.heavy_processing_changed.emit(True, "Processing heavy effect preview...")
        self._preview_timer.start()

    def set_heavy_processing_done(self) -> None:
        self.heavy_loader.finish("Done")
        if self.refresh_btn.is_loading():
            self.refresh_btn.set_success("Ready")
        self.heavy_badge.setVisible(False)
        self.heavy_processing_changed.emit(False, "")

    # ------------------------------------------------------------------
    # Tab Builders
    # ------------------------------------------------------------------
    def _build_transform_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Transform")

        form = QFormLayout()
        form.setSpacing(6)
        self.tf_pos_x = _SliderSpinRow(-1.0, 1.0, 0.02, 2)
        self.tf_pos_y = _SliderSpinRow(-1.0, 1.0, 0.02, 2)
        self.tf_uniform = QCheckBox("Lock Uniform Scale")
        self.tf_uniform.setChecked(True)
        self.tf_scale_x = _SliderSpinRow(0.10, 3.00, 0.05, 2, "x")
        self.tf_scale_y = _SliderSpinRow(0.10, 3.00, 0.05, 2, "x")
        self.tf_rot = _SliderSpinRow(-180.0, 180.0, 1.0, 1, "°")
        self.tf_opacity = _SliderSpinRow(0.0, 1.0, 0.02, 2)
        self.tf_crop_l = _SliderSpinRow(0.0, 0.45, 0.01, 2)
        self.tf_crop_r = _SliderSpinRow(0.0, 0.45, 0.01, 2)
        self.tf_crop_t = _SliderSpinRow(0.0, 0.45, 0.01, 2)
        self.tf_crop_b = _SliderSpinRow(0.0, 0.45, 0.01, 2)

        self.tf_aspect = QComboBox()
        self.tf_aspect.addItems(["contain", "crop", "stretch"])

        flip_row = QHBoxLayout()
        self.tf_flip_h = QCheckBox("Flip H")
        self.tf_flip_v = QCheckBox("Flip V")
        flip_row.addWidget(self.tf_flip_h)
        flip_row.addWidget(self.tf_flip_v)

        self.tf_speed = _SliderSpinRow(0.25, 4.00, 0.05, 2, "x")
        self.tf_zoom_preset = QComboBox()
        self.tf_zoom_preset.addItems(["none", "slow_push_in", "slow_pull_out", "punch_in"])
        self.tf_zoom_amt = _SliderSpinRow(1.00, 1.60, 0.02, 2, "x")

        form.addRow("Pos X:", self.tf_pos_x)
        form.addRow("Pos Y:", self.tf_pos_y)
        form.addRow("", self.tf_uniform)
        form.addRow("Scale X:", self.tf_scale_x)
        form.addRow("Scale Y:", self.tf_scale_y)
        form.addRow("Rotation:", self.tf_rot)
        form.addRow("Opacity:", self.tf_opacity)
        form.addRow("Aspect Fit:", self.tf_aspect)
        form.addRow("Flip:", flip_row)
        form.addRow("Crop Left:", self.tf_crop_l)
        form.addRow("Crop Right:", self.tf_crop_r)
        form.addRow("Crop Top:", self.tf_crop_t)
        form.addRow("Crop Bottom:", self.tf_crop_b)
        form.addRow("Clip Speed:", self.tf_speed)
        form.addRow("Dyn Zoom:", self.tf_zoom_preset)
        form.addRow("Zoom Factor:", self.tf_zoom_amt)
        lay.addLayout(form)

        # Quick Slow/Fast Speed buttons + Reset
        btn_row = QHBoxLayout()
        for lbl, spd in (("0.5x Slow", 0.5), ("1.0x Norm", 1.0), ("1.5x Fast", 1.5)):
            b = QPushButton(lbl)
            b.clicked.connect(lambda _=False, s=spd: self._set_speed_quick(s))
            btn_row.addWidget(b)
        self.tf_reset_btn = QPushButton("Reset")
        self.tf_reset_btn.clicked.connect(self._reset_transform)
        btn_row.addWidget(self.tf_reset_btn)
        lay.addLayout(btn_row)
        lay.addStretch(1)

        for row in (
            self.tf_pos_x, self.tf_pos_y, self.tf_scale_x, self.tf_scale_y,
            self.tf_rot, self.tf_opacity, self.tf_crop_l, self.tf_crop_r,
            self.tf_crop_t, self.tf_crop_b, self.tf_speed, self.tf_zoom_amt,
        ):
            row.value_committed.connect(self._apply_transform_from_ui)
        self.tf_uniform.toggled.connect(self._on_uniform_toggled)
        self.tf_flip_h.toggled.connect(self._apply_transform_from_ui)
        self.tf_flip_v.toggled.connect(self._apply_transform_from_ui)
        self.tf_aspect.currentIndexChanged.connect(self._apply_transform_from_ui)
        self.tf_zoom_preset.currentIndexChanged.connect(self._apply_transform_from_ui)

    def _build_color_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Color")

        top = QHBoxLayout()
        self.clr_scope_label = QLabel("Target: Global Project Grade")
        self.clr_scope_label.setObjectName("mutedText")
        self.clr_global_chk = QCheckBox("Force Global")
        self.clr_global_chk.toggled.connect(lambda _c: self._sync_color_tab())
        top.addWidget(self.clr_scope_label, 1)
        top.addWidget(self.clr_global_chk)
        lay.addLayout(top)

        preset_row = QHBoxLayout()
        self.clr_preset = QComboBox()
        self.clr_preset.addItem("(custom)", "")
        for p in COLOR_PRESETS.keys():
            self.clr_preset.addItem(p.replace("_", " ").title(), p)
        self.clr_apply_preset_btn = QPushButton("Apply Preset")
        self.clr_apply_preset_btn.clicked.connect(self._on_color_preset_apply)
        preset_row.addWidget(self.clr_preset, 1)
        preset_row.addWidget(self.clr_apply_preset_btn)
        lay.addLayout(preset_row)

        form = QFormLayout()
        form.setSpacing(6)
        self.clr_intensity = _SliderSpinRow(0.0, 1.5, 0.05, 2)
        self.clr_exposure = _SliderSpinRow(-2.0, 2.0, 0.05, 2, " EV")
        self.clr_brightness = _SliderSpinRow(-0.5, 0.5, 0.02, 2)
        self.clr_contrast = _SliderSpinRow(0.2, 2.2, 0.02, 2)
        self.clr_saturation = _SliderSpinRow(0.0, 2.5, 0.02, 2)
        self.clr_gamma = _SliderSpinRow(0.3, 2.5, 0.02, 2)
        self.clr_temp = _SliderSpinRow(-1.0, 1.0, 0.02, 2)
        self.clr_tint = _SliderSpinRow(-1.0, 1.0, 0.02, 2)
        self.clr_highlights = _SliderSpinRow(-1.0, 1.0, 0.02, 2)
        self.clr_shadows = _SliderSpinRow(-1.0, 1.0, 0.02, 2)

        form.addRow("Intensity:", self.clr_intensity)
        form.addRow("Exposure:", self.clr_exposure)
        form.addRow("Brightness:", self.clr_brightness)
        form.addRow("Contrast:", self.clr_contrast)
        form.addRow("Saturation:", self.clr_saturation)
        form.addRow("Gamma:", self.clr_gamma)
        form.addRow("Temp:", self.clr_temp)
        form.addRow("Tint:", self.clr_tint)
        form.addRow("Highlights:", self.clr_highlights)
        form.addRow("Shadows:", self.clr_shadows)
        lay.addLayout(form)

        # .cube LUT controls
        lut_row = QHBoxLayout()
        self.clr_lut_edit = QLineEdit()
        self.clr_lut_edit.setReadOnly(True)
        self.clr_lut_edit.setPlaceholderText("No .cube LUT attached")
        self.clr_lut_btn = QPushButton("Import LUT...")
        self.clr_lut_btn.clicked.connect(self._import_and_apply_lut)
        self.clr_clear_lut_btn = QPushButton("Clear")
        self.clr_clear_lut_btn.clicked.connect(self._clear_lut)
        lut_row.addWidget(self.clr_lut_edit, 1)
        lut_row.addWidget(self.clr_lut_btn)
        lut_row.addWidget(self.clr_clear_lut_btn)
        lay.addLayout(lut_row)

        act_row = QHBoxLayout()
        self.clr_compare_btn = QPushButton("Before / After Preview")
        self.clr_compare_btn.setObjectName("primaryButton")
        self.clr_compare_btn.clicked.connect(self.request_before_after_preview)
        self.clr_reset_btn = QPushButton("Reset Color")
        self.clr_reset_btn.clicked.connect(self._reset_color)
        act_row.addWidget(self.clr_compare_btn, 1)
        act_row.addWidget(self.clr_reset_btn)
        lay.addLayout(act_row)
        lay.addStretch(1)

        for row in (
            self.clr_intensity, self.clr_exposure, self.clr_brightness, self.clr_contrast,
            self.clr_saturation, self.clr_gamma, self.clr_temp, self.clr_tint,
            self.clr_highlights, self.clr_shadows,
        ):
            row.value_committed.connect(self._apply_color_from_ui)

    def _build_effects_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Effects")

        add_row = QHBoxLayout()
        self.fx_add_combo = QComboBox()
        for key, info in EFFECT_CATALOG.items():
            self.fx_add_combo.addItem(info["label"], key)
        self.fx_add_btn = QPushButton("+ Add Effect")
        self.fx_add_btn.setObjectName("primaryButton")
        self.fx_add_btn.clicked.connect(self._add_selected_effect)
        add_row.addWidget(self.fx_add_combo, 1)
        add_row.addWidget(self.fx_add_btn)
        lay.addLayout(add_row)

        self.fx_stack_list = QListWidget()
        self.fx_stack_list.setMinimumHeight(140)
        self.fx_stack_list.currentRowChanged.connect(lambda _r: self._sync_selected_effect_controls())
        lay.addWidget(self.fx_stack_list)

        ops = QHBoxLayout()
        ops.setSpacing(4)
        self.fx_enable_chk = QCheckBox("Enabled")
        self.fx_enable_chk.toggled.connect(self._toggle_selected_effect)
        self.fx_up_btn = QPushButton("Up")
        self.fx_up_btn.clicked.connect(lambda: self._move_selected_effect(-1))
        self.fx_dn_btn = QPushButton("Dn")
        self.fx_dn_btn.clicked.connect(lambda: self._move_selected_effect(1))
        self.fx_dup_btn = QPushButton("Dup")
        self.fx_dup_btn.clicked.connect(self._duplicate_selected_effect)
        self.fx_rst_btn = QPushButton("Reset")
        self.fx_rst_btn.clicked.connect(self._reset_selected_effect)
        self.fx_del_btn = QPushButton("Del")
        self.fx_del_btn.clicked.connect(self._remove_selected_effect)
        ops.addWidget(self.fx_enable_chk)
        ops.addStretch(1)
        for b in (self.fx_up_btn, self.fx_dn_btn, self.fx_dup_btn, self.fx_rst_btn, self.fx_del_btn):
            b.setFixedHeight(24)
            ops.addWidget(b)
        lay.addLayout(ops)

        pform = QFormLayout()
        self.fx_intensity_row = _SliderSpinRow(0.0, 4.0, 0.05, 2)
        self.fx_param_label = QLabel("Param:")
        self.fx_param_row = _SliderSpinRow(0.0, 40.0, 0.25, 2)
        pform.addRow("Intensity:", self.fx_intensity_row)
        pform.addRow(self.fx_param_label, self.fx_param_row)
        lay.addLayout(pform)

        self.fx_note = QLabel("Select a video clip or overlay to manage its Effect Stack.")
        self.fx_note.setObjectName("mutedText")
        self.fx_note.setWordWrap(True)
        lay.addWidget(self.fx_note)
        lay.addStretch(1)

        self.fx_intensity_row.value_committed.connect(self._commit_effect_params)
        self.fx_param_row.value_committed.connect(self._commit_effect_params)

    def _build_audio_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Audio")

        form = QFormLayout()
        form.setSpacing(6)
        self.aud_gain = _SliderSpinRow(0.0, 2.0, 0.05, 2, "x")
        self.aud_fade_in = _SliderSpinRow(0.0, 5.0, 0.1, 2, " s")
        self.aud_fade_out = _SliderSpinRow(0.0, 5.0, 0.1, 2, " s")
        self.aud_pan = _SliderSpinRow(-1.0, 1.0, 0.05, 2)
        self.aud_nr = _SliderSpinRow(0.0, 1.0, 0.05, 2)
        self.aud_voice_enh = QCheckBox("Voice Enhance (Highpass + Presence + Compressor)")
        self.aud_duck = QCheckBox("Duck Background Music During Speech")
        self.aud_loudnorm = QCheckBox("Normalize Output Loudness (EBU R128)")
        self.aud_target_lufs = _SliderSpinRow(-24.0, -9.0, 0.5, 1, " LUFS")

        form.addRow("Gain / Vol:", self.aud_gain)
        form.addRow("Fade In:", self.aud_fade_in)
        form.addRow("Fade Out:", self.aud_fade_out)
        form.addRow("Balance (L/R):", self.aud_pan)
        form.addRow("Noise Red.:", self.aud_nr)
        form.addRow("", self.aud_voice_enh)
        form.addRow("", self.aud_duck)
        form.addRow("", self.aud_loudnorm)
        form.addRow("Target LUFS:", self.aud_target_lufs)
        lay.addLayout(form)

        self.aud_reset_btn = QPushButton("Reset Audio")
        self.aud_reset_btn.clicked.connect(self._reset_audio)
        lay.addWidget(self.aud_reset_btn, alignment=Qt.AlignmentFlag.AlignRight)
        lay.addStretch(1)

        for row in (self.aud_gain, self.aud_fade_in, self.aud_fade_out, self.aud_pan, self.aud_nr):
            row.value_committed.connect(self._apply_audio_from_ui)
        self.aud_voice_enh.toggled.connect(self._apply_audio_from_ui)
        self.aud_duck.toggled.connect(self._apply_audio_from_ui)
        self.aud_loudnorm.toggled.connect(self._apply_audio_from_ui)
        self.aud_target_lufs.value_committed.connect(self._apply_project_lufs)

    def _build_text_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Text")

        self.txt_mode_lbl = QLabel("Editing: Project Subtitles")
        self.txt_mode_lbl.setObjectName("mutedText")
        lay.addWidget(self.txt_mode_lbl)

        srt_row = QHBoxLayout()
        self.txt_srt_edit = QLineEdit()
        self.txt_srt_edit.setReadOnly(True)
        self.txt_srt_edit.setPlaceholderText("No project .srt linked")
        self.txt_srt_btn = QPushButton("Attach .srt...")
        self.txt_srt_btn.clicked.connect(self._browse_srt)
        srt_row.addWidget(self.txt_srt_edit, 1)
        srt_row.addWidget(self.txt_srt_btn)
        lay.addLayout(srt_row)

        form = QFormLayout()
        form.setSpacing(6)
        self.txt_title = QLineEdit()
        self.txt_subtitle = QLineEdit()
        self.txt_preset = QComboBox()
        for p in sorted(set(STYLE_PRESETS.keys()) | set(TYPOGRAPHY_PRESETS.keys())):
            self.txt_preset.addItem(p)
        self.txt_font = QComboBox()
        self.txt_font.setEditable(True)
        self.txt_font.addItems(["Arial", "Georgia", "Bahnschrift", "Calibri", "Times New Roman", "Segoe UI", "Verdana"])
        self.txt_size = QSpinBox()
        self.txt_size.setRange(16, 140)
        self.txt_size.setValue(48)

        style_flags = QHBoxLayout()
        self.txt_bold = QCheckBox("Bold")
        self.txt_italic = QCheckBox("Italic")
        self.txt_box = QCheckBox("Bg Box")
        style_flags.addWidget(self.txt_bold)
        style_flags.addWidget(self.txt_italic)
        style_flags.addWidget(self.txt_box)

        col_row = QHBoxLayout()
        self.txt_fg_btn = _ColorSwatchButton("#FFFF00")
        self.txt_out_btn = _ColorSwatchButton("#000000")
        self.txt_box_btn = _ColorSwatchButton("#141820")
        col_row.addWidget(self.txt_fg_btn, 1)
        col_row.addWidget(self.txt_out_btn, 1)
        col_row.addWidget(self.txt_box_btn, 1)

        self.txt_outline_w = _SliderSpinRow(0.0, 8.0, 0.5, 1, " px")
        self.txt_shadow_d = _SliderSpinRow(0.0, 6.0, 0.5, 1, " px")
        self.txt_pos = QComboBox()
        self.txt_pos.addItems(["bottom_center", "top_center", "center", "bottom_left", "bottom_right", "top_left", "top_right"])
        self.txt_margin_v = QSpinBox()
        self.txt_margin_v.setRange(10, 600)
        self.txt_margin_v.setValue(60)
        self.txt_line_sp = QSpinBox()
        self.txt_line_sp.setRange(0, 60)
        self.txt_letter_sp = _SliderSpinRow(0.0, 12.0, 0.5, 1, " px")
        self.txt_anim = QComboBox()
        self.txt_anim.addItems(["none", "kinetic_pop", "slide_up_minimal", "impact_ad", "typewriter", "pop"])
        self.txt_timing_offset = _SliderSpinRow(-5.0, 5.0, 0.05, 2, " s")
        self.txt_avoid_overlap = QCheckBox("Avoid Overlapping Video/Lower-Thirds")
        self.txt_avoid_overlap.setChecked(True)

        form.addRow("Title Text:", self.txt_title)
        form.addRow("Subtext:", self.txt_subtitle)
        form.addRow("Style Preset:", self.txt_preset)
        form.addRow("Font Family:", self.txt_font)
        form.addRow("Font Size:", self.txt_size)
        form.addRow("Weight/Box:", style_flags)
        form.addRow("Fill/Out/Box:", col_row)
        form.addRow("Outline:", self.txt_outline_w)
        form.addRow("Shadow:", self.txt_shadow_d)
        form.addRow("Safe Position:", self.txt_pos)
        form.addRow("Safe Margin V:", self.txt_margin_v)
        form.addRow("Line Spacing:", self.txt_line_sp)
        form.addRow("Letter Space:", self.txt_letter_sp)
        form.addRow("Animation:", self.txt_anim)
        form.addRow("Time Offset:", self.txt_timing_offset)
        form.addRow("", self.txt_avoid_overlap)
        lay.addLayout(form)
        lay.addStretch(1)

        self.txt_title.editingFinished.connect(self._apply_text_from_ui)
        self.txt_subtitle.editingFinished.connect(self._apply_text_from_ui)
        self.txt_preset.currentIndexChanged.connect(self._apply_text_from_ui)
        self.txt_font.currentIndexChanged.connect(self._apply_text_from_ui)
        self.txt_size.editingFinished.connect(self._apply_text_from_ui)
        self.txt_bold.toggled.connect(self._apply_text_from_ui)
        self.txt_italic.toggled.connect(self._apply_text_from_ui)
        self.txt_box.toggled.connect(self._apply_text_from_ui)
        self.txt_fg_btn.color_changed.connect(self._apply_text_from_ui)
        self.txt_out_btn.color_changed.connect(self._apply_text_from_ui)
        self.txt_box_btn.color_changed.connect(self._apply_text_from_ui)
        self.txt_outline_w.value_committed.connect(self._apply_text_from_ui)
        self.txt_shadow_d.value_committed.connect(self._apply_text_from_ui)
        self.txt_pos.currentIndexChanged.connect(self._apply_text_from_ui)
        self.txt_margin_v.editingFinished.connect(self._apply_text_from_ui)
        self.txt_line_sp.editingFinished.connect(self._apply_text_from_ui)
        self.txt_letter_sp.value_committed.connect(self._apply_text_from_ui)
        self.txt_anim.currentIndexChanged.connect(self._apply_text_from_ui)
        self.txt_timing_offset.value_committed.connect(self._apply_text_from_ui)
        self.txt_avoid_overlap.toggled.connect(self._apply_text_from_ui)

    def _build_keyframes_tab(self) -> None:
        scroll, inner, lay = _make_scrollable_tab()
        self.tabs.addTab(scroll, "Keyframes")

        top = QFormLayout()
        self.kf_param_combo = QComboBox()
        self.kf_param_combo.addItems(["pos_x", "pos_y", "scale_x", "scale_y", "rotation_deg", "opacity", "audio_gain"])
        self.kf_param_combo.currentIndexChanged.connect(self._sync_keyframes_tab)

        self.kf_time_spin = QDoubleSpinBox()
        self.kf_time_spin.setRange(0.0, 600.0)
        self.kf_time_spin.setSingleStep(0.1)
        self.kf_time_spin.setDecimals(2)
        self.kf_time_spin.setSuffix(" s")

        self.kf_val_spin = QDoubleSpinBox()
        self.kf_val_spin.setRange(-180.0, 180.0)
        self.kf_val_spin.setSingleStep(0.05)
        self.kf_val_spin.setDecimals(3)

        self.kf_live_lbl = QLabel("Interpolated @ playhead: -")
        self.kf_live_lbl.setObjectName("badgeInfo")

        top.addRow("Property:", self.kf_param_combo)
        top.addRow("Clip Time:", self.kf_time_spin)
        top.addRow("Key Value:", self.kf_val_spin)
        top.addRow("Live Lerp:", self.kf_live_lbl)
        lay.addLayout(top)

        btns = QHBoxLayout()
        btns.setSpacing(4)
        self.kf_add_btn = QPushButton("+ Set KF")
        self.kf_add_btn.setObjectName("primaryButton")
        self.kf_add_btn.clicked.connect(self._add_or_update_kf_from_ui)
        self.kf_move_btn = QPushButton("Move Time")
        self.kf_move_btn.clicked.connect(self._move_selected_kf)
        self.kf_del_btn = QPushButton("Remove")
        self.kf_del_btn.clicked.connect(self._remove_selected_kf)
        self.kf_clr_btn = QPushButton("Clear")
        self.kf_clr_btn.clicked.connect(self._clear_param_kf)
        for b in (self.kf_add_btn, self.kf_move_btn, self.kf_del_btn, self.kf_clr_btn):
            btns.addWidget(b)
        lay.addLayout(btns)

        self.kf_table = QTableWidget(0, 3)
        self.kf_table.setHorizontalHeaderLabels(["Time (s)", "Value", "Easing"])
        self.kf_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.kf_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.kf_table.setMinimumHeight(140)
        self.kf_table.itemSelectionChanged.connect(self._on_kf_row_selected)
        lay.addWidget(self.kf_table)
        lay.addStretch(1)

    def _build_info_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        self.summary_box = QPlainTextEdit()
        self.summary_box.setReadOnly(True)
        lay.addWidget(self.summary_box, 1)
        self.tabs.addTab(w, "Info")

    # ------------------------------------------------------------------
    # UI <-> Model Sync
    # ------------------------------------------------------------------
    def _sync_all_tabs(self) -> None:
        self._loading_ui = True
        try:
            proj = self._project
            tl_item = self._selected_timeline_item
            n_sel = len(self._selected_keys)

            if proj is None:
                self.target_badge.setText("NO PROJECT")
                self.target_badge.setObjectName("badgeWarning")
            elif n_sel > 1:
                self.target_badge.setText(f"MULTI ({n_sel} ITEMS)")
                self.target_badge.setObjectName("badgeInfo")
            elif tl_item is not None:
                self.target_badge.setText(f"{tl_item.kind.upper()} #{tl_item.item_id}")
                self.target_badge.setObjectName("badgeSuccess")
            elif self._selected_asset is not None:
                self.target_badge.setText(f"ASSET: {self._selected_asset.media_type.upper()}")
                self.target_badge.setObjectName("badgeInfo")
            else:
                self.target_badge.setText("PROJECT SETTINGS")
                self.target_badge.setObjectName("badgeInfo")
            self.target_badge.style().unpolish(self.target_badge)
            self.target_badge.style().polish(self.target_badge)

            self._sync_transform_tab()
            self._sync_color_tab()
            self._sync_effects_tab()
            self._sync_audio_tab()
            self._sync_text_tab()
            self._sync_keyframes_tab()
        finally:
            self._loading_ui = False

    def _current_raw_item(self):
        if self._model is None or self._selected_timeline_item is None:
            return None
        return self._model.get_raw_item(
            self._selected_timeline_item.kind,
            self._selected_timeline_item.item_id,
        )

    def _sync_transform_tab(self) -> None:
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        is_spatial = tl is not None and tl.kind in ("clip", "overlay") and raw is not None
        self.tabs.setTabEnabled(0, bool(self._project is not None))
        for w in (
            self.tf_pos_x, self.tf_pos_y, self.tf_uniform, self.tf_scale_x, self.tf_scale_y,
            self.tf_rot, self.tf_opacity, self.tf_crop_l, self.tf_crop_r, self.tf_crop_t,
            self.tf_crop_b, self.tf_aspect, self.tf_flip_h, self.tf_flip_v, self.tf_reset_btn,
        ):
            w.setEnabled(is_spatial)
        is_clip = tl is not None and tl.kind == "clip" and raw is not None
        for w in (self.tf_speed, self.tf_zoom_preset, self.tf_zoom_amt):
            w.setEnabled(is_clip)

        if is_spatial:
            tf: ClipTransformConfig = raw.transform
            self.tf_pos_x.setValue(tf.pos_x)
            self.tf_pos_y.setValue(tf.pos_y)
            self.tf_uniform.setChecked(tf.uniform_scale)
            self.tf_scale_x.setValue(tf.scale_x)
            self.tf_scale_y.setValue(tf.scale_x if tf.uniform_scale else tf.scale_y)
            self.tf_scale_y.setEnabled(not tf.uniform_scale)
            self.tf_rot.setValue(tf.rotation_deg)
            self.tf_opacity.setValue(raw.opacity if tl.kind == "overlay" else tf.opacity)
            self.tf_crop_l.setValue(tf.crop_left)
            self.tf_crop_r.setValue(tf.crop_right)
            self.tf_crop_t.setValue(tf.crop_top)
            self.tf_crop_b.setValue(tf.crop_bottom)
            idx_a = self.tf_aspect.findText(tf.aspect_mode)
            self.tf_aspect.setCurrentIndex(max(0, idx_a))
            self.tf_flip_h.setChecked(tf.flip_h)
            self.tf_flip_v.setChecked(tf.flip_v)
            if is_clip:
                self.tf_speed.setValue(raw.speed)
                zp_idx = self.tf_zoom_preset.findText(raw.zoom_preset or "none")
                self.tf_zoom_preset.setCurrentIndex(max(0, zp_idx))
                self.tf_zoom_amt.setValue(raw.zoom_amount)
        else:
            self.tf_pos_x.setValue(0.0)
            self.tf_pos_y.setValue(0.0)
            self.tf_scale_x.setValue(1.0)
            self.tf_scale_y.setValue(1.0)
            self.tf_rot.setValue(0.0)
            self.tf_opacity.setValue(1.0)
            self.tf_speed.setValue(1.0)
            self.tf_zoom_amt.setValue(1.0)

    def _active_color_grade_target(self) -> tuple[str, Optional[ColorGradeConfig]]:
        proj = self._project
        if proj is None:
            return "none", None
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip" and raw is not None:
            return f"Clip #{raw.id} ({raw.label or Path(raw.source_path).name})", raw.color_grade
        return "Global Project Grade", proj.global_color_grade

    def _sync_color_tab(self) -> None:
        has_proj = self._project is not None
        self.clr_preset.setEnabled(has_proj)
        self.clr_apply_preset_btn.setEnabled(has_proj)
        self.clr_compare_btn.setEnabled(has_proj)
        self.clr_reset_btn.setEnabled(has_proj)
        self.clr_lut_btn.setEnabled(has_proj)
        self.clr_clear_lut_btn.setEnabled(has_proj)
        label, cfg = self._active_color_grade_target()
        self.clr_scope_label.setText(f"Target: {label}")
        if cfg is None:
            return
        idx = self.clr_preset.findData(cfg.preset or "")
        self.clr_preset.setCurrentIndex(max(0, idx))
        self.clr_intensity.setValue(getattr(cfg, "intensity", 1.0))
        self.clr_exposure.setValue(getattr(cfg, "exposure", 0.0))
        self.clr_brightness.setValue(cfg.brightness)
        self.clr_contrast.setValue(cfg.contrast)
        self.clr_saturation.setValue(cfg.saturation)
        self.clr_gamma.setValue(cfg.gamma)
        self.clr_temp.setValue(cfg.temperature)
        self.clr_tint.setValue(cfg.tint)
        self.clr_highlights.setValue(getattr(cfg, "highlights", 0.0))
        self.clr_shadows.setValue(getattr(cfg, "shadows", 0.0))
        self.clr_lut_edit.setText(str(cfg.lut_path.name) if cfg.lut_path else "")

    def _sync_effects_tab(self) -> None:
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        active = tl is not None and tl.kind in ("clip", "overlay") and raw is not None
        self.fx_add_combo.setEnabled(active)
        self.fx_add_btn.setEnabled(active)
        self.fx_stack_list.setEnabled(active)

        prev_id = None
        if self.fx_stack_list.currentItem() is not None:
            prev_id = self.fx_stack_list.currentItem().data(Qt.ItemDataRole.UserRole)

        self.fx_stack_list.clear()
        if active:
            self.fx_note.setText(f"Non-destructive stack for {tl.label} ({len(raw.effect_stack)} effect(s)).")
            sel_row = 0
            for idx, eff in enumerate(raw.effect_stack):
                state = "ON" if eff.enabled else "BYPASSED"
                text = f"[{state}] {eff.label or eff.effect_type}  (int={eff.intensity:.2f})"
                it = QListWidgetItem(text)
                it.setData(Qt.ItemDataRole.UserRole, eff.id)
                font = it.font()
                font.setStrikeOut(not eff.enabled)
                it.setFont(font)
                it.setForeground(QColor(PALETTE["cyprus_text"] if eff.enabled else PALETTE["text_muted"]))
                self.fx_stack_list.addItem(it)
                if eff.id == prev_id:
                    sel_row = idx
            if raw.effect_stack:
                self.fx_stack_list.setCurrentRow(sel_row)
        else:
            self.fx_note.setText("Select a video clip or overlay to add, reorder, bypass, or reset effects.")
        self._sync_selected_effect_controls()

    def _sync_selected_effect_controls(self) -> None:
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        cur_item = self.fx_stack_list.currentItem()
        eff = None
        if tl is not None and tl.kind in ("clip", "overlay") and raw is not None and cur_item is not None:
            eid = cur_item.data(Qt.ItemDataRole.UserRole)
            eff = next((e for e in raw.effect_stack if e.id == eid), None)

        has_eff = eff is not None
        for w in (
            self.fx_enable_chk, self.fx_up_btn, self.fx_dn_btn,
            self.fx_dup_btn, self.fx_rst_btn, self.fx_del_btn,
            self.fx_intensity_row, self.fx_param_row,
        ):
            w.setEnabled(has_eff)

        if eff is None:
            return
        prev_block = self._loading_ui
        self._loading_ui = True
        try:
            self.fx_enable_chk.setChecked(eff.enabled)
            self.fx_intensity_row.setValue(eff.intensity)
            cat = EFFECT_CATALOG.get(eff.effect_type, {})
            pname = str(cat.get("param_name", ""))
            if pname and pname in eff.params:
                self.fx_param_label.setText(f"{pname.replace('_', ' ').title()}:")
                self.fx_param_row.setVisible(True)
                self.fx_param_row.setValue(float(eff.params[pname]))
            else:
                self.fx_param_label.setText("Param:")
                self.fx_param_row.setVisible(False)
        finally:
            self._loading_ui = prev_block

    def _sync_audio_tab(self) -> None:
        proj = self._project
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        has_proj = proj is not None
        has_aud = tl is not None and tl.kind in ("clip", "audio") and raw is not None

        for w in (self.aud_gain, self.aud_fade_in, self.aud_fade_out, self.aud_pan, self.aud_nr, self.aud_voice_enh, self.aud_loudnorm, self.aud_reset_btn):
            w.setEnabled(has_aud)
        self.aud_duck.setEnabled(has_aud and tl is not None and tl.kind == "audio")
        self.aud_target_lufs.setEnabled(has_proj)

        if proj is not None:
            self.aud_target_lufs.setValue(proj.target_lufs)

        if has_aud:
            af: AudioEffectConfig = raw.audio_effects
            gain_val = raw.audio_gain if tl.kind == "clip" else raw.gain
            self.aud_gain.setValue(gain_val)
            fin = af.fade_in_sec if tl.kind == "clip" else max(raw.fade_in_sec, af.fade_in_sec)
            fout = af.fade_out_sec if tl.kind == "clip" else max(raw.fade_out_sec, af.fade_out_sec)
            self.aud_fade_in.setValue(fin)
            self.aud_fade_out.setValue(fout)
            self.aud_pan.setValue(af.pan)
            self.aud_nr.setValue(af.noise_reduction)
            self.aud_voice_enh.setChecked(af.voice_enhance)
            self.aud_loudnorm.setChecked(af.loudness_normalize)
            if tl.kind == "audio":
                self.aud_duck.setChecked(raw.duck_to_speech)
        else:
            self.aud_gain.setValue(1.0)
            self.aud_fade_in.setValue(0.0)
            self.aud_fade_out.setValue(0.0)
            self.aud_pan.setValue(0.0)
            self.aud_nr.setValue(0.0)

    def _sync_text_tab(self) -> None:
        proj = self._project
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        is_mg = tl is not None and tl.kind == "graphic" and raw is not None

        self.txt_title.setEnabled(is_mg)
        self.txt_subtitle.setEnabled(is_mg)
        self.txt_srt_btn.setEnabled(proj is not None and not is_mg)
        self.txt_srt_edit.setText(str(proj.subtitle_srt.name) if (proj and proj.subtitle_srt) else "")

        if is_mg:
            self.txt_mode_lbl.setText(f"Editing Title / Graphic #{raw.id} ({raw.kind})")
            self.txt_title.setText(raw.title)
            self.txt_subtitle.setText(raw.subtitle)
            p_idx = self.txt_preset.findText(raw.preset)
            self.txt_preset.setCurrentIndex(max(0, p_idx))
            preset_obj = TYPOGRAPHY_PRESETS.get(raw.preset)
            self.txt_font.setCurrentText(raw.font_family or (preset_obj.title_font if preset_obj else "Arial"))
            self.txt_size.setValue(raw.font_size or (preset_obj.title_size_16_9 if preset_obj else 68))
            self.txt_bold.setChecked(bool(raw.font_bold) if raw.font_bold is not None else True)
            self.txt_italic.setChecked(False)
            self.txt_box.setChecked(bool(raw.box_enabled) if raw.box_enabled is not None else (raw.kind != "animated_caption"))
            self.txt_fg_btn.set_color_hex(raw.text_color_hex or "#FFFFFF")
            self.txt_out_btn.set_color_hex(raw.outline_color_hex or "#0A0A0A")
            self.txt_box_btn.set_color_hex(raw.box_color_hex or "#141820")
            self.txt_outline_w.setValue(raw.outline_thickness if raw.outline_thickness is not None else 2.5)
            self.txt_shadow_d.setValue(raw.shadow_depth if raw.shadow_depth is not None else 1.5)
            self.txt_pos.setCurrentText(raw.position)
            self.txt_line_sp.setValue(int(raw.line_spacing))
            self.txt_letter_sp.setValue(float(raw.letter_spacing))
            self.txt_anim.setCurrentText(raw.caption_style)
            self.txt_timing_offset.setValue(raw.start_sec)
            self.txt_avoid_overlap.setEnabled(False)
            self.txt_margin_v.setEnabled(False)
        elif proj is not None:
            st: SubtitleStyleConfig = proj.subtitle_style
            self.txt_mode_lbl.setText("Editing Project SRT/ASS Subtitles Style")
            self.txt_title.clear()
            self.txt_subtitle.clear()
            self.txt_preset.setCurrentIndex(max(0, self.txt_preset.findText(st.preset)))
            sub_p = STYLE_PRESETS.get(st.preset)
            self.txt_font.setCurrentText(st.font_family or (sub_p.font_name if sub_p else "Arial"))
            is_vert = proj.aspect_ratio == "9:16"
            default_sz = (sub_p.font_size_9_16 if is_vert else sub_p.font_size_16_9) if sub_p else 48
            default_mv = (sub_p.margin_v_9_16 if is_vert else sub_p.margin_v_16_9) if sub_p else 60
            self.txt_size.setValue(st.font_size or default_sz)
            self.txt_bold.setChecked(bool(st.font_bold) if st.font_bold is not None else True)
            self.txt_italic.setChecked(bool(st.font_italic) if st.font_italic is not None else False)
            self.txt_box.setChecked(bool(st.box_enabled))
            self.txt_fg_btn.set_color_hex(st.text_color_hex or "#FFFF00")
            self.txt_out_btn.set_color_hex(st.outline_color_hex or "#000000")
            self.txt_box_btn.set_color_hex(st.box_color_hex or "#141820")
            self.txt_outline_w.setValue(st.outline_thickness if st.outline_thickness is not None else 3.0)
            self.txt_shadow_d.setValue(st.shadow_depth if st.shadow_depth is not None else 2.0)
            self.txt_pos.setCurrentText(st.position)
            self.txt_margin_v.setEnabled(True)
            self.txt_margin_v.setValue(st.margin_v if st.margin_v is not None else default_mv)
            self.txt_line_sp.setValue(int(st.line_spacing))
            self.txt_letter_sp.setValue(float(st.letter_spacing))
            self.txt_anim.setCurrentText(st.animation_preset)
            self.txt_timing_offset.setValue(st.time_offset_sec)
            self.txt_avoid_overlap.setEnabled(True)
            self.txt_avoid_overlap.setChecked(st.avoid_overlap)

    def _sync_keyframes_tab(self) -> None:
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        supports_kf = tl is not None and tl.kind in ("clip", "overlay", "audio") and raw is not None
        for w in (self.kf_param_combo, self.kf_time_spin, self.kf_val_spin, self.kf_add_btn, self.kf_move_btn, self.kf_del_btn, self.kf_clr_btn, self.kf_table):
            w.setEnabled(supports_kf)

        self.kf_table.setRowCount(0)
        if not supports_kf:
            self.kf_live_lbl.setText("Select a clip, overlay, or audio track")
            return

        param = self.kf_param_combo.currentText()
        pts = raw.keyframes.get(param, [])
        self.kf_table.setRowCount(len(pts))
        for r, pt in enumerate(pts):
            self.kf_table.setItem(r, 0, QTableWidgetItem(f"{pt.time_sec:.3f}"))
            self.kf_table.setItem(r, 1, QTableWidgetItem(f"{pt.value:.3f}"))
            self.kf_table.setItem(r, 2, QTableWidgetItem(pt.easing))

        self._refresh_keyframe_playhead_readout()

    def _refresh_keyframe_playhead_readout(self) -> None:
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        if tl is None or raw is None or tl.kind not in ("clip", "overlay", "audio"):
            return
        param = self.kf_param_combo.currentText()
        local_t = 0.0
        if self._model is not None:
            local_t = max(0.0, min(tl.duration_sec, self._model.playhead_sec - tl.start_sec))
        default_map = {
            "pos_x": getattr(getattr(raw, "transform", None), "pos_x", 0.0),
            "pos_y": getattr(getattr(raw, "transform", None), "pos_y", 0.0),
            "scale_x": getattr(getattr(raw, "transform", None), "scale_x", 1.0),
            "scale_y": getattr(getattr(raw, "transform", None), "scale_y", 1.0),
            "rotation_deg": getattr(getattr(raw, "transform", None), "rotation_deg", 0.0),
            "opacity": getattr(raw, "opacity", getattr(getattr(raw, "transform", None), "opacity", 1.0)),
            "audio_gain": getattr(raw, "audio_gain", getattr(raw, "gain", 1.0)),
        }
        val = evaluate_keyframes(raw.keyframes.get(param, []), local_t, default_map.get(param, 0.0))
        self.kf_live_lbl.setText(f"t={local_t:.2f}s -> {val:.3f}")
        if not self.kf_time_spin.hasFocus() and not self.kf_table.selectedItems():
            self.kf_time_spin.blockSignals(True)
            self.kf_time_spin.setValue(local_t)
            self.kf_time_spin.blockSignals(False)

    # ------------------------------------------------------------------
    # Mutation Handlers (Undoable via TimelineModel)
    # ------------------------------------------------------------------
    def _on_uniform_toggled(self, checked: bool) -> None:
        self.tf_scale_y.setEnabled(not checked)
        if checked:
            self.tf_scale_y.setValue(self.tf_scale_x.value())
        self._apply_transform_from_ui()

    def _set_speed_quick(self, speed: float) -> None:
        self.tf_speed.setValue(speed)
        self._apply_transform_from_ui()

    def _apply_transform_from_ui(self) -> None:
        if self._loading_ui or self._model is None or self._selected_timeline_item is None:
            return
        if len(self._selected_keys) > 1:
            keys = [(k, i) for k, i in self._selected_keys if k in ("clip", "overlay")]
            if not keys:
                return
            sx = self.tf_scale_x.value()
            sy = sx if self.tf_uniform.isChecked() else self.tf_scale_y.value()
            op = self.tf_opacity.value()
            self._model.mutate_multiple_items(
                keys,
                "Adjust common Transform properties",
                lambda _k, obj: (
                    setattr(obj.transform, "scale_x", sx),
                    setattr(obj.transform, "scale_y", sy),
                    setattr(obj.transform, "opacity", op),
                ),
            )
            self._schedule_live_preview()
            return

        tl = self._selected_timeline_item
        if tl.kind not in ("clip", "overlay"):
            return

        def _upd(obj) -> bool:
            sx = self.tf_scale_x.value()
            sy = sx if self.tf_uniform.isChecked() else self.tf_scale_y.value()
            obj.transform.pos_x = self.tf_pos_x.value()
            obj.transform.pos_y = self.tf_pos_y.value()
            obj.transform.uniform_scale = self.tf_uniform.isChecked()
            obj.transform.scale_x = sx
            obj.transform.scale_y = sy
            obj.transform.rotation_deg = self.tf_rot.value()
            obj.transform.opacity = self.tf_opacity.value()
            obj.transform.aspect_mode = self.tf_aspect.currentText()
            obj.transform.flip_h = self.tf_flip_h.isChecked()
            obj.transform.flip_v = self.tf_flip_v.isChecked()
            obj.transform.crop_left = self.tf_crop_l.value()
            obj.transform.crop_right = self.tf_crop_r.value()
            obj.transform.crop_top = self.tf_crop_t.value()
            obj.transform.crop_bottom = self.tf_crop_b.value()
            if tl.kind == "overlay":
                obj.opacity = self.tf_opacity.value()
            if tl.kind == "clip":
                obj.speed = self.tf_speed.value()
                zp = self.tf_zoom_preset.currentText()
                obj.zoom_preset = None if zp == "none" else zp
                obj.zoom_amount = self.tf_zoom_amt.value()
            return True

        if self._model.mutate_item_properties(tl.kind, tl.item_id, f"Edit Transform #{tl.item_id}", _upd):
            self._schedule_live_preview()

    def _reset_transform(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        if tl.kind not in ("clip", "overlay"):
            return

        def _rst(obj) -> bool:
            obj.transform = ClipTransformConfig()
            if tl.kind == "clip":
                obj.speed = 1.0
                obj.zoom_preset = None
                obj.zoom_amount = 1.0
            else:
                obj.opacity = 1.0
            return True

        if self._model.mutate_item_properties(tl.kind, tl.item_id, "Reset Transform", _rst):
            self._schedule_live_preview()

    def _on_color_preset_apply(self) -> None:
        pkey = self.clr_preset.currentData()
        if not pkey or self._model is None:
            return
        new_grade = resolve_grade_config(preset=str(pkey))
        tl = self._selected_timeline_item
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip":
            ok = self._model.mutate_item_properties(
                "clip", tl.item_id, f"Color Preset: {pkey}", lambda o: setattr(o, "color_grade", new_grade)
            )
        else:
            ok = self._model.mutate_project_properties(
                f"Global Color Preset: {pkey}", lambda p: setattr(p, "global_color_grade", new_grade)
            )
        if ok:
            self._schedule_live_preview()

    def _apply_color_from_ui(self) -> None:
        if self._loading_ui or self._model is None or self._project is None:
            return

        def _write_cfg(cfg: ColorGradeConfig) -> bool:
            cfg.preset = self.clr_preset.currentData() or cfg.preset
            cfg.intensity = self.clr_intensity.value()
            cfg.exposure = self.clr_exposure.value()
            cfg.brightness = self.clr_brightness.value()
            cfg.contrast = self.clr_contrast.value()
            cfg.saturation = self.clr_saturation.value()
            cfg.gamma = self.clr_gamma.value()
            cfg.temperature = self.clr_temp.value()
            cfg.tint = self.clr_tint.value()
            cfg.highlights = self.clr_highlights.value()
            cfg.shadows = self.clr_shadows.value()
            return True

        tl = self._selected_timeline_item
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip":
            ok = self._model.mutate_item_properties("clip", tl.item_id, "Adjust Color Grade", lambda o: _write_cfg(o.color_grade))
        else:
            ok = self._model.mutate_project_properties("Adjust Global Color Grade", lambda p: _write_cfg(p.global_color_grade))
        if ok:
            self._schedule_live_preview()

    def _import_and_apply_lut(self) -> None:
        if self._model is None or self._project is None:
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import .cube / .3dl LUT",
            str(get_settings().assets_dir),
            "LUT Files (*.cube *.3dl *.dat *.m3d)",
        )
        if not file_path:
            return
        imported = import_lut(file_path, overwrite=True)
        self.apply_lut_path(imported)

    def apply_lut_path(self, lut_path: Path) -> bool:
        if self._model is None or self._project is None:
            return False
        tl = self._selected_timeline_item
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip":
            ok = self._model.mutate_item_properties(
                "clip", tl.item_id, f"Attach LUT {lut_path.name}", lambda o: setattr(o.color_grade, "lut_path", Path(lut_path))
            )
        else:
            ok = self._model.mutate_project_properties(
                f"Attach Global LUT {lut_path.name}", lambda p: setattr(p.global_color_grade, "lut_path", Path(lut_path))
            )
        if ok:
            self._schedule_live_preview()
        return ok

    def _clear_lut(self) -> None:
        if self._model is None:
            return
        tl = self._selected_timeline_item
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip":
            ok = self._model.mutate_item_properties("clip", tl.item_id, "Clear LUT", lambda o: setattr(o.color_grade, "lut_path", None))
        else:
            ok = self._model.mutate_project_properties("Clear Global LUT", lambda p: setattr(p.global_color_grade, "lut_path", None))
        if ok:
            self._schedule_live_preview()

    def _reset_color(self) -> None:
        if self._model is None:
            return
        tl = self._selected_timeline_item
        if not self.clr_global_chk.isChecked() and tl is not None and tl.kind == "clip":
            ok = self._model.mutate_item_properties("clip", tl.item_id, "Reset Color", lambda o: setattr(o, "color_grade", ColorGradeConfig()))
        else:
            ok = self._model.mutate_project_properties("Reset Global Color", lambda p: setattr(p, "global_color_grade", ColorGradeConfig()))
        if ok:
            self._schedule_live_preview()

    def request_before_after_preview(self) -> Optional[Path]:
        if self._project is None or not self._project.clips:
            return None
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        if tl is not None and tl.kind == "clip" and raw is not None:
            src_path = Path(raw.source_path)
            cfg = raw.color_grade
        else:
            src_path = Path(self._project.clips[0].source_path)
            cfg = self._project.global_color_grade
        if self._workers is None:
            return None
        worker = self._workers.submit_color_compare(src_path, cfg, time_sec=1.0)
        if worker is None:
            return None
        self.clr_compare_btn.setEnabled(False)
        worker.signals.ready.connect(self._on_compare_ready)
        worker.signals.failed.connect(lambda _err: self.clr_compare_btn.setEnabled(True))
        self._workers.start(worker)
        return src_path

    def _on_compare_ready(self, img_path_str: str) -> None:
        self.clr_compare_btn.setEnabled(True)
        self._last_compare_image = Path(img_path_str)
        if self.isVisible():
            dlg = BeforeAfterCompareDialog(self._last_compare_image, self)
            dlg.show()

    # ---- Effect Stack Actions ----
    def _add_selected_effect(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        etype = str(self.fx_add_combo.currentData())
        nid = self._model.add_effect_node(tl.kind, tl.item_id, etype)
        if nid is not None:
            is_heavy = bool(EFFECT_CATALOG.get(etype, {}).get("heavy", False))
            self._schedule_live_preview(heavy=is_heavy)

    def _selected_effect_id(self) -> Optional[int]:
        cur = self.fx_stack_list.currentItem()
        return cur.data(Qt.ItemDataRole.UserRole) if cur is not None else None

    def _toggle_selected_effect(self, checked: bool) -> None:
        if self._loading_ui or self._model is None or self._selected_timeline_item is None:
            return
        eid = self._selected_effect_id()
        if eid is None:
            return
        tl = self._selected_timeline_item
        if self._model.toggle_effect_node(tl.kind, tl.item_id, eid, checked):
            self._schedule_live_preview()

    def _move_selected_effect(self, delta: int) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        eid = self._selected_effect_id()
        if eid is None:
            return
        tl = self._selected_timeline_item
        if self._model.move_effect_node(tl.kind, tl.item_id, eid, delta):
            self._schedule_live_preview()

    def _duplicate_selected_effect(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        eid = self._selected_effect_id()
        if eid is None:
            return
        tl = self._selected_timeline_item
        if self._model.duplicate_effect_node(tl.kind, tl.item_id, eid) is not None:
            self._schedule_live_preview()

    def _reset_selected_effect(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        eid = self._selected_effect_id()
        if eid is None:
            return
        tl = self._selected_timeline_item
        if self._model.reset_effect_node(tl.kind, tl.item_id, eid):
            self._schedule_live_preview()

    def _remove_selected_effect(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        eid = self._selected_effect_id()
        if eid is None:
            return
        tl = self._selected_timeline_item
        if self._model.remove_effect_node(tl.kind, tl.item_id, eid):
            self._schedule_live_preview()

    def _commit_effect_params(self) -> None:
        if self._loading_ui or self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        eid = self._selected_effect_id()
        if raw is None or eid is None:
            return
        node = next((e for e in raw.effect_stack if e.id == eid), None)
        if node is None:
            return
        cat = EFFECT_CATALOG.get(node.effect_type, {})
        pname = str(cat.get("param_name", ""))
        params = {pname: self.fx_param_row.value()} if pname and self.fx_param_row.isVisible() else None
        is_heavy = bool(cat.get("heavy", False))
        if self._model.update_effect_node(tl.kind, tl.item_id, eid, intensity=self.fx_intensity_row.value(), params=params):
            self._schedule_live_preview(heavy=is_heavy)

    # ---- Audio Actions ----
    def _apply_audio_from_ui(self) -> None:
        if self._loading_ui or self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        if tl.kind not in ("clip", "audio"):
            return

        def _upd(obj) -> bool:
            if tl.kind == "clip":
                obj.audio_gain = self.aud_gain.value()
            else:
                obj.gain = self.aud_gain.value()
                obj.fade_in_sec = self.aud_fade_in.value()
                obj.fade_out_sec = self.aud_fade_out.value()
                obj.duck_to_speech = self.aud_duck.isChecked()
            obj.audio_effects.fade_in_sec = self.aud_fade_in.value()
            obj.audio_effects.fade_out_sec = self.aud_fade_out.value()
            obj.audio_effects.pan = self.aud_pan.value()
            obj.audio_effects.noise_reduction = self.aud_nr.value()
            obj.audio_effects.voice_enhance = self.aud_voice_enh.isChecked()
            obj.audio_effects.loudness_normalize = self.aud_loudnorm.isChecked()
            return True

        if self._model.mutate_item_properties(tl.kind, tl.item_id, "Edit Audio Inspector", _upd):
            self._schedule_live_preview()

    def _apply_project_lufs(self) -> None:
        if self._loading_ui or self._model is None or self._project is None:
            return
        val = self.aud_target_lufs.value()
        if self._model.mutate_project_properties("Set Target LUFS", lambda p: setattr(p, "target_lufs", val)):
            self._schedule_live_preview()

    def _reset_audio(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        if tl.kind not in ("clip", "audio"):
            return

        def _rst(obj) -> bool:
            if tl.kind == "clip":
                obj.audio_gain = 1.0
            else:
                obj.gain = 0.85
                obj.fade_in_sec = 0.5
                obj.fade_out_sec = 0.8
            obj.audio_effects = AudioEffectConfig()
            return True

        if self._model.mutate_item_properties(tl.kind, tl.item_id, "Reset Audio", _rst):
            self._schedule_live_preview()

    # ---- Text & Subtitle Actions ----
    def _browse_srt(self) -> None:
        if self._model is None or self._project is None:
            return
        srt_path, _ = QFileDialog.getOpenFileName(
            self, "Attach SRT Subtitle File", str(get_settings().subtitles_dir), "SubRip Subtitles (*.srt)"
        )
        if not srt_path:
            return
        if self._model.mutate_project_properties("Attach SRT subtitles", lambda p: setattr(p, "subtitle_srt", Path(srt_path))):
            self._schedule_live_preview()

    def _apply_text_from_ui(self) -> None:
        if self._loading_ui or self._model is None or self._project is None:
            return
        tl = self._selected_timeline_item
        raw = self._current_raw_item()
        if tl is not None and tl.kind == "graphic" and raw is not None:
            def _upd_mg(obj) -> bool:
                obj.title = self.txt_title.text() or obj.title
                obj.subtitle = self.txt_subtitle.text()
                if self.txt_preset.currentText() in TYPOGRAPHY_PRESETS:
                    obj.preset = self.txt_preset.currentText()
                obj.font_family = self.txt_font.currentText().strip() or None
                obj.font_size = int(self.txt_size.value())
                obj.font_bold = self.txt_bold.isChecked()
                obj.box_enabled = self.txt_box.isChecked()
                obj.text_color_hex = self.txt_fg_btn.color_hex()
                obj.outline_color_hex = self.txt_out_btn.color_hex()
                obj.box_color_hex = self.txt_box_btn.color_hex() if self.txt_box.isChecked() else None
                obj.outline_thickness = self.txt_outline_w.value()
                obj.shadow_depth = self.txt_shadow_d.value()
                obj.position = self.txt_pos.currentText()
                obj.line_spacing = int(self.txt_line_sp.value())
                obj.letter_spacing = self.txt_letter_sp.value()
                obj.caption_style = self.txt_anim.currentText()
                obj.start_sec = max(0.0, self.txt_timing_offset.value())
                return True

            if self._model.mutate_item_properties("graphic", tl.item_id, "Edit Title / Graphic", _upd_mg):
                self._schedule_live_preview()
        else:
            def _upd_sub(p: CreativeProject) -> bool:
                st = p.subtitle_style
                if self.txt_preset.currentText() in STYLE_PRESETS:
                    st.preset = self.txt_preset.currentText()
                st.font_family = self.txt_font.currentText().strip() or None
                st.font_size = int(self.txt_size.value())
                st.font_bold = self.txt_bold.isChecked()
                st.font_italic = self.txt_italic.isChecked()
                st.box_enabled = self.txt_box.isChecked()
                st.text_color_hex = self.txt_fg_btn.color_hex()
                st.outline_color_hex = self.txt_out_btn.color_hex()
                st.box_color_hex = self.txt_box_btn.color_hex()
                st.outline_thickness = self.txt_outline_w.value()
                st.shadow_depth = self.txt_shadow_d.value()
                st.position = self.txt_pos.currentText()
                st.margin_v = int(self.txt_margin_v.value())
                st.line_spacing = int(self.txt_line_sp.value())
                st.letter_spacing = self.txt_letter_sp.value()
                st.animation_preset = self.txt_anim.currentText()
                st.time_offset_sec = self.txt_timing_offset.value()
                st.avoid_overlap = self.txt_avoid_overlap.isChecked()
                return True

            if self._model.mutate_project_properties("Edit Subtitle Styling", _upd_sub):
                self._schedule_live_preview()

    # ---- Keyframes Actions ----
    def _on_kf_row_selected(self) -> None:
        row = self.kf_table.currentRow()
        if row < 0:
            return
        t_item = self.kf_table.item(row, 0)
        v_item = self.kf_table.item(row, 1)
        if t_item and v_item:
            self.kf_time_spin.setValue(float(t_item.text()))
            self.kf_val_spin.setValue(float(v_item.text()))

    def _add_or_update_kf_from_ui(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        if self._model.set_keyframe(
            tl.kind, tl.item_id, self.kf_param_combo.currentText(), self.kf_time_spin.value(), self.kf_val_spin.value()
        ):
            self._schedule_live_preview()

    def _move_selected_kf(self) -> None:
        row = self.kf_table.currentRow()
        if row < 0 or self._model is None or self._selected_timeline_item is None:
            return
        old_t = float(self.kf_table.item(row, 0).text())
        tl = self._selected_timeline_item
        if self._model.move_keyframe(
            tl.kind, tl.item_id, self.kf_param_combo.currentText(), old_t, self.kf_time_spin.value()
        ):
            self._schedule_live_preview()

    def _remove_selected_kf(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        row = self.kf_table.currentRow()
        target_t = float(self.kf_table.item(row, 0).text()) if row >= 0 else self.kf_time_spin.value()
        tl = self._selected_timeline_item
        if self._model.remove_keyframe(tl.kind, tl.item_id, self.kf_param_combo.currentText(), target_t):
            self._schedule_live_preview()

    def _clear_param_kf(self) -> None:
        if self._model is None or self._selected_timeline_item is None:
            return
        tl = self._selected_timeline_item
        if self._model.clear_keyframes(tl.kind, tl.item_id, self.kf_param_combo.currentText()):
            self._schedule_live_preview()

    # ------------------------------------------------------------------
    # Metadata / Summary Readout (Backward-Compatible with 13A-13C)
    # ------------------------------------------------------------------
    def _render_summary(self) -> None:
        lines: list[str] = []
        tl_item = self._selected_timeline_item
        if tl_item is not None:
            lines.extend([
                "--- SELECTED TIMELINE ITEM ---",
                f"Label:          {tl_item.label} ({tl_item.kind} #{tl_item.item_id})",
                f"Track:          {tl_item.track_id} (Locked={tl_item.locked})",
                f"Timeline Span:  {tl_item.start_sec:.2f}s -> {tl_item.end_sec:.2f}s ({tl_item.duration_sec:.2f}s)",
                f"Source In/Out:  {tl_item.source_in_sec:.2f}s -> {tl_item.source_out_sec:.2f}s",
                f"Speed / Gain:   {tl_item.speed:.2f}x | Gain={tl_item.gain:.2f}",
                "",
            ])
        asset = self._selected_asset
        if asset is not None:
            size_mb = asset.file_size_bytes / (1024 * 1024)
            res = (
                f"{asset.display_width or asset.width}x{asset.display_height or asset.height}"
                if (asset.width or asset.display_width)
                else "N/A"
            )
            lines.extend([
                "--- SELECTED MEDIA METADATA ---",
                f"Filename:       {asset.file_name}",
                f"Type / Folder:  {asset.media_type} / {asset.folder}",
                f"File Size:      {size_mb:.2f} MB ({asset.file_size_bytes:,} B)",
                f"Duration:       {asset.duration_seconds:.2f} s",
                f"Resolution:     {res}",
                f"Frame Rate:     {asset.fps:.2f} fps" if asset.fps else "Frame Rate:     N/A",
                f"Video Codec:    {asset.video_codec or 'N/A'}",
                f"Audio Codec:    {asset.audio_codec or 'N/A'}",
                f"Audio Channels: {asset.audio_channels or 'N/A'} ({asset.audio_sample_rate or '-'} Hz)",
                f"Proxy Status:   {asset.proxy_status} (Prefer={asset.prefer_proxy})",
                f"Category:       {asset.category}",
                f"SHA-256:        {asset.sha256[:16]}..." if asset.sha256 else "SHA-256:        pending",
                "",
            ])

        project = self._project
        if project is None:
            if not lines:
                self.summary_box.setPlainText(
                    "No active project loaded.\n\n"
                    "Drop media into Media Bin or use File -> New / Open Project.\n"
                    "Select any imported clip to inspect full technical metadata."
                )
                return
        else:
            w, h = get_settings().resolve_canvas_dimensions(project.aspect_ratio, project.quality)
            lines.extend([
                "--- PROJECT TIMELINE ---",
                f"Project:         {project.project_name}",
                f"Approval Status: {project.approval_status}",
                f"Canvas:          {w} x {h} ({project.aspect_ratio}, {project.quality})",
                f"Frame Rate:      {project.fps:.2f} fps",
                f"Target Loudness: {project.target_lufs:.1f} LUFS",
                f"Color Preset:    {project.global_color_grade.preset or 'custom/neutral'}",
                f"Subtitle Style:  {project.subtitle_style.preset} ({project.subtitle_style.position})",
                f"Media Bin Count: {len(project.media_bin)}",
                f"Subtitle SRT:    {project.subtitle_srt.name if project.subtitle_srt else 'None'}",
                f"Video Clips:     {len(project.clips)}",
                f"Transitions:     {len(project.transitions)}",
                f"Motion Graphics: {len(project.motion_graphics)}",
                f"Overlays/B-Roll: {len(project.overlays)}",
                f"Audio Tracks:    {len(project.audio_tracks)}",
            ])
            if project.timeline_path:
                lines.append(f"File: {project.timeline_path}")

        self.summary_box.setPlainText("\n".join(lines))
