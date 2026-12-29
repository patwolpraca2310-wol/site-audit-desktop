"""Etap 18: eksport PDF – ten sam raport HTML wydrukowany przez Chromium bez okna.

Przebieg: HTML → Chromium (``ChromeInstance``: proces w obiekcie zadania Windows z
``KILL_ON_JOB_CLOSE`` i osobnym profilem tymczasowym) → Chrome DevTools Protocol
(``core/reporting/cdp.py``, bez Playwright i bez Node.js) → ``Page.printToPDF`` (A4,
marginesy, nagłówek i stopka z numeracją stron, zakładki z nagłówków, klikalne linki).

* JavaScript strony jest wyłączony, a wszystkie żądania sieciowe zablokowane (raport i tak nie
  ma zasobów zewnętrznych) – PDF powstaje bez internetu,
* każde oczekiwanie na Chromium co 0,2 s sprawdza anulowanie i termin całej operacji, więc
  anulowanie i limit czasu działają natychmiast także w trakcie drukowania,
* po każdym wyniku (sukces, błąd, anulowanie, limit czasu) całe drzewo procesów Chromium jest
  kończone, a profil usuwany po zakończeniu procesów – nie zostają procesy ani pliki tymczasowe.
"""

from __future__ import annotations

import base64
import binascii
import logging
import shutil
import time
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.perf.lighthouse import ChromeInstance, LighthouseError
from audyt_stron.core.perf.processes import pid_alive
from audyt_stron.core.perf.tools import INSTALL_CHROMIUM, find_chromium
from audyt_stron.core.reporting.builder import format_date
from audyt_stron.core.reporting.cdp import CdpError, CdpSession, CdpTimeout, page_websocket
from audyt_stron.core.reporting.html import e
from audyt_stron.core.reporting.models import ReportDocument, ReportError
from audyt_stron.core.reporting.sales_models import SalesReportDocument

log = logging.getLogger(__name__)

PDF_TIMEOUT_S = 120.0
CHROME_START_TIMEOUT_S = 30.0
LOAD_WAIT_S = 10.0  # zdarzenie „load” dokumentu (obrazy data:, układ) przed drukiem
_MM = 1 / 25.4  # cale na milimetr (CDP przyjmuje wymiary w calach)
PDF_PAGE = {"paperWidth": 210 * _MM, "paperHeight": 297 * _MM}  # A4
PDF_MARGINS = {
    "marginTop": 18 * _MM,
    "marginBottom": 20 * _MM,
    "marginLeft": 14 * _MM,
    "marginRight": 14 * _MM,
}
#: Druk do PDF nie potrzebuje procesu GPU – bez niego szczyt pamięci Chromium spada o ok. 20%.
#: Raport jest drukowany z treści lokalnej (bez skryptów i bez zasobów zewnętrznych), więc Chromium
#: nie potrzebuje sieci: martwy proxy i brak własnego DNS blokują każde połączenie nawet wtedy,
#: gdyby raport zawierał niezablokowane żądanie (trzecia warstwa obok setBlockedURLs i CSP).
PDF_CHROME_FLAGS = (
    "--disable-gpu",
    "--proxy-server=http://127.0.0.1:9",
    "--proxy-bypass-list=<-loopback>",
    "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
    "--disable-quic",
)
_TEMPLATE_STYLE = (
    "font-family:'Segoe UI',Arial,sans-serif;font-size:8px;color:#697088;width:100%;"
    "padding:0 14mm;display:flex;justify-content:space-between;gap:12px;"
)


def pdf_problem() -> str | None:
    """Komunikat, gdy eksport PDF nie jest dostępny (brak przeglądarki Chromium)."""
    if find_chromium() is None:
        return (
            "Eksport PDF i podgląd wymagają przeglądarki Chromium – raport HTML działa bez niej. "
            + INSTALL_CHROMIUM
        )
    return None


def remove_profile(profile: Path, pids: Iterable[int], timeout_s: float = 5.0) -> bool:
    """Usuwa profil Chromium dopiero po zakończeniu wszystkich procesów z obiektu zadania.

    Po przerwaniu (anulowanie, limit czasu) procesy potomne kończą się asynchronicznie i przez
    chwilę blokują katalog profilu – samo ``rmtree`` zostawiłoby pusty katalog w ``%TEMP%``.
    """
    deadline = time.monotonic() + timeout_s
    pending = set(pids)
    while pending and time.monotonic() < deadline:
        pending = {pid for pid in pending if pid_alive(pid)}
        if pending:
            time.sleep(0.1)
    while profile.exists():
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            break
        if time.monotonic() > deadline:
            log.warning("Nie udało się usunąć profilu Chromium: %s", profile)
            return False
        time.sleep(0.2)
    return True


def _templates(owner: str, title: str, site_name: str, finished_at: datetime) -> tuple[str, str]:
    site = site_name if len(site_name) <= 70 else site_name[:69] + "…"
    owner = owner if len(owner) <= 70 else owner[:69] + "…"
    header = f'<div style="{_TEMPLATE_STYLE}"><span>{e(owner)}</span><span>{e(title)}</span></div>'
    footer = (
        f'<div style="{_TEMPLATE_STYLE}"><span>{e(site)} · {e(format_date(finished_at))}'
        '</span><span>Strona <span class="pageNumber"></span> z '
        '<span class="totalPages"></span></span></div>'
    )
    return header, footer


