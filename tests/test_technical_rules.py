"""Etap 7: reguły techniczne jednej strony – nagłówki HTTP (w tym bezpieczeństwa), HTTPS,
przekierowania, struktura URL, HTML techniczny, zasoby, obrazy i mixed content."""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import (
    IssueSource,
    PageAudit,
    Redirect,
    RuleCategory,
    RuleResult,
    RuleStatus,
)
from audyt_stron.core.audit.rules import RuleContext
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import AuditKind

ENGINE = AuditEngine()
HTTPS = "https://example.com/strona"
HTTP = "http://example.com/strona"
GOOD_HEADERS = {
    "content-type": "text/html; charset=utf-8",
    "content-encoding": "gzip",
    "cache-control": "max-age=300",
    "etag": '"abc"',
    "strict-transport-security": "max-age=31536000",
    "content-security-policy": "default-src 'self'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=()",
}
DOC = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>T</title></head>'
    "<body>{}</body></html>"
)


def audit(
    body: str = "<p>x</p>",
    url: str | None = HTTPS,
    headers: Mapping[str, str] | None = None,
    *,
    redirects: tuple[Redirect, ...] = (),
    requested: str | None = None,
    raw: bool = False,
) -> PageAudit:
    html = body if raw else DOC.format(body)
    charset = None
    if headers and "charset=" in headers.get("content-type", ""):
        charset = headers["content-type"].split("charset=")[1]
    context = RuleContext(
        base_url=url,
        http_charset=charset,
        headers=headers,
        requested_url=requested or url,
        redirects=redirects,
    )
    return ENGINE.analyze(
        parse_html(html, url), source=url or "x", kind=AuditKind.URL, context=context
    )


def result(page: PageAudit, rule_id: str) -> RuleResult:
    return next(r for r in page.results if r.rule_id == rule_id)


def has(page: PageAudit, rule_id: str) -> bool:
    return any(r.rule_id == rule_id for r in page.results)


def without(name: str) -> dict[str, str]:
    return {k: v for k, v in GOOD_HEADERS.items() if k != name}


# --- nagłówki HTTP -----------------------------------------------------------------------------


def test_http_rules_do_not_apply_to_pasted_html() -> None:
    page = audit(url=None, headers=None)
    for rule_id in (
        "security.headers.hsts",
        "tech.http.content_type",
        "security.https",
        "tech.url.structure",
        "tech.http.redirects",
    ):
        assert not has(page, rule_id), rule_id


def test_good_headers_pass() -> None:
    page = audit("<p>" + "tekst " * 600 + "</p>", headers=GOOD_HEADERS)
    for rule_id in (
        "security.headers.hsts",
        "security.headers.csp",
        "security.headers.content_type_options",
        "security.headers.referrer_policy",
        "security.headers.permissions_policy",
        "tech.http.content_type",
        "tech.http.compression",
        "tech.http.caching",
        "security.https",
    ):
        check = result(page, rule_id)
        assert check.status is RuleStatus.PASS, (rule_id, check.message)
        assert check.source is IssueSource.HTTP


@pytest.mark.parametrize(
    ("header", "rule_id", "expected"),
    [
        ("strict-transport-security", "security.headers.hsts", RuleStatus.WARNING),
        ("content-security-policy", "security.headers.csp", RuleStatus.INFO),
        ("x-content-type-options", "security.headers.content_type_options", RuleStatus.WARNING),
        ("referrer-policy", "security.headers.referrer_policy", RuleStatus.INFO),
        ("permissions-policy", "security.headers.permissions_policy", RuleStatus.INFO),
    ],
)
def test_missing_security_headers_are_not_critical(
    header: str, rule_id: str, expected: RuleStatus
) -> None:
    check = result(audit(headers=without(header)), rule_id)
    assert check.status is expected
    assert check.category is RuleCategory.SECURITY  # bezpieczeństwo, nie SEO
    assert check.severity.value <= 2


