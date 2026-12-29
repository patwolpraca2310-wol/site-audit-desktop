"""Etap 19: raport sprzedażowy – SalesReportDocument, wybór treści, HTML i bezpieczeństwo.

Raport sprzedażowy jest transformacją gotowego ``ReportDocument`` (z zapisanego snapshotu):
testy sprawdzają, że niczego nie mierzy ani nie przelicza, wybiera treści deterministycznie
z istniejących danych, nie pokazuje szczegółów technicznych ani sekretów i pozostaje krótki.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_report_html import XSS, hostile_snapshot, structure
from tests.test_report_model import png

from audyt_stron.core.assessment.models import PriorityLevel
from audyt_stron.core.assessment.summary import NO_STRENGTHS_TEXT
from audyt_stron.core.comparison.models import ChangeState, ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot, SnapshotEvidence
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.perf.pagespeed import API_KEY_ENV
from audyt_stron.core.reporting import (
    ReportBranding,
    ReportLogo,
    ReportRequest,
    ReportSettings,
    ReportSource,
    ReportType,
    SalesContact,
    SalesReportDocument,
    SourceKind,
    build_report,
    build_sales_report,
    generate_report,
    prepare_request,
    render_html,
    render_sales_html,
    report_file_name,
    sales_page_templates,
    suggested_file_name,
)
from audyt_stron.core.reporting.business import AREAS, GENERAL, impact_text
from audyt_stron.core.reporting.sales import (
    DEFAULT_CTA,
    client_text,
    plain,
    sales_base_settings,
)

GENERATED = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
CONTACT = SalesContact(
    company_name="Studio Granat – Zażółć gęślą jaźń",
    email="kontakt@studio-granat.example",
    phone="+48 600 700 800",
    website="studio-granat.example",
    cta_text="Umówmy krótką rozmowę o wynikach audytu.",
)
SECTION_IDS = ("overview", "problems", "opportunities", "quick-wins", "next-steps")


def settings(**values: Any) -> ReportSettings:
    return ReportSettings(report_type=ReportType.SALES, **values)


def sales(
    snapshot: AuditSnapshot,
    report_settings: ReportSettings | None = None,
    *,
    comparison: ComparisonResult | None = None,
    historical: bool = False,
    secrets: tuple[str, ...] = (),
) -> SalesReportDocument:
    chosen = report_settings or settings()
    document = build_report(
        snapshot,
        sales_base_settings(chosen),
        comparison=comparison,
        secrets=secrets,
        generated_at=GENERATED,
        historical=historical,
    )
    return build_sales_report(document, secrets=secrets, historical=historical)


def section(html: str, ident: str) -> str:
    match = re.search(rf'<section class="[^"]*" id="{ident}">(.*?)</section>', html, re.S)
    assert match, ident
    return match.group(1)


class Text(HTMLParser):
    """Sam tekst dokumentu (bez znaczników) – do sprawdzania treści widocznych dla klienta."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("style", "svg", "title"):
            self.skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "svg", "title") and self.skip:
            self.skip -= 1

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def visible_text(html: str) -> str:
    parser = Text()
    parser.feed(html)
    return " ".join(" ".join(parser.parts).split())


@pytest.fixture(scope="module")
def page_sales() -> SalesReportDocument:
    return sales(page_snapshot(), settings(client_name="Zażółć gęślą jaźń", contact=CONTACT))


@pytest.fixture(scope="module")
def site_sales() -> SalesReportDocument:
    return sales(site_snapshot(), settings(contact=CONTACT))


@pytest.fixture(scope="module")
def comparison_sales() -> SalesReportDocument:
    _before, after, result = comparison_pair()
    return sales(after, settings(contact=CONTACT), comparison=result, historical=True)


# --- SalesReportDocument --------------------------------------------------------------------------


