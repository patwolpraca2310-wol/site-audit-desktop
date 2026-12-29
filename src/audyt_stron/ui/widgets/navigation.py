"""Stały panel nawigacji po lewej stronie okna."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron import __version__
from audyt_stron.config import APP_NAME
from audyt_stron.ui.icons import SvgIconPainter
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import accent_gradient, blend, qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, FontSize, Sizes
from audyt_stron.ui.widgets.effects import (
    GlowSpec,
    paint_child_glows,
    request_glow_update,
    track_glow_geometry,
)
from audyt_stron.ui.widgets.interactive import InteractiveSurface
from audyt_stron.ui.widgets.labels import make_label, set_spaced_font
from audyt_stron.ui.widgets.surfaces import AppLogo


class NavButton(InteractiveSurface):
    """Pozycja nawigacji: ikona i nazwa sekcji; aktywna pozycja ma gradient i poświatę."""

    RADIUS = 11.0

    def __init__(self, key: str, text: str, icon: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setText(text)
        self.setCheckable(True)
        self.setFixedHeight(Sizes.NAV_ITEM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._icon = SvgIconPainter(icon, self)
        self._font = make_font(FontSize.BODY, QFont.Weight.Medium)
        self._font_active = make_font(FontSize.BODY, QFont.Weight.DemiBold)
        self.toggled.connect(self._on_toggled)
        track_glow_geometry(self)

    def sizeHint(self) -> QSize:
        return QSize(200, Sizes.NAV_ITEM_HEIGHT)

    def glow_spec(self) -> GlowSpec | None:
        if not self.isChecked():
            return None
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        return GlowSpec(rect, self.RADIUS, QColor(Colors.ACCENT_VIOLET), 0.6, spread=14.0)

    def _on_toggled(self, _checked: bool) -> None:
        self.update()
        request_glow_update(self)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(rect, self.RADIUS)
        checked, hover = self.isChecked(), self.hover

        if checked:
            fill = QLinearGradient(rect.topLeft(), rect.topRight())
            fill.setColorAt(0.0, qcolor(Colors.ACCENT_VIOLET, 0.34))
            fill.setColorAt(1.0, qcolor(Colors.ACCENT_BLUE, 0.10))
            painter.fillPath(path, fill)
            edge = QLinearGradient(rect.topLeft(), rect.topRight())
            edge.setColorAt(0.0, qcolor(Colors.ACCENT_SOFT, 0.42))
            edge.setColorAt(1.0, qcolor(Colors.ACCENT_BLUE, 0.12))
            painter.setPen(QPen(QBrush(edge), 1.0))
            painter.drawPath(path)
            bar = QRectF(rect.left() + 2.0, rect.center().y() - 9.0, 3.0, 18.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent_gradient(bar.topLeft(), bar.bottomLeft()))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        elif hover > 0.0:
            painter.fillPath(path, qcolor("#FFFFFF", 0.05 * hover))
        if self.isDown():
            painter.fillPath(path, qcolor("#000000", 0.12))

        if not self.isEnabled():
            text_color = icon_color = QColor(Colors.TEXT_DISABLED)
        elif checked:
            text_color, icon_color = QColor("#F4F5FF"), QColor("#C3C9FF")
        else:
            text_color = blend(QColor(Colors.TEXT_SECONDARY), QColor(Colors.TEXT), hover)
            icon_color = blend(QColor(Colors.TEXT_MUTED), QColor(Colors.TEXT), hover)

        icon_size = 20.0
        icon_rect = QRectF(16.0, (rect.height() - icon_size) / 2 + 0.5, icon_size, icon_size)
        self._icon.paint(painter, icon_rect, icon_color)
        painter.setFont(self._font_active if checked else self._font)
        painter.setPen(text_color)
        text_rect = QRectF(48.0, 0.0, rect.width() - 60.0, rect.height())
        metrics = painter.fontMetrics()
        text = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(
            text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text
        )
        self.paint_focus_ring(painter, rect, self.RADIUS)


class _Brand(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(AppLogo(36))
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(make_label(APP_NAME, "brand-title"))
        texts.addWidget(make_label("Audyt stron internetowych", "brand-caption"))
        layout.addLayout(texts, 1)


class Sidebar(QFrame):
    """Stały pionowy panel: logo, sekcje aplikacji, sekcje przypięte na dole i wersja programu."""

    navigation_requested = Signal(str)
    paints_glows = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(Sizes.SIDEBAR_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 22, 14, 18)
        layout.setSpacing(0)
        layout.addWidget(_Brand())
        layout.addSpacing(30)
        caption = make_label("MENU", "nav-caption")
        set_spaced_font(caption, 11, 1.4)
        caption.setContentsMargins(12, 0, 0, 0)
        layout.addWidget(caption)
        layout.addSpacing(10)
        self._main_items = QVBoxLayout()
        self._main_items.setSpacing(4)
        layout.addLayout(self._main_items)
        layout.addStretch(1)
        self._bottom_items = QVBoxLayout()
        self._bottom_items.setSpacing(4)
        layout.addLayout(self._bottom_items)
        layout.addSpacing(14)
        version = make_label(f"Wersja {__version__}", "caption")
        version.setContentsMargins(12, 0, 0, 0)
        layout.addWidget(version)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, NavButton] = {}

    def add_item(
        self, key: str, text: str, icon: str, tooltip: str, *, pinned_bottom: bool = False
    ) -> NavButton:
        button = NavButton(key, text, icon)
        button.setToolTip(tooltip)
        button.clicked.connect(lambda _checked=False, key=key: self.navigation_requested.emit(key))
        self._group.addButton(button)
        (self._bottom_items if pinned_bottom else self._main_items).addWidget(button)
        self._buttons[key] = button
        return button

    def button(self, key: str) -> NavButton:
        return self._buttons[key]

    def set_current(self, key: str) -> None:
        self._buttons[key].setChecked(True)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = float(self.width()), float(self.height())
        background = QLinearGradient(0.0, 0.0, 0.0, height)
        background.setColorAt(0.0, QColor(Colors.SIDEBAR_TOP))
        background.setColorAt(1.0, QColor(Colors.SIDEBAR))
        painter.fillRect(self.rect(), background)
        painter.setPen(QPen(qcolor("#FFFFFF", 0.06), 1.0))
        painter.drawLine(QPointF(width - 0.5, 0.0), QPointF(width - 0.5, height))
        if self._bottom_items.count():
            y = self._bottom_items.geometry().top() - 12.5
            painter.setPen(QPen(qcolor("#FFFFFF", 0.06), 1.0))
            painter.drawLine(QPointF(26.0, y), QPointF(width - 26.0, y))
        paint_child_glows(self, painter)
