"""
Native PySide6 recreation of @react-bits/PromptBar-JS-CSS for HYPERION.

Design identity (exact palette — zero purple/unrelated hues):
  - Composer surface:  #000000 / #0B0C0B with subtle #212725 border
  - Primary Send/Stop: #F45745 (Coral Orange) with #000000 ink when armed/busy
  - Neutral ink/text:  #F0EDE5 (Sand Dune)
  - Secondary accent:  #004643 (Cyprus) gliding highlight pill & chips

All capabilities map strictly to real HYPERION backend services:
  - Multiline auto-growing input (1..5 rows), Enter sends, Shift+Enter newline, IME-safe
  - `+` Source menu: real file/image attachments, low-res frame toggle, Web search (disabled honestly)
  - Real configured model selector (`offline_planner` + settings Gemini models only)
  - Real official `thinking_level` effort slider (disabled honestly on Offline Planner)
  - Real slash commands (`/explain`, `/summarize`, `/pauses`, `/captions`, `/grade`, `/help`)
  - Real local voice dictation (cached faster-whisper CPU INT8 + QAudioSource)
  - Animated Send (↑) <-> Stop (■) morph triggering cooperative cancellation
  - Subtle typing sparkle pulse ONLY when typing at top effort on a live Gemini model
  - Zero running timers while idle; honors reduced-motion preference
"""

from __future__ import annotations

import math
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    QEasingCurve,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.ai_assistant import (
    MODEL_DEFAULT_EFFORT,
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_TEXT_EXTS,
    get_supported_efforts,
    list_configured_ai_models,
)
from ui.components.voice_dictation import VoiceDictationController
from ui.theme import CONTROL_H, ICON_SIZES, PALETTE, RADII, SPACING, is_reduced_motion_enabled, make_studio_icon, set_dynamic_prop

_ARROW_UP = [
    (12.0, 4.5), (18.5, 11.0), (14.25, 11.0), (14.25, 19.5),
    (9.75, 19.5), (9.75, 11.0), (5.5, 11.0),
]
_SQUARE = [
    (12.0, 6.2), (17.8, 6.2), (17.8, 12.0), (17.8, 17.8),
    (6.2, 17.8), (6.2, 12.0), (6.2, 6.2),
]

SUPPORTED_SLASH_COMMANDS: list[dict[str, str]] = [
    {"key": "explain", "name": "/explain", "description": "Inspect selected clip & timeline status"},
    {"key": "summarize", "name": "/summarize", "description": "Summarize project & chat thread"},
    {"key": "pauses", "name": "/pauses", "description": "Scan clip audio for long silences"},
    {"key": "captions", "name": "/captions", "description": "Propose animated SRT captions"},
    {"key": "grade", "name": "/grade", "description": "Propose cinematic color grade"},
    {"key": "help", "name": "/help", "description": "List supported HYPERION commands"},
]

_TOKEN_RE = re.compile(r"(^|\s)(/)([\w-]*)$")


@dataclass
class _MenuRow:
    key: str
    name: str
    description: str = ""
    tag: str = ""
    checked: bool = False
    disabled: bool = False
    icon: str = ""


