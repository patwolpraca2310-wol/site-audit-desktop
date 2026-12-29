"""BrowserFetcher na prawdziwym Chromium (Playwright): renderowanie JavaScript, fallback
z HTTPFetcher, anulowanie, limit czasu, błędy i zamykanie procesów przeglądarki.

Testy są pomijane, gdy Playwright albo Chromium nie są zainstalowane
(``pip install playwright`` i ``python -m playwright install chromium``).
"""

from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from tests.web import LocalSite, Response, html_page, redirect

from audyt_stron.core.audit.models import RuleStatus
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
    RenderMode,
)
from audyt_stron.core.net import browser_fetcher
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.net.http_fetcher import HTTPFetcher
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
)
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.ui.main_window import MainWindow


def _chromium_installed() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    default = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or default)
    return any(root.glob("chromium*"))


pytestmark = pytest.mark.skipif(
    not _chromium_installed(), reason="Playwright lub Chromium nie jest zainstalowany"
)

LOCAL = NetworkPolicy(allow_private_networks=True)
# Treść powstaje dopiero w JavaScript (tekst składany z części – nie ma go w źródle HTML).
SPA = """<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Aplikacja</title>
</head><body><div id="app"></div><script>
setTimeout(function () {
  var app = document.getElementById('app');
  var h1 = document.createElement('h1');
  h1.textContent = ['Treść', 'z', 'JavaScript'].join(' ');
  app.appendChild(h1);
  var p = document.createElement('p');
  p.textContent = 'Akapit wyrenderowany w przeglądarce. '.repeat(40);
  app.appendChild(p);
}, 200);
</script></body></html>"""
RENDERED_H1 = "Treść z JavaScript"


def delayed(body: str, delay: float) -> Callable[[BaseHTTPRequestHandler], None]:
    data = body.encode()

    def handler(request: BaseHTTPRequestHandler) -> None:
        time.sleep(delay)
        try:
            request.send_response(200)
            request.send_header("Content-Type", "text/html; charset=utf-8")
            request.send_header("Content-Length", str(len(data)))
            request.end_headers()
            request.wfile.write(data)
        except OSError:  # przeglądarka zamknięta w trakcie – zamierzone w testach
            pass

    return handler


def fast_then_slow(body: str, delay: float) -> Callable[[BaseHTTPRequestHandler], None]:
    """Pierwsze żądanie (HTTPFetcher) szybkie, kolejne (przeglądarka) powolne."""
    calls: list[int] = []
    fast, slow = delayed(body, 0), delayed(body, delay)

    def handler(request: BaseHTTPRequestHandler) -> None:
        calls.append(1)
        (fast if len(calls) == 1 else slow)(request)

    return handler


POLLING = SPA.replace(
    "</body>",
    "<script>function poll(){fetch('/dlugie-zadanie').finally(poll);} poll();</script></body>",
)


def browser_processes() -> list[str]:
    """Procesy Chromium z Playwright oraz sterownik Playwright (node.exe)."""
    command = (
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*ms-playwright*'"
        " -or ($_.Name -eq 'node.exe' -and $_.CommandLine -like '*playwright*') } | "
        "ForEach-Object { $_.ProcessId.ToString() + ':' + $_.Name }"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True
    )
    return result.stdout.split()


def wait_for_no_browser(timeout: float = 5.0) -> list[str]:
    deadline = time.monotonic() + timeout
    while (left := browser_processes()) and time.monotonic() < deadline:
        time.sleep(0.2)
    return left


def h1_texts(body: bytes) -> list[str]:
    return [element.text() for element in parse_html(body.decode()).find_all("h1")]


