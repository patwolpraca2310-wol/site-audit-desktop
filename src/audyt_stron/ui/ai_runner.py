"""Etapy 21–22: zadania AI w tle (QThread) – analiza zapisanego audytu i test połączenia.

Wątek roboczy nigdy nie uruchamia audytu: dostaje gotowy snapshot (i ewentualnie gotowe
porównanie) oraz zamrożony ``AISelection``. Każdy wynik – także nieoczekiwany błąd – wraca jako
rekord ze statusem, więc awaria AI nie przerywa pracy aplikacji. Anulowanie przerywa trwające
zapytanie HTTP (``CancelToken``). Zasady wątków jak w ``ReportRunner``: ``quit`` przez
DirectConnection, ``shutdown()`` przed zamknięciem okna.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from audyt_stron.core.ai.analysis import AIAnalysisRecord
from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.errors import AICancelledError
from audyt_stron.core.ai.http import Transport
from audyt_stron.core.ai.models import AISelection, ConnectionCheck, ProviderStatus
from audyt_stron.core.ai.registry import ProviderRegistry, default_registry
from audyt_stron.core.ai.secrets import CredentialSource
from audyt_stron.core.ai.workflow import error_record, run_analysis
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AIRuntime:
    """Wspólna konfiguracja wywołań AI (testy podstawiają lokalny transport)."""

    registry: ProviderRegistry = field(default_factory=default_registry)
    transport: Transport | None = None
    timeouts: AITimeouts | None = None
    retry: RetryPolicy | None = None
    base_urls: Mapping[str, str] = field(default_factory=dict)

    def base_url(self, provider_id: str) -> str:
        return self.base_urls.get(provider_id, "")


@dataclass(frozen=True)
class AnalysisJob:
    """Zlecenie analizy: zapisany audyt (albo porównanie) i wybór AI zamrożony przy starcie."""

    snapshot: AuditSnapshot
    selection: AISelection
    scope: str
    comparison: ComparisonResult | None = None
    secrets: tuple[str, ...] = field(default=(), repr=False)

    @property
    def audit_id(self) -> str:
        return self.snapshot.audit_id


class _AnalysisWorker(QObject):
    finished = Signal(object)  # AIAnalysisRecord

    def __init__(
        self,
        job: AnalysisJob,
        credentials: CredentialSource,
        runtime: AIRuntime,
        cancel: CancelToken,
    ) -> None:
        super().__init__()
        self._job = job
        self._credentials = credentials
        self._runtime = runtime
        self._cancel = cancel

    @Slot()
    def run(self) -> None:
        job, runtime = self._job, self._runtime
        try:
            record = run_analysis(
                job.snapshot,
                job.selection,
                self._credentials,
                comparison=job.comparison,
                secrets=job.secrets,
                registry=runtime.registry,
                transport=runtime.transport,
                timeouts=runtime.timeouts,
                retry=runtime.retry,
                base_url=runtime.base_url(job.selection.provider_id),
                cancel=self._cancel,
            )
        except Exception as error:  # szczegóły w dzienniku; użytkownik dostaje status „Błąd”
            log.exception("Nieoczekiwany błąd analizy AI audytu %s", job.audit_id)
            record = error_record(
                job.snapshot,
                job.selection,
                error,
                comparison=job.comparison,
                registry=runtime.registry,
            )
        self.finished.emit(record)


class AnalysisRunner(QObject):
    """Jedna analiza AI naraz; kolejne zlecenia czekają w kolejce (status „Oczekuje”)."""

    started = Signal(object)  # AnalysisJob
    finished = Signal(object, object)  # AnalysisJob, AIAnalysisRecord

    def __init__(
        self,
        credentials: CredentialSource,
        runtime: AIRuntime,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.credentials = credentials
        self.runtime = runtime
        self._queue: list[AnalysisJob] = []
        self._job: AnalysisJob | None = None
        self._cancel: CancelToken | None = None
        self._threads: dict[QThread, _AnalysisWorker] = {}

    @property
    def busy(self) -> bool:
        return self._job is not None

    @property
    def job(self) -> AnalysisJob | None:
        return self._job

    def queued(self) -> tuple[AnalysisJob, ...]:
        return tuple(self._queue)

    def submit(self, job: AnalysisJob) -> bool:
        """Uruchamia zlecenie albo dopisuje je do kolejki (zwraca ``True`` przy starcie)."""
        self._queue = [item for item in self._queue if not _same_target(item, job)]
        if self.busy:
            self._queue.append(job)
            return False
        self._start(job)
        return True

    def cancel(self, audit_id: str, scope: str) -> bool:
        """Anuluje trwającą albo oczekującą analizę tego audytu i zakresu."""
        for item in self._queue:
            if item.audit_id == audit_id and item.scope == scope:
                self._queue.remove(item)
                record = error_record(
                    item.snapshot,
                    item.selection,
                    AICancelledError(item.selection.provider_id, "anulowano przed startem"),
                    comparison=item.comparison,
                    registry=self.runtime.registry,
                )
                self.finished.emit(item, record)
                return True
        job = self._job
        if job is not None and job.audit_id == audit_id and job.scope == scope:
            if self._cancel is not None and not self._cancel.cancelled:
                log.info("Anulowanie analizy AI audytu %s na prośbę użytkownika", audit_id)
                self._cancel.cancel()
            return True
        return False

    def shutdown(self, timeout_ms: int = 15000) -> None:
        self._queue.clear()
        if self._cancel is not None:
            self._cancel.cancel()
        for thread in list(self._threads):
            if thread.isRunning() and not thread.wait(timeout_ms):
                log.warning("Wątek analizy AI nie zakończył się w %d ms", timeout_ms)

    def running_threads(self) -> int:
        return sum(1 for thread in self._threads if thread.isRunning())

    def _start(self, job: AnalysisJob) -> None:
        self._job = job
        self._cancel = CancelToken()
        thread = QThread(self)
        thread.setObjectName("ai-analysis-worker")
        worker = _AnalysisWorker(job, self.credentials, self.runtime, self._cancel)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_finished)
        worker.finished.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._threads[thread] = worker
        log.info("Start analizy AI audytu %s (%s)", job.audit_id, job.selection.label)
        thread.start()
        self.started.emit(job)

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            thread.wait(2000)
            self._threads.pop(thread, None)

    def _on_finished(self, record: object) -> None:
        job = self._job
        self._job = None
        self._cancel = None
        if job is not None and isinstance(record, AIAnalysisRecord):
            self.finished.emit(job, record)
        if self._queue:
            self._start(self._queue.pop(0))


def _same_target(first: AnalysisJob, second: AnalysisJob) -> bool:
    return first.audit_id == second.audit_id and first.scope == second.scope


# --- test połączenia (Ustawienia → AI i API) ---------------------------------------------------


class _ConnectionWorker(QObject):
    finished = Signal(object)  # ConnectionCheck
    cancelled = Signal()

    def __init__(
        self,
        selection: AISelection,
        credentials: CredentialSource,
        runtime: AIRuntime,
        cancel: CancelToken,
        probe: bool,
    ) -> None:
        super().__init__()
        self._selection = selection
        self._credentials = credentials
        self._runtime = runtime
        self._cancel = cancel
        self._probe = probe

    @Slot()
    def run(self) -> None:
        selection, runtime = self._selection, self._runtime
        try:
            provider = runtime.registry.create(
                selection,
                self._credentials,
                transport=runtime.transport,
                timeouts=runtime.timeouts,
                retry=runtime.retry,
                base_url=runtime.base_url(selection.provider_id),
            )
            check = provider.test_connection(cancel=self._cancel, probe_generation=self._probe)
        except AICancelledError:
            self.cancelled.emit()
            return
        except Exception:
            log.exception("Nieoczekiwany błąd testu połączenia AI %s", selection.provider_id)
            check = ConnectionCheck(
                selection.provider_id,
                selection.model_id,
                ProviderStatus.UNKNOWN_ERROR,
                "Test połączenia nie powiódł się. Szczegóły zapisano w dzienniku aplikacji.",
            )
        self.finished.emit(check)


class ConnectionTester(QObject):
    """Test połączenia jednego providera naraz (klucz, model, saldo – bez generowania)."""

    finished = Signal(str, object)  # provider_id, ConnectionCheck
    cancelled = Signal(str)  # provider_id

    def __init__(
        self,
        credentials: CredentialSource,
        runtime: AIRuntime,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.credentials = credentials
        self.runtime = runtime
        self._provider_id = ""
        self._cancel: CancelToken | None = None
        self._threads: dict[QThread, _ConnectionWorker] = {}

    @property
    def busy(self) -> bool:
        return bool(self._provider_id)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def start(self, selection: AISelection, *, probe: bool = False) -> bool:
        if self.busy:
            return False
        self._provider_id = selection.provider_id
        self._cancel = CancelToken()
        thread = QThread(self)
        thread.setObjectName("ai-connection-test")
        worker = _ConnectionWorker(selection, self.credentials, self.runtime, self._cancel, probe)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_finished)
        worker.cancelled.connect(self._on_cancelled)
        for signal in (worker.finished, worker.cancelled):
            signal.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._threads[thread] = worker
        log.info("Test połączenia AI: %s", selection.label)
        thread.start()
        return True

    def cancel(self) -> None:
        if self._cancel is not None and not self._cancel.cancelled:
            self._cancel.cancel()

    def shutdown(self, timeout_ms: int = 15000) -> None:
        self.cancel()
        for thread in list(self._threads):
            if thread.isRunning() and not thread.wait(timeout_ms):
                log.warning("Wątek testu połączenia AI nie zakończył się w %d ms", timeout_ms)

    def running_threads(self) -> int:
        return sum(1 for thread in self._threads if thread.isRunning())

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            thread.wait(2000)
            self._threads.pop(thread, None)

    def _finish(self) -> str:
        provider_id = self._provider_id
        self._provider_id = ""
        self._cancel = None
        return provider_id

    def _on_finished(self, check: object) -> None:
        provider_id = self._finish()
        if isinstance(check, ConnectionCheck):
            self.finished.emit(provider_id, check)

    def _on_cancelled(self) -> None:
        self.cancelled.emit(self._finish())
