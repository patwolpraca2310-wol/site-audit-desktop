"""Deterministyczny i audytowalny scoring 0–100 dla strony i witryny."""

from __future__ import annotations

import math
import time
from collections.abc import Iterable, Mapping
from dataclasses import replace

from audyt_stron.core.assessment.config import (
    ADVISORY_RULE_PREFIXES,
    CATEGORY_WEIGHTS,
    CONFIDENCE_MULTIPLIERS,
    ESSENTIAL_RULE_PREFIXES,
    IMPORTANT_RULE_PREFIXES,
    LIGHTHOUSE_MODE_WEIGHTS,
    LIGHTHOUSE_SHARE,
    MAX_REPEAT_MULTIPLIER,
    MAX_RULE_PENALTY,
    QUALITY_THRESHOLDS,
    SCOPE_MULTIPLIERS,
    SEVERITY_PENALTIES,
    SOURCE_MULTIPLIERS,
    STATUS_MULTIPLIERS,
    RuleWeightProfile,
    ScoreCategory,
)
from audyt_stron.core.assessment.models import (
    AuditScore,
    CategoryScore,
    DataAvailability,
    QualityBand,
    ScoreContribution,
)
from audyt_stron.core.assessment.normalize import (
    FindingRecord,
    page_findings,
    score_category_for,
    site_findings,
)
from audyt_stron.core.audit.models import IssueScope, IssueSource, PageAudit, RuleStatus, Severity
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.perf.models import FormFactor, PagePerformance, SitePerformance
from audyt_stron.core.text import plural_pl


def quality_band(score: int) -> QualityBand:
    threshold = next(item for item in QUALITY_THRESHOLDS if score >= item.minimum)
    return QualityBand(threshold.key, threshold.label)


def rule_profile(finding: FindingRecord) -> RuleWeightProfile:
    rule_id = finding.rule_id.lower()
    if any(rule_id.startswith(prefix) for prefix in ESSENTIAL_RULE_PREFIXES):
        return RuleWeightProfile.ESSENTIAL
    if any(rule_id.startswith(prefix) for prefix in IMPORTANT_RULE_PREFIXES):
        return RuleWeightProfile.IMPORTANT
    if any(rule_id.startswith(prefix) for prefix in ADVISORY_RULE_PREFIXES):
        return RuleWeightProfile.ADVISORY
    if finding.severity is Severity.CRITICAL:
        return RuleWeightProfile.ESSENTIAL
    if finding.severity is Severity.HIGH:
        return RuleWeightProfile.IMPORTANT
    if finding.severity is Severity.LOW:
        return RuleWeightProfile.ADVISORY
    return RuleWeightProfile.STANDARD


def _repeat_multiplier(finding: FindingRecord, total_pages: int) -> tuple[float, float]:
    affected = max(1, len(finding.affected_urls))
    share = min(1.0, affected / max(1, total_pages))
    coverage = 0.75 + 0.25 * math.sqrt(share)
    density = finding.occurrences / affected
    occurrences = 1.0 + min(0.16, 0.05 * math.log1p(max(0.0, density - 1.0)))
    return share, min(MAX_REPEAT_MULTIPLIER, coverage * occurrences)


def contribution_for(finding: FindingRecord, total_pages: int) -> ScoreContribution | None:
    if not finding.status.is_problem or finding.manual_review:
        return None
    status = STATUS_MULTIPLIERS.get(finding.status.value, 0.0)
    if status <= 0:
        return None
    profile = rule_profile(finding)
    share, repeat = _repeat_multiplier(finding, total_pages)
    confidence = CONFIDENCE_MULTIPLIERS.get(finding.confidence.lower(), 1.0)
    source = SOURCE_MULTIPLIERS.get(finding.source.value, 0.90)
    scope = SCOPE_MULTIPLIERS[finding.scope.value]
    raw = (
        SEVERITY_PENALTIES[finding.severity]
        * profile.multiplier
        * status
        * confidence
        * source
        * scope
        * repeat
    )
    penalty = min(MAX_RULE_PENALTY, raw)
    explanation = (
        f"{finding.severity.label.lower()}, profil {profile.label}, "
        f"{len(finding.affected_urls)}/{max(1, total_pages)} stron ({share:.0%}), "
        f"{finding.occurrences} "
        f"{plural_pl(finding.occurrences, 'wystąpienie', 'wystąpienia', 'wystąpień')}"
    )
    if finding.confidence:
        explanation += f", confidence {finding.confidence}"
    return ScoreContribution(
        rule_id=finding.rule_id,
        title=finding.title,
        category=finding.category,
        status=finding.status,
        severity=finding.severity,
        rule_profile=profile.label,
        rule_weight=profile.multiplier,
        affected_pages=len(finding.affected_urls),
        total_pages=max(1, total_pages),
        occurrences=finding.occurrences,
        scope=finding.scope,
        confidence=finding.confidence,
        source=finding.source,
        penalty=round(penalty, 3),
        explanation=explanation,
    )


