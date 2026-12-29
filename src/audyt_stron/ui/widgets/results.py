"""Elementy ekranów wyników: kolory statusów, paski rozkładu i rozwijane karty reguł."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.a11y import wcag
from audyt_stron.core.a11y.models import Impact
from audyt_stron.core.audit.models import Evidence, Issue, RuleResult, RuleStatus, Severity
from audyt_stron.core.text import plural_pl
from audyt_stron.ui.icons import SvgIconPainter
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import blend, qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, FontSize, Spacing
from audyt_stron.ui.widgets.interactive import InteractiveSurface
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label
from audyt_stron.ui.widgets.surfaces import Card
from audyt_stron.ui.widgets.table import DataTable, TableColumn, TableRow

STATUS_COLORS = {
    RuleStatus.PASS: Colors.SUCCESS,
    RuleStatus.INFO: Colors.GOOD,
    RuleStatus.WARNING: Colors.WARNING,
    RuleStatus.ERROR: Colors.DANGER,
    RuleStatus.UNVERIFIABLE: "#8E95B0",
}
STATUS_ICONS = {
    RuleStatus.PASS: "check-circle",
    RuleStatus.INFO: "info",
    RuleStatus.WARNING: "alert-triangle",
    RuleStatus.ERROR: "x-circle",
    RuleStatus.UNVERIFIABLE: "help-circle",
}
STATUS_TONES = {
    RuleStatus.PASS: "success",
    RuleStatus.INFO: "info",
    RuleStatus.WARNING: "warning",
    RuleStatus.ERROR: "danger",
    RuleStatus.UNVERIFIABLE: "neutral",
}
NEUTRAL_COLOR = "#8E95B0"
SEVERITY_COLORS = {
    Severity.LOW: "#7FA7C9",
    Severity.MEDIUM: Colors.WARNING,
    Severity.HIGH: "#E8875A",
    Severity.CRITICAL: Colors.DANGER,
}
#: Kolejność na listach: najpierw błędy, potem ostrzeżenia, informacje, nieweryfikowalne i poprawne.
STATUS_ORDER = {
    RuleStatus.ERROR: 0,
    RuleStatus.WARNING: 1,
    RuleStatus.INFO: 2,
    RuleStatus.UNVERIFIABLE: 3,
    RuleStatus.PASS: 4,
}


def sort_results(results: Sequence[RuleResult]) -> list[RuleResult]:
    return sorted(results, key=lambda r: (STATUS_ORDER[r.status], -r.severity.value, r.title))


def paint_pill(
    painter: QPainter, rect: QRectF, text: str, color: str, font: QFont, *, strong: bool = False
) -> None:
    """Zaokrąglona plakietka w kolorze statusu (tło i obwódka z przezroczystością)."""
    path = rounded_path(rect, rect.height() / 2)
    painter.fillPath(path, qcolor(color, 0.22 if strong else 0.13))
    painter.setPen(qcolor(color, 0.45))
    painter.drawPath(path)
    painter.setFont(font)
    painter.setPen(blend(QColor(color), QColor("#FFFFFF"), 0.35))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class BreakdownBar(QWidget):
    """Wiersz rozkładu: nazwa, pasek podzielony na kolorowe segmenty i opis liczbowy."""

    HEIGHT = 34

    def __init__(
        self,
        label: str,
        segments: Sequence[tuple[int, str]],
        caption: str,
        *,
        scale: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._label = label
        self._segments = [(value, color) for value, color in segments if value > 0]
        self._caption = caption
        self._scale = scale or sum(value for value, _ in self._segments)
        self._font = make_font(FontSize.SMALL, QFont.Weight.Medium)
        self._caption_font = make_font(FontSize.CAPTION)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(420, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(220, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = float(self.width()), float(self.height())
        label_width = min(170.0, width * 0.34)
        caption_width = min(150.0, width * 0.28)
        left_center = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.setFont(self._font)
        painter.setPen(QColor(Colors.TEXT))
        label = painter.fontMetrics().elidedText(
            self._label, Qt.TextElideMode.ElideRight, int(label_width - 8)
        )
        painter.drawText(QRectF(0.0, 0.0, label_width, height), left_center, label)
        track = QRectF(label_width, height / 2 - 4.0, width - label_width - caption_width - 12, 8.0)
        painter.fillPath(rounded_path(track, 4.0), qcolor("#FFFFFF", 0.06))
        if self._scale > 0 and track.width() > 0:
            painter.save()
            painter.setClipPath(rounded_path(track, 4.0))
            x = track.left()
            for value, color in self._segments:
                segment_width = track.width() * value / self._scale
                painter.fillRect(
                    QRectF(x, track.top(), segment_width, track.height()), QColor(color)
                )
                x += segment_width
            painter.restore()
        painter.setFont(self._caption_font)
        painter.setPen(QColor(Colors.TEXT_SECONDARY))
        painter.drawText(
            QRectF(width - caption_width, 0.0, caption_width, height),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._caption,
        )


class Legend(QWidget):
    """Legenda kolorów: kropka i opis dla każdego elementu."""

    def __init__(self, items: Sequence[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for text, color in items:
            label = make_label(f'<span style="color:{color};">●</span>&nbsp;{text}', "caption")
            row.addWidget(label)
        row.addStretch(1)


@dataclass(frozen=True)
class HeaderSpec:
    """Treść nagłówka wiersza wyników (reguła strony albo problem witryny)."""

    status: RuleStatus
    severity: Severity
    title: str
    meta: str
    tooltip: str
    badges: tuple[str, ...] = ()  # neutralne plakietki, np. „12 stron”, „Cała witryna”


class ResultHeader(InteractiveSurface):
    """Klikalny nagłówek: ikona statusu, tytuł, opis, plakietki, ważność i status."""

    HEIGHT = 58

    def __init__(self, spec: HeaderSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.expanded = False
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._icon = SvgIconPainter(STATUS_ICONS[spec.status], self)
        self._chevron = SvgIconPainter("chevron-down", self)
        self._title_font = make_font(FontSize.BODY, QFont.Weight.Medium)
        self._meta_font = make_font(FontSize.CAPTION)
        self._pill_font = make_font(11, QFont.Weight.DemiBold)
        self.setToolTip(spec.tooltip)
        self.setAccessibleName(f"{spec.status.label}: {spec.title}")

    def sizeHint(self) -> QSize:
        return QSize(560, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(260, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        spec = self.spec
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(rect, 12.0)
        if self.hover > 0.0:
            painter.fillPath(path, qcolor("#FFFFFF", 0.04 * self.hover))
        color = STATUS_COLORS[spec.status]
        height = rect.height()
        self._icon.paint(painter, QRectF(14.0, height / 2 - 10.0, 20.0, 20.0), QColor(color))

        right = rect.right() - 14.0
        chevron = QRectF(right - 16.0, height / 2 - 8.0, 16.0, 16.0)
        painter.save()
        painter.translate(chevron.center())
        painter.rotate(180.0 if self.expanded else 0.0)
        painter.translate(-chevron.center())
        self._chevron.paint(
            painter, chevron, blend(QColor(Colors.TEXT_MUTED), QColor(Colors.TEXT), self.hover)
        )
        painter.restore()
        right = chevron.left() - 12.0
        painter.setFont(self._pill_font)
        metrics = painter.fontMetrics()
        pills: list[tuple[str, str]] = []
        if rect.width() >= 420:
            pills.append((spec.status.label, color))
        if spec.status.is_problem and rect.width() >= 520:
            pills.append((spec.severity.label, SEVERITY_COLORS[spec.severity]))
        if rect.width() >= 680:
            pills.extend((badge, NEUTRAL_COLOR) for badge in spec.badges)
        for text, pill_color in pills:
            width = metrics.horizontalAdvance(text) + 20.0
            pill = QRectF(right - width, height / 2 - 11.0, width, 22.0)
            paint_pill(painter, pill, text, pill_color, self._pill_font)
            right = pill.left() - 8.0

        text_left = 46.0
        text_width = max(0.0, right - text_left - 6.0)
        painter.setFont(self._title_font)
        painter.setPen(QColor(Colors.TEXT))
        title = painter.fontMetrics().elidedText(
            spec.title, Qt.TextElideMode.ElideRight, int(text_width)
        )
        painter.drawText(
            QRectF(text_left, height / 2 - 21.0, text_width, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
            title,
        )
        painter.setFont(self._meta_font)
        painter.setPen(QColor(Colors.TEXT_MUTED))
        meta = painter.fontMetrics().elidedText(
            spec.meta, Qt.TextElideMode.ElideRight, int(text_width)
        )
        painter.drawText(
            QRectF(text_left, height / 2 + 2.0, text_width, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            meta,
        )
        self.paint_focus_ring(painter, rect, 12.0)


class ExpandableItem(QFrame):
    """Wiersz listy wyników: nagłówek i szczegóły budowane przy pierwszym rozwinięciu."""

    toggled = Signal(bool)

    def __init__(self, spec: HeaderSpec, search_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RuleItem")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = ResultHeader(spec)
        self.header.clicked.connect(self.toggle)
        layout.addWidget(self.header)
        self.details: QWidget | None = None
        self._search_text = search_text.lower()

    def matches(self, text: str) -> bool:
        return not text or text in self._search_text

    @property
    def expanded(self) -> bool:
        return self.header.expanded

    def toggle(self) -> None:
        self.set_expanded(not self.expanded)

    def set_expanded(self, expanded: bool) -> None:
        if expanded == self.expanded:
            return
        if expanded and self.details is None:
            self.details = self.build_details()
            layout = self.layout()
            if layout is not None:
                layout.addWidget(self.details)
        if self.details is not None:
            self.details.setVisible(expanded)
        self.header.expanded = expanded
        self.header.update()
        self.setProperty("expanded", expanded)
        self.style().unpolish(self)
        self.style().polish(self)
        self.toggled.emit(expanded)

    def build_details(self) -> QWidget:
        raise NotImplementedError


def wcag_impact_text(criteria: Sequence[str], impact: str) -> str:
    """Opis kryteriów WCAG i wpływu podanych przez narzędzie (np. axe-core)."""
    parts = []
    if criteria:
        parts.append("WCAG " + ", ".join(wcag.criterion_label(c) for c in criteria))
    parsed = Impact.parse(impact) if impact else None
    if parsed is not None:
        parts.append(f"wpływ według axe-core: {parsed.label.lower()} ({parsed.value})")
    return " · ".join(parts)


def extra_text(extra: Sequence[tuple[str, str]]) -> str:
    return " · ".join(f"{name}: {value}" for name, value in extra)


def _details_column() -> tuple[QWidget, QVBoxLayout]:
    details = QWidget()
    column = QVBoxLayout(details)
    column.setContentsMargins(46, 0, 18, 18)
    column.setSpacing(6)
    return details, column


class RuleItem(ExpandableItem):
    """Reguła na liście wyników strony; szczegóły: opis, zalecenie, fragmenty HTML."""

    def __init__(self, result: RuleResult, parent: QWidget | None = None) -> None:
        meta = [result.subcategory or result.category.label]
        if result.confidence:
            meta.append(f"confidence: {result.confidence}")
        if result.status.is_problem:
            meta.append(f"ważność: {result.severity.label.lower()}")
        meta.append(result.message)
        spec = HeaderSpec(
            result.status,
            result.severity,
            result.title,
            " · ".join(meta),
            f"{result.title}\n{result.message}\n(kliknij, aby zobaczyć szczegóły)",
        )
        search = " ".join(
            (
                result.title,
                result.message,
                result.description,
                result.rule_id,
                result.category.label,
                result.subcategory,
            )
        )
        super().__init__(spec, search, parent)
        self.result = result

    def build_details(self) -> QWidget:
        result = self.result
        details, column = _details_column()
        column.addWidget(plain_label(result.message, "body", selectable=True))
        standards = wcag_impact_text(result.wcag, result.impact)
        if standards:
            column.addWidget(plain_label(standards, "caption", selectable=True))
        if result.confidence:
            column.addWidget(
                plain_label(f"Confidence: {result.confidence}", "caption", selectable=True)
            )
        column.addSpacing(6)
        column.addWidget(plain_label("Na czym polega sprawdzenie", "field-label"))
        column.addWidget(plain_label(result.description, "secondary"))
        if result.recommendation and result.status is not RuleStatus.PASS:
            column.addSpacing(6)
            column.addWidget(plain_label("Zalecenie", "field-label"))
            column.addWidget(plain_label(result.recommendation, "recommendation", selectable=True))
        if result.occurrences:
            column.addSpacing(6)
            shown = len(result.occurrences)
            title = f"Fragmenty HTML ({shown}"
            title += f" z {result.count})" if result.count > shown else ")"
            column.addWidget(plain_label(title, "field-label"))
            for occurrence in result.occurrences:
                meta = []
                if occurrence.line:
                    meta.append(f"wiersz {occurrence.line}")
                if occurrence.note:
                    meta.append(occurrence.note)
                if meta:
                    column.addWidget(plain_label(" · ".join(meta), "caption"))
                if occurrence.selector:
                    column.addWidget(
                        plain_label(f"Selektor: {occurrence.selector}", "caption", selectable=True)
                    )
                column.addWidget(plain_label(occurrence.snippet, "code", selectable=True))
                if occurrence.extra:
                    column.addWidget(
                        plain_label(extra_text(occurrence.extra), "caption", selectable=True)
                    )
        if result.details:
            column.addSpacing(6)
            column.addWidget(plain_label("Szczegóły techniczne", "field-label"))
            for key, value in result.details.items():
                text = f"{key}: {_format_detail(value)}"
                column.addWidget(plain_label(text, "caption", selectable=True))
        column.addWidget(
            plain_label(
                f"{result.category.label} › {result.subcategory} · źródło: "
                f"{result.source.label} · reguła: {result.rule_id}",
                "caption",
            )
        )
        return details


class IssueItem(ExpandableItem):
    """Problem witryny: zakres, liczba stron; szczegóły z dowodami i listą adresów."""

    open_url = Signal(str)
    MAX_ROWS = 500

    def __init__(self, issue: Issue, parent: QWidget | None = None) -> None:
        count = issue.affected_url_count
        badges = tuple(
            part
            for part in (
                issue.scope.label,
                pages_badge(count),
                f"confidence: {issue.confidence}" if issue.confidence else "",
            )
            if part
        )
        meta = f"{issue.category.label} › {issue.subcategory} · {issue.message}"
        spec = HeaderSpec(
            issue.status,
            issue.severity,
            issue.title,
            meta,
            f"{issue.title}\n{issue.message}\n(kliknij, aby zobaczyć adresy i dowody)",
            badges,
        )
        search = " ".join(
            (
                issue.title,
                issue.message,
                issue.description,
                issue.rule_id,
                issue.subcategory,
                issue.category.label,
                " ".join(issue.affected_urls[:2000]),
            )
        )
        super().__init__(spec, search, parent)
        self.issue = issue

    def build_details(self) -> QWidget:
        issue = self.issue
        details, column = _details_column()
        column.addWidget(plain_label(issue.message, "body", selectable=True))
        standards = wcag_impact_text(issue.wcag, issue.impact)
        if standards:
            column.addWidget(plain_label(standards, "caption", selectable=True))
        if issue.confidence:
            column.addWidget(
                plain_label(f"Confidence: {issue.confidence}", "caption", selectable=True)
            )
        column.addSpacing(6)
        column.addWidget(plain_label("Na czym polega sprawdzenie", "field-label"))
        column.addWidget(plain_label(issue.description, "secondary"))
        if issue.recommendation and issue.is_problem:
            column.addSpacing(6)
            column.addWidget(plain_label("Zalecenie", "field-label"))
            column.addWidget(plain_label(issue.recommendation, "recommendation", selectable=True))
        column.addSpacing(6)
        header = (
            f"Dotknięte adresy i dowody ({pages_badge(issue.affected_url_count)}, "
            f"{issue.occurrence_count} "
            f"{plural_pl(issue.occurrence_count, 'wystąpienie', 'wystąpienia', 'wystąpień')})"
        )
        column.addWidget(plain_label(header, "field-label"))
        shown = issue.evidence[: self.MAX_ROWS]
        with_selector = any(evidence.selector for evidence in shown)
        rows = [
            TableRow(
                cells=(
                    (evidence.url, evidence.selector or "–", evidence.detail)
                    if with_selector
                    else (evidence.url, evidence.detail)
                ),
                tooltip="\n".join(
                    part
                    for part in (
                        evidence.url,
                        evidence.selector,
                        evidence.detail,
                        evidence.snippet,
                        extra_text(evidence.extra),
                        f"wiersz {evidence.line}" if evidence.line else "",
                        "Dwuklik otwiera szczegóły strony.",
                    )
                    if part
                ),
                payload=evidence.url,
            )
            for evidence in shown
        ]
        columns = [TableColumn("Adres", 300, elide=Qt.TextElideMode.ElideMiddle, primary=True)]
        if with_selector:
            columns.append(
                TableColumn("Element (selektor)", 220, elide=Qt.TextElideMode.ElideMiddle)
            )
        columns.append(TableColumn("Dowód"))
        table = DataTable(columns)
        table.set_rows(rows)
        table.activated_payload.connect(self._emit_url)
        column.addWidget(table)
        self.evidence_table = table
        if any(evidence.snippet or evidence.extra for evidence in shown):
            column.addWidget(plain_label("Wybrany element (HTML i dane)", "field-label"))
            self.preview = plain_label("", "code", selectable=True)
            column.addWidget(self.preview)
            self.preview_extra = plain_label("", "caption", selectable=True)
            column.addWidget(self.preview_extra)
            self._show_evidence(shown[0])
            selection = table.selectionModel()
            selection.currentRowChanged.connect(
                lambda current, _previous: self._on_row(current.row(), shown)
            )
        hidden = len(issue.evidence) - len(rows)
        if hidden > 0:
            column.addWidget(plain_label(f"… oraz {hidden} kolejnych dowodów.", "caption"))
        column.addWidget(
            plain_label(
                f"{issue.category.label} › {issue.subcategory} · zakres: {issue.scope.label} · "
                f"źródło: {issue.source.label} · reguła: {issue.rule_id}",
                "caption",
            )
        )
        return details

    def _emit_url(self, payload: object) -> None:
        if isinstance(payload, str):
            self.open_url.emit(payload)

    def _on_row(self, row: int, shown: Sequence[Evidence]) -> None:
        if row < 0:
            return
        source = self.evidence_table.proxy.mapToSource(self.evidence_table.proxy.index(row, 0))
        if 0 <= source.row() < len(shown):
            self._show_evidence(shown[source.row()])

    def _show_evidence(self, evidence: Evidence) -> None:
        self.preview.setText(evidence.snippet or "(brak fragmentu HTML)")
        details = [f"Selektor: {evidence.selector}"] if evidence.selector else []
        if evidence.extra:
            details.append(extra_text(evidence.extra))
        details.append(evidence.url)
        self.preview_extra.setText(" · ".join(details))


def pages_badge(count: int) -> str:
    return f"{count} {plural_pl(count, 'adres', 'adresy', 'adresów')}"


class MiniStat(Card):
    """Mały kafelek: nazwa i liczba (zabarwiona, gdy wskazuje problem)."""

    def __init__(self, label: str, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=16, spacing=2)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.body.addWidget(make_label(label, "stat-label", wrap=True))
        self.value_label = make_label("0", "mini-value")
        self.body.addWidget(self.value_label)
        if tooltip:
            self.setToolTip(tooltip)

    def set_value(self, value: str, *, tone: str = "") -> None:
        self.value_label.setText(value)
        self.value_label.setProperty("tone", tone)
        self.value_label.style().unpolish(self.value_label)
        self.value_label.style().polish(self.value_label)


def plain_label(text: str, role: str, *, selectable: bool = False) -> QLabel:
    """Zawijana etykieta z tekstem zwykłym – treść reguł zawiera znaczniki HTML (np. <img>),
    które nie mogą być interpretowane jako formatowanie."""
    label = make_label(text, role, wrap=True, selectable=selectable)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _format_detail(value: object) -> str:
    if isinstance(value, bool):
        return "tak" if value else "nie"
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [str(item) for item in value]
        return ", ".join(items) if items else "–"
    return str(value)


def clear_layout(layout: QLayout) -> None:
    """Usuwa wszystkie elementy układu (widżety są niszczone, zagnieżdżone układy czyszczone)."""
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        child = item.layout()
        if child is not None:
            clear_layout(child)


class TabPages(QWidget):
    """Strony zakładek, z których widoczna jest tylko bieżąca.

    Zastępuje QStackedWidget tam, gdzie zakładki mają wysokość dopasowaną do treści: układ
    stosu liczy wysokość z ``heightForWidth`` wszystkich stron (także ukrytych), więc po
    przejściu na krótszą zakładkę zostawało puste miejsce. Ukryte widżety nie wpływają na układ.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._pages: list[QWidget] = []
        self._current = -1

    def addWidget(self, page: QWidget) -> None:  # noqa: N802 (jak w QStackedWidget)
        page.setVisible(not self._pages)
        self._layout.addWidget(page)
        self._pages.append(page)
        if self._current < 0:
            self._current = 0

    def count(self) -> int:
        return len(self._pages)

    def widget(self, index: int) -> QWidget | None:
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentIndex(self) -> int:  # noqa: N802
        return self._current

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        for position, page in enumerate(self._pages):
            page.setVisible(position == index)
        self._current = index


