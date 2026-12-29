"""Etap 20: adapter Google Gemini – format zapytania, odpowiedzi, JSON, zużycie tokenów, błędy,
test połączenia i pełna ścieżka HTTP na lokalnym serwerze (bez prawdziwego klucza)."""

from __future__ import annotations

from typing import Any

import pytest
from tests.ai_fakes import (
    GEMINI_KEY,
    FakeTransport,
    LocalServer,
    Outcome,
    Recorded,
    Reply,
    Sleeps,
    gemini_ok,
    make_provider,
    response,
)

from audyt_stron.core.ai import (
    AIAuthenticationError,
    AIError,
    AIInsufficientBalanceError,
    AIInvalidRequestError,
    AIInvalidResponseError,
    AIModelUnavailableError,
    AIProviderUnavailableError,
    AIRateLimitError,
    AIRequest,
    FinishReason,
    GeminiProvider,
    ProviderStatus,
    ResponseFormat,
)
from audyt_stron.core.ai.provider import AIProvider

URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash"


def gemini(*outcomes: Outcome, sleeps: Sleeps | None = None) -> tuple[AIProvider, FakeTransport]:
    transport = FakeTransport(*outcomes)
    return make_provider(GeminiProvider, transport, sleeps=sleeps), transport


# --- zapytanie ------------------------------------------------------------------------------


def test_request_uses_generate_content_and_key_header_only() -> None:
    provider, transport = gemini(response(200, gemini_ok()))
    provider.generate(
        AIRequest(
            "Treść zapytania",
            system_prompt="Instrukcja systemowa",
            temperature=0.3,
            max_output_tokens=500,
        )
    )
    request = transport.requests[0]
    assert request.method == "POST" and request.url == f"{URL}:generateContent"
    headers = transport.headers()
    assert headers["x-goog-api-key"] == GEMINI_KEY
    assert "authorization" not in headers and GEMINI_KEY not in request.url  # klucz nie w URL
    assert headers["content-type"].startswith("application/json")
    assert headers["user-agent"].startswith("AudytowanieStron/")
    assert transport.payload() == {
        "contents": [{"role": "user", "parts": [{"text": "Treść zapytania"}]}],
        "systemInstruction": {"parts": [{"text": "Instrukcja systemowa"}]},
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 500},
    }


def test_minimal_request_has_no_optional_fields() -> None:
    provider, transport = gemini(response(200, gemini_ok()))
    provider.generate(AIRequest("Sama treść"))
    assert transport.payload() == {
        "contents": [{"role": "user", "parts": [{"text": "Sama treść"}]}]
    }


# --- odpowiedź ------------------------------------------------------------------------------


def test_text_response_usage_and_metadata() -> None:
    provider, _transport = gemini(response(200, gemini_ok("Wynik testu")))
    answer = provider.generate(AIRequest("x"))
    assert answer.text == "Wynik testu" and answer.finish_reason is FinishReason.STOP
    assert (answer.provider_id, answer.model_id) == ("gemini", "gemini-3.8-flash")
    assert (answer.input_tokens, answer.output_tokens, answer.total_tokens) == (12, 5, 17)
    assert answer.request_id == "resp-gemini-1" and answer.model_version == "gemini-3.8-flash"
    assert answer.attempts == 1 and answer.latency_ms >= 0 and answer.data is None
    assert answer.provider_finish_reason == "STOP"


def test_thought_parts_are_skipped_and_reasoning_tokens_counted() -> None:
    payload = gemini_ok(usage={})
    payload["candidates"][0]["content"]["parts"] = [
        {"text": "rozumowanie modelu", "thought": True},
        {"text": "Część 1. "},
        {"text": "Część 2."},
    ]
    payload["usageMetadata"] = {
        "promptTokenCount": 100,
        "candidatesTokenCount": 20,
        "thoughtsTokenCount": 30,
        "cachedContentTokenCount": 40,
        "totalTokenCount": 150,
    }
    provider, _transport = gemini(response(200, payload))
    answer = provider.generate(AIRequest("x"))
    assert answer.text == "Część 1. Część 2."
    usage = answer.usage
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (100, 50, 150)
    assert (usage.reasoning_tokens, usage.cached_input_tokens) == (30, 40)


