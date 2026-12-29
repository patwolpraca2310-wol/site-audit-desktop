"""Modele warstwy AI niezależne od providera (Etap 20): wybór, zapytanie, odpowiedź, możliwości.

Wszystkie modele są niemutowalne i nie zawierają sekretów – klucz API istnieje wyłącznie w
``APIKey`` (``core/ai/secrets.py``) i trafia tylko do nagłówka zapytania HTTP.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any

#: Wersja rekordu ``AISelection`` (zapis przy audycie w przyszłych etapach).
AI_SELECTION_VERSION = 1
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SECRET_KEY = re.compile(r"(?i)key|token|secret|authori[sz]ation|password|passwd|cookie|bearer")


class ProviderStatus(Enum):
    """Stan providera dla ustawień (Etap 22) – wynik ``test_connection`` albo ostatniego błędu."""

    NOT_CONFIGURED = "not_configured"
    READY = "ready"
    INVALID_KEY = "invalid_key"
    NO_BALANCE = "no_balance"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    MODEL_UNAVAILABLE = "model_unavailable"
    NETWORK_ERROR = "network_error"
    UNKNOWN_ERROR = "unknown_error"

    @property
    def label(self) -> str:
        return {
            "not_configured": "Brak klucza API",
            "ready": "Gotowy",
            "invalid_key": "Nieprawidłowy klucz API",
            "no_balance": "Brak środków",
            "rate_limited": "Limit zapytań",
            "unavailable": "Usługa niedostępna",
            "model_unavailable": "Model niedostępny",
            "network_error": "Błąd sieci",
            "unknown_error": "Nieznany błąd",
        }[self.value]


class ResponseFormat(Enum):
    TEXT = "text"
    JSON = "json"  # odpowiedź musi być poprawnym JSON (sprawdzane po stronie aplikacji)


class FinishReason(Enum):
    """Powód zakończenia generowania – znormalizowany; wartość providera jest w odpowiedzi."""

    STOP = "stop"
    LENGTH = "length"  # osiągnięto limit tokenów odpowiedzi
    CONTENT_FILTER = "content_filter"
    OTHER = "other"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ModelCapabilities:
    """Możliwości modelu. Wartości liczbowe tylko z oficjalnej specyfikacji – inaczej ``None``."""

    supports_text: bool = True
    supports_json: bool = False
    supports_json_schema: bool = False  # natywne wymuszanie schematu JSON
    supports_system_prompt: bool = False
    supports_usage: bool = False
    supports_reasoning: bool = False
    supports_temperature: bool = False
    context_window: int | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ModelInfo:
    """Model znany aplikacji: identyfikator API, nazwa dla użytkownika i źródło danych."""

    model_id: str
    display_name: str
    capabilities: ModelCapabilities
    source_url: str = ""  # oficjalna dokumentacja, z której pochodzą identyfikator i limity
    verified_on: str = ""  # data weryfikacji (RRRR-MM-DD)


def valid_model_id(model_id: str) -> bool:
    """Identyfikator modelu trafia do adresu URL (Gemini) – tylko bezpieczne znaki, bez „/”."""
    return bool(_MODEL_ID.match(model_id))


@dataclass(frozen=True)
class AISelection:
    """Wybór AI jednego zadania (audytu): jeden provider i jeden model, niezmienny po starcie.

    Rekord nie zawiera sekretów – może zostać zapisany przy audycie (``to_record``).
    """

    provider_id: str
    model_id: str
    provider_display_name: str
    model_display_name: str

    def __post_init__(self) -> None:
        if not self.provider_id or not self.provider_display_name or not self.model_display_name:
            raise ValueError("Wybór AI wymaga providera, modelu i ich nazw.")
        if not valid_model_id(self.model_id):
            raise ValueError("Nieprawidłowy identyfikator modelu AI.")

    @property
    def label(self) -> str:
        return f"{self.model_display_name} ({self.provider_display_name})"

    def to_record(self) -> dict[str, Any]:
        """Bezpieczny rekord JSON do zapisu przy audycie (wersjonowany, bez sekretów)."""
        return {
            "version": AI_SELECTION_VERSION,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_display_name": self.provider_display_name,
            "model_display_name": self.model_display_name,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> AISelection:
        version = record.get("version")
        if version != AI_SELECTION_VERSION:
            raise ValueError(f"Nieobsługiwana wersja wyboru AI: {version!r}")
        values = [
            record.get(name)
            for name in ("provider_id", "model_id", "provider_display_name", "model_display_name")
        ]
        if not all(isinstance(value, str) for value in values):
            raise ValueError("Niepełny rekord wyboru AI.")
        return cls(*(str(value) for value in values))


def freeze_json(value: Any) -> Any:
    """Niemutowalna kopia wartości JSON (słowniki → ``MappingProxyType``, listy → krotki)."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): freeze_json(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze_json(item) for item in value)
    if value is None or isinstance(value, bool | int | float | str):
        return value
    raise TypeError(f"Wartość nie jest JSON: {type(value).__name__}")


