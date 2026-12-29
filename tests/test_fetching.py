"""Etap 4: walidacja i normalizacja URL, ochrona SSRF, HTTPFetcher, usługa audytu URL."""

from __future__ import annotations

import errno
import gzip
import socket
import ssl
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from typing import Any

import pytest
from tests.web import LocalSite, Response, html_page, redirect

from audyt_stron.core.audit.models import IssueSource
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import RenderMode
from audyt_stron.core.net.http_fetcher import HTTPFetcher
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
)
from audyt_stron.core.net.rendering import assess_rendering
from audyt_stron.core.net.security import BlockedUrlError, NetworkPolicy, check_url_allowed
from audyt_stron.core.net.urls import (
    is_static_resource,
    normalize_url,
    resolve_link,
    url_key,
)
from audyt_stron.core.validation import normalize_url as validate_url

LOCAL = NetworkPolicy(allow_private_networks=True)


def slow(handler: BaseHTTPRequestHandler) -> None:
    time.sleep(2)
    handler.send_response(200)
    handler.end_headers()


def endless(handler: BaseHTTPRequestHandler) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html")
    handler.end_headers()
    for _ in range(200):
        handler.wfile.write(b"x" * 1024)


ROUTES = {
    "/": html_page("Strona główna", links=("/a",)),
    "/start": redirect("/krok"),
    "/krok": redirect("/koniec", 301),
    "/koniec": html_page("Koniec przekierowań"),
    "/petla-a": redirect("/petla-b"),
    "/petla-b": redirect("/petla-a"),
    **{f"/r{i}": redirect(f"/r{i + 1}") for i in range(20)},
    "/403": Response("<html>zakaz</html>", 403),
    "/429": Response("<html>limit</html>", 429),
    "/500": Response("<html>błąd</html>", 500),
    "/502": Response("<html>brama</html>", 502),
    "/503": Response("<html>przerwa</html>", 503),
    "/504": Response("<html>czas</html>", 504),
    "/plik.pdf": Response(b"%PDF-1.4", headers={"Content-Type": "application/pdf"}),
    "/obraz": Response(b"\x89PNG", headers={"Content-Type": "image/png"}),
    "/pusta": Response(b""),
    "/bez-typu": Response(b"zwykly tekst bez znacznikow", headers={}),
    "/wolna": slow,
    "/duza": Response(b"x" * 5000),
    "/bez-dlugosci": endless,
    "/gzip": Response(
        gzip.compress(b"<html><body><h1>Skompresowana</h1></body></html>"),
        headers={"Content-Type": "text/html", "Content-Encoding": "gzip"},
    ),
    "/do-pliku": redirect("file:///C:/Windows/win.ini"),
    "/spa": Response(
        '<html><head><script src="/_next/static/chunks/main.js"></script></head>'
        '<body><div id="__next"></div><noscript>Włącz JavaScript</noscript></body></html>'
    ),
    "/cp1250": Response(
        "<html><body><p>Zażółć gęślą jaźń</p></body></html>".encode("cp1250"),
        headers={"Content-Type": "text/html; charset=windows-1250"},
    ),
}


@pytest.fixture(scope="module")
def site() -> Iterator[LocalSite]:
    with LocalSite(ROUTES) as local:
        yield local


def fetcher(**options: Any) -> HTTPFetcher:
    return HTTPFetcher(replace(FetchOptions(policy=LOCAL), **options))


def fetch_error(url: str, **options: Any) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher(**options).fetch(url)
    return caught.value


# --- walidacja i normalizacja -----------------------------------------------------------------


def test_url_without_scheme_gets_https() -> None:
    assert validate_url("example.com/oferta") == "https://example.com/oferta"
    assert validate_url("javascript:alert(1)") is None
    assert validate_url("nie jest adresem") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://Example.COM:443/A/../B?x=1#frag", "https://example.com/B?x=1"),
        ("http://example.com:80", "http://example.com/"),
        ("https://example.com/p?a=1&a=1&utm_source=x&b=2", "https://example.com/p?a=1&b=2"),
        ("https://example.com:8443/x", "https://example.com:8443/x"),
    ],
)
def test_normalize_url(raw: str, expected: str) -> None:
    assert normalize_url(raw) == expected


