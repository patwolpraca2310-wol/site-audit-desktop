"""Etap 12: priorytet naprawy niezależny od technicznej severity."""

from __future__ import annotations

import time

from audyt_stron.core.assessment.config import (
    HIGH_EFFORT_RULE_TOKENS,
    PRIORITY_THRESHOLDS,
    QUICK_WIN_RULE_TOKENS,
    ScoreCategory,
)
from audyt_stron.core.assessment.models import (
    REPAIR_PLAN_STAGES,
    Effort,
    ImpactArea,
    PrioritizedIssue,
    PriorityLevel,
    PrioritySummary,
    RepairPlan,
)
from audyt_stron.core.assessment.normalize import FindingRecord, page_findings, site_findings
from audyt_stron.core.audit.models import IssueScope, PageAudit, Severity
from audyt_stron.core.crawl.models import SiteAudit

_SEVERITY_POINTS = {
    Severity.CRITICAL: 70.0,
    Severity.HIGH: 48.0,
    Severity.MEDIUM: 27.0,
    Severity.LOW: 12.0,
}
_CONFIDENCE = {"high": 1.0, "medium": 0.78, "low": 0.48, "": 1.0}
#: Fragmenty rule_id reguł UX wpływających na konwersję (każdy pasuje do istniejących reguł).
CONVERSION_TOKENS = ("cta", "contact", "form", "ecommerce", "local")


def impacts_for(finding: FindingRecord) -> tuple[ImpactArea, ...]:
    impacts: list[ImpactArea] = []
    if finding.category is ScoreCategory.SEO:
        impacts.append(ImpactArea.SEO)
    elif finding.category is ScoreCategory.TECHNICAL:
        impacts.append(ImpactArea.TECHNICAL)
        if (
            "security" in finding.rule_id
            or "https" in finding.rule_id
            or "mixed" in finding.rule_id
        ):
            impacts.append(ImpactArea.SECURITY)
    elif finding.category is ScoreCategory.PERFORMANCE:
        impacts.extend((ImpactArea.PERFORMANCE, ImpactArea.UX))
    elif finding.category is ScoreCategory.ACCESSIBILITY:
        impacts.extend((ImpactArea.ACCESSIBILITY, ImpactArea.UX))
    else:
        impacts.append(ImpactArea.UX)
        text = f"{finding.rule_id} {finding.subcategory}".lower()
        if any(token in text for token in CONVERSION_TOKENS):
            impacts.append(ImpactArea.CONVERSION)
        if "trust" in text:
            impacts.append(ImpactArea.TRUST)
    return tuple(dict.fromkeys(impacts))


def effort_for(finding: FindingRecord) -> Effort:
    if finding.manual_review:
        return Effort.MANUAL_REVIEW
    rule_id = finding.rule_id.lower()
    if any(token in rule_id for token in QUICK_WIN_RULE_TOKENS):
        return Effort.QUICK_WIN
    if any(token in rule_id for token in HIGH_EFFORT_RULE_TOKENS):
        return Effort.HIGH
    if finding.category is ScoreCategory.PERFORMANCE or finding.scope is IssueScope.SITE_WIDE:
        return Effort.MEDIUM
    if finding.source.value in ("html", "http"):
        return Effort.LOW
    return Effort.MEDIUM


def _priority_level(score: float) -> PriorityLevel:
    key = next(key for minimum, key in PRIORITY_THRESHOLDS if score >= minimum)
    return PriorityLevel(key)


def prioritize(finding: FindingRecord, total_pages: int) -> PrioritizedIssue:
    impacts = impacts_for(finding)
    effort = effort_for(finding)
    if finding.manual_review:
        score = 0.0
        level = PriorityLevel.P4
    else:
        share = min(1.0, len(finding.affected_urls) / max(1, total_pages))
        scope_points = 6.0 * share + (7.0 if finding.scope is IssueScope.SITE_WIDE else 0.0)
        impact_points = min(9.0, len(impacts) * 3.0)
        source_points = (
            5.0 if finding.source.value in ("axe", "lighthouse", "pagespeed", "http") else 2.0
        )
        confidence = _CONFIDENCE.get(finding.confidence.lower(), 1.0)
        score = (
            _SEVERITY_POINTS[finding.severity] + scope_points + impact_points + source_points
        ) * confidence
        score = min(100.0, score)
        level = _priority_level(score)
    quick_win = (
        not finding.manual_review
        and effort is Effort.QUICK_WIN
        and score >= PRIORITY_THRESHOLDS[2][0]
        and finding.confidence.lower() != "low"
    )
    return PrioritizedIssue(
        rule_id=finding.rule_id,
        category=finding.category,
        title=finding.title,
        description=finding.description,
        recommendation=finding.recommendation,
        severity=finding.severity,
        status=finding.status,
        priority=level,
        priority_score=round(score, 2),
        impacts=impacts,
        effort=effort,
        quick_win=quick_win,
        confidence=finding.confidence,
        affected_urls=finding.affected_urls,
        occurrence_count=finding.occurrences,
        scope=finding.scope,
        source=finding.source,
        manual_review=finding.manual_review,
    )


def _summary(
    findings: tuple[FindingRecord, ...], total_pages: int, started: float
) -> PrioritySummary:
    # Deduplication po rule_id chroni przed powieleniem tego samego problemu z agregacji.
    unique: dict[str, FindingRecord] = {}
    for finding in findings:
        if not finding.status.is_problem and not finding.manual_review:
            continue
        current = unique.get(finding.rule_id)
        if current is None or len(finding.affected_urls) > len(current.affected_urls):
            unique[finding.rule_id] = finding
    items = [prioritize(finding, total_pages) for finding in unique.values()]
    items.sort(
        key=lambda item: (
            item.manual_review,
            item.priority.rank,
            -item.priority_score,
            -len(item.affected_urls),
            item.rule_id,
        )
    )
    automatic = [item for item in items if not item.manual_review]
    quick = [item for item in automatic if item.quick_win]
    global_items = [
        item
        for item in automatic
        if item.scope is IssueScope.SITE_WIDE
        or len(item.affected_urls) / max(1, total_pages) >= 0.80
    ]
    widespread = sorted(
        automatic, key=lambda item: (-len(item.affected_urls), item.priority.rank, item.rule_id)
    )
    stages = {
        key: tuple(item for item in automatic if item.priority in levels)
        for key, levels in REPAIR_PLAN_STAGES
    }
    plan = RepairPlan(
        first=stages["first"],
        next=stages["next"],
        later=stages["later"],
        manual_review=tuple(item for item in items if item.manual_review),
    )
    return PrioritySummary(
        items=tuple(items),
        top_issues=tuple(automatic[:5]),
        quick_wins=tuple(quick[:5]),
        global_issues=tuple(global_items[:5]),
        widespread_issues=tuple(widespread[:5]),
        plan=plan,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )


def prioritize_page(audit: PageAudit) -> PrioritySummary:
    started = time.perf_counter()
    return _summary(page_findings(audit), 1, started)


def prioritize_site(site: SiteAudit) -> PrioritySummary:
    started = time.perf_counter()
    return _summary(site_findings(site), max(1, len(site.analysed)), started)
