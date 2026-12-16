"""
Native PySide6 StatefulButton (IDLE / LOADING / SUCCESS / ERROR / CANCELLED).

Features:
  - Subclasses QPushButton directly: inherits all QSS button roles, shortcuts,
    accessibility, focus rings, and existing signal/slot wiring.
  - Zero layout shift: locks minimum width during active non-idle transitions.
  - Prevents accidental duplicate triggers while state == "loading".
  - Crisp inline QPainter arc spinner / checkmark / X mark centered with exact
    6px icon-to-text gap (zero overlap, zero leading-space hacks).
  - Timer stops immediately when state != "loading" or on hideEvent().
  - Honors reduced-motion preference.
"""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QStyle, QStyleOptionButton, QStylePainter, QWidget

from ui.theme import ANIM_DURATIONS_MS, PALETTE, is_reduced_motion_enabled

_INDICATOR_SZ = 11.0
_INDICATOR_GAP = 6.0


class StatefulButton(QPushButton):
    """QPushButton augmented with real async task lifecycle visual states."""

    def __init__(
        self,
        text: str = "",
        parent: Optional[QWidget] = None,
        *,
        role: Optional[str] = None,
        control_tier: Optional[str] = None,
        success_hold_ms: int = ANIM_DURATIONS_MS["button_success_hold"],
    ):
        super().__init__(text, parent)
        if role:
            self.setObjectName(role)
        if control_tier:
            self.setProperty("controlTier", control_tier)
        self._idle_text = text
        self._idle_icon = self.icon()
        self._state = "idle"
        self._status_label = text
        self._success_hold_ms = max(300, int(success_hold_ms))
        self._angle_deg = 0.0
        self._locked_min_w: Optional[int] = None
        self._last_tick = 0.0

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(32)
        self._spin_timer.timeout.connect(self._on_spin_tick)

        self._reset_timer = QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.timeout.connect(self.reset_state)

    # ------------------------------------------------------------------
    # State API
    # ------------------------------------------------------------------
    def button_state(self) -> str:
        return self._state

    def is_loading(self) -> bool:
        return self._state == "loading"

    def is_animating(self) -> bool:
        return self._spin_timer.isActive()

    def set_state(
        self,
        state: str,
        label: Optional[str] = None,
        *,
        auto_reset_ms: Optional[int] = None,
    ) -> None:
        st = (state or "idle").lower()
        if st not in ("idle", "loading", "success", "error", "cancelled"):
            st = "idle"

        prev = self._state
        if prev == "idle" and st != "idle":
            self._idle_text = super().text()
            self._idle_icon = self.icon()
            self._locked_min_w = max(self.width(), self.sizeHint().width())
            if self._locked_min_w > 0:
                self.setMinimumWidth(self._locked_min_w)

        self._reset_timer.stop()
        self._state = st

        if st == "idle":
            self._spin_timer.stop()
            self._status_label = label if label is not None else self._idle_text
            super().setText(self._status_label)
            if not self._idle_icon.isNull():
                super().setIcon(self._idle_icon)
            if self._locked_min_w is not None:
                self.setMinimumWidth(0)
                self._locked_min_w = None
            self.setProperty("uiState", "")
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif st == "loading":
            txt = label if label is not None else f"{self._idle_text}..."
            self._status_label = txt
            super().setText(txt)
            self.setProperty("uiState", "loading")
            self.setCursor(Qt.CursorShape.BusyCursor)
            self._last_tick = time.monotonic()
            if self.isVisible() and not is_reduced_motion_enabled():
                self._spin_timer.start()
        elif st == "success":
            self._spin_timer.stop()
            txt = label if label is not None else "Done"
            self._status_label = txt
            super().setText(txt)
            self.setProperty("uiState", "success")
            self.setCursor(Qt.CursorShape.ArrowCursor)
            hold = self._success_hold_ms if auto_reset_ms is None else auto_reset_ms
            if hold > 0:
                self._reset_timer.start(hold)
        elif st == "error":
            self._spin_timer.stop()
            txt = label if label is not None else "Failed"
            self._status_label = txt
            super().setText(txt)
            self.setProperty("uiState", "error")
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if auto_reset_ms and auto_reset_ms > 0:
                self._reset_timer.start(auto_reset_ms)
        else:  # cancelled
            self._spin_timer.stop()
            self.set_state("idle", label=self._idle_text)
            return

        self.updateGeometry()
        self.setAccessibleDescription(f"{self._idle_text} ({self._state})")
        self.update()

    def set_loading(self, label: Optional[str] = None) -> None:
        self.set_state("loading", label=label)

    def set_success(self, label: Optional[str] = None, *, auto_reset_ms: Optional[int] = None) -> None:
        self.set_state("success", label=label, auto_reset_ms=auto_reset_ms)

    def set_error(self, label: Optional[str] = None, *, auto_reset_ms: Optional[int] = None) -> None:
        self.set_state("error", label=label, auto_reset_ms=auto_reset_ms)

    def set_cancelled(self) -> None:
        self.set_state("cancelled")

    def reset_state(self) -> None:
        self.set_state("idle")

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        if self._state in ("loading", "success", "error"):
            extra = int(_INDICATOR_SZ + _INDICATOR_GAP + 4)
            return QSize(max(base.width() + extra, self._locked_min_w or 0), base.height())
        return base

    # ------------------------------------------------------------------
    # Guard against duplicate triggers while loading
    # ------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._state == "loading":
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._state == "loading":
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._state == "loading" and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Animation & Painting
    # ------------------------------------------------------------------
    def _on_spin_tick(self) -> None:
        if self._state != "loading" or not self.isVisible():
            self._spin_timer.stop()
            return
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._angle_deg = (self._angle_deg + 360.0 * dt * 1.15) % 360.0
        self.update()

    def _indicator_color(self) -> QColor:
        obj = self.objectName()
        if self._state == "error":
            return QColor(PALETTE["text_on_coral"] if obj == "primaryButton" else PALETTE["danger"])
        if obj in ("primaryButton", "sandButton"):
            return QColor(PALETTE["brand_black"])
        if self._state == "success":
            return QColor(PALETTE["success_text"])
        return QColor(PALETTE["brand_sand"])

    def _text_color(self) -> QColor:
        if not self.isEnabled():
            return QColor(PALETTE["text_muted"])
        obj = self.objectName()
        if obj == "primaryButton":
            return QColor(PALETTE["text_on_coral"])
        if obj == "sandButton":
            return QColor(PALETTE["text_on_sand"])
        if obj == "cyprusButton":
            return QColor(PALETTE["text_on_cyprus"])
        if obj == "dangerButton":
            return QColor(PALETTE["danger_text"])
        return QColor(PALETTE["text_primary"])

    def paintEvent(self, event) -> None:
        if self._state not in ("loading", "success", "error"):
            super().paintEvent(event)
            return

        # Draw QSS bevel/background/border/focus cleanly without overlapping Qt text
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        opt.icon = QIcon()
        sp = QStylePainter(self)
        sp.drawControl(QStyle.ControlElement.CE_PushButtonBevel, opt)
        sp.end()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(self.font())
        fm = QFontMetrics(self.font())

        txt = self.text()
        avail_txt_w = max(12.0, self.width() - 16.0 - (_INDICATOR_SZ + _INDICATOR_GAP if txt else 0.0))
        elided = fm.elidedText(txt, Qt.TextElideMode.ElideRight, int(avail_txt_w)) if txt else ""
        tw = float(fm.horizontalAdvance(elided)) if elided else 0.0

        total_w = _INDICATOR_SZ + ((_INDICATOR_GAP + tw) if elided else 0.0)
        start_x = (self.width() - total_w) / 2.0
        cy = self.height() / 2.0
        cx = start_x + _INDICATOR_SZ / 2.0
        rect = QRectF(cx - _INDICATOR_SZ / 2.0, cy - _INDICATOR_SZ / 2.0, _INDICATOR_SZ, _INDICATOR_SZ)

        col = self._indicator_color()
        if self._state == "loading":
            track = QColor(col)
            track.setAlpha(60)
            p.setPen(QPen(track, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(rect)
            p.setPen(QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            start_angle = int(-self._angle_deg * 16)
            p.drawArc(rect, start_angle, 110 * 16)
        elif self._state == "success":
            p.setPen(QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx - 4.0, cy + 0.2), QPointF(cx - 1.1, cy + 3.2))
            p.drawLine(QPointF(cx - 1.1, cy + 3.2), QPointF(cx + 4.2, cy - 3.0))
        elif self._state == "error":
            p.setPen(QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx - 3.5, cy - 3.5), QPointF(cx + 3.5, cy + 3.5))
            p.drawLine(QPointF(cx + 3.5, cy - 3.5), QPointF(cx - 3.5, cy + 3.5))

        if elided:
            p.setPen(self._text_color())
            txt_x = start_x + _INDICATOR_SZ + _INDICATOR_GAP
            p.drawText(
                QRectF(txt_x, 0.0, tw + 2.0, float(self.height())),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                elided,
            )
        p.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._state == "loading" and not is_reduced_motion_enabled() and not self._spin_timer.isActive():
            self._last_tick = time.monotonic()
            self._spin_timer.start()

    def hideEvent(self, event) -> None:
        if self._spin_timer.isActive():
            self._spin_timer.stop()
        super().hideEvent(event)
