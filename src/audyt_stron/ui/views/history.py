"""Trwała historia audytów: filtrowanie, otwieranie, porównywanie i bezpieczne usuwanie."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import HistoryFilters, SnapshotSummary
from audyt_stron.core.models import AuditKind, AuditSummary
from audyt_stron.ui.formatting import count_pl, format_full_datetime, plural_pl
from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.theme.tokens import Colors, Spacing
from audyt_stron.ui.views.base import BaseView, ViewContext, demo_data_badge
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import GlowLineEdit
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import Card, ShadowCanvas

HistoryRow = AuditSummary | SnapshotSummary
_ROOT = QModelIndex()
_KIND_FILTERS = {
    "url": AuditKind.URL.value,
    "html": AuditKind.HTML.value,
    "site": AuditKind.SITE.value,
}


def _kind(row: HistoryRow) -> str:
    return row.kind.value if isinstance(row, AuditSummary) else row.audit_kind


def _target(row: HistoryRow) -> str:
    if isinstance(row, AuditSummary):
        return row.target
    name = row.site_name or row.target
    return f"{name} – zapis uszkodzony" if row.corrupt else name


def _score(row: HistoryRow) -> int | None:
    return row.score if isinstance(row, AuditSummary) else row.overall_score


class AuditTableModel(QAbstractTableModel):
    """Model tabeli zgodny również ze starymi danymi demonstracyjnymi Dashboardu."""

    HEADERS = ("Witryna / źródło", "Rodzaj", "Data", "Wynik", "Priorytety", "Zakres", "Wersja")
    TARGET, KIND, DATE, SCORE, PRIORITIES, COVERAGE, VERSION = range(7)
    ISSUES = PRIORITIES  # kompatybilność nazw z Etapu 2
    SORT_ROLE = Qt.ItemDataRole.UserRole + 1
    AUDIT_ROLE = Qt.ItemDataRole.UserRole + 2

    def __init__(
        self, audits: Sequence[HistoryRow], now: datetime, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._audits = list(audits)
        self._now = now

    def replace(self, audits: Sequence[HistoryRow]) -> None:
        self.beginResetModel()
        self._audits = list(audits)
        self._now = datetime.now()
        self.endResetModel()

    def audit_at(self, row: int) -> HistoryRow:
        return self._audits[row]

    def row_of(self, audit_id: str) -> int:
        return next(
            (index for index, item in enumerate(self._audits) if item.audit_id == audit_id), -1
        )

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self._audits)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if not index.isValid():
            return None
        audit = self._audits[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(audit, index.column())
        if role == self.SORT_ROLE:
            return self._sort_key(audit, index.column())
        if role == self.AUDIT_ROLE:
            return audit
        if role == Qt.ItemDataRole.ToolTipRole:
            score = _score(audit)
            value = score if score is not None else "brak danych"
            tip = f"{audit.target}\n{format_full_datetime(audit.finished_at)} · wynik {value}"
            if isinstance(audit, SnapshotSummary) and audit.corrupt:
                tip += (
                    "\nZapis jest uszkodzony (suma kontrolna lub format) – nie można go otworzyć."
                    " Rekord nie został usunięty; szczegóły w dzienniku aplikacji."
                )
            return tip
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def _display(self, audit: HistoryRow, column: int) -> str:
        if column == self.TARGET:
            return _target(audit)
        if column == self.KIND:
            return AuditKind(_kind(audit)).label
        if column == self.DATE:
            return format_full_datetime(audit.finished_at)
        if column == self.SCORE:
            score = _score(audit)
            return str(score) if score is not None else "—"
        if isinstance(audit, AuditSummary):
            if column == self.PRIORITIES:
                return f"{audit.critical_issues} kryt. · {audit.issues} razem"
            return "—"
        if column == self.PRIORITIES:
            return f"P1 {audit.p1_count} · P2 {audit.p2_count} · QW {audit.quick_win_count}"
        if column == self.COVERAGE:
            pages = count_pl(audit.analysed_pages, "strona", "strony", "stron")
            return f"{pages} · {audit.duration_s:.1f} s"
        return audit.app_version

    def _sort_key(self, audit: HistoryRow, column: int) -> object:
        if column == self.TARGET:
            return _target(audit).lower()
        if column == self.KIND:
            return _kind(audit)
        if column == self.DATE:
            return audit.finished_at.timestamp()
        if column == self.SCORE:
            return _score(audit) if _score(audit) is not None else -1
        if isinstance(audit, SnapshotSummary):
            if column == self.PRIORITIES:
                return audit.p1_count * 1000 + audit.p2_count
            if column == self.COVERAGE:
                return audit.analysed_pages
            return audit.app_version
        return audit.issues if column == self.PRIORITIES else ""


class AuditFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._kind = ""
        self._domain = ""
        self._score_range = "all"
        self._has_p1 = False
        self.setSortRole(AuditTableModel.SORT_ROLE)

    def set_filter(
        self,
        text: str,
        kind: str = "",
        domain: str = "",
        score_range: str = "all",
        has_p1: bool = False,
    ) -> None:
        self.beginFilterChange()
        self._text = text.strip().lower()
        self._kind = kind
        self._domain = domain
        self._score_range = score_range
        self._has_p1 = has_p1
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(
        self, source_row: int, source_parent: QModelIndex | QPersistentModelIndex
    ) -> bool:
        model = self.sourceModel()
        if not isinstance(model, AuditTableModel):
            return True
        audit = model.audit_at(source_row)
        haystack = f"{audit.target} {_target(audit)}"
        if isinstance(audit, SnapshotSummary):
            haystack += f" {audit.domain}"
        if self._text and self._text not in haystack.lower():
            return False
        if self._kind and _kind(audit) != self._kind:
            return False
        if self._domain and (
            not isinstance(audit, SnapshotSummary) or audit.group_key != self._domain
        ):
            return False
        score = _score(audit)
        ranges = {"low": (0, 59), "medium": (60, 74), "good": (75, 89), "very_good": (90, 100)}
        if self._score_range in ranges:
            minimum, maximum = ranges[self._score_range]
            if score is None or not minimum <= score <= maximum:
                return False
        return not (
            self._has_p1 and (not isinstance(audit, SnapshotSummary) or audit.p1_count == 0)
        )


class AuditTable(QTableView):
    ROW_HEIGHT = 48

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(self.ROW_HEIGHT)

    def configure_columns(self) -> None:
        header = self.horizontalHeader()
        header.setSectionResizeMode(AuditTableModel.TARGET, QHeaderView.ResizeMode.Stretch)
        widths = {
            AuditTableModel.KIND: 78,
            AuditTableModel.DATE: 145,
            AuditTableModel.SCORE: 64,
            AuditTableModel.PRIORITIES: 150,
            AuditTableModel.COVERAGE: 125,
            AuditTableModel.VERSION: 72,
        }
        for column, width in widths.items():
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(column, width)
        self._adapt_columns()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._adapt_columns()

    def _adapt_columns(self) -> None:
        width = self.viewport().width()
        self.setColumnHidden(AuditTableModel.VERSION, width < 900)
        self.setColumnHidden(AuditTableModel.COVERAGE, width < 700)


class HistoryView(BaseView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        canvas = ShadowCanvas()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(canvas)
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(Spacing.PAGE_H, Spacing.PAGE_V, Spacing.PAGE_H, Spacing.PAGE_V)
        layout.setSpacing(14)
        layout.addLayout(self._build_toolbar())

        self.model = AuditTableModel(self._rows(), datetime.now(), self)
        self.proxy = AuditFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = AuditTable()
        self.table.setModel(self.proxy)
        self.table.configure_columns()
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(AuditTableModel.DATE, Qt.SortOrder.DescendingOrder)
        self.table.doubleClicked.connect(lambda _index: self.open_selected())
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)

        card = Card(padding=8, spacing=0)
        card.body.addWidget(self.table)
        self.empty_label = make_label(
            "Historia jest pusta lub filtry nie zwracają wyników.", "secondary"
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(140)
        card.body.addWidget(self.empty_label)
        layout.addWidget(card, 1)
        layout.addLayout(self._build_actions())

        self.search.textChanged.connect(self._apply_filter)
        self.kind_filter.changed.connect(self._apply_filter)
        self.domain_filter.currentIndexChanged.connect(self._apply_filter)
        self.score_filter.currentIndexChanged.connect(self._apply_filter)
        self.p1_filter.toggled.connect(self._apply_filter)
        self.kind_filter.set_current("all")
        self._fill_domains()
        self._apply_filter()

    def _rows(self) -> Sequence[HistoryRow]:
        if self.context.history is not None:
            return self.context.history.list()
        return self.context.repository.list_audits()

    def _build_toolbar(self) -> QVBoxLayout:
        toolbar = QVBoxLayout()
        first = QHBoxLayout()
        self.search = GlowLineEdit()
        self.search.setPlaceholderText("Szukaj po witrynie, domenie lub źródle…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(
            svg_icon("search", 16, Colors.TEXT_MUTED), GlowLineEdit.ActionPosition.LeadingPosition
        )
        first.addWidget(self.search, 1)
        self.kind_filter = SegmentedControl(small=True)
        for key, text in (
            ("all", "Wszystkie"),
            ("site", "Witryna"),
            ("url", "URL"),
            ("html", "HTML"),
        ):
            self.kind_filter.add_segment(key, text)
        first.addWidget(self.kind_filter)
        toolbar.addLayout(first)
        second = QHBoxLayout()
        self.domain_filter = QComboBox()
        self.domain_filter.setMinimumWidth(180)
        second.addWidget(self.domain_filter)
        self.score_filter = QComboBox()
        for text, key in (
            ("Każdy wynik", "all"),
            ("0–59", "low"),
            ("60–74", "medium"),
            ("75–89", "good"),
            ("90–100", "very_good"),
        ):
            self.score_filter.addItem(text, key)
        second.addWidget(self.score_filter)
        self.p1_filter = QCheckBox("Tylko z P1")
        second.addWidget(self.p1_filter)
        second.addStretch(1)
        self.count_label = make_label("", "secondary")
        second.addWidget(self.count_label)
        toolbar.addLayout(second)
        return toolbar

    def _build_actions(self) -> QVBoxLayout:
        actions = QVBoxLayout()
        row = QHBoxLayout()
        self.open_button = Button("Otwórz audyt", icon="link")
        self.previous_button = Button("Porównaj z poprzednim", icon="compare")
        self.compare_button = Button("Wybierz do porównania", icon="compare")
        self.delete_button = Button("Usuń", icon="x")
        self.delete_domain_button = Button("Usuń historię witryny", icon="x")
        self.open_button.clicked.connect(lambda _checked=False: self.open_selected())
        self.previous_button.clicked.connect(lambda _checked=False: self.compare_previous())
        self.compare_button.clicked.connect(lambda _checked=False: self.select_for_comparison())
        self.delete_button.clicked.connect(lambda _checked=False: self.delete_selected())
        self.delete_domain_button.clicked.connect(
            lambda _checked=False: self.delete_selected_domain()
        )
        for button in (self.open_button, self.previous_button, self.compare_button):
            row.addWidget(button)
        row.addStretch(1)
        actions.addLayout(row)
        destructive = QHBoxLayout()
        destructive.addStretch(1)
        destructive.addWidget(self.delete_button)
        destructive.addWidget(self.delete_domain_button)
        actions.addLayout(destructive)
        self.selection_details = make_label("", "caption", wrap=True)
        actions.addWidget(self.selection_details)
        return actions

    def create_header_actions(self) -> list[QWidget]:
        if self.context.history is None:
            return [demo_data_badge()]
        export = Button("Eksport JSON", icon="download")
        export.clicked.connect(lambda _checked=False: self.export_selected())
        return [export]

    def activate(self, **params: object) -> None:
        self.refresh()
        audit_id = params.get("audit_id")
        if isinstance(audit_id, str):
            self.select_audit(audit_id)

    def refresh(self) -> None:
        self.model.replace(self._rows())
        self._fill_domains()
        self._apply_filter()

    def _fill_domains(self) -> None:
        current = self.domain_filter.currentData() if hasattr(self, "domain_filter") else ""
        self.domain_filter.blockSignals(True)
        self.domain_filter.clear()
        self.domain_filter.addItem("Wszystkie witryny i źródła", "")
        if self.context.history is not None:
            for domain in self.context.history.domains():
                self.domain_filter.addItem(domain, domain)
        index = self.domain_filter.findData(current)
        self.domain_filter.setCurrentIndex(max(0, index))
        self.domain_filter.blockSignals(False)

    def select_audit(self, audit_id: str) -> None:
        row = self.model.row_of(audit_id)
        if row < 0:
            return
        source = self.model.index(row, 0)
        proxy = self.proxy.mapFromSource(source)
        if not proxy.isValid():
            self.search.clear()
            self.kind_filter.set_current("all")
            self.domain_filter.setCurrentIndex(0)
            self.score_filter.setCurrentIndex(0)
            self.p1_filter.setChecked(False)
            proxy = self.proxy.mapFromSource(source)
        self.table.selectRow(proxy.row())
        self.table.scrollTo(proxy, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _selected(self) -> HistoryRow | None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return None
        value = selected[0].data(AuditTableModel.AUDIT_ROLE)
        return value if isinstance(value, AuditSummary | SnapshotSummary) else None

    def _selection_changed(self) -> None:
        enabled = isinstance(self._selected(), SnapshotSummary) and self.context.history is not None
        for button in (
            self.open_button,
            self.previous_button,
            self.compare_button,
            self.delete_button,
            self.delete_domain_button,
        ):
            button.setEnabled(enabled)
        selected = self._selected()
        if isinstance(selected, SnapshotSummary):
            self.delete_domain_button.setText(
                "Usuń historię witryny" if selected.has_domain else "Usuń historię źródła"
            )
            self.selection_details.setText(
                " · ".join(
                    f"{item.label} {item.score if item.score is not None else 'brak danych'}"
                    for item in selected.categories
                )
            )
        else:
            self.selection_details.clear()

    def open_selected(self) -> None:
        selected = self._selected()
        if isinstance(selected, SnapshotSummary):
            self.context.navigate("history_detail", audit_id=selected.audit_id)

    def compare_previous(self) -> None:
        selected = self._selected()
        if not isinstance(selected, SnapshotSummary) or self.context.history is None:
            return
        try:
            previous = self.context.history.previous(selected.audit_id)
        except HistoryError as exc:
            self.context.notify(str(exc), "error")
            self.refresh()
            return
        if previous is None:
            self.context.notify("Brak wcześniejszego audytu tej witryny.", "info")
            return
        self.context.navigate(
            "comparisons", before_id=previous.audit_id, after_id=selected.audit_id
        )

    def select_for_comparison(self) -> None:
        selected = self._selected()
        if isinstance(selected, SnapshotSummary):
            self.context.navigate("comparisons", selected_id=selected.audit_id)

    def delete_selected(self) -> None:
        selected = self._selected()
        if not isinstance(selected, SnapshotSummary) or self.context.history is None:
            return
        answer = QMessageBox.question(
            self,
            "Usuń audyt",
            f"Usunąć historyczny audyt „{selected.site_name or selected.target}”?\n"
            "Tej operacji nie można cofnąć.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.context.history.delete(selected.audit_id)
            self._forget_ai((selected.audit_id,))
            self.refresh()
            self.context.notify("Audyt usunięto z historii.", "success")

    def delete_selected_domain(self) -> None:
        """Usuwa całą grupę: audyty domeny witryny albo – dla HTML – audyty tego źródła."""
        selected = self._selected()
        if not isinstance(selected, SnapshotSummary) or self.context.history is None:
            return
        group = selected.group_key
        count = self.context.history.count_group(group)
        audits = count_pl(count, "audyt", "audyty", "audytów")
        if selected.has_domain:
            title = "Usuń historię witryny"
            question = f"Usunąć wszystkie audyty domeny „{group}” ({audits})?"
        else:
            title = "Usuń historię źródła"
            question = f"Usunąć wszystkie audyty źródła HTML „{group}” ({audits})?"
        answer = QMessageBox.question(self, title, f"{question}\nTej operacji nie można cofnąć.")
        if answer == QMessageBox.StandardButton.Yes:
            members = self.context.history.list(HistoryFilters(domain=group))
            ids = [item.audit_id for item in members]
            removed = self.context.history.delete_group(group)
            self._forget_ai(ids)
            self.refresh()
            self.context.notify(
                f"Usunięto {count_pl(removed, 'audyt', 'audyty', 'audytów')} z historii.",
                "success",
            )

    def _forget_ai(self, audit_ids: Sequence[str]) -> None:
        """Analizy AI usuniętych audytów znikają z bazy (kaskada) – także z pamięci sesji."""
        if self.context.ai is not None:
            self.context.ai.forget(audit_ids)

    def export_selected(self) -> None:
        selected = self._selected()
        if not isinstance(selected, SnapshotSummary) or self.context.history is None:
            self.context.notify("Najpierw wybierz audyt.", "info")
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, "Eksport snapshotu", f"audit-{selected.audit_id}.json", "JSON (*.json)"
        )
        if not path:
            return
        try:
            self.context.history.export_json(selected.audit_id, Path(path))
            self.context.notify("Snapshot wyeksportowano do JSON.", "success")
        except HistoryError as exc:
            self.context.notify(str(exc), "error")

    def _apply_filter(self) -> None:
        self.proxy.set_filter(
            self.search.text(),
            _KIND_FILTERS.get(self.kind_filter.current(), ""),
            str(self.domain_filter.currentData() or ""),
            str(self.score_filter.currentData() or "all"),
            self.p1_filter.isChecked(),
        )
        visible, total = self.proxy.rowCount(), self.model.rowCount()
        noun = plural_pl(total, "audytu", "audytów", "audytów")
        self.count_label.setText(
            count_pl(total, "audyt", "audyty", "audytów")
            if visible == total
            else f"{visible} z {total} {noun}"
        )
        self.table.setVisible(visible > 0)
        self.empty_label.setVisible(visible == 0)
        self._selection_changed()