def _generic_category(
    category: ScoreCategory,
    findings: Iterable[FindingRecord],
    total_pages: int,
    availability: DataAvailability,
    note: str = "",
) -> CategoryScore:
    if availability is DataAvailability.NO_DATA:
        return CategoryScore(
            category, CATEGORY_WEIGHTS[category], 0.0, availability, None, None, note=note
        )
    contributions = tuple(
        contribution
        for finding in findings
        if finding.category is category
        if (contribution := contribution_for(finding, total_pages)) is not None
    )
    penalties = sum(item.penalty for item in contributions)
    rounded_penalty = max(1, round(penalties)) if contributions else 0
    score = max(0, min(100, 100 - rounded_penalty))
    return CategoryScore(
        category=category,
        configured_weight=CATEGORY_WEIGHTS[category],
        effective_weight=0.0,
        availability=availability,
        score=score,
        band=quality_band(score),
        penalties=round(penalties, 3),
        contributions=tuple(sorted(contributions, key=lambda item: (-item.penalty, item.rule_id))),
        note=note,
    )


def _page_lighthouse(performance: PagePerformance | None) -> dict[str, float]:
    if performance is None:
        return {}
    values: dict[str, float] = {}
    for mode in FormFactor:
        score = performance.score(mode)
        if score is not None:
            values[mode.value] = float(score)
    return values


def _site_lighthouse(performance: SitePerformance | None) -> dict[str, float]:
    if performance is None:
        return {}
    values: dict[str, float] = {}
    for mode in FormFactor:
        summary = performance.summaries.get(mode)
        if summary is not None and summary.average_score is not None:
            values[mode.value] = float(summary.average_score)
            continue
        scores = [page.score(mode) for page in performance.pages]
        present = [float(score) for score in scores if score is not None]
        if present:
            values[mode.value] = sum(present) / len(present)
    return values


def _performance_category(
    findings: tuple[FindingRecord, ...], total_pages: int, modes: Mapping[str, float], note: str
) -> CategoryScore:
    category = ScoreCategory.PERFORMANCE
    if not modes:
        return _generic_category(category, (), total_pages, DataAvailability.NO_DATA, note)
    total_mode_weight = sum(LIGHTHOUSE_MODE_WEIGHTS[key] for key in modes)
    components: list[tuple[str, float]] = []
    lighthouse_penalty = 0.0
    synthetic: list[ScoreContribution] = []
    for key, score in sorted(modes.items()):
        normalized = LIGHTHOUSE_MODE_WEIGHTS[key] / total_mode_weight
        components.append((f"Lighthouse {key.title()}", round(score, 2)))
        penalty = (100.0 - score) * normalized * LIGHTHOUSE_SHARE
        lighthouse_penalty += penalty
        severity = (
            Severity.LOW
            if score >= 90
            else Severity.MEDIUM
            if score >= 75
            else Severity.HIGH
            if score >= 50
            else Severity.CRITICAL
        )
        status = (
            RuleStatus.PASS
            if score >= 90
            else RuleStatus.WARNING
            if score >= 50
            else RuleStatus.ERROR
        )
        synthetic.append(
            ScoreContribution(
                rule_id=f"performance.lighthouse.{key}",
                title=f"Lighthouse {key.title()}",
                category=category,
                status=status,
                severity=severity,
                rule_profile="wynik Lighthouse",
                rule_weight=normalized * LIGHTHOUSE_SHARE,
                affected_pages=total_pages,
                total_pages=total_pages,
                occurrences=1,
                scope=IssueScope.PAGE,
                confidence="high",
                source=IssueSource.LIGHTHOUSE,
                penalty=round(penalty, 3),
                explanation=(
                    f"Wynik {score:.0f}/100, udział w kategorii {normalized * LIGHTHOUSE_SHARE:.0%}"
                ),
            )
        )
    supplemental_findings = tuple(
        finding
        for finding in findings
        if not (finding.rule_id.startswith("perf.") and finding.rule_id.endswith(".score"))
    )
    generic = _generic_category(
        category, supplemental_findings, total_pages, DataAvailability.AVAILABLE
    )
    supplemental = min(25.0, generic.penalties) * (1.0 - LIGHTHOUSE_SHARE)
    scaled = tuple(
        replace(item, penalty=round(item.penalty * (1.0 - LIGHTHOUSE_SHARE), 3))
        for item in generic.contributions
    )
    penalties = lighthouse_penalty + supplemental
    score = max(0, min(100, round(100.0 - penalties)))
    return CategoryScore(
        category,
        CATEGORY_WEIGHTS[category],
        0.0,
        DataAvailability.AVAILABLE,
        score,
        quality_band(score),
        penalties=round(penalties, 3),
        contributions=tuple(
            sorted((*synthetic, *scaled), key=lambda item: (-item.penalty, item.rule_id))
        ),
        components=tuple(components),
        note=note,
    )