@pytest.fixture(scope="module")
def site() -> Iterator[LocalSite]:
    routes = {
        "/spa": Response(SPA),
        "/zwykla": html_page("Zwykła strona"),
        "/z-obrazami": Response(
            SPA.replace("</body>", '<img src="/brak.png" alt=""><img src="/ok.png" alt=""></body>')
        ),
        "/ok.png": Response(
            b"\x89PNG\r\n\x1a\n" + b"0" * 2048, headers={"Content-Type": "image/png"}
        ),
        "/wolna": delayed(SPA, 20),
        "/do-pliku": redirect("file:///C:/Windows/win.ini"),
        "/polling": Response(POLLING),
        "/dlugie-zadanie": delayed("{}", 30),
    }
    with LocalSite(routes) as local:
        yield local


@pytest.fixture(autouse=True)
def no_leftover_browser() -> Iterator[None]:
    assert wait_for_no_browser() == [], "przed testem działa już Chromium z Playwright"
    yield
    assert wait_for_no_browser() == [], "Chromium pozostał w tle po teście"


def fetcher(timeout: float = 15) -> BrowserFetcher:
    return BrowserFetcher(FetchOptions(timeout_s=timeout, policy=LOCAL))


# --- renderowanie ---------------------------------------------------------------------------


def test_browser_records_subresources(site: LocalSite) -> None:
    rendered = fetcher().fetch(site.url("/z-obrazami"))
    by_url = {resource.url: resource for resource in rendered.subresources}
    missing = by_url[site.url("/brak.png")]
    assert missing.status == 404 and missing.resource_type == "image"
    present = by_url[site.url("/ok.png")]
    assert present.status == 200 and present.size_bytes == 2056


def test_http_does_not_see_js_content_but_browser_does(site: LocalSite) -> None:
    http = HTTPFetcher(FetchOptions(policy=LOCAL)).fetch(site.url("/spa"))
    assert h1_texts(http.body) == []
    rendered = fetcher().fetch(site.url("/spa"))
    assert h1_texts(rendered.body) == [RENDERED_H1]
    assert rendered.method is FetchMethod.BROWSER and rendered.status == 200
    assert rendered.final_url == site.url("/spa") and rendered.elapsed_ms > 0


