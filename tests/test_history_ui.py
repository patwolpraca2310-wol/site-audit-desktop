"""UI Etapów 14–15: historia, wynik read-only i comparison."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.test_history import snapshot

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.history import HistoryView
from audyt_stron.ui.views.history_detail import HistoricalAuditView


@pytest.fixture
def history_window(
    qapp: QApplication, tmp_path: Path
) -> Iterator[tuple[MainWindow, HistoryRepository]]:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings, repository=repository, history_repository=repository)
    window.resize(1360, 860)
    window.show()
    qapp.processEvents()
    yield window, repository
    window.close()
    window.deleteLater()
    qapp.processEvents()


def add_pair(repository: HistoryRepository) -> tuple[str, str]:
    before = snapshot(audit_id="before", target="firma.html")
    after = replace(
        snapshot(audit_id="after", target="firma.html"),
        finished_at=before.finished_at + timedelta(days=7),
        overall_score=min(100, (before.overall_score or 0) + 5),
    )
    repository.save(before)
    repository.save(after)
    return before.audit_id, after.audit_id


def test_empty_history_has_empty_state(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, _repository = history_window
    window.navigate_to("history")
    qapp.processEvents()
    view = window.view("history")
    assert isinstance(view, HistoryView)
    assert view.model.rowCount() == 0 and view.empty_label.isVisibleTo(view)


def test_one_and_many_audits_search_filters_and_sorting(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, repository = history_window
    add_pair(repository)
    repository.save(snapshot(audit_id="other", target="landing.html"))
    window.navigate_to("history")
    qapp.processEvents()
    view = window.view("history")
    assert isinstance(view, HistoryView) and view.proxy.rowCount() == 3
    view.search.setText("firma")
    assert view.proxy.rowCount() == 2
    view.search.clear()
    view.kind_filter.set_current("html")
    assert view.proxy.rowCount() == 3
    view.score_filter.setCurrentIndex(view.score_filter.findData("very_good"))
    assert view.proxy.rowCount() <= 3
    view.table.sortByColumn(view.model.SCORE, view.table.horizontalHeader().sortIndicatorOrder())


def test_open_historical_audit_is_read_only_and_uses_stored_score(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, repository = history_window
    repository.save(replace(snapshot(), overall_score=42, quality_label="Historyczny"))
    window.navigate_to("history_detail", audit_id="audit-1")
    qapp.processEvents()
    view = window.view("history_detail")
    assert isinstance(view, HistoricalAuditView)
    assert view.snapshot is not None and view.snapshot.overall_score == 42
    assert view.score_ring._score == 42
    assert "Tylko do odczytu" in view.meta.text()


def test_delete_requires_confirmation_and_refreshes_list(
    history_window: tuple[MainWindow, HistoryRepository],
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, repository = history_window
    repository.save(snapshot())
    window.navigate_to("history")
    qapp.processEvents()
    view = window.view("history")
    assert isinstance(view, HistoryView)
    view.table.selectRow(0)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.No,
    )
    view.delete_selected()
    assert repository.get("audit-1") is not None
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    view.delete_selected()
    assert repository.get("audit-1") is None and view.model.rowCount() == 0


def test_delete_site_history_requires_confirmation(
    history_window: tuple[MainWindow, HistoryRepository],
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, repository = history_window
    for audit_id in ("a", "b"):
        repository.save(replace(snapshot(audit_id=audit_id), domain="example.com"))
    repository.save(replace(snapshot(audit_id="other"), domain="other.example"))
    window.navigate_to("history")
    qapp.processEvents()
    view = window.view("history")
    assert isinstance(view, HistoryView)
    view.select_audit("a")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    view.delete_selected_domain()
    assert repository.get("a") is None and repository.get("b") is None
    assert repository.get("other") is not None


def test_compare_previous_opens_direct_pair(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, repository = history_window
    _before, after = add_pair(repository)
    window.navigate_to("history")
    view = window.view("history")
    assert isinstance(view, HistoryView)
    view.select_audit(after)
    view.compare_previous()
    qapp.processEvents()
    comparison = window.view("comparisons")
    assert window.current_key == "comparisons"
    assert isinstance(comparison, ComparisonsView) and comparison.result is not None
    assert comparison.result.before.audit_id == "before"
    assert comparison.result.after.audit_id == "after"


def test_comparison_shows_scores_categories_statuses_and_sections(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, repository = history_window
    before, after = add_pair(repository)
    window.navigate_to("comparisons", before_id=before, after_id=after)
    qapp.processEvents()
    view = window.view("comparisons")
    assert isinstance(view, ComparisonsView) and view.result is not None
    assert view.score_stats["before"].value_label.text()
    assert view.score_stats["after"].value_label.text()
    assert view.score_stats["delta"].value_label.text()
    assert view.category_text.text()
    for key in ("priority", "performance", "accessibility", "ux", "pages", "structure", "coverage"):
        assert view.detail_labels[key].text()


def test_successful_audit_is_auto_saved_but_cancelled_site_is_not(
    history_window: tuple[MainWindow, HistoryRepository], qapp: QApplication
) -> None:
    window, repository = history_window
    from tests.test_assessment import site_with
    from tests.test_history import HTML

    page_request = AuditRequest(
        AuditKind.HTML, HTML, tuple(AuditCategory), source_name="auto-save.html"
    )
    page = with_page_assessment(AuditEngine().analyze_html(HTML, source="auto-save.html"))
    window._on_audit_finished(page_request, page)
    qapp.processEvents()
    assert len(repository.list()) == 1

    cancelled_site = replace(with_site_assessment(site_with(())), cancelled=True)
    site_request = AuditRequest(AuditKind.SITE, cancelled_site.start_url, tuple(AuditCategory))
    window._on_audit_finished(site_request, cancelled_site)
    qapp.processEvents()
    assert len(repository.list()) == 1


@pytest.mark.parametrize("size", [(980, 640), (1360, 860)])
def test_history_and_comparison_are_responsive_without_horizontal_overflow(
    history_window: tuple[MainWindow, HistoryRepository],
    qapp: QApplication,
    size: tuple[int, int],
) -> None:
    window, repository = history_window
    before, after = add_pair(repository)
    window.resize(*size)
    window.navigate_to("history")
    qapp.processEvents()
    history = window.view("history")
    assert isinstance(history, HistoryView)
    assert history.table.horizontalScrollBar().maximum() == 0
    window.navigate_to("comparisons", before_id=before, after_id=after)
    qapp.processEvents()
    comparison = window.view("comparisons")
    assert isinstance(comparison, ComparisonsView)
    assert comparison.scroll_area.horizontalScrollBar().maximum() == 0
    assert comparison.summary_text.wordWrap()
    expected_columns = (
        7 if comparison.content_width() >= 1080 else 4 if comparison.content_width() >= 760 else 2
    )
    assert comparison.score_grid.columns == expected_columns
