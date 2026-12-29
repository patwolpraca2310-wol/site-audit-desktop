"""Etap 21: strukturalna analiza AI wyniku audytu (``AIAnalysis``) i jej rekord.

AI nie jest silnikiem audytu: analiza to wyłącznie interpretacja gotowych danych. Odpowiedź modelu
nie jest przyjmowana bezwarunkowo – ``parse_analysis`` sprawdza lokalnie każde pole (typ,
obecność, długość, liczba elementów, dozwolone wartości), pomija nieznane pola i skraca zbyt
długie teksty z ostrzeżeniem. Błędna odpowiedź kończy się ``AIInvalidResponseError`` – audyt i
jego wyniki pozostają nietknięte.

``AIAnalysisRecord`` to zapis jednej analizy przy audycie: wybór AI (bez klucza), status,
analiza (gdy powstała), zużycie tokenów, liczba wywołań, czas, statystyki kontekstu i
bezpieczny opis błędu. Rekord jest serializowany do wersjonowanego JSON (historia, raporty).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from audyt_stron.core.ai.errors import AIInvalidResponseError
from audyt_stron.core.ai.models import AISelection, TokenUsage

ANALYSIS_FORMAT_VERSION = 1
AUDIT_SCOPE = "audit"
#: Obszary rekomendacji (klucze kategorii audytu) i „ogólne”.
AREAS = ("seo", "technical", "performance", "accessibility", "ux", "general")
AREA_LABELS = {
    "seo": "SEO",
    "technical": "Technical",
    "performance": "Performance",
    "accessibility": "Accessibility",
    "ux": "UX i konwersja",
    "general": "Ogólne",
}
_NUMBER_CLAIM = re.compile(r"(\d+(?:[.,]\d+)?)\s*(%|proc\.?|procent\w*)", re.IGNORECASE)
_MONEY = re.compile(r"\d[\d\s.,]*\s*(?:zł|pln|eur|euro|usd|\$|€)|(?:\$|€)\s*\d", re.IGNORECASE)


def comparison_scope(before_id: str) -> str:
    """Zakres analizy porównania BEFORE / AFTER (zapisywanej przy audycie AFTER)."""
    return f"comparison:{before_id}"


class AIAnalysisStatus(Enum):
    """Stan analizy AI audytu. ``PENDING``/``RUNNING`` istnieją tylko w trakcie działania."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    NOT_CONFIGURED = "not_configured"
    NO_BALANCE = "no_balance"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DISABLED = "disabled"

    @property
    def label(self) -> str:
        return {
            "pending": "Oczekuje",
            "running": "Generowanie",
            "ready": "Gotowa",
            "not_configured": "Nie skonfigurowano",
            "no_balance": "Brak środków",
            "failed": "Błąd",
            "cancelled": "Anulowano",
            "disabled": "Bez analizy AI",
        }[self.value]


@dataclass(frozen=True)
class AnalysisLimits:
    """Limity odpowiedzi – dłuższe teksty są skracane, nadmiarowe elementy list pomijane."""

    summary_chars: int = 1800
    text_chars: int = 1400
    item_chars: int = 420
    recommendations: int = 7
    steps: int = 8
    notes: int = 6


@dataclass(frozen=True)
class AIRecommendation:
    title: str
    detail: str
    area: str  # jedna z ``AREAS``

    @property
    def area_label(self) -> str:
        return AREA_LABELS.get(self.area, "Ogólne")


@dataclass(frozen=True)
class AIComparisonInsight:
    summary: str
    biggest_improvements: tuple[str, ...]
    remaining_problems: tuple[str, ...]
    regressions: tuple[str, ...]


