"""Etap 20: zachowania wspólne obu providerów – ponowienia, limity czasu, anulowanie, walidacja
lokalna i bezpieczeństwo sekretów (dziennik, wyjątki, ślady stosu). Każdy test działa dla Gemini
i DeepSeek (parametr ``provider_class``)."""

from __future__ import annotations

import logging
import threading
import time
import traceback

import pytest
from tests.ai_fakes import (
    KEYS,
    PROVIDERS,
    FakeTransport,
    LocalServer,
    Reply,
    Sleeps,
    make_provider,
    ok_payload,
    response,
)

from audyt_stron.core.ai import (
    AICancelledError,
    AIInsufficientBalanceError,
    AIInvalidRequestError,
    AINetworkError,
    AIProviderUnavailableError,
    AIRateLimitError,
    AIRequest,
    AITimeoutError,
    AITimeouts,
    ResponseFormat,
    RetryPolicy,
)
from audyt_stron.core.ai.http import (
    HttpCancelled,
    HttpNetworkError,
    HttpRequest,
    HttpResponse,
    HttpTimeout,
)
from audyt_stron.core.ai.provider import AIProvider
from audyt_stron.core.cancellation import AuditCancelled, CancelToken

pytestmark = pytest.mark.parametrize("provider_class", PROVIDERS, ids=["gemini", "deepseek"])


def unavailable() -> HttpResponse:
    return response(503, {"error": {"code": "service_unavailable", "message": "Overloaded"}})


# --- ponowienia ------------------------------------------------------------------------------


def test_transient_error_is_retried_with_backoff(provider_class: type[AIProvider]) -> None:
    sleeps = Sleeps()
    payload = ok_payload(provider_class.provider_id, "po ponowieniu")
    transport = FakeTransport(unavailable(), unavailable(), response(200, payload))
    provider = make_provider(provider_class, transport, sleeps=sleeps)
    answer = provider.generate(AIRequest("x"))
    assert answer.text == "po ponowieniu" and answer.attempts == 3
    assert len(sleeps) == 2 and 0.75 <= sleeps[0] <= 1.25 and 1.5 <= sleeps[1] <= 2.5


def test_retries_are_limited_to_two(provider_class: type[AIProvider]) -> None:
    sleeps = Sleeps()
    transport = FakeTransport(unavailable(), unavailable(), unavailable(), unavailable())
    provider = make_provider(provider_class, transport, sleeps=sleeps)
    with pytest.raises(AIProviderUnavailableError):
        provider.generate(AIRequest("x"))
    assert len(transport.requests) == 3 and len(sleeps) == 2  # 1 próba + 2 ponowienia


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 422])
def test_permanent_errors_are_never_retried(provider_class: type[AIProvider], status: int) -> None:
    sleeps = Sleeps()
    transport = FakeTransport(response(status, {"error": {"message": "błąd"}}))
    provider = make_provider(provider_class, transport, sleeps=sleeps)
    with pytest.raises(Exception) as raised:
        provider.generate(AIRequest("x"))
    assert not getattr(raised.value, "retryable", True)
    assert len(transport.requests) == 1 and sleeps == []


def test_retry_after_header_is_respected(provider_class: type[AIProvider]) -> None:
    sleeps = Sleeps()
    limited = response(429, {"error": {"message": "Rate limit"}}, headers={"Retry-After": "2"})
    payload = ok_payload(provider_class.provider_id)
    transport = FakeTransport(limited, response(200, payload))
    provider = make_provider(provider_class, transport, sleeps=sleeps)
    provider.generate(AIRequest("x"))
    assert sleeps == [2.0]
    too_long = response(429, {"error": {"message": "Rate limit"}}, headers={"Retry-After": "120"})
    transport = FakeTransport(too_long)
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    with pytest.raises(AIRateLimitError):
        provider.generate(AIRequest("x"))
    assert len(transport.requests) == 1


