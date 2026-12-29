"""Wyniki wydajności całej witryny – osobno dla Mobile i Desktop (bez końcowej oceny witryny).

Liczba stron z dobrym LCP używa progów Core Web Vitals (≤ 2,5 s dobry, > 4 s słaby) dla
laboratoryjnego LCP; INP pochodzi wyłącznie z danych rzeczywistych użytkowników (PageSpeed),
bo pomiar laboratoryjny go nie dostarcza.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import replace

from audyt_stron.core.audit.models import Issue, PageAudit, Section
from audyt_stron.core.perf.findings import SUPERSEDED_HTML_RULES, performance_results
from audyt_stron.core.perf.models import (
    METRICS,
    FormFactor,
    ModeSummary,
    PagePerformance,
    PageSelection,
    Rating,
    SitePerformance,
    rate_score,
)

TOP_ISSUES = 6


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def mode_summary(pages: Sequence[PagePerformance], mode: FormFactor) -> ModeSummary:
    scored: list[tuple[str, int]] = []
    lcp: list[float] = []
    cls: list[float] = []
    tbt: list[float] = []
    inp: list[float] = []
    failed = 0
    for page in pages:
        run = page.lab_run(mode)
        if run is None:
            continue
        if not run.ok:
            failed += 1
            continue
        if run.score is not None:
            scored.append((page.url, run.score))
        for key, bucket in (("lcp", lcp), ("cls", cls), ("tbt", tbt)):
            value = run.value(key)
            if value is not None:
                bucket.append(value)
        field = page.field(mode)
        if field is not None and field.value("inp") is not None:
            value = field.value("inp")
            assert value is not None
            inp.append(value)
    ratings = [rate_score(score) for _url, score in scored]
    lcp_ratings = [METRICS["lcp"].rate(value) for value in lcp]
    return ModeSummary(
        form_factor=mode,
        pages=len(scored),
        failed=failed,
        average_score=_mean([score for _url, score in scored]),
        median_score=statistics.median([s for _u, s in scored]) if scored else None,
        best=max(scored, key=lambda item: (item[1], item[0])) if scored else None,
        worst=min(scored, key=lambda item: (item[1], item[0])) if scored else None,
        average_lcp_ms=_mean(lcp),
        average_cls=_mean(cls),
        average_tbt_ms=_mean(tbt),
        average_inp_ms=_mean(inp),
        inp_pages=len(inp),
        lcp_good=lcp_ratings.count(Rating.GOOD),
        lcp_needs_improvement=lcp_ratings.count(Rating.NEEDS_IMPROVEMENT),
        lcp_poor=lcp_ratings.count(Rating.POOR),
        score_good=ratings.count(Rating.GOOD),
        score_needs_improvement=ratings.count(Rating.NEEDS_IMPROVEMENT),
        score_poor=ratings.count(Rating.POOR),
    )


def summarize(
    pages: Sequence[PagePerformance],
    modes: Sequence[FormFactor],
    *,
    selection: PageSelection | None = None,
    issues: Sequence[Issue] = (),
    tools: str = "",
    tool_error: str = "",
    pagespeed_note: str = "",
    duration_s: float = 0.0,
) -> SitePerformance:
    problems = [i for i in issues if i.section is Section.PERFORMANCE and i.is_problem]
    problems.sort(key=lambda i: (-i.affected_url_count, -i.severity.value, i.title))
    return SitePerformance(
        modes=tuple(modes),
        summaries={mode: mode_summary(pages, mode) for mode in modes},
        pages=tuple(pages),
        selection=selection,
        top_issues=tuple(issue.rule_id for issue in problems[:TOP_ISSUES]),
        tools=tools,
        tool_error=tool_error,
        pagespeed_note=pagespeed_note,
        duration_s=duration_s,
    )


def merge_into_audit(audit: PageAudit, performance: PagePerformance) -> PageAudit:
    """Dołącza wyniki wydajności do audytu strony (bez dublowania reguł HTML)."""
    new = performance_results(performance)
    new_ids = {result.rule_id for result in new}
    superseded = {html for html, lab in SUPERSEDED_HTML_RULES.items() if lab in new_ids}
    kept = [
        result
        for result in audit.results
        if result.rule_id not in new_ids and result.rule_id not in superseded
    ]
    return replace(audit, results=tuple(kept + new), performance=performance)
