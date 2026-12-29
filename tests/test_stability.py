"""Stabilizacja 1.5.1: regresje znalezione w audycie przejęcia wersji 1.5.0."""

from __future__ import annotations

import ast
import re
import time
from dataclasses import replace
from datetime import datetime
from functools import cache
from pathlib import Path

import pytest
from tests.test_assessment import rule
from tests.test_comparison import finding, snapshot
from tests.test_crawler import FakeHttp, Route, crawl
from tests.test_site_seo import seo_page

from audyt_stron.core.assessment import config
from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.assessment.models import AuditScore, DataAvailability
from audyt_stron.core.assessment.priorities import CONVERSION_TOKENS
from audyt_stron.core.assessment.scoring import score_site
from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.models import (
    DocumentStats,
    IssueScope,
    IssueSource,
    PageAudit,
    RuleCategory,
    RuleStatus,
)
from audyt_stron.core.audit.rules import RULES
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.comparison import compare_snapshots
from audyt_stron.core.comparison.config import PERFORMANCE_TOLERANCES
from audyt_stron.core.comparison.models import ChangeState
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.history.models import SnapshotMetric
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchResult
from audyt_stron.core.perf.findings import METRICS
from audyt_stron.core.perf.models import FIELD_METRICS, FormFactor
from audyt_stron.core.runner import run_audit
from audyt_stron.core.ux.analysis import EMAIL_RE, PRICE_RE, analyze_page

SITE_STRENGTH = "Witryna korzysta z HTTPS."
PAGE_STRENGTH = "Połączenie HTTPS przeszło automatyczne sprawdzenie."
NO_LAB = {"check_resources": False, "perf_mobile": False, "perf_desktop": False, "run_axe": False}


def site_routes(base: str) -> dict[str, Route]:
    return {
        f"{base}/": seo_page("Firma", "/a", "/b"),
        f"{base}/a": seo_page("A | Firma", "/"),
        f"{base}/b": seo_page("B | Firma", "/"),
    }


# --- HTTPS potwierdzone danymi --------------------------------------------------------------------


def test_site_without_https_has_no_https_strength() -> None:
    site, _http = crawl(site_routes("http://example.com"), "http://example.com/", **NO_LAB)
    site = with_site_assessment(site)
    assert site.technical is not None and not site.technical.https_confirmed
    assert site.assessment is not None
    assert SITE_STRENGTH not in site.assessment.summary.strengths


def test_site_with_working_https_has_https_strength() -> None:
    site, _http = crawl(site_routes("https://example.com"), "https://example.com/", **NO_LAB)
    site = with_site_assessment(site)
    assert site.technical is not None and site.technical.https_confirmed
    assert site.assessment is not None
    assert SITE_STRENGTH in site.assessment.summary.strengths


def test_https_redirecting_to_http_is_not_a_strength() -> None:
    routes = site_routes("http://example.com")
    routes["https://example.com/"] = (301, "http://example.com/")
    site, _http = crawl(routes, "https://example.com/", **NO_LAB)
    site = with_site_assessment(site)
    assert site.technical is not None and not site.technical.https_confirmed
    assert site.assessment is not None
    assert SITE_STRENGTH not in site.assessment.summary.strengths


def test_https_with_certificate_error_is_not_a_strength() -> None:
    def broken() -> FetchResult:
        raise FetchError(
            FetchErrorKind.CERTIFICATE, "Certyfikat wygasł.", url="https://example.com/b"
        )

    routes = site_routes("https://example.com")
    routes["https://example.com/b"] = broken
    site, _http = crawl(routes, "https://example.com/", **NO_LAB)
    site = with_site_assessment(site)
    assert site.technical is not None and not site.technical.https_confirmed
    assert site.assessment is not None
    assert SITE_STRENGTH not in site.assessment.summary.strengths


