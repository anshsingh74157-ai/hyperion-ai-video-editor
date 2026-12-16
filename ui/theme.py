"""
HYPERION (AI Video Editor) — Centralized Design & Measurement System (UI Upgrade 3).

Primary identity palette (exact requested hexes):
  - Background (Black):       #000000
  - Primary CTA (Coral):      #F45745
  - Neutral Surface / Text:   #F0EDE5  (Sand Dune)
  - Secondary Accent Surface: #004643  (Cyprus)

Centralized logical-pixel measurement tokens enforce uniform button heights,
icon dimensions, control gaps, corner radii, and panel padding across every
panel, toolbar, and dialog.
"""

from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from config.runtime_paths import get_user_data_dir


# ---- Master Identity Colors (Exact Requested Hexes) ----
BRAND_BLACK = "#000000"
BRAND_CORAL = "#F45745"
BRAND_SAND = "#F0EDE5"
BRAND_CYPRUS = "#004643"

# ---- Derived Studio Color Tokens ----
PALETTE: dict[str, str] = {
    "brand_black": BRAND_BLACK,
    "brand_coral": BRAND_CORAL,
    "brand_sand": BRAND_SAND,
    "brand_cyprus": BRAND_CYPRUS,
    "bg_canvas": "#000000",
    "bg_stage": "#040504",
    "bg_panel": "#0B0C0B",
    "bg_elevated": "#131615",
    "bg_surface": "#1C211F",
    "bg_hover": "#252C29",
    "bg_pressed": "#0F1211",
    "border": "#212725",
    "border_strong": "#343D3A",
    "border_focus": "#F45745",
    "text_primary": "#F0EDE5",
    "text_secondary": "#BDB8AC",
    "text_muted": "#807C73",
    "text_on_coral": "#000000",
    "text_on_sand": "#000000",
    "text_on_cyprus": "#F0EDE5",
    "accent": BRAND_CORAL,
    "accent_hover": "#E04837",
    "accent_pressed": "#C73C2D",
    "accent_soft": "#2A120F",
    "accent_border": "#7E2E25",
    "accent_text": "#F79B8F",
    "cyprus": BRAND_CYPRUS,
    "cyprus_hover": "#025B57",
    "cyprus_pressed": "#003634",
    "cyprus_soft": "#072624",
    "cyprus_border": "#0C635E",
    "cyprus_text": "#8FD1C9",
    "sand": BRAND_SAND,
    "sand_hover": "#E2DDD2",
    "sand_pressed": "#D2CCC0",
    "sand_border": "#C7C1B4",
    "success": "#1C7C62",
    "success_soft": "#072622",
    "success_border": "#0B5E58",
    "success_text": "#9BE2CD",
    "warning": "#C88B2E",
    "warning_soft": "#261B0A",
    "warning_border": "#6F4E18",
    "warning_text": "#F2CC85",
    "danger": BRAND_CORAL,
    "danger_soft": "#2B110E",
    "danger_border": "#7E2E25",
    "danger_text": "#F9A59B",
    "info_soft": "#122422",
    "info_border": "#004643",
    "info_text": "#F0EDE5",
    "track_video": "#004643",
    "track_overlay": "#2B4A48",
    "track_caption": "#6E4E28",
    "track_audio": "#195240",
    "track_music": "#173C45",
    "lane_even": "#090A09",
    "lane_odd": "#0F1211",
    "lane_disabled": "#050505",
    "playhead": BRAND_CORAL,
    "selection": BRAND_SAND,
    "snap_guide": BRAND_CORAL,
    "wave_audio": "#9BE2CD",
    "wave_video": "#BDB8AC",
    "tooltip_surface": BRAND_SAND,
    "tooltip_ink": BRAND_BLACK,
    "tooltip_border": "#CFC9BC",
}

# ---- Centralized Measurement Tokens (Qt logical px) ----
SPACING: dict[str, int] = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 20,
    "xxl": 24,
}

CONTROL_H: dict[str, int] = {
    "track_btn": 20,
    "chip": 24,
    "sm": 26,
    "md": 30,
    "lg": 34,
}

ICON_SIZES: dict[str, int] = {
    "sm": 14,
    "md": 16,
    "lg": 20,
    "xl": 24,
}

ICON_BTN_SIZE: dict[str, int] = {
    "sm": 26,
    "md": 30,
    "lg": 34,
}

RADII: dict[str, int] = {
    "xs": 3,
    "sm": 4,
    "md": 6,
    "lg": 8,
}

ANIM_DURATIONS_MS: dict[str, int] = {
    "menu_draw": 340,
    "menu_fold": 240,
    "menu_marker": 200,
    "tooltip_delay": 360,
    "tooltip_warm": 280,
    "tooltip_pop": 140,
    "tooltip_move": 220,
    "lattice_step": 85,
    "glide_pop": 165,
    "glide_slide": 200,
    "button_success_hold": 1600,
}

TYPOGRAPHY: dict[str, object] = {
    "ui_family": '"Segoe UI", "Inter", sans-serif',
    "mono_family": '"Cascadia Mono", "Consolas", monospace',
    "size_xs": "7.8pt",
    "size_sm": "8.2pt",
    "size_base": "9pt",
    "size_md": "9.5pt",
    "size_lg": "11pt",
}

BADGE_OBJECT_NAMES = {
    "info": "badgeInfo",
    "success": "badgeSuccess",
    "warning": "badgeWarning",
    "danger": "badgeDanger",
    "neutral": "badgeNeutral",
    "coral": "badgeCoral",
}


