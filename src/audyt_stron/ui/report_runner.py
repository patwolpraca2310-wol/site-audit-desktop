"""Generowanie raportów w tle: wątek roboczy (QThread), etapy, wynik, błąd i anulowanie.

Interfejs nie buduje raportu – przekazuje zlecenie (``ReportJob``) do wątku roboczego, który
wczytuje dane źródła, tworzy ``ReportDocument``, HTML i (na życzenie) PDF w Chromium. Okno
pozostaje responsywne, a anulowanie przerywa także drukowanie PDF (Chromium jest zamykany).
Zasady wątków jak w ``AuditRunner``: ``quit`` przez DirectConnection, bez lambd z ``self``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.reporting import (
    PdfRenderer,
    ReportError,
    ReportOutput,
    ReportRequest,
    ReportSettings,
    ReportSource,
    generate_report,
    prepare_request,
    write_atomic,
)

log = logging.getLogger(__name__)

UNEXPECTED_ERROR = (
    "Nie udało się wygenerować raportu. Szczegóły techniczne zapisano w dzienniku aplikacji."
)
RendererFactory = Callable[[], PdfRenderer]


class ReportAction(Enum):
    DOCUMENT = "document"  # tylko dokument (wykresy w aplikacji)
    PREVIEW = "preview"  # dokument, HTML i PDF w pamięci – okno podglądu
    HTML = "html"  # zapis raportu HTML
    PDF = "pdf"  # zapis raportu PDF

    @property
    def needs_pdf(self) -> bool:
        return self in (ReportAction.PREVIEW, ReportAction.PDF)


@dataclass(frozen=True)
class ReportJob:
    action: ReportAction
    source: ReportSource
    settings: ReportSettings
    path: Path | None = None


@dataclass(frozen=True)
class ReportJobResult:
    job: ReportJob
    request: ReportRequest
    output: ReportOutput
    path: Path | None = None


def run_job(
    job: ReportJob,
    history: HistoryRepository | None,
    *,
    cancel: CancelToken | None = None,
    renderer: PdfRenderer | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> ReportJobResult:
    """Wykonuje zlecenie w bieżącym wątku (worker Qt albo test)."""
    request = prepare_request(job.source, job.settings, history)
    output = generate_report(
        request, pdf=job.action.needs_pdf, renderer=renderer, cancel=cancel, on_stage=on_stage
    )
    path: Path | None = None
    if job.action in (ReportAction.HTML, ReportAction.PDF):
        if job.path is None:
            raise ReportError("Nie wybrano pliku docelowego.")
        if cancel is not None:
            cancel.raise_if_cancelled()
        if on_stage is not None:
            on_stage("Zapisywanie pliku…")
        data = output.html.encode("utf-8") if job.action is ReportAction.HTML else output.pdf
        write_atomic(job.path, data or b"")
        path = job.path
    return ReportJobResult(job, request, output, path)


class _ReportWorker(QObject):
    stage = Signal(str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        job: ReportJob,
        history: HistoryRepository | None,
        cancel: CancelToken,
        renderer_factory: RendererFactory,
    ) -> None:
        super().__init__()
        self._job = job
        self._history = history
        self._cancel = cancel
        self._renderer_factory = renderer_factory

    @Slot()
    def run(self) -> None:
        try:
            renderer = self._renderer_factory() if self._job.action.needs_pdf else None
            result = run_job(
                self._job,
                self._history,
                cancel=self._cancel,
                renderer=renderer,
                on_stage=self._report_stage,
            )
        except AuditCancelled:
            self.cancelled.emit()
        except (ReportError, HistoryError) as error:
            log.info("Raport nieudany: %s", error)
            self.failed.emit(str(error))
        except Exception:  # traceback trafia do dziennika, użytkownik dostaje zwykły komunikat
            log.exception("Nieoczekiwany błąd generowania raportu (%s)", self._job.action.value)
            self.failed.emit(UNEXPECTED_ERROR)
        else:
            self.finished.emit(result)

    def _report_stage(self, text: str) -> None:
        self.stage.emit(text)


class ReportRunner(QObject):
    """Jedno zlecenie raportu naraz; przed usunięciem obiektu wywołaj ``shutdown()``."""

    started = Signal(object)  # ReportJob
    stage = Signal(str)
    finished = Signal(object)  # ReportJobResult
    failed = Signal(object, str)  # ReportJob, komunikat
    cancelled = Signal(object)  # ReportJob

    def __init__(
        self,
        history: HistoryRepository | None,
        parent: QObject | None = None,
        *,
        renderer_factory: RendererFactory = PdfRenderer,
    ) -> None:
        super().__init__(parent)
        self.history = history
        self.renderer_factory = renderer_factory
        self._threads: dict[QThread, _ReportWorker] = {}
        self._cancel: CancelToken | None = None
        self._job: ReportJob | None = None

    @property
    def busy(self) -> bool:
        return self._job is not None

    @property
    def job(self) -> ReportJob | None:
        return self._job

    def start(self, job: ReportJob) -> bool:
        if self.busy:
            return False
        self._job = job
        self._cancel = CancelToken()
        thread = QThread(self)
        thread.setObjectName("report-worker")
        worker = _ReportWorker(job, self.history, self._cancel, self.renderer_factory)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.stage.connect(self._on_stage)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        for signal in (worker.finished, worker.failed, worker.cancelled):
            signal.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._threads[thread] = worker
        log.info("Start zadania raportu (%s)", job.action.value)
        thread.start()
        self.started.emit(job)
        return True

    def cancel(self) -> None:
        if self._cancel is not None and not self._cancel.cancelled:
            log.info("Anulowanie raportu na prośbę użytkownika")
            self._cancel.cancel()

    def shutdown(self, timeout_ms: int = 15000) -> None:
        self.cancel()
        for thread in list(self._threads):
            if thread.isRunning() and not thread.wait(timeout_ms):
                log.warning("Wątek raportu nie zakończył się w %d ms", timeout_ms)

    def running_threads(self) -> int:
        return sum(1 for thread in self._threads if thread.isRunning())

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            thread.wait(2000)
            self._threads.pop(thread, None)

    def _finish(self) -> ReportJob | None:
        job = self._job
        self._job = None
        self._cancel = None
        return job

    def _on_stage(self, text: str) -> None:
        if self.busy:
            self.stage.emit(text)

    def _on_finished(self, result: object) -> None:
        self._finish()
        self.finished.emit(result)

    def _on_failed(self, message: str) -> None:
        self.failed.emit(self._finish(), message)

    def _on_cancelled(self) -> None:
        self.cancelled.emit(self._finish())