@dataclass(frozen=True)
class AIAnalysis:
    """Interpretacja AI – teksty po polsku; żadnych ocen, priorytetów ani nowych problemów."""

    executive_summary: str
    business_interpretation: str
    client_summary: str
    seo: str
    technical: str
    performance: str
    accessibility: str
    ux: str
    top_recommendations: tuple[AIRecommendation, ...]
    implementation_order: tuple[str, ...]
    quick_wins_commentary: str
    strengths_commentary: str
    risk_notes: tuple[str, ...]
    data_gaps: tuple[str, ...] = ()
    comparison: AIComparisonInsight | None = None

    def category_texts(self) -> tuple[tuple[str, str], ...]:
        """(klucz kategorii, interpretacja) w kolejności raportu."""
        return (
            ("seo", self.seo),
            ("technical", self.technical),
            ("performance", self.performance),
            ("accessibility", self.accessibility),
            ("ux", self.ux),
        )


#: Pola tekstowe analizy: nazwa JSON → limit (nazwa limitu w ``AnalysisLimits``).
_TEXT_FIELDS = (
    ("executive_summary", "summary_chars"),
    ("business_interpretation", "text_chars"),
    ("client_summary", "text_chars"),
    ("seo_interpretation", "text_chars"),
    ("technical_interpretation", "text_chars"),
    ("performance_interpretation", "text_chars"),
    ("accessibility_interpretation", "text_chars"),
    ("ux_interpretation", "text_chars"),
    ("quick_wins_commentary", "text_chars"),
    ("strengths_commentary", "text_chars"),
)
_LIST_FIELDS = (
    ("implementation_order", "steps", True),
    ("risk_notes", "notes", True),
    ("data_gaps", "notes", False),  # (nazwa, limit, wymagane)
)
_COMPARISON_LISTS = ("biggest_improvements", "remaining_problems", "regressions")
ANALYSIS_FIELDS = (
    *(name for name, _limit in _TEXT_FIELDS),
    "top_recommendations",
    *(name for name, _limit, _required in _LIST_FIELDS),
    "comparison",
)


def _is_array(value: object) -> bool:
    """Tablica JSON – lista z ``json.loads`` albo krotka z zamrożonej odpowiedzi providera."""
    return isinstance(value, list | tuple)


