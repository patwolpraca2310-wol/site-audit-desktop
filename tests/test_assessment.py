"""Etapy 11–13: scoring, priorytety i deterministyczne executive summary."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from audyt_stron.core.assessment.config import CATEGORY_WEIGHTS, ScoreCategory
from audyt_stron.core.assessment.models import (
    DataAvailability,
    Effort,
    ImpactArea,
    PriorityLevel,
)
from audyt_stron.core.assessment.normalize import FindingRecord
from audyt_stron.core.assessment.priorities import prioritize, prioritize_page, prioritize_site
from audyt_stron.core.assessment.scoring import quality_band, score_page, score_site
from audyt_stron.core.assessment.service import assess_page, assess_site, with_page_assessment
from audyt_stron.core.assessment.summary import summarize_page, summarize_site
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.audit.models import (
    DocumentStats,
    Evidence,
    Issue,
    IssueScope,
    IssueSource,
    PageAudit,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
)
from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.core.perf.models import (
    FormFactor,
    LabRun,
    ModeSummary,
    PagePerformance,
    PerfSource,
    SitePerformance,
)
from audyt_stron.core.runner import run_audit

FIXTURES = Path(__file__).parent / "fixtures" / "scoring"
URL = "https://example.com/"


def rule(
    rule_id: str,
    category: RuleCategory,
    status: RuleStatus = RuleStatus.PASS,
    severity: Severity = Severity.LOW,
    *,
    count: int = 0,
    confidence: str = "",
    source: IssueSource = IssueSource.HTML,
) -> RuleResult:
    return RuleResult(
        rule_id,
        category,
        rule_id,
        f"Opis {rule_id}",
        status,
        severity,
        f"Wynik {rule_id}",
        count,
        (),
        f"Napraw {rule_id}",
        confidence=confidence,
        source=source,
    )


def page(*extra: RuleResult, performance: PagePerformance | None = None) -> PageAudit:
    baseline = (
        rule("seo.baseline", RuleCategory.SEO),
        rule("technical.baseline", RuleCategory.TECHNICAL),
        rule("a11y.baseline", RuleCategory.ACCESSIBILITY),
        rule("ux.baseline", RuleCategory.UX, confidence="high"),
    )
    return PageAudit(
        URL,
        AuditKind.HTML,
        (*baseline, *extra),
        DocumentStats(1000, 20, 500),
        datetime(2026, 1, 1),
        1.25,
        performance=performance,
    )


def lighthouse(mobile: int | None = None, desktop: int | None = None) -> PagePerformance:
    lab = {}
    for mode, score in ((FormFactor.MOBILE, mobile), (FormFactor.DESKTOP, desktop)):
        if score is not None:
            lab[mode] = LabRun(URL, mode, PerfSource.LIGHTHOUSE, score=score)
    return PagePerformance(URL, lab=lab, modes=tuple(lab))


def issue(
    rule_id: str,
    severity: Severity,
    urls: tuple[str, ...],
    *,
    category: RuleCategory = RuleCategory.SEO,
    scope: IssueScope = IssueScope.MULTI_PAGE,
    confidence: str = "",
    occurrences: int | None = None,
    source: IssueSource = IssueSource.CRAWLER,
) -> Issue:
    return Issue(
        rule_id,
        category,
        "test",
        rule_id,
        f"Opis {rule_id}",
        severity,
        RuleStatus.ERROR,
        f"Wynik {rule_id}",
        urls,
        occurrences if occurrences is not None else len(urls),
        tuple(Evidence(url, "dowód") for url in urls[:3]),
        f"Napraw {rule_id}",
        scope,
        source,
        confidence=confidence,
    )


def site_with(issues: tuple[Issue, ...], pages: int = 10) -> SiteAudit:
    records = tuple(
        PageRecord(f"https://example.com/{index}", 0, audit=page()) for index in range(pages)
    )
    return SiteAudit(
        URL,
        URL,
        "host",
        records,
        (),
        pages,
        datetime(2026, 1, 1),
        4.5,
        issues=issues,
    )


def finding(
    severity: Severity,
    *,
    rule_id: str = "test.problem",
    category: ScoreCategory = ScoreCategory.TECHNICAL,
    scope: IssueScope = IssueScope.PAGE,
    confidence: str = "",
    manual: bool = False,
) -> FindingRecord:
    return FindingRecord(
        rule_id,
        category,
        "test",
        rule_id,
        "Opis",
        "Zalecenie",
        severity,
        RuleStatus.UNVERIFIABLE if manual else RuleStatus.ERROR,
        (URL,),
        1,
        scope,
        IssueSource.HTML,
        confidence,
        manual,
    )


def test_category_weights_have_one_source_and_sum_to_100_percent() -> None:
    assert CATEGORY_WEIGHTS == {
        ScoreCategory.SEO: 0.25,
        ScoreCategory.TECHNICAL: 0.20,
        ScoreCategory.PERFORMANCE: 0.20,
        ScoreCategory.ACCESSIBILITY: 0.15,
        ScoreCategory.UX: 0.20,
    }
    assert sum(CATEGORY_WEIGHTS.values()) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("score", "label"),
    [
        (100, "Bardzo dobry"),
        (90, "Bardzo dobry"),
        (89, "Dobry"),
        (75, "Dobry"),
        (74, "Wymaga poprawy"),
        (60, "Wymaga poprawy"),
        (59, "Słaby"),
        (40, "Słaby"),
        (39, "Bardzo słaby"),
        (0, "Bardzo słaby"),
    ],
)
def test_quality_thresholds(score: int, label: str) -> None:
    assert quality_band(score).label == label


def test_ideal_audit_scores_100_without_performance() -> None:
    score = score_page(page())
    assert score.overall == 100
    assert score.category(ScoreCategory.PERFORMANCE).availability is DataAvailability.NO_DATA
    assert ScoreCategory.PERFORMANCE in score.excluded_categories


def test_one_low_problem_has_small_bounded_penalty() -> None:
    score = score_page(page(rule("minor", RuleCategory.SEO, RuleStatus.WARNING, Severity.LOW)))
    assert 97 <= (score.category(ScoreCategory.SEO).score or 0) <= 99


def test_high_and_critical_problems_are_visible_but_not_automatic_zero() -> None:
    high = score_page(page(rule("high", RuleCategory.SEO, RuleStatus.ERROR, Severity.HIGH)))
    critical = score_page(
        page(rule("critical", RuleCategory.SEO, RuleStatus.ERROR, Severity.CRITICAL))
    )
    assert (
        0
        < (critical.category(ScoreCategory.SEO).score or 0)
        < (high.category(ScoreCategory.SEO).score or 0)
    )


def test_many_info_and_unverifiable_results_do_not_reduce_score() -> None:
    extras = tuple(
        rule(f"info.{i}", RuleCategory.SEO, RuleStatus.INFO, Severity.HIGH) for i in range(100)
    )
    extras += (rule("manual", RuleCategory.SEO, RuleStatus.UNVERIFIABLE, Severity.CRITICAL),)
    score = score_page(page(*extras))
    assert score.category(ScoreCategory.SEO).score == 100
    assert not score.category(ScoreCategory.SEO).contributions


def test_missing_category_is_renormalized_not_zero() -> None:
    audit = replace(page(), results=(rule("seo.only", RuleCategory.SEO),))
    score = score_page(audit)
    assert score.overall == 100
    assert score.category(ScoreCategory.SEO).effective_weight == 1.0
    assert all(item.score is None for item in score.categories[1:])


def test_mobile_only_lighthouse_works() -> None:
    result = score_page(page(performance=lighthouse(mobile=80)))
    perf = result.category(ScoreCategory.PERFORMANCE)
    assert perf.score == 85
    assert perf.components == (("Lighthouse Mobile", 80.0),)


def test_mobile_and_desktop_lighthouse_use_60_40_weight() -> None:
    result = score_page(page(performance=lighthouse(mobile=50, desktop=100)))
    perf = result.category(ScoreCategory.PERFORMANCE)
    assert perf.score == 78
    assert {name for name, _value in perf.components} == {"Lighthouse Mobile", "Lighthouse Desktop"}


def test_very_good_and_very_weak_performance_are_ordered() -> None:
    good = score_page(page(performance=lighthouse(95, 98))).category(ScoreCategory.PERFORMANCE)
    weak = score_page(page(performance=lighthouse(15, 35))).category(ScoreCategory.PERFORMANCE)
    assert good.score is not None and weak.score is not None and good.score > weak.score + 40


def test_ux_confidence_limits_heuristic_penalty() -> None:
    def ux(confidence: str) -> int:
        result = rule(
            "ux.cta.missing",
            RuleCategory.UX,
            RuleStatus.ERROR,
            Severity.HIGH,
            confidence=confidence,
        )
        return score_page(page(result)).category(ScoreCategory.UX).score or 0

    assert ux("high") < ux("medium") < ux("low")


def test_accessibility_critical_from_axe_has_strong_but_bounded_effect() -> None:
    result = rule(
        "a11y.axe.color-contrast",
        RuleCategory.ACCESSIBILITY,
        RuleStatus.ERROR,
        Severity.CRITICAL,
        count=40,
        source=IssueSource.AXE,
    )
    score = score_page(page(result)).category(ScoreCategory.ACCESSIBILITY)
    assert score.score is not None and 70 <= score.score < 90
    assert "nie jest certyfikatem WCAG" in score.note


def test_repeated_site_problem_is_saturated_not_multiplied_per_url() -> None:
    urls = tuple(f"https://example.com/{i}" for i in range(500))
    result = score_site(
        site_with((issue("site.global", Severity.HIGH, urls, occurrences=500),), pages=500)
    )
    seo = result.category(ScoreCategory.SEO)
    assert seo.penalties <= 24 and seo.score is not None and seo.score >= 76


def test_global_problem_has_more_effect_than_one_page_but_remains_capped() -> None:
    urls = tuple(f"https://example.com/{i}" for i in range(10))
    one = score_site(site_with((issue("same", Severity.HIGH, urls[:1]),)))
    global_result = score_site(
        site_with((issue("same", Severity.HIGH, urls, scope=IssueScope.SITE_WIDE),))
    )
    assert (global_result.category(ScoreCategory.SEO).score or 0) < (
        one.category(ScoreCategory.SEO).score or 0
    )
    assert global_result.category(ScoreCategory.SEO).penalties <= 24


def test_site_performance_uses_mode_averages() -> None:
    audit = site_with(())
    perf = SitePerformance(
        tuple(FormFactor),
        summaries={
            FormFactor.MOBILE: ModeSummary(FormFactor.MOBILE, pages=3, average_score=60),
            FormFactor.DESKTOP: ModeSummary(FormFactor.DESKTOP, pages=3, average_score=90),
        },
    )
    score = score_site(replace(audit, performance=perf)).category(ScoreCategory.PERFORMANCE)
    assert score.score == 79


def test_scoring_is_deterministic_and_auditable() -> None:
    audit = page(
        rule("seo.title.missing", RuleCategory.SEO, RuleStatus.ERROR, Severity.HIGH),
        performance=lighthouse(63, 82),
    )
    first = score_page(audit)
    second = score_page(audit)
    assert replace(first, duration_ms=0) == replace(second, duration_ms=0)
    seo = first.category(ScoreCategory.SEO)
    assert seo.starting_score == 100 and seo.penalties > 0 and seo.contributions[0].rule_weight > 0


@pytest.mark.parametrize(
    ("severity", "expected"),
    [
        (Severity.CRITICAL, PriorityLevel.P1),
        (Severity.HIGH, PriorityLevel.P2),
        (Severity.MEDIUM, PriorityLevel.P3),
        (Severity.LOW, PriorityLevel.P4),
    ],
)
def test_priority_levels_are_not_severity_aliases(
    severity: Severity, expected: PriorityLevel
) -> None:
    assert prioritize(finding(severity), 1).priority is expected


def test_priority_impact_effort_and_quick_win() -> None:
    item = prioritize(
        finding(Severity.HIGH, rule_id="seo.title.missing", category=ScoreCategory.SEO), 1
    )
    assert item.impacts == (ImpactArea.SEO,)
    assert item.effort is Effort.QUICK_WIN and item.quick_win


def test_high_impact_high_effort_is_not_quick_win() -> None:
    item = prioritize(
        finding(Severity.HIGH, rule_id="perf.main_thread", category=ScoreCategory.PERFORMANCE), 1
    )
    assert set(item.impacts) == {ImpactArea.PERFORMANCE, ImpactArea.UX}
    assert item.effort is Effort.HIGH and not item.quick_win


def test_manual_review_has_no_automatic_priority_penalty() -> None:
    item = prioritize(finding(Severity.CRITICAL, manual=True), 1)
    assert item.priority is PriorityLevel.P4
    assert item.priority_score == 0 and item.effort is Effort.MANUAL_REVIEW


def test_global_and_widespread_lists_are_deduplicated() -> None:
    urls = tuple(f"https://example.com/{i}" for i in range(10))
    audit = site_with((issue("global", Severity.HIGH, urls, scope=IssueScope.SITE_WIDE),))
    summary = prioritize_site(audit)
    assert [item.rule_id for item in summary.global_issues] == ["global"]
    assert [item.rule_id for item in summary.widespread_issues] == ["global"]
    assert len({item.rule_id for item in summary.items}) == len(summary.items)


def test_top_five_sort_by_priority_then_value() -> None:
    extras = tuple(
        rule(f"problem.{i}", RuleCategory.TECHNICAL, RuleStatus.ERROR, severity)
        for i, severity in enumerate(
            (
                Severity.LOW,
                Severity.HIGH,
                Severity.CRITICAL,
                Severity.MEDIUM,
                Severity.HIGH,
                Severity.LOW,
            )
        )
    )
    summary = prioritize_page(page(*extras))
    assert len(summary.top_issues) == 5
    assert summary.top_issues[0].priority is PriorityLevel.P1
    assert [item.priority.rank for item in summary.top_issues] == sorted(
        item.priority.rank for item in summary.top_issues
    )


def test_repair_plan_has_four_distinct_groups() -> None:
    audit = page(
        rule("critical", RuleCategory.TECHNICAL, RuleStatus.ERROR, Severity.CRITICAL),
        rule("medium", RuleCategory.TECHNICAL, RuleStatus.ERROR, Severity.MEDIUM),
        rule("low", RuleCategory.TECHNICAL, RuleStatus.ERROR, Severity.LOW),
        rule("manual", RuleCategory.TECHNICAL, RuleStatus.UNVERIFIABLE, Severity.HIGH),
    )
    plan = prioritize_page(audit).plan
    assert plan.first and plan.next and plan.later and plan.manual_review


def test_summary_contains_score_counts_quick_wins_strengths_and_coverage() -> None:
    audit = page(rule("seo.title.missing", RuleCategory.SEO, RuleStatus.ERROR, Severity.HIGH))
    score = score_page(audit)
    priorities = prioritize_page(audit)
    summary = summarize_page(audit, score, priorities)
    assert f"{score.overall}/100" in summary.text
    assert summary.priority_counts and summary.quick_win_count == 1
    assert summary.strengths and summary.coverage.analysed_pages == 1
    assert {item.key for item in summary.coverage.items} >= {"seo", "performance", "ux"}


def test_summary_text_uses_polish_plural_forms() -> None:
    """Etap 27: gotowy program pisał „Audyt objął 1 stron … Wykryto 1 problemów P1”."""
    audit = page(rule("seo.title.missing", RuleCategory.SEO, RuleStatus.ERROR, Severity.HIGH))
    priorities = prioritize_page(audit)
    text = summarize_page(audit, score_page(audit), priorities).text
    p1, p2 = priorities.count(PriorityLevel.P1), priorities.count(PriorityLevel.P2)
    assert text.startswith("Audyt objął 1 stronę. ")
    forms = {0: "problemów", 1: "problem", 2: "problemy"}
    assert f"Wykryto {p1} {forms[p1]} P1 i {p2} {forms[p2]} P2." in text
    for pages, form in ((2, "2 strony"), (5, "5 stron"), (12, "12 stron"), (22, "22 strony")):
        site = replace(site_with((), pages=pages), skipped=())
        summary = summarize_site(site, score_site(site), prioritize_site(site))
        assert summary.text.startswith(f"Audyt objął {form}. ")


@pytest.mark.parametrize(
    ("count", "text"),
    [(0, "0 problemów P1"), (1, "1 problem P1"), (3, "3 problemy P1"), (5, "5 problemów P1")],
)
def test_summary_problem_counts_use_polish_plural_forms(count: int, text: str) -> None:
    from audyt_stron.core.assessment.summary import _problems

    assert _problems(count, "P1") == text


def test_site_summary_reports_pages_skipped_and_top_areas() -> None:
    audit = replace(
        site_with((issue("seo.title.missing", Severity.HIGH, ("https://example.com/0",)),)),
        skipped=(),
    )
    score = score_site(audit)
    priorities = prioritize_site(audit)
    summary = summarize_site(audit, score, priorities)
    assert summary.analysed_pages == 10 and summary.skipped_pages == 0
    assert summary.improvement_areas[0] == "seo.title.missing"
    assert any(item.key == "crawler" for item in summary.coverage.items)


def test_assessment_bundle_measures_three_stages_separately() -> None:
    bundle = assess_page(page(performance=lighthouse(90, 90)))
    assert bundle.score.duration_ms >= 0
    assert bundle.priorities.duration_ms >= 0
    assert bundle.summary.duration_ms >= 0
    assert bundle.duration_ms >= bundle.score.duration_ms


def test_controlled_html_examples_have_logical_order() -> None:
    scores: list[int] = []
    for name in ("very_good.html", "average.html", "very_poor.html"):
        audit = AuditEngine().analyze_html(
            (FIXTURES / name).read_text(encoding="utf-8"), source=name
        )
        assessed = with_page_assessment(audit)
        assert assessed.assessment is not None
        overall = assessed.assessment.score.overall
        assert overall is not None
        scores.append(overall)
    assert scores[0] > scores[1] > scores[2]


def test_page_and_site_assessment_work_without_restarting_measurements() -> None:
    page_bundle = assess_page(page())
    audit = site_with(
        (
            issue(
                "technical.status_500",
                Severity.CRITICAL,
                ("https://example.com/0",),
                category=RuleCategory.TECHNICAL,
                source=IssueSource.HTTP,
            ),
        )
    )
    site_bundle = assess_site(audit)
    assert page_bundle.score.overall == 100
    assert site_bundle.score.overall is not None
    assert site_bundle.priorities.top_issues[0].priority is PriorityLevel.P1


def test_runner_attaches_assessment_to_completed_html_audit() -> None:
    result = run_audit(
        AuditRequest(
            kind=AuditKind.HTML,
            target=(FIXTURES / "average.html").read_text(encoding="utf-8"),
            categories=tuple(AuditCategory),
            source_name="fixture",
        )
    )
    assert isinstance(result, PageAudit)
    assert result.assessment is not None and result.assessment.score.overall is not None
