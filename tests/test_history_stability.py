"""Stabilizacja 1.5.1: uszkodzone rekordy, migracja v1 → v2, lista bez payloadu, grupy HTML."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.test_history import snapshot

from audyt_stron.core.history import repository as repository_module
from audyt_stron.core.history.errors import CorruptSnapshotError, HistoryDatabaseError
from audyt_stron.core.history.models import (
    DATABASE_SCHEMA_VERSION,
    AuditSnapshot,
    HistoryFilters,
    JsonValue,
)
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import snapshot_checksum, snapshot_json
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.history import AuditTableModel, HistoryView

LOGGER = "audyt_stron.core.history.repository"

#: Schemat bazy z wersji 1.5.0 (``PRAGMA user_version = 1``) – stan istniejących instalacji.
SCHEMA_1_5_0 = """
CREATE TABLE audit_snapshots (
    audit_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, finished_at TEXT NOT NULL,
    target TEXT NOT NULL, site_name TEXT NOT NULL, domain TEXT NOT NULL,
    audit_kind TEXT NOT NULL, overall_score INTEGER, p1_count INTEGER NOT NULL,
    p2_count INTEGER NOT NULL, quick_win_count INTEGER NOT NULL,
    analysed_pages INTEGER NOT NULL, duration_s REAL NOT NULL, app_version TEXT NOT NULL,
    status TEXT NOT NULL, schema_version INTEGER NOT NULL, snapshot_version INTEGER NOT NULL,
    payload TEXT NOT NULL, checksum TEXT NOT NULL
);
CREATE INDEX idx_history_finished ON audit_snapshots(finished_at DESC);
CREATE INDEX idx_history_domain ON audit_snapshots(domain, finished_at DESC);
PRAGMA user_version=1;
"""


def execute(database: Path, sql: str, *values: object) -> None:
    connection = sqlite3.connect(database)
    try:
        connection.execute(sql, values)
        connection.commit()
    finally:
        connection.close()


def scalar(database: Path, sql: str, *values: object) -> object:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql, values).fetchone()[0]
    finally:
        connection.close()


def break_checksum(database: Path, audit_id: str) -> None:
    execute(database, "UPDATE audit_snapshots SET checksum='uszkodzona' WHERE audit_id=?", audit_id)


def break_format(database: Path, audit_id: str) -> None:
    """Payload z poprawną sumą kontrolną, ale bez wymaganych pól snapshotu."""
    payload = '{"niepelny": true}'
    execute(
        database,
        "UPDATE audit_snapshots SET payload=?, checksum=? WHERE audit_id=?",
        payload,
        snapshot_checksum(payload),
        audit_id,
    )


def dated(audit_id: str, days: int) -> AuditSnapshot:
    base = snapshot(audit_id=audit_id)
    return replace(base, finished_at=base.finished_at + timedelta(days=days))


def history_with_corrupt(tmp_path: Path) -> HistoryRepository:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    for index in range(3):
        repository.save(dated(f"a{index}", index))
    break_checksum(repository.database, "a1")
    return repository


# --- uszkodzony rekord ------------------------------------------------------------------------


def test_corrupt_snapshot_is_logged_marked_and_never_deleted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repository = history_with_corrupt(tmp_path)
    database = repository.database
    payload = scalar(database, "SELECT payload FROM audit_snapshots WHERE audit_id='a1'")
    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(CorruptSnapshotError, match="sumę kontrolną"),
    ):
        repository.get("a1")
    assert any("a1" in record.getMessage() for record in caplog.records)
    summaries = {item.audit_id: item for item in repository.list()}
    assert set(summaries) == {"a0", "a1", "a2"}
    assert summaries["a1"].corrupt and not summaries["a0"].corrupt
    assert sorted(item.audit_id for item in repository.list_audits()) == ["a0", "a2"]
    # Rekord i jego payload pozostają nietknięte; oznaczenie przetrwa ponowne otwarcie bazy.
    assert scalar(database, "SELECT COUNT(*) FROM audit_snapshots") == 3
    assert scalar(database, "SELECT payload FROM audit_snapshots WHERE audit_id='a1'") == payload
    reopened = HistoryRepository(database)
    assert {item.audit_id for item in reopened.list() if item.corrupt} == {"a1"}


def test_snapshot_with_valid_checksum_but_broken_format_is_corrupt(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="zly"))
    break_format(repository.database, "zly")
    with pytest.raises(CorruptSnapshotError, match="uszkodzony"):
        repository.get("zly")
    assert [item.corrupt for item in repository.list()] == [True]
    assert repository.list_audits() == ()


def test_dashboard_contract_never_raises_on_corrupt_records(tmp_path: Path) -> None:
    repository = history_with_corrupt(tmp_path)
    break_format(repository.database, "a2")
    # Lista nie czyta payloadu – nieotwarte rekordy nadal mają poprawne metadane.
    audits = {item.audit_id for item in repository.list_audits()}
    assert audits == {"a0", "a1", "a2"}
    for audit_id in ("a1", "a2"):
        with pytest.raises(CorruptSnapshotError):
            repository.get(audit_id)
    assert {item.audit_id for item in repository.list_audits()} == {"a0"}


def test_record_with_broken_metadata_is_skipped_with_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repository = history_with_corrupt(tmp_path)
    execute(
        repository.database,
        "UPDATE audit_metadata SET categories_json='{zly' WHERE audit_id='a2'",
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        listed = {item.audit_id for item in repository.list()}
        audits = {item.audit_id for item in repository.list_audits()}
    assert listed == {"a0", "a1"} and audits == {"a0", "a1"}
    assert any("a2" in record.getMessage() for record in caplog.records)
    assert scalar(repository.database, "SELECT COUNT(*) FROM audit_snapshots") == 3


def test_previous_skips_corrupt_snapshot(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    first, middle, last = (dated(name, day) for name, day in (("a", 0), ("b", 1), ("c", 2)))
    for item in (first, middle, last):
        repository.save(item)
    break_checksum(repository.database, "b")
    assert repository.previous("c") == first


# --- start aplikacji z uszkodzoną historią ------------------------------------------------------


@contextmanager
def main_window(
    qapp: QApplication, tmp_path: Path, repository: HistoryRepository
) -> Generator[MainWindow, None, None]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings, repository=repository, history_repository=repository)
    try:
        window.show()
        qapp.processEvents()
        yield window
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_main_window_and_dashboard_start_with_corrupt_history(
    qapp: QApplication, tmp_path: Path
) -> None:
    repository = history_with_corrupt(tmp_path)
    with pytest.raises(CorruptSnapshotError):
        repository.get("a1")
    with main_window(qapp, tmp_path, repository) as window:
        window.navigate_to("dashboard")
        qapp.processEvents()
        window.navigate_to("history")
        qapp.processEvents()
        view = window.view("history")
        assert isinstance(view, HistoryView)
        assert view.model.rowCount() == 3
        row = view.model.row_of("a1")
        text = view.model.data(view.model.index(row, AuditTableModel.TARGET))
        assert isinstance(text, str) and "zapis uszkodzony" in text
        healthy = view.model.data(view.model.index(view.model.row_of("a0"), 0))
        assert isinstance(healthy, str) and "uszkodzony" not in healthy


def test_dashboard_logs_history_error_instead_of_blocking_start(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot())

    def failing() -> tuple[()]:
        raise HistoryDatabaseError("Błąd bazy historii: test")

    monkeypatch.setattr(repository, "list_audits", failing)
    with (
        caplog.at_level(logging.ERROR, logger="audyt_stron.ui.views.dashboard"),
        main_window(qapp, tmp_path, repository) as window,
    ):
        window.navigate_to("dashboard")
        qapp.processEvents()
    assert any("Dashboard" in record.getMessage() for record in caplog.records)


# --- migracja bazy 1.5.0 ----------------------------------------------------------------------


def insert_1_5_0(connection: sqlite3.Connection, item: AuditSnapshot, checksum: str = "") -> None:
    payload = snapshot_json(item)
    placeholders = ", ".join("?" * 19)
    connection.execute(
        f"INSERT INTO audit_snapshots VALUES ({placeholders})",
        (
            item.audit_id,
            item.created_at.isoformat(),
            item.finished_at.isoformat(),
            item.target,
            item.site_name,
            item.domain,
            item.audit_kind,
            item.overall_score,
            item.priority_count("p1"),
            item.priority_count("p2"),
            len(item.quick_wins),
            item.analysed_pages,
            item.duration_s,
            item.app_version,
            item.status.value,
            item.schema_version,
            item.snapshot_version,
            payload,
            checksum or snapshot_checksum(payload),
        ),
    )


def test_migration_from_1_5_0_backfills_metadata_and_keeps_backup(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    database = tmp_path / "history.sqlite3"
    html = snapshot(audit_id="html")
    site = replace(dated("site", 1), domain="example.com", site_name="example.com")
    connection = sqlite3.connect(database)
    connection.executescript(SCHEMA_1_5_0)
    insert_1_5_0(connection, html)
    insert_1_5_0(connection, site)
    insert_1_5_0(connection, dated("zly", 2), checksum="uszkodzona")
    connection.commit()
    connection.close()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        repository = HistoryRepository(database)
    assert repository.schema_version == DATABASE_SCHEMA_VERSION
    assert list(tmp_path.glob("history.v1.*.backup")), "brak kopii bazy sprzed migracji"
    assert any("zly" in record.getMessage() for record in caplog.records)
    summaries = {item.audit_id: item for item in repository.list()}
    assert set(summaries) == {"html", "site", "zly"}
    assert summaries["zly"].corrupt and not summaries["html"].corrupt
    assert summaries["html"].categories == html.categories
    assert summaries["html"].findings_count == len(html.findings)
    assert summaries["site"].group_key == "example.com"
    assert summaries["html"].group_key == html.site_name and not summaries["html"].has_domain
    assert {item.audit_id for item in repository.list_audits()} == {"html", "site"}
    assert repository.get("html") == html and repository.get("site") == site


# --- lista bez payloadu i skalowanie ----------------------------------------------------------


def test_listing_never_reads_or_parses_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="a"))
    repository.save(replace(dated("b", 1), domain="example.com", site_name="example.com"))
    statements: list[str] = []
    original = HistoryRepository._connect

    @contextmanager
    def traced(self: HistoryRepository) -> Generator[sqlite3.Connection, None, None]:
        with original(self) as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    def forbidden(_payload: str) -> AuditSnapshot:
        raise AssertionError("lista historii nie może deserializować payloadu")

    monkeypatch.setattr(HistoryRepository, "_connect", traced)
    monkeypatch.setattr(repository_module, "snapshot_from_json", forbidden)
    assert len(repository.list()) == 2
    assert len(repository.list(HistoryFilters(domain="example.com", sort_by="domain"))) == 1
    assert len(repository.list_audits()) == 2
    assert set(repository.domains()) == {"example.com", snapshot().site_name}
    assert repository.count_group("example.com") == 1
    assert statements and not any("payload" in sql for sql in statements)
    with pytest.raises(AssertionError, match="deserializować"):
        repository.get("a")  # kontrola: otwarcie audytu faktycznie czyta payload


def test_listing_time_does_not_depend_on_payload_size(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    # ~1,6 MB danych źródłowych na rekord, w strukturze zbliżonej do realnych wyników reguł.
    source: dict[str, JsonValue] = {
        "pages": [
            {"url": f"https://example.com/{index}", "status": 200, "results": ["x" * 60] * 4}
            for index in range(5000)
        ]
    }
    base = replace(snapshot(), source_data=source)
    for index in range(20):
        repository.save(replace(base, audit_id=f"a{index}"))
    started = time.perf_counter()
    assert len(repository.list()) == 20
    listed = time.perf_counter() - started
    started = time.perf_counter()
    assert len(repository.list_audits()) == 20
    dashboard = time.perf_counter() - started
    started = time.perf_counter()
    assert repository.get("a7") is not None
    opened = time.perf_counter() - started
    # Przed poprawką (1.5.0) obie listy deserializowały wszystkie payloady (sekundy).
    assert listed < 0.25 and dashboard < 0.25, (listed, dashboard)
    assert opened < 2.0, opened


# --- grupy historii bez domeny (audyty HTML) ----------------------------------------------------


def test_html_source_group_can_be_counted_and_deleted(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="a", target="firma.html"))
    repository.save(snapshot(audit_id="b", target="firma.html", offset=1))
    repository.save(snapshot(audit_id="other", target="inny.html"))
    repository.save(replace(dated("site", 2), domain="example.com", site_name="example.com"))
    group = {item.audit_id: item for item in repository.list()}["a"]
    assert group.domain == "" and not group.has_domain and group.group_key == "firma.html"
    assert "firma.html" in repository.domains()
    assert repository.count_group("firma.html") == 2
    assert repository.delete_group("") == 0
    assert repository.delete_group("firma.html") == 2
    assert {item.audit_id for item in repository.list()} == {"other", "site"}
    # Metadane usuniętych audytów znikają razem z nimi (ON DELETE CASCADE).
    assert scalar(repository.database, "SELECT COUNT(*) FROM audit_metadata") == 2
    assert repository.delete_domain("example.com") == 1


@pytest.fixture
def history_view(
    qapp: QApplication, tmp_path: Path
) -> Iterator[tuple[HistoryView, HistoryRepository]]:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="a", target="firma.html"))
    repository.save(snapshot(audit_id="b", target="firma.html", offset=1))
    repository.save(snapshot(audit_id="other", target="inny.html"))
    repository.save(replace(dated("site", 3), domain="example.com", site_name="example.com"))
    with main_window(qapp, tmp_path, repository) as window:
        window.navigate_to("history")
        qapp.processEvents()
        view = window.view("history")
        assert isinstance(view, HistoryView)
        yield view, repository


def test_history_view_deletes_html_source_group_after_confirmation(
    history_view: tuple[HistoryView, HistoryRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    view, repository = history_view
    questions: list[tuple[str, str]] = []

    def confirm(_parent: object, title: str, text: str, *args: object) -> object:
        questions.append((title, text))
        return QMessageBox.StandardButton.Yes

    view.select_audit("site")
    assert view.delete_domain_button.text() == "Usuń historię witryny"
    view.select_audit("a")
    assert view.delete_domain_button.text() == "Usuń historię źródła"
    monkeypatch.setattr(QMessageBox, "question", confirm)
    view.delete_selected_domain()
    assert {item.audit_id for item in repository.list()} == {"other", "site"}
    assert view.model.rowCount() == 2
    title, text = questions[0]
    assert title == "Usuń historię źródła"
    assert "firma.html" in text and "2 audyty" in text and "domeny" not in text


def test_history_view_keeps_html_group_when_deletion_is_cancelled(
    history_view: tuple[HistoryView, HistoryRepository], monkeypatch: pytest.MonkeyPatch
) -> None:
    view, repository = history_view
    view.select_audit("a")
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No
    )
    view.delete_selected_domain()
    assert len(repository.list()) == 4