class _Validator:
    def __init__(self, limits: AnalysisLimits) -> None:
        self.limits = limits
        self.warnings: list[str] = []

    def fail(self, code: str, message: str) -> AIInvalidResponseError:
        # provider_id uzupełnia wywołujący (``parse_analysis``) – tu tylko kod i opis
        return AIInvalidResponseError("", f"Odpowiedź AI jest niepoprawna: {message}.", code=code)

    def clip(self, name: str, text: str, limit: int) -> str:
        text = " ".join(text.split())
        if len(text) <= limit:
            return text
        self.warnings.append(f"Skrócono zbyt długie pole „{name}”.")
        return text[: max(1, limit - 1)].rstrip() + "…"

    def text(self, data: Mapping[str, Any], name: str, limit: int) -> str:
        if name not in data:
            raise self.fail(f"missing_field:{name}", f"brak pola „{name}”")
        value = data[name]
        if not isinstance(value, str):
            raise self.fail(f"wrong_type:{name}", f"pole „{name}” musi być tekstem")
        if not value.strip():
            raise self.fail(f"empty_field:{name}", f"pole „{name}” jest puste")
        return self.clip(name, value, limit)

    def strings(
        self, data: Mapping[str, Any], name: str, limit: int, *, required: bool = True
    ) -> tuple[str, ...]:
        if name not in data:
            if required:
                raise self.fail(f"missing_field:{name}", f"brak pola „{name}”")
            return ()
        value = data[name]
        if not _is_array(value) or not all(isinstance(item, str) for item in value):
            raise self.fail(f"wrong_type:{name}", f"pole „{name}” musi być listą tekstów")
        items = [item for item in value if item.strip()]
        if len(items) > limit:
            self.warnings.append(f"Pominięto nadmiarowe pozycje pola „{name}”.")
        return tuple(self.clip(name, item, self.limits.item_chars) for item in items[:limit])

    def recommendations(self, data: Mapping[str, Any]) -> tuple[AIRecommendation, ...]:
        name = "top_recommendations"
        if name not in data:
            raise self.fail(f"missing_field:{name}", f"brak pola „{name}”")
        value = data[name]
        if not _is_array(value):
            raise self.fail(f"wrong_type:{name}", "rekomendacje muszą być listą")
        result = []
        for item in value:
            if not isinstance(item, Mapping):
                raise self.fail(f"wrong_type:{name}", "rekomendacja musi być obiektem")
            title, detail, area = item.get("title"), item.get("detail"), item.get("area")
            if not isinstance(title, str) or not isinstance(detail, str) or not title.strip():
                raise self.fail(f"wrong_type:{name}", "rekomendacja wymaga tytułu i opisu")
            if not isinstance(area, str) or area not in AREAS:
                self.warnings.append("Nieznany obszar rekomendacji zastąpiono „Ogólne”.")
                area = "general"
            result.append(
                AIRecommendation(
                    self.clip(name, title, 160),
                    self.clip(name, detail, self.limits.item_chars),
                    area,
                )
            )
        if not result:
            raise self.fail(f"empty_field:{name}", "brak rekomendacji")
        if len(result) > self.limits.recommendations:
            self.warnings.append("Pominięto nadmiarowe rekomendacje.")
        return tuple(result[: self.limits.recommendations])

    def comparison(self, data: Mapping[str, Any], expected: bool) -> AIComparisonInsight | None:
        raw = data.get("comparison")
        if not expected:
            if raw not in (None, {}, ""):
                self.warnings.append("Pominięto część porównawczą – audyt nie jest porównaniem.")
            return None
        if not isinstance(raw, Mapping):
            raise self.fail("missing_field:comparison", "brak części porównawczej")
        summary = self.text(raw, "summary", self.limits.text_chars)
        lists = [
            self.strings(raw, name, self.limits.notes, required=True) for name in _COMPARISON_LISTS
        ]
        return AIComparisonInsight(summary, lists[0], lists[1], lists[2])


def parse_analysis(
    data: object,
    *,
    provider_id: str,
    comparison_expected: bool,
    limits: AnalysisLimits | None = None,
) -> tuple[AIAnalysis, tuple[str, ...]]:
    """Waliduje odpowiedź modelu; zwraca (analiza, ostrzeżenia) albo ``AIInvalidResponseError``."""
    validator = _Validator(limits or AnalysisLimits())
    try:
        if not isinstance(data, Mapping):
            raise validator.fail("wrong_type:root", "odpowiedź nie jest obiektem JSON")
        unknown = sorted(set(data) - set(ANALYSIS_FIELDS))
        if unknown:
            validator.warnings.append(f"Pominięto nieznane pola odpowiedzi: {', '.join(unknown)}.")
        texts = {
            name: validator.text(data, name, getattr(validator.limits, limit))
            for name, limit in _TEXT_FIELDS
        }
        lists = {
            name: validator.strings(data, name, getattr(validator.limits, limit), required=required)
            for name, limit, required in _LIST_FIELDS
        }
        analysis = AIAnalysis(
            executive_summary=texts["executive_summary"],
            business_interpretation=texts["business_interpretation"],
            client_summary=texts["client_summary"],
            seo=texts["seo_interpretation"],
            technical=texts["technical_interpretation"],
            performance=texts["performance_interpretation"],
            accessibility=texts["accessibility_interpretation"],
            ux=texts["ux_interpretation"],
            top_recommendations=validator.recommendations(data),
            implementation_order=lists["implementation_order"],
            quick_wins_commentary=texts["quick_wins_commentary"],
            strengths_commentary=texts["strengths_commentary"],
            risk_notes=lists["risk_notes"],
            data_gaps=lists["data_gaps"],
            comparison=validator.comparison(data, comparison_expected),
        )
    except AIInvalidResponseError as error:
        raise AIInvalidResponseError(provider_id, str(error), code=error.provider_code) from None
    return analysis, tuple(validator.warnings)


