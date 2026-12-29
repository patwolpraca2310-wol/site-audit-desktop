"""Etapy 16–18: ReportDocument – jedno źródło danych raportu, budowane wyłącznie ze snapshotu."""

from __future__ import annotations

import os
import struct
import zlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests.fake_secrets import fake_google_key
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot

from audyt_stron.core.history.models import (
    AuditSnapshot,
    SnapshotEvidence,
    SnapshotStatus,
    SnapshotSummary,
)
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.perf.pagespeed import API_KEY_ENV
from audyt_stron.core.reporting import (
    ReportError,
    ReportKind,
    ReportLimits,
    ReportLogo,
    ReportRequest,
    ReportSettings,
    ReportSource,
    SourceKind,
    build_comparison_report,
    build_report,
    generate_report,
    prepare_request,
    render_html,
    report_file_name,
    write_atomic,
)
from audyt_stron.core.reporting.privacy import REDACTED, Sanitizer

GENERATED = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)


def png(width: int = 2, height: int = 2) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# --- wierność danym snapshotu ---------------------------------------------------------------------


def test_document_metadata_comes_from_snapshot() -> None:
    snapshot = site_snapshot()
    settings = ReportSettings(client_name="Klient", project_name="Projekt", author="Autor")
    doc = build_report(snapshot, settings, generated_at=GENERATED)
    meta = doc.meta
    assert meta.kind is ReportKind.AUDIT and meta.audit_kind == "site"
    assert meta.site_name == snapshot.site_name and meta.target == snapshot.target
    assert meta.target_url == snapshot.target and meta.audit_kind_label == "Witryna"
    assert meta.finished_at == snapshot.finished_at and meta.generated_at == GENERATED
    assert meta.analysed_pages == snapshot.analysed_pages
    assert meta.audit_app_version == snapshot.app_version
    assert meta.scoring_version == snapshot.scoring_version
    assert (meta.client_name, meta.project_name, meta.author) == ("Klient", "Projekt", "Autor")
    assert dict(meta.scope)["Limit stron Lighthouse"] == "3"
    assert not meta.partial


def test_scores_priorities_summary_coverage_and_findings_are_copied() -> None:
    snapshot = site_snapshot()
    doc = build_report(snapshot)
    assert doc.overall_score == snapshot.overall_score
    assert doc.quality_label == snapshot.quality_label
    assert {item.key: item.score for item in doc.categories} == {
        item.key: item.score for item in snapshot.categories
    }
    assert {item.key: item.value for item in doc.priorities} == dict(snapshot.priority_counts)
    assert doc.headline == snapshot.summary_headline and doc.summary_text == snapshot.summary_text
    assert doc.strengths == snapshot.strengths
    assert [(item.key, item.status) for item in doc.coverage] == [
        (item.key, item.status) for item in snapshot.coverage
    ]
    automatic = [item for item in snapshot.findings if not item.manual_review]
    assert [item.rule_id for item in doc.findings] == [item.rule_id for item in automatic]
    assert doc.findings_total == len(automatic)
    assert [item.rule_id for item in doc.top_problems][:5] == list(snapshot.top_problems)
    assert [item.rule_id for item in doc.quick_wins][: len(snapshot.quick_wins)] == list(
        snapshot.quick_wins
    )


