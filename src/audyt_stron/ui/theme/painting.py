"""Pomocnicze funkcje rysowania: kolory, zaokrąglone kształty, gradienty, cienie i poświaty.

Cienie i poświaty są rysowane warstwami półprzezroczystych zaokrąglonych prostokątów zamiast
QGraphicsEffect: są tanie w odświeżaniu, ostre przy każdym skalowaniu ekranu i nie kolidują
ze sobą (zagnieżdżone QGraphicsEffect powodują błędy rysowania).
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath

from audyt_stron.core.scoring import ScoreLevel, score_level
from audyt_stron.ui.theme.tokens import Colors

_LEVEL_COLORS = {
    ScoreLevel.EXCELLENT: Colors.SUCCESS,
    ScoreLevel.GOOD: Colors.GOOD,
    ScoreLevel.FAIR: Colors.WARNING,
    ScoreLevel.POOR: Colors.DANGER,
}


def qcolor(value: str | QColor, alpha: float = 1.0) -> QColor:
    """Kolor z dodatkową przezroczystością (``alpha`` mnoży kanał alfa)."""
    color = QColor(value)
    color.setAlphaF(color.alphaF() * alpha)
    return color


def blend(start: QColor, end: QColor, amount: float) -> QColor:
    """Kolor pośredni między ``start`` i ``end`` (0 = start, 1 = end), łącznie z alfą."""
    t = max(0.0, min(1.0, amount))
    return QColor.fromRgbF(
        start.redF() + (end.redF() - start.redF()) * t,
        start.greenF() + (end.greenF() - start.greenF()) * t,
        start.blueF() + (end.blueF() - start.blueF()) * t,
        start.alphaF() + (end.alphaF() - start.alphaF()) * t,
    )


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def accent_gradient(start: QPointF, end: QPointF, alpha: float = 1.0) -> QLinearGradient:
    """Gradient akcentu: fiolet → chłodny błękit."""
    gradient = QLinearGradient(start, end)
    gradient.setColorAt(0.0, qcolor(Colors.ACCENT_VIOLET, alpha))
    gradient.setColorAt(1.0, qcolor(Colors.ACCENT_BLUE, alpha))
    return gradient


def score_color(score: int) -> QColor:
    return QColor(_LEVEL_COLORS[score_level(score)])


def paint_soft_shadow(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    color: QColor,
    opacity: float,
    *,
    spread: float = 18.0,
    offset_y: float = 6.0,
    layers: int = 9,
    outside_only: bool = False,
) -> None:
    """Miękki cień/poświata wokół ``rect``; ``opacity`` to krycie tuż przy krawędzi."""
    if opacity <= 0.0:
        return
    per_layer = 1.0 - (1.0 - min(opacity, 0.95)) ** (1.0 / layers)
    layer_color = QColor(color)
    layer_color.setAlphaF(per_layer)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(layer_color)
    if outside_only:
        area = QPainterPath()
        margin = spread + abs(offset_y) + 2.0
        area.addRect(rect.adjusted(-margin, -margin, margin, margin))
        painter.setClipPath(area.subtracted(rounded_path(rect, radius)))
    base = rect.translated(0.0, offset_y)
    for index in range(1, layers + 1):
        grow = spread * index / layers
        painter.drawPath(rounded_path(base.adjusted(-grow, -grow, grow, grow), radius + grow))
    painter.restore()


def paint_glow(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    color: QColor,
    strength: float,
    *,
    spread: float = 16.0,
    outside_only: bool = True,
) -> None:
    """Delikatna poświata wokół aktywnego elementu (``strength`` 0–1)."""
    paint_soft_shadow(
        painter,
        rect,
        radius,
        color,
        0.5 * max(0.0, min(1.0, strength)),
        spread=spread,
        offset_y=0.0,
        layers=8,
        outside_only=outside_only,
    )
