"""Wersja 2.8.0: tryby renderowania JavaScript, kod strony w pamięci sesji i „Pobierz kod”.

Decyzja o użyciu przeglądarki zapada w jednym miejscu (``AuditService.load_page``). Testy
używają atrap sieci (bez internetu): ``FakeHttp`` z testów crawlera i przeglądarki-atrapy, która
liczy wywołania – dzięki temu widać, kiedy przeglądarka jest (i nie jest) uruchamiana.
"""

from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest
from tests.test_crawler import FakeHttp, Route

from audyt_stron.core.assessment.service import with_page_assessment
from audyt_stron.core.audit.models import PageAudit, Redirect
from audyt_stron.core.audit.page_source import PageSource, PageSourceStore, source_key
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.history.models import JsonValue
from audyt_stron.core.history.serialization import create_snapshot, snapshot_json
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest, RenderMode
from audyt_stron.core.net.browser_fetcher import INSTALL_HINT
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchMethod, FetchResult
from audyt_stron.core.reporting import build_report
from audyt_stron.core.reporting.builder import RENDER_LABEL

URL = "https://example.com/"
LONG_TEXT = "Kompleksowe remonty mieszkań i domów pod klucz w Krakowie. " * 20
SERVER_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Remonty – Kraków</title>'
    f"</head><body><main><h1>Remonty</h1><p>{LONG_TEXT}</p></main></body></html>"
)
SPA_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Kalkulator</title>'
    '<script src="/static/js/main.4f9a2c1b.chunk.js" defer></script></head>'
    '<body><div id="root"></div><noscript>Ta strona wymaga JavaScript.</noscript></body></html>'
)
#: Część treści w HTML z serwera, reszta dopisywana przez JavaScript (heurystyka: niepewna).
PARTIAL_PAGE = (
    '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Oferta</title>'
    '<script src="/static/bundle.js" defer></script></head><body><main><h1>Oferta</h1>'
    "<p>Wykończenia wnętrz, gładzie, malowanie i płytki. Wycena w 24 godziny. Pracujemy w "
    "Krakowie i okolicy od 2010 roku, z gwarancją na wykonane prace i terminowością.</p>"
    '<section id="cennik"></section></main></body></html>'
)
RENDERED_EXTRA = "<h2>Cennik dopisany przez JavaScript</h2>"
HTML_HEADERS = {"content-type": "text/html; charset=utf-8", "x-frame-options": "DENY"}


class FakeBrowser:
    """Przeglądarka-atrapa: „renderuje” stronę, dopisując treść; liczy wywołania."""

    def __init__(self, error: FetchError | None = None) -> None:
        self.calls: list[str] = []
        self.error = error
        self.lock = threading.Lock()

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        with self.lock:
            self.calls.append(url)
        if cancel is not None:
            cancel.raise_if_cancelled()
        if self.error is not None:
            raise self.error
        html = (
            '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>Wyrenderowana'
            f"</title></head><body><main><h1>Po renderowaniu</h1>{RENDERED_EXTRA}"
            f"<p>{LONG_TEXT}</p></main></body></html>"
        )
        return FetchResult(
            url,
            url,
            200,
            "",
            {"content-type": "text/html; charset=utf-8"},
            html.encode(),
            40,
            FetchMethod.BROWSER,
        )


def service(
    routes: dict[str, Route],
    mode: RenderMode,
    browser: FakeBrowser | None = None,
    store: PageSourceStore | None = None,
) -> tuple[AuditService, FakeHttp]:
    http = FakeHttp(routes)
    return (
        AuditService(
            http=http,
            browser=browser,
            render_mode=mode,
            sources=PageSourceStore() if store is None else store,
        ),
        http,
    )


# --- tryby renderowania ----------------------------------------------------------------------


def test_render_mode_defaults_and_mapping_of_old_options() -> None:
    assert AuditOptions().render_mode is RenderMode.AUTO
    assert (
        not AuditOptions().always_render
        and AuditOptions(render_mode=RenderMode.ALWAYS).always_render
    )
    assert RenderMode.from_options({"render_mode": "always"}) is RenderMode.ALWAYS
    assert RenderMode.from_options({"render_mode": "http"}) is RenderMode.HTTP_ONLY
    # Zapisy sprzed wersji 2.8.0: use_browser=True – heurystyka, False albo brak – tylko HTTP.
    assert RenderMode.from_options({"use_browser": True}) is RenderMode.AUTO
    assert RenderMode.from_options({"use_browser": False}) is RenderMode.HTTP_ONLY
    assert RenderMode.from_options({}) is RenderMode.HTTP_ONLY
    assert (
        RenderMode.from_options({"render_mode": "nieznany", "use_browser": True}) is RenderMode.AUTO
    )
    assert [mode.label for mode in RenderMode] == ["Automatycznie", "Zawsze", "Tylko HTTP"]


