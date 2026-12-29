"""Etap 15: deterministyczne porównanie before/after."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from audyt_stron.core.assessment.service import with_page_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.comparison.engine import compare_snapshots
from audyt_stron.core.comparison.models import ChangeState
from audyt_stron.core.history.models import (
    HISTORY_SCHEMA_VERSION,
    SNAPSHOT_FORMAT_VERSION,
    AuditSnapshot,
    PageSnapshot,
    SnapshotCategory,
    SnapshotFinding,
    SnapshotMetric,
    SnapshotStatus,
)
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest


def finding(
    rule_id: str,
    *,
    severity: str = "high",
    priority: str = "p2",
    occurrences: int = 1,
    urls: tuple[str, ...] = ("https://example.com/",),
    manual: bool = False,
    confidence: str = "high",
    scope: str = "site_wide",
) -> SnapshotFinding:
    return SnapshotFinding(
        rule_id,
        "technical",
        rule_id,
        "Opis",
        "Napraw",
        severity,
        "unverifiable" if manual else "error",
        priority,
        50.0,
        ("technical",),
        "low",
        False,
        confidence,
        urls,
        occurrences,
        scope,
        "crawler",
        manual,
    )


def snapshot(
    audit_id: str,
    *,
    score: int | None = 70,
    category_score: int | None = 70,
    findings: tuple[SnapshotFinding, ...] = (),
    pages: tuple[PageSnapshot, ...] = (),
    performance: tuple[SnapshotMetric, ...] = (),
    accessibility: tuple[tuple[str, int], ...] = (),
    ux: tuple[tuple[str, int], ...] = (),
    structure: tuple[tuple[str, int], ...] = (),
    domain: str = "example.com",
) -> AuditSnapshot:
    return AuditSnapshot(
        audit_id,
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        "https://example.com/",
        "",
        "site",
        domain,
        domain,
        "1.3.0",
        HISTORY_SCHEMA_VERSION,
        SNAPSHOT_FORMAT_VERSION,
        "1.0",
        SnapshotStatus.COMPLETED,
        len(pages),
        0,
        10.0,
        score,
        "Dobry",
        (SnapshotCategory("technical", "Technical", category_score, availability="available"),),
        (("p1", sum(item.priority == "p1" for item in findings)),),
        (),
        tuple(item.rule_id for item in findings[:5]),
        (),
        (),
        "",
        "",
        findings,
        pages,
        performance,
        accessibility,
        ux,
        structure,
    )


def page(url: str, score: int = 80, status: int = 200) -> PageSnapshot:
    return PageSnapshot(url, url.removeprefix("https://"), status, 0, "other", score)


def test_same_snapshot_is_unchanged_and_deterministic() -> None:
    before = snapshot("a", findings=(finding("same"),))
    first = compare_snapshots(before, before)
    second = compare_snapshots(before, before)
    assert first.overall.delta == 0
    assert first.findings[0].state is ChangeState.UNCHANGED
    assert replace(first, duration_ms=0) == replace(second, duration_ms=0)


def test_score_increase_decrease_and_missing_data() -> None:
    up = compare_snapshots(snapshot("a", score=60), snapshot("b", score=80))
    down = compare_snapshots(snapshot("a", score=80), snapshot("b", score=60))
    missing = compare_snapshots(snapshot("a", score=None), snapshot("b", score=60))
    assert up.overall.delta == 20 and down.overall.delta == -20
    assert not missing.overall.comparable and missing.overall.delta is None


def test_new_resolved_and_unchanged_findings() -> None:
    old = snapshot("a", findings=(finding("resolved"), finding("same")))
    new = snapshot("b", findings=(finding("new"), finding("same")))
    states = {item.finding.rule_id: item.state for item in compare_snapshots(old, new).findings}
    assert states == {
        "new": ChangeState.NEW,
        "resolved": ChangeState.RESOLVED,
        "same": ChangeState.UNCHANGED,
    }


def test_improved_worsened_severity_priority_occurrences_and_urls() -> None:
    old = snapshot(
        "a",
        findings=(
            finding("severity", severity="critical"),
            finding("priority", priority="p3"),
            finding("occurrences", occurrences=8),
            finding("urls", urls=("a", "b", "c")),
        ),
    )
    new = snapshot(
        "b",
        findings=(
            finding("severity", severity="medium"),
            finding("priority", priority="p1"),
            finding("occurrences", occurrences=2),
            finding("urls", urls=("a", "b", "c", "d")),
        ),
    )
    changes = {item.finding.rule_id: item for item in compare_snapshots(old, new).findings}
    assert changes["severity"].state is ChangeState.IMPROVED
    assert changes["priority"].state is ChangeState.WORSENED
    assert changes["occurrences"].occurrences_delta == -6
    assert changes["urls"].affected_urls_delta == 1


def test_manual_review_and_low_confidence_are_preserved() -> None:
    old = snapshot("a", findings=(finding("ux.manual", manual=True, confidence="low"),))
    result = compare_snapshots(old, snapshot("b"))
    assert result.findings[0].state is ChangeState.MANUAL_REVIEW
    assert result.findings[0].finding.confidence == "low"


def test_page_new_removed_improved_worsened_and_unchanged() -> None:
    before = snapshot(
        "a",
        pages=(
            page("https://example.com/removed"),
            page("https://example.com/up", 50),
            page("https://example.com/down", 90),
            page("https://example.com/same", 80),
        ),
    )
    after = snapshot(
        "b",
        pages=(
            page("https://example.com/new"),
            page("https://example.com/up", 75),
            page("https://example.com/down", 60),
            page("https://example.com/same", 81),
        ),
    )
    states = {item.normalized_url: item.state for item in compare_snapshots(before, after).pages}
    assert states["example.com/new"] is ChangeState.NEW
    assert states["example.com/removed"] is ChangeState.RESOLVED
    assert states["example.com/up"] is ChangeState.IMPROVED
    assert states["example.com/down"] is ChangeState.WORSENED
    assert states["example.com/same"] is ChangeState.UNCHANGED


def test_fixed_404_and_new_500_are_page_changes() -> None:
    before = snapshot(
        "a", pages=(page("https://example.com/a", status=404), page("https://example.com/b"))
    )
    after = snapshot(
        "b", pages=(page("https://example.com/a"), page("https://example.com/b", status=500))
    )
    states = {item.normalized_url: item.state for item in compare_snapshots(before, after).pages}
    assert states["example.com/a"] is ChangeState.IMPROVED
    assert states["example.com/b"] is ChangeState.WORSENED


def metric(key: str, value: float, mode: str = "mobile") -> SnapshotMetric:
    return SnapshotMetric(key, key.upper(), value, "ms", "lighthouse", mode)


def test_performance_improvement_regression_and_noise_tolerance() -> None:
    before = snapshot(
        "a", performance=(metric("score", 70), metric("lcp", 3000), metric("cls", 0.10))
    )
    after = snapshot(
        "b", performance=(metric("score", 80), metric("lcp", 3500), metric("cls", 0.11))
    )
    changes = {item.key: item for item in compare_snapshots(before, after).performance}
    assert changes["score"].state is ChangeState.IMPROVED
    assert changes["lcp"].state is ChangeState.WORSENED
    assert changes["cls"].state is ChangeState.UNCHANGED and not changes["cls"].significant
    assert changes["cls"].before == 0.1 and changes["cls"].after == 0.11


def test_accessibility_ux_structure_and_coverage_deltas() -> None:
    before = snapshot(
        "a",
        accessibility=(("critical", 2),),
        ux=(("pages_without_cta", 5),),
        structure=(("errors_5xx", 2),),
    )
    after = snapshot(
        "b",
        accessibility=(("critical", 0),),
        ux=(("pages_without_cta", 2),),
        structure=(("errors_5xx", 0),),
    )
    result = compare_snapshots(before, after)
    assert result.accessibility[0].delta == -2
    assert result.ux[0].delta == -3
    assert result.structure[0].delta == -2
    assert result.coverage[0].key == "analysed_pages"


def test_different_domains_emit_warning_without_blocking() -> None:
    result = compare_snapshots(snapshot("a"), snapshot("b", domain="other.example"))
    assert "różnych domen" in result.domain_warning


def test_top_improvements_regressions_and_summary_are_data_driven() -> None:
    before = snapshot("a", score=60, findings=(finding("fixed", priority="p1"),))
    after = snapshot(
        "b", score=80, findings=(finding("introduced", severity="critical", priority="p1"),)
    )
    result = compare_snapshots(before, after)
    assert result.top_improvements and result.top_regressions
    assert "60 do 80" in result.summary
    assert "Rozwiązano 1 problem," in result.summary
    assert "pojawił się 1 nowy" in result.summary


@pytest.mark.parametrize(
    ("count", "resolved", "appeared", "remaining"),
    [
        (1, "Rozwiązano 1 problem,", "pojawił się 1 nowy", "Nadal występuje 1 problem"),
        (2, "Rozwiązano 2 problemy,", "pojawiły się 2 nowe", "Nadal występują 2 problemy"),
        (5, "Rozwiązano 5 problemów,", "pojawiło się 5 nowych", "Nadal występuje 5 problemów"),
    ],
)
def test_summary_uses_polish_plural_forms(
    count: int, resolved: str, appeared: str, remaining: str
) -> None:
    """Etap 27: raport porównania gotowego programu pisał „Rozwiązano 1 problemów, pojawiło się
    4 nowych … Nadal występuje 2 problemów priorytetu P1”."""
    before = snapshot(
        "a", findings=tuple(finding(f"fixed{index}", priority="p2") for index in range(count))
    )
    after = snapshot(
        "b",
        findings=tuple(finding(f"new{index}", priority="p1") for index in range(count)),
    )
    after = replace(after, priority_counts=(("p1", count),))
    summary = compare_snapshots(before, after).summary
    assert resolved in summary and appeared in summary
    assert f"{remaining} priorytetu P1." in summary


def test_findings_are_not_matched_by_title_or_list_order() -> None:
    a = replace(finding("stable.id"), title="Dawny tytuł")
    b = replace(finding("stable.id"), title="Nowy tytuł")
    result = compare_snapshots(snapshot("a", findings=(a,)), snapshot("b", findings=(b,)))
    assert len(result.findings) == 1 and result.findings[0].state is ChangeState.UNCHANGED


def test_page_problem_urls_use_crawler_normalization() -> None:
    before = finding(
        "page.rule",
        scope="page",
        urls=("https://www.example.com/oferta/?utm_source=old",),
    )
    after = replace(
        before,
        affected_urls=("http://example.com/oferta?utm_campaign=new",),
        title="Zmieniony opis",
    )
    result = compare_snapshots(snapshot("a", findings=(before,)), snapshot("b", findings=(after,)))
    assert len(result.findings) == 1
    assert result.findings[0].state is ChangeState.UNCHANGED


def test_category_without_data_is_not_given_a_false_delta() -> None:
    before = snapshot("a", category_score=None)
    after = snapshot("b", category_score=75)
    result = compare_snapshots(before, after)
    assert not result.categories[0].comparable and result.categories[0].delta is None


def test_controlled_audit_a_save_modify_audit_b_and_compare(tmp_path: Path) -> None:
    html_a = """<html><body><h3>Tekst</h3><img src="x"><a href="/old">Czytaj</a>
    </body></html>"""
    html_b = """<!doctype html><html lang="pl"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Profesjonalna oferta usług dla klientów</title><meta name="description"
    content="Poznaj profesjonalną ofertę naszych usług i skontaktuj się po wycenę.">
        </head><body><nav><a href="/">Start</a><a href="/kontakt">Kontakt</a></nav><main>
        <h1>Oferta usług</h1><p>Pomagamy klientom realizować projekty. Opisujemy zakres pracy,
        proces i korzyści współpracy. Zapewniamy konsultację, analizę potrzeb, plan działań,
        wdrożenie, opiekę zespołu oraz jasne zasady kontaktu na każdym etapie projektu dla firm.
        </p><a href="/kontakt">Poproś o wycenę</a><img src="x">
    </main><footer><a href="tel:+48123456789">Zadzwoń</a></footer></body></html>"""
    snapshots = []
    for audit_id, html in (("a", html_a), ("b", html_b)):
        request = AuditRequest(
            AuditKind.HTML, html, tuple(AuditCategory), source_name="kontrolowana.html"
        )
        audit = with_page_assessment(AuditEngine().analyze_html(html, source="kontrolowana.html"))
        snapshots.append(create_snapshot(request, audit, audit_id=audit_id))
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshots[0])
    repository.save(snapshots[1])
    before = repository.get("a")
    after = repository.get("b")
    assert before is not None and after is not None
    result = compare_snapshots(before, after)
    states = {item.state for item in result.findings}
    assert result.overall.delta is not None and result.overall.delta > 0
    assert {
        ChangeState.RESOLVED,
        ChangeState.NEW,
        ChangeState.UNCHANGED,
        ChangeState.IMPROVED,
    } <= states