def test_sales_document_contains_only_business_data(page_sales: SalesReportDocument) -> None:
    snapshot = page_snapshot()
    meta = page_sales.meta
    assert meta.site_name == snapshot.site_name and meta.target_url == snapshot.target
    assert meta.finished_at == snapshot.finished_at and meta.generated_at == GENERATED
    assert meta.title == "Audyt strony – najważniejsze wnioski" and not meta.comparison
    assert page_sales.overall_score == snapshot.overall_score
    assert page_sales.quality_label == snapshot.quality_label
    assert page_sales.summary and all(text.strip() for text in page_sales.summary)
    assert [step.title for step in page_sales.steps] == ["Najpierw", "Następnie", "Na końcu"]
    assert {item.label for item in page_sales.scope} >= {"Typ audytu", "Zbadane obszary"}
    assert [chart.key for chart in page_sales.charts] == ["overall", "categories", "priorities"]
    assert page_sales.cta is not None and page_sales.comparison is None
    # Model nie przenosi struktur technicznych: dowodów, selektorów, adresów, identyfikatorów.
    fields = set(SalesReportDocument.__dataclass_fields__)
    assert not fields & {"findings", "evidence", "pages", "sections", "performance", "methodology"}
    problem_fields = set(type(page_sales.problems[0]).__dataclass_fields__)
    assert not problem_fields & {"rule_id", "evidence", "urls", "anchor", "source_label"}


def test_sales_report_for_page_site_and_comparison(
    page_sales: SalesReportDocument,
    site_sales: SalesReportDocument,
    comparison_sales: SalesReportDocument,
) -> None:
    assert not page_sales.is_site and site_sales.is_site
    assert site_sales.meta.title == "Audyt witryny – najważniejsze wnioski"
    assert site_sales.meta.analysed_pages == site_snapshot().analysed_pages
    assert comparison_sales.meta.title == "Audyt witryny – efekty zmian (BEFORE / AFTER)"
    assert comparison_sales.meta.comparison and comparison_sales.meta.historical
    assert comparison_sales.chart("comparison-scores") is not None
    for document in (page_sales, site_sales, comparison_sales):
        html = render_sales_html(document)
        for ident in SECTION_IDS:
            assert f'id="{ident}"' in html, ident
        assert ('id="before-after"' in html) is (document.comparison is not None)


def test_top_problems_are_at_most_five_diverse_and_in_priority_order(
    site_sales: SalesReportDocument, page_sales: SalesReportDocument
) -> None:
    for document, snapshot in ((site_sales, site_snapshot()), (page_sales, page_snapshot())):
        problems = document.problems
        assert 1 <= len(problems) <= 5
        ranks = [PriorityLevel(item.priority).rank for item in problems]
        assert ranks == sorted(ranks)
        high = {
            item.category
            for item in snapshot.findings
            if item.priority in ("p1", "p2") and not item.manual_review
        }
        # Pierwszy przebieg: po jednym ważnym problemie z każdego obszaru, który go ma.
        assert high <= {item.area_key for item in problems} or len(high) > 5
        assert all(item.priority in ("p1", "p2") for item in problems)
        assert document.problems_total == sum(not item.manual_review for item in snapshot.findings)
    assert len({item.area_key for item in site_sales.problems}) == 5


def test_top_problems_fill_with_lower_priorities_when_needed() -> None:
    snapshot = page_snapshot()
    automatic = [item for item in snapshot.findings if not item.manual_review]
    high = automatic[:2]
    lowered = tuple(
        item if item in high else replace(item, priority="p4" if index % 2 else "p3")
        for index, item in enumerate(snapshot.findings)
    )
    document = sales(replace(snapshot, findings=lowered, top_problems=()))
    titles = [item.title for item in document.problems]
    assert len(titles) == 5
    assert titles[:2] == [plain(item.title) for item in high]  # P1–P2 zawsze najpierw
    assert [item.priority for item in document.problems[2:]] == sorted(
        item.priority for item in document.problems[2:]
    )


def test_quick_wins_are_limited_and_prefer_items_outside_top_problems(
    site_sales: SalesReportDocument, page_sales: SalesReportDocument
) -> None:
    for document, snapshot in ((site_sales, site_snapshot()), (page_sales, page_snapshot())):
        quick = {plain(item.title) for item in snapshot.findings if item.quick_win}
        assert 1 <= len(document.quick_wins) <= 5
        assert {item.title for item in document.quick_wins} <= quick
        for item in document.quick_wins:
            assert item.why and item.effort_label and item.area_name and item.recommendation
            assert item.impact_label in ("Wysoki", "Średni", "Uzupełniający")
    stored = [item for item in page_snapshot().findings if item.quick_win]
    assert len(stored) == 6  # 6 Quick Wins w audycie → pokazane tylko 5
    assert len(page_sales.quick_wins) == 5