def is_reduced_motion_enabled() -> bool:
    """Honor explicit env opt-out or Windows client-area animation preference."""
    env = os.environ.get("AI_VEDITOR_REDUCED_MOTION", "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    if os.name == "nt":
        try:
            enabled = ctypes.c_int(1)
            ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
            if ok and enabled.value == 0:
                return True
        except Exception:
            pass
    return False


def set_dynamic_prop(widget: QWidget, name: str, value: object) -> None:
    """Update a Qt dynamic property and re-polish only when its value actually changes."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)


def update_badge(label: QLabel, text: str, tone: str = "info") -> None:
    """Update badge text and restrained status tone without redundant widget teardown."""
    obj = BADGE_OBJECT_NAMES.get(tone, "badgeInfo")
    label.setText(text)
    if label.objectName() != obj:
        label.setObjectName(obj)
        st = label.style()
        if st is not None:
            st.unpolish(label)
            st.polish(label)


def make_panel_header(
    title: str,
    *right_widgets: QWidget,
    subtitle: Optional[QLabel] = None,
) -> QFrame:
    """Consistent slim NLE panel header strip with restrained border & clear hierarchy."""
    bar = QFrame()
    bar.setObjectName("panelHeaderBar")
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(8, 4, 8, 4)
    lay.setSpacing(SPACING["sm"])

    lbl = QLabel(title.upper())
    lbl.setObjectName("sectionHeader")
    lay.addWidget(lbl)

    if subtitle is not None:
        subtitle.setObjectName("mutedText")
        lay.addWidget(subtitle, 1)
    else:
        lay.addStretch(1)

    for w in right_widgets:
        lay.addWidget(w)
    return bar


def make_section_card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    """Reusable subtle dark card container for grouping controls inside panels."""
    card = QFrame()
    card.setObjectName("studioCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["md"])
    lay.setSpacing(SPACING["sm"])
    if title:
        hdr = QLabel(title.upper())
        hdr.setObjectName("sectionHeader")
        lay.addWidget(hdr)
    return card, lay


STUDIO_QSS = f"""
/* ==== Global Base ==== */
QWidget {{
    background-color: {PALETTE['bg_panel']};
    color: {PALETTE['text_primary']};
    font-family: {TYPOGRAPHY['ui_family']};
    font-size: {TYPOGRAPHY['size_base']};
}}

QMainWindow, QDialog {{
    background-color: {PALETTE['bg_canvas']};
    color: {PALETTE['text_primary']};
}}

QMainWindow::separator {{
    background-color: {PALETTE['bg_canvas']};
    width: 3px;
    height: 3px;
}}

QMainWindow::separator:hover {{
    background-color: {PALETTE['cyprus']};
}}

QSplitter::handle {{
    background-color: {PALETTE['border']};
    margin: 2px;
}}

QSplitter::handle:hover {{
    background-color: {PALETTE['accent']};
}}

/* ==== Menu Bar & Context Menus ==== */
QMenuBar {{
    background-color: {PALETTE['bg_canvas']};
    border-bottom: 1px solid {PALETTE['border']};
    padding: 2px 8px;
    spacing: 2px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 4px 10px;
    border-radius: {RADII['sm']}px;
    color: {PALETTE['text_secondary']};
    font-size: 8.6pt;
    font-weight: 500;
}}

QMenuBar::item:selected, QMenuBar::item:pressed {{
    background-color: {PALETTE['bg_surface']};
    color: {PALETTE['text_primary']};
}}

QMenu {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border_strong']};
    border-radius: {RADII['md']}px;
    padding: 4px;
}}

QMenu::item {{
    padding: 5px 24px 5px 12px;
    border-radius: {RADII['sm']}px;
    color: {PALETTE['text_primary']};
}}

QMenu::item:selected {{
    background-color: {PALETTE['cyprus']};
    color: {PALETTE['text_on_cyprus']};
}}

QMenu::item:disabled {{
    color: {PALETTE['text_muted']};
}}

QMenu::separator {{
    height: 1px;
    background: {PALETTE['border']};
    margin: 4px 8px;
}}

/* ==== Top Studio Toolbar (Uniform 30px Height) ==== */
QToolBar {{
    background-color: {PALETTE['bg_canvas']};
    border-bottom: 1px solid {PALETTE['border']};
    padding: 4px 8px;
    spacing: 4px;
}}

QToolBar::separator {{
    background-color: {PALETTE['border']};
    width: 1px;
    margin: 5px 6px;
}}

QToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {RADII['md']}px;
    min-height: {CONTROL_H['md'] - 2}px;
    max-height: {CONTROL_H['md'] - 2}px;
    padding: 0px 9px;
    color: {PALETTE['text_secondary']};
    font-size: 8.4pt;
    font-weight: 500;
}}

QToolButton:hover {{
    background-color: {PALETTE['bg_surface']};
    border-color: {PALETTE['border_strong']};
    color: {PALETTE['text_primary']};
}}

QToolButton:pressed, QToolButton:checked {{
    background-color: {PALETTE['cyprus_soft']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_primary']};
}}

QToolButton:focus {{
    border-color: {PALETTE['accent']};
}}

QToolButton#exportToolbarBtn {{
    background-color: {PALETTE['accent']};
    border: 1px solid {PALETTE['accent_hover']};
    color: {PALETTE['text_on_coral']};
    font-weight: 700;
    padding: 0px 12px;
}}

QToolButton#exportToolbarBtn:hover {{
    background-color: {PALETTE['accent_hover']};
    border-color: {PALETTE['accent_pressed']};
}}

QToolButton#exportToolbarBtn:disabled {{
    background-color: {PALETTE['accent_soft']};
    border-color: {PALETTE['border']};
    color: {PALETTE['text_muted']};
}}

/* ==== Branded Navigation Rail (BranchedMenu Container) ==== */
QFrame#navRail {{
    background-color: {PALETTE['bg_canvas']};
    border-right: 1px solid {PALETTE['border']};
}}

QFrame#brandBadge {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
}}

