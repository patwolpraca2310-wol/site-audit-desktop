"""Baza klikalnych elementów rysowanych ręcznie (nawigacja, karty akcji, wiersze list)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QEnterEvent, QFocusEvent, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from audyt_stron.ui.theme.painting import qcolor
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.effects import SmoothValue, request_glow_update


class InteractiveSurface(QAbstractButton):
    """Klikalna powierzchnia: płynne podświetlenie, Enter/Spacja, widoczny fokus z klawiatury.

    Podklasy implementują ``paintEvent`` i korzystają z ``hover`` (0–1) oraz
    ``paint_focus_ring``. Kliknięcie myszą nie przenosi fokusu, więc ramka fokusu pojawia się
    tylko przy nawigacji klawiszem Tab.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._hover = SmoothValue(self, duration=140)
        self._hover.changed.connect(self._on_hover_changed)

    @property
    def hover(self) -> float:
        return self._hover.value

    def _on_hover_changed(self, _value: float) -> None:
        self.update()
        if hasattr(self, "glow_spec"):
            request_glow_update(self)

    def enterEvent(self, event: QEnterEvent) -> None:
        if self.isEnabled():
            self._hover.animate_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover.animate_to(0.0)
        super().leaveEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.isEnabled():
            self.animateClick()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange:
            enabled = self.isEnabled()
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor
            )
            if not enabled:
                self._hover.set_immediately(0.0)
        super().changeEvent(event)

    def paint_focus_ring(self, painter: QPainter, rect: QRectF, radius: float) -> None:
        if not self.hasFocus():
            return
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(qcolor(Colors.ACCENT_SOFT, 0.9), 1.5))
        painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), radius - 1, radius - 1)
        painter.restore()
