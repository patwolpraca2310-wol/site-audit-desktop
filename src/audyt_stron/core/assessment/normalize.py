"""Normalizacja istniejących wyników Etapów 1–10 bez zmiany ich semantyki."""

from __future__ import annotations

from dataclasses import dataclass, replace

from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.audit.models import (
    Issue,
    IssueScope,
    IssueSource,
    PageAudit,
    RuleResult,
    RuleStatus,
    Section,
    Severity,
)
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.ux.models import ManualReview, UxSource


@dataclass(frozen=True)
class FindingRecord:
    rule_id: str
    category: ScoreCategory
    subcategory: str
    title: str
    description: str
    recommendation: str
    severity: Severity
    status: RuleStatus
    affected_urls: tuple[str, ...]
    occurrences: int
    scope: IssueScope
    source: IssueSource
    confidence: str = ""
    manual_review: bool = False


def score_category_for(section: Section) -> ScoreCategory:
    return {
        Section.SEO: ScoreCategory.SEO,
        Section.TECHNICAL: ScoreCategory.TECHNICAL,
        Section.PERFORMANCE: ScoreCategory.PERFORMANCE,
        Section.ACCESSIBILITY: ScoreCategory.ACCESSIBILITY,
        Section.UX: ScoreCategory.UX,
    }[section]


def from_result(result: RuleResult, url: str) -> FindingRecord:
    return FindingRecord(
        rule_id=result.rule_id,
        category=score_category_for(result.section),
        subcategory=result.subcategory,
        title=result.title,
        description=result.description,
        recommendation=result.recommendation,
        severity=result.severity,
        status=result.status,
        affected_urls=(url,),
        occurrences=max(1, result.count),
        scope=IssueScope.PAGE,
        source=result.source,
        confidence=result.confidence,
        manual_review=result.status is RuleStatus.UNVERIFIABLE,
    )


def from_issue(issue: Issue) -> FindingRecord:
    return FindingRecord(
        rule_id=issue.rule_id,
        category=score_category_for(issue.section),
        subcategory=issue.subcategory,
        title=issue.title,
        description=issue.description,
        recommendation=issue.recommendation,
        severity=issue.severity,
        status=issue.status,
        affected_urls=issue.affected_urls,
        occurrences=max(1, issue.occurrence_count),
        scope=issue.scope,
        source=issue.source,
        confidence=issue.confidence,
    )


def _ux_source(source: UxSource) -> IssueSource:
    return {
        UxSource.HTML: IssueSource.HTML,
        UxSource.BROWSER: IssueSource.BROWSER,
        UxSource.CRAWLER: IssueSource.CRAWLER,
        UxSource.AXE: IssueSource.AXE,
        UxSource.LIGHTHOUSE: IssueSource.LIGHTHOUSE,
        UxSource.COMBINED: IssueSource.CRAWLER,
    }[source]


def from_manual(item: ManualReview) -> FindingRecord:
    return FindingRecord(
        rule_id=item.rule_id,
        category=ScoreCategory.UX,
        subcategory=item.subcategory,
        title=item.title,
        description=item.description,
        recommendation=item.recommendation,
        severity=item.severity,
        status=RuleStatus.UNVERIFIABLE,
        affected_urls=item.affected_urls,
        occurrences=max(1, len(item.occurrences) or len(item.evidence)),
        scope=item.scope,
        source=_ux_source(item.source),
        confidence=item.confidence.value,
        manual_review=True,
    )


def page_findings(audit: PageAudit) -> tuple[FindingRecord, ...]:
    url = audit.fetch.final_url if audit.fetch else audit.source
    records = [from_result(result, url) for result in audit.results]
    # Manual review UX nie jest duplikowane w RuleResult i musi pozostać osobną listą.
    if audit.ux is not None:
        known = {record.rule_id for record in records}
        records.extend(
            from_manual(item) for item in audit.ux.manual_review if item.rule_id not in known
        )
    return tuple(records)


def site_findings(site: SiteAudit) -> tuple[FindingRecord, ...]:
    records = [from_issue(issue) for issue in site.issues]
    manual: dict[str, FindingRecord] = {}
    for page in site.analysed:
        if page.audit is None:
            continue
        for result in page.audit.results:
            if result.status is not RuleStatus.UNVERIFIABLE:
                continue
            record = from_result(result, page.address)
            current = manual.get(record.rule_id)
            if current is None:
                manual[record.rule_id] = record
            else:
                manual[record.rule_id] = replace(
                    current,
                    affected_urls=tuple(
                        dict.fromkeys((*current.affected_urls, *record.affected_urls))
                    ),
                    occurrences=current.occurrences + record.occurrences,
                    scope=IssueScope.MULTI_PAGE,
                )
    records.extend(manual.values())
    known = {record.rule_id for record in records}
    if site.ux is not None:
        records.extend(
            from_manual(item) for item in site.ux.manual_review if item.rule_id not in known
        )
    return tuple(records)