/* ==== Dock Widgets & Tabs ==== */
QDockWidget {{
    color: {PALETTE['text_primary']};
    font-weight: 600;
}}

QDockWidget::title {{
    background-color: {PALETTE['bg_canvas']};
    border-bottom: 1px solid {PALETTE['border']};
    padding: 4px 10px;
    text-align: left;
    font-size: 7.8pt;
    font-weight: 700;
    letter-spacing: 0.7px;
    color: {PALETTE['text_muted']};
}}

QDockWidget::close-button, QDockWidget::float-button {{
    border: 1px solid transparent;
    border-radius: {RADII['xs']}px;
    padding: 2px;
    background: transparent;
}}

QDockWidget::close-button:hover, QDockWidget::float-button:hover {{
    background: {PALETTE['bg_hover']};
    border-color: {PALETTE['border_strong']};
}}

QTabWidget::pane {{
    border: 1px solid {PALETTE['border']};
    background-color: {PALETTE['bg_panel']};
    border-radius: {RADII['sm']}px;
}}

QTabBar {{
    background-color: {PALETTE['bg_canvas']};
}}

QTabBar::tab {{
    background-color: {PALETTE['bg_canvas']};
    color: {PALETTE['text_muted']};
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    min-width: 58px;
    padding: 5px 11px;
    margin-right: 2px;
    font-weight: 600;
    font-size: 8.2pt;
}}

QTabBar::tab:hover {{
    color: {PALETTE['text_primary']};
    background-color: {PALETTE['bg_elevated']};
}}

QTabBar::tab:selected {{
    background-color: {PALETTE['bg_panel']};
    color: {PALETTE['text_primary']};
    border-bottom: 2px solid {PALETTE['accent']};
}}

/* ==== Cards, Headers, Stage & Timecode ==== */
QFrame#panelHeaderBar {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
}}

QFrame#studioCard, QWidget#studioCard {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
}}

QFrame#proposalCard {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['accent_border']};
    border-left: 3px solid {PALETTE['accent']};
    border-radius: {RADII['md']}px;
}}

QFrame#monitorStage {{
    background-color: {PALETTE['bg_canvas']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
}}

QFrame#trackHeaderRow {{
    background-color: {PALETTE['bg_elevated']};
    border-bottom: 1px solid {PALETTE['border']};
    border-right: 1px solid {PALETTE['border']};
}}

QFrame#trackHeaderRow QPushButton {{
    padding: 0px 3px;
    font-size: 7.4pt;
    border-radius: {RADII['xs']}px;
    min-height: 18px;
    max-height: 18px;
}}

QFrame#trackHeaderRow QPushButton:checked {{
    background-color: {PALETTE['cyprus']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_on_cyprus']};
}}

QLabel#timelineCorner {{
    background-color: {PALETTE['bg_canvas']};
    color: {PALETTE['text_muted']};
    border-bottom: 1px solid {PALETTE['border']};
    border-right: 1px solid {PALETTE['border']};
    font-size: 7.6pt;
    font-weight: 700;
    letter-spacing: 0.8px;
}}

QLabel#sectionHeader {{
    color: {PALETTE['text_secondary']};
    font-size: 7.8pt;
    font-weight: 700;
    letter-spacing: 0.7px;
    background: transparent;
}}

QLabel#dialogTitle {{
    color: {PALETTE['text_primary']};
    font-size: 11.5pt;
    font-weight: 700;
    background: transparent;
}}

QLabel#mutedText {{
    color: {PALETTE['text_muted']};
    background: transparent;
    font-size: 8.2pt;
}}

QLabel#timecodeLabel {{
    color: {PALETTE['brand_sand']};
    background-color: {PALETTE['bg_canvas']};
    border: 1px solid {PALETTE['border_strong']};
    border-radius: {RADII['sm']}px;
    padding: 0px 9px;
    min-height: {CONTROL_H['sm'] - 2}px;
    max-height: {CONTROL_H['sm'] - 2}px;
    font-family: {TYPOGRAPHY['mono_family']};
    font-size: 9.4pt;
    font-weight: 600;
}}

/* ==== Status Badges (Exact uniform 24px pill height) ==== */
QLabel#badgeSuccess, QLabel#badgeWarning, QLabel#badgeInfo,
QLabel#badgeDanger, QLabel#badgeCoral, QLabel#badgeNeutral {{
    border-radius: {RADII['sm']}px;
    padding: 0px 8px;
    min-height: {CONTROL_H['chip'] - 2}px;
    max-height: {CONTROL_H['chip'] - 2}px;
    font-size: 7.8pt;
    font-weight: 600;
}}

QLabel#badgeSuccess {{
    background-color: {PALETTE['success_soft']};
    color: {PALETTE['success_text']};
    border: 1px solid {PALETTE['success_border']};
}}

QLabel#badgeWarning {{
    background-color: {PALETTE['warning_soft']};
    color: {PALETTE['warning_text']};
    border: 1px solid {PALETTE['warning_border']};
}}

QLabel#badgeInfo {{
    background-color: {PALETTE['info_soft']};
    color: {PALETTE['info_text']};
    border: 1px solid {PALETTE['info_border']};
}}

QLabel#badgeDanger {{
    background-color: {PALETTE['danger_soft']};
    color: {PALETTE['danger_text']};
    border: 1px solid {PALETTE['danger_border']};
}}

QLabel#badgeCoral {{
    background-color: {PALETTE['accent_soft']};
    color: {PALETTE['accent_text']};
    border: 1px solid {PALETTE['accent_border']};
}}

QLabel#badgeNeutral {{
    background-color: {PALETTE['bg_surface']};
    color: {PALETTE['text_secondary']};
    border: 1px solid {PALETTE['border_strong']};
}}

