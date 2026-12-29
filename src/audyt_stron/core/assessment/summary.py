"""Etap 13: deterministyczne executive summary, mocne strony i zakres audytu."""

from __future__ import annotations

import time
from urllib.parse import urlsplit

from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.assessment.models import (
    AuditScore,
    Coverage,
    CoverageItem,
    DataAvailability,
    ExecutiveSummary,
    PriorityLevel,
    PrioritySummary,
)
from audyt_stron.core.audit.models import PageAudit, RuleStatus
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.perf.models import FormFactor
from audyt_stron.core.text import plural_pl

#: Tekst zastępczy listy mocnych stron, gdy żaden obszar nie ma ≥ 90/100. Nie jest mocną stroną –
#: raport sprzedażowy go pomija (stała zamiast porównywania z kopią tekstu).
NO_STRENGTHS_TEXT = (
    "Nie wykryto jeszcze obszaru z wynikiem co najmniej 90/100; "
    "szczegóły pozostają dostępne w kategoriach."
)


def _priority_counts(priorities: PrioritySummary) -> tuple[tuple[PriorityLevel, int], ...]:
    return tuple((level, priorities.count(level)) for level in PriorityLevel)


def _strengths(score: AuditScore) -> list[str]:
    strengths = []
    for item in score.categories:
        if item.score is not None and item.score >= 90:
            strengths.append(
                f"{item.category.label}: bardzo dobry wynik automatyczny ({item.score}/100)."
            )
    return strengths


def _problems(count: int, level: str) -> str:
    return f"{count} {plural_pl(count, 'problem', 'problemy', 'problemów')} {level}"


def _summary_text(
    pages: int, score: AuditScore, priorities: PrioritySummary, improvement: tuple[str, ...]
) -> str:
    covered = f"Audyt objął {pages} {plural_pl(pages, 'stronę', 'strony', 'stron')}."
    if score.overall is None:
        opening = f"{covered} Brakuje danych wystarczających do wyliczenia wyniku ogólnego."
    else:
        band = score.band.label.lower() if score.band else "brak klasy"
        opening = f"{covered} Ogólny wynik wynosi {score.overall}/100 ({band})."
    p1 = priorities.count(PriorityLevel.P1)
    p2 = priorities.count(PriorityLevel.P2)
    parts = [opening, f"Wykryto {_problems(p1, 'P1')} i {_problems(p2, 'P2')}."]
    if improvement:
        parts.append("Najważniejsze obszary do poprawy: " + ", ".join(improvement) + ".")
    if priorities.quick_wins:
        parts.append(
            "Najszybsze efekty: "
            + ", ".join(item.title for item in priorities.quick_wins[:3])
            + "."
        )
    return " ".join(parts)


def _common_summary(
    *,
    score: AuditScore,
    priorities: PrioritySummary,
    coverage: Coverage,
    duration_s: float,
    strengths: list[str],
    started: float,
) -> ExecutiveSummary:
    improvement = tuple(item.title for item in priorities.top_issues[:5])
    if not strengths:
        strengths.append(NO_STRENGTHS_TEXT)
    return ExecutiveSummary(
        headline=(
            f"Wynik {score.overall}/100 — {score.band.label}"
            if score.overall is not None and score.band
            else "Brak wyniku ogólnego"
        ),
        text=_summary_text(coverage.analysed_pages, score, priorities, improvement),
        strengths=tuple(strengths[:6]),
        improvement_areas=improvement,
        coverage=coverage,
        priority_counts=_priority_counts(priorities),
        quick_win_count=len(priorities.quick_wins),
        manual_review_count=sum(item.manual_review for item in priorities.items),
        analysed_pages=coverage.analysed_pages,
        skipped_pages=coverage.skipped_pages,
        audit_duration_s=duration_s,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )


