"""Etap 27: odmiana liczebników w tekstach programu i raportów.

Test akceptacyjny gotowego EXE znalazł w realnych wynikach m.in. „Audyt objął 1 stron”,
„Wykryto 1 problemów P1”, „Rozwiązano 1 problemów, pojawiło się 4 nowych”, „Średnia · 2 stron”
(raport porównania), „1 stron – największy zasięg” (raport sprzedażowy), „1 stron · 4,3 s”
(Historia), „1 wystąpień” (uzasadnienie wagi) i „wykryto 1 elementów mniejszych” (UX). Teksty
zmieniono bez zmiany logiki, scoringu i priorytetów.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_assessment import finding

from audyt_stron.core.assessment.scoring import contribution_for
from audyt_stron.core.audit.models import Severity
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.reporting.builder import _finding_state_text
from audyt_stron.ui.views.history import AuditTableModel
from audyt_stron.ui.views.new_audit import _pages


@pytest.mark.parametrize(
    ("count", "text"),
    [(1, "1 wystąpienie"), (3, "3 wystąpienia"), (5, "5 wystąpień"), (22, "22 wystąpienia")],
)
def test_score_explanation_counts_occurrences(count: int, text: str) -> None:
    contribution = contribution_for(replace(finding(Severity.HIGH), occurrences=count), 1)
    assert contribution is not None and contribution.explanation.endswith(text)


@pytest.mark.usefixtures("qapp")
def test_history_coverage_column_uses_plural_forms(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "historia.sqlite3")
    snapshots = (page_snapshot(), site_snapshot(2), site_snapshot(5))
    for index, snapshot in enumerate(snapshots):
        repository.save(replace(snapshot, audit_id=f"zapis-{index}"))
    model = AuditTableModel(repository.list(), datetime.now())
    texts = sorted(
        str(model.data(model.index(row, model.COVERAGE), Qt.ItemDataRole.DisplayRole))
        for row in range(model.rowCount())
    )
    counts = sorted(snapshot.analysed_pages for snapshot in snapshots)
    forms = {1: "strona", 2: "strony", 3: "strony", 4: "strony"}
    expected = sorted(f"{count} {forms.get(count, 'stron')}" for count in counts)
    assert [text.split(" · ")[0] for text in texts] == expected


@pytest.mark.parametrize(
    ("pages", "text"), [(1, "1 strona"), (2, "2 strony"), (4, "4 strony"), (5, "5 stron")]
)
def test_comparison_report_state_text_counts_pages(pages: int, text: str) -> None:
    _before, after, _comparison = comparison_pair()
    urls = tuple(f"https://x.example/{index}" for index in range(pages))
    item = replace(after.findings[0], affected_urls=urls)
    assert _finding_state_text(item).endswith(f"· {text}")


@pytest.mark.parametrize(("count", "text"), [(1, "1 strony"), (3, "3 stron"), (22, "22 stron")])
def test_new_audit_limits_use_genitive(count: int, text: str) -> None:
    assert _pages(count) == text  # „do 1 strony”, „do 3 stron”
