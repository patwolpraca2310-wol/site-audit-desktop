"""Arkusz stylów Qt (QSS) budowany z tokenów motywu.

Widżety wybierają wygląd właściwościami dynamicznymi, np. ``variant="primary"`` dla przycisków
czy ``role="card-title"`` dla etykiet – bez osobnych klas dla każdego wariantu.
"""

from __future__ import annotations

from PySide6.QtGui import QColor

from audyt_stron.paths import ICONS_DIR
from audyt_stron.ui.theme.fonts import FontFamilies
from audyt_stron.ui.theme.tokens import Colors


def _rgba(hex_color: str, alpha: float) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.3f})"


def _gradient(start: str, end: str) -> str:
    return f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {start}, stop:1 {end})"


def build_stylesheet(fonts: FontFamilies) -> str:
    c = Colors
    primary = _gradient("#6152D8", "#3F83D9")
    primary_hover = _gradient("#6D5FE3", "#4B90E4")
    primary_pressed = _gradient("#5446C4", "#3674C6")
    segment_checked = _gradient(_rgba("#6152D8", 0.95), _rgba("#3F83D9", 0.95))
    arrow_up = (ICONS_DIR / "qss" / "chevron-up.svg").as_posix()
    arrow_down = (ICONS_DIR / "qss" / "chevron-down.svg").as_posix()
    return f"""
/* === Podstawy ======================================================== */
QMainWindow, #AppShell {{ background-color: {c.BACKGROUND}; }}
QToolTip {{
    background-color: {c.SURFACE_RAISED}; color: {c.TEXT};
    border: 1px solid {c.BORDER_STRONG}; padding: 7px 10px; font-size: 13px;
}}
QScrollArea#ViewScroll {{ background: transparent; border: none; }}
QScrollArea#ViewScroll > QWidget#qt_scrollarea_viewport {{ background: transparent; }}

/* === Typografia (etykiety z właściwością role) ========================== */
QLabel {{ background: transparent; }}
QLabel[role="page-title"] {{
    font-family: "{fonts.display}"; font-size: 22px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="page-subtitle"] {{ font-size: 13px; color: {c.TEXT_SECONDARY}; }}
QLabel[role="brand-title"] {{
    font-family: "{fonts.display}"; font-size: 15px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="brand-caption"] {{ font-size: 12px; color: {c.TEXT_MUTED}; }}
QLabel[role="nav-caption"] {{ color: {c.TEXT_MUTED}; }}
QLabel[role="eyebrow"] {{ color: {c.ACCENT_SOFT}; }}
QLabel[role="hero-title"] {{
    font-family: "{fonts.display}"; font-size: 27px; font-weight: 600; color: #F4F5FB;
}}
QLabel[role="hero-text"] {{ font-size: 14px; color: #B8BFD5; }}
QLabel[role="card-title"] {{ font-size: 16px; font-weight: 600; color: {c.TEXT}; }}
QLabel[role="card-subtitle"] {{ font-size: 13px; color: {c.TEXT_SECONDARY}; }}
QLabel[role="action-title"] {{ font-size: 17px; font-weight: 600; color: {c.TEXT}; }}
QLabel[role="action-text"] {{ font-size: 13px; color: {c.TEXT_SECONDARY}; }}
QLabel[role="stat-label"] {{ font-size: 13px; font-weight: 500; color: {c.TEXT_SECONDARY}; }}
QLabel[role="stat-value"] {{
    font-family: "{fonts.display}"; font-size: 30px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="field-label"] {{ font-size: 13px; font-weight: 600; color: {c.TEXT_SECONDARY}; }}
QLabel[role="step-title"] {{ font-size: 14px; font-weight: 600; color: {c.TEXT}; }}
QLabel[role="empty-title"] {{
    font-family: "{fonts.display}"; font-size: 21px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="body"] {{ font-size: 14px; color: {c.TEXT}; }}
QLabel[role="secondary"] {{ font-size: 13px; color: {c.TEXT_SECONDARY}; }}
QLabel[role="caption"] {{ font-size: 12px; color: {c.TEXT_MUTED}; }}
QLabel[role="summary-title"] {{
    font-family: "{fonts.display}"; font-size: 19px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="info-value"] {{ font-size: 13px; font-weight: 500; color: {c.TEXT}; }}
QLabel[role="mini-value"] {{
    font-family: "{fonts.display}"; font-size: 22px; font-weight: 600; color: {c.TEXT};
}}
QLabel[role="code"] {{
    font-family: "{fonts.mono}"; font-size: 12px; color: #C9CFE0;
    background-color: {c.INPUT}; border: 1px solid {c.BORDER}; border-radius: 8px;
    padding: 8px 10px;
}}
QLabel[role="recommendation"] {{
    font-size: 13px; color: #D5DAF0; background-color: {_rgba(c.ACCENT_VIOLET, 0.10)};
    border-left: 3px solid {_rgba(c.ACCENT_SOFT, 0.55)}; border-radius: 4px; padding: 8px 12px;
}}
QLabel[tone="positive"] {{ color: {c.SUCCESS}; }}
QLabel[tone="negative"] {{ color: {c.DANGER}; }}
QLabel[tone="warning"] {{ color: {c.WARNING}; }}

QLabel[role="badge"] {{
    color: #C4C9FF; background-color: {_rgba(c.ACCENT_SOFT, 0.09)};
    border: 1px solid {_rgba(c.ACCENT_SOFT, 0.28)}; border-radius: 13px;
    padding: 4px 12px; font-size: 12px; font-weight: 600;
}}
QLabel[role="kind"] {{
    color: {c.TEXT_SECONDARY}; background-color: {c.SURFACE_RAISED};
    border: 1px solid {c.BORDER_STRONG}; border-radius: 9px;
    padding: 2px 8px; font-size: 11px; font-weight: 600;
}}
QLabel[role="kbd"] {{
    color: {c.TEXT}; background-color: {c.SURFACE_RAISED};
    border: 1px solid {c.BORDER_STRONG}; border-bottom: 2px solid {c.BORDER_STRONG};
    border-radius: 6px; padding: 3px 8px; font-family: "{fonts.mono}"; font-size: 12px;
}}
QLabel[role="step"] {{
    min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;
    border-radius: 15px; background: {primary};
    color: #FFFFFF; font-size: 13px; font-weight: 700;
}}
QLabel[role="grade"] {{
    border-radius: 11px; padding: 3px 11px; font-size: 12px; font-weight: 600;
}}
QLabel[role="grade"][level="excellent"] {{
    color: #72D9AE; background-color: {_rgba(c.SUCCESS, 0.14)};
    border: 1px solid {_rgba(c.SUCCESS, 0.40)};
}}
QLabel[role="grade"][level="good"] {{
    color: #8ED1EE; background-color: {_rgba(c.GOOD, 0.14)};
    border: 1px solid {_rgba(c.GOOD, 0.40)};
}}
QLabel[role="grade"][level="fair"] {{
    color: #F2C584; background-color: {_rgba(c.WARNING, 0.14)};
    border: 1px solid {_rgba(c.WARNING, 0.40)};
}}
QLabel[role="grade"][level="poor"] {{
    color: #F29D9D; background-color: {_rgba(c.DANGER, 0.14)};
    border: 1px solid {_rgba(c.DANGER, 0.40)};
}}

/* === Przyciski (właściwość variant) ==================================== */
QPushButton {{
    background-color: {c.SURFACE_RAISED}; color: #DCE0EC;
    border: 1px solid #2A3145; border-radius: 12px;
    padding: 0 18px; min-height: 40px; font-size: 14px; font-weight: 500;
}}
QPushButton:hover {{ background-color: {c.SURFACE_HOVER}; border-color: #38415B; color: #F1F3F9; }}
QPushButton:pressed {{ background-color: #151922; }}
QPushButton:focus {{ border-color: #8E96FF; }}
QPushButton:disabled {{
    background-color: #13161F; border-color: #1E2433; color: {c.TEXT_DISABLED};
}}

QPushButton[variant="primary"] {{
    background: {primary}; color: #FFFFFF; font-weight: 600;
    border: 1px solid {_rgba("#FFFFFF", 0.14)};
}}
QPushButton[variant="primary"]:hover {{
    background: {primary_hover}; border-color: {_rgba("#FFFFFF", 0.24)};
}}
QPushButton[variant="primary"]:pressed {{ background: {primary_pressed}; }}
QPushButton[variant="primary"]:focus {{ border: 1px solid #C9CDFF; }}
QPushButton[variant="primary"]:disabled {{
    background: #1A1F2C; color: {_rgba("#FFFFFF", 0.32)}; border-color: #242A3C;
}}

QPushButton[variant="ghost"] {{
    background: transparent; border-color: transparent; color: #A9B0C6; padding: 0 12px;
}}
QPushButton[variant="ghost"]:hover {{
    background-color: {_rgba("#FFFFFF", 0.05)}; color: #EEF0F7;
}}
QPushButton[variant="ghost"]:pressed {{ background-color: {_rgba("#FFFFFF", 0.03)}; }}
QPushButton[variant="ghost"]:focus {{ border-color: #8E96FF; }}
QPushButton[variant="ghost"]:disabled {{ background: transparent; color: {c.TEXT_DISABLED}; }}

QPushButton[variant="chip"] {{
    min-height: 36px; border-radius: 18px; padding: 0 16px;
    background-color: #141821; border-color: #262D40; color: {c.TEXT_SECONDARY};
    font-size: 13px; font-weight: 500;
}}
QPushButton[variant="chip"]:hover {{ border-color: #3A4460; color: {c.TEXT}; }}
QPushButton[variant="chip"]:checked {{
    background-color: {_rgba(c.ACCENT_VIOLET, 0.22)}; border-color: {_rgba(c.ACCENT_SOFT, 0.55)};
    color: #FFFFFF;
}}
QPushButton[variant="chip"]:checked:hover {{ background-color: {_rgba(c.ACCENT_VIOLET, 0.30)}; }}
QPushButton[variant="chip"]:focus {{ border-color: #8E96FF; }}

QFrame#Segmented {{
    background-color: {c.INPUT}; border: 1px solid {c.BORDER}; border-radius: 14px;
}}
QPushButton[variant="segment"] {{
    background: transparent; border: 1px solid transparent; border-radius: 10px;
    min-height: 42px; padding: 0 18px; color: {c.TEXT_SECONDARY}; font-weight: 600;
}}
QPushButton[variant="segment"]:hover {{
    background-color: {_rgba("#FFFFFF", 0.04)}; color: {c.TEXT};
}}
QPushButton[variant="segment"]:checked {{
    background: {segment_checked}; border-color: {_rgba("#FFFFFF", 0.12)}; color: #FFFFFF;
}}
QPushButton[variant="segment"]:focus {{ border-color: #8E96FF; }}
QPushButton[variant="segment"][size="small"] {{
    min-height: 32px; padding: 0 14px; font-size: 13px;
}}

QPushButton[size="large"] {{
    min-height: 50px; border-radius: 14px; padding: 0 26px; font-size: 15px;
}}

/* === Pola tekstowe ====================================================== */
QLineEdit {{
    background-color: {c.INPUT}; color: {c.TEXT};
    border: 1px solid #262D40; border-radius: 12px;
    padding: 0 12px; min-height: 40px; font-size: 14px;
    selection-background-color: {_rgba(c.ACCENT_VIOLET, 0.60)}; selection-color: #FFFFFF;
}}
QLineEdit:hover {{ border-color: #333C55; }}
QLineEdit:focus {{ border-color: #8189F5; background-color: #11151F; }}
QLineEdit:disabled {{ color: {c.TEXT_DISABLED}; background-color: #0D1017; }}
QLineEdit[size="large"] {{
    min-height: 52px; border-radius: 14px; padding: 0 14px; font-size: 15px;
}}
QLineEdit[invalid="true"] {{ border-color: #B95757; }}
QLineEdit[invalid="true"]:focus {{ border-color: {c.DANGER}; }}

QPlainTextEdit {{
    background-color: {c.INPUT}; color: #D8DDEA;
    border: 1px solid #262D40; border-radius: 12px; padding: 8px 6px;
    selection-background-color: {_rgba(c.ACCENT_VIOLET, 0.60)}; selection-color: #FFFFFF;
}}
QPlainTextEdit:hover {{ border-color: #333C55; }}
QPlainTextEdit:focus {{ border-color: #8189F5; }}

QSpinBox, QComboBox {{
    background-color: {c.INPUT}; color: {c.TEXT};
    border: 1px solid #262D40; border-radius: 10px;
    padding: 0 10px; min-height: 36px; font-size: 13px;
    selection-background-color: {_rgba(c.ACCENT_VIOLET, 0.60)}; selection-color: #FFFFFF;
}}
QSpinBox:hover, QComboBox:hover {{ border-color: #333C55; }}
QSpinBox:focus, QComboBox:focus {{ border-color: #8189F5; }}
QSpinBox:disabled, QComboBox:disabled {{
    color: {c.TEXT_DISABLED}; background-color: #0D1017; border-color: #1E2433;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border; width: 22px; border: none; background: transparent;
}}
QSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {_rgba("#FFFFFF", 0.06)};
}}
QSpinBox::up-arrow {{ image: url("{arrow_up}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QComboBox::down-arrow {{
    image: url("{arrow_down}"); width: 10px; height: 10px;
}}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox QAbstractItemView {{
    background-color: {c.SURFACE_RAISED}; color: {c.TEXT}; border: 1px solid {c.BORDER_STRONG};
    padding: 4px; outline: 0;
    selection-background-color: {_rgba(c.ACCENT_VIOLET, 0.35)}; selection-color: #FFFFFF;
}}

/* === Wyniki audytu ====================================================== */
QFrame#RuleItem {{ background: transparent; border: none; border-top: 1px solid {c.BORDER}; }}
QFrame#RuleItem[expanded="true"] {{
    background-color: {_rgba("#FFFFFF", 0.02)}; border-radius: 12px;
}}

/* === Przewijanie ======================================================== */
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px 2px 2px 0; }}
QScrollBar::handle:vertical {{
    background: {_rgba("#FFFFFF", 0.10)}; min-height: 36px; border-radius: 4px; margin: 0 2px;
}}
QScrollBar::handle:vertical:hover {{ background: {_rgba("#FFFFFF", 0.20)}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0 2px 2px 2px; }}
QScrollBar::handle:horizontal {{
    background: {_rgba("#FFFFFF", 0.10)}; min-width: 36px; border-radius: 4px; margin: 2px 0;
}}
QScrollBar::handle:horizontal:hover {{ background: {_rgba("#FFFFFF", 0.20)}; }}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0; height: 0; border: none; background: none;
}}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* === Tabela ============================================================= */
QTableView {{
    background: transparent; border: none; outline: 0;
    selection-background-color: transparent;
}}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: transparent; color: {c.TEXT_MUTED}; border: none;
    border-bottom: 1px solid {c.BORDER}; padding: 0 14px; min-height: 40px;
    font-size: 12px; font-weight: 600;
}}
QHeaderView::section:hover {{ color: {c.TEXT_SECONDARY}; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

/* === Menu i okna dialogowe ============================================= */
QMenu {{
    background-color: {c.SURFACE_RAISED}; border: 1px solid {c.BORDER_STRONG}; padding: 6px;
}}
QMenu::item {{ padding: 7px 22px 7px 14px; border-radius: 6px; color: {c.TEXT}; }}
QMenu::item:selected {{ background-color: {_rgba(c.ACCENT_VIOLET, 0.30)}; }}
QMenu::item:disabled {{ color: {c.TEXT_DISABLED}; }}
QMenu::separator {{ height: 1px; background: {c.BORDER}; margin: 5px 6px; }}
QMessageBox {{ background-color: {c.SURFACE}; }}
QMessageBox QLabel {{ color: {c.TEXT}; font-size: 14px; }}
"""
