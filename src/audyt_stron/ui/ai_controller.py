"""Etapy 21–22: usługi AI aplikacji i stan analiz AI audytów.

``AIServices`` łączy rejestr providerów, klucze w Windows Credential Manager i domyślny model
(QSettings: tylko ``provider_id`` i ``model_id`` – nigdy klucz). ``AIController`` prowadzi analizy
AI w tle (``AnalysisRunner``), pamięta ich stan dla widoków (Oczekuje, Generowanie, Gotowa, Nie
skonfigurowano, Błąd, Brak środków, Anulowano) i zapisuje wynik w historii obok audytu.

Zasady:

* analiza powstaje zawsze z zapisanego wyniku audytu – „Ponów analizę AI” nie uruchamia
  crawlera, Lighthouse, axe-core, analizy SEO/Technical/UX ani scoringu,
* wybór AI jest zamrożony w chwili zlecenia; zmiana ustawień w trakcie nie wpływa na zadanie,
* jeden audyt = jeden provider; brak automatycznego przełączenia na innego providera,
* nieudana ponowna próba nie usuwa wcześniejszej gotowej analizy (zastępuje ją tylko nowa
  gotowa analiza albo – gdy analizy jeszcze nie było – zapis statusu błędu),
* otwarcie historii tylko odczytuje zapisaną analizę – nigdy jej nie generuje ponownie.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSettings, Signal

from audyt_stron.core.ai.analysis import (
    AUDIT_SCOPE,
    AIAnalysisRecord,
    AIAnalysisStatus,
    comparison_scope,
)
from audyt_stron.core.ai.credentials import (
    ISOLATED_CREDENTIALS_ENV,
    CredentialManagerSource,
    KeyStatus,
    use_isolated_store,
)
from audyt_stron.core.ai.errors import AIModelUnavailableError, AINotConfiguredError
from audyt_stron.core.ai.models import AISelection
from audyt_stron.core.ai.presentation import ACTION_SETTINGS
from audyt_stron.core.ai.registry import ProviderRegistry, UnknownProviderError
from audyt_stron.core.ai.storage import load_record, save_record
from audyt_stron.core.ai.workflow import error_record
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.ui.ai_runner import AIRuntime, AnalysisJob, AnalysisRunner, ConnectionTester
from audyt_stron.ui.formatting import format_full_datetime

log = logging.getLogger(__name__)

SETTINGS_PROVIDER = "ai/default_provider"
SETTINGS_MODEL = "ai/default_model"


def isolate_test_credentials(*, self_test: bool, scenario: str = "") -> bool:
    """Wersja 2.8.0: autotest (``--self-test``) i testy wydania
    (``AUDYT_STRON_PUBLIC_ISOLATED_CREDENTIALS=1``) nigdy nie używają prawdziwych kluczy AI (płatne
    zapytania) – pusty magazyn w pamięci. Tylko scenariusz autotestu „klucze” sprawdza
    Credential Manager (na unikalnym wpisie testowym)."""
    requested = os.environ.get(ISOLATED_CREDENTIALS_ENV, "").strip() == "1"
    if requested or (self_test and scenario != "klucze"):
        use_isolated_store()
        return True
    return False


class AIServices:
    """Konfiguracja AI: providerzy, klucze (Credential Manager) i domyślny model."""

    def __init__(
        self,
        settings: QSettings | None,
        *,
        runtime: AIRuntime | None = None,
        credentials: CredentialManagerSource | None = None,
    ) -> None:
        self.settings = settings
        self.runtime = runtime or AIRuntime()
        self.credentials = credentials or CredentialManagerSource()

    def __repr__(self) -> str:
        return f"AIServices(credentials={self.credentials!r})"

    @property
    def registry(self) -> ProviderRegistry:
        return self.runtime.registry

    def options(self) -> tuple[AISelection, ...]:
        """Wszystkie modele wszystkich providerów (lista wyboru modelu)."""
        return tuple(
            self.registry.selection(spec.provider_id, model.model_id)
            for spec in self.registry.providers
            for model in spec.models
        )

    def selection(self, provider_id: str, model_id: str) -> AISelection:
        return self.registry.selection(provider_id, model_id)

    def default_selection(self) -> AISelection:
        """Domyślny model z ustawień; nieznany albo brak zapisu → domyślny model rejestru."""
        provider_id = self._setting(SETTINGS_PROVIDER)
        model_id = self._setting(SETTINGS_MODEL)
        if provider_id:
            try:
                return self.registry.selection(provider_id, model_id or None)
            except (UnknownProviderError, AIModelUnavailableError, ValueError):
                log.warning("Nieznany domyślny model AI w ustawieniach – użyto domyślnego")
        return self.registry.selection()

    def set_default(self, selection: AISelection) -> None:
        """Zapisuje domyślny model (``provider_id`` + ``model_id``) – bez żadnych sekretów."""
        if self.settings is None:
            return
        self.settings.setValue(SETTINGS_PROVIDER, selection.provider_id)
        self.settings.setValue(SETTINGS_MODEL, selection.model_id)
        self.settings.sync()
        log.info("Domyślny model AI: %s", selection.label)

    def _setting(self, name: str) -> str:
        if self.settings is None:
            return ""
        value = self.settings.value(name, "")
        return value if isinstance(value, str) else ""

    def account_name(self, provider_id: str) -> str:
        return self.registry.get(provider_id).account_name

    def key_status(self, provider_id: str) -> KeyStatus:
        return self.credentials.status(provider_id)

    def has_key(self, provider_id: str) -> bool:
        return self.key_status(provider_id).configured


@dataclass(frozen=True)
class AIState:
    """Stan analizy AI jednego audytu (i zakresu) do wyświetlenia w interfejsie."""

    status: AIAnalysisStatus
    selection: AISelection | None = None
    title: str = ""
    message: str = ""
    action: str = ""  # "settings" – przejście do Ustawień → AI i API
    record: AIAnalysisRecord | None = None  # ostatnia próba (także nieudana)
    analysis: AIAnalysisRecord | None = None  # ostatnia gotowa analiza (podgląd, raporty)

    @property
    def active(self) -> bool:
        return self.status in (AIAnalysisStatus.PENDING, AIAnalysisStatus.RUNNING)


def _key(audit_id: str, scope: str) -> tuple[str, str]:
    return audit_id, scope


def state_from_record(
    record: AIAnalysisRecord, analysis: AIAnalysisRecord | None = None
) -> AIState:
    ready = record if record.ready else analysis
    if record.ready:
        title = "Analiza AI gotowa"
        message = (
            f"{record.selection.label} · {format_full_datetime(record.generated_at)}. "
            "Interpretacja zapisanych wyników audytu – nie zmienia ocen ani priorytetów."
        )
        return AIState(record.status, record.selection, title, message, "", record, ready)
    return AIState(
        record.status,
        record.selection,
        record.error_title or record.status.label,
        record.error_message,
        record.error_action,
        record,
        ready,
    )


class AIController(QObject):
    """Analizy AI audytów: zlecanie, anulowanie, stan, zapis w historii."""

    changed = Signal(str, str)  # audit_id, scope
    finished = Signal(object)  # AIAnalysisRecord (każdy status)

    def __init__(
        self,
        services: AIServices,
        history: HistoryRepository | None,
        notify: Callable[[str, str], None] = lambda message, level: None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.services = services
        self.history = history
        self.notify = notify
        self.runner = AnalysisRunner(services.credentials, services.runtime, self)
        self.runner.started.connect(self._on_started)
        self.runner.finished.connect(self._on_finished)
        self.tester = ConnectionTester(services.credentials, services.runtime, self)
        self._states: dict[tuple[str, str], AIState] = {}

    # --- stan ------------------------------------------------------------------------------

    def state(self, audit_id: str, scope: str = AUDIT_SCOPE) -> AIState:
        """Stan analizy; zapis z historii jest tylko odczytywany (bez generowania)."""
        key = _key(audit_id, scope)
        state = self._states.get(key)
        if state is not None:
            return state
        record = load_record(self.history, audit_id, scope)
        if record is None:
            return AIState(AIAnalysisStatus.DISABLED, title="Brak analizy AI")
        state = state_from_record(record)
        self._states[key] = state
        return state

    def analysis_record(self, audit_id: str, scope: str = AUDIT_SCOPE) -> AIAnalysisRecord | None:
        """Ostatnia gotowa analiza (do podglądu i raportów)."""
        return self.state(audit_id, scope).analysis

    def forget(self, audit_ids: Iterable[str]) -> None:
        """Usuwa z pamięci stan audytów usuniętych z historii."""
        removed = set(audit_ids)
        for key in [key for key in self._states if key[0] in removed]:
            del self._states[key]

    # --- zlecanie ----------------------------------------------------------------------------

    def disable(self, audit_id: str, scope: str = AUDIT_SCOPE) -> None:
        """Audyt uruchomiony z opcją „Bez analizy AI”."""
        self._set(audit_id, scope, AIState(AIAnalysisStatus.DISABLED, title="Bez analizy AI"))

    def request(
        self,
        snapshot: AuditSnapshot,
        selection: AISelection,
        *,
        comparison: ComparisonResult | None = None,
        secrets: tuple[str, ...] = (),
    ) -> AIState:
        """Zleca analizę zapisanego wyniku; wybór AI jest już zamrożony (``AISelection``)."""
        scope = (
            comparison_scope(comparison.before.audit_id)
            if comparison is not None
            else (AUDIT_SCOPE)
        )
        previous = self.state(snapshot.audit_id, scope)
        if previous.active:
            return previous
        if not self.services.has_key(selection.provider_id):
            # Brak klucza: bez zapytania (i bez kosztów), bez przełączania providera.
            log.info("Analiza AI %s: brak klucza %s", snapshot.audit_id, selection.provider_id)
            record = error_record(
                snapshot,
                selection,
                AINotConfiguredError(selection.provider_id, "brak klucza API"),
                comparison=comparison,
                registry=self.services.registry,
            )
            if previous.analysis is None:
                self._save(record)
            self._set(snapshot.audit_id, scope, state_from_record(record, previous.analysis))
            self._announce(record)
            self.finished.emit(record)
            return self.state(snapshot.audit_id, scope)
        job = AnalysisJob(snapshot, selection, scope, comparison, secrets)
        state = AIState(
            AIAnalysisStatus.PENDING,
            selection,
            "Analiza AI oczekuje",
            f"{selection.label} – analiza rozpocznie się po zakończeniu poprzedniej.",
            "",
            previous.record,
            previous.analysis,
        )
        self._set(snapshot.audit_id, scope, state)
        self.runner.submit(job)
        return self.state(snapshot.audit_id, scope)

    def cancel(self, audit_id: str, scope: str = AUDIT_SCOPE) -> bool:
        return self.runner.cancel(audit_id, scope)

    @property
    def busy(self) -> bool:
        return self.runner.busy

    def shutdown(self) -> None:
        self.runner.shutdown()
        self.tester.shutdown()

    def running_threads(self) -> int:
        return self.runner.running_threads() + self.tester.running_threads()

    # --- zdarzenia wątku -----------------------------------------------------------------------

    def _set(self, audit_id: str, scope: str, state: AIState) -> None:
        self._states[_key(audit_id, scope)] = state
        self.changed.emit(audit_id, scope)

    def _on_started(self, job: object) -> None:
        if not isinstance(job, AnalysisJob):
            return
        previous = self.state(job.audit_id, job.scope)
        self._set(
            job.audit_id,
            job.scope,
            AIState(
                AIAnalysisStatus.RUNNING,
                job.selection,
                "Generowanie analizy AI",
                "Model interpretuje zapisane wyniki audytu – zwykle trwa to kilkadziesiąt sekund. "
                "W tym czasie możesz korzystać z aplikacji.",
                "",
                previous.record,
                previous.analysis,
            ),
        )

    def _on_finished(self, job: object, record: object) -> None:
        if not isinstance(job, AnalysisJob) or not isinstance(record, AIAnalysisRecord):
            return
        previous = self._states.get(_key(job.audit_id, job.scope))
        kept = previous.analysis if previous is not None else None
        if record.ready or kept is None:
            self._save(record)
        self._set(job.audit_id, job.scope, state_from_record(record, kept))
        self._announce(record)
        self.finished.emit(record)

    def _save(self, record: AIAnalysisRecord) -> None:
        if self.history is None:
            return
        try:
            save_record(self.history, record)
        except HistoryError as error:
            # Np. audyt częściowy (niezapisany w historii) – analiza zostaje w tej sesji.
            log.info("Analiza AI %s nie została zapisana w historii: %s", record.audit_id, error)

    def _announce(self, record: AIAnalysisRecord) -> None:
        status = record.status
        if record.ready:
            self.notify(f"Analiza AI gotowa – {record.selection.label}.", "success")
        elif status is AIAnalysisStatus.CANCELLED:
            self.notify("Analizę AI anulowano. Wyniki audytu pozostają dostępne.", "info")
        elif status is AIAnalysisStatus.NO_BALANCE:
            self.notify(f"{record.error_title} {record.error_message}", "error")
        elif status is AIAnalysisStatus.NOT_CONFIGURED or record.error_action == ACTION_SETTINGS:
            self.notify(f"{record.error_title}: {record.error_message}", "warning")
        else:
            self.notify(f"{record.error_title}: {record.error_message}", "warning")
