"""Porównanie snapshotów bez ponownego uruchamiania narzędzi pomiarowych."""

from __future__ import annotations

from collections import defaultdict
from statistics import fmean
from time import perf_counter
from urllib.parse import urlsplit

from audyt_stron.core.comparison.config import PAGE_SCORE_TOLERANCE, PERFORMANCE_TOLERANCES
from audyt_stron.core.comparison.models import (
    ChangeState,
    ComparisonResult,
    CounterDelta,
    FindingChange,
    Highlight,
    MetricDelta,
    PageChange,
    ScoreDelta,
)
from audyt_stron.core.history.models import AuditSnapshot, SnapshotFinding, SnapshotMetric
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.text import plural_pl

_SEVERITY = {"low": 1, "medium": 2, "high": 3, "critical": 4}
_PRIORITY = {"p4": 1, "p3": 2, "p2": 3, "p1": 4}
_SCOPE = {"page": 1, "multi_page": 2, "site_wide": 3}


def _score(key: str, label: str, before: int | None, after: int | None) -> ScoreDelta:
    comparable = before is not None and after is not None
    return ScoreDelta(key, label, before, after, after - before if comparable else None, comparable)


def _normalized(address: str) -> str:
    return url_key(address) if urlsplit(address).scheme else address


def _urls(item: SnapshotFinding) -> frozenset[str]:
    return frozenset(_normalized(address) for address in item.affected_urls)


def _finding_key(item: SnapshotFinding) -> str:
    """Klucz zgodny z formatem 1.5.0 – używany tylko, gdy snapshot zawiera kilka wpisów
    tej samej reguły (np. ręcznie zbudowany import)."""
    suffix = ""
    if item.scope == "page" and len(item.affected_urls) == 1:
        suffix = "|" + _normalized(item.affected_urls[0])
    return f"{item.rule_id}|{item.scope}{suffix}"


def _side_key(item: SnapshotFinding) -> str:
    return f"{item.rule_id}|{min(_urls(item), default='')}"


def _pairs(
    before: tuple[SnapshotFinding, ...], after: tuple[SnapshotFinding, ...]
) -> list[tuple[str, SnapshotFinding | None, SnapshotFinding | None]]:
    """Dopasowanie problemów: podstawą jest ``rule_id`` (tytuł i kolejność bez znaczenia).

    Ten sam ``rule_id`` przed i po zmianie to kontynuacja tego samego problemu, także gdy zmienił
    się zakres (np. MULTI_PAGE → PAGE) – o ile zbiory dotkniętych adresów się pokrywają albo
    któryś z nich jest pusty. Rozłączne zbiory adresów oznaczają dwa różne problemy: problem
    rozwiązany na dawnych adresach i nowy na innych.
    """
    old: dict[str, list[SnapshotFinding]] = defaultdict(list)
    new: dict[str, list[SnapshotFinding]] = defaultdict(list)
    for item in before:
        old[item.rule_id].append(item)
    for item in after:
        new[item.rule_id].append(item)
    pairs: list[tuple[str, SnapshotFinding | None, SnapshotFinding | None]] = []
    for rule_id in sorted(old.keys() | new.keys()):
        lefts, rights = old.get(rule_id, []), new.get(rule_id, [])
        if len(lefts) > 1 or len(rights) > 1:
            left_keys = {_finding_key(item): item for item in lefts}
            right_keys = {_finding_key(item): item for item in rights}
            pairs.extend(
                (key, left_keys.get(key), right_keys.get(key))
                for key in sorted(left_keys.keys() | right_keys.keys())
            )
            continue
        left = lefts[0] if lefts else None
        right = rights[0] if rights else None
        if left is not None and right is not None:
            left_urls, right_urls = _urls(left), _urls(right)
            if left_urls and right_urls and left_urls.isdisjoint(right_urls):
                pairs.append((_side_key(left), left, None))
                pairs.append((_side_key(right), None, right))
                continue
        pairs.append((rule_id, left, right))
    return pairs


