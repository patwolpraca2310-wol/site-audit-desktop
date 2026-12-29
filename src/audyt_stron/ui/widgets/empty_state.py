"""Stan pusty modułu: ikona, tytuł, opis i przyciski akcji, wyśrodkowane w dostępnym miejscu."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.ui.widgets.effects import paint_child_glows
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import IconBadge

COLUMN_MAX_WIDTH = 560


class EmptyState(QWidget):
    """Komunikat w miejscu modułu, który nie ma jeszcze treści."""

    paints_glows = True

    def __init__(
        self,
        icon: str,
        title: str,
        text: str,
        *,
        buttons: Sequence[QWidget] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # Kolumna o ograniczonej szerokości; zawijane etykiety zajmują całą jej szerokość,
        # dzięki czemu Qt poprawnie liczy wysokość tekstu (bez ucinania przy skalowaniu).
        column_widget = QWidget()
        column_widget.setMaximumWidth(COLUMN_MAX_WIDTH)
        column_widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        column = QVBoxLayout(column_widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(
            IconBadge(icon, size=76, icon_size=34, round_shape=True),
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )
        column.addSpacing(22)
        for text_value, role, spacing in ((title, "empty-title", 8), (text, "secondary", 0)):
            label = make_label(text_value, role, wrap=True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label)
            column.addSpacing(spacing)
        if buttons:
            column.addSpacing(26)
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addStretch(1)
            for button in buttons:
                row.addWidget(button)
            row.addStretch(1)
            column.addLayout(row)

        centered = QHBoxLayout()
        centered.addStretch(1)
        centered.addWidget(column_widget, 20)
        centered.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addStretch(1)
        layout.addLayout(centered)
        layout.addStretch(1)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_child_glows(self, painter)