def analysis_texts(analysis: AIAnalysis) -> Iterable[str]:
    """Wszystkie teksty analizy (kontrola liczb, prywatność, wyszukiwanie)."""
    yield from (
        analysis.executive_summary,
        analysis.business_interpretation,
        analysis.client_summary,
        analysis.quick_wins_commentary,
        analysis.strengths_commentary,
    )
    for _key, text in analysis.category_texts():
        yield text
    for item in analysis.top_recommendations:
        yield item.title
        yield item.detail
    yield from analysis.implementation_order
    yield from analysis.risk_notes
    yield from analysis.data_gaps
    if analysis.comparison is not None:
        yield analysis.comparison.summary
        yield from analysis.comparison.biggest_improvements
        yield from analysis.comparison.remaining_problems
        yield from analysis.comparison.regressions


def _number_variants(value: str) -> set[str]:
    cleaned = value.replace(",", ".")
    variants = {cleaned}
    try:
        number = float(cleaned)
    except ValueError:
        return variants
    variants.add(f"{number:g}")
    if number.is_integer():
        variants.add(str(int(number)))
    return variants


def unverified_claims(analysis: AIAnalysis, context_json: str) -> tuple[str, ...]:
    """Ostrzeżenia o liczbach, których nie ma w danych audytu (procenty, kwoty pieniędzy).

    AI ma zakaz podawania nieudowodnionych procentów i kwot – to lokalna kontrola po fakcie;
    wynik trafia do ostrzeżeń analizy (widocznych w aplikacji i raporcie).
    """
    known: set[str] = set()
    for token in re.findall(r"\d+(?:[.,]\d+)?", context_json):
        known |= _number_variants(token)
    warnings: list[str] = []
    for text in analysis_texts(analysis):
        for match in _NUMBER_CLAIM.finditer(text):
            if not (_number_variants(match.group(1)) & known):
                warnings.append(f"Wartość procentowa spoza danych audytu: „{match.group(0)}”.")
        for match in _MONEY.finditer(text):
            warnings.append(f"Kwota pieniężna spoza danych audytu: „{match.group(0).strip()}”.")
    return tuple(dict.fromkeys(warnings))  # bez powtórzeń, w kolejności wystąpienia


# --- rekord analizy ----------------------------------------------------------------------------


