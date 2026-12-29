"""Wersja 2.8.0: renderowanie w prawdziwej przeglądarce Chromium (Playwright).

* izolacja kontekstu: strona nie może pobrać pliku ani zarejestrować service workera, a jej
  treść nadal się renderuje (z próbami kontrolnymi, że test wykrywa pobranie i rejestrację),
* tryby renderowania Automatycznie / Zawsze / Tylko HTTP na SPA i stronie częściowo
  renderowanej przez JavaScript,
* „Pobierz kod” po wyrenderowaniu, anulowanie renderowania i brak przeglądarki Chromium.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.test_browser import _chromium_installed, wait_for_no_browser
from tests.web import LocalSite, Response, delayed

from audyt_stron.core.audit.models import FetchSummary
from audyt_stron.core.audit.page_source import PageSource, PageSourceStore
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.models import AuditOptions, RenderMode
from audyt_stron.core.net import browser_fetcher
from audyt_stron.core.net.browser_fetcher import BrowserFetcher, context_options
from audyt_stron.core.net.models import FetchMethod, FetchOptions
from audyt_stron.core.net.security import NetworkPolicy

pytestmark = pytest.mark.skipif(
    not _chromium_installed(), reason="Playwright lub Chromium nie jest zainstalowany"
)

LOCAL = NetworkPolicy(allow_private_networks=True)
PAYLOAD = b"PLIK-TESTOWY-2.8.0-" + b"x" * 4096
JS = {"Content-Type": "text/javascript; charset=utf-8"}
SPA = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Kalkulator</title>'
    '<script src="/static/js/main.4f9a2c1b.chunk.js" defer></script></head>'
    '<body><div id="root"></div><noscript>Ta strona wymaga JavaScript.</noscript></body></html>'
)
SPA_SCRIPT = (
    "document.getElementById('root').innerHTML = '<h1>Kalkulator kosztów</h1>"
    "<p>Treść dopisana przez JavaScript: oblicz koszt remontu mieszkania.</p>';"
)
PARTIAL = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Oferta</title>'
    '<script src="/static/bundle.js" defer></script></head><body><main><h1>Oferta</h1>'
    "<p>Wykończenia wnętrz, gładzie, malowanie i płytki. Wycena w 24 godziny. Pracujemy w "
    "Krakowie i okolicy od 2010 roku, z gwarancją na wykonane prace.</p>"
    '<section id="cennik"></section></main></body></html>'
)
PARTIAL_SCRIPT = (
    "document.getElementById('cennik').innerHTML = '<h2>Cennik dopisany przez JavaScript</h2>';"
)
SERVICE_WORKER_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>SW</title></head>'
    '<body><main><h1>Service worker</h1><div id="dodatek"></div></main><script>'
    "document.getElementById('dodatek').innerHTML = '<p>Treść dodana przez JavaScript</p>';"
    "navigator.serviceWorker.register('/sw.js').then("
    "function (reg) { document.body.dataset.sw = reg ? 'registered' : 'blocked'; },"
    "function () { document.body.dataset.sw = 'rejected'; });"
    "</script></body></html>"
)
LINK_DOWNLOAD_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Pobieranie</title></head>'
    "<body><main><h1>Pobieranie przez odnośnik</h1></main><script>"
    "var a = document.createElement('a'); a.href = '/plik.zip'; a.download = 'plik.zip';"
    "document.body.appendChild(a); a.click(); document.body.dataset.clicked = '1';"
    "</script></body></html>"
)
NAVIGATION_DOWNLOAD_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Pobieranie</title></head>'
    "<body><main><h1>Pobieranie przez nawigację</h1></main><script>"
    "setTimeout(function () { window.location.href = '/plik.zip'; }, 50);"
    "</script></body></html>"
)


@pytest.fixture(scope="module")
def site() -> Iterator[LocalSite]:
    routes = {
        "/spa": Response(SPA),
        "/static/js/main.4f9a2c1b.chunk.js": Response(SPA_SCRIPT, headers=JS),
        "/czesciowa": Response(PARTIAL),
        "/static/bundle.js": Response(PARTIAL_SCRIPT, headers=JS),
        "/sw": Response(SERVICE_WORKER_PAGE),
        "/sw.js": Response("self.oninstall = function () {};", headers=JS),
        "/pobieranie-link": Response(LINK_DOWNLOAD_PAGE),
        "/pobieranie-nawigacja": Response(NAVIGATION_DOWNLOAD_PAGE),
        "/plik.zip": Response(
            PAYLOAD,
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": 'attachment; filename="plik.zip"',
            },
        ),
        "/wolna": Response(SPA.replace("main.4f9a2c1b.chunk.js", "wolny.js")),
        "/static/js/wolny.js": delayed(Response(SPA_SCRIPT, headers=JS), 20),
    }
    with LocalSite(routes, keep_alive=True) as local:
        yield local


@pytest.fixture(autouse=True)
def no_leftover_browser() -> Iterator[None]:
    assert wait_for_no_browser() == [], "przed testem działa już Chromium z Playwright"
    yield
    assert wait_for_no_browser() == [], "Chromium pozostał w tle po teście"


def saved_payloads(folder: Path) -> list[str]:
    """Pliki z treścią pobieranego pliku – albo o jego rozmiarze, gdy odczyt jest chwilowo
    zablokowany (np. skaner antywirusa sprawdza nowy plik)."""
    found = []
    for path in folder.rglob("*"):
        try:
            if not path.is_file() or path.stat().st_size != len(PAYLOAD):
                continue
        except OSError:
            continue
        try:
            saved = PAYLOAD in path.read_bytes()
        except OSError:
            saved = True
        if saved:
            found.append(path.name)
    return found


def listing(folder: Path) -> list[str]:
    return sorted(
        f"{path.relative_to(folder)} ({path.stat().st_size} B)"
        for path in folder.rglob("*")
        if path.is_file() and "chromiumdev_profile" not in str(path)
    )


def render_and_scan(
    site: LocalSite, path: str, temp: Path, *, settle_s: float = 3.0
) -> tuple[str, list[str], bool]:
    """Renderuje stronę i – jeszcze przy otwartej przeglądarce – szuka pobranego pliku w TEMP
    (tam Playwright zapisuje pobrania w katalogu ``playwright-artifacts-*``).

    Najpierw czeka, aż serwer dostanie żądanie pliku (strona naprawdę próbuje pobierania), a
    potem do ``settle_s`` s na ewentualny zapis – niezależnie od obciążenia komputera."""
    since = len(site.requests)
    found: list[str] = []
    profile: list[bool] = []

    def hook(page: Any, _final_url: str, _cancel: CancelToken | None) -> None:
        # Dowód, że przeglądarka używa tego TEMP (inaczej test sprawdzałby zły katalog).
        profile.append(any(temp.glob("playwright_chromiumdev_profile-*")))
        deadline = time.monotonic() + 15
        while "/plik.zip" not in site.requests[since:] and time.monotonic() < deadline:
            page.wait_for_timeout(100)
        settle = time.monotonic() + settle_s
        while not found and time.monotonic() < settle:
            page.wait_for_timeout(200)
            found.extend(saved_payloads(temp))

    fetcher = BrowserFetcher(FetchOptions(timeout_s=30, policy=LOCAL), render_hook=hook)
    result = fetcher.fetch(site.url(path))
    # Błąd w hooku nie przerywa renderowania – dlatego kontrola próby pobrania jest tutaj.
    assert "/plik.zip" in site.requests[since:], "strona nie próbowała pobrać pliku"
    return result.body.decode("utf-8"), found, bool(profile and profile[0])


@pytest.fixture
def isolated_temp() -> Iterator[Path]:
    """Własny, krótki TEMP przeglądarki. Przy bardzo długiej ścieżce TEMP (np. ok. 170 znaków
    w ``--basetemp``) Chromium nie tworzy w niej profilu ani katalogu pobrań. Zmienne są
    przywracane przed sprzątaniem – PowerShell w kontroli procesów odtworzyłby katalog."""
    temp = Path(tempfile.mkdtemp(prefix="as-pobieranie-"))
    previous = {name: os.environ.get(name) for name in ("TEMP", "TMP")}
    os.environ.update(TEMP=str(temp), TMP=str(temp))
    try:
        yield temp
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        wait_for_no_browser()  # Chromium zwalnia pliki profilu dopiero po zakończeniu procesów
        for _attempt in range(20):
            shutil.rmtree(temp, ignore_errors=True)
            if not temp.exists():
                break
            time.sleep(0.25)
    assert not temp.exists(), f"nie udało się usunąć {temp}"


# --- izolacja kontekstu przeglądarki ------------------------------------------------------------


def test_context_options_block_downloads_and_service_workers() -> None:
    options = context_options("Audytowanie Stron")
    assert options == {
        "user_agent": "Audytowanie Stron",
        "accept_downloads": False,
        "service_workers": "block",
    }


@pytest.mark.parametrize("path", ["/pobieranie-link", "/pobieranie-nawigacja"])
def test_page_cannot_download_file_and_still_renders(
    site: LocalSite, isolated_temp: Path, path: str
) -> None:
    body, found, uses_temp = render_and_scan(site, path, isolated_temp)
    assert uses_temp, "przeglądarka nie używa izolowanego TEMP – test byłby bez znaczenia"
    assert found == []
    assert "<h1>Pobieranie" in body  # nawigacja do pliku nie psuje wczytanej strony
    assert saved_payloads(isolated_temp) == []


def test_download_detection_works_when_downloads_are_allowed(
    site: LocalSite, isolated_temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Próba kontrolna: bez blokady ten sam test wykrywa zapisany plik."""
    monkeypatch.setattr(
        browser_fetcher,
        "context_options",
        lambda user_agent: {"user_agent": user_agent, "accept_downloads": True},
    )
    _body, found, uses_temp = render_and_scan(site, "/pobieranie-link", isolated_temp, settle_s=10)
    assert uses_temp
    assert found, f"bez blokady plik powinien trafić do TEMP: {listing(isolated_temp)}"