def test_strengths_are_limited_and_placeholder_is_not_a_strength() -> None:
    snapshot = page_snapshot()
    many = replace(snapshot, strengths=tuple(f"Mocna strona {index}." for index in range(6)))
    assert sales(many).strengths == ("Mocna strona 0.", "Mocna strona 1.", "Mocna strona 2.")
    placeholder = replace(snapshot, strengths=(NO_STRENGTHS_TEXT,))
    document = sales(placeholder)
    assert document.strengths == ()
    html = render_sales_html(document)
    assert NO_STRENGTHS_TEXT not in html and 'id="strengths"' not in html
    assert "Zakres audytu" in html  # zamiast pustej karty mocnych stron


def test_business_impact_uses_cautious_templates(site_sales: SalesReportDocument) -> None:
    for item in site_sales.problems:
        assert item.impact.startswith(AREAS[item.area_key].impact)
    texts = [area.impact for area in (*AREAS.values(), GENERAL)]
    texts += [area.benefit for area in (*AREAS.values(), GENERAL)]
    texts += [impact_text(key, ("conversion", "security", "trust", "seo")) for key in AREAS]
    for text in texts:
        assert re.search(r"\b[Mm]oże\b", text), text
        assert not re.search(r"\d|%|zł|stracisz|gwarant", text, re.IGNORECASE), text
    # Zdanie dodatkowe tylko dla obszaru, którego kategoria jeszcze nie opisuje.
    assert impact_text("seo", ("seo", "conversion")).endswith("liczbę zapytań i konwersję.")
    assert impact_text("ux", ("ux", "conversion")) == AREAS["ux"].impact
    assert impact_text("nieznana") == GENERAL.impact


def test_opportunities_are_sorted_by_existing_priorities(site_sales: SalesReportDocument) -> None:
    opportunities = site_sales.opportunities
    assert 1 <= len(opportunities) <= 3
    keys = [(-item.high_priority, -item.quick_wins) for item in opportunities]
    assert keys[0] <= keys[-1]
    snapshot = site_snapshot()
    for item in opportunities:
        stored = [
            finding
            for finding in snapshot.findings
            if finding.category == item.area_key and not finding.manual_review
        ]
        assert item.problems == len(stored)
        assert item.high_priority == sum(finding.priority in ("p1", "p2") for finding in stored)
        assert item.quick_wins == sum(finding.quick_win for finding in stored)
        assert item.widest_pages == max(len(finding.affected_urls) for finding in stored)
        assert 1 <= len(item.examples) <= 2 and item.text == AREAS[item.area_key].benefit
    assert opportunities[0].area_key == "accessibility"  # najwięcej P1 w danych testowych


def test_next_steps_use_stored_repair_plan(site_sales: SalesReportDocument) -> None:
    document = build_report(site_snapshot(), sales_base_settings(settings()))
    for step, stage in zip(site_sales.steps, document.plan, strict=True):
        assert step.key == stage.key and step.total == stage.total
        assert len(step.items) <= 3
        assert list(step.items) == [plain(item.title) for item in stage.items[:3]]
    html = section(render_sales_html(site_sales), "next-steps")
    assert "Najpierw" in html and "Następnie" in html and "Na końcu" in html
    assert "Równolegle warto wdrożyć Quick Wins" in html