def test_page_with_endless_network_activity_is_rendered(
    site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Strona stale odpytuje serwer – „cisza sieciowa” nigdy nie nastąpi.
    monkeypatch.setattr(browser_fetcher, "NETWORK_IDLE_BUDGET_S", 1.0)
    started = time.monotonic()
    rendered = fetcher(timeout=15).fetch(site.url("/polling"))
    assert h1_texts(rendered.body) == [RENDERED_H1]
    assert time.monotonic() - started < 10


# --- fallback HTTPFetcher → BrowserFetcher ------------------------------------------------


class CountingBrowser(BrowserFetcher):
    def __init__(self) -> None:
        super().__init__(FetchOptions(policy=LOCAL))
        self.calls: list[str] = []

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        self.calls.append(url)
        return super().fetch(url, cancel)


def test_automatic_fallback_to_browser(site: LocalSite) -> None:
    browser = CountingBrowser()
    service = AuditService(
        http=HTTPFetcher(FetchOptions(policy=LOCAL)), browser=browser, render_mode=RenderMode.AUTO
    )
    audit = service.audit_url(site.url("/spa"))
    assert browser.calls == [site.url("/spa")]
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.BROWSER.value
    h1 = next(result for result in audit.results if result.rule_id == "seo.h1")
    assert h1.status is RuleStatus.PASS  # silnik ocenił wyrenderowany DOM
    assert any("wyrenderowana w przeglądarce" in note for note in audit.notes)

    regular = service.audit_url(site.url("/zwykla"))
    assert browser.calls == [site.url("/spa")]  # zwykła strona – bez przeglądarki
    assert regular.fetch is not None and regular.fetch.method == FetchMethod.HTTP.value


def test_without_browser_option_the_page_is_only_flagged(site: LocalSite) -> None:
    browser = CountingBrowser()
    service = AuditService(http=HTTPFetcher(FetchOptions(policy=LOCAL)), browser=browser)
    audit = service.audit_url(site.url("/spa"))
    assert browser.calls == []
    assert any("prawdopodobnie wymaga JavaScript" in note for note in audit.notes)


# --- anulowanie, limit czasu, błędy ---------------------------------------------------------


def test_cancel_while_page_is_loading(site: LocalSite) -> None:
    token = CancelToken()
    seen_running: list[list[str]] = []

    def cancel_later() -> None:
        time.sleep(1.0)
        seen_running.append(browser_processes())
        token.cancel()

    threading.Thread(target=cancel_later, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(AuditCancelled):
        fetcher(timeout=30).fetch(site.url("/wolna"), token)
    assert time.monotonic() - started < 6  # serwer odpowiedziałby dopiero po 20 s
    assert seen_running and seen_running[0], "Chromium powinien działać w chwili anulowania"


def test_cancelled_before_start_does_not_launch_browser(site: LocalSite) -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(AuditCancelled):
        fetcher().fetch(site.url("/spa"), token)


def test_timeout(site: LocalSite) -> None:
    started = time.monotonic()
    with pytest.raises(FetchError) as caught:
        fetcher(timeout=3).fetch(site.url("/wolna"))
    assert caught.value.kind is FetchErrorKind.TIMEOUT and "3 s" in caught.value.message
    assert time.monotonic() - started < 8


def test_connection_refused() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(FetchError) as caught:
        fetcher().fetch(f"http://127.0.0.1:{port}/")
    assert caught.value.kind is FetchErrorKind.CONNECTION_REFUSED


def test_redirect_to_file_is_not_followed(site: LocalSite) -> None:
    with pytest.raises(FetchError) as caught:
        fetcher().fetch(site.url("/do-pliku"))
    assert "[fonts]" not in caught.value.message.lower()
    assert caught.value.kind in (FetchErrorKind.BLOCKED, FetchErrorKind.BROWSER)


def test_private_address_is_blocked_before_launch() -> None:
    with pytest.raises(FetchError) as caught:
        BrowserFetcher().fetch("http://127.0.0.1:8080/")
    assert caught.value.kind is FetchErrorKind.BLOCKED


def test_missing_chromium_is_reported_clearly(
    site: LocalSite, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    temp = Path(tempfile.gettempdir())

    def playwright_dirs() -> set[str]:
        return {item.name for item in temp.glob("playwright*")}

    before = playwright_dirs()
    with pytest.raises(FetchError) as caught:
        fetcher().fetch(site.url("/spa"))
    assert caught.value.kind is FetchErrorKind.BROWSER_UNAVAILABLE
    assert "playwright install chromium" in caught.value.message
    # Etap 23: brak przeglądarki nie zostawia profilu ani katalogu artefaktów Playwright.
    assert playwright_dirs() - before == set()


def test_missing_playwright_package_is_reported_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_fetcher.importlib.util, "find_spec", lambda name: None)
    assert not BrowserFetcher.is_available()
    with pytest.raises(FetchError) as caught:
        BrowserFetcher().fetch("https://example.com/")
    assert caught.value.kind is FetchErrorKind.BROWSER_UNAVAILABLE


# --- aplikacja ------------------------------------------------------------------------------


def test_closing_app_during_rendering_leaves_no_browser(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    with LocalSite({"/spa": fast_then_slow(SPA, 20)}) as local:
        window = MainWindow()
        request = AuditRequest(
            AuditKind.URL,
            local.url("/spa"),
            tuple(AuditCategory),
            options=AuditOptions(render_mode=RenderMode.AUTO, timeout_s=30),
        )
        window.start_audit(request)
        deadline = time.monotonic() + 15
        while not any("ms-playwright" in p or "chrome" in p for p in browser_processes()):
            assert time.monotonic() < deadline, "Chromium nie wystartował"
            qapp.processEvents()
            time.sleep(0.1)
        started = time.monotonic()
        window.close()
        assert time.monotonic() - started < 6
        assert window.runner.running_threads() == 0
        window.deleteLater()
        qapp.processEvents()
    # brak procesów sprawdza fikstura no_leftover_browser
