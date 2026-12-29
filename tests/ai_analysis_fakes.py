"""Atrapy testów Etapów 21–22: magazyn kluczy w pamięci, poprawne odpowiedzi analizy AI.

Klucze są fikcyjne, a „providerzy” to scenariusze transportu (``FakeTransport``) – żaden test
nie wysyła prawdziwego zapytania ani nie dotyka prawdziwego Windows Credential Manager (poza
osobnym testem z unikalną nazwą rekordu i sprzątaniem).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from tests.ai_fakes import deepseek_ok, gemini_ok, response

from audyt_stron.core.ai.analysis import (
    AUDIT_SCOPE,
    AIAnalysisRecord,
    AIAnalysisStatus,
    parse_analysis,
)
from audyt_stron.core.ai.credentials import CredentialStoreUnavailableError
from audyt_stron.core.ai.models import AISelection, TokenUsage
from audyt_stron.core.ai.registry import default_registry
from audyt_stron.core.history.models import AuditSnapshot


class MemoryCredentialStore:
    """Magazyn kluczy w pamięci (zamiast Windows Credential Manager)."""

    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.secrets: dict[str, str] = {}
        self.reads = 0

    def read(self, target: str) -> str | None:
        self.reads += 1
        return self.secrets.get(target)

    def write(self, target: str, secret: str) -> None:
        if not self.available:
            raise CredentialStoreUnavailableError("Magazyn kluczy jest niedostępny.")
        self.secrets[target] = secret

    def delete(self, target: str) -> bool:
        return self.secrets.pop(target, None) is not None


def analysis_payload(*, comparison: bool = False, **overrides: Any) -> dict[str, Any]:
    """Poprawna odpowiedź modelu (JSON zgodny ze schematem analizy)."""
    data: dict[str, Any] = {
        "executive_summary": "Witryna ma solidne podstawy, ale wymaga poprawy dostępności.",
        "business_interpretation": "Najważniejsze problemy utrudniają części odwiedzających "
        "korzystanie ze strony.",
        "client_summary": "Strona działa, lecz kilka poprawek ułatwi korzystanie z niej.",
        "seo_interpretation": "Podstawowe elementy SEO są obecne; brakuje części opisów.",
        "technical_interpretation": "Kilka stron zwraca błędy, co warto naprawić w pierwszej "
        "kolejności.",
        "performance_interpretation": "Wydajność na urządzeniach mobilnych jest słabsza niż "
        "na komputerach.",
        "accessibility_interpretation": "Automatyczne testy wykryły braki tekstów "
        "alternatywnych; część kryteriów wymaga ręcznej weryfikacji.",
        "ux_interpretation": "Nawigacja jest czytelna, ale wezwania do działania są słabo "
        "widoczne.",
        "quick_wins_commentary": "Szybkie poprawki dotyczą głównie opisów i atrybutów.",
        "strengths_commentary": "Mocną stroną jest poprawna konfiguracja HTTPS.",
        "top_recommendations": [
            {
                "title": "Uzupełnij teksty alternatywne",
                "detail": "Dodaj opisy obrazów wskazanych w audycie.",
                "area": "accessibility",
            },
            {
                "title": "Napraw strony z błędami",
                "detail": "Przekieruj albo przywróć adresy zwracające błąd.",
                "area": "technical",
            },
        ],
        "implementation_order": ["Najpierw błędy stron.", "Następnie dostępność."],
        "risk_notes": ["Wyniki automatyczne nie zastępują ręcznego przeglądu dostępności."],
        "data_gaps": ["Brak danych z rzeczywistych użytkowników (CrUX)."],
    }
    if comparison:
        data["comparison"] = {
            "summary": "Po zmianach wynik ogólny się poprawił.",
            "biggest_improvements": ["Usunięto błędy stron."],
            "remaining_problems": ["Braki tekstów alternatywnych."],
            "regressions": [],
        }
    data.update(overrides)
    return data


def provider_reply(provider_id: str, payload: object, **values: Any) -> Any:
    """Odpowiedź HTTP providera z treścią JSON analizy."""
    text = json.dumps(payload, ensure_ascii=False)
    body = gemini_ok(text, **values) if provider_id == "gemini" else deepseek_ok(text, **values)
    return response(200, body)


def selection(provider_id: str = "gemini") -> AISelection:
    return default_registry().selection(provider_id)


def ready_record(
    snapshot: AuditSnapshot,
    *,
    provider_id: str = "gemini",
    scope: str = AUDIT_SCOPE,
    comparison: bool = False,
    **overrides: Any,
) -> AIAnalysisRecord:
    analysis, _warnings = parse_analysis(
        analysis_payload(comparison=comparison, **overrides),
        provider_id=provider_id,
        comparison_expected=comparison,
    )
    return AIAnalysisRecord(
        audit_id=snapshot.audit_id,
        scope=scope,
        selection=selection(provider_id),
        status=AIAnalysisStatus.READY,
        generated_at=datetime(2026, 10, 5, 12, 30, tzinfo=timezone.utc),
        analysis=analysis,
        usage=TokenUsage(1200, 800, 2000, 100, 0),
        calls=1,
        duration_ms=4321.0,
        prompt_version="21.1",
    )
