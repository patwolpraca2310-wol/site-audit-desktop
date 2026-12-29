"""Etap 6: reguły SEO jednej strony – canonical, meta robots, X-Robots-Tag, hreflang, Open
Graph, dane strukturalne, H1 a title, ilość treści z typem strony, liczba linków."""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import IssueSource, PageAudit, RuleResult, RuleStatus, Severity
from audyt_stron.core.audit.rules import RuleContext
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import AuditKind
from audyt_stron.core.seo import extract
from audyt_stron.core.seo.page_type import PageType, classify_page

ENGINE = AuditEngine()
URL = "https://example.com/oferta"
WORDS = " ".join(f"słowo{i}" for i in range(400))


def audit(
    html: str,
    url: str | None = URL,
    headers: Mapping[str, str] | None = None,
    *,
    rendered: bool = False,
) -> PageAudit:
    context = RuleContext(base_url=url, headers=headers, rendered=rendered)
    return ENGINE.analyze(
        parse_html(html, url), source=url or "x", kind=AuditKind.URL, context=context
    )


def result(page: PageAudit, rule_id: str) -> RuleResult:
    return next(r for r in page.results if r.rule_id == rule_id)


def status(
    html: str,
    rule_id: str,
    url: str | None = URL,
    headers: Mapping[str, str] | None = None,
) -> RuleStatus:
    return result(audit(html, url, headers), rule_id).status


def head(inner: str) -> str:
    return f"<html><head>{inner}</head><body><p>x</p></body></html>"


# --- canonical ---------------------------------------------------------------------------------


def test_canonical_variants() -> None:
    link = '<link rel="canonical" href="{}">'
    assert status(head(""), "seo.canonical") is RuleStatus.INFO
    assert status(head(link.format(URL)), "seo.canonical") is RuleStatus.PASS
    other = result(audit(head(link.format("https://example.com/inna"))), "seo.canonical")
    assert other.status is RuleStatus.INFO and "inny adres" in other.message
    cross = result(audit(head(link.format("https://obca.example/x"))), "seo.canonical")
    assert cross.status is RuleStatus.WARNING and cross.severity is Severity.HIGH
    assert "inną domenę" in cross.message
    multiple = result(
        audit(head(link.format(URL) + link.format("https://example.com/b"))), "seo.canonical"
    )
    assert multiple.status is RuleStatus.ERROR and "różne adresy" in multiple.message
    relative = result(audit(head(link.format("/oferta"))), "seo.canonical")
    assert relative.status is RuleStatus.WARNING and "względny" in relative.message
    fragment = result(audit(head(link.format(URL + "#top"))), "seo.canonical")
    assert fragment.status is RuleStatus.WARNING and "fragment" in fragment.message
    params = result(audit(head(link.format(URL + "?id=1"))), "seo.canonical")
    assert "parametry" in params.message
    body = '<html><head></head><body><link rel="canonical" href="' + URL + '"></body></html>'
    assert "poza <head>" in result(audit(body), "seo.canonical").message
    assert status(head('<link rel="canonical" href="">'), "seo.canonical") is RuleStatus.ERROR


def test_canonical_from_http_link_header() -> None:
    headers = {"link": f'<{URL}>; rel="canonical"'}
    page = audit(head(""), headers=headers)
    assert result(page, "seo.canonical").status is RuleStatus.PASS


# --- robots ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected", "fragment"),
    [
        ("noindex", RuleStatus.WARNING, "noindex"),
        ("none", RuleStatus.WARNING, "noindex"),
        ("nofollow", RuleStatus.INFO, "nofollow"),
        ("index, noindex", RuleStatus.WARNING, "sprzeczne"),
        ("follow, nofollow", RuleStatus.WARNING, "sprzeczne"),
        ("index, follow", RuleStatus.PASS, "indeksowana"),
    ],
)
def test_meta_robots_directives(content: str, expected: RuleStatus, fragment: str) -> None:
    page = audit(head(f'<meta name="robots" content="{content}">'))
    check = result(page, "seo.meta_robots")
    assert check.status is expected and fragment in check.message.lower()


def test_meta_robots_for_other_bot_only() -> None:
    check = result(audit(head('<meta name="bingbot" content="noindex">')), "seo.meta_robots")
    assert check.status is RuleStatus.INFO and "bingbot" in check.message


def test_x_robots_tag() -> None:
    assert all(r.rule_id != "seo.x_robots_tag" for r in audit(head(""), url=None).results)
    assert status(head(""), "seo.x_robots_tag", headers={}) is RuleStatus.PASS
    check = result(
        audit(head(""), headers={"x-robots-tag": "noindex, nofollow"}), "seo.x_robots_tag"
    )
    assert check.status is RuleStatus.WARNING and check.source is IssueSource.HTTP
    assert "niewidoczny" in check.description or "HTML" in check.message
    google = result(
        audit(head(""), headers={"x-robots-tag": "googlebot: noindex"}), "seo.x_robots_tag"
    )
    assert google.status is RuleStatus.WARNING
    other = result(
        audit(head(""), headers={"x-robots-tag": "otherbot: noindex"}), "seo.x_robots_tag"
    )
    assert other.status is RuleStatus.PASS