def test_comparison_section_summarises_ready_comparison(
    comparison_sales: SalesReportDocument,
) -> None:
    before, after, result = comparison_pair()
    comparison = comparison_sales.comparison
    assert comparison is not None
    assert (comparison.before_score, comparison.after_score) == (
        str(before.overall_score),
        str(after.overall_score),
    )
    assert comparison.delta == f"+{(after.overall_score or 0) - (before.overall_score or 0)}"
    assert comparison.resolved == result.count(ChangeState.RESOLVED) > 0
    assert (comparison.new, comparison.improved, comparison.worsened) == (0, 0, 0)
    assert comparison.best_improvement == "Widoczność w wyszukiwarkach: 80 → 94 (+14)"
    assert comparison.worst_regression == ""
    assert 1 <= len(comparison.resolved_examples) <= 3
    html = section(render_sales_html(comparison_sales), "before-after")
    for text in ("Wynik przed", "Wynik po", "Zmiana punktowa", "Rozwiązane problemy"):
        assert text in html
    for text in ("Nowe problemy", "Poprawione", "Pogorszone", "Największa poprawa"):
        assert text in html
    assert "Brak pogorszeń." in html and "chart-comparison-scores" in html
    # Bez technicznej tabeli porównania i identyfikatorów reguł z „highlights”.
    assert "<table" not in html and "site.tech.status_4xx" not in html


def test_cta_section_with_contact_links(page_sales: SalesReportDocument) -> None:
    cta = page_sales.cta
    assert cta is not None and cta.text == CONTACT.cta_text and cta.heading == "Następny krok"
    assert cta.email_href == "mailto:kontakt@studio-granat.example"
    assert cta.phone_href == "tel:+48600700800"
    assert cta.website_href == "https://studio-granat.example"
    html = section(render_sales_html(page_sales), "contact")
    for text in ("Następny krok", "Studio Granat – Zażółć gęślą jaźń", "Firma", "Telefon"):
        assert text in html
    assert 'href="mailto:kontakt@studio-granat.example"' in html
    assert 'href="tel:+48600700800"' in html and 'href="https://studio-granat.example"' in html


def test_cta_is_optional_and_uses_default_text() -> None:
    snapshot = page_snapshot()
    without = sales(snapshot, settings(author="Anna Nowak"))
    assert without.cta is None  # sam autor (pełny raport też go ma) nie tworzy sekcji CTA
    html = render_sales_html(without)
    assert 'id="contact"' not in html and 'href="mailto:' not in html
    assert "Następny krok" not in html
    only_mail = sales(snapshot, settings(contact=SalesContact(email="biuro@example.com")))
    assert only_mail.cta is not None and only_mail.cta.text == DEFAULT_CTA
    assert only_mail.cta.company == "" and "Firma" not in section(
        render_sales_html(only_mail), "contact"
    )


def test_cta_rejects_unsafe_or_invalid_links() -> None:
    hostile = SalesContact(
        company_name=XSS,
        email="javascript:alert(1)@x",
        phone="javascript:alert(2)",
        website="javascript:alert(3)",
        cta_text=XSS,
    )
    document = sales(page_snapshot(), settings(contact=hostile))
    cta = document.cta
    assert cta is not None
    assert (cta.email_href, cta.phone_href, cta.website_href) == ("", "", "")
    html = render_sales_html(document)
    parsed = structure(html)
    assert not any(
        name == "href" and value.strip().lower().startswith(("javascript:", "data:"))
        for _tag, name, value in parsed.attributes
    )
    assert parsed.tags.get("script", 0) == 0 and "&lt;script&gt;" in html
    weird = sales(
        page_snapshot(),
        settings(contact=SalesContact(email="a@b", phone="12", website="http://x y")),
    ).cta
    assert weird is not None and (weird.email_href, weird.phone_href, weird.website_href) == (
        "",
        "",
        "",
    )


# --- brak danych, długie teksty, polskie znaki ----------------------------------------------------


def test_missing_data_is_not_zero_and_empty_audit_is_handled() -> None:
    document = sales(site_snapshot(4, lab=False))
    missing = {item.key for item in document.areas if not item.available}
    assert "performance" in missing  # bez Lighthouse – brak danych, nie 0
    assert all(item.score is None for item in document.areas if not item.available)
    scope = dict((item.label, item.value) for item in document.scope)
    assert "Performance" in scope["Bez danych (nie wliczone jako 0)"]
    assert "(0/100)" not in " ".join(document.summary)
    empty = replace(
        page_snapshot(),
        findings=(),
        top_problems=(),
        quick_wins=(),
        overall_score=None,
        strengths=(),
    )
    bare = sales(empty)
    assert bare.problems == () and bare.quick_wins == () and bare.opportunities == ()
    assert bare.summary[0].startswith("Audyt nie zebrał danych wystarczających")
    html = render_sales_html(bare)
    assert "Audyt nie wykrył problemów wymagających poprawy." in html
    assert "Audyt nie wskazał zadań typu Quick Win." in html
    assert structure(html).unbalanced == 0


