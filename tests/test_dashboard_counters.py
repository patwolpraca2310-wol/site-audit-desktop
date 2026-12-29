"""Dashboard: liczba problemów zgodna z wynikiem audytu i odświeżanie po zmianach historii.

Błąd z audytu wydania: Dashboard liczył wszystkie zapisane ustalenia (także „do weryfikacji
ręcznej”), więc pokazywał np. 23 problemy, a ekran wyniku i raport 12; po zakończeniu audytu
w tej samej sesji Dashboard w ogóle się nie odświeżał.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import page_snapshot
from tests.test_history import HTML

from audyt_stron.core.assessment.service import with_page_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.history.models import DATABASE_SCHEMA_VERSION, AuditSnapshot
from audyt_stron.core.history.repository import HistoryRepository, problem_counts
from audyt_stron.core.history.serialization import snapshot_from_json
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.dashboard import DashboardView

DEMO_SNAPSHOT = Path(__file__).resolve().parents[1] / "examples" / "demo-snapshot.json"


def demo_snapshot() -> AuditSnapshot:
    return snapshot_from_json(DEMO_SNAPSHOT.read_text(encoding="utf-8"))


def with_statuses(snapshot: AuditSnapshot, statuses: list[tuple[str, str]]) -> AuditSnapshot:
    template = snapshot.findings[0]
    findings = tuple(
        replace(template, rule_id=f"test.{index}", status=status, severity=severity)
        for index, (status, severity) in enumerate(statuses)
    )
    return replace(snapshot, findings=findings)


def test_problem_counts_ignore_manual_review_items() -> None:
    snapshot = with_statuses(
        page_snapshot(),
        [
            ("error", "critical"),
            ("error", "high"),
            ("warning", "medium"),
            ("warning", "critical"),
            ("unverifiable", "critical"),
            ("unverifiable", "low"),
            ("info", "low"),
            ("pass", "low"),
        ],
    )
    assert problem_counts(snapshot) == (4, 2)


def test_dashboard_summary_counts_problems_not_all_findings(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    snapshot = with_statuses(
        page_snapshot(),
        [
            ("error", "high"),
            ("warning", "medium"),
            ("unverifiable", "low"),
            ("unverifiable", "low"),
        ],
    )
    repository.save(snapshot)
    (summary,) = repository.list_audits()
    assert (summary.issues, summary.critical_issues) == (2, 0)
    (item,) = repository.list()
    assert item.findings_count == 4 and item.problem_count == 2  # lista zachowuje sumę ustaleń


def test_demo_snapshot_shows_twelve_problems_like_the_result_screen(tmp_path: Path) -> None:
    snapshot = demo_snapshot()
    assert len(snapshot.findings) == 23
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot)
    (summary,) = repository.list_audits()
    assert summary.issues == 12


def test_migration_to_v4_backfills_problem_counts(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    repository = HistoryRepository(database)
    repository.save(demo_snapshot())
    assert repository.schema_version == DATABASE_SCHEMA_VERSION == 4
    # Stan z poprzedniej wersji programu: schemat v3 bez kolumn z liczbą problemów.
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE audit_metadata DROP COLUMN problem_count")
        connection.execute("ALTER TABLE audit_metadata DROP COLUMN critical_problem_count")
        connection.execute("PRAGMA user_version=3")
    migrated = HistoryRepository(database)
    assert migrated.schema_version == 4
    assert list(tmp_path.glob("history.v3.*.backup")), "brak kopii bazy sprzed migracji"
    (summary,) = migrated.list_audits()
    assert summary.issues == 12
    (item,) = migrated.list()
    assert item.findings_count == 23 and item.problem_count == 12
    assert migrated.get(item.audit_id) == demo_snapshot()  # snapshot nietknięty


def test_snapshot_payload_is_not_changed_by_counter_migration(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    snapshot = demo_snapshot()
    repository.save(snapshot)
    raw = sqlite3.connect(repository.database).execute("SELECT payload FROM audit_snapshots")
    assert json.loads(raw.fetchone()[0])["findings"], "payload zawiera wszystkie ustalenia"


@pytest.fixture
def dashboard_window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    window = MainWindow(settings, history_repository=repository)
    window.resize(1360, 860)
    window.show()
    qapp.processEvents()
    yield window
    window.close()
    window.deleteLater()
    qapp.processEvents()


def stat_values(view: DashboardView) -> dict[str, str]:
    names = ("Wszystkie audyty", "Średni wynik", "Wykryte problemy", "Ostatnie 7 dni")
    return {
        name: card.value_label.text() for name, card in zip(names, view.stats.cards, strict=True)
    }


def test_dashboard_refreshes_after_audit_in_the_same_session(
    dashboard_window: MainWindow, qapp: QApplication
) -> None:
    window = dashboard_window
    window.navigate_to("dashboard")
    view = window.view("dashboard")
    assert isinstance(view, DashboardView)
    before = stat_values(view)
    assert before["Wszystkie audyty"] == "0"

    request = AuditRequest(AuditKind.HTML, HTML, tuple(AuditCategory), source_name="strona.html")
    page = with_page_assessment(AuditEngine().analyze_html(HTML, source="strona.html"))
    window._on_audit_finished(request, page)
    qapp.processEvents()
    window.navigate_to("dashboard")
    qapp.processEvents()

    after = stat_values(view)
    assert after["Wszystkie audyty"] == "1"
    saved = window.history_repository.list_audits()[0]  # type: ignore[union-attr]
    assert after["Wykryte problemy"] == str(saved.issues)
    assert saved.issues == len(page.problems), "Dashboard i ekran wyniku liczą te same problemy"
    assert len(view.recent.rows) == 1 and view.recent.rows[0].audit.audit_id == saved.audit_id


def test_dashboard_refreshes_after_history_deletion(
    dashboard_window: MainWindow, qapp: QApplication
) -> None:
    window = dashboard_window
    repository = window.history_repository
    assert repository is not None
    repository.save(page_snapshot())
    window.navigate_to("history")
    window.navigate_to("dashboard")
    qapp.processEvents()
    view = window.view("dashboard")
    assert isinstance(view, DashboardView)
    assert stat_values(view)["Wszystkie audyty"] == "1"
    repository.delete(page_snapshot().audit_id)
    window.navigate_to("history")
    window.navigate_to("dashboard")
    qapp.processEvents()
    assert stat_values(view)["Wszystkie audyty"] == "0"
    assert view._grid.count() == 5 and not view.recent.rows
