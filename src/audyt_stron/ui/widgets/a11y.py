"""Widżety sekcji Dostępność (Etap 9): podsumowanie axe-core, podział według wpływu i WCAG,
problemy według podstron i lista aspektów wymagających ręcznej weryfikacji."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from audyt_stron.core.a11y import wcag
from audyt_stron.core.a11y.manual import MANUAL_STATUS
from audyt_stron.core.a11y.models import (
    AccessibilityResult,
    Impact,
    ManualCheck,
    SiteAccessibility,
    WcagCount,
)
from audyt_stron.core.text import plural_pl
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import (
    NEUTRAL_COLOR,
    BreakdownBar,
    MiniStat,
    TileGrid,
    clear_layout,
    plain_label,
)
from audyt_stron.ui.widgets.surfaces import IconBadge, SectionHeader
from audyt_stron.ui.widgets.table import DataTable, TableColumn, TableRow

IMPACT_COLORS = {
    Impact.CRITICAL: Colors.DANGER,
    Impact.SERIOUS: "#E8875A",
    Impact.MODERATE: Colors.WARNING,
    Impact.MINOR: "#7FA7C9",
}
MAX_WCAG_BARS = 14


def _count(value: int, one: str, few: str, many: str) -> str:
    return f"{value} {plural_pl(value, one, few, many)}"


def impact_bars(counts: dict[Impact, int], caption: str = "reguły") -> list[BreakdownBar]:
    largest = max(counts.values(), default=0) or 1
    bars = []
    for impact in sorted(Impact, key=lambda i: -i.rank):
        value = counts.get(impact, 0)
        bars.append(
            BreakdownBar(
                f"{impact.label} ({impact.value})",
                [(value, IMPACT_COLORS[impact])],
                f"{value} {caption}",
                scale=largest,
            )
        )
    return bars


def wcag_bars(counts: Sequence[WcagCount]) -> list[BreakdownBar]:
    largest = max((count.elements for count in counts), default=0) or 1
    bars = []
    for count in counts[:MAX_WCAG_BARS]:
        label = f"{count.criterion} {count.name}" if count.criterion else count.name
        level = f" ({count.level})" if count.level else ""
        bars.append(
            BreakdownBar(
                label + level,
                [(count.elements, Colors.ACCENT_BLUE if count.criterion else NEUTRAL_COLOR)],
                f"{_count(count.pages, 'strona', 'strony', 'stron')} · {count.elements} el.",
                scale=largest,
            )
        )
    return bars


class ManualCheckList(QWidget):
    """Aspekty do sprawdzenia przez człowieka – nie są wliczane do błędów."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self.checks: tuple[ManualCheck, ...] = ()

    def set_checks(self, checks: Sequence[ManualCheck]) -> None:
        clear_layout(self._layout)
        self.checks = tuple(checks)
        for check in checks:
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(
                IconBadge("help-circle", tone="warning", size=34, icon_size=16),
                0,
                Qt.AlignmentFlag.AlignTop,
            )
            texts = QVBoxLayout()
            texts.setSpacing(2)
            title = QHBoxLayout()
            title.addWidget(plain_label(check.title, "stat-label"), 1)
            title.addWidget(make_label(MANUAL_STATUS, "badge"), 0, Qt.AlignmentFlag.AlignTop)
            texts.addLayout(title)
            texts.addWidget(plain_label(check.description, "secondary"))
            meta = [check.reason] if check.reason else []
            if check.wcag:
                meta.append("WCAG " + ", ".join(wcag.criterion_label(c) for c in check.wcag))
            if meta:
                texts.addWidget(plain_label(" · ".join(meta), "caption"))
            row.addLayout(texts, 1)
            self._layout.addLayout(row)
        if not checks:
            self._layout.addWidget(make_label("Brak pozycji do weryfikacji.", "secondary"))


