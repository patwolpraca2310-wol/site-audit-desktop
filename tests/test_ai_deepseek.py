"""Etap 20: adapter DeepSeek – format zapytania, odpowiedzi, tryb JSON, zużycie tokenów, błędy
(402 Insufficient Balance), test połączenia (modele i saldo) i ścieżka HTTP na lokalnym serwerze."""

from __future__ import annotations

from typing import Any

import pytest
from tests.ai_fakes import (
    DEEPSEEK_KEY,
    FakeTransport,
    LocalServer,
    Outcome,
    Recorded,
    Reply,
    Sleeps,
    deepseek_ok,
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
    DeepSeekProvider,
    FinishReason,
    ProviderStatus,
    ResponseFormat,
)
from audyt_stron.core.ai.deepseek import JSON_HINT
from audyt_stron.core.ai.provider import AIProvider

BASE = "https://api.deepseek.com"
MODELS = {
    "object": "list",
    "data": [{"id": "deepseek-flash", "object": "model", "owned_by": "deepseek"}],
}
BALANCE = {
    "is_available": True,
    "balance_infos": [
        {
            "currency": "USD",
            "total_balance": "5.00",
            "granted_balance": "0.00",
            "topped_up_balance": "5.00",
        }
    ],
}


def deepseek(*outcomes: Outcome, sleeps: Sleeps | None = None) -> tuple[AIProvider, FakeTransport]:
    transport = FakeTransport(*outcomes)
    return make_provider(DeepSeekProvider, transport, sleeps=sleeps), transport


def error(message: str, code: str = "invalid_request_error") -> dict[str, Any]:
    return {"error": {"message": message, "type": code, "param": None, "code": None}}


# --- zapytanie ------------------------------------------------------------------------------


def test_request_uses_chat_completions_with_bearer_header() -> None:
    provider, transport = deepseek(response(200, deepseek_ok()))
    provider.generate(
        AIRequest("Treść", system_prompt="Instrukcja", temperature=0.2, max_output_tokens=300)
    )
    request = transport.requests[0]
    assert request.method == "POST" and request.url == f"{BASE}/chat/completions"
    headers = transport.headers()
    assert headers["authorization"] == f"Bearer {DEEPSEEK_KEY}"
    assert "x-goog-api-key" not in headers and DEEPSEEK_KEY not in request.url
    assert transport.payload() == {
        "model": "deepseek-flash",
        "messages": [
            {"role": "system", "content": "Instrukcja"},
            {"role": "user", "content": "Treść"},
        ],
        "stream": False,
        "max_tokens": 300,
        "temperature": 0.2,
    }


def test_minimal_request_has_only_user_message() -> None:
    provider, transport = deepseek(response(200, deepseek_ok()))
    provider.generate(AIRequest("Sama treść"))
    assert transport.payload() == {
        "model": "deepseek-flash",
        "messages": [{"role": "user", "content": "Sama treść"}],
        "stream": False,
    }


# --- odpowiedź ------------------------------------------------------------------------------


def test_text_response_and_usage_with_reasoning_and_cache() -> None:
    usage = {
        "prompt_tokens": 200,
        "completion_tokens": 80,
        "total_tokens": 280,
        "prompt_cache_hit_tokens": 150,
        "prompt_cache_miss_tokens": 50,
        "completion_tokens_details": {"reasoning_tokens": 60},
    }
    provider, _transport = deepseek(response(200, deepseek_ok("Wynik", usage=usage)))
    answer = provider.generate(AIRequest("x"))
    assert answer.text == "Wynik" and answer.finish_reason is FinishReason.STOP
    assert (answer.provider_id, answer.model_id) == ("deepseek", "deepseek-flash")
    assert (answer.input_tokens, answer.output_tokens, answer.total_tokens) == (200, 80, 280)
    assert (answer.usage.reasoning_tokens, answer.usage.cached_input_tokens) == (60, 150)
    assert answer.request_id == "chatcmpl-deepseek-1" and answer.model_version == "deepseek-flash"


def test_missing_usage_stays_unknown() -> None:
    payload = deepseek_ok()
    del payload["usage"]
    provider, _transport = deepseek(response(200, payload))
    usage = provider.generate(AIRequest("x")).usage
    assert usage.input_tokens is None and usage.output_tokens is None and usage.total_tokens is None


def test_json_mode_adds_required_word_only_when_missing() -> None:
    provider, transport = deepseek(
        response(200, deepseek_ok('{"ok": true}')), response(200, deepseek_ok('{"ok": 1}'))
    )
    schema = {"type": "object"}
    answer = provider.generate(
        AIRequest("Oceń stronę", response_format=ResponseFormat.JSON, json_schema=schema)
    )
    payload = transport.payload(0)
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["messages"][0] == {"role": "system", "content": JSON_HINT}
    assert answer.data == {"ok": True} and not answer.schema_enforced  # schemat tylko wskazówką
    provider.generate(
        AIRequest(
            "Zwróć JSON z oceną", system_prompt="Bądź zwięzły", response_format=ResponseFormat.JSON
        )
    )
    messages = transport.payload(1)["messages"]
    assert messages[0] == {"role": "system", "content": "Bądź zwięzły"}  # słowo „JSON” już jest


