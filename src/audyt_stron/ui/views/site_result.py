"""Wynik skanowania witryny: podsumowanie crawlera, sekcje SEO, Techniczne, Wydajność
i Dostępność (problemy całej witryny z filtrami), lista podstron i pominięte adresy.

Podwójne kliknięcie podstrony albo adresu w dowodach problemu otwiera jej pełny wynik
(``PageResultView``) z kontekstem witryny: indeksowalnością, linkami i problemami witryny.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.audit.models import RuleStatus, Section
from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.site.models import Indexability
from audyt_stron.core.text import plural_pl
from audyt_stron.ui.formatting import count_pl, format_full_datetime, format_number
from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.views.dashboard_cards import StatCard
from audyt_stron.ui.views.page_result import format_seconds, problems_caption
from audyt_stron.ui.widgets.a11y import SiteAccessibilityPanel
from audyt_stron.ui.widgets.ai import AIStatusPanel
from audyt_stron.ui.widgets.assessment import AssessmentPanel
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import GlowLineEdit
from audyt_stron.ui.widgets.issue_list import IssueList
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label
from audyt_stron.ui.widgets.perf import SitePerformancePanel
from audyt_stron.ui.widgets.results import (
    STATUS_COLORS,
    InfoGrid,
    MiniStat,
    TabPages,
    TileGrid,
    clear_layout,
)
from audyt_stron.ui.widgets.surfaces import Card, IconBadge, SectionHeader
from audyt_stron.ui.widgets.table import DataTable, TableColumn, TableRow
from audyt_stron.ui.widgets.ux import SiteUxPanel

MAX_SKIPPED_ROWS = 1000
MAX_COMPARISON_ROWS = 1000
_PAGE_FILTERS = (
    ("all", "Wszystkie"),
    ("problems", "Z problemami"),
    ("not_indexable", "Nieindeksowalne"),
    ("failed", "Błędy"),
)
_URL_COLUMN = TableColumn("Adres", elide=Qt.TextElideMode.ElideMiddle, primary=True)
_SOURCES = {"start": "strona startowa", "link": "link", "sitemap": "sitemap"}
_INDEX_COLORS = {
    Indexability.INDEXABLE: Colors.SUCCESS,
    Indexability.NOT_INDEXABLE: Colors.DANGER,
    Indexability.CONDITIONAL: Colors.WARNING,
    Indexability.UNKNOWN: Colors.TEXT_MUTED,
}
_TABS = ("seo", "technical", "performance", "accessibility", "ux", "pages", "skipped")
SEO_STATS = (
    ("indexable", "Indeksowalne", "Strony bez przeciwwskazań do indeksowania"),
    ("not_indexable", "Nieindeksowalne", "noindex, canonical do innego adresu, błąd, robots.txt"),
    ("conditional", "Warunkowe", "Sprzeczne albo niepewne sygnały indeksowania"),
    ("noindex", "Noindex", "Strony z noindex w meta robots lub X-Robots-Tag"),
    ("canonical_problems", "Problemy canonical", "Strony z błędnym lub wątpliwym canonical"),
    ("duplicate_titles", "Duplikaty title", "Strony w grupach identycznych tytułów"),
    ("duplicate_descriptions", "Duplikaty opisów", "Strony w grupach identycznych opisów"),
    ("duplicate_h1", "Duplikaty H1", "Strony w grupach identycznych nagłówków H1"),
    ("thin_content", "Mało treści", "Strony poniżej progu treści dla swojego typu (heurystyka)"),
    ("similar_content", "Podobna treść", "Strony o identycznej lub bardzo podobnej treści"),
    ("orphans", "Osierocone", "Strony bez linków z innych przeskanowanych stron"),
    ("broken_internal_links", "Uszkodzone linki", "Linki wewnętrzne do błędów 4xx/5xx"),
    ("sitemap_problems", "Problemy sitemap", "Liczba rodzajów problemów sitemap"),
    ("robots_problems", "Problemy robots.txt", "Liczba rodzajów problemów robots.txt"),
)
PROBLEM_STATS = frozenset(key for key, *_ in SEO_STATS) - {"indexable"}
TECH_STATS = (
    ("status_2xx", "Odpowiedzi 2xx", "Adresy odpowiadające poprawnie"),
    ("status_3xx", "Przekierowujące", "Adresy, które przekierowały (3xx)"),
    ("status_4xx", "Błędy 4xx", "Adresy z błędem klienta"),
    ("status_5xx", "Błędy 5xx", "Adresy z błędem serwera"),
    ("fetch_errors", "Błędy pobrania", "Limit czasu, połączenie, TLS, pętle przekierowań"),
    ("redirect_chains", "Łańcuchy przekierowań", "Adresy wymagające kilku przekierowań"),
    ("mixed_content_pages", "Mixed content", "Strony ładujące zasoby przez http://"),
    ("missing_resources", "Brakujące zasoby", "CSS/JS i zasoby z błędem"),
)


def _page_row(page: PageRecord, site: SiteAudit) -> TableRow:
    insight = site.insights.get(page.address)
    if page.ok:
        problems = problems_caption(page.error_count, page.warning_count)
        status = RuleStatus.ERROR if page.error_count else RuleStatus.WARNING
        color = STATUS_COLORS[status] if page.problem_count else Colors.SUCCESS
        sort_problems = page.error_count * 1000 + page.warning_count
    else:
        problems = "nie przeanalizowano"
        color = Colors.DANGER
        sort_problems = 1_000_000
    http = str(page.status) if page.status is not None else "–"
    http_color = Colors.DANGER if page.unavailable or page.status is None else None
    verdict = insight.indexability if insight else None
    index_text = verdict.status.label if verdict else "–"
    depth = insight.click_depth if insight else None
    inlinks = insight.inlinks if insight else 0
    lines = [page.address]
    if page.final_url and page.final_url != page.url:
        lines.append(f"Adres z linku (przed przekierowaniem): {page.url}")
    lines.append(f"Źródło adresu: {_SOURCES.get(page.source, page.source)}")
    if verdict:
        lines.append(f"Indeksowalność: {verdict.status.label} – {verdict.description}")
    if insight and insight.page_type:
        lines.append(f"Typ strony: {insight.page_type}")
    if insight:
        reach = str(depth) if depth is not None else "nieosiągalna z linków"
        lines.append(
            f"Głębokość kliknięć: {reach}; linki przychodzące: {inlinks}; "
            f"wychodzące: {insight.outlinks}"
        )
    lines.append(page.error or "Kliknij dwukrotnie albo naciśnij Enter, aby zobaczyć szczegóły.")
    return TableRow(
        cells=(
            page.address,
            http,
            index_text,
            str(depth) if depth is not None else "–",
            str(inlinks),
            problems,
        ),
        sort_keys=(
            page.address,
            page.status or 0,
            index_text,
            depth if depth is not None else 999,
            inlinks,
            sort_problems,
        ),
        colors=(
            None,
            http_color,
            _INDEX_COLORS[verdict.status] if verdict else None,
            None,
            None,
            color,
        ),
        tooltip="\n".join(lines),
        payload=page,
    )


class SiteResultView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.site: SiteAudit | None = None
        self.report_button = Button(
            "Raport", icon="reports", tooltip="Raport HTML/PDF z tego audytu (sekcja Raporty)"
        )
        self.report_button.clicked.connect(
            lambda _checked=False: self.context.navigate("reports", source="current")
        )

        self.assessment_panel = AssessmentPanel()
        self.assessment_panel.open_rule.connect(self._open_assessment_rule)
        self.content.addWidget(self.assessment_panel)
        self.summary = Card(padding=24, spacing=10)
        self.content.addWidget(self.summary)
        # Etap 21: analiza AI audytu witryny (osobna karta; wynik audytu nie zależy od AI).
        self.ai_panel = AIStatusPanel(context.ai, context.navigate)
        self.ai_panel.hide()
        self.content.addWidget(self.ai_panel)
        self.tiles = {
            "discovered": StatCard("Znalezione adresy", "link", "accent"),
            "analysed": StatCard("Przeanalizowane", "check-circle", "success"),
            "skipped": StatCard("Pominięte", "skip", "neutral"),
            "unavailable": StatCard("Niedostępne (4xx/5xx)", "alert-triangle", "warning"),
            "failed": StatCard("Błędy pobrania", "x-circle", "danger"),
            "time": StatCard("Czas skanowania", "clock", "info"),
        }
        self.tile_grid = TileGrid(list(self.tiles.values()))
        self.content.addWidget(self.tile_grid)

        self.details_card = Card(padding=22, spacing=12)
        self.details_card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._build_details_card()
        self.content.addWidget(self.details_card)
        self.content.addStretch(1)

    # --- budowa ------------------------------------------------------------------------------

    def _build_details_card(self) -> None:
        body = self.details_card.body
        self.tabs = SegmentedControl(small=True)
        for key, label, icon, tooltip in (
            ("seo", "SEO", "search", "Indeksowalność, metadane, duplikaty, linkowanie, sitemap"),
            (
                "technical",
                "Techniczne",
                "settings",
                "HTTP, przekierowania, HTTPS, nagłówki, zasoby",
            ),
            (
                "performance",
                "Wydajność",
                "gauge",
                "Lighthouse Mobile/Desktop, Core Web Vitals, zasoby, PageSpeed",
            ),
            ("accessibility", "Dostępność", "info", "axe-core, WCAG, weryfikacja ręczna"),
            (
                "ux",
                "UX i konwersja",
                "bar-chart",
                "CTA, kontakt, formularze, nawigacja i mobile UX",
            ),
            ("pages", "Podstrony", "list", "Wszystkie odwiedzone podstrony"),
            ("skipped", "Pominięte", "skip", "Adresy, których nie analizowano"),
        ):
            self.tabs.add_segment(key, label, icon=icon, tooltip=tooltip)
        self.tabs.changed.connect(self._on_tab_changed)
        tabs_row = QHBoxLayout()
        tabs_row.addWidget(self.tabs)
        tabs_row.addStretch(1)
        body.addLayout(tabs_row)
        self.pages_stack = TabPages()
        self.pages_stack.addWidget(self._build_seo_tab())
        self.pages_stack.addWidget(self._build_technical_tab())
        self.pages_stack.addWidget(self._build_performance_tab())
        self.pages_stack.addWidget(self._build_accessibility_tab())
        self.pages_stack.addWidget(self._build_ux_tab())
        self.pages_stack.addWidget(self._build_pages_tab())
        self.pages_stack.addWidget(self._build_skipped_tab())
        body.addWidget(self.pages_stack)

    @staticmethod
    def _tab_page() -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)  # nadmiar miejsca nie rozciąga kafelków
        return page, layout

    def _build_seo_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.seo_stats = {key: MiniStat(label, tooltip) for key, label, tooltip in SEO_STATS}
        self.seo_grid = TileGrid(list(self.seo_stats.values()))
        self.seo_grid.set_columns(7)
        layout.addWidget(self.seo_grid)
        self.seo_note = make_label("", "caption", wrap=True)
        layout.addWidget(self.seo_note)
        layout.addWidget(
            SectionHeader(
                "Sitemap a crawler",
                "Adresy tylko w sitemap, tylko w wynikach crawlera i wspólne",
            )
        )
        self.comparison_switch = SegmentedControl(small=True)
        for key, label in (
            ("only_sitemap", "Tylko w sitemap"),
            ("only_crawl", "Tylko crawler"),
            ("common", "Wspólne"),
        ):
            self.comparison_switch.add_segment(key, label)
        self.comparison_switch.changed.connect(self._fill_comparison)
        row = QHBoxLayout()
        row.addWidget(self.comparison_switch)
        row.addStretch(1)
        layout.addLayout(row)
        self.comparison_info = make_label("", "secondary", wrap=True)
        layout.addWidget(self.comparison_info)
        self.comparison_table = DataTable((_URL_COLUMN,))
        self.comparison_table.activated_payload.connect(self._open_url)
        layout.addWidget(self.comparison_table)
        layout.addSpacing(6)
        layout.addWidget(
            SectionHeader(
                "Problemy SEO",
                "Metadane, treść, indeksowalność, linkowanie, robots.txt i sitemap",
            )
        )
        self.seo_issues = IssueList(empty_text="Brak problemów SEO spełniających kryteria.")
        self.seo_issues.open_url.connect(self._open_url)
        layout.addWidget(self.seo_issues)
        return page

    def _build_technical_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.tech_stats = {key: MiniStat(label, tooltip) for key, label, tooltip in TECH_STATS}
        self.tech_grid = TileGrid(list(self.tech_stats.values()))
        layout.addWidget(self.tech_grid)
        self.tech_info = QWidget()
        self.tech_info_layout = QVBoxLayout(self.tech_info)
        self.tech_info_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tech_info)
        layout.addWidget(
            SectionHeader(
                "Problemy techniczne",
                "HTTP, przekierowania, HTTPS, nagłówki, zasoby, HTML i adresy URL",
            )
        )
        self.tech_issues = IssueList(
            empty_text="Brak problemów technicznych spełniających kryteria."
        )
        self.tech_issues.open_url.connect(self._open_url)
        layout.addWidget(self.tech_issues)
        return page

    def _build_performance_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.perf_empty = make_label(
            "Pomiary wydajności nie były wykonywane (obszar Wydajność albo Lighthouse wyłączony "
            "w ustawieniach audytu). Poniżej sprawdzenia wydajności z kodu HTML.",
            "secondary",
            wrap=True,
        )
        layout.addWidget(self.perf_empty)
        self.perf_panel = SitePerformancePanel()
        self.perf_panel.open_url.connect(self._open_performance_url)
        layout.addWidget(self.perf_panel)
        layout.addWidget(
            SectionHeader(
                "Problemy wydajności",
                "Metryki Lighthouse (osobno Mobile i Desktop), zasoby, obrazy, JavaScript, CSS",
            )
        )
        self.perf_issues = IssueList(empty_text="Brak problemów wydajności spełniających kryteria.")
        self.perf_issues.open_url.connect(self._open_performance_url)
        layout.addWidget(self.perf_issues)
        return page

    def _build_accessibility_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.a11y_panel = SiteAccessibilityPanel()
        self.a11y_panel.open_url.connect(self._open_accessibility_url)
        layout.addWidget(self.a11y_panel)
        layout.addWidget(
            SectionHeader(
                "Problemy dostępności",
                "axe-core na renderowanym DOM i reguły HTML – filtr WCAG, ważności i podstrony",
            )
        )
        self.a11y_issues = IssueList(empty_text="Brak problemów dostępności.", wcag_filter=True)
        self.a11y_issues.open_url.connect(self._open_accessibility_url)
        layout.addWidget(self.a11y_issues)
        return page

    def _build_ux_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.ux_panel = SiteUxPanel()
        layout.addWidget(self.ux_panel)
        layout.addWidget(
            SectionHeader(
                "Problemy UX i konwersji",
                "Filtry kategorii, ważności, podstrony i confidence; szczegóły zawierają "
                "dowód, element, HTML i źródło",
            )
        )
        self.ux_issues = IssueList(empty_text="Brak wyników UX i konwersji spełniających kryteria.")
        self.ux_issues.open_url.connect(self._open_ux_url)
        layout.addWidget(self.ux_issues)
        return page

    def _build_pages_tab(self) -> QWidget:
        page, layout = self._tab_page()
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        self.page_search = GlowLineEdit()
        self.page_search.setPlaceholderText("Szukaj adresu…")
        self.page_search.setClearButtonEnabled(True)
        self.page_search.addAction(
            svg_icon("search", 16, Colors.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition
        )
        self.page_search.textChanged.connect(self._fill_pages)
        toolbar.addWidget(self.page_search, 1)
        layout.addLayout(toolbar)
        self.page_filter = SegmentedControl(small=True)
        for key, label in _PAGE_FILTERS:
            self.page_filter.add_segment(key, label)
        self.page_filter.set_current("all")
        self.page_filter.changed.connect(self._fill_pages)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.page_filter)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self.pages_count = make_label("", "caption")
        layout.addWidget(self.pages_count)
        self.pages_table = DataTable(
            (
                _URL_COLUMN,
                TableColumn("HTTP", 64),
                TableColumn("Indeksowanie", 146),
                TableColumn("Gł.", 46),
                TableColumn("Linki", 60),
                TableColumn("Problemy", 170),
            )
        )
        self.pages_table.activated_payload.connect(self._open_page)
        layout.addWidget(self.pages_table)
        return page

    def _build_skipped_tab(self) -> QWidget:
        page, layout = self._tab_page()
        self.skipped_info = make_label("", "secondary", wrap=True)
        layout.addWidget(self.skipped_info)
        self.skipped_table = DataTable((_URL_COLUMN, TableColumn("Powód", 300)))
        layout.addWidget(self.skipped_table)
        return page

    # --- dane ------------------------------------------------------------------------------

    def create_header_actions(self) -> list[QWidget]:
        return [self.report_button]

    def activate(self, **params: object) -> None:
        site = params.get("site")
        if isinstance(site, SiteAudit):
            self.set_site(site)
        url = params.get("open_url")
        if isinstance(url, str):
            self._open_url(url)

    def set_site(self, site: SiteAudit) -> None:
        self.site = site
        self._fill_summary(site)
        self.assessment_panel.set_assessment(site.assessment)
        self._fill_tiles(site)
        self._fill_seo(site)
        self._fill_technical(site)
        pages = [page.address for page in site.analysed]
        self._fill_performance(site, pages)
        critical = {
            page.address
            for page in site.analysed
            if page.audit is not None
            and page.audit.accessibility is not None
            and page.audit.accessibility.has_critical
        }
        self.a11y_panel.set_summary(site.accessibility, critical)
        self.a11y_issues.set_issues(site.issues_in(Section.ACCESSIBILITY), pages)
        self.ux_panel.set_summary(site.ux)
        self.ux_issues.set_issues(site.issues_in(Section.UX), pages)
        self.page_search.blockSignals(True)
        self.page_search.clear()
        self.page_search.blockSignals(False)
        self.page_filter.set_current("all")
        self._fill_pages()
        skipped = site.skipped[:MAX_SKIPPED_ROWS]
        self.skipped_table.set_rows(
            [
                TableRow(cells=(item.url, item.reason), tooltip=f"{item.url}\n{item.reason}")
                for item in skipped
            ]
        )
        info = count_pl(
            len(site.skipped), "adres pominięty", "adresy pominięte", "adresów pominiętych"
        )
        if len(site.skipped) > MAX_SKIPPED_ROWS:
            info += f" – pokazano pierwsze {MAX_SKIPPED_ROWS}"
        info += ". Linki zewnętrzne (spoza zakresu) nie są wliczane."
        self.skipped_info.setText(info)
        self.skipped_table.setVisible(bool(site.skipped))
        self.tabs.set_current("seo")
        self._on_tab_changed("seo")
        self.scroll_area.verticalScrollBar().setValue(0)

    def _fill_summary(self, site: SiteAudit) -> None:
        body = self.summary.body
        clear_layout(body)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(IconBadge("layers", size=48, icon_size=22), 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(
            ElidedLabel(site.final_start_url, "summary-title", elide=Qt.TextElideMode.ElideMiddle)
        )
        meta = f"Skan witryny · {format_full_datetime(site.started_at)} · zakres: {site.scope}"
        texts.addWidget(make_label(meta, "secondary", wrap=True))
        top.addLayout(texts, 1)
        if site.cancelled:
            top.addWidget(
                make_label("Przerwano – wynik częściowy", "badge"), 0, Qt.AlignmentFlag.AlignTop
            )
        body.addLayout(top)
        methods = ", ".join(f"{name}: {count}" for name, count in site.methods().items()) or "–"
        body.addSpacing(6)
        body.addWidget(
            InfoGrid(
                [
                    ("Adres startowy", site.start_url),
                    ("Metoda pobrania", methods),
                    ("robots.txt", site.robots_summary.removeprefix("robots.txt: ") or "–"),
                    ("Sitemap", site.sitemap_summary.removeprefix("Sitemap: ") or "–"),
                ],
                columns=2,
            )
        )
        for note in site.notes:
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

    def _fill_tiles(self, site: SiteAudit) -> None:
        analysed = len(site.analysed)
        self.tiles["discovered"].set_value(
            format_number(site.discovered), "unikalnych adresów w zakresie"
        )
        problem_pages = sum(1 for page in site.analysed if page.problem_count)
        self.tiles["analysed"].set_value(
            format_number(analysed),
            f"{problem_pages} {plural_pl(problem_pages, 'strona', 'strony', 'stron')} z problemami",
        )
        self.tiles["skipped"].set_value(
            format_number(len(site.skipped)), "limity, filtry, robots.txt"
        )
        self.tiles["unavailable"].set_value(
            format_number(len(site.unavailable)),
            "odpowiedzi z kodem błędu",
            tone="warning" if site.unavailable else None,
        )
        self.tiles["failed"].set_value(
            format_number(len(site.failed)),
            "sieć, typ treści, przekierowania",
            tone="negative" if site.failed else None,
        )
        self.tiles["time"].set_value(format_seconds(site.duration_s), "łączny czas skanowania")

    def _fill_seo(self, site: SiteAudit) -> None:
        summary = site.seo
        for key, stat in self.seo_stats.items():
            value = getattr(summary, key, 0) if summary else 0
            tone = "negative" if key in PROBLEM_STATS and value else ""
            if key == "indexable" and value:
                tone = "positive"
            stat.set_value(format_number(value), tone=tone)
        notes = []
        if summary and summary.unknown:
            notes.append(f"Strony o nieznanej indeksowalności (błąd pobrania): {summary.unknown}.")
        if summary and summary.redirecting_links:
            notes.append(f"Linki do przekierowań: {summary.redirecting_links}.")
        if summary and summary.top_issues:
            found = [site.issue(rule_id) for rule_id in summary.top_issues]
            names = ", ".join(f"{i.title} ({i.affected_url_count})" for i in found if i)
            notes.append(f"Najczęstsze problemy SEO: {names}.")
        self.seo_note.setText(" ".join(notes))
        self.seo_note.setVisible(bool(notes))
        self.comparison_switch.setEnabled(site.sitemap_comparison is not None)
        self.comparison_switch.set_current("only_sitemap")
        self._fill_comparison("only_sitemap")
        pages = [page.address for page in site.analysed]
        self.seo_issues.set_issues(site.issues_in(Section.SEO), pages)

    def _fill_performance(self, site: SiteAudit, pages: list[str]) -> None:
        self.perf_empty.setVisible(site.performance is None)
        self.perf_panel.setVisible(site.performance is not None)
        self.perf_panel.set_site_performance(site.performance)
        self.perf_issues.set_issues(site.issues_in(Section.PERFORMANCE), pages)

    def _fill_comparison(self, key: str) -> None:
        site = self.site
        comparison = site.sitemap_comparison if site else None
        if comparison is None:
            self.comparison_info.setText(
                "Sitemap nie była analizowana (wyłączona w ustawieniach audytu)."
            )
            self.comparison_table.set_rows([])
            self.comparison_table.hide()
            return
        urls = getattr(comparison, key)
        self.comparison_info.setText(
            f"Tylko w sitemap: {len(comparison.only_sitemap)} · tylko crawler (indeksowalne): "
            f"{len(comparison.only_crawl)} · wspólne: {len(comparison.common)}."
        )
        rows = [TableRow(cells=(url,), payload=url) for url in urls[:MAX_COMPARISON_ROWS]]
        self.comparison_table.set_rows(rows)
        self.comparison_table.setVisible(bool(rows))

    def _fill_technical(self, site: SiteAudit) -> None:
        summary = site.technical
        for key, stat in self.tech_stats.items():
            value = getattr(summary, key, 0) if summary else 0
            tone = "negative" if key not in ("status_2xx", "status_3xx") and value else ""
            stat.set_value(format_number(value), tone=tone)
        clear_layout(self.tech_info_layout)
        if summary:
            resources = (
                f"sprawdzone CSS/JS: {summary.checked_resources}, brakujące zasoby: "
                f"{summary.missing_resources}"
            )
            self.tech_info_layout.addWidget(
                InfoGrid(
                    [
                        ("HTTPS", summary.https or "–"),
                        ("HTTP → HTTPS", summary.http_to_https or "–"),
                        ("Wariant www", summary.host_consistency or "–"),
                        ("Zasoby", resources),
                    ],
                    columns=2,
                )
            )
        pages = [page.address for page in site.analysed]
        self.tech_issues.set_issues(site.issues_in(Section.TECHNICAL), pages)

    def _fill_pages(self) -> None:
        site = self.site
        if site is None:
            return
        mode = self.page_filter.current()
        text = self.page_search.text().strip().lower()
        pages = []
        for page in site.pages:
            insight = site.insights.get(page.address)
            if mode == "problems" and not page.problem_count:
                continue
            if mode == "failed" and page.ok:
                continue
            if mode == "not_indexable" and (
                insight is None or insight.indexability.status is Indexability.INDEXABLE
            ):
                continue
            if text and text not in page.url.lower() and text not in page.address.lower():
                continue
            pages.append(page)
        self.pages_table.set_rows([_page_row(page, site) for page in pages])
        total = len(site.pages)
        self.pages_count.setText(
            f"Widoczne: {len(pages)} z {total} · dwuklik lub Enter otwiera szczegóły podstrony"
        )

    # --- akcje -----------------------------------------------------------------------------

    def _open_url(self, payload: object, section: str = "all") -> None:
        if not isinstance(payload, str) or self.site is None:
            return
        page = self.site.page(payload)
        if page is None:
            self.context.notify(f"Ten adres nie był analizowany jako podstrona: {payload}", "info")
            return
        self._open_page(page, section)

    def _open_assessment_rule(self, rule_id: str, category: str) -> None:
        if category not in _TABS:
            return
        self.select_tab(category)
        issue_lists = {
            "seo": self.seo_issues,
            "technical": self.tech_issues,
            "performance": self.perf_issues,
            "accessibility": self.a11y_issues,
            "ux": self.ux_issues,
        }
        issue_list = issue_lists.get(category)
        if issue_list is not None:
            issue_list.search.setText(rule_id)
            self.scroll_area.ensureWidgetVisible(self.details_card, 0, 30)

    def _open_performance_url(self, url: str) -> None:
        self._open_url(url, section="performance")

    def _open_accessibility_url(self, url: str) -> None:
        self._open_url(url, section="accessibility")

    def _open_ux_url(self, url: str) -> None:
        self._open_url(url, section="ux")

    def _open_page(self, payload: object, section: str = "all") -> None:
        if not isinstance(payload, PageRecord) or self.site is None:
            return
        if payload.audit is None:
            self.context.notify(
                f"Tej strony nie przeanalizowano: {payload.error or 'brak danych'}", "warning"
            )
            return
        site_issues = [
            issue
            for issue in self.site.issues
            if issue.rule_id.startswith("site.") and payload.address in issue.affected_urls
        ]
        self.context.navigate(
            "page_result",
            audit=payload.audit,
            from_site=True,
            insight=self.site.insights.get(payload.address),
            site_issues=site_issues,
            section=section,
        )

    def select_tab(self, key: str) -> None:
        self.tabs.set_current(key)

    def _on_tab_changed(self, key: str) -> None:
        self.pages_stack.setCurrentIndex(_TABS.index(key))

    def on_content_width_changed(self, width: int) -> None:
        self.ai_panel.arrange(width)
        self.assessment_panel.set_columns(width)
        self.tile_grid.set_columns(6 if width >= 1150 else 2)
        self.seo_grid.set_columns(7 if width >= 1150 else 4 if width >= 800 else 2)
        self.tech_grid.set_columns(8 if width >= 1150 else 4 if width >= 800 else 2)
        # Siedem kart po Etapie 10 mieści się bez ściskania dopiero na bardzo szerokim obszarze.
        self.tabs.set_icons_visible(width >= 1300)
        self.tabs.button("technical").setText("Techniczne" if width >= 950 else "Tech.")
        self.tabs.button("performance").setText("Wydajność" if width >= 950 else "Wydajn.")
        self.tabs.button("pages").setText("Podstrony" if width >= 950 else "Strony")
        self.tabs.button("accessibility").setText("Dostępność" if width >= 950 else "Dostęp.")
        self.tabs.button("ux").setText("UX i konwersja" if width >= 950 else "UX")
        self.perf_panel.set_columns(5 if width >= 1000 else 3)
        self.a11y_panel.set_columns(6 if width >= 1000 else 3)
        self.ux_panel.set_columns(6 if width >= 1000 else 3)