class AccessibilityPanel(QWidget):
    """Dostępność strony: wynik axe-core, podział według wpływu i WCAG, weryfikacja ręczna."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.summary = QVBoxLayout()
        self.summary.setSpacing(8)
        layout.addLayout(self.summary)
        layout.addWidget(
            SectionHeader(
                "Wymaga ręcznej weryfikacji",
                "Automatyczny audyt nie potwierdza tych aspektów – to nie są wykryte błędy",
            )
        )
        self.manual = ManualCheckList()
        layout.addWidget(self.manual)

    def set_result(self, result: AccessibilityResult | None) -> None:
        clear_layout(self.summary)
        if result is None:
            self.manual.set_checks(())
            return
        if not result.ok:
            label = make_label(f"⚠ {result.error}", "secondary", tone="warning", wrap=True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.summary.addWidget(label)
        else:
            elements = _count(result.violation_count, "element", "elementy", "elementów")
            duration = f"{result.duration_s:.1f}".replace(".", ",")
            self.summary.addWidget(
                plain_label(
                    f"axe-core {result.engine_version} na renderowanej stronie: naruszone reguły "
                    f"{len(result.violations)} ({elements}), spełnione {result.passes}, niepewne "
                    f"{len(result.incomplete)}, czas analizy {duration} s.",
                    "secondary",
                )
            )
            for bar in impact_bars(result.impact_counts()):
                self.summary.addWidget(bar)
            counts = _page_wcag(result)
            if counts:
                self.summary.addWidget(
                    SectionHeader("Problemy według WCAG", "Kryteria podane przez axe-core")
                )
                for bar in wcag_bars(counts):
                    self.summary.addWidget(bar)
            if result.replaced_rules:
                self.summary.addWidget(
                    plain_label(
                        "Reguły HTML zastąpione wynikami axe-core (bez dublowania): "
                        + ", ".join(result.replaced_rules)
                        + ".",
                        "caption",
                    )
                )
        self.manual.set_checks(result.manual_checks)


def _page_wcag(result: AccessibilityResult) -> list[WcagCount]:
    counts: dict[str, WcagCount] = {}
    for rule in result.violations:
        for criterion in wcag.criteria(rule.tags) or ("",):
            current = counts.get(criterion)
            counts[criterion] = WcagCount(
                criterion=criterion,
                name=wcag.criterion_name(criterion) if criterion else wcag.BEST_PRACTICE,
                level=wcag.level(rule.tags) if criterion else "",
                rules=(current.rules if current else 0) + 1,
                pages=1,
                elements=(current.elements if current else 0) + rule.node_count,
            )
    return sorted(
        counts.values(),
        key=lambda c: (c.criterion == "", [int(p) for p in c.criterion.split(".") if p]),
    )


class SiteAccessibilityPanel(QWidget):
    """Dostępność witryny: strony bez problemów, z problemami krytycznymi, podział według wpływu
    i WCAG, tabela stron oraz zbiorcza lista ręcznej weryfikacji."""

    open_url = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.notes = QVBoxLayout()
        self.notes.setSpacing(4)
        layout.addLayout(self.notes)
        self.stats = {
            key: MiniStat(label, tooltip)
            for key, label, tooltip in (
                ("analysed", "Zbadane strony", "Strony przeanalizowane przez axe-core"),
                ("clean", "Bez problemów", "Strony bez naruszeń wykrywanych automatycznie"),
                ("critical", "Z krytycznymi", "Strony z naruszeniem o wpływie „critical”"),
                ("violations", "Naruszenia", "Naruszone reguły na wszystkich stronach"),
                ("elements", "Elementy", "Elementy naruszające reguły"),
                ("review", "Niepewne", "Wyniki axe-core wymagające weryfikacji ręcznej"),
            )
        }
        self.grid = TileGrid(list(self.stats.values()))
        layout.addWidget(self.grid)
        self.bars = QVBoxLayout()
        self.bars.setSpacing(4)
        layout.addLayout(self.bars)
        layout.addWidget(
            SectionHeader("Problemy według podstron", "Dwuklik otwiera szczegóły strony")
        )
        self.table = DataTable(
            (
                TableColumn("Adres", elide=Qt.TextElideMode.ElideMiddle, primary=True),
                TableColumn("Reguły", 90),
                TableColumn("Elementy", 100),
                TableColumn("Krytyczne", 110),
            )
        )
        self.table.activated_payload.connect(self._emit)
        layout.addWidget(self.table)
        layout.addWidget(
            SectionHeader(
                "Wymaga ręcznej weryfikacji",
                "Aspekty, których automatyczny audyt nie potwierdza – to nie są wykryte błędy",
            )
        )
        self.manual = ManualCheckList()
        layout.addWidget(self.manual)

    def set_columns(self, columns: int) -> None:
        self.grid.set_columns(columns)

    def set_summary(
        self,
        summary: SiteAccessibility | None,
        critical_pages: set[str] | None = None,
    ) -> None:
        clear_layout(self.notes)
        clear_layout(self.bars)
        critical_pages = critical_pages or set()
        if summary is None:
            self.notes.addWidget(
                plain_label(
                    "Analiza axe-core nie była wykonywana (obszar Dostępność albo axe-core "
                    "wyłączony w ustawieniach audytu). Poniżej wyniki reguł HTML.",
                    "secondary",
                )
            )
            for stat in self.stats.values():
                stat.set_value("–")
            self.table.set_rows([])
            self.manual.set_checks(())
            return
        texts = []
        if summary.tool_error:
            texts.append(("warning", summary.tool_error))
        if summary.selection_note:
            texts.append(("", summary.selection_note))
        texts.append(
            (
                "",
                f"{summary.engine} na renderowanym DOM; automatyczna analiza wykrywa tylko część "
                "problemów dostępności.",
            )
        )
        for tone, text in texts:
            label = make_label(
                ("⚠ " if tone else "") + text, "caption", tone=tone or None, wrap=True
            )
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.notes.addWidget(label)
        values = {
            "analysed": (summary.analysed, ""),
            "clean": (
                summary.pages_without_issues,
                "positive" if summary.pages_without_issues else "",
            ),
            "critical": (
                summary.pages_with_critical,
                "negative" if summary.pages_with_critical else "",
            ),
            "violations": (summary.violations, "negative" if summary.violations else ""),
            "elements": (summary.elements, ""),
            "review": (summary.needs_review, "warning" if summary.needs_review else ""),
        }
        for key, (value, tone) in values.items():
            self.stats[key].set_value(str(value), tone=tone)
        self.bars.addWidget(
            SectionHeader(
                "Podział według wpływu (axe-core)", "Liczba naruszonych reguł na stronach"
            )
        )
        counts = {impact: summary.impact_counts.get(impact.value, 0) for impact in Impact}
        for bar in impact_bars(counts):
            self.bars.addWidget(bar)
        if summary.by_wcag:
            self.bars.addWidget(
                SectionHeader(
                    "Problemy według WCAG", "Kryteria przypisane przez axe-core (bez zgadywania)"
                )
            )
            for bar in wcag_bars(summary.by_wcag):
                self.bars.addWidget(bar)
        self.table.set_rows(
            [
                TableRow(
                    cells=(
                        url,
                        str(rules),
                        str(elements),
                        "tak" if url in critical_pages else "nie",
                    ),
                    sort_keys=(url, rules, elements, url in critical_pages),
                    colors=(
                        None,
                        Colors.DANGER if rules else Colors.SUCCESS,
                        None,
                        Colors.DANGER if url in critical_pages else None,
                    ),
                    tooltip=f"{url}\nNaruszone reguły: {rules}, elementy: {elements}",
                    payload=url,
                )
                for url, rules, elements in summary.by_page
            ]
        )
        self.manual.set_checks(summary.manual_checks)

    def _emit(self, payload: object) -> None:
        if isinstance(payload, str):
            self.open_url.emit(payload)
