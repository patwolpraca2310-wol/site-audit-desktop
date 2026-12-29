"""Etap 9: moduł Accessibility bez Chromium – wyniki axe-core (prawdziwy wynik przycięty do pliku
testowego), WCAG z tagów, mapowanie wpływu na ważność, zastępowanie reguł HTML, ręczna
weryfikacja, grupowanie problemów wielu stron, podsumowanie witryny, błędy i anulowanie."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

import pytest
from tests.lab_fakes import FakeBrowserFetcher, FakeLighthouse, FakePage, factories, fixture
from tests.test_crawler import crawl
from tests.test_site_seo import seo_page

from audyt_stron.core.a11y import wcag
from audyt_stron.core.a11y.axe import parse_axe, run_axe
from audyt_stron.core.a11y.findings import (
    IMPACT_LEVELS,
    SUPERSEDED_HTML_RULES,
    impact_level,
    merge_into_audit,
    rule_result,
)
from audyt_stron.core.a11y.manual import MANUAL_STATUS, manual_checks, merge_checks
from audyt_stron.core.a11y.models import AccessibilityResult, Impact, PageFeatures
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import IssueScope, IssueSource, RuleStatus, Section, Severity
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import LabPhase, LabTarget, run_site_lab
from audyt_stron.core.models import AuditCategory, AuditOptions

URL = "https://sklep.example/dostepnosc"
ALL = tuple(AuditCategory)
BAD_HTML = (
    "<html><head><title>x</title></head><body><img src='a.png'><form><input name='q'>"
    "<button></button></form><a href='/x'></a><iframe src='/r'></iframe><h1>A</h1><h4>B</h4>"
    "</body></html>"
)


def axe_result(url: str = URL, **overrides: Any) -> AccessibilityResult:
    raw = copy.deepcopy(fixture("axe_dostepnosc.json"))
    raw.update(overrides)
    return parse_axe(raw, url)


def violation(result: AccessibilityResult, rule_id: str):  # noqa: ANN201
    return next(rule for rule in result.violations if rule.rule_id == rule_id)


# --- WCAG i wpływ ---------------------------------------------------------------------------------


def test_wcag_criteria_come_only_from_tool_tags() -> None:
    tags = ("cat.color", "wcag2aa", "wcag143", "TTv5", "EN-301-549")
    assert wcag.criteria(tags) == ("1.4.3",)
    assert wcag.level(tags) == "AA" and wcag.version(tags) == "2.0"
    assert wcag.criteria(("wcag1410", "wcag2411", "wcag111")) == ("1.1.1", "1.4.10", "2.4.11")
    assert wcag.level(("wcag21aa",)) == "AA" and wcag.version(("wcag22aa",)) == "2.2"
    assert wcag.describe(tags) == "WCAG 1.4.3 Kontrast (minimum) · poziom AA (WCAG 2.0)"
    assert wcag.describe(("cat.semantics", "best-practice")) == "Dobra praktyka (poza WCAG)"
    assert wcag.is_best_practice(("best-practice",)) and not wcag.criteria(("best-practice",))
    assert wcag.category(("cat.forms", "wcag2a")) == "Formularze i etykiety"
    assert wcag.principle("4.1.2") == "Solidność"


def test_impact_mapping_is_explicit() -> None:
    assert IMPACT_LEVELS == {
        Impact.CRITICAL: (RuleStatus.ERROR, Severity.CRITICAL),
        Impact.SERIOUS: (RuleStatus.ERROR, Severity.HIGH),
        Impact.MODERATE: (RuleStatus.WARNING, Severity.MEDIUM),
        Impact.MINOR: (RuleStatus.WARNING, Severity.LOW),
    }
    assert impact_level("") == (RuleStatus.WARNING, Severity.MEDIUM)
    assert impact_level("nieznany") == (RuleStatus.WARNING, Severity.MEDIUM)
    assert Impact.parse("SERIOUS") is Impact.SERIOUS and Impact.CRITICAL.label == "Krytyczny"


# --- wynik axe-core ------------------------------------------------------------------------------


def test_parse_axe_result_rules_and_features() -> None:
    result = axe_result()
    ids = {rule.rule_id for rule in result.violations}
    assert {
        "image-alt",
        "label",
        "button-name",
        "link-name",
        "aria-valid-attr",
        "aria-valid-attr-value",
        "aria-roles",
        "color-contrast",
        "heading-order",
        "landmark-one-main",
        "region",
        "html-has-lang",
        "frame-title",
        "td-headers-attr",
    } <= ids
    assert result.ok and result.engine_version == "4.13.0" and result.passes > 0
    assert violation(result, "image-alt").node_count == 2  # także obraz dodany przez JavaScript
    assert [rule.rule_id for rule in result.incomplete] == ["video-caption"]
    assert result.features.videos == 1 and result.features.tables == 1
    assert result.has_critical and result.impact_counts()[Impact.CRITICAL] >= 5


def test_contrast_details_from_rendered_styles() -> None:
    node = violation(axe_result(), "color-contrast").nodes[0]
    data = dict(node.data)
    assert data["Tekst"] == "Tekst o zbyt słabym kontraście"
    assert data["Kolor tekstu"] == "#b5b5b5" and data["Kolor tła"] == "#ffffff"
    assert data["Współczynnik kontrastu"].endswith(":1") and "," in data["Współczynnik kontrastu"]
    assert data["Wymagany próg"] == "4.5:1"
    assert node.target and node.html.startswith("<p")


def test_rule_result_contains_everything_for_the_report() -> None:
    result = rule_result(violation(axe_result(), "color-contrast"))
    assert result.rule_id == "axe.color-contrast" and result.source is IssueSource.AXE
    assert (result.status, result.severity, result.impact) == (
        RuleStatus.ERROR,
        Severity.HIGH,
        "serious",
    )
    assert result.wcag == ("1.4.3",) and "poziom AA" in result.message
    assert result.title.startswith(
        "Elementy muszą mieć wystarczający kontrast"
    )  # polska lokalizacja
    assert result.subcategory == "Kontrast i kolory" and result.section is Section.ACCESSIBILITY
    occurrence = result.occurrences[0]
    assert occurrence.selector and occurrence.snippet.startswith("<p")
    assert ("Kolor tła", "#ffffff") in occurrence.extra and occurrence.note
    assert "4,5:1" in result.recommendation
    assert "dequeuniversity.com" in str(result.details["Dokumentacja reguły"])
    best_practice = rule_result(violation(axe_result(), "region"))
    assert best_practice.wcag == () and "Dobra praktyka" in best_practice.message
    review = rule_result(axe_result().incomplete[0])
    assert review.status is RuleStatus.UNVERIFIABLE and review.rule_id == "axe.video-caption.review"
    assert review.title.startswith("Do sprawdzenia") and "weryfikacji ręcznej" in review.message


def test_axe_results_replace_equivalent_html_rules() -> None:
    audit = AuditEngine().analyze_html(BAD_HTML, source=URL)
    html_ids = {r.rule_id for r in audit.results}
    assert {"a11y.img.alt_missing", "forms.labels", "a11y.links.no_text"} <= html_ids
    merged = merge_into_audit(audit, axe_result())
    ids = [r.rule_id for r in merged.results]
    assert not set(SUPERSEDED_HTML_RULES) & set(ids)
    assert "axe.image-alt" in ids and "axe.summary" in ids and ids.count("axe.image-alt") == 1
    assert merged.accessibility is not None
    assert "a11y.img.alt_missing" in merged.accessibility.replaced_rules
    assert "seo.title" in ids or any(r.rule_id.startswith("seo.") for r in merged.results)
    again = merge_into_audit(merged, axe_result())  # ponowne dołączenie nie dubluje wyników
    assert [r.rule_id for r in again.results].count("axe.image-alt") == 1


def test_failed_axe_keeps_html_rules_and_shows_error() -> None:
    audit = AuditEngine().analyze_html(BAD_HTML, source=URL)
    failed = AccessibilityResult(URL, error="axe-core zgłosił błąd: test")
    merged = merge_into_audit(audit, failed)
    ids = [r.rule_id for r in merged.results]
    assert "a11y.img.alt_missing" in ids and "forms.labels" in ids
    problem = next(r for r in merged.results if r.rule_id == "axe.run")
    assert problem.status is RuleStatus.UNVERIFIABLE and "test" in problem.message


# --- ręczna weryfikacja -------------------------------------------------------------------------


def test_manual_checks_depend_on_page_content_and_are_not_errors() -> None:
    minimal = {check.key for check in manual_checks(PageFeatures())}
    assert minimal == {
        "keyboard",
        "focus_order",
        "focus_visible",
        "screen_reader",
        "zoom",
        "messages",
    }
    rich = manual_checks(
        PageFeatures(
            images=3, links=5, forms=1, inputs=2, videos=1, iframes=1, tables=1, dialogs=1
        ),
        axe_result().incomplete,
    )
    keys = {check.key for check in rich}
    assert {
        "alt_meaning",
        "link_purpose",
        "form_errors",
        "captions",
        "audio_description",
        "media_control",
        "frames",
        "tables",
        "dialogs",
        "axe_incomplete",
    } <= keys
    captions = next(check for check in rich if check.key == "captions")
    assert captions.wcag == ("1.2.2", "1.2.4") and "wideo" in captions.reason
    assert MANUAL_STATUS == "Wymaga weryfikacji ręcznej"
    merged = merge_checks([rich, manual_checks(PageFeatures(images=1))])
    alt = next(check for check in merged if check.key == "alt_meaning")
    assert alt.reason == "dotyczy 2 stron"
    assert len({check.key for check in merged}) == len(merged)


# --- błędy i anulowanie axe-core -------------------------------------------------------------


def test_axe_errors_are_reported_not_raised() -> None:
    injected = run_axe(FakePage(inject_error=True), URL)
    assert not injected.ok and "Nie udało się wczytać axe-core" in injected.error
    crashed = run_axe(FakePage(axe_error="TypeError: x is undefined"), URL)
    assert "axe-core zgłosił błąd" in crashed.error and "TypeError" in crashed.error
    slow = run_axe(FakePage(never_finishes=True), URL, timeout_s=0.3)
    assert "nie zakończył analizy" in slow.error
    ok = run_axe(FakePage(), URL)
    assert ok.ok and ok.violations


def test_axe_cancel_raises() -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(AuditCancelled):
        run_axe(FakePage(never_finishes=True), URL, token)


def test_browser_unavailable_is_reported_for_each_page() -> None:
    browser = FakeBrowserFetcher()
    browser.unavailable = True
    results = LabPhase(
        AuditOptions(perf_mobile=False, perf_desktop=False), browser_factory=lambda options: browser
    ).run([LabTarget(URL, accessibility=True)])
    assert "Brak Playwright" in results.browser_error
    assert (
        not results.accessibility[URL].ok and "Brak Playwright" in results.accessibility[URL].error
    )


def test_render_failure_of_one_page_does_not_stop_others() -> None:
    browser = FakeBrowserFetcher()
    browser.failing.add("https://example.com/b")
    results = LabPhase(
        AuditOptions(perf_mobile=False, perf_desktop=False), browser_factory=lambda options: browser
    ).run(
        [
            LabTarget("https://example.com/a", accessibility=True),
            LabTarget("https://example.com/b", accessibility=True),
        ]
    )
    assert results.accessibility["https://example.com/a"].ok
    assert "nie wczytała" in results.accessibility["https://example.com/b"].error


# --- witryna: grupowanie i podsumowanie -------------------------------------------------------


SITE = {
    "https://example.com/": seo_page("Firma", "/a", "/b"),
    "https://example.com/a": seo_page("A | Firma", "/"),
    "https://example.com/b": seo_page("B | Firma", "/"),
}


def page_with(*rule_ids: str) -> FakePage:
    raw = copy.deepcopy(fixture("axe_dostepnosc.json"))
    raw["violations"] = [rule for rule in raw["violations"] if rule["id"] in rule_ids]
    raw["incomplete"] = []
    return FakePage(axe=raw)


def test_site_groups_same_issue_across_pages() -> None:
    site, _ = crawl(SITE, check_resources=False)
    browser = FakeBrowserFetcher()
    pages = {
        "https://example.com/": page_with("image-alt", "color-contrast"),
        "https://example.com/a": page_with("image-alt", "label"),
        "https://example.com/b": page_with("image-alt"),
    }
    browser.page_factory = lambda url: pages[url]
    options = AuditOptions(perf_mobile=False, perf_desktop=False)
    result = run_site_lab(
        site,
        options,
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser),
    )
    image = result.issue("axe.image-alt")
    assert image is not None and image.affected_url_count == 3
    assert image.scope is IssueScope.SITE_WIDE and image.wcag == ("1.1.1",)
    assert image.impact == "critical" and image.severity is Severity.CRITICAL
    assert image.evidence[0].selector and image.evidence[0].snippet.startswith("<img")
    contrast = result.issue("axe.color-contrast")
    assert contrast is not None and contrast.scope is IssueScope.PAGE
    assert ("Kolor tekstu", "#b5b5b5") in contrast.evidence[0].extra
    summary = result.accessibility
    assert summary is not None and summary.analysed == 3 and summary.pages_without_issues == 0
    assert summary.pages_with_critical == 3
    assert summary.global_issues == ("axe.image-alt",)
    assert set(summary.single_page_issues) == {"axe.color-contrast", "axe.label"}
    by_wcag = {count.criterion: count for count in summary.by_wcag}
    assert by_wcag["1.1.1"].pages == 3 and by_wcag["1.4.3"].level == "AA"
    assert summary.impact_counts["critical"] == 4  # image-alt ×3 + label
    assert summary.manual_checks and all(check.reason for check in summary.manual_checks)
    assert "axe-core 4.13.0" in summary.engine


def test_site_without_problems_counts_clean_pages() -> None:
    site, _ = crawl(SITE, check_resources=False)
    browser = FakeBrowserFetcher()
    browser.page_factory = lambda url: page_with()
    result = run_site_lab(
        site,
        AuditOptions(perf_mobile=False, perf_desktop=False, a11y_max_pages=2),
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser),
    )
    summary = result.accessibility
    assert summary is not None and summary.analysed == 2 and summary.pages_without_issues == 2
    assert summary.violations == 0 and "Zbadano 2 z 3" in summary.selection_note


def test_accessibility_can_be_disabled() -> None:
    site, _ = crawl(SITE, check_resources=False)
    browser = FakeBrowserFetcher()
    result = run_site_lab(
        site,
        AuditOptions(perf_mobile=False, perf_desktop=False, run_axe=False),
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser),
    )
    assert result is site and not browser.rendered


def test_cached_render_is_not_repeated() -> None:
    cache = LabCache()
    cache.put_rendered([URL], accessibility=axe_result())
    browser = FakeBrowserFetcher()
    results = LabPhase(
        AuditOptions(perf_mobile=False, perf_desktop=False),
        cache=cache,
        browser_factory=lambda options: browser,
    ).run([LabTarget(URL, accessibility=True)])
    assert results.accessibility[URL].ok and browser.rendered == [] and cache.hits == 1


def test_evidence_and_issue_have_stable_fields() -> None:
    result = replace(axe_result(), violations=axe_result().violations[:1])
    assert result.violation_count == result.violations[0].node_count
