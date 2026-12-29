"""Wspólny interfejs providera AI (Etap 20) i jedno miejsce na retry, timeout, anulowanie i błędy.

Adapter providera (Gemini, DeepSeek, …) dostarcza tylko różnice protokołu: zbudowanie zapytania
HTTP, odczyt odpowiedzi i tani test połączenia. Ponowienia, terminy, anulowanie, klasyfikacja
błędów HTTP, kontrola JSON i dziennik są wspólne – bez kopiowania kodu między adapterami.

Provider nigdy nie przełącza się na innego providera: błąd jest zgłaszany wywołującemu.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, TypeVar

from audyt_stron import __version__
from audyt_stron.core.ai.config import ProviderConfig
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
from audyt_stron.core.ai.http import (
    HttpCancelled,
    HttpNetworkError,
    HttpRequest,
    HttpResponse,
    HttpResponseTooLarge,
    HttpTimeout,
    StdlibTransport,
    Transport,
    check_base_url,
    safe_url,
)
from audyt_stron.core.ai.models import (
    AIRequest,
    AIResponse,
    AISelection,
    ConnectionCheck,
    FinishReason,
    ModelCapabilities,
    ModelInfo,
    ProviderStatus,
    ResponseFormat,
    TokenUsage,
    freeze_json,
    valid_model_id,
)
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.reporting.privacy import Sanitizer

log = logging.getLogger(__name__)

T = TypeVar("T")
USER_AGENT = f"AudytowanieStron/{__version__}"
DETAIL_CHARS = 300
#: Wyczerpane środki / wymagane rozliczenie (komunikaty Gemini i DeepSeek).
_BALANCE = re.compile(
    r"(?i)insufficient[ _]balance|run out of balance|balance (?:is )?depleted|credit balance|"
    r"prepay|payment[ _]required|top[ -]?up"
)
_BILLING = re.compile(r"(?i)billing")
_PRECONDITION = re.compile(r"(?i)failed[ _]precondition")
_AUTH = re.compile(
    r"(?i)api[ _]?key[^.]{0,20}(?:not valid|invalid|expired|blocked|leaked)|api_key_invalid|"
    r"authentication fail|invalid api key|unauthenticated|permission[ _]denied"
)
_MODEL = re.compile(
    r"(?i)model[^.]{0,60}(?:not (?:found|exist|supported|available)|does not exist|retired)|"
    r"(?:unknown|unsupported|no such) model|model not exist"
)
_RATE = re.compile(r"(?i)rate[ _]limit")
_QUOTA = re.compile(r"(?i)quota")
_RETRY_DELAY = re.compile(r"^(\d+(?:\.\d+)?)s$")
_JSON_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class GenerationResult:
    """Wynik odczytu odpowiedzi przez adapter (przed wspólną kontrolą treści i JSON)."""

    text: str
    finish_reason: FinishReason
    provider_finish_reason: str
    usage: TokenUsage
    request_id: str = ""
    model_version: str = ""
    schema_enforced: bool = False


def json_object(response: HttpResponse) -> Mapping[str, Any]:
    """Treść odpowiedzi jako obiekt JSON – inaczej ``ValueError``."""
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Odpowiedź nie jest obiektem JSON.")
    return data


def int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class AIProvider(ABC):
    """Provider AI: jeden provider, jeden model (``config.model_id`` albo domyślny)."""

    provider_id: ClassVar[str]
    display_name: ClassVar[str]  # nazwa providera w interfejsie, np. „Google Gemini”
    account_name: ClassVar[str]  # nazwa konta w komunikatach, np. „Brak środków na koncie Gemini.”
    default_base_url: ClassVar[str]
    models: ClassVar[tuple[ModelInfo, ...]]
    default_model_id: ClassVar[str]

    def __init__(
        self,
        config: ProviderConfig | None = None,
        *,
        transport: Transport | None = None,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.config = config or ProviderConfig()
        self._transport: Transport = transport or StdlibTransport()
        self._rng = rng or random.Random()
        self._sleep = sleep  # tylko testy: zastępuje przerwę między ponowieniami
        self._model_id = self.config.model_id or self.default_model_id
        self.base_url = check_base_url(self.config.base_url or self.default_base_url)

    def __repr__(self) -> str:  # bez klucza API
        return f"{type(self).__name__}(model_id={self._model_id!r}, base_url={self.base_url!r})"

    # --- tożsamość i możliwości ---------------------------------------------------------------

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def model_info(self) -> ModelInfo | None:
        return next((item for item in self.models if item.model_id == self._model_id), None)

    @property
    def model_display_name(self) -> str:
        info = self.model_info
        return info.display_name if info is not None else self._model_id

    @property
    def capabilities(self) -> ModelCapabilities:
        """Możliwości znanego modelu; dla innego identyfikatora – zachowawcze (nieznane)."""
        info = self.model_info
        return info.capabilities if info is not None else ModelCapabilities()

    def selection(self) -> AISelection:
        return AISelection(
            self.provider_id, self._model_id, self.display_name, self.model_display_name
        )

    # --- konfiguracja ----------------------------------------------------------------------

    def validate_configuration(self) -> None:
        """Lokalna kontrola (bez sieci): klucz i poprawny identyfikator modelu."""
        if self.config.api_key is None:
            raise AINotConfiguredError(self.provider_id, f"Brak klucza API {self.account_name}.")
        if not valid_model_id(self._model_id):
            raise AIModelUnavailableError(
                self.provider_id, "Nieprawidłowy identyfikator modelu AI.", code="invalid_model"
            )

    def _key(self) -> APIKey:
        self.validate_configuration()
        key = self.config.api_key
        assert key is not None  # sprawdzone w validate_configuration
        return key

    def _sanitizer(self) -> Sanitizer:
        key = self.config.api_key
        return Sanitizer([key.reveal()] if key is not None else [])

    # --- generowanie ------------------------------------------------------------------------

    def generate(self, request: AIRequest, *, cancel: CancelToken | None = None) -> AIResponse:
        """Jedno wywołanie modelu (z ostrożnymi ponowieniami błędów chwilowych)."""
        self.validate_configuration()
        self._check_request(request)
        started = time.monotonic()
        deadline = started + self.config.timeouts.total_s
        http_request = self._generate_request(request)
        log.info(
            "AI %s/%s: zapytanie (%s, system %d zn., treść %d zn.%s)",
            self.provider_id,
            self._model_id,
            request.response_format.value,
            len(request.system_prompt),
            len(request.user_prompt),
            self._metadata_text(request),
        )
        result, attempts = self._execute(
            http_request,
            cancel=cancel,
            deadline=deadline,
            parse=lambda response: self._parse_generate(response, request),
        )
        data = self._check_content(result, request)
        latency_ms = (time.monotonic() - started) * 1000
        usage = result.usage
        log.info(
            "AI %s/%s: odpowiedź w %.0f ms (próby %d, %s, tokeny %s/%s)",
            self.provider_id,
            self._model_id,
            latency_ms,
            attempts,
            result.finish_reason.value,
            usage.input_tokens,
            usage.output_tokens,
        )
        return AIResponse(
            text=result.text,
            provider_id=self.provider_id,
            model_id=self._model_id,
            finish_reason=result.finish_reason,
            usage=usage,
            latency_ms=latency_ms,
            provider_finish_reason=result.provider_finish_reason,
            request_id=result.request_id,
            model_version=result.model_version,
            attempts=attempts,
            response_format=request.response_format,
            data=data,
            schema_enforced=result.schema_enforced,
        )

    def _metadata_text(self, request: AIRequest) -> str:
        if not request.metadata:
            return ""
        clean = self._sanitizer()
        pairs = ", ".join(f"{name}={clean.text(value)[:80]}" for name, value in request.metadata)
        return f", {pairs}"

    def _check_request(self, request: AIRequest) -> None:
        """Zgodność zapytania z możliwościami modelu – przed wysłaniem czegokolwiek."""
        capabilities = self.capabilities

        def reject(reason: str) -> AIInvalidRequestError:
            return AIInvalidRequestError(
                self.provider_id, f"Model {self.model_display_name} nie obsługuje: {reason}."
            )

        if request.system_prompt and not capabilities.supports_system_prompt:
            raise reject("instrukcji systemowej")
        if request.response_format is ResponseFormat.JSON and not capabilities.supports_json:
            raise reject("odpowiedzi JSON")
        if request.temperature is not None and not capabilities.supports_temperature:
            raise reject("ustawienia temperatury")
        limit = capabilities.max_output_tokens
        requested = request.max_output_tokens
        if requested is not None and limit is not None and requested > limit:
            raise reject(f"odpowiedzi dłuższej niż {limit} tokenów")

    def _check_content(self, result: GenerationResult, request: AIRequest) -> Any:
        if not result.text.strip():
            raise AIInvalidResponseError(
                self.provider_id,
                f"{self.account_name} zwrócił pustą odpowiedź.",
                code=f"empty:{result.provider_finish_reason}",
            )
        if request.response_format is not ResponseFormat.JSON:
            return None
        text = result.text.strip()
        fenced = _JSON_FENCE.match(text)
        try:
            return freeze_json(json.loads(fenced.group(1) if fenced else text))
        except (ValueError, TypeError):
            raise AIInvalidResponseError(
                self.provider_id,
                f"{self.account_name} zwrócił niepoprawny JSON"
                + (
                    " (odpowiedź ucięta limitem tokenów)."
                    if result.finish_reason is FinishReason.LENGTH
                    else "."
                ),
                code="invalid_json",
            ) from None

    # --- test połączenia --------------------------------------------------------------------

    def test_connection(
        self, *, cancel: CancelToken | None = None, probe_generation: bool = False
    ) -> ConnectionCheck:
        """Tani test: klucz, model i (gdy provider to umożliwia) saldo. Nie zgłasza błędów AI –
        zwraca stan; anulowanie przerywa test (``AICancelledError``). ``probe_generation``
        wysyła dodatkowo minimalne zapytanie generujące (płatne – tylko na życzenie)."""
        started = time.monotonic()
        deadline = started + self.config.timeouts.total_s
        try:
            self.validate_configuration()
            checked, message = self._check_connection(
                cancel=cancel, deadline=deadline, probe=probe_generation
            )
        except AICancelledError:
            raise
        except AIError as error:
            log.info(
                "AI %s: test połączenia – %s (%s)",
                self.provider_id,
                error.status.value,
                error.provider_code or type(error).__name__,
            )
            return ConnectionCheck(
                self.provider_id,
                self._model_id,
                error.status,
                str(error),
                (time.monotonic() - started) * 1000,
                error_code=error.provider_code,
            )
        log.info("AI %s: test połączenia – gotowy", self.provider_id)
        return ConnectionCheck(
            self.provider_id,
            self._model_id,
            ProviderStatus.READY,
            message,
            (time.monotonic() - started) * 1000,
            checked,
        )

    # --- adapter -----------------------------------------------------------------------------

    @abstractmethod
    def _auth_headers(self, key: APIKey) -> tuple[tuple[str, str], ...]:
        """Nagłówki autoryzacji (klucz wyłącznie w nagłówku, nigdy w adresie)."""

    @abstractmethod
    def _generate_request(self, request: AIRequest) -> HttpRequest: ...

    @abstractmethod
    def _parse_generate(self, response: HttpResponse, request: AIRequest) -> GenerationResult: ...

    @abstractmethod
    def _check_connection(
        self, *, cancel: CancelToken | None, deadline: float, probe: bool
    ) -> tuple[tuple[str, ...], str]:
        """Sprawdzenia testu połączenia; zwraca (co sprawdzono, komunikat) albo zgłasza AIError."""

    # --- narzędzia dla adapterów -------------------------------------------------------------

    def _http(self, method: str, url: str, payload: Mapping[str, Any] | None = None) -> HttpRequest:
        headers = [("Accept", "application/json"), ("User-Agent", USER_AGENT)]
        body = None
        if payload is not None:
            headers.append(("Content-Type", "application/json; charset=utf-8"))
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return HttpRequest(method, url, (*headers, *self._auth_headers(self._key())), body)

    def _invalid_response(self, code: str = "invalid_response") -> AIInvalidResponseError:
        return AIInvalidResponseError(
            self.provider_id, f"{self.account_name} zwrócił nieprawidłową odpowiedź.", code=code
        )

    def _read_json(self, response: HttpResponse) -> Mapping[str, Any]:
        try:
            return json_object(response)
        except (ValueError, UnicodeDecodeError):
            raise self._invalid_response("invalid_body") from None

    def _execute(
        self,
        request: HttpRequest,
        *,
        cancel: CancelToken | None,
        deadline: float,
        parse: Callable[[HttpResponse], T],
    ) -> tuple[T, int]:
        """Wysyła zapytanie z ostrożnymi ponowieniami; zwraca (wynik ``parse``, liczba prób).

        Ponawiane są tylko błędy z ``retryable`` (chwilowe 429, wybrane 5xx, reset połączenia),
        najwyżej ``RetryPolicy.max_retries`` razy i tylko wtedy, gdy przerwa mieści się w
        terminie. Anulowanie przerywa także przerwę między próbami; po nim nie ma kolejnych
        zapytań.
        """
        attempt = 0
        while True:
            if cancel is not None and cancel.cancelled:
                raise self._cancelled()
            try:
                response = self._send(request, cancel=cancel, deadline=deadline)
                if response.status >= 400:
                    raise self._http_error(response)
                return parse(response), attempt + 1
            except AIError as error:
                if isinstance(error, AICancelledError) or not error.retryable:
                    raise
                delay = self.config.retry.delay(attempt, self._rng, error.retry_after_s)
                if delay is None or time.monotonic() + delay >= deadline:
                    raise
                log.warning(
                    "AI %s: ponowienie %d/%d za %.1f s (%s %s)",
                    self.provider_id,
                    attempt + 1,
                    self.config.retry.max_retries,
                    delay,
                    type(error).__name__,
                    error.provider_code,
                )
                self._pause(delay, cancel)
                attempt += 1

    def _pause(self, delay: float, cancel: CancelToken | None) -> None:
        if self._sleep is not None:
            self._sleep(delay)
        elif cancel is not None:
            cancel.wait(delay)
        else:
            threading.Event().wait(delay)
        if cancel is not None and cancel.cancelled:
            raise self._cancelled()

    def _cancelled(self) -> AICancelledError:
        return AICancelledError(self.provider_id, "Wywołanie AI anulowano.")

    def _send(
        self, request: HttpRequest, *, cancel: CancelToken | None, deadline: float
    ) -> HttpResponse:
        log.debug("AI %s: %r", self.provider_id, request)  # bez nagłówków i treści
        try:
            return self._transport.send(
                request, timeouts=self.config.timeouts, deadline=deadline, cancel=cancel
            )
        except HttpCancelled:
            raise self._cancelled() from None
        except HttpTimeout as timeout:
            phase = {"connect": "połączenia", "read": "odpowiedzi"}.get(timeout.phase, "zadania")
            raise AITimeoutError(
                self.provider_id,
                f"{self.account_name} – przekroczono limit czasu {phase}.",
                code=f"timeout:{timeout.phase}",
            ) from None
        except HttpNetworkError as error:
            raise AINetworkError(
                self.provider_id,
                f"Błąd połączenia z {self.account_name} ({safe_url(request.url)}).",
                code=error.reason,
                retryable=error.transient,
            ) from None
        except HttpResponseTooLarge:
            raise self._invalid_response("too_large") from None

    # --- klasyfikacja błędów HTTP -------------------------------------------------------------

    @staticmethod
    def _error_fields(response: HttpResponse) -> tuple[str, str, float | None]:
        """(kod/status providera, komunikat, retryDelay) z treści błędu w stylu Google i OpenAI."""
        try:
            data: Any = response.json()
        except (ValueError, UnicodeDecodeError):
            return "", "", None
        if isinstance(data, list) and data and isinstance(data[0], dict):
            data = data[0]
        error = data.get("error", data) if isinstance(data, dict) else None
        if not isinstance(error, dict):
            return "", error if isinstance(error, str) else "", None
        codes: list[str] = []
        for name in ("status", "code", "type"):
            value = error.get(name)
            if isinstance(value, str) and value:
                codes.append(value)
        retry_delay: float | None = None
        details = error.get("details")
        for detail in details if isinstance(details, list) else ():
            if not isinstance(detail, dict):
                continue
            reason = detail.get("reason")
            if isinstance(reason, str) and reason:
                codes.append(reason)
            delay = detail.get("retryDelay")
            if isinstance(delay, str) and (match := _RETRY_DELAY.match(delay)):
                retry_delay = float(match.group(1))
        message = error.get("message")
        return ":".join(codes), message if isinstance(message, str) else "", retry_delay

    def _http_error(self, response: HttpResponse) -> AIError:
        """Jedna klasyfikacja błędów HTTP dla wszystkich providerów (status + kod + komunikat)."""
        status = response.status
        code, message, retry_delay = self._error_fields(response)
        detail = self._sanitizer().text(message)[:DETAIL_CHARS]
        text = f"{code} {message}"
        retry_after = self._retry_after(response.header("retry-after"), retry_delay)
        provider_code = code or str(status)
        values: dict[str, Any] = {
            "code": provider_code,
            "http_status": status,
            "detail": detail,
        }
        name = self.account_name
        if (
            status == 402
            or _BALANCE.search(text)
            or (_PRECONDITION.search(code) and _BILLING.search(text))
        ):
            return AIInsufficientBalanceError(
                self.provider_id, f"Brak środków na koncie {name}.", **values
            )
        if status in (401, 403) or (status == 400 and _AUTH.search(text)):
            return AIAuthenticationError(
                self.provider_id, f"Nieprawidłowy klucz API {name} albo brak uprawnień.", **values
            )
        if status == 404 or (status in (400, 422) and _MODEL.search(text)):
            return AIModelUnavailableError(
                self.provider_id,
                f"Model {self.model_display_name} jest niedostępny w {name}.",
                **values,
            )
        if status == 429:
            quota = bool(_QUOTA.search(text)) and not _RATE.search(code)
            return AIRateLimitError(
                self.provider_id,
                f"Przekroczono limit zapytań {name}."
                + (" Wyczerpano dzienny limit – spróbuj później." if quota else ""),
                retryable=not quota,
                retry_after_s=retry_after,
                **values,
            )
        if status in (408, 500, 502, 503, 504):
            return AIProviderUnavailableError(
                self.provider_id,
                f"Usługa {name} jest chwilowo niedostępna.",
                retry_after_s=retry_after,
                **values,
            )
        if status >= 500:
            return AIProviderUnavailableError(
                self.provider_id, f"Usługa {name} zwróciła błąd.", retryable=False, **values
            )
        return AIInvalidRequestError(
            self.provider_id, f"{name} odrzucił zapytanie jako niepoprawne.", **values
        )

    @staticmethod
    def _retry_after(header: str, retry_delay: float | None) -> float | None:
        if header.strip().isdigit():
            return float(header.strip())
        return retry_delay