def test_security_header_details() -> None:
    assert not has(audit(url=HTTP, headers=GOOD_HEADERS), "security.headers.hsts")  # tylko HTTPS
    short = {**GOOD_HEADERS, "strict-transport-security": "max-age=600"}
    assert result(audit(headers=short), "security.headers.hsts").status is RuleStatus.INFO
    unsafe = {**GOOD_HEADERS, "referrer-policy": "unsafe-url"}
    assert result(audit(headers=unsafe), "security.headers.referrer_policy").status is (
        RuleStatus.WARNING
    )
    report_only = {
        **without("content-security-policy"),
        "content-security-policy-report-only": "default-src 'self'",
    }
    assert "Report-Only" in result(audit(headers=report_only), "security.headers.csp").message


def test_content_type_header() -> None:
    assert result(audit(headers=without("content-type")), "tech.http.content_type").status is (
        RuleStatus.WARNING
    )
    mismatch = {**GOOD_HEADERS, "content-type": "text/html; charset=iso-8859-2"}
    check = result(audit(headers=mismatch), "tech.http.content_type")
    assert check.status is RuleStatus.WARNING and "różni się" in check.message
    no_charset = {**GOOD_HEADERS, "content-type": "text/html"}
    raw = "<html><head><title>T</title></head><body>x</body></html>"
    assert result(audit(raw, headers=no_charset, raw=True), "tech.http.content_type").status is (
        RuleStatus.WARNING
    )


def test_compression_and_caching() -> None:
    big = "<p>" + "tekst " * 600 + "</p>"
    assert result(
        audit(big, headers=without("content-encoding")), "tech.http.compression"
    ).status is (RuleStatus.WARNING)
    assert not has(audit("<p>x</p>", headers=without("content-encoding")), "tech.http.compression")
    bare = {"content-type": "text/html; charset=utf-8"}
    assert result(audit(headers=bare), "tech.http.caching").status is RuleStatus.INFO
    cache_only = {**bare, "cache-control": "no-cache"}
    assert "ETag" in result(audit(headers=cache_only), "tech.http.caching").message


# --- HTTPS, przekierowania, URL ---------------------------------------------------------------


def test_https_rule() -> None:
    check = result(audit(url=HTTP, headers=GOOD_HEADERS), "security.https")
    assert check.status is RuleStatus.ERROR
    assert result(audit(headers=GOOD_HEADERS), "security.https").status is RuleStatus.PASS


def test_redirect_rules() -> None:
    chain = (
        Redirect("http://example.com/a", 301, "https://example.com/a"),
        Redirect("https://example.com/a", 301, HTTPS),
    )
    check = result(audit(headers=GOOD_HEADERS, redirects=chain), "tech.http.redirects")
    assert check.status is RuleStatus.WARNING and check.count == 2
    temporary = (Redirect("https://example.com/a", 302, HTTPS),)
    assert result(
        audit(headers=GOOD_HEADERS, redirects=temporary), "tech.http.redirects"
    ).status is (RuleStatus.INFO)
    assert result(audit(headers=GOOD_HEADERS), "tech.http.redirects").status is RuleStatus.PASS


@pytest.mark.parametrize(
    ("url", "expected", "fragment"),
    [
        ("https://example.com/" + "a" * 130, RuleStatus.INFO, "długi"),
        ("https://example.com/" + "a" * 2100, RuleStatus.ERROR, "limit"),
        ("https://example.com/p?a=1&a=2", RuleStatus.WARNING, "powtórzone"),
        ("https://example.com/p?a=1&b=2&c=3&d=4&e=5", RuleStatus.INFO, "wiele parametrów"),
        ("https://example.com/moja%20strona", RuleStatus.WARNING, "spacje"),
        ("https://example.com/Oferta", RuleStatus.INFO, "wielkie litery"),
        ("https://example.com/p?PHPSESSID=abc", RuleStatus.WARNING, "sesji"),
        ("https://example.com/a//b", RuleStatus.WARNING, "podwójny"),
        ("https://example.com/zażółć", RuleStatus.INFO, "ASCII"),
        ("https://example.com/oferta_specjalna", RuleStatus.PASS, "czytelną"),
    ],
)
def test_url_structure(url: str, expected: RuleStatus, fragment: str) -> None:
    check = result(audit(url=url, headers=GOOD_HEADERS), "tech.url.structure")
    assert check.status is expected and fragment in check.message


# --- HTML techniczny ---------------------------------------------------------------------------


