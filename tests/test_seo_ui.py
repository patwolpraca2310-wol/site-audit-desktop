"""Etapy 6–7 w interfejsie: zakładki SEO i Techniczne wyniku witryny, filtry listy problemów
(kategoria, ważność, zakres, podstrona, wyszukiwanie), rozwijane dowody, przejście do podstrony
z kontekstem witryny, sekcje i filtr ważności wyniku strony, brak ostrzeżeń Qt."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication
from tests.test_site_seo import BASE, canonical, run, seo_page, sitemap

from audyt_stron.core.audit.models import IssueScope, Section, Severity
from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView
from audyt_stron.ui.widgets.issue_list import IssueList
from audyt_stron.ui.widgets.table import DataTable


def demo_site() -> SiteAudit:
    return run(
        {
            "/": seo_page(
                "Start", "/a", "/b", "/brak", "/stara", "/przeniesiona", head=canonical("/")
            ),
            "/przeniesiona": (301, f"{BASE}/cel"),
            "/cel": seo_page("Cel przekierowania | Firma"),
            "/a": seo_page("Usługa | Firma", description="Opis wspólny.", h1=""),
            "/b": seo_page("Usługa | Firma", description="Opis wspólny."),
            "/ukryta": seo_page("Ukryta", head='<meta name="robots" content="noindex">'),
            "/stara": (301, f"{BASE}/a"),
            "/sitemap.xml": sitemap(f"{BASE}/", f"{BASE}/ukryta", f"{BASE}/brak"),
        }
    )


@pytest.fixture
def site_view(main_window: MainWindow, qapp: QApplication) -> tuple[SiteResultView, SiteAudit]:
    site = demo_site()
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    main_window.navigate_to("site_result", site=site)
    qapp.processEvents()
    return view, site


def visible_rules(issues: IssueList) -> set[str]:
    return {item.issue.rule_id for item in issues.visible_items()}


def test_seo_tab_summary_and_filters(site_view: tuple[SiteResultView, SiteAudit]) -> None:
    view, site = site_view
    assert site.seo is not None
    assert view.seo_stats["duplicate_titles"].value_label.text() == "2"
    assert view.seo_stats["noindex"].value_label.text() == str(site.seo.noindex)
    assert view.seo_stats["broken_internal_links"].value_label.text() == "1"
    issues = view.seo_issues
    assert len(issues.items) == len(site.issues_in(Section.SEO))
    assert all(item.issue.section is Section.SEO for item in issues.items)
    # kategoria › podkategoria
    index = issues.category_filter.findText("SEO › Duplikaty")
    assert index > 0
    issues.category_filter.setCurrentIndex(index)
    assert visible_rules(issues) >= {"site.seo.duplicate_title"}
    assert all(item.issue.subcategory == "Duplikaty" for item in issues.visible_items())
    issues.category_filter.setCurrentIndex(0)
    # ważność i zakres
    issues.severity_filter.setCurrentIndex(issues.severity_filter.findData(Severity.HIGH.value))
    assert all(item.issue.severity is Severity.HIGH for item in issues.visible_items())
    issues.severity_filter.setCurrentIndex(0)
    issues.scope_filter.setCurrentIndex(issues.scope_filter.findData(IssueScope.SITE_WIDE.value))
    assert issues.visible_items()
    assert all(item.issue.scope is IssueScope.SITE_WIDE for item in issues.visible_items())
    issues.scope_filter.setCurrentIndex(0)
    # konkretna podstrona i wyszukiwanie po adresie
    issues.select_page(f"{BASE}/a")
    assert issues.visible_items()
    assert all(f"{BASE}/a" in item.issue.affected_urls for item in issues.visible_items())
    issues.select_page(None)
    issues.search.setText("sitemap")
    assert all(item.matches("sitemap") for item in issues.visible_items())
    issues.search.clear()


def test_issue_evidence_and_page_context(
    site_view: tuple[SiteResultView, SiteAudit], main_window: MainWindow
) -> None:
    view, _site = site_view
    item = next(i for i in view.seo_issues.items if i.issue.rule_id == "site.seo.duplicate_title")
    item.set_expanded(True)
    assert item.details is not None
    table = item.details.findChild(DataTable)
    assert table is not None and table.row_count() == len(item.issue.evidence)
    assert {table.payload_at(row) for row in range(table.row_count())} == set(
        item.issue.affected_urls
    )
    item.open_url.emit(f"{BASE}/a")
    assert main_window.current_key == "page_result"
    page = main_window.view("page_result")
    assert isinstance(page, PageResultView)
    assert page.context_card.isVisibleTo(page)
    assert {i.issue.rule_id for i in page.site_issues.items} >= {"site.seo.duplicate_title"}
    assert all(i.issue.rule_id.startswith("site.") for i in page.site_issues.items)
    # z dowodu na karcie kontekstu można przejść do innej podstrony
    page.site_issues.open_url.emit(f"{BASE}/b")
    assert main_window.current_key == "page_result"
    assert page.audit is not None and page.audit.source == f"{BASE}/b"
    assert not page.back_button.isHidden()
    # sekcje i ważność w wyniku strony
    page.set_status_filter("all")
    page.set_section(Section.TECHNICAL.value)
    assert page.visible_items()
    assert all(i.result.section is Section.TECHNICAL for i in page.visible_items())
    page.set_section("all")
    page.set_severity_filter(Severity.HIGH)
    assert all(i.result.severity is Severity.HIGH for i in page.visible_items())


def test_unknown_url_from_context_only_notifies(
    site_view: tuple[SiteResultView, SiteAudit], main_window: MainWindow
) -> None:
    view, _site = site_view
    view._open_url(f"{BASE}/a")
    page = main_window.view("page_result")
    assert isinstance(page, PageResultView)
    page.site_issues.open_url.emit("https://obca-domena.example/x")
    assert main_window.current_key == "site_result"  # adres nieanalizowany – zostajemy w witrynie


def test_technical_tab_and_pages(site_view: tuple[SiteResultView, SiteAudit]) -> None:
    view, site = site_view
    assert site.technical is not None
    assert view.tech_stats["status_4xx"].value_label.text() == "1"
    assert view.tech_stats["status_3xx"].value_label.text() == str(site.technical.status_3xx)
    assert len(view.tech_issues.items) == len(site.issues_in(Section.TECHNICAL))
    assert view.tech_info_layout.count() == 1
    view.select_tab("pages")
    view.page_filter.set_current("not_indexable")
    rows = [view.pages_table.payload_at(r) for r in range(view.pages_table.row_count())]
    assert rows
    for record in rows:
        assert isinstance(record, PageRecord)
        assert site.insights[record.address].indexability.status.value != "indexable"
    view.select_tab("seo")
    view.comparison_switch.set_current("only_sitemap")
    only = {view.comparison_table.payload_at(r) for r in range(view.comparison_table.row_count())}
    assert f"{BASE}/brak" in only


def test_tab_switch_does_not_stretch_tiles(
    site_view: tuple[SiteResultView, SiteAudit], qapp: QApplication
) -> None:
    # Regresja z weryfikacji ręcznej: po przejściu z wysokiej zakładki SEO kafelki zakładki
    # Techniczne rozciągały się na całą dawną wysokość.
    view, _site = site_view
    view.select_tab("seo")
    qapp.processEvents()
    seo_height = view.pages_stack.height()
    view.select_tab("technical")
    qapp.processEvents()
    tile = view.tech_stats["status_2xx"]
    assert tile.height() <= tile.sizeHint().height() + 4
    view.select_tab("skipped")  # krótka zakładka – kontener nie zachowuje wysokości SEO
    qapp.processEvents()
    assert view.pages_stack.height() < seo_height / 2


def test_pages_table_shows_analysed_address(
    site_view: tuple[SiteResultView, SiteAudit],
) -> None:
    view, site = site_view
    view.select_tab("pages")
    cells = {
        view.pages_table.proxy.index(row, 0).data() for row in range(view.pages_table.row_count())
    }
    redirected = next(p for p in site.pages if p.url.endswith("/przeniesiona"))
    assert redirected.address == f"{BASE}/cel"
    assert redirected.address in cells and redirected.url not in cells


def test_site_views_produce_no_qt_warnings(
    qt_warnings: list[str], main_window: MainWindow, qapp: QApplication
) -> None:
    site = demo_site()
    main_window.navigate_to("site_result", site=site)
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    for tab in ("seo", "technical", "accessibility", "pages", "skipped"):
        view.select_tab(tab)
        qapp.processEvents()
    for item in view.seo_issues.items[:5]:
        item.set_expanded(True)
    for size in ((980, 640), (1600, 900), (1280, 800)):
        main_window.resize(*size)
        qapp.processEvents()
    view._open_url(f"{BASE}/a")
    qapp.processEvents()
    relevant = [m for m in qt_warnings if "propagateSizeHints" not in m]
    assert relevant == []
