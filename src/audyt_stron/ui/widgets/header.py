"""Górny pasek głównej części okna: nazwa sekcji, opis i miejsce na akcje."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from audyt_stron.ui.theme.painting import qcolor
from audyt_stron.ui.theme.tokens import Sizes, Spacing
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.effects import paint_child_glows
from audyt_stron.ui.widgets.labels import make_label


class PageHeader(QFrame):
    """Nagłówek widoku. Każdy widok może dodać własne akcje (``BaseView.header_actions``);
    przycisk „Nowy audyt” jest dostępny stale, poza samym widokiem nowego audytu."""

    new_audit_requested = Signal()
    paints_glows = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageHeader")
        self.setFixedHeight(Sizes.HEADER_HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(Spacing.PAGE_H, 0, Spacing.PAGE_H, 0)
        layout.setSpacing(12)

        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addStretch(1)
        self.title_label = make_label("", "page-title")
        self.subtitle_label = make_label("", "page-subtitle")
        texts.addWidget(self.title_label)
        texts.addWidget(self.subtitle_label)
        texts.addStretch(1)
        layout.addLayout(texts, 1)

        self._actions = QHBoxLayout()
        self._actions.setSpacing(10)
        layout.addLayout(self._actions)
        self.new_audit_button = Button(
            "Nowy audyt",
            variant="primary",
            icon="plus",
            tooltip="Rozpocznij nowy audyt strony lub kodu HTML (Ctrl+N)",
        )
        self.new_audit_button.clicked.connect(self.new_audit_requested)
        layout.addWidget(self.new_audit_button)
        self._action_sets: dict[str, QWidget] = {}

    def set_view(
        self,
        key: str,
        title: str,
        subtitle: str,
        actions: Sequence[QWidget],
        *,
        show_new_audit: bool,
    ) -> None:
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        for view_key, container in self._action_sets.items():
            container.setVisible(view_key == key)
        if key not in self._action_sets and actions:
            container = QWidget(self)
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            for widget in actions:
                # Wyrównanie w pionie zachowuje naturalną wysokość (np. plakietki).
                row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
            self._actions.addWidget(container)
            self._action_sets[key] = container
        self.new_audit_button.setVisible(show_new_audit)
        self._fit_actions()
        QTimer.singleShot(0, self._fit_actions)  # po nałożeniu stylów na nowe przyciski

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_actions()

    def _visible_actions(self) -> list[Button]:
        buttons: list[Button] = []
        for container in self._action_sets.values():
            if not container.isHidden():
                buttons.extend(container.findChildren(Button))
        return buttons

    def _fit_actions(self) -> None:
        """Akcje widoku z tekstem, a gdy brakuje miejsca – same ikony (bez obcinania)."""
        buttons = self._visible_actions()
        for button in (*buttons, self.new_audit_button, self.title_label, self.subtitle_label):
            button.ensurePolished()
        for button in buttons:
            full = button.property("full_text")
            if isinstance(full, str) and full and not button.text():
                button.setText(full)
        texts = max(self.title_label.sizeHint().width(), self.subtitle_label.sizeHint().width())
        actions = sum(button.sizeHint().width() + 10 for button in buttons)
        new_audit = self.new_audit_button
        extra = new_audit.sizeHint().width() + 12 if new_audit.isVisibleTo(self) else 0
        if texts + 12 + actions + extra <= self.width() - 2 * Spacing.PAGE_H:
            return
        for button in buttons:
            if button.icon().isNull() or not button.text():
                continue
            button.setProperty("full_text", button.text())
            button.setAccessibleName(button.text())
            if not button.toolTip():
                button.setToolTip(button.text())
            button.setText("")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bottom = self.height() - 0.5
        painter.setPen(QPen(qcolor("#FFFFFF", 0.055), 1.0))
        painter.drawLine(QPointF(0.0, bottom), QPointF(float(self.width()), bottom))
        paint_child_glows(self, painter)
