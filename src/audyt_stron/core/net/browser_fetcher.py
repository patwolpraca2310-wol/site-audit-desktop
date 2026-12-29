"""Fetcher renderujący stronę w przeglądarce (Playwright + Chromium).

Używany zgodnie z trybem renderowania audytu (``RenderMode``: automatycznie według heurystyki,
zawsze albo wcale) i w „Pobierz kod”. Playwright jest dodatkiem opcjonalnym
(``pip install playwright`` oraz ``python -m playwright install chromium``) – bez niego fetcher
zgłasza zrozumiały błąd.

Nawigacja jest uruchamiana bez blokowania, a pętla co ~100 ms sprawdza anulowanie i limit
czasu – dzięki temu anulowanie działa także w trakcie ładowania strony. Przeglądarka jest
zamykana zawsze: po sukcesie, błędzie, przekroczeniu czasu i anulowaniu.

``render_hook`` pozwala wykonać dodatkowe analizy na tej samej wyrenderowanej stronie
(axe-core, pomiar zasobów) – bez ponownego wczytywania. ``session()`` utrzymuje jedną
przeglądarkę dla wielu stron (faza pomiarów Etapów 8–9).
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from audyt_stron.core.audit.models import Subresource
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.net.guard_proxy import GuardProxy, chromium_proxy_flags
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
)
from audyt_stron.core.net.security import (
    BlockedUrlError,
    NetworkPolicy,
    check_url_allowed,
    resolve_allowed,
)
from audyt_stron.paths import is_frozen

log = logging.getLogger(__name__)

#: Piaskownica Chromium jest włączona zawsze. Wyłączenie (``--no-sandbox``) jest możliwe wyłącznie
#: jawnie, tą zmienną środowiskową, i tylko dla środowisk, w których Chromium nie uruchamia się
#: z piaskownicą (np. kontener bez uprawnień). Nie jest to zalecane dla audytu cudzych stron.
UNSAFE_NO_SANDBOX_ENV = "AUDYT_STRON_PUBLIC_UNSAFE_NO_SANDBOX"
BLOCKED_BY_PROXY_MESSAGE = (
    "Przeglądarka nie otworzyła strony – adres (także po przekierowaniu lub zmianie wpisu DNS) "
    "wskazuje na komputer lokalny lub sieć prywatną, więc połączenie zostało zablokowane."
)

POLL_MS = 100
MAX_SUBRESOURCES = 400
#: Po zdarzeniu „load” czekamy jeszcze na ciszę sieciową (dane pobierane przez JavaScript),
#: ale najwyżej tyle – strony z ciągłymi połączeniami nigdy jej nie osiągają.
NETWORK_IDLE_BUDGET_S = 5.0
INSTALL_HINT = (
    "Renderowanie JavaScript wymaga przeglądarki Chromium dołączonej do programu – rozpakuj "
    "ponownie pełny katalog „Audytowanie Stron” (razem z podkatalogiem _internal) do krótkiej "
    "ścieżki, np. C:\\Programy."
    if is_frozen()
    else "Renderowanie JavaScript wymaga dodatku Playwright i przeglądarki Chromium "
    "(pip install playwright, a następnie: python -m playwright install chromium)."
)


def context_options(user_agent: str) -> dict[str, Any]:
    """Ustawienia kontekstu przeglądarki dla każdej renderowanej strony (także sesji pomiarów)."""
    return {"user_agent": user_agent, "accept_downloads": False, "service_workers": "block"}


#: Analiza wykonywana na wyrenderowanej stronie: (strona Playwright, adres końcowy, anulowanie).
#: Wyjątek ``AuditCancelled`` przerywa renderowanie; inne błędy są zapisywane w dzienniku.
RenderHook = Callable[[Any, str, CancelToken | None], None]


@dataclass
class _Navigation:
    """Stan nawigacji głównej ramki zbierany ze zdarzeń strony."""

    committed: bool = False
    dom_ready: bool = False
    loaded: bool = False
    status: int | None = None
    failure: str | None = None
    failure_url: str = ""


def sandbox_enabled() -> bool:
    return os.environ.get(UNSAFE_NO_SANDBOX_ENV, "").strip().lower() not in ("1", "true", "tak")


class BrowserFetcher:
    def __init__(
        self,
        options: FetchOptions | None = None,
        *,
        render_hook: RenderHook | None = None,
        proxy_factory: Callable[[NetworkPolicy], GuardProxy] | None = None,
    ) -> None:
        self.options = options or FetchOptions()
        self.render_hook = render_hook
        self._proxy_factory = proxy_factory or GuardProxy  # zamiennik: tylko testy
        self._proxy: GuardProxy | None = None  # proxy filtrujące aktualnej przeglądarki

    @staticmethod
    def is_available() -> bool:
        return importlib.util.find_spec("playwright") is not None

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        if not self.is_available():
            raise FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT, url=url)
        self._check(url)
        if cancel:
            cancel.raise_if_cancelled()
        api: Any = importlib.import_module("playwright.sync_api")
        started = time.monotonic()
        log.info("Renderowanie w przeglądarce: %s", url)
        try:
            with self._new_proxy() as proxy, api.sync_playwright() as playwright:
                self._proxy = proxy
                browser = self._launch(playwright, url, proxy)
                try:
                    html, final_url, status, subresources = self._render(
                        browser, url, cancel, started, self.render_hook
                    )
                finally:
                    browser.close()
        except (FetchError, AuditCancelled):
            raise
        except Exception as error:
            log.warning("Błąd renderowania %s", url, exc_info=error)
            raise FetchError(
                FetchErrorKind.BROWSER,
                f"Nie udało się wyrenderować strony w przeglądarce ({type(error).__name__}).",
                url=url,
            ) from None
        return self._result(url, html, final_url, status, subresources, started)

    def _new_proxy(self) -> GuardProxy:
        return self._proxy_factory(self.options.policy)

    def session(self) -> BrowserSession:
        """Jedna przeglądarka dla wielu stron (``with fetcher.session() as session``)."""
        return BrowserSession(self)

    def _result(
        self,
        url: str,
        html: str,
        final_url: str,
        status: int,
        subresources: list[Subresource],
        started: float,
    ) -> FetchResult:
        body = html.encode("utf-8")
        if len(body) > self.options.max_bytes:
            raise FetchError(
                FetchErrorKind.TOO_LARGE, "Wyrenderowany dokument jest zbyt duży.", url=url
            )
        elapsed = round((time.monotonic() - started) * 1000)
        log.info("Wyrenderowano %s w %d ms (HTTP %s)", final_url, elapsed, status)
        return FetchResult(
            requested_url=url,
            final_url=final_url,
            status=status,
            reason="",
            headers={"content-type": "text/html; charset=utf-8"},
            body=body,
            elapsed_ms=elapsed,
            method=FetchMethod.BROWSER,
            subresources=tuple(subresources),
        )

    # --- przeglądarka ------------------------------------------------------------------------

    def _launch(self, playwright: Any, url: str, proxy: GuardProxy) -> Any:
        # Etap 23: brak przeglądarki sprawdzany przed uruchomieniem – nieudane ``launch`` zostawiało
        # w %TEMP% katalogi ``playwright-artifacts-*`` i ``playwright_chromiumdev_profile-*``.
        executable = str(getattr(playwright.chromium, "executable_path", "") or "")
        if executable and not Path(executable).is_file():
            log.warning("Brak przeglądarki Chromium dla Playwright")
            raise FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT, url=url)
        try:
            # Cały ruch przeglądarki przechodzi przez lokalny proxy filtrujący (ochrona przed SSRF
            # i DNS rebinding także w trakcie nawigacji, przekierowań i ładowania zasobów),
            # a piaskownica Chromium pozostaje włączona (Playwright domyślnie dodaje --no-sandbox).
            return playwright.chromium.launch(
                headless=True,
                chromium_sandbox=sandbox_enabled(),
                args=chromium_proxy_flags(proxy.port),
            )
        except Exception as error:
            if "executable doesn't exist" in str(error).lower():
                log.warning("Brak przeglądarki Chromium dla Playwright")
                raise FetchError(
                    FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT, url=url
                ) from None
            raise

    def _render(
        self,
        browser: Any,
        url: str,
        cancel: CancelToken | None,
        started: float,
        hook: RenderHook | None = None,
    ) -> tuple[str, str, int, list[Subresource]]:
        # Wersja 2.8.0: audytowana strona nie może pobierać plików ani rejestrować service
        # workerów (pobrania są anulowane, rejestracja odrzucana – treść renderuje się normalnie).
        context = browser.new_context(**context_options(self.options.user_agent))
        try:
            page = context.new_page()
            html, final_url, status, subresources = self._load(page, url, cancel, started)
            if hook is not None:
                try:
                    hook(page, final_url, cancel)
                except AuditCancelled:
                    raise
                except Exception:  # analiza dodatkowa nie może zepsuć pobrania strony
                    log.exception("Błąd analizy wyrenderowanej strony %s", final_url)
            return html, final_url, status, subresources
        finally:
            try:
                context.close()
            except Exception:  # przeglądarka mogła zostać już zamknięta
                log.debug("Nie udało się zamknąć kontekstu przeglądarki", exc_info=True)

    def _load(
        self, page: Any, url: str, cancel: CancelToken | None, started: float
    ) -> tuple[str, str, int, list[Subresource]]:
        page.route("**/*", self._guard_request)
        nav = _Navigation()
        main = page.main_frame
        subresources: list[Subresource] = []

        def on_response(response: Any) -> None:
            request = response.request
            if response.frame == main and request.is_navigation_request():
                nav.status = response.status
            elif len(subresources) < MAX_SUBRESOURCES:
                length = response.headers.get("content-length", "")
                subresources.append(
                    Subresource(
                        response.url,
                        request.resource_type,
                        response.status,
                        int(length) if length.isdigit() else None,
                    )
                )

        def on_request_failed(request: Any) -> None:
            if request.frame == main and request.is_navigation_request():
                if nav.committed:
                    # Wersja 2.8.0: późniejsza nawigacja wczytanej strony (np. pobranie pliku
                    # przez ``location.href`` albo zablokowany adres) nie przerywa renderowania –
                    # analizowany jest bieżący DOM, a pobierany plik nie jest zapisywany.
                    log.info(
                        "Pominięto nieudaną nawigację po wczytaniu strony (%s)", request.failure
                    )
                    return
                nav.failure = request.failure or "nieznany błąd"
                nav.failure_url = request.url
            elif len(subresources) < MAX_SUBRESOURCES:
                subresources.append(
                    Subresource(
                        request.url, request.resource_type, None, failure=request.failure or ""
                    )
                )

        def on_frame_navigated(frame: Any) -> None:
            if frame == main and frame.url != "about:blank":
                nav.committed = True

        def on_dom_ready(_page: Any) -> None:
            nav.dom_ready = nav.dom_ready or nav.committed

        def on_load(_page: Any) -> None:
            nav.loaded = nav.loaded or nav.committed

        page.on("response", on_response)
        page.on("requestfailed", on_request_failed)
        page.on("framenavigated", on_frame_navigated)
        page.on("domcontentloaded", on_dom_ready)
        page.on("load", on_load)
        # Nawigacja bez blokowania (page.goto czekałoby do końca, bez możliwości anulowania).
        page.evaluate("target => { setTimeout(() => { window.location.href = target; }, 0); }", url)

        deadline = started + self.options.timeout_s
        idle_until: float | None = None
        while True:
            if cancel is not None and cancel.cancelled:
                log.info("Renderowanie anulowane: %s", url)
                raise AuditCancelled()
            if nav.failure is not None:
                raise self._navigation_error(url, nav.failure, nav.failure_url)
            now = time.monotonic()
            if nav.loaded:
                idle_until = idle_until or min(deadline, now + NETWORK_IDLE_BUDGET_S)
                try:
                    page.wait_for_load_state("networkidle", timeout=POLL_MS)
                    break
                except Exception:  # brak ciszy sieciowej w tym kroku – czekamy dalej
                    if time.monotonic() >= idle_until:
                        log.info("Brak ciszy sieciowej na %s – użyto bieżącego DOM", url)
                        break
                continue
            if now >= deadline:
                if nav.dom_ready:
                    log.info("Limit czasu przed „load” na %s – użyto bieżącego DOM", url)
                    break
                raise FetchError(
                    FetchErrorKind.TIMEOUT,
                    f"Przeglądarka nie wczytała strony w ciągu {self.options.timeout_s:g} s.",
                    url=url,
                )
            page.wait_for_timeout(POLL_MS)
        return page.content(), page.url, nav.status or 200, subresources

    def _navigation_error(self, url: str, failure: str, failed_url: str = "") -> FetchError:
        text = failure.upper()
        host = urlsplit(failed_url).hostname or "" if failed_url else ""
        outcome = self._proxy.outcome(host) if host and self._proxy is not None else None
        if outcome == "blocked":
            return FetchError(FetchErrorKind.BLOCKED, BLOCKED_BY_PROXY_MESSAGE, url=url)
        if outcome == "dns":
            return FetchError(FetchErrorKind.DNS, "Nie można odnaleźć serwera strony.", url=url)
        if outcome == "refused":
            return FetchError(
                FetchErrorKind.CONNECTION_REFUSED, "Serwer odmówił połączenia.", url=url
            )
        if outcome == "timeout":
            return FetchError(
                FetchErrorKind.TIMEOUT, "Serwer strony nie odpowiedział na czas.", url=url
            )
        if "NAME_NOT_RESOLVED" in text:
            return FetchError(FetchErrorKind.DNS, "Nie można odnaleźć serwera strony.", url=url)
        if "CONNECTION_REFUSED" in text:
            return FetchError(
                FetchErrorKind.CONNECTION_REFUSED, "Serwer odmówił połączenia.", url=url
            )
        if "CERT" in text or "SSL" in text:
            return FetchError(
                FetchErrorKind.CERTIFICATE,
                "Przeglądarka odrzuciła certyfikat bezpieczeństwa strony.",
                url=url,
            )
        if "ERR_FAILED" in text or "BLOCKED" in text or "ABORTED" in text:
            return FetchError(
                FetchErrorKind.BLOCKED,
                "Przeglądarka nie otworzyła strony – adres (np. po przekierowaniu) jest "
                "zablokowany ze względów bezpieczeństwa albo niedostępny.",
                url=url,
            )
        return FetchError(
            FetchErrorKind.BROWSER, f"Przeglądarka nie mogła otworzyć strony ({failure}).", url=url
        )

    def _check(self, url: str) -> None:
        try:
            parts = check_url_allowed(url, self.options.policy)
            resolve_allowed(parts.hostname or "", parts.port or 443, self.options.policy)
        except BlockedUrlError as error:
            raise FetchError(FetchErrorKind.BLOCKED, str(error), url=url) from None
        except OSError:
            raise FetchError(
                FetchErrorKind.DNS, "Nie można odnaleźć serwera strony.", url=url
            ) from None

    def _guard_request(self, route: Any) -> None:
        """Wczesne odrzucenie żądań o niedozwolonym schemacie, nazwie lub literalnym adresie IP.

        To tylko pierwsza, tania warstwa. Adresy, na które wskazują nazwy domen, sprawdza
        i przypina proxy filtrujące (``GuardProxy``) przy każdym połączeniu, więc zmiana wpisu DNS
        po tej kontroli (DNS rebinding) niczego nie obchodzi.
        """
        url = route.request.url
        if urlsplit(url).scheme in ("data", "blob"):
            route.continue_()
            return
        try:
            check_url_allowed(url, self.options.policy)
        except BlockedUrlError:
            log.info("Przeglądarka: zablokowano żądanie %s", url)
            route.abort("blockedbyclient")
            return
        route.continue_()


class BrowserSession:
    """Przeglądarka otwarta dla wielu kolejnych stron; zamykana zawsze przy wyjściu z ``with``.

    Uruchomienie Playwright i Chromium kosztuje 1–2 s – w fazie pomiarów (axe-core dla wielu
    podstron) robimy to raz. Każda strona dostaje osobny kontekst (bez współdzielonych
    ciasteczek i pamięci podręcznej).
    """

    def __init__(self, fetcher: BrowserFetcher) -> None:
        self.fetcher = fetcher
        self._manager: Any = None
        self._browser: Any = None
        self._proxy: GuardProxy | None = None

    def __enter__(self) -> BrowserSession:
        if not self.fetcher.is_available():
            raise FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, INSTALL_HINT)
        api: Any = importlib.import_module("playwright.sync_api")
        self._proxy = self.fetcher._new_proxy().start()
        self.fetcher._proxy = self._proxy
        try:
            self._manager = api.sync_playwright()
            playwright = self._manager.__enter__()
            try:
                self._browser = self.fetcher._launch(playwright, "", self._proxy)
            except BaseException:
                self._manager.__exit__(None, None, None)
                self._manager = None
                raise
        except BaseException:
            self._proxy.stop()
            self._proxy = None
            raise
        log.info("Sesja przeglądarki otwarta")
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            log.debug("Błąd zamykania przeglądarki", exc_info=True)
        finally:
            self._browser = None
            if self._manager is not None:
                self._manager.__exit__(None, None, None)
                self._manager = None
            if self._proxy is not None:
                self._proxy.stop()
                self._proxy = None
            log.info("Sesja przeglądarki zamknięta")

    def render(
        self, url: str, cancel: CancelToken | None = None, *, hook: RenderHook | None = None
    ) -> FetchResult:
        if self._browser is None:
            raise RuntimeError("Sesja przeglądarki nie jest otwarta")
        self.fetcher._check(url)
        if cancel:
            cancel.raise_if_cancelled()
        started = time.monotonic()
        try:
            html, final_url, status, subresources = self.fetcher._render(
                self._browser, url, cancel, started, hook
            )
        except (FetchError, AuditCancelled):
            raise
        except Exception as error:
            log.warning("Błąd renderowania %s", url, exc_info=error)
            raise FetchError(
                FetchErrorKind.BROWSER,
                f"Nie udało się wyrenderować strony w przeglądarce ({type(error).__name__}).",
                url=url,
            ) from None
        return self.fetcher._result(url, html, final_url, status, subresources, started)