def test_url_key_merges_equivalent_addresses() -> None:
    same = {
        url_key("https://www.example.com/oferta/"),
        url_key("http://example.com/oferta"),
        url_key("https://EXAMPLE.com/oferta#sekcja"),
    }
    assert len(same) == 1
    assert url_key("https://example.com/p?b=2&a=1") == url_key("https://example.com/p?a=1&b=2")
    assert url_key("https://example.com/p?a=1") != url_key("https://example.com/p?a=2")


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("/kontakt", "https://example.com/kontakt"),
        ("podstrona", "https://example.com/dir/podstrona"),
        ("../wyzej", "https://example.com/wyzej"),
        ("https://inna.example.org/x", "https://inna.example.org/x"),
        ("//cdn.example.com/a", "https://cdn.example.com/a"),
        ("#kotwica", None),
        ("mailto:a@b.example", None),
        ("tel:+48600", None),
        ("javascript:void(0)", None),
        ("data:text/html,x", None),
        ("", None),
    ],
)
def test_resolve_link(href: str, expected: str | None) -> None:
    assert resolve_link("https://example.com/dir/strona", href) == expected


def test_static_resources_are_recognised() -> None:
    for extension in ("jpg", "PDF", "zip", "docx", "mp4", "css", "js", "woff2", "ico", "7z"):
        assert is_static_resource(f"https://example.com/plik.{extension}")
    assert not is_static_resource("https://example.com/oferta")
    assert not is_static_resource("https://example.com/strona.html")


# --- SSRF -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://127.0.0.1:8080/",
        "http://10.0.0.5/",
        "http://192.168.1.1/admin",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0.0.0.0/",
        "http://drukarka.local/",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/",
        "data:text/html,x",
        "javascript:alert(1)",
    ],
)
def test_ssrf_blocks_internal_targets(url: str) -> None:
    with pytest.raises(BlockedUrlError):
        check_url_allowed(url, NetworkPolicy())
    error = pytest.raises(FetchError, HTTPFetcher().fetch, url).value
    assert error.kind is FetchErrorKind.BLOCKED


def test_ssrf_blocks_public_name_resolving_to_private_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, *args: object, **kwargs: object) -> list[tuple]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.0.10", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    error = pytest.raises(
        FetchError, HTTPFetcher().fetch, "https://sprytna-domena.example.com/"
    ).value
    assert error.kind is FetchErrorKind.BLOCKED and "192.168.0.10" in error.message


def test_ssrf_checks_every_redirect(site: LocalSite) -> None:
    assert fetch_error(site.url("/do-pliku")).kind is FetchErrorKind.BLOCKED


def test_private_network_can_be_enabled_deliberately(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    assert NetworkPolicy.from_environment().allow_private_networks
    monkeypatch.delenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK")
    assert not NetworkPolicy.from_environment().allow_private_networks


# --- HTTPFetcher ------------------------------------------------------------------------------


def test_fetch_ok_with_metadata(site: LocalSite) -> None:
    result = fetcher().fetch(site.url("/"))
    assert result.status == 200 and result.content_type == "text/html"
    assert result.charset == "utf-8" and b"Strona g" in result.body
    assert result.method is FetchMethod.HTTP and result.elapsed_ms >= 0


def test_redirects_are_followed_and_recorded(site: LocalSite) -> None:
    result = fetcher().fetch(site.url("/start"))
    assert result.final_url == site.url("/koniec")
    assert [(r.status, r.target) for r in result.redirects] == [
        (302, site.url("/krok")),
        (301, site.url("/koniec")),
    ]


def test_redirect_loop_and_too_many_redirects(site: LocalSite) -> None:
    assert fetch_error(site.url("/petla-a")).kind is FetchErrorKind.REDIRECT_LOOP
    assert fetch_error(site.url("/r0"), max_redirects=5).kind is FetchErrorKind.TOO_MANY_REDIRECTS


@pytest.mark.parametrize("status", [403, 404, 429, 500, 502, 503, 504])
def test_http_error_statuses_are_returned(site: LocalSite, status: int) -> None:
    path = "/nie-ma" if status == 404 else f"/{status}"
    assert fetcher().fetch(site.url(path)).status == status


def test_timeout(site: LocalSite) -> None:
    error = fetch_error(site.url("/wolna"), timeout_s=0.5)
    assert error.kind is FetchErrorKind.TIMEOUT and "0.5 s" in error.message


def test_response_size_limits(site: LocalSite) -> None:
    assert fetch_error(site.url("/duza"), max_bytes=1000).kind is FetchErrorKind.TOO_LARGE
    assert fetch_error(site.url("/bez-dlugosci"), max_bytes=10_000).kind is FetchErrorKind.TOO_LARGE


def test_gzip_body_is_decompressed(site: LocalSite) -> None:
    assert b"Skompresowana" in fetcher().fetch(site.url("/gzip")).body


def test_ssl_error_on_plain_http_port(site: LocalSite) -> None:
    error = fetch_error(site.base.replace("http://", "https://") + "/")
    assert error.kind in (FetchErrorKind.SSL, FetchErrorKind.CONNECTION)


def test_dns_failure() -> None:
    error = fetch_error("http://ta-domena-nie-istnieje.invalid/")
    assert error.kind is FetchErrorKind.DNS and "ta-domena-nie-istnieje.invalid" in error.message


def test_connection_refused() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert (
        fetch_error(f"http://127.0.0.1:{port}/", timeout_s=5).kind
        is FetchErrorKind.CONNECTION_REFUSED
    )


@pytest.mark.parametrize(
    ("raised", "kind"),
    [
        (ssl.SSLCertVerificationError("certificate verify failed"), FetchErrorKind.CERTIFICATE),
        (ssl.SSLError("handshake failure"), FetchErrorKind.SSL),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), FetchErrorKind.NO_NETWORK),
        (TimeoutError("timed out"), FetchErrorKind.TIMEOUT),
    ],
)
def test_network_errors_get_friendly_messages(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, kind: FetchErrorKind
) -> None:
    def failing_connect(*args: object, **kwargs: object) -> object:
        raise raised

    fake = fetcher()
    monkeypatch.setattr(fake, "_connect", failing_connect)
    monkeypatch.setattr(
        "audyt_stron.core.net.http_fetcher.resolve_allowed",
        lambda host, port, policy: ["93.184.216.34"],
    )
    error = pytest.raises(FetchError, fake.fetch, "https://example.com/").value
    assert error.kind is kind
    assert "Traceback" not in error.message and error.message