def test_auto_renders_spa_but_keeps_http_transport() -> None:
    browser = FakeBrowser()
    redirect_routes: dict[str, Route] = {
        "https://example.com/app": (301, URL),
        URL: (200, SPA_PAGE.encode(), HTML_HEADERS),
    }
    audit_service, _http = service(redirect_routes, RenderMode.AUTO, browser)
    audit = audit_service.audit_url("https://example.com/app")
    assert browser.calls == [URL]
    fetch = audit.fetch
    assert fetch is not None
    assert fetch.method == FetchMethod.BROWSER.value and fetch.render_mode == "auto"
    # Status, nagłówki i przekierowania pochodzą z pobrania HTTP, treść – z przeglądarki.
    assert fetch.status == 200 and fetch.headers["x-frame-options"] == "DENY"
    assert fetch.redirects == (Redirect("https://example.com/app", 301, URL),)
    assert any("wyrenderowana w przeglądarce" in note for note in audit.notes)
    assert audit.stats.characters > 1000  # analiza objęła treść dopisaną przez JavaScript


def test_auto_does_not_start_browser_for_server_rendered_page() -> None:
    browser = FakeBrowser()
    audit_service, _http = service({URL: SERVER_PAGE}, RenderMode.AUTO, browser)
    audit = audit_service.audit_url(URL)
    assert browser.calls == []
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.HTTP.value


def test_partially_rendered_page_auto_vs_always() -> None:
    """Strona z częścią treści w HTML: heurystyka jest niepewna – „Automatycznie” zostaje przy
    HTTP (z informacją), „Zawsze” analizuje DOM z treścią dopisaną przez JavaScript."""
    auto_browser, always_browser = FakeBrowser(), FakeBrowser()
    auto, _ = service({URL: PARTIAL_PAGE}, RenderMode.AUTO, auto_browser)
    always, _ = service({URL: PARTIAL_PAGE}, RenderMode.ALWAYS, always_browser)
    auto_audit = auto.audit_url(URL)
    always_audit = always.audit_url(URL)
    assert auto_browser.calls == [] and always_browser.calls == [URL]
    assert any("niepewna" in note for note in auto_audit.notes)
    assert always_audit.fetch is not None and always_audit.fetch.render_mode == "always"
    assert any("„Zawsze”" in note for note in always_audit.notes)
    source = always.sources.get(always_audit)
    assert source is not None and source.rendered_html is not None
    assert RENDERED_EXTRA in source.rendered_html and RENDERED_EXTRA not in source.server_html


def test_always_renders_even_server_rendered_page() -> None:
    browser = FakeBrowser()
    audit_service, _ = service(
        {URL: (200, SERVER_PAGE.encode(), HTML_HEADERS)}, RenderMode.ALWAYS, browser
    )
    audit = audit_service.audit_url(URL)
    assert browser.calls == [URL]
    assert audit.fetch is not None and audit.fetch.headers["x-frame-options"] == "DENY"


def test_http_only_never_uses_browser_for_content() -> None:
    browser = FakeBrowser()
    audit_service, _ = service({URL: SPA_PAGE}, RenderMode.HTTP_ONLY, browser)
    audit = audit_service.audit_url(URL)
    assert browser.calls == []
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.HTTP.value
    assert audit.fetch.render_mode == "http"
    assert any("Tylko HTTP" in note for note in audit.notes)


@pytest.mark.parametrize("mode", [RenderMode.AUTO, RenderMode.ALWAYS])
def test_missing_chromium_continues_over_http_with_readable_status(mode: RenderMode) -> None:
    browser = FakeBrowser(FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT, url=URL))
    audit_service, _ = service({URL: SPA_PAGE}, mode, browser)
    audit = audit_service.audit_url(URL)
    assert browser.calls == [URL]
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.HTTP.value
    assert any(INSTALL_HINT in note and "Analizowano" in note for note in audit.notes)
    source = audit_service.sources.get(audit)
    assert source is not None and not source.rendered and INSTALL_HINT in source.note


def test_without_browser_object_auto_mode_reports_it() -> None:
    audit_service, _ = service({URL: SPA_PAGE}, RenderMode.AUTO, None)
    audit = audit_service.audit_url(URL)
    assert any("niedostępne" in note for note in audit.notes)


