"""Wspólna hierarchia błędów warstwy AI (Etap 20).

Każdy błąd niesie identyfikator providera, bezpieczny komunikat dla użytkownika (po polsku),
opcjonalny kod providera i status HTTP – nigdy klucz API, nagłówki ani treść zapytania. Opis
zwrócony przez providera (``detail``) jest przed zapisaniem oczyszczany z sekretów i skracany.

Typ błędu wyznacza stan providera (``ProviderStatus``) i to, czy wolno go automatycznie ponowić.
Brak środków (``AIInsufficientBalanceError``) nigdy nie jest ponawiany ani obchodzony zmianą
providera – interfejs (Etap 22) pokaże „Doładuj API AI!” i „Brak środków na koncie <provider>.”.
"""

from __future__ import annotations

from typing import ClassVar

from audyt_stron.core.ai.models import ProviderStatus
from audyt_stron.core.cancellation import AuditCancelled


class AIError(Exception):
    """Błąd wywołania AI bez sekretów. ``str(error)`` to bezpieczny komunikat dla użytkownika."""

    status: ClassVar[ProviderStatus] = ProviderStatus.UNKNOWN_ERROR
    default_retryable: ClassVar[bool] = False

    def __init__(
        self,
        provider_id: str,
        message: str,
        *,
        code: str = "",
        http_status: int | None = None,
        detail: str = "",
        retryable: bool | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.message = message
        self.provider_code = code
        self.http_status = http_status
        self.detail = detail  # oczyszczony opis providera – do dziennika, nie do UI
        self.retryable = self.default_retryable if retryable is None else retryable
        self.retry_after_s = retry_after_s

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(provider_id={self.provider_id!r}, "
            f"code={self.provider_code!r}, http_status={self.http_status!r})"
        )


class AINotConfiguredError(AIError):
    """Brak klucza API albo niepoprawna konfiguracja providera (wykryte lokalnie)."""

    status = ProviderStatus.NOT_CONFIGURED


class AIAuthenticationError(AIError):
    """Nieprawidłowy, wygasły, zablokowany klucz albo brak uprawnień (401/403)."""

    status = ProviderStatus.INVALID_KEY


class AIInsufficientBalanceError(AIError):
    """Brak środków / wymagane rozliczenie (402, wyczerpany Prepay, wyłączone rozliczenia)."""

    status = ProviderStatus.NO_BALANCE
    #: Tytuł komunikatu w interfejsie (Etap 22); treść: ``str(error)``.
    TITLE: ClassVar[str] = "Doładuj API AI!"


class AIRateLimitError(AIError):
    """Limit zapytań (429). Chwilowy limit można ponowić, wyczerpanej kwoty dziennej – nie."""

    status = ProviderStatus.RATE_LIMITED
    default_retryable = True


class AITimeoutError(AIError):
    """Przekroczony czas połączenia, odpowiedzi albo całego zadania – bez ponawiania."""

    status = ProviderStatus.NETWORK_ERROR


class AINetworkError(AIError):
    """Błąd sieci. Ponawiany tylko chwilowy reset połączenia (``retryable=True``)."""

    status = ProviderStatus.NETWORK_ERROR


class AIProviderUnavailableError(AIError):
    """Usługa providera chwilowo niedostępna (wybrane 5xx, przeciążenie)."""

    status = ProviderStatus.UNAVAILABLE
    default_retryable = True


class AIModelUnavailableError(AIError):
    """Model nie istnieje, został wycofany albo nie jest dostępny dla klucza."""

    status = ProviderStatus.MODEL_UNAVAILABLE


class AIInvalidRequestError(AIError):
    """Zapytanie odrzucone jako niepoprawne (400/422) albo niezgodne z możliwościami modelu."""

    status = ProviderStatus.UNKNOWN_ERROR


class AIInvalidResponseError(AIError):
    """Odpowiedź niezgodna z oczekiwanym formatem (np. niepoprawny JSON, pusta, zablokowana)."""

    status = ProviderStatus.UNKNOWN_ERROR


class AICancelledError(AIError, AuditCancelled):
    """Wywołanie przerwane przez użytkownika – także ``AuditCancelled`` dla istniejących wątków."""

    status = ProviderStatus.UNKNOWN_ERROR


def status_for(error: BaseException) -> ProviderStatus:
    """Stan providera dla błędu (Etap 22: ikona i opis w ustawieniach)."""
    return error.status if isinstance(error, AIError) else ProviderStatus.UNKNOWN_ERROR
