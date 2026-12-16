"""
Native PySide6 recreation of @react-bits/WakeSlider-JS-CSS for HYPERION.

Purpose: Time-position scrubbing ONLY (video preview seek & timeline position).
Do NOT use for volume, zoom, color, opacity, or effect parameter sliders.

Design identity (exact HYPERION palette — zero purple):
  - Played/active bars: Coral Orange #F45745
  - Inactive bars:      Cyprus-derived #163331
  - Crest highlight:    Warm coral highlight #F79B8F during motion wave
  - Optional time text: Sand Dune #F0EDE5

Physics faithfully mirror WakeSlider's velocity-driven spring wave (`SETTLE=9.23`,
`FULL_SPEED=320`, `MIN_REACH=1.5`, `reach=6`, `skew=0.6`, `glide=0.3`, `smoothing=100`).
Timers stop completely once settled (`FLAT=0.002`) or hidden or under reduced motion.

Provides drop-in `QSlider`-compatible methods/signals (`minimum`, `maximum`, `value`,
`setValue`, `setRange`, `isSliderDown`, `sliderPressed`, `sliderMoved`, `sliderReleased`,
`valueChanged`) plus frame-accurate helpers (`set_frame_range`, `value_to_seconds`,
`set_seconds`) respecting any project FPS (`24`, `25`, `30`, `50`, `60`, ...).
"""

from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme import PALETTE, is_reduced_motion_enabled

_SETTLE = 9.23
_FULL_SPEED = 320.0
_MIN_REACH = 1.5
_FLAT = 0.002


def _clamp(v: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, v))


def _smoothstep(s: float) -> float:
    return s * s * (3.0 - 2.0 * s)