def test_cancel_before_request(site: LocalSite) -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(AuditCancelled):
        fetcher().fetch(site.url("/"), token)


# --- usługa audytu URL ------------------------------------------------------------------------


def service(**options: Any) -> AuditService:
    return AuditService(http=fetcher(**options))


def test_audit_url_uses_the_same_engine_as_html(site: LocalSite) -> None:
    audit = service().audit_url(site.url("/start"))
    assert audit.fetch is not None and audit.fetch.final_url == site.url("/koniec")
    assert len(audit.fetch.redirects) == 2 and audit.fetch.method == "HTTP"
    rules_url = {r.rule_id: r for r in audit.results}
    html = site.url("/koniec")
    rules_html = {
        r.rule_id
        for r in AuditService()
        .engine.analyze_html(fetcher().fetch(html).body.decode(), source="x", base_url=html)
        .results
    }
    # Te same reguły HTML; tryb URL dodaje tylko reguły oparte na odpowiedzi HTTP i adresie.
    assert rules_html <= set(rules_url)
    extra = set(rules_url) - rules_html
    assert extra and all(
        rules_url[rule_id].source in (IssueSource.HTTP, IssueSource.CRAWLER) for rule_id in extra
    )


@pytest.mark.parametrize(
    ("path", "kind", "fragment"),
    [
        ("/403", FetchErrorKind.HTTP_STATUS, "HTTP 403"),
        ("/nie-ma", FetchErrorKind.HTTP_STATUS, "HTTP 404"),
        ("/429", FetchErrorKind.HTTP_STATUS, "HTTP 429"),
        ("/503", FetchErrorKind.HTTP_STATUS, "HTTP 503"),
        ("/plik.pdf", FetchErrorKind.CONTENT_TYPE, "PDF"),
        ("/obraz", FetchErrorKind.CONTENT_TYPE, "obraz"),
        ("/pusta", FetchErrorKind.EMPTY, "pust"),
        ("/bez-typu", FetchErrorKind.CONTENT_TYPE, "nie wygląda na HTML"),
    ],
)
def test_audit_url_reports_clear_errors(
    site: LocalSite, path: str, kind: FetchErrorKind, fragment: str
) -> None:
    error = pytest.raises(FetchError, service().audit_url, site.url(path)).value
    assert error.kind is kind and fragment in error.message


def test_declared_charset_is_used(site: LocalSite) -> None:
    audit = service().audit_url(site.url("/cp1250"))
    assert audit.fetch is not None and audit.fetch.encoding == "cp1250"


class FakeBrowser:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        self.calls.append(url)
        if self.fail:
            raise FetchError(FetchErrorKind.BROWSER, "Przeglądarka uległa awarii.")
        html = (
            "<html lang=pl><body><main><h1>Wyrenderowana</h1><p>"
            + "Treść " * 100
            + "</p></main></body></html>"
        )
        return FetchResult(
            url,
            url,
            200,
            "OK",
            {"content-type": "text/html; charset=utf-8"},
            html.encode(),
            5,
            FetchMethod.BROWSER,
        )