def test_rendered_page_too_large_falls_back_to_http() -> None:
    browser = FakeBrowser(
        FetchError(FetchErrorKind.TOO_LARGE, "Wyrenderowany dokument jest zbyt duży.", url=URL)
    )
    audit_service, _ = service({URL: SPA_PAGE}, RenderMode.ALWAYS, browser)
    audit = audit_service.audit_url(URL)
    assert audit.fetch is not None and audit.fetch.method == FetchMethod.HTTP.value
    assert any("zbyt duży" in note for note in audit.notes)


@pytest.mark.parametrize("mode", list(RenderMode))
def test_http_404_is_reported_without_rendering(mode: RenderMode) -> None:
    browser = FakeBrowser()
    audit_service, _ = service({}, mode, browser)  # brak trasy – FakeHttp zwraca 404
    with pytest.raises(FetchError) as error:
        audit_service.audit_url(URL)
    assert error.value.kind is FetchErrorKind.HTTP_STATUS and error.value.status == 404
    assert browser.calls == []


def test_render_mode_reaches_service_from_options() -> None:
    created = AuditService.create(AuditOptions(render_mode=RenderMode.ALWAYS))
    assert created.render_mode is RenderMode.ALWAYS and created.browser is not None


def test_report_shows_render_mode_also_for_old_snapshots() -> None:
    audit_service, _ = service({URL: SERVER_PAGE}, RenderMode.HTTP_ONLY)
    audit = audit_service.audit_url(URL)
    audit = with_page_assessment(audit)
    request = AuditRequest(
        AuditKind.URL,
        URL,
        tuple(AuditCategory),
        options=AuditOptions(render_mode=RenderMode.ALWAYS),
    )
    snapshot = create_snapshot(request, audit, audit_id="tryb")
    assert snapshot.options["render_mode"] == "always" and "use_browser" not in snapshot.options

    def scope(options: dict[str, JsonValue]) -> dict[str, str]:
        return dict(build_report(replace(snapshot, options=options)).meta.scope)

    assert scope(dict(snapshot.options))[RENDER_LABEL] == "Zawsze"
    legacy = {key: value for key, value in snapshot.options.items() if key != "render_mode"}
    assert scope({**legacy, "use_browser": True})[RENDER_LABEL] == "Automatycznie"
    assert scope({**legacy, "use_browser": False})[RENDER_LABEL] == "Tylko HTTP"
    assert RENDER_LABEL not in scope(legacy)  # bardzo stare zapisy bez tej opcji


# --- kod strony w pamięci sesji ------------------------------------------------------------------


def test_page_source_is_kept_in_session_store_not_in_history() -> None:
    store = PageSourceStore()
    browser = FakeBrowser()
    audit_service, _ = service({URL: SPA_PAGE}, RenderMode.AUTO, browser, store)
    audit = audit_service.audit_url(URL)
    source = store.get(audit)
    assert source is not None
    assert source.server_html == SPA_PAGE and source.rendered_html is not None
    assert source.status == 200 and source.final_url == URL and source.render_mode == "auto"
    assert source.method == FetchMethod.BROWSER.value and source.render_ms == 40
    # Snapshot historii nie zawiera kodu strony (ani z serwera, ani po renderowaniu).
    snapshot = create_snapshot(
        AuditRequest(AuditKind.URL, URL, tuple(AuditCategory)), with_page_assessment(audit)
    )
    payload = json.loads(snapshot_json(snapshot))

    def strings(value: object) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [text for item in value.values() for text in strings(item)]
        if isinstance(value, list):
            return [text for item in value for text in strings(item)]
        return []

    texts = strings(payload)
    assert not [text for text in texts if SPA_PAGE in text or source.rendered_html in text]
    assert "server_html" not in snapshot_json(snapshot) and "rendered_html" not in snapshot_json(
        snapshot
    )


def test_page_source_survives_replace_of_audit() -> None:
    store = PageSourceStore()
    audit_service, _ = service({URL: SERVER_PAGE}, RenderMode.HTTP_ONLY, None, store)
    audit = audit_service.audit_url(URL)
    changed = replace(audit, notes=(*audit.notes, "dodatkowa uwaga"))  # np. faza pomiarów
    assert store.get(changed) is store.get(audit) is not None


def _source(chars: int) -> PageSource:
    return PageSource(URL, URL, 200, "text/html", "utf-8", "x" * chars, chars, 5)


def _audit(index: int) -> PageAudit:
    audit_service, _ = service({URL: SERVER_PAGE}, RenderMode.HTTP_ONLY)
    audit = audit_service.audit_url(URL)
    return replace(audit, source=f"{URL}strona-{index}")