@dataclass(frozen=True)
class AIAnalysisRecord:
    """Zapis analizy AI przy audycie – bez klucza API i bez kontekstu wysłanego do modelu."""

    audit_id: str
    scope: str
    selection: AISelection
    status: AIAnalysisStatus
    generated_at: datetime
    analysis: AIAnalysis | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    calls: int = 0
    duration_ms: float = 0.0
    prompt_version: str = ""
    context_stats: tuple[tuple[str, int], ...] = ()
    warnings: tuple[str, ...] = ()
    error_code: str = ""
    error_title: str = ""
    error_message: str = ""
    error_action: str = ""  # sugerowana akcja: "settings" (Ustawienia → AI i API) albo "retry"

    @property
    def ready(self) -> bool:
        return self.status is AIAnalysisStatus.READY and self.analysis is not None

    def to_dict(self) -> dict[str, Any]:
        analysis = self.analysis
        return {
            "format": "audyt-stron-ai-analysis",
            "version": ANALYSIS_FORMAT_VERSION,
            "audit_id": self.audit_id,
            "scope": self.scope,
            "selection": self.selection.to_record(),
            "status": self.status.value,
            "generated_at": self.generated_at.isoformat(),
            "analysis": _analysis_dict(analysis) if analysis is not None else None,
            "usage": {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
                "total_tokens": self.usage.total_tokens,
                "reasoning_tokens": self.usage.reasoning_tokens,
                "cached_input_tokens": self.usage.cached_input_tokens,
            },
            "calls": self.calls,
            "duration_ms": round(self.duration_ms, 1),
            "prompt_version": self.prompt_version,
            "context_stats": [[name, value] for name, value in self.context_stats],
            "warnings": list(self.warnings),
            "error": {
                "code": self.error_code,
                "title": self.error_title,
                "message": self.error_message,
                "action": self.error_action,
            },
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, payload: str) -> AIAnalysisRecord:
        try:
            data = json.loads(payload)
            return cls.from_dict(data)
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError(f"Uszkodzony zapis analizy AI: {error}") from None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AIAnalysisRecord:
        if data.get("format") != "audyt-stron-ai-analysis":
            raise ValueError("To nie jest zapis analizy AI.")
        if data.get("version") != ANALYSIS_FORMAT_VERSION:
            raise ValueError(f"Nieobsługiwana wersja analizy AI: {data.get('version')!r}")
        raw_analysis = data.get("analysis")
        analysis = _analysis_from_dict(raw_analysis) if isinstance(raw_analysis, Mapping) else None
        raw_usage, raw_error = data.get("usage"), data.get("error")
        usage: Mapping[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        error: Mapping[str, Any] = raw_error if isinstance(raw_error, dict) else {}

        def number(value: object) -> int | None:
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        return cls(
            audit_id=str(data["audit_id"]),
            scope=str(data["scope"]),
            selection=AISelection.from_record(data["selection"]),
            status=AIAnalysisStatus(data["status"]),
            generated_at=datetime.fromisoformat(str(data["generated_at"])),
            analysis=analysis,
            usage=TokenUsage(
                number(usage.get("input_tokens")),
                number(usage.get("output_tokens")),
                number(usage.get("total_tokens")),
                number(usage.get("reasoning_tokens")),
                number(usage.get("cached_input_tokens")),
            ),
            calls=int(data.get("calls") or 0),
            duration_ms=float(data.get("duration_ms") or 0.0),
            prompt_version=str(data.get("prompt_version") or ""),
            context_stats=tuple(
                (str(name), int(value)) for name, value in data.get("context_stats") or ()
            ),
            warnings=tuple(str(item) for item in data.get("warnings") or ()),
            error_code=str(error.get("code") or ""),
            error_title=str(error.get("title") or ""),
            error_message=str(error.get("message") or ""),
            error_action=str(error.get("action") or ""),
        )


def _analysis_dict(analysis: AIAnalysis) -> dict[str, Any]:
    comparison = analysis.comparison
    return {
        "executive_summary": analysis.executive_summary,
        "business_interpretation": analysis.business_interpretation,
        "client_summary": analysis.client_summary,
        "seo_interpretation": analysis.seo,
        "technical_interpretation": analysis.technical,
        "performance_interpretation": analysis.performance,
        "accessibility_interpretation": analysis.accessibility,
        "ux_interpretation": analysis.ux,
        "top_recommendations": [
            {"title": item.title, "detail": item.detail, "area": item.area}
            for item in analysis.top_recommendations
        ],
        "implementation_order": list(analysis.implementation_order),
        "quick_wins_commentary": analysis.quick_wins_commentary,
        "strengths_commentary": analysis.strengths_commentary,
        "risk_notes": list(analysis.risk_notes),
        "data_gaps": list(analysis.data_gaps),
        "comparison": None
        if comparison is None
        else {
            "summary": comparison.summary,
            "biggest_improvements": list(comparison.biggest_improvements),
            "remaining_problems": list(comparison.remaining_problems),
            "regressions": list(comparison.regressions),
        },
    }


def _analysis_from_dict(data: Mapping[str, Any]) -> AIAnalysis:
    """Odczyt zapisanej analizy – ta sama walidacja co dla odpowiedzi modelu (bez ostrzeżeń)."""
    analysis, _warnings = parse_analysis(
        data, provider_id="", comparison_expected=isinstance(data.get("comparison"), Mapping)
    )
    return analysis
