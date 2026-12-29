"""Wskaźniki wyniku audytu: pierścień 0–100, paski obszarów i znacznik wyniku."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from audyt_stron.core.scoring import score_level
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import qcolor, rounded_path, score_color
from audyt_stron.ui.theme.tokens import Colors, FontSize

_CENTER = Qt.AlignmentFlag.AlignCenter


def paint_score_pill(painter: QPainter, rect: QRectF, score: int, font: QFont) -> None:
    """Zaokrąglony znacznik wyniku w kolorze poziomu (zielony, błękitny, bursztynowy, czerwony)."""
    color = score_color(score)
    path = rounded_path(rect, rect.height() / 2)
    painter.save()
    painter.fillPath(path, qcolor(color, 0.14))
    painter.setPen(QPen(qcolor(color, 0.42), 1.0))
    painter.drawPath(path)
    painter.setFont(font)
    painter.setPen(color.lighter(118))
    painter.drawText(rect, _CENTER, str(score))
    painter.restore()


class ScoreRing(QWidget):
    """Pierścień wyniku 0–100 z gradientem akcentu i liczbą w środku."""

    THICKNESS = 10.0

    def __init__(self, size: int = 136, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._score: int | None = None
        self._value_font = make_font(34, QFont.Weight.DemiBold, role="display")
        self._caption_font = make_font(FontSize.CAPTION, QFont.Weight.Medium)

    def set_score(self, score: int | None, level_label: str | None = None) -> None:
        self._score = score
        if score is not None:
            label = level_label or score_level(score).label
            self.setToolTip(f"Wynik ogólny: {score}/100 ({label})")
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self.THICKNESS / 2 + 5.0
        ring = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        track = QPen(qcolor("#FFFFFF", 0.07), self.THICKNESS)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track)
        painter.drawArc(ring, 0, 360 * 16)

        if self._score:
            span = -round(360 * 16 * max(0, min(100, self._score)) / 100)
            glow = QPen(qcolor(Colors.ACCENT_VIOLET, 0.16), self.THICKNESS + 8.0)
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(glow)
            painter.drawArc(ring, 90 * 16, span)
            gradient = QConicalGradient(ring.center(), 90.0)
            gradient.setColorAt(0.0, QColor(Colors.GOOD))
            gradient.setColorAt(0.5, QColor(Colors.ACCENT_BLUE))
            gradient.setColorAt(1.0, QColor(Colors.ACCENT_VIOLET))
            progress = QPen(gradient, self.THICKNESS)
            progress.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(progress)
            painter.drawArc(ring, 90 * 16, span)

        center_y = self.height() / 2
        painter.setPen(QColor(Colors.TEXT))
        painter.setFont(self._value_font)
        value = "–" if self._score is None else str(self._score)
        painter.drawText(QRectF(0.0, center_y - 28.0, self.width(), 40.0), _CENTER, value)
        painter.setPen(QColor(Colors.TEXT_MUTED))
        painter.setFont(self._caption_font)
        painter.drawText(QRectF(0.0, center_y + 12.0, self.width(), 18.0), _CENTER, "na 100")


class MetricBar(QWidget):
    """Wiersz wyniku jednego obszaru: nazwa, wartość i pasek w kolorze poziomu."""

    HEIGHT = 36

    def __init__(self, label: str, score: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = label
        self._score = score
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{label}: {score}/100 ({score_level(score).label})")
        self._label_font = make_font(FontSize.SMALL, QFont.Weight.Medium)
        self._value_font = make_font(FontSize.SMALL, QFont.Weight.DemiBold)

    def sizeHint(self) -> QSize:
        return QSize(220, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self.width())
        text_rect = QRectF(0.0, 0.0, width, 20.0)
        painter.setFont(self._label_font)
        painter.setPen(QColor(Colors.TEXT_SECONDARY))
        painter.drawText(
            text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label
        )
        painter.setFont(self._value_font)
        painter.setPen(QColor(Colors.TEXT))
        painter.drawText(
            text_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(self._score)
        )

        track = QRectF(0.0, 26.0, width, 6.0)
        painter.fillPath(rounded_path(track, 3.0), qcolor("#FFFFFF", 0.06))
        filled = QRectF(track.left(), track.top(), width * max(0, min(100, self._score)) / 100, 6.0)
        color = score_color(self._score)
        fill = QLinearGradient(filled.topLeft(), filled.topRight())
        fill.setColorAt(0.0, qcolor(color, 0.65))
        fill.setColorAt(1.0, color)
        painter.fillPath(rounded_path(filled, 3.0), fill)
