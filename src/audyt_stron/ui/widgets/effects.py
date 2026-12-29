"""Poświaty rysowane przez kontenery oraz płynne animacje stanów.

Elementy interaktywne udostępniają metodę ``glow_spec()``. Najbliższy przodek z atrybutem
``paints_glows = True`` rysuje ich poświatę pod nimi w swoim ``paintEvent`` – bez
QGraphicsEffect, więc efekty są lekkie, ostre przy każdym DPI i nie kolidują ze sobą.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QMoveEvent, QPainter
from PySide6.QtWidgets import QWidget

from audyt_stron.ui.theme.painting import paint_glow


@dataclass(frozen=True)
class GlowSpec:
    """Opis poświaty elementu; ``rect`` jest w układzie współrzędnych elementu."""

    rect: QRectF
    radius: float
    color: QColor
    strength: float
    spread: float = 16.0
    outside_only: bool = True


def find_glow_host(widget: QWidget) -> QWidget | None:
    parent = widget.parentWidget()
    while parent is not None:
        if getattr(parent, "paints_glows", False):
            return parent
        parent = parent.parentWidget()
    return None


def _update_host(host: QWidget, rect: QRect, spread: float) -> None:
    margin = int(spread) + 2
    host.update(rect.adjusted(-margin, -margin, margin, margin))


def request_glow_update(widget: QWidget, spread: float = 24.0) -> None:
    """Odświeża obszar poświaty elementu w kontenerze, który ją rysuje."""
    host = find_glow_host(widget)
    if host is not None:
        _update_host(host, QRect(widget.mapTo(host, QPoint(0, 0)), widget.size()), spread)


def paint_child_glows(host: QWidget, painter: QPainter) -> None:
    """Rysuje poświaty potomków, dla których ``host`` jest najbliższym kontenerem poświat."""
    for child in host.findChildren(QWidget):
        glow_spec = getattr(child, "glow_spec", None)
        if glow_spec is None or not child.isVisibleTo(host) or find_glow_host(child) is not host:
            continue
        spec = glow_spec()
        if spec is None or spec.strength <= 0.0:
            continue
        offset = QPointF(child.mapTo(host, QPoint(0, 0)))
        paint_glow(
            painter,
            spec.rect.translated(offset),
            spec.radius,
            spec.color,
            spec.strength,
            spread=spec.spread,
            outside_only=spec.outside_only,
        )


class _GlowGeometryTracker(QObject):
    def __init__(self, widget: QWidget, spread: float) -> None:
        super().__init__(widget)
        self._spread = spread
        widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not isinstance(watched, QWidget):
            return False
        kind = event.type()
        if kind in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Resize):
            request_glow_update(watched, self._spread)
        elif kind == QEvent.Type.Move and isinstance(event, QMoveEvent):
            host, parent = find_glow_host(watched), watched.parentWidget()
            if host is not None and parent is not None:
                old_rect = QRect(parent.mapTo(host, event.oldPos()), watched.size())
                _update_host(host, old_rect, self._spread)
            request_glow_update(watched, self._spread)
        return False


def track_glow_geometry(widget: QWidget, spread: float = 24.0) -> None:
    """Odświeża poświatę, gdy element zmienia widoczność, położenie lub rozmiar."""
    _GlowGeometryTracker(widget, spread)


class SmoothValue(QObject):
    """Wartość 0–1 animowana płynnie przy zmianie celu (np. stopień podświetlenia)."""

    changed = Signal(float)

    def __init__(self, parent: QObject, duration: int = 150, initial: float = 0.0) -> None:
        super().__init__(parent)
        self._value = initial
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(duration)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_value_changed)

    @property
    def value(self) -> float:
        return self._value

    def animate_to(self, target: float) -> None:
        running = self._animation.state() == QAbstractAnimation.State.Running
        if running and self._animation.endValue() == target:
            return
        if not running and abs(self._value - target) < 1e-4:
            return
        self._animation.stop()
        self._animation.setStartValue(self._value)
        self._animation.setEndValue(float(target))
        self._animation.start()

    def set_immediately(self, value: float) -> None:
        self._animation.stop()
        self._value = value
        self.changed.emit(value)

    def _on_value_changed(self, value: float) -> None:
        self._value = value
        self.changed.emit(value)