def test_service_worker_is_blocked_and_page_still_renders(site: LocalSite) -> None:
    since = len(site.requests)
    result = BrowserFetcher(FetchOptions(timeout_s=20, policy=LOCAL)).fetch(site.url("/sw"))
    body = result.body.decode("utf-8")
    assert 'data-sw="blocked"' in body
    assert "Treść dodana przez JavaScript" in body
    assert "/sw.js" not in site.requests[since:]


def test_service_worker_detection_works_when_allowed(
    site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Próba kontrolna: bez blokady strona rejestruje service workera (i pobiera /sw.js)."""
    monkeypatch.setattr(
        browser_fetcher,
        "context_options",
        lambda user_agent: {"user_agent": user_agent, "service_workers": "allow"},
    )
    since = len(site.requests)
    result = BrowserFetcher(FetchOptions(timeout_s=20, policy=LOCAL)).fetch(site.url("/sw"))
    assert 'data-sw="registered"' in result.body.decode("utf-8")
    assert "/sw.js" in site.requests[since:]


# --- tryby renderowania -------------------------------------------------------------------------


def audit(
    site: LocalSite, path: str, mode: RenderMode
) -> tuple[FetchSummary, PageSource | None, tuple[str, ...]]:
    store = PageSourceStore()
    service = AuditService.create(AuditOptions(render_mode=mode, timeout_s=20), policy=LOCAL)
    service.sources = store
    result = service.audit_url(site.url(path))
    assert result.fetch is not None
    return result.fetch, store.get(result), result.notes


def test_auto_mode_renders_spa_in_chromium(site: LocalSite) -> None:
    fetch, source, _notes = audit(site, "/spa", RenderMode.AUTO)
    assert fetch.method == FetchMethod.BROWSER.value and fetch.render_mode == "auto"
    assert source is not None and source.rendered_html is not None
    assert "Kalkulator kosztów</h1>" in source.rendered_html
    assert "Kalkulator kosztów</h1>" not in source.server_html


def test_partially_rendered_page_in_auto_and_always_modes(site: LocalSite) -> None:
    auto, auto_source, _notes = audit(site, "/czesciowa", RenderMode.AUTO)
    always, always_source, _notes = audit(site, "/czesciowa", RenderMode.ALWAYS)
    assert auto.method == FetchMethod.HTTP.value
    assert auto_source is not None and auto_source.rendered_html is None
    assert always.method == FetchMethod.BROWSER.value
    assert always_source is not None and always_source.rendered_html is not None
    assert "Cennik dopisany przez JavaScript" in always_source.rendered_html
    assert "Cennik dopisany przez JavaScript" not in always_source.server_html


def test_http_only_mode_never_starts_chromium(site: LocalSite) -> None:
    fetch, source, _notes = audit(site, "/spa", RenderMode.HTTP_ONLY)
    assert fetch.method == FetchMethod.HTTP.value
    assert source is not None and source.rendered_html is None
    assert wait_for_no_browser(0.5) == []


def test_fetch_source_after_rendering(site: LocalSite) -> None:
    service = AuditService.create(AuditOptions(timeout_s=20), policy=LOCAL)
    source = service.fetch_source(site.url("/spa"), render=True)
    assert source.rendered_html is not None and "Kalkulator kosztów</h1>" in source.html
    assert source.server_html == SPA and source.render_ms is not None


def test_cancel_rendering_in_fetch_source(site: LocalSite) -> None:
    service = AuditService.create(AuditOptions(timeout_s=30), policy=LOCAL)
    cancel = CancelToken()
    threading.Timer(1.0, cancel.cancel).start()
    started = time.monotonic()
    with pytest.raises(AuditCancelled):
        service.fetch_source(site.url("/wolna"), render=True, cancel=cancel)
    assert time.monotonic() - started < 8  # skrypt strony odpowiedziałby dopiero po 20 s


def test_missing_chromium_in_auto_mode_continues_over_http(
    site: LocalSite, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))  # pusty katalog przeglądarek
    fetch, source, notes = audit(site, "/spa", RenderMode.AUTO)
    assert fetch.method == FetchMethod.HTTP.value
    assert any("Renderowanie JavaScript nie powiodło się" in note for note in notes)
    assert source is not None and source.rendered_html is None and source.note