def _finding_state(before: SnapshotFinding, after: SnapshotFinding) -> ChangeState:
    if before.manual_review or after.manual_review:
        return ChangeState.MANUAL_REVIEW
    before_rank = (_SEVERITY.get(before.severity, 0), _PRIORITY.get(before.priority, 0))
    after_rank = (_SEVERITY.get(after.severity, 0), _PRIORITY.get(after.priority, 0))
    if after_rank > before_rank:
        return ChangeState.WORSENED
    if after_rank < before_rank:
        return ChangeState.IMPROVED
    # Zakres decyduje pierwszy (PAGE < MULTI_PAGE < SITE_WIDE): zawężenie problemu to poprawa,
    # rozszerzenie – pogorszenie. W tym samym zakresie liczą się adresy, potem wystąpienia.
    before_range = (_SCOPE.get(before.scope, 0), len(before.affected_urls), before.occurrences)
    after_range = (_SCOPE.get(after.scope, 0), len(after.affected_urls), after.occurrences)
    if after_range > before_range:
        return ChangeState.WORSENED
    if after_range < before_range:
        return ChangeState.IMPROVED
    return ChangeState.UNCHANGED


def _findings(before: AuditSnapshot, after: AuditSnapshot) -> tuple[FindingChange, ...]:
    result: list[FindingChange] = []
    for key, left, right in _pairs(before.findings, after.findings):
        if left is None and right is not None:
            state = ChangeState.MANUAL_REVIEW if right.manual_review else ChangeState.NEW
        elif right is None and left is not None:
            state = ChangeState.MANUAL_REVIEW if left.manual_review else ChangeState.RESOLVED
        elif left is not None and right is not None:
            state = _finding_state(left, right)
        else:  # pragma: no cover - niemożliwe dla unii kluczy
            continue
        result.append(
            FindingChange(
                key,
                state,
                left,
                right,
                bool(left and right and left.severity != right.severity),
                bool(left and right and left.priority != right.priority),
                (right.occurrences if right else 0) - (left.occurrences if left else 0),
                len(right.affected_urls if right else ()) - len(left.affected_urls if left else ()),
            )
        )
    state_order = {
        ChangeState.WORSENED: 0,
        ChangeState.NEW: 1,
        ChangeState.IMPROVED: 2,
        ChangeState.RESOLVED: 3,
        ChangeState.UNCHANGED: 4,
        ChangeState.MANUAL_REVIEW: 5,
    }
    return tuple(sorted(result, key=lambda item: (state_order[item.state], item.key)))


def _metric_values(
    items: tuple[SnapshotMetric, ...],
) -> dict[tuple[str, str, str], tuple[str, str, float]]:
    grouped: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    labels: dict[tuple[str, str, str], tuple[str, str]] = {}
    for item in items:
        if item.value is None:
            continue
        key = (item.key, item.mode, item.source)
        grouped[key].append(float(item.value))
        labels[key] = (item.label.split(" · ")[-1], item.unit)
    return {key: (*labels[key], fmean(values)) for key, values in grouped.items()}


def _performance(before: AuditSnapshot, after: AuditSnapshot) -> tuple[MetricDelta, ...]:
    old, new = _metric_values(before.performance), _metric_values(after.performance)
    result: list[MetricDelta] = []
    for identity in sorted(old.keys() | new.keys()):
        key, mode, source = identity
        left = old.get(identity)
        right = new.get(identity)
        before_value = left[2] if left else None
        after_value = right[2] if right else None
        label, unit = (right or left or (key, "", 0.0))[:2]
        tolerance_spec = PERFORMANCE_TOLERANCES.get(key)
        tolerance = tolerance_spec.threshold(before_value or 0.0) if tolerance_spec else 0.0
        comparable = before_value is not None and after_value is not None
        delta = after_value - before_value if comparable else None
        significant = comparable and abs(delta or 0.0) > tolerance
        if not comparable or not significant:
            state = ChangeState.UNCHANGED
        else:
            lower_better = tolerance_spec.lower_is_better if tolerance_spec else True
            improved = (delta or 0.0) < 0 if lower_better else (delta or 0.0) > 0
            state = ChangeState.IMPROVED if improved else ChangeState.WORSENED
        result.append(
            MetricDelta(
                key,
                label,
                mode,
                source,
                before_value,
                after_value,
                delta,
                tolerance,
                significant,
                state,
                unit,
            )
        )
    return tuple(result)


