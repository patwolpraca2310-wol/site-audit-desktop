"""„Pobierz kod” w trybie „Kod HTML”: pobranie kodu strony w tle z możliwością anulowania.

Wersja 2.8.0. Wątek roboczy korzysta z ``AuditService.fetch_source`` – tego samego
``HTTPFetcher``/``BrowserFetcher``, ochrony SSRF, limitu rozmiaru (5 MB) i limitu czasu co audyt
adresu URL. Pobrany kod trafia tylko do edytora formularza (nie do historii).
Zasady wątków jak w ``ReportRunner``: ``quit`` przez DirectConnection, bez lambd z ``self``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.models import AuditOptions
from audyt_stron.core.net.models import FetchError

log = logging.getLogger(__name__)

UNEXPECTED_ERROR = (
    "Nie udało się pobrać kodu strony. Szczegóły techniczne zapisano w dzienniku aplikacji."
)
ServiceFactory = Callable[[AuditOptions], AuditService]


@dataclass(frozen=True)
class SourceFetchJob:
    url: str
    render: bool = False  # True – kod po wyrenderowaniu JavaScript (przeglądarka)
    timeout_s: int = AuditOptions.timeout_s


class _SourceFetchWorker(QObject):
    finished = Signal(object)  # PageSource
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self, job: SourceFetchJob, cancel: CancelToken, service_factory: ServiceFactory
    ) -> None:
        super().__init__()
        self._job = job
        self._cancel = cancel
        self._service_factory = service_factory

    @Slot()
    def run(self) -> None:
        try:
            service = self._service_factory(AuditOptions(timeout_s=self._job.timeout_s))
            source = service.fetch_source(
                self._job.url, render=self._job.render, cancel=self._cancel
            )
        except AuditCancelled:
            self.cancelled.emit()
        except FetchError as error:
            log.info("Pobieranie kodu strony nieudane: %s", error.message)
            self.failed.emit(error.message)
        except Exception:  # traceback trafia do dziennika, użytkownik dostaje zwykły komunikat
            log.exception("Nieoczekiwany błąd pobierania kodu strony")
            self.failed.emit(UNEXPECTED_ERROR)
        else:
            if self._cancel.cancelled:
                self.cancelled.emit()  # anulowano tuż po pobraniu – wynik jest pomijany
            else:
                self.finished.emit(source)


class SourceFetchRunner(QObject):
    """Jedno pobranie naraz; przed usunięciem obiektu wywołaj ``shutdown()``."""

    started = Signal(object)  # SourceFetchJob
    finished = Signal(object, object)  # SourceFetchJob, PageSource
    failed = Signal(object, str)  # SourceFetchJob, komunikat
    cancelled = Signal(object)  # SourceFetchJob

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        service_factory: ServiceFactory = AuditService.create,
    ) -> None:
        super().__init__(parent)
        self.service_factory = service_factory
        self._threads: dict[QThread, _SourceFetchWorker] = {}
        self._cancel: CancelToken | None = None
        self._job: SourceFetchJob | None = None
        self._worker: _SourceFetchWorker | None = None

    @property
    def busy(self) -> bool:
        return self._job is not None

    def start(self, job: SourceFetchJob) -> bool:
        if self.busy:
            return False
        self._job = job
        self._cancel = CancelToken()
        thread = QThread(self)
        thread.setObjectName("source-fetch-worker")
        worker = _SourceFetchWorker(job, self._cancel, self.service_factory)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        for signal in (worker.finished, worker.failed, worker.cancelled):
            signal.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._threads[thread] = worker
        self._worker = worker
        log.info("Pobieranie kodu strony (renderowanie: %s)", "tak" if job.render else "nie")
        thread.start()
        self.started.emit(job)
        return True

    def cancel(self) -> None:
        if self._cancel is not None and not self._cancel.cancelled:
            log.info("Anulowanie pobierania kodu strony na prośbę użytkownika")
            self._cancel.cancel()
            # Interfejs dostaje odpowiedź od razu: wątek kończy się w tle (np. czekając na
            # nagłówki serwera najwyżej do limitu czasu), a jego wynik jest pomijany.
            self.cancelled.emit(self._finish())

    def shutdown(self, timeout_ms: int = 15000) -> None:
        self.cancel()
        for thread in list(self._threads):
            if thread.isRunning() and not thread.wait(timeout_ms):
                log.warning("Wątek pobierania kodu nie zakończył się w %d ms", timeout_ms)

    def running_threads(self) -> int:
        return sum(1 for thread in self._threads if thread.isRunning())

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            thread.wait(2000)
            self._threads.pop(thread, None)

    def _finish(self) -> SourceFetchJob | None:
        job = self._job
        self._job = None
        self._cancel = None
        self._worker = None
        return job

    def _current(self) -> bool:
        """Sygnał pochodzi z bieżącego pobrania (nie z wątku już anulowanego)."""
        return self._worker is not None and self.sender() is self._worker

    def _on_finished(self, source: object) -> None:
        if self._current():
            self.finished.emit(self._finish(), source)

    def _on_failed(self, message: str) -> None:
        if self._current():
            self.failed.emit(self._finish(), message)

    def _on_cancelled(self) -> None:
        if self._current():
            self.cancelled.emit(self._finish())
