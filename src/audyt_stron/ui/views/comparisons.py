"""Wybór snapshotów i prezentacja deterministycznego porównania before/after."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QComboBox, QLabel, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.comparison import ChangeState, ComparisonResult, compare_snapshots
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import SnapshotSummary
from audyt_stron.core.models import AuditKind
from audyt_stron.ui.formatting import format_full_datetime
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.widgets.ai import AIStatusPanel
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import MiniStat, TileGrid
from audyt_stron.ui.widgets.surfaces import Card, SectionHeader


class ComparisonsView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.result: ComparisonResult | None = None
        self.selector = Card(padding=20, spacing=12)
        self.selector.body.addWidget(
            SectionHeader(
                "Porównaj dwa audyty",
                "Domyślnie wybierane są dwa najnowsze snapshoty tej samej witryny",
            )
        )
        self.choose = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.choose.setSpacing(10)
        self.domain = QComboBox()
        self.before = QComboBox()
        self.after = QComboBox()
        self.compare = Button("Porównaj", variant="primary", icon="compare")
        for combo in (self.domain, self.before, self.after):
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.choose.addWidget(self._field("Witryna", self.domain), 1)
        self.choose.addWidget(self._field("BEFORE", self.before), 2)
        self.choose.addWidget(self._field("AFTER", self.after), 2)
        self.choose.addWidget(self.compare, 0, Qt.AlignmentFlag.AlignBottom)
        self.selector.body.addLayout(self.choose)
        self.warning = make_label("", "secondary", wrap=True, tone="warning")
        self.warning.hide()
        self.selector.body.addWidget(self.warning)
        self.content.addWidget(self.selector)

        self.score_stats = {
            "before": MiniStat("BEFORE score"),
            "after": MiniStat("AFTER score"),
            "delta": MiniStat("Zmiana"),
            "resolved": MiniStat("Resolved"),
            "new": MiniStat("New"),
            "improved": MiniStat("Improved"),
            "worsened": MiniStat("Worsened"),
        }
        self.score_grid = TileGrid(list(self.score_stats.values()))
        score_card = Card(padding=20)
        score_card.body.addWidget(SectionHeader("Zmiana netto"))
        score_card.body.addWidget(self.score_grid)
        self.summary_text = make_label("", "secondary", wrap=True, selectable=True)
        score_card.body.addWidget(self.summary_text)
        self.content.addWidget(score_card)
        # Etap 21: analiza AI porównania – tylko na jawne polecenie (zapis przy audycie AFTER).
        self.ai_panel = AIStatusPanel(context.ai, context.navigate)
        self.ai_panel.hide()
        self.content.addWidget(self.ai_panel)

        self.category_card, self.category_text = self._text_card("Wyniki kategorii")
        self.content.addWidget(self.category_card)
        self.highlights = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.improvements_card, self.improvements_text = self._text_card("Top Improvements")
        self.regressions_card, self.regressions_text = self._text_card("Top Regressions")
        self.highlights.addWidget(self.improvements_card, 1)
        self.highlights.addWidget(self.regressions_card, 1)
        self.content.addLayout(self.highlights)

        self.detail_labels: dict[str, QLabel] = {}
        for key, title in (
            ("priority", "Priority changes i statusy problemów"),
            ("performance", "Performance comparison"),
            ("accessibility", "Accessibility comparison"),
            ("ux", "UX comparison"),
            ("pages", "Page changes"),
            ("structure", "Struktura witryny"),
            ("coverage", "Coverage differences"),
        ):
            card, label = self._text_card(title)
            self.detail_labels[key] = label
            self.content.addWidget(card)
        self.content.addStretch(1)

        self.domain.currentIndexChanged.connect(self._domain_changed)
        self.compare.clicked.connect(lambda _checked=False: self.run_comparison())
        self.refresh()

    @staticmethod
    def _field(label: str, widget: QWidget) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(make_label(label, "caption"))
        layout.addWidget(widget)
        return host

    @staticmethod
    def _text_card(title: str) -> tuple[Card, QLabel]:
        card = Card(padding=20, spacing=10)
        card.body.addWidget(SectionHeader(title))
        label = make_label("Brak porównania.", "secondary", wrap=True, selectable=True)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        label.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(label)
        return card, label

    def create_header_actions(self) -> list[QWidget]:
        history = Button("Historia", icon="history")
        history.clicked.connect(lambda _checked=False: self.context.navigate("history"))
        report = Button("Raport", icon="reports", tooltip="Raport porównawczy HTML/PDF")
        report.clicked.connect(lambda _checked=False: self.open_report())
        return [history, report]

    def open_report(self) -> None:
        """Raport porównawczy z gotowego wyniku – bez ponownego porównywania."""
        if self.result is None:
            self.context.notify("Najpierw porównaj dwa audyty.", "info")
            return
        self.context.navigate(
            "reports",
            source="comparison",
            before_id=self.result.before.audit_id,
            after_id=self.result.after.audit_id,
            comparison=self.result,
        )

    def activate(self, **params: object) -> None:
        self.refresh()
        before_id = params.get("before_id")
        after_id = params.get("after_id")
        selected_id = params.get("selected_id")
        if isinstance(after_id, str):
            self._select_pair(before_id if isinstance(before_id, str) else "", after_id)
        elif isinstance(selected_id, str):
            self._select_snapshot(selected_id)

    def refresh(self) -> None:
        current_domain = self.domain.currentData()
        self.domain.blockSignals(True)
        self.domain.clear()
        if self.context.history is not None:
            for domain in self.context.history.domains():
                self.domain.addItem(domain, domain)
        if self.domain.count() == 0:
            self.domain.addItem("Brak zapisanych witryn", "")
        index = self.domain.findData(current_domain)
        self.domain.setCurrentIndex(index if index >= 0 else 0)
        self.domain.blockSignals(False)
        self._domain_changed()

    def _domain_changed(self) -> None:
        domain = str(self.domain.currentData() or "")
        rows = self.context.history.list() if self.context.history is not None else ()
        matching = [item for item in reversed(rows) if not domain or item.group_key == domain]
        for combo in (self.before, self.after):
            combo.blockSignals(True)
            combo.clear()
            for item in matching:
                combo.addItem(self._summary_label(item), item.audit_id)
            combo.blockSignals(False)
        if len(matching) >= 2:
            self.before.setCurrentIndex(len(matching) - 2)
            self.after.setCurrentIndex(len(matching) - 1)
        self.compare.setEnabled(len(matching) >= 2)

    @staticmethod
    def _summary_label(item: SnapshotSummary) -> str:
        score = "—" if item.overall_score is None else str(item.overall_score)
        try:
            kind = AuditKind(item.audit_kind).label  # „Witryna” zamiast wartości „site”
        except ValueError:
            kind = item.audit_kind
        return f"{format_full_datetime(item.finished_at)} · {score}/100 · {kind}"

    def _select_pair(self, before_id: str, after_id: str) -> None:
        if self.context.history is None:
            return
        try:
            after = self.context.history.get(after_id)
        except HistoryError as exc:
            self.context.notify(str(exc), "error")
            return
        if after is not None:
            index = self.domain.findData(after.domain or after.site_name or after.target)
            if index >= 0:
                self.domain.setCurrentIndex(index)
        for combo, audit_id in ((self.before, before_id), (self.after, after_id)):
            index = combo.findData(audit_id)
            if index >= 0:
                combo.setCurrentIndex(index)
        if self.before.currentData() and self.after.currentData():
            self.run_comparison()

    def _select_snapshot(self, audit_id: str) -> None:
        if self.context.history is None:
            return
        try:
            selected = self.context.history.get(audit_id)
            previous = self.context.history.previous(audit_id)
        except HistoryError as exc:
            self.context.notify(str(exc), "error")
            return
        if selected is None:
            return
        index = self.domain.findData(selected.domain or selected.site_name or selected.target)
        if index >= 0:
            self.domain.setCurrentIndex(index)
        after_index = self.after.findData(audit_id)
        if after_index >= 0:
            self.after.setCurrentIndex(after_index)
        if previous is not None:
            before_index = self.before.findData(previous.audit_id)
            if before_index >= 0:
                self.before.setCurrentIndex(before_index)
                self.run_comparison()

    def run_comparison(self) -> None:
        if self.context.history is None:
            return
        before_id, after_id = self.before.currentData(), self.after.currentData()
        if not isinstance(before_id, str) or not isinstance(after_id, str):
            return
        if before_id == after_id:
            self.context.notify("Wybierz dwa różne audyty.", "warning")
            return
        try:
            before = self.context.history.get(before_id)
            after = self.context.history.get(after_id)
        except HistoryError as exc:
            self.context.notify(str(exc), "error")
            return
        if before is None or after is None:
            self.context.notify("Nie znaleziono jednego ze snapshotów.", "error")
            return
        self.set_result(compare_snapshots(before, after))

    def set_result(self, result: ComparisonResult) -> None:
        self.result = result
        self.ai_panel.bind(result.after, comparison=result)
        self.warning.setText(result.domain_warning)
        self.warning.setVisible(bool(result.domain_warning))
        self.score_stats["before"].set_value(self._score(result.overall.before))
        self.score_stats["after"].set_value(self._score(result.overall.after))
        delta = result.overall.delta
        self.score_stats["delta"].set_value("—" if delta is None else f"{delta:+d}")
        for key, state in (
            ("resolved", ChangeState.RESOLVED),
            ("new", ChangeState.NEW),
            ("improved", ChangeState.IMPROVED),
            ("worsened", ChangeState.WORSENED),
        ):
            self.score_stats[key].set_value(str(result.count(state)))
        self.summary_text.setText(result.summary)
        self.category_text.setText(
            "\n".join(
                f"{item.label}: {self._score(item.before)} → {self._score(item.after)}"
                + (
                    f" ({item.delta:+d})"
                    if item.delta is not None
                    else " · brak porównywalnych danych"
                )
                for item in result.categories
            )
        )
        self.improvements_text.setText(
            "\n".join(f"{item.title}: {item.detail}" for item in result.top_improvements)
            or "Brak istotnych popraw."
        )
        self.regressions_text.setText(
            "\n".join(f"{item.title}: {item.detail}" for item in result.top_regressions)
            or "Brak istotnych regresji."
        )
        self.detail_labels["priority"].setText(
            "\n".join(
                f"{item.state.label} · {item.finding.priority.upper()} · {item.finding.title} · "
                f"severity {item.finding.severity} · {item.occurrences_delta:+d} wyst. · "
                f"{item.affected_urls_delta:+d} URL"
                for item in result.findings
            )
            or "Brak problemów."
        )
        self.detail_labels["performance"].setText(
            "\n".join(
                f"{item.label} {item.mode}: {self._number(item.before)} → "
                f"{self._number(item.after)} {item.unit} · "
                f"{item.state.label} · tolerancja {item.tolerance:g}"
                for item in result.performance
            )
            or "Brak wspólnych danych Performance."
        )
        self.detail_labels["accessibility"].setText(self._counter_lines(result.accessibility))
        self.detail_labels["ux"].setText(self._counter_lines(result.ux))
        self.detail_labels["structure"].setText(self._counter_lines(result.structure))
        self.detail_labels["coverage"].setText(self._counter_lines(result.coverage))
        self.detail_labels["pages"].setText(
            "\n".join(
                f"{item.state.label} · {item.after_url or item.before_url} · "
                f"score {self._score(item.before_score)} → {self._score(item.after_score)} · "
                f"HTTP {item.before_status or '—'} → {item.after_status or '—'}"
                for item in result.pages
            )
            or "Brak zmian podstron."
        )

    @staticmethod
    def _score(value: int | None) -> str:
        return "—" if value is None else f"{value}/100"

    @staticmethod
    def _number(value: float | None) -> str:
        return "—" if value is None else f"{value:g}"

    @staticmethod
    def _counter_lines(items: tuple[object, ...]) -> str:
        lines = []
        for item in items:
            key = getattr(item, "label", "")
            before = getattr(item, "before", None)
            after = getattr(item, "after", None)
            delta = getattr(item, "delta", None)
            lines.append(
                f"{key}: {before if before is not None else '—'} → "
                f"{after if after is not None else '—'}"
                + (f" ({delta:+g})" if delta is not None else " · brak porównywalnych danych")
            )
        return "\n".join(lines) or "Brak danych."

    def on_content_width_changed(self, width: int) -> None:
        self.ai_panel.arrange(width)
        self.choose.setDirection(
            QBoxLayout.Direction.LeftToRight if width >= 850 else QBoxLayout.Direction.TopToBottom
        )
        self.score_grid.set_columns(7 if width >= 1080 else 4 if width >= 760 else 2)
        self.highlights.setDirection(
            QBoxLayout.Direction.LeftToRight if width >= 820 else QBoxLayout.Direction.TopToBottom
        )
