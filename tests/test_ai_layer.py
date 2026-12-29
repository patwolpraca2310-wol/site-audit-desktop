"""Etap 20: wspólna warstwa AI – rejestr, wybór AI, zapytanie/odpowiedź, sesja jednego providera,
statusy, możliwości modeli, polityka ponowień i bezpieczeństwo kluczy."""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import pickle
import random
from pathlib import Path
from typing import Any

import pytest
from tests.ai_fakes import (
    DEEPSEEK_KEY,
    GEMINI_KEY,
    FakeTransport,
    deepseek_ok,
    gemini_ok,
    make_provider,
    response,
)

from audyt_stron.core.ai import (
    AI_SELECTION_VERSION,
    ALTERNATIVE_PROVIDER_ID,
    DEEPSEEK_V4_1_FLASH,
    DEFAULT_PROVIDER_ID,
    GEMINI_3_8_FLASH,
    AIAuthenticationError,
    AICancelledError,
    AIError,
    AIInsufficientBalanceError,
    AIInvalidRequestError,
    AIInvalidResponseError,
    AIModelUnavailableError,
    AINetworkError,
    AINotConfiguredError,
    AIProvider,
    AIProviderUnavailableError,
    AIRateLimitError,
    AIRequest,
    AIResponse,
    AISelection,
    AISession,
    AITimeoutError,
    AITimeouts,
    APIKey,
    DeepSeekProvider,
    EnvironmentCredentials,
    FinishReason,
    GeminiProvider,
    ModelCapabilities,
    ModelInfo,
    ProviderConfig,
    ProviderRegistry,
    ProviderStatus,
    ResponseFormat,
    RetryPolicy,
    StaticCredentials,
    TokenUsage,
    UnknownProviderError,
    default_registry,
    status_for,
)
from audyt_stron.core.ai.http import HttpRequest, HttpResponse
from audyt_stron.core.ai.provider import GenerationResult
from audyt_stron.core.cancellation import AuditCancelled, CancelToken

SRC = Path(__file__).resolve().parents[1] / "src" / "audyt_stron"


# --- rejestr providerów ---------------------------------------------------------------------------


def test_registry_has_exactly_two_start_providers_with_gemini_default() -> None:
    registry = default_registry()
    assert [spec.provider_id for spec in registry.providers] == ["gemini", "deepseek"]
    assert DEFAULT_PROVIDER_ID == "gemini" and ALTERNATIVE_PROVIDER_ID == "deepseek"
    assert registry.default_provider.provider_id == "gemini"
    assert registry.get("gemini").display_name == "Google Gemini"
    assert registry.get("deepseek").account_name == "DeepSeek"
    default = registry.selection()
    assert default == AISelection("gemini", "gemini-3.8-flash", "Google Gemini", "Gemini 3.8 Flash")
    alternative = registry.selection("deepseek")
    assert alternative == AISelection(
        "deepseek", "deepseek-flash", "DeepSeek", "DeepSeek V4.1 Flash"
    )
    assert alternative.label == "DeepSeek V4.1 Flash (DeepSeek)"


def test_registry_validates_models_and_providers() -> None:
    registry = default_registry()
    assert registry.validate_model("gemini", "gemini-3.8-flash") is GEMINI_3_8_FLASH
    assert registry.validate_model("deepseek", "deepseek-flash") is DEEPSEEK_V4_1_FLASH
    with pytest.raises(AIModelUnavailableError) as raised:
        registry.validate_model("gemini", "deepseek-flash")  # model innego providera
    assert raised.value.provider_id == "gemini" and raised.value.provider_code == "unknown_model"
    with pytest.raises(AIModelUnavailableError):
        registry.selection("deepseek", "deepseek-v4-flash")  # stara nazwa – model wycofany
    with pytest.raises(UnknownProviderError):
        registry.get("openai")
    with pytest.raises(ValueError, match="już zarejestrowany"):
        registry.register(GeminiProvider)


