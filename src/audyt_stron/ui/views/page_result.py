"""Wynik audytu jednej strony (kod HTML, adres URL albo podstrona witryny).

Widok tylko prezentuje ``PageAudit``: liczniki statusów, rozkład problemów według ważności
i kategorii oraz listę sprawdzeń z filtrami, wyszukiwaniem i rozwijanymi szczegółami.
Nie ma tu oceny 0–100 – wynik to konkretne sprawdzenia i zalecenia.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.audit.models import (
    Issue,
    PageAudit,
    RuleCategory,
    RuleStatus,
    Section,
    Severity,
)
from audyt_stron.core.audit.page_source import PAGE_SOURCES, PageSourceStore
from audyt_stron.core.models import AuditKind, RenderMode
from audyt_stron.core.site.models import PageInsight
from audyt_stron.core.text import characters
from audyt_stron.ui.formatting import count_pl, format_full_datetime, format_number, format_size
from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.theme.tokens import Colors, Spacing
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.views.dashboard_cards import StatCard
from audyt_stron.ui.widgets.a11y import AccessibilityPanel
from audyt_stron.ui.widgets.ai import AIStatusPanel
from audyt_stron.ui.widgets.assessment import AssessmentPanel
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import GlowLineEdit
from audyt_stron.ui.widgets.issue_list import IssueList
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label
from audyt_stron.ui.widgets.page_source import PageSourceDialog
from audyt_stron.ui.widgets.perf import PerformancePanel
from audyt_stron.ui.widgets.results import (
    SEVERITY_COLORS,
    STATUS_COLORS,
    STATUS_ICONS,
    STATUS_TONES,
    BreakdownBar,
    InfoGrid,
    Legend,
    RuleItem,
    TileGrid,
    clear_layout,
    sort_results,
)
from audyt_stron.ui.widgets.surfaces import Card, IconBadge, SectionHeader
from audyt_stron.ui.widgets.ux import PageUxPanel

_TILE_LABELS = {
    RuleStatus.PASS: "Poprawne",
    RuleStatus.INFO: "Informacje",
    RuleStatus.WARNING: "Ostrzeżenia",
    RuleStatus.ERROR: "Błędy",
    RuleStatus.UNVERIFIABLE: "Nieweryfikowalne",
}
_TILE_CAPTIONS = {
    RuleStatus.PASS: "bez uwag",
    RuleStatus.INFO: "do wiadomości",
    RuleStatus.WARNING: "warto poprawić",
    RuleStatus.ERROR: "do naprawy",
    RuleStatus.UNVERIFIABLE: "wymaga przeglądarki lub danych spoza HTML",
}
_STATUS_FILTERS: tuple[tuple[str, str, frozenset[RuleStatus]], ...] = (
    (
        "problems",
        "Problemy (błędy i ostrzeżenia)",
        frozenset({RuleStatus.ERROR, RuleStatus.WARNING}),
    ),
    ("all", "Wszystkie statusy", frozenset(RuleStatus)),
    *((status.value, status.label, frozenset({status})) for status in RuleStatus),
)
_BAR_ORDER = (
    RuleStatus.ERROR,
    RuleStatus.WARNING,
    RuleStatus.INFO,
    RuleStatus.UNVERIFIABLE,
    RuleStatus.PASS,
)


def problems_caption(errors: int, warnings: int) -> str:
    parts = []
    if errors:
        parts.append(count_pl(errors, "błąd", "błędy", "błędów"))
    if warnings:
        parts.append(count_pl(warnings, "ostrzeżenie", "ostrzeżenia", "ostrzeżeń"))
    return " · ".join(parts) or "bez problemów"


def format_seconds(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} s".replace(".", ",")
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s"


class PageResultView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.audit: PageAudit | None = None
        self.items: list[RuleItem] = []
        self.back_button = Button(
            "Wyniki witryny",
            variant="ghost",
            icon="arrow-left",
            tooltip="Wróć do listy podstron przeskanowanej witryny",
        )
        self.back_button.clicked.connect(
            lambda _checked=False: self.context.navigate("site_result")
        )
        self.back_button.hide()
        self.report_button = Button(
            "Raport", icon="reports", tooltip="Raport HTML/PDF z tego audytu (sekcja Raporty)"
        )
        self.report_button.clicked.connect(
            lambda _checked=False: self.context.navigate("reports", source="current")
        )
        # Wersja 2.8.0: podgląd kodu strony z pamięci sesji (kod nie trafia do historii).
        self.sources: PageSourceStore = PAGE_SOURCES
        self.source_dialog: PageSourceDialog | None = None
        self.source_button = Button("Kod strony", icon="code")
        self.source_button.clicked.connect(lambda _checked=False: self.show_source())
        self.source_button.hide()

        self.assessment_panel = AssessmentPanel()
        self.assessment_panel.open_rule.connect(self._open_assessment_rule)
        self.content.addWidget(self.assessment_panel)
        self.summary = Card(padding=24, spacing=10)
        self.content.addWidget(self.summary)
        # Etap 21: analiza AI audytu (osobna karta; wynik audytu nie zależy od AI).
        self.ai_panel = AIStatusPanel(context.ai, context.navigate)
        self.ai_panel.hide()
        self.content.addWidget(self.ai_panel)
        self.context_card = Card(padding=24, spacing=10)
        self._build_context_card()
        self.content.addWidget(self.context_card)

        self.tiles: dict[RuleStatus | None, StatCard] = {
            None: StatCard("Sprawdzenia", "list", "accent")
        }
        for status in (
            RuleStatus.PASS,
            RuleStatus.INFO,
            RuleStatus.WARNING,
            RuleStatus.ERROR,
            RuleStatus.UNVERIFIABLE,
        ):
            self.tiles[status] = StatCard(
                _TILE_LABELS[status], STATUS_ICONS[status], STATUS_TONES[status]
            )
        self.tile_grid = TileGrid(list(self.tiles.values()))
        self.content.addWidget(self.tile_grid)

        self.breakdown = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.breakdown.setSpacing(Spacing.GAP)
        self.severity_card = Card(padding=22, spacing=6)
        self.category_card = Card(padding=22, spacing=6)
        self.severity_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.category_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.breakdown.addWidget(self.severity_card, 2)
        self.breakdown.addWidget(self.category_card, 3)
        self.content.addLayout(self.breakdown)

        self.perf_card = Card(padding=24, spacing=10)
        self.perf_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.perf_card.body.addWidget(
            SectionHeader(
                "Wydajność",
                "Lighthouse (dane laboratoryjne) osobno dla Mobile i Desktop oraz dane "
                "rzeczywistych użytkowników z PageSpeed Insights",
            )
        )
        self.perf_panel = PerformancePanel()
        self.perf_card.body.addWidget(self.perf_panel)
        self.perf_card.hide()
        self.content.addWidget(self.perf_card)
        self.a11y_card = Card(padding=24, spacing=10)
        self.a11y_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.a11y_card.body.addWidget(
            SectionHeader(
                "Dostępność (axe-core)",
                "Analiza renderowanej strony – szczegóły elementów na liście sprawdzeń poniżej",
            )
        )
        self.a11y_panel = AccessibilityPanel()
        self.a11y_card.body.addWidget(self.a11y_panel)
        self.a11y_card.hide()
        self.content.addWidget(self.a11y_card)
        self.ux_card = Card(padding=24, spacing=10)
        self.ux_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.ux_card.body.addWidget(
            SectionHeader(
                "UX i konwersja",
                "CTA, kontakt, formularze, nawigacja, mobile UX, zaufanie i manual review",
            )
        )
        self.ux_panel = PageUxPanel()
        self.ux_card.body.addWidget(self.ux_panel)
        self.ux_card.hide()
        self.content.addWidget(self.ux_card)

        self.results_card = Card(padding=22, spacing=10)
        self.results_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._build_results_card()
        self.content.addWidget(self.results_card)
        self.content.addStretch(1)

    # --- budowa ------------------------------------------------------------------------------

    def create_header_actions(self) -> list[QWidget]:
        return [self.back_button, self.source_button, self.report_button]

    def _build_context_card(self) -> None:
        body = self.context_card.body
        body.addWidget(
            SectionHeader(
                "Kontekst witryny",
                "Indeksowalność, linkowanie wewnętrzne i problemy witryny dotyczące tej strony",
            )
        )
        self.context_info = QWidget()
        self.context_info_layout = QVBoxLayout(self.context_info)
        self.context_info_layout.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.context_info)
        self.site_issues = IssueList(
            empty_text="Brak problemów witryny dotyczących tej strony.", page_filter=False
        )
        self.site_issues.open_url.connect(self._open_site_url)
        body.addWidget(self.site_issues)
        self.context_card.hide()

    def _build_results_card(self) -> None:
        body = self.results_card.body
        self.results_header = SectionHeader("Wyniki sprawdzeń", "")
        body.addWidget(self.results_header)
        self.section_switch = SegmentedControl(small=True)
        for key, label, tooltip in (
            ("all", "Wszystkie", "Wszystkie sprawdzenia"),
            (Section.SEO.value, "SEO", "Metadane, indeksowanie, treść, linki, schema"),
            (Section.TECHNICAL.value, "Techniczne", "HTTP, nagłówki, HTTPS, HTML, zasoby, URL"),
            (
                Section.PERFORMANCE.value,
                "Wydajność",
                "Lighthouse Mobile/Desktop, Core Web Vitals, zasoby, obrazy",
            ),
            (Section.ACCESSIBILITY.value, "Dostępność", "axe-core, WCAG, semantyka, formularze"),
            (Section.UX.value, "UX i konwersja", "CTA, kontakt, formularze, nawigacja i mobile UX"),
        ):
            self.section_switch.add_segment(key, label, tooltip=tooltip)
        self.section_switch.set_current("all")
        self.section_switch.changed.connect(self._apply_filters)
        self.section_switch.changed.connect(self._update_lab_cards)
        switch_row = QHBoxLayout()
        switch_row.addWidget(self.section_switch)
        switch_row.addStretch(1)
        body.addLayout(switch_row)
        self.toolbar = QGridLayout()
        self.toolbar.setHorizontalSpacing(10)
        self.toolbar.setVerticalSpacing(10)
        self._toolbar_rows = 0
        self.search = GlowLineEdit()
        self.search.setPlaceholderText("Szukaj w wynikach…")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(
            svg_icon("search", 16, Colors.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search.setMinimumWidth(180)
        self.search.textChanged.connect(self._apply_filters)
        self.status_filter = QComboBox()
        self.status_filter.setToolTip("Filtr statusu sprawdzeń")
        for key, label, _statuses in _STATUS_FILTERS:
            self.status_filter.addItem(label, key)
        self.status_filter.currentIndexChanged.connect(self._apply_filters)
        self.category_filter = QComboBox()
        self.category_filter.setToolTip("Filtr kategorii sprawdzeń")
        self.category_filter.currentIndexChanged.connect(self._apply_filters)
        self.severity_filter = QComboBox()
        self.severity_filter.setToolTip("Filtr ważności problemów")
        self.severity_filter.addItem("Każda ważność", None)
        for severity in sorted(Severity, key=lambda s: -s.value):
            self.severity_filter.addItem(f"Ważność: {severity.label.lower()}", severity.value)
        self.severity_filter.currentIndexChanged.connect(self._apply_filters)
        self.confidence_filter = QComboBox()
        self.confidence_filter.setToolTip("Filtr confidence dla wyników heurystycznych UX")
        self.confidence_filter.addItem("Każdy confidence", None)
        for key, label in (("high", "wysoka"), ("medium", "średnia"), ("low", "niska")):
            self.confidence_filter.addItem(f"Confidence: {label}", key)
        self.confidence_filter.currentIndexChanged.connect(self._apply_filters)
        self._arrange_toolbar(1)
        body.addLayout(self.toolbar)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.count_label = make_label("", "secondary")
        actions.addWidget(self.count_label, 1)
        expand = Button(
            "Rozwiń wszystkie", variant="ghost", tooltip="Pokaż szczegóły widocznych sprawdzeń"
        )
        expand.clicked.connect(lambda _checked=False: self._expand_visible(True))
        collapse = Button("Zwiń wszystkie", variant="ghost", tooltip="Ukryj szczegóły sprawdzeń")
        collapse.clicked.connect(lambda _checked=False: self._expand_visible(False))
        actions.addWidget(expand)
        actions.addWidget(collapse)
        body.addLayout(actions)

        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(2)
        body.addWidget(self.list_host)
        self.empty_label = make_label("Brak sprawdzeń spełniających kryteria.", "secondary")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(90)
        self.empty_label.hide()
        body.addWidget(self.empty_label)

    # --- dane ------------------------------------------------------------------------------

    def activate(self, **params: object) -> None:
        audit = params.get("audit")
        if isinstance(audit, PageAudit):
            insight = params.get("insight")
            issues = params.get("site_issues")
            self.set_audit(
                audit,
                from_site=bool(params.get("from_site")),
                insight=insight if isinstance(insight, PageInsight) else None,
                site_issues=[i for i in issues if isinstance(i, Issue)]
                if isinstance(issues, list)
                else (),
            )
            section = params.get("section")
            if isinstance(section, str) and section != "all":
                self.set_section(section)
                card = {
                    "performance": self.perf_card,
                    "accessibility": self.a11y_card,
                    "ux": self.ux_card,
                }.get(section)
                if card is not None and card.isVisibleTo(self):
                    self.scroll_area.ensureWidgetVisible(card, 0, 30)

    def set_audit(
        self,
        audit: PageAudit,
        *,
        from_site: bool = False,
        insight: PageInsight | None = None,
        site_issues: Sequence[Issue] = (),
    ) -> None:
        self.audit = audit
        self.back_button.setVisible(from_site)
        self.report_button.setVisible(not from_site)  # podstrona witryny nie jest osobnym audytem
        self._update_source_button(audit)
        if from_site:
            self.ai_panel.bind(None)  # analiza AI dotyczy całej witryny, nie podstrony
        self._fill_summary(audit)
        self.assessment_panel.set_assessment(audit.assessment)
        self._fill_context(insight, site_issues)
        self._fill_tiles(audit)
        self._fill_breakdown(audit)
        self.perf_panel.set_performance(audit.performance)
        self.a11y_panel.set_result(audit.accessibility)
        self.ux_panel.set_result(audit.ux)
        self._fill_results(audit)
        self._update_lab_cards()
        self.scroll_area.verticalScrollBar().setValue(0)

    def _update_lab_cards(self, _key: str = "") -> None:
        audit = self.audit
        section = self.section_switch.current()
        self.perf_card.setVisible(
            audit is not None
            and audit.performance is not None
            and section in ("all", Section.PERFORMANCE.value)
        )
        self.a11y_card.setVisible(
            audit is not None
            and audit.accessibility is not None
            and section in ("all", Section.ACCESSIBILITY.value)
        )
        self.ux_card.setVisible(
            audit is not None and audit.ux is not None and section in ("all", Section.UX.value)
        )

    def _update_source_button(self, audit: PageAudit) -> None:
        # Audyt kodu HTML nie ma pobranego kodu (kod jest w formularzu „Nowy audyt”).
        self.source_button.setVisible(audit.kind is not AuditKind.HTML)
        available = self.sources.get(audit) is not None
        self.source_button.setEnabled(available)
        self.source_button.setToolTip(
            "Kod HTML strony z serwera i po wyrenderowaniu oraz dane pobrania (tylko do odczytu)"
            if available
            else "Kod strony jest przechowywany tylko w pamięci bieżącej sesji (przy dużej "
            "witrynie – ostatnio pobrane strony) i nie jest zapisywany w historii. Uruchom audyt "
            "ponownie, aby go zobaczyć."
        )

    def show_source(self) -> PageSourceDialog | None:
        """Otwiera okno „Kod strony” dla bieżącego audytu (``None`` – brak kodu w sesji)."""
        source = self.sources.get(self.audit) if self.audit is not None else None
        if source is None:
            self.context.notify(
                "Kod tej strony nie jest dostępny – nie jest zapisywany w historii.", "warning"
            )
            return None
        if self.source_dialog is not None:
            self.source_dialog.close()
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        dialog = PageSourceDialog(
            source,
            directory=Path(documents) if documents else Path.home(),
            notify=self.context.notify,
            parent=self,
        )
        # Usunięcie poprzedniego okna (po zamknięciu) nie może „zapomnieć” nowego.
        dialog.destroyed.connect(lambda _object=None, closed=dialog: self._forget_dialog(closed))
        self.source_dialog = dialog
        dialog.show()
        return dialog

    def _forget_dialog(self, dialog: PageSourceDialog) -> None:
        if self.source_dialog is dialog:
            self.source_dialog = None

    def _open_assessment_rule(self, rule_id: str, category: str) -> None:
        self.set_section(category)
        index = self.status_filter.findData("all")
        if index >= 0:
            self.status_filter.setCurrentIndex(index)
        self.search.setText(rule_id)
        self.scroll_area.ensureWidgetVisible(self.results_card, 0, 30)

    def _fill_summary(self, audit: PageAudit) -> None:
        body = self.summary.body
        clear_layout(body)
        top = QHBoxLayout()
        top.setSpacing(16)
        icon = "code" if audit.kind is AuditKind.HTML else "globe"
        top.addWidget(IconBadge(icon, size=48, icon_size=22), 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(
            ElidedLabel(audit.source, "summary-title", elide=Qt.TextElideMode.ElideMiddle)
        )
        kind = "Analiza kodu HTML" if audit.kind is AuditKind.HTML else "Analiza strony (adres URL)"
        meta = (
            f"{kind} · {format_full_datetime(audit.started_at)} · "
            f"czas analizy {format_seconds(audit.duration_s)}"
        )
        texts.addWidget(make_label(meta, "secondary", wrap=True))
        top.addLayout(texts, 1)
        body.addLayout(top)

        items: list[tuple[str, str]] = []
        fetch = audit.fetch
        if fetch is not None:
            redirects = (
                count_pl(len(fetch.redirects), "przekierowanie", "przekierowania", "przekierowań")
                if fetch.redirects
                else "brak"
            )
            items += [
                ("Status HTTP", str(fetch.status)),
                ("Adres końcowy", fetch.final_url),
                ("Przekierowania", redirects),
                ("Czas odpowiedzi", f"{format_number(fetch.elapsed_ms)} ms"),
                ("Typ treści", fetch.content_type),
                ("Rozmiar odpowiedzi", format_size(fetch.size_bytes)),
                ("Kodowanie", fetch.encoding or "–"),
                ("Metoda pobrania", fetch.method),
            ]
            if fetch.render_mode:  # wersja 2.8.0 – starsze audyty nie zapisywały trybu
                mode = RenderMode.from_options({"render_mode": fetch.render_mode})
                items.append(("Renderowanie JavaScript", mode.label))
        stats = audit.stats
        items += [
            ("Rozmiar dokumentu", characters(stats.characters)),
            ("Elementy HTML", format_number(stats.elements)),
        ]
        body.addSpacing(6)
        body.addWidget(InfoGrid(items, columns=4 if self.content_width() >= 900 else 2))
        if fetch is not None and fetch.redirects:
            chain = " → ".join([fetch.redirects[0].url, *(r.target for r in fetch.redirects)])
            label = make_label(
                f"Łańcuch przekierowań: {chain}", "caption", wrap=True, selectable=True
            )
            label.setTextFormat(Qt.TextFormat.PlainText)
            body.addWidget(label)
        notes = list(audit.notes)
        if stats.truncated or stats.element_limit_reached:
            notes.append(
                "Dokument był bardzo duży – przeanalizowano jego początkową część "
                "(limit bezpieczeństwa)."
            )
        for note in notes:
            label = make_label(f"⚠ {note}", "secondary", tone="warning", wrap=True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            body.addWidget(label)
        body.addWidget(
            make_label(
                "Scoring uwzględnia potwierdzone wyniki, severity, zakres, źródło i confidence. "
                "Manual review oraz brak danych nie obniżają wyniku.",
                "caption",
                wrap=True,
            )
        )

    def _fill_context(self, insight: PageInsight | None, issues: Sequence[Issue]) -> None:
        clear_layout(self.context_info_layout)
        self.context_card.setVisible(insight is not None)
        if insight is None:
            return
        verdict = insight.indexability
        sitemap = {True: "tak", False: "nie", None: "nie analizowano"}[insight.in_sitemap]
        depth = str(insight.click_depth) if insight.click_depth is not None else "nieosiągalna"
        self.context_info_layout.addWidget(
            InfoGrid(
                [
                    ("Indeksowalność", verdict.status.label),
                    ("Głębokość kliknięć", depth),
                    ("Linki przychodzące", str(insight.inlinks)),
                    ("Linki wychodzące (wewn.)", str(insight.outlinks)),
                    ("W sitemap", sitemap),
                    ("Słowa treści głównej", format_number(insight.word_count)),
                ],
                columns=3 if self.content_width() >= 900 else 2,
            )
        )
        reason = make_label(f"Powód: {verdict.description}.", "secondary", wrap=True)
        reason.setTextFormat(Qt.TextFormat.PlainText)
        self.context_info_layout.addWidget(reason)
        if insight.page_type:
            page_type = make_label(f"Typ strony: {insight.page_type}", "caption", wrap=True)
            page_type.setTextFormat(Qt.TextFormat.PlainText)
            self.context_info_layout.addWidget(page_type)
        self.site_issues.set_issues(list(issues))

    def _open_site_url(self, url: str) -> None:
        # Wynik witryny zna wszystkie podstrony – otwiera wskazaną (albo informuje, że adres
        # nie był analizowany).
        self.context.navigate("site_result", open_url=url)

    def _fill_tiles(self, audit: PageAudit) -> None:
        counts = audit.status_counts()
        self.tiles[None].set_value(format_number(len(audit.results)), "wykonanych sprawdzeń")
        for status, card in self.tiles.items():
            if status is not None:
                card.set_value(format_number(counts[status]), _TILE_CAPTIONS[status])

    def _fill_breakdown(self, audit: PageAudit) -> None:
        body = self.severity_card.body
        clear_layout(body)
        body.addWidget(SectionHeader("Problemy według ważności", "Błędy i ostrzeżenia"))
        body.addSpacing(4)
        severities = audit.severity_counts()
        largest = max(severities.values(), default=0)
        for severity in sorted(Severity, key=lambda s: -s.value):
            count = severities[severity]
            caption = count_pl(count, "problem", "problemy", "problemów")
            body.addWidget(
                BreakdownBar(
                    severity.label,
                    [(count, SEVERITY_COLORS[severity])],
                    caption,
                    scale=largest or 1,
                )
            )
        if not audit.problems:
            body.addWidget(
                make_label("Nie wykryto błędów ani ostrzeżeń.", "secondary", tone="positive")
            )
        body.addStretch(1)

        body = self.category_card.body
        clear_layout(body)
        body.addWidget(
            SectionHeader("Wyniki według kategorii", "Liczba sprawdzeń w każdym statusie")
        )
        body.addSpacing(4)
        table = audit.category_counts()
        largest = max((sum(row.values()) for row in table.values()), default=1)

        def weight(item: tuple[RuleCategory, dict[RuleStatus, int]]) -> tuple[int, int, str]:
            category, row = item
            return (-row[RuleStatus.ERROR], -row[RuleStatus.WARNING], category.label)

        for category, row in sorted(table.items(), key=weight):
            segments = [(row[status], STATUS_COLORS[status]) for status in _BAR_ORDER]
            caption = problems_caption(row[RuleStatus.ERROR], row[RuleStatus.WARNING])
            body.addWidget(BreakdownBar(category.label, segments, caption, scale=largest))
        body.addSpacing(4)
        body.addWidget(Legend([(status.label, STATUS_COLORS[status]) for status in _BAR_ORDER]))
        body.addStretch(1)

    def _fill_results(self, audit: PageAudit) -> None:
        clear_layout(self.list_layout)
        self.items = []
        for result in sort_results(audit.results):
            item = RuleItem(result)
            self.list_layout.addWidget(item)
            self.items.append(item)
        categories = sorted({result.category for result in audit.results}, key=lambda c: c.label)
        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("Wszystkie kategorie", None)
        for category in categories:
            self.category_filter.addItem(category.label, category.value)
        self.category_filter.blockSignals(False)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.status_filter.blockSignals(True)
        self.status_filter.setCurrentIndex(0 if audit.problems else 1)
        self.status_filter.blockSignals(False)
        self.severity_filter.blockSignals(True)
        self.severity_filter.setCurrentIndex(0)
        self.severity_filter.blockSignals(False)
        self.confidence_filter.blockSignals(True)
        self.confidence_filter.setCurrentIndex(0)
        self.confidence_filter.blockSignals(False)
        self.section_switch.blockSignals(True)
        self.section_switch.set_current("all")
        self.section_switch.blockSignals(False)
        problems = problems_caption(len(audit.errors), len(audit.warnings))
        if self.results_header.subtitle_label is not None:
            checks = count_pl(len(audit.results), "sprawdzenie", "sprawdzenia", "sprawdzeń")
            self.results_header.subtitle_label.set_full_text(f"{checks} · {problems}")
        self._apply_filters()

    # --- filtry ----------------------------------------------------------------------------

    def set_status_filter(self, key: str) -> None:
        index = self.status_filter.findData(key)
        if index >= 0:
            self.status_filter.setCurrentIndex(index)

    def set_category_filter(self, category: RuleCategory | None) -> None:
        index = self.category_filter.findData(category.value if category else None)
        if index >= 0:
            self.category_filter.setCurrentIndex(index)

    def set_section(self, key: str) -> None:
        self.section_switch.set_current(key)

    def set_severity_filter(self, severity: Severity | None) -> None:
        index = self.severity_filter.findData(severity.value if severity else None)
        if index >= 0:
            self.severity_filter.setCurrentIndex(index)

    def visible_items(self) -> list[RuleItem]:
        return [item for item in self.items if not item.isHidden()]

    def _apply_filters(self) -> None:
        key = self.status_filter.currentData()
        statuses = next((s for k, _label, s in _STATUS_FILTERS if k == key), frozenset(RuleStatus))
        category = self.category_filter.currentData()
        severity = self.severity_filter.currentData()
        confidence = self.confidence_filter.currentData()
        section = self.section_switch.current()
        text = self.search.text().strip().lower()
        visible = 0
        for item in self.items:
            result = item.result
            show = (
                result.status in statuses
                and (category is None or result.category.value == category)
                and (severity is None or result.severity.value == severity)
                and (section in ("", "all") or result.section.value == section)
                and (confidence is None or result.confidence == confidence)
                and item.matches(text)
            )
            item.setHidden(not show)
            visible += show
        total = len(self.items)
        self.count_label.setText(
            f"Widoczne: {visible} z {total}"
            if visible != total
            else f"Widoczne: wszystkie ({total})"
        )
        self.empty_label.setVisible(visible == 0)

    def _expand_visible(self, expanded: bool) -> None:
        for item in self.visible_items():
            item.set_expanded(expanded)

    # --- responsywność ---------------------------------------------------------------------

    def _filters(self) -> tuple[QWidget, ...]:
        return (
            self.search,
            self.status_filter,
            self.category_filter,
            self.severity_filter,
            self.confidence_filter,
        )

    def _arrange_toolbar(self, rows: int) -> None:
        """Wyszukiwanie i filtry w jednym wierszu albo – w wąskim oknie – w dwóch (bez
        nachodzenia pól na siebie i obcinania list przy 980 px)."""
        if rows == self._toolbar_rows:
            return
        for widget in self._filters():
            self.toolbar.removeWidget(widget)
        for column in range(6):
            self.toolbar.setColumnStretch(column, 0)
        if rows == 1:
            for column, widget in enumerate(self._filters()):
                self.toolbar.addWidget(widget, 0, column)
                self.toolbar.setColumnStretch(column, 2 if widget is self.search else 1)
        else:
            self.toolbar.addWidget(self.search, 0, 0, 1, 2)
            self.toolbar.addWidget(self.status_filter, 0, 2)
            self.toolbar.addWidget(self.category_filter, 1, 0)
            self.toolbar.addWidget(self.severity_filter, 1, 1)
            self.toolbar.addWidget(self.confidence_filter, 1, 2)
            for column in range(3):
                self.toolbar.setColumnStretch(column, 1)
        self._toolbar_rows = rows

    def on_content_width_changed(self, width: int) -> None:
        self.ai_panel.arrange(width)
        filters = self._filters()
        needed = sum(
            max(item.minimumWidth(), item.minimumSizeHint().width()) for item in filters
        ) + 10 * (len(filters) - 1)
        self._arrange_toolbar(1 if needed <= width - 2 * 22 else 2)
        self.assessment_panel.set_columns(width)
        self.tile_grid.set_columns(6 if width >= 1150 else 2)
        self.section_switch.button(Section.UX.value).setText(
            "UX i konwersja" if width >= 950 else "UX"
        )
        self.breakdown.setDirection(
            QBoxLayout.Direction.LeftToRight if width >= 980 else QBoxLayout.Direction.TopToBottom
        )
