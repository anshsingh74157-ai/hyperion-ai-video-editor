"""
Phase 13B Real Video Player & Program Monitor (13B.3, 13B.4 & 13B.5):
Integrates PySide6 Qt Multimedia (QMediaPlayer + QAudioOutput + QVideoSink)
preserving source aspect ratio (16:9 / 9:16), optional safe-area guides,
frame-stepping, scrubbing, volume/mute, fullscreen preview, and live Proxy <-> Original toggle.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional
from PySide6.QtCore import QRectF, QSize, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeyEvent, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from config.settings import get_settings
from core.creative_timeline import CreativeProject, MediaBinAsset
from core.metadata import extract_metadata
from ui.components import HyperionWakeSlider, JellyRadio
from ui.theme import CONTROL_H, ICON_BTN_SIZE, ICON_SIZES, PALETTE, SPACING, make_studio_icon, update_badge


def format_timecode(seconds: float, fps: float = 30.0) -> str:
    s = max(0.0, float(seconds))
    total_int = int(s)
    frac = s - total_int
    fps_i = max(1, int(round(fps or 30.0)))
    frames = int(round(frac * fps_i)) % fps_i
    hrs = total_int // 3600
    mins = (total_int % 3600) // 60
    secs = total_int % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}:{frames:02d}"


class _MonitorViewportCanvas(QFrame):
    """Paints live decoded QImage video frames, images, audio waveforms, and safe-area guides cleanly."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("monitorStage")
        self.setMinimumSize(320, 200)
        self.project: Optional[CreativeProject] = None
        self.current_asset: Optional[MediaBinAsset] = None
        self.current_image: Optional[QImage] = None
        self.show_safe_guides: bool = True
        self.error_text: Optional[str] = None
        self.playhead_sec: float = 0.0
        self._stage_fill = QColor(PALETTE["bg_canvas"])
        self._border_pen = QPen(QColor(PALETTE["border_strong"]), 1.1)
        self._action_pen = QPen(QColor(240, 237, 229, 68), 1.0, Qt.PenStyle.DashLine)
        self._title_pen = QPen(QColor(244, 87, 69, 92), 1.0, Qt.PenStyle.DotLine)
        self._head_font = QFont("Segoe UI", 10, QFont.Weight.Bold)
        self._sub_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)

    def set_project(self, project: Optional[CreativeProject]) -> None:
        self.project = project
        self.update()

    def set_asset(self, asset: Optional[MediaBinAsset]) -> None:
        self.current_asset = asset
        self.error_text = None
        self.current_image = None
        if asset is not None:
            if asset.media_type == "image" and Path(asset.file_path).exists():
                img = QImage(str(asset.file_path))
                if not img.isNull():
                    self.current_image = img
            elif asset.media_type == "audio":
                wp = asset.waveform_path or asset.thumbnail_path
                if wp and Path(wp).exists():
                    img = QImage(str(wp))
                    if not img.isNull():
                        self.current_image = img
        self.update()

    def set_video_frame_image(self, image: QImage) -> None:
        self.current_image = image
        self.error_text = None
        self.update()

    def set_error(self, message: Optional[str]) -> None:
        self.error_text = message
        self.update()

    def _target_aspect_ratio(self) -> float:
        if self.current_image is not None and not self.current_image.isNull() and self.current_image.height() > 0:
            return self.current_image.width() / float(self.current_image.height())
        if self.current_asset is not None:
            dw = self.current_asset.display_width or self.current_asset.width
            dh = self.current_asset.display_height or self.current_asset.height
            if dw > 0 and dh > 0:
                return dw / float(dh)
        if self.project is not None and self.project.aspect_ratio == "9:16":
            return 9.0 / 16.0
        return 16.0 / 9.0

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        target_ratio = self._target_aspect_ratio()
        margin = 10.0
        avail_w = max(40.0, self.width() - margin * 2)
        avail_h = max(40.0, self.height() - margin * 2)

        if avail_w / avail_h > target_ratio:
            box_h = avail_h
            box_w = box_h * target_ratio
        else:
            box_w = avail_w
            box_h = box_w / target_ratio

        x = (self.width() - box_w) / 2.0
        y = (self.height() - box_h) / 2.0
        stage_rect = QRectF(x, y, box_w, box_h)

        painter.fillRect(stage_rect, self._stage_fill)

        if self.current_image is not None and not self.current_image.isNull():
            painter.save()
            painter.setClipRect(stage_rect)
            painter.drawImage(stage_rect, self.current_image)
            painter.restore()
            if self.current_asset and self.current_asset.media_type == "audio":
                painter.setPen(QColor(PALETTE["text_secondary"]))
                painter.setFont(self._sub_font)
                painter.drawText(
                    stage_rect.adjusted(10, 8, -10, -8),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                    f"AUDIO WAVEFORM • {self.current_asset.file_name}",
                )
        elif self.error_text:
            painter.setPen(QColor(PALETTE["danger_text"]))
            painter.setFont(self._sub_font)
            painter.drawText(
                stage_rect.adjusted(16, 16, -16, -16),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                f"Playback Notice\n\n{self.error_text}",
            )
        elif self.project is None:
            painter.setPen(QColor(PALETTE["text_primary"]))
            painter.setFont(self._head_font)
            painter.drawText(
                stage_rect.adjusted(14, 14, -14, -14),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "HYPERION\nAI Video Editor\nImport media or open a project to preview",
            )
        else:
            w, h = get_settings().resolve_canvas_dimensions(self.project.aspect_ratio, self.project.quality)
            painter.setPen(QColor(PALETTE["text_primary"]))
            painter.setFont(self._head_font)
            painter.drawText(
                stage_rect.adjusted(12, 12, -12, -12),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere,
                f"{self.project.project_name}\n({w}x{h} @ {self.project.fps:.0f}fps)\n\n"
                "Double-click any clip in Media Bin to play here",
            )

        # Aspect Border + Optional Safe-Area Overlay Guides
        painter.setPen(self._border_pen)
        painter.drawRect(stage_rect)

        if self.show_safe_guides and (self.current_asset is None or self.current_asset.media_type != "audio"):
            action_safe = stage_rect.adjusted(box_w * 0.05, box_h * 0.05, -box_w * 0.05, -box_h * 0.05)
            title_safe = stage_rect.adjusted(box_w * 0.10, box_h * 0.10, -box_w * 0.10, -box_h * 0.10)
            painter.setPen(self._action_pen)
            painter.drawRect(action_safe)
            painter.setPen(self._title_pen)
            painter.drawRect(title_safe)

        painter.end()