class ThirdProvider(AIProvider):
    """Przyszły provider – dodawany bez zmian w Gemini, DeepSeek i warstwie wspólnej."""

    provider_id = "trzeci"
    display_name = "Trzeci Provider"
    account_name = "Trzeci"
    default_base_url = "https://api.trzeci.example"
    models = (ModelInfo("trzeci-1", "Trzeci 1", ModelCapabilities(supports_system_prompt=True)),)
    default_model_id = "trzeci-1"

    def _auth_headers(self, key: APIKey) -> tuple[tuple[str, str], ...]:
        return (("X-Key", key.reveal()),)

    def _generate_request(self, request: AIRequest) -> HttpRequest:
        return self._http("POST", f"{self.base_url}/gen", {"prompt": request.user_prompt})

    def _parse_generate(self, response: HttpResponse, request: AIRequest) -> GenerationResult:
        data = self._read_json(response)
        return GenerationResult(str(data["out"]), FinishReason.STOP, "done", TokenUsage())

    def _check_connection(
        self, *, cancel: CancelToken | None, deadline: float, probe: bool
    ) -> tuple[tuple[str, ...], str]:
        return ("klucz",), "OK"


def test_new_provider_can_be_registered_without_changing_existing_adapters() -> None:
    before = {cls: dict(vars(cls)) for cls in (GeminiProvider, DeepSeekProvider)}
    registry = ProviderRegistry((GeminiProvider, DeepSeekProvider, ThirdProvider), default="gemini")
    assert [spec.provider_id for spec in registry.providers] == ["gemini", "deepseek", "trzeci"]
    assert registry.default_provider.provider_id == "gemini"
    transport = FakeTransport(response(200, {"out": "wynik"}))
    provider = registry.create(
        registry.selection("trzeci"), APIKey("klucz-trzeci-123456"), transport=transport
    )
    assert provider.generate(AIRequest("pytanie")).text == "wynik"
    assert {cls: dict(vars(cls)) for cls in (GeminiProvider, DeepSeekProvider)} == before


# --- AISelection, AIRequest, AIResponse, TokenUsage -----------------------------------------------


def test_ai_selection_is_immutable_and_serialisable_without_secrets() -> None:
    selection = default_registry().selection("deepseek")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(selection, "provider_id", "gemini")  # noqa: B010 - test niezmienności
    record = selection.to_record()
    assert record == {
        "version": AI_SELECTION_VERSION,
        "provider_id": "deepseek",
        "model_id": "deepseek-flash",
        "provider_display_name": "DeepSeek",
        "model_display_name": "DeepSeek V4.1 Flash",
    }
    assert AISelection.from_record(json.loads(json.dumps(record))) == selection
    with pytest.raises(ValueError, match="wersja"):
        AISelection.from_record({**record, "version": 99})
    with pytest.raises(ValueError):
        AISelection.from_record({"version": 1, "provider_id": "gemini"})
    with pytest.raises(ValueError):
        AISelection("gemini", "../models/x", "Google Gemini", "X")


def mutate(mapping: Any) -> None:
    mapping["type"] = "array"


def test_ai_request_validation_and_frozen_schema() -> None:
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    request = AIRequest(
        "Treść",
        system_prompt="Instrukcja",
        response_format=ResponseFormat.JSON,
        json_schema=schema,
        temperature=0.2,
        max_output_tokens=100,
        metadata=(("audit_id", "a-1"), ("purpose", "test")),
    )
    schema["properties"]["ok"]["type"] = "string"  # zmiana oryginału nie zmienia zapytania
    frozen = request.json_schema
    assert frozen is not None and frozen["properties"]["ok"]["type"] == "boolean"
    with pytest.raises(TypeError):
        mutate(frozen)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(request, "user_prompt", "inna")  # noqa: B010 - test niezmienności
    for invalid in (
        lambda: AIRequest("  "),
        lambda: AIRequest("x", temperature=2.5),
        lambda: AIRequest("x", max_output_tokens=0),
        lambda: AIRequest("x", json_schema={"type": "object"}),  # schemat bez formatu JSON
        lambda: AIRequest("x", metadata=(("api_key", "AIza..."),)),
        lambda: AIRequest("x", metadata=(("Authorization", "Bearer"),)),
    ):
        with pytest.raises(ValueError):
            invalid()


