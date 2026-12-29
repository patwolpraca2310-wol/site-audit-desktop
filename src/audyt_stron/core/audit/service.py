"""Usługa audytu: łączy pobieranie dokumentu z silnikiem reguł.

Kod HTML, adres URL i każda podstrona crawlera przechodzą przez ten sam silnik – różni się
tylko źródło dokumentu. Wersja 2.8.0: tryb renderowania JavaScript (``RenderMode``) jest
rozstrzygany wyłącznie w ``load_page``; status HTTP, nagłówki i przekierowania zawsze pochodzą
z ``HTTPFetcher``, a przeglądarka dostarcza tylko wyrenderowany DOM. Pobrany kod strony trafia
do magazynu sesji (``page_source``), nigdy do historii.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import FetchSummary, PageAudit
from audyt_stron.core.audit.page_source import PAGE_SOURCES, PageSource, PageSourceStore
from audyt_stron.core.audit.rules import RuleContext
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.html import HtmlDocument, parse_html
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, RenderMode
from audyt_stron.core.net.browser_fetcher import INSTALL_HINT, BrowserFetcher
from audyt_stron.core.net.decoding import decode_html
from audyt_stron.core.net.http_fetcher import HTTPFetcher
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
    http_status_message,
)
from audyt_stron.core.net.rendering import RenderingAssessment, assess_rendering
from audyt_stron.core.net.security import NetworkPolicy

log = logging.getLogger(__name__)

HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_FRIENDLY_TYPES = {
    "application/pdf": "dokument PDF",
    "application/zip": "archiwum ZIP",
    "application/json": "dane JSON",
    "text/plain": "zwykły tekst",
    "text/css": "arkusz stylów CSS",
    "application/javascript": "skrypt JavaScript",
    "text/javascript": "skrypt JavaScript",
    "application/xml": "dokument XML",
    "text/xml": "dokument XML",
}


class Fetcher(Protocol):
    """Interfejs fetchera (HTTPFetcher, BrowserFetcher albo atrapa w testach)."""

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult: ...


@dataclass(frozen=True)
class LoadedPage:
    """Pobrana strona: dokument HTML albo powód, dla którego nie da się jej przeanalizować."""

    url: str
    fetch: FetchResult
    document: HtmlDocument | None = None
    encoding: str = ""
    problem: str | None = None
    problem_kind: FetchErrorKind | None = None
    rendering: RenderingAssessment | None = None
    notes: tuple[str, ...] = ()
    # Wersja 2.8.0: kod strony (do podglądu „Kod strony”) i jak go pobrano.
    server_html: str = ""
    http: FetchResult | None = None  # pobranie HTTP (gdy treść pochodzi z przeglądarki)
    rendered_html: str | None = None
    render_ms: int | None = None
    render_mode: RenderMode = RenderMode.HTTP_ONLY
    render_note: str = ""

    @property
    def final_url(self) -> str:
        return self.fetch.final_url

    def source(self) -> PageSource | None:
        """Kod strony do podglądu (tylko w pamięci sesji) albo ``None`` dla błędu pobrania."""
        if self.document is None:
            return None
        http = self.http or self.fetch
        return PageSource(
            requested_url=self.url,
            final_url=http.final_url,
            status=http.status,
            content_type=http.content_type or "(brak)",
            encoding=self.encoding,
            server_html=self.server_html,
            server_bytes=len(http.body),
            http_ms=http.elapsed_ms,
            redirects=http.redirects,
            rendered_html=self.rendered_html,
            rendered_url=self.fetch.final_url if self.rendered_html is not None else "",
            render_ms=self.render_ms,
            render_mode=self.render_mode.value,
            method=self.fetch.method.value,
            note=self.render_note,
        )

    def summary(self) -> FetchSummary:
        return FetchSummary(
            requested_url=self.url,
            final_url=self.fetch.final_url,
            status=self.fetch.status,
            content_type=self.fetch.content_type or "(brak)",
            elapsed_ms=self.fetch.elapsed_ms,
            size_bytes=len(self.fetch.body),
            method=self.fetch.method.value,
            encoding=self.encoding,
            redirects=self.fetch.redirects,
            headers=dict(self.fetch.headers),
            subresources=self.fetch.subresources,
            render_mode=self.render_mode.value,
        )


def describe_content_type(content_type: str) -> str:
    if content_type.startswith("image/"):
        return f"obraz ({content_type})"
    if content_type.startswith(("video/", "audio/")):
        return f"plik multimedialny ({content_type})"
    return _FRIENDLY_TYPES.get(content_type, content_type)


class AuditService:
    def __init__(
        self,
        engine: AuditEngine | None = None,
        http: Fetcher | None = None,
        browser: Fetcher | None = None,
        *,
        render_mode: RenderMode = RenderMode.HTTP_ONLY,
        sources: PageSourceStore | None = None,
    ) -> None:
        self.engine = engine or AuditEngine()
        self.http = http or HTTPFetcher()
        self.browser = browser
        self.render_mode = render_mode
        self.sources = PAGE_SOURCES if sources is None else sources

    @classmethod
    def create(cls, options: AuditOptions, policy: NetworkPolicy | None = None) -> AuditService:
        fetch_options = FetchOptions(
            timeout_s=float(options.timeout_s), policy=policy or NetworkPolicy.from_environment()
        )
        return cls(
            http=HTTPFetcher(fetch_options),
            browser=BrowserFetcher(fetch_options),
            render_mode=options.render_mode,
        )

    # --- tryb HTML -------------------------------------------------------------------------

    def audit_html(
        self,
        html: str,
        *,
        source_name: str,
        categories: Collection[AuditCategory] | None = None,
    ) -> PageAudit:
        log.info("Start audytu HTML: %s (%d znaków)", source_name, len(html))
        audit = self.engine.analyze_html(html, source=source_name, categories=categories)
        log.info(
            "Koniec audytu HTML: %d reguł, %d problemów", len(audit.results), len(audit.problems)
        )
        return audit

    # --- tryb URL i crawler ----------------------------------------------------------------

    def fetch_resource(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        """Pobiera zasób pomocniczy (robots.txt, sitemap) bez analizy HTML."""
        return self.http.fetch(url, cancel)

    def _fetch_html(self, url: str, cancel: CancelToken | None) -> LoadedPage:
        """Pobranie HTTP z kontrolą odpowiedzi (status, typ treści, pusta odpowiedź) i
        dekodowaniem – wspólne dla audytu i „Pobierz kod” (bez parsowania)."""
        fetch = self.http.fetch(url, cancel)
        if fetch.status >= 400:
            return LoadedPage(
                url,
                fetch,
                problem=http_status_message(fetch.status),
                problem_kind=FetchErrorKind.HTTP_STATUS,
            )
        content_type = fetch.content_type
        if content_type and content_type not in HTML_CONTENT_TYPES:
            return LoadedPage(
                url,
                fetch,
                problem=f"Adres prowadzi do pliku ({describe_content_type(content_type)}), "
                "a nie do strony HTML.",
                problem_kind=FetchErrorKind.CONTENT_TYPE,
            )
        if not fetch.body.strip():
            return LoadedPage(
                url,
                fetch,
                problem="Serwer zwrócił pustą odpowiedź.",
                problem_kind=FetchErrorKind.EMPTY,
            )
        text, encoding = decode_html(fetch.body, fetch.charset)
        if not content_type and "<" not in text[:2048]:
            return LoadedPage(
                url,
                fetch,
                encoding=encoding,
                problem="Serwer nie podał typu treści, a odpowiedź nie wygląda na HTML.",
                problem_kind=FetchErrorKind.CONTENT_TYPE,
            )
        return LoadedPage(url, fetch, encoding=encoding, server_html=text)

    def load_page(self, url: str, cancel: CancelToken | None = None) -> LoadedPage:
        page = self._fetch_html(url, cancel)
        if page.problem is not None:
            return page
        fetch, text, encoding = page.fetch, page.server_html, page.encoding
        document = parse_html(text, fetch.final_url)
        rendering = assess_rendering(document)
        mode = self.render_mode
        signals = "; ".join(rendering.signals)
        notes: list[str] = []
        http_fetch: FetchResult | None = None
        rendered_html: str | None = None
        render_ms: int | None = None
        render_note = ""
        if mode is RenderMode.ALWAYS or (mode is RenderMode.AUTO and rendering.needs_rendering):
            reason = (
                "tryb renderowania „Zawsze”"
                if mode is RenderMode.ALWAYS
                else f"heurystyka JavaScript (pewność {rendering.confidence}): {signals}"
            )
            if self.browser is None:
                render_note = "Przeglądarka do renderowania JavaScript nie jest dostępna."
                notes.append(
                    f"Renderowanie JavaScript ({reason}) jest niedostępne – analizowano kod "
                    "HTML pobrany z serwera."
                )
            else:
                try:
                    rendered = self.browser.fetch(fetch.final_url, cancel)
                    log.info("Renderowanie BrowserFetcher dla %s (%s)", fetch.final_url, reason)
                    rendered_html, encoding = decode_html(rendered.body, rendered.charset)
                    document = parse_html(rendered_html, rendered.final_url)
                    render_ms = rendered.elapsed_ms
                    http_fetch = fetch
                    # Transport (status, nagłówki, przekierowania) zostaje z pobrania HTTP.
                    fetch = FetchResult(
                        requested_url=fetch.requested_url,
                        final_url=rendered.final_url,
                        status=fetch.status,
                        reason=fetch.reason,
                        headers=fetch.headers,
                        body=rendered.body,
                        elapsed_ms=fetch.elapsed_ms + rendered.elapsed_ms,
                        method=rendered.method,
                        redirects=fetch.redirects,
                        subresources=rendered.subresources,
                    )
                    notes.append(f"Strona wyrenderowana w przeglądarce – {reason}.")
                except FetchError as error:
                    log.warning(
                        "BrowserFetcher nie powiódł się dla %s: %s", fetch.final_url, error.message
                    )
                    render_note = error.message
                    notes.append(
                        f"Renderowanie JavaScript nie powiodło się: {error.message} Analizowano "
                        "kod HTML pobrany bez renderowania."
                    )
        elif rendering.needs_rendering:
            notes.append(
                f"Strona prawdopodobnie wymaga JavaScript (pewność {rendering.confidence}: "
                f"{signals}). Analizowano kod bez renderowania (tryb „Tylko HTTP”) – część "
                "treści może być niewidoczna. Renderowanie można włączyć w ustawieniach audytu."
            )
        elif rendering.uncertain:
            notes.append(
                "Heurystyka JavaScript jest niepewna (" + "; ".join(rendering.signals) + "). "
                "Analizowano kod pobrany przez HTTP."
            )
        return LoadedPage(
            url,
            fetch,
            document,
            encoding,
            rendering=rendering,
            notes=tuple(notes),
            server_html=text,
            http=http_fetch,
            rendered_html=rendered_html,
            render_ms=render_ms,
            render_mode=mode,
            render_note=render_note,
        )

    def fetch_source(
        self, url: str, *, render: bool = False, cancel: CancelToken | None = None
    ) -> PageSource:
        """„Pobierz kod” trybu ręcznego: ten sam HTTPFetcher/BrowserFetcher, zabezpieczenia SSRF,
        limit rozmiaru i limit czasu co w audycie – bez analizy."""
        log.info("Pobieranie kodu strony: %s (renderowanie: %s)", url, "tak" if render else "nie")
        page = self._fetch_html(url, cancel)
        if page.problem is not None:
            raise FetchError(
                page.problem_kind or FetchErrorKind.EMPTY,
                page.problem,
                url=url,
                status=page.fetch.status,
            )
        fetch = page.fetch
        rendered_html: str | None = None
        rendered_url = ""
        render_ms: int | None = None
        if render:
            if self.browser is None:
                raise FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT, url=url)
            rendered = self.browser.fetch(fetch.final_url, cancel)
            rendered_html, _encoding = decode_html(rendered.body, rendered.charset)
            rendered_url, render_ms = rendered.final_url, rendered.elapsed_ms
        return PageSource(
            requested_url=url,
            final_url=fetch.final_url,
            status=fetch.status,
            content_type=fetch.content_type or "(brak)",
            encoding=page.encoding,
            server_html=page.server_html,
            server_bytes=len(fetch.body),
            http_ms=fetch.elapsed_ms,
            redirects=fetch.redirects,
            rendered_html=rendered_html,
            rendered_url=rendered_url,
            render_ms=render_ms,
            method=(FetchMethod.BROWSER if render else FetchMethod.HTTP).value,
        )

    def audit_loaded(
        self,
        page: LoadedPage,
        *,
        kind: AuditKind = AuditKind.URL,
        categories: Collection[AuditCategory] | None = None,
    ) -> PageAudit:
        if page.document is None:
            raise FetchError(
                page.problem_kind or FetchErrorKind.EMPTY,
                page.problem or "Brak dokumentu.",
                url=page.url,
            )
        audit = self.engine.analyze(
            page.document,
            source=page.final_url,
            kind=kind,
            context=RuleContext(
                base_url=page.final_url,
                http_charset=page.fetch.charset,
                headers=page.fetch.headers,
                status=page.fetch.status,
                requested_url=page.url,
                redirects=page.fetch.redirects,
                rendered=page.fetch.method is FetchMethod.BROWSER,
            ),
            categories=categories,
            fetch=page.summary(),
            notes=page.notes,
        )
        source = page.source()
        if source is not None:
            self.sources.remember(audit, source)  # tylko pamięć sesji, nie historia
        return audit

    def audit_url(
        self,
        url: str,
        *,
        categories: Collection[AuditCategory] | None = None,
        cancel: CancelToken | None = None,
    ) -> PageAudit:
        log.info("Start audytu URL: %s", url)
        page = self.load_page(url, cancel)
        if page.document is None:
            log.info("Audyt URL przerwany: %s – %s", url, page.problem)
            raise FetchError(
                page.problem_kind or FetchErrorKind.EMPTY,
                page.problem or "Nie udało się pobrać strony.",
                url=url,
                status=page.fetch.status,
            )
        audit = self.audit_loaded(page, categories=categories)
        log.info(
            "Koniec audytu URL: %s (HTTP %s, %d ms, %d problemów)",
            page.final_url,
            page.fetch.status,
            page.fetch.elapsed_ms,
            len(audit.problems),
        )
        return audit
