"""
Native PySide6 recreation of @react-bits/WarmTooltip-JS-CSS.

Provides an application-wide event filter (`WarmTooltipManager`) and lightweight
frameless Sand Dune (`#F0EDE5` surface / `#000000` ink) tooltip popup with:
  - Cold hover delay (360ms) + warm hover window (280ms) for instant toolbar hopping
  - Smooth fade/glide positioning & direction-aware screen-edge clamping + flip
  - Optional `<kbd>`-style shortcut chip (only ever displays real registered shortcuts)
  - Keyboard focus reveal & Escape dismissal
  - Zero running timers when hidden; honors reduced motion
"""

from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QToolBar, QToolButton, QWidget

from ui.theme import ANIM_DURATIONS_MS, PALETTE, is_reduced_motion_enabled


class WarmTooltipPopup(QWidget):
    """Lightweight frameless tooltip popup with arrow pointer and optional shortcut chip."""

    ARROW_SIZE = 5
    PAD_X = 9
    PAD_Y = 5
    RADIUS = 6

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._surface = QColor(PALETTE["tooltip_surface"])
        self._ink = QColor(PALETTE["tooltip_ink"])
        self._border = QColor(PALETTE["tooltip_border"])
        self._kbd_bg = QColor(0, 0, 0, 22)
        self._kbd_border = QColor(0, 0, 0, 38)
        self._kbd_ink = QColor(0, 0, 0, 190)

        self._font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        self._kbd_font = QFont("Cascadia Mono", 7, QFont.Weight.DemiBold)
        self._text = ""
        self._shortcut = ""
        self._side = "top"
        self._arrow_offset = 0.0
        self._opacity = 1.0

    def set_content(self, text: str, shortcut: str, side: str) -> QSize:
        self._text = text
        self._shortcut = shortcut
        self._side = side
        fm = QFontMetrics(self._font)
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        kw = 0
        if shortcut:
            kfm = QFontMetrics(self._kbd_font)
            kw = 7 + kfm.horizontalAdvance(shortcut) + 10
        body_w = max(28, tw + kw + self.PAD_X * 2)
        body_h = max(22, th + self.PAD_Y * 2)
        if side in ("top", "bottom"):
            sz = QSize(body_w, body_h + self.ARROW_SIZE)
        else:
            sz = QSize(body_w + self.ARROW_SIZE, body_h)
        self.resize(sz)
        self._arrow_offset = (sz.width() / 2.0) if side in ("top", "bottom") else (sz.height() / 2.0)
        return sz

    def set_arrow_offset(self, offset: float) -> None:
        self._arrow_offset = offset
        self.update()

    def set_visual_opacity(self, opacity: float) -> None:
        self._opacity = max(0.0, min(1.0, opacity))
        self.setWindowOpacity(self._opacity)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        a = float(self.ARROW_SIZE)
        w = float(self.width())
        h = float(self.height())

        if self._side == "top":
            body = QRectF(0.5, 0.5, w - 1.0, h - a - 1.0)
            ax = max(10.0, min(w - 10.0, self._arrow_offset))
            arrow = QPolygonF([QPointF(ax - a, body.bottom()), QPointF(ax + a, body.bottom()), QPointF(ax, body.bottom() + a)])
        elif self._side == "bottom":
            body = QRectF(0.5, a + 0.5, w - 1.0, h - a - 1.0)
            ax = max(10.0, min(w - 10.0, self._arrow_offset))
            arrow = QPolygonF([QPointF(ax - a, body.top()), QPointF(ax + a, body.top()), QPointF(ax, body.top() - a)])
        elif self._side == "left":
            body = QRectF(0.5, 0.5, w - a - 1.0, h - 1.0)
            ay = max(10.0, min(h - 10.0, self._arrow_offset))
            arrow = QPolygonF([QPointF(body.right(), ay - a), QPointF(body.right(), ay + a), QPointF(body.right() + a, ay)])
        else:
            body = QRectF(a + 0.5, 0.5, w - a - 1.0, h - 1.0)
            ay = max(10.0, min(h - 10.0, self._arrow_offset))
            arrow = QPolygonF([QPointF(body.left(), ay - a), QPointF(body.left(), ay + a), QPointF(body.left() - a, ay)])

        p.setBrush(self._surface)
        p.setPen(QPen(self._border, 1.0))
        p.drawRoundedRect(body, self.RADIUS, self.RADIUS)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(arrow)

        p.setFont(self._font)
        p.setPen(self._ink)
        fm = QFontMetrics(self._font)
        tw = fm.horizontalAdvance(self._text)
        tx = body.left() + self.PAD_X
        p.drawText(QRectF(tx, body.top(), tw + 2.0, body.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)

        if self._shortcut:
            kfm = QFontMetrics(self._kbd_font)
            kw = kfm.horizontalAdvance(self._shortcut) + 10.0
            kh = min(body.height() - 6.0, kfm.height() + 4.0)
            kx = tx + tw + 7.0
            ky = body.center().y() - kh / 2.0
            kr = QRectF(kx, ky, kw, kh)
            p.setBrush(self._kbd_bg)
            p.setPen(QPen(self._kbd_border, 1.0))
            p.drawRoundedRect(kr, 3.5, 3.5)
            p.setFont(self._kbd_font)
            p.setPen(self._kbd_ink)
            p.drawText(kr, Qt.AlignmentFlag.AlignCenter, self._shortcut)
        p.end()


class WarmTooltipManager(QObject):
    """App-level manager supplying warm-hover, shortcut-aware tooltips to registered controls."""

    def __init__(
        self,
        *,
        delay_ms: int = ANIM_DURATIONS_MS["tooltip_delay"],
        warm_window_ms: int = ANIM_DURATIONS_MS["tooltip_warm"],
        gap_px: int = 7,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.delay_ms = delay_ms
        self.warm_window_ms = warm_window_ms
        self.gap_px = gap_px

        self._popup = WarmTooltipPopup()
        self._registry: dict[int, tuple[QWidget, str, str, str]] = {}  # id -> (widget, text, shortcut, side)
        self._active_widget: Optional[QWidget] = None
        self._pending_widget: Optional[QWidget] = None
        self._warm_until: float = 0.0
        self._cur_pos = QPointF(0.0, 0.0)
        self._tgt_pos = QPointF(0.0, 0.0)
        self._opacity = 0.0
        self._closing = False

        self._open_timer = QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.timeout.connect(self._on_open_timer)

        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.timeout.connect(self._begin_close)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_anim_tick)

    def register(self, widget: QWidget, text: str, *, shortcut: str = "", side: str = "top") -> None:
        if widget is None or not text:
            return
        self._registry[id(widget)] = (widget, text, shortcut, side)
        # Preserve native accessibility description while replacing ugly OS tooltips
        widget.setAccessibleDescription(f"{text} ({shortcut})" if shortcut else text)
        widget.setProperty("_wt_registered", True)
        widget.setToolTip("")
        widget.destroyed.connect(lambda *_args, wid=id(widget): self._registry.pop(wid, None))
        widget.installEventFilter(self)

    def register_toolbar(self, toolbar: QToolBar, *, side: str = "bottom") -> None:
        """Auto-register all QToolButtons in a toolbar using their QAction's REAL shortcut."""
        for act in toolbar.actions():
            w = toolbar.widgetForAction(act)
            if isinstance(w, QToolButton) and not act.isSeparator():
                label = (act.text() or act.iconText() or "").replace("&", "").rstrip(".")
                sc = act.shortcut().toString(QKeySequenceFormat_portable())
                self.register(w, label, shortcut=sc, side=side)

    def is_warm(self) -> bool:
        return self._popup.isVisible() or (time.monotonic() < self._warm_until)

    def hide_now(self) -> None:
        self._open_timer.stop()
        self._leave_timer.stop()
        self._anim_timer.stop()
        self._closing = False
        self._pending_widget = None
        self._active_widget = None
        self._popup.hide()

    def is_animating(self) -> bool:
        return self._anim_timer.isActive()

    def popup_widget(self) -> WarmTooltipPopup:
        return self._popup

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        entry = self._registry.get(id(obj))
        if entry is None:
            return False
        widget, text, shortcut, side = entry
        et = event.type()

        if et == QEvent.Type.Enter:
            if not widget.isEnabled():
                return False
            self._leave_timer.stop()
            self._pending_widget = widget
            if self.is_warm():
                self._show_for(widget, text, shortcut, side, warm=True)
            else:
                self._open_timer.start(self.delay_ms)
        elif et in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
            self._open_timer.stop()
            self._pending_widget = None
            if self._active_widget is widget:
                if et == QEvent.Type.Leave:
                    self._leave_timer.start(75)
                else:
                    self.hide_now()
        elif et == QEvent.Type.FocusIn:
            if widget.isEnabled() and widget.hasFocus():
                self._leave_timer.stop()
                self._show_for(widget, text, shortcut, side, warm=True)
        elif et == QEvent.Type.FocusOut:
            if self._active_widget is widget:
                self.hide_now()
        elif et == QEvent.Type.KeyPress:
            if getattr(event, "key", lambda: None)() == Qt.Key.Key_Escape:
                self.hide_now()
        elif et == QEvent.Type.ToolTip:
            # Suppress default OS tooltip bubble on registered widgets
            return True
        return False

    def _on_open_timer(self) -> None:
        w = self._pending_widget
        if w is None or not w.isVisible() or not w.isEnabled():
            return
        entry = self._registry.get(id(w))
        if entry is None:
            return
        _, text, shortcut, side = entry
        self._show_for(w, text, shortcut, side, warm=False)

    def _compute_geometry(self, widget: QWidget, popup_size: QSize, pref_side: str) -> tuple[QPointF, str, float]:
        top_left = widget.mapToGlobal(QPoint(0, 0))
        rect = QRectF(top_left.x(), top_left.y(), widget.width(), widget.height())
        screen = QGuiApplication.screenAt(rect.center().toPoint()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080)
        margin = 8.0
        gap = float(self.gap_px)

        side = pref_side
        if side == "top" and rect.top() - gap - popup_size.height() < avail.top() + margin:
            side = "bottom"
        elif side == "bottom" and rect.bottom() + gap + popup_size.height() > avail.bottom() - margin:
            side = "top"
        elif side == "left" and rect.left() - gap - popup_size.width() < avail.left() + margin:
            side = "right"
        elif side == "right" and rect.right() + gap + popup_size.width() > avail.right() - margin:
            side = "left"

        if side in ("top", "bottom"):
            x = max(avail.left() + margin, min(avail.right() - margin - popup_size.width(), rect.center().x() - popup_size.width() / 2.0))
            y = (rect.top() - gap - popup_size.height()) if side == "top" else (rect.bottom() + gap)
            arrow_off = rect.center().x() - x
        else:
            y = max(avail.top() + margin, min(avail.bottom() - margin - popup_size.height(), rect.center().y() - popup_size.height() / 2.0))
            x = (rect.left() - gap - popup_size.width()) if side == "left" else (rect.right() + gap)
            arrow_off = rect.center().y() - y
        return QPointF(x, y), side, arrow_off

    def _show_for(self, widget: QWidget, text: str, shortcut: str, pref_side: str, *, warm: bool) -> None:
        was_visible = self._popup.isVisible()
        self._closing = False
        self._active_widget = widget
        sz = self._popup.set_content(text, shortcut, pref_side)
        pos, actual_side, arrow_off = self._compute_geometry(widget, sz, pref_side)
        if actual_side != pref_side:
            sz = self._popup.set_content(text, shortcut, actual_side)
            pos, actual_side, arrow_off = self._compute_geometry(widget, sz, actual_side)
        self._popup.set_arrow_offset(arrow_off)
        self._tgt_pos = pos

        if is_reduced_motion_enabled():
            self._cur_pos = pos
            self._opacity = 1.0
            self._popup.move(pos.toPoint())
            self._popup.set_visual_opacity(1.0)
            self._popup.show()
            self._anim_timer.stop()
            return

        if not was_visible or not warm:
            rise = 4.0 if actual_side == "top" else (-4.0 if actual_side == "bottom" else 0.0)
            self._cur_pos = QPointF(pos.x(), pos.y() + rise)
            self._opacity = 0.0
            self._popup.move(self._cur_pos.toPoint())
            self._popup.set_visual_opacity(0.0)
            self._popup.show()
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def _begin_close(self) -> None:
        if not self._popup.isVisible():
            return
        self._warm_until = time.monotonic() + (self.warm_window_ms / 1000.0)
        self._active_widget = None
        if is_reduced_motion_enabled():
            self._popup.hide()
            return
        self._closing = True
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def _on_anim_tick(self) -> None:
        if self._closing:
            self._opacity = max(0.0, self._opacity - 0.16)
            self._popup.set_visual_opacity(self._opacity)
            if self._opacity <= 0.01:
                self._closing = False
                self._popup.hide()
                self._anim_timer.stop()
            return

        dx = self._tgt_pos.x() - self._cur_pos.x()
        dy = self._tgt_pos.y() - self._cur_pos.y()
        self._cur_pos = QPointF(self._cur_pos.x() + dx * 0.34, self._cur_pos.y() + dy * 0.34)
        self._opacity = min(1.0, self._opacity + 0.22)
        self._popup.move(self._cur_pos.toPoint())
        self._popup.set_visual_opacity(self._opacity)

        if abs(dx) < 0.35 and abs(dy) < 0.35 and self._opacity >= 0.99:
            self._cur_pos = self._tgt_pos
            self._popup.move(self._tgt_pos.toPoint())
            self._popup.set_visual_opacity(1.0)
            self._anim_timer.stop()


def QKeySequenceFormat_portable():
    return QKeySequence.SequenceFormat.NativeText


def install_warm_tooltips(app: Optional[QApplication] = None) -> WarmTooltipManager:
    """Return or attach a singleton WarmTooltipManager for the running QApplication."""
    inst = app or QApplication.instance()
    if inst is not None:
        existing = getattr(inst, "_warm_tooltip_manager", None)
        if isinstance(existing, WarmTooltipManager):
            return existing
        mgr = WarmTooltipManager(parent=inst)
        setattr(inst, "_warm_tooltip_manager", mgr)
        return mgr
    return WarmTooltipManager()