/* ==== Unified Precision Button System (26px default dense; QDialog lifts to 30px) ==== */
QPushButton {{
    background-color: {PALETTE['bg_surface']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border_strong']};
    border-radius: {RADII['md']}px;
    min-height: {CONTROL_H['sm'] - 2}px;
    max-height: {CONTROL_H['sm'] - 2}px;
    padding: 0px 10px;
    font-weight: 500;
    font-size: 8.3pt;
}}

QPushButton:hover {{
    background-color: {PALETTE['bg_hover']};
    border-color: {PALETTE['text_muted']};
}}

QPushButton:pressed {{
    background-color: {PALETTE['bg_pressed']};
}}

QPushButton:checked {{
    background-color: {PALETTE['cyprus']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_on_cyprus']};
}}

QPushButton:focus {{
    border-color: {PALETTE['accent']};
}}

QPushButton:disabled {{
    background-color: {PALETTE['bg_elevated']};
    color: {PALETTE['text_muted']};
    border-color: {PALETTE['border']};
}}

/* Primary CTA: Coral Orange with crisp #000000 ink (6.3:1 AA contrast) */
QPushButton#primaryButton {{
    background-color: {PALETTE['accent']};
    border: 1px solid {PALETTE['accent_hover']};
    color: {PALETTE['text_on_coral']};
    font-weight: 700;
}}

QPushButton#primaryButton:hover {{
    background-color: {PALETTE['accent_hover']};
    border-color: {PALETTE['accent_pressed']};
}}

QPushButton#primaryButton:pressed {{
    background-color: {PALETTE['accent_pressed']};
}}

QPushButton#primaryButton:disabled {{
    background-color: {PALETTE['accent_soft']};
    border-color: {PALETTE['border']};
    color: {PALETTE['text_muted']};
}}

/* Secondary Brand Surface: Cyprus with Sand Dune ink (8.8:1 AAA contrast) */
QPushButton#cyprusButton {{
    background-color: {PALETTE['cyprus']};
    border: 1px solid {PALETTE['cyprus_border']};
    color: {PALETTE['text_on_cyprus']};
    font-weight: 600;
}}

QPushButton#cyprusButton:hover {{
    background-color: {PALETTE['cyprus_hover']};
    border-color: {PALETTE['cyprus_text']};
}}

QPushButton#cyprusButton:pressed {{
    background-color: {PALETTE['cyprus_pressed']};
}}

QPushButton#cyprusButton:disabled {{
    background-color: {PALETTE['cyprus_soft']};
    border-color: {PALETTE['border']};
    color: {PALETTE['text_muted']};
}}

/* Neutral High-Contrast Surface: Sand Dune with Black ink (17.1:1 AAA contrast) */
QPushButton#sandButton {{
    background-color: {PALETTE['sand']};
    border: 1px solid {PALETTE['sand_border']};
    color: {PALETTE['text_on_sand']};
    font-weight: 600;
}}

QPushButton#sandButton:hover {{
    background-color: {PALETTE['sand_hover']};
}}

QPushButton#sandButton:pressed {{
    background-color: {PALETTE['sand_pressed']};
}}

/* Ghost Action — MATCHES sibling height identically */
QPushButton#ghostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {PALETTE['text_secondary']};
    padding: 0px 8px;
}}

QPushButton#ghostButton:hover {{
    background-color: {PALETTE['bg_surface']};
    border-color: {PALETTE['border']};
    color: {PALETTE['text_primary']};
}}

QPushButton#ghostButton:checked {{
    background-color: {PALETTE['cyprus_soft']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_primary']};
}}

/* Destructive Action */
QPushButton#dangerButton {{
    background-color: {PALETTE['danger_soft']};
    border: 1px solid {PALETTE['danger_border']};
    color: {PALETTE['danger_text']};
    font-weight: 600;
}}

QPushButton#dangerButton:hover {{
    background-color: {PALETTE['accent']};
    border-color: {PALETTE['accent_hover']};
    color: {PALETTE['text_on_coral']};
}}

QPushButton#dangerButton:disabled {{
    background-color: {PALETTE['bg_elevated']};
    border-color: {PALETTE['border']};
    color: {PALETTE['text_muted']};
}}

/* Square Icon Button */
QPushButton#iconButton {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
    padding: 0px;
}}

/* Explicit Medium Control Tier (e.g., 30x30 transport icons & 80x30 Play CTA) */
QPushButton[controlTier="md"],
QPushButton#iconButton[controlTier="md"],
QPushButton#primaryButton[controlTier="md"],
QPushButton#cyprusButton[controlTier="md"],
QPushButton#sandButton[controlTier="md"],
QPushButton#dangerButton[controlTier="md"],
QPushButton#ghostButton[controlTier="md"] {{
    min-height: {CONTROL_H['md'] - 2}px;
    max-height: {CONTROL_H['md'] - 2}px;
}}

/* Explicit Small Control Tier for inline status badges matching 26px toolbar rows */
QLabel#badgeSuccess[controlTier="sm"],
QLabel#badgeWarning[controlTier="sm"],
QLabel#badgeInfo[controlTier="sm"],
QLabel#badgeDanger[controlTier="sm"],
QLabel#badgeCoral[controlTier="sm"],
QLabel#badgeNeutral[controlTier="sm"] {{
    min-height: {CONTROL_H['sm'] - 2}px;
    max-height: {CONTROL_H['sm'] - 2}px;
}}

QPushButton#iconButton:hover {{
    background-color: {PALETTE['bg_hover']};
    border-color: {PALETTE['border_strong']};
}}

QPushButton#iconButton:checked {{
    background-color: {PALETTE['cyprus']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_on_cyprus']};
}}

