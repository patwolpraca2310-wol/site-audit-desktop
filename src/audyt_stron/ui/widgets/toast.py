"""Powiadomienia wyświetlane w prawym dolnym rogu okna i znikające po kilku sekundach."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from audyt_stron.ui.icons import SvgIconPainter
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import paint_soft_shadow, qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, FontSize

_LEVELS = {
    "info": (Colors.ACCENT_SOFT, "info"),
    "success": (Colors.SUCCESS, "check-circle"),
    "warning": (Colors.WARNING, "alert-triangle"),
    "error": (Colors.DANGER, "alert-triangle"),
}


class Toast(QWidget):
    """Pojedyncze powiadomienie; kliknięcie zamyka je od razu."""

    closed = Signal()

    WIDTH = 380
    SHADOW = 14
    DURATION_MS = 4500

    def __init__(self, message: str, level: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._message = message
        color, icon = _LEVELS.get(level, _LEVELS["info"])
        self._color = QColor(color)
        self._icon = SvgIconPainter(icon, self)
        self._font = make_font(FontSize.SMALL, QFont.Weight.Medium)
        self._opacity = 0.0
        self._closing = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Kliknij, aby zamknąć")

        text_width = self.WIDTH - 16 - 20 - 12 - 18
        text_height = (
            QFontMetrics(self._font)
            .boundingRect(QRect(0, 0, text_width, 1000), Qt.TextFlag.TextWordWrap, message)
            .height()
        )
        card_height = max(54, text_height + 30)
        self.resize(self.WIDTH + 2 * self.SHADOW, card_height + 2 * self.SHADOW)

        self._fade = QVariantAnimation(self)
        self._fade.setDuration(180)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._on_fade_finished)
        QTimer.singleShot(self.DURATION_MS, self.dismiss)

    def show_animated(self) -> None:
        self.show()
        self.raise_()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._fade.stop()
        self._fade.setStartValue(self._opacity)
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _on_fade(self, value: float) -> None:
        self._opacity = value
        self.update()

    def _on_fade_finished(self) -> None:
        if self._closing:
            self.hide()
            self.closed.emit()
            self.deleteLater()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.dismiss()
        event.accept()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._opacity)
        card = QRectF(self.rect()).adjusted(
            self.SHADOW, self.SHADOW - 4, -self.SHADOW, -self.SHADOW - 4
        )
        paint_soft_shadow(painter, card, 14.0, QColor(0, 0, 0), 0.5, spread=12.0, offset_y=5.0)
        path = rounded_path(card, 14.0)
        painter.fillPath(path, QColor(Colors.SURFACE_RAISED))
        painter.setPen(QPen(qcolor("#FFFFFF", 0.09), 1.0))
        painter.drawPath(path)
        stripe = QRectF(card.left() + 1.5, card.top() + 12, 3.0, card.height() - 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawRoundedRect(stripe, 1.5, 1.5)
        self._icon.paint(painter, QRectF(card.left() + 16, card.top() + 16, 20, 20), self._color)
        painter.setFont(self._font)
        painter.setPen(QColor(Colors.TEXT))
        text_rect = card.adjusted(16 + 20 + 12, 15, -18, -15)
        flags = (
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        )
        painter.drawText(text_rect, flags, self._message)


class ToastHost(QObject):
    """Układa powiadomienia jedno nad drugim w prawym dolnym rogu wskazanego obszaru."""

    MARGIN = 14
    LIMIT = 3

    def __init__(self, area: QWidget) -> None:
        super().__init__(area)
        self._area = area
        self._toasts: list[Toast] = []
        area.installEventFilter(self)

    def show_message(self, message: str, level: str = "info") -> None:
        toast = Toast(message, level, self._area)
        toast.closed.connect(lambda: self._remove(toast))
        self._toasts.append(toast)
        while len(self._toasts) > self.LIMIT:
            self._toasts.pop(0).dismiss()
        self._reposition()
        toast.show_animated()

    def _remove(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        self._reposition()

    def _reposition(self) -> None:
        # Wersja 2.8.0: powiadomienie wygaszane w trakcie zamykania okna – obszar mógł już zostać
        # usunięty.
        self._toasts = [toast for toast in self._toasts if isValid(toast)]
        if not isValid(self._area):
            return
        bottom = self._area.height() - self.MARGIN
        for toast in reversed(self._toasts):
            bottom -= toast.height() - Toast.SHADOW
            toast.move(self._area.width() - toast.width() - self.MARGIN + Toast.SHADOW, bottom)
            toast.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._area and event.type() == QEvent.Type.Resize:
            self._reposition()
        return False