@pytest.mark.parametrize(
    ("url", "expected"), [("http://example.com/", False), ("https://example.com/", True)]
)
def test_page_https_strength_requires_fetched_https(url: str, expected: bool) -> None:
    http = FakeHttp({url: seo_page("Oferta", "/")})
    audit = with_page_assessment(AuditService(http=http).audit_url(url))
    assert audit.assessment is not None
    assert (PAGE_STRENGTH in audit.assessment.summary.strengths) is expected


def test_html_audit_never_claims_https() -> None:
    request = AuditRequest(AuditKind.HTML, seo_page("Oferta", "/"), tuple(AuditCategory))
    audit = run_audit(request)
    assert isinstance(audit, PageAudit) and audit.assessment is not None
    assert PAGE_STRENGTH not in audit.assessment.summary.strengths


# --- kategoria nieuruchomiona = brak danych -------------------------------------------------------

SELECTABLE = {
    AuditCategory.SEO: ScoreCategory.SEO,
    AuditCategory.PERFORMANCE: ScoreCategory.PERFORMANCE,
    AuditCategory.ACCESSIBILITY: ScoreCategory.ACCESSIBILITY,
    AuditCategory.UX: ScoreCategory.UX,
}


def assert_excluded(score: AuditScore, category: ScoreCategory, strengths: tuple[str, ...]) -> None:
    item = score.category(category)
    assert item.availability is DataAvailability.NO_DATA
    assert item.score is None and item.effective_weight == 0
    assert category not in score.included_categories
    assert category in score.excluded_categories
    assert not any(text.startswith(f"{category.label}:") for text in strengths)
    included = [score.category(other) for other in score.included_categories]
    weights = sum(other.configured_weight for other in included)
    expected = sum((other.score or 0) * other.configured_weight for other in included) / weights
    assert score.overall is not None and abs(score.overall - expected) <= 1


@pytest.mark.parametrize("skipped", list(SELECTABLE), ids=lambda item: item.value)
def test_site_category_not_run_is_no_data(skipped: AuditCategory) -> None:
    categories = tuple(item for item in AuditCategory if item is not skipped)
    options = replace(AuditOptions(delay_s=0), **NO_LAB)
    crawler = Crawler(
        AuditService(http=FakeHttp(site_routes("https://example.com"))),
        options,
        categories=categories,
    )
    site = with_site_assessment(crawler.run("https://example.com/"))
    assert site.assessment is not None
    assert_excluded(site.assessment.score, SELECTABLE[skipped], site.assessment.summary.strengths)


@pytest.mark.parametrize("skipped", list(SELECTABLE), ids=lambda item: item.value)
def test_page_category_not_run_is_no_data(skipped: AuditCategory) -> None:
    categories = tuple(item for item in AuditCategory if item is not skipped)
    request = AuditRequest(AuditKind.HTML, seo_page("Oferta", "/"), categories)
    audit = run_audit(request)
    assert isinstance(audit, PageAudit) and audit.assessment is not None
    assert_excluded(audit.assessment.score, SELECTABLE[skipped], audit.assessment.summary.strengths)


def test_site_technical_without_results_is_no_data() -> None:
    """Technical nie jest wyłączalny w formularzu – sprawdzamy zasadę „brak wyników = brak
    danych” na witrynie, której strony nie mają żadnego wyniku technicznego."""
    audit = PageAudit(
        "https://example.com/",
        AuditKind.URL,
        (rule("seo.baseline", RuleCategory.SEO),),
        DocumentStats(1000, 20, 500),
        datetime(2026, 1, 1),
        1.0,
    )
    page_record = PageRecord("https://example.com/", 0, audit=audit)
    site = SiteAudit(
        "https://example.com/",
        "https://example.com/",
        "host",
        (page_record,),
        (),
        1,
        datetime(2026, 1, 1),
        1.0,
    )
    score = score_site(site)
    assert_excluded(score, ScoreCategory.TECHNICAL, ())
    assert score.included_categories == (ScoreCategory.SEO,)


