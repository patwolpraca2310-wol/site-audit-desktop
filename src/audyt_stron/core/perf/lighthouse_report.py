"""Mapowanie raportu JSON Lighthouse (lokalnego albo z PageSpeed Insights) na ``LabRun``.

Raport bywa duży (setki KB) – zachowujemy tylko potrzebne liczby i najważniejsze wiersze
szczegółów. Obsługiwane są identyfikatory audytów Lighthouse 13 („insights”) oraz starsze
(Lighthouse 10–12, np. w odpowiedziach PageSpeed Insights).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from audyt_stron.core.perf.models import (
    METRICS,
    AuditItem,
    FormFactor,
    LabAudit,
    LabRun,
    Metric,
    NetworkResource,
    PerfSource,
    Rating,
    ResourceGroup,
    ThirdParty,
)

MAX_ITEMS = 10
MAX_RESOURCES = 25
#: Metryka → identyfikator audytu Lighthouse.
METRIC_AUDITS = {
    "fcp": "first-contentful-paint",
    "lcp": "largest-contentful-paint",
    "cls": "cumulative-layout-shift",
    "tbt": "total-blocking-time",
    "si": "speed-index",
    "tti": "interactive",
    "inp": "interaction-to-next-paint",  # tylko tryb „timespan” – w nawigacji brak
}
#: Zamienniki identyfikatorów audytów (Lighthouse 13 → starsze wersje).
AUDIT_ALIASES = {
    "render-blocking-insight": ("render-blocking-resources",),
    "image-delivery-insight": (
        "uses-optimized-images",
        "modern-image-formats",
        "uses-responsive-images",
    ),
    "font-display-insight": ("font-display",),
    "third-parties-insight": ("third-party-summary",),
    "dom-size-insight": ("dom-size",),
    "document-latency-insight": ("server-response-time",),
    "lcp-discovery-insight": ("prioritize-lcp-image",),
}
_RESOURCE_TYPES = {
    "document": "document",
    "script": "script",
    "stylesheet": "stylesheet",
    "image": "image",
    "font": "font",
    "media": "media",
    "xhr": "fetch",
    "fetch": "fetch",
    "other": "other",
}
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_GROUP_LABELS = {
    "scriptEvaluation": "Wykonywanie skryptów",
    "scriptParseCompile": "Analiza i kompilacja skryptów",
    "styleLayout": "Style i układ",
    "paintCompositeRender": "Renderowanie",
    "parseHTML": "Analiza HTML i CSS",
    "garbageCollection": "Odśmiecanie pamięci",
    "other": "Inne",
}


class ReportError(ValueError):
    """Raport nie ma oczekiwanej struktury."""


def plain_text(markdown: str) -> str:
    """Opis Lighthouse bez odnośników Markdown (zostaje sam tekst odnośnika)."""
    return _MARKDOWN_LINK.sub(r"\1", markdown or "").replace("`", "").strip()


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _int(value: object) -> int | None:
    number = _number(value)
    return round(number) if number is not None else None


def _rating_from_score(score: float | None, fallback: Rating) -> Rating:
    if score is None:
        return fallback
    if score >= 0.9:
        return Rating.GOOD
    if score >= 0.5:
        return Rating.NEEDS_IMPROVEMENT
    return Rating.POOR


def find_audit(audits: Mapping[str, Any], audit_id: str) -> Mapping[str, Any] | None:
    for candidate in (audit_id, *AUDIT_ALIASES.get(audit_id, ())):
        audit = audits.get(candidate)
        if isinstance(audit, Mapping) and audit.get("scoreDisplayMode") not in ("error",):
            return audit
    return None


def _items(details: object) -> list[Mapping[str, Any]]:
    if not isinstance(details, Mapping):
        return []
    items = details.get("items")
    if not isinstance(items, list):
        return []
    if details.get("type") == "list":  # np. lcp-breakdown: lista tabel – pierwsza tabela
        for entry in items:
            if isinstance(entry, Mapping) and isinstance(entry.get("items"), list):
                return [item for item in entry["items"] if isinstance(item, Mapping)]
        return []
    return [item for item in items if isinstance(item, Mapping)]


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        for key in ("text", "value", "nodeLabel", "selector"):
            inner = value.get(key)
            if isinstance(inner, str) and inner:
                return inner
    return ""


def _audit_item(item: Mapping[str, Any]) -> AuditItem:
    node = item.get("node") if isinstance(item.get("node"), Mapping) else {}
    assert isinstance(node, Mapping)
    url = item.get("url") if isinstance(item.get("url"), str) else ""
    label = _text(node.get("nodeLabel")) or _text(node.get("selector")) or _text(item.get("entity"))
    if not label:
        label = _text(item.get("label")) or _text(item.get("statistic")) or _text(item.get("group"))
    raw_snippet = node.get("snippet")
    snippet = raw_snippet if isinstance(raw_snippet, str) else ""
    wasted_ms = _number(item.get("wastedMs"))
    if wasted_ms is None:
        wasted_ms = _number(item.get("duration")) or _number(item.get("mainThreadTime"))
    total = _int(item.get("totalBytes"))
    if total is None:
        total = _int(item.get("transferSize"))
    notes = []
    sub_items = item.get("subItems")
    if isinstance(sub_items, Mapping):
        for sub in _items(sub_items)[:3]:
            reason = sub.get("reason")
            if isinstance(reason, str) and reason:
                notes.append(reason)
    return AuditItem(
        url=str(url),
        label=label,
        snippet=snippet[:400],
        total_bytes=total,
        wasted_bytes=_int(item.get("wastedBytes")),
        wasted_ms=wasted_ms,
        note="; ".join(notes),
    )


def _lab_audit(audit_id: str, audit: Mapping[str, Any], group: str) -> LabAudit:
    details = audit.get("details")
    metric_savings: dict[str, float] = {}
    raw_savings = audit.get("metricSavings")
    if isinstance(raw_savings, Mapping):
        for key, value in raw_savings.items():
            number = _number(value)
            if number is not None:
                metric_savings[str(key)] = number
    savings_ms = None
    savings_bytes = None
    if isinstance(details, Mapping):
        savings_ms = _number(details.get("overallSavingsMs"))
        savings_bytes = _int(details.get("overallSavingsBytes"))
    timing = [v for k, v in metric_savings.items() if k in ("FCP", "LCP", "TBT", "INP")]
    if timing:
        savings_ms = max(max(timing), savings_ms or 0.0)
    items = [_audit_item(item) for item in _items(details)]
    if savings_bytes is None:
        wasted = [item.wasted_bytes for item in items if item.wasted_bytes]
        savings_bytes = sum(wasted) if wasted else None
    return LabAudit(
        audit_id=audit_id,
        title=str(audit.get("title") or audit_id),
        description=plain_text(str(audit.get("description") or "")),
        display=str(audit.get("displayValue") or "").replace("\xa0", " "),
        score=_number(audit.get("score")),
        group=group,
        savings_ms=savings_ms or None,
        savings_bytes=savings_bytes or None,
        metric_savings=metric_savings,
        items=tuple(items[:MAX_ITEMS]),
    )


def _node_item(node: Mapping[str, Any], note: str = "") -> AuditItem:
    return AuditItem(
        label=_text(node.get("nodeLabel")) or _text(node.get("selector")),
        snippet=str(node.get("snippet") or "")[:400],
        note=note,
    )


def _lcp_details(audits: Mapping[str, Any]) -> tuple[AuditItem | None, bool | None]:
    """Element LCP i informacja, czy obraz LCP jest ładowany leniwie (loading=lazy)."""
    element: AuditItem | None = None
    lazy: bool | None = None
    for audit_id in (
        "lcp-breakdown-insight",
        "lcp-discovery-insight",
        "largest-contentful-paint-element",
    ):
        audit = audits.get(audit_id)
        details = audit.get("details") if isinstance(audit, Mapping) else None
        if not isinstance(details, Mapping):
            continue
        raw_entries = details.get("items")
        entries = (
            [entry for entry in raw_entries if isinstance(entry, Mapping)]
            if isinstance(raw_entries, list)
            else []
        )
        for entry in entries:
            if entry.get("type") == "node" and element is None:
                element = _node_item(entry)
            checklist = entry.get("items") if entry.get("type") == "checklist" else None
            if isinstance(checklist, Mapping):
                eager = checklist.get("eagerlyLoaded")
                if isinstance(eager, Mapping) and isinstance(eager.get("value"), bool):
                    lazy = not eager["value"]
            for row in entry.get("items") or () if entry.get("type") == "table" else ():
                node = row.get("node") if isinstance(row, Mapping) else None
                if isinstance(node, Mapping) and node.get("type") == "node" and element is None:
                    element = _node_item(node)
    return element, lazy


def _layout_shifts(audits: Mapping[str, Any]) -> tuple[AuditItem, ...]:
    audit = audits.get("layout-shifts")
    shifts = []
    for item in _items(audit.get("details") if isinstance(audit, Mapping) else None):
        node = item.get("node")
        score = _number(item.get("score"))
        if isinstance(node, Mapping) and node.get("type") == "node":
            note = f"wkład w CLS: {score:.3f}".replace(".", ",") if score is not None else ""
            shifts.append(_node_item(node, note))
    return tuple(shifts[:MAX_ITEMS])


def _conditions(settings: Mapping[str, Any], form_factor: FormFactor) -> str:
    screen = settings.get("screenEmulation")
    throttling = settings.get("throttling")
    method = settings.get("throttlingMethod", "")
    parts = []
    if isinstance(screen, Mapping) and not screen.get("disabled"):
        device = "telefonu" if screen.get("mobile") else "komputera"
        dpr = _number(screen.get("deviceScaleFactor")) or 1
        parts.append(
            f"emulacja {device} {screen.get('width')}×{screen.get('height')} (DPR {dpr:g})".replace(
                ".", ","
            )
        )
    else:
        parts.append(f"tryb {form_factor.label}")
    if isinstance(throttling, Mapping) and method != "provided":
        rtt = _number(throttling.get("rttMs"))
        kbps = _number(throttling.get("throughputKbps"))
        cpu = _number(throttling.get("cpuSlowdownMultiplier"))
        network = []
        if rtt is not None:
            network.append(f"RTT {rtt:g} ms")
        if kbps is not None:
            network.append(f"{kbps / 1024:.1f} Mb/s".replace(".", ","))
        if network:
            parts.append("ograniczone łącze: " + ", ".join(network))
        if cpu is not None:
            parts.append(f"spowolnienie CPU ×{cpu:g}")
    labels = {"simulate": "symulacja", "devtools": "DevTools", "provided": "bez ograniczeń"}
    if method:
        parts.append(f"metoda: {labels.get(str(method), str(method))}")
    return "; ".join(parts)


def _entities(report: Mapping[str, Any]) -> dict[str, bool]:
    """Nazwa dostawcy → czy to własna domena strony (first party)."""
    result: dict[str, bool] = {}
    entities = report.get("entities")
    if isinstance(entities, list):
        for entity in entities:
            if isinstance(entity, Mapping) and isinstance(entity.get("name"), str):
                result[entity["name"]] = bool(entity.get("isFirstParty"))
    return result


def _network(
    audits: Mapping[str, Any], entities: Mapping[str, bool]
) -> tuple[list[NetworkResource], dict[str, int]]:
    audit = audits.get("network-requests")
    resources: list[NetworkResource] = []
    per_entity: dict[str, int] = {}
    for item in _items(audit.get("details") if isinstance(audit, Mapping) else None):
        url = item.get("url")
        if not isinstance(url, str) or url.startswith("data:"):
            continue
        raw_type = str(item.get("resourceType") or "other").lower()
        entity = item.get("entity") if isinstance(item.get("entity"), str) else ""
        third = bool(entity) and not entities.get(str(entity), True)
        if third:
            per_entity[str(entity)] = per_entity.get(str(entity), 0) + 1
        resources.append(
            NetworkResource(
                url=url,
                resource_type=_RESOURCE_TYPES.get(raw_type, "other"),
                transfer_bytes=_int(item.get("transferSize")),
                resource_bytes=_int(item.get("resourceSize")),
                status=_int(item.get("statusCode")),
                mime_type=str(item.get("mimeType") or ""),
                third_party=third,
                entity=str(entity),
            )
        )
    return resources, per_entity


def _third_parties(
    audits: Mapping[str, Any], per_entity: Mapping[str, int]
) -> tuple[ThirdParty, ...]:
    audit = find_audit(audits, "third-parties-insight")
    parties = []
    for item in _items(audit.get("details") if audit else None):
        name = _text(item.get("entity"))
        if not name:
            continue
        parties.append(
            ThirdParty(
                entity=name,
                transfer_bytes=_int(item.get("transferSize")) or 0,
                main_thread_ms=_number(item.get("mainThreadTime")) or 0.0,
                requests=per_entity.get(name, 0),
            )
        )
    parties.sort(key=lambda party: (-party.transfer_bytes, party.entity))
    return tuple(parties[:MAX_ITEMS])


def parse_report(
    report: Mapping[str, Any],
    form_factor: FormFactor,
    *,
    source: PerfSource = PerfSource.LIGHTHOUSE,
    requested_url: str = "",
    duration_s: float = 0.0,
) -> LabRun:
    """Zamienia raport Lighthouse na ``LabRun``. Błąd uruchomienia (``runtimeError``) daje
    ``LabRun`` z polem ``error`` – bez wyjątku."""
    audits = report.get("audits")
    if not isinstance(audits, Mapping):
        raise ReportError("Raport Lighthouse nie zawiera sekcji „audits”.")
    url = requested_url or str(report.get("requestedUrl") or "")
    final_url = str(report.get("finalDisplayedUrl") or report.get("finalUrl") or url)
    version = str(report.get("lighthouseVersion") or "")
    settings = report.get("configSettings")
    settings = settings if isinstance(settings, Mapping) else {}
    runtime = report.get("runtimeError")
    if isinstance(runtime, Mapping) and runtime.get("code"):
        return LabRun(
            url=url,
            form_factor=form_factor,
            source=source,
            final_url=final_url,
            lighthouse_version=version,
            duration_s=duration_s,
            error=f"Lighthouse nie zmierzył strony: {runtime.get('message') or runtime['code']}",
            error_code=str(runtime.get("code")),
        )
    categories = report.get("categories")
    performance = categories.get("performance") if isinstance(categories, Mapping) else None
    if not isinstance(performance, Mapping):
        raise ReportError("Raport Lighthouse nie zawiera kategorii „performance”.")
    raw_score = _number(performance.get("score"))
    score = round(raw_score * 100) if raw_score is not None else None

    metrics: dict[str, Metric] = {}
    for key, audit_id in METRIC_AUDITS.items():
        audit = audits.get(audit_id)
        if not isinstance(audit, Mapping):
            continue
        if audit.get("scoreDisplayMode") in ("error", "notApplicable"):
            continue
        value = _number(audit.get("numericValue"))
        if value is None:
            continue
        metric_score = _number(audit.get("score"))
        metrics[key] = Metric(
            key=key,
            value=value,
            display=str(audit.get("displayValue") or "").replace("\xa0", " "),
            score=metric_score,
            rating=_rating_from_score(metric_score, METRICS[key].rate(value)),
        )

    groups = {}
    for ref in performance.get("auditRefs") or ():
        if isinstance(ref, Mapping) and isinstance(ref.get("id"), str):
            groups[ref["id"]] = str(ref.get("group") or "")
    lab_audits = []
    for audit_id, group in groups.items():
        if group not in ("insights", "diagnostics", "load-opportunities"):
            continue
        audit = audits.get(audit_id)
        if not isinstance(audit, Mapping):
            continue
        if audit.get("scoreDisplayMode") in ("error", "notApplicable", "manual"):
            continue
        lab_audits.append(
            _lab_audit(audit_id, audit, "insights" if group != "diagnostics" else "diagnostics")
        )

    resource_groups = []
    summary = audits.get("resource-summary")
    for item in _items(summary.get("details") if isinstance(summary, Mapping) else None):
        resource_type = str(item.get("resourceType") or "")
        if not resource_type:
            continue
        resource_groups.append(
            ResourceGroup(
                resource_type=resource_type,
                label=str(item.get("label") or resource_type),
                requests=_int(item.get("requestCount")) or 0,
                transfer_bytes=_int(item.get("transferSize")) or 0,
            )
        )
    entities = _entities(report)
    resources, per_entity = _network(audits, entities)
    total = next((g for g in resource_groups if g.resource_type == "total"), None)
    request_count = total.requests if total else (len(resources) if resources else None)
    transfer = total.transfer_bytes if total else None
    if transfer is None:
        weight = audits.get("total-byte-weight")
        transfer = _int(weight.get("numericValue")) if isinstance(weight, Mapping) else None
    resources.sort(key=lambda r: (-(r.transfer_bytes or 0), r.url))

    main_thread = []
    work = audits.get("mainthread-work-breakdown")
    for item in _items(work.get("details") if isinstance(work, Mapping) else None):
        duration = _number(item.get("duration"))
        if duration is None:
            continue
        group = str(item.get("group") or "")
        main_thread.append(
            (_GROUP_LABELS.get(group, str(item.get("groupLabel") or group)), duration)
        )
    dom = find_audit(audits, "dom-size-insight")
    server = audits.get("server-response-time")
    bootup = audits.get("bootup-time")
    warnings = tuple(w for w in report.get("runWarnings") or () if isinstance(w, str))
    lcp_element, lcp_lazy = _lcp_details(audits)
    return LabRun(
        url=url,
        form_factor=form_factor,
        source=source,
        final_url=final_url,
        score=score,
        metrics=metrics,
        audits=tuple(lab_audits),
        resource_groups=tuple(resource_groups),
        resources=tuple(resources[:MAX_RESOURCES]),
        request_count=request_count,
        transfer_bytes=transfer,
        third_parties=_third_parties(audits, per_entity),
        main_thread=tuple(main_thread),
        main_thread_ms=_number(work.get("numericValue")) if isinstance(work, Mapping) else None,
        js_execution_ms=_number(bootup.get("numericValue"))
        if isinstance(bootup, Mapping)
        else None,
        dom_elements=_int(dom.get("numericValue")) if dom else None,
        server_response_ms=(
            _number(server.get("numericValue")) if isinstance(server, Mapping) else None
        ),
        lcp_element=lcp_element,
        lcp_lazy_loaded=lcp_lazy,
        layout_shifts=_layout_shifts(audits),
        lighthouse_version=version,
        fetched_at=str(report.get("fetchTime") or ""),
        conditions=_conditions(settings, form_factor),
        warnings=warnings,
        duration_s=duration_s,
    )


def all_resources(report: Mapping[str, Any]) -> Iterable[NetworkResource]:
    """Wszystkie żądania z raportu (bez limitu) – do testów i analiz."""
    audits = report.get("audits")
    if not isinstance(audits, Mapping):
        return []
    return _network(audits, _entities(report))[0]
