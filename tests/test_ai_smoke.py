"""Etapy 20–21: opcjonalne testy ręczne na prawdziwych API (domyślnie POMIJANE).

Uruchamiane tylko świadomie: ``AUDYT_STRON_PUBLIC_AI_SMOKE=1`` oraz klucz w
``AUDYT_STRON_PUBLIC_GEMINI_TEST_KEY`` i/lub
``AUDYT_STRON_PUBLIC_DEEPSEEK_TEST_KEY``. Bez klucza test jest pomijany. Test połączenia (lista/dane
modelu, saldo) nie generuje tekstu; generowanie wysyła jedno krótkie zapytanie. Wartość klucza
nigdy nie jest wypisywana.
"""

from __future__ import annotations

import os

import pytest
from tests.report_fixtures import page_snapshot

from audyt_stron.core.ai import (
    AIRequest,
    AISession,
    EnvironmentCredentials,
    ProviderStatus,
    default_registry,
)
from audyt_stron.core.ai.analysis import AIAnalysisStatus
from audyt_stron.core.ai.workflow import run_analysis

VARIABLES = {
    "gemini": "AUDYT_STRON_PUBLIC_GEMINI_TEST_KEY",
    "deepseek": "AUDYT_STRON_PUBLIC_DEEPSEEK_TEST_KEY",
}
CREDENTIALS = EnvironmentCredentials(VARIABLES)


def smoke(provider_id: str) -> pytest.MarkDecorator:
    enabled = os.environ.get("AUDYT_STRON_PUBLIC_AI_SMOKE") == "1"
    has_key = bool(os.environ.get(VARIABLES[provider_id], "").strip())
    return pytest.mark.skipif(
        not (enabled and has_key),
        reason=f"test ręczny: AUDYT_STRON_PUBLIC_AI_SMOKE=1 i {VARIABLES[provider_id]}",
    )


@pytest.mark.parametrize(
    "provider_id",
    [pytest.param(name, marks=smoke(name)) for name in VARIABLES],
)
def test_real_connection_and_short_generation(provider_id: str) -> None:
    registry = default_registry()
    selection = registry.selection(provider_id)
    provider = registry.create(selection, CREDENTIALS)
    check = provider.test_connection()
    print(f"{selection.label}: {check.status.label} ({check.latency_ms:.0f} ms)")
    assert check.status in (ProviderStatus.READY, ProviderStatus.NO_BALANCE), check.message
    if check.status is ProviderStatus.NO_BALANCE:
        pytest.skip(check.message)
    session = AISession.start(selection, CREDENTIALS, registry=registry)
    answer = session.generate(AIRequest("Odpowiedz jednym słowem: OK", max_output_tokens=512))
    assert answer.provider_id == provider_id and answer.text.strip()
    assert answer.usage.total_tokens is None or answer.usage.total_tokens > 0


@pytest.mark.parametrize(
    "provider_id",
    [pytest.param(name, marks=smoke(name)) for name in VARIABLES],
)
def test_real_audit_analysis(provider_id: str) -> None:
    """Etap 21: jedna prawdziwa analiza zapisanego audytu (jedno zapytanie, mały koszt).

    Wypisywane są wyłącznie status, model i zużycie tokenów – nigdy klucz ani treść zapytania.
    """
    selection = default_registry().selection(provider_id)
    record = run_analysis(page_snapshot(), selection, CREDENTIALS)
    usage = record.usage
    print(
        f"{selection.label}: {record.status.label}, tokeny {usage.input_tokens}/"
        f"{usage.output_tokens}/{usage.total_tokens}, {record.duration_ms / 1000:.1f} s"
    )
    if record.status is AIAnalysisStatus.NO_BALANCE:
        pytest.skip(record.error_message)
    assert record.ready, f"{record.error_title}: {record.error_message}"
    assert record.analysis is not None and record.analysis.top_recommendations
    assert record.calls >= 1