def thaw_json(value: Any) -> Any:
    """Zwykła (mutowalna) kopia wartości z ``freeze_json`` – do serializacji zapytania."""
    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(item) for item in value]
    return value


@dataclass(frozen=True)
class AIRequest:
    """Zapytanie niezależne od providera. To infrastruktura – bez promptów audytu.

    ``metadata`` służy do korelacji w dzienniku (np. ``audit_id``) i nie jest wysyłane do
    providera; klucze wyglądające na sekrety są odrzucane.
    """

    user_prompt: str
    system_prompt: str = ""
    response_format: ResponseFormat = ResponseFormat.TEXT
    json_schema: Mapping[str, Any] | None = field(default=None, hash=False)
    temperature: float | None = None
    max_output_tokens: int | None = None
    metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.user_prompt.strip():
            raise ValueError("Zapytanie AI wymaga treści.")
        if self.temperature is not None and not 0.0 <= self.temperature <= 2.0:
            raise ValueError("Temperatura musi być w zakresie 0–2.")
        if self.max_output_tokens is not None and self.max_output_tokens < 1:
            raise ValueError("Limit tokenów odpowiedzi musi być dodatni.")
        if self.json_schema is not None:
            if self.response_format is not ResponseFormat.JSON:
                raise ValueError("Schemat JSON wymaga formatu odpowiedzi JSON.")
            json.dumps(thaw_json(self.json_schema))  # wyłącznie wartości JSON
            object.__setattr__(self, "json_schema", freeze_json(self.json_schema))
        for name, value in self.metadata:
            if _SECRET_KEY.search(name):
                raise ValueError(f"Metadane zapytania nie mogą zawierać sekretów ({name}).")
            if not isinstance(value, str):
                raise ValueError("Wartości metadanych muszą być tekstem.")


@dataclass(frozen=True)
class TokenUsage:
    """Zużycie tokenów znormalizowane między providerami.

    ``output_tokens`` obejmuje wszystkie tokeny generowane i rozliczane jako wyjście (także
    rozumowanie), ``reasoning_tokens`` to ich część. Brak danych = ``None`` (nie zero).
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None

    def __post_init__(self) -> None:
        if (
            self.total_tokens is None
            and self.input_tokens is not None
            and self.output_tokens is not None
        ):
            object.__setattr__(self, "total_tokens", self.input_tokens + self.output_tokens)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        def add(first: int | None, second: int | None) -> int | None:
            if first is None and second is None:
                return None
            return (first or 0) + (second or 0)

        return TokenUsage(
            add(self.input_tokens, other.input_tokens),
            add(self.output_tokens, other.output_tokens),
            add(self.total_tokens, other.total_tokens),
            add(self.reasoning_tokens, other.reasoning_tokens),
            add(self.cached_input_tokens, other.cached_input_tokens),
        )


@dataclass(frozen=True)
class AIResponse:
    """Odpowiedź niezależna od providera. Surowa odpowiedź HTTP nie jest przechowywana."""

    text: str
    provider_id: str
    model_id: str
    finish_reason: FinishReason
    usage: TokenUsage
    latency_ms: float
    provider_finish_reason: str = ""
    request_id: str = ""  # identyfikator odpowiedzi providera (bez danych użytkownika)
    model_version: str = ""
    attempts: int = 1
    response_format: ResponseFormat = ResponseFormat.TEXT
    data: Any = None  # sparsowany (niemutowalny) JSON dla ``ResponseFormat.JSON``
    schema_enforced: bool = False  # czy provider natywnie wymusił schemat JSON

    @property
    def input_tokens(self) -> int | None:
        return self.usage.input_tokens

    @property
    def output_tokens(self) -> int | None:
        return self.usage.output_tokens

    @property
    def total_tokens(self) -> int | None:
        return self.usage.total_tokens


@dataclass(frozen=True)
class ConnectionCheck:
    """Wynik ``test_connection``: stan, komunikat dla użytkownika i to, co sprawdzono."""

    provider_id: str
    model_id: str
    status: ProviderStatus
    message: str
    latency_ms: float = 0.0
    checked: tuple[str, ...] = ()  # np. ("klucz", "model", "saldo")
    error_code: str = ""

    @property
    def ok(self) -> bool:
        return self.status is ProviderStatus.READY
