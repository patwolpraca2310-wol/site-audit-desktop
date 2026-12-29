"""Adapter Google Gemini (Etap 20) – REST ``generateContent`` przez wspólny klient HTTP.

Dane zweryfikowane 2026-10-04 w oficjalnej dokumentacji Gemini API:

* model „Gemini 3.8 Flash” ma identyfikator API ``gemini-3.8-flash`` (stabilny), limit wejścia
  1 048 576 i wyjścia 65 536 tokenów, obsługuje structured outputs i thinking
  (https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash),
* ``POST {base}/models/{model}:generateContent``; pola ``contents``, ``systemInstruction``,
  ``generationConfig`` (``temperature``, ``maxOutputTokens``, ``responseMimeType``,
  ``responseSchema``); odpowiedź ``candidates[].content.parts[].text``, ``finishReason``,
  ``usageMetadata``, ``responseId``, ``modelVersion`` (https://ai.google.dev/api/generate-content),
* klucz w nagłówku ``x-goog-api-key`` – nigdy w adresie (https://ai.google.dev/gemini-api/docs/api-key),
* błędy: 402 = wyczerpane środki Prepay („nie ponawiaj”), 400 ``failed_precondition`` np. przy
  wyłączonych rozliczeniach, 429 = limit chwilowy albo dzienna kwota
  (https://ai.google.dev/gemini-api/docs/api-errors),
* ``GET {base}/models/{model}`` (``models.get``) – darmowa kontrola klucza i modelu.

Thinking zostaje w ustawieniach domyślnych modelu: nazwy pól sterujących dla ``generateContent``
nie zostały potwierdzone w dokumentacji, więc adapter ich nie wysyła.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from audyt_stron.core.ai.errors import AIInvalidResponseError, AIModelUnavailableError
from audyt_stron.core.ai.http import HttpRequest, HttpResponse
from audyt_stron.core.ai.models import (
    AIRequest,
    FinishReason,
    ModelCapabilities,
    ModelInfo,
    ResponseFormat,
    TokenUsage,
    thaw_json,
)
from audyt_stron.core.ai.provider import AIProvider, GenerationResult, int_or_none
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.core.cancellation import CancelToken

GEMINI_3_8_FLASH = ModelInfo(
    model_id="gemini-3.8-flash",
    display_name="Gemini 3.8 Flash",
    capabilities=ModelCapabilities(
        supports_text=True,
        supports_json=True,
        supports_json_schema=True,
        supports_system_prompt=True,
        supports_usage=True,
        supports_reasoning=True,
        supports_temperature=True,
        context_window=1_048_576,
        max_output_tokens=65_536,
    ),
    source_url="https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash",
    verified_on="2026-10-04",
)
_FINISH = {
    "STOP": FinishReason.STOP,
    "MAX_TOKENS": FinishReason.LENGTH,
    "SAFETY": FinishReason.CONTENT_FILTER,
    "RECITATION": FinishReason.CONTENT_FILTER,
    "BLOCKLIST": FinishReason.CONTENT_FILTER,
    "PROHIBITED_CONTENT": FinishReason.CONTENT_FILTER,
    "SPII": FinishReason.CONTENT_FILTER,
    "IMAGE_SAFETY": FinishReason.CONTENT_FILTER,
}
PROBE_PROMPT = "Odpowiedz jednym słowem: OK"
#: Słowa kluczowe obiektu ``Schema`` Gemini; inne (np. ``additionalProperties``) są pomijane.
_SCHEMA_KEYS = frozenset(
    {
        "type",
        "format",
        "description",
        "nullable",
        "enum",
        "items",
        "properties",
        "required",
        "minItems",
        "maxItems",
        "propertyOrdering",
        "anyOf",
    }
)


def gemini_schema(schema: Any) -> Any:
    """Neutralny schemat JSON → ``responseSchema`` Gemini: typy jako wartości wyliczenia
    (``OBJECT``, ``STRING``…) i ``propertyOrdering`` zgodne z kolejnością pól schematu."""
    if not isinstance(schema, Mapping):
        return thaw_json(schema)
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _SCHEMA_KEYS:
            continue
        if key == "type" and isinstance(value, str):
            result[key] = value.upper()
        elif key == "properties" and isinstance(value, Mapping):
            result[key] = {name: gemini_schema(item) for name, item in value.items()}
        elif key == "items":
            result[key] = gemini_schema(value)
        elif key == "anyOf" and isinstance(value, tuple | list):
            result[key] = [gemini_schema(item) for item in value]
        else:
            result[key] = thaw_json(value)
    if result.get("type") == "OBJECT" and "properties" in result:
        result.setdefault("propertyOrdering", list(result["properties"]))
    return result


class GeminiProvider(AIProvider):
    provider_id = "gemini"
    display_name = "Google Gemini"
    account_name = "Gemini"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"
    models = (GEMINI_3_8_FLASH,)
    default_model_id = GEMINI_3_8_FLASH.model_id

    def _auth_headers(self, key: APIKey) -> tuple[tuple[str, str], ...]:
        return (("x-goog-api-key", key.reveal()),)

    def _model_url(self, suffix: str = "") -> str:
        return f"{self.base_url}/models/{quote(self.model_id, safe='')}{suffix}"

    def _generate_request(self, request: AIRequest) -> HttpRequest:
        config: dict[str, Any] = {}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            config["maxOutputTokens"] = request.max_output_tokens
        if request.response_format is ResponseFormat.JSON:
            config["responseMimeType"] = "application/json"
            if request.json_schema is not None:
                config["responseSchema"] = gemini_schema(request.json_schema)
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": request.user_prompt}]}]
        }
        if request.system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": request.system_prompt}]}
        if config:
            payload["generationConfig"] = config
        return self._http("POST", self._model_url(":generateContent"), payload)

    def _parse_generate(self, response: HttpResponse, request: AIRequest) -> GenerationResult:
        data = self._read_json(response)
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            feedback = data.get("promptFeedback")
            reason = feedback.get("blockReason") if isinstance(feedback, Mapping) else None
            if isinstance(reason, str) and reason:
                raise AIInvalidResponseError(
                    self.provider_id,
                    "Gemini zablokował zapytanie filtrem treści.",
                    code=f"blocked:{reason}",
                )
            raise self._invalid_response("no_candidates")
        candidate = candidates[0]
        if not isinstance(candidate, Mapping):
            raise self._invalid_response("invalid_candidate")
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, Mapping) else None
        texts = [
            part["text"]
            for part in (parts if isinstance(parts, list) else ())
            if isinstance(part, Mapping)
            and isinstance(part.get("text"), str)
            and not part.get("thought")  # podsumowania rozumowania nie są odpowiedzią
        ]
        finish = candidate.get("finishReason")
        finish_text = finish if isinstance(finish, str) else ""
        fallback = FinishReason.OTHER if finish_text else FinishReason.UNKNOWN
        return GenerationResult(
            text="".join(texts),
            finish_reason=_FINISH.get(finish_text, fallback),
            provider_finish_reason=finish_text,
            usage=self._usage(data.get("usageMetadata")),
            request_id=str(data.get("responseId") or ""),
            model_version=str(data.get("modelVersion") or ""),
            schema_enforced=request.json_schema is not None,
        )

    @staticmethod
    def _usage(raw: object) -> TokenUsage:
        if not isinstance(raw, Mapping):
            return TokenUsage()
        candidates = int_or_none(raw.get("candidatesTokenCount"))
        thoughts = int_or_none(raw.get("thoughtsTokenCount"))
        output = None
        if candidates is not None or thoughts is not None:
            output = (candidates or 0) + (thoughts or 0)  # rozumowanie rozliczane jak wyjście
        return TokenUsage(
            input_tokens=int_or_none(raw.get("promptTokenCount")),
            output_tokens=output,
            total_tokens=int_or_none(raw.get("totalTokenCount")),
            reasoning_tokens=thoughts,
            cached_input_tokens=int_or_none(raw.get("cachedContentTokenCount")),
        )

    def _check_connection(
        self, *, cancel: CancelToken | None, deadline: float, probe: bool
    ) -> tuple[tuple[str, ...], str]:
        def check_model(response: HttpResponse) -> None:
            data = self._read_json(response)
            methods = data.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                raise AIModelUnavailableError(
                    self.provider_id,
                    f"Model {self.model_display_name} nie obsługuje generowania treści.",
                    code="unsupported_method",
                )

        self._execute(
            self._http("GET", self._model_url()),
            cancel=cancel,
            deadline=deadline,
            parse=check_model,
        )
        if not probe:
            return (
                ("klucz", "model"),
                "Klucz API i model działają. Środki Prepay Gemini zostaną sprawdzone przy "
                "pierwszym zapytaniu.",
            )
        probe_request = AIRequest(PROBE_PROMPT, max_output_tokens=64)
        self._execute(
            self._generate_request(probe_request),
            cancel=cancel,
            deadline=deadline,
            parse=lambda _response: None,
        )
        return ("klucz", "model", "generowanie"), "Klucz API, model i generowanie działają."
