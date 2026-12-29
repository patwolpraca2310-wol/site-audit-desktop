"""Sesja AI jednego zadania (audytu): JEDEN AUDYT = JEDEN PROVIDER AI (Etap 20).

``AISession`` dostaje wybór (``AISelection``) i klucz w chwili startu zadania i trzyma dokładnie
jednego providera do końca. Zmiana domyślnego providera w ustawieniach nie wpływa na trwające
zadanie, a błąd (także brak środków) wraca do wywołującego bez przełączenia na innego providera
– inny provider wymaga nowej sesji uruchomionej przez użytkownika.
"""

from __future__ import annotations

import logging
import threading

from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.http import Transport
from audyt_stron.core.ai.models import AIRequest, AIResponse, AISelection, TokenUsage
from audyt_stron.core.ai.provider import AIProvider
from audyt_stron.core.ai.registry import ProviderRegistry, default_registry
from audyt_stron.core.ai.secrets import APIKey, CredentialSource
from audyt_stron.core.cancellation import CancelToken

log = logging.getLogger(__name__)


class AISession:
    def __init__(self, provider: AIProvider) -> None:
        self._provider = provider
        self._selection = provider.selection()  # zamrożony wybór tego zadania
        self._usage = TokenUsage()
        self._calls = 0
        self._lock = threading.Lock()

    @classmethod
    def start(
        cls,
        selection: AISelection,
        credentials: APIKey | CredentialSource | None,
        *,
        registry: ProviderRegistry | None = None,
        transport: Transport | None = None,
        timeouts: AITimeouts | None = None,
        retry: RetryPolicy | None = None,
        base_url: str = "",
    ) -> AISession:
        """Sesja dla wybranego providera; klucz jest pobierany raz – przy starcie zadania."""
        provider = (registry or default_registry()).create(
            selection,
            credentials,
            transport=transport,
            timeouts=timeouts,
            retry=retry,
            base_url=base_url,
        )
        provider.validate_configuration()
        log.info("Sesja AI: %s", selection.label)
        return cls(provider)

    @property
    def selection(self) -> AISelection:
        return self._selection

    @property
    def usage(self) -> TokenUsage:
        """Suma zużycia tokenów sesji (pod przyszłe koszty i statystyki – bez cennika)."""
        return self._usage

    @property
    def calls(self) -> int:
        return self._calls

    def generate(self, request: AIRequest, *, cancel: CancelToken | None = None) -> AIResponse:
        """Wywołanie wyłącznie providera sesji – błędy przechodzą bez zmian (brak fallbacku)."""
        response = self._provider.generate(request, cancel=cancel)
        with self._lock:
            self._calls += 1
            self._usage = self._usage + response.usage
        return response
