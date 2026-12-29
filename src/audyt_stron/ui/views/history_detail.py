"""Historyczny wynik tylko do odczytu, prezentowany bez ponownego przeliczania."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import AuditSnapshot, SnapshotFinding
from audyt_stron.ui.formatting import format_full_datetime
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.widgets.ai import AIStatusPanel
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import MiniStat, TileGrid
from audyt_stron.ui.widgets.score import ScoreRing
from audyt_stron.ui.widgets.surfaces import Card, SectionHeader


class HistoricalAuditView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.snapshot: AuditSnapshot | None = None
        self.summary_card = Card(padding=24, spacing=14)
        top = QHBoxLayout()
        self.score_ring = ScoreRing(132)
        top.addWidget(self.score_ring, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        self.title_label = make_label("Historyczny audyt", "summary-title", wrap=True)
        self.meta = make_label("", "caption", wrap=True, selectable=True)
        self.summary_text = make_label("", "secondary", wrap=True, selectable=True)
        texts.addWidget(self.title_label)
        texts.addWidget(self.meta)
        texts.addWidget(self.summary_text)
        top.addLayout(texts, 1)
        self.summary_card.body.addLayout(top)
        self.category_stats = {
            key: MiniStat(label)
            for key, label in (
                ("seo", "SEO"),
                ("technical", "Technical"),
                ("performance", "Performance"),
                ("accessibility", "Accessibility"),
                ("ux", "UX i konwersja"),
            )
        }
        self.category_grid = TileGrid(list(self.category_stats.values()))
        self.summary_card.body.addWidget(self.category_grid)
        self.content.addWidget(self.summary_card)
        # Etap 21: zapisana analiza AI – tylko odczyt; ponowienie na jawne polecenie.
        self.ai_panel = AIStatusPanel(context.ai, context.navigate)
        self.ai_panel.hide()
        self.content.addWidget(self.ai_panel)

        self.sections = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.top_card, self.top_text = self._text_card("Top problemy i priorytety")
        self.quick_card, self.quick_text = self._text_card("Quick Wins i mocne strony")
        self.sections.addWidget(self.top_card, 1)
        self.sections.addWidget(self.quick_card, 1)
        self.content.addLayout(self.sections)
        self.coverage_card, self.coverage_text = self._text_card("Coverage")
        self.content.addWidget(self.coverage_card)
        self.detail_cards: dict[str, tuple[Card, QLabel]] = {}
        for key, title in (
            ("seo", "SEO"),
            ("technical", "Technical"),
            ("performance", "Performance"),
            ("accessibility", "Accessibility"),
            ("ux", "UX i conversion"),
            ("manual", "Manual review"),
            ("trace", "Assessment trace i dane snapshotu"),
        ):
            card, label = self._text_card(title)
            self.detail_cards[key] = (card, label)
            self.content.addWidget(card)
        self.content.addStretch(1)

    @staticmethod
    def _text_card(title: str) -> tuple[Card, QLabel]:
        card = Card(padding=20, spacing=10)
        card.body.addWidget(SectionHeader(title))
        label = make_label("", "secondary", wrap=True, selectable=True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(label)
        return card, label

    def create_header_actions(self) -> list[QWidget]:
        history = Button("Wróć do historii", icon="arrow-left")
        history.clicked.connect(lambda _checked=False: self.context.navigate("history"))
        compare = Button("Porównaj", icon="compare")
        compare.clicked.connect(lambda _checked=False: self._compare())
        report = Button("Raport", icon="reports", tooltip="Raport HTML/PDF z tego snapshotu")
        report.clicked.connect(lambda _checked=False: self._report())
        return [history, compare, report]

    def activate(self, **params: object) -> None:
        audit_id = params.get("audit_id")
        if not isinstance(audit_id, str) or self.context.history is None:
            return
        try:
            snapshot = self.context.history.get(audit_id)
        except HistoryError as exc:
            self.context.notify(str(exc), "error")
            return
        if snapshot is None:
            self.context.notify("Nie znaleziono historycznego audytu.", "error")
            return
        self.set_snapshot(snapshot)

    def set_snapshot(self, snapshot: AuditSnapshot) -> None:
        self.snapshot = snapshot
        self.ai_panel.bind(snapshot)
        self.score_ring.set_score(snapshot.overall_score, snapshot.quality_label or None)
        self.title_label.setText(snapshot.site_name or snapshot.target)
        self.meta.setText(
            f"Tylko do odczytu · {format_full_datetime(snapshot.finished_at)} · "
            f"aplikacja {snapshot.app_version} · scoring {snapshot.scoring_version} · "
            f"schema {snapshot.schema_version}"
        )
        self.summary_text.setText(snapshot.summary_text)
        for category in snapshot.categories:
            stat = self.category_stats.get(category.key)
            if stat is not None:
                stat.set_value("Brak danych" if category.score is None else f"{category.score}/100")
        top = [
            self._finding_line(item)
            for item in snapshot.findings
            if item.rule_id in snapshot.top_problems
        ]
        self.top_text.setText("\n".join(top) or "Brak potwierdzonych problemów.")
        quick = [
            self._finding_line(item)
            for item in snapshot.findings
            if item.rule_id in snapshot.quick_wins
        ]
        strengths = [f"Mocna strona: {item}" for item in snapshot.strengths]
        self.quick_text.setText("\n".join((*quick, *strengths)) or "Brak danych.")
        self.coverage_text.setText(
            "\n".join(
                f"{item.label}: {item.status} · "
                f"{item.pages if item.pages is not None else '—'} stron · {item.detail}"
                for item in snapshot.coverage
            )
        )
        for key in ("seo", "technical", "performance", "accessibility", "ux"):
            findings = [
                item
                for item in snapshot.findings
                if item.category == key and not item.manual_review
            ]
            self.detail_cards[key][1].setText(
                "\n".join(self._finding_line(item) for item in findings)
                or "Brak problemów lub danych."
            )
        manual = [item for item in snapshot.findings if item.manual_review]
        self.detail_cards["manual"][1].setText(
            "\n".join(self._finding_line(item) for item in manual) or "Brak pozycji."
        )
        self.detail_cards["trace"][1].setText(
            f"Snapshot ID: {snapshot.audit_id}\nFormat: {snapshot.snapshot_version}\n"
            f"Metodologia: {snapshot.methodology}\nOpcje audytu: {snapshot.options}"
        )

    @staticmethod
    def _finding_line(item: SnapshotFinding) -> str:
        urls = ", ".join(item.affected_urls[:3])
        return (
            f"{item.priority.upper()} · {item.severity.upper()} · {item.title}\n"
            f"{item.rule_id} · {item.source} · {item.scope} · "
            f"confidence {item.confidence or '—'} · "
            f"{item.occurrences} wyst. · {urls}\nZalecenie: {item.recommendation}"
        )

    def _compare(self) -> None:
        if self.snapshot is not None:
            self.context.navigate("comparisons", selected_id=self.snapshot.audit_id)

    def _report(self) -> None:
        if self.snapshot is not None:
            self.context.navigate("reports", source="history", audit_id=self.snapshot.audit_id)

    def on_content_width_changed(self, width: int) -> None:
        self.ai_panel.arrange(width)
        self.sections.setDirection(
            QBoxLayout.Direction.LeftToRight if width >= 820 else QBoxLayout.Direction.TopToBottom
        )
        self.category_grid.set_columns(5 if width >= 1000 else 3 if width >= 720 else 2)
        self.summary_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
