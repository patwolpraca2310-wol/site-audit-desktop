"""Wspólny przebieg raportu dla interfejsu i testów: dokument → HTML → (opcjonalnie) PDF.

Generowanie korzysta wyłącznie z przekazanych danych (snapshot, gotowe porównanie, metadane
historii) – nie uruchamia crawlera, Lighthouse, axe-core, renderowania UX, scoringu ani
porównania. Pliki są zapisywane atomowo (``*.part`` → docelowa nazwa), więc przerwany eksport
nie zostawia niepełnego raportu ani plików tymczasowych.

Raport sprzedażowy (Etap 19) idzie tą samą drogą: ``ReportDocument`` → ``SalesReportDocument``
→ HTML sprzedażowy → ten sam ``PdfRenderer`` (Chromium) → PDF.

Interpretacja AI (Etap 21) jest wczytywana z historii (albo z bieżącej sesji) jako gotowy rekord –
eksport raportu nigdy nie wysyła zapytania do AI i nie pyta o model.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from audyt_stron.core.ai.analysis import AIAnalysisRecord
from audyt_stron.core.ai.storage import load_comparison_record, load_record
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.comparison import compare_snapshots
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot, HistoryFilters, SnapshotSummary
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.perf.pagespeed import api_key_from_environment
from audyt_stron.core.reporting.builder import build_report
from audyt_stron.core.reporting.html import render_html
from audyt_stron.core.reporting.models import (
    ReportDocument,
    ReportError,
    ReportSettings,
    ReportType,
)
from audyt_stron.core.reporting.pdf import PdfRenderer, page_templates, sales_page_templates
from audyt_stron.core.reporting.sales import build_sales_report, sales_base_settings
from audyt_stron.core.reporting.sales_html import render_sales_html
from audyt_stron.core.reporting.sales_models import SalesReportDocument

_UNSAFE_FILE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


class SourceKind(Enum):
    CURRENT = "current"  # audyt ukończony w tej sesji (ten sam snapshot, który trafił do historii)
    HISTORY = "history"  # zapisany audyt z historii
    COMPARISON = "comparison"  # porównanie dwóch zapisanych audytów


@dataclass(frozen=True)
class ReportSource:
    """Wybór użytkownika w sekcji Raporty – zamieniany na ``ReportRequest`` w wątku roboczym."""

    kind: SourceKind
    snapshot: AuditSnapshot | None = None
    audit_id: str = ""
    before_id: str = ""
    after_id: str = ""
    comparison: ComparisonResult | None = None  # gotowy wynik z widoku Porównania
    secrets: tuple[str, ...] = field(default=(), repr=False)
    ai: AIAnalysisRecord | None = None  # analiza AI bieżącej sesji (np. audyt niezapisany)


@dataclass(frozen=True)
class ReportRequest:
    """Źródło raportu: snapshot (bieżący lub historyczny) i opcjonalnie gotowe porównanie."""

    snapshot: AuditSnapshot
    settings: ReportSettings = field(default_factory=ReportSettings)
    comparison: ComparisonResult | None = None
    history: tuple[SnapshotSummary, ...] = ()
    secrets: tuple[str, ...] = field(default=(), repr=False)
    historical: bool = False
    ai: AIAnalysisRecord | None = None  # zapisana analiza AI (sekcja „Interpretacja AI”)


@dataclass(frozen=True)
class ReportTimings:
    document_ms: float = 0.0
    html_ms: float = 0.0
    pdf_ms: float = 0.0


@dataclass(frozen=True)
class ReportOutput:
    document: ReportDocument
    html: str
    pdf: bytes | None
    timings: ReportTimings
    path: Path | None = None
    sales: SalesReportDocument | None = None  # raport sprzedażowy (z tego samego dokumentu)

    @property
    def html_bytes(self) -> int:
        return len(self.html.encode("utf-8"))

    @property
    def pdf_bytes(self) -> int:
        return len(self.pdf) if self.pdf is not None else 0

    @property
    def title(self) -> str:
        meta = self.sales.meta if self.sales is not None else self.document.meta
        return f"{meta.title} – {meta.site_name}"


def _history_context(
    snapshot: AuditSnapshot, history: HistoryRepository | None
) -> tuple[SnapshotSummary, ...]:
    """Wcześniejsze audyty tej samej grupy – wyłącznie lekkie metadane (bez payloadów)."""
    if history is None:
        return ()
    group = snapshot.domain or snapshot.site_name or snapshot.target
    return history.list(HistoryFilters(domain=group, audit_kind=snapshot.audit_kind))


def prepare_request(
    source: ReportSource, settings: ReportSettings, history: HistoryRepository | None = None
) -> ReportRequest:
    """Wczytuje dane wybranego źródła. Porównanie jest liczone tylko wtedy, gdy nie przyszło
    gotowe (wybór pary w sekcji Raporty) – nigdy podczas samego renderowania raportu."""
    secrets = known_secrets(source.secrets)
    if source.kind is SourceKind.CURRENT:
        if source.snapshot is None:
            raise ReportError("Brak ukończonego audytu w tej sesji – wybierz audyt z historii.")
        snapshot = source.snapshot
        ai = source.ai if source.ai is not None else load_record(history, snapshot.audit_id)
        return ReportRequest(
            snapshot,
            settings,
            history=_history_context(snapshot, history),
            secrets=secrets,
            ai=ai,
        )
    if history is None:
        raise ReportError("Historia audytów jest niedostępna.")
    if source.kind is SourceKind.HISTORY:
        loaded = history.get(source.audit_id)
        if loaded is None:
            raise ReportError("Nie znaleziono audytu w historii.")
        return ReportRequest(
            loaded,
            settings,
            history=_history_context(loaded, history),
            secrets=secrets,
            historical=True,
            ai=load_record(history, loaded.audit_id),
        )
    comparison = source.comparison
    if (
        comparison is None
        or comparison.before.audit_id != source.before_id
        or comparison.after.audit_id != source.after_id
    ):
        if not source.before_id or not source.after_id or source.before_id == source.after_id:
            raise ReportError("Wybierz dwa różne audyty do porównania.")
        before, after = history.get(source.before_id), history.get(source.after_id)
        if before is None or after is None:
            raise ReportError("Nie znaleziono jednego z porównywanych audytów.")
        comparison = compare_snapshots(before, after)
    return ReportRequest(
        comparison.after,
        settings,
        comparison=comparison,
        history=_history_context(comparison.after, history),
        secrets=secrets,
        historical=True,
        ai=load_comparison_record(history, comparison.before.audit_id, comparison.after.audit_id),
    )


def known_secrets(extra: Iterable[str] = ()) -> tuple[str, ...]:
    """Sekrety, które nie mogą trafić do raportu: klucz PageSpeed ze środowiska i podane."""
    values = [api_key_from_environment(), *extra]
    return tuple(value for value in values if value)


def is_sales(request: ReportRequest) -> bool:
    return request.settings.report_type is ReportType.SALES


def build_document(request: ReportRequest) -> ReportDocument:
    settings = sales_base_settings(request.settings) if is_sales(request) else request.settings
    return build_report(
        request.snapshot,
        settings,
        comparison=request.comparison,
        history=request.history,
        secrets=request.secrets,
        historical=request.historical,
        ai=request.ai,
    )


def build_sales_document(
    request: ReportRequest, document: ReportDocument | None = None
) -> SalesReportDocument:
    """Raport sprzedażowy: transformacja gotowego ``ReportDocument`` (bez nowych obliczeń)."""
    base = document if document is not None else build_document(request)
    return build_sales_report(base, secrets=request.secrets, historical=request.historical)


def generate_report(
    request: ReportRequest,
    *,
    pdf: bool = False,
    renderer: PdfRenderer | None = None,
    cancel: CancelToken | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> ReportOutput:
    """Buduje dokument i HTML, a na życzenie także PDF (w wątku wywołującym)."""

    def stage(text: str) -> None:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if on_stage is not None:
            on_stage(text)

    stage("Przygotowanie danych raportu…")
    started = time.perf_counter()
    document = build_document(request)
    sales = build_sales_document(request, document) if is_sales(request) else None
    document_ms = (time.perf_counter() - started) * 1000
    stage("Renderowanie HTML…")
    started = time.perf_counter()
    html = render_sales_html(sales) if sales is not None else render_html(document)
    html_ms = (time.perf_counter() - started) * 1000
    pdf_bytes: bytes | None = None
    pdf_ms = 0.0
    if pdf:
        stage("Generowanie PDF w Chromium…")
        started = time.perf_counter()
        header, footer = (
            sales_page_templates(sales) if sales is not None else page_templates(document)
        )
        pdf_bytes = (renderer or PdfRenderer()).render(
            html, header=header, footer=footer, cancel=cancel
        )
        pdf_ms = (time.perf_counter() - started) * 1000
    return ReportOutput(
        document, html, pdf_bytes, ReportTimings(document_ms, html_ms, pdf_ms), sales=sales
    )


def write_atomic(path: Path, data: bytes) -> None:
    """Zapis bez pozostawiania niepełnego pliku: najpierw ``*.part``, potem zamiana nazwy."""
    temporary = path.with_name(path.name + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(data)
        os.replace(temporary, path)
    except OSError as error:
        raise ReportError(f"Nie udało się zapisać pliku {path.name}: {error.strerror}") from None
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def report_file_name(
    site_name: str,
    finished_at: datetime,
    extension: str,
    *,
    comparison: bool = False,
    sales: bool = False,
) -> str:
    """Nazwa pliku raportu: ``raport-<witryna>-<data>.<rozszerzenie>`` (bez znaków zakazanych);
    raport sprzedażowy: ``raport-sprzedazowy-…`` (porównanie: ``raport-sprzedazowy-porownanie-…``).
    """
    prefix = "porownanie" if comparison else "raport"
    if sales:
        prefix = "raport-sprzedazowy" + ("-porownanie" if comparison else "")
    site = _UNSAFE_FILE.sub("-", site_name).strip(" .-")[:60] or "audyt"
    return f"{prefix}-{site}-{finished_at:%Y-%m-%d}.{extension.lstrip('.')}"


def suggested_file_name(document: ReportDocument | SalesReportDocument, extension: str) -> str:
    if isinstance(document, SalesReportDocument):
        meta = document.meta
        return report_file_name(
            meta.site_name, meta.finished_at, extension, comparison=meta.comparison, sales=True
        )
    report = document.meta
    return report_file_name(
        report.site_name,
        report.finished_at,
        extension,
        comparison=report.kind.value == "comparison",
    )