def test_invalid_json_content_is_rejected_without_retry() -> None:
    provider, transport = deepseek(response(200, deepseek_ok("to nie jest json")))
    with pytest.raises(AIInvalidResponseError) as raised:
        provider.generate(AIRequest("json", response_format=ResponseFormat.JSON))
    assert raised.value.provider_code == "invalid_json" and len(transport.requests) == 1


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"choices": []}, "no_choices"),
        ({"choices": ["x"]}, "no_choices"),
        (deepseek_ok(""), "empty:stop"),
    ],
)
def test_malformed_responses(payload: dict[str, Any], code: str) -> None:
    provider, _transport = deepseek(response(200, payload))
    with pytest.raises(AIInvalidResponseError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_code == code


def test_finish_reasons_are_normalised() -> None:
    for raw, normalised in (
        ("length", FinishReason.LENGTH),
        ("content_filter", FinishReason.CONTENT_FILTER),
        ("aborted", FinishReason.OTHER),
        ("tool_calls", FinishReason.OTHER),
    ):
        provider, _transport = deepseek(response(200, deepseek_ok("tekst", finish=raw)))
        answer = provider.generate(AIRequest("x"))
        assert answer.finish_reason is normalised and answer.provider_finish_reason == raw


def test_insufficient_system_resource_is_retried_like_overload() -> None:
    sleeps = Sleeps()
    provider, transport = deepseek(
        response(200, deepseek_ok("", finish="insufficient_system_resource")),
        response(200, deepseek_ok("Druga próba")),
        sleeps=sleeps,
    )
    answer = provider.generate(AIRequest("x"))
    assert answer.text == "Druga próba" and answer.attempts == 2 and len(sleeps) == 1
    assert len(transport.requests) == 2


# --- błędy ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "error_class", "retryable"),
    [
        (400, error("Model Not Exist"), AIModelUnavailableError, False),
        (400, error("Invalid request body format"), AIInvalidRequestError, False),
        (
            401,
            error("Authentication Fails, Your api key is invalid", "authentication_error"),
            AIAuthenticationError,
            False,
        ),
        (403, error("Forbidden"), AIAuthenticationError, False),
        (402, error("Insufficient Balance", "unknown_error"), AIInsufficientBalanceError, False),
        (422, error("Invalid Parameters"), AIInvalidRequestError, False),
        (429, error("Rate Limit Reached", "rate_limit_error"), AIRateLimitError, True),
        (500, error("Server Error", "server_error"), AIProviderUnavailableError, True),
        (503, error("Server Overloaded", "server_error"), AIProviderUnavailableError, True),
    ],
)
def test_http_errors_are_normalised(
    status: int, body: dict[str, Any], error_class: type[AIError], retryable: bool
) -> None:
    provider, transport = deepseek(*[response(status, body)] * 3, sleeps=Sleeps())
    with pytest.raises(error_class) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_id == "deepseek" and raised.value.http_status == status
    assert raised.value.retryable is retryable
    assert len(transport.requests) == (3 if retryable else 1)


def test_insufficient_balance_402_is_ready_for_top_up_message() -> None:
    provider, transport = deepseek(response(402, error("Insufficient Balance")))
    with pytest.raises(AIInsufficientBalanceError) as raised:
        provider.generate(AIRequest("x"))
    assert str(raised.value) == "Brak środków na koncie DeepSeek."
    assert raised.value.TITLE == "Doładuj API AI!" and len(transport.requests) == 1


# --- test połączenia ------------------------------------------------------------------------


def test_connection_check_lists_models_and_balance_without_tokens() -> None:
    provider, transport = deepseek(response(200, MODELS), response(200, BALANCE))
    check = provider.test_connection()
    assert check.ok and check.checked == ("klucz", "model", "saldo")
    assert [(item.method, item.url) for item in transport.requests] == [
        ("GET", f"{BASE}/models"),
        ("GET", f"{BASE}/user/balance"),
    ]
    assert all(item.body is None for item in transport.requests)  # bez generowania (bez kosztu)
    assert transport.headers(0)["authorization"] == f"Bearer {DEEPSEEK_KEY}"


def test_connection_check_detects_no_balance_and_missing_model() -> None:
    empty = {**BALANCE, "is_available": False}
    provider, _transport = deepseek(response(200, MODELS), response(200, empty))
    check = provider.test_connection()
    assert check.status is ProviderStatus.NO_BALANCE
    assert check.message == "Brak środków na koncie DeepSeek."
    no_model = {"object": "list", "data": [{"id": "deepseek-v4-pro"}]}
    provider, transport = deepseek(response(200, no_model))
    check = provider.test_connection()
    assert check.status is ProviderStatus.MODEL_UNAVAILABLE and len(transport.requests) == 1
    provider, _transport = deepseek(response(401, error("Authentication Fails")))
    assert provider.test_connection().status is ProviderStatus.INVALID_KEY


def test_connection_probe_disables_thinking() -> None:
    provider, transport = deepseek(
        response(200, MODELS), response(200, BALANCE), response(200, deepseek_ok("OK"))
    )
    check = provider.test_connection(probe_generation=True)
    assert check.ok and check.checked[-1] == "generowanie"
    payload = transport.payload()
    assert payload["thinking"] == {"type": "disabled"} and payload["max_tokens"] == 16


# --- pełna ścieżka HTTP ---------------------------------------------------------------------


def test_end_to_end_over_http_with_local_server() -> None:
    def routes(request: Recorded) -> Reply:
        if request.path == "/chat/completions":
            return Reply.json(deepseek_ok("Odpowiedź z serwera"))
        if request.path == "/models":
            return Reply.json(MODELS)
        return Reply.json(BALANCE)

    server = LocalServer(routes)
    try:
        provider = make_provider(DeepSeekProvider, None, base_url=server.url)
        assert provider.generate(AIRequest("Pytanie")).text == "Odpowiedź z serwera"
        assert provider.test_connection().ok
        chat = server.requests[0]
        assert chat.headers["Authorization"] == f"Bearer {DEEPSEEK_KEY}"
        assert chat.json()["model"] == "deepseek-flash" and DEEPSEEK_KEY not in chat.path
        assert [item.path for item in server.requests] == [
            "/chat/completions",
            "/models",
            "/user/balance",
        ]
    finally:
        server.close()