def page_templates(document: ReportDocument) -> tuple[str, str]:
    """Nagłówek i stopka stron PDF (teksty escapowane – szablony to HTML)."""
    meta = document.meta
    owner = document.settings.branding.company_name or meta.client_name or "Audytowanie Stron"
    return _templates(owner, meta.title, meta.site_name, meta.finished_at)


def sales_page_templates(document: SalesReportDocument) -> tuple[str, str]:
    """Nagłówek i stopka raportu sprzedażowego – ten sam układ co w pełnym raporcie."""
    meta = document.meta
    owner = document.company_name or meta.client_name or "Audytowanie Stron"
    return _templates(owner, meta.title, meta.site_name, meta.finished_at)


def _is_load(event: dict[str, Any]) -> bool:
    params = event.get("params")
    return (
        event.get("method") == "Page.lifecycleEvent"
        and isinstance(params, dict)
        and params.get("name") == "load"
    )


class PdfRenderer:
    """Drukuje HTML do PDF w Chromium. Jedna instancja Chromium na jedno wywołanie."""

    def __init__(
        self,
        chrome: str | Sequence[str] | None = None,
        *,
        timeout_s: float = PDF_TIMEOUT_S,
        start_timeout_s: float = CHROME_START_TIMEOUT_S,
    ) -> None:
        self.chrome = chrome  # polecenie Chromium (domyślnie Chromium z Playwright/zmiennych)
        self.timeout_s = timeout_s
        self.start_timeout_s = start_timeout_s
        self.pids: set[int] = set()  # procesy uruchomione podczas renderowania (diagnostyka)
        self.profiles: list[Path] = []  # profile tymczasowe Chromium (usuwane po każdym PDF)

    def render(
        self,
        html: str,
        *,
        header: str = "<div></div>",
        footer: str = "<div></div>",
        cancel: CancelToken | None = None,
    ) -> bytes:
        executable = self.chrome or find_chromium()
        if executable is None:
            raise ReportError(pdf_problem() or "Brak przeglądarki Chromium.")
        if cancel is not None:
            cancel.raise_if_cancelled()
        base = [executable] if isinstance(executable, str) else list(executable)
        started = time.monotonic()
        deadline = started + self.timeout_s
        try:
            chrome = ChromeInstance(
                [*base, *PDF_CHROME_FLAGS],
                cancel=cancel,
                start_timeout_s=min(self.start_timeout_s, self.timeout_s),
                name="Chromium (PDF raportu)",
                profile_prefix="audyt-pdf-chrome-",
            )
        except LighthouseError as error:
            if time.monotonic() >= deadline:
                raise ReportError(self._timeout_message()) from None
            raise ReportError(f"Nie udało się uruchomić Chromium: {error}") from None
        except OSError as error:
            log.warning("Chromium dla PDF nie wystartował", exc_info=error)
            raise ReportError(
                "Nie udało się uruchomić przeglądarki Chromium do eksportu PDF "
                f"({type(error).__name__})."
            ) from None
        self.profiles.append(chrome.profile)
        try:
            self.pids |= chrome.known_pids()
            pdf = self._print(chrome.port, html, header, footer, cancel, deadline)
        except AuditCancelled:
            log.info("Generowanie PDF anulowane")
            raise
        except CdpTimeout:
            raise ReportError(self._timeout_message()) from None
        except (CdpError, OSError, ValueError, KeyError, binascii.Error) as error:
            log.warning("Chromium nie wygenerował PDF", exc_info=error)
            raise ReportError(f"Chromium nie wygenerował PDF ({type(error).__name__}).") from None
        finally:
            self.pids |= chrome.known_pids()
            chrome.process.terminate()  # całe drzewo procesów (obiekt zadania)
            remove_profile(chrome.profile, self.pids)
        if not pdf.startswith(b"%PDF"):
            raise ReportError("Chromium zwrócił niepoprawny plik PDF.")
        log.info("PDF raportu: %d B w %.2f s", len(pdf), time.monotonic() - started)
        return pdf

    def _timeout_message(self) -> str:
        return f"PDF nie powstał w ciągu {self.timeout_s:g} s – generowanie przerwano."

    @staticmethod
    def _print(
        port: int,
        html: str,
        header: str,
        footer: str,
        cancel: CancelToken | None,
        deadline: float,
    ) -> bytes:
        url = page_websocket(port, cancel=cancel, deadline=deadline)
        with CdpSession(url, cancel=cancel, deadline=deadline) as cdp:
            cdp.call("Page.enable")
            cdp.call("Page.setLifecycleEventsEnabled", {"enabled": True})
            cdp.call("Emulation.setScriptExecutionDisabled", {"value": True})
            cdp.call("Network.enable")
            cdp.call("Network.setBlockedURLs", {"urls": ["*"]})
            frame = cdp.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
            cdp.events.clear()  # zdarzenia pustej karty nie mogą udawać „load” raportu
            cdp.call("Page.setDocumentContent", {"frameId": frame, "html": html})
            if not cdp.wait_for(_is_load, LOAD_WAIT_S):
                log.warning("Brak zdarzenia load raportu w %g s – druk mimo to", LOAD_WAIT_S)
            result = cdp.call(
                "Page.printToPDF",
                {
                    **PDF_PAGE,
                    **PDF_MARGINS,
                    "printBackground": True,
                    "displayHeaderFooter": True,
                    "headerTemplate": header,
                    "footerTemplate": footer,
                    "preferCSSPageSize": False,
                    "generateDocumentOutline": True,
                    "generateTaggedPDF": True,
                },
            )
        return base64.b64decode(result["data"], validate=True)
