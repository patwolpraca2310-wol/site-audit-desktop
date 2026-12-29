"""Widok podsumowania Etapów 11–13 dla strony i witryny."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication
from tests.test_crawler import crawl

from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import RuleStatus
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView

GOOD = """<!doctype html><html lang="pl"><head><meta charset="utf-8">
<title>Profesjonalna oferta usług dla firm</title><meta name="description" content="Poznaj
profesjonalną ofertę usług dla firm i skontaktuj się z naszym zespołem."></head><body>
<nav><a href="/">Start</a><a href="/oferta">Oferta</a><a href="/kontakt">Kontakt</a></nav>
<main><h1>Usługi dla firm</h1><p>Pomagamy firmom planować i realizować ważne projekty. Nasz
zespół prowadzi klienta od konsultacji do wdrożenia i zapewnia bezpośredni kontakt.</p>
<a href="/kontakt">Poproś o wycenę</a></main><footer><a href="tel:+48123456789">Zadzwoń
</a><a href="mailto:biuro@example.com">Napisz</a></footer></body></html>"""
WEAK = "<html><body><h3>Witamy</h3><p>Tekst.</p></body></html>"


@pytest.fixture
def assessment_page_view(main_window: MainWindow, qapp: QApplication) -> PageResultView:
    audit = with_page_assessment(AuditEngine().analyze_html(WEAK, source="fixture"))
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    main_window.navigate_to("page_result", audit=audit)
    qapp.processEvents()
    return view


@pytest.fixture
def assessment_site_view(
    main_window: MainWindow, qapp: QApplication
) -> tuple[SiteResultView, SiteAudit]:
    site, _http = crawl(
        {
            "https://example.com/": GOOD,
            "https://example.com/oferta": WEAK,
            "https://example.com/kontakt": GOOD,
        },
        check_resources=False,
        use_sitemap=False,
    )
    site = with_site_assessment(site)
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    main_window.navigate_to("site_result", site=site)
    qapp.processEvents()
    return view, site


def test_page_shows_overall_categories_priorities_and_coverage(
    assessment_page_view: PageResultView,
) -> None:
    view = assessment_page_view
    assert view.assessment_panel.isVisibleTo(view)
    assert view.assessment_panel.score_ring._score is not None
    assert "Audyt objął 1 stronę." in view.assessment_panel.summary_text.text()
    assert view.assessment_panel.coverage.text()
    assert all(stat.value_label.text() for stat in view.assessment_panel.category_stats.values())


def test_site_shows_top_problems_quick_wins_strengths_and_priority_counts(
    assessment_site_view: tuple[SiteResultView, SiteAudit],
) -> None:
    view, site = assessment_site_view
    assert site.assessment is not None
    assert view.assessment_panel.isVisibleTo(view)
    assert view.assessment_panel.top_column.count() > 1
    assert view.assessment_panel.strengths.text()
    assert all(stat.value_label.text() for stat in view.assessment_panel.priority_stats.values())


def test_summary_problem_opens_matching_detailed_section(
    assessment_page_view: PageResultView, qapp: QApplication
) -> None:
    view = assessment_page_view
    assert view.audit is not None and view.audit.assessment is not None
    item = view.audit.assessment.priorities.top_issues[0]
    view.assessment_panel.open_rule.emit(item.rule_id, item.category.value)
    qapp.processEvents()
    assert view.section_switch.current() == item.category.value
    assert view.search.text() == item.rule_id
    assert view.status_filter.currentData() == "all"


def test_site_summary_problem_opens_tab_and_filters_issue(
    assessment_site_view: tuple[SiteResultView, SiteAudit], qapp: QApplication
) -> None:
    view, site = assessment_site_view
    assert site.assessment is not None and site.assessment.priorities.top_issues
    item = site.assessment.priorities.top_issues[0]
    view.assessment_panel.open_rule.emit(item.rule_id, item.category.value)
    qapp.processEvents()
    assert view.tabs.current() == item.category.value
    issue_lists = {
        ScoreCategory.SEO: view.seo_issues,
        ScoreCategory.TECHNICAL: view.tech_issues,
        ScoreCategory.PERFORMANCE: view.perf_issues,
        ScoreCategory.ACCESSIBILITY: view.a11y_issues,
        ScoreCategory.UX: view.ux_issues,
    }
    assert issue_lists[item.category].search.text() == item.rule_id


@pytest.mark.parametrize("size", [(980, 640), (1360, 860)])
def test_assessment_ui_is_responsive_without_hiding_existing_tabs(
    assessment_site_view: tuple[SiteResultView, SiteAudit],
    main_window: MainWindow,
    qapp: QApplication,
    size: tuple[int, int],
) -> None:
    view, _site = assessment_site_view
    main_window.resize(*size)
    qapp.processEvents()
    width = view.content_width()
    expected = 5 if width >= 1050 else 3 if width >= 760 else 2
    assert view.assessment_panel.category_grid.columns == expected
    assert view.assessment_panel.summary_text.wordWrap()
    assert view.scroll_area.horizontalScrollBar().maximum() == 0
    for key in ("seo", "technical", "performance", "accessibility", "ux"):
        assert view.tabs.button(key).isVisibleTo(view)


def test_manual_review_is_visible_but_not_scored_as_problem(
    assessment_page_view: PageResultView,
) -> None:
    view = assessment_page_view
    assert view.audit is not None and view.audit.assessment is not None
    manual = [item for item in view.audit.assessment.priorities.items if item.manual_review]
    assert manual and all(item.status is RuleStatus.UNVERIFIABLE for item in manual)
    assert int(view.assessment_panel.manual_stat.value_label.text()) == len(manual)