def test_network_reset_is_retried_but_other_network_errors_are_not(
    provider_class: type[AIProvider],
) -> None:
    payload = ok_payload(provider_class.provider_id)
    transport = FakeTransport(
        HttpNetworkError("ConnectionResetError", transient=True), response(200, payload)
    )
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    assert provider.generate(AIRequest("x")).attempts == 2
    transport = FakeTransport(HttpNetworkError("dns", transient=False))
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    with pytest.raises(AINetworkError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_code == "dns" and len(transport.requests) == 1


def test_disabled_retries(provider_class: type[AIProvider]) -> None:
    transport = FakeTransport(unavailable())
    provider = make_provider(provider_class, transport, retry=RetryPolicy(max_retries=0))
    with pytest.raises(AIProviderUnavailableError):
        provider.generate(AIRequest("x"))
    assert len(transport.requests) == 1


# --- limity czasu i anulowanie ----------------------------------------------------------------


def test_timeout_is_not_retried(provider_class: type[AIProvider]) -> None:
    transport = FakeTransport(HttpTimeout("read"))
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    with pytest.raises(AITimeoutError) as raised:
        provider.generate(AIRequest("x"))
    assert raised.value.provider_code == "timeout:read" and len(transport.requests) == 1


def test_configured_timeouts_reach_transport(provider_class: type[AIProvider]) -> None:
    timeouts = AITimeouts(connect_s=3, read_s=40, total_s=90)
    transport = FakeTransport(response(200, ok_payload(provider_class.provider_id)))
    make_provider(provider_class, transport, timeouts=timeouts).generate(AIRequest("x"))
    assert transport.timeouts == [timeouts]


def test_no_retry_when_backoff_exceeds_deadline(provider_class: type[AIProvider]) -> None:
    sleeps = Sleeps()
    transport = FakeTransport(unavailable(), response(200, ok_payload(provider_class.provider_id)))
    provider = make_provider(
        provider_class,
        transport,
        sleeps=sleeps,
        timeouts=AITimeouts(connect_s=1, read_s=1, total_s=0.5),
        retry=RetryPolicy(base_delay_s=2, max_delay_s=4),
    )
    with pytest.raises(AIProviderUnavailableError):
        provider.generate(AIRequest("x"))
    assert sleeps == [] and len(transport.requests) == 1


def test_cancel_during_request_is_not_retried(provider_class: type[AIProvider]) -> None:
    transport = FakeTransport(HttpCancelled())
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    with pytest.raises(AICancelledError) as raised:
        provider.generate(AIRequest("x"), cancel=CancelToken())
    assert isinstance(raised.value, AuditCancelled) and len(transport.requests) == 1


def test_cancel_during_retry_pause_stops_further_requests(
    provider_class: type[AIProvider],
) -> None:
    cancel = CancelToken()

    def pause(_delay: float) -> None:
        cancel.cancel()  # użytkownik anuluje w trakcie przerwy przed ponowieniem

    transport = FakeTransport(unavailable(), response(200, ok_payload(provider_class.provider_id)))
    provider = provider_class(
        make_provider(provider_class, transport).config, transport=transport, sleep=pause
    )
    with pytest.raises(AICancelledError):
        provider.generate(AIRequest("x"), cancel=cancel)
    assert len(transport.requests) == 1  # brak kolejnych zapytań po anulowaniu


def test_real_pause_is_interrupted_by_cancel(provider_class: type[AIProvider]) -> None:
    cancel = CancelToken()
    transport = FakeTransport(unavailable(), response(200, ok_payload(provider_class.provider_id)))
    provider = provider_class(
        make_provider(provider_class, transport).config,
        transport=transport,
    )
    timer = threading.Timer(0.2, cancel.cancel)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(AICancelledError):
            provider.generate(AIRequest("x"), cancel=cancel)
    finally:
        timer.join()
    assert time.monotonic() - started < 0.7  # przerwa (~1 s) przerwana od razu
    assert len(transport.requests) == 1


def test_cancel_and_timeout_over_http(provider_class: type[AIProvider]) -> None:
    server = LocalServer(lambda _request: Reply.json({}, delay_s=10))
    base = f"{server.url}/v1beta" if provider_class.provider_id == "gemini" else server.url
    try:
        cancel = CancelToken()
        timer = threading.Timer(0.3, cancel.cancel)
        provider = make_provider(provider_class, None, base_url=base)
        timer.start()
        started = time.monotonic()
        with pytest.raises(AICancelledError):
            provider.generate(AIRequest("x"), cancel=cancel)
        timer.join()
        assert time.monotonic() - started < 2
        slow = make_provider(
            provider_class,
            None,
            base_url=base,
            timeouts=AITimeouts(connect_s=2, read_s=0.4, total_s=5),
        )
        with pytest.raises(AITimeoutError):
            slow.generate(AIRequest("x"))
        assert len(server.requests) == 2  # bez ponowień po anulowaniu i po przekroczeniu czasu
    finally:
        server.close()


# --- walidacja lokalna ----------------------------------------------------------------------


def test_request_exceeding_model_limits_is_rejected_locally(
    provider_class: type[AIProvider],
) -> None:
    transport = FakeTransport()
    provider = make_provider(provider_class, transport)
    limit = provider.capabilities.max_output_tokens
    assert limit is not None
    with pytest.raises(AIInvalidRequestError):
        provider.generate(AIRequest("x", max_output_tokens=limit + 1))
    assert transport.requests == []


# --- sekrety --------------------------------------------------------------------------------


def test_logs_never_contain_key_headers_or_prompt(
    provider_class: type[AIProvider], caplog: pytest.LogCaptureFixture
) -> None:
    key = KEYS[provider_class.provider_id]
    payload = ok_payload(provider_class.provider_id, "Odpowiedź-POUFNA-123")
    transport = FakeTransport(
        unavailable(),
        response(200, payload),
        response(402, {"error": {"message": f"Insufficient Balance for key {key}"}}),
        HttpNetworkError("dns", transient=False),
    )
    provider = make_provider(provider_class, transport, sleeps=Sleeps())
    request = AIRequest(
        "PROMPT-POUFNY-456",
        system_prompt="SYSTEM-POUFNY-789",
        metadata=(("audit_id", "audyt-42"),),
    )
    with caplog.at_level(logging.DEBUG, logger="audyt_stron"):
        provider.generate(request)
        with pytest.raises(AIInsufficientBalanceError):
            provider.generate(request)
        assert not provider.test_connection().ok  # błąd sieci też nie ujawnia klucza
    text = caplog.text
    for secret in (
        key,
        "Bearer",
        "x-goog-api-key",
        "Authorization",
        "PROMPT-POUFNY",
        "SYSTEM-POUFNY",
        "Odpowiedź-POUFNA",
    ):
        assert secret not in text, secret
    assert "audit_id=audyt-42" in text and "ponowienie 1/2" in text


def test_errors_and_tracebacks_never_contain_the_key(provider_class: type[AIProvider]) -> None:
    key = KEYS[provider_class.provider_id]
    body = {"error": {"code": 401, "message": f"API key not valid: {key}", "status": "X"}}
    transport = FakeTransport(response(401, body))
    provider = make_provider(provider_class, transport)
    with pytest.raises(Exception) as raised:
        provider.generate(AIRequest("x"))
    error = raised.value
    rendered = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), getattr(error, "detail", ""), rendered):
        assert key not in text
    assert "[ukryto]" in getattr(error, "detail", "")  # opis providera oczyszczony
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__)


def test_http_request_objects_hide_key(provider_class: type[AIProvider]) -> None:
    key = KEYS[provider_class.provider_id]
    transport = FakeTransport(response(200, ok_payload(provider_class.provider_id)))
    provider = make_provider(provider_class, transport)
    provider.generate(AIRequest("x", response_format=ResponseFormat.TEXT))
    request: HttpRequest = transport.requests[0]
    assert key not in repr(request) and key not in str(request)
    assert key in dict(request.headers).get("x-goog-api-key", "") + dict(request.headers).get(
        "Authorization", ""
    )  # klucz jest wyłącznie w nagłówku