def _finalize(categories: list[CategoryScore], started: float) -> AuditScore:
    available = [item for item in categories if item.score is not None]
    configured = sum(item.configured_weight for item in available)
    finalized: list[CategoryScore] = []
    for item in categories:
        effective = (
            item.configured_weight / configured if item.score is not None and configured else 0.0
        )
        finalized.append(replace(item, effective_weight=effective))
    overall = None
    if available and configured:
        overall = round(
            sum(item.score * item.configured_weight for item in available if item.score is not None)
            / configured
        )
    included = tuple(item.category for item in finalized if item.score is not None)
    excluded = tuple(item.category for item in finalized if item.score is None)
    return AuditScore(
        overall,
        quality_band(overall) if overall is not None else None,
        tuple(finalized),
        included,
        excluded,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )


def score_page(audit: PageAudit) -> AuditScore:
    started = time.perf_counter()
    findings = page_findings(audit)
    present = {finding.category for finding in findings}
    categories = []
    for category in ScoreCategory:
        if category is ScoreCategory.PERFORMANCE:
            categories.append(
                _performance_category(
                    findings,
                    1,
                    _page_lighthouse(audit.performance),
                    "Mobile ma 60%, Desktop 40%; przy jednym profilu jego waga wynosi 100%.",
                )
            )
        else:
            available = category in present or (
                category is ScoreCategory.UX and audit.ux is not None
            )
            note = (
                "Automatyczna część audytu dostępności; wynik nie jest certyfikatem WCAG."
                if category is ScoreCategory.ACCESSIBILITY
                else ""
            )
            categories.append(
                _generic_category(
                    category,
                    findings,
                    1,
                    DataAvailability.AVAILABLE if available else DataAvailability.NO_DATA,
                    note,
                )
            )
    return _finalize(categories, started)


def executed_site_categories(site: SiteAudit) -> set[ScoreCategory]:
    """Kategorie, które faktycznie zostały wykonane – dowodem są wyniki reguł podstron (także
    zaliczone), problemy witryny albo wyniki pomiarów. Samo istnienie podsumowania (np.
    ``site.seo``, liczonego zawsze przez analizę witryny) nie jest dowodem wykonania."""
    executed: set[ScoreCategory] = set()
    for page in site.pages:
        if page.audit is not None:
            executed.update(score_category_for(result.section) for result in page.audit.results)
    executed.update(score_category_for(issue.section) for issue in site.issues)
    if site.accessibility is not None and site.accessibility.analysed:
        executed.add(ScoreCategory.ACCESSIBILITY)
    if site.ux is not None and site.ux.analysed:
        executed.add(ScoreCategory.UX)
    return executed


def score_site(site: SiteAudit) -> AuditScore:
    started = time.perf_counter()
    findings = site_findings(site)
    total_pages = max(1, len(site.analysed))
    executed = executed_site_categories(site)
    categories = []
    for category in ScoreCategory:
        if category is ScoreCategory.PERFORMANCE:
            categories.append(
                _performance_category(
                    findings,
                    total_pages,
                    _site_lighthouse(site.performance),
                    "Średnie Lighthouse ze zmierzonych stron; Mobile ma 60%, Desktop 40%.",
                )
            )
        else:
            note = (
                "Automatyczna część audytu dostępności; wynik nie jest certyfikatem WCAG."
                if category is ScoreCategory.ACCESSIBILITY
                else ""
            )
            categories.append(
                _generic_category(
                    category,
                    findings,
                    total_pages,
                    DataAvailability.AVAILABLE
                    if category in executed
                    else DataAvailability.NO_DATA,
                    note,
                )
            )
    return _finalize(categories, started)
