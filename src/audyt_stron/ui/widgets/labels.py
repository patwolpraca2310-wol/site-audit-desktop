"""Etykiety: tworzenie z rolą stylu, odstępy liter i skracanie zbyt długiego tekstu."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QFont, QResizeEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from audyt_stron.ui.theme.fonts import make_font


def make_label(
    text: str = "",
    role: str | None = None,
    *,
    wrap: bool = False,
    tone: str | None = None,
    selectable: bool = False,
    parent: QWidget | None = None,
) -> QLabel:
    """Etykieta z rolą stylu (``role``) i opcjonalnym zabarwieniem (``tone``) z arkusza QSS."""
    label = QLabel(text, parent)
    if role:
        label.setProperty("role", role)
    if tone:
        label.setProperty("tone", tone)
    label.setWordWrap(wrap)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def set_spaced_font(
    label: QLabel, pixel_size: int, spacing: float, weight: QFont.Weight = QFont.Weight.DemiBold
) -> None:
    """Font z rozstrzeloną literą (np. dla nadtytułów pisanych wersalikami)."""
    font = make_font(pixel_size, weight)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    label.setFont(font)


class ElidedLabel(QLabel):
    """Jednowierszowa etykieta skracająca zbyt długi tekst wielokropkiem.

    Nie wymusza szerokości układu (np. przy bardzo długim adresie URL), a pełny tekst pokazuje
    w podpowiedzi, gdy został skrócony.
    """

    def __init__(
        self,
        text: str = "",
        role: str | None = None,
        *,
        elide: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._full_text = text
        self._elide = elide
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._refresh()

    def full_text(self) -> str:
        return self._full_text

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self._refresh()

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self._full_text) + 4
        return QSize(width, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(24, super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._refresh()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refresh()

    def _refresh(self) -> None:
        elided = self.fontMetrics().elidedText(self._full_text, self._elide, max(0, self.width()))
        super().setText(elided)
        self.setToolTip(self._full_text if elided != self._full_text else "")
