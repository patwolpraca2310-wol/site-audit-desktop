"""Powierzchnie: karty z gradientem, płótno z cieniami, nagłówki sekcji i plakietki ikon."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from audyt_stron.ui.icons import SvgIconPainter
from audyt_stron.ui.theme.painting import paint_soft_shadow, qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, Radius, Spacing
from audyt_stron.ui.widgets.effects import paint_child_glows
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label


class Card(QFrame):
    """Karta: zaokrąglona grafitowa powierzchnia z gradientem i jaśniejszą górną krawędzią.

    Cień karty rysuje ``ShadowCanvas`` (przodek), a poświaty elementów wewnątrz – sama karta.
    Zawartość dodaje się do ``card.body``.
    """

    paints_glows = True
    casts_shadow = True
    radius: float = Radius.CARD
    shadow_color = QColor(0, 0, 0)
    shadow_opacity = 0.42

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        padding: int = Spacing.CARD,
        spacing: int = Spacing.STACK,
    ) -> None:
        super().__init__(parent)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_surface(painter, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        paint_child_glows(self, painter)

    def paint_surface(self, painter: QPainter, rect: QRectF) -> None:
        path = rounded_path(rect, self.radius)
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, QColor(Colors.SURFACE))
        fill.setColorAt(1.0, QColor(Colors.SURFACE_LOW))
        painter.fillPath(path, fill)
        edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        edge.setColorAt(0.0, qcolor("#FFFFFF", 0.09))
        edge.setColorAt(1.0, qcolor("#FFFFFF", 0.035))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(edge), 1.0))
        painter.drawPath(path)


class HeroCard(Card):
    """Wyróżniona karta: gradient granat → fiolet → chłodny błękit z miękkimi rozbłyskami."""

    radius = Radius.HERO
    shadow_color = QColor(38, 28, 104)
    shadow_opacity = 0.55

    def paint_surface(self, painter: QPainter, rect: QRectF) -> None:
        path = rounded_path(rect, self.radius)
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, QColor("#161B34"))
        base.setColorAt(0.55, QColor("#1B1736"))
        base.setColorAt(1.0, QColor("#10202F"))
        painter.fillPath(path, base)

        painter.save()
        painter.setClipPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        top_right = QPointF(rect.right() - rect.width() * 0.16, rect.top())
        bottom_left = QPointF(rect.left() + rect.width() * 0.08, rect.bottom())
        for center, reach, color, alpha in (
            (top_right, 0.62, Colors.ACCENT_VIOLET, 0.30),
            (bottom_left, 0.50, Colors.ACCENT_BLUE, 0.16),
        ):
            glow = QRadialGradient(center, max(rect.width(), rect.height()) * reach)
            glow.setColorAt(0.0, qcolor(color, alpha))
            glow.setColorAt(1.0, qcolor(color, 0.0))
            painter.fillRect(rect, glow)
        painter.restore()

        edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
        edge.setColorAt(0.0, qcolor(Colors.ACCENT_SOFT, 0.34))
        edge.setColorAt(1.0, qcolor(Colors.ACCENT_BLUE, 0.12))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(edge), 1.0))
        painter.drawPath(path)


class ShadowCanvas(QWidget):
    """Tło treści widoku: rysuje miękkie cienie kart i poświaty elementów leżących na nim."""

    paints_glows = True

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        visible = QRectF(event.rect()).adjusted(-40.0, -40.0, 40.0, 40.0)
        for card in self.findChildren(Card):
            if not card.casts_shadow or not card.isVisibleTo(self):
                continue
            rect = QRectF(QPointF(card.mapTo(self, QPoint(0, 0))), QSizeF(card.size()))
            if rect.intersects(visible):
                paint_soft_shadow(
                    painter, rect, card.radius, card.shadow_color, card.shadow_opacity
                )
        paint_child_glows(self, painter)


class SectionHeader(QWidget):
    """Tytuł karty z opcjonalnym podtytułem i akcją po prawej stronie."""

    def __init__(
        self,
        title: str,
        subtitle: str | None = None,
        *,
        action: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title_label = make_label(title, "card-title")
        texts.addWidget(self.title_label)
        self.subtitle_label: ElidedLabel | None = None
        if subtitle is not None:
            self.subtitle_label = ElidedLabel(subtitle, "card-subtitle")
            texts.addWidget(self.subtitle_label)
        layout.addLayout(texts, 1)
        if action is not None:
            layout.addWidget(action, 0, Qt.AlignmentFlag.AlignTop)


_BADGE_TONES = {
    "accent": (Colors.ACCENT_VIOLET, Colors.ACCENT_BLUE, "#C3C9FF"),
    "info": (Colors.ACCENT_BLUE, Colors.GOOD, "#A9D8F2"),
    "success": (Colors.SUCCESS, "#2F9C8A", "#8FE0C0"),
    "warning": (Colors.WARNING, "#C9803A", "#F5CE8E"),
    "danger": (Colors.DANGER, "#B8505A", "#F4A9A9"),
    "neutral": ("#8E95B0", Colors.BORDER_STRONG, "#C2C7D8"),
}


class IconBadge(QWidget):
    """Ikona na zaokrąglonym, podbarwionym tle (tony: accent, info, success, warning, danger,
    neutral)."""

    def __init__(
        self,
        icon: str,
        *,
        tone: str = "accent",
        size: int = 40,
        icon_size: int = 20,
        round_shape: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._icon = SvgIconPainter(icon, self)
        self._tone = tone
        self._icon_size = icon_size
        self._round = round_shape

    def paintEvent(self, event: QPaintEvent) -> None:
        start, end, ink = _BADGE_TONES[self._tone]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.width() / 2 if self._round else min(12.0, rect.width() * 0.3)
        path = rounded_path(rect, radius)
        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0.0, qcolor(start, 0.30))
        fill.setColorAt(1.0, qcolor(end, 0.12))
        painter.fillPath(path, fill)
        painter.setPen(QPen(qcolor(ink, 0.24), 1.0))
        painter.drawPath(path)
        size = float(self._icon_size)
        icon_rect = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        self._icon.paint(painter, icon_rect, QColor(ink))


class AppLogo(QWidget):
    """Ikona programu rysowana w rozdzielczości ekranu (ostra przy każdym skalowaniu)."""

    def __init__(self, size: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        QApplication.windowIcon().paint(painter, self.rect())