def test_json_response_with_native_schema() -> None:
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    provider, transport = gemini(response(200, gemini_ok('{"ok": true, "lista": [1, 2]}')))
    answer = provider.generate(
        AIRequest("Zwróć wynik", response_format=ResponseFormat.JSON, json_schema=schema)
    )
    config = transport.payload()["generationConfig"]
    # Etap 21: neutralny schemat JSON jest zamieniany na natywny ``responseSchema`` Gemini.
    assert config == {
        "responseMimeType": "application/json",
        "responseSchema": {
            "type": "OBJECT",
            "properties": {"ok": {"type": "BOOLEAN"}},
            "propertyOrdering": ["ok"],
        },
    }
    assert answer.data["ok"] is True and answer.data["lista"] == (1, 2)
    assert answer.schema_enforced and answer.response_format is ResponseFormat.JSON


def test_json_in_code_fence_is_accepted_and_invalid_json_rejected() -> None:
    fenced = gemini_ok('```json\n{"a": 1}\n```')
    provider, _transport = gemini(response(200, fenced))
    assert provider.generate(AIRequest("x", response_format=ResponseFormat.JSON)).data == {"a": 1}
    truncated = gemini_ok('{"a": [1, 2', finish="MAX_TOKENS")
    provider, transport = gemini(response(200, truncated))
    with pytest.raises(AIInvalidResponseError) as raised:
        provider.generate(AIRequest("x", response_format=ResponseFormat.JSON))
    assert raised.value.provider_code == "invalid_json" and "limitem tokenów" in str(raised.value)
    assert len(transport.requests) == 1  # niepoprawna odpowiedź nie jest ponawiana


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"promptFeedback": {"blockReason": "SAFETY"}}, "blocked:SAFETY"),
        ({"candidates": []}, "no_candidates"),
        ({"candidates": ["x"]}, "invalid_candidate"),
        (gemini_ok(""), "empty:STOP"),
    ],
)
def test_blocked_and_malformed_responses(payload: dict[str, Any], code: str) -> None:
    provider, _transport = gemini(response(200, payload))
    with pytest.raises(AIInvalidResponseError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_code == code and raised.value.provider_id == "gemini"


def test_non_json_body_is_invalid_response() -> None:
    provider, _transport = gemini(response(200, raw=b"<html>proxy</html>"))
    with pytest.raises(AIInvalidResponseError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_code == "invalid_body"


def test_finish_reasons_are_normalised() -> None:
    for raw, normalised in (
        ("MAX_TOKENS", FinishReason.LENGTH),
        ("SAFETY", FinishReason.CONTENT_FILTER),
        ("RECITATION", FinishReason.CONTENT_FILTER),
        ("NOWY_POWOD", FinishReason.OTHER),
    ):
        provider, _transport = gemini(response(200, gemini_ok("tekst", finish=raw)))
        answer = provider.generate(AIRequest("x"))
        assert answer.finish_reason is normalised and answer.provider_finish_reason == raw


# --- błędy ----------------------------------------------------------------------------------


def google_error(status: int, code: Any, message: str, reason: str = "") -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if isinstance(code, int):
        error["status"] = {400: "INVALID_ARGUMENT", 403: "PERMISSION_DENIED"}.get(status, "")
    if reason:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
    return {"error": error}


@pytest.mark.parametrize(
    ("status", "body", "error_class", "retryable"),
    [
        (
            400,
            google_error(
                400, 400, "API key not valid. Please pass a valid API key.", "API_KEY_INVALID"
            ),
            AIAuthenticationError,
            False,
        ),
        (
            401,
            {"error": {"code": "authentication", "message": "Key expired"}},
            AIAuthenticationError,
            False,
        ),
        (403, google_error(403, 403, "Permission denied"), AIAuthenticationError, False),
        (
            402,
            {
                "error": {
                    "code": "payment_required",
                    "message": "Your Prepay credit balance is depleted.",
                }
            },
            AIInsufficientBalanceError,
            False,
        ),
        (
            400,
            {"error": {"code": "failed_precondition", "message": "Billing is not enabled."}},
            AIInsufficientBalanceError,
            False,
        ),
        (
            404,
            {"error": {"code": "not_found", "message": "Model not found"}},
            AIModelUnavailableError,
            False,
        ),
        (
            429,
            {"error": {"code": "rate_limit_exceeded", "message": "Too many requests"}},
            AIRateLimitError,
            True,
        ),
        (
            429,
            {"error": {"code": "quota_exceeded", "message": "Daily quota exceeded"}},
            AIRateLimitError,
            False,
        ),
        (
            500,
            {"error": {"code": "api_error", "message": "Internal"}},
            AIProviderUnavailableError,
            True,
        ),
        (503, {"error": {"code": "service_unavailable"}}, AIProviderUnavailableError, True),
        (
            400,
            {"error": {"code": "invalid_request", "message": "Bad field"}},
            AIInvalidRequestError,
            False,
        ),
    ],
)
def test_http_errors_are_normalised(
    status: int, body: dict[str, Any], error_class: type[AIError], retryable: bool
) -> None:
    provider, transport = gemini(*[response(status, body)] * 3, sleeps=Sleeps())
    with pytest.raises(error_class) as raised:
        provider.generate(AIRequest("x"))
    error = raised.value
    assert error.provider_id == "gemini" and error.http_status == status
    assert error.retryable is retryable
    assert len(transport.requests) == (3 if retryable else 1)  # najwyżej 2 ponowienia


def test_insufficient_balance_is_ready_for_top_up_message() -> None:
    body = {"error": {"code": "payment_required", "message": "Prepay credit balance is depleted."}}
    provider, transport = gemini(response(402, body))
    with pytest.raises(AIInsufficientBalanceError) as raised:
        provider.generate(AIRequest("x"))
    error = raised.value
    assert error.TITLE == "Doładuj API AI!" and str(error) == "Brak środków na koncie Gemini."
    assert error.status is ProviderStatus.NO_BALANCE and len(transport.requests) == 1


def test_quota_retry_delay_longer_than_policy_is_not_retried() -> None:
    body = {
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "Rate limit",
            "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}],
        }
    }
    sleeps = Sleeps()
    provider, transport = gemini(response(429, body), sleeps=sleeps)
    with pytest.raises(AIRateLimitError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.retry_after_s == 37 and sleeps == [] and len(transport.requests) == 1


# --- test połączenia ------------------------------------------------------------------------


def test_connection_check_uses_free_models_get() -> None:
    model = {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]}
    provider, transport = gemini(response(200, model))
    check = provider.test_connection()
    assert check.ok and check.status is ProviderStatus.READY
    assert check.checked == ("klucz", "model") and "Prepay" in check.message
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.method == "GET" and request.url == URL and request.body is None
    assert transport.headers()["x-goog-api-key"] == GEMINI_KEY


def test_connection_probe_generation_is_optional_and_small() -> None:
    provider, transport = gemini(
        response(200, {"supportedGenerationMethods": ["generateContent"]}),
        response(200, gemini_ok("OK")),
    )
    check = provider.test_connection(probe_generation=True)
    assert check.ok and check.checked == ("klucz", "model", "generowanie")
    assert transport.payload()["generationConfig"] == {"maxOutputTokens": 64}


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (
            response(400, google_error(400, 400, "API key not valid.", "API_KEY_INVALID")),
            ProviderStatus.INVALID_KEY,
        ),
        (response(404, {"error": {"code": "not_found"}}), ProviderStatus.MODEL_UNAVAILABLE),
        (
            response(200, {"supportedGenerationMethods": ["embedContent"]}),
            ProviderStatus.MODEL_UNAVAILABLE,
        ),
        (response(503, {}), ProviderStatus.UNAVAILABLE),
        (response(200, raw=b"nie-json"), ProviderStatus.UNKNOWN_ERROR),
    ],
)
def test_connection_check_reports_status(outcome: Outcome, status: ProviderStatus) -> None:
    provider, _transport = gemini(outcome, outcome, outcome, sleeps=Sleeps())
    check = provider.test_connection()
    assert check.status is status and not check.ok and check.message
    assert GEMINI_KEY not in check.message