def test_token_usage_normalisation_and_sum() -> None:
    usage = TokenUsage(input_tokens=10, output_tokens=5)
    assert usage.total_tokens == 15
    assert TokenUsage().total_tokens is None  # brak danych to nie zero
    total = usage + TokenUsage(input_tokens=1, output_tokens=2, total_tokens=3, reasoning_tokens=1)
    assert (total.input_tokens, total.output_tokens, total.total_tokens) == (11, 7, 18)
    assert total.reasoning_tokens == 1 and total.cached_input_tokens is None
    answer = AIResponse("t", "gemini", "gemini-3.8-flash", FinishReason.STOP, usage, 1.0)
    assert (answer.input_tokens, answer.output_tokens, answer.total_tokens) == (10, 5, 15)


# --- statusy, błędy, możliwości ---------------------------------------------------------------


def test_provider_statuses_and_error_mapping() -> None:
    assert {status.value for status in ProviderStatus} >= {
        "not_configured",
        "ready",
        "invalid_key",
        "no_balance",
        "rate_limited",
        "unavailable",
        "network_error",
        "unknown_error",
    }
    assert all(status.label for status in ProviderStatus)
    expected = {
        AINotConfiguredError: ProviderStatus.NOT_CONFIGURED,
        AIAuthenticationError: ProviderStatus.INVALID_KEY,
        AIInsufficientBalanceError: ProviderStatus.NO_BALANCE,
        AIRateLimitError: ProviderStatus.RATE_LIMITED,
        AIProviderUnavailableError: ProviderStatus.UNAVAILABLE,
        AIModelUnavailableError: ProviderStatus.MODEL_UNAVAILABLE,
        AINetworkError: ProviderStatus.NETWORK_ERROR,
        AITimeoutError: ProviderStatus.NETWORK_ERROR,
        AIInvalidResponseError: ProviderStatus.UNKNOWN_ERROR,
        AIInvalidRequestError: ProviderStatus.UNKNOWN_ERROR,
    }
    for error_class, status in expected.items():
        error = error_class("gemini", "komunikat", code="kod", http_status=400)
        assert isinstance(error, AIError) and status_for(error) is status
        assert error.provider_id == "gemini" and error.provider_code == "kod"
    assert status_for(ValueError()) is ProviderStatus.UNKNOWN_ERROR
    cancelled = AICancelledError("deepseek", "Wywołanie AI anulowano.")
    assert isinstance(cancelled, AuditCancelled)  # istniejące wątki obsłużą anulowanie AI
    balance = AIInsufficientBalanceError("gemini", "Brak środków na koncie Gemini.")
    assert AIInsufficientBalanceError.TITLE == "Doładuj API AI!" and not balance.retryable


def test_model_capabilities_come_from_official_specification() -> None:
    gemini = GEMINI_3_8_FLASH.capabilities
    assert (gemini.context_window, gemini.max_output_tokens) == (1_048_576, 65_536)
    assert gemini.supports_json and gemini.supports_json_schema and gemini.supports_system_prompt
    assert GEMINI_3_8_FLASH.source_url.startswith("https://ai.google.dev/")
    deepseek = DEEPSEEK_V4_1_FLASH.capabilities
    assert (deepseek.context_window, deepseek.max_output_tokens) == (1_048_576, 393_216)
    assert deepseek.supports_json and not deepseek.supports_json_schema
    assert DEEPSEEK_V4_1_FLASH.source_url.startswith("https://api-docs.deepseek.com/")
    for model in (GEMINI_3_8_FLASH, DEEPSEEK_V4_1_FLASH):
        assert model.verified_on == "2026-10-04"
    unknown = make_provider(GeminiProvider, FakeTransport(), model_id="gemini-9-test")
    assert unknown.capabilities == ModelCapabilities()  # nieznany model: nic nie zgadujemy
    assert unknown.capabilities.context_window is None
    assert unknown.model_display_name == "gemini-9-test"


# --- polityka ponowień i limity czasu ---------------------------------------------------------