# --- zakres problemu w porównaniu -----------------------------------------------------------------

URLS = tuple(f"https://example.com/{name}" for name in ("a", "b", "c", "d"))


@pytest.mark.parametrize(
    ("before", "after", "state"),
    [
        (("multi_page", URLS[:3]), ("page", URLS[:1]), ChangeState.IMPROVED),
        (("page", URLS[:1]), ("multi_page", URLS[:3]), ChangeState.WORSENED),
        (("site_wide", URLS), ("multi_page", URLS[:2]), ChangeState.IMPROVED),
        (("multi_page", URLS[:2]), ("site_wide", URLS), ChangeState.WORSENED),
        (("site_wide", ()), ("multi_page", URLS[:2]), ChangeState.IMPROVED),
    ],
    ids=["multi→page", "page→multi", "site→multi", "multi→site", "site-bez-url→multi"],
)
def test_scope_change_is_one_continued_problem(
    before: tuple[str, tuple[str, ...]], after: tuple[str, tuple[str, ...]], state: ChangeState
) -> None:
    left = finding("seo.title", scope=before[0], urls=before[1], occurrences=max(1, len(before[1])))
    right = finding("seo.title", scope=after[0], urls=after[1], occurrences=max(1, len(after[1])))
    changes = compare_snapshots(
        snapshot("before", findings=(left,)), snapshot("after", findings=(right,))
    ).findings
    assert [item.state for item in changes] == [state]
    assert changes[0].before == left and changes[0].after == right


def test_same_rule_on_disjoint_pages_stays_two_problems() -> None:
    left = finding("seo.title", scope="page", urls=URLS[:1])
    right = finding("seo.title", scope="page", urls=URLS[1:2])
    result = compare_snapshots(snapshot("b", findings=(left,)), snapshot("a", findings=(right,)))
    states = sorted(item.state.value for item in result.findings)
    assert states == ["new", "resolved"]
    assert len({item.key for item in result.findings}) == 2


def test_different_rules_are_different_problems_and_title_is_ignored() -> None:
    left = finding("seo.title", scope="multi_page", urls=URLS[:2])
    renamed = replace(finding("seo.title", scope="page", urls=URLS[:1]), title="Inny tytuł")
    other = finding("seo.description", scope="page", urls=URLS[:1])
    result = compare_snapshots(
        snapshot("b", findings=(left,)), snapshot("a", findings=(renamed, other))
    )
    states = {item.key.split("|")[0]: item.state for item in result.findings}
    assert states == {"seo.title": ChangeState.IMPROVED, "seo.description": ChangeState.NEW}


def test_unchanged_scope_and_urls_stays_unchanged() -> None:
    item = finding("seo.title", scope="multi_page", urls=URLS[:2], occurrences=2)
    result = compare_snapshots(snapshot("b", findings=(item,)), snapshot("a", findings=(item,)))
    assert [change.state for change in result.findings] == [ChangeState.UNCHANGED]


# --- tolerancja TTI ------------------------------------------------------------------------------


def tti(value: float) -> tuple[SnapshotMetric, ...]:
    return (SnapshotMetric("tti", "TTI", value, "ms", "lighthouse", "mobile"),)


@pytest.mark.parametrize(
    ("before", "after", "state"),
    [
        (3000.0, 3080.0, ChangeState.UNCHANGED),
        (3000.0, 3290.0, ChangeState.UNCHANGED),
        (3000.0, 2720.0, ChangeState.UNCHANGED),
        (6000.0, 6450.0, ChangeState.UNCHANGED),
        (3000.0, 3400.0, ChangeState.WORSENED),
        (3000.0, 2600.0, ChangeState.IMPROVED),
        (6000.0, 6600.0, ChangeState.WORSENED),
    ],
)
def test_tti_has_explicit_noise_tolerance(before: float, after: float, state: ChangeState) -> None:
    result = compare_snapshots(
        snapshot("b", performance=tti(before)), snapshot("a", performance=tti(after))
    )
    (metric,) = result.performance
    # Wartości surowe pozostają widoczne; tolerancja wpływa wyłącznie na status.
    assert (metric.before, metric.after, metric.delta) == (before, after, after - before)
    assert metric.tolerance == max(300.0, before * 0.08)
    assert metric.state is state


