"""Dostępność całej witryny: strony bez problemów automatycznych, strony z problemami
krytycznymi, podział według wpływu i WCAG, problemy globalne i występujące na jednej stronie."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from audyt_stron.core.a11y import wcag
from audyt_stron.core.a11y.manual import merge_checks
from audyt_stron.core.a11y.models import AccessibilityResult, Impact, SiteAccessibility, WcagCount
from audyt_stron.core.audit.models import Issue, IssueScope

TOP_ISSUES = 6


def _axe_issues(issues: Sequence[Issue]) -> list[Issue]:
    return [
        issue
        for issue in issues
        if issue.rule_id.startswith("axe.") and issue.is_problem and issue.rule_id != "axe.run"
    ]


@dataclass
class _Bucket:
    level: str
    rules: set[str] = field(default_factory=set)
    pages: set[str] = field(default_factory=set)
    elements: int = 0


def summarize(
    results: Mapping[str, AccessibilityResult],
    issues: Sequence[Issue] = (),
    *,
    selection_note: str = "",
    tool_error: str = "",
    duration_s: float = 0.0,
) -> SiteAccessibility:
    ok = {url: result for url, result in results.items() if result.ok}
    impact_counts = {impact.value: 0 for impact in Impact}
    buckets: dict[str, _Bucket] = {}
    by_page = []
    for url, result in ok.items():
        by_page.append((url, len(result.violations), result.violation_count))
        for rule in result.violations:
            impact = Impact.parse(rule.impact)
            if impact is not None:
                impact_counts[impact.value] += 1
            for criterion in wcag.criteria(rule.tags) or ("",):
                bucket = buckets.setdefault(criterion, _Bucket(wcag.level(rule.tags)))
                bucket.rules.add(rule.rule_id)
                bucket.pages.add(url)
                bucket.elements += rule.node_count
    counts = [
        WcagCount(
            criterion=criterion,
            name=wcag.criterion_name(criterion) if criterion else wcag.BEST_PRACTICE,
            level=bucket.level if criterion else "",
            rules=len(bucket.rules),
            pages=len(bucket.pages),
            elements=bucket.elements,
        )
        for criterion, bucket in buckets.items()
    ]
    counts.sort(key=lambda c: (c.criterion == "", [int(p) for p in c.criterion.split(".") if p]))
    axe = _axe_issues(issues)
    ranked = sorted(axe, key=lambda i: (-i.affected_url_count, -i.severity.value, i.title))
    engines = {result.engine_version for result in ok.values() if result.engine_version}
    return SiteAccessibility(
        analysed=len(ok),
        failed=len(results) - len(ok),
        pages_without_issues=sum(1 for result in ok.values() if not result.violations),
        pages_with_critical=sum(1 for result in ok.values() if result.has_critical),
        violations=sum(len(result.violations) for result in ok.values()),
        elements=sum(result.violation_count for result in ok.values()),
        impact_counts=impact_counts,
        by_wcag=tuple(counts),
        by_page=tuple(sorted(by_page, key=lambda row: (-row[2], row[0]))),
        global_issues=tuple(i.rule_id for i in ranked if i.scope is IssueScope.SITE_WIDE),
        single_page_issues=tuple(i.rule_id for i in ranked if i.affected_url_count == 1),
        top_issues=tuple(i.rule_id for i in ranked[:TOP_ISSUES]),
        manual_checks=merge_checks(result.manual_checks for result in ok.values()),
        needs_review=sum(len(result.incomplete) for result in ok.values()),
        selection_note=selection_note,
        engine=f"axe-core {', '.join(sorted(engines))}" if engines else "axe-core",
        tool_error=tool_error,
        duration_s=duration_s,
    )
