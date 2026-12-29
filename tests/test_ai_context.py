"""Etap 21: builder kontekstu AI (``AuditAIContext``) – zawartość, budżet, determinizm,
prywatność i porównanie BEFORE / AFTER. Kontekst powstaje wyłącznie z zapisanego snapshotu."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot

from audyt_stron.core.ai.audit_context import (
    CONTEXT_FORMAT_VERSION,
    AIContextLimits,
    build_audit_context,
)
from audyt_stron.core.history.models import AuditSnapshot, SnapshotEvidence, SnapshotFinding
from audyt_stron.core.history.serialization import snapshot_checksum, snapshot_json

PRIVATE = (
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123",
    "Cookie: sesja=tajne-ciasteczko-123; inne=wartosc",
    "C:\\Users\\Jan Kowalski\\Dokumenty\\projekt\\strona.html",
    "https://example.com/panel?token=supersekretnytoken123&x=1",
)
SNIPPET = '<div class="hero-banner-unikalny-fragment" data-id="77">Treść</div>'
SELECTOR = "body > main > div.hero-banner-unikalny-selektor:nth-child(3)"


def context_data(snapshot: AuditSnapshot, **values: Any) -> dict[str, Any]:
    return json.loads(build_audit_context(snapshot, **values).to_json())


def with_private_data(snapshot: AuditSnapshot) -> AuditSnapshot:
    """Snapshot, którego teksty zawierają sekrety, ścieżki, kod i selektory (jak z wrogiej
    strony albo nieostrożnej konfiguracji)."""
    findings = list(snapshot.findings)
    first = findings[0]
    findings[0] = replace(
        first,
        title=f"{first.title} {GEMINI_KEY}",
        description=f"{first.description} {' '.join(PRIVATE)}",
        recommendation=f"{first.recommendation} Klucz: {DEEPSEEK_KEY}",
        affected_urls=(f"https://example.com/?api_key={GEMINI_KEY}", *first.affected_urls),
        evidence=(SnapshotEvidence("https://example.com/", "szczegół", SNIPPET, SELECTOR, 12),),
    )
    return replace(
        snapshot,
        findings=tuple(findings),
        top_problems=(first.rule_id, *snapshot.top_problems),
        summary_text=f"{snapshot.summary_text} {PRIVATE[0]}",
    )


# --- zawartość ----------------------------------------------------------------------------------


def test_page_context_contains_all_required_sections() -> None:
    snapshot = page_snapshot()
    data = context_data(snapshot)
    assert data["format_version"] == CONTEXT_FORMAT_VERSION
    for key in (
        "audit",
        "score",
        "coverage",
        "priorities",
        "top_problems",
        "quick_wins",
        "strengths",
        "repair_plan",
        "categories",
        "performance",
        "accessibility",
        "ux",
        "context_limits",
    ):
        assert key in data, key
    audit = data["audit"]
    assert audit["target"] == snapshot.target and audit["domain"] == snapshot.domain
    assert audit["analysed_pages"] == snapshot.analysed_pages and audit["kind"]
    assert data["score"]["overall"] == snapshot.overall_score
    assert data["score"]["quality_band"] == snapshot.quality_label
    categories = {item["key"]: item for item in data["score"]["categories"]}
    assert set(categories) == {"seo", "technical", "performance", "accessibility", "ux"}
    for item in snapshot.categories:
        assert categories[item.key]["score"] == item.score
    priorities = data["priorities"]
    assert priorities["automatic_problems_total"] == sum(
        not item.manual_review for item in snapshot.findings
    )
    assert data["site"] is None and data["comparison"] is None  # audyt jednej strony


def test_performance_context_has_mobile_desktop_metrics_and_ttfb() -> None:
    performance = context_data(page_snapshot())["performance"]
    profiles = {item["profile"] for item in performance["lighthouse_scores"]}
    assert profiles == {"Mobile", "Desktop"}
    metrics = {(item["key"], item["profile"]) for item in performance["lab_metrics"]}
    for key in ("lcp", "cls", "fcp", "tbt", "si"):
        assert {(key, "Mobile"), (key, "Desktop")} <= metrics, key
    assert {item["profile"] for item in performance["ttfb"]} <= {"Mobile", "Desktop"}
    assert "inp" in performance and "CrUX" in performance["note"]


def test_accessibility_ux_and_site_context() -> None:
    snapshot = site_snapshot()
    data = context_data(snapshot)
    a11y = data["accessibility"]
    assert set(a11y) == {"violations_by_impact", "facts", "manual_review"}
    assert len(a11y["manual_review"]) <= AIContextLimits().manual_review
    assert "findings_by_confidence" in data["ux"]
    site = data["site"]
    assert site["pages_total"] == len(snapshot.pages)
    assert sum(site["http_status_classes"].values()) == len(snapshot.pages)
    assert len(site["most_important_pages"]) <= AIContextLimits().pages


def test_context_is_deterministic_and_does_not_modify_snapshot() -> None:
    snapshot = site_snapshot()
    before = snapshot_checksum(snapshot_json(snapshot))
    first = build_audit_context(snapshot).to_json()
    second = build_audit_context(snapshot).to_json()
    assert first == second
    assert snapshot_checksum(snapshot_json(snapshot)) == before


# --- budżet rozmiaru ----------------------------------------------------------------------------


def test_limits_and_source_vs_sent_statistics() -> None:
    snapshot = site_snapshot(50)
    context = build_audit_context(snapshot)
    data = json.loads(context.to_json())
    limits = AIContextLimits()
    assert len(data["top_problems"]) <= limits.top_problems
    assert len(data["quick_wins"]) <= limits.quick_wins
    assert len(data["strengths"]) <= limits.strengths
    for item in data["top_problems"]:
        assert len(item["example_urls"]) <= limits.example_urls
    automatic = [item for item in snapshot.findings if not item.manual_review]
    assert context.stat("findings_total") == len(automatic)
    assert context.stat("findings_sent") <= context.stat("findings_total")
    assert context.stat("pages_total") == len(snapshot.pages)
    assert data["context_limits"]["findings_total"] == len(automatic)
    assert context.size_chars == context.stat("context_chars") <= limits.max_chars


def test_size_reduction_keeps_totals_and_never_drops_counters() -> None:
    snapshot = site_snapshot(50)
    full = build_audit_context(snapshot)
    small = build_audit_context(snapshot, limits=AIContextLimits(max_chars=9000))
    assert small.stat("size_reductions") > 0
    assert small.size_chars < full.size_chars
    data = json.loads(small.to_json())
    # Liczniki całości audytu są zawsze pełne – zwężane są tylko listy przykładów.
    assert small.stat("findings_total") == full.stat("findings_total")
    assert data["priorities"] == json.loads(full.to_json())["priorities"]
    assert data["score"] == json.loads(full.to_json())["score"]
    assert len(data["top_problems"]) <= 10


# --- prywatność ---------------------------------------------------------------------------------


def test_context_has_no_secrets_paths_cookies_code_or_selectors() -> None:
    snapshot = with_private_data(page_snapshot())
    text = build_audit_context(snapshot, secrets=(GEMINI_KEY,)).to_json()
    for forbidden in (
        GEMINI_KEY,
        DEEPSEEK_KEY,
        "abcdefghijklmnopqrstuvwxyz0123",
        "tajne-ciasteczko-123",
        "Jan Kowalski",
        "supersekretnytoken123",
        "hero-banner-unikalny-fragment",
        "hero-banner-unikalny-selektor",
        "<!DOCTYPE",
        "<body",
    ):
        assert forbidden not in text, forbidden
    assert "[ukryto]" in text


def test_context_never_contains_full_html_or_evidence_snippets() -> None:
    snapshot = page_snapshot()
    text = build_audit_context(snapshot).to_json()
    assert "<body" not in text and "<head" not in text
    for finding in snapshot.findings:
        for evidence in finding.evidence:
            if len(evidence.snippet) > 40:
                assert evidence.snippet not in text


# --- porównanie ---------------------------------------------------------------------------------


def test_comparison_context_has_before_after_delta_and_states() -> None:
    before, after, result = comparison_pair()
    context = build_audit_context(after, comparison=result)
    assert context.is_comparison and context.comparison_before_id == before.audit_id
    comparison = json.loads(context.to_json())["comparison"]
    assert comparison["before"]["score"] == result.overall.before
    assert comparison["after"]["score"] == result.overall.after
    assert comparison["overall_delta"] == result.overall.delta
    assert set(comparison["changes"]) >= {"resolved", "new", "improved", "worsened"}
    assert isinstance(comparison["after"]["score"], int)
    assert comparison["counts"]["resolved"] == len(
        [item for item in result.findings if item.state.value == "resolved"]
    )
    assert {item["name"] for item in comparison["categories"]}
    for state, entry in comparison["changes"].items():
        assert entry["total"] >= len(entry["examples"]), state


def test_comparison_context_requires_after_snapshot() -> None:
    before, _after, result = comparison_pair()
    with pytest.raises(ValueError):
        build_audit_context(before, comparison=result)


def test_manual_review_findings_are_not_counted_as_problems() -> None:
    snapshot = site_snapshot()
    manual = SnapshotFinding(
        rule_id="a11y.manual.test",
        category="accessibility",
        title="Sprawdź ręcznie kolejność fokusu",
        description="Wymaga ręcznej weryfikacji.",
        recommendation="Sprawdź klawiaturą.",
        severity="low",
        status="manual",
        priority="p4",
        priority_score=0.0,
        impacts=(),
        effort="low",
        quick_win=False,
        confidence="",
        affected_urls=(),
        occurrences=1,
        scope="page",
        source="axe-core",
        manual_review=True,
    )
    extended = replace(snapshot, findings=(*snapshot.findings, manual))
    base = build_audit_context(snapshot)
    context = build_audit_context(extended)
    assert context.stat("findings_total") == base.stat("findings_total")
    assert context.stat("manual_review_total") == base.stat("manual_review_total") + 1
