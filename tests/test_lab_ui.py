"""Etapy 8–9 w interfejsie: zakładki Wydajność i Dostępność wyniku witryny, panel wydajności
strony (osobno Mobile i Desktop, dane terenowe, źródło), filtry WCAG/ważności/podstrony,
szczegóły problemów (HTML, selektor, zalecenie), postęp pomiarów, formularz i Ustawienia."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QLabel
from tests.lab_fakes import FakeBrowserFetcher, FakeLighthouse, FakePage, FakePageSpeed, factories
from tests.test_accessibility import page_with
from tests.test_crawler import crawl
from tests.test_site_seo import seo_page

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import PageAudit, Section, Severity
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.crawl.models import CrawlProgress, LabProgress, SiteAudit
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import run_page_lab, run_site_lab
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.perf.models import FormFactor
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.audit_progress import AuditProgressView
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.settings import SettingsView
from audyt_stron.ui.views.site_result import SiteResultView
from audyt_stron.ui.widgets.results import IssueItem, RuleItem

ALL = tuple(AuditCategory)
BASE = "https://example.com"
SITE = {
    f"{BASE}/": seo_page("Firma", "/a", "/b"),
    f"{BASE}/a": seo_page("A | Firma", "/"),
    f"{BASE}/b": seo_page("B | Firma", "/"),
}


def lab_site(*, perf_desktop: bool = True) -> SiteAudit:
    site, _ = crawl(SITE, check_resources=False)
    browser = FakeBrowserFetcher()
    pages = {
        f"{BASE}/": page_with("image-alt", "color-contrast"),
        f"{BASE}/a": page_with("image-alt", "label"),
        f"{BASE}/b": page_with("image-alt"),
    }
    browser.page_factory = lambda url: pages[url]
    settings = AuditOptions(use_pagespeed=True, perf_desktop=perf_desktop)
    return run_site_lab(
        site,
        settings,
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser, FakePageSpeed()),
    )


def lab_page(*, use_pagespeed: bool = False) -> PageAudit:
    audit = AuditEngine().analyze_html(
        '<html lang="pl"><title>x</title><img src="a.png"><p>x</p></html>', source=f"{BASE}/"
    )
    browser = FakeBrowserFetcher()
    browser.page_factory = lambda url: FakePage()
    return run_page_lab(
        audit,
        f"{BASE}/",
        AuditOptions(use_pagespeed=use_pagespeed),
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser, FakePageSpeed(with_field=False)),
    )


@pytest.fixture
def site_view(main_window: MainWindow, qapp: QApplication) -> tuple[SiteResultView, SiteAudit]:
    site = lab_site()
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    main_window.navigate_to("site_result", site=site)
    qapp.processEvents()
    return view, site


def test_performance_tab_shows_modes_separately(
    site_view: tuple[SiteResultView, SiteAudit], qapp: QApplication
) -> None:
    view, site = site_view
    view.select_tab("performance")
    qapp.processEvents()
    panel = view.perf_panel
    assert panel.isVisibleTo(view) and not view.perf_empty.isVisibleTo(view)
    assert panel.mode_switch.current() == "mobile"
    assert panel.stats["average"].value_label.text() == "8"
    assert panel.stats["poor"].value_label.text() == "3"
    assert panel.stats["inp"].value_label.text() == "240 ms"  # tylko z danych użytkowników
    panel.mode_switch.set_current("desktop")
    qapp.processEvents()
    assert panel.stats["average"].value_label.text() == "22"  # Desktop – osobne wyniki
    assert panel.table.row_count() == 3
    note_texts = []
    for index in range(panel.notes.count()):
        item = panel.notes.itemAt(index)
        widget = item.widget() if item is not None else None
        assert isinstance(widget, QLabel)
        note_texts.append(widget.text())
    notes = " ".join(note_texts)
    assert "PageSpeed Insights" in notes and "Lighthouse 13.5.0" in notes
    issues = view.perf_issues
    assert issues.items and all(item.issue.section is Section.PERFORMANCE for item in issues.items)
    rule_ids = {item.issue.rule_id for item in issues.items}
    assert {"perf.mobile.lcp", "perf.desktop.lcp"} <= rule_ids
    # Tabela stron otwiera szczegóły strony z sekcją Wydajność.
    panel.open_url.emit(f"{BASE}/a")
    qapp.processEvents()
    window = view.window()
    assert isinstance(window, MainWindow) and window.current_key == "page_result"
    page_view = window.view("page_result")
    assert isinstance(page_view, PageResultView)
    assert page_view.section_switch.current() == "performance"
    assert page_view.perf_card.isVisibleTo(page_view)


def test_page_performance_panel_modes_field_and_source(
    main_window: MainWindow, qapp: QApplication
) -> None:
    audit = lab_page(use_pagespeed=True)
    main_window.navigate_to("page_result", audit=audit, section="performance")
    qapp.processEvents()
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    assert view.perf_card.isVisibleTo(view) and view.section_switch.current() == "performance"
    panel = view.perf_panel
    texts = " ".join(label.text() for label in panel.findChildren(QLabel))
    assert "Lighthouse (lokalnie)" in texts and "dane laboratoryjne" in texts
    assert "Performance Score Mobile: 8/100" in texts
    assert "Brak wystarczających danych terenowych" in texts
    assert "INP: brak w pomiarze laboratoryjnym" in texts
    panel.mode_switch.set_current("desktop")
    qapp.processEvents()
    texts = " ".join(label.text() for label in panel.findChildren(QLabel))
    assert "Performance Score Desktop: 22/100" in texts
    assert all(item.result.section is Section.PERFORMANCE for item in view.visible_items())
    view.set_section("accessibility")
    qapp.processEvents()
    assert not view.perf_card.isVisibleTo(view) and view.a11y_card.isVisibleTo(view)


def test_accessibility_tab_summary_filters_and_details(
    site_view: tuple[SiteResultView, SiteAudit], qapp: QApplication
) -> None:
    view, site = site_view
    view.select_tab("accessibility")
    qapp.processEvents()
    panel = view.a11y_panel
    assert panel.stats["analysed"].value_label.text() == "3"
    assert panel.stats["clean"].value_label.text() == "0"
    assert panel.stats["critical"].value_label.text() == "3"
    assert panel.table.row_count() == 3 and panel.manual.checks
    assert any(c.key == "keyboard" for c in panel.manual.checks)
    issues = view.a11y_issues
    assert issues.wcag_filter.isVisibleTo(view)
    # filtr WCAG
    issues.select_wcag("1.4.3")
    assert {item.issue.rule_id for item in issues.visible_items()} == {"axe.color-contrast"}
    issues.select_wcag(None)
    # filtr ważności (critical → krytyczna)
    issues.severity_filter.setCurrentIndex(issues.severity_filter.findData(Severity.CRITICAL.value))
    assert {item.issue.rule_id for item in issues.visible_items()} >= {"axe.image-alt", "axe.label"}
    issues.severity_filter.setCurrentIndex(0)
    # filtr podstrony i wyszukiwanie
    issues.select_page(f"{BASE}/b")
    assert all(f"{BASE}/b" in item.issue.affected_urls for item in issues.visible_items())
    issues.select_page(None)
    issues.search.setText("kontrast")
    assert "axe.color-contrast" in {item.issue.rule_id for item in issues.visible_items()}
    issues.search.clear()
    # szczegóły: HTML, selektor, zalecenie, WCAG
    item = next(i for i in issues.items if i.issue.rule_id == "axe.color-contrast")
    item.set_expanded(True)
    qapp.processEvents()
    assert isinstance(item, IssueItem) and item.details is not None
    joined = " ".join(label.text() for label in item.details.findChildren(QLabel))
    assert "WCAG 1.4.3 Kontrast (minimum)" in joined and "wpływ według axe-core" in joined
    assert "Zalecenie" in joined and "4,5:1" in joined
    assert item.preview.text().startswith("<p")
    assert "Selektor:" in item.preview_extra.text() and "Kolor tła" in item.preview_extra.text()
    assert item.evidence_table.source_model.columns[1].title == "Element (selektor)"


def test_page_rule_details_show_selector_html_and_extra(
    main_window: MainWindow, qapp: QApplication
) -> None:
    audit = lab_page()
    main_window.navigate_to("page_result", audit=audit)
    qapp.processEvents()
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    view.set_status_filter("all")
    view.set_section("accessibility")
    item = next(i for i in view.items if i.result.rule_id == "axe.color-contrast")
    item.set_expanded(True)
    qapp.processEvents()
    assert isinstance(item, RuleItem) and item.details is not None
    labels = " ".join(label.text() for label in item.details.findChildren(QLabel))
    assert "Selektor:" in labels and "Kolor tekstu: #b5b5b5" in labels
    assert "<p" in labels and "WCAG 1.4.3" in labels
    replaced = view.a11y_panel.summary
    assert replaced.count() > 0


def test_progress_view_shows_lab_stage_mode_and_counts(
    main_window: MainWindow, qapp: QApplication
) -> None:
    view = main_window.view("audit_progress")
    assert isinstance(view, AuditProgressView)
    view.start(AuditRequest(AuditKind.SITE, f"{BASE}/", ALL))
    lab = LabProgress("Lighthouse", f"{BASE}/a", "Desktop", done=3, total=8, errors=1)
    view.show_progress(
        CrawlProgress(
            f"{BASE}/a",
            5,
            0,
            5,
            0,
            0,
            0,
            50,
            12.0,
            phase="Pomiary wydajności i dostępności",
            lab=lab,
        )
    )
    text = view.phase_label.text()
    assert "Lighthouse – Desktop" in text and "Ukończono 3 z 8" in text
    assert "pozostało 5" in text and "nieudane: 1" in text
    assert view.bar.value == pytest.approx(3 / 8)
    assert f"{BASE}/a" in view.current_label.full_text()
    view.stop()


def test_new_audit_form_builds_lab_options(main_window: MainWindow, qapp: QApplication) -> None:
    main_window.navigate_to("new_audit")
    view = main_window.view("new_audit")
    assert isinstance(view, NewAuditView)
    assert view.audit_options() == AuditOptions()  # wartości domyślne formularza
    assert view.tools_label.text()  # stan narzędzi widoczny w formularzu
    # Informacja o ruchu własnym Chrome z Lighthouse do usług Google: widoczna tylko przy pomiarze.
    assert "Google" in view.google_note.text() and "Chrome" in view.google_note.text()
    assert not view.google_note.isHidden()
    view.lighthouse_mode.set_current("mobile")
    view.pagespeed_chip.setChecked(True)
    view.axe_chip.setChecked(False)
    view.url_scope.set_current("site")
    view.lighthouse_pages.setValue(3)
    options = view.audit_options()
    assert (options.perf_mobile, options.perf_desktop) == (True, False)
    assert options.use_pagespeed and not options.run_axe and options.lighthouse_max_pages == 3
    view.lighthouse_mode.set_current("off")
    assert not view.audit_options().lighthouse_enabled
    assert not view.pagespeed_chip.isEnabled()
    assert view.google_note.isHidden()  # bez Lighthouse nie uruchamiamy tej przeglądarki
    view.category_chips[AuditCategory.ACCESSIBILITY].setChecked(False)
    assert not view.axe_chip.isEnabled()
    view.lighthouse_mode.set_current("both")
    view.url_input.setText("example.com")
    assert "Lighthouse: do 3 stron, mobile i desktop" in view.start_hint.text()


def test_settings_show_tools(main_window: MainWindow, qapp: QApplication) -> None:
    main_window.navigate_to("settings")
    view = main_window.view("settings")
    assert isinstance(view, SettingsView)
    names = []
    for row in range(view.tools_grid.rowCount()):
        item = view.tools_grid.itemAtPosition(row, 0)
        if item is None:
            continue
        widget = item.widget()
        assert isinstance(widget, QLabel)
        names.append(widget.text())
    assert names == ["Node.js", "Lighthouse", "Chromium", "axe-core", "Playwright"]


def test_lab_views_emit_no_qt_warnings(
    main_window: MainWindow, qapp: QApplication, qt_warnings: list[str]
) -> None:
    site = lab_site(perf_desktop=False)
    main_window.navigate_to("site_result", site=site)
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    for tab in ("performance", "accessibility", "seo"):
        view.select_tab(tab)
        qapp.processEvents()
    assert view.perf_panel.mode_switch.isHidden()  # jeden tryb – bez przełącznika
    assert FormFactor.DESKTOP not in (site.performance.modes if site.performance else ())
    main_window.resize(980, 640)
    qapp.processEvents()
    main_window.resize(1360, 860)
    qapp.processEvents()
    # „propagateSizeHints” zgłasza tylko wtyczka offscreen używana w testach (jak w Etapach 6–7).
    assert [m for m in qt_warnings if "propagateSizeHints" not in m] == []