def test_retry_policy_is_small_with_backoff_and_jitter() -> None:
    policy = RetryPolicy()
    assert policy.max_retries == 2
    with pytest.raises(ValueError):
        RetryPolicy(max_retries=3)
    rng = random.Random(1)
    first, second = policy.delay(0, rng), policy.delay(1, rng)
    assert first is not None and 0.75 <= first <= 1.25
    assert second is not None and 1.5 <= second <= 2.5
    assert policy.delay(2, rng) is None  # trzecie ponowienie nie istnieje
    assert policy.delay(0, rng, retry_after_s=3) == 3
    assert policy.delay(0, rng, retry_after_s=60) is None  # dłużej niż max_delay – rezygnacja
    with pytest.raises(ValueError):
        AITimeouts(connect_s=0)


# --- jeden audyt = jeden provider -----------------------------------------------------------------


def two_providers() -> tuple[FakeTransport, FakeTransport, ProviderRegistry]:
    return FakeTransport(), FakeTransport(), default_registry()


def test_session_uses_only_its_provider_and_never_falls_back() -> None:
    credentials = StaticCredentials(
        {"gemini": APIKey(GEMINI_KEY), "deepseek": APIKey(DEEPSEEK_KEY)}
    )
    registry = default_registry()
    for failing, other in (("gemini", "deepseek"), ("deepseek", "gemini")):
        transports = {
            "gemini": FakeTransport(response(402, {"error": {"code": "payment_required"}})),
            "deepseek": FakeTransport(
                response(402, {"error": {"message": "Insufficient Balance"}})
            ),
        }
        session = AISession.start(
            registry.selection(failing),
            credentials,
            registry=registry,
            transport=transports[failing],
        )
        with pytest.raises(AIInsufficientBalanceError) as raised:
            session.generate(AIRequest("Treść"))
        assert raised.value.provider_id == failing
        assert len(transports[failing].requests) == 1  # bez ponowień braku środków
        assert transports[other].requests == []  # brak automatycznego fallbacku
        assert session.selection.provider_id == failing


def test_session_selection_is_frozen_for_the_running_audit() -> None:
    settings = {"provider": "gemini"}  # globalne ustawienie (Etap 22)
    registry = default_registry()
    transport = FakeTransport(response(200, gemini_ok("raz")), response(200, gemini_ok("dwa")))
    session = AISession.start(
        registry.selection(settings["provider"]),
        APIKey(GEMINI_KEY),
        registry=registry,
        transport=transport,
    )
    assert session.generate(AIRequest("1")).text == "raz"
    settings["provider"] = "deepseek"  # zmiana ustawień w trakcie audytu
    second = session.generate(AIRequest("2"))
    assert second.provider_id == "gemini" and session.selection.provider_id == "gemini"
    assert all("generativelanguage" in request.url for request in transport.requests)
    assert session.calls == 2 and session.usage.total_tokens == 34


def test_session_requires_key_of_the_selected_provider() -> None:
    registry = default_registry()
    only_deepseek = StaticCredentials({"deepseek": APIKey(DEEPSEEK_KEY)})
    with pytest.raises(AINotConfiguredError) as raised:
        AISession.start(registry.selection(), only_deepseek, registry=registry)
    assert raised.value.provider_id == "gemini" and str(raised.value) == "Brak klucza API Gemini."
    transport = FakeTransport(response(200, deepseek_ok()))
    session = AISession.start(
        registry.selection("deepseek"), only_deepseek, registry=registry, transport=transport
    )
    assert session.generate(AIRequest("x")).provider_id == "deepseek"


# --- sekrety ----------------------------------------------------------------------------------


def test_api_key_is_never_shown_or_serialised() -> None:
    key = APIKey(f"  {GEMINI_KEY}  ")
    assert key.reveal() == GEMINI_KEY
    for text in (repr(key), str(key), f"{key}", f"{key!r}", format(key, ">60")):
        assert GEMINI_KEY not in text and "AIza" not in text
    assert key.masked().endswith(GEMINI_KEY[-4:]) and GEMINI_KEY[:-4] not in key.masked()
    for action in (
        lambda: pickle.dumps(key),
        lambda: copy.copy(key),
        lambda: copy.deepcopy(key),
        lambda: json.dumps({"key": key}),
    ):
        with pytest.raises(TypeError):
            action()
    for bad in ("", "  ", "abc\r\nX-Inny: 1"):
        with pytest.raises(ValueError):
            APIKey(bad)


