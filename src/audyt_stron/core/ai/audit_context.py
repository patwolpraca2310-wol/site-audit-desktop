"""Etap 21: centralny builder kontekstu AI (``AuditAIContext``) z gotowego wyniku audytu.

AI nie jest silnikiem audytu – dostaje wyłącznie skondensowane, strukturalne dane, które silniki
Etapów 1–20 już wyliczyły i zapisały w ``AuditSnapshot`` (oraz – dla porównania – w gotowym
``ComparisonResult``). Kontekst powstaje z ``ReportDocument``: te same etykiety, priorytety,
agregaty Performance, fakty kategorii i porównanie co w raporcie, już oczyszczone ``Sanitizerem``
(klucze API, ``Authorization``, ciasteczka, tokeny, lokalne ścieżki) i bez fragmentów kodu,
selektorów ani dowodów technicznych. Nie trafia tu pełny HTML, treść stron, dziennik ani dane
bazy.

Rozmiar jest ograniczony (``AIContextLimits``): najważniejsze problemy, przykłady adresów i
agregaty zamiast pełnych list. Pełne liczniki (priorytety, problemy w kategoriach, strony) są
zawsze wysyłane, a ``stats`` mówi, ile elementów źródłowych pominięto – model wie, że widzi
wybór, a nie całość. Builder jest deterministyczny: ten sam snapshot daje ten sam JSON.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from audyt_stron.core.ai.models import freeze_json, thaw_json
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.perf.findings import format_metric
from audyt_stron.core.perf.models import FormFactor
from audyt_stron.core.reporting.builder import build_report
from audyt_stron.core.reporting.models import (
    ReportDocument,
    ReportFinding,
    ReportLimits,
    ReportSettings,
)
from audyt_stron.core.reporting.privacy import Sanitizer

CONTEXT_FORMAT_VERSION = 1
_CATEGORY_KEYS = ("seo", "technical", "performance", "accessibility", "ux")


@dataclass(frozen=True)
class AIContextLimits:
    """Budżet kontekstu. Domyślnie ok. 15–25 tys. znaków JSON dla typowego audytu; twardy limit
    ``max_chars`` (≈ 15–20 tys. tokenów) – po jego przekroczeniu kontekst jest kolejno zwężany
    (mniej przykładów adresów, problemów kategorii, list), nigdy kosztem liczników całości."""

    top_problems: int = 15
    quick_wins: int = 10
    strengths: int = 10
    manual_review: int = 10
    findings_per_category: int = 6
    example_urls: int = 3
    plan_items: int = 5
    pages: int = 8
    facts: int = 12
    comparison_items: int = 8
    text_chars: int = 320
    max_chars: int = 60_000


#: Kolejne zwężenia, gdy kontekst przekracza ``max_chars`` (deterministyczna kolejność).
_REDUCTIONS: tuple[dict[str, int], ...] = (
    {"example_urls": 1, "text_chars": 220},
    {"findings_per_category": 3, "pages": 4, "facts": 8},
    {"top_problems": 10, "quick_wins": 6, "manual_review": 5, "comparison_items": 5},
    {"text_chars": 120, "example_urls": 0, "plan_items": 3},
    {"top_problems": 6, "quick_wins": 4, "strengths": 5, "findings_per_category": 2},
)


@dataclass(frozen=True)
class AuditAIContext:
    """Niezmienny kontekst AI jednego audytu (albo porównania BEFORE / AFTER)."""

    audit_id: str
    comparison_before_id: str
    payload: Mapping[str, Any]  # zamrożony JSON
    stats: tuple[tuple[str, int], ...]

    @property
    def is_comparison(self) -> bool:
        return bool(self.comparison_before_id)

    def to_json(self) -> str:
        """Deterministyczny JSON wysyłany do modelu (kolejność pól z buildera)."""
        return json.dumps(thaw_json(self.payload), ensure_ascii=False, separators=(",", ":"))

    @property
    def size_chars(self) -> int:
        return len(self.to_json())

    def stat(self, name: str) -> int:
        return dict(self.stats).get(name, 0)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def _number(value: float | None) -> int | float | None:
    """Liczba z porównania (wynik 0–100 jako liczba całkowita); ``None`` – brak danych."""
    if value is None:
        return None
    return int(value) if float(value).is_integer() else round(value, 2)


def _delta(before: float | None, after: float | None) -> int | float | None:
    if before is None or after is None:
        return None
    return _number(after - before)


def _deep_clean(value: Any, clean: Sanitizer) -> Any:
    """Ostatnia kontrola prywatności wszystkich tekstów kontekstu (przed wysłaniem)."""
    if isinstance(value, str):
        return clean.text(value)
    if isinstance(value, dict):
        return {key: _deep_clean(item, clean) for key, item in value.items()}
    if isinstance(value, list):
        return [_deep_clean(item, clean) for item in value]
    return value


class _Builder:
    def __init__(
        self,
        snapshot: AuditSnapshot,
        document: ReportDocument,
        limits: AIContextLimits,
    ) -> None:
        self.snapshot = snapshot
        self.document = document
        self.limits = limits
        self.sent_findings: set[str] = set()

    def finding(self, item: ReportFinding, *, detailed: bool) -> dict[str, Any]:
        limits = self.limits
        self.sent_findings.add(item.rule_id)
        data: dict[str, Any] = {
            "title": _clip(item.title, 200),
            "category": item.category_label,
            "priority": item.priority_label,
            "severity": item.severity_label,
            "affected_pages": item.affected_pages,
            "occurrences": item.occurrences,
            "quick_win": item.quick_win,
        }
        if detailed:
            data.update(
                {
                    "effort": item.effort_label,
                    "impacts": list(item.impacts),
                    "confidence": item.confidence_label or None,
                    "source": item.source_label,
                    "description": _clip(item.description, limits.text_chars),
                    "recommendation": _clip(item.recommendation, limits.text_chars),
                    "example_urls": list(item.urls[: limits.example_urls]),
                }
            )
        return data

    def build(self, comparison: bool) -> dict[str, Any]:
        document, snapshot, limits = self.document, self.snapshot, self.limits
        meta = document.meta
        automatic = [item for item in snapshot.findings if not item.manual_review]
        payload: dict[str, Any] = {
            "format_version": CONTEXT_FORMAT_VERSION,
            "audit": {
                "kind": meta.audit_kind_label,
                "target": meta.target,
                "site_name": meta.site_name,
                "domain": snapshot.domain or None,
                "finished_at": f"{meta.finished_at:%Y-%m-%d %H:%M}",
                "analysed_pages": meta.analysed_pages,
                "skipped_pages": meta.skipped_pages,
                "partial": meta.partial,
                "scoring_methodology": meta.scoring_version,
                "scope": [[label, value] for label, value in meta.scope],
            },
            "deterministic_summary": {
                "headline": _clip(document.headline, limits.text_chars),
                "text": _clip(document.summary_text, 2 * limits.text_chars),
            },
            "score": {
                "overall": document.overall_score,
                "quality_band": document.quality_label or None,
                "categories": [
                    {
                        "key": item.key,
                        "name": item.label,
                        "score": item.score,
                        "quality_band": item.quality_label or None,
                        "data": item.availability_label,
                        "weight_percent": round(item.weight * 100),
                    }
                    for item in document.categories
                ],
                "missing_data_categories": [
                    item.label for item in document.categories if not item.available
                ],
                "note": "Kategoria bez danych nie jest liczona jako 0 i nie wpływa na wynik.",
            },
            "coverage": [
                {"area": item.label, "status": item.status_label, "pages": item.pages}
                for item in document.coverage
            ],
            "priorities": {
                **{item.label: item.value for item in document.priorities},
                "quick_wins": document.quick_win_count,
                "manual_review": document.manual_review_total,
                "automatic_problems_total": document.findings_total,
            },
            "top_problems": [
                self.finding(item, detailed=True)
                for item in document.top_problems[: limits.top_problems]
            ],
            "quick_wins": [
                self.finding(item, detailed=True)
                for item in document.quick_wins[: limits.quick_wins]
            ],
            "strengths": [_clip(item, 240) for item in document.strengths[: limits.strengths]],
            "repair_plan": [
                {
                    "stage": stage.title,
                    "description": stage.description,
                    "tasks_total": stage.total,
                    "examples": [
                        _clip(item.title, 160) for item in stage.items[: limits.plan_items]
                    ],
                }
                for stage in document.plan
            ],
            "categories": self.categories(),
            "performance": self.performance(),
            "accessibility": {
                "violations_by_impact": {item.label: item.value for item in document.accessibility}
                or None,
                "facts": self.facts(document.accessibility_facts),
                "manual_review": [
                    {
                        "title": _clip(item.title, 200),
                        "category": item.category_label,
                        "affected_pages": item.affected_pages,
                    }
                    for item in document.manual_review[: limits.manual_review]
                ],
            },
            "ux": {
                "facts": self.facts(document.ux_facts),
                "findings_by_confidence": dict(
                    sorted(
                        Counter(
                            item.confidence or "brak" for item in automatic if item.category == "ux"
                        ).items()
                    )
                ),
            },
            "site": self.site() if document.is_site else None,
            "comparison": self.comparison() if comparison else None,
        }
        return payload

    def facts(self, items: Sequence[Any]) -> list[list[str]]:
        return [[item.label, _clip(item.value, 160)] for item in items[: self.limits.facts]]

    def categories(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for section in self.document.sections:
            category = section.category
            result[section.key] = {
                "name": section.title,
                "score": category.score if category is not None else None,
                "data": category.availability_label if category is not None else None,
                "problems_total": section.findings_total,
                "problems": [
                    self.finding(item, detailed=False)
                    for item in section.findings[: self.limits.findings_per_category]
                ],
                "facts": self.facts(section.facts),
            }
        return result

    def performance(self) -> dict[str, Any] | None:
        performance = self.document.performance
        if performance is None:
            return None
        return {
            "aggregated_median_of_pages": performance.aggregated,
            "lighthouse_scores": [
                {"profile": mode.label, "score": mode.score, "measured_pages": mode.pages}
                for mode in performance.modes
            ],
            "lab_metrics": [
                {
                    "metric": item.label,
                    "key": item.key,
                    "profile": item.mode_label,
                    "value": item.display,
                    "rating": item.rating_label,
                }
                for item in performance.lab
            ],
            "ttfb": self.ttfb(),
            "inp": [
                {"profile": item.mode_label, "value": item.display, "rating": item.rating_label}
                for item in performance.field
                if item.key == "inp"
            ]
            or None,
            "note": "INP pochodzi wyłącznie z danych rzeczywistych użytkowników (CrUX); "
            "null oznacza brak danych, a nie dobry wynik.",
            "field_data": [
                {
                    "metric": item.label,
                    "key": item.key,
                    "profile": item.mode_label,
                    "value": item.display,
                    "rating": item.rating_label,
                }
                for item in performance.field
            ]
            or None,
        }

    def ttfb(self) -> list[dict[str, Any]]:
        """TTFB z pomiarów laboratoryjnych (mediana stron) – metryka spoza wykresów raportu."""
        rows = []
        for mode in FormFactor:
            values = [
                item.value
                for item in self.snapshot.performance
                if item.key == "ttfb"
                and item.mode == mode.value
                and item.source != "browser"
                and not item.label.endswith(" field")
                and item.value is not None
            ]
            if values:
                value = float(statistics.median(values))
                rows.append({"profile": mode.label, "value": format_metric("ttfb", value)})
        return rows

    def site(self) -> dict[str, Any]:
        pages = self.snapshot.pages
        classes = Counter(
            f"{page.status // 100}xx" if page.status is not None else "brak odpowiedzi"
            for page in pages
        )
        important = [
            page
            for page in self.document.page_details
            if page.problems or page.error or (page.status is not None and page.status >= 400)
        ]
        return {
            "pages_total": len(pages),
            "http_status_classes": dict(sorted(classes.items())),
            "pages_with_errors": sum(1 for page in pages if page.error),
            "pages_with_p1_p2": sum(
                1
                for page in pages
                if any(
                    item.priority in ("p1", "p2") and not item.manual_review
                    for item in page.findings
                )
            ),
            "most_important_pages": [
                {
                    "url": page.url,
                    "http_status": page.status,
                    "score": page.score,
                    "problems": page.problems,
                    "top_issue": page.top_issues[0] if page.top_issues else None,
                }
                for page in important[: self.limits.pages]
            ],
            "structure_facts": self.facts(self.document.structure_facts),
        }

    def comparison(self) -> dict[str, Any] | None:
        comparison = self.document.comparison
        if comparison is None:
            return None
        limit = self.limits.comparison_items
        changes = {
            state: {"total": total, "examples": [_clip(item.title, 160) for item in items[:limit]]}
            for state, items, total in comparison.changes
        }
        overall = comparison.overall
        return {
            "before": {
                "finished_at": f"{comparison.before_finished_at:%Y-%m-%d %H:%M}",
                "score": _number(overall.numeric_before),
            },
            "after": {
                "finished_at": f"{comparison.after_finished_at:%Y-%m-%d %H:%M}",
                "score": _number(overall.numeric_after),
            },
            "overall_delta": _delta(overall.numeric_before, overall.numeric_after),
            "counts": {item.key: item.value for item in comparison.counts},
            "categories": [
                {
                    "name": item.label,
                    "before": _number(item.numeric_before),
                    "after": _number(item.numeric_after),
                    "delta": _delta(item.numeric_before, item.numeric_after),
                    "state": item.state_label,
                }
                for item in comparison.categories
            ],
            "top_improvements": [_clip(item.title, 200) for item in comparison.top_improvements],
            "top_regressions": [_clip(item.title, 200) for item in comparison.top_regressions],
            "changes": changes,
            "domain_warning": comparison.domain_warning or None,
        }


def _document(
    snapshot: AuditSnapshot,
    comparison: ComparisonResult | None,
    secrets: Iterable[str],
    limits: AIContextLimits,
) -> ReportDocument:
    report_limits = replace(
        ReportLimits(),
        top_problems=max(limits.top_problems, 1),
        quick_wins=max(limits.quick_wins, 1),
        plan_items=max(limits.plan_items, 1),
        section_findings=max(limits.findings_per_category, 1),
        findings_table=1000,
        urls_per_finding=max(limits.example_urls, 0),
        manual_review=max(limits.manual_review, 1),
        page_details=max(limits.pages, 1),
        comparison_items=max(limits.comparison_items, 1),
        text_chars=max(limits.text_chars, 1),
    )
    settings = ReportSettings(
        show_manual_review=True, show_technical_details=False, limits=report_limits
    )
    return build_report(
        snapshot,
        settings,
        comparison=comparison,
        secrets=secrets,
        generated_at=snapshot.finished_at,  # bez znacznika czasu budowy – determinizm
        historical=True,
    )


def build_audit_context(
    snapshot: AuditSnapshot,
    *,
    comparison: ComparisonResult | None = None,
    secrets: Iterable[str] = (),
    limits: AIContextLimits | None = None,
) -> AuditAIContext:
    """Kontekst AI z zapisanego audytu – bez pomiarów, przeliczeń i dostępu do sieci."""
    if comparison is not None and comparison.after.audit_id != snapshot.audit_id:
        raise ValueError("Kontekst porównania musi opisywać audyt AFTER.")
    known = tuple(secrets)
    clean = Sanitizer(known)
    current = limits or AIContextLimits()
    reductions = 0
    while True:
        document = _document(snapshot, comparison, known, current)
        builder = _Builder(snapshot, document, current)
        payload = _deep_clean(builder.build(comparison is not None), clean)
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(text) <= current.max_chars or reductions >= len(_REDUCTIONS):
            break
        current = replace(current, **_REDUCTIONS[reductions])
        reductions += 1
    automatic = [item for item in snapshot.findings if not item.manual_review]
    stats = (
        ("findings_total", len(automatic)),
        ("findings_sent", len(builder.sent_findings)),
        ("top_problems_sent", len(payload["top_problems"])),
        ("quick_wins_total", document.quick_win_count),
        ("quick_wins_sent", len(payload["quick_wins"])),
        ("strengths_total", len(document.strengths)),
        ("strengths_sent", len(payload["strengths"])),
        ("manual_review_total", document.manual_review_total),
        ("manual_review_sent", len(payload["accessibility"]["manual_review"])),
        ("pages_total", len(snapshot.pages)),
        (
            "pages_sent",
            len(payload["site"]["most_important_pages"]) if payload["site"] else 0,
        ),
        ("size_reductions", reductions),
    )
    payload["context_limits"] = {
        "note": "Listy są wyborem najważniejszych pozycji; liczby „_total” opisują całość audytu.",
        **dict(stats),
    }
    final = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    stats = (*stats, ("context_chars", len(final)))
    return AuditAIContext(
        audit_id=snapshot.audit_id,
        comparison_before_id=comparison.before.audit_id if comparison is not None else "",
        payload=freeze_json(payload),
        stats=stats,
    )