def _counters(
    before: tuple[tuple[str, object], ...],
    after: tuple[tuple[str, object], ...],
    labels: dict[str, str],
) -> tuple[CounterDelta, ...]:
    old, new = dict(before), dict(after)
    output: list[CounterDelta] = []
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key), new.get(key)
        numeric = isinstance(left, int | float) and isinstance(right, int | float)
        output.append(
            CounterDelta(
                key,
                labels.get(key, key.replace("_", " ").capitalize()),
                left if isinstance(left, int | float | str) else None,
                right if isinstance(right, int | float | str) else None,
                right - left if numeric else None,
                numeric,
            )
        )
    return tuple(output)


def _pages(before: AuditSnapshot, after: AuditSnapshot) -> tuple[PageChange, ...]:
    old = {page.normalized_url: page for page in before.pages}
    new = {page.normalized_url: page for page in after.pages}
    result: list[PageChange] = []
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key), new.get(key)
        if left is None and right is not None:
            state = ChangeState.NEW
        elif right is None and left is not None:
            state = ChangeState.RESOLVED
        elif left is not None and right is not None:
            old_error = bool(left.status and left.status >= 400)
            new_error = bool(right.status and right.status >= 400)
            if old_error and not new_error:
                state = ChangeState.IMPROVED
            elif new_error and not old_error:
                state = ChangeState.WORSENED
            elif (
                left.score is not None
                and right.score is not None
                and abs(right.score - left.score) > PAGE_SCORE_TOLERANCE
            ):
                state = ChangeState.IMPROVED if right.score > left.score else ChangeState.WORSENED
            else:
                state = ChangeState.UNCHANGED
        else:  # pragma: no cover
            continue
        result.append(
            PageChange(
                key,
                left.url if left else "",
                right.url if right else "",
                left.score if left else None,
                right.score if right else None,
                left.status if left else None,
                right.status if right else None,
                state,
            )
        )
    return tuple(result)


def _finding_weight(change: FindingChange) -> float:
    item = change.finding
    base = _SEVERITY.get(item.severity, 0) * 20 + _PRIORITY.get(item.priority, 0) * 15
    if item.scope == "site_wide":
        base += 12
    if item.source in ("axe", "lighthouse", "http", "robots"):
        base += 5
    return base + min(10, len(item.affected_urls))


def _highlights(
    findings: tuple[FindingChange, ...],
    categories: tuple[ScoreDelta, ...],
    performance: tuple[MetricDelta, ...],
    *,
    positive: bool,
) -> tuple[Highlight, ...]:
    accepted = (
        {ChangeState.RESOLVED, ChangeState.IMPROVED}
        if positive
        else {ChangeState.NEW, ChangeState.WORSENED}
    )
    state = ChangeState.IMPROVED if positive else ChangeState.WORSENED
    values = [
        Highlight(
            item.key,
            item.finding.title,
            f"{item.state.label}: {item.finding.rule_id}",
            _finding_weight(item),
            item.state,
        )
        for item in findings
        if item.state in accepted
    ]
    for item in categories:
        if item.delta is not None and (item.delta >= 3 if positive else item.delta <= -3):
            values.append(
                Highlight(
                    f"score:{item.key}",
                    f"Wynik {item.label}",
                    f"{item.before} → {item.after} ({item.delta:+d})",
                    abs(item.delta) * 4,
                    state,
                )
            )
    for item in performance:
        if item.state is state and item.significant:
            values.append(
                Highlight(
                    f"perf:{item.key}:{item.mode}",
                    f"{item.label} {item.mode}".strip(),
                    f"{item.before:g} → {item.after:g} {item.unit}"
                    if item.before is not None and item.after is not None
                    else "",
                    25 + abs(item.delta or 0) / max(1, item.tolerance),
                    state,
                )
            )
    deduplicated = {item.key: item for item in values}
    return tuple(sorted(deduplicated.values(), key=lambda item: (-item.weight, item.key))[:5])