def test_every_snapshot_metric_has_tolerance() -> None:
    keys = {*METRICS, *FIELD_METRICS, "score", "requests", "transfer"}
    assert keys <= PERFORMANCE_TOLERANCES.keys(), keys - PERFORMANCE_TOLERANCES.keys()


# --- wyrażenia regularne UX --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        (EMAIL_RE, "a" * 100_000 + "@" + "b" * 100_000),
        (EMAIL_RE, "a." * 100_000),
        (EMAIL_RE, "x@" * 100_000),
        (PRICE_RE, "1 " * 100_000),
        (PRICE_RE, "1." * 100_000),
        (PRICE_RE, "9" * 200_000),
    ],
    ids=["email-at", "email-dots", "email-many-at", "price-spaces", "price-dots", "price-digits"],
)
def test_ux_patterns_are_linear_on_pathological_text(pattern: re.Pattern[str], text: str) -> None:
    started = time.perf_counter()
    list(pattern.finditer(text))
    # 1.5.0: ~4 s już dla 40 tys. znaków (złożoność kwadratowa); teraz milisekundy dla 200 tys.
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize(
    ("text", "emails"),
    [
        ("Napisz: kontakt@firma.example.", ["kontakt@firma.example"]),
        ("jan.kowalski+oferty@mail.example.com", ["jan.kowalski+oferty@mail.example.com"]),
        ("mailto:biuro@sklep-24.example.com", ["biuro@sklep-24.example.com"]),
        ("a_b@x.example i druga: zespół@przykład.pl", ["a_b@x.example", "zespół@przykład.pl"]),
        (
            "e-mail: obsluga.klienta@poczta.firma.example.com;",
            ["obsluga.klienta@poczta.firma.example.com"],
        ),
        ("brak adresu @ tutaj", []),
        ("user@localhost", []),
    ],
)
def test_email_pattern_keeps_semantics(text: str, emails: list[str]) -> None:
    assert [match.group() for match in EMAIL_RE.finditer(text)] == emails


@pytest.mark.parametrize(
    ("text", "price"),
    [
        ("Cena: 1 299,00 zł", True),
        ("od 99 PLN", True),
        ("1.299,99 EUR", True),
        ("100$", True),
        ("Koszt 49,90zł brutto", True),
        ("Promocja: 19,99 €", True),
        ("2024 rok", False),
        ("tel. 123 456 789", False),
    ],
)
def test_price_pattern_keeps_semantics(text: str, price: bool) -> None:
    assert bool(PRICE_RE.search(text)) is price


def test_ux_analysis_of_pathological_page_is_fast() -> None:
    body = "a" * 50_000 + "@" + "b" * 50_000 + " " + "1 " * 50_000
    document = parse_html(f"<html><body><main><p>{body}</p></main></body></html>")
    started = time.perf_counter()
    audit = analyze_page(document, "https://example.com/")
    assert time.perf_counter() - started < 3.0
    assert audit.url == "https://example.com/"


# --- konfiguracja scoringu bez martwych wpisów ---------------------------------------------------

SRC = Path(__file__).resolve().parents[1] / "src" / "audyt_stron"
CONFIG = SRC / "core" / "assessment" / "config.py"


