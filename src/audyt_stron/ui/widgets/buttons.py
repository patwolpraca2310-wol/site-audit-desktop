"""Przyciski w wariantach stylu oraz przełącznik segmentowy."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QEnterEvent, QIcon
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.effects import (
    GlowSpec,
    SmoothValue,
    request_glow_update,
    track_glow_geometry,
)

_ICON_COLORS = {"primary": "#FFFFFF"}


class Button(QPushButton):
    """Przycisk w wariancie stylu: ``primary``, ``secondary``, ``ghost``, ``chip``, ``segment``.

    Wariant ``primary`` ma łagodną poświatę (mocniejszą po najechaniu), rysowaną przez
    kontener. Kliknięcie myszą nie przenosi fokusu – ramkę fokusu widać tylko przy nawigacji
    klawiaturą.
    """

    def __init__(
        self,
        text: str = "",
        *,
        variant: str = "secondary",
        icon: str | None = None,
        checked_icon: str | None = None,
        icon_size: int = 18,
        large: bool = False,
        checkable: bool = False,
        icon_on_right: bool = False,
        tooltip: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._variant = variant
        self._large = large
        self.setProperty("variant", variant)
        if large:
            self.setProperty("size", "large")
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if icon_on_right:
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        if tooltip:
            self.setToolTip(tooltip)
        if icon:
            self.set_icon(icon, icon_size, checked_name=checked_icon)
        self._glow = SmoothValue(self, duration=200, initial=self._rest_glow())
        self._glow.changed.connect(self._on_glow_changed)
        if variant == "primary":
            track_glow_geometry(self)

    def set_icon(self, name: str, size: int = 18, *, checked_name: str | None = None) -> None:
        """Ikona przycisku; ``checked_name`` to inna ikona dla stanu zaznaczenia (np. „✓”)."""
        color = _ICON_COLORS.get(self._variant, Colors.TEXT_SECONDARY)
        checked = "#FFFFFF" if self.isCheckable() else None
        icon = svg_icon(
            name,
            size,
            color,
            disabled=Colors.TEXT_DISABLED,
            checked=checked,
            checked_name=checked_name,
        )
        self.setIcon(icon)
        self.setIconSize(QSize(size, size))

    def glow_spec(self) -> GlowSpec | None:
        if self._variant != "primary" or not self.isEnabled():
            return None
        radius = 14.0 if self._large else 12.0
        return GlowSpec(
            QRectF(self.rect()),
            radius,
            QColor(Colors.ACCENT_VIOLET),
            self._glow.value,
            spread=18.0,
            outside_only=False,
        )

    def _rest_glow(self) -> float:
        return 0.45 if self._variant == "primary" and self.isEnabled() else 0.0

    def _on_glow_changed(self, _value: float) -> None:
        request_glow_update(self)

    def enterEvent(self, event: QEnterEvent) -> None:
        if self._variant == "primary" and self.isEnabled():
            self._glow.animate_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._glow.animate_to(self._rest_glow())
        super().leaveEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange:
            self._glow.set_immediately(self._rest_glow())
        super().changeEvent(event)


class SegmentedControl(QFrame):
    """Przełącznik kilku opcji z dużymi polami do kliknięcia (np. „Adres URL” / „Kod HTML”)."""

    changed = Signal(str)

    def __init__(self, *, small: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        self._small = small
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self._layout.setSpacing(4)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, Button] = {}
        self._icons: dict[str, str] = {}
        self._icons_visible = True

    def add_segment(
        self, key: str, text: str, *, icon: str | None = None, tooltip: str | None = None
    ) -> Button:
        button = Button(text, variant="segment", icon=icon, checkable=True, tooltip=tooltip)
        if icon:
            self._icons[key] = icon
        if self._small:
            button.setProperty("size", "small")
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.toggled.connect(lambda checked, key=key: self._on_toggled(key, checked))
        self._group.addButton(button)
        self._layout.addWidget(button)
        self._buttons[key] = button
        return button

    def button(self, key: str) -> Button:
        return self._buttons[key]

    def set_icons_visible(self, visible: bool) -> None:
        """Ukrywa ikony segmentów, gdy brakuje miejsca (wąskie okno)."""
        if visible == self._icons_visible:
            return
        self._icons_visible = visible
        for key, name in self._icons.items():
            button = self._buttons[key]
            if visible:
                button.set_icon(name)
            else:
                button.setIcon(QIcon())

    def set_vertical(self, vertical: bool) -> None:
        """Segmenty jeden pod drugim, gdy nawet bez ikon nie mieszczą się w jednym wierszu."""
        self._layout.setDirection(
            QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight
        )

    def current(self) -> str:
        return next((key for key, button in self._buttons.items() if button.isChecked()), "")

    def set_current(self, key: str) -> None:
        self._buttons[key].setChecked(True)

    def _on_toggled(self, key: str, checked: bool) -> None:
        if checked:
            self.changed.emit(key)