def test_connection_check_without_key_makes_no_request() -> None:
    transport = FakeTransport()
    provider = GeminiProvider(transport=transport)
    check = provider.test_connection()
    assert check.status is ProviderStatus.NOT_CONFIGURED and transport.requests == []
    assert check.message == "Brak klucza API Gemini."


# --- pełna ścieżka HTTP ---------------------------------------------------------------------


def test_end_to_end_over_http_with_local_server() -> None:
    def routes(request: Recorded) -> Reply:
        if request.path.endswith(":generateContent"):
            return Reply.json(gemini_ok("Odpowiedź z serwera"))
        return Reply.json({"supportedGenerationMethods": ["generateContent"]})

    server = LocalServer(routes)
    try:
        transport_provider = make_provider(GeminiProvider, None, base_url=f"{server.url}/v1beta")
        answer = transport_provider.generate(AIRequest("Pytanie", system_prompt="System"))
        assert answer.text == "Odpowiedź z serwera"
        assert transport_provider.test_connection().ok
        generate, models_get = server.requests
        assert generate.path == "/v1beta/models/gemini-3.8-flash:generateContent"
        assert generate.headers["x-goog-api-key"] == GEMINI_KEY
        assert GEMINI_KEY not in generate.path and "key=" not in generate.path
        assert generate.json()["systemInstruction"] == {"parts": [{"text": "System"}]}
        assert models_get.method == "GET" and models_get.path == "/v1beta/models/gemini-3.8-flash"
    finally:
        server.close()