def _summary(
    overall: ScoreDelta,
    findings: tuple[FindingChange, ...],
    categories: tuple[ScoreDelta, ...],
    after: AuditSnapshot,
) -> str:
    if overall.comparable:
        if overall.delta and overall.delta > 0:
            first = f"Wynik witryny wzrósł z {overall.before} do {overall.after} punktów."
        elif overall.delta and overall.delta < 0:
            first = f"Wynik witryny spadł z {overall.before} do {overall.after} punktów."
        else:
            first = f"Wynik witryny pozostał na poziomie {overall.after} punktów."
    else:
        first = "Brak porównywalnych danych dla wyniku ogólnego."
    counts = {state: sum(item.state is state for item in findings) for state in ChangeState}
    resolved, new = counts[ChangeState.RESOLVED], counts[ChangeState.NEW]
    appeared = plural_pl(
        new, f"pojawił się {new} nowy", f"pojawiły się {new} nowe", f"pojawiło się {new} nowych"
    )
    second = (
        f"Rozwiązano {resolved} {plural_pl(resolved, 'problem', 'problemy', 'problemów')}, "
        f"{appeared}, {counts[ChangeState.IMPROVED]} poprawiono, "
        f"a {counts[ChangeState.WORSENED]} pogorszono."
    )
    comparable = [item for item in categories if item.delta is not None]
    best = max(comparable, key=lambda item: item.delta or 0, default=None)
    third = (
        f" Największą poprawę odnotowano w kategorii {best.label}."
        if best and (best.delta or 0) > 0
        else ""
    )
    p1 = after.priority_count("p1")
    last = (
        f" Nadal {plural_pl(p1, 'występuje', 'występują', 'występuje')} {p1} "
        f"{plural_pl(p1, 'problem', 'problemy', 'problemów')} priorytetu P1."
        if p1
        else ""
    )
    return f"{first} {second}{third}{last}".strip()


def compare_snapshots(before: AuditSnapshot, after: AuditSnapshot) -> ComparisonResult:
    """Porównuje wyłącznie zapisane liczby; nie przelicza historycznego scoringu."""
    started = perf_counter()
    overall = _score("overall", "Overall Score", before.overall_score, after.overall_score)
    old_categories = {item.key: item for item in before.categories}
    new_categories = {item.key: item for item in after.categories}
    categories = tuple(
        _score(
            key,
            (new_categories.get(key) or old_categories[key]).label,
            old_categories[key].score if key in old_categories else None,
            new_categories[key].score if key in new_categories else None,
        )
        for key in sorted(old_categories.keys() | new_categories.keys())
    )
    findings = _findings(before, after)
    performance = _performance(before, after)
    accessibility = _counters(before.accessibility, after.accessibility, {})
    old_axe = {item.rule_id for item in before.findings if item.source == "axe"}
    new_axe = {item.rule_id for item in after.findings if item.source == "axe"}
    accessibility += (
        CounterDelta(
            "resolved_axe_rules",
            "Rozwiązane reguły axe",
            0,
            len(old_axe - new_axe),
            len(old_axe - new_axe),
        ),
        CounterDelta(
            "new_axe_rules",
            "Nowe reguły axe",
            0,
            len(new_axe - old_axe),
            len(new_axe - old_axe),
        ),
    )
    ux = _counters(before.ux, after.ux, {})
    structure = _counters(before.structure, after.structure, {})
    coverage = (
        CounterDelta(
            "analysed_pages",
            "Przeanalizowane strony",
            before.analysed_pages,
            after.analysed_pages,
            after.analysed_pages - before.analysed_pages,
        ),
        CounterDelta(
            "skipped_pages",
            "Pominięte strony",
            before.skipped_pages,
            after.skipped_pages,
            after.skipped_pages - before.skipped_pages,
        ),
        CounterDelta(
            "quick_wins",
            "Quick Wins",
            len(before.quick_wins),
            len(after.quick_wins),
            len(after.quick_wins) - len(before.quick_wins),
        ),
        *(
            CounterDelta(
                f"priority_{key}",
                f"Priorytet {key.upper()}",
                before.priority_count(key),
                after.priority_count(key),
                after.priority_count(key) - before.priority_count(key),
            )
            for key in ("p1", "p2", "p3", "p4")
        ),
    )
    pages = _pages(before, after)
    warning = ""
    if (before.domain or before.site_name) != (after.domain or after.site_name):
        warning = "Porównujesz audyty różnych domen; interpretuj wynik ostrożnie."
    improvements = _highlights(findings, categories, performance, positive=True)
    regressions = _highlights(findings, categories, performance, positive=False)
    duration = (perf_counter() - started) * 1000
    return ComparisonResult(
        before,
        after,
        warning,
        overall,
        categories,
        findings,
        performance,
        accessibility,
        ux,
        structure,
        coverage,
        pages,
        improvements,
        regressions,
        _summary(overall, findings, categories, after),
        duration,
    )
