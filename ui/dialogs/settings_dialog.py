"""Application Settings dialog exposing hardware, Whisper, preview & Gemini safety controls."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config.runtime_paths import get_ffmpeg_availability, get_user_env_file
from config.settings import get_settings
from core.visual_analyzer import check_gemini_connectivity
from ui.app_state import StudioPreferences
from ui.components import GlideSelect, JellyRadio
from ui.theme import update_badge


class _ScrollFriendlyWheelFilter(QObject):
    """Prevent unfocused spinboxes from hijacking QScrollArea mouse-wheel scrolling."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, QWidget) and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)


class SettingsDialog(QDialog):
    """Edit persisted StudioPreferences inside a scrollable dialog with live Apply/Reset/Save."""

    settings_applied = Signal(object)  # Emits StudioPreferences on Apply

    def __init__(self, preferences: StudioPreferences, parent=None):
        super().__init__(parent)
        self.setWindowTitle("HYPERION — Settings & Hardware Preferences")
        self.setMinimumSize(520, 400)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(680, max(540, avail.width() - 80))
            target_h = min(660, max(440, avail.height() - 80))
        else:
            target_w, target_h = 660, 620
        self.resize(target_w, target_h)

        self._initial = preferences.model_copy(deep=True)
        self.engine_settings = get_settings()
        self._wheel_filter = _ScrollFriendlyWheelFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        # Pinned header
        hdr = QLabel("Studio Settings & Hardware Preferences")
        hdr.setObjectName("dialogTitle")
        sub = QLabel("Configure encoding, proxy playback, offline-first AI safety & external FFmpeg paths.")
        sub.setObjectName("mutedText")
        sub.setWordWrap(True)
        outer.addWidget(hdr)
        outer.addWidget(sub)

        # Scrollable settings container (keeps header and Save/Apply/Cancel reachable on every screen)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("settingsScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.scroll_content = QWidget()
        root = QVBoxLayout(self.scroll_content)
        root.setContentsMargins(2, 2, 10, 6)
        root.setSpacing(12)

        # Hardware & Preview Group
        hw_group = QGroupBox("Hardware Acceleration && Proxy Playback")
        hw_form = QFormLayout(hw_group)
        hw_form.setSpacing(8)

        nvenc_available = self.engine_settings.is_nvenc_available()
        self.nvenc_checkbox = QCheckBox("Use NVIDIA NVENC Hardware Encoding (h264_nvenc)")
        self.nvenc_checkbox.setChecked(preferences.enable_nvenc)
        nvenc_status = QLabel("Detected: NVIDIA NVENC Ready" if nvenc_available else "Detected: CPU Fallback Only")
        nvenc_status.setObjectName("badgeSuccess" if nvenc_available else "badgeWarning")
        hw_form.addRow(self.nvenc_checkbox, nvenc_status)

        self.nvenc_preset_combo = QComboBox()
        for preset in ("p1", "p2", "p3", "p4", "p5", "p6", "p7"):
            self.nvenc_preset_combo.addItem(f"{preset} ({'Fast' if preset in ('p1', 'p2') else 'Balanced' if preset == 'p4' else 'Quality' if preset in ('p6', 'p7') else 'Medium'})", preset)
        pidx = self.nvenc_preset_combo.findData(preferences.nvenc_preset)
        if pidx >= 0:
            self.nvenc_preset_combo.setCurrentIndex(pidx)
        self.nvenc_preset_select = GlideSelect.from_combo(
            self.nvenc_preset_combo,
            tags={"p1": "Fastest", "p2": "Fast", "p4": "Balanced", "p6": "High", "p7": "Best"},
            size="md",
            menu_width=220,
            aria_label="NVENC Preset",
        )
        hw_form.addRow("NVENC Preset:", self.nvenc_preset_select)

        self.preview_height_combo = QComboBox()
        self.preview_height_combo.addItem("360p (Ultra-Lightweight)", 360)
        self.preview_height_combo.addItem("480p (Recommended Proxy)", 480)
        self.preview_height_combo.addItem("720p (Sharp Laptop Monitor)", 720)
        ph_idx = self.preview_height_combo.findData(int(preferences.preview_height))
        if ph_idx >= 0:
            self.preview_height_combo.setCurrentIndex(ph_idx)
        else:
            self.preview_height_combo.setCurrentIndex(1)
        self.preview_height_combo.setVisible(False)
        self.preview_height_radio = JellyRadio(
            [
                {"value": "360", "label": "360p Lite"},
                {"value": "480", "label": "480p Proxy"},
                {"value": "720", "label": "720p Sharp"},
            ],
            default_value=str(int(self.preview_height_combo.currentData())),
            size="md",
            gap=5,
            aria_label="Proxy Preview Height",
        )
        self.preview_height_radio.changed.connect(
            lambda v, _i: self.preview_height_combo.setCurrentIndex(max(0, self.preview_height_combo.findData(int(v))))
        )
        hw_form.addRow("Proxy Preview Height:", self.preview_height_radio)

        self.autosave_spin = QSpinBox()
        self.autosave_spin.setRange(15, 600)
        self.autosave_spin.setSingleStep(15)
        self.autosave_spin.setValue(int(preferences.autosave_interval_sec))
        self.autosave_spin.setSuffix(" sec")
        self.autosave_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.autosave_spin.installEventFilter(self._wheel_filter)
        hw_form.addRow("Autosave Interval:", self.autosave_spin)
        self.nvenc_checkbox.toggled.connect(lambda en: self.nvenc_preset_select.setEnabled(bool(en)))
        self.nvenc_preset_select.setEnabled(self.nvenc_checkbox.isChecked())

        root.addWidget(hw_group)

        # AI & Speech Safety Group
        ai_group = QGroupBox("Speech Recognition && Gemini Cost Controls")
        ai_form = QFormLayout(ai_group)
        ai_form.setSpacing(8)

        self.whisper_model_combo = QComboBox()
        for m in ("tiny", "base", "small", "medium"):
            self.whisper_model_combo.addItem(m, m)
        widx = self.whisper_model_combo.findData(preferences.whisper_model)
        if widx >= 0:
            self.whisper_model_combo.setCurrentIndex(widx)
        self.whisper_model_select = GlideSelect.from_combo(
            self.whisper_model_combo,
            tags={"tiny": "Fastest", "base": "Balanced", "small": "Accurate", "medium": "Heavy"},
            size="md",
            menu_width=180,
            aria_label="Whisper Model",
        )
        ai_form.addRow("Whisper Model:", self.whisper_model_select)

        self.whisper_compute_combo = QComboBox()
        self.whisper_compute_combo.addItem("int8 (Lightweight CPU/RAM)", "int8")
        self.whisper_compute_combo.addItem("float16 (CUDA when available)", "float16")
        cidx = self.whisper_compute_combo.findData(preferences.whisper_compute_type)
        if cidx >= 0:
            self.whisper_compute_combo.setCurrentIndex(cidx)
        self.whisper_compute_combo.setVisible(False)
        self.whisper_compute_radio = JellyRadio(
            [
                {"value": "int8", "label": "INT8 (CPU/RAM)"},
                {"value": "float16", "label": "FP16 (CUDA)"},
            ],
            default_value=str(self.whisper_compute_combo.currentData()),
            size="md",
            gap=5,
            aria_label="Whisper Compute Type",
        )
        self.whisper_compute_radio.changed.connect(
            lambda v, _i: self.whisper_compute_combo.setCurrentIndex(max(0, self.whisper_compute_combo.findData(v)))
        )
        ai_form.addRow("Whisper Compute Type:", self.whisper_compute_radio)

        self.key_lbl = QLabel("")
        self.key_lbl.setWordWrap(True)
        ai_form.addRow("API Key Status:", self.key_lbl)

        self.gemini_allow_checkbox = QCheckBox(
            "Explicitly Allow Live Gemini API Calls (Off by default — offline fallback active when unchecked)"
        )
        self.gemini_allow_checkbox.setChecked(bool(preferences.gemini_allow_api))
        self.gemini_allow_checkbox.toggled.connect(lambda _v: self._refresh_gemini_status_label())
        ai_form.addRow(self.gemini_allow_checkbox)

        self.gemini_model_combo = QComboBox()
        models = [self.engine_settings.gemini_model, *self.engine_settings.gemini_fallback_models]
        seen = set()
        for mod in models:
            if mod not in seen:
                seen.add(mod)
                self.gemini_model_combo.addItem(mod, mod)
        gidx = self.gemini_model_combo.findData(preferences.gemini_model)
        if gidx >= 0:
            self.gemini_model_combo.setCurrentIndex(gidx)
        self.gemini_model_select = GlideSelect.from_combo(
            self.gemini_model_combo,
            size="md",
            menu_width=240,
            aria_label="Gemini Model",
        )
        ai_form.addRow("Gemini Model:", self.gemini_model_select)

        self.gemini_limit_spin = QSpinBox()
        self.gemini_limit_spin.setRange(1, 50)
        self.gemini_limit_spin.setValue(int(preferences.gemini_daily_call_limit))
        self.gemini_limit_spin.setSuffix(" calls/day")
        self.gemini_limit_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.gemini_limit_spin.installEventFilter(self._wheel_filter)
        self.gemini_limit_spin.valueChanged.connect(lambda _v: self._refresh_gemini_status_label())
        ai_form.addRow("Free-Tier Daily Cap:", self.gemini_limit_spin)

        root.addWidget(ai_group)

        # Workspace Defaults Group
        ws_group = QGroupBox("New Project Defaults")
        ws_form = QFormLayout(ws_group)
        ws_form.setSpacing(8)

        self.aspect_default_combo = QComboBox()
        self.aspect_default_combo.addItem("16:9 Widescreen", "16:9")
        self.aspect_default_combo.addItem("9:16 Vertical Shorts/Reels", "9:16")
        aidx = self.aspect_default_combo.findData(preferences.default_aspect_ratio)
        if aidx >= 0:
            self.aspect_default_combo.setCurrentIndex(aidx)
        self.aspect_default_select = GlideSelect.from_combo(
            self.aspect_default_combo,
            tags={"16:9": "Landscape", "9:16": "Shorts/Reels"},
            size="md",
            menu_width=220,
            aria_label="Default Aspect Ratio",
        )
        ws_form.addRow("Default Aspect Ratio:", self.aspect_default_select)

        self.quality_default_combo = QComboBox()
        self.quality_default_combo.addItem("preview (480p)", "preview")
        self.quality_default_combo.addItem("720p", "720p")
        self.quality_default_combo.addItem("1080p", "1080p")
        self.quality_default_combo.addItem("4k", "4k")
        qidx = self.quality_default_combo.findData(preferences.default_quality)
        if qidx >= 0:
            self.quality_default_combo.setCurrentIndex(qidx)
        self.quality_default_select = GlideSelect.from_combo(
            self.quality_default_combo,
            tags={"preview": "Draft", "720p": "HD", "1080p": "Full HD", "4k": "UHD"},
            size="md",
            menu_width=200,
            aria_label="Default Export Quality",
        )
        ws_form.addRow("Default Export Quality:", self.quality_default_select)

        self.autosave_retention_spin = QSpinBox()
        self.autosave_retention_spin.setRange(2, 50)
        self.autosave_retention_spin.setValue(int(preferences.autosave_retention))
        self.autosave_retention_spin.setSuffix(" snapshots")
        self.autosave_retention_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.autosave_retention_spin.installEventFilter(self._wheel_filter)
        ws_form.addRow("Autosave Retention Limit:", self.autosave_retention_spin)

        auto_row = QHBoxLayout()
        self.autosave_dir_edit = QLineEdit(preferences.autosave_dir or "")
        self.autosave_dir_edit.setPlaceholderText(str(self.engine_settings.projects_dir / ".recovery"))
        auto_browse = QPushButton("Browse...")
        auto_browse.clicked.connect(lambda: self._browse_dir(self.autosave_dir_edit, "Select Autosave Recovery Folder"))
        auto_row.addWidget(self.autosave_dir_edit, 1)
        auto_row.addWidget(auto_browse)
        ws_form.addRow("Autosave Recovery Folder:", auto_row)

        exp_row = QHBoxLayout()
        self.exports_dir_edit = QLineEdit(preferences.default_exports_dir or "")
        self.exports_dir_edit.setPlaceholderText(str(self.engine_settings.exports_dir))
        exp_browse = QPushButton("Browse...")
        exp_browse.clicked.connect(lambda: self._browse_dir(self.exports_dir_edit, "Select Default Exports Folder"))
        exp_row.addWidget(self.exports_dir_edit, 1)
        exp_row.addWidget(exp_browse)
        ws_form.addRow("Default Export Directory:", exp_row)

        root.addWidget(ws_group)

        # External FFmpeg / FFprobe Group (Phase 14B)
        ff_group = QGroupBox("External FFmpeg && FFprobe Binaries (Required for Media Import/Render)")
        ff_form = QFormLayout(ff_group)
        ff_form.setSpacing(8)

        avail = get_ffmpeg_availability()
        self.ffmpeg_status_lbl = QLabel(avail["message"])
        self.ffmpeg_status_lbl.setWordWrap(True)
        self.ffmpeg_status_lbl.setObjectName("badgeSuccess" if avail["both_available"] else "badgeWarning")
        ff_form.addRow("Current Binary Status:", self.ffmpeg_status_lbl)

        ff_row = QHBoxLayout()
        self.ffmpeg_path_edit = QLineEdit(preferences.external_ffmpeg_path or "")
        self.ffmpeg_path_edit.setPlaceholderText(avail["ffmpeg_path"] or "Auto-detect PATH or select ffmpeg.exe")
        self.ffmpeg_path_edit.textChanged.connect(lambda _t: self._refresh_ffmpeg_status_label())
        ff_browse = QPushButton("Browse...")
        ff_browse.clicked.connect(self._browse_ffmpeg_exe)
        ff_row.addWidget(self.ffmpeg_path_edit, 1)
        ff_row.addWidget(ff_browse)
        ff_form.addRow("External ffmpeg.exe:", ff_row)

        fp_row = QHBoxLayout()
        self.ffprobe_path_edit = QLineEdit(preferences.external_ffprobe_path or "")
        self.ffprobe_path_edit.setPlaceholderText(avail["ffprobe_path"] or "Auto-detect sibling/PATH ffprobe.exe")
        self.ffprobe_path_edit.textChanged.connect(lambda _t: self._refresh_ffmpeg_status_label())
        fp_browse = QPushButton("Browse...")
        fp_browse.clicked.connect(self._browse_ffprobe_exe)
        fp_row.addWidget(self.ffprobe_path_edit, 1)
        fp_row.addWidget(fp_browse)
        ff_form.addRow("External ffprobe.exe:", fp_row)

        ff_note = QLabel(
            "Portable builds exclude GPLv3 FFmpeg binaries by default. "
            "Point to your local FFmpeg installation (e.g., C:\\ffmpeg\\bin\\ffmpeg.exe) to enable full decoding and encoding."
        )
        ff_note.setWordWrap(True)
        ff_form.addRow(ff_note)

        root.addWidget(ff_group)
        root.addStretch(1)

        self.scroll_area.setWidget(self.scroll_content)
        outer.addWidget(self.scroll_area, 1)

        # Pinned footer controls (always accessible at 1366x768, 1600x900, 1920x1080)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.RestoreDefaults
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        self.save_btn = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.save_btn.setText("Save")
        self.save_btn.setObjectName("primaryButton")
        self.apply_btn = self.button_box.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_btn.setObjectName("cyprusButton")
        self.reset_btn = self.button_box.button(QDialogButtonBox.StandardButton.RestoreDefaults)
        self.reset_btn.setText("Reset Defaults")
        self.reset_btn.setObjectName("ghostButton")

        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.apply_btn.clicked.connect(self.apply_changes)
        self.reset_btn.clicked.connect(self.reset_to_defaults)
        outer.addWidget(self.button_box)

        self._refresh_gemini_status_label()
        self._refresh_ffmpeg_status_label()

    def _refresh_gemini_status_label(self) -> None:
        env_hint = str(get_user_env_file()) if self.engine_settings.packaged_mode else ".env"
        allow_api = self.gemini_allow_checkbox.isChecked()
        cap = int(self.gemini_limit_spin.value())
        gem = check_gemini_connectivity(probe_live=False, allow_api=allow_api)
        mode_hint = "Live Opt-In Enabled" if (allow_api and gem["key_configured"]) else "Offline Safe"
        self.key_lbl.setText(
            f"GEMINI_API_KEY: {'Configured (masked)' if gem['key_configured'] else 'Not configured'} "
            f"[{env_hint}] | {mode_hint} | Daily Quota: {gem['daily_calls_used']}/{cap}"
        )
        update_badge(self.key_lbl, self.key_lbl.text(), "success" if (allow_api and gem["key_configured"]) else ("info" if gem["key_configured"] else "warning"))

    def _refresh_ffmpeg_status_label(self) -> None:
        ff_raw = self.ffmpeg_path_edit.text().strip()
        fp_raw = self.ffprobe_path_edit.text().strip()
        if ff_raw or fp_raw:
            ff_ok = (not ff_raw) or Path(ff_raw).is_file()
            fp_ok = (not fp_raw) or Path(fp_raw).is_file()
            if ff_ok and fp_ok:
                msg = f"Custom path ready: {Path(ff_raw).name if ff_raw else 'PATH ffmpeg'} / {Path(fp_raw).name if fp_raw else 'auto ffprobe'}"
                update_badge(self.ffmpeg_status_lbl, msg, "success")
            else:
                bad = []
                if not ff_ok:
                    bad.append("ffmpeg path not found")
                if not fp_ok:
                    bad.append("ffprobe path not found")
                update_badge(self.ffmpeg_status_lbl, "Warning: " + ", ".join(bad), "danger")
            return
        avail = get_ffmpeg_availability()
        update_badge(self.ffmpeg_status_lbl, avail["message"], "success" if avail["both_available"] else "warning")

    def apply_changes(self) -> StudioPreferences:
        """Emit current preferences so caller persists & applies immediately without closing."""
        prefs = self.build_preferences()
        self._initial = prefs.model_copy(deep=True)
        self.settings_applied.emit(prefs)
        self._refresh_gemini_status_label()
        self._refresh_ffmpeg_status_label()
        return prefs

    def reset_to_defaults(self) -> None:
        """Reset visible dialog fields to factory StudioPreferences defaults (save/apply to persist)."""
        d = StudioPreferences()
        self.nvenc_checkbox.setChecked(d.enable_nvenc)
        self.nvenc_preset_combo.setCurrentIndex(max(0, self.nvenc_preset_combo.findData(d.nvenc_preset)))
        self.preview_height_combo.setCurrentIndex(max(0, self.preview_height_combo.findData(int(d.preview_height))))
        self.preview_height_radio.set_value(str(int(d.preview_height)), emit_signal=False, animate=False)
        self.autosave_spin.setValue(int(d.autosave_interval_sec))
        self.whisper_model_combo.setCurrentIndex(max(0, self.whisper_model_combo.findData(d.whisper_model)))
        self.whisper_compute_combo.setCurrentIndex(max(0, self.whisper_compute_combo.findData(d.whisper_compute_type)))
        self.whisper_compute_radio.set_value(str(d.whisper_compute_type), emit_signal=False, animate=False)
        self.gemini_allow_checkbox.setChecked(bool(d.gemini_allow_api))
        self.gemini_model_combo.setCurrentIndex(max(0, self.gemini_model_combo.findData(d.gemini_model)))
        self.gemini_limit_spin.setValue(int(d.gemini_daily_call_limit))
        self.aspect_default_combo.setCurrentIndex(max(0, self.aspect_default_combo.findData(d.default_aspect_ratio)))
        self.quality_default_combo.setCurrentIndex(max(0, self.quality_default_combo.findData(d.default_quality)))
        self.autosave_retention_spin.setValue(int(d.autosave_retention))
        self.autosave_dir_edit.clear()
        self.exports_dir_edit.clear()
        self.ffmpeg_path_edit.clear()
        self.ffprobe_path_edit.clear()
        self._refresh_gemini_status_label()
        self._refresh_ffmpeg_status_label()

    def _browse_dir(self, target_edit: QLineEdit, title: str) -> None:
        chosen = QFileDialog.getExistingDirectory(self, title, target_edit.text() or str(self.engine_settings.output_dir))
        if chosen:
            target_edit.setText(chosen)

    def _browse_ffmpeg_exe(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Locate External ffmpeg.exe",
            self.ffmpeg_path_edit.text() or "C:\\",
            "FFmpeg Binary (ffmpeg.exe ffmpeg);;Executables (*.exe);;All Files (*.*)",
        )
        if chosen:
            p = Path(chosen)
            self.ffmpeg_path_edit.setText(str(p))
            sibling_probe = p.parent / ("ffprobe.exe" if p.suffix.lower() == ".exe" else "ffprobe")
            if sibling_probe.is_file() and not self.ffprobe_path_edit.text().strip():
                self.ffprobe_path_edit.setText(str(sibling_probe))

    def _browse_ffprobe_exe(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Locate External ffprobe.exe",
            self.ffprobe_path_edit.text() or "C:\\",
            "FFprobe Binary (ffprobe.exe ffprobe);;Executables (*.exe);;All Files (*.*)",
        )
        if chosen:
            self.ffprobe_path_edit.setText(chosen)

    def build_preferences(self) -> StudioPreferences:
        return StudioPreferences(
            enable_nvenc=self.nvenc_checkbox.isChecked(),
            nvenc_preset=str(self.nvenc_preset_combo.currentData()),
            whisper_model=str(self.whisper_model_combo.currentData()),
            whisper_compute_type=str(self.whisper_compute_combo.currentData()),
            gemini_allow_api=self.gemini_allow_checkbox.isChecked(),
            gemini_model=str(self.gemini_model_combo.currentData()),
            gemini_daily_call_limit=int(self.gemini_limit_spin.value()),
            default_aspect_ratio=str(self.aspect_default_combo.currentData()),
            default_quality=str(self.quality_default_combo.currentData()),
            preview_height=int(self.preview_height_combo.currentData()),
            autosave_interval_sec=int(self.autosave_spin.value()),
            autosave_dir=self.autosave_dir_edit.text().strip() or None,
            autosave_retention=int(self.autosave_retention_spin.value()),
            default_exports_dir=self.exports_dir_edit.text().strip() or None,
            external_ffmpeg_path=self.ffmpeg_path_edit.text().strip() or None,
            external_ffprobe_path=self.ffprobe_path_edit.text().strip() or None,
            recent_projects=list(self._initial.recent_projects),
            last_opened_project=self._initial.last_opened_project,
            window_geometry_b64=self._initial.window_geometry_b64,
            window_state_b64=self._initial.window_state_b64,
        )