class HyperionWakeSlider(QWidget):
    """32-bar animated frame-accurate scrub control."""

    sliderPressed = Signal()
    sliderMoved = Signal(int)
    sliderReleased = Signal()
    valueChanged = Signal(int)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        bars: int = 32,
        height_px: int = 28,
        rest_ratio: float = 0.30,
        gap_px: float = 3.0,
        reach: float = 6.0,
        skew: float = 0.6,
        glide: float = 0.3,
        smoothing: float = 100.0,
        sensitivity: float = 1.0,
        show_value: bool = False,
        format_value: Optional[Callable[[int], str]] = None,
        aria_label: str = "Timeline Scrubber",
    ):
        super().__init__(parent)
        self._min = 0
        self._max = 900  # updated via set_frame_range(duration_sec, fps)
        self._value = 0
        self._step = 1
        self._page_step = 30
        self._fps = 30.0
        self._duration_sec = 30.0
        self._bars = max(8, int(bars))
        self._rest = _clamp(rest_ratio, 0.14, 0.55)
        self._gap = max(1.5, float(gap_px))
        self._reach = max(1.5, float(reach))
        self._skew = _clamp(skew, 0.0, 1.0)
        self._glide = max(0.08, float(glide))
        self._smoothing = max(20.0, float(smoothing))
        self._sensitivity = max(0.2, float(sensitivity))
        self._show_value = bool(show_value)
        self._format_value = format_value

        self._active_col = QColor(PALETTE["accent"])
        self._inactive_col = QColor("#163331")
        self._crest_col = QColor(PALETTE["accent_text"])
        self._text_col = QColor(PALETTE["text_primary"])
        self._font = QFont("Consolas", 8)

        # Spring state (head % [0..100], velocity %/s)
        self._target_pct = 0.0
        self._head_pct = 0.0
        self._head_vel = 0.0
        self._raw_vel = 0.0
        self._smooth_vel = 0.0
        self._smooth_vel_deriv = 0.0
        self._dragging = False
        self._instant = False
        self._last_tick = time.monotonic()

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self.setFixedHeight(max(24, int(height_px)))
        self.setMinimumWidth(140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName(aria_label)

    # ------------------------------------------------------------------
    # QSlider-compatible API
    # ------------------------------------------------------------------
    def minimum(self) -> int:
        return self._min

    def maximum(self) -> int:
        return self._max

    def setRange(self, minimum: int, maximum: int) -> None:
        lo = int(minimum)
        hi = max(lo, int(maximum))
        self._min = lo
        self._max = hi
        self._value = int(_clamp(self._value, lo, hi))
        self._target_pct = self._pct(self._value)
        if not self._timer.isActive():
            self._head_pct = self._target_pct
        self.update()

    def singleStep(self) -> int:
        return self._step

    def setSingleStep(self, step: int) -> None:
        self._step = max(1, int(step))

    def pageStep(self) -> int:
        return self._page_step

    def setPageStep(self, step: int) -> None:
        self._page_step = max(1, int(step))

    def value(self) -> int:
        return self._value

    def setValue(self, val: int) -> None:
        clamped = int(_clamp(round(val), self._min, self._max))
        if clamped == self._value and abs(self._pct(clamped) - self._target_pct) < 1e-4:
            return
        self._value = clamped
        self._target_pct = self._pct(clamped)
        if is_reduced_motion_enabled() or not self.isVisible():
            self._head_pct = self._target_pct
            self._smooth_vel = 0.0
            self._head_vel = 0.0
            self._timer.stop()
        else:
            self._kick_timer()
        if not self.signalsBlocked():
            self.valueChanged.emit(clamped)
        self.setAccessibleDescription(f"Frame {clamped} of {self._max}")
        self.update()

    def isSliderDown(self) -> bool:
        return self._dragging

    def is_animating(self) -> bool:
        return self._timer.isActive()

    # ------------------------------------------------------------------
    # Frame-accurate timebase API
    # ------------------------------------------------------------------
    def set_frame_range(self, duration_sec: float, fps: float) -> None:
        self._fps = max(1.0, float(fps or 30.0))
        self._duration_sec = max(0.0, float(duration_sec or 0.0))
        total_frames = max(1, int(round(self._duration_sec * self._fps)))
        self._page_step = max(1, int(round(self._fps)))
        self.setRange(0, total_frames)

    def fps(self) -> float:
        return self._fps

    def duration_sec(self) -> float:
        return self._duration_sec

    def value_to_seconds(self, frame_idx: Optional[int] = None) -> float:
        idx = self._value if frame_idx is None else int(_clamp(frame_idx, self._min, self._max))
        if self._fps <= 0:
            return 0.0
        return min(self._duration_sec, idx / self._fps) if self._duration_sec > 0 else idx / self._fps

    def set_seconds(self, sec: float, *, instant: bool = False) -> None:
        clamped_s = _clamp(float(sec), 0.0, self._duration_sec if self._duration_sec > 0 else float(sec))
        frame_idx = int(_clamp(round(clamped_s * self._fps), self._min, self._max))
        if instant:
            self._value = frame_idx
            p = self._pct(frame_idx)
            self._target_pct = p
            self._head_pct = p
            self._head_vel = 0.0
            self._smooth_vel = 0.0
            self._timer.stop()
            if not self.signalsBlocked():
                self.valueChanged.emit(frame_idx)
            self.update()
        else:
            self.setValue(frame_idx)

    # ------------------------------------------------------------------
    # Spring Wake Physics
    # ------------------------------------------------------------------
    def _pct(self, val: int) -> float:
        span = self._max - self._min
        if span <= 0:
            return 0.0
        return ((val - self._min) / float(span)) * 100.0

    def _kick_timer(self) -> None:
        self._last_tick = time.monotonic()
        if not self._timer.isActive() and self.isVisible() and not is_reduced_motion_enabled():
            self._timer.start()

    def _on_tick(self) -> None:
        if not self.isVisible() or is_reduced_motion_enabled():
            self._head_pct = self._target_pct
            self._head_vel = 0.0
            self._smooth_vel = 0.0
            self._timer.stop()
            self.update()
            return

        now = time.monotonic()
        dt = max(0.001, min(0.04, now - self._last_tick))
        self._last_tick = now

        # Critically damped head spring (stiffness = w0^2, damping = 2*w0)
        w0 = _SETTLE / self._glide
        disp = self._target_pct - self._head_pct
        accel = (w0 * w0) * disp - (2.0 * w0) * self._head_vel
        self._head_vel += accel * dt
        self._head_pct += self._head_vel * dt

        # Velocity smoothing spring for wave crest amplitude
        wv = 2000.0 / self._smoothing
        v_disp = self._head_vel - self._smooth_vel
        v_accel = (wv * wv) * v_disp - (2.5 * wv) * self._smooth_vel_deriv
        self._smooth_vel_deriv += v_accel * dt
        self._smooth_vel += self._smooth_vel_deriv * dt

        amp = _smoothstep(_clamp((abs(self._smooth_vel) * self._sensitivity) / _FULL_SPEED, 0.0, 1.0))
        self.update()

        if abs(disp) < 0.04 and abs(self._head_vel) < 0.15 and amp < _FLAT:
            self._head_pct = self._target_pct
            self._head_vel = 0.0
            self._smooth_vel = 0.0
            self._smooth_vel_deriv = 0.0
            self._timer.stop()
            self.update()

    # ------------------------------------------------------------------
    # Interaction
    # ------------------------------------------------------------------
    def _track_width(self) -> float:
        reserve = 56.0 if self._show_value else 0.0
        return max(40.0, self.width() - reserve - 4.0)

    def _commit_from_x(self, x: float, *, from_drag: bool = False) -> None:
        tw = self._track_width()
        ratio = _clamp((x - 2.0) / tw, 0.0, 1.0)
        target = int(round(self._min + ratio * (self._max - self._min)))
        changed = target != self._value
        self._value = target
        self._target_pct = self._pct(target)
        self._kick_timer()
        if changed:
            if not self.signalsBlocked():
                self.valueChanged.emit(target)
                if from_drag:
                    self.sliderMoved.emit(target)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.isEnabled() or event.button() != Qt.MouseButton.LeftButton:
            return
        self._dragging = True
        self._instant = False
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.setFocus()
        self.sliderPressed.emit()
        self._commit_from_x(event.position().x(), from_drag=True)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and self.isEnabled():
            self._commit_from_x(event.position().x(), from_drag=True)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._commit_from_x(event.position().x(), from_drag=False)
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.sliderReleased.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self.isEnabled():
            return
        k = event.key()
        delta_map = {
            Qt.Key.Key_Right: self._value + self._step,
            Qt.Key.Key_Up: self._value + self._step,
            Qt.Key.Key_Left: self._value - self._step,
            Qt.Key.Key_Down: self._value - self._step,
            Qt.Key.Key_PageUp: self._value + self._page_step,
            Qt.Key.Key_PageDown: self._value - self._page_step,
            Qt.Key.Key_Home: self._min,
            Qt.Key.Key_End: self._max,
        }
        if k in delta_map:
            nxt = int(_clamp(delta_map[k], self._min, self._max))
            self._value = nxt
            p = self._pct(nxt)
            self._target_pct = p
            self._head_pct = p
            self._head_vel = 0.0
            self._smooth_vel = 0.0
            self._timer.stop()
            self.sliderMoved.emit(nxt)
            self.valueChanged.emit(nxt)
            self.sliderReleased.emit()
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def sizeHint(self) -> QSize:
        return QSize(280, self.height())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)

        tw = self._track_width()
        h = float(self.height())
        usable_h = max(14.0, h - 4.0)
        n = self._bars
        total_gap = self._gap * (n - 1)
        bar_w = max(2.0, (tw - total_gap) / n)
        radius = min(bar_w / 2.0, 3.0)

        head_pct = self._target_pct if is_reduced_motion_enabled() else self._head_pct
        h_idx = (head_pct / 100.0) * (n - 1)
        v = 0.0 if is_reduced_motion_enabled() else self._smooth_vel
        amp = _smoothstep(_clamp((abs(v) * self._sensitivity) / _FULL_SPEED, 0.0, 1.0))
        direction = 1.0 if v >= 0 else -1.0
        r = _MIN_REACH + (self._reach - _MIN_REACH) * amp
        behind = r * (1.0 + self._skew)
        ahead = r * (1.0 - 0.5 * self._skew)
        lit = int(round(h_idx))

        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n):
            bx = 2.0 + i * (bar_w + self._gap)
            d = i - h_idx
            R = behind if (d * direction) < 0 else ahead
            lift = (amp * (math.cos((math.pi * d) / (2.0 * R)) ** 2)) if abs(d) < R else 0.0
            frac = self._rest + lift * (1.0 - self._rest)
            bh = max(4.0, usable_h * frac)
            by = (h - bh) / 2.0

            base = self._active_col if i <= lit else self._inactive_col
            p.setBrush(base)
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), radius, radius)

            if lift > 0.08 and i <= lit:
                crest = QColor(self._crest_col)
                crest.setAlphaF(min(0.65, lift * 0.65))
                p.setBrush(crest)
                p.drawRoundedRect(QRectF(bx, by, bar_w, bh), radius, radius)

        if self._show_value:
            txt = self._format_value(self._value) if self._format_value else str(self._value)
            p.setFont(self._font)
            p.setPen(self._text_col)
            p.drawText(QRectF(tw + 6.0, 0.0, 50.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, txt)
        p.end()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)