/* Quick Prompt Chip */
QPushButton#chipButton {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['sm']}px;
    color: {PALETTE['text_secondary']};
    min-height: {CONTROL_H['chip'] - 2}px;
    max-height: {CONTROL_H['chip'] - 2}px;
    padding: 0px 7px;
    font-size: 7.7pt;
    font-weight: 500;
}}

QPushButton#chipButton:hover {{
    background-color: {PALETTE['cyprus_soft']};
    border-color: {PALETTE['cyprus_border']};
    color: {PALETTE['text_primary']};
}}

/* ==== Dialog Control Tier (Unified 30px Height across ALL inputs & buttons) ==== */
QDialog QPushButton {{
    min-height: {CONTROL_H['md'] - 2}px;
    max-height: {CONTROL_H['md'] - 2}px;
    padding: 0px 14px;
}}

QDialog QLineEdit, QDialog QComboBox, QDialog QSpinBox, QDialog QDoubleSpinBox {{
    min-height: {CONTROL_H['md'] - 2}px;
    max-height: {CONTROL_H['md'] - 2}px;
    padding: 0px 9px;
}}

/* ==== Uniform Form Inputs (26px dense editor default) ==== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {PALETTE['bg_canvas']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
    min-height: {CONTROL_H['sm'] - 2}px;
    max-height: {CONTROL_H['sm'] - 2}px;
    padding: 0px 8px;
    selection-background-color: {PALETTE['cyprus']};
    selection-color: {PALETTE['text_primary']};
}}

QPlainTextEdit, QTextBrowser {{
    background-color: {PALETTE['bg_canvas']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
    padding: 5px 8px;
    selection-background-color: {PALETTE['cyprus']};
    selection-color: {PALETTE['text_primary']};
}}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {PALETTE['border_strong']};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{
    border-color: {PALETTE['accent']};
}}

QComboBox::drop-down {{
    border: none;
    width: 18px;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: 16px;
}}

QComboBox QAbstractItemView {{
    background-color: {PALETTE['bg_elevated']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border_strong']};
    selection-background-color: {PALETTE['cyprus']};
    selection-color: {PALETTE['text_on_cyprus']};
    outline: none;
}}

QCheckBox {{
    color: {PALETTE['text_primary']};
    spacing: 6px;
    background: transparent;
    min-height: {CONTROL_H['chip']}px;
}}

QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid {PALETTE['border_strong']};
    background-color: {PALETTE['bg_canvas']};
}}

QCheckBox::indicator:hover {{
    border-color: {PALETTE['text_secondary']};
}}

QCheckBox::indicator:checked {{
    background-color: {PALETTE['cyprus']};
    border-color: {PALETTE['cyprus_text']};
}}

/* ==== Lists, Trees & Tables ==== */
QTreeWidget, QListWidget, QTableWidget {{
    background-color: {PALETTE['bg_canvas']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
    outline: none;
    alternate-background-color: {PALETTE['bg_elevated']};
}}

QHeaderView::section {{
    background-color: {PALETTE['bg_elevated']};
    color: {PALETTE['text_secondary']};
    border: none;
    border-right: 1px solid {PALETTE['border']};
    border-bottom: 1px solid {PALETTE['border']};
    padding: 5px 8px;
    font-size: 7.9pt;
    font-weight: 700;
    letter-spacing: 0.3px;
}}

QTreeWidget::item, QListWidget::item {{
    padding: 4px 6px;
    border-radius: {RADII['sm']}px;
}}

QTreeWidget::item:hover, QListWidget::item:hover {{
    background-color: {PALETTE['bg_elevated']};
}}

QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: {PALETTE['cyprus_soft']};
    border: 1px solid {PALETTE['cyprus_border']};
    color: {PALETTE['text_primary']};
}}

QTableWidget::item:selected {{
    background-color: {PALETTE['cyprus_soft']};
    color: {PALETTE['text_primary']};
}}

/* ==== Group Boxes ==== */
QGroupBox {{
    background-color: {PALETTE['bg_panel']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['md']}px;
    margin-top: 10px;
    padding: 14px 12px 12px 12px;
    font-weight: 700;
    color: {PALETTE['text_secondary']};
    font-size: 8.2pt;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    background-color: {PALETTE['bg_panel']};
    color: {PALETTE['brand_sand']};
}}

/* ==== Progress Bars, Sliders & Scrollbars ==== */
QProgressBar {{
    background-color: {PALETTE['bg_canvas']};
    border: 1px solid {PALETTE['border']};
    border-radius: {RADII['sm']}px;
    text-align: center;
    font-size: 7.9pt;
    font-weight: 600;
    color: {PALETTE['text_primary']};
}}

QProgressBar::chunk {{
    background-color: {PALETTE['accent']};
    border-radius: 3px;
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {PALETTE['bg_surface']};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {PALETTE['cyprus']};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {PALETTE['brand_sand']};
    border: 1px solid {PALETTE['bg_canvas']};
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}

QSlider::handle:horizontal:hover {{
    background: {PALETTE['accent']};
}}

QScrollBar:vertical {{
    background: {PALETTE['bg_canvas']};
    width: 8px;
}}

QScrollBar::handle:vertical {{
    background: {PALETTE['bg_surface']};
    min-height: 24px;
    border-radius: 4px;
    margin: 2px;
}}

QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: {PALETTE['cyprus']};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    height: 0px;
    width: 0px;
}}

QScrollBar:horizontal {{
    background: {PALETTE['bg_canvas']};
    height: 8px;
}}

QScrollBar::handle:horizontal {{
    background: {PALETTE['bg_surface']};
    min-width: 24px;
    border-radius: 4px;
    margin: 2px;
}}

/* ==== HYPERION AI Instructor Bar (Centralized, zero inline QSS reparsing) ==== */
QFrame#hyperionPromptBar {{
    background-color: {PALETTE['bg_elevated']};
    border: 1px solid {PALETTE['border_strong']};
    border-radius: {RADII['lg'] + 2}px;
}}