class FullscreenPreviewDialog(QDialog):
    """Detached fullscreen monitor window mirroring live Program Monitor playback."""

    play_pause_toggled = Signal()
    stopped_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Fullscreen Preview (Esc to exit, Space to Play/Pause)")
        self.setStyleSheet(f"background-color: {PALETTE['bg_canvas']};")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stage = _MonitorViewportCanvas(self)
        self.stage.show_safe_guides = False
        layout.addWidget(self.stage, 1)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            self.play_pause_toggled.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_F11):
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)


class ProgramMonitorPanel(QWidget):
    """Central studio monitor powered by Qt Multimedia (QMediaPlayer + QAudioOutput + QVideoSink)."""

    new_project_requested = Signal()
    open_project_requested = Signal()
    playhead_scrubbed = Signal(float)
    proxy_preference_toggled = Signal(int, bool)  # asset_id, prefer_proxy
    sequence_render_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._active_project: Optional[CreativeProject] = None
        self._active_asset: Optional[MediaBinAsset] = None
        self._playback_mode: str = "clip"          # "clip" | "sequence"
        self._sequence_video_path: Optional[Path] = None
        self._scrub_source_path: Optional[Path] = None
        self._pending_seek_ms: Optional[int] = None
        self._pending_autoplay: bool = False
        self._playing_proxy_path: Optional[Path] = None
        self._duration_ms: int = 30000
        self._fps: float = 30.0
        self._is_scrubbing: bool = False
        self._last_drag_seek_ts: float = 0.0
        self._proxy_map_cache: dict[str, Path] = {}
        self._pending_scrub_load: Optional[tuple[Path, int]] = None
        self._last_scrub_src_ms: Optional[tuple[Path, int]] = None
        self._last_source_label: str = ""
        self._scrub_load_timer = QTimer(self)
        self._scrub_load_timer.setSingleShot(True)
        self._scrub_load_timer.setInterval(55)
        self._scrub_load_timer.timeout.connect(self._flush_pending_scrub_load)
        self._last_error: Optional[str] = None
        self._last_frame_pts_us: int = -1
        self._fullscreen_dlg: Optional[FullscreenPreviewDialog] = None

        # Qt Multimedia Player
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.8)
        self.video_sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoSink(self.video_sink)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        # Row 1: Monitor Title + Source Name + Status Badges (never clips at 1280x720)
        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        header.setSpacing(6)
        title = QLabel("PROGRAM MONITOR")
        title.setObjectName("sectionHeader")
        header.addWidget(title)

        self.source_label = QLabel("No clip loaded")
        self.source_label.setObjectName("mutedText")
        self.source_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.source_label.setMinimumWidth(60)
        header.addWidget(self.source_label, 1)

        self.aspect_badge = QLabel("16:9  |  1920x1080")
        self.aspect_badge.setObjectName("badgeInfo")
        header.addWidget(self.aspect_badge)

        self.approval_badge = QLabel("NO PROJECT")
        self.approval_badge.setObjectName("badgeWarning")
        header.addWidget(self.approval_badge)
        layout.addLayout(header)

        # Stage Canvas
        self.canvas = _MonitorViewportCanvas()
        layout.addWidget(self.canvas, 1)

        # Row 2: Mode / Proxy / Guides / Fullscreen Strip + Live Timecode
        mode_strip = QHBoxLayout()
        mode_strip.setContentsMargins(2, 0, 2, 0)
        mode_strip.setSpacing(4)

        # Compatibility toggle synced with JellyRadio Clip | Sequence selector
        self.mode_btn = QPushButton("Sequence")
        self.mode_btn.setCheckable(True)
        self.mode_btn.setVisible(False)
        self.mode_btn.clicked.connect(self._on_mode_btn_clicked)

        self.mode_radio = JellyRadio(
            [
                {"value": "clip", "label": "Clip"},
                {"value": "sequence", "label": "Sequence"},
            ],
            default_value="clip",
            size="sm",
            gap=3,
            radius=5,
            swell=0.07,
            barge=1.5,
            aria_label="Monitor Playback Mode",
        )
        self.mode_radio.changed.connect(self._on_mode_radio_changed)
        mode_strip.addWidget(self.mode_radio)

        self.proxy_toggle_btn = QPushButton("Original")
        self.proxy_toggle_btn.setObjectName("ghostButton")
        self.proxy_toggle_btn.setFixedHeight(CONTROL_H["sm"])
        self.proxy_toggle_btn.setCheckable(True)
        self.proxy_toggle_btn.setEnabled(False)
        self.proxy_toggle_btn.setToolTip("Switch live between Original footage and lightweight Proxy")
        self.proxy_toggle_btn.clicked.connect(self._on_proxy_toggle_clicked)
        mode_strip.addWidget(self.proxy_toggle_btn)

        self.guides_btn = QPushButton("Guides")
        self.guides_btn.setObjectName("ghostButton")
        self.guides_btn.setFixedHeight(CONTROL_H["sm"])
        self.guides_btn.setCheckable(True)
        self.guides_btn.setChecked(True)
        self.guides_btn.toggled.connect(self._on_guides_toggled)
        mode_strip.addWidget(self.guides_btn)

        self.fullscreen_btn = QPushButton("")
        self.fullscreen_btn.setObjectName("iconButton")
        self.fullscreen_btn.setIcon(make_studio_icon("fullscreen", color=PALETTE["brand_sand"], size=ICON_SIZES["sm"]))
        self.fullscreen_btn.setIconSize(QSize(ICON_SIZES["sm"], ICON_SIZES["sm"]))
        self.fullscreen_btn.setFixedSize(ICON_BTN_SIZE["sm"], ICON_BTN_SIZE["sm"])
        self.fullscreen_btn.setToolTip("Fullscreen Preview (F11 / Esc to exit)")
        self.fullscreen_btn.clicked.connect(self.toggle_fullscreen)
        mode_strip.addWidget(self.fullscreen_btn)

        mode_strip.addStretch(1)

        self.timecode_label = QLabel("00:00:00:00")
        self.timecode_label.setObjectName("timecodeLabel")
        self.timecode_label.setFixedHeight(CONTROL_H["sm"])
        self.timecode_label.setMinimumWidth(92)
        self.timecode_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mode_strip.addWidget(self.timecode_label)

        sep_tc = QLabel("/")
        sep_tc.setObjectName("mutedText")
        mode_strip.addWidget(sep_tc)

        self.duration_label = QLabel("00:00:30:00")
        self.duration_label.setObjectName("mutedText")
        self.duration_label.setFixedHeight(CONTROL_H["sm"])
        self.duration_label.setMinimumWidth(74)
        self.duration_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mode_strip.addWidget(self.duration_label)
        layout.addLayout(mode_strip)

        # Quick Project Actions (shown only when no project and no clip)
        self.quick_bar = QHBoxLayout()
        self.new_btn = QPushButton("New Project")
        self.new_btn.setObjectName("primaryButton")
        self.new_btn.clicked.connect(self.new_project_requested.emit)
        self.open_btn = QPushButton("Open Timeline JSON...")
        self.open_btn.clicked.connect(self.open_project_requested.emit)
        self.quick_bar.addStretch(1)
        self.quick_bar.addWidget(self.new_btn)
        self.quick_bar.addWidget(self.open_btn)
        self.quick_bar.addStretch(1)
        layout.addLayout(self.quick_bar)

        # Frame-accurate WakeSlider Scrub Bar (32 bars, Coral active / Cyprus inactive)
        self.scrub_slider = HyperionWakeSlider(
            self,
            bars=32,
            height_px=28,
            aria_label="Program Monitor Timeline Scrubber",
        )
        self.scrub_slider.set_frame_range(self._duration_ms / 1000.0, self._fps)
        self.scrub_slider.sliderPressed.connect(self._on_scrub_pressed)
        self.scrub_slider.sliderMoved.connect(self._on_scrub_moved)
        self.scrub_slider.sliderReleased.connect(self._on_scrub_released)
        self.scrub_slider.valueChanged.connect(self._on_scrub_value_changed)
        layout.addWidget(self.scrub_slider)

        # Row 3: Centered NLE Transport (Uniform 30x30 square icon buttons + 30px Play CTA)
        transport = QHBoxLayout()
        transport.setSpacing(SPACING["xs"] + 1)
        transport.addStretch(1)

        sq = ICON_BTN_SIZE["md"]
        is_sz = ICON_SIZES["md"]

        self.start_btn = QPushButton("")
        self.start_btn.setObjectName("iconButton")
        self.start_btn.setProperty("controlTier", "md")
        self.start_btn.setIcon(make_studio_icon("skip_start", color=PALETTE["brand_sand"], size=is_sz))
        self.start_btn.setIconSize(QSize(is_sz, is_sz))
        self.start_btn.setFixedSize(sq, sq)
        self.start_btn.setToolTip("Jump to Start")
        self.start_btn.clicked.connect(lambda: self.seek_ms(0))
        transport.addWidget(self.start_btn)

        self.step_back_btn = QPushButton("")
        self.step_back_btn.setObjectName("iconButton")
        self.step_back_btn.setProperty("controlTier", "md")
        self.step_back_btn.setIcon(make_studio_icon("step_back", color=PALETTE["brand_sand"], size=is_sz))
        self.step_back_btn.setIconSize(QSize(is_sz, is_sz))
        self.step_back_btn.setFixedSize(sq, sq)
        self.step_back_btn.setToolTip("Step Backward 1 Frame")
        self.step_back_btn.clicked.connect(lambda: self.step_frame(-1))
        transport.addWidget(self.step_back_btn)

        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("primaryButton")
        self.play_btn.setProperty("controlTier", "md")
        self.play_btn.setIcon(make_studio_icon("play", color=PALETTE["text_on_coral"], size=is_sz))
        self.play_btn.setIconSize(QSize(is_sz, is_sz))
        self.play_btn.setFixedSize(80, sq)
        self.play_btn.clicked.connect(self.toggle_play_pause)
        transport.addWidget(self.play_btn)

        self.stop_btn = QPushButton("")
        self.stop_btn.setObjectName("iconButton")
        self.stop_btn.setProperty("controlTier", "md")
        self.stop_btn.setIcon(make_studio_icon("stop", color=PALETTE["brand_sand"], size=ICON_SIZES["sm"]))
        self.stop_btn.setIconSize(QSize(ICON_SIZES["sm"], ICON_SIZES["sm"]))
        self.stop_btn.setFixedSize(sq, sq)
        self.stop_btn.setToolTip("Stop")
        self.stop_btn.clicked.connect(self.stop)
        transport.addWidget(self.stop_btn)

        self.step_fwd_btn = QPushButton("")
        self.step_fwd_btn.setObjectName("iconButton")
        self.step_fwd_btn.setProperty("controlTier", "md")
        self.step_fwd_btn.setIcon(make_studio_icon("step_fwd", color=PALETTE["brand_sand"], size=is_sz))
        self.step_fwd_btn.setIconSize(QSize(is_sz, is_sz))
        self.step_fwd_btn.setFixedSize(sq, sq)
        self.step_fwd_btn.setToolTip("Step Forward 1 Frame")
        self.step_fwd_btn.clicked.connect(lambda: self.step_frame(1))
        transport.addWidget(self.step_fwd_btn)

        self.end_btn = QPushButton("")
        self.end_btn.setObjectName("iconButton")
        self.end_btn.setProperty("controlTier", "md")
        self.end_btn.setIcon(make_studio_icon("skip_end", color=PALETTE["brand_sand"], size=is_sz))
        self.end_btn.setIconSize(QSize(is_sz, is_sz))
        self.end_btn.setFixedSize(sq, sq)
        self.end_btn.setToolTip("Jump to End")
        self.end_btn.clicked.connect(lambda: self.seek_ms(max(0, self._duration_ms - 50)))
        transport.addWidget(self.end_btn)

        transport.addSpacing(SPACING["sm"])

        self.mute_btn = QPushButton("")
        self.mute_btn.setObjectName("iconButton")
        self.mute_btn.setProperty("controlTier", "md")
        self.mute_btn.setIcon(make_studio_icon("volume", color=PALETTE["brand_sand"], size=is_sz))
        self.mute_btn.setIconSize(QSize(is_sz, is_sz))
        self.mute_btn.setCheckable(True)
        self.mute_btn.setFixedSize(sq, sq)
        self.mute_btn.setToolTip("Mute / Unmute Monitor Audio")
        self.mute_btn.toggled.connect(self.set_muted)
        transport.addWidget(self.mute_btn)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(74)
        self.volume_slider.setToolTip("Monitor Audio Volume")
        self.volume_slider.valueChanged.connect(self.set_volume)
        transport.addWidget(self.volume_slider)
        transport.addStretch(1)

        layout.addLayout(transport)

        self._connect_player_signals()

    def _connect_player_signals(self) -> None:
        self.video_sink.videoFrameChanged.connect(self._on_video_frame)
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.playbackStateChanged.connect(self._on_playback_state_changed)
        self.player.mediaStatusChanged.connect(self._on_media_status_changed)
        self.player.errorOccurred.connect(self._on_player_error)

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            if self._pending_seek_ms is not None:
                target = self._pending_seek_ms
                self._pending_seek_ms = None
                self.player.setPosition(max(0, target))
            if self._pending_autoplay:
                self._pending_autoplay = False
                QTimer.singleShot(20, self._start_pending_play)

    def _start_pending_play(self) -> None:
        if self.player.source().isValid() and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.play()

    # ---- Public API ----
    def _rebuild_proxy_map(self, project: Optional[CreativeProject]) -> None:
        self._proxy_map_cache.clear()
        if project is None:
            return
        for a in project.media_bin:
            if not a.proxy_paths:
                continue
            for tier in ("480", "360", "720"):
                p_str = a.proxy_paths.get(tier)
                if p_str and Path(p_str).exists():
                    try:
                        self._proxy_map_cache[str(Path(a.file_path).resolve()).lower()] = Path(p_str).resolve()
                    except Exception:
                        pass
                    break

    def _set_source_label_if_changed(self, text: str) -> None:
        if text != self._last_source_label:
            self._last_source_label = text
            self.source_label.setText(text)

    def _flush_pending_scrub_load(self) -> None:
        pending = self._pending_scrub_load
        self._pending_scrub_load = None
        if pending is None:
            return
        src_path, src_ms = pending
        cur_loaded = Path(self.player.source().toLocalFile() or "") if self.player.source().isLocalFile() else None
        if cur_loaded is None or cur_loaded.resolve() != src_path:
            self._scrub_source_path = src_path
            self._pending_seek_ms = src_ms
            self.player.setSource(QUrl.fromLocalFile(str(src_path)))
            self.player.pause()
        else:
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
            self.player.setPosition(src_ms)
        self._last_scrub_src_ms = (src_path, src_ms)

    def update_project(self, project: Optional[CreativeProject]) -> None:
        self._active_project = project
        self._rebuild_proxy_map(project)
        self._scrub_load_timer.stop()
        self._pending_scrub_load = None
        self._last_scrub_src_ms = None
        self.canvas.set_project(project)
        has_proj = project is not None
        self.new_btn.setVisible(not has_proj and self._active_asset is None)
        self.open_btn.setVisible(not has_proj and self._active_asset is None)

        if not has_proj:
            self.canvas.current_image = None
            if self._active_asset is None:
                self.player.stop()
                self.player.setSource(QUrl())
                self._scrub_source_path = None
                self._sequence_video_path = None
                self.aspect_badge.setText("16:9  |  1920x1080")
            update_badge(self.approval_badge, "NO PROJECT", "warning")
        else:
            w, h = get_settings().resolve_canvas_dimensions(project.aspect_ratio, project.quality)
            if self._active_asset is None:
                self.aspect_badge.setText(f"{project.aspect_ratio}  |  {w}x{h}")
            tone = "success" if project.approval_status in ("APPROVED", "RENDERED") else "warning"
            update_badge(self.approval_badge, project.approval_status, tone)
            self._fps = float(project.fps or 30.0)

    def resolve_playback_source(self, asset: MediaBinAsset) -> tuple[Path, bool, Optional[str]]:
        """Return (path_to_play, using_proxy, proxy_label)."""
        if asset.media_type == "video" and asset.prefer_proxy and asset.proxy_paths:
            for tier in ("480", "720", "360"):
                p_str = asset.proxy_paths.get(tier)
                if p_str and Path(p_str).exists():
                    return Path(p_str), True, f"{tier}p"
            # Fallback to any available proxy tier
            for tier, p_str in asset.proxy_paths.items():
                if Path(p_str).exists():
                    return Path(p_str), True, f"{tier}p"
        return Path(asset.file_path), False, None

    def load_asset(self, asset: Optional[MediaBinAsset], *, autoplay: bool = False, seek_to_ms: int = 0) -> None:
        self.stop()
        self._playback_mode = "clip"
        self.mode_btn.setChecked(False)
        self.mode_radio.set_value("clip", emit_signal=False, animate=False)
        self._sequence_video_path = None
        self._scrub_source_path = None
        self._active_asset = asset
        self._last_error = None
        self.canvas.set_asset(asset)
        self.new_btn.setVisible(self._active_project is None and asset is None)
        self.open_btn.setVisible(self._active_project is None and asset is None)

        if asset is None:
            self.player.setSource(QUrl())
            self.source_label.setText("No clip loaded")
            self.proxy_toggle_btn.setEnabled(False)
            self.proxy_toggle_btn.setChecked(False)
            self.proxy_toggle_btn.setText("Original")
            return

        play_path, using_proxy, proxy_tier = self.resolve_playback_source(asset)
        self._playing_proxy_path = play_path if using_proxy else None
        self._fps = float(asset.fps or (self._active_project.fps if self._active_project else 30.0) or 30.0)
        self._duration_ms = max(1000, int(round((asset.duration_seconds or 5.0) * 1000)))
        self.scrub_slider.set_frame_range(self._duration_ms / 1000.0, self._fps)

        has_any_proxy = any(Path(p).exists() for p in asset.proxy_paths.values())
        self.proxy_toggle_btn.setEnabled(asset.media_type == "video" and has_any_proxy)
        self.proxy_toggle_btn.setChecked(using_proxy)
        self.proxy_toggle_btn.setText(f"Proxy {proxy_tier}" if using_proxy else "Original")

        dw = asset.display_width or asset.width
        dh = asset.display_height or asset.height
        if dw > 0 and dh > 0:
            orient = "9:16" if dh > dw else "16:9"
            self.aspect_badge.setText(f"{orient}  |  {dw}x{dh}")
        self.source_label.setText(
            f"{asset.file_name} ({'PROXY ' + (proxy_tier or '') if using_proxy else asset.media_type.upper()})"
        )
        self.duration_label.setText(format_timecode(self._duration_ms / 1000.0, self._fps))

        if asset.media_type in ("video", "audio"):
            if not play_path.exists():
                self.canvas.set_error(f"Source file not found: {play_path}")
                return
            self._pending_seek_ms = max(0, int(seek_to_ms))
            self._pending_autoplay = bool(autoplay)
            self.player.setSource(QUrl())
            self.player.setSource(QUrl.fromLocalFile(str(play_path)))
        else:
            self._pending_autoplay = False
            self.player.setSource(QUrl())

    def load_sequence_preview(
        self,
        preview_video_path: Path,
        timeline_duration_sec: float,
        *,
        autoplay: bool = False,
        seek_to_ms: int = 0,
    ) -> None:
        """Load the rendered stitched multitrack sequence MP4 for locked A/V timeline playback."""
        p = Path(preview_video_path).resolve()
        if not p.exists():
            return
        self.stop()
        self._playback_mode = "sequence"
        self.mode_btn.setChecked(True)
        self.mode_radio.set_value("sequence", emit_signal=False, animate=False)
        self._sequence_video_path = p
        self._scrub_source_path = None
        self._active_asset = None
        self._last_error = None
        self.canvas.set_asset(None)
        self.proxy_toggle_btn.setEnabled(False)
        self.proxy_toggle_btn.setChecked(True)
        self.proxy_toggle_btn.setText("Seq Proxy")

        self._fps = float(self._active_project.fps if self._active_project else 30.0)
        self._duration_ms = max(1000, int(round(max(1.0, timeline_duration_sec) * 1000)))
        self.scrub_slider.set_frame_range(self._duration_ms / 1000.0, self._fps)
        if self._active_project:
            w, h = get_settings().resolve_canvas_dimensions(self._active_project.aspect_ratio, self._active_project.quality)
            self.aspect_badge.setText(f"{self._active_project.aspect_ratio}  |  {w}x{h}")
        self.source_label.setText(f"SEQUENCE ({p.name})")
        self.duration_label.setText(format_timecode(self._duration_ms / 1000.0, self._fps))

        self._pending_seek_ms = min(max(0, int(seek_to_ms)), max(0, self._duration_ms - 500))
        self._pending_autoplay = bool(autoplay)
        self.player.setSource(QUrl())
        self.player.setSource(QUrl.fromLocalFile(str(p)))

    def load_exported_video(self, export_path: Path, autoplay: bool = True) -> None:
        """Open a rendered export MP4/MOV directly inside the Program Monitor for verification."""
        p = Path(export_path).resolve()
        if not p.exists():
            return
        dur = 10.0
        try:
            m = extract_metadata(p)
            dur = max(1.0, m.duration_seconds)
            self.aspect_badge.setText(f"{m.video.width}x{m.video.height}")
        except Exception:
            pass
        self.load_sequence_preview(p, timeline_duration_sec=dur, autoplay=autoplay, seek_to_ms=0)
        self.source_label.setText(f"EXPORT ({p.name})")

    def preview_sequence_scrub(self, timeline_model, time_sec: float) -> None:
        """
        Instant timeline scrub handler (13C.8):
        Seeks rendered sequence preview directly if up-to-date, otherwise displays the exact
        active V1 source clip at its trimmed local source frame without freezing GUI.
        """
        self._playback_mode = "sequence"
        self.mode_btn.setChecked(True)
        self.mode_radio.set_value("sequence", emit_signal=False, animate=False)
        seq_dur = timeline_model.sequence_duration()
        self._fps = timeline_model.fps()
        self._duration_ms = max(1000, int(round(seq_dur * 1000)))
        self.scrub_slider.set_frame_range(seq_dur, self._fps)
        self.scrub_slider.blockSignals(True)
        self.scrub_slider.set_seconds(time_sec, instant=False)
        self.scrub_slider.blockSignals(False)
        self.duration_label.setText(format_timecode(seq_dur, self._fps))

        if (
            self._sequence_video_path is not None
            and self._sequence_video_path.exists()
            and Path(self.player.source().toLocalFile() or "").resolve() == self._sequence_video_path.resolve()
        ):
            self.seek_ms(int(round(time_sec * 1000)))
            return

        hit = timeline_model.active_clip_at(time_sec)
        if hit is None:
            self.pause()
            self.source_label.setText(f"SEQUENCE SCRUB ({time_sec:.2f}s — gap/disabled)")
            self.timecode_label.setText(format_timecode(time_sec, self._fps))
            return

        clip, src_t = hit
        src_key = str(clip.source_path).lower()
        src_path = self._proxy_map_cache.get(src_key)
        if src_path is None:
            raw_p = Path(clip.source_path).resolve()
            src_path = self._proxy_map_cache.get(str(raw_p).lower(), raw_p)

        src_ms = max(0, int(round(src_t * 1000)))
        self._set_source_label_if_changed(f"SEQ SCRUB: {clip.label or src_path.name} @ {src_t:.2f}s")
        self.timecode_label.setText(format_timecode(time_sec, self._fps))

        # Deduplicate identical scrub requests
        if self._last_scrub_src_ms == (src_path, src_ms):
            return

        cur_loaded = Path(self.player.source().toLocalFile() or "") if self.player.source().isLocalFile() else None
        if cur_loaded is None or cur_loaded.resolve() != src_path:
            # Debounce cross-clip setSource() demux probes during rapid dragging
            self._pending_scrub_load = (src_path, src_ms)
            self._scrub_load_timer.start()
        else:
            self._scrub_load_timer.stop()
            self._pending_scrub_load = None
            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()
            self.player.setPosition(src_ms)
            self._last_scrub_src_ms = (src_path, src_ms)

    def _on_mode_radio_changed(self, value: str, _idx: int) -> None:
        want_seq = value == "sequence"
        self.mode_btn.setChecked(want_seq)
        self._on_mode_btn_clicked(want_seq)

    def _on_mode_btn_clicked(self, checked: bool) -> None:
        self._playback_mode = "sequence" if checked else "clip"
        if checked:
            self.sequence_render_requested.emit()

    def refresh_active_asset_if_matching(self, asset: MediaBinAsset) -> None:
        self._rebuild_proxy_map(self._active_project)
        if self._active_asset and self._active_asset.id == asset.id:
            pos = self.player.position()
            was_playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            self.load_asset(asset, autoplay=was_playing, seek_to_ms=pos)

    def play(self) -> None:
        if self._playback_mode == "sequence":
            if (
                self._sequence_video_path is not None
                and self._sequence_video_path.exists()
                and self.player.source().isValid()
            ):
                self.player.play()
            else:
                self.sequence_render_requested.emit()
            return
        if self._active_asset and self._active_asset.media_type in ("video", "audio"):
            self.player.play()

    def pause(self) -> None:
        self.player.pause()

    def stop(self) -> None:
        self._scrub_load_timer.stop()
        self._pending_scrub_load = None
        self.player.stop()
        self.scrub_slider.blockSignals(True)
        self.scrub_slider.set_seconds(0.0, instant=True)
        self.scrub_slider.blockSignals(False)
        self.timecode_label.setText(format_timecode(0.0, self._fps))

    def toggle_play_pause(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.pause()
        else:
            self.play()

    def seek_ms(self, pos_ms: int) -> None:
        clamped = max(0, min(self._duration_ms, int(pos_ms)))
        if self.player.source().isValid():
            self.player.setPosition(clamped)
        sec = clamped / 1000.0
        self.timecode_label.setText(format_timecode(sec, self._fps))
        self.scrub_slider.blockSignals(True)
        self.scrub_slider.set_seconds(sec, instant=True)
        self.scrub_slider.blockSignals(False)
        self.playhead_scrubbed.emit(sec)

    def step_frame(self, delta_frames: int) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.pause()
        frame_ms = max(16, int(round(1000.0 / max(1.0, self._fps))))
        self.seek_ms(self.player.position() + delta_frames * frame_ms)

    def set_volume(self, percent: int) -> None:
        clamped = max(0, min(100, int(percent)))
        self.audio_output.setVolume(clamped / 100.0)
        if self.volume_slider.value() != clamped:
            self.volume_slider.blockSignals(True)
            self.volume_slider.setValue(clamped)
            self.volume_slider.blockSignals(False)

    def set_muted(self, muted: bool) -> None:
        self.audio_output.setMuted(bool(muted))
        self.mute_btn.setIcon(
            make_studio_icon("mute" if muted else "volume", color=PALETTE["accent"] if muted else PALETTE["brand_sand"], size=15)
        )
        self.mute_btn.setToolTip("Unmute Monitor Audio" if muted else "Mute Monitor Audio")
        if self.mute_btn.isChecked() != bool(muted):
            self.mute_btn.blockSignals(True)
            self.mute_btn.setChecked(bool(muted))
            self.mute_btn.blockSignals(False)

    def toggle_fullscreen(self) -> None:
        if self._fullscreen_dlg is not None and self._fullscreen_dlg.isVisible():
            self._fullscreen_dlg.close()
            self._fullscreen_dlg = None
            return
        dlg = FullscreenPreviewDialog(self)
        dlg.stage.set_asset(self._active_asset)
        if self.canvas.current_image is not None:
            dlg.stage.set_video_frame_image(self.canvas.current_image)
        dlg.play_pause_toggled.connect(self.toggle_play_pause)
        dlg.finished.connect(lambda: setattr(self, "_fullscreen_dlg", None))
        self._fullscreen_dlg = dlg
        dlg.showFullScreen()

    # ---- Qt Multimedia Slot Handlers ----
    def _on_video_frame(self, frame: QVideoFrame) -> None:
        if not frame.isValid():
            return
        pts = frame.startTime()
        if pts >= 0 and pts == self._last_frame_pts_us and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        self._last_frame_pts_us = pts
        img = frame.toImage()
        if img.isNull():
            return
        self.canvas.set_video_frame_image(img)
        if self._fullscreen_dlg is not None and self._fullscreen_dlg.isVisible():
            self._fullscreen_dlg.stage.set_video_frame_image(img)

    def _on_duration_changed(self, dur_ms: int) -> None:
        # Ignore single-clip decoder duration when scrubbing a raw clip inside a longer sequence
        if self._scrub_source_path is not None:
            return
        if dur_ms > 0:
            self._duration_ms = int(dur_ms)
            self.scrub_slider.set_frame_range(dur_ms / 1000.0, self._fps)
            self.duration_label.setText(format_timecode(dur_ms / 1000.0, self._fps))

    def _on_position_changed(self, pos_ms: int) -> None:
        if self._is_scrubbing or self._scrub_source_path is not None:
            return
        sec = pos_ms / 1000.0
        self.timecode_label.setText(format_timecode(sec, self._fps))
        if self._duration_ms > 0:
            self.scrub_slider.blockSignals(True)
            self.scrub_slider.set_seconds(sec, instant=True)
            self.scrub_slider.blockSignals(False)
        self.playhead_scrubbed.emit(sec)

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        is_playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("Pause" if is_playing else "Play")
        self.play_btn.setIcon(
            make_studio_icon("pause" if is_playing else "play", color=PALETTE["text_on_coral"], size=14)
        )

    def _on_player_error(self, error: QMediaPlayer.Error, msg: str) -> None:
        self._last_error = f"{error.name}: {msg or 'Unsupported codec or container.'}"
        self.canvas.set_error(
            f"{self._last_error}\n\nTip: Build a 480p H.264 Proxy from Media Bin for smooth playback."
        )

    def _on_scrub_pressed(self) -> None:
        self._is_scrubbing = True
        self._last_drag_seek_ts = 0.0

    def _on_scrub_moved(self, frame_idx: int) -> None:
        now = time.monotonic()
        sec = self.scrub_slider.value_to_seconds(frame_idx)
        self.timecode_label.setText(format_timecode(sec, self._fps))
        # Throttle live decoder seeks during rapid drag (~25 Hz) while keeping timecode instant
        if (now - self._last_drag_seek_ts) >= 0.04:
            self._last_drag_seek_ts = now
            self.seek_ms(int(round(sec * 1000.0)))

    def _on_scrub_released(self) -> None:
        self._is_scrubbing = False
        sec = self.scrub_slider.value_to_seconds()
        self.seek_ms(int(round(sec * 1000.0)))

    def _on_scrub_value_changed(self, frame_idx: int) -> None:
        if not self.scrub_slider.isSliderDown():
            return
        sec = self.scrub_slider.value_to_seconds(frame_idx)
        self.timecode_label.setText(format_timecode(sec, self._fps))

    def _on_guides_toggled(self, enabled: bool) -> None:
        self.canvas.show_safe_guides = bool(enabled)
        self.canvas.update()

    def _on_proxy_toggle_clicked(self, checked: bool) -> None:
        if self._active_asset is not None:
            self.proxy_preference_toggled.emit(self._active_asset.id, bool(checked))