def summarize_page(
    audit: PageAudit, score: AuditScore, priorities: PrioritySummary
) -> ExecutiveSummary:
    started = time.perf_counter()
    items = []
    for category in ScoreCategory:
        result = score.category(category)
        detail = result.note or (
            f"wynik {result.score}/100" if result.score is not None else "nie uruchomiono"
        )
        items.append(
            CoverageItem(
                category.value,
                category.label,
                result.availability,
                1 if result.score is not None else None,
                detail,
            )
        )
    if audit.performance is not None:
        modes = [mode.label for mode in FormFactor if audit.performance.score(mode) is not None]
        items.append(
            CoverageItem(
                "lighthouse",
                "Lighthouse",
                DataAvailability.AVAILABLE if modes else DataAvailability.NO_DATA,
                1 if modes else None,
                ", ".join(modes) or "brak poprawnego pomiaru",
            )
        )
    if audit.accessibility is not None:
        status = DataAvailability.AVAILABLE if audit.accessibility.ok else DataAvailability.PARTIAL
        items.append(
            CoverageItem(
                "axe",
                "axe-core",
                status,
                1,
                audit.accessibility.engine_version or audit.accessibility.error,
            )
        )
    strengths = _strengths(score)
    if (
        audit.accessibility is not None
        and audit.accessibility.ok
        and not audit.accessibility.has_critical
    ):
        strengths.append("Automatyczny audyt axe-core nie wykrył krytycznych naruszeń dostępności.")
    if audit.ux is not None and audit.ux.conversion_facts.ctas:
        strengths.append("Strona ma wykrywalne wezwanie do działania (CTA).")
    if (
        audit.fetch is not None
        and urlsplit(audit.fetch.final_url).scheme == "https"
        and any(
            result.rule_id == "security.https" and result.status is RuleStatus.PASS
            for result in audit.results
        )
    ):
        strengths.append("Połączenie HTTPS przeszło automatyczne sprawdzenie.")
    coverage = Coverage(1, 0, tuple(items))
    return _common_summary(
        score=score,
        priorities=priorities,
        coverage=coverage,
        duration_s=audit.duration_s,
        strengths=strengths,
        started=started,
    )


def summarize_site(
    site: SiteAudit, score: AuditScore, priorities: PrioritySummary
) -> ExecutiveSummary:
    started = time.perf_counter()
    analysed = len(site.analysed)
    items = []
    for category in ScoreCategory:
        result = score.category(category)
        pages = analysed if result.score is not None else None
        if category is ScoreCategory.PERFORMANCE and site.performance is not None:
            pages = max(
                (summary.pages for summary in site.performance.summaries.values()), default=0
            )
        elif category is ScoreCategory.ACCESSIBILITY and site.accessibility is not None:
            pages = site.accessibility.analysed
        elif category is ScoreCategory.UX and site.ux is not None:
            pages = site.ux.analysed
        items.append(
            CoverageItem(category.value, category.label, result.availability, pages, result.note)
        )
    items.extend(
        (
            CoverageItem(
                "crawler",
                "Crawler",
                DataAvailability.AVAILABLE,
                analysed,
                f"odkryto {site.discovered} URL",
            ),
            CoverageItem(
                "robots",
                "robots.txt",
                DataAvailability.AVAILABLE if site.robots is not None else DataAvailability.NO_DATA,
                detail=site.robots_summary,
            ),
            CoverageItem(
                "sitemap",
                "Sitemap",
                DataAvailability.AVAILABLE
                if site.sitemap is not None
                else DataAvailability.NO_DATA,
                detail=site.sitemap_summary,
            ),
        )
    )
    if site.performance is not None:
        modes = [
            mode.label
            for mode, mode_summary in site.performance.summaries.items()
            if mode_summary.pages > 0 and mode_summary.average_score is not None
        ]
        measured = max(
            (mode_summary.pages for mode_summary in site.performance.summaries.values()),
            default=0,
        )
        items.append(
            CoverageItem(
                "lighthouse",
                "Lighthouse",
                DataAvailability.AVAILABLE if modes else DataAvailability.NO_DATA,
                measured or None,
                ", ".join(modes) or site.performance.tool_error,
            )
        )
    if site.accessibility is not None:
        items.append(
            CoverageItem(
                "axe",
                "axe-core / renderowany DOM",
                DataAvailability.AVAILABLE
                if site.accessibility.analysed
                else DataAvailability.NO_DATA,
                site.accessibility.analysed or None,
                site.accessibility.engine or site.accessibility.tool_error,
            )
        )
    strengths = _strengths(score)
    if site.technical is not None and site.technical.https_confirmed:
        strengths.append("Witryna korzysta z HTTPS.")
    if (
        site.accessibility is not None
        and site.accessibility.analysed > 0
        and site.accessibility.pages_with_critical == 0
    ):
        strengths.append("Na stronach zbadanych przez axe-core nie wykryto krytycznych naruszeń.")
    if site.ux is not None and site.ux.analysed and site.ux.pages_without_cta == 0:
        strengths.append("Każda strona objęta analizą UX ma wykrywalne CTA.")
    coverage = Coverage(analysed, len(site.skipped), tuple(items))
    return _common_summary(
        score=score,
        priorities=priorities,
        coverage=coverage,
        duration_s=site.duration_s,
        strengths=strengths,
        started=started,
    )
