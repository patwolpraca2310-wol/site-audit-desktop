"""Etap 3: parser HTML, reguły i silnik audytu kodu HTML."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import PageAudit, RuleCategory, RuleResult, RuleStatus, Severity
from audyt_stron.core.audit.rules import RULES
from audyt_stron.core.audit.rules.base import Rule
from audyt_stron.core.html import MAX_ELEMENTS, MAX_SOURCE_CHARS, parse_html
from audyt_stron.core.models import AuditCategory, AuditKind
from audyt_stron.core.net.decoding import decode_html

FIXTURES = Path(__file__).parent / "fixtures"
ENGINE = AuditEngine()


def audit(html: str, base_url: str | None = None) -> PageAudit:
    return ENGINE.analyze_html(html, source="test", base_url=base_url)


def result(page: PageAudit, rule_id: str) -> RuleResult:
    matches = [r for r in page.results if r.rule_id == rule_id]
    assert matches, f"brak wyniku reguły {rule_id}"
    return matches[0]


def status(html: str, rule_id: str, base_url: str | None = None) -> RuleStatus:
    return result(audit(html, base_url), rule_id).status


@pytest.fixture(scope="module")
def good() -> PageAudit:
    return audit(
        (FIXTURES / "good_page.html").read_text(encoding="utf-8"), "https://kawiarnia.example.com/"
    )


@pytest.fixture(scope="module")
def broken() -> PageAudit:
    return audit((FIXTURES / "broken_page.html").read_text(encoding="utf-8"))


# --- parser -----------------------------------------------------------------------------------


def test_rule_ids_are_unique_and_complete() -> None:
    ids = [rule.rule_id for rule in RULES]
    assert len(ids) == len(set(ids)) >= 45
    assert all(rule.recommendation and rule.description for rule in RULES)


@pytest.mark.parametrize("source", ["", "   ", None])
def test_empty_input_gives_consistent_result(source: str | None) -> None:
    document = parse_html(source)
    assert document.elements == [] and document.is_fragment
    page = ENGINE.analyze_html(source or "", source="pusty")
    assert result(page, "seo.title.presence").status is RuleStatus.ERROR
    assert result(page, "seo.h1").status is RuleStatus.ERROR


def test_fragment_without_html_and_body() -> None:
    document = parse_html("<div><p>Akapit <a href='/x'>link</a></div>")
    assert document.is_fragment
    assert [e.tag for e in document.elements] == ["div", "p", "a"]
    assert document.visible_text() == "Akapit link"
    assert result(audit("<p>fragment"), "tech.html_quality").status is RuleStatus.INFO


def test_broken_html_is_repaired_and_reported() -> None:
    document = parse_html("<html><body><div><p>jeden<p>dwa</span></b></div><li>a<li>b</body>")
    paragraphs = document.find_all("p")
    assert len(paragraphs) == 2 and paragraphs[1].parent is paragraphs[0].parent
    assert document.stray_end_tags == 2
    assert [li.text() for li in document.find_all("li")] == ["a", "b"]


def test_huge_document_is_truncated_quickly() -> None:
    chunk = "<div class='x'><p>tekst <a href='/p'>link</a></p></div>"
    html = "<html><body>" + chunk * (MAX_SOURCE_CHARS // len(chunk) + 1000) + "</body></html>"
    started = time.perf_counter()
    document = parse_html(html)
    assert document.truncated and document.element_limit_reached
    assert len(document.elements) == MAX_ELEMENTS
    assert time.perf_counter() - started < 20
    page = ENGINE.analyze(document, source="duzy", kind=AuditKind.HTML)
    assert result(page, "tech.html_quality").status is RuleStatus.WARNING


def test_deeply_nested_markup_does_not_overflow() -> None:
    page = audit("<div>" * 8000 + "tekst" + "</div>" * 8000)
    assert page.stats.elements == 8000


def test_strange_bytes_and_encodings_are_decoded() -> None:
    text, encoding = decode_html("<p>Zażółć</p>".encode("cp1250"), "windows-1250")
    assert text == "<p>Zażółć</p>" and encoding == "cp1250"
    text, encoding = decode_html('<meta charset="iso-8859-2"><p>ł</p>'.encode("iso-8859-2"))
    assert "ł" in text
    text, _ = decode_html(b"\xef\xbb\xbf<p>BOM</p>")
    assert text == "<p>BOM</p>"
    text, encoding = decode_html(b"<p>\xff\xfe\xfa</p>", "utf-8")
    assert "<p>" in text  # błędne bajty nie przerywają analizy
    assert audit("\x00�<<>>&&;<").results


# --- reguły -----------------------------------------------------------------------------------


def test_good_page_has_no_errors(good: PageAudit) -> None:
    assert good.errors == [], [r.rule_id for r in good.errors]
    for rule_id in (
        "seo.title.presence",
        "seo.description.presence",
        "seo.canonical",
        "a11y.lang",
        "tech.charset",
        "tech.viewport",
        "seo.h1",
        "a11y.headings.hierarchy",
        "social.open_graph",
        "structured.json_ld",
        "semantics.landmarks",
        "forms.labels",
    ):
        assert result(good, rule_id).status is RuleStatus.PASS, rule_id


def test_broken_page_reports_expected_problems(broken: PageAudit) -> None:
    expected = {
        "seo.title.presence": RuleStatus.ERROR,
        "seo.description.presence": RuleStatus.WARNING,
        "seo.meta_robots": RuleStatus.WARNING,
        "seo.h1": RuleStatus.WARNING,
        "content.headings.empty": RuleStatus.WARNING,
        "a11y.headings.hierarchy": RuleStatus.WARNING,
        "a11y.img.alt_missing": RuleStatus.ERROR,
        "a11y.img.alt_empty": RuleStatus.INFO,
        "a11y.links.no_text": RuleStatus.ERROR,
        "links.empty_href": RuleStatus.WARNING,
        "a11y.links.generic_text": RuleStatus.WARNING,
        "forms.labels": RuleStatus.ERROR,
        "forms.structure": RuleStatus.WARNING,
        "a11y.buttons.no_text": RuleStatus.ERROR,
        "tech.ids.duplicate": RuleStatus.ERROR,
        "tech.ids.empty": RuleStatus.WARNING,
        "a11y.interactive.no_name": RuleStatus.ERROR,
        "structured.json_ld": RuleStatus.ERROR,
        "a11y.iframe.title": RuleStatus.WARNING,
        "a11y.lang": RuleStatus.WARNING,
        "tech.viewport": RuleStatus.WARNING,
    }
    for rule_id, expected_status in expected.items():
        assert result(broken, rule_id).status is expected_status, rule_id
    duplicate = result(broken, "tech.ids.duplicate")
    assert duplicate.count == 2 and "box" in duplicate.message
    assert duplicate.occurrences[0].snippet.startswith('<div id="box">')


@pytest.mark.parametrize(
    ("title", "expected"),
    [("Krótki", RuleStatus.WARNING), ("x" * 45, RuleStatus.PASS), ("x" * 80, RuleStatus.WARNING)],
)
def test_title_length(title: str, expected: RuleStatus) -> None:
    assert status(f"<title>{title}</title>", "seo.title.length") is expected


def test_title_missing_empty_and_duplicated() -> None:
    assert status("<p>x</p>", "seo.title.presence") is RuleStatus.ERROR
    assert status("<title>  </title>", "seo.title.presence") is RuleStatus.ERROR
    assert status("<title>A</title><title>B</title>", "seo.title.presence") is RuleStatus.WARNING
    assert all(r.rule_id != "seo.title.length" for r in audit("<p>x</p>").results)


def test_description_rules() -> None:
    assert (
        status('<meta name="description" content="">', "seo.description.presence")
        is RuleStatus.WARNING
    )
    short = '<meta name="description" content="Za krótko">'
    assert status(short, "seo.description.length") is RuleStatus.WARNING
    good = f'<meta name="description" content="{"a" * 120}">'
    assert status(good, "seo.description.length") is RuleStatus.PASS


def test_headings_multiple_h1_and_skips() -> None:
    assert status("<h1>A</h1><h1>B</h1>", "seo.h1") is RuleStatus.WARNING
    skip = result(audit("<h1>A</h1><h2>B</h2><h4>C</h4><h2>D</h2>"), "a11y.headings.hierarchy")
    assert skip.status is RuleStatus.WARNING and skip.occurrences[0].note == "H2 → H4"
    outline = result(audit("<h1>A</h1><h2>B</h2><h3>C</h3>"), "content.headings.outline")
    assert outline.details["H2"] == 1 and outline.details["H3"] == 1


def test_images_alt_lazy_and_other_elements() -> None:
    html = "<img src=a alt=Kot><img src=b><img src=c alt=''><img src=d><input type=image src=x>"
    page = audit(html)
    assert result(page, "a11y.img.alt_missing").count == 2
    assert result(page, "a11y.img.alt_empty").count == 1
    assert result(page, "perf.img.lazy_loading").status is RuleStatus.INFO
    assert result(page, "a11y.alt.other_elements").status is RuleStatus.ERROR
    assert result(page, "content.images.summary").details["img"] == 4


def test_links_classification() -> None:
    html = (
        '<a href="/o-nas">O nas</a><a href="https://www.example.com/x">X</a>'
        '<a href="https://inny.example.org">Inny</a><a href="mailto:a@b.example">Mail</a>'
        '<a href="tel:+48600">Tel</a><a href="#top">Góra</a>'
        '<a href="/wew" rel="nofollow">Wewnętrzny nofollow</a>'
    )
    page = audit(html, "https://example.com/")
    counts = result(page, "links.summary").details
    assert counts == {"internal": 3, "external": 1, "mailto": 1, "tel": 1, "anchor": 1}
    assert result(page, "seo.links.nofollow").status is RuleStatus.WARNING


def test_link_without_text_accepts_aria_label_and_img_alt() -> None:
    html = '<a href="/a" aria-label="Koszyk"><svg></svg></a><a href="/b"><img src=x alt="Logo"></a>'
    assert status(html, "a11y.links.no_text") is RuleStatus.PASS


def test_forms_labels_and_buttons() -> None:
    labelled = (
        "<label>Imię <input name=a></label><label for=e>E</label><input id=e><input aria-label=x>"
    )
    assert status(labelled, "forms.labels") is RuleStatus.PASS
    assert status("<input placeholder=Szukaj>", "forms.labels") is RuleStatus.ERROR
    assert (
        status("<button aria-label=Zamknij><svg></svg></button>", "a11y.buttons.no_text")
        is RuleStatus.PASS
    )
    get_password = "<form><input type=password aria-label=h><button>OK</button></form>"
    assert status(get_password, "forms.structure") is RuleStatus.WARNING


def test_cta_emails_and_phones() -> None:
    page = audit(
        '<a href="/k">Skontaktuj się</a><p>Tel. 600 700 800, mail: biuro@firma.example</p>'
    )
    assert result(page, "content.cta").status is RuleStatus.INFO
    assert result(page, "content.contact.email").details["emails"] == ["biuro@firma.example"]
    assert result(page, "content.contact.phone").count == 1
    assert status("<p>Brak wezwań</p>", "content.cta") is RuleStatus.WARNING


def test_open_graph_twitter_and_schema() -> None:
    assert (
        status('<meta property="og:title" content="T">', "social.open_graph") is RuleStatus.WARNING
    )
    assert (
        status('<meta name="twitter:card" content="summary">', "social.twitter_card")
        is RuleStatus.PASS
    )
    graph = (
        '<script type="application/ld+json">'
        '{"@graph": [{"@type": "Organization"}, {"@type": ["WebSite"]}]}</script>'
    )
    schema = result(audit(graph), "structured.json_ld")
    types = schema.details["types"]
    assert isinstance(types, (list, tuple))
    assert schema.status is RuleStatus.PASS and set(types) == {
        "Organization",
        "WebSite",
    }
    micro = '<div itemscope itemtype="https://schema.org/Product">x</div>'
    assert status(micro, "structured.json_ld") is RuleStatus.PASS


def test_security_and_technical_rules() -> None:
    mixed = '<img src="http://cdn.example.com/a.png" alt=a><script src="https://x/a.js"></script>'
    assert status(mixed, "security.mixed_content", "https://example.com/") is RuleStatus.ERROR
    assert all(r.rule_id != "security.mixed_content" for r in audit(mixed).results)
    blocking = '<html><head><script src="/a.js"></script></head><body></body></html>'
    assert status(blocking, "perf.scripts") is RuleStatus.WARNING
    assert (
        status('<meta http-equiv="refresh" content="0;url=/x">', "tech.meta_refresh")
        is RuleStatus.WARNING
    )
    styles = "".join(f'<p style="color:red">{i}</p>' for i in range(60))
    assert status(styles, "perf.inline_styles") is RuleStatus.WARNING


def test_unverifiable_aspects_are_marked_explicitly(good: PageAudit) -> None:
    rendering = result(good, "a11y.rendering_required")
    assert rendering.status is RuleStatus.UNVERIFIABLE
    assert "kontrast" in rendering.message


def test_category_filter_limits_rules() -> None:
    page = ENGINE.analyze_html("<p>x</p>", source="t", categories=(AuditCategory.SECURITY,))
    categories = {r.category for r in page.results}
    assert categories <= {RuleCategory.SECURITY, RuleCategory.TECHNICAL}
    assert RuleCategory.TECHNICAL in categories


def test_failing_rule_does_not_break_audit() -> None:

    def broken_check(document, context):  # noqa: ANN001, ANN202
        raise RuntimeError("awaria")

    engine = AuditEngine(
        [Rule("test.broken", RuleCategory.SEO, "T", "D", Severity.LOW, "R", broken_check)]
    )
    page = engine.analyze_html("<p>x</p>", source="t")
    assert page.results[0].status is RuleStatus.UNVERIFIABLE


def test_counts_by_status_severity_and_category(broken: PageAudit) -> None:
    counts = broken.status_counts()
    assert sum(counts.values()) == len(broken.results)
    assert counts[RuleStatus.ERROR] == len(broken.errors) > 0
    assert sum(broken.severity_counts().values()) == len(broken.problems)
    table = broken.category_counts()
    assert sum(sum(row.values()) for row in table.values()) == len(broken.results)
