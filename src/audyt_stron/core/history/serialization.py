"""Budowanie stabilnego snapshotu z wyników audytu oraz kanoniczny JSON."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import fields, is_dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

from audyt_stron import __version__
from audyt_stron.core.assessment.config import (
    ADVISORY_RULE_PREFIXES,
    CATEGORY_WEIGHTS,
    CONFIDENCE_MULTIPLIERS,
    ESSENTIAL_RULE_PREFIXES,
    IMPORTANT_RULE_PREFIXES,
    LIGHTHOUSE_MODE_WEIGHTS,
    LIGHTHOUSE_SHARE,
    PRIORITY_THRESHOLDS,
    QUALITY_THRESHOLDS,
    SCOPE_MULTIPLIERS,
    SEVERITY_PENALTIES,
    SOURCE_MULTIPLIERS,
    STATUS_MULTIPLIERS,
)
from audyt_stron.core.assessment.models import AssessmentBundle, PrioritizedIssue
from audyt_stron.core.assessment.scoring import score_page
from audyt_stron.core.audit.models import Evidence, Occurrence, PageAudit
from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.history.errors import SnapshotValidationError
from audyt_stron.core.history.models import (
    HISTORY_SCHEMA_VERSION,
    SCORING_METHODOLOGY_VERSION,
    SNAPSHOT_FORMAT_VERSION,
    AuditSnapshot,
    JsonScalar,
    JsonValue,
    PageSnapshot,
    SnapshotCategory,
    SnapshotCoverage,
    SnapshotEvidence,
    SnapshotFinding,
    SnapshotMetric,
    SnapshotStatus,
)
from audyt_stron.core.models import AuditKind, AuditRequest
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.perf.models import FIELD_METRICS, FormFactor, PagePerformance

#: Nazwy pól dataclass według typu – ``fields()`` jest liczone raz na klasę, nie na obiekt.
_FIELD_NAMES: dict[type, tuple[str, ...]] = {}
_SCALARS = frozenset((str, int, float, bool, type(None)))


def _plain(value: Any) -> JsonValue:
    """Konwersja bez nazw klas Pythona; format pozostaje czytelny między wersjami aplikacji.

    Etap 24: szybkie ścieżki dla dokładnych typów wbudowanych i dataclass (z nazwami pól
    zapamiętanymi dla klasy). Wynik jest identyczny jak w ogólnej ścieżce ``_plain_generic`` –
    każdy inny typ (np. podklasy ``str``/``int``, ``Enum``, ``datetime``) trafia właśnie tam.
    """
    kind = type(value)
    if kind in _SCALARS:
        return value
    if kind is dict:
        return {
            (key if type(key) is str else _plain_key(key)): _plain(item)
            for key, item in value.items()
        }
    if kind is list or kind is tuple:
        return [_plain(item) for item in value]
    names = _FIELD_NAMES.get(kind)
    if names is None:
        if not is_dataclass(value) or isinstance(value, type | datetime | Enum):
            return _plain_generic(value)
        names = tuple(item.name for item in fields(value))
        _FIELD_NAMES[kind] = names
    return {name: _plain(getattr(value, name)) for name in names}


def _plain_key(key: object) -> str:
    return str(key.value if isinstance(key, Enum) else key)


def _plain_generic(value: object) -> JsonValue:
    """Ogólna konwersja (pierwotna kolejność sprawdzeń) dla typów spoza szybkich ścieżek."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return cast(JsonValue, value.value)
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {
            str(key.value if isinstance(key, Enum) else key): _plain(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple | list | set | frozenset):
        return [_plain(item) for item in value]
    return str(value)


def _methodology() -> dict[str, JsonValue]:
    return {
        "version": SCORING_METHODOLOGY_VERSION,
        "category_weights": {key.value: value for key, value in CATEGORY_WEIGHTS.items()},
        "severity_penalties": {
            key.name.lower(): value for key, value in SEVERITY_PENALTIES.items()
        },
        "confidence_multipliers": dict(CONFIDENCE_MULTIPLIERS),
        "status_multipliers": dict(STATUS_MULTIPLIERS),
        "scope_multipliers": dict(SCOPE_MULTIPLIERS),
        "source_multipliers": dict(SOURCE_MULTIPLIERS),
        "lighthouse_share": LIGHTHOUSE_SHARE,
        "lighthouse_mode_weights": dict(LIGHTHOUSE_MODE_WEIGHTS),
        "quality_thresholds": [
            {"minimum": item.minimum, "key": item.key, "label": item.label}
            for item in QUALITY_THRESHOLDS
        ],
        "priority_thresholds": [[minimum, key] for minimum, key in PRIORITY_THRESHOLDS],
        "rule_profiles": {
            "essential": list(ESSENTIAL_RULE_PREFIXES),
            "important": list(IMPORTANT_RULE_PREFIXES),
            "advisory": list(ADVISORY_RULE_PREFIXES),
        },
    }


def _categories(bundle: AssessmentBundle) -> tuple[SnapshotCategory, ...]:
    return tuple(
        SnapshotCategory(
            item.category.value,
            item.category.label,
            item.score,
            item.band.label if item.band else "",
            item.availability.value,
            item.configured_weight,
            item.effective_weight,
        )
        for item in bundle.score.categories
    )


def _evidence_for(audit: PageAudit | SiteAudit, rule_id: str) -> tuple[SnapshotEvidence, ...]:
    raw: tuple[Evidence | Occurrence, ...] = ()
    default_url = audit.source if isinstance(audit, PageAudit) else audit.start_url
    if isinstance(audit, SiteAudit):
        issue = audit.issue(rule_id)
        if issue is not None:
            raw = issue.evidence
    else:
        result = next((item for item in audit.results if item.rule_id == rule_id), None)
        if result is not None:
            raw = result.occurrences
    converted: list[SnapshotEvidence] = []
    for item in raw[:20]:
        if isinstance(item, Evidence):
            converted.append(
                SnapshotEvidence(
                    item.url, item.detail, item.snippet, item.selector, item.line, item.extra
                )
            )
        else:
            converted.append(
                SnapshotEvidence(
                    default_url, item.note, item.snippet, item.selector, item.line, item.extra
                )
            )
    return tuple(converted)


def _finding(item: PrioritizedIssue, audit: PageAudit | SiteAudit) -> SnapshotFinding:
    return SnapshotFinding(
        rule_id=item.rule_id,
        category=item.category.value,
        title=item.title,
        description=item.description,
        recommendation=item.recommendation,
        severity=item.severity.name.lower(),
        status=item.status.value,
        priority=item.priority.value,
        priority_score=item.priority_score,
        impacts=tuple(impact.value for impact in item.impacts),
        effort=item.effort.value,
        quick_win=item.quick_win,
        confidence=item.confidence,
        affected_urls=item.affected_urls,
        occurrences=item.occurrence_count,
        scope=item.scope.value,
        source=item.source.value,
        manual_review=item.manual_review,
        evidence=_evidence_for(audit, item.rule_id),
    )


def _metrics(performance: PagePerformance | None, prefix: str = "") -> list[SnapshotMetric]:
    if performance is None:
        return []
    metrics: list[SnapshotMetric] = []
    for mode in FormFactor:
        run = performance.lab_run(mode)
        if run is not None and run.ok:
            metrics.append(
                SnapshotMetric(
                    "score",
                    f"{prefix}Lighthouse Score",
                    run.score,
                    "pkt",
                    run.source.value,
                    mode.value,
                )
            )
            for key, metric in sorted(run.metrics.items()):
                metrics.append(
                    SnapshotMetric(
                        key,
                        f"{prefix}{metric.spec.short}",
                        metric.value,
                        metric.spec.unit,
                        run.source.value,
                        mode.value,
                    )
                )
            metrics.extend(
                (
                    SnapshotMetric(
                        "requests",
                        f"{prefix}Żądania",
                        run.request_count,
                        "",
                        run.source.value,
                        mode.value,
                    ),
                    SnapshotMetric(
                        "transfer",
                        f"{prefix}Transfer",
                        run.transfer_bytes,
                        "B",
                        run.source.value,
                        mode.value,
                    ),
                    SnapshotMetric(
                        "ttfb",
                        f"{prefix}TTFB",
                        run.server_response_ms,
                        "ms",
                        run.source.value,
                        mode.value,
                    ),
                )
            )
        field = performance.field(mode)
        if field is not None:
            for key in FIELD_METRICS:
                value = field.value(key)
                if value is not None:
                    unit = "" if key == "cls" else "ms"
                    metrics.append(
                        SnapshotMetric(
                            key,
                            f"{prefix}{key.upper()} field",
                            value,
                            unit,
                            field.source,
                            mode.value,
                        )
                    )
    if performance.browser is not None:
        browser = performance.browser
        metrics.extend(
            (
                SnapshotMetric(
                    "requests", f"{prefix}Żądania Browser", browser.request_count, "", "browser"
                ),
                SnapshotMetric(
                    "transfer", f"{prefix}Transfer Browser", browser.transfer_bytes, "B", "browser"
                ),
                SnapshotMetric("ttfb", f"{prefix}TTFB Browser", browser.ttfb_ms, "ms", "browser"),
            )
        )
    return [item for item in metrics if item.value is not None]


def _page_snapshot(record: PageRecord) -> PageSnapshot:
    audit = record.audit
    score = score_page(audit) if audit is not None else None
    findings: tuple[SnapshotFinding, ...] = ()
    categories: tuple[SnapshotCategory, ...] = ()
    if audit is not None and audit.assessment is not None:
        findings = tuple(_finding(item, audit) for item in audit.assessment.priorities.items)
        categories = _categories(audit.assessment)
    elif score is not None:
        categories = tuple(
            SnapshotCategory(
                item.category.value,
                item.category.label,
                item.score,
                item.band.label if item.band else "",
                item.availability.value,
                item.configured_weight,
                item.effective_weight,
            )
            for item in score.categories
        )
    address = record.address
    normalized = url_key(address) if urlsplit(address).scheme in ("http", "https") else address
    return PageSnapshot(
        address,
        normalized,
        record.status,
        record.depth,
        record.kind.value,
        score.overall if score else None,
        categories,
        findings,
        record.error or "",
    )


def _site_name(target: str, source_name: str) -> tuple[str, str]:
    parts = urlsplit(target)
    if parts.hostname:
        domain = parts.hostname.lower().removeprefix("www.")
        return domain, domain
    return source_name or "Kod HTML", ""


def _options(request: AuditRequest) -> dict[str, JsonValue]:
    options = cast(dict[str, JsonValue], _plain(request.options))
    options.pop("pagespeed_api_key", None)
    return options


def create_snapshot(
    request: AuditRequest,
    audit: PageAudit | SiteAudit,
    *,
    audit_id: str | None = None,
    created_at: datetime | None = None,
) -> AuditSnapshot:
    """Tworzy niezmienny snapshot bez uruchamiania crawlera, axe ani Lighthouse."""
    bundle = audit.assessment
    if bundle is None:
        raise SnapshotValidationError("Audyt nie zawiera gotowego scoringu i podsumowania.")
    target = audit.start_url if isinstance(audit, SiteAudit) else audit.source
    if request.kind is AuditKind.HTML and request.source_name:
        target = request.source_name
    site_name, domain = _site_name(
        audit.start_url
        if isinstance(audit, SiteAudit)
        else (audit.fetch.final_url if audit.fetch else ""),
        request.source_name or target,
    )
    finished = audit.started_at.timestamp() + audit.duration_s
    finished_at = datetime.fromtimestamp(finished, tz=audit.started_at.tzinfo)
    findings = tuple(_finding(item, audit) for item in bundle.priorities.items)
    pages: tuple[PageSnapshot, ...]
    metrics: list[SnapshotMetric] = []
    accessibility: dict[str, int] = {}
    ux: dict[str, JsonScalar] = {}
    structure: dict[str, JsonScalar] = {}
    if isinstance(audit, SiteAudit):
        pages = tuple(_page_snapshot(page) for page in audit.pages)
        for page in audit.analysed:
            if page.audit is not None:
                metrics.extend(_metrics(page.audit.performance, f"{page.address} · "))
        if audit.accessibility is not None:
            accessibility = {
                "rules": audit.accessibility.violations,
                "elements": audit.accessibility.elements,
                "pages": audit.accessibility.analysed,
                "critical_pages": audit.accessibility.pages_with_critical,
                "manual_review": audit.accessibility.needs_review,
                **{
                    f"impact_{key}": value
                    for key, value in audit.accessibility.impact_counts.items()
                },
            }
        if audit.ux is not None:
            ux = {
                "analysed": audit.ux.analysed,
                "measured_pages": audit.ux.measured_pages,
                "pages_without_cta": audit.ux.pages_without_cta,
                "pages_without_contact": audit.ux.pages_without_contact,
                "pages_with_forms": audit.ux.pages_with_forms,
                "navigation_issues": audit.ux.pages_with_navigation_issues,
                "mobile_issues": audit.ux.pages_with_mobile_issues,
            }
        structure = {
            "urls": len(audit.pages),
            "discovered": audit.discovered,
            "max_depth": max((page.depth for page in audit.pages), default=0),
            "errors_4xx": sum(
                1 for page in audit.pages if page.status and 400 <= page.status < 500
            ),
            "errors_5xx": sum(1 for page in audit.pages if page.status and page.status >= 500),
            "redirects": len(audit.aliases),
            "orphan_pages": audit.seo.orphans if audit.seo else 0,
            "broken_links": audit.seo.broken_internal_links if audit.seo else 0,
            "indexable": audit.seo.indexable if audit.seo else 0,
            "not_indexable": audit.seo.not_indexable if audit.seo else 0,
            "sitemap_problems": audit.seo.sitemap_problems if audit.seo else 0,
            "robots_problems": audit.seo.robots_problems if audit.seo else 0,
            "robots": audit.robots_summary,
            "sitemap": audit.sitemap_summary,
        }
        analysed, skipped = len(audit.analysed), len(audit.skipped)
    else:
        address = audit.fetch.final_url if audit.fetch else audit.source
        normalized = url_key(address) if urlsplit(address).scheme in ("http", "https") else address
        pages = (
            PageSnapshot(
                address,
                normalized,
                audit.fetch.status if audit.fetch else None,
                0,
                "page",
                bundle.score.overall,
                _categories(bundle),
                findings,
            ),
        )
        metrics = _metrics(audit.performance)
        if audit.accessibility is not None:
            counts = audit.accessibility.impact_counts()
            accessibility = {
                "rules": len(audit.accessibility.violations),
                "elements": audit.accessibility.violation_count,
                "pages": 1,
                "critical_pages": int(audit.accessibility.has_critical),
                "manual_review": len(audit.accessibility.incomplete),
                **{f"impact_{key.value}": value for key, value in counts.items()},
            }
        if audit.ux is not None:
            ux = {
                "analysed": 1,
                "measured_pages": int(audit.ux.browser is not None),
                "pages_without_cta": int(not audit.ux.conversion_facts.ctas),
                "pages_without_contact": int(
                    not (
                        audit.ux.conversion_facts.phone_numbers
                        or audit.ux.conversion_facts.emails
                        or audit.ux.conversion_facts.forms
                    )
                ),
                "pages_with_forms": int(bool(audit.ux.conversion_facts.forms)),
            }
        structure = {"urls": 1, "errors_4xx": 0, "errors_5xx": 0, "redirects": 0}
        analysed, skipped = 1, 0
    summary = bundle.summary
    priority_counts = tuple((level.value, count) for level, count in summary.priority_counts)
    return AuditSnapshot(
        audit_id or str(uuid4()),
        created_at or datetime.now(timezone.utc),
        finished_at,
        target,
        request.source_name or "",
        request.kind.value,
        site_name,
        domain,
        __version__,
        HISTORY_SCHEMA_VERSION,
        SNAPSHOT_FORMAT_VERSION,
        SCORING_METHODOLOGY_VERSION,
        SnapshotStatus.COMPLETED,
        analysed,
        skipped,
        audit.duration_s,
        bundle.score.overall,
        bundle.score.band.label if bundle.score.band else "",
        _categories(bundle),
        priority_counts,
        tuple(item.rule_id for item in bundle.priorities.quick_wins),
        tuple(item.rule_id for item in bundle.priorities.top_issues),
        summary.strengths,
        tuple(
            SnapshotCoverage(item.key, item.label, item.status.value, item.pages, item.detail)
            for item in summary.coverage.items
        ),
        summary.headline,
        summary.text,
        findings,
        pages,
        tuple(metrics),
        tuple(sorted(accessibility.items())),
        tuple(sorted(ux.items())),
        tuple(sorted(structure.items())),
        _options(request),
        _methodology(),
        cast(dict[str, JsonValue], _plain(audit)),
    )


def snapshot_to_dict(snapshot: AuditSnapshot) -> dict[str, JsonValue]:
    # ``source_data`` jest już czystym JSON (wynik ``_plain`` albo ``json.loads``) – trafia do
    # słownika bez ponownego głębokiego kopiowania wielomegabajtowego drzewa (Etap 24).
    data = cast(dict[str, JsonValue], _plain(replace(snapshot, source_data={})))
    data["source_data"] = snapshot.source_data
    data["status"] = snapshot.status.value
    return data


def snapshot_json(snapshot: AuditSnapshot) -> str:
    return json.dumps(
        snapshot_to_dict(snapshot), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def snapshot_checksum(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _tuple_pairs(value: object) -> tuple[tuple[str, JsonScalar], ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        (str(item[0]), cast(JsonScalar, item[1]))
        for item in value
        if isinstance(item, list) and len(item) == 2
    )


def _as_int(value: object) -> int:
    if isinstance(value, bool | int | float | str):
        return int(value)
    raise ValueError(f"Oczekiwano liczby, otrzymano {type(value).__name__}")


def snapshot_from_dict(data: Mapping[str, Any]) -> AuditSnapshot:
    try:
        if int(data["snapshot_version"]) != SNAPSHOT_FORMAT_VERSION:
            raise SnapshotValidationError("Nieobsługiwana wersja formatu snapshotu.")
        categories = tuple(
            SnapshotCategory(**item) for item in cast(list[dict[str, Any]], data["categories"])
        )
        coverage = tuple(
            SnapshotCoverage(**item) for item in cast(list[dict[str, Any]], data["coverage"])
        )

        def finding(raw: dict[str, Any]) -> SnapshotFinding:
            def extra_pairs(value: object) -> tuple[tuple[str, str], ...]:
                if not isinstance(value, list):
                    return ()
                return tuple(
                    (str(pair[0]), str(pair[1]))
                    for pair in value
                    if isinstance(pair, list) and len(pair) == 2
                )

            evidence = tuple(
                SnapshotEvidence(
                    url=str(item.get("url", "")),
                    detail=str(item.get("detail", "")),
                    snippet=str(item.get("snippet", "")),
                    selector=str(item.get("selector", "")),
                    line=item.get("line"),
                    extra=extra_pairs(item.get("extra", [])),
                )
                for item in cast(list[dict[str, Any]], raw.get("evidence", []))
            )
            return SnapshotFinding(
                rule_id=str(raw["rule_id"]),
                category=str(raw["category"]),
                title=str(raw["title"]),
                description=str(raw["description"]),
                recommendation=str(raw["recommendation"]),
                severity=str(raw["severity"]),
                status=str(raw["status"]),
                priority=str(raw["priority"]),
                priority_score=float(raw["priority_score"]),
                impacts=tuple(map(str, raw.get("impacts", []))),
                effort=str(raw["effort"]),
                quick_win=bool(raw["quick_win"]),
                confidence=str(raw.get("confidence", "")),
                affected_urls=tuple(map(str, raw.get("affected_urls", []))),
                occurrences=int(raw["occurrences"]),
                scope=str(raw["scope"]),
                source=str(raw["source"]),
                manual_review=bool(raw.get("manual_review", False)),
                evidence=evidence,
            )

        findings = tuple(finding(item) for item in cast(list[dict[str, Any]], data["findings"]))
        pages = tuple(
            PageSnapshot(
                **{
                    key: value
                    for key, value in item.items()
                    if key not in ("category_scores", "findings")
                },
                category_scores=tuple(
                    SnapshotCategory(**cat)
                    for cat in cast(list[dict[str, Any]], item.get("category_scores", []))
                ),
                findings=tuple(
                    finding(found) for found in cast(list[dict[str, Any]], item.get("findings", []))
                ),
            )
            for item in cast(list[dict[str, Any]], data["pages"])
        )
        metrics = tuple(
            SnapshotMetric(**item)
            for item in cast(list[dict[str, Any]], data.get("performance", []))
        )
        return AuditSnapshot(
            audit_id=str(data["audit_id"]),
            created_at=datetime.fromisoformat(str(data["created_at"])),
            finished_at=datetime.fromisoformat(str(data["finished_at"])),
            target=str(data["target"]),
            source_name=str(data.get("source_name", "")),
            audit_kind=str(data["audit_kind"]),
            site_name=str(data["site_name"]),
            domain=str(data["domain"]),
            app_version=str(data["app_version"]),
            schema_version=int(data["schema_version"]),
            snapshot_version=int(data["snapshot_version"]),
            scoring_version=str(data["scoring_version"]),
            status=SnapshotStatus(str(data["status"])),
            analysed_pages=int(data["analysed_pages"]),
            skipped_pages=int(data["skipped_pages"]),
            duration_s=float(data["duration_s"]),
            overall_score=cast(int | None, data.get("overall_score")),
            quality_label=str(data.get("quality_label", "")),
            categories=categories,
            priority_counts=tuple(
                (str(item[0]), _as_int(item[1]))
                for item in cast(list[list[object]], data["priority_counts"])
            ),
            quick_wins=tuple(map(str, cast(list[object], data["quick_wins"]))),
            top_problems=tuple(map(str, cast(list[object], data["top_problems"]))),
            strengths=tuple(map(str, cast(list[object], data["strengths"]))),
            coverage=coverage,
            summary_headline=str(data.get("summary_headline", "")),
            summary_text=str(data.get("summary_text", "")),
            findings=findings,
            pages=pages,
            performance=metrics,
            accessibility=tuple(
                (key, _as_int(value)) for key, value in _tuple_pairs(data.get("accessibility"))
            ),
            ux=_tuple_pairs(data.get("ux")),
            structure=_tuple_pairs(data.get("structure")),
            options=cast(dict[str, JsonValue], data.get("options", {})),
            methodology=cast(dict[str, JsonValue], data.get("methodology", {})),
            source_data=cast(dict[str, JsonValue], data.get("source_data", {})),
        )
    except SnapshotValidationError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise SnapshotValidationError(f"Nieprawidłowy snapshot: {exc}") from exc


def snapshot_from_json(payload: str) -> AuditSnapshot:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise SnapshotValidationError(f"Nieprawidłowy JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SnapshotValidationError("Snapshot musi być obiektem JSON.")
    return snapshot_from_dict(data)
