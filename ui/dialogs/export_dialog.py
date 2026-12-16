"""
Phase 13F — Professional Export Settings Dialog.
Exposes presets, 720p/1080p/4K/custom resolutions, 16:9/9:16/custom aspect ratios,
H.264/H.265 NVENC + CPU fallback, audio options, validation & explicit approval gates.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from config.settings import get_settings
from core.creative_timeline import CreativeProject
from core.export_manager import (
    EXPORT_PRESETS,
    ExportConfig,
    validate_export_config,
)
from ui.app_state import StudioPreferences
from ui.components import GlideSelect, JellyRadio
from ui.theme import CONTROL_H, SPACING


class ExportDialog(QDialog):
    """Configure, validate, and approve final renders before queueing."""

    def __init__(
        self,
        project: CreativeProject,
        preferences: Optional[StudioPreferences] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.project = project
        self.preferences = preferences
        self.settings = get_settings()
        self.result_config: Optional[ExportConfig] = None
        self.result_mode: str = "queue"   # "queue" | "now"
        self.result_approved: bool = False

        self.setWindowTitle(f"HYPERION Export — {project.project_name}")
        self.setMinimumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel(f"Export — {project.project_name}")
        hdr.setObjectName("dialogTitle")
        sub = QLabel("Validate format, codec, loudness & explicit approval before queueing.")
        sub.setObjectName("mutedText")
        root.addWidget(hdr)
        root.addWidget(sub)

        # Preset Bar
        preset_group = QGroupBox("Export Preset && Destination")
        preset_form = QFormLayout(preset_group)
        preset_form.setSpacing(8)

        self.preset_combo = QComboBox()
        for name in EXPORT_PRESETS:
            self.preset_combo.addItem(name, name)
        preset_tags = {}
        for name, d in EXPORT_PRESETS.items():
            q = str(d.get("quality", "")).strip()
            ar = str(d.get("aspect_ratio", "")).strip()
            if q.lower() == "custom" or ar.lower() == "custom":
                preset_tags[name] = "Custom"
            elif q.lower() == "4k":
                preset_tags[name] = f"4K • {ar}" if ar else "4K"
            else:
                preset_tags[name] = f"{q} • {ar}".strip(" •")
        self.preset_select = GlideSelect.from_combo(
            self.preset_combo,
            tags=preset_tags,
            size="md",
            menu_width=240,
            aria_label="Export Preset",
        )
        preset_form.addRow("Preset:", self.preset_select)

        default_dir = (
            preferences.effective_exports_dir()
            if preferences
            else self.settings.exports_dir
        )
        dir_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit(str(default_dir))
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_output_dir)
        dir_row.addWidget(self.output_dir_edit, 1)
        dir_row.addWidget(browse_btn)
        preset_form.addRow("Export Folder:", dir_row)

        self.filename_edit = QLineEdit()
        self.overwrite_checkbox = QCheckBox("Overwrite existing file if name exists")
        self.overwrite_checkbox.setChecked(False)
        preset_form.addRow("Output Filename:", self.filename_edit)
        preset_form.addRow("", self.overwrite_checkbox)
        root.addWidget(preset_group)

        # Video Settings
        vid_group = QGroupBox("Video Encoding && Format")
        vid_form = QFormLayout(vid_group)
        vid_form.setSpacing(8)

        self.aspect_combo = QComboBox()
        self.aspect_combo.addItem("16:9 Widescreen", "16:9")
        self.aspect_combo.addItem("9:16 Vertical (Shorts / Reels)", "9:16")
        self.aspect_combo.addItem("Custom Aspect Ratio", "custom")
        self.aspect_combo.setVisible(False)
        self.aspect_radio = JellyRadio(
            [
                {"value": "16:9", "label": "16:9 Wide"},
                {"value": "9:16", "label": "9:16 Vertical"},
                {"value": "custom", "label": "Custom"},
            ],
            default_value="16:9",
            size="md",
            gap=5,
            aria_label="Export Aspect Ratio",
        )
        vid_form.addRow("Aspect Ratio:", self.aspect_radio)

        self.quality_combo = QComboBox()
        self.quality_combo.addItem("720p HD", "720p")
        self.quality_combo.addItem("1080p Full HD", "1080p")
        self.quality_combo.addItem("4K Ultra HD", "4k")
        self.quality_combo.addItem("Custom Resolution", "custom")
        self.quality_combo.addItem("480p Fast Preview", "preview")
        self.quality_combo.setVisible(False)
        self.quality_radio = JellyRadio(
            [
                {"value": "preview", "label": "480p"},
                {"value": "720p", "label": "720p"},
                {"value": "1080p", "label": "1080p"},
                {"value": "4k", "label": "4K UHD"},
                {"value": "custom", "label": "Custom"},
            ],
            default_value="1080p",
            size="md",
            gap=5,
            aria_label="Export Resolution Tier",
        )
        vid_form.addRow("Resolution Tier:", self.quality_radio)

        dim_row = QHBoxLayout()
        self.custom_w_spin = QSpinBox()
        self.custom_w_spin.setRange(64, 7680)
        self.custom_w_spin.setSingleStep(2)
        self.custom_w_spin.setValue(1920)
        self.custom_h_spin = QSpinBox()
        self.custom_h_spin.setRange(64, 7680)
        self.custom_h_spin.setSingleStep(2)
        self.custom_h_spin.setValue(1080)
        dim_row.addWidget(QLabel("W:"))
        dim_row.addWidget(self.custom_w_spin)
        dim_row.addWidget(QLabel("H:"))
        dim_row.addWidget(self.custom_h_spin)
        dim_row.addStretch(1)
        vid_form.addRow("Canvas Size (px):", dim_row)

        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(12.0, 120.0)
        self.fps_spin.setDecimals(2)
        self.fps_spin.setValue(float(project.fps or 30.0))
        vid_form.addRow("Frame Rate (FPS):", self.fps_spin)

        codec_row = QHBoxLayout()
        self.codec_combo = QComboBox()
        self.codec_combo.addItem("H.264 / AVC (MP4 Universal)", "h264")
        hevc_ok = self.settings.is_hevc_nvenc_available() or self.settings.is_encoder_available("libx265")
        self.codec_combo.addItem(
            "H.265 / HEVC" + (" (Supported)" if hevc_ok else " (Fallback H.264)"),
            "h265",
        )
        self.codec_select = GlideSelect.from_combo(
            self.codec_combo,
            tags={"h264": "Universal", "h265": "HEVC" if hevc_ok else "Fallback"},
            size="md",
            menu_width=240,
            aria_label="Video Codec",
        )
        self.nvenc_checkbox = QCheckBox("Use NVIDIA NVENC Hardware Encoder")
        nv_ok = self.settings.is_nvenc_available()
        self.nvenc_checkbox.setChecked(bool(nv_ok and (preferences.enable_nvenc if preferences else True)))
        codec_row.addWidget(self.codec_select, 1)
        codec_row.addWidget(self.nvenc_checkbox)
        vid_form.addRow("Video Codec:", codec_row)

        rate_row = QHBoxLayout()
        rate_row.setSpacing(SPACING["sm"])
        self.encoder_preset_combo = QComboBox()
        for p in ("p1", "p2", "p3", "p4", "p5", "p6", "p7", "fast", "medium", "slow"):
            self.encoder_preset_combo.addItem(p, p)
        self.encoder_preset_combo.setCurrentText((preferences.nvenc_preset if preferences else None) or "p4")
        self.encoder_preset_select = GlideSelect.from_combo(
            self.encoder_preset_combo,
            tags={"p1": "Fastest", "p4": "Balanced", "p7": "Best", "fast": "CPU", "medium": "CPU", "slow": "CPU"},
            size="md",
            menu_width=150,
            aria_label="Encoder Preset",
        )
        self.encoder_preset_select.setFixedWidth(84)

        self.rate_mode_combo = QComboBox()
        self.rate_mode_combo.addItem("Constant Quality (CQ / CRF)", "cq")
        self.rate_mode_combo.addItem("Target Bitrate (kbps)", "bitrate")
        self.rate_mode_select = GlideSelect.from_combo(
            self.rate_mode_combo,
            tags={"cq": "Quality", "bitrate": "CBR/VBR"},
            size="md",
            menu_width=210,
            aria_label="Rate Control Mode",
        )

        self.cq_spin = QSpinBox()
        self.cq_spin.setRange(12, 35)
        self.cq_spin.setValue(19)
        self.bitrate_spin = QSpinBox()
        self.bitrate_spin.setRange(1000, 80000)
        self.bitrate_spin.setSingleStep(500)
        self.bitrate_spin.setValue(12000)
        self.bitrate_spin.setSuffix(" kbps")
        self.bitrate_spin.setEnabled(False)

        rate_row.addWidget(QLabel("Preset:"))
        rate_row.addWidget(self.encoder_preset_select)
        rate_row.addWidget(self.rate_mode_select, 1)
        rate_row.addWidget(self.cq_spin)
        rate_row.addWidget(self.bitrate_spin)
        vid_form.addRow("Quality / Rate:", rate_row)

        self.allow_upscale_checkbox = QCheckBox(
            "Allow Upscaling Above Source Resolution (disabled by default to protect sharpness)"
        )
        self.allow_upscale_checkbox.setChecked(False)
        vid_form.addRow("", self.allow_upscale_checkbox)
        root.addWidget(vid_group)

        # Audio Settings
        aud_group = QGroupBox("Audio Mastering && Format")
        aud_form = QFormLayout(aud_group)
        aud_form.setSpacing(8)

        aud_row = QHBoxLayout()
        self.audio_codec_combo = QComboBox()
        self.audio_codec_combo.addItem("AAC (MP4 Standard)", "aac")
        self.audio_codec_combo.addItem("WAV PCM (MOV Master)", "wav")

        self.audio_bitrate_combo = QComboBox()
        for b in ("128k", "192k", "256k", "320k"):
            self.audio_bitrate_combo.addItem(b, b)
        self.audio_bitrate_combo.setCurrentText("192k")

        self.sample_rate_combo = QComboBox()
        self.sample_rate_combo.addItem("48000 Hz (Video Standard)", 48000)
        self.sample_rate_combo.addItem("44100 Hz (CD Standard)", 44100)

        self.channels_combo = QComboBox()
        self.channels_combo.addItem("Stereo (2 ch)", 2)
        self.channels_combo.addItem("Mono (1 ch)", 1)

        self.audio_codec_select = GlideSelect.from_combo(self.audio_codec_combo, tags={"aac": "Lossy", "wav": "PCM"}, size="md", menu_width=180, aria_label="Audio Codec")
        self.audio_bitrate_select = GlideSelect.from_combo(self.audio_bitrate_combo, size="md", menu_width=110, aria_label="Audio Bitrate")
        self.audio_bitrate_select.setFixedWidth(84)
        self.sample_rate_select = GlideSelect.from_combo(self.sample_rate_combo, tags={"48000": "Video", "44100": "Audio"}, size="md", menu_width=190, aria_label="Audio Sample Rate")
        self.channels_select = GlideSelect.from_combo(self.channels_combo, tags={"2": "2.0", "1": "1.0"}, size="md", menu_width=140, aria_label="Audio Channels")

        aud_row.setSpacing(SPACING["sm"])
        aud_row.addWidget(self.audio_codec_select, 1)
        aud_row.addWidget(self.audio_bitrate_select)
        aud_row.addWidget(self.sample_rate_select, 1)
        aud_row.addWidget(self.channels_select)
        aud_form.addRow("Audio Stream:", aud_row)

        self.loudnorm_checkbox = QCheckBox(f"Apply EBU R128 Loudness Normalization ({project.target_lufs:.1f} LUFS)")
        self.loudnorm_checkbox.setChecked(True)
        aud_form.addRow("", self.loudnorm_checkbox)
        root.addWidget(aud_group)

        # Validation + Explicit Approval
        self.validation_label = QLabel()
        self.validation_label.setWordWrap(True)
        root.addWidget(self.validation_label)

        self.approval_checkbox = QCheckBox(
            "Explicit Approval: I have verified the timeline/preview and approve final high-resolution rendering."
        )
        self.approval_checkbox.setChecked(project.approval_status in ("APPROVED", "RENDERED"))
        root.addWidget(self.approval_checkbox)

        # Actions
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("ghostButton")
        self.enqueue_btn = QPushButton("Add to Render Queue")
        self.enqueue_btn.setObjectName("cyprusButton")
        self.export_now_btn = QPushButton("Export Now")
        self.export_now_btn.setObjectName("primaryButton")
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.enqueue_btn)
        btn_row.addWidget(self.export_now_btn)
        root.addLayout(btn_row)

        # Wire Signals
        self.preset_combo.currentTextChanged.connect(self._apply_selected_preset)
        self.aspect_radio.changed.connect(
            lambda v, _i: self.aspect_combo.setCurrentIndex(max(0, self.aspect_combo.findData(v)))
        )
        self.quality_radio.changed.connect(
            lambda v, _i: self.quality_combo.setCurrentIndex(max(0, self.quality_combo.findData(v)))
        )
        self.aspect_combo.currentIndexChanged.connect(self._on_aspect_combo_sync)
        self.quality_combo.currentIndexChanged.connect(self._on_quality_combo_sync)
        self.custom_w_spin.valueChanged.connect(self._refresh_validation_and_filename)
        self.custom_h_spin.valueChanged.connect(self._refresh_validation_and_filename)
        self.codec_combo.currentIndexChanged.connect(self._refresh_validation_and_filename)
        self.nvenc_checkbox.toggled.connect(self._refresh_validation_and_filename)
        self.rate_mode_combo.currentIndexChanged.connect(self._on_rate_mode_changed)
        self.allow_upscale_checkbox.toggled.connect(self._refresh_validation_and_filename)
        self.audio_codec_combo.currentIndexChanged.connect(self._on_audio_codec_changed)
        self.output_dir_edit.textChanged.connect(self._refresh_validation_and_filename)

        self.cancel_btn.clicked.connect(self.reject)
        self.enqueue_btn.clicked.connect(lambda: self._submit("queue"))
        self.export_now_btn.clicked.connect(lambda: self._submit("now"))

        # Initialize matching active project defaults
        if project.aspect_ratio == "9:16":
            self.preset_combo.setCurrentText("Instagram Reels")
        else:
            self.preset_combo.setCurrentText("YouTube 1080p")
        self._apply_selected_preset(self.preset_combo.currentText())

    def _browse_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Export Directory", self.output_dir_edit.text())
        if chosen:
            self.output_dir_edit.setText(chosen)

    def _apply_selected_preset(self, preset_name: str) -> None:
        data = EXPORT_PRESETS.get(preset_name)
        if not data:
            return
        self.blockSignals(True)
        for combo, val in (
            (self.aspect_combo, data["aspect_ratio"]),
            (self.quality_combo, data["quality"]),
            (self.codec_combo, data["video_codec"]),
            (self.audio_codec_combo, data["audio_codec"]),
            (self.audio_bitrate_combo, data["audio_bitrate"]),
            (self.sample_rate_combo, data["sample_rate"]),
        ):
            idx = combo.findData(val)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self.fps_spin.setValue(float(data.get("fps", 30.0)))
        self.cq_spin.setValue(int(data.get("cq", 20)))
        self.blockSignals(False)
        self.aspect_radio.set_value(str(self.aspect_combo.currentData()), emit_signal=False, animate=False)
        self.quality_radio.set_value(str(self.quality_combo.currentData()), emit_signal=False, animate=False)
        self._sync_dimensions_from_tier()
        self._on_audio_codec_changed()

    def _on_aspect_combo_sync(self) -> None:
        self.aspect_radio.set_value(str(self.aspect_combo.currentData()), emit_signal=False, animate=False)
        self._sync_dimensions_from_tier()

    def _on_quality_combo_sync(self) -> None:
        self.quality_radio.set_value(str(self.quality_combo.currentData()), emit_signal=False, animate=False)
        self._sync_dimensions_from_tier()

    def _sync_dimensions_from_tier(self) -> None:
        q = str(self.quality_combo.currentData())
        a = str(self.aspect_combo.currentData())
        is_custom = q == "custom" or a == "custom"
        self.custom_w_spin.setEnabled(is_custom)
        self.custom_h_spin.setEnabled(is_custom)
        if not is_custom:
            w, h = self.settings.resolve_canvas_dimensions(a, q)
            self.custom_w_spin.blockSignals(True)
            self.custom_h_spin.blockSignals(True)
            self.custom_w_spin.setValue(w)
            self.custom_h_spin.setValue(h)
            self.custom_w_spin.blockSignals(False)
            self.custom_h_spin.blockSignals(False)
        self._refresh_validation_and_filename()

    def _on_rate_mode_changed(self) -> None:
        is_cq = self.rate_mode_combo.currentData() == "cq"
        self.cq_spin.setEnabled(is_cq)
        self.bitrate_spin.setEnabled(not is_cq)

    def _on_audio_codec_changed(self) -> None:
        is_wav = self.audio_codec_combo.currentData() == "wav"
        self.audio_bitrate_combo.setEnabled(not is_wav)
        if hasattr(self, "audio_bitrate_select"):
            self.audio_bitrate_select.setEnabled(not is_wav)
        self._refresh_validation_and_filename()

    def _refresh_validation_and_filename(self) -> None:
        cfg = self.build_export_config(use_typed_filename=False)
        w, h = cfg.resolve_dimensions()
        ext = ".mov" if cfg.audio_codec == "wav" else ".mp4"
        default_name = f"{self.project.project_name}_{w}x{h}_{cfg.quality}_{cfg.video_codec}{ext}"
        cur_name = self.filename_edit.text().strip()
        if not cur_name or cur_name.startswith(self.project.project_name):
            self.filename_edit.setText(default_name)

        ok, warnings, errors = validate_export_config(self.project, cfg)
        if errors:
            self.validation_label.setText("BLOCKED: " + " | ".join(errors))
            self.validation_label.setObjectName("badgeWarning")
        elif warnings:
            self.validation_label.setText("READY (Note: " + " | ".join(warnings) + ")")
            self.validation_label.setObjectName("badgeInfo")
        else:
            self.validation_label.setText(f"READY: Validated {w}x{h} @ {cfg.fps:.2f}fps ({cfg.video_codec.upper()})")
            self.validation_label.setObjectName("badgeSuccess")
        self.validation_label.style().unpolish(self.validation_label)
        self.validation_label.style().polish(self.validation_label)
        self.enqueue_btn.setEnabled(ok)
        self.export_now_btn.setEnabled(ok)

    def build_export_config(self, use_typed_filename: bool = True) -> ExportConfig:
        q = str(self.quality_combo.currentData())
        a = str(self.aspect_combo.currentData())
        is_cq = self.rate_mode_combo.currentData() == "cq"
        out_dir_text = self.output_dir_edit.text().strip()
        typed_name = self.filename_edit.text().strip() if use_typed_filename else ""
        return ExportConfig(
            preset_name=self.preset_combo.currentText(),
            aspect_ratio=a,
            quality=q,
            custom_width=int(self.custom_w_spin.value()) if (q == "custom" or a == "custom") else None,
            custom_height=int(self.custom_h_spin.value()) if (q == "custom" or a == "custom") else None,
            fps=float(self.fps_spin.value()),
            video_codec=str(self.codec_combo.currentData()),
            prefer_nvenc=self.nvenc_checkbox.isChecked(),
            encoder_preset=str(self.encoder_preset_combo.currentData()),
            cq=int(self.cq_spin.value()) if is_cq else None,
            video_bitrate_kbps=None if is_cq else int(self.bitrate_spin.value()),
            audio_codec=str(self.audio_codec_combo.currentData()),
            audio_bitrate=str(self.audio_bitrate_combo.currentData()),
            sample_rate=int(self.sample_rate_combo.currentData()),
            channels=int(self.channels_combo.currentData()),
            loudness_normalize=self.loudnorm_checkbox.isChecked(),
            allow_upscale=self.allow_upscale_checkbox.isChecked(),
            output_dir=Path(out_dir_text) if out_dir_text else self.settings.exports_dir,
            filename=typed_name or None,
            overwrite=self.overwrite_checkbox.isChecked(),
        )

    def _submit(self, mode: str) -> None:
        cfg = self.build_export_config()
        ok, _warns, errs = validate_export_config(self.project, cfg)
        if not ok:
            QMessageBox.warning(self, "Invalid Export Settings", "\n".join(errs))
            return
        if cfg.quality != "preview" and not self.approval_checkbox.isChecked():
            QMessageBox.warning(
                self,
                "Approval Required",
                "Please check the explicit approval confirmation before scheduling final high-resolution export.",
            )
            return
        self.result_config = cfg
        self.result_mode = mode
        self.result_approved = bool(self.approval_checkbox.isChecked())
        self.accept()
