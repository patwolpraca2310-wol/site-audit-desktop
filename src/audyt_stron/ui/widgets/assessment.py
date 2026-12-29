"""Prezentacja gotowych danych Etapów 11–13; bez obliczeń scoringu w UI."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.assessment.models import AssessmentBundle, PrioritizedIssue, PriorityLevel
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import MiniStat, TileGrid
from audyt_stron.ui.widgets.score import ScoreRing
from audyt_stron.ui.widgets.surfaces import Card, SectionHeader


class AssessmentPanel(Card):
    """Overall Score, priorytety, mocne strony, plan napraw i coverage."""

    open_rule = Signal(str, str)  # rule_id, ScoreCategory.value

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=24, spacing=14)
        self.setObjectName("AssessmentPanel")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top = QHBoxLayout()
        top.setSpacing(18)
        self.score_ring = ScoreRing(132)
        top.addWidget(self.score_ring, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(6)
        self.headline = make_label("Podsumowanie audytu", "summary-title", wrap=True)
        self.summary_text = make_label("", "secondary", wrap=True)
        self.summary_text.setTextFormat(Qt.TextFormat.PlainText)
        texts.addWidget(self.headline)
        texts.addWidget(self.summary_text)
        texts.addStretch(1)
        top.addLayout(texts, 1)
        self.body.addLayout(top)

        self.body.addWidget(
            SectionHeader(
                "Wyniki kategorii",
                "Brak danych nie jest liczony jako zero; wagi dostępnych kategorii "
                "są proporcjonalnie przeliczane",
            )
        )
        self.category_stats = {
            category: MiniStat(category.label, f"Waga bazowa kategorii: {category.value}")
            for category in ScoreCategory
        }
        self.category_grid = TileGrid(list(self.category_stats.values()))
        self.body.addWidget(self.category_grid)
        self.audit_trail = make_label("", "caption", wrap=True, selectable=True)
        self.audit_trail.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(self.audit_trail)

        self.priority_stats = {level: MiniStat(level.label) for level in PriorityLevel}
        self.quick_stat = MiniStat("Quick Wins")
        self.manual_stat = MiniStat("Manual review")
        self.priority_grid = TileGrid(
            [*self.priority_stats.values(), self.quick_stat, self.manual_stat]
        )
        self.body.addWidget(self.priority_grid)

        self.issue_columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.issue_columns.setSpacing(18)
        self.top_column = self._section("Top problemy", self.issue_columns)
        self.quick_column = self._section("Quick Wins", self.issue_columns)
        self.body.addLayout(self.issue_columns)

        self.body.addWidget(
            SectionHeader("Mocne strony", "Potwierdzone przez wyniki lub wysoki wynik kategorii")
        )
        self.strengths = make_label("", "secondary", wrap=True)
        self.strengths.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(self.strengths)
        self.body.addWidget(
            SectionHeader(
                "Rekomendowana kolejność działań",
                "Kolejność programowa: priorytet, wpływ, zakres i confidence",
            )
        )
        self.plan = make_label("", "secondary", wrap=True)
        self.plan.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(self.plan)
        self.body.addWidget(
            SectionHeader("Coverage", "Rzeczywisty zakres danych uczestniczących w podsumowaniu")
        )
        self.coverage = make_label("", "caption", wrap=True)
        self.coverage.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(self.coverage)
        self.hide()

    @staticmethod
    def _section(title: str, owner: QBoxLayout) -> QVBoxLayout:
        host = QWidget()
        host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(SectionHeader(title))
        owner.addWidget(host, 1, Qt.AlignmentFlag.AlignTop)
        return layout

    def set_assessment(self, bundle: AssessmentBundle | None) -> None:
        self.setVisible(bundle is not None)
        if bundle is None:
            return
        summary = bundle.summary
        self.score_ring.set_score(
            bundle.score.overall,
            bundle.score.band.label if bundle.score.band is not None else None,
        )
        self.headline.setText(summary.headline)
        self.summary_text.setText(summary.text)
        trail = []
        for result in bundle.score.categories:
            value = "Brak danych" if result.score is None else f"{result.score}/100"
            caption = (
                result.availability.label
                if result.score is None
                else f"waga efektywna {result.effective_weight:.0%}"
            )
            tone = (
                ""
                if result.score is None
                else "positive"
                if result.score >= 90
                else "warning"
                if result.score >= 60
                else "negative"
            )
            self.category_stats[result.category].set_value(value, tone=tone)
            self.category_stats[result.category].setToolTip(
                f"Waga bazowa {result.configured_weight:.0%}; {caption}. {result.note}"
            )
            if result.score is not None:
                rules = (
                    "; ".join(
                        f"{item.rule_id} [{item.severity.label}, profil {item.rule_profile} "
                        f"×{item.rule_weight:.2f}, {item.affected_pages}/{item.total_pages} stron, "
                        f"{item.occurrences} wyst., {item.scope.label}, −{item.penalty:.1f}]"
                        for item in result.contributions[:5]
                    )
                    or "brak kar"
                )
                hidden = len(result.contributions) - 5
                if hidden > 0:
                    rules += f"; oraz {hidden} kolejnych reguł"
                trail.append(
                    f"{result.category.label}: 100 − {result.penalties:.1f} kar + "
                    f"{result.bonuses:.1f} bonusów = {result.score}; {rules}."
                )
        self.audit_trail.setText("\n".join(trail))
        for level in PriorityLevel:
            self.priority_stats[level].set_value(str(summary.priority_counts[level.rank][1]))
        self.quick_stat.set_value(str(summary.quick_win_count), tone="positive")
        self.manual_stat.set_value(str(summary.manual_review_count))
        self._fill_issue_list(self.top_column, bundle.priorities.top_issues)
        self._fill_issue_list(self.quick_column, bundle.priorities.quick_wins)
        self.strengths.setText("\n".join(f"• {item}" for item in summary.strengths))
        plan = bundle.priorities.plan
        lines = (
            ("Najpierw", plan.first),
            ("Następnie", plan.next),
            ("Później", plan.later),
            ("Do ręcznej weryfikacji", plan.manual_review),
        )
        self.plan.setText(
            "\n".join(
                f"{label}: {', '.join(item.title for item in items[:5]) or 'brak'}"
                for label, items in lines
            )
        )
        coverage = []
        for item in summary.coverage.items:
            pages = f" — {item.pages} str." if item.pages is not None else ""
            detail = f" ({item.detail})" if item.detail else ""
            coverage.append(f"{item.label}: {item.status.label}{pages}{detail}")
        self.coverage.setText(" • ".join(coverage))

    def _fill_issue_list(self, layout: QVBoxLayout, issues: tuple[PrioritizedIssue, ...]) -> None:
        while layout.count() > 1:
            item = layout.takeAt(1)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        if not issues:
            layout.addWidget(make_label("Brak", "caption", wrap=True))
            return
        for issue in issues:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            label = make_label(
                f"{issue.priority.label} · {issue.title} · {issue.effort.label} · "
                f"wpływ: {', '.join(item.label for item in issue.impacts)}",
                "secondary",
                wrap=True,
            )
            label.setTextFormat(Qt.TextFormat.PlainText)
            row_layout.addWidget(label, 1)
            button = Button(
                "Szczegóły", variant="ghost", tooltip=issue.recommendation or issue.description
            )
            button.clicked.connect(
                lambda _checked=False, rule=issue.rule_id, category=issue.category.value: (
                    self.open_rule.emit(rule, category)
                )
            )
            row_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            layout.addWidget(row)

    def set_columns(self, width: int) -> None:
        self.category_grid.set_columns(5 if width >= 1050 else 3 if width >= 760 else 2)
        self.priority_grid.set_columns(6 if width >= 1050 else 3 if width >= 760 else 2)
        self.issue_columns.setDirection(
            QBoxLayout.Direction.LeftToRight if width >= 900 else QBoxLayout.Direction.TopToBottom
        )
