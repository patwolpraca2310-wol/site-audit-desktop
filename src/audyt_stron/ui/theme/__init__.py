"""Motyw graficzny aplikacji: ciemny styl, paleta, kroje pisma i arkusz stylów."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from audyt_stron.ui.theme.fonts import font_families, make_font
from audyt_stron.ui.theme.palette import build_palette
from audyt_stron.ui.theme.stylesheet import build_stylesheet
from audyt_stron.ui.theme.tokens import FontSize


def apply_theme(app: QApplication) -> None:
    """Ciemny motyw niezależny od ustawień systemu: styl Fusion, paleta, font i QSS."""
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setFont(make_font(FontSize.BODY))
    app.setPalette(build_palette())
    app.setStyleSheet(build_stylesheet(font_families()))


def repolish(widget: QWidget) -> None:
    """Ponownie stosuje arkusz stylów po zmianie właściwości dynamicznej (np. ``invalid``)."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