QPlainTextEdit#promptEdit {{
    background: transparent;
    color: {PALETTE['text_primary']};
    border: none;
    padding: 1px 2px;
    font-size: 8.6pt;
}}

QWidget#promptChipsWrap {{
    background: transparent;
}}

QFrame#promptChip {{
    background-color: {PALETTE['cyprus_soft']};
    border: 1px solid {PALETTE['cyprus_border']};
    border-radius: {RADII['sm']}px;
}}

QLabel#promptChipLabel {{
    border: none;
    background: transparent;
    color: {PALETTE['text_primary']};
    font-size: 7.6pt;
}}

QPushButton#promptChipRemove {{
    border: none;
    background: transparent;
    color: {PALETTE['text_secondary']};
    font-size: 9pt;
    padding: 0px;
    min-height: 16px;
    max-height: 16px;
}}

QPushButton#promptChipRemove:hover {{
    color: {PALETTE['text_primary']};
}}

QPushButton[effortMax="true"] {{
    color: {PALETTE['accent']};
    font-weight: 700;
}}

QPushButton[dictState="listening"] {{
    border-color: {PALETTE['accent']};
    background-color: {PALETTE['accent_soft']};
}}

QPushButton[dictState="transcribing"] {{
    border-color: {PALETTE['cyprus_border']};
    background-color: {PALETTE['cyprus_soft']};
}}

/* ==== Status Bar ==== */
QStatusBar {{
    background-color: {PALETTE['bg_canvas']};
    border-top: 1px solid {PALETTE['border']};
    color: {PALETTE['text_secondary']};
    padding: 2px 8px;
    font-size: 8pt;
}}

QStatusBar::item {{
    border: none;
}}