def test_configuration_objects_hide_the_key() -> None:
    key = APIKey(DEEPSEEK_KEY)
    config = ProviderConfig(api_key=key)
    provider = DeepSeekProvider(config, transport=FakeTransport())
    credentials = StaticCredentials({"deepseek": key})
    for text in (repr(config), str(config), repr(provider), repr(credentials)):
        assert DEEPSEEK_KEY not in text
    with pytest.raises(TypeError):
        dataclasses.asdict(config)  # nie da się zrzucić klucza do słownika/JSON


def test_environment_credentials_read_only_named_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_AUDYT_GEMINI_KEY", GEMINI_KEY)
    monkeypatch.delenv("TEST_AUDYT_DEEPSEEK_KEY", raising=False)
    source = EnvironmentCredentials(
        {"gemini": "TEST_AUDYT_GEMINI_KEY", "deepseek": "TEST_AUDYT_DEEPSEEK_KEY"}
    )
    assert source.api_key("gemini") == APIKey(GEMINI_KEY)
    assert source.api_key("deepseek") is None and source.api_key("inny") is None
    assert GEMINI_KEY not in repr(source)


# --- izolacja warstwy -------------------------------------------------------------------------


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


#: Moduły Etapu 20 obsługujące klucze i zapytania – bez dostępu do dysku, historii i UI.
KEY_MODULES = (
    "secrets.py",
    "credentials.py",
    "config.py",
    "http.py",
    "provider.py",
    "gemini.py",
    "deepseek.py",
    "registry.py",
    "service.py",
    "errors.py",
    "models.py",
)


def test_ai_layer_has_no_ui_sdk_or_storage_dependencies() -> None:
    """Warstwa AI bez Qt i SDK providerów; moduły kluczy i zapytań bez historii i plików.

    Etap 21 dodaje integrację z wynikiem audytu (``audit_context``, ``workflow``) i zapis analiz
    obok audytu (``storage``) – te moduły mogą czytać modele historii, ale nie obsługują kluczy.
    """
    forbidden = ("PySide6", "google", "openai", "httpx", "requests", "anthropic", "keyring")
    storage = ("sqlite3", "audyt_stron.core.history", "audyt_stron.ui", "PySide6.QtCore")
    for path in (SRC / "core" / "ai").glob("*.py"):
        for name in imports_of(path):
            assert not name.startswith(forbidden), (path.name, name)
            assert not name.startswith("audyt_stron.ui"), (path.name, name)
            if path.name in KEY_MODULES:
                assert not name.startswith(storage), (path.name, name)  # klucze nie na dysk


def test_audit_history_and_reports_do_not_use_ai_yet() -> None:
    """AI nie jest silnikiem audytu (Etapy 20–22): crawler, pomiary, scoring, porównanie i
    historia nie korzystają z AI. Z warstwy AI korzystają tylko raporty (prezentacja zapisanej
    analizy), interfejs i sama warstwa AI."""
    allowed = {("core", "ai"), ("core", "reporting")}
    for path in SRC.rglob("*.py"):
        parts = path.relative_to(SRC).parts
        if parts[:2] in allowed or parts[0] == "ui":
            continue
        assert not any(name.startswith("audyt_stron.core.ai") for name in imports_of(path)), path


def test_cancelled_error_stops_generation_before_any_request() -> None:
    transport = FakeTransport()
    provider = make_provider(GeminiProvider, transport)
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(AICancelledError):
        provider.generate(AIRequest("x"), cancel=cancel)
    assert transport.requests == []


def test_generation_result_text_is_checked_once_for_all_providers() -> None:
    for provider_class, payload in (
        (GeminiProvider, gemini_ok("")),
        (DeepSeekProvider, deepseek_ok("")),
    ):
        transport = FakeTransport(response(200, payload))
        with pytest.raises(AIInvalidResponseError) as raised:
            make_provider(provider_class, transport).generate(AIRequest("x"))
        assert raised.value.provider_code.startswith("empty:")