def test_long_url_and_long_client_name_are_clipped_and_wrappable() -> None:
    long_url = "https://example.com/" + "bardzo-dlugi-segment-adresu/" * 60
    long_name = "Bardzo długa nazwa klienta z polskimi znakami zażółć gęślą jaźń " * 8
    snapshot = replace(page_snapshot(), target=long_url)
    document = sales(
        snapshot,
        settings(client_name=long_name, project_name=long_name, contact=CONTACT),
    )
    assert len(document.meta.client_name) <= 120 and len(document.meta.project_name) <= 120
    assert document.meta.target_url == long_url
    html = render_sales_html(document)
    assert f'href="{long_url}"' in html  # pełny adres w kontenerze łamiącym wiersze
    assert "overflow-wrap: anywhere" in html
    assert all(len(item.title) <= 140 for item in document.problems)
    assert all(len(item.recommendation) <= 220 for item in document.problems)


def test_polish_characters_and_utf8(page_sales: SalesReportDocument) -> None:
    html = render_sales_html(page_sales)
    assert html.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in html
    assert '<html lang="pl">' in html
    for word in (
        "Zażółć gęślą jaźń",
        "Najważniejsze problemy",
        "Największe szanse poprawy",
        "Co warto zrobić dalej",
        "Wpływ biznesowy",
    ):
        assert word in html


def test_client_text_removes_code_examples_and_parentheses() -> None:
    assert plain('Dodaj <meta name="viewport" content="width=device-width">.') == (
        "Dodaj znacznik meta viewport."
    )
    assert plain("Element <html> musi mieć atrybut lang") == "Element html musi mieć atrybut lang"
    assert client_text('Dodaj atrybut lang do elementu <html>, np. <html lang="pl">.', 200) == (
        "Dodaj atrybut lang do elementu html."
    )
    assert client_text(
        "Popraw wartości ARIA (np. identyfikatory muszą istnieć). Drugie zdanie.", 200
    ) == ("Popraw wartości ARIA.")
    clipped = client_text("Słowo " * 100, 50)
    assert len(clipped) <= 50 and clipped.endswith("…")


# --- bezpieczeństwo i prywatność ------------------------------------------------------------------


def test_sales_html_escapes_user_and_audit_data() -> None:
    hostile = settings(
        client_name=XSS,
        project_name=f"</style>{XSS}",
        author=XSS,
        branding=ReportBranding(company_name=XSS, accent="red;}</style><script>x</script>"),
        contact=SalesContact(company_name=XSS, cta_text=XSS, email=XSS),
    )
    html = render_sales_html(sales(hostile_snapshot(), hostile))
    parsed = structure(html)
    assert parsed.unbalanced == 0 and parsed.tags.get("script", 0) == 0
    assert not any(name.startswith("on") for _tag, name, _value in parsed.attributes)
    assert not any(
        name in ("href", "src") and value.strip().lower().startswith("javascript:")
        for _tag, name, value in parsed.attributes
    )
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert html.count("</style>") == 1 and "red;}" not in html


def test_sales_report_hides_secrets_authorization_cookies_and_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "klucz-pagespeed-tajny-987654"
    monkeypatch.setenv(API_KEY_ENV, key)
    snapshot = page_snapshot()
    first, *rest = snapshot.findings
    leaking = replace(
        snapshot,
        target="https://example.com/?api_key=sekretny-parametr-555",
        options={**snapshot.options, "pagespeed_api_key": key},
        findings=(
            replace(
                first,
                title=f"Authorization: Bearer tajnytoken12345 {key}",
                description="Cookie: sid=sekret-sesji; theme=dark",
                recommendation=r"Sprawdź C:\Users\ExampleUser\TajnyFolder\a.html i klucz " + key,
                evidence=(SnapshotEvidence("file:///C:/Users/ExampleUser/x.html", key, key),),
            ),
            *rest,
        ),
        top_problems=(first.rule_id,),
    )
    contact = SalesContact(cta_text=f"Kontakt {key} Cookie: sid=sekret-sesji")
    request = prepare_request(
        ReportSource(SourceKind.CURRENT, snapshot=leaking, secrets=(key,)),
        settings(contact=contact),
    )
    output = generate_report(request)
    assert output.sales is not None
    html = output.html
    for secret in (
        key,
        "tajnytoken12345",
        "sekret-sesji",
        "theme=dark",
        "ExampleUser",
        "TajnyFolder",
        "sekretny-parametr-555",
        "pagespeed_api_key",
    ):
        assert secret not in html, secret