QToolTip {{
    background-color: {PALETTE['tooltip_surface']};
    color: {PALETTE['tooltip_ink']};
    border: 1px solid {PALETTE['tooltip_border']};
    border-radius: {RADII['md']}px;
    padding: 4px 8px;
    font-size: 8.2pt;
    font-weight: 500;
}}
"""


_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}


def _ensure_qss_svg_assets() -> dict[str, str]:
    """Write tiny cached SVG UI glyphs (checkmark, chevrons) into writable cache dir."""
    icon_dir = Path(get_user_data_dir()) / "cache" / "ui_glyphs"
    try:
        icon_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        return {}
    svgs = {
        "check": (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.2 6.2 L4.8 8.8 L9.8 3.2" fill="none" stroke="{BRAND_SAND}" '
            'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "down": (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.6 4.4 L6 7.8 L9.4 4.4" fill="none" stroke="{PALETTE["text_secondary"]}" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "up": (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.6 7.6 L6 4.2 L9.4 7.6" fill="none" stroke="{PALETTE["text_secondary"]}" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
    }
    urls: dict[str, str] = {}
    for name, xml in svgs.items():
        p = icon_dir / f"{name}.svg"
        try:
            if not p.exists() or p.read_text(encoding="utf-8") != xml:
                p.write_text(xml, encoding="utf-8")
            urls[name] = p.resolve().as_posix()
        except Exception:
            pass
    return urls


def apply_studio_theme(app: QApplication) -> None:
    """Apply dark Fusion base palette + Black/Coral/Sand/Cyprus design system."""
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(PALETTE["bg_panel"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(PALETTE["text_primary"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(PALETTE["bg_canvas"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(PALETTE["bg_elevated"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(PALETTE["text_primary"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(PALETTE["bg_surface"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(PALETTE["text_primary"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(PALETTE["cyprus"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(PALETTE["text_primary"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(PALETTE["tooltip_surface"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(PALETTE["tooltip_ink"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(PALETTE["text_muted"]))
    app.setPalette(pal)

    glyphs = _ensure_qss_svg_assets()
    extra_qss = ""
    if "check" in glyphs:
        extra_qss += f'\nQCheckBox::indicator:checked {{ image: url("{glyphs["check"]}"); }}'
    if "down" in glyphs:
        extra_qss += (
            f'\nQComboBox::down-arrow {{ image: url("{glyphs["down"]}"); width: 10px; height: 10px; }}'
            f'\nQSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{glyphs["down"]}"); width: 8px; height: 8px; }}'
        )
    if "up" in glyphs:
        extra_qss += (
            f'\nQSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{glyphs["up"]}"); width: 8px; height: 8px; }}'
        )
    app.setStyleSheet(STUDIO_QSS + extra_qss)


def make_studio_icon(kind: str, color: str = BRAND_SAND, size: int = 16) -> QIcon:
    """Render and cache crisp vector icons using QPainter (zero external PNG files)."""
    cache_key = (kind, color, size)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # Draw on normalized 18x18 coordinate space scaled cleanly to requested size
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 18.0
    p.scale(scale, scale)
    s = 18.0
    pen = QPen(QColor(color), 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    if kind == "new":
        p.drawRoundedRect(QRectF(3.5, 2.5, s - 7.0, s - 5.0), 2.0, 2.0)
        p.drawLine(QPointF(s / 2, 6.0), QPointF(s / 2, s - 6.0))
        p.drawLine(QPointF(6.0, s / 2), QPointF(s - 6.0, s / 2))
    elif kind == "open":
        p.drawRoundedRect(QRectF(2.5, 5.0, s - 5.0, s - 7.5), 2.0, 2.0)
        p.drawLine(QPointF(3.0, 5.0), QPointF(7.5, 3.0))
        p.drawLine(QPointF(7.5, 3.0), QPointF(10.0, 5.0))
    elif kind == "save":
        p.drawRoundedRect(QRectF(3.0, 3.0, s - 6.0, s - 6.0), 2.0, 2.0)
        p.drawRect(QRectF(5.5, 3.0, s - 11.0, 4.5))
        p.drawRect(QRectF(5.5, s - 7.5, s - 11.0, 4.5))
    elif kind == "layout":
        p.drawRoundedRect(QRectF(2.5, 2.5, s - 5.0, s - 5.0), 2.0, 2.0)
        p.drawLine(QPointF(6.5, 2.5), QPointF(6.5, s - 7.0))
        p.drawLine(QPointF(2.5, s - 7.0), QPointF(s - 2.5, s - 7.0))
    elif kind == "sidebar":
        p.drawRoundedRect(QRectF(2.5, 3.0, s - 5.0, s - 6.0), 2.0, 2.0)
        p.drawLine(QPointF(7.0, 3.0), QPointF(7.0, s - 3.0))
    elif kind == "settings":
        p.drawEllipse(QRectF(5.5, 5.5, s - 11.0, s - 11.0))
        cx, cy = s / 2, s / 2
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(cx + 4.8 * math.cos(rad), cy + 4.8 * math.sin(rad)),
                QPointF(cx + 7.0 * math.cos(rad), cy + 7.0 * math.sin(rad)),
            )
    elif kind in ("ai", "spark"):
        cx, cy = s / 2, s / 2
        star = QPolygonF([
            QPointF(cx, 2.2), QPointF(cx + 1.9, cy - 1.9), QPointF(s - 2.2, cy),
            QPointF(cx + 1.9, cy + 1.9), QPointF(cx, s - 2.2), QPointF(cx - 1.9, cy + 1.9),
            QPointF(2.2, cy), QPointF(cx - 1.9, cy - 1.9),
        ])
        p.drawPolygon(star)
    elif kind == "play":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(5.2, 3.6), QPointF(s - 3.8, s / 2), QPointF(5.2, s - 3.6)]))
    elif kind == "pause":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(4.8, 3.6, 3.2, s - 7.2), 1.0, 1.0)
        p.drawRoundedRect(QRectF(s - 8.0, 3.6, 3.2, s - 7.2), 1.0, 1.0)
    elif kind == "stop":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(4.8, 4.8, s - 9.6, s - 9.6), 1.5, 1.5)
    elif kind == "step_back":
        p.drawLine(QPointF(5.0, 4.2), QPointF(5.0, s - 4.2))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(s - 4.8, 4.2), QPointF(7.2, s / 2), QPointF(s - 4.8, s - 4.2)]))
    elif kind == "step_fwd":
        p.drawLine(QPointF(s - 5.0, 4.2), QPointF(s - 5.0, s - 4.2))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(4.8, 4.2), QPointF(s - 7.2, s / 2), QPointF(4.8, s - 4.2)]))
    elif kind == "skip_start":
        p.drawLine(QPointF(4.2, 4.2), QPointF(4.2, s - 4.2))
        p.drawLine(QPointF(6.5, 4.2), QPointF(6.5, s - 4.2))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(s - 4.2, 4.2), QPointF(8.6, s / 2), QPointF(s - 4.2, s - 4.2)]))
    elif kind == "skip_end":
        p.drawLine(QPointF(s - 4.2, 4.2), QPointF(s - 4.2, s - 4.2))
        p.drawLine(QPointF(s - 6.5, 4.2), QPointF(s - 6.5, s - 4.2))
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(4.2, 4.2), QPointF(s - 8.6, s / 2), QPointF(4.2, s - 4.2)]))
    elif kind == "fullscreen":
        p.drawPolyline(QPolygonF([QPointF(3.0, 6.5), QPointF(3.0, 3.0), QPointF(6.5, 3.0)]))
        p.drawPolyline(QPolygonF([QPointF(s - 6.5, 3.0), QPointF(s - 3.0, 3.0), QPointF(s - 3.0, 6.5)]))
        p.drawPolyline(QPolygonF([QPointF(3.0, s - 6.5), QPointF(3.0, s - 3.0), QPointF(6.5, s - 3.0)]))
        p.drawPolyline(QPolygonF([QPointF(s - 6.5, s - 3.0), QPointF(s - 3.0, s - 3.0), QPointF(s - 3.0, s - 6.5)]))
    elif kind == "volume":
        p.drawPolygon(QPolygonF([QPointF(3.2, 7.0), QPointF(6.0, 7.0), QPointF(9.5, 4.0), QPointF(9.5, s - 4.0), QPointF(6.0, s - 7.0), QPointF(3.2, s - 7.0)]))
        p.drawArc(QRectF(8.5, 5.5, 5.5, s - 11.0), -60 * 16, 120 * 16)
    elif kind == "mute":
        p.drawPolygon(QPolygonF([QPointF(3.2, 7.0), QPointF(6.0, 7.0), QPointF(9.5, 4.0), QPointF(9.5, s - 4.0), QPointF(6.0, s - 7.0), QPointF(3.2, s - 7.0)]))
        p.drawLine(QPointF(11.5, 6.5), QPointF(15.2, 11.5))
        p.drawLine(QPointF(15.2, 6.5), QPointF(11.5, 11.5))
    elif kind == "export":
        p.drawRoundedRect(QRectF(3.0, 3.5, s - 6.0, s - 7.0), 2.0, 2.0)
        p.drawLine(QPointF(s / 2, 11.5), QPointF(s / 2, 5.5))
        p.drawLine(QPointF(s / 2 - 3.0, 8.0), QPointF(s / 2, 5.5))
        p.drawLine(QPointF(s / 2 + 3.0, 8.0), QPointF(s / 2, 5.5))
    elif kind in ("film", "video"):
        p.drawRoundedRect(QRectF(2.5, 4.0, s - 5.0, s - 8.0), 2.0, 2.0)
        p.drawLine(QPointF(6.0, 4.0), QPointF(6.0, s - 4.0))
        p.drawLine(QPointF(s - 6.0, 4.0), QPointF(s - 6.0, s - 4.0))
    elif kind == "audio":
        p.drawLine(QPointF(4.0, s * 0.65), QPointF(4.0, s * 0.35))
        p.drawLine(QPointF(7.5, s * 0.8), QPointF(7.5, s * 0.2))
        p.drawLine(QPointF(11.0, s * 0.68), QPointF(11.0, s * 0.32))
        p.drawLine(QPointF(14.5, s * 0.58), QPointF(14.5, s * 0.42))
    elif kind == "image":
        p.drawRoundedRect(QRectF(2.5, 3.5, s - 5.0, s - 7.0), 2.0, 2.0)
        p.drawEllipse(QPointF(6.2, 6.8), 1.3, 1.3)
        p.drawPolyline(QPolygonF([QPointF(4.0, s - 5.0), QPointF(8.0, 9.5), QPointF(11.0, 12.0), QPointF(14.5, 8.5)]))
    elif kind == "folder":
        p.drawRoundedRect(QRectF(2.5, 4.5, s - 5.0, s - 7.0), 2.0, 2.0)
        p.drawLine(QPointF(3.0, 4.5), QPointF(7.5, 2.8))
    elif kind == "cut":
        p.drawLine(QPointF(s / 2, 2.5), QPointF(s / 2, s - 2.5))
        p.drawLine(QPointF(s / 2 - 4.0, 5.5), QPointF(s / 2 + 4.0, 12.5))
    elif kind == "undo":
        p.drawLine(QPointF(4.0, 7.0), QPointF(13.5, 7.0))
        p.drawLine(QPointF(4.0, 7.0), QPointF(7.0, 4.2))
        p.drawLine(QPointF(4.0, 7.0), QPointF(7.0, 9.8))
    elif kind == "redo":
        p.drawLine(QPointF(14.0, 7.0), QPointF(4.5, 7.0))
        p.drawLine(QPointF(14.0, 7.0), QPointF(11.0, 4.2))
        p.drawLine(QPointF(14.0, 7.0), QPointF(11.0, 9.8))
    elif kind == "snap":
        p.drawArc(QRectF(4.0, 3.0, s - 8.0, s - 6.0), 0, 180 * 16)
        p.drawLine(QPointF(4.0, s / 2), QPointF(4.0, s - 3.5))
        p.drawLine(QPointF(s - 4.0, s / 2), QPointF(s - 4.0, s - 3.5))
    elif kind == "effects":
        p.drawRoundedRect(QRectF(3.0, 3.0, s - 6.0, s - 6.0), 2.5, 2.5)
        p.drawLine(QPointF(6.0, s - 5.5), QPointF(s - 5.5, 6.0))
        p.drawEllipse(QPointF(6.2, 6.2), 1.0, 1.0)
        p.drawEllipse(QPointF(s - 6.2, s - 6.2), 1.0, 1.0)
    elif kind == "color":
        p.drawEllipse(QRectF(3.0, 3.0, s - 6.0, s - 6.0))
        p.drawLine(QPointF(s / 2, 3.0), QPointF(s / 2, s - 3.0))
        p.drawLine(QPointF(3.0, s / 2), QPointF(s - 3.0, s / 2))
    elif kind == "text":
        p.drawLine(QPointF(4.0, 4.5), QPointF(s - 4.0, 4.5))
        p.drawLine(QPointF(s / 2, 4.5), QPointF(s / 2, s - 4.0))
        p.drawLine(QPointF(s / 2 - 2.5, s - 4.0), QPointF(s / 2 + 2.5, s - 4.0))
    elif kind == "keyframe":
        cx, cy = s / 2, s / 2
        p.drawPolygon(QPolygonF([QPointF(cx, 3.0), QPointF(s - 3.0, cy), QPointF(cx, s - 3.0), QPointF(3.0, cy)]))
    elif kind == "queue":
        p.drawLine(QPointF(3.5, 5.0), QPointF(s - 3.5, 5.0))
        p.drawLine(QPointF(3.5, 9.0), QPointF(s - 6.0, 9.0))
        p.drawLine(QPointF(3.5, 13.0), QPointF(s - 3.5, 13.0))
    elif kind == "grid":
        for rx in (3.2, 10.0):
            for ry in (3.2, 10.0):
                p.drawRoundedRect(QRectF(rx, ry, 4.8, 4.8), 1.0, 1.0)
    elif kind == "list":
        for ry in (4.8, 9.0, 13.2):
            p.drawLine(QPointF(3.2, ry), QPointF(s - 3.2, ry))
    elif kind == "properties":
        p.drawRoundedRect(QRectF(3.0, 3.0, s - 6.0, s - 6.0), 2.0, 2.0)
        p.drawLine(QPointF(6.0, 7.0), QPointF(s - 6.0, 7.0))
        p.drawLine(QPointF(6.0, 10.5), QPointF(s - 7.5, 10.5))
    elif kind == "trash":
        p.drawLine(QPointF(3.5, 5.0), QPointF(s - 3.5, 5.0))
        p.drawRoundedRect(QRectF(4.8, 5.0, s - 9.6, s - 7.8), 1.5, 1.5)
        p.drawLine(QPointF(7.0, 3.2), QPointF(s - 7.0, 3.2))
    elif kind == "timeline":
        p.drawRoundedRect(QRectF(2.5, 3.8, s - 5.0, 3.8), 1.2, 1.2)
        p.drawRoundedRect(QRectF(5.5, 9.6, s - 8.0, 3.8), 1.2, 1.2)
    else:
        p.drawEllipse(QRectF(3.5, 3.5, s - 7.0, s - 7.0))

    p.end()
    icon = QIcon(pm)
    _ICON_CACHE[cache_key] = icon
    return icon
