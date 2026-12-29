"""Etap 23: dane brzegowe przez cały potok – audyt → scoring → snapshot → historia → raport.

Pojedyncze reguły dla tych danych mają już własne testy (``test_html_audit``, ``test_fetching``,
``test_crawler``, ``test_seo_rules``). Tutaj sprawdzamy, że skrajne wejście przechodzi przez
wszystkie warstwy naraz: nie przerywa audytu, daje skończony czas, snapshot zapisuje się i
odczytuje bez zmian, a raport HTML pozostaje poprawny i escapowany.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.assessment.service import with_page_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.net.models import FetchError
from audyt_stron.core.reporting import build_report, render_html
from audyt_stron.core.runner import run_audit

ALL = tuple(AuditCategory)
NO_LAB = AuditOptions(delay_s=0.0, perf_mobile=False, perf_desktop=False, run_axe=False)
LONG_TITLE = "Tytuł " + "bardzo długi tekst " * 600
EMOJI = "Zażółć gęślą jaźń 🙂🚀 – ŁÓDŹ ⟨עברית⟩"

HTML_CASES: dict[str, str] = {
    "pusty": "",
    "same_spacje": " \n\t ",
    "bez_title": "<!DOCTYPE html><html lang='pl'><body><h1>Treść</h1></body></html>",
    "bez_body": "<!DOCTYPE html><html><head><title>Bez body</title></head></html>",
    "tylko_js": "<!DOCTYPE html><html><head><title>App</title></head><body><div id='root'>"
    "</div><script src='/app.js'></script><script>window.x=1</script></body></html>",
    "zepsuty": "<html><head><title>X</head><body><div><p>Niezamknięte <b>tagi<table><tr><td>",
    "unicode_emoji": f"<!DOCTYPE html><html lang='pl'><head><title>{EMOJI}</title></head>"
    f"<body><h1>{EMOJI}</h1><p>{EMOJI * 50}</p></body></html>",
    "bardzo_dlugi_title": f"<html lang='pl'><head><title>{LONG_TITLE}</title></head>"
    f"<body><h1>{LONG_TITLE}</h1><p>{'słowo ' * 20000}</p></body></html>",
    "wiele_linkow": "<html lang='pl'><head><title>Linki</title></head><body>"
    + "".join(f"<a href='/strona-{index}' rel='nofollow'>Link {index}</a>" for index in range(8000))
    + "</body></html>",
    "duplikaty_id": "<html lang='pl'><head><title>Id</title></head><body>"
    + "<div id='x'>a</div>" * 3000
    + "</body></html>",
    "znaki_sterujace": "<html><head><title>A\x00B\x1fC</title></head><body>\x07tekst</body></html>",
    "wstrzykniecie": "<html><head><title>&lt;/title&gt;<script>alert(1)</script></title>"
    "</head><body><h1><img src=x onerror=alert(1)></h1>"
    "<a href='javascript:alert(1)'>klik</a></body></html>",
    "canonical_obca_domena": "<html lang='pl'><head><title>Kanon</title>"
    "<link rel='canonical' href='https://inna-domena.example/strona'></head>"
    "<body><h1>Kanon</h1><a href='https://inna-domena.example/'>poza domeną</a></body></html>",
}


def full_pipeline(html: str, tmp_path: Path, source: str = "brzeg.html") -> tuple[float, str]:
    started = time.perf_counter()
    audit = with_page_assessment(AuditEngine().analyze_html(html, source=source))
    request = AuditRequest(AuditKind.HTML, html, ALL, source_name=source)
    snapshot = create_snapshot(request, audit)
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot)
    assert repository.get(snapshot.audit_id) == snapshot
    report = render_html(build_report(snapshot))
    return time.perf_counter() - started, report


@pytest.mark.parametrize("name", sorted(HTML_CASES))
def test_extreme_html_goes_through_whole_pipeline(name: str, tmp_path: Path) -> None:
    elapsed, report = full_pipeline(HTML_CASES[name], tmp_path)
    assert elapsed < 20, f"{name}: {elapsed:.1f} s"
    assert report.startswith("<!DOCTYPE html>") and report.rstrip().endswith("</html>")
    # Treść audytowanej strony nigdy nie staje się wykonywalnym kodem raportu.
    lowered = report.lower()
    assert "<script" not in lowered and "onerror=alert" not in lowered
    assert 'href="javascript:' not in lowered


def test_unicode_and_emoji_survive_history_and_report(tmp_path: Path) -> None:
    _elapsed, report = full_pipeline(HTML_CASES["unicode_emoji"], tmp_path, source=f"{EMOJI}.html")
    assert EMOJI in report  # nazwa źródła z polskimi znakami, emoji i RTL bez zniekształceń


def test_very_long_title_is_clipped_in_report(tmp_path: Path) -> None:
    _elapsed, report = full_pipeline(HTML_CASES["bardzo_dlugi_title"], tmp_path)
    assert LONG_TITLE not in report  # pełny tekst nie rozpycha raportu


# --- adresy i odpowiedzi serwera ---------------------------------------------------------------


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalSite]:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    routes = {
        "/": html_page("Start", links=("/a", "/a#sekcja", "/a?utm_source=x", "/a/", "/b?id=1")),
        "/a": html_page("A", links=("/", "https://inna-domena.example/")),
        "/b": html_page("B z parametrem"),
        "/403": Response("<html><body>Zabronione</body></html>", 403),
        "/500": Response("<html><body>Błąd</body></html>", 500),
        "/r1": Response("", 301, headers={"Location": "/r2"}),
        "/r2": Response("", 302, headers={"Location": "/r3"}),
        "/r3": Response("", 301, headers={"Location": "/a"}),
    }
    with LocalSite(routes) as local:
        yield local


def page_audit(url: str) -> PageAudit:
    result = run_audit(AuditRequest(AuditKind.URL, url, ALL, options=NO_LAB))
    assert isinstance(result, PageAudit)
    return result


@pytest.mark.parametrize("path", ["/403", "/500"])
def test_error_status_of_start_page_is_a_clear_failure(site: LocalSite, path: str) -> None:
    with pytest.raises(FetchError) as caught:
        run_audit(AuditRequest(AuditKind.URL, site.url(path), ALL, options=NO_LAB))
    assert f"HTTP {path[1:]}" in caught.value.message and "Traceback" not in caught.value.message


def test_redirect_chain_is_followed_and_recorded(site: LocalSite) -> None:
    audit = page_audit(site.url("/r1"))
    assert audit.fetch is not None and audit.fetch.final_url == site.url("/a")
    assert len(audit.fetch.redirects) == 3


def test_url_with_query_and_fragment(site: LocalSite) -> None:
    audit = page_audit(site.url("/b?id=1#akapit"))
    assert audit.fetch is not None and audit.fetch.status == 200
    assert site.requests[-1] == "/b?id=1"  # fragment nie jest wysyłany do serwera


def test_very_long_url_is_handled_without_crash(site: LocalSite) -> None:
    long_url = site.url("/b?" + "&".join(f"p{index}=wartosc{index}" for index in range(300)))
    assert len(long_url) > 4000
    audit = page_audit(long_url)
    assert audit.fetch is not None and audit.fetch.status == 200
    report = render_html(
        build_report(create_snapshot(AuditRequest(AuditKind.URL, long_url, ALL), audit))
    )
    assert long_url not in report or len(report) < 5_000_000


@pytest.mark.parametrize("include_params", [False, True])
def test_site_crawl_merges_variants_and_stays_in_domain(
    site: LocalSite, include_params: bool
) -> None:
    options = AuditOptions(
        delay_s=0.0,
        perf_mobile=False,
        perf_desktop=False,
        run_axe=False,
        include_params=include_params,
    )
    result = run_audit(AuditRequest(AuditKind.SITE, site.url("/"), ALL, options=options))
    assert isinstance(result, SiteAudit)
    analysed = {record.url for record in result.analysed}
    assert site.url("/a") in analysed
    # Adres z parametrem tylko przy włączonej opcji; parametry śledzące – nigdy.
    assert (site.url("/b?id=1") in analysed) is include_params
    assert not any("#" in url or "utm_source" in url or url.endswith("/a/") for url in analysed)
    assert not any("inna-domena" in url for url in analysed)
    assert site.requests.count("/a") == 1  # bez duplikatów żądań
