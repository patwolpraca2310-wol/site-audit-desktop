"""Płynne przejście między widokami: obraz poprzedniego widoku wygasa nad nowym."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import QWidget


class FadeOverlay(QWidget):
    """Nakładka na obszar widoków; nie przechwytuje myszy, więc nowy widok działa od razu."""

    DURATION_MS = 170

    def __init__(self, target: QWidget) -> None:
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._snapshot = QPixmap()
        self._opacity = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(self.DURATION_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setStartValue(1.0)
        self._animation.setEndValue(0.0)
        self._animation.valueChanged.connect(self._on_value)
        self._animation.finished.connect(self._on_finished)

    def start(self, snapshot: QPixmap) -> None:
        target = self.parentWidget()
        if target is None or snapshot.isNull():
            return
        self._animation.stop()
        self._snapshot = snapshot
        self._opacity = 1.0
        self.setGeometry(target.rect())
        self.raise_()
        self.show()
        self._animation.start()

    def _on_value(self, value: float) -> None:
        self._opacity = value
        self.update()

    def _on_finished(self) -> None:
        self.hide()
        self._snapshot = QPixmap()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._snapshot.isNull():
            return
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._snapshot)
