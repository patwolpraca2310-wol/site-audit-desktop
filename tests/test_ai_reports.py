"""Etap 21: interpretacja AI w raportach – osobna, oznaczona sekcja z zapisanej analizy.

Raporty działają bez AI; gotowa analiza trafia do osobnej sekcji (raport techniczny) albo
„Komentarza AI” (raport sprzedażowy), nie zastępuje deterministycznego Executive Summary, jest
escapowana i oczyszczona z sekretów, a eksport nigdy nie generuje nowej analizy.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from tests.ai_analysis_fakes import ready_record
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_report_pdf import PdfFile

from audyt_stron.core.ai.analysis import AIAnalysisStatus, comparison_scope
from audyt_stron.core.ai.service import AISession
from audyt_stron.core.ai.storage import save_record
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    ReportRequest,
    ReportSettings,
    ReportSource,
    ReportType,
    SourceKind,
    build_report,
    generate_report,
    render_html,
)
from audyt_stron.core.reporting.models import AI_DISCLAIMER
from audyt_stron.core.reporting.service import prepare_request

SALES = ReportSettings(report_type=ReportType.SALES)


def html_text(html: str) -> str:
    return re.sub(r"\s+", " ", html)


def test_report_without_ai_has_no_ai_section() -> None:
    document = build_report(page_snapshot())
    assert document.ai is None
    html = render_html(document)
    assert 'id="ai"' not in html and "Interpretacja AI" not in html


def test_ready_analysis_adds_separate_labelled_section() -> None:
    snapshot = page_snapshot()
    record = ready_record(snapshot)
    plain = build_report(snapshot)
    document = build_report(snapshot, ai=record)
    assert document.ai is not None
    # Deterministyczne Executive Summary pozostaje bez zmian – AI go nie zastępuje.
    assert document.summary_text == plain.summary_text and document.headline == plain.headline
    assert document.overall_score == plain.overall_score and document.priorities == plain.priorities
    html = render_html(document)
    assert 'id="ai"' in html and 'class="block page-start ai-block"' in html
    assert '<a href="#ai">Interpretacja AI</a>' in html
    assert AI_DISCLAIMER in html_text(html)
    assert "Gemini 3.8 Flash (Google Gemini)" in html
    assert html.index('id="summary"') < html.index('id="ai"')
    assert "Uzupełnij teksty alternatywne" in html
    for label in ("SEO", "Technical", "Performance", "Accessibility", "UX i konwersja"):
        assert f"<h4>{label}</h4>" in html


def test_ai_section_is_omitted_for_failures_other_audits_scopes_and_option() -> None:
    snapshot = page_snapshot()
    record = ready_record(snapshot)
    failed = replace(record, status=AIAnalysisStatus.FAILED, analysis=None)
    assert build_report(snapshot, ai=failed).ai is None
    assert build_report(snapshot, ai=replace(record, audit_id="inny")).ai is None
    assert build_report(snapshot, ai=replace(record, scope="comparison:x")).ai is None
    settings = ReportSettings(include_ai=False)
    assert build_report(snapshot, settings, ai=record).ai is None


def test_ai_texts_are_escaped_and_sanitized() -> None:
    snapshot = page_snapshot()
    record = ready_record(
        snapshot,
        executive_summary=f"<script>alert(1)</script> klucz {GEMINI_KEY} oraz {DEEPSEEK_KEY}",
        client_summary="Plik C:\\Users\\Jan Kowalski\\tajne\\raport.txt",
    )
    html = render_html(build_report(snapshot, ai=record))
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert GEMINI_KEY not in html and DEEPSEEK_KEY not in html
    assert "Jan Kowalski" not in html


def test_comparison_report_uses_only_comparison_scope() -> None:
    before, after, result = comparison_pair()
    record = ready_record(after, scope=comparison_scope(before.audit_id), comparison=True)
    document = build_report(after, comparison=result, historical=True, ai=record)
    assert document.ai is not None and document.ai.is_comparison
    html = render_html(document)
    assert "Zmiany BEFORE / AFTER" in html and "Usunięto błędy stron." in html
    audit_only = ready_record(after)
    assert build_report(after, comparison=result, historical=True, ai=audit_only).ai is None


def test_sales_report_gets_ai_commentary_only_when_available() -> None:
    snapshot = site_snapshot()
    without = generate_report(ReportRequest(snapshot, SALES))
    assert without.sales is not None and without.sales.ai is None
    assert "Komentarz AI" not in without.html
    output = generate_report(ReportRequest(snapshot, SALES, ai=ready_record(snapshot)))
    assert output.sales is not None and output.sales.ai is not None
    assert 'id="ai-commentary"' in output.html and "Komentarz AI" in output.html
    assert "Strona działa, lecz kilka poprawek" in output.html
    assert AI_DISCLAIMER in html_text(output.html)
    # Podsumowanie raportu sprzedażowego (deterministyczne) pozostaje bez zmian.
    assert output.sales.summary == without.sales.summary


def test_history_and_comparison_reports_use_saved_analysis(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    before, after, result = comparison_pair()
    for item in (before, after):
        repository.save(item)
    save_record(repository, ready_record(after))
    scope = comparison_scope(before.audit_id)
    save_record(repository, ready_record(after, scope=scope, comparison=True))
    settings = ReportSettings()
    history = prepare_request(
        ReportSource(SourceKind.HISTORY, audit_id=after.audit_id), settings, repository
    )
    assert history.ai is not None and history.ai.scope == "audit"
    comparison = prepare_request(
        ReportSource(
            SourceKind.COMPARISON,
            before_id=before.audit_id,
            after_id=after.audit_id,
            comparison=result,
        ),
        settings,
        repository,
    )
    assert comparison.ai is not None and comparison.ai.scope == scope
    current = prepare_request(
        ReportSource(SourceKind.CURRENT, snapshot=after), settings, repository
    )
    assert current.ai is not None  # bieżący audyt zapisany w historii
    fresh = ready_record(after, provider_id="deepseek")
    session = prepare_request(
        ReportSource(SourceKind.CURRENT, snapshot=after, ai=fresh), settings, repository
    )
    assert session.ai == fresh  # analiza z bieżącej sesji ma pierwszeństwo
    old = prepare_request(
        ReportSource(SourceKind.HISTORY, audit_id=before.audit_id), settings, repository
    )
    assert old.ai is None  # stary audyt bez analizy – raport bez sekcji AI


def test_export_never_generates_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("eksport raportu nie może generować analizy AI")

    monkeypatch.setattr(AISession, "start", forbidden)
    monkeypatch.setattr("audyt_stron.core.ai.workflow.run_analysis", forbidden)
    snapshot = site_snapshot()
    for settings in (ReportSettings(), SALES):
        output = generate_report(ReportRequest(snapshot, settings, ai=ready_record(snapshot)))
        assert "Interpretacja AI" in output.html or "Komentarz AI" in output.html
        assert generate_report(ReportRequest(snapshot, settings)).html


@pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None or find_chromium() is None,
    reason="Playwright/Chromium nie jest zainstalowany",
)
def test_pdf_contains_ai_section(tmp_path: Path, qapp: QApplication) -> None:
    snapshot = page_snapshot()
    output = generate_report(ReportRequest(snapshot, ai=ready_record(snapshot)), pdf=True)
    assert output.pdf is not None
    pdf = PdfFile(output.pdf, tmp_path / "ai.pdf")
    text = re.sub(r"\s+", " ", pdf.all_text())
    assert "Interpretacja AI" in text and "Rekomendacje AI" in text
    assert "Uzupełnij teksty alternatywne" in text
    assert pdf.document.pageCount() >= 2
