"""Ciemna paleta Qt – kolory standardowych elementów (okna dialogowe, menu, podpowiedzi)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

from audyt_stron.ui.theme.tokens import Colors

_ROLES = {
    QPalette.ColorRole.Window: Colors.BACKGROUND,
    QPalette.ColorRole.WindowText: Colors.TEXT,
    QPalette.ColorRole.Base: Colors.INPUT,
    QPalette.ColorRole.AlternateBase: Colors.SURFACE,
    QPalette.ColorRole.ToolTipBase: Colors.SURFACE_RAISED,
    QPalette.ColorRole.ToolTipText: Colors.TEXT,
    QPalette.ColorRole.PlaceholderText: Colors.TEXT_MUTED,
    QPalette.ColorRole.Text: Colors.TEXT,
    QPalette.ColorRole.Button: Colors.SURFACE_RAISED,
    QPalette.ColorRole.ButtonText: Colors.TEXT,
    QPalette.ColorRole.BrightText: "#FFFFFF",
    QPalette.ColorRole.Highlight: Colors.ACCENT_VIOLET,
    QPalette.ColorRole.HighlightedText: "#FFFFFF",
    QPalette.ColorRole.Link: Colors.ACCENT_SOFT,
    QPalette.ColorRole.LinkVisited: Colors.ACCENT_SOFT,
    QPalette.ColorRole.Light: Colors.BORDER_STRONG,
    QPalette.ColorRole.Midlight: Colors.BORDER,
    QPalette.ColorRole.Mid: Colors.SURFACE_RAISED,
    QPalette.ColorRole.Dark: Colors.SURFACE_LOW,
    QPalette.ColorRole.Shadow: "#000000",
}

_DISABLED_ROLES = (
    QPalette.ColorRole.WindowText,
    QPalette.ColorRole.Text,
    QPalette.ColorRole.ButtonText,
)


def build_palette() -> QPalette:
    palette = QPalette()
    for role, color in _ROLES.items():
        palette.setColor(role, QColor(color))
    for role in _DISABLED_ROLES:
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(Colors.TEXT_DISABLED))
    palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(Colors.BORDER_STRONG)
    )
    return palette
