"""Etap 22: komunikaty błędów AI dla użytkownika – jeden słownik dla całej aplikacji.

Każdy komunikat wskazuje providera, którego dotyczy (nigdy innego – nie ma automatycznego
przełączenia). Brak środków ma obowiązkowy tytuł „Doładuj API AI!”. Komunikaty nie zawierają
kluczy, nagłówków ani treści zapytań – tylko nazwę providera i bezpieczny opis.
"""

from __future__ import annotations

from dataclasses import dataclass

from audyt_stron.core.ai.analysis import AIAnalysisStatus
from audyt_stron.core.ai.errors import (
    AIAuthenticationError,
    AICancelledError,
    AIError,
    AIInsufficientBalanceError,
    AIInvalidRequestError,
    AIInvalidResponseError,
    AIModelUnavailableError,
    AINetworkError,
    AINotConfiguredError,
    AIProviderUnavailableError,
    AIRateLimitError,
    AITimeoutError,
)
from audyt_stron.core.ai.models import ConnectionCheck, ProviderStatus

#: Akcja sugerowana w oknie błędu.
ACTION_SETTINGS = "settings"  # „Ustawienia → AI i API”
ACTION_RETRY = "retry"  # „Ponów analizę AI”
ACTION_NONE = ""


@dataclass(frozen=True)
class AIErrorMessage:
    title: str
    message: str
    status: AIAnalysisStatus
    action: str = ACTION_NONE
    code: str = ""


def missing_key_message(account_name: str) -> AIErrorMessage:
    return AIErrorMessage(
        "Skonfiguruj klucz API",
        f"Brak zapisanego klucza API {account_name}. Zapisz klucz w Ustawieniach → AI i API.",
        AIAnalysisStatus.NOT_CONFIGURED,
        ACTION_SETTINGS,
        "not_configured",
    )


