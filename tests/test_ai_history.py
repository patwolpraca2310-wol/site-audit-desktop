"""Etap 21: analizy AI w historii – migracja v3 (tabela ``audit_ai``), zapis obok snapshotu,
zgodność wsteczna, uszkodzone zapisy i brak klucza w bazie."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from tests.ai_analysis_fakes import ready_record
from tests.ai_fakes import GEMINI_KEY
from tests.test_history import snapshot

from audyt_stron.core.ai.analysis import AUDIT_SCOPE, AIAnalysisStatus, comparison_scope
from audyt_stron.core.ai.storage import load_comparison_record, load_record, save_record
from audyt_stron.core.history.errors import SnapshotValidationError
from audyt_stron.core.history.models import DATABASE_SCHEMA_VERSION
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import snapshot_checksum, snapshot_json


def execute(database: Path, sql: str, *values: object) -> list[tuple[object, ...]]:
    """Jedno polecenie SQL z zamknięciem połączenia (bez blokady pliku na Windows)."""
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(sql, values).fetchall()
        connection.commit()
    return rows


def repository_with(tmp_path: Path, *audit_ids: str) -> HistoryRepository:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    for index, audit_id in enumerate(audit_ids):
        repository.save(snapshot(audit_id=audit_id, offset=index))
    return repository


def test_new_database_has_ai_table_and_schema_v3(tmp_path: Path) -> None:
    repository = repository_with(tmp_path)
    assert repository.schema_version == DATABASE_SCHEMA_VERSION == 4
    tables = {row[0] for row in execute(repository.database, "SELECT name FROM sqlite_master")}
    assert "audit_ai" in tables


def test_migration_from_v2_keeps_snapshots_and_creates_backup(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    original = snapshot(audit_id="stary")
    HistoryRepository(database).save(original)
    execute(database, "DROP TABLE audit_ai")  # stan bazy z wersji 2.0.0 (schema v2)
    execute(database, "PRAGMA user_version=2")
    repository = HistoryRepository(database)
    assert repository.schema_version == DATABASE_SCHEMA_VERSION
    assert list(tmp_path.glob("history.v2.*.backup")), "brak kopii bazy sprzed migracji"
    assert repository.get("stary") == original  # stary snapshot działa bez zmian
    assert load_record(repository, "stary") is None  # brak analizy = brak sekcji AI
    record = ready_record(original)
    save_record(repository, record)
    assert load_record(repository, "stary") == record


def test_save_replace_and_delete_ai_without_touching_snapshot(tmp_path: Path) -> None:
    repository = repository_with(tmp_path, "a1")
    stored = repository.get("a1")
    assert stored is not None
    checksum = snapshot_checksum(snapshot_json(stored))
    first = ready_record(stored)
    save_record(repository, first)
    second = replace(first, selection=ready_record(stored, provider_id="deepseek").selection)
    save_record(repository, second)  # ponowienie zastępuje analizę tego zakresu
    assert load_record(repository, "a1") == second
    assert repository.ai_scopes("a1") == (AUDIT_SCOPE,)
    after = repository.get("a1")
    assert after == stored and after is not None
    assert snapshot_checksum(snapshot_json(after)) == checksum
    assert repository.delete_ai("a1", AUDIT_SCOPE)
    assert load_record(repository, "a1") is None and not repository.delete_ai("a1", AUDIT_SCOPE)


def test_comparison_analysis_is_stored_with_after_audit(tmp_path: Path) -> None:
    repository = repository_with(tmp_path, "before", "after")
    after = repository.get("after")
    assert after is not None
    scope = comparison_scope("before")
    record = ready_record(after, scope=scope, comparison=True)
    save_record(repository, record)
    assert load_comparison_record(repository, "before", "after") == record
    assert load_record(repository, "after") is None  # analiza audytu to osobny zakres
    assert repository.ai_scopes("after") == (scope,)


def test_ai_for_unknown_audit_is_rejected_and_deleted_with_audit(tmp_path: Path) -> None:
    repository = repository_with(tmp_path, "a1")
    stored = repository.get("a1")
    assert stored is not None
    with pytest.raises(SnapshotValidationError):
        save_record(repository, replace(ready_record(stored), audit_id="brak"))
    save_record(repository, ready_record(stored))
    assert repository.delete("a1")
    assert execute(repository.database, "SELECT COUNT(*) FROM audit_ai") == [(0,)]


def test_corrupted_ai_record_is_skipped_not_fatal(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repository = repository_with(tmp_path, "a1", "a2")
    for audit_id in ("a1", "a2"):
        stored = repository.get(audit_id)
        assert stored is not None
        save_record(repository, ready_record(stored))
    execute(repository.database, "UPDATE audit_ai SET payload='{}' WHERE audit_id='a1'")
    execute(
        repository.database,
        "UPDATE audit_ai SET payload='nie-json', checksum=? WHERE audit_id='a2'",
        snapshot_checksum("nie-json"),
    )
    with caplog.at_level(logging.WARNING):
        assert load_record(repository, "a1") is None  # niezgodna suma kontrolna
        assert load_record(repository, "a2") is None  # poprawna suma, uszkodzony JSON
    assert "a1" in caplog.text and "a2" in caplog.text
    assert repository.get("a1") is not None and repository.get("a2") is not None


def test_database_never_contains_api_key(tmp_path: Path) -> None:
    repository = repository_with(tmp_path, "a1")
    stored = repository.get("a1")
    assert stored is not None
    save_record(repository, ready_record(stored))
    failed = replace(
        ready_record(stored),
        status=AIAnalysisStatus.FAILED,
        analysis=None,
        error_title="Klucz API jest nieprawidłowy",
        error_message="Gemini odrzucił zapisany klucz API.",
    )
    save_record(repository, failed)
    data = repository.database.read_bytes()
    assert GEMINI_KEY.encode() not in data and b"AIza" not in data and b"x-goog-api-key" not in data


def test_load_record_without_history_or_audit_id() -> None:
    assert load_record(None, "a1") is None
    assert load_record(None, "") is None
