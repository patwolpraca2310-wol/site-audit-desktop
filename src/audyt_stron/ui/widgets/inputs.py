"""Pola tekstowe z łagodną poświatą przy fokusie."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF
from PySide6.QtGui import QColor, QFontMetricsF
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget
from shiboken6 import isValid

from audyt_stron.ui.theme import repolish
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.effects import (
    GlowSpec,
    SmoothValue,
    request_glow_update,
    track_glow_geometry,
)


class FocusGlow(QObject):
    """Animuje poświatę pola przy fokusie (czerwoną, gdy pole ma właściwość ``invalid``)."""

    def __init__(self, widget: QWidget, radius: float) -> None:
        super().__init__(widget)
        self._widget = widget
        self._radius = radius
        self._value = SmoothValue(self, duration=180)
        self._value.changed.connect(self._on_changed)
        widget.installEventFilter(self)
        track_glow_geometry(widget)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            self._value.animate_to(1.0)
        elif event.type() == QEvent.Type.FocusOut:
            self._value.animate_to(0.0)
        return False

    def spec(self) -> GlowSpec | None:
        if self._value.value <= 0.0:
            return None
        invalid = bool(self._widget.property("invalid"))
        return GlowSpec(
            QRectF(self._widget.rect()),
            self._radius,
            QColor(Colors.DANGER if invalid else Colors.ACCENT_VIOLET),
            0.75 * self._value.value,
            spread=14.0,
            outside_only=False,
        )

    def _on_changed(self, _value: float) -> None:
        # Wersja 2.8.0: niszczone pole z fokusem dostaje jeszcze FocusOut (zamknięcie okna) –
        # animacja nie może wtedy odwołać się do usuniętego obiektu Qt.
        if isValid(self._widget):
            request_glow_update(self._widget)


class GlowLineEdit(QLineEdit):
    """Pole jednowierszowe; ``set_invalid`` oznacza błędną wartość czerwoną ramką."""

    def __init__(self, *, large: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if large:
            self.setProperty("size", "large")
        self._focus_glow = FocusGlow(self, 14.0 if large else 12.0)

    def glow_spec(self) -> GlowSpec | None:
        return self._focus_glow.spec()

    def set_invalid(self, invalid: bool) -> None:
        if bool(self.property("invalid")) != invalid:
            self.setProperty("invalid", invalid)
            repolish(self)
            request_glow_update(self)


class CodeEditor(QPlainTextEdit):
    """Edytor kodu HTML: font o stałej szerokości, bez zawijania wierszy, poświata przy fokusie."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFont(make_font(13, role="mono"))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(QFontMetricsF(self.font()).horizontalAdvance(" ") * 4)
        self._focus_glow = FocusGlow(self, 12.0)

    def glow_spec(self) -> GlowSpec | None:
        return self._focus_glow.spec()
