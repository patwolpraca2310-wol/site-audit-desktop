"""Budowanie ``ReportDocument`` z zapisanego snapshotu (i opcjonalnie wyniku porównania).

Zasady:

* jedynym źródłem danych jest ``AuditSnapshot`` – bieżący audyt także trafia tu jako snapshot
  (ten sam, który zapisuje historia), więc raport bieżący i historyczny powstają identycznie,
* nic nie jest mierzone ani przeliczane: wynik, klasy jakości, priorytety, summary, coverage i
  findings pochodzą z wartości zapisanych w snapshotcie; porównanie przychodzi jako gotowy
  ``ComparisonResult`` (nie jest wyliczane ponownie),
* etykiety pochodzą z istniejących enumów silnika (bez kopiowania słowników),
* wszystkie teksty przechodzą przez ``Sanitizer`` (sekrety, lokalne ścieżki),
* listy są przycinane zgodnie z ``ReportLimits`` z jawną informacją o pominiętych pozycjach,
* kolejność jest stała (kolejność snapshotu albo sortowanie stabilne) – ten sam snapshot i te
  same ustawienia dają ten sam dokument (poza czasem wygenerowania).
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, TypeVar
from urllib.parse import urlsplit

from audyt_stron import __version__
from audyt_stron.core.ai.analysis import (
    AREA_LABELS,
    AUDIT_SCOPE,
    AIAnalysisRecord,
    comparison_scope,
)
from audyt_stron.core.assessment.config import QUALITY_THRESHOLDS, ScoreCategory
from audyt_stron.core.assessment.models import (
    REPAIR_PLAN_STAGES,
    DataAvailability,
    Effort,
    ImpactArea,
    PriorityLevel,
)
from audyt_stron.core.audit.models import IssueScope, IssueSource, RuleStatus, Severity
from audyt_stron.core.comparison.models import (
    ChangeState,
    ComparisonResult,
    CounterDelta,
    FindingChange,
    MetricDelta,
    ScoreDelta,
)
from audyt_stron.core.history.models import (
    AuditSnapshot,
    JsonValue,
    PageSnapshot,
    SnapshotFinding,
    SnapshotMetric,
    SnapshotStatus,
    SnapshotSummary,
)
from audyt_stron.core.models import AuditKind, RenderMode
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.perf.findings import format_bytes, format_metric
from audyt_stron.core.perf.models import METRICS, FormFactor, Rating, rate_score
from audyt_stron.core.reporting import charts
from audyt_stron.core.reporting.models import (
    ReportAI,
    ReportAIRecommendation,
    ReportCategory,
    ReportChange,
    ReportChart,
    ReportComparison,
    ReportCount,
    ReportCoverageItem,
    ReportDelta,
    ReportDocument,
    ReportError,
    ReportEvidence,
    ReportFact,
    ReportFinding,
    ReportHighlight,
    ReportHistoryPoint,
    ReportKind,
    ReportLimits,
    ReportMeta,
    ReportMetric,
    ReportModeScore,
    ReportPage,
    ReportPageChange,
    ReportPagePerformance,
    ReportPerformance,
    ReportPlanStage,
    ReportSection,
    ReportSettings,
)
from audyt_stron.core.reporting.privacy import Sanitizer
from audyt_stron.core.site.models import Indexability
from audyt_stron.core.text import plural_pl
from audyt_stron.core.ux.models import Confidence

E = TypeVar("E", bound=Enum)

#: Metryki pokazywane w raporcie Performance (kolejność wykresu i tabel).
REPORT_LAB_METRICS = ("lcp", "cls", "fcp", "tbt", "si", "tti")
CHART_LAB_METRICS = ("lcp", "cls", "fcp", "tbt", "si")
HALF_WIDTH = 440  # wykresy w połowie szerokości strony (czytelna wielkość tekstu)
_TONE_BY_BAND = {
    "very_good": "good",
    "good": "info",
    "needs_improvement": "warn",
    "weak": "bad",
    "very_weak": "bad",
}
_PRIORITY_TONES = {"p1": "bad", "p2": "warn", "p3": "blue", "p4": "neutral"}
_SEVERITY_ORDER = (
    ("critical", "bad"),
    ("high", "warn"),
    ("medium", "blue"),
    ("low", "neutral"),
)
_IMPACT_ORDER = (
    ("critical", "Critical (krytyczne)", "bad"),
    ("serious", "Serious (poważne)", "warn"),
    ("moderate", "Moderate (umiarkowane)", "blue"),
    ("minor", "Minor (drobne)", "neutral"),
)
_SECTION_INTROS = {
    "seo": "Widoczność w wyszukiwarkach: metadane, nagłówki, indeksowanie, linkowanie i sitemap.",
    "technical": "Stan techniczny: kody odpowiedzi, przekierowania, bezpieczeństwo i zasoby.",
    "performance": (
        "Szybkość ładowania i stabilność układu – pomiary laboratoryjne Lighthouse (symulacja "
        "urządzenia i łącza) oraz – jeśli były dostępne – dane rzeczywistych użytkowników."
    ),
    "accessibility": (
        "Automatyczna część audytu dostępności (axe-core i reguły HTML). Nie jest certyfikatem "
        "zgodności z WCAG – część kryteriów wymaga ręcznej weryfikacji."
    ),
    "ux": (
        "Heurystyki UX i konwersji: wezwania do działania, kontakt, formularze, nawigacja i "
        "wygoda na urządzeniach mobilnych. Wyniki o niższej pewności mają mniejszą wagę."
    ),
}
_PLAN_TITLES = {
    "first": ("Najpierw", "Problemy P1–P2: największy wpływ na wynik i użytkowników."),
    "next": ("Następnie", "Problemy P3: istotne usprawnienia po usunięciu krytycznych błędów."),
    "later": ("Później", "Problemy P4: drobne poprawki i dopracowanie."),
}
_SCOPE_KEYS = (
    ("max_pages", "Limit stron"),
    ("max_depth", "Maksymalna głębokość"),
    ("perf_mobile", "Lighthouse Mobile"),
    ("perf_desktop", "Lighthouse Desktop"),
    ("lighthouse_max_pages", "Limit stron Lighthouse"),
    ("use_pagespeed", "PageSpeed Insights"),
    ("run_axe", "axe-core"),
    ("a11y_max_pages", "Limit stron axe-core"),
    ("ux_max_pages", "Limit stron analizy UX"),
    ("respect_robots", "Respektowanie robots.txt"),
    ("use_sitemap", "Sitemap"),
)
RENDER_LABEL = "Renderowanie JavaScript"
_SLUG = re.compile(r"[^a-z0-9]+")


def _label(enum_type: type[E], value: object, default: str = "") -> str:
    try:
        member = enum_type(value)
    except (ValueError, KeyError):
        return default or str(value)
    label = getattr(member, "label", "")
    return str(label) if label else str(value)


def _severity_label(value: str) -> str:
    try:
        return Severity[value.upper()].label
    except KeyError:
        return value


def _number(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _decimal(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def format_datetime(moment: datetime) -> str:
    return f"{moment:%d.%m.%Y, %H:%M}"


def format_date(moment: datetime) -> str:
    return f"{moment:%d.%m.%Y}"


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{_decimal(seconds)} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s"


def _yes_no(value: object) -> str:
    return "tak" if value else "nie"


def slug(text: str) -> str:
    return _SLUG.sub("-", text.lower()).strip("-") or "pozycja"


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def _http_url(address: str) -> str:
    return address if urlsplit(address).scheme in ("http", "https") else ""


T = TypeVar("T")


def _take(items: Sequence[T], limit: int) -> tuple[tuple[T, ...], int]:
    limit = max(0, limit)
    return tuple(items[:limit]), max(0, len(items) - limit)


@dataclass(frozen=True)
class _Context:
    snapshot: AuditSnapshot
    settings: ReportSettings
    limits: ReportLimits
    clean: Sanitizer
    thresholds: tuple[tuple[int, str], ...]

    def tone(self, score: int | None) -> str:
        if score is None:
            return "none"
        for minimum, key in self.thresholds:
            if score >= minimum:
                return _TONE_BY_BAND.get(key, "accent")
        return "bad"


def _thresholds(snapshot: AuditSnapshot) -> tuple[tuple[int, str], ...]:
    """Progi klas jakości zapisane w snapshotcie (raport historyczny używa swojej metodologii);
    stare snapshoty bez progów korzystają z bieżącej konfiguracji."""
    raw = snapshot.methodology.get("quality_thresholds")
    parsed: list[tuple[int, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                minimum, key = item.get("minimum"), item.get("key")
                if isinstance(minimum, int | float) and isinstance(key, str):
                    parsed.append((int(minimum), key))
    if not parsed:
        parsed = [(item.minimum, item.key) for item in QUALITY_THRESHOLDS]
    return tuple(sorted(parsed, reverse=True))


# --- findings -----------------------------------------------------------------------------------


def _finding(item: SnapshotFinding, ctx: _Context) -> ReportFinding:
    limits, clean = ctx.limits, ctx.clean
    url_limit = limits.all_urls_cap if ctx.settings.show_all_urls else limits.urls_per_finding
    urls, urls_omitted = _take(clean.texts(item.affected_urls), url_limit)
    technical = ctx.settings.show_technical_details
    # Ten sam fragment na wielu podstronach to jeden dowód (adresy są już na liście stron).
    unique = list(
        {(entry.detail, entry.snippet, entry.selector): entry for entry in item.evidence}.values()
    )
    evidence_items, evidence_omitted = _take(unique, limits.evidence_per_finding)
    evidence = tuple(
        ReportEvidence(
            url=clean.text(entry.url),
            detail=_clip(clean.text(entry.detail), limits.text_chars),
            snippet=_clip(clean.text(entry.snippet), limits.snippet_chars) if technical else "",
            selector=_clip(clean.text(entry.selector), 160) if technical else "",
            line=entry.line if technical else None,
        )
        for entry in evidence_items
    )
    return ReportFinding(
        rule_id=clean.text(item.rule_id),
        anchor="f-" + slug(item.rule_id),
        category=item.category,
        category_label=_label(ScoreCategory, item.category),
        title=_clip(clean.text(item.title), 300),
        description=_clip(clean.text(item.description), limits.text_chars),
        recommendation=_clip(clean.text(item.recommendation), limits.text_chars),
        severity=item.severity,
        severity_label=_severity_label(item.severity),
        priority=item.priority,
        priority_label=_label(PriorityLevel, item.priority),
        effort_label=_label(Effort, item.effort),
        impacts=tuple(_label(ImpactArea, impact) for impact in item.impacts),
        confidence_label=_label(Confidence, item.confidence) if item.confidence else "",
        status_label=_label(RuleStatus, item.status),
        scope_label=_label(IssueScope, item.scope),
        source_label=_label(IssueSource, item.source),
        occurrences=item.occurrences,
        affected_pages=len(item.affected_urls),
        urls=urls,
        urls_omitted=urls_omitted,
        evidence=evidence,
        evidence_omitted=evidence_omitted,
        quick_win=item.quick_win,
        manual_review=item.manual_review,
        effort=item.effort,
        confidence=item.confidence,
        impact_keys=tuple(item.impacts),
    )


def _automatic(snapshot: AuditSnapshot) -> tuple[SnapshotFinding, ...]:
    return tuple(item for item in snapshot.findings if not item.manual_review)


def _by_ids(
    snapshot: AuditSnapshot, ids: Iterable[str], extra: Iterable[SnapshotFinding], limit: int
) -> tuple[SnapshotFinding, ...]:
    """Zapisana lista (np. Top Problems) uzupełniona kolejnymi pozycjami w zapisanej kolejności."""
    lookup = {item.rule_id: item for item in snapshot.findings}
    chosen: list[SnapshotFinding] = []
    seen: set[str] = set()
    for rule_id in ids:
        item = lookup.get(rule_id)
        if item is not None and rule_id not in seen:
            chosen.append(item)
            seen.add(rule_id)
    for item in extra:
        if len(chosen) >= limit:
            break
        if item.rule_id not in seen:
            chosen.append(item)
            seen.add(item.rule_id)
    return tuple(chosen[:limit])


# --- kategorie, coverage, plan ------------------------------------------------------------------


def _categories(ctx: _Context) -> tuple[ReportCategory, ...]:
    result = []
    for item in ctx.snapshot.categories:
        available = item.availability != DataAvailability.NO_DATA.value and item.score is not None
        result.append(
            ReportCategory(
                key=item.key,
                label=_label(ScoreCategory, item.key, item.label),
                score=item.score if available else None,
                quality_label=item.quality_label if available else "",
                tone=ctx.tone(item.score if available else None),
                available=available,
                availability_label=_label(DataAvailability, item.availability),
                weight=item.effective_weight if available else 0.0,
            )
        )
    return tuple(result)


def _coverage(ctx: _Context) -> tuple[ReportCoverageItem, ...]:
    return tuple(
        ReportCoverageItem(
            key=item.key,
            label=item.label,
            status=item.status,
            status_label=_label(DataAvailability, item.status),
            pages=item.pages,
            detail=_clip(ctx.clean.text(item.detail), 200),
        )
        for item in ctx.snapshot.coverage
    )


def _plan(ctx: _Context) -> tuple[ReportPlanStage, ...]:
    automatic = _automatic(ctx.snapshot)
    stages = []
    for key, levels in REPAIR_PLAN_STAGES:
        values = {level.value for level in levels}
        items = [item for item in automatic if item.priority in values]
        chosen, _omitted = _take(items, ctx.limits.plan_items)
        title, description = _PLAN_TITLES[key]
        stages.append(
            ReportPlanStage(
                key, title, description, tuple(_finding(item, ctx) for item in chosen), len(items)
            )
        )
    return tuple(stages)


# --- Performance ---------------------------------------------------------------------------------


def _page_metrics(
    snapshot: AuditSnapshot,
) -> list[tuple[str, tuple[SnapshotMetric, ...]]]:
    """Metryki przypisane do stron (witryna: prefiks „adres · ” z ``create_snapshot``)."""
    if snapshot.audit_kind != AuditKind.SITE.value:
        url = snapshot.pages[0].url if snapshot.pages else snapshot.target
        return [(url, snapshot.performance)]
    grouped: list[tuple[str, tuple[SnapshotMetric, ...]]] = []
    for page in snapshot.pages:
        prefix = f"{page.url} · "
        metrics = tuple(item for item in snapshot.performance if item.label.startswith(prefix))
        if metrics:
            grouped.append((page.url, metrics))
    return grouped


def _is_field(metric: SnapshotMetric) -> bool:
    return metric.label.endswith(" field")


def _metric(
    key: str, mode: str, value: float | None, source: str = "", *, field_data: bool = False
) -> ReportMetric:
    spec = METRICS.get(key)
    rating = spec.rate(value) if spec is not None else Rating.UNKNOWN
    label = spec.short if spec is not None else key.upper()
    return ReportMetric(
        key=key,
        label=label + (" (dane użytkowników)" if field_data else ""),
        mode=mode,
        mode_label=_label(FormFactor, mode),
        value=value,
        display=format_metric(key, value),
        rating=rating.value,
        rating_label=rating.label,
        good=spec.good if spec is not None else None,
        poor=spec.poor if spec is not None else None,
        source=source,
    )


def _performance(ctx: _Context) -> ReportPerformance | None:
    pages = _page_metrics(ctx.snapshot)
    if not any(metrics for _url, metrics in pages):
        return None
    aggregated = len(pages) > 1
    modes: list[ReportModeScore] = []
    lab: list[ReportMetric] = []
    field: list[ReportMetric] = []
    rows: list[ReportPagePerformance] = []
    for mode in FormFactor:
        scores = [
            item.value
            for _url, metrics in pages
            for item in metrics
            if item.mode == mode.value and item.key == "score" and item.value is not None
        ]
        score = round(statistics.median(scores)) if scores else None
        modes.append(
            ReportModeScore(mode.value, mode.label, score, len(scores), rate_score(score).value)
        )
        for key in REPORT_LAB_METRICS:
            values = [
                item.value
                for _url, metrics in pages
                for item in metrics
                if item.mode == mode.value
                and item.key == key
                and not _is_field(item)
                and item.value is not None
            ]
            if values:
                lab.append(_metric(key, mode.value, float(statistics.median(values))))
        for _url, metrics in pages[:1]:
            for item in metrics:
                if item.mode == mode.value and _is_field(item) and item.value is not None:
                    field.append(
                        _metric(item.key, mode.value, item.value, item.source, field_data=True)
                    )
    for url, metrics in pages:
        for mode in FormFactor:
            values = {
                item.key: item.value
                for item in metrics
                if item.mode == mode.value and not _is_field(item)
            }
            if "score" not in values:
                continue
            score = values.get("score")
            rows.append(
                ReportPagePerformance(
                    url=ctx.clean.text(url),
                    mode_label=mode.label,
                    score=round(score) if score is not None else None,
                    metrics=tuple(
                        (METRICS[key].short, format_metric(key, values.get(key)))
                        for key in ("lcp", "cls", "tbt", "fcp")
                    ),
                )
            )
    shown, omitted = _take(rows, ctx.limits.performance_pages)
    return ReportPerformance(
        modes=tuple(modes),
        lab=tuple(lab),
        field=tuple(field),
        pages=shown,
        pages_omitted=omitted,
        aggregated=aggregated,
    )


# --- sekcje kategorii ----------------------------------------------------------------------------


def _pairs(values: tuple[tuple[str, Any], ...]) -> dict[str, Any]:
    return dict(values)


def _facts(snapshot: AuditSnapshot, ctx: _Context) -> dict[str, tuple[ReportFact, ...]]:
    structure = _pairs(snapshot.structure)
    a11y = _pairs(snapshot.accessibility)
    ux = _pairs(snapshot.ux)
    site = snapshot.audit_kind == AuditKind.SITE.value

    def count(source: dict[str, Any], key: str) -> int | None:
        value = source.get(key)
        return (
            int(value) if isinstance(value, int | float) and not isinstance(value, bool) else None
        )

    def fact(label: str, value: int | None, *, bad_when_positive: bool = True) -> ReportFact | None:
        if value is None:
            return None
        tone = ("bad" if value > 0 else "good") if bad_when_positive else ""
        return ReportFact(label, _number(value), tone)

    def collect(*items: ReportFact | None) -> tuple[ReportFact, ...]:
        return tuple(item for item in items if item is not None)

    seo = collect(
        fact("Strony indeksowalne", count(structure, "indexable"), bad_when_positive=False),
        fact("Strony nieindeksowalne", count(structure, "not_indexable")),
        fact("Strony osierocone", count(structure, "orphan_pages")),
        fact("Niedziałające linki wewnętrzne", count(structure, "broken_links")),
        fact("Problemy sitemap", count(structure, "sitemap_problems")),
        fact("Problemy robots.txt", count(structure, "robots_problems")),
    )
    robots, sitemap = structure.get("robots"), structure.get("sitemap")
    if site and isinstance(robots, str) and robots:
        seo = (*seo, ReportFact("robots.txt", _clip(ctx.clean.text(robots), 160)))
    if site and isinstance(sitemap, str) and sitemap:
        seo = (*seo, ReportFact("Sitemap", _clip(ctx.clean.text(sitemap), 160)))
    technical = collect(
        fact("Przeanalizowane adresy", count(structure, "urls"), bad_when_positive=False),
        fact("Odkryte adresy", count(structure, "discovered"), bad_when_positive=False),
        fact("Maksymalna głębokość", count(structure, "max_depth"), bad_when_positive=False),
        fact("Błędy 4xx", count(structure, "errors_4xx")),
        fact("Błędy 5xx", count(structure, "errors_5xx")),
        fact("Przekierowania", count(structure, "redirects"), bad_when_positive=False),
    )
    accessibility = collect(
        fact("Strony zbadane przez axe-core", count(a11y, "pages"), bad_when_positive=False),
        fact("Naruszone reguły", count(a11y, "rules")),
        fact("Elementy z naruszeniami", count(a11y, "elements")),
        fact("Strony z naruszeniami krytycznymi", count(a11y, "critical_pages")),
        fact(
            "Do ręcznej weryfikacji (incomplete)",
            count(a11y, "manual_review"),
            bad_when_positive=False,
        ),
    )
    ux_facts = collect(
        fact("Strony objęte analizą UX", count(ux, "analysed"), bad_when_positive=False),
        fact(
            "Strony z pomiarem w przeglądarce", count(ux, "measured_pages"), bad_when_positive=False
        ),
        fact("Strony bez wykrytego CTA", count(ux, "pages_without_cta")),
        fact("Strony bez danych kontaktowych", count(ux, "pages_without_contact")),
        fact("Strony z formularzem", count(ux, "pages_with_forms"), bad_when_positive=False),
        fact("Strony z problemami nawigacji", count(ux, "navigation_issues")),
        fact("Strony z problemami mobile", count(ux, "mobile_issues")),
    )
    return {
        "seo": seo if site else (),
        "technical": technical if site else (),
        "accessibility": accessibility,
        "ux": ux_facts,
    }


def _sections(
    ctx: _Context,
    categories: tuple[ReportCategory, ...],
    facts: Mapping[str, tuple[ReportFact, ...]],
    performance: ReportPerformance | None,
) -> tuple[ReportSection, ...]:
    by_key = {item.key: item for item in categories}
    automatic = _automatic(ctx.snapshot)
    chart_keys = {
        "seo": (),
        "technical": (),
        "performance": ("performance-scores", "performance-metrics"),
        "accessibility": ("accessibility",),
        "ux": (),
    }
    sections = []
    for category in ScoreCategory:
        key = category.value
        items = [item for item in automatic if item.category == key]
        chosen, _omitted = _take(items, ctx.limits.section_findings)
        section_facts = facts.get(key, ())
        if key == "performance" and performance is not None:
            section_facts = tuple(
                ReportFact(
                    f"Lighthouse {mode.label}"
                    + (" (mediana stron)" if performance.aggregated else ""),
                    f"{mode.score}/100 · {mode.pages} str." if mode.score is not None else "brak",
                    {"good": "good", "needs_improvement": "warn", "poor": "bad"}.get(
                        mode.rating, ""
                    ),
                )
                for mode in performance.modes
            )
        category_value = by_key.get(key)
        note = ""
        if category_value is not None and not category_value.available:
            note = (
                "Kategoria nie była uruchomiona albo nie dała wystarczających danych – brak "
                "danych nie oznacza wyniku 0 i nie wpływa na wynik ogólny."
            )
        sections.append(
            ReportSection(
                key=key,
                title=category.label,
                category=category_value,
                intro=_SECTION_INTROS[key],
                facts=section_facts,
                findings=tuple(_finding(item, ctx) for item in chosen),
                findings_total=len(items),
                charts=chart_keys[key],
                note=note,
            )
        )
    return tuple(sections)


# --- podstrony -----------------------------------------------------------------------------------


def _indexability(snapshot: AuditSnapshot) -> dict[str, str]:
    """Indeksowalność stron witryny z danych źródłowych snapshotu (``insights``)."""
    insights = snapshot.source_data.get("insights")
    result: dict[str, str] = {}
    if not isinstance(insights, dict):
        return result
    for address, raw in insights.items():
        if not isinstance(raw, dict):
            continue
        status: JsonValue = None
        indexability = raw.get("indexability")
        if isinstance(indexability, dict):
            status = indexability.get("status")
        label = _label(Indexability, status, "—") if isinstance(status, str) else "—"
        result[address] = label
        if urlsplit(address).scheme in ("http", "https"):
            result[url_key(address)] = label
    return result


def _important(page: PageSnapshot) -> tuple[int, int]:
    ranks = [_label_rank(item.priority) for item in page.findings if not item.manual_review] or [9]
    broken = 1 if (page.status is not None and page.status >= 400) or page.error else 0
    return min(ranks) - broken * 10, -len(page.findings)


def _label_rank(priority: str) -> int:
    try:
        return PriorityLevel(priority).rank
    except ValueError:
        return 9


def _pages(ctx: _Context) -> tuple[tuple[ReportPage, ...], int, tuple[ReportPage, ...]]:
    snapshot = ctx.snapshot
    if snapshot.audit_kind != AuditKind.SITE.value:
        return (), 0, ()
    indexability = _indexability(snapshot)

    def page(item: PageSnapshot) -> ReportPage:
        automatic = [finding for finding in item.findings if not finding.manual_review]
        scores = tuple(
            (
                category.key,
                category.score if category.availability != DataAvailability.NO_DATA.value else None,
            )
            for category in item.category_scores
        )
        return ReportPage(
            url=ctx.clean.text(item.url),
            status=item.status,
            score=item.score,
            tone=ctx.tone(item.score),
            kind=item.kind,
            depth=item.depth,
            indexability=indexability.get(item.url) or indexability.get(item.normalized_url) or "—",
            category_scores=scores,
            problems=len(automatic),
            top_issues=tuple(
                _clip(ctx.clean.text(finding.title), 160)
                for finding in automatic[: ctx.limits.page_detail_issues]
            ),
            error=_clip(ctx.clean.text(item.error), 200),
        )

    limit = ctx.limits.pages_table_cap if ctx.settings.show_all_urls else ctx.limits.pages_table
    table, _omitted = _take(snapshot.pages, limit)
    important = [
        item
        for item in snapshot.pages
        if any(
            finding.priority in ("p1", "p2") and not finding.manual_review
            for finding in item.findings
        )
        or (item.status is not None and item.status >= 400)
        or item.error
    ]
    important.sort(key=_important)  # sortowanie stabilne – kolejność crawlera przy remisie
    details, _detail_omitted = _take(important, ctx.limits.page_details)
    return (
        tuple(page(item) for item in table),
        len(snapshot.pages),
        tuple(page(item) for item in details),
    )


# --- historia i porównanie ---------------------------------------------------------------------


def _history(ctx: _Context, history: Sequence[SnapshotSummary]) -> tuple[ReportHistoryPoint, ...]:
    snapshot = ctx.snapshot
    group = snapshot.domain or snapshot.site_name or snapshot.target
    points: dict[str, ReportHistoryPoint] = {}
    for item in history:
        if item.corrupt or item.audit_kind != snapshot.audit_kind or item.group_key != group:
            continue
        if item.finished_at.timestamp() > snapshot.finished_at.timestamp():
            continue
        points[item.audit_id] = ReportHistoryPoint(
            item.audit_id, item.finished_at, item.overall_score, "", False
        )
    points[snapshot.audit_id] = ReportHistoryPoint(
        snapshot.audit_id,
        snapshot.finished_at,
        snapshot.overall_score,
        snapshot.quality_label,
        True,
    )
    ordered = sorted(
        points.values(), key=lambda point: (point.finished_at.timestamp(), point.audit_id)
    )
    if len(ordered) < 2:
        return ()
    return tuple(ordered[-ctx.limits.history_points :])


def _delta_state(delta: float | None, comparable: bool) -> str:
    if not comparable or delta is None:
        return "no_data"
    if delta > 0:
        return ChangeState.IMPROVED.value
    if delta < 0:
        return ChangeState.WORSENED.value
    return ChangeState.UNCHANGED.value


def _signed(value: float | None, formatter: Callable[[float], str] = lambda v: f"{v:g}") -> str:
    if value is None:
        return "—"
    if value > 0:
        return "+" + formatter(value)
    if value < 0:
        return "−" + formatter(-value)
    return "0"


def _score_delta(item: ScoreDelta, label: str) -> ReportDelta:
    state = _delta_state(item.delta, item.comparable)
    return ReportDelta(
        key=item.key,
        label=label,
        before=str(item.before) if item.before is not None else "brak danych",
        after=str(item.after) if item.after is not None else "brak danych",
        delta=_signed(item.delta, lambda value: f"{value:g}") if item.comparable else "—",
        state=state,
        state_label=_label(ChangeState, state, "Brak danych"),
        numeric_before=float(item.before) if item.before is not None else None,
        numeric_after=float(item.after) if item.after is not None else None,
    )


def _metric_display(key: str, unit: str, value: float | None) -> str:
    if value is None:
        return "—"
    if key in METRICS:
        return format_metric(key, value)
    if unit == "B":
        return format_bytes(value)
    if key == "score":
        return f"{value:.0f}"
    return f"{value:g}"


def _metric_delta(item: MetricDelta, ctx: _Context) -> ReportDelta:
    mode = _label(FormFactor, item.mode, item.mode) if item.mode else item.source
    delta = "—"
    if item.delta is not None:
        magnitude = _metric_display(item.key, item.unit, abs(item.delta))
        delta = "0" if item.delta == 0 else ("+" if item.delta > 0 else "−") + magnitude
    return ReportDelta(
        key=item.key,
        label=_clip(ctx.clean.text(item.label), 120) + (f" · {mode}" if mode else ""),
        before=_metric_display(item.key, item.unit, item.before),
        after=_metric_display(item.key, item.unit, item.after),
        delta=delta,
        state=item.state.value,
        state_label=item.state.label
        + ("" if item.significant or item.delta is None else " (w granicach szumu)"),
        numeric_before=item.before,
        numeric_after=item.after,
    )


def _counter_delta(item: CounterDelta, ctx: _Context) -> ReportDelta:
    def show(value: object) -> str:
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:g}"
        return _clip(ctx.clean.text(value), 120)

    delta = item.delta
    state = "unchanged"
    if item.comparable and isinstance(delta, int | float):
        state = "unchanged" if delta == 0 else "changed"
    return ReportDelta(
        key=item.key,
        label=ctx.clean.text(item.label),
        before=show(item.before),
        after=show(item.after),
        delta=_signed(float(delta)) if isinstance(delta, int | float) else "—",
        state=state,
        state_label="Bez zmian" if state == "unchanged" else "Zmiana",
    )


def _finding_state_text(item: SnapshotFinding | None) -> str:
    if item is None:
        return "—"
    pages = len(item.affected_urls)
    return (
        f"{_label(PriorityLevel, item.priority)} · {_severity_label(item.severity)} · "
        f"{pages} {plural_pl(pages, 'strona', 'strony', 'stron')}"
    )


def _change(item: FindingChange, ctx: _Context) -> ReportChange:
    finding = item.finding
    return ReportChange(
        rule_id=ctx.clean.text(finding.rule_id),
        title=_clip(ctx.clean.text(finding.title), 300),
        category_label=_label(ScoreCategory, finding.category),
        state=item.state.value,
        state_label=item.state.label,
        before=_finding_state_text(item.before),
        after=_finding_state_text(item.after),
    )


def _comparison(result: ComparisonResult, ctx: _Context) -> ReportComparison:
    limits = ctx.limits
    category_labels = {item.key: item.label for item in result.after.categories}
    counts = tuple(
        ReportCount(state.value, state.label, result.count(state), tone)
        for state, tone in (
            (ChangeState.RESOLVED, "good"),
            (ChangeState.NEW, "bad"),
            (ChangeState.IMPROVED, "info"),
            (ChangeState.WORSENED, "warn"),
            (ChangeState.UNCHANGED, "neutral"),
            (ChangeState.MANUAL_REVIEW, "none"),
        )
    )
    changes = []
    for state in (
        ChangeState.RESOLVED,
        ChangeState.NEW,
        ChangeState.IMPROVED,
        ChangeState.WORSENED,
    ):
        items = [item for item in result.findings if item.state is state]
        chosen, _omitted = _take(items, limits.comparison_items)
        changes.append((state.value, tuple(_change(item, ctx) for item in chosen), len(items)))
    performance = sorted(result.performance, key=lambda item: not item.significant)
    shown, performance_omitted = _take(performance, limits.comparison_metrics)
    pages = sorted(result.pages, key=lambda item: item.state is ChangeState.UNCHANGED)
    shown_pages, pages_omitted = _take(pages, limits.page_changes)
    return ReportComparison(
        before_audit_id=result.before.audit_id,
        after_audit_id=result.after.audit_id,
        before_finished_at=result.before.finished_at,
        after_finished_at=result.after.finished_at,
        before_site=ctx.clean.text(result.before.site_name or result.before.target),
        after_site=ctx.clean.text(result.after.site_name or result.after.target),
        overall=_score_delta(result.overall, "Wynik ogólny"),
        categories=tuple(
            _score_delta(
                item,
                _label(ScoreCategory, item.key, category_labels.get(item.key, item.label)),
            )
            for item in result.categories
        ),
        counts=counts,
        top_improvements=tuple(
            ReportHighlight(
                _clip(ctx.clean.text(item.title), 200),
                _clip(ctx.clean.text(item.detail), 300),
                item.state.value,
            )
            for item in result.top_improvements
        ),
        top_regressions=tuple(
            ReportHighlight(
                _clip(ctx.clean.text(item.title), 200),
                _clip(ctx.clean.text(item.detail), 300),
                item.state.value,
            )
            for item in result.top_regressions
        ),
        changes=tuple(changes),
        performance=tuple(_metric_delta(item, ctx) for item in shown),
        performance_omitted=performance_omitted,
        accessibility=tuple(_counter_delta(item, ctx) for item in result.accessibility),
        ux=tuple(_counter_delta(item, ctx) for item in result.ux),
        structure=tuple(_counter_delta(item, ctx) for item in result.structure),
        coverage=tuple(_counter_delta(item, ctx) for item in result.coverage),
        pages=tuple(
            ReportPageChange(
                url=ctx.clean.text(item.after_url or item.before_url or item.normalized_url),
                before_score=item.before_score,
                after_score=item.after_score,
                before_status=item.before_status,
                after_status=item.after_status,
                state=item.state.value,
                state_label=item.state.label,
            )
            for item in shown_pages
        ),
        pages_omitted=pages_omitted,
        summary=ctx.clean.text(result.summary),
        domain_warning=ctx.clean.text(result.domain_warning),
    )


# --- wykresy -------------------------------------------------------------------------------------


def _chart(spec: charts.AnyChartSpec) -> ReportChart:
    return ReportChart(spec.key, spec.title, charts.describe(spec), charts.render_svg(spec))


def _charts(
    ctx: _Context,
    *,
    overall: int | None,
    quality_label: str,
    overall_tone: str,
    categories: tuple[ReportCategory, ...],
    priorities: tuple[ReportCount, ...],
    severities: tuple[ReportCount, ...],
    performance: ReportPerformance | None,
    accessibility: tuple[ReportCount, ...],
    coverage: tuple[ReportCoverageItem, ...],
    history: tuple[ReportHistoryPoint, ...],
    comparison: ReportComparison | None,
) -> tuple[ReportChart, ...]:
    limit = ctx.limits.chart_rows
    result = [
        _chart(
            charts.GaugeSpec(
                "overall",
                "Wynik ogólny",
                overall,
                quality_label,
                overall_tone,
                "Brak danych do wyliczenia wyniku ogólnego",
            )
        ),
        _chart(
            charts.BarChartSpec(
                "categories",
                "Wyniki kategorii",
                tuple(
                    charts.BarRow(
                        item.label,
                        float(item.score) if item.score is not None else None,
                        f"{item.score}/100" if item.score is not None else "",
                        item.tone,
                        "" if item.available else "brak danych",
                    )
                    for item in categories
                ),
                maximum=100.0,
            )
        ),
        _chart(
            charts.BarChartSpec(
                "priorities",
                "Problemy według priorytetu",
                tuple(
                    charts.BarRow(item.label, float(item.value), _number(item.value), item.tone)
                    for item in priorities
                ),
                width=HALF_WIDTH,
            )
        ),
        _chart(
            charts.BarChartSpec(
                "severity",
                "Problemy według ważności (severity)",
                tuple(
                    charts.BarRow(item.label, float(item.value), _number(item.value), item.tone)
                    for item in severities
                ),
                width=HALF_WIDTH,
            )
        ),
    ]
    modes = performance.modes if performance is not None else ()
    result.append(
        _chart(
            charts.BarChartSpec(
                "performance-scores",
                "Lighthouse Performance Score"
                + (
                    " (mediana stron)" if performance is not None and performance.aggregated else ""
                ),
                tuple(
                    charts.BarRow(
                        mode.label,
                        float(mode.score) if mode.score is not None else None,
                        f"{mode.score}/100" if mode.score is not None else "",
                        {"good": "good", "needs_improvement": "warn", "poor": "bad"}.get(
                            mode.rating, "accent"
                        ),
                        "" if mode.score is not None else "nie mierzono",
                    )
                    for mode in modes
                ),
                maximum=100.0,
                empty_text="Brak pomiarów Lighthouse w tym audycie",
            )
        )
    )
    metric_rows = []
    if performance is not None:
        for key in CHART_LAB_METRICS:
            spec = METRICS[key]
            markers = tuple(
                charts.MetricMarker(
                    "M" if metric.mode == FormFactor.MOBILE.value else "D",
                    metric.mode_label,
                    float(metric.value),
                    metric.display,
                    metric.rating_label,
                )
                for metric in performance.lab
                if metric.key == key and metric.value is not None
            )
            if markers:
                metric_rows.append(
                    charts.MetricRow(
                        spec.short,
                        spec.good,
                        spec.poor,
                        markers,
                        format_metric(key, spec.good),
                        format_metric(key, spec.poor),
                    )
                )
    result.append(
        _chart(
            charts.MetricChartSpec(
                "performance-metrics",
                "Metryki laboratoryjne (LCP, CLS, FCP, TBT, Speed Index)",
                tuple(metric_rows),
            )
        )
    )
    result.append(
        _chart(
            charts.BarChartSpec(
                "accessibility",
                "Naruszenia axe-core według wpływu (impact)",
                tuple(
                    charts.BarRow(item.label, float(item.value), _number(item.value), item.tone)
                    for item in accessibility
                ),
                empty_text="Brak danych axe-core – audyt w przeglądarce nie był uruchomiony",
            )
        )
    )
    coverage_rows, coverage_omitted = _take(coverage, limit)
    result.append(
        _chart(
            charts.StatusChartSpec(
                "coverage",
                "Zakres audytu (coverage)"
                + (f" – pominięto {coverage_omitted}" if coverage_omitted else ""),
                tuple(
                    charts.StatusRow(
                        item.label,
                        item.status,
                        item.status_label
                        + (f" · {item.pages} str." if item.pages is not None else ""),
                        item.detail,
                    )
                    for item in coverage_rows
                ),
            )
        )
    )
    if len(history) >= 2:
        result.append(
            _chart(
                charts.LineChartSpec(
                    "history",
                    "Wynik ogólny w kolejnych audytach",
                    tuple(
                        charts.LinePoint(
                            format_date(point.finished_at),
                            float(point.score) if point.score is not None else None,
                            str(point.score) if point.score is not None else "brak",
                            point.current,
                        )
                        for point in history
                    ),
                )
            )
        )
    if comparison is not None:
        rows = [comparison.overall, *comparison.categories]
        result.append(
            _chart(
                charts.PairChartSpec(
                    "comparison-scores",
                    "Wyniki BEFORE i AFTER",
                    tuple(
                        charts.PairRow(
                            item.label,
                            item.numeric_before,
                            item.numeric_after,
                            item.before,
                            item.after,
                            item.delta,
                            item.state,
                        )
                        for item in rows[:limit]
                    ),
                )
            )
        )
        result.append(
            _chart(
                charts.BarChartSpec(
                    "comparison-changes",
                    "Zmiany problemów",
                    tuple(
                        charts.BarRow(item.label, float(item.value), _number(item.value), item.tone)
                        for item in comparison.counts
                        if item.key in ("resolved", "new", "improved", "worsened")
                    ),
                )
            )
        )
    return tuple(result)


# --- metodologia i ograniczenia ------------------------------------------------------------------


def _methodology(snapshot: AuditSnapshot) -> tuple[ReportFact, ...]:
    facts = [ReportFact("Wersja metodologii scoringu", snapshot.scoring_version or "—")]
    weights = snapshot.methodology.get("category_weights")
    if isinstance(weights, dict):
        parts = []
        for category in ScoreCategory:
            value = weights.get(category.value)
            if isinstance(value, int | float):
                parts.append(f"{category.label} {round(value * 100)}%")
        if parts:
            facts.append(ReportFact("Wagi kategorii", ", ".join(parts)))
    thresholds = snapshot.methodology.get("quality_thresholds")
    if isinstance(thresholds, list):
        parts = [
            f"{item.get('label')} ≥ {item.get('minimum')}"
            for item in thresholds
            if isinstance(item, dict)
        ]
        if parts:
            facts.append(ReportFact("Klasy jakości", ", ".join(parts)))
    share = snapshot.methodology.get("lighthouse_share")
    if isinstance(share, int | float):
        facts.append(
            ReportFact(
                "Performance",
                f"{round(share * 100)}% Lighthouse Performance Score, "
                f"{round((1 - share) * 100)}% ustalenia uzupełniające",
            )
        )
    facts.append(
        ReportFact(
            "Brak danych",
            "Kategoria bez danych nie dostaje 0 punktów – jest pomijana, a wagi pozostałych "
            "kategorii są proporcjonalnie normalizowane.",
        )
    )
    return tuple(facts)


def _limitations(snapshot: AuditSnapshot, historical: bool) -> tuple[str, ...]:
    items = [
        "Raport przedstawia wynik automatycznego audytu. Ocena eksperta może uwzględnić "
        "kontekst biznesowy, którego narzędzia nie znają.",
        "Pomiary Lighthouse są laboratoryjne (symulowane urządzenie i łącze) i mogą różnić się "
        "między kolejnymi uruchomieniami; nie są danymi rzeczywistych użytkowników.",
        "Wynik dostępności obejmuje wyłącznie automatyczną część audytu i nie jest "
        "certyfikatem zgodności z WCAG.",
        "Heurystyki UX i konwersji mają określony poziom pewności; elementy oznaczone do "
        "ręcznej weryfikacji wymagają oceny człowieka.",
    ]
    if snapshot.audit_kind == AuditKind.SITE.value:
        items.append(
            "Audyt witryny obejmuje strony odkryte przez crawler w ustawionych limitach; pomiary "
            "Lighthouse, axe-core i UX dotyczą wybranych stron (patrz: zakres audytu)."
        )
    if historical:
        items.append(
            "Wynik pochodzi z zapisanego snapshotu i nie został przeliczony bieżącą metodologią "
            f"(snapshot: aplikacja {snapshot.app_version}, scoring {snapshot.scoring_version})."
        )
    items.append(
        "Raport nie zawiera kluczy API, ciasteczek, nagłówków autoryzacji ani lokalnych "
        "ścieżek – takie fragmenty dowodów są ukrywane."
    )
    return tuple(items)


def _scope(snapshot: AuditSnapshot) -> tuple[tuple[str, str], ...]:
    options = snapshot.options
    result = []
    site = snapshot.audit_kind == AuditKind.SITE.value
    for key, label in _SCOPE_KEYS:
        if key not in options:
            continue
        if not site and key in (
            "max_pages",
            "max_depth",
            "lighthouse_max_pages",
            "a11y_max_pages",
            "ux_max_pages",
            "respect_robots",
            "use_sitemap",
        ):
            continue
        value = options[key]
        if isinstance(value, bool):
            result.append((label, _yes_no(value)))
        elif isinstance(value, int | float):
            result.append((label, f"{value:g}"))
    if "render_mode" in options or "use_browser" in options:  # starsze zapisy: use_browser
        result.append((RENDER_LABEL, RenderMode.from_options(options).label))
    return tuple(result)


# --- dokument ------------------------------------------------------------------------------------


def build_report(
    snapshot: AuditSnapshot,
    settings: ReportSettings | None = None,
    *,
    comparison: ComparisonResult | None = None,
    history: Sequence[SnapshotSummary] = (),
    secrets: Iterable[str] = (),
    generated_at: datetime | None = None,
    historical: bool = False,
    ai: AIAnalysisRecord | None = None,
) -> ReportDocument:
    """Buduje dokument raportu bez pomiarów, przeliczeń i dostępu do sieci.

    ``comparison`` – gotowy wynik porównania; raport porównawczy opisuje stan AFTER
    (``snapshot`` musi być snapshotem AFTER). ``history`` – lekkie metadane wcześniejszych
    audytów (kontekst historyczny). ``secrets`` – wartości, które nie mogą pojawić się w
    raporcie (np. klucz PageSpeed bieżącej sesji). ``ai`` – zapisana analiza AI audytu
    (Etap 21); trafia do osobnej sekcji tylko wtedy, gdy jest gotowa i opisuje ten audyt (i to
    samo porównanie). Raport nigdy nie zleca nowej analizy.
    """
    settings = settings or ReportSettings()
    if comparison is not None and comparison.after.audit_id != snapshot.audit_id:
        raise ReportError("Raport porównawczy musi opisywać snapshot AFTER wybranego porównania.")
    clean = Sanitizer(secrets)
    ctx = _Context(snapshot, settings, settings.limits, clean, _thresholds(snapshot))
    limits = settings.limits
    generated = generated_at or datetime.now(timezone.utc).astimezone()
    automatic = _automatic(snapshot)

    categories = _categories(ctx)
    priority_counts = dict(snapshot.priority_counts)
    priorities = tuple(
        ReportCount(
            level.value,
            level.label,
            priority_counts.get(level.value, 0),
            _PRIORITY_TONES[level.value],
        )
        for level in PriorityLevel
    )
    severities = tuple(
        ReportCount(
            key, _severity_label(key), sum(item.severity == key for item in automatic), tone
        )
        for key, tone in _SEVERITY_ORDER
    )
    a11y = _pairs(snapshot.accessibility)
    accessibility = (
        tuple(
            ReportCount(key, label, int(a11y.get(f"impact_{key}", 0)), tone)
            for key, label, tone in _IMPACT_ORDER
        )
        if snapshot.accessibility
        else ()
    )
    top = _by_ids(snapshot, snapshot.top_problems, automatic, limits.top_problems)
    quick = _by_ids(
        snapshot,
        snapshot.quick_wins,
        (item for item in automatic if item.quick_win),
        limits.quick_wins,
    )
    manual_items = [item for item in snapshot.findings if item.manual_review]
    manual_shown, _manual_omitted = _take(manual_items, limits.manual_review)
    findings_table, _table_omitted = _take(automatic, limits.findings_table)
    top_ids = {item.rule_id for item in top}
    details, _details_omitted = _take(
        [item for item in automatic if item.rule_id not in top_ids], limits.findings
    )
    performance = _performance(ctx)
    coverage = _coverage(ctx)
    pages, pages_total, page_details = _pages(ctx)
    history_points = _history(ctx, history)
    comparison_model = _comparison(comparison, ctx) if comparison is not None else None
    facts = _facts(snapshot, ctx)
    overall_tone = ctx.tone(snapshot.overall_score)

    notes = []
    if len(automatic) > len(findings_table):
        notes.append(
            f"Tabela problemów pokazuje {len(findings_table)} z {len(automatic)} pozycji "
            "(najważniejsze według priorytetu). Pełna lista jest dostępna w aplikacji."
        )
    if pages_total > len(pages):
        notes.append(
            f"Tabela podstron pokazuje {len(pages)} z {pages_total} adresów. Pełną listę można "
            "włączyć opcją „Pokaż pełną listę URL” albo przejrzeć w aplikacji."
        )
    top_findings = tuple(_finding(item, ctx) for item in top)
    quick_findings = tuple(_finding(item, ctx) for item in quick)
    if any(item.urls_omitted for item in (*top_findings, *quick_findings)):
        notes.append(
            f"Przy problemach pokazano do {limits.urls_per_finding} adresów; pełną listę "
            "włącza opcja „Pokaż pełną listę URL”."
        )
    if len(manual_items) > len(manual_shown) and settings.show_manual_review:
        notes.append(
            f"Sekcja ręcznej weryfikacji pokazuje {len(manual_shown)} z {len(manual_items)} "
            "pozycji."
        )

    target = clean.text(snapshot.target)
    kind = ReportKind.COMPARISON if comparison is not None else ReportKind.AUDIT
    kind_label = _label(AuditKind, snapshot.audit_kind)
    title = (
        "Raport porównawczy BEFORE / AFTER"
        if comparison is not None
        else {"site": "Raport audytu witryny", "url": "Raport audytu strony"}.get(
            snapshot.audit_kind, "Raport audytu kodu HTML"
        )
    )
    meta = ReportMeta(
        kind=kind,
        title=title,
        site_name=clean.text(snapshot.site_name or snapshot.target),
        target=target,
        target_url=_http_url(target),
        audit_kind=snapshot.audit_kind,
        audit_kind_label=kind_label,
        audit_id=snapshot.audit_id,
        finished_at=snapshot.finished_at,
        generated_at=generated,
        audit_app_version=snapshot.app_version,
        generator_version=__version__,
        scoring_version=snapshot.scoring_version,
        analysed_pages=snapshot.analysed_pages,
        skipped_pages=snapshot.skipped_pages,
        duration_s=snapshot.duration_s,
        partial=snapshot.status is not SnapshotStatus.COMPLETED,
        client_name=_clip(settings.client_name, 120),
        project_name=_clip(settings.project_name, 120),
        author=_clip(settings.author, 120),
        scope=_scope(snapshot),
    )
    return ReportDocument(
        meta=meta,
        settings=settings,
        overall_score=snapshot.overall_score,
        quality_label=snapshot.quality_label,
        overall_tone=overall_tone,
        headline=clean.text(snapshot.summary_headline),
        summary_text=_clip(clean.text(snapshot.summary_text), 2000),
        categories=categories,
        priorities=priorities,
        severities=severities,
        manual_review_count=len(manual_items),
        quick_win_count=sum(item.quick_win for item in automatic),
        top_problems=top_findings,
        quick_wins=quick_findings,
        strengths=clean.texts(snapshot.strengths),
        improvement_areas=tuple(_clip(clean.text(item.title), 200) for item in top[:5]),
        plan=_plan(ctx),
        coverage=coverage,
        sections=_sections(ctx, categories, facts, performance),
        performance=performance,
        accessibility=accessibility,
        accessibility_facts=facts.get("accessibility", ()),
        ux_facts=facts.get("ux", ()),
        structure_facts=facts.get("technical", ()),
        manual_review=tuple(_finding(item, ctx) for item in manual_shown)
        if settings.show_manual_review
        else (),
        manual_review_total=len(manual_items),
        findings=tuple(_finding(item, ctx) for item in findings_table),
        findings_total=len(automatic),
        finding_details=tuple(_finding(item, ctx) for item in details),
        pages=pages,
        pages_total=pages_total,
        page_details=page_details,
        history=history_points,
        comparison=comparison_model,
        charts=_charts(
            ctx,
            overall=snapshot.overall_score,
            quality_label=snapshot.quality_label,
            overall_tone=overall_tone,
            categories=categories,
            priorities=priorities,
            severities=severities,
            performance=performance,
            accessibility=accessibility,
            coverage=coverage,
            history=history_points,
            comparison=comparison_model,
        ),
        methodology=_methodology(snapshot),
        limitations=_limitations(snapshot, historical),
        notes=tuple(notes),
        ai=_ai(ai, snapshot, comparison, categories, clean) if settings.include_ai else None,
    )


def _ai(
    record: AIAnalysisRecord | None,
    snapshot: AuditSnapshot,
    comparison: ComparisonResult | None,
    categories: Sequence[ReportCategory],
    clean: Sanitizer,
) -> ReportAI | None:
    """Sekcja interpretacji AI z zapisanego rekordu – tylko gotowa analiza tego audytu."""
    if record is None or not record.ready or record.analysis is None:
        return None
    scope = comparison_scope(comparison.before.audit_id) if comparison is not None else AUDIT_SCOPE
    if record.audit_id != snapshot.audit_id or record.scope != scope:
        return None
    analysis = record.analysis

    def text(value: str, limit: int = 2000) -> str:
        return _clip(clean.text(value), limit)

    def texts(values: Iterable[str]) -> tuple[str, ...]:
        return tuple(text(value, 600) for value in values)

    labels = {item.key: item.label for item in categories}
    insight = analysis.comparison if comparison is not None else None
    return ReportAI(
        provider_label=text(record.selection.provider_display_name, 80),
        model_label=text(record.selection.model_display_name, 80),
        generated_at=record.generated_at,
        executive_summary=text(analysis.executive_summary),
        business_interpretation=text(analysis.business_interpretation),
        client_summary=text(analysis.client_summary),
        categories=tuple(
            (labels.get(key, AREA_LABELS.get(key, key)), text(value))
            for key, value in analysis.category_texts()
        ),
        recommendations=tuple(
            ReportAIRecommendation(text(item.title, 200), text(item.detail, 600), item.area_label)
            for item in analysis.top_recommendations
        ),
        implementation_order=texts(analysis.implementation_order),
        quick_wins_commentary=text(analysis.quick_wins_commentary),
        strengths_commentary=text(analysis.strengths_commentary),
        risk_notes=texts(analysis.risk_notes),
        data_gaps=texts(analysis.data_gaps),
        comparison_summary=text(insight.summary) if insight is not None else "",
        biggest_improvements=texts(insight.biggest_improvements) if insight is not None else (),
        remaining_problems=texts(insight.remaining_problems) if insight is not None else (),
        regressions=texts(insight.regressions) if insight is not None else (),
        warnings=texts(record.warnings),
    )


def build_comparison_report(
    result: ComparisonResult,
    settings: ReportSettings | None = None,
    *,
    history: Sequence[SnapshotSummary] = (),
    secrets: Iterable[str] = (),
    generated_at: datetime | None = None,
    ai: AIAnalysisRecord | None = None,
) -> ReportDocument:
    """Raport porównawczy: ten sam ``ReportDocument`` (stan AFTER) z sekcją BEFORE/AFTER."""
    return build_report(
        result.after,
        settings,
        comparison=result,
        history=history,
        secrets=secrets,
        generated_at=generated_at,
        historical=True,
        ai=ai,
    )
