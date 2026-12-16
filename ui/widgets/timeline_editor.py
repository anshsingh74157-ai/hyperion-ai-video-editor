"""
Interactive Phase 13C Multitrack NLE Timeline Panel (13C.1–13C.8):
QGraphicsScene / QGraphicsView canvas synchronized with time ruler, track headers,
filmstrip thumbnails, FFmpeg RMS waveforms, magnetic snapping, trimming, splitting,
ripple delete, QUndoStack Undo/Redo, drag-drop from Media Bin, and background Sequence Preview.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Optional
from PySide6.QtCore import QEvent, QLineF, QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.creative_timeline import TimelineTrackSpec
from ui.app_state import StudioController
from ui.components import LatticeLoader, StatefulButton
from ui.theme import CONTROL_H, ICON_BTN_SIZE, ICON_SIZES, PALETTE, SPACING, is_reduced_motion_enabled, make_studio_icon, update_badge
from ui.timeline.timeline_model import (
    MIN_CLIP_DURATION_SEC,
    TimelineItemRef,
    TimelineModel,
    is_media_compatible_with_track,
)
from ui.workers.timeline_workers import TimelineWorkerPool


TRACK_KIND_COLORS = {
    "video": PALETTE["track_video"],
    "overlay": PALETTE["track_overlay"],
    "subtitle": PALETTE["track_caption"],
    "audio": PALETTE["track_music"],
}


def _track_color(track_id: str, kind: str) -> str:
    if track_id == "A1":
        return PALETTE["track_audio"]
    return TRACK_KIND_COLORS.get(kind, PALETTE["track_video"])


class TimelineRulerWidget(QWidget):
    """Synchronized horizontal time ruler supporting click-to-seek, drag-to-scrub & markers."""

    seek_requested = Signal(float)

    def __init__(self, panel: "TimelineEditorPanel", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.panel = panel
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg_brush = QColor(PALETTE["bg_panel"])
        self._major_pen = QColor(PALETTE["border_strong"])
        self._minor_pen = QColor(PALETTE["border"])
        self._text_pen = QColor(PALETTE["text_secondary"])
        self._playhead_color = QColor(PALETTE["danger"])
        self._playhead_pen = QPen(self._playhead_color, 1.8)
        self._font = QFont("Consolas", 8)
        self._dragging = False
        # WakeSlider-inspired ruler micro-wave state (zero perpetual idle timer)
        self._wake_amp = 0.0
        self._wake_dir = 1.0
        self._last_seek_x = -1.0
        self._last_seek_t = 0.0
        self._wake_active_col = QColor(PALETTE["accent"])
        self._wake_inactive_col = QColor("#163331")
        self._wake_timer = QTimer(self)
        self._wake_timer.setInterval(20)
        self._wake_timer.timeout.connect(self._on_wake_decay)

    def _pulse_wake(self, x_px: float) -> None:
        if is_reduced_motion_enabled():
            return
        now = time.monotonic()
        if self._last_seek_x >= 0.0 and (now - self._last_seek_t) > 0.001:
            dx = x_px - self._last_seek_x
            speed = abs(dx) / (now - self._last_seek_t)
            self._wake_dir = 1.0 if dx >= 0 else -1.0
            self._wake_amp = min(1.0, max(self._wake_amp, speed / 900.0))
        else:
            self._wake_amp = max(self._wake_amp, 0.35)
        self._last_seek_x = x_px
        self._last_seek_t = now
        if not self._wake_timer.isActive():
            self._wake_timer.start()

    def _on_wake_decay(self) -> None:
        self._wake_amp *= 0.80
        if self._wake_amp < 0.02 or not self.isVisible():
            self._wake_amp = 0.0
            self._wake_timer.stop()
        self.update()

    def _x_to_sec(self, x_px: float) -> float:
        scroll_x = self.panel.view.horizontalScrollBar().value()
        return max(0.0, (x_px + scroll_x) / max(5.0, self.panel.px_per_sec))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._pulse_wake(event.position().x())
            self.seek_requested.emit(self._x_to_sec(event.position().x()))
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._pulse_wake(event.position().x())
            self.seek_requested.emit(self._x_to_sec(event.position().x()))
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False
        self._last_seek_x = -1.0
        super().mouseReleaseEvent(event)

    def hideEvent(self, event) -> None:
        self._wake_timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), self._bg_brush)

        px_s = self.panel.px_per_sec
        scroll_x = self.panel.view.horizontalScrollBar().value()
        dur = max(30.0, self.panel.model.sequence_duration() + 10.0)

        if px_s >= 75:
            major = 1.0
        elif px_s >= 32:
            major = 5.0
        elif px_s >= 14:
            major = 10.0
        else:
            major = 30.0
        minor = major / 5.0

        start_t = max(0.0, int(scroll_x / px_s / major) * major)
        end_t = min(dur, (scroll_x + self.width()) / px_s + major)

        p.setFont(self._font)
        t = start_t
        while t <= end_t:
            x = t * px_s - scroll_x
            p.setPen(self._major_pen)
            p.drawLine(int(x), 14, int(x), self.height())
            p.setPen(self._text_pen)
            mins = int(t // 60)
            secs = int(t % 60)
            p.drawText(int(x) + 3, 12, f"{mins:02d}:{secs:02d}")
            p.setPen(self._minor_pen)
            for i in range(1, 5):
                mx = (t + i * minor) * px_s - scroll_x
                p.drawLine(int(mx), 21, int(mx), self.height())
            t += major

        # Markers
        if self.panel.model.project is not None:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for mk in self.panel.model.project.markers:
                mx = mk.time_sec * px_s - scroll_x
                if -10 <= mx <= self.width() + 10:
                    p.setBrush(QColor(mk.color_hex))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawPolygon(QPolygonF([QPointF(mx - 4, 2), QPointF(mx + 4, 2), QPointF(mx, 10)]))

        # WakeSlider-inspired bottom progress/ripple micro-bar strip (preserves ticks & markers)
        ph_x = self.panel.model.playhead_sec * px_s - scroll_x
        bar_pitch = 10.0
        bar_w = 3.0
        base_y = self.height() - 2.0
        bx = 4.0
        p.setPen(Qt.PenStyle.NoPen)
        while bx < self.width() - 4.0:
            dist = (bx - ph_x) / 28.0
            if self._wake_amp > 0.02 and abs(dist) < 2.2:
                lift = self._wake_amp * (math.cos((math.pi * dist) / 4.4) ** 2)
            else:
                lift = 0.0
            bh = 2.0 + lift * 6.5
            p.setBrush(self._wake_active_col if bx <= ph_x else self._wake_inactive_col)
            p.drawRoundedRect(QRectF(bx, base_y - bh, bar_w, bh), 1.2, 1.2)
            bx += bar_pitch

        # Playhead triangle
        if -10 <= ph_x <= self.width() + 10:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setBrush(self._playhead_color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(ph_x - 6, 0), QPointF(ph_x + 6, 0), QPointF(ph_x, 12)]))
            p.setPen(self._playhead_pen)
            p.drawLine(int(ph_x), 12, int(ph_x), self.height())

        p.setPen(self._minor_pen)
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class TimelineClipItem(QGraphicsRectItem):
    """Interactive graphical timeline block with cached vector pens & DeviceCoordinateCache."""

    TRIM_MARGIN_PX = 7.0
    _TITLE_FONT = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
    _TITLE_FM = QFontMetrics(_TITLE_FONT)
    _SEL_PEN = QPen(QColor(PALETTE["selection"]), 2.0)
    _HEADER_BG = QColor(0, 0, 0, 178)
    _TITLE_TEXT_COLOR = QColor(PALETTE["text_primary"])
    _DUR_TEXT_COLOR = QColor(PALETTE["text_secondary"])
    _GRIP_PEN = QPen(QColor(240, 237, 229, 130), 1.5)
    _WAVE_AUDIO_PEN = QPen(QColor(PALETTE["wave_audio"]), 1.2)
    _WAVE_VIDEO_PEN = QPen(QColor(PALETTE["wave_video"]), 1.2)

    def __init__(
        self,
        item_ref: TimelineItemRef,
        panel: "TimelineEditorPanel",
        y_top: float,
        height: float,
        base_color: str,
    ):
        px_s = panel.px_per_sec
        super().__init__(0, 0, max(16.0, item_ref.duration_sec * px_s), max(28.0, height))
        self.item_ref = item_ref
        self.panel = panel
        self.base_color = QColor(base_color)
        self._fill_color = self.base_color.darker(155) if item_ref.locked else self.base_color
        self._border_pen = QPen(self._fill_color.lighter(135), 1.0)
        self._accent_color = self.base_color.lighter(145)
        self.setPos(item_ref.start_sec * px_s, y_top)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setAcceptHoverEvents(True)
        self.setZValue(2.0)

        self._mode: Optional[str] = None  # "move" | "trim_left" | "trim_right"
        self._press_scene_x: float = 0.0
        self._press_scene_y: float = 0.0
        self._initial_rects: dict[tuple[str, int], tuple[float, float, float, float]] = {}
        self._cached_wave_key: Optional[tuple[float, float, int]] = None
        self._cached_wave_lines: list[QLineF] = []

    def rescale_geometry(self, px_per_sec: float, y_top: Optional[float] = None) -> None:
        """Reposition/resize item cleanly on horizontal zoom without rebuilding scene objects."""
        self.setPos(
            self.item_ref.start_sec * px_per_sec,
            y_top if y_top is not None else self.pos().y(),
        )
        new_w = max(16.0, self.item_ref.duration_sec * px_per_sec)
        if abs(self.rect().width() - new_w) > 0.25:
            self._cached_wave_key = None
            self.setRect(0, 0, new_w, self.rect().height())

    def _effective_trim_margin(self) -> float:
        w = self.rect().width()
        return min(self.TRIM_MARGIN_PX, max(3.0, w * 0.22))

    def hoverMoveEvent(self, event) -> None:
        if self.item_ref.locked:
            self.setCursor(Qt.CursorShape.ForbiddenCursor)
            return
        lx = event.pos().x()
        w = self.rect().width()
        trim_m = self._effective_trim_margin()
        if lx <= trim_m or lx >= (w - trim_m):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def hoverLeaveEvent(self, event) -> None:
        self.unsetCursor()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            if not self.isSelected():
                self.scene().clearSelection()
                self.setSelected(True)
                self.panel.sync_selection_from_scene()
            self.panel.show_clip_context_menu(self.item_ref, event.screenPos())
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and not self.isSelected():
            self.scene().clearSelection()
            self.setSelected(True)
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.setSelected(not self.isSelected())
        else:
            self.setSelected(True)

        self.panel.sync_selection_from_scene()

        if self.item_ref.locked:
            event.accept()
            return

        lx = event.pos().x()
        w = self.rect().width()
        trim_m = self._effective_trim_margin()
        if lx <= trim_m:
            self._mode = "trim_left"
        elif lx >= (w - trim_m):
            self._mode = "trim_right"
        else:
            self._mode = "move"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

        self._press_scene_x = event.scenePos().x()
        self._press_scene_y = event.scenePos().y()
        self._initial_rects.clear()
        for gi in self.scene().selectedItems():
            if isinstance(gi, TimelineClipItem) and not gi.item_ref.locked:
                key = (gi.item_ref.kind, gi.item_ref.item_id)
                self._initial_rects[key] = (gi.pos().x(), gi.pos().y(), gi.rect().width(), gi.rect().height())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._mode or self.item_ref.locked:
            return
        px_s = self.panel.px_per_sec
        dx = event.scenePos().x() - self._press_scene_x
        snap_thr_sec = 10.0 / max(5.0, px_s)

        if self._mode == "move":
            key0 = (self.item_ref.kind, self.item_ref.item_id)
            orig_x, _orig_y, _w, _h = self._initial_rects.get(key0, (self.pos().x(), self.pos().y(), 40, 40))
            cand_start = max(0.0, (orig_x + dx) / px_s)
            excl = set(self._initial_rects.keys())
            snapped_start, snap_line = self.panel.model.snap_time(cand_start, threshold_sec=snap_thr_sec, exclude_keys=excl)
            eff_dx = (snapped_start * px_s) - orig_x

            self.panel.show_snap_line(snap_line)
            dy = event.scenePos().y() - self._press_scene_y
            for gi in self.scene().selectedItems():
                if isinstance(gi, TimelineClipItem) and not gi.item_ref.locked:
                    k = (gi.item_ref.kind, gi.item_ref.item_id)
                    ix, iy, _iw, _ih = self._initial_rects.get(k, (gi.pos().x(), gi.pos().y(), 40, 40))
                    new_x = max(0.0, ix + eff_dx)
                    new_y = iy
                    if gi is self:
                        target_tr = self.panel.track_at_y(iy + dy + gi.rect().height() / 2.0)
                        if target_tr:
                            compat = (
                                (gi.item_ref.kind == "clip" and target_tr.kind == "video")
                                or (gi.item_ref.kind == "overlay" and target_tr.kind == "overlay")
                                or (gi.item_ref.kind == "graphic" and target_tr.kind == "subtitle")
                                or (gi.item_ref.kind == "audio" and target_tr.kind == "audio")
                            )
                            valid_move = compat and not target_tr.locked
                            self.panel.show_drop_feedback(
                                target_tr,
                                valid=valid_move,
                                start_sec=None,
                                duration_sec=0.0,
                            )
                            if valid_move:
                                _, ty_top, _th = self.panel.track_bounds(target_tr.track_id)
                                new_y = ty_top + 3.0
                                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                            else:
                                self.setCursor(Qt.CursorShape.ForbiddenCursor)
                        else:
                            self.panel.clear_drop_feedback()
                    gi.setPos(new_x, new_y)

        elif self._mode == "trim_left":
            key0 = (self.item_ref.kind, self.item_ref.item_id)
            ix, iy, iw, ih = self._initial_rects[key0]
            right_x = ix + iw
            min_w = MIN_CLIP_DURATION_SEC * px_s
            cand_left_sec = max(0.0, (ix + dx) / px_s)
            snapped_left, snap_line = self.panel.model.snap_time(cand_left_sec, threshold_sec=snap_thr_sec, exclude_keys={key0})
            self.panel.show_snap_line(snap_line)
            new_x = min(right_x - min_w, snapped_left * px_s)
            self.setPos(new_x, iy)
            self.setRect(0, 0, right_x - new_x, ih)

        elif self._mode == "trim_right":
            key0 = (self.item_ref.kind, self.item_ref.item_id)
            ix, _iy, iw, ih = self._initial_rects[key0]
            min_w = MIN_CLIP_DURATION_SEC * px_s
            cand_right_sec = max(self.item_ref.start_sec + MIN_CLIP_DURATION_SEC, (ix + iw + dx) / px_s)
            snapped_right, snap_line = self.panel.model.snap_time(cand_right_sec, threshold_sec=snap_thr_sec, exclude_keys={key0})
            self.panel.show_snap_line(snap_line)
            new_w = max(min_w, (snapped_right * px_s) - ix)
            self.setRect(0, 0, new_w, ih)

        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.panel.show_snap_line(None)
        self.panel.clear_drop_feedback()
        if not self._mode:
            super().mouseReleaseEvent(event)
            return

        mode = self._mode
        self._mode = None
        self.unsetCursor()
        px_s = self.panel.px_per_sec

        if mode == "move":
            moves = []
            for gi in self.scene().selectedItems():
                if isinstance(gi, TimelineClipItem) and not gi.item_ref.locked:
                    k = (gi.item_ref.kind, gi.item_ref.item_id)
                    ix, iy, _iw, _ih = self._initial_rects.get(k, (gi.pos().x(), gi.pos().y(), 40, 40))
                    if abs(gi.pos().x() - ix) > 1.5 or abs(gi.pos().y() - iy) > 3.0:
                        target_tr = self.panel.track_at_y(gi.pos().y() + gi.rect().height() / 2.0)
                        moves.append((
                            gi.item_ref.kind,
                            gi.item_ref.item_id,
                            gi.pos().x() / px_s,
                            target_tr.track_id if target_tr else None,
                        ))
            if moves:
                self.panel.model.move_items(moves)
        elif mode == "trim_left":
            new_start = self.pos().x() / px_s
            self.panel.model.trim_item(self.item_ref.kind, self.item_ref.item_id, "left", new_start)
        elif mode == "trim_right":
            new_end = (self.pos().x() + self.rect().width()) / px_s
            self.panel.model.trim_item(self.item_ref.kind, self.item_ref.item_id, "right", new_end)

        event.accept()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        r = self.rect()
        selected = self.isSelected()

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(self._fill_color)
        painter.setPen(self._SEL_PEN if selected else self._border_pen)
        painter.drawRoundedRect(r, 4.0, 4.0)

        inner = r.adjusted(2, 2, -2, -2)
        painter.setClipRect(inner)

        # Subtle colored top track stripe
        painter.fillRect(QRectF(inner.left(), inner.top(), inner.width(), 2.5), self._accent_color)

        # Filmstrip preview for video/overlay clips
        if self.item_ref.kind in ("clip", "overlay") and self.item_ref.source_path:
            strip_pm = self.panel.get_strip_pixmap(self.item_ref.source_path)
            if strip_pm is not None and not strip_pm.isNull():
                thumb_h = max(14.0, inner.height() * 0.52)
                thumb_rect = QRectF(inner.left(), inner.bottom() - thumb_h, inner.width(), thumb_h)
                painter.setOpacity(0.55)
                painter.drawPixmap(thumb_rect, strip_pm, QRectF(strip_pm.rect()))
                painter.setOpacity(1.0)

        # Cached batch waveform bars (crisp non-AA vertical strokes)
        if self.item_ref.source_path and self.item_ref.kind in ("audio", "clip"):
            peaks = self.panel.get_waveform_peaks(self.item_ref.source_path)
            if peaks:
                wkey = (round(inner.width(), 1), round(inner.height(), 1), len(peaks))
                if self._cached_wave_key != wkey:
                    wave_top = inner.top() + 17.0
                    wave_h = max(10.0, inner.bottom() - wave_top - 2.0)
                    mid_y = wave_top + wave_h * 0.5
                    gain = max(0.0, min(1.5, float(self.item_ref.gain)))
                    step = max(2.5, inner.width() / len(peaks))
                    lines: list[QLineF] = []
                    x = inner.left() + 1.0
                    for pk in peaks:
                        if x > inner.right():
                            break
                        bar_h = max(1.5, pk * gain * (wave_h * 0.45))
                        lines.append(QLineF(x, mid_y - bar_h, x, mid_y + bar_h))
                        x += step
                    self._cached_wave_lines = lines
                    self._cached_wave_key = wkey
                if self._cached_wave_lines:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                    painter.setPen(self._WAVE_AUDIO_PEN if self.item_ref.kind == "audio" else self._WAVE_VIDEO_PEN)
                    painter.drawLines(self._cached_wave_lines)

        # Label bar (title + duration)
        painter.fillRect(QRectF(inner.left(), inner.top() + 2.5, inner.width(), 15.0), self._HEADER_BG)
        painter.setFont(self._TITLE_FONT)
        dur_tag = f" {self.item_ref.duration_sec:.2f}s"
        avail_w = max(8, int(inner.width() - self._TITLE_FM.horizontalAdvance(dur_tag) - 10))
        title_txt = self._TITLE_FM.elidedText(self.item_ref.label, Qt.TextElideMode.ElideRight, avail_w)
        painter.setPen(self._TITLE_TEXT_COLOR)
        painter.drawText(QRectF(inner.left() + 4, inner.top() + 2.5, avail_w + 4, 15.0), Qt.AlignmentFlag.AlignVCenter, title_txt)
        painter.setPen(self._DUR_TEXT_COLOR)
        painter.drawText(QRectF(inner.left(), inner.top() + 2.5, inner.width() - 4, 15.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, dur_tag)

        # Edge trim grip cues
        painter.setPen(self._GRIP_PEN)
        painter.drawLine(QPointF(r.left() + 3, r.top() + 5), QPointF(r.left() + 3, r.bottom() - 5))
        painter.drawLine(QPointF(r.right() - 3, r.top() + 5), QPointF(r.right() - 3, r.bottom() - 5))
        painter.restore()


class TimelineGraphicsView(QGraphicsView):
    """Interactive viewport accepting drag-and-drop directly from Media Bin."""

    def __init__(self, scene: QGraphicsScene, panel: "TimelineEditorPanel", parent: Optional[QWidget] = None):
        super().__init__(scene, parent)
        self.panel = panel
        self.setAcceptDrops(True)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def _extract_dropped_assets(self, mime: QMimeData):
        assets = []
        if mime.hasFormat("application/x-ai-veditor-asset-ids"):
            try:
                ids = json.loads(bytes(mime.data("application/x-ai-veditor-asset-ids")).decode("utf-8"))
                for aid in ids:
                    a = self.panel.controller.get_asset_by_id(int(aid))
                    if a is not None:
                        assets.append(a)
            except Exception:
                pass
        if not assets and mime.hasUrls() and self.panel.controller.active_project:
            for url in mime.urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile()).resolve()
                    match = next(
                        (a for a in self.panel.controller.active_project.media_bin if Path(a.file_path).resolve() == p),
                        None,
                    )
                    if match:
                        assets.append(match)
        return assets

    def _evaluate_drop_target(self, event_pos, mime: QMimeData):
        """Return (assets, compat_assets, target_track, snapped_sec, snap_line, valid, status_msg)."""
        assets = self._extract_dropped_assets(mime)
        if self.panel.model.project is None:
            return assets, [], None, 0.0, None, False, "Open or create a project before dropping media."
        if not assets:
            return [], [], None, 0.0, None, False, "Unsupported drag payload."
        scene_pt = self.mapToScene(event_pos)
        raw_sec = max(0.0, scene_pt.x() / max(5.0, self.panel.px_per_sec))
        snapped_sec, snap_line = self.panel.model.snap_time(
            raw_sec, threshold_sec=10.0 / max(5.0, self.panel.px_per_sec)
        )
        target_track = self.panel.track_at_y(scene_pt.y())
        if target_track is None:
            return assets, [], None, snapped_sec, snap_line, False, "Drag over a track lane to place media."
        if target_track.locked:
            return assets, [], target_track, snapped_sec, snap_line, False, f"Track '{target_track.name}' is locked."
        compat = [a for a in assets if is_media_compatible_with_track(a.media_type, target_track.kind)]
        if not compat:
            mtypes = ", ".join(sorted({a.media_type for a in assets}))
            return (
                assets,
                [],
                target_track,
                snapped_sec,
                snap_line,
                False,
                f"Cannot drop {mtypes} onto {target_track.name} ({target_track.kind} track).",
            )
        label = compat[0].file_name if len(compat) == 1 else f"{len(compat)} items"
        extra = f" ({len(assets) - len(compat)} incompatible skipped)" if len(compat) < len(assets) else ""
        msg = f"Drop {label} onto {target_track.name} @ {snapped_sec:.2f}s{extra}"
        return assets, compat, target_track, snapped_sec, snap_line, True, msg

    def _auto_scroll_during_drag(self, view_pos) -> None:
        vw = self.viewport().width()
        margin = 28
        hb = self.horizontalScrollBar()
        if view_pos.x() < margin:
            hb.setValue(max(hb.minimum(), hb.value() - 18))
        elif view_pos.x() > vw - margin:
            hb.setValue(min(hb.maximum(), hb.value() + 18))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        assets = self._extract_dropped_assets(event.mimeData())
        if assets:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        vp = event.position().toPoint()
        self._auto_scroll_during_drag(vp)
        _assets, compat, target_track, snapped_sec, snap_line, valid, msg = self._evaluate_drop_target(vp, event.mimeData())
        self.panel.controller.status_message_changed.emit(msg)
        if valid and target_track is not None:
            total_dur = sum(max(0.5, float(a.duration_seconds or 4.0)) for a in compat)
            self.panel.show_snap_line(snap_line)
            self.panel.show_drop_feedback(target_track, valid=True, start_sec=snapped_sec, duration_sec=total_dur)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            self.panel.show_snap_line(None)
            self.panel.show_drop_feedback(target_track, valid=False, start_sec=None, duration_sec=0.0)
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.panel.show_snap_line(None)
        self.panel.clear_drop_feedback()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self.panel.show_snap_line(None)
        self.panel.clear_drop_feedback()
        _assets, compat, target_track, snapped_sec, _snap_line, valid, msg = self._evaluate_drop_target(
            event.position().toPoint(), event.mimeData()
        )
        if not valid or target_track is None or not compat:
            self.panel.controller.status_message_changed.emit(msg)
            event.ignore()
            return

        added_keys, skipped = self.panel.model.add_assets_batch(
            compat,
            target_track.track_id,
            snapped_sec,
            insert_at_drop=True,
            max_initial_duration_sec=None,
        )
        if added_keys:
            self.panel.model.set_selection(added_keys)
            note = f"Placed {len(added_keys)} item(s) on {target_track.name} @ {snapped_sec:.2f}s"
            if skipped:
                note += f" (skipped {len(skipped)} incompatible)"
            self.panel.controller.status_message_changed.emit(note)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            self.panel.controller.status_message_changed.emit(f"Could not drop onto {target_track.name}.")
            event.ignore()

    def mousePressEvent(self, event) -> None:
        scene_pt = self.mapToScene(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and self.itemAt(event.position().toPoint()) is None:
            # Click empty lane -> seek playhead cleanly while allowing rubber-band drag
            sec = max(0.0, scene_pt.x() / max(5.0, self.panel.px_per_sec))
            snapped, _ = self.panel.model.snap_time(sec, threshold_sec=6.0 / max(5.0, self.panel.px_per_sec))
            self.panel.model.set_playhead(snapped)
            self.panel.playhead_moved_by_user.emit(snapped)
        super().mousePressEvent(event)


class TrackHeadersColumn(QWidget):
    """Synchronized left track controls: rename, enable, lock, mute, solo, height & add/remove."""

    def __init__(self, panel: "TimelineEditorPanel", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.panel = panel
        self.setFixedWidth(182)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._track_fingerprint: Optional[tuple] = None

    def rebuild(self, tracks: list[TimelineTrackSpec]) -> None:
        fp = tuple(
            (tr.track_id, tr.name, tr.kind, tr.enabled, tr.locked, tr.muted, tr.solo, tr.height_px)
            for tr in tracks
        )
        if fp == self._track_fingerprint:
            return
        self._track_fingerprint = fp
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for tr in tracks:
            row = QFrame()
            row.setObjectName("trackHeaderRow")
            row.setFixedHeight(tr.height_px)
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 1, 4, 1)
            hl.setSpacing(3)

            accent = QFrame()
            accent.setFixedWidth(4)
            accent.setAutoFillBackground(True)
            acc_pal = accent.palette()
            acc_pal.setColor(accent.backgroundRole(), QColor(_track_color(tr.track_id, tr.kind)))
            accent.setPalette(acc_pal)
            accent.setFrameShape(QFrame.Shape.NoFrame)
            hl.addWidget(accent)

            left_col = QVBoxLayout()
            left_col.setContentsMargins(3, 1, 2, 1)
            left_col.setSpacing(1)

            name_btn = QPushButton(f"{tr.track_id}: {tr.name.replace('&', '&&')}")
            name_btn.setObjectName("ghostButton")
            name_btn.setFlat(True)
            name_btn.setToolTip("Click to rename track")
            name_btn.clicked.connect(lambda checked=False, tid=tr.track_id, cur=tr.name: self.panel.prompt_rename_track(tid, cur))
            left_col.addWidget(name_btn)

            btns = QHBoxLayout()
            btns.setSpacing(2)

            en_btn = QPushButton("On" if tr.enabled else "Off")
            en_btn.setCheckable(True)
            en_btn.setChecked(tr.enabled)
            en_btn.setFixedSize(28, 19)
            en_btn.setToolTip("Enable / Disable track")
            en_btn.clicked.connect(lambda ch, tid=tr.track_id: self.panel.model.update_track(tid, enabled=ch))
            btns.addWidget(en_btn)

            lk_btn = QPushButton("Lk")
            lk_btn.setCheckable(True)
            lk_btn.setChecked(tr.locked)
            lk_btn.setFixedSize(26, 19)
            lk_btn.setToolTip("Lock / Unlock track edits")
            lk_btn.clicked.connect(lambda ch, tid=tr.track_id: self.panel.model.update_track(tid, locked=ch))
            btns.addWidget(lk_btn)

            if tr.kind in ("audio", "video"):
                m_btn = QPushButton("M")
                m_btn.setCheckable(True)
                m_btn.setChecked(tr.muted)
                m_btn.setFixedSize(22, 19)
                m_btn.setToolTip("Mute track audio")
                m_btn.clicked.connect(lambda ch, tid=tr.track_id: self.panel.model.update_track(tid, muted=ch))
                btns.addWidget(m_btn)

            if tr.kind == "audio":
                s_btn = QPushButton("S")
                s_btn.setCheckable(True)
                s_btn.setChecked(tr.solo)
                s_btn.setFixedSize(22, 19)
                s_btn.setToolTip("Solo track audio")
                s_btn.clicked.connect(lambda ch, tid=tr.track_id: self.panel.model.update_track(tid, solo=ch))
                btns.addWidget(s_btn)

            h_plus = QPushButton("+")
            h_plus.setFixedSize(18, 19)
            h_plus.setToolTip("Increase track height")
            h_plus.clicked.connect(lambda _=False, tid=tr.track_id, cur_h=tr.height_px: self.panel.model.update_track(tid, height_px=cur_h + 12))
            btns.addWidget(h_plus)

            if tr.track_id not in ("V1", "V2", "T1", "A1", "A2"):
                rm_btn = QPushButton("x")
                rm_btn.setFixedSize(18, 19)
                rm_btn.setToolTip(f"Remove track {tr.track_id}")
                rm_btn.clicked.connect(lambda _=False, tid=tr.track_id: self.panel.model.remove_track(tid))
                btns.addWidget(rm_btn)

            btns.addStretch(1)
            left_col.addLayout(btns)
            hl.addLayout(left_col, 1)
            self._layout.addWidget(row)

        self._layout.addStretch(1)


class TimelineEditorPanel(QWidget):
    """Complete interactive NLE Multitrack Timeline Widget (Subphase 13C)."""

    playhead_moved_by_user = Signal(float)
    item_selected_for_inspector = Signal(object)  # Optional[TimelineItemRef]
    sequence_preview_ready = Signal(str, str)     # path_str, timeline_hash
    sequence_preview_failed = Signal(str)

    def __init__(self, controller: StudioController, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.controller = controller
        self.model = TimelineModel(self)
        self.workers = TimelineWorkerPool(max_workers=2, parent=self)
        self.px_per_sec: float = 36.0
        self._strip_cache: dict[str, QPixmap] = {}
        self._wave_cache: dict[str, list[float]] = {}
        self._clip_items: dict[tuple[str, int], TimelineClipItem] = {}
        self._lane_items: list[QGraphicsRectItem] = []
        self._last_seq_hash: Optional[str] = None
        self._last_seq_video_path: Optional[Path] = None
        self._last_playhead_px: float = -1.0

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        # ---- Top Editing Toolbar (Uniform 26px height & 26x26 square zoom buttons) ----
        tb = QHBoxLayout()
        tb.setSpacing(SPACING["xs"])
        _th = CONTROL_H["sm"]
        _isz = ICON_SIZES["sm"]

        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setIcon(make_studio_icon("undo", size=_isz))
        self.undo_btn.setIconSize(QSize(_isz, _isz))
        self.undo_btn.setFixedHeight(_th)
        self.undo_btn.setToolTip("Undo (Ctrl+Z)")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.model.undo_stack.undo)
        tb.addWidget(self.undo_btn)

        self.redo_btn = QPushButton("Redo")
        self.redo_btn.setIcon(make_studio_icon("redo", size=_isz))
        self.redo_btn.setIconSize(QSize(_isz, _isz))
        self.redo_btn.setFixedHeight(_th)
        self.redo_btn.setToolTip("Redo (Ctrl+Shift+Z)")
        self.redo_btn.setEnabled(False)
        self.redo_btn.clicked.connect(self.model.undo_stack.redo)
        tb.addWidget(self.redo_btn)

        self.split_btn = QPushButton("Split")
        self.split_btn.setIcon(make_studio_icon("cut", size=_isz))
        self.split_btn.setIconSize(QSize(_isz, _isz))
        self.split_btn.setFixedHeight(_th)
        self.split_btn.setToolTip("Split clip(s) at Playhead (S)")
        self.split_btn.clicked.connect(self.action_split_at_playhead)
        tb.addWidget(self.split_btn)

        self.dup_btn = QPushButton("Dup")
        self.dup_btn.setFixedHeight(_th)
        self.dup_btn.setToolTip("Duplicate Selected (Ctrl+D)")
        self.dup_btn.clicked.connect(self.action_duplicate_selected)
        tb.addWidget(self.dup_btn)

        self.del_btn = QPushButton("Del")
        self.del_btn.setFixedHeight(_th)
        self.del_btn.setToolTip("Delete Selected (Del)")
        self.del_btn.clicked.connect(lambda: self.action_delete_selected(ripple=False))
        tb.addWidget(self.del_btn)

        self.ripple_btn = QPushButton("Ripple")
        self.ripple_btn.setFixedHeight(_th)
        self.ripple_btn.setToolTip("Ripple Delete Selected (Shift+Del)")
        self.ripple_btn.clicked.connect(lambda: self.action_delete_selected(ripple=True))
        tb.addWidget(self.ripple_btn)

        self.title_btn = QPushButton("+ Title")
        self.title_btn.setFixedHeight(_th)
        self.title_btn.setToolTip("Add Title / Subtitle Card on T1 at Playhead")
        self.title_btn.clicked.connect(self.action_add_title)
        tb.addWidget(self.title_btn)

        self.marker_btn = QPushButton("+ Marker")
        self.marker_btn.setFixedHeight(_th)
        self.marker_btn.setToolTip("Add Snap Marker at Playhead (M)")
        self.marker_btn.clicked.connect(lambda: self.model.add_marker())
        tb.addWidget(self.marker_btn)

        self.add_track_btn = QPushButton("+ Track")
        self.add_track_btn.setFixedHeight(_th)
        self.add_track_btn.setToolTip("Add Video / Overlay / Subtitle / Audio Track")
        self.add_track_btn.clicked.connect(self._show_add_track_menu)
        tb.addWidget(self.add_track_btn)

        self.snap_btn = QPushButton("Snap")
        self.snap_btn.setIcon(make_studio_icon("snap", size=_isz))
        self.snap_btn.setIconSize(QSize(_isz, _isz))
        self.snap_btn.setFixedHeight(_th)
        self.snap_btn.setCheckable(True)
        self.snap_btn.setChecked(True)
        self.snap_btn.setToolTip("Magnetic snapping to playhead, clip boundaries & markers")
        self.snap_btn.toggled.connect(self._on_snap_toggled)
        tb.addWidget(self.snap_btn)

        tb.addStretch(1)

        self.preview_seq_btn = StatefulButton("Render Preview", role="cyprusButton")
        self.preview_seq_btn.setFixedHeight(_th)
        self.preview_seq_btn.setToolTip("Render low-res stitched multitrack preview asynchronously for Program Monitor")
        self.preview_seq_btn.clicked.connect(self.request_sequence_preview)
        tb.addWidget(self.preview_seq_btn)

        self.seq_loader = LatticeLoader(pattern="sweep", grid=4, cell_size=3, gap=1, hide_when_idle=True, show_timer=True)
        tb.addWidget(self.seq_loader)

        self.seq_status_lbl = QLabel("Seq: Empty")
        self.seq_status_lbl.setObjectName("badgeWarning")
        self.seq_status_lbl.setProperty("controlTier", "sm")
        self.seq_status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.seq_status_lbl.setFixedHeight(_th)
        tb.addWidget(self.seq_status_lbl)

        self.fit_btn = QPushButton("Fit")
        self.fit_btn.setObjectName("ghostButton")
        self.fit_btn.setFixedHeight(_th)
        self.fit_btn.setToolTip("Fit entire timeline into viewport")
        self.fit_btn.clicked.connect(self.fit_sequence)
        tb.addWidget(self.fit_btn)

        self.zoom_out_btn = QPushButton("-")
        self.zoom_out_btn.setObjectName("iconButton")
        self.zoom_out_btn.setFixedSize(ICON_BTN_SIZE["sm"], ICON_BTN_SIZE["sm"])
        self.zoom_out_btn.setToolTip("Zoom Out Timeline")
        self.zoom_out_btn.clicked.connect(lambda: self.set_zoom_px_per_sec(self.px_per_sec / 1.25))
        tb.addWidget(self.zoom_out_btn)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setFixedWidth(76)
        self.zoom_slider.setRange(15, 220)
        self.zoom_slider.setValue(int(self.px_per_sec))
        self.zoom_slider.valueChanged.connect(self.set_zoom_px_per_sec)
        tb.addWidget(self.zoom_slider)

        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setObjectName("iconButton")
        self.zoom_in_btn.setFixedSize(ICON_BTN_SIZE["sm"], ICON_BTN_SIZE["sm"])
        self.zoom_in_btn.setToolTip("Zoom In Timeline")
        self.zoom_in_btn.clicked.connect(lambda: self.set_zoom_px_per_sec(self.px_per_sec * 1.25))
        tb.addWidget(self.zoom_in_btn)
        root.addLayout(tb)

        # ---- Main Split Body: Left Track Controls + Right Ruler & QGraphicsView ----
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # Left column (corner label + scrollable track headers)
        left_wrap = QWidget()
        left_wrap.setFixedWidth(182)
        lw_layout = QVBoxLayout(left_wrap)
        lw_layout.setContentsMargins(0, 0, 0, 0)
        lw_layout.setSpacing(0)

        corner = QLabel("  TRACKS")
        corner.setObjectName("timelineCorner")
        corner.setFixedHeight(28)
        lw_layout.addWidget(corner)

        self.headers_scroll = QScrollArea()
        self.headers_scroll.setWidgetResizable(True)
        self.headers_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.headers_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.headers_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.track_headers = TrackHeadersColumn(self)
        self.headers_scroll.setWidget(self.track_headers)
        lw_layout.addWidget(self.headers_scroll, 1)
        body.addWidget(left_wrap)

        # Right column (Ruler + QGraphicsView)
        right_wrap = QWidget()
        rw_layout = QVBoxLayout(right_wrap)
        rw_layout.setContentsMargins(0, 0, 0, 0)
        rw_layout.setSpacing(0)

        self.scene = QGraphicsScene(self)
        self.view = TimelineGraphicsView(self.scene, self)
        self.view.setMinimumHeight(120)
        self.ruler = TimelineRulerWidget(self)
        rw_layout.addWidget(self.ruler)
        rw_layout.addWidget(self.view, 1)
        body.addWidget(right_wrap, 1)

        root.addLayout(body, 1)

        # Dynamic overlays in QGraphicsScene
        self.playhead_line: Optional[QGraphicsLineItem] = None
        self.snap_line: Optional[QGraphicsLineItem] = None
        self.drop_lane_highlight: Optional[QGraphicsRectItem] = None
        self.drop_ghost_rect: Optional[QGraphicsRectItem] = None
        self.drop_insert_line: Optional[QGraphicsLineItem] = None

        self._connect_signals()
        self._install_shortcuts()

    def _connect_signals(self) -> None:
        self.view.horizontalScrollBar().valueChanged.connect(lambda _v: self.ruler.update())
        self.view.verticalScrollBar().valueChanged.connect(self.headers_scroll.verticalScrollBar().setValue)
        self.ruler.seek_requested.connect(self._on_ruler_seek)

        self.model.timeline_changed.connect(self._rebuild_scene)
        self.model.selection_changed.connect(self._on_model_selection_changed)
        self.model.dirty_triggered.connect(self._on_model_mutated)
        self.model.playhead_changed.connect(self._update_playhead_graphics)
        self.model.undo_stack.canUndoChanged.connect(self.undo_btn.setEnabled)
        self.model.undo_stack.canRedoChanged.connect(self.redo_btn.setEnabled)

    def _install_shortcuts(self) -> None:
        def _bind(seq, fn):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
            return sc

        _bind(QKeySequence.StandardKey.Undo, self.model.undo_stack.undo)
        _bind("Ctrl+Shift+Z", self.model.undo_stack.redo)
        _bind("Ctrl+Y", self.model.undo_stack.redo)
        _bind("S", self.action_split_at_playhead)
        _bind(QKeySequence.StandardKey.Delete, lambda: self.action_delete_selected(ripple=False))
        _bind("Shift+Delete", lambda: self.action_delete_selected(ripple=True))
        _bind(QKeySequence.StandardKey.Copy, lambda: self.model.copy_items(self.model.selected_keys))
        _bind(QKeySequence.StandardKey.Paste, lambda: self.model.paste_clipboard())
        _bind("Ctrl+D", self.action_duplicate_selected)
        _bind(QKeySequence.StandardKey.SelectAll, self.action_select_all)
        _bind("M", lambda: self.model.add_marker())
        _bind(Qt.Key.Key_Left, lambda: self._step_playhead(-1))
        _bind(Qt.Key.Key_Right, lambda: self._step_playhead(1))

    # ---- Project Binding & Scene Rebuild ----
    def update_project(self, project) -> None:
        current_id = id(self.model.project) if self.model.project is not None else None
        new_id = id(project) if project is not None else None
        if current_id != new_id:
            self._last_seq_hash = None
            self._last_seq_video_path = None
            if len(self._strip_cache) > 24:
                self._strip_cache.clear()
            if len(self._wave_cache) > 32:
                self._wave_cache.clear()
            self.model.bind_project(project, reset_history=True)
        else:
            self._rebuild_scene()

    def _on_model_mutated(self) -> None:
        self.controller.mark_dirty(True)
        self.controller.project_changed.emit(self.controller.active_project)
        self._update_seq_status_badge()

    def _update_seq_status_badge(self) -> None:
        proj = self.model.project
        if proj is None or not proj.clips:
            update_badge(self.seq_status_lbl, "Seq: Empty", "warning")
        else:
            cur_hash = self.model.timeline_structure_hash()
            if cur_hash == self._last_seq_hash and self._last_seq_video_path and self._last_seq_video_path.exists():
                update_badge(self.seq_status_lbl, "Seq: Preview Ready", "success")
            else:
                update_badge(self.seq_status_lbl, "Seq: Needs Preview", "info")

    def track_row_layout(self) -> list[tuple[TimelineTrackSpec, float, float]]:
        proj = self.model.project
        if proj is None:
            return []
        rows: list[tuple[TimelineTrackSpec, float, float]] = []
        y = 0.0
        for tr in proj.timeline_tracks:
            h = float(tr.height_px)
            rows.append((tr, y, y + h))
            y += h
        return rows

    def track_bounds(self, track_id: str) -> tuple[Optional[TimelineTrackSpec], float, float]:
        for tr, y0, y1 in self.track_row_layout():
            if tr.track_id == track_id:
                return tr, y0, y1 - y0
        return None, 0.0, 54.0

    def track_at_y(self, y_scene: float) -> Optional[TimelineTrackSpec]:
        for tr, y0, y1 in self.track_row_layout():
            if y0 <= y_scene <= y1:
                return tr
        return None

    def _rebuild_scene(self) -> None:
        self.scene.clear()
        self._clip_items.clear()
        self._lane_items.clear()
        self.playhead_line = None
        self.snap_line = None
        self.drop_lane_highlight: Optional[QGraphicsRectItem] = None
        self.drop_ghost_rect: Optional[QGraphicsRectItem] = None
        self.drop_insert_line: Optional[QGraphicsLineItem] = None
        self._last_playhead_px = -1.0

        proj = self.model.project
        if proj is None:
            self._strip_cache.clear()
            self._wave_cache.clear()
            self.ruler._wake_timer.stop()
            self.ruler._wake_amp = 0.0
            self.track_headers.rebuild([])
            self.ruler.update()
            self._update_seq_status_badge()
            return

        self.track_headers.rebuild(proj.timeline_tracks)
        rows = self.track_row_layout()
        total_h = rows[-1][2] if rows else 280.0
        dur = max(30.0, self.model.sequence_duration() + 12.0)
        total_w = max(800.0, dur * self.px_per_sec)
        self.scene.setSceneRect(0, 0, total_w, total_h)

        # Draw background lanes
        for idx, (tr, y0, y1) in enumerate(rows):
            bg = QColor(PALETTE["lane_even"] if idx % 2 == 0 else PALETTE["lane_odd"])
            if not tr.enabled:
                bg = QColor(PALETTE["lane_disabled"])
            lane = self.scene.addRect(0, y0, total_w, y1 - y0, QPen(QColor(PALETTE["border"]), 0.8), QBrush(bg))
            lane.setZValue(0.0)
            self._lane_items.append(lane)
            if not tr.enabled or tr.locked:
                tint = QColor(244, 87, 69, 20) if tr.locked else QColor(0, 0, 0, 128)
                ov_rect = self.scene.addRect(0, y0, total_w, y1 - y0, QPen(Qt.PenStyle.NoPen), QBrush(tint))
                ov_rect.setZValue(0.5)
                self._lane_items.append(ov_rect)

        # Draw items cleanly on their track rows
        bounds_map = {tr.track_id: (tr, y0, y1 - y0) for tr, y0, y1 in rows}
        selected_set = set(self.model.selected_keys)

        for it in self.model.get_all_items():
            tr, y0, rh = bounds_map.get(it.track_id, (None, 0.0, 54.0))
            kind = tr.kind if tr else "video"
            color = _track_color(it.track_id, kind)
            g_item = TimelineClipItem(it, self, y0 + 3.0, max(24.0, rh - 6.0), color)
            if (it.kind, it.item_id) in selected_set:
                g_item.setSelected(True)
            self.scene.addItem(g_item)
            self._clip_items[(it.kind, it.item_id)] = g_item

            # Trigger async thumbnail strips / waveform peaks if uncached
            if it.source_path and it.source_path.exists():
                if it.kind in ("clip", "overlay") and str(it.source_path.resolve()).lower() not in self._strip_cache:
                    self._ensure_strip_async(it.source_path)
                if it.kind in ("audio", "clip") and str(it.source_path.resolve()).lower() not in self._wave_cache:
                    self._ensure_waveform_async(it.source_path)

        # Drag-and-drop visual guides (lane highlight, ghost preview clip & insertion bar)
        self.drop_lane_highlight = self.scene.addRect(0, 0, total_w, 54, QPen(Qt.PenStyle.NoPen), QBrush(QColor(0, 70, 67, 72)))
        self.drop_lane_highlight.setZValue(1.0)
        self.drop_lane_highlight.setVisible(False)

        self.drop_ghost_rect = self.scene.addRect(
            0, 0, 80, 48,
            QPen(QColor(PALETTE["brand_sand"]), 1.6, Qt.PenStyle.DashLine),
            QBrush(QColor(0, 70, 67, 115)),
        )
        self.drop_ghost_rect.setZValue(18.0)
        self.drop_ghost_rect.setVisible(False)

        self.drop_insert_line = self.scene.addLine(0, 0, 0, total_h, QPen(QColor(PALETTE["accent"]), 2.2))
        self.drop_insert_line.setZValue(19.5)
        self.drop_insert_line.setVisible(False)

        # Snap guide & Playhead line
        self.snap_line = self.scene.addLine(0, 0, 0, total_h, QPen(QColor(PALETTE["snap_guide"]), 1.2, Qt.PenStyle.DashLine))
        self.snap_line.setZValue(19.0)
        self.snap_line.setVisible(False)

        self.playhead_line = self.scene.addLine(0, 0, 0, total_h, QPen(QColor(PALETTE["playhead"]), 1.8))
        self.playhead_line.setZValue(20.0)
        self._update_playhead_graphics(self.model.playhead_sec)
        self.ruler.update()
        self._update_seq_status_badge()

    def _update_playhead_graphics(self, sec: float) -> None:
        px = max(0.0, sec) * self.px_per_sec
        if abs(px - self._last_playhead_px) < 0.5 and self.playhead_line is not None:
            return
        self._last_playhead_px = px
        if self.playhead_line is not None:
            self.playhead_line.setLine(px, 0, px, max(240.0, self.scene.height()))
        self.ruler.update()

    def show_snap_line(self, snap_sec: Optional[float]) -> None:
        if self.snap_line is None:
            return
        if snap_sec is None:
            self.snap_line.setVisible(False)
        else:
            sx = snap_sec * self.px_per_sec
            self.snap_line.setLine(sx, 0, sx, max(240.0, self.scene.height()))
            self.snap_line.setVisible(True)

    def show_drop_feedback(
        self,
        target_track: Optional[TimelineTrackSpec],
        *,
        valid: bool,
        start_sec: Optional[float],
        duration_sec: float,
    ) -> None:
        """Render valid/invalid lane highlight, dashed ghost duration preview & drop-position bar."""
        if self.drop_lane_highlight is None or target_track is None:
            self.clear_drop_feedback()
            return
        _tr, y0, rh = self.track_bounds(target_track.track_id)
        total_w = max(800.0, self.scene.width())
        self.drop_lane_highlight.setRect(0, y0, total_w, rh)
        if valid:
            self.drop_lane_highlight.setBrush(QBrush(QColor(0, 70, 67, 82)))
            self.drop_lane_highlight.setPen(QPen(QColor(PALETTE["cyprus_text"]), 1.2))
        else:
            self.drop_lane_highlight.setBrush(QBrush(QColor(244, 87, 69, 62)))
            self.drop_lane_highlight.setPen(QPen(QColor(PALETTE["accent"]), 1.4, Qt.PenStyle.DashLine))
        self.drop_lane_highlight.setVisible(True)

        if valid and start_sec is not None and self.drop_ghost_rect is not None and self.drop_insert_line is not None:
            gx = max(0.0, start_sec) * self.px_per_sec
            gw = max(18.0, duration_sec * self.px_per_sec)
            self.drop_ghost_rect.setRect(gx, y0 + 3.0, gw, max(22.0, rh - 6.0))
            self.drop_ghost_rect.setVisible(True)
            self.drop_insert_line.setLine(gx, 0, gx, max(240.0, self.scene.height()))
            self.drop_insert_line.setVisible(True)
        else:
            if self.drop_ghost_rect is not None:
                self.drop_ghost_rect.setVisible(False)
            if self.drop_insert_line is not None:
                self.drop_insert_line.setVisible(False)

    def clear_drop_feedback(self) -> None:
        if self.drop_lane_highlight is not None:
            self.drop_lane_highlight.setVisible(False)
        if self.drop_ghost_rect is not None:
            self.drop_ghost_rect.setVisible(False)
        if self.drop_insert_line is not None:
            self.drop_insert_line.setVisible(False)

    # ---- Async Strip & Waveform Caches ----
    def _ensure_strip_async(self, path: Path) -> None:
        worker = self.workers.submit_strip(path)
        if worker is not None:
            worker.signals.ready.connect(self._on_strip_ready)
            self.workers.start(worker)

    def _ensure_waveform_async(self, path: Path) -> None:
        worker = self.workers.submit_waveform(path)
        if worker is not None:
            worker.signals.ready.connect(self._on_waveform_ready)
            self.workers.start(worker)

    def _on_strip_ready(self, src_str: str, jpg_str: str) -> None:
        pm = QPixmap(jpg_str)
        if not pm.isNull():
            self._strip_cache[str(Path(src_str).resolve()).lower()] = pm
            self.scene.update()

    def _on_waveform_ready(self, src_str: str, peaks: list) -> None:
        self._wave_cache[str(Path(src_str).resolve()).lower()] = [float(x) for x in peaks]
        self.scene.update()

    def get_strip_pixmap(self, path: Path) -> Optional[QPixmap]:
        return self._strip_cache.get(str(Path(path).resolve()).lower())

    def get_waveform_peaks(self, path: Path) -> Optional[list[float]]:
        return self._wave_cache.get(str(Path(path).resolve()).lower())

    # ---- Editing Actions ----
    def _on_model_selection_changed(self, keys: list) -> None:
        key_set = set(keys or [])
        for k, gi in self._clip_items.items():
            desired = k in key_set
            if gi.isSelected() != desired:
                gi.setSelected(desired)
        first_item = self.model.find_item(*keys[0]) if keys else None
        self.item_selected_for_inspector.emit(first_item)

    def sync_selection_from_scene(self) -> None:
        keys = [
            (gi.item_ref.kind, gi.item_ref.item_id)
            for gi in self.scene.selectedItems()
            if isinstance(gi, TimelineClipItem)
        ]
        self.model.set_selection(keys)

    def action_split_at_playhead(self) -> int:
        cnt = self.model.split_at_playhead(self.model.selected_keys or None)
        if cnt == 0:
            self.controller.status_message_changed.emit(
                "Move Playhead inside an unlocked clip (>= 0.25s from edges) to split."
            )
        return cnt

    def action_delete_selected(self, *, ripple: bool = False) -> int:
        return self.model.delete_items(list(self.model.selected_keys), ripple=ripple)

    def action_duplicate_selected(self) -> None:
        self.model.duplicate_items(list(self.model.selected_keys))

    def action_select_all(self) -> None:
        for gi in self._clip_items.values():
            gi.setSelected(True)
        self.sync_selection_from_scene()

    def action_add_title(self) -> None:
        if self.model.project is None:
            return
        text, ok = QInputDialog.getText(self, "Add Title / Subtitle Card", "Title text:", text="Key Headline")
        if ok and text.strip():
            nid = self.model.add_title_graphic(text.strip())
            if nid is not None:
                self.model.set_selection([("graphic", nid)])

    def prompt_rename_track(self, track_id: str, current_name: str) -> None:
        new_name, ok = QInputDialog.getText(self, f"Rename Track {track_id}", "Track name:", text=current_name)
        if ok and new_name.strip():
            self.model.update_track(track_id, name=new_name.strip())

    def _show_add_track_menu(self) -> None:
        menu = QMenu(self)
        for kind, label in (
            ("video", "Add Video Track (V...)"),
            ("overlay", "Add B-Roll / Overlay Track (V...)"),
            ("subtitle", "Add Title / Subtitle Track (T...)"),
            ("audio", "Add Audio Track (A...)"),
        ):
            act = menu.addAction(label)
            act.triggered.connect(lambda _=False, k=kind: self.model.add_track(k))
        menu.exec(self.add_track_btn.mapToGlobal(self.add_track_btn.rect().bottomLeft()))

    def show_clip_context_menu(self, item_ref: TimelineItemRef, global_pos) -> None:
        menu = QMenu(self)
        act_split = menu.addAction("Split at Playhead (S)")
        act_split.triggered.connect(self.action_split_at_playhead)

        act_dup = menu.addAction("Duplicate (Ctrl+D)")
        act_dup.triggered.connect(self.action_duplicate_selected)

        act_copy = menu.addAction("Copy (Ctrl+C)")
        act_copy.triggered.connect(lambda: self.model.copy_items(self.model.selected_keys))

        if item_ref.kind in ("clip", "audio"):
            act_vol = menu.addAction(f"Audio Gain ({item_ref.gain:.2f}x)...")
            act_vol.triggered.connect(lambda: self._prompt_item_volume(item_ref))

        if item_ref.kind == "clip" and self.model.project:
            idx = next((i for i, c in enumerate(self.model.project.clips) if c.id == item_ref.item_id), -1)
            if 0 <= idx < len(self.model.project.clips) - 1:
                tr_menu = menu.addMenu("Transition to Next Clip")
                for ttype in ("crossfade", "dissolve", "fade_black", "slide_left", "zoom_in"):
                    ta = tr_menu.addAction(ttype)
                    ta.triggered.connect(lambda _=False, i=idx, tt=ttype: self.model.set_transition(i, tt, 0.45))

        menu.addSeparator()
        act_del = menu.addAction("Delete (Del)")
        act_del.triggered.connect(lambda: self.action_delete_selected(ripple=False))

        act_rdel = menu.addAction("Ripple Delete (Shift+Del)")
        act_rdel.triggered.connect(lambda: self.action_delete_selected(ripple=True))
        menu.exec(global_pos)

    def _prompt_item_volume(self, item_ref: TimelineItemRef) -> None:
        val, ok = QInputDialog.getDouble(
            self,
            "Adjust Clip Audio Gain",
            f"Gain multiplier for {item_ref.label} (0.0 = mute, 1.0 = original):",
            value=item_ref.gain,
            minValue=0.0,
            maxValue=2.0,
            decimals=2,
        )
        if ok:
            self.model.set_item_volume(item_ref.kind, item_ref.item_id, val)

    def _on_ruler_seek(self, sec: float) -> None:
        snapped, _ = self.model.snap_time(sec, threshold_sec=4.0 / max(5.0, self.px_per_sec))
        self.model.set_playhead(snapped)
        self.playhead_moved_by_user.emit(snapped)

    def _step_playhead(self, delta_frames: int) -> None:
        step = delta_frames / max(1.0, self.model.fps())
        new_t = self.model.set_playhead(self.model.playhead_sec + step)
        self.playhead_moved_by_user.emit(new_t)

    def _on_snap_toggled(self, enabled: bool) -> None:
        self.model.snap_enabled = bool(enabled)

    def _rescale_horizontal_only(self) -> None:
        """Fast zoom path: updates scene bounds, lanes, items & playhead without tearing down Qt track widgets."""
        if not self._lane_items and self.model.project is not None:
            self._rebuild_scene()
            return
        rows = self.track_row_layout()
        total_h = rows[-1][2] if rows else 280.0
        dur = max(30.0, self.model.sequence_duration() + 12.0)
        total_w = max(800.0, dur * self.px_per_sec)
        self.scene.setSceneRect(0, 0, total_w, total_h)
        for lane in self._lane_items:
            r = lane.rect()
            lane.setRect(0, r.y(), total_w, r.height())
        for gi in self._clip_items.values():
            gi.rescale_geometry(self.px_per_sec)
        self._last_playhead_px = -1.0
        self._update_playhead_graphics(self.model.playhead_sec)

    def set_zoom_px_per_sec(self, px_per_sec: float) -> None:
        clamped = max(12.0, min(240.0, float(px_per_sec)))
        if abs(clamped - self.px_per_sec) > 0.5:
            self.px_per_sec = clamped
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(int(round(clamped)))
            self.zoom_slider.blockSignals(False)
            self._rescale_horizontal_only()

    def fit_sequence(self) -> None:
        dur = max(5.0, self.model.sequence_duration())
        avail_w = max(240.0, self.view.viewport().width() - 32.0)
        self.set_zoom_px_per_sec(avail_w / dur)

    def set_playhead(self, seconds: float) -> None:
        self.model.set_playhead(seconds)

    # ---- Background Sequence Preview Render ----
    def is_sequence_preview_current(self) -> Optional[Path]:
        if self.model.project is None or not self.model.project.clips:
            return None
        cur_hash = self.model.timeline_structure_hash()
        if cur_hash == self._last_seq_hash and self._last_seq_video_path and self._last_seq_video_path.exists():
            return self._last_seq_video_path
        return None

    def request_sequence_preview(self) -> Optional[str]:
        """Render stitched low-res preview MP4 asynchronously via CreativeEngine without freezing GUI."""
        if self.model.project is None or not self.model.project.clips:
            self.controller.status_message_changed.emit("Add at least one clip to V1 before previewing the sequence.")
            return None

        cur_hash = self.model.timeline_structure_hash()
        if cur_hash == self._last_seq_hash and self._last_seq_video_path and self._last_seq_video_path.exists():
            self.sequence_preview_ready.emit(str(self._last_seq_video_path), cur_hash)
            return cur_hash

        preview_copy = self.model.build_preview_project_copy(prefer_proxies=True)
        if not preview_copy.clips:
            self.controller.status_message_changed.emit("V1 track has no enabled video clips to preview.")
            return None

        worker = self.workers.submit_sequence_preview(preview_copy, cur_hash)
        if worker is None:
            return cur_hash

        self.seq_loader.start("Rendering")
        self.preview_seq_btn.set_loading("Rendering")
        self.seq_status_lbl.setText("Seq: Rendering...")
        self.seq_status_lbl.setObjectName("badgeCoral")
        self.seq_status_lbl.style().unpolish(self.seq_status_lbl)
        self.seq_status_lbl.style().polish(self.seq_status_lbl)

        worker.signals.ready.connect(self._on_seq_preview_done)
        worker.signals.failed.connect(self._on_seq_preview_error)
        self.workers.start(worker)
        return cur_hash

    def _on_seq_preview_done(self, video_path_str: str, tl_hash: str) -> None:
        self._last_seq_hash = tl_hash
        self._last_seq_video_path = Path(video_path_str)
        self.seq_loader.finish("Ready")
        self.preview_seq_btn.set_success("Ready")
        self._update_seq_status_badge()
        self.sequence_preview_ready.emit(video_path_str, tl_hash)
        self.controller.status_message_changed.emit(f"Sequence preview ready: {self._last_seq_video_path.name}")

    def _on_seq_preview_error(self, err: str, _tl_hash: str) -> None:
        self.seq_loader.fail("Error")
        self.preview_seq_btn.set_error("Failed", auto_reset_ms=2500)
        self.seq_status_lbl.setText("Seq: Render Error")
        self.seq_status_lbl.setObjectName("badgeDanger")
        self.seq_status_lbl.style().unpolish(self.seq_status_lbl)
        self.seq_status_lbl.style().polish(self.seq_status_lbl)
        self.sequence_preview_failed.emit(err)
        self.controller.status_message_changed.emit(f"Sequence preview failed: {err}")

    def shutdown_workers(self) -> None:
        self.workers.wait_for_done(2500)
