"""Prosta tabela danych w stylu aplikacji: podświetlanie wiersza, kolorowe komórki, sortowanie.

Wiersze to gotowe teksty (``TableRow``) – widok przygotowuje je z modeli wyników, a tabela
tylko je wyświetla. Wysokość tabeli może dopasować się do liczby wierszy (przewija wtedy
cała strona, a nie tabela).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPointF,
    QRect,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QEnterEvent, QFont, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QWidget,
)

from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import qcolor
from audyt_stron.ui.theme.tokens import Colors, FontSize

_ROOT = QModelIndex()
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
PAYLOAD_ROLE = Qt.ItemDataRole.UserRole + 2
COLOR_ROLE = Qt.ItemDataRole.UserRole + 3


@dataclass(frozen=True)
class TableColumn:
    title: str
    width: int | None = None  # None – kolumna rozciągana
    elide: Qt.TextElideMode = Qt.TextElideMode.ElideRight
    primary: bool = False  # wyróżniona czcionka (np. adres strony)


@dataclass(frozen=True)
class TableRow:
    cells: tuple[str, ...]
    sort_keys: tuple[object, ...] = ()
    colors: tuple[str | None, ...] = ()
    tooltip: str = ""
    payload: object = None


class RowsModel(QAbstractTableModel):
    def __init__(self, columns: Sequence[TableColumn], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.columns = tuple(columns)
        self._rows: list[TableRow] = []

    def set_rows(self, rows: Sequence[TableRow]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row: int) -> TableRow:
        return self._rows[row]

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return row.cells[column]
        if role == SORT_ROLE:
            return row.sort_keys[column] if column < len(row.sort_keys) else row.cells[column]
        if role == COLOR_ROLE:
            return row.colors[column] if column < len(row.colors) else None
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.tooltip or row.cells[column]
        if role == PAYLOAD_ROLE:
            return row.payload
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section].title
        return None


class DataTable(QTableView):
    """Tabela wierszy ``TableRow``; ``activated_payload`` po dwukliku albo Enter."""

    ROW_HEIGHT = 46
    activated_payload = Signal(object)

    def __init__(
        self,
        columns: Sequence[TableColumn],
        *,
        fit_height: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.hover_row = -1
        self._fit_height = fit_height
        self.source_model = RowsModel(columns, self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.source_model)
        self.proxy.setSortRole(SORT_ROLE)
        self.setModel(self.proxy)
        self.setMouseTracking(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setCornerButtonEnabled(False)
        self.setSortingEnabled(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if fit_height:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(self.ROW_HEIGHT)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(60)
        header.setSortIndicatorShown(True)
        for index, column in enumerate(columns):
            if column.width is None:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(index, column.width)
        self.setItemDelegate(_RowDelegate(self))
        self.doubleClicked.connect(self._emit_payload)

    def set_rows(self, rows: Sequence[TableRow]) -> None:
        self.source_model.set_rows(rows)
        if self._fit_height:
            header_height = self.horizontalHeader().sizeHint().height()
            self.setFixedHeight(header_height + len(rows) * self.ROW_HEIGHT + 4)

    def row_count(self) -> int:
        return self.proxy.rowCount()

    def payload_at(self, row: int) -> object:
        return self.proxy.index(row, 0).data(PAYLOAD_ROLE)

    def _emit_payload(self, index: QModelIndex) -> None:
        if index.isValid():
            self.activated_payload.emit(index.data(PAYLOAD_ROLE))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self._emit_payload(self.currentIndex())
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._set_hover_row(self.rowAt(round(event.position().y())))
        super().mouseMoveEvent(event)

    def enterEvent(self, event: QEnterEvent) -> None:
        self._set_hover_row(self.rowAt(round(event.position().y())))
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._set_hover_row(-1)
        super().leaveEvent(event)

    def _set_hover_row(self, row: int) -> None:
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()


class _RowDelegate(QStyledItemDelegate):
    def __init__(self, table: DataTable) -> None:
        super().__init__(table)
        self._table = table
        self._font = make_font(FontSize.SMALL)
        self._primary_font = make_font(FontSize.SMALL, QFont.Weight.Medium)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(super().sizeHint(option, index).width() + 28, DataTable.ROW_HEIGHT)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        # Stuby PySide6 opisują pola QStyleOption jako „...”, stąd jawne typy.
        rect = QRectF(cast(QRect, option.rect))
        if cast(QStyle.StateFlag, option.state) & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, qcolor(Colors.ACCENT_VIOLET, 0.2))
        elif index.row() == self._table.hover_row:
            painter.fillRect(rect, qcolor("#FFFFFF", 0.035))
        painter.setPen(QPen(qcolor("#FFFFFF", 0.045), 1.0))
        bottom = rect.bottom() - 0.5
        painter.drawLine(QPointF(rect.left(), bottom), QPointF(rect.right(), bottom))
        column = self._table.source_model.columns[index.column()]
        color = index.data(COLOR_ROLE)
        painter.setFont(self._primary_font if column.primary else self._font)
        default = Colors.TEXT if column.primary else Colors.TEXT_SECONDARY
        painter.setPen(QColor(color if isinstance(color, str) else default))
        content = rect.adjusted(14.0, 0.0, -10.0, 0.0)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        elided = painter.fontMetrics().elidedText(text, column.elide, int(content.width()))
        painter.drawText(
            content, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided
        )
        painter.restore()