def test_store_has_memory_limit_and_drops_oldest_pages() -> None:
    store = PageSourceStore(budget_chars=1000)
    audits = [_audit(index) for index in range(4)]
    for audit in audits:
        assert store.remember(audit, _source(400))
    assert store.used_chars <= 1000 and len(store) == 2
    assert store.get(audits[0]) is None and store.get(audits[1]) is None
    assert store.get(audits[3]) is not None
    # Jedna strona większa niż cały limit nie jest zapamiętywana (i nie usuwa innych stron).
    assert not store.remember(audits[0], _source(1001))
    assert len(store) == 2
    # Ponowne zapamiętanie tej samej strony zastępuje wpis (bez podwójnego liczenia).
    assert store.remember(audits[3], _source(100))
    assert store.used_chars == 500
    store.clear()
    assert len(store) == 0 and store.used_chars == 0


def test_store_get_refreshes_page() -> None:
    store = PageSourceStore(budget_chars=1000)
    first, second, third = (_audit(index) for index in range(3))
    store.remember(first, _source(400))
    store.remember(second, _source(400))
    assert store.get(first) is not None  # „first” jest teraz najnowszy
    store.remember(third, _source(400))
    assert store.get(first) is not None and store.get(second) is None
    assert source_key(first) != source_key(second)


def test_site_audit_keeps_code_of_each_subpage() -> None:
    store = PageSourceStore()
    routes: dict[str, Route] = {
        URL: SERVER_PAGE.replace("</main>", '<a href="/oferta">Oferta</a></main>'),
        "https://example.com/oferta": SERVER_PAGE.replace("Remonty</h1>", "Oferta</h1>"),
    }
    http = FakeHttp(routes)
    crawler = Crawler(
        AuditService(http=http, sources=store),
        AuditOptions(delay_s=0, render_mode=RenderMode.HTTP_ONLY),
    )
    site = crawler.run(URL)
    audits = [record.audit for record in site.analysed if record.audit is not None]
    assert len(audits) == 2
    sources = [store.get(audit) for audit in audits]
    assert all(source is not None for source in sources)
    assert {source.final_url for source in sources if source is not None} == {
        URL,
        "https://example.com/oferta",
    }


# --- „Pobierz kod” (rdzeń) -------------------------------------------------------------------


def test_fetch_source_server_and_rendered() -> None:
    browser = FakeBrowser()
    routes: dict[str, Route] = {"https://example.com/stara": (301, URL), URL: SPA_PAGE}
    audit_service, _ = service(routes, RenderMode.HTTP_ONLY, browser)
    server = audit_service.fetch_source("https://example.com/stara")
    assert browser.calls == [] and not server.rendered
    assert server.final_url == URL and server.html == SPA_PAGE and len(server.redirects) == 1
    rendered = audit_service.fetch_source("https://example.com/stara", render=True)
    assert browser.calls == [URL] and rendered.rendered_html is not None
    assert RENDERED_EXTRA in rendered.html and rendered.method == FetchMethod.BROWSER.value


@pytest.mark.parametrize(
    ("route", "kind"),
    [
        ((404, "brak"), FetchErrorKind.HTTP_STATUS),
        ((200, b"%PDF-1.4", {"content-type": "application/pdf"}), FetchErrorKind.CONTENT_TYPE),
        ((200, b"   ", HTML_HEADERS), FetchErrorKind.EMPTY),
    ],
)
def test_fetch_source_reports_problems(route: Route, kind: FetchErrorKind) -> None:
    audit_service, _ = service({URL: route}, RenderMode.HTTP_ONLY)
    with pytest.raises(FetchError) as error:
        audit_service.fetch_source(URL)
    assert error.value.kind is kind


def test_fetch_source_rendered_without_browser_is_reported() -> None:
    audit_service, _ = service({URL: SERVER_PAGE}, RenderMode.HTTP_ONLY, None)
    with pytest.raises(FetchError) as error:
        audit_service.fetch_source(URL, render=True)
    assert error.value.kind is FetchErrorKind.BROWSER_UNAVAILABLE


def test_fetch_source_can_be_cancelled() -> None:
    cancel = CancelToken()
    cancel.cancel()
    audit_service, http = service({URL: SERVER_PAGE}, RenderMode.HTTP_ONLY)
    with pytest.raises(AuditCancelled):
        audit_service.fetch_source(URL, cancel=cancel)
    assert http.requests == [URL]  # atrapa sprawdza anulowanie przed odpowiedzią