def test_parse_x_robots_tag() -> None:
    parsed = extract.parse_x_robots_tag("googlebot: noindex, nofollow, max-snippet:-1")
    assert parsed == {"googlebot": {"noindex", "nofollow", "max-snippet"}}
    assert extract.parse_x_robots_tag("noindex") == {"*": {"noindex"}}


# --- hreflang ----------------------------------------------------------------------------------


def alt(lang: str, href: str) -> str:
    return f'<link rel="alternate" hreflang="{lang}" href="{href}">'


def test_hreflang_rules() -> None:
    full = alt("pl", URL) + alt("en", "https://example.com/en/offer") + alt("x-default", URL)
    ok = audit(f'<html lang="pl"><head>{full}</head><body></body></html>')
    assert result(ok, "seo.hreflang").status is RuleStatus.PASS
    invalid = result(audit(head(alt("polski", URL) + alt("pl", URL))), "seo.hreflang")
    assert invalid.status is RuleStatus.ERROR and "niepoprawny kod" in invalid.occurrences[0].note
    no_self = result(
        audit(head(alt("en", "https://example.com/en") + alt("x-default", URL))), "seo.hreflang"
    )
    assert "samej siebie" not in no_self.message  # x-default wskazuje tę stronę
    missing = result(audit(head(alt("en", "https://example.com/en"))), "seo.hreflang")
    assert missing.status is RuleStatus.INFO
    assert "samej siebie" in missing.message and "x-default" in missing.message
    relative = result(audit(head(alt("pl", "/oferta") + alt("x-default", URL))), "seo.hreflang")
    assert relative.status is RuleStatus.WARNING and "względne" in relative.message
    mismatch = audit(f'<html lang="de"><head>{alt("pl", URL)}{alt("x-default", URL)}</head></html>')
    assert result(mismatch, "seo.hreflang").status is RuleStatus.WARNING
    assert all(r.rule_id != "seo.hreflang" for r in audit(head("")).results)


# --- Open Graph i dane strukturalne ------------------------------------------------------------


def og(**values: str) -> str:
    return "".join(f'<meta property="og:{k}" content="{v}">' for k, v in values.items())


def test_open_graph_five_properties() -> None:
    full = og(title="T", description="D", image="https://x.example/a.jpg", url=URL, type="website")
    assert status(head(full), "social.open_graph") is RuleStatus.PASS
    partial = result(
        audit(head(og(title="T", description="D", image="https://x.example/a.jpg"))),
        "social.open_graph",
    )
    assert partial.status is RuleStatus.INFO and "og:url" in partial.message
    assert status(head(og(title="T", url=URL)), "social.open_graph") is RuleStatus.WARNING
    relative = result(
        audit(head(og(title="T", description="D", image="/a.jpg", url=URL, type="website"))),
        "social.open_graph",
    )
    assert relative.status is RuleStatus.INFO and "względny" in relative.message


def ld(data: str) -> str:
    return f'<script type="application/ld+json">{data}</script>'


def test_schema_quality() -> None:
    complete = ld('{"@context": "https://schema.org", "@type": "Organization", "name": "Firma"}')
    assert status(head(complete), "structured.schema") is RuleStatus.PASS
    empty = result(audit(head(ld(""))), "structured.schema")
    assert empty.status is RuleStatus.WARNING and "pusty" in empty.occurrences[0].note
    no_context = result(
        audit(head(ld('{"@type": "Organization", "name": "F"}'))), "structured.schema"
    )
    assert any("@context" in o.note for o in no_context.occurrences)
    product = result(
        audit(head(ld('{"@context": "https://schema.org", "@type": "Product", "name": "Kubek"}'))),
        "structured.schema",
    )
    assert product.status is RuleStatus.WARNING
    assert any("offers" in o.note for o in product.occurrences)
    article = ld(
        '{"@context": "https://schema.org", "@type": "Article", "headline": "Zupełnie inne"}'
    )
    mismatch = result(
        audit(
            f"<html><head><title>Kawa ziarnista</title>{article}</head>"
            "<body><h1>Kawa ziarnista</h1></body></html>"
        ),
        "structured.schema",
    )
    assert mismatch.status is RuleStatus.INFO and "heurystyka" in mismatch.occurrences[0].note
    two = complete + ld('{"@context": "https://schema.org", "@type": "WebSite", "name": "F"}')
    assert "2 blokach" in result(audit(head(two)), "structured.schema").message
    syntax = result(audit(head(ld("{zepsuty"))), "structured.json_ld")
    assert syntax.status is RuleStatus.ERROR