def test_sales_report_has_no_technical_details(site_sales: SalesReportDocument) -> None:
    html = render_sales_html(site_sales)
    text = visible_text(html)
    for item in site_snapshot().findings:
        assert item.rule_id not in html, item.rule_id
        for evidence in item.evidence:
            if len(evidence.snippet) > 12:
                assert evidence.snippet not in html
            if len(evidence.selector) > 12:
                assert evidence.selector not in html
    parsed = structure(html)
    for tag in ("pre", "code", "table", "script"):
        assert parsed.tags.get(tag, 0) == 0, tag
    for marker in ("ID audytu", "Traceback", "reguła axe-core", "Dowody", "Selektor"):
        assert marker not in text
    assert site_snapshot().audit_id not in html


# --- determinizm, samodzielny HTML, limity --------------------------------------------------------


def test_same_snapshot_and_settings_give_same_sales_report() -> None:
    snapshot = site_snapshot()
    chosen = settings(client_name="Zażółć", logo=ReportLogo.from_bytes(png()), contact=CONTACT)
    first, second = sales(snapshot, chosen), sales(snapshot, chosen)
    assert first == second and render_sales_html(first) == render_sales_html(second)
    later = build_sales_report(
        build_report(
            snapshot, sales_base_settings(chosen), generated_at=GENERATED + timedelta(hours=1)
        )
    )
    assert render_sales_html(later).replace("03.10.2026, 13:00", "03.10.2026, 12:00") == (
        render_sales_html(first)
    )


def test_sales_html_is_offline_without_scripts_or_cdn(site_sales: SalesReportDocument) -> None:
    html = render_sales_html(site_sales)
    parsed = structure(html)
    assert parsed.tags.get("script", 0) == 0 and parsed.tags.get("link", 0) == 0
    assert parsed.tags.get("iframe", 0) == 0
    assert "@import" not in html and not re.search(r"url\(\s*['\"]?https?:", html)
    for tag, name, value in parsed.attributes:
        if name == "src":
            assert value.startswith("data:"), (tag, value)
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    assert 'data-report-kind="sales"' in html


def test_print_stylesheet_keeps_report_short(site_sales: SalesReportDocument) -> None:
    html = render_sales_html(site_sales)
    assert "@media print" in html and "@page { size: A4" in html
    assert "break-after: page" in html and "break-inside: avoid" in html
    assert html.count('class="s-block page-start"') == 2  # problemy i szanse od nowej strony


def test_fifty_page_site_sales_report_stays_short() -> None:
    document = sales(site_snapshot(50), settings(contact=CONTACT))
    limits = settings().sales_limits
    assert len(document.problems) <= limits.problems
    assert len(document.quick_wins) <= limits.quick_wins
    assert len(document.strengths) <= limits.strengths
    assert len(document.opportunities) <= limits.opportunities
    assert all(len(step.items) <= limits.plan_items for step in document.steps)
    html = render_sales_html(document)
    assert len(html.encode("utf-8")) < 120 * 1024
    assert html.count("https://example.com/s") == 0  # bez list podstron


# --- historia, brak ponownych pomiarów, źródła ----------------------------------------------------


def test_historical_sales_report_keeps_stored_values() -> None:
    snapshot = page_snapshot()
    old = replace(
        snapshot,
        overall_score=37,
        quality_label="Historyczna metoda",
        priority_counts=(("p1", 2), ("p2", 1), ("p3", 0), ("p4", 0)),
        summary_text="Zapisane podsumowanie.",
        scoring_version="0.9",
    )
    document = sales(old, historical=True)
    assert document.overall_score == 37 and document.quality_label == "Historyczna metoda"
    assert document.high_priority_total == 3  # zapisane liczniki priorytetów, nie przeliczone
    assert any("nie zostały przeliczone" in note and "0.9" in note for note in document.notes)
    assert "Wynik ogólny audytu to 37/100 – historyczna metoda." in document.summary[0]