@cache
def rule_id_catalog() -> frozenset[str]:
    """Wszystkie rule_id, które aplikacja może wygenerować (bez samej konfiguracji scoringu).

    Źródła: rejestr reguł HTML, literały identyfikatorów w kodzie (problemy witryny, Lighthouse,
    axe, UX), stałe początki identyfikatorów budowanych f-stringiem oraz rodzina metryk
    ``perf.<tryb>.<metryka>``.
    """
    ids = {item.rule_id for item in RULES}
    families = {rule_id.split(".")[0] for rule_id in ids} | {"site", "ux", "axe", "performance"}
    alternatives = "|".join(sorted(families))
    literal = re.compile(rf"(?:{alternatives})(?:\.[a-z0-9_]+)+")
    stub = re.compile(rf"(?:{alternatives})(?:\.[a-z0-9_]+)*\.")
    for path in SRC.rglob("*.py"):
        if path == CONFIG:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if literal.fullmatch(node.value):
                    ids.add(node.value)
            elif isinstance(node, ast.JoinedStr) and node.values:
                head = node.values[0]
                if (
                    isinstance(head, ast.Constant)
                    and isinstance(head.value, str)
                    and stub.fullmatch(head.value)
                ):
                    ids.add(head.value)
    ids.update(
        f"perf.{mode.value}.{key}"
        for mode in FormFactor
        for key in (*METRICS, "score", "main_thread")
    )
    return frozenset(ids)


def test_rule_id_catalog_sees_real_rule_families() -> None:
    catalog = rule_id_catalog()
    for expected in (
        "seo.title.presence",
        "site.tech.status_5xx",
        "ux.nav.missing",
        "perf.mobile.cls",
        "perf.desktop.main_thread",
    ):
        assert expected in catalog
    assert any(rule_id.startswith("ux.ecommerce.") for rule_id in catalog)


@pytest.mark.parametrize(
    "name", ["ESSENTIAL_RULE_PREFIXES", "IMPORTANT_RULE_PREFIXES", "ADVISORY_RULE_PREFIXES"]
)
def test_rule_profile_prefixes_match_existing_rule_ids(name: str) -> None:
    catalog = rule_id_catalog()
    dead = [
        prefix
        for prefix in getattr(config, name)
        if not any(rule_id.startswith(prefix) for rule_id in catalog)
    ]
    assert not dead, f"{name}: wpisy bez żadnej reguły: {dead}"


@pytest.mark.parametrize("name", ["QUICK_WIN_RULE_TOKENS", "HIGH_EFFORT_RULE_TOKENS"])
def test_effort_tokens_match_existing_rule_ids(name: str) -> None:
    catalog = rule_id_catalog()
    dead = [token for token in getattr(config, name) if not any(token in item for item in catalog)]
    assert not dead, f"{name}: wpisy bez żadnej reguły: {dead}"


def test_conversion_tokens_match_existing_ux_rule_ids() -> None:
    ux = [rule_id for rule_id in rule_id_catalog() if rule_id.startswith("ux.")]
    dead = [token for token in CONVERSION_TOKENS if not any(token in rule_id for rule_id in ux)]
    assert not dead, f"CONVERSION_TOKENS: wpisy bez żadnej reguły UX: {dead}"


def test_profile_lists_do_not_overlap() -> None:
    groups = (
        config.ESSENTIAL_RULE_PREFIXES,
        config.IMPORTANT_RULE_PREFIXES,
        config.ADVISORY_RULE_PREFIXES,
    )
    flat = [prefix for group in groups for prefix in group]
    assert len(flat) == len(set(flat))


def test_multiplier_tables_cover_exactly_known_values() -> None:
    assert set(config.CATEGORY_WEIGHTS) == set(ScoreCategory)
    assert set(config.SCOPE_MULTIPLIERS) == {item.value for item in IssueScope}
    assert set(config.SOURCE_MULTIPLIERS) == {item.value for item in IssueSource}
    assert set(config.STATUS_MULTIPLIERS) == {item.value for item in RuleStatus}
    assert set(config.LIGHTHOUSE_MODE_WEIGHTS) == {item.value for item in FormFactor}