def test_report_never_measures_or_rescores(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    snapshot = site_snapshot()
    before, after, result = comparison_pair()

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("raport nie może uruchamiać pomiarów ani przeliczeń")

    targets = (
        "audyt_stron.core.assessment.scoring.score_site",
        "audyt_stron.core.assessment.scoring.score_page",
        "audyt_stron.core.assessment.priorities.prioritize_site",
        "audyt_stron.core.assessment.summary.summarize_site",
        "audyt_stron.core.comparison.engine.compare_snapshots",
        "audyt_stron.core.reporting.service.compare_snapshots",
        "audyt_stron.core.runner.run_audit",
        "audyt_stron.core.crawl.crawler.Crawler.run",
        "audyt_stron.core.perf.lighthouse.LighthouseRunner.run",
        "audyt_stron.core.net.browser_fetcher.BrowserFetcher.fetch",
        "audyt_stron.core.net.browser_fetcher.BrowserFetcher.session",
        "audyt_stron.core.a11y.axe.run_axe",
    )
    for target in targets:
        monkeypatch.setattr(target, forbidden)
    for request in (
        ReportRequest(snapshot),
        ReportRequest(after, comparison=result, historical=True),
        prepare_request(
            ReportSource(
                SourceKind.COMPARISON, before_id="before", after_id="after", comparison=result
            ),
            ReportSettings(),
            _repository_with(tmp_path, before, after),
        ),
    ):
        output = generate_report(request)
        assert output.document.overall_score == request.snapshot.overall_score


def _repository_with(folder: Path, *snapshots: AuditSnapshot) -> HistoryRepository:
    # Etap 23: katalog testu pytest zamiast ``tempfile.mkdtemp`` – wcześniej każdy pełny przebieg
    # zostawiał w %TEMP% katalog z bazą ~4 MB.
    repository = HistoryRepository(folder / "h.sqlite3")
    for item in snapshots:
        repository.save(item)
    return repository


def test_historical_snapshot_keeps_stored_scoring_and_methodology() -> None:
    snapshot = page_snapshot()
    categories = tuple(
        replace(item, score=42, quality_label="Historyczna") for item in snapshot.categories
    )
    old = replace(
        snapshot,
        overall_score=37,
        quality_label="Historyczna metoda",
        categories=categories,
        scoring_version="0.9",
        methodology={
            "quality_thresholds": [
                {"minimum": 30, "key": "very_good", "label": "Bardzo dobry (stary próg)"},
                {"minimum": 0, "key": "weak", "label": "Słaby"},
            ]
        },
    )
    doc = build_report(old, historical=True)
    assert doc.overall_score == 37 and doc.quality_label == "Historyczna metoda"
    assert doc.overall_tone == "good"  # ton z progów zapisanych w snapshotcie, nie bieżących
    assert all(item.score == 42 for item in doc.categories if item.available)
    assert (
        dict((fact.label, fact.value) for fact in doc.methodology)["Wersja metodologii scoringu"]
        == "0.9"
    )
    assert any("nie został przeliczony" in item for item in doc.limitations)


def test_category_without_data_is_not_zero() -> None:
    snapshot = page_snapshot()
    categories = tuple(
        replace(item, score=None, availability="no_data", effective_weight=0.0)
        if item.key == "ux"
        else item
        for item in snapshot.categories
    )
    doc = build_report(replace(snapshot, categories=categories))
    ux = next(item for item in doc.categories if item.key == "ux")
    assert not ux.available and ux.score is None and ux.weight == 0 and ux.tone == "none"
    section = doc.section("ux")
    assert section is not None and "nie oznacza wyniku 0" in section.note
    html = render_html(doc)
    assert "brak danych" in html


def test_page_audit_has_performance_accessibility_and_ux_data() -> None:
    doc = build_report(page_snapshot())
    assert doc.performance is not None and not doc.performance.aggregated
    assert {mode.mode for mode in doc.performance.modes if mode.score is not None} == {
        "mobile",
        "desktop",
    }
    assert {metric.key for metric in doc.performance.lab} >= {"lcp", "cls", "fcp", "tbt", "si"}
    assert doc.performance.field  # PageSpeed z danymi CrUX
    assert [item.key for item in doc.accessibility] == ["critical", "serious", "moderate", "minor"]
    assert doc.ux_facts and not doc.pages  # pojedyncza strona nie ma tabeli podstron


def test_site_audit_pages_indexability_and_details() -> None:
    snapshot = site_snapshot()
    doc = build_report(snapshot)
    assert doc.pages_total == len(snapshot.pages) == len(doc.pages)
    labels = {page.url: page.indexability for page in doc.pages}
    assert labels["https://example.com/s2"] == "Nieindeksowalna"
    assert labels["https://example.com/"] == "Indeksowalna"
    assert any(page.status == 404 for page in doc.page_details)
    assert doc.performance is not None and doc.performance.aggregated
    assert all(len(page.top_issues) <= 5 for page in doc.pages)


def test_plan_uses_stored_priorities() -> None:
    snapshot = site_snapshot()
    doc = build_report(snapshot)
    automatic = [item for item in snapshot.findings if not item.manual_review]
    totals = {stage.key: stage.total for stage in doc.plan}
    assert totals == {
        "first": sum(item.priority in ("p1", "p2") for item in automatic),
        "next": sum(item.priority == "p3" for item in automatic),
        "later": sum(item.priority == "p4" for item in automatic),
    }


# --- limity i opcje ------------------------------------------------------------------------------


def test_limits_truncate_presentation_with_notes() -> None:
    snapshot = site_snapshot(12)
    limits = ReportLimits(findings_table=5, pages_table=4, urls_per_finding=2, top_problems=3)
    doc = build_report(snapshot, ReportSettings(limits=limits))
    assert len(doc.findings) == 5 and doc.findings_total > 5
    assert len(doc.pages) == 4 and doc.pages_total == len(snapshot.pages)
    assert len(doc.top_problems) == 3
    assert all(len(item.urls) <= 2 for item in doc.top_problems)
    assert any(item.urls_omitted for item in doc.top_problems)
    notes = " ".join(doc.notes)
    assert "5 z" in notes and "4 z" in notes and "Pokaż pełną listę URL" in notes


def test_full_url_list_option() -> None:
    snapshot = site_snapshot(12)
    limits = ReportLimits(pages_table=4, urls_per_finding=2)
    doc = build_report(snapshot, ReportSettings(show_all_urls=True, limits=limits))
    assert len(doc.pages) == len(snapshot.pages)
    widest = max(doc.findings, key=lambda item: item.affected_pages)
    assert len(widest.urls) == widest.affected_pages and not widest.urls_omitted


def test_technical_details_and_manual_review_can_be_hidden() -> None:
    snapshot = page_snapshot()
    shown = build_report(snapshot)
    hidden = build_report(
        snapshot, ReportSettings(show_technical_details=False, show_manual_review=False)
    )
    assert any(entry.snippet for item in shown.top_problems for entry in item.evidence)
    assert not any(
        entry.snippet or entry.selector for item in hidden.top_problems for entry in item.evidence
    )
    assert shown.manual_review and not hidden.manual_review
    assert hidden.manual_review_total == shown.manual_review_total
    html = render_html(hidden)
    assert 'id="manual-review"' not in html and "<dt>Reguła</dt>" not in html


def test_duplicate_evidence_is_shown_once() -> None:
    snapshot = page_snapshot()
    finding = snapshot.findings[0]
    evidence = (SnapshotEvidence("https://example.com/", "ten sam", "<b>x</b>"),) * 5
    doc = build_report(replace(snapshot, findings=(replace(finding, evidence=evidence),)))
    assert len(doc.findings[0].evidence) == 1 and doc.findings[0].evidence_omitted == 0


def test_partial_audit_is_marked() -> None:
    doc = build_report(replace(site_snapshot(), status=SnapshotStatus.CANCELLED))
    assert doc.meta.partial
    assert "wynik częściowy" in render_html(doc)


# --- historia i porównanie -----------------------------------------------------------------------


def summary(
    audit_id: str,
    finished_at: datetime,
    score: int,
    *,
    domain: str = "example.com",
    corrupt: bool = False,
) -> SnapshotSummary:
    return SnapshotSummary(
        audit_id,
        f"https://{domain}/",
        domain,
        domain,
        "site",
        finished_at,
        score,
        (),
        0,
        0,
        0,
        5,
        1.0,
        "1.5.1",
        "completed",
        corrupt=corrupt,
    )


def test_history_context_contains_only_earlier_audits_of_same_group() -> None:
    snapshot = site_snapshot()
    finished = snapshot.finished_at
    history = [
        summary("old-1", finished - timedelta(days=30), 40),
        summary("old-2", finished - timedelta(days=7), 52),
        summary("future", finished + timedelta(days=1), 99),
        summary("other", finished - timedelta(days=3), 10, domain="inna.example"),
        summary("broken", finished - timedelta(days=2), 11, corrupt=True),
    ]
    doc = build_report(snapshot, history=history)
    assert [point.audit_id for point in doc.history] == ["old-1", "old-2", snapshot.audit_id]
    assert doc.history[-1].current and doc.chart("history") is not None
    assert build_report(snapshot).history == () and build_report(snapshot).chart("history") is None


def test_comparison_report_uses_same_document_with_before_after_section() -> None:
    before, after, result = comparison_pair()
    doc = build_comparison_report(result, generated_at=GENERATED)
    assert doc.meta.kind is ReportKind.COMPARISON and doc.meta.audit_id == after.audit_id
    comparison = doc.comparison
    assert comparison is not None
    assert comparison.overall.before == str(before.overall_score)
    assert comparison.overall.after == str(after.overall_score)
    counts = {item.key: item.value for item in comparison.counts}
    assert counts["resolved"] == sum(item.state.value == "resolved" for item in result.findings)
    assert {state for state, _items, _total in comparison.changes} == {
        "resolved",
        "new",
        "improved",
        "worsened",
    }
    assert doc.chart("comparison-scores") is not None and doc.chart("comparison-changes")
    with pytest.raises(ReportError, match="AFTER"):
        build_report(before, comparison=result)


def test_same_snapshot_and_settings_give_same_report() -> None:
    snapshot = site_snapshot()
    settings = ReportSettings(client_name="Zażółć", logo=ReportLogo.from_bytes(png()))
    first = build_report(snapshot, settings, generated_at=GENERATED)
    second = build_report(snapshot, settings, generated_at=GENERATED)
    assert first == second
    assert render_html(first) == render_html(second)
    later = build_report(snapshot, settings, generated_at=GENERATED + timedelta(hours=1))
    # Jedyna dopuszczalna różnica: czas wygenerowania.
    assert render_html(later).replace("02.10.2026, 13:00", "02.10.2026, 12:00") == render_html(
        first
    )


# --- prywatność ----------------------------------------------------------------------------------


def test_sanitizer_removes_secrets_and_local_paths() -> None:
    google_key = fake_google_key("Url")
    header_key = fake_google_key("Naglowek")
    clean = Sanitizer(["TAJNY-KLUCZ-123456"])
    text = "\n".join(
        (
            "klucz TAJNY-KLUCZ-123456 w opisie",
            "Authorization: Bearer abc.def.ghi; dalszy tekst",
            "Cookie: session=xyz; prefs=dark",
            f"https://example.com/?key={google_key}&page=2",
            r"C:\Users\ExampleUser\Desktop\tajne\plik.html",
            "file:///C:/Users/ExampleUser/x.html",
            "/home/jan/projekt/a.html",
            f"x-goog-api-key: {header_key}",
        )
    )
    result = clean.text(text)
    for secret in (
        "TAJNY-KLUCZ-123456",
        "abc.def.ghi",
        "session=xyz",
        "prefs=dark",
        google_key,
        header_key,
    ):
        assert secret not in result
    for private in ("ExampleUser", "/home/jan", "tajne"):
        assert private not in result
    assert result.count(REDACTED) == 5
    assert "dalszy tekst" in result  # jednoliniowy dowód nie traci reszty treści
    assert "plik.html" in result and "x.html" in result and "a.html" in result
    assert "https://example.com/?key=[ukryto]&page=2" in result


def test_pagespeed_key_never_reaches_report(monkeypatch: pytest.MonkeyPatch) -> None:
    key = fake_google_key("PageSpeed")
    monkeypatch.setenv(API_KEY_ENV, key)
    snapshot = page_snapshot()
    finding = snapshot.findings[0]
    leaking = replace(
        snapshot,
        options={**snapshot.options, "pagespeed_api_key": key},
        findings=(
            replace(
                finding,
                description=f"Żądanie z kluczem {key}",
                evidence=(SnapshotEvidence(f"https://www.googleapis.com/?key={key}", key, key),),
            ),
            *snapshot.findings[1:],
        ),
    )
    request = prepare_request(
        ReportSource(SourceKind.CURRENT, snapshot=leaking, secrets=(key,)), ReportSettings()
    )
    html = generate_report(request).html
    assert key not in html and "pagespeed_api_key" not in html


# --- źródła raportu i pliki ----------------------------------------------------------------------


def test_prepare_request_for_each_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before, after, result = comparison_pair()
    repository = HistoryRepository(tmp_path / "h.sqlite3")
    for item in (before, after):
        repository.save(item)
    settings = ReportSettings()
    current = prepare_request(
        ReportSource(SourceKind.CURRENT, snapshot=after), settings, repository
    )
    assert current.snapshot == after and not current.historical
    assert {item.audit_id for item in current.history} == {"before", "after"}
    history = prepare_request(
        ReportSource(SourceKind.HISTORY, audit_id="before"), settings, repository
    )
    assert history.snapshot == before and history.historical
    computed = prepare_request(
        ReportSource(SourceKind.COMPARISON, before_id="before", after_id="after"),
        settings,
        repository,
    )
    assert computed.comparison is not None and computed.snapshot == after

    def forbidden(*_args: object) -> None:
        raise AssertionError("gotowe porównanie nie może być liczone ponownie")

    monkeypatch.setattr("audyt_stron.core.reporting.service.compare_snapshots", forbidden)
    reused = prepare_request(
        ReportSource(
            SourceKind.COMPARISON, before_id="before", after_id="after", comparison=result
        ),
        settings,
        repository,
    )
    assert reused.comparison is result
    with pytest.raises(ReportError, match="Brak ukończonego audytu"):
        prepare_request(ReportSource(SourceKind.CURRENT), settings, repository)
    with pytest.raises(ReportError, match="Nie znaleziono"):
        prepare_request(ReportSource(SourceKind.HISTORY, audit_id="brak"), settings, repository)
    with pytest.raises(ReportError, match="dwa różne"):
        prepare_request(
            ReportSource(SourceKind.COMPARISON, before_id="after", after_id="after"),
            settings,
            repository,
        )


def test_write_atomic_never_leaves_partial_files(tmp_path: Path) -> None:
    target = tmp_path / "raport.html"
    write_atomic(target, b"<html></html>")
    assert target.read_bytes() == b"<html></html>"
    assert not list(tmp_path.glob("*.part"))
    blocked = tmp_path / "katalog.html"
    blocked.mkdir()  # katalog o nazwie pliku – zapis musi się nie udać
    with pytest.raises(ReportError, match="Nie udało się zapisać"):
        write_atomic(blocked, b"x")
    assert not list(tmp_path.glob("*.part"))


def test_report_file_name_is_safe_for_windows() -> None:
    name = report_file_name('a<b>:"c/d\\e|f?g*', datetime(2026, 10, 2), "pdf", comparison=True)
    assert name == "porownanie-a-b-c-d-e-f-g-2026-10-02.pdf"
    assert report_file_name("", datetime(2026, 1, 5), ".html") == "raport-audyt-2026-01-05.html"


def test_logo_accepts_only_safe_bitmaps() -> None:
    logo = ReportLogo.from_bytes(png())
    assert logo.mime == "image/png" and logo.data_uri.startswith("data:image/png;base64,")
    with pytest.raises(ReportError, match="PNG"):
        ReportLogo.from_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')
    with pytest.raises(ReportError, match="za duże"):
        ReportLogo.from_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(ReportLogo.MAX_BYTES))
