from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication
from tests.test_crawler import crawl

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import RuleCategory
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.models import AuditCategory
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView

GOOD = """
<html lang="pl"><body><nav><a href="/">Strona główna</a><a href="/oferta">Oferta</a>
<a href="/kontakt">Kontakt</a></nav><main><h1>Oferta</h1><a class="cta" href="/kontakt">
Poproś o wycenę</a><section>Opinie klientów</section><form><label for="email">E-mail</label>
<input id="email" type="email" autocomplete="email"><button>Wyślij</button></form></main>
<footer><a href="tel:+48123456789">Zadzwoń +48 123 456 789</a></footer></body></html>
"""
WEAK = "<html><body><p>Brak ważnych elementów.</p></body></html>"


@pytest.fixture
def page_view(main_window: MainWindow, qapp: QApplication) -> PageResultView:
    audit = AuditEngine().analyze_html(GOOD, source="fixture", categories=(AuditCategory.UX,))
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    main_window.navigate_to("page_result", audit=audit)
    qapp.processEvents()
    return view


@pytest.fixture
def site_view(main_window: MainWindow, qapp: QApplication) -> tuple[SiteResultView, SiteAudit]:
    routes = {
        "https://example.com/": GOOD,
        "https://example.com/oferta": WEAK,
        "https://example.com/kontakt": GOOD,
    }
    site, _http = crawl(routes, check_resources=False, use_sitemap=False)
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    main_window.navigate_to("site_result", site=site)
    qapp.processEvents()
    return view, site


def test_page_has_ux_section_panel_and_manual_review(
    page_view: PageResultView, qapp: QApplication
) -> None:
    page_view.set_section("ux")
    page_view.set_status_filter("all")
    qapp.processEvents()
    assert page_view.ux_card.isVisibleTo(page_view)
    assert any(item.result.rule_id.startswith("ux.manual.") for item in page_view.visible_items())


def test_page_confidence_filter(page_view: PageResultView, qapp: QApplication) -> None:
    page_view.set_section("ux")
    page_view.set_status_filter("all")
    page_view.confidence_filter.setCurrentIndex(page_view.confidence_filter.findData("low"))
    qapp.processEvents()
    assert page_view.visible_items()
    assert all(item.result.confidence == "low" for item in page_view.visible_items())


def test_site_has_ux_tab_summary_and_filters(site_view, qapp: QApplication) -> None:
    view, site = site_view
    view.select_tab("ux")
    qapp.processEvents()
    assert site.ux is not None and view.ux_panel.isVisibleTo(view)
    assert view.ux_issues.items
    assert view.ux_issues.confidence_filter.isVisibleTo(view)


def test_site_ux_category_page_search_and_confidence_filters(site_view, qapp: QApplication) -> None:
    view, _site = site_view
    view.select_tab("ux")
    ux = view.ux_issues
    ux.search.setText("CTA")
    qapp.processEvents()
    assert ux.visible_items()
    ux.search.clear()
    ux.category_filter.setCurrentIndex(1)
    ux.page_filter.setCurrentIndex(1)
    ux.confidence_filter.setCurrentIndex(ux.confidence_filter.findData("medium"))
    qapp.processEvents()
    assert all(item.issue.confidence == "medium" for item in ux.visible_items())


@pytest.mark.parametrize("size", [(980, 640), (1360, 860)])
def test_ux_views_are_responsive_at_required_sizes(
    site_view, main_window: MainWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    view, _site = site_view
    main_window.resize(*size)
    view.select_tab("ux")
    qapp.processEvents()
    assert view.ux_panel.width() > 0
    expected = 6 if view.content_width() >= 1000 else 3
    assert view.ux_panel.grid.columns == expected


def test_ux_results_use_separate_category(page_view: PageResultView) -> None:
    assert page_view.audit is not None
    assert any(result.category is RuleCategory.UX for result in page_view.audit.results)