def error_message(error: BaseException, account_name: str) -> AIErrorMessage:
    """Komunikat dla błędu AI konkretnego providera (bez sugestii użycia innego providera)."""
    code = error.provider_code if isinstance(error, AIError) else type(error).__name__
    name = account_name
    if isinstance(error, AINotConfiguredError):
        return missing_key_message(name)
    if isinstance(error, AICancelledError):
        return AIErrorMessage(
            "Analizę AI anulowano",
            "Analiza AI została przerwana. Wyniki audytu pozostają dostępne.",
            AIAnalysisStatus.CANCELLED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AIInsufficientBalanceError):
        return AIErrorMessage(
            AIInsufficientBalanceError.TITLE,
            f"Brak środków na koncie {name}. Doładuj saldo providera i spróbuj ponownie.",
            AIAnalysisStatus.NO_BALANCE,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AIAuthenticationError):
        return AIErrorMessage(
            "Klucz API jest nieprawidłowy",
            f"{name} odrzucił zapisany klucz API (nieprawidłowy, wygasły albo bez uprawnień). "
            "Sprawdź klucz w Ustawieniach → AI i API.",
            AIAnalysisStatus.FAILED,
            ACTION_SETTINGS,
            code,
        )
    if isinstance(error, AIRateLimitError):
        return AIErrorMessage(
            "Limit API chwilowo osiągnięty",
            f"{name} ograniczył liczbę zapytań. Spróbuj ponownie za chwilę."
            + (" Wyczerpano dzienny limit konta." if not error.retryable else ""),
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AIProviderUnavailableError):
        return AIErrorMessage(
            "Usługa AI chwilowo niedostępna",
            f"Usługa {name} jest chwilowo niedostępna. Spróbuj ponownie później.",
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AITimeoutError):
        return AIErrorMessage(
            "Brak odpowiedzi API AI",
            f"{name} nie odpowiedział w wyznaczonym czasie. Spróbuj ponownie później.",
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AINetworkError):
        return AIErrorMessage(
            "Brak połączenia z API AI",
            f"Nie udało się połączyć z {name}. Sprawdź połączenie z internetem i spróbuj ponownie.",
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AIModelUnavailableError):
        return AIErrorMessage(
            "Model AI niedostępny",
            f"Wybrany model jest niedostępny w {name}. Wybierz model w Ustawieniach → AI i API.",
            AIAnalysisStatus.FAILED,
            ACTION_SETTINGS,
            code,
        )
    if isinstance(error, AIInvalidResponseError):
        return AIErrorMessage(
            "Nieprawidłowa odpowiedź AI",
            f"{name} zwrócił odpowiedź niezgodną z oczekiwanym formatem – analiza nie została "
            "zapisana. Wyniki audytu pozostają bez zmian; możesz ponowić analizę.",
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    if isinstance(error, AIInvalidRequestError):
        return AIErrorMessage(
            "Zapytanie AI odrzucone",
            f"{name} odrzucił zapytanie analizy. Wyniki audytu pozostają bez zmian.",
            AIAnalysisStatus.FAILED,
            ACTION_RETRY,
            code,
        )
    return AIErrorMessage(
        "Błąd analizy AI",
        f"Analiza AI ({name}) nie powiodła się. Wyniki audytu pozostają bez zmian.",
        AIAnalysisStatus.FAILED,
        ACTION_RETRY,
        code,
    )


# --- test połączenia (Ustawienia → AI i API) ---------------------------------------------------

#: Komunikat salda Gemini: API nie udostępnia stanu środków – zweryfikuje je pierwsze użycie.
GEMINI_BALANCE_NOTE = "Klucz i model działają. Saldo zostanie zweryfikowane podczas użycia API."
BALANCE_AVAILABLE = "Środki dostępne"
BALANCE_MISSING = "Brak środków"


@dataclass(frozen=True)
class ConnectionMessage:
    """Wynik testu połączenia dla użytkownika: tytuł, opis, informacja o saldzie i ton."""

    title: str
    message: str
    balance: str = ""
    tone: str = ""  # "positive" | "warning" | "negative"


def connection_message(check: ConnectionCheck, account_name: str) -> ConnectionMessage:
    """Komunikat testu połączenia konkretnego providera (bez sugestii innego providera)."""
    name = account_name
    status = check.status
    if status is ProviderStatus.READY:
        if "saldo" in check.checked:
            return ConnectionMessage(
                "Połączenie działa", check.message, BALANCE_AVAILABLE, "positive"
            )
        return ConnectionMessage("Połączenie działa", GEMINI_BALANCE_NOTE, "", "positive")
    if status is ProviderStatus.NO_BALANCE:
        return ConnectionMessage(
            AIInsufficientBalanceError.TITLE,
            f"Brak środków na koncie {name}. Doładuj saldo providera i spróbuj ponownie.",
            BALANCE_MISSING,
            "negative",
        )
    if status is ProviderStatus.NOT_CONFIGURED:
        message = missing_key_message(name)
        return ConnectionMessage(
            message.title, f"Brak zapisanego klucza API {name}.", "", "warning"
        )
    titles = {
        ProviderStatus.INVALID_KEY: (
            "Klucz API jest nieprawidłowy",
            f"{name} odrzucił zapisany klucz API. Sprawdź albo zmień klucz.",
        ),
        ProviderStatus.RATE_LIMITED: (
            "Limit API chwilowo osiągnięty",
            f"{name} ograniczył liczbę zapytań. Spróbuj ponownie za chwilę.",
        ),
        ProviderStatus.UNAVAILABLE: (
            "Usługa AI chwilowo niedostępna",
            f"Usługa {name} jest chwilowo niedostępna. Spróbuj ponownie później.",
        ),
        ProviderStatus.NETWORK_ERROR: (
            "Brak połączenia z API AI",
            f"Nie udało się połączyć z {name}. Sprawdź połączenie z internetem.",
        ),
        ProviderStatus.MODEL_UNAVAILABLE: (
            "Model AI niedostępny",
            f"Wybrany model jest niedostępny w {name}.",
        ),
    }
    title, message = titles.get(
        status, ("Błąd testu połączenia", f"Test połączenia z {name} nie powiódł się.")
    )
    return ConnectionMessage(title, message, "", "negative")
