from __future__ import annotations

from pathlib import Path

import pytest

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import RuleStatus, Section
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import AuditCategory
from audyt_stron.core.ux.analysis import analyze_page
from audyt_stron.core.ux.browser import merge_browser
from audyt_stron.core.ux.models import BrowserUxFacts, Confidence, UxCategory, UxOccurrence

FIXTURES = Path(__file__).parent / "fixtures" / "ux"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def analyse(name: str, url: str = "https://przyklad.example/"):
    return analyze_page(parse_html(fixture(name), url), url)


def rule_ids(result) -> set[str]:
    return {finding.rule_id for finding in result.findings}


def test_good_service_collects_cta_contact_form_navigation_and_trust() -> None:
    result = analyse("good_service.html")
    assert result.conversion_facts.ctas
    assert result.conversion_facts.tel_links and result.conversion_facts.mailto_links
    assert result.conversion_facts.forms[0].submit
    assert result.ux_facts.nav_items == 3
    assert "opinie" in result.ux_facts.trust_signals


def test_weak_service_reports_missing_cta_contact_navigation_and_h1() -> None:
    ids = rule_ids(analyse("weak_service.html"))
    assert {"ux.cta.missing", "ux.contact.missing", "ux.nav.missing", "ux.hero.h1_missing"} <= ids


def test_many_competing_ctas_are_heuristic() -> None:
    html = "<h1>Oferta</h1>" + "".join(
        f"<a class='btn' href='/x{i}'>Akcja {i}</a>" for i in range(6)
    )
    result = analyze_page(parse_html(html, "https://x.example"), "https://x.example")
    finding = next(f for f in result.findings if f.rule_id == "ux.cta.competing")
    assert finding.confidence is Confidence.LOW


def test_repeated_cta_is_detected() -> None:
    html = "<h1>Oferta</h1>" + "<a class='cta' href='/kontakt'>Skontaktuj się</a>" * 4
    assert "ux.cta.repeated" in rule_ids(analyze_page(parse_html(html), "https://x.example"))


def test_external_cta_is_information_not_error() -> None:
    html = "<h1>Oferta</h1><a class='cta' href='https://booking.example/'>Zarezerwuj</a>"
    finding = next(
        f
        for f in analyze_page(parse_html(html), "https://x.example").findings
        if f.rule_id == "ux.cta.external"
    )
    assert finding.status is RuleStatus.INFO and finding.confidence is Confidence.HIGH


def test_phone_and_email_without_links_are_reported() -> None:
    html = "<h1>Kontakt</h1><p>500 100 200 biuro@przyklad.example</p>"
    ids = rule_ids(analyze_page(parse_html(html), "https://x.example/kontakt"))
    assert {"ux.contact.phone_not_linked", "ux.contact.email_not_linked"} <= ids


def test_long_form_missing_submit_labels_types_and_autocomplete() -> None:
    fields = "".join(f"<input required name='pole{i}'>" for i in range(10))
    html = f"<h1>Kontakt</h1><form>{fields}<input name='email'><input name='telefon'></form>"
    result = analyze_page(parse_html(html), "https://x.example/kontakt")
    ids = rule_ids(result)
    assert {
        "ux.form.long",
        "ux.form.required_many",
        "ux.form.submit_missing",
        "ux.form.labels_missing",
        "ux.form.input_types",
        "ux.form.required_info",
    } <= ids


def test_local_business_rules_only_apply_to_local_business() -> None:
    local = analyse("local_business.html")
    weak = analyse("weak_service.html")
    assert local.ux_facts.is_local_business
    assert not weak.ux_facts.is_local_business
    sparse = analyze_page(
        parse_html("<h1>Gabinet</h1><p>ul. Krótka 1</p><p>500 100 200</p>"),
        "https://przyklad.example",
    )
    assert any(f.category is UxCategory.LOCAL for f in sparse.findings)
    assert not any(f.category is UxCategory.LOCAL for f in weak.findings)


