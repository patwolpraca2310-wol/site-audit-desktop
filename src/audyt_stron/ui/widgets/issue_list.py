"""Lista problemów witryny z filtrami: wyszukiwanie, kategoria, ważność, zakres, podstrona.

Wiersze tworzone są raz dla wszystkich problemów, a szczegóły (dowody, adresy) dopiero po
rozwinięciu – lista pozostaje lekka także dla dużych witryn.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from audyt_stron.core.a11y import wcag
from audyt_stron.core.audit.models import Issue, IssueScope, IssueSource, Severity
from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.inputs import GlowLineEdit
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import IssueItem, clear_layout

ALL = "__all__"
BEST_PRACTICE = "__best_practice__"
NO_CRITERION = "__no_criterion__"


class IssueList(QWidget):
    """Filtrowana lista ``IssueItem``; ``open_url`` – prośba o szczegóły podstrony."""

    open_url = Signal(str)

    def __init__(
        self,
        *,
        empty_text: str,
        page_filter: bool = True,
        wcag_filter: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.items: list[IssueItem] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.search = GlowLineEdit()
        self.search.setPlaceholderText("Szukaj problemu lub adresu…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(
            svg_icon("search", 16, Colors.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search.setMinimumWidth(180)
        self.search.textChanged.connect(self.apply_filters)
        top.addWidget(self.search, 2)
        self.category_filter = self._combo("Filtr kategorii")
        top.addWidget(self.category_filter, 1)
        self.severity_filter = self._combo("Filtr ważności")
        self.severity_filter.addItem("Każda ważność", ALL)
        for severity in sorted(Severity, key=lambda s: -s.value):
            self.severity_filter.addItem(f"Ważność: {severity.label.lower()}", severity.value)
        top.addWidget(self.severity_filter, 1)
        layout.addLayout(top)

        second = QHBoxLayout()
        second.setSpacing(10)
        self.scope_filter = self._combo("Filtr zakresu problemu")
        self.scope_filter.addItem("Każdy zakres", ALL)
        for scope in IssueScope:
            self.scope_filter.addItem(scope.label, scope.value)
        second.addWidget(self.scope_filter, 1)
        self.wcag_filter = self._combo("Filtr kryterium WCAG (według axe-core)")
        self.wcag_filter.setVisible(wcag_filter)
        second.addWidget(self.wcag_filter, 2)
        self.page_filter = self._combo("Pokaż tylko problemy wybranej podstrony")
        self.page_filter.setVisible(page_filter)
        second.addWidget(self.page_filter, 2)
        self.confidence_filter = self._combo("Filtr confidence dla heurystyk UX")
        self.confidence_filter.addItem("Każdy confidence", ALL)
        for key, label in (("high", "Wysoka"), ("medium", "Średnia"), ("low", "Niska")):
            self.confidence_filter.addItem(f"Confidence: {label.lower()}", key)
        second.addWidget(self.confidence_filter, 1)
        layout.addLayout(second)
        for combo in (
            self.category_filter,
            self.severity_filter,
            self.scope_filter,
            self.wcag_filter,
            self.page_filter,
            self.confidence_filter,
        ):
            combo.currentIndexChanged.connect(self.apply_filters)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.count_label = make_label("", "secondary")
        actions.addWidget(self.count_label, 1)
        expand = Button(
            "Rozwiń wszystkie", variant="ghost", tooltip="Pokaż szczegóły widocznych problemów"
        )
        expand.clicked.connect(lambda _checked=False: self._expand_visible(True))
        collapse = Button("Zwiń wszystkie", variant="ghost", tooltip="Ukryj szczegóły problemów")
        collapse.clicked.connect(lambda _checked=False: self._expand_visible(False))
        actions.addWidget(expand)
        actions.addWidget(collapse)
        layout.addLayout(actions)

        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(2)
        layout.addWidget(self.list_host)
        self.empty_label = make_label(empty_text, "secondary", wrap=True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(70)
        layout.addWidget(self.empty_label)

    @staticmethod
    def _combo(tooltip: str) -> QComboBox:
        combo = QComboBox()
        combo.setToolTip(tooltip)
        combo.setMinimumContentsLength(12)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        return combo

    def set_issues(self, issues: Sequence[Issue], pages: Sequence[str] = ()) -> None:
        clear_layout(self.list_layout)
        self.items = []
        for issue in issues:
            item = IssueItem(issue)
            item.open_url.connect(self.open_url)
            self.list_layout.addWidget(item)
            self.items.append(item)
        for combo in (self.category_filter, self.page_filter, self.wcag_filter):
            combo.blockSignals(True)
            combo.clear()
        self.wcag_filter.addItem("Każde kryterium WCAG", ALL)
        criteria = sorted(
            {criterion for issue in issues for criterion in issue.wcag},
            key=lambda c: [int(part) for part in c.split(".")],
        )
        for criterion in criteria:
            self.wcag_filter.addItem(f"WCAG {wcag.criterion_label(criterion)}", criterion)
        if any(i.source is IssueSource.AXE and not i.wcag for i in issues):
            self.wcag_filter.addItem(wcag.BEST_PRACTICE, BEST_PRACTICE)
        if any(i.source is not IssueSource.AXE and not i.wcag for i in issues):
            self.wcag_filter.addItem("Bez kryterium WCAG (reguły HTML)", NO_CRITERION)
        self.category_filter.addItem("Wszystkie kategorie", ALL)
        seen: dict[str, str] = {}
        for issue in issues:
            key = f"{issue.category.value}|{issue.subcategory}"
            seen.setdefault(key, f"{issue.category.label} › {issue.subcategory}")
        for key, label in sorted(seen.items(), key=lambda item: item[1]):
            self.category_filter.addItem(label, key)
        self.page_filter.addItem("Wszystkie podstrony", ALL)
        for url in pages:
            self.page_filter.addItem(url, url)
        for combo in (self.category_filter, self.page_filter, self.wcag_filter):
            combo.blockSignals(False)
        for combo in (self.severity_filter, self.scope_filter, self.confidence_filter):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.apply_filters()

    def select_wcag(self, key: str | None) -> None:
        index = self.wcag_filter.findData(key if key else ALL)
        if index >= 0:
            self.wcag_filter.setCurrentIndex(index)

    def select_page(self, url: str | None) -> None:
        index = self.page_filter.findData(url if url else ALL)
        if index >= 0:
            self.page_filter.setCurrentIndex(index)

    def visible_items(self) -> list[IssueItem]:
        return [item for item in self.items if not item.isHidden()]

    def apply_filters(self) -> None:
        text = self.search.text().strip().lower()
        category = self.category_filter.currentData()
        severity = self.severity_filter.currentData()
        scope = self.scope_filter.currentData()
        page = self.page_filter.currentData()
        criterion = self.wcag_filter.currentData()
        confidence = self.confidence_filter.currentData()
        visible = 0
        for item in self.items:
            issue = item.issue
            show = (
                item.matches(text)
                and (
                    category in (None, ALL)
                    or f"{issue.category.value}|{issue.subcategory}" == category
                )
                and (severity in (None, ALL) or issue.severity.value == severity)
                and (scope in (None, ALL) or issue.scope.value == scope)
                and (page in (None, ALL) or page in issue.affected_urls)
                and _matches_wcag(issue, criterion)
                and (confidence in (None, ALL) or issue.confidence == confidence)
            )
            item.setHidden(not show)
            visible += show
        total = len(self.items)
        problems = sum(1 for item in self.items if item.issue.is_problem)
        self.count_label.setText(
            f"Widoczne: {visible} z {total} (problemy: {problems}, informacje: {total - problems})"
        )
        self.empty_label.setVisible(visible == 0)

    def _expand_visible(self, expanded: bool) -> None:
        for item in self.visible_items():
            item.set_expanded(expanded)


def _matches_wcag(issue: Issue, key: object) -> bool:
    if key in (None, ALL):
        return True
    if key == BEST_PRACTICE:
        return issue.source is IssueSource.AXE and not issue.wcag
    if key == NO_CRITERION:
        return issue.source is not IssueSource.AXE and not issue.wcag
    return key in issue.wcag
