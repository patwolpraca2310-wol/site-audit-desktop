"""Etap 17: samodzielny raport HTML – struktura, treść, bezpieczeństwo i limity."""

from __future__ import annotations

import re
from dataclasses import replace
from html.parser import HTMLParser

import pytest
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot

from audyt_stron.core.history.models import AuditSnapshot, SnapshotEvidence
from audyt_stron.core.reporting import (
    ReportBranding,
    ReportSettings,
    build_comparison_report,
    build_report,
    render_html,
)

XSS = '<script>alert("x")</script>"><img src=x onerror=alert(1)>'


class Structure(HTMLParser):
    """Zbiera identyfikatory, odnośniki wewnętrzne, tagi i atrybuty raportu."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.anchors: list[str] = []
        self.tags: dict[str, int] = {}
        self.attributes: list[tuple[str, str, str]] = []
        self.stack: list[str] = []
        self.void = {"meta", "img", "br", "hr", "link", "input", "path", "rect", "circle", "line"}
        self.unbalanced = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags[tag] = self.tags.get(tag, 0) + 1
        for name, value in attrs:
            self.attributes.append((tag, name, value or ""))
            if name == "id" and value:
                self.ids.add(value)
            if name == "href" and value and value.startswith("#"):
                self.anchors.append(value[1:])
        if tag not in self.void:
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags[tag] = self.tags.get(tag, 0) + 1
        for name, value in attrs:
            self.attributes.append((tag, name, value or ""))

    def handle_endtag(self, tag: str) -> None:
        if tag in self.void:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.unbalanced += 1


def structure(html: str) -> Structure:
    parser = Structure()
    parser.feed(html)
    parser.close()
    return parser


def section_text(html: str, ident: str) -> str:
    match = re.search(rf'<section class="[^"]*" id="{ident}">(.*?)</section>', html, re.S)
    assert match, ident
    return match.group(1)


@pytest.fixture(scope="module")
def page_html() -> str:
    return render_html(build_report(page_snapshot(), ReportSettings(client_name="Zażółć gęślą")))


@pytest.fixture(scope="module")
def site_html() -> str:
    return render_html(build_report(site_snapshot()))


@pytest.fixture(scope="module")
def comparison_html() -> str:
    return render_html(build_comparison_report(comparison_pair()[2]))


# --- struktura -----------------------------------------------------------------------------------

PAGE_SECTIONS = (
    "summary",
    "strengths",
    "scores",
    "problems",
    "quick-wins",
    "plan",
    "coverage",
    "seo",
    "technical",
    "performance",
    "accessibility",
    "ux",
    "manual-review",
    "findings",
    "methodology",
)


def test_page_report_has_all_sections_and_valid_internal_links(page_html: str) -> None:
    parsed = structure(page_html)
    assert parsed.unbalanced == 0 and not parsed.stack
    assert set(PAGE_SECTIONS) <= parsed.ids
    assert "pages" not in parsed.ids  # pojedyncza strona nie ma sekcji podstron
    assert parsed.anchors and set(parsed.anchors) <= parsed.ids


def test_table_of_contents_links_to_main_sections(site_html: str) -> None:
    toc = re.search(r'<nav class="toc"[^>]*>(.*?)</nav>', site_html, re.S)
    assert toc
    links = re.findall(r'href="#([^"]+)"', toc.group(1))
    for ident in ("summary", "seo", "technical", "performance", "accessibility", "ux"):
        assert ident in links
    for ident in ("problems", "pages", "methodology", "findings"):
        assert ident in links
    assert set(links) <= structure(site_html).ids


def test_cover_and_executive_summary(page_html: str) -> None:
    snapshot = page_snapshot()
    cover = re.search(r'<header class="cover".*?</header>', page_html, re.S)
    assert cover
    text = cover.group(0)
    assert "example.com" in text and "https://example.com/" in text
    assert f"{snapshot.overall_score}" in text and snapshot.quality_label in text
    assert "Zażółć gęślą" in text and snapshot.app_version in text
    summary = section_text(page_html, "summary")
    assert "Executive Summary" in summary and "Mocne strony" in summary
    for strength in snapshot.strengths:
        assert strength.replace('"', "&quot;").replace("'", "&#x27;") in summary


def test_top_problems_show_full_context(page_html: str) -> None:
    problems = section_text(page_html, "problems")
    for label in (
        "Dlaczego to ma znaczenie",
        "Rekomendacja",
        "Nakład pracy",
        "Wpływ",
        "Pewność",
        "Dotknięte strony",
        "Źródło",
        "Adresy",
        "Dowody",
    ):
        assert label in problems
    assert re.search(r"P[1-4] ", problems) and "Ważność:" in problems
    assert problems.count('<article class="finding"') == len(
        build_report(page_snapshot()).top_problems
    )


def test_quick_wins_strengths_plan_and_coverage(page_html: str) -> None:
    doc = build_report(page_snapshot())
    quick = section_text(page_html, "quick-wins")
    assert all(item.title.split("<")[0][:20] in quick for item in doc.quick_wins)
    plan = section_text(page_html, "plan")
    assert "Najpierw" in plan and "Następnie" in plan and "Później" in plan
    coverage = section_text(page_html, "coverage")
    assert coverage.count("<tr>") == len(doc.coverage) + 1
    assert "chart-coverage" in coverage


def test_category_sections_show_data(page_html: str) -> None:
    seo = section_text(page_html, "seo")
    assert "SEO" in seo
    performance = section_text(page_html, "performance")
    assert "Lighthouse Mobile" in performance and "Lighthouse Desktop" in performance
    assert "LCP" in performance and "Dane rzeczywistych użytkowników" in performance
    accessibility = section_text(page_html, "accessibility")
    assert "Critical (krytyczne)" in accessibility and "Nie jest certyfikatem" in accessibility
    ux = section_text(page_html, "ux")
    assert "Strony bez wykrytego CTA" in ux
    technical = section_text(page_html, "technical")
    assert "Technical" in technical


def test_manual_review_section_respects_setting() -> None:
    snapshot = page_snapshot()
    shown = render_html(build_report(snapshot))
    hidden = render_html(build_report(snapshot, ReportSettings(show_manual_review=False)))
    assert 'id="manual-review"' in shown and "Co sprawdzić:" in shown
    assert 'id="manual-review"' not in hidden


def test_site_report_lists_pages_and_findings(site_html: str) -> None:
    doc = build_report(site_snapshot())
    pages = section_text(site_html, "pages")
    assert pages.count("<tr>") == len(doc.pages) + 1
    assert "Nieindeksowalna" in pages and "404" in pages
    assert "Strony z ważnymi problemami" in pages
    findings = section_text(site_html, "findings")
    assert findings.count("<tr>") == len(doc.findings) + 1


def test_comparison_report_has_before_after_section(comparison_html: str) -> None:
    before, after, result = comparison_pair()
    comparison = section_text(comparison_html, "comparison")
    for text in (
        "BEFORE",
        "AFTER",
        "Zmiana wyniku ogólnego",
        "Top Improvements",
        "Top Regressions",
        "Rozwiązane (Resolved)",
        "Nowe (New)",
        "Poprawione (Improved)",
        "Pogorszone (Worsened)",
        "Performance",
        "Accessibility",
        "UX i konwersja",
        "Różnice zakresu (coverage)",
        "chart-comparison-scores",
    ):
        assert text in comparison, text
    delta = (after.overall_score or 0) - (before.overall_score or 0)
    assert f"+{delta}" in comparison
    assert 'data-report-kind="comparison"' in comparison_html
    assert result.summary.split(".")[0] in comparison


# --- bezpieczeństwo i prywatność ---------------------------------------------------------------


def hostile_snapshot() -> AuditSnapshot:
    snapshot = page_snapshot()
    finding = snapshot.findings[0]
    evidence = SnapshotEvidence(
        "javascript:alert(1)",
        XSS,
        f"<img src=x onerror=alert(2)>{XSS}\nAuthorization: Bearer tajnytoken12345\n"
        "Cookie: sid=sekret-sesji; theme=dark",
        f'a[href="{XSS}"]',
    )
    return replace(
        snapshot,
        target=f"https://example.com/{XSS}",
        site_name=f"Witryna {XSS}",
        summary_headline=XSS,
        strengths=(XSS,),
        findings=(
            replace(
                finding,
                title=XSS,
                description=XSS,
                recommendation=XSS,
                affected_urls=("javascript:alert(1)", f"https://example.com/?q={XSS}"),
                evidence=(evidence,),
                quick_win=True,
            ),
            *snapshot.findings[1:],
        ),
        top_problems=(finding.rule_id,),
    )


def test_user_and_audit_data_are_escaped() -> None:
    settings = ReportSettings(
        client_name=XSS,
        project_name=f"</style>{XSS}",
        author=XSS,
        branding=ReportBranding(
            company_name=XSS,
            accent="red;}</style><script>alert(3)</script>",
            footer_text=XSS,
            contact=XSS,
        ),
    )
    html = render_html(build_report(hostile_snapshot(), settings))
    parsed = structure(html)
    assert parsed.tags.get("script", 0) == 0
    assert "onerror=alert" not in html.replace("onerror=alert(1)&gt;", "").replace(
        "onerror=alert(2)&gt;", ""
    )
    assert not any(name.startswith("on") for _tag, name, _value in parsed.attributes)
    assert not any(
        name in ("href", "src") and value.strip().lower().startswith("javascript:")
        for _tag, name, value in parsed.attributes
    )
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "</style><script>" not in html and "red;}" not in html
    assert html.count("</style>") == 1  # jedyny – zamyka osadzony arkusz


def test_report_hides_authorization_cookies_and_local_paths() -> None:
    snapshot = hostile_snapshot()
    finding = snapshot.findings[0]
    local = replace(
        snapshot,
        findings=(
            replace(
                finding,
                evidence=(
                    *finding.evidence,
                    SnapshotEvidence(
                        "file:///C:/Users/ExampleUser/strona.html",
                        r"C:\Users\ExampleUser\TajnyFolder\a.html",
                    ),
                ),
            ),
            *snapshot.findings[1:],
        ),
    )
    html = render_html(build_report(local))
    for secret in ("tajnytoken12345", "sekret-sesji", "theme=dark", "ExampleUser", "TajnyFolder"):
        assert secret not in html
    assert "Authorization: [ukryto]" in html and "Cookie: [ukryto]" in html


def test_polish_characters_and_utf8(page_html: str) -> None:
    assert page_html.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in page_html
    assert '<html lang="pl">' in page_html
    for word in ("Zażółć gęślą", "Ważność", "Najważniejsze problemy", "Rekomendacja"):
        assert word in page_html


def test_missing_data_is_reported_not_zeroed() -> None:
    html = render_html(build_report(site_snapshot(4, lab=False)))
    performance = section_text(html, "performance")
    assert "Brak pomiarów Lighthouse w tym audycie" in performance
    accessibility = section_text(html, "accessibility")
    assert "Brak danych axe-core" in accessibility


def test_very_long_url_and_title_are_clipped_and_wrappable() -> None:
    snapshot = page_snapshot()
    long_url = "https://example.com/" + "bardzo-dlugi-segment/" * 120
    long_title = "Bardzo długi tytuł problemu " * 60
    finding = replace(snapshot.findings[0], title=long_title, affected_urls=(long_url,))
    html = render_html(
        build_report(
            replace(snapshot, findings=(finding, *snapshot.findings[1:]), target=long_url),
            ReportSettings(),
        )
    )
    titles = re.findall(r"<h3>(Bardzo długi tytuł[^<]*)</h3>", html)
    assert titles and all(len(title) <= 300 for title in titles)
    assert f'class="url" href="{long_url}"' in html  # adres w całości, w kontenerze łamiącym linie
    assert ".url, .wrap { overflow-wrap: anywhere" in html


def test_fifty_page_site_report_stays_bounded() -> None:
    snapshot = site_snapshot(50)
    doc = build_report(snapshot)
    html = render_html(doc)
    assert doc.pages_total == len(snapshot.pages) >= 50 and len(doc.pages) == doc.pages_total
    assert len(doc.page_details) <= doc.settings.limits.page_details
    assert len(doc.finding_details) <= doc.settings.limits.findings
    assert len(html.encode("utf-8")) < 3 * 1024 * 1024


# --- samodzielność -------------------------------------------------------------------------------


def test_html_is_self_contained_without_cdn_or_scripts(site_html: str) -> None:
    parsed = structure(site_html)
    assert parsed.tags.get("script", 0) == 0 and parsed.tags.get("link", 0) == 0
    assert "@import" not in site_html and "url(http" not in site_html
    for tag, name, value in parsed.attributes:
        if name == "src":
            assert value.startswith("data:"), (tag, value)
    assert "Content-Security-Policy" in site_html and "default-src 'none'" in site_html
    assert "cdn" not in site_html.lower() or "cdn" in site_html.lower().split("<main>")[1]


def test_print_stylesheet_is_embedded(site_html: str) -> None:
    assert "@media print" in site_html and "@page { size: A4" in site_html
    assert "break-inside: avoid" in site_html and "display: table-header-group" in site_html


def test_logo_and_branding_are_embedded_safely() -> None:
    from tests.test_report_model import png

    from audyt_stron.core.reporting import ReportLogo

    settings = ReportSettings(
        logo=ReportLogo.from_bytes(png()),
        branding=ReportBranding(company_name="Agencja", accent="#112233", footer_text="Stopka"),
    )
    html = render_html(build_report(page_snapshot(), settings))
    assert '<img src="data:image/png;base64,' in html
    assert "--accent:#112233" in html and "Stopka" in html and "Agencja" in html