@pytest.mark.parametrize("name", ["product.html", "shop.html"])
def test_ecommerce_is_recognized_without_applying_to_service(name: str) -> None:
    result = analyse(name, "https://przyklad.example/produkt/buty")
    assert result.conversion_facts.is_ecommerce
    assert result.conversion_facts.has_price and result.conversion_facts.has_cart_action
    assert not analyse("good_service.html").conversion_facts.is_ecommerce


def test_product_collects_breadcrumb_delivery_returns_and_images() -> None:
    result = analyse("product.html", "https://przyklad.example/produkt/buty")
    facts = result.conversion_facts
    assert result.ux_facts.has_breadcrumb
    assert facts.has_delivery and facts.has_returns and facts.has_product_images


def test_contact_page_has_complete_contact_path() -> None:
    result = analyse("contact_page.html", "https://przyklad.example/kontakt")
    assert result.conversion_facts.has_contact_link
    assert result.conversion_facts.forms[0].submit
    assert "ux.contact.missing" not in rule_ids(result)


def test_landing_page_has_main_cta_and_social_proof() -> None:
    result = analyse("landing_page.html", "https://przyklad.example/landing")
    assert any(cta.location == "main" for cta in result.conversion_facts.ctas)
    assert result.ux_facts.trust_signals


def test_manual_review_is_separate_and_unverifiable() -> None:
    result = analyse("good_service.html")
    assert len(result.manual_review) == 10
    assert all(item.status is RuleStatus.UNVERIFIABLE for item in result.manual_review)
    assert all(item.confidence is Confidence.LOW for item in result.manual_review)


def test_browser_overflow_overlay_and_cta_below_fold_are_merged() -> None:
    result = analyse("landing_page.html")
    browser = BrowserUxFacts(
        result.url,
        viewport=(390, 844),
        cta_above_fold=0,
        overlay_ratio=0.7,
        horizontal_overflow=80,
        overflowing_elements=(UxOccurrence("div", "<div>", ".wide"),),
    )
    merged = merge_browser(result, browser)
    assert {"ux.hero.overlay", "ux.mobile.overflow", "ux.hero.cta_below_fold"} <= rule_ids(merged)


def test_engine_runs_ux_only_when_selected() -> None:
    engine = AuditEngine()
    with_ux = engine.analyze_html(
        fixture("good_service.html"), source="fixture", categories=(AuditCategory.UX,)
    )
    without_ux = engine.analyze_html(
        fixture("good_service.html"), source="fixture", categories=(AuditCategory.SEO,)
    )
    assert with_ux.ux is not None and any(r.confidence for r in with_ux.results)
    assert without_ux.ux is None and not any(r.category.value == "ux" for r in without_ux.results)


def test_all_required_fixture_types_exist() -> None:
    assert {path.name for path in FIXTURES.glob("*.html")} == {
        "good_service.html",
        "weak_service.html",
        "local_business.html",
        "product.html",
        "shop.html",
        "landing_page.html",
        "contact_page.html",
    }


def test_site_aggregation_groups_pages_and_counts_conversion_gaps() -> None:
    from tests.test_crawler import crawl

    routes = {
        "https://example.com/": fixture("good_service.html").replace(
            "przyklad.example", "example.com"
        ),
        "https://example.com/uslugi": fixture("weak_service.html"),
        "https://example.com/kontakt": fixture("contact_page.html").replace(
            "przyklad.example", "example.com"
        ),
    }
    site, _http = crawl(routes, check_resources=False, use_sitemap=False)
    assert site.ux is not None
    assert site.ux.analysed == 3
    assert site.ux.pages_without_cta >= 1
    assert site.ux.pages_with_forms >= 1
    grouped = next(item for item in site.ux.findings if item.rule_id == "ux.trust.not_detected")
    assert len(grouped.affected_urls) >= 1
    assert site.issues_in(Section.UX)
