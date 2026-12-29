"""Adapter DeepSeek (Etap 20) – ``POST /chat/completions`` przez wspólny klient HTTP.

API DeepSeek jest zgodne z formatem OpenAI, ale warstwa AI nie zależy od OpenAI SDK: adapter
buduje i czyta JSON sam. Dane zweryfikowane 2026-10-04 w oficjalnej dokumentacji DeepSeek API:

* „DeepSeek V4.1 Flash” ma identyfikator API ``deepseek-flash`` (stare nazwy
  ``deepseek-v4-flash`` są jeszcze przyjmowane, ale odpowiadające im modele wycofano),
  kontekst 1 048 576 i wyjście do 393 216 tokenów
  (https://api-docs.deepseek.com/quick_start/pricing, https://api-docs.deepseek.com/api/list-models/),
* ``Authorization: Bearer <klucz>``, adres ``https://api.deepseek.com`` (https://api-docs.deepseek.com/),
* zapytanie: ``model``, ``messages`` (system/user), ``max_tokens``, ``temperature``,
  ``response_format`` (``text`` | ``json_object``), ``thinking`` (``enabled`` | ``disabled``);
  odpowiedź: ``choices[].message.content``, ``finish_reason`` (``stop``, ``length``,
  ``content_filter``, ``tool_calls``, ``insufficient_system_resource``, ``aborted``), ``usage``
  (https://api-docs.deepseek.com/api/create-chat-completion/),
* tryb JSON wymaga słowa „json” w instrukcji albo treści (https://api-docs.deepseek.com/guides/json_mode/),
* błędy: 401 Authentication Fails, 402 Insufficient Balance, 422 Invalid Parameters,
  429 Rate Limit Reached, 500 Server Error, 503 Server Overloaded
  (https://api-docs.deepseek.com/quick_start/error_codes),
* ``GET /models`` i ``GET /user/balance`` (``is_available``) – kontrola klucza, modelu i salda
  bez zużywania tokenów.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from audyt_stron.core.ai.errors import (
    AIInsufficientBalanceError,
    AIModelUnavailableError,
    AIProviderUnavailableError,
)
from audyt_stron.core.ai.http import HttpRequest, HttpResponse
from audyt_stron.core.ai.models import (
    AIRequest,
    FinishReason,
    ModelCapabilities,
    ModelInfo,
    ResponseFormat,
    TokenUsage,
)
from audyt_stron.core.ai.provider import AIProvider, GenerationResult, int_or_none
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.core.cancellation import CancelToken

DEEPSEEK_V4_1_FLASH = ModelInfo(
    model_id="deepseek-flash",
    display_name="DeepSeek V4.1 Flash",
    capabilities=ModelCapabilities(
        supports_text=True,
        supports_json=True,
        supports_json_schema=False,  # tylko response_format json_object, bez schematu
        supports_system_prompt=True,
        supports_usage=True,
        supports_reasoning=True,
        supports_temperature=True,
        context_window=1_048_576,
        max_output_tokens=393_216,
    ),
    source_url="https://api-docs.deepseek.com/quick_start/pricing",
    verified_on="2026-10-04",
)
_FINISH = {
    "stop": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "content_filter": FinishReason.CONTENT_FILTER,
}
#: Tryb JSON DeepSeek wymaga słowa „json” w promptach – dopisywane tylko, gdy go brakuje.
JSON_HINT = "Odpowiedz wyłącznie poprawnym obiektem JSON."
PROBE_PROMPT = "Odpowiedz jednym słowem: OK"


class DeepSeekProvider(AIProvider):
    provider_id = "deepseek"
    display_name = "DeepSeek"
    account_name = "DeepSeek"
    default_base_url = "https://api.deepseek.com"
    models = (DEEPSEEK_V4_1_FLASH,)
    default_model_id = DEEPSEEK_V4_1_FLASH.model_id

    def _auth_headers(self, key: APIKey) -> tuple[tuple[str, str], ...]:
        return (("Authorization", f"Bearer {key.reveal()}"),)

    def _payload(self, request: AIRequest) -> dict[str, Any]:
        system = request.system_prompt
        needs_hint = "json" not in f"{system} {request.user_prompt}".lower()
        if request.response_format is ResponseFormat.JSON and needs_hint:
            system = f"{system}\n\n{JSON_HINT}" if system else JSON_HINT
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": request.user_prompt})
        payload: dict[str, Any] = {"model": self.model_id, "messages": messages, "stream": False}
        if request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.response_format is ResponseFormat.JSON:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _generate_request(self, request: AIRequest) -> HttpRequest:
        return self._http("POST", f"{self.base_url}/chat/completions", self._payload(request))

    def _parse_generate(self, response: HttpResponse, request: AIRequest) -> GenerationResult:
        data = self._read_json(response)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
            raise self._invalid_response("no_choices")
        choice = choices[0]
        finish = choice.get("finish_reason")
        finish_text = finish if isinstance(finish, str) else ""
        if finish_text == "insufficient_system_resource":
            # Przerwane po stronie DeepSeek (brak zasobów) – chwilowe, jak przeciążenie 503.
            raise AIProviderUnavailableError(
                self.provider_id,
                "Usługa DeepSeek jest chwilowo przeciążona.",
                code=finish_text,
            )
        message = choice.get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        fallback = FinishReason.OTHER if finish_text else FinishReason.UNKNOWN
        return GenerationResult(
            text=content if isinstance(content, str) else "",
            finish_reason=_FINISH.get(finish_text, fallback),
            provider_finish_reason=finish_text,
            usage=self._usage(data.get("usage")),
            request_id=str(data.get("id") or ""),
            model_version=str(data.get("model") or ""),
            schema_enforced=False,
        )

    @staticmethod
    def _usage(raw: object) -> TokenUsage:
        if not isinstance(raw, Mapping):
            return TokenUsage()
        details = raw.get("completion_tokens_details")
        reasoning = (
            int_or_none(details.get("reasoning_tokens")) if isinstance(details, Mapping) else None
        )
        return TokenUsage(
            input_tokens=int_or_none(raw.get("prompt_tokens")),
            output_tokens=int_or_none(raw.get("completion_tokens")),  # zawiera rozumowanie
            total_tokens=int_or_none(raw.get("total_tokens")),
            reasoning_tokens=reasoning,
            cached_input_tokens=int_or_none(raw.get("prompt_cache_hit_tokens")),
        )

    def _check_connection(
        self, *, cancel: CancelToken | None, deadline: float, probe: bool
    ) -> tuple[tuple[str, ...], str]:
        def check_model(response: HttpResponse) -> None:
            entries = self._read_json(response).get("data")
            ids = {
                entry.get("id")
                for entry in (entries if isinstance(entries, list) else ())
                if isinstance(entry, Mapping)
            }
            if self.model_id not in ids:
                raise AIModelUnavailableError(
                    self.provider_id,
                    f"Model {self.model_display_name} jest niedostępny w DeepSeek.",
                    code="model_not_listed",
                )

        def check_balance(response: HttpResponse) -> None:
            if self._read_json(response).get("is_available") is not True:
                raise AIInsufficientBalanceError(
                    self.provider_id,
                    "Brak środków na koncie DeepSeek.",
                    code="balance_unavailable",
                )

        for path, check in (("/models", check_model), ("/user/balance", check_balance)):
            self._execute(
                self._http("GET", f"{self.base_url}{path}"),
                cancel=cancel,
                deadline=deadline,
                parse=check,
            )
        checked = ("klucz", "model", "saldo")
        if not probe:
            return checked, "Klucz API, model i saldo DeepSeek są w porządku."
        payload = self._payload(AIRequest(PROBE_PROMPT, max_output_tokens=16))
        payload["thinking"] = {"type": "disabled"}  # test ma być tani i szybki
        self._execute(
            self._http("POST", f"{self.base_url}/chat/completions", payload),
            cancel=cancel,
            deadline=deadline,
            parse=lambda _response: None,
        )
        return (*checked, "generowanie"), "Klucz API, model, saldo i generowanie działają."