def test_h1_title_relation() -> None:
    same = (
        "<html><head><title>Kawa ziarnista</title></head>"
        "<body><h1>Kawa ziarnista</h1></body></html>"
    )
    assert status(same, "seo.h1.title_relation") is RuleStatus.PASS
    shared = "<title>Kawa ziarnista z Krakowa</title><body><h1>Najlepsza kawa</h1>"
    assert status(shared, "seo.h1.title_relation") is RuleStatus.PASS
    different = "<title>Cennik usług</title><body><h1>Witamy serdecznie</h1>"
    assert status(different, "seo.h1.title_relation") is RuleStatus.INFO


# --- typ strony i ilość treści -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "html", "expected"),
    [
        ("https://x.example/", "<p>x</p>", PageType.HOME),
        ("https://x.example/index.html", "<p>x</p>", PageType.HOME),
        ("https://x.example/kontakt", "<p>x</p>", PageType.CONTACT),
        ("https://x.example/o-nas", "<p>x</p>", PageType.ABOUT),
        ("https://x.example/uslugi/remonty", "<p>x</p>", PageType.SERVICE),
        ("https://x.example/blog/wpis", "<p>x</p>", PageType.ARTICLE),
        ("https://x.example/kategoria/buty", "<p>x</p>", PageType.CATEGORY),
        ("https://x.example/produkt/kubek", "<p>x</p>", PageType.PRODUCT),
        ("https://x.example/cokolwiek", ld('{"@type": "Product"}'), PageType.PRODUCT),
        (
            "https://x.example/cokolwiek",
            ld('{"@graph": [{"@type": "BlogPosting"}]}'),
            PageType.ARTICLE,
        ),
        (
            "https://x.example/cokolwiek",
            '<meta property="og:type" content="article">',
            PageType.ARTICLE,
        ),
        (
            "https://x.example/cokolwiek",
            '<article><time datetime="2026-01-01">1 I</time></article>',
            PageType.ARTICLE,
        ),
        ("https://x.example/cokolwiek", "<p>x</p>", PageType.OTHER),
    ],
)
def test_page_type_heuristic(url: str, html: str, expected: PageType) -> None:
    guess = classify_page(url, parse_html(html, url))
    assert guess.page_type is expected
    assert guess.description.startswith("prawdopodobnie")


def page_with(words: int, *, main: bool = True) -> str:
    text = " ".join(f"w{i}" for i in range(words))
    menu = "<nav>" + " ".join(f"menu{i}" for i in range(200)) + "</nav>"
    body = f"<main><p>{text}</p></main>" if main else f"<div><p>{text}</p></div>"
    return f"<!DOCTYPE html><html><head><title>T</title></head><body>{menu}{body}</body></html>"


def test_thin_content_depends_on_page_type() -> None:
    article = result(audit(page_with(100), "https://x.example/blog/wpis"), "content.thin")
    assert article.status is RuleStatus.WARNING and "250" in article.message
    product = result(audit(page_with(100), "https://x.example/produkt/kubek"), "content.thin")
    assert product.status is RuleStatus.PASS
    contact = result(audit(page_with(16), "https://x.example/kontakt"), "content.thin")
    assert contact.status is RuleStatus.PASS
    empty = result(audit(page_with(5), "https://x.example/uslugi/a"), "content.thin")
    assert empty.status is RuleStatus.WARNING and empty.severity is Severity.HIGH
    assert "praktycznie pusta" in empty.message
    # menu (200 słów w <nav>) nie jest liczone do treści głównej
    without_main = audit(page_with(10, main=False), "https://x.example/uslugi/a")
    assert result(without_main, "content.thin").details["words"] == 10


def test_thin_content_is_unverifiable_for_js_pages() -> None:
    spa = (
        '<!DOCTYPE html><html><body><div id="root"></div>'
        '<script src="/static/js/main.1a2b3c4d.js"></script></body></html>'
    )
    check = result(audit(spa, "https://x.example/uslugi/a"), "content.thin")
    assert check.status is RuleStatus.UNVERIFIABLE
    rendered = result(audit(spa, "https://x.example/uslugi/a", rendered=True), "content.thin")
    assert rendered.status is RuleStatus.WARNING


def test_words_summary_and_too_many_links() -> None:
    summary = result(audit(page_with(50)), "content.words")
    assert summary.summary and summary.details["main_words"] == 50
    many = "<body>" + "".join(f'<a href="/p{i}">Link {i}</a>' for i in range(320)) + "</body>"
    assert status(many, "seo.links.too_many") is RuleStatus.WARNING
    few = "<body>" + "".join(f'<a href="/p{i}">Link {i}</a>' for i in range(20)) + "</body>"
    assert all(r.rule_id != "seo.links.too_many" for r in audit(few).results)


def test_rule_metadata_for_issue_model() -> None:
    page = audit(head(""), headers={})
    for check in page.results:
        assert check.subcategory, check.rule_id
        assert isinstance(check.source, IssueSource)
    assert result(page, "security.headers.hsts").source is IssueSource.HTTP
    assert result(audit(head(""), rendered=True, headers={}), "seo.canonical").source is (
        IssueSource.BROWSER
    )