def test_js_heuristic_detects_spa_and_not_regular_pages() -> None:
    spa = parse_html(
        '<body><div id="root"></div><script src="/static/js/main.123.js"></script></body>'
    )
    assert assess_rendering(spa).needs_rendering
    regular = parse_html("<body><main><h1>Artykuł</h1><p>" + "Treść " * 200 + "</p></main></body>")
    assessment = assess_rendering(regular)
    assert not assessment.needs_rendering and assessment.confidence == "brak sygnałów"


def test_browser_fallback_is_used_only_when_needed(site: LocalSite) -> None:
    browser = FakeBrowser()
    audit = AuditService(http=fetcher(), browser=browser, render_mode=RenderMode.AUTO).audit_url(
        site.url("/spa")
    )
    assert browser.calls == [site.url("/spa")]
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.BROWSER.value
    assert any("wyrenderowana" in note.lower() for note in audit.notes)
    service = AuditService(http=fetcher(), browser=browser, render_mode=RenderMode.AUTO)
    service.audit_url(site.url("/"))
    assert len(browser.calls) == 1  # zwykła strona nie uruchamia przeglądarki


def test_browser_error_falls_back_to_http_result(site: LocalSite) -> None:
    audit = AuditService(
        http=fetcher(), browser=FakeBrowser(fail=True), render_mode=RenderMode.AUTO
    ).audit_url(site.url("/spa"))
    assert audit.fetch is not None and audit.fetch.method == "HTTP"
    assert any("nie powiodło się" in note for note in audit.notes)


def test_js_page_without_browser_is_flagged(site: LocalSite) -> None:
    audit = service().audit_url(site.url("/spa"))
    assert any("prawdopodobnie wymaga JavaScript" in note for note in audit.notes)


def test_cancel_while_reading_body_is_not_a_network_error(
    site: LocalSite, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = CancelToken()
    fake = fetcher()
    original = fake._read_body

    def read_then_cancel(*args: Any, **kwargs: Any) -> bytes:
        token.cancel()
        return original(*args, **kwargs)

    monkeypatch.setattr(fake, "_read_body", read_then_cancel)
    with pytest.raises(AuditCancelled):
        fake.fetch(site.url("/bez-dlugosci"), token)
    assert not any(record.exc_info for record in caplog.records)


def test_js_heuristic_ignores_plain_app_js() -> None:
    page = parse_html(
        "<body><main><h1>Kawiarnia</h1><p>" + "Treść " * 40 + "</p></main>"
        '<script src="/app.js"></script></body>'
    )
    assert "SPA" not in " ".join(assess_rendering(page).signals)
    hashed = parse_html('<body><script src="/static/js/main.3f9a2c1b.js"></script></body>')
    assert "SPA" in " ".join(assess_rendering(hashed).signals)


RICH_TEXT = "Treść artykułu wyrenderowana po stronie serwera. " * 30


@pytest.mark.parametrize(
    ("html", "needs"),
    [
        (
            '<noscript>You need to enable JavaScript to run this app.</noscript><div id="root">'
            '</div><script src="/static/js/main.8a2b3c4d.js"></script>',
            True,
        ),
        ('<div id="app">Ładowanie…</div><script src="/js/app.1f2e3d4c.js"></script>', True),
        ('<app-root></app-root><script src="main.3c4d5e6f.js"></script>', True),
        ('<div id="main"></div><script src="/bundle.js"></script>', True),
        (
            f'<div id="__next"><main><p>{RICH_TEXT}</p></main></div>'
            '<script src="/_next/static/chunks/main-abc.js"></script>',
            False,
        ),
        (
            "<noscript>This app works best with JavaScript enabled.</noscript>"
            f'<div id="___gatsby"><main><p>{RICH_TEXT}</p></main></div>'
            '<script src="/app-5d6e7f8a9b.js"></script>',
            False,
        ),
        (f'<div id="app"><p>{RICH_TEXT}</p></div><script src="/app.js"></script>', False),
        ("<main><h1>Wkrótce</h1><p>Strona w budowie.</p></main>", False),
    ],
)
def test_js_heuristic_on_typical_pages(html: str, needs: bool) -> None:
    assessment = assess_rendering(parse_html(f"<html><body>{html}</body></html>"))
    assert assessment.needs_rendering is needs, assessment.signals


def test_js_heuristic_marks_ssr_page_as_uncertain_not_required() -> None:
    page = parse_html(
        "<body><noscript>Enable JavaScript</noscript>"
        f'<main><p>{RICH_TEXT}</p></main><script src="/app-5d6e7f8a9b.js"></script></body>'
    )
    assessment = assess_rendering(page)
    assert assessment.uncertain and any("treść jest już w HTML" in s for s in assessment.signals)
    angular = assess_rendering(parse_html("<body><app-root></app-root></body>"))
    assert "pusty kontener aplikacji <app-root>" in angular.signals