def test_html_technical_rules() -> None:
    base = result(audit('<base href="https://inna.example/">'), "tech.base")
    assert base.status is RuleStatus.WARNING
    assert result(audit('<base href="/"><base href="/x/">'), "tech.base").status is (
        RuleStatus.WARNING
    )
    invalid = audit(
        '<a href="http//example.com">a</a><a href="/moja strona">b</a>'
        '<a href="www.example.com">c</a><a href="/ok">d</a><a href="tel:+48">e</a>'
    )
    assert result(invalid, "tech.links.invalid").count == 3
    handlers = result(audit('<button onclick="go()">x</button>'), "tech.inline_handlers")
    assert handlers.status is RuleStatus.INFO
    old = result(audit("<center><font>stare</font></center>"), "tech.deprecated")
    assert old.status is RuleStatus.WARNING and "<center>" in old.message


def test_dom_size_depth_and_html_size() -> None:
    assert result(audit("<p>x</p>" * 10), "tech.dom.size").status is RuleStatus.PASS
    assert result(audit("<span>x</span>" * 1600), "tech.dom.size").status is RuleStatus.WARNING
    assert result(audit("<span>x</span>" * 3100), "tech.dom.size").status is RuleStatus.ERROR
    deep = "<div>" * 40 + "x" + "</div>" * 40
    depth = result(audit(deep), "tech.dom.depth")
    levels = depth.details["depth"]
    assert depth.status is RuleStatus.WARNING and isinstance(levels, int) and levels > 32
    big = "<p>" + "x" * 1_100_000 + "</p>"
    assert result(audit(big), "tech.html.size").status is RuleStatus.WARNING


def test_resources() -> None:
    page = audit(
        '<link rel="stylesheet" href="/a.css"><link rel="stylesheet" href="/a.css">'
        '<script src="/app.js"></script><script src=""></script>'
        '<link rel="preload" as="font" href="/f.woff2">'
    )
    check = result(page, "tech.resources")
    assert check.status is RuleStatus.WARNING
    notes = [o.note for o in check.occurrences]
    assert "dołączony 2×" in notes and "pusty adres" in notes
    assert check.details["fonts"] == 1 and check.details["css"] == 2
    many = audit("".join(f'<script src="/s{i}.js"></script>' for i in range(45)))
    assert "bardzo dużo skryptów" in result(many, "tech.resources").message.lower()
    assert result(audit("<p>x</p>"), "tech.resources").status is RuleStatus.PASS


def test_images_rule() -> None:
    missing = result(audit('<img alt="a">'), "tech.images")
    assert missing.status is RuleStatus.ERROR
    no_sizes = result(
        audit('<img src="/a.jpg" srcset="/a-400.jpg 400w, /a-800.jpg 800w" alt="">'), "tech.images"
    )
    assert any("sizes" in o.note for o in no_sizes.occurrences)
    bad = result(audit('<img src="/a.jpg" srcset="/a.jpg 2y" alt="">'), "tech.images")
    assert any("srcset" in o.note for o in bad.occurrences)
    data_uri = "data:image/png;base64," + "A" * 12_000
    assert any(
        "data URI" in o.note
        for o in result(audit(f'<img src="{data_uri}" alt="">'), "tech.images").occurrences
    )
    summary = result(
        audit('<img src="/a.webp" alt=""><img src="https://cdn.other.example/b.png" alt="">'),
        "tech.images",
    )
    assert summary.status is RuleStatus.INFO and summary.details["external"] == 1
    assert summary.details["formats"] == {"webp": 1, "png": 1}
    many = audit("".join(f'<img src="/i{i}.jpg" alt="">' for i in range(105)))
    assert result(many, "tech.images").status is RuleStatus.WARNING


def test_mixed_content_extended() -> None:
    page = audit(
        '<img src="/a.jpg" srcset="http://example.com/a2.jpg 2x" alt="">'
        '<video poster="http://example.com/p.jpg"></video>'
    )
    assert result(page, "security.mixed_content").count == 2
    form = audit('<form action="http://example.com/wyslij"><input name="a"></form>')
    check = result(form, "security.mixed_content")
    assert check.status is RuleStatus.WARNING and "Formularze" in check.message
    assert not has(audit(url=HTTP), "security.mixed_content")