class TileGrid(QWidget):
    """Kafelki w siatce, której liczba kolumn zależy od szerokości (``set_columns``)."""

    def __init__(self, tiles: Sequence[QWidget], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tiles = tuple(tiles)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(Spacing.GAP)
        self.columns = 0
        self.set_columns(len(self.tiles))

    def set_columns(self, columns: int) -> None:
        columns = max(1, min(columns, len(self.tiles)))
        if columns == self.columns:
            return
        for tile in self.tiles:
            self._grid.removeWidget(tile)
        for column in range(len(self.tiles)):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        for index, tile in enumerate(self.tiles):
            self._grid.addWidget(tile, index // columns, index % columns)
        self.columns = columns
        self._grid.invalidate()
        self.updateGeometry()


class InfoGrid(QWidget):
    """Pary „etykieta – wartość” w dwóch albo czterech kolumnach (np. dane pobrania strony)."""

    def __init__(
        self, items: Sequence[tuple[str, str]], *, columns: int = 2, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        for index, (label, value) in enumerate(items):
            row, column = divmod(index, columns)
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(make_label(label, "caption"))
            value_label = ElidedLabel(value, "info-value", elide=Qt.TextElideMode.ElideMiddle)
            value_label.setTextFormat(Qt.TextFormat.PlainText)
            cell.addWidget(value_label)
            grid.addLayout(cell, row, column)
        for column in range(columns):
            grid.setColumnStretch(column, 1)