def test_sales_report_never_reruns_audit_scoring_or_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    before, after, result = comparison_pair()
    repository = HistoryRepository(tmp_path / "h.sqlite3")
    for item in (before, after):
        repository.save(item)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("raport sprzedażowy nie może uruchamiać pomiarów ani przeliczeń")

    for target in (
        "audyt_stron.core.assessment.scoring.score_site",
        "audyt_stron.core.assessment.scoring.score_page",
        "audyt_stron.core.assessment.priorities.prioritize_site",
        "audyt_stron.core.assessment.summary.summarize_site",
        "audyt_stron.core.comparison.engine.compare_snapshots",
        "audyt_stron.core.reporting.service.compare_snapshots",
        "audyt_stron.core.runner.run_audit",
        "audyt_stron.core.crawl.crawler.Crawler.run",
        "audyt_stron.core.perf.lighthouse.LighthouseRunner.run",
        "audyt_stron.core.net.browser_fetcher.BrowserFetcher.fetch",
        "audyt_stron.core.net.browser_fetcher.BrowserFetcher.session",
        "audyt_stron.core.a11y.axe.run_axe",
    ):
        monkeypatch.setattr(target, forbidden)
    chosen = settings(contact=CONTACT)
    requests = (
        ReportRequest(site_snapshot(), chosen),
        ReportRequest(after, chosen, comparison=result, historical=True),
        prepare_request(ReportSource(SourceKind.HISTORY, audit_id="before"), chosen, repository),
        prepare_request(
            ReportSource(
                SourceKind.COMPARISON, before_id="before", after_id="after", comparison=result
            ),
            chosen,
            repository,
        ),
    )
    for request in requests:
        output = generate_report(request)
        assert output.sales is not None
        assert output.sales.overall_score == request.snapshot.overall_score
        assert output.sales.meta.historical is request.historical
        assert (
            output.html.startswith("<!DOCTYPE html>") and 'data-report-kind="sales"' in output.html
        )


def test_technical_report_is_unchanged_by_sales_type() -> None:
    snapshot = site_snapshot()
    technical = build_report(snapshot, ReportSettings(), generated_at=GENERATED)
    with_contact = build_report(snapshot, ReportSettings(contact=CONTACT), generated_at=GENERATED)
    html = render_html(technical)
    assert html == render_html(with_contact)  # dane CTA nie trafiają do pełnego raportu
    assert 'data-report-kind="audit"' in html and "s-cover" not in html
    assert "studio-granat" not in html
    output = generate_report(ReportRequest(snapshot))
    assert output.sales is None and 'data-report-kind="audit"' in output.html


def test_output_title_file_names_and_pdf_templates(comparison_sales: SalesReportDocument) -> None:
    _before, after, result = comparison_pair()
    output = generate_report(ReportRequest(after, settings(), comparison=result, historical=True))
    assert output.sales is not None
    assert output.title == "Audyt witryny – efekty zmian (BEFORE / AFTER) – example.com"
    assert output.timings.document_ms > 0 and output.timings.html_ms > 0
    finished = datetime(2026, 10, 3)
    assert report_file_name("example.com", finished, "pdf", sales=True) == (
        "raport-sprzedazowy-example.com-2026-10-03.pdf"
    )
    assert report_file_name("example.com", finished, "html", comparison=True, sales=True) == (
        "raport-sprzedazowy-porownanie-example.com-2026-10-03.html"
    )
    assert suggested_file_name(comparison_sales, "pdf").startswith(
        "raport-sprzedazowy-porownanie-example.com-"
    )
    header, footer = sales_page_templates(comparison_sales)
    assert "Studio Granat" in header and "efekty zmian" in header
    assert 'class="pageNumber"' in footer and 'class="totalPages"' in footer
    hostile = sales(page_snapshot(), settings(contact=SalesContact(company_name=XSS)))
    header, _footer = sales_page_templates(hostile)
    assert "<script" not in header and "&lt;script&gt;" in header
