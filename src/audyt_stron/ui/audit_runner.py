"""Uruchamianie audytu w tle: wątek roboczy (QThread), sygnały postępu, wyniku i błędu.

Interfejs nie wykonuje analizy – przekazuje zlecenie do ``core.runner.run_audit`` w osobnym
wątku i dostaje wyniki sygnałami (w wątku GUI), więc okno pozostaje responsywne.

Etap 24: opcjonalny krok ``finalize`` (np. snapshot i zapis w historii) wykonuje się w tym samym
wątku roboczym po udanym audycie; jego wynik odbiera się w wątku GUI przez ``take_prepared``.
Bez ``finalize`` zachowanie jest takie jak wcześniej.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.crawl.models import CrawlProgress
from audyt_stron.core.models import AuditRequest
from audyt_stron.core.net.models import FetchError
from audyt_stron.core.runner import AuditOutcome, run_audit

log = logging.getLogger(__name__)

UNEXPECTED_ERROR = (
    "Wystąpił nieoczekiwany błąd podczas audytu. Szczegóły techniczne zapisano w pliku "
    "dziennika (Ustawienia → Dane aplikacji)."
)
AuditFunction = Callable[..., AuditOutcome]
FinalizeFunction = Callable[[AuditRequest, object], object]


class _AuditWorker(QObject):
    """Wykonuje jedno zlecenie w wątku roboczym; wynik przekazuje sygnałem."""

    progress = Signal(object)
    finished = Signal(object, object)  # wynik audytu, wynik ``finalize`` (albo None)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        request: AuditRequest,
        cancel: CancelToken,
        audit: AuditFunction,
        finalize: FinalizeFunction | None = None,
    ) -> None:
        super().__init__()
        self._request = request
        self._cancel = cancel
        self._audit = audit
        self._finalize = finalize

    @Slot()
    def run(self) -> None:
        try:
            result = self._audit(self._request, cancel=self._cancel, on_progress=self._report)
        except AuditCancelled:
            self.cancelled.emit()
        except FetchError as error:
            log.info("Audyt nieudany (%s): %s", error.kind.value, error.message)
            self.failed.emit(error.message)
        except Exception:  # traceback trafia do dziennika, użytkownik dostaje zwykły komunikat
            log.exception("Nieoczekiwany błąd audytu %s", self._request.kind.value)
            self.failed.emit(UNEXPECTED_ERROR)
        else:
            self.finished.emit(result, self._prepare(result))

    def _prepare(self, result: object) -> object:
        """Domknięcie wyniku poza wątkiem GUI; błąd nie unieważnia gotowego audytu."""
        if self._finalize is None:
            return None
        try:
            return self._finalize(self._request, result)
        except Exception:
            log.exception("Nie udało się domknąć wyniku audytu w wątku roboczym")
            return None

    def _report(self, progress: CrawlProgress) -> None:
        self.progress.emit(progress)


class AuditRunner(QObject):
    """Stan zadania audytu: jedno zlecenie naraz, anulowanie i bezpieczne zamknięcie.

    Przed usunięciem obiektu (zamknięcie okna) należy wywołać ``shutdown()`` – anuluje
    zadanie i czeka na zakończenie wątku roboczego.
    """

    started = Signal(object)  # AuditRequest
    progress = Signal(object)  # CrawlProgress
    finished = Signal(object, object)  # AuditRequest, PageAudit | SiteAudit
    failed = Signal(object, str)  # AuditRequest, komunikat dla użytkownika
    cancelled = Signal(object)  # AuditRequest

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        audit: AuditFunction = run_audit,
        finalize: FinalizeFunction | None = None,
    ) -> None:
        super().__init__(parent)
        self._audit = audit
        self.finalize = finalize
        self._prepared: tuple[AuditRequest, object] | None = None
        # Wątki do czasu ich zakończenia (także te, które właśnie kończą pracę po wyniku).
        self._threads: dict[QThread, _AuditWorker] = {}
        self._cancel: CancelToken | None = None
        self._request: AuditRequest | None = None
        self._started_at = 0.0

    @property
    def busy(self) -> bool:
        return self._request is not None

    @property
    def request(self) -> AuditRequest | None:
        return self._request

    @property
    def cancelling(self) -> bool:
        return self._cancel is not None and self._cancel.cancelled

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self._started_at if self.busy else 0.0

    def start(self, request: AuditRequest) -> bool:
        """Uruchamia audyt; zwraca False, gdy inny audyt jeszcze trwa."""
        if self.busy:
            return False
        self._request = request
        self._cancel = CancelToken()
        self._started_at = time.monotonic()
        thread = QThread(self)  # rodzic Qt: obiekt nie zniknie, zanim wątek się zakończy
        thread.setObjectName("audit-worker")
        self._prepared = None
        worker = _AuditWorker(request, self._cancel, self._audit, self.finalize)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        for signal in (worker.finished, worker.failed, worker.cancelled):
            # Bezpośrednio z wątku roboczego (quit() jest bezpieczne wątkowo): zamknięcie okna
            # czeka w wait() i nie przetwarza w tym czasie kolejki zdarzeń wątku GUI.
            signal.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        # Worker należy do Pythona – zwalnia go usunięcie referencji w _on_thread_finished
        # (bez deleteLater, które zwolniłoby go drugi raz). Slot zamiast lambdy z ``self``:
        # lambda tworzyłaby cykl referencji, a GC mógłby wtedy zwolnić obiekt z innego wątku.
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._threads[thread] = worker
        log.info("Start zadania audytu (%s)", request.kind.value)
        thread.start()
        self.started.emit(request)
        return True

    def cancel(self) -> None:
        if self._cancel is not None and not self._cancel.cancelled:
            log.info("Anulowanie audytu na prośbę użytkownika")
            self._cancel.cancel()

    def shutdown(self, timeout_ms: int = 8000) -> None:
        """Przy zamykaniu programu: anuluje zadanie i czeka na zakończenie wątków."""
        self.cancel()
        deadline = time.monotonic() + timeout_ms / 1000
        for thread in list(self._threads):
            remaining = max(0, round((deadline - time.monotonic()) * 1000))
            if thread.isRunning() and not thread.wait(remaining):
                log.warning("Wątek audytu nie zakończył się w %d ms", timeout_ms)

    def running_threads(self) -> int:
        """Liczba wątków roboczych, które jeszcze działają (diagnostyka i testy)."""
        return sum(1 for thread in self._threads if thread.isRunning())

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            # Sygnał finished pada tuż przed faktycznym końcem wątku – krótkie wait()
            # gwarantuje, że QThread nie zostanie zniszczony, gdy wątek jeszcze działa.
            thread.wait(2000)
            self._threads.pop(thread, None)

    # --- sygnały z wątku roboczego (dostarczane w wątku GUI) ------------------------------

    def _finish(self) -> AuditRequest | None:
        request = self._request
        self._request = None
        self._cancel = None
        return request

    def _on_progress(self, progress: object) -> None:
        if self.busy:
            self.progress.emit(progress)

    def _on_finished(self, result: object, prepared: object) -> None:
        request = self._finish()
        log.info("Zadanie audytu zakończone")
        if request is not None and prepared is not None:
            self._prepared = (request, prepared)
        self.finished.emit(request, result)

    def take_prepared(self, request: object) -> object | None:
        """Wynik ``finalize`` dla właśnie zakończonego zlecenia (jednorazowo)."""
        prepared = self._prepared
        if prepared is None or prepared[0] is not request:
            return None
        self._prepared = None
        return prepared[1]

    def _on_failed(self, message: str) -> None:
        self.failed.emit(self._finish(), message)

    def _on_cancelled(self) -> None:
        log.info("Zadanie audytu anulowane")
        self.cancelled.emit(self._finish())