class HyperionSendControl(QPushButton):
    """Animated Send-arrow <-> Stop-square morphing control (zero idle timers)."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__("", parent)
        self.setFixedSize(26, 26)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._busy = False
        self._armed = False
        self._pressed = False
        self._hovered = False
        self._morph_t = 0.0  # 0 = send arrow, 1 = stop square
        self._dir = 1.0

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

        self.setAccessibleName("Send prompt")
        self.setToolTip("Send prompt (Enter)")

    def is_busy(self) -> bool:
        return self._busy

    def set_state(self, *, busy: bool, armed: bool) -> None:
        prev_busy = self._busy
        self._busy = bool(busy)
        self._armed = bool(armed) or self._busy
        self.setEnabled(self._armed)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._armed else Qt.CursorShape.ArrowCursor)
        self.setAccessibleName("Stop AI request" if self._busy else "Send prompt")
        self.setToolTip("Stop AI request (Esc / Click)" if self._busy else "Send prompt (Enter)")

        if self._busy != prev_busy:
            self._dir = 1.0 if self._busy else -1.0
            target = 1.0 if self._busy else 0.0
            if is_reduced_motion_enabled():
                self._anim.stop()
                self._morph_t = target
            else:
                self._anim.stop()
                self._anim.setStartValue(self._morph_t)
                self._anim.setEndValue(target)
                self._anim.start()
        self.update()

    def _on_anim_val(self, val) -> None:
        self._morph_t = float(val)
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._armed:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())

        if self._armed:
            bg = QColor(PALETTE["accent_pressed"] if self._pressed else (PALETTE["accent_hover"] if self._hovered else PALETTE["accent"]))
            fg = QColor(PALETTE["text_on_coral"])
        else:
            bg = QColor(PALETTE["bg_surface"])
            fg = QColor(PALETTE["text_muted"])

        p.save()
        if self._pressed and not is_reduced_motion_enabled():
            p.translate(w / 2.0, h / 2.0)
            p.scale(0.94, 0.94)
            p.translate(-w / 2.0, -h / 2.0)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), RADII["lg"], RADII["lg"])

        # Morph glyph between arrow (t=0) and stop square (t=1)
        t = self._morph_t
        goo = 0.0 if is_reduced_motion_enabled() else math.sin(t * math.pi)
        sx = 1.0 - 0.12 * goo
        sy = 1.0 / max(0.5, sx)
        p.translate(w / 2.0, h / 2.0)
        if goo > 0.001:
            p.rotate(self._dir * 8.0 * goo)
            p.scale(sx, sy)
        scale = 16.0 / 24.0
        p.scale(scale, scale)
        p.translate(-12.0, -12.0)

        poly = QPolygonF([
            QPointF(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            for a, b in zip(_ARROW_UP, _SQUARE)
        ])
        p.setBrush(fg)
        p.setPen(QPen(fg, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(poly)
        p.restore()
        p.end()


class _PromptMenuPopup(QWidget):
    """Floating popup above PromptBar supporting gliding list rows & effort slider."""

    row_picked = Signal(str)
    effort_picked = Signal(str)
    dismissed = Signal()

    PAD = 4.0
    ROW_H = 34.0
    ROW_GAP = 1.0

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(
            parent,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._kind = "list"  # "list" | "effort"
        self._rows: list[_MenuRow] = []
        self._active_idx = 0
        self._pill_y = self.PAD
        self._pill_target_y = self.PAD
        self._efforts: list[tuple[str, str]] = []
        self._effort_idx = 0
        self._dragging_effort = False

        self._font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        self._desc_font = QFont("Segoe UI", 7)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)
        self._last_tick = time.monotonic()

    def open_rows(self, anchor_global: QRectF, rows: list[_MenuRow], *, min_w: int = 230, selected_key: str = "") -> None:
        self._kind = "list"
        self._rows = list(rows)
        self._active_idx = next((i for i, r in enumerate(rows) if r.key == selected_key and not r.disabled), -1)
        if self._active_idx < 0:
            self._active_idx = next((i for i, r in enumerate(rows) if not r.disabled), 0)
        fm = QFontMetrics(self._font)
        dfm = QFontMetrics(self._desc_font)
        w = float(min_w)
        for r in self._rows:
            rw = 24.0 + fm.horizontalAdvance(r.name) + 28.0
            if r.description:
                rw += min(170.0, float(dfm.horizontalAdvance(r.description))) + 10.0
            if r.tag:
                rw += float(dfm.horizontalAdvance(r.tag)) + 12.0
            w = max(w, rw)
        w = min(380.0, w + self.PAD * 2.0)
        h = self.PAD * 2.0 + max(1, len(self._rows)) * self.ROW_H + max(0, len(self._rows) - 1) * self.ROW_GAP
        self._pill_y = self.PAD + max(0, self._active_idx) * (self.ROW_H + self.ROW_GAP)
        self._pill_target_y = self._pill_y
        self._position_and_show(anchor_global, int(math.ceil(w)), int(math.ceil(h)))

    def open_effort(self, anchor_global: QRectF, efforts: list[tuple[str, str]], current_key: str) -> None:
        self._kind = "effort"
        self._efforts = list(efforts)
        self._effort_idx = next((i for i, (k, _l) in enumerate(efforts) if k == current_key), 0)
        self._position_and_show(anchor_global, 240, 88)

    def _position_and_show(self, anchor: QRectF, w: int, h: int) -> None:
        self.resize(w, h)
        scr = QGuiApplication.screenAt(anchor.center().toPoint()) or QGuiApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1080)
        gap = 6.0
        y = anchor.top() - gap - h
        if y < avail.top() + 8:
            y = min(avail.bottom() - h - 8, anchor.bottom() + gap)
        x = max(avail.left() + 8, min(avail.right() - w - 8, anchor.left()))
        self.move(int(x), int(y))
        self.show()
        self.setFocus()
        self.update()

    def _set_active(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._rows) or self._rows[idx].disabled:
            return
        self._active_idx = idx
        self._pill_target_y = self.PAD + idx * (self.ROW_H + self.ROW_GAP)
        if is_reduced_motion_enabled():
            self._pill_y = self._pill_target_y
            self.update()
        else:
            self._last_tick = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()

    def _on_tick(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_tick))
        self._last_tick = now
        k = 1.0 - math.exp(-dt * 19.0)
        if abs(self._pill_target_y - self._pill_y) > 0.25:
            self._pill_y += (self._pill_target_y - self._pill_y) * k
            self.update()
        else:
            self._pill_y = self._pill_target_y
            self._timer.stop()
            self.update()

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def _effort_from_x(self, x: float) -> None:
        if not self._efforts:
            return
        pad_x = 24.0
        ratio = max(0.0, min(1.0, (x - pad_x) / max(1.0, self.width() - pad_x * 2.0)))
        idx = int(round(ratio * (len(self._efforts) - 1)))
        if idx != self._effort_idx:
            self._effort_idx = idx
            self.effort_picked.emit(self._efforts[idx][0])
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        p.setBrush(QColor(PALETTE["bg_elevated"]))
        p.setPen(QPen(QColor(PALETTE["border_strong"]), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), RADII["lg"], RADII["lg"])

        if self._kind == "effort":
            lbl_val = self._efforts[self._effort_idx][1] if self._efforts else "N/A"
            is_top = len(self._efforts) > 1 and self._effort_idx == len(self._efforts) - 1
            p.setFont(self._font)
            p.setPen(QColor(PALETTE["text_muted"]))
            p.drawText(QRectF(14, 10, 80, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Effort")
            p.setPen(QColor(PALETTE["accent"] if is_top else PALETTE["text_primary"]))
            p.drawText(QRectF(56, 10, 120, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl_val)
            p.setFont(self._desc_font)
            p.setPen(QColor(PALETTE["text_muted"]))
            p.drawText(QRectF(14, 30, w - 28, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Faster")
            p.drawText(QRectF(14, 30, w - 28, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Deeper")

            # Track capsule wider than dot centers so endpoint dots stay cleanly inside
            pad_x = 24.0
            cap_inset = 8.0
            track_y = 54.0
            track_h = 18.0
            track_w = w - pad_x * 2.0
            cap_x = pad_x - cap_inset
            cap_w = track_w + cap_inset * 2.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(PALETTE["bg_surface"]))
            p.drawRoundedRect(QRectF(cap_x, track_y, cap_w, track_h), 9.0, 9.0)

            n = max(1, len(self._efforts) - 1)
            frac = self._effort_idx / float(n)
            tx = pad_x + frac * track_w
            if self._effort_idx > 0:
                p.setBrush(QColor(PALETTE["accent"] if is_top else PALETTE["cyprus"]))
                p.drawRoundedRect(QRectF(cap_x, track_y, max(track_h, (tx - cap_x) + cap_inset), track_h), 9.0, 9.0)

            # Dots
            p.setBrush(QColor(PALETTE["text_muted"]))
            for i in range(len(self._efforts)):
                dx = pad_x + (i / float(n)) * track_w
                p.drawEllipse(QPointF(dx, track_y + track_h / 2.0), 2.0, 2.0)

            # Thumb
            p.setBrush(QColor(PALETTE["brand_sand"]))
            p.drawRoundedRect(QRectF(tx - 6.0, track_y - 3.0, 12.0, track_h + 6.0), 6.0, 6.0)
            p.end()
            return

        # Gliding highlight pill
        if self._rows and 0 <= self._active_idx < len(self._rows) and not self._rows[self._active_idx].disabled:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(PALETTE["cyprus"]))
            p.drawRoundedRect(QRectF(self.PAD, self._pill_y, w - self.PAD * 2.0, self.ROW_H), RADII["sm"] + 1, RADII["sm"] + 1)

        fm = QFontMetrics(self._font)
        dfm = QFontMetrics(self._desc_font)
        for i, row in enumerate(self._rows):
            ry = self.PAD + i * (self.ROW_H + self.ROW_GAP)
            is_act = i == self._active_idx and not row.disabled
            p.setOpacity(0.42 if row.disabled else 1.0)
            left_x = self.PAD + 9.0
            right_x = w - self.PAD - 8.0

            if row.checked:
                cx = right_x - 6.0
                cy = ry + self.ROW_H / 2.0
                chk_c = QColor(PALETTE["brand_sand"] if is_act else PALETTE["accent"])
                p.setPen(QPen(chk_c, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(cx - 3.5, cy + 0.2), QPointF(cx - 1.0, cy + 2.8))
                p.drawLine(QPointF(cx - 1.0, cy + 2.8), QPointF(cx + 3.6, cy - 2.6))
                right_x -= 18.0

            if row.tag:
                tw = float(dfm.horizontalAdvance(row.tag))
                p.setFont(self._desc_font)
                p.setPen(QColor(PALETTE["text_secondary"] if is_act else PALETTE["text_muted"]))
                p.drawText(QRectF(right_x - tw - 2.0, ry, tw + 2.0, self.ROW_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, row.tag)
                right_x -= tw + 10.0

            p.setFont(self._font)
            p.setPen(QColor(PALETTE["text_on_cyprus"] if is_act else PALETTE["text_primary"]))
            nw = float(fm.horizontalAdvance(row.name))
            p.drawText(QRectF(left_x, ry, min(nw + 4.0, right_x - left_x), self.ROW_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row.name)
            left_x += nw + 10.0

            if row.description and right_x - left_x > 30:
                p.setFont(self._desc_font)
                p.setPen(QColor(PALETTE["text_secondary"] if is_act else PALETTE["text_muted"]))
                elided = dfm.elidedText(row.description, Qt.TextElideMode.ElideRight, int(right_x - left_x))
                p.drawText(QRectF(left_x, ry, right_x - left_x, self.ROW_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._kind == "effort":
            if self._dragging_effort:
                self._effort_from_x(event.position().x())
            return
        idx = int((event.position().y() - self.PAD) // (self.ROW_H + self.ROW_GAP))
        self._set_active(idx)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._kind == "effort":
            self._dragging_effort = True
            self._effort_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._kind == "effort":
            self._dragging_effort = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            idx = int((event.position().y() - self.PAD) // (self.ROW_H + self.ROW_GAP))
            if 0 <= idx < len(self._rows) and not self._rows[idx].disabled:
                self.row_picked.emit(self._rows[idx].key)
                self.close()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        k = event.key()
        if k == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        if self._kind == "effort" and self._efforts:
            if k in (Qt.Key.Key_Right, Qt.Key.Key_Up):
                self._effort_idx = min(len(self._efforts) - 1, self._effort_idx + 1)
                self.effort_picked.emit(self._efforts[self._effort_idx][0])
                self.update()
                event.accept()
                return
            if k in (Qt.Key.Key_Left, Qt.Key.Key_Down):
                self._effort_idx = max(0, self._effort_idx - 1)
                self.effort_picked.emit(self._efforts[self._effort_idx][0])
                self.update()
                event.accept()
                return
        elif self._rows:
            if k == Qt.Key.Key_Down:
                nxt = self._active_idx
                for _ in range(len(self._rows)):
                    nxt = (nxt + 1) % len(self._rows)
                    if not self._rows[nxt].disabled:
                        self._set_active(nxt)
                        break
                event.accept()
                return
            if k == Qt.Key.Key_Up:
                nxt = self._active_idx
                for _ in range(len(self._rows)):
                    nxt = (nxt - 1) % len(self._rows)
                    if not self._rows[nxt].disabled:
                        self._set_active(nxt)
                        break
                event.accept()
                return
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                if 0 <= self._active_idx < len(self._rows) and not self._rows[self._active_idx].disabled:
                    self.row_picked.emit(self._rows[self._active_idx].key)
                    self.close()
                event.accept()
                return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._dragging_effort = False
        self.dismissed.emit()
        super().hideEvent(event)


class _AutoGrowPromptEdit(QPlainTextEdit):
    """Multiline editor (1..5 visible rows) supporting Enter-send, Shift+Enter newline & IME."""

    submit_requested = Signal()
    slash_changed = Signal(str)
    escape_pressed = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._max_rows = 5
        self._ime_composing = False
        self.setObjectName("promptEdit")
        self.setPlaceholderText("Ask HYPERION anything about your video...")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(2.0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.textChanged.connect(self._update_height)
        self.textChanged.connect(self._emit_slash_token)
        self._update_height()

    def text(self) -> str:
        """QLineEdit compatibility helper."""
        return self.toPlainText()

    def setText(self, val: str) -> None:
        self.setPlainText(val)

    def inputMethodEvent(self, event) -> None:
        self._ime_composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def _update_height(self) -> None:
        fm = self.fontMetrics()
        line_h = max(16, fm.lineSpacing())
        doc_lines = max(1, int(self.document().lineCount()), int(self.document().blockCount()))
        vis_lines = min(self._max_rows, doc_lines)
        max_h = line_h * self._max_rows + 12
        target_h = min(max_h, max(24, vis_lines * line_h + 10))
        self.setFixedHeight(target_h)
        need_scroll = doc_lines > self._max_rows
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if need_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

    def _emit_slash_token(self) -> None:
        m = _TOKEN_RE.search(self.toPlainText())
        self.slash_changed.emit(m.group(3).lower() if m else "\x00")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
                return
            if not self._ime_composing:
                self.submit_requested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class HyperionPromptBar(QFrame):
    """Complete native HYPERION AI Instructor Bar inspired by PromptBar."""

    send_requested = Signal(str, dict)     # prompt_text, {attachments, model, effort, include_frame}
    stop_requested = Signal()
    notice = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("hyperionPromptBar")
        self._busy = False
        self._enabled_project = True
        self._attachments: list[str] = []
        self._include_frame = False
        self._models: list[dict[str, str]] = list_configured_ai_models()
        self._model_key = "offline_planner"
        self._effort_key = ""
        self._active_popup_kind = ""
        self._sparks: list[list[float]] = []

        self._spark_timer = QTimer(self)
        self._spark_timer.setInterval(40)
        self._spark_timer.timeout.connect(self._tick_sparks)

        self._dictation = VoiceDictationController(model_size="base", parent=self)
        self._dictation.state_changed.connect(self._on_dictation_state)
        self._dictation.text_ready.connect(self._on_dictation_text)
        self._dictation.error_occurred.connect(lambda msg: self.notice.emit(f"Dictation: {msg}"))

        self._eq_timer = QTimer(self)
        self._eq_timer.setInterval(120)
        self._eq_timer.timeout.connect(self._tick_eq)
        self._eq_phase = 0

        self._popup = _PromptMenuPopup(self)
        self._popup.row_picked.connect(self._on_menu_row_picked)
        self._popup.effort_picked.connect(self._on_effort_picked)
        self._popup.dismissed.connect(self._on_popup_dismissed)

        root = QVBoxLayout(self)
        root.setContentsMargins(7, 5, 7, 5)
        root.setSpacing(3)

        # Attachment chips row (hidden when empty)
        self._chips_wrap = QWidget()
        self._chips_wrap.setObjectName("promptChipsWrap")
        self._chips_lay = QHBoxLayout(self._chips_wrap)
        self._chips_lay.setContentsMargins(0, 0, 0, 0)
        self._chips_lay.setSpacing(4)
        self._chips_wrap.setVisible(False)
        root.addWidget(self._chips_wrap)

        # Auto-growing multiline input
        self.prompt_input = _AutoGrowPromptEdit(self)
        self.prompt_input.textChanged.connect(self._on_text_changed)
        self.prompt_input.submit_requested.connect(self._trigger_send)
        self.prompt_input.slash_changed.connect(self._on_slash_changed)
        self.prompt_input.escape_pressed.connect(self._on_escape)
        root.addWidget(self.prompt_input)

        # Bottom compact control bar (uniform 26px/28px height)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(SPACING["xs"])

        self.plus_btn = QPushButton("+")
        self.plus_btn.setObjectName("iconButton")
        self.plus_btn.setFixedSize(26, 26)
        self.plus_btn.setToolTip("Attach files or configure AI context sources")
        self.plus_btn.clicked.connect(self._open_sources_menu)
        bar.addWidget(self.plus_btn)

        self.model_btn = QPushButton("Offline Planner ▾")
        self.model_btn.setObjectName("ghostButton")
        self.model_btn.setFixedHeight(26)
        self.model_btn.setToolTip("Select configured AI model")
        self.model_btn.clicked.connect(self._open_models_menu)
        bar.addWidget(self.model_btn)

        self.effort_btn = QPushButton("Effort")
        self.effort_btn.setObjectName("ghostButton")
        self.effort_btn.setFixedHeight(26)
        self.effort_btn.setToolTip("Reasoning effort (supported Gemini models only)")
        self.effort_btn.clicked.connect(self._open_effort_menu)
        bar.addWidget(self.effort_btn)

        bar.addStretch(1)

        self.mic_btn = QPushButton("")
        self.mic_btn.setObjectName("iconButton")
        self.mic_btn.setFixedSize(26, 26)
        self.mic_btn.setIcon(make_studio_icon("audio", color=PALETTE["brand_sand"], size=ICON_SIZES["sm"]))
        self.mic_btn.clicked.connect(self._toggle_dictation)
        bar.addWidget(self.mic_btn)

        self.send_btn = HyperionSendControl(self)
        self.send_btn.clicked.connect(self._on_send_or_stop_clicked)
        bar.addWidget(self.send_btn)

        root.addLayout(bar)

        self._sync_model_and_effort_ui()
        self._sync_mic_availability()
        self._sync_send_arming()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def set_project_enabled(self, enabled: bool) -> None:
        self._enabled_project = bool(enabled)
        self.prompt_input.setEnabled(self._enabled_project)
        self.plus_btn.setEnabled(self._enabled_project)
        self.model_btn.setEnabled(self._enabled_project)
        self._sync_effort_enabled()
        self._sync_send_arming()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._sync_send_arming()

    def is_busy(self) -> bool:
        return self._busy

    def set_include_frame(self, enabled: bool) -> None:
        self._include_frame = bool(enabled)

    def include_frame(self) -> bool:
        return self._include_frame

    def refresh_models(self) -> None:
        self._models = list_configured_ai_models()
        if not any(m["key"] == self._model_key for m in self._models):
            self._model_key = "offline_planner"
        self._sync_model_and_effort_ui()

    def selected_model(self) -> str:
        return self._model_key

    def set_model(self, model_key: str) -> None:
        if any(m["key"] == model_key for m in self._models):
            self._model_key = model_key
            efforts = get_supported_efforts(model_key)
            if efforts:
                default_e = MODEL_DEFAULT_EFFORT.get(model_key, efforts[0][0])
                if not any(k == self._effort_key for k, _ in efforts):
                    self._effort_key = default_e
            else:
                self._effort_key = ""
            self._sync_model_and_effort_ui()

    def selected_effort(self) -> str:
        return self._effort_key

    def set_effort(self, effort_key: str) -> None:
        efforts = get_supported_efforts(self._model_key)
        if any(k == effort_key for k, _ in efforts):
            self._effort_key = effort_key
            self._sync_model_and_effort_ui()

    def attachments(self) -> list[str]:
        return list(self._attachments)

    def add_attachment(self, path: str | Path) -> tuple[bool, str]:
        p = Path(path)
        if not p.exists() or not p.is_file():
            return False, f"File does not exist: {p.name}"
        ext = p.suffix.lower()
        allowed = SUPPORTED_IMAGE_EXTS | SUPPORTED_TEXT_EXTS | {".mp4", ".mov", ".wav", ".mp3"}
        if ext not in allowed:
            return False, f"Unsupported attachment format: {ext or 'unknown'}"
        norm = str(p.resolve())
        if norm in self._attachments:
            return False, f"Already attached: {p.name}"
        self._attachments.append(norm)
        self._rebuild_chips()
        self._sync_send_arming()
        return True, p.name

    def remove_attachment(self, norm_path: str) -> None:
        if norm_path in self._attachments:
            self._attachments.remove(norm_path)
            self._rebuild_chips()
            self._sync_send_arming()

    def clear_attachments(self) -> None:
        self._attachments.clear()
        self._rebuild_chips()
        self._sync_send_arming()

    def restore_draft(self, text: str, attachments: Optional[list[str]] = None) -> None:
        """Preserve user prompt cleanly after an error so they can retry."""
        self.prompt_input.setPlainText(text)
        if attachments:
            self._attachments = list(attachments)
            self._rebuild_chips()
        self._sync_send_arming()

    def shutdown(self) -> None:
        self._spark_timer.stop()
        self._eq_timer.stop()
        self._dictation.shutdown()
        if self._popup.isVisible():
            self._popup.close()

    # ------------------------------------------------------------------
    # Internal UI & Signal Wiring
    # ------------------------------------------------------------------
    def _rebuild_chips(self) -> None:
        while self._chips_lay.count():
            it = self._chips_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self._attachments:
            self._chips_wrap.setVisible(False)
            return
        fm = QFontMetrics(self.font())
        for full_p in self._attachments:
            name = Path(full_p).name
            chip = QFrame()
            chip.setObjectName("promptChip")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(6, 2, 3, 2)
            cl.setSpacing(4)
            elided = fm.elidedText(name, Qt.TextElideMode.ElideMiddle, 130)
            lbl = QLabel(elided)
            lbl.setObjectName("promptChipLabel")
            lbl.setToolTip(full_p)
            rm = QPushButton("×")
            rm.setObjectName("promptChipRemove")
            rm.setFixedSize(16, 16)
            rm.setToolTip(f"Remove {name}")
            rm.clicked.connect(lambda _=False, target=full_p: self.remove_attachment(target))
            cl.addWidget(lbl)
            cl.addWidget(rm)
            self._chips_lay.addWidget(chip)
        self._chips_lay.addStretch(1)
        self._chips_wrap.setVisible(True)

    def _sync_model_and_effort_ui(self) -> None:
        cur = next((m for m in self._models if m["key"] == self._model_key), self._models[0])
        short_name = cur["name"].replace("gemini-", "")
        self.model_btn.setText(f"{short_name} ▾")
        self.model_btn.setToolTip(f"Model: {cur['name']} ({cur['tag']})")
        self._sync_effort_enabled()

    def _sync_effort_enabled(self) -> None:
        efforts = get_supported_efforts(self._model_key)
        if not efforts:
            self.effort_btn.setEnabled(False)
            self.effort_btn.setText("No Effort")
            self.effort_btn.setToolTip("Reasoning effort applies only to live Gemini models (not Offline Planner).")
            return
        self.effort_btn.setEnabled(self._enabled_project)
        lbl = next((label for k, label in efforts if k == self._effort_key), efforts[0][1])
        self._effort_key = next((k for k, _ in efforts if k == self._effort_key), efforts[0][0])
        self.effort_btn.setText(lbl)
        is_top = len(efforts) > 1 and self._effort_key == efforts[-1][0]
        set_dynamic_prop(self.effort_btn, "effortMax", "true" if is_top else "")
        self.effort_btn.setToolTip(f"Gemini Interactions thinking_level: {self._effort_key}")

    def _sync_mic_availability(self) -> None:
        ok, reason = self._dictation.is_available()
        self.mic_btn.setEnabled(ok)
        self.mic_btn.setToolTip(reason)

    def _sync_send_arming(self) -> None:
        has_content = bool(self.prompt_input.toPlainText().strip() or self._attachments)
        self.send_btn.set_state(busy=self._busy, armed=self._enabled_project and has_content)

    def _on_text_changed(self) -> None:
        self._sync_send_arming()
        efforts = get_supported_efforts(self._model_key)
        if efforts and self._effort_key == efforts[-1][0] and not is_reduced_motion_enabled() and self.isVisible():
            w = max(40.0, float(self.width()))
            h = max(30.0, float(self.height()))
            for _ in range(3):
                if len(self._sparks) < 18:
                    self._sparks.append([random.uniform(12.0, w - 12.0), h - 6.0, random.uniform(-28.0, -14.0), 1.0])
            if not self._spark_timer.isActive():
                self._spark_timer.start()

    def _tick_sparks(self) -> None:
        if not self._sparks or not self.isVisible():
            self._sparks.clear()
            self._spark_timer.stop()
            self.update()
            return
        alive = []
        for s in self._sparks:
            s[1] += s[2] * 0.04
            s[3] -= 0.055
            if s[3] > 0.02 and s[1] > 2.0:
                alive.append(s)
        self._sparks = alive
        self.update()
        if not alive:
            self._spark_timer.stop()

    def _anchor_rect(self) -> QRectF:
        tl = self.mapToGlobal(QPoint(0, 0))
        return QRectF(tl.x(), tl.y(), self.width(), self.height())

    def _open_sources_menu(self) -> None:
        self.refresh_models()
        self._active_popup_kind = "sources"
        rows = [
            _MenuRow("attach_files", "Files & Images", "Attach context (not added to Media Bin)"),
            _MenuRow("toggle_frame", "Include Keyframe", "<=426px frame at playhead", checked=self._include_frame),
            _MenuRow("web_search", "Web search", "Not configured in local build", tag="Unavailable", disabled=True),
        ]
        self._popup.open_rows(self._anchor_rect(), rows, min_w=270)

    def _open_models_menu(self) -> None:
        self.refresh_models()
        self._active_popup_kind = "models"
        rows = [
            _MenuRow(m["key"], m["name"], m["description"], tag=m["tag"], checked=(m["key"] == self._model_key))
            for m in self._models
        ]
        self._popup.open_rows(self._anchor_rect(), rows, min_w=290, selected_key=self._model_key)

    def _open_effort_menu(self) -> None:
        efforts = get_supported_efforts(self._model_key)
        if not efforts:
            return
        self._active_popup_kind = "effort"
        self._popup.open_effort(self._anchor_rect(), efforts, self._effort_key)

    def _on_slash_changed(self, query: str) -> None:
        if query == "\x00":
            if self._active_popup_kind == "slash" and self._popup.isVisible():
                self._popup.close()
            return
        matches = [
            _MenuRow(c["key"], c["name"], c["description"])
            for c in SUPPORTED_SLASH_COMMANDS
            if c["name"][1:].lower().startswith(query)
        ]
        if matches:
            self._active_popup_kind = "slash"
            self._popup.open_rows(self._anchor_rect(), matches, min_w=260)
        elif self._active_popup_kind == "slash" and self._popup.isVisible():
            self._popup.close()

    def _on_menu_row_picked(self, key: str) -> None:
        kind = self._active_popup_kind
        if kind == "sources":
            if key == "attach_files":
                self._browse_attachments()
            elif key == "toggle_frame":
                self._include_frame = not self._include_frame
                self.notice.emit(f"Keyframe context {'enabled' if self._include_frame else 'disabled'}.")
        elif kind == "models":
            self.set_model(key)
            if key != "offline_planner":
                self.notice.emit(f"AI model set to {key} (live calls still honor Settings opt-in).")
            else:
                self.notice.emit("AI model set to local Offline Planner.")
        elif kind == "slash":
            txt = self.prompt_input.toPlainText()
            m = _TOKEN_RE.search(txt)
            cmd = f"/{key} "
            if m:
                new_txt = txt[: m.start(2)] + cmd
            else:
                new_txt = cmd
            self.prompt_input.setPlainText(new_txt)
            cur = self.prompt_input.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            self.prompt_input.setTextCursor(cur)
        self.prompt_input.setFocus()

    def _on_effort_picked(self, effort_key: str) -> None:
        self.set_effort(effort_key)

    def _on_popup_dismissed(self) -> None:
        self._active_popup_kind = ""

    def _browse_attachments(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach Context Files (Images, Subtitles, Text, Notes)",
            "",
            "Supported Files (*.png *.jpg *.jpeg *.webp *.txt *.md *.srt *.ass *.json *.csv *.mp4 *.mov *.wav *.mp3)",
        )
        for fp in files:
            ok, msg = self.add_attachment(fp)
            if not ok:
                self.notice.emit(msg)

    def _on_escape(self) -> None:
        if self._popup.isVisible():
            self._popup.close()
        elif self._busy:
            self.stop_requested.emit()

    def _on_send_or_stop_clicked(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._trigger_send()

    def _trigger_send(self) -> None:
        if self._busy or not self._enabled_project:
            return
        text = self.prompt_input.toPlainText().strip()
        if not text and not self._attachments:
            return
        payload = {
            "attachments": list(self._attachments),
            "model": self._model_key,
            "effort": self._effort_key,
            "include_frame": self._include_frame,
        }
        self.prompt_input.clear()
        self.clear_attachments()
        self.send_requested.emit(text, payload)

    def _toggle_dictation(self) -> None:
        st = self._dictation.state()
        if st == "listening":
            self._dictation.stop_and_transcribe()
        elif st == "transcribing":
            self._dictation.cancel()
        else:
            self._dictation.start()

    def _on_dictation_state(self, st: str) -> None:
        if st == "listening":
            self.prompt_input.setPlaceholderText("Listening… click mic again to transcribe")
            set_dynamic_prop(self.mic_btn, "dictState", "listening")
            if not is_reduced_motion_enabled():
                self._eq_timer.start()
        elif st == "transcribing":
            self._eq_timer.stop()
            self.prompt_input.setPlaceholderText("Transcribing locally with Whisper...")
            set_dynamic_prop(self.mic_btn, "dictState", "transcribing")
        else:
            self._eq_timer.stop()
            self.prompt_input.setPlaceholderText("Ask HYPERION anything about your video...")
            set_dynamic_prop(self.mic_btn, "dictState", "")
            self.mic_btn.setIcon(make_studio_icon("audio", color=PALETTE["brand_sand"], size=ICON_SIZES["sm"]))

    def _tick_eq(self) -> None:
        self._eq_phase = (self._eq_phase + 1) % 3
        self.mic_btn.setIcon(make_studio_icon("audio", color=PALETTE["accent"] if self._eq_phase % 2 == 0 else PALETTE["brand_sand"], size=ICON_SIZES["sm"]))

    def _on_dictation_text(self, text: str) -> None:
        cur = self.prompt_input.toPlainText().strip()
        self.prompt_input.setPlainText(f"{cur} {text}".strip() if cur else text)
        self.prompt_input.setFocus()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._sparks:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        for sx, sy, _vy, alpha in self._sparks:
            c = QColor(PALETTE["accent"])
            c.setAlphaF(max(0.0, min(0.85, alpha)))
            p.setBrush(c)
            p.drawEllipse(QPointF(sx, sy), 1.6, 1.6)
        p.end()

    def hideEvent(self, event) -> None:
        self._spark_timer.stop()
        self._eq_timer.stop()
        if self._popup.isVisible():
            self._popup.close()
        super().hideEvent(event)
