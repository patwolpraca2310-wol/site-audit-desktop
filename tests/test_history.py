"""Etap 14: niezmienne snapshoty i repozytorium SQLite."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests.test_assessment import site_with

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.history.errors import (
    CorruptSnapshotError,
    HistoryDatabaseError,
    SnapshotValidationError,
)
from audyt_stron.core.history.models import (
    DATABASE_SCHEMA_VERSION,
    HISTORY_SCHEMA_VERSION,
    HistoryFilters,
)
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest

HTML = """<!doctype html><html lang="pl"><head><title>Oferta usług dla firm</title>
<meta name="description" content="Profesjonalne usługi i bezpośredni kontakt z zespołem.">
</head><body><nav><a href="/">Start</a><a href="/kontakt">Kontakt</a></nav><main>
<h1>Oferta usług</h1><p>Pomagamy firmom realizować projekty i osiągać cele biznesowe.</p>
<a href="/kontakt">Poproś o wycenę</a></main><footer><a href="tel:+48123456789">
Zadzwoń</a></footer></body></html>"""


def snapshot(*, audit_id: str = "audit-1", target: str = "fixture.html", offset: int = 0):
    audit = with_page_assessment(AuditEngine().analyze_html(HTML, source=target))
    request = AuditRequest(AuditKind.HTML, HTML, tuple(AuditCategory), source_name=target)
    return create_snapshot(
        request,
        audit,
        audit_id=audit_id,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=offset),
    )


def test_database_creation_and_first_migration(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    repository = HistoryRepository(database)
    # Schemat bazy (kolumny metadanych v2) jest wersjonowany osobno od rekordu snapshotu (v1).
    assert database.exists() and repository.schema_version == DATABASE_SCHEMA_VERSION
    assert snapshot().schema_version == HISTORY_SCHEMA_VERSION
    assert repository.integrity_check()


def test_existing_database_can_be_reopened(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    first = HistoryRepository(database)
    original = snapshot()
    first.save(original)
    second = HistoryRepository(database)
    assert second.get("audit-1") == original


def test_unknown_future_schema_is_rejected(tmp_path: Path) -> None:
    database = tmp_path / "future.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA user_version=99")
    connection.close()
    with pytest.raises(HistoryDatabaseError, match="nowszy schemat"):
        HistoryRepository(database)


def test_page_snapshot_round_trip_preserves_structured_data(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    original = snapshot()
    repository.save(original)
    restored = repository.get(original.audit_id)
    assert restored == original
    assert restored is not None
    assert restored.methodology["category_weights"]
    assert restored.source_data["results"]
    assert restored.pages[0].normalized_url


def test_site_snapshot_round_trip_keeps_pages_crawler_and_assessment(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    site = with_site_assessment(site_with((), pages=3))
    request = AuditRequest(AuditKind.SITE, site.start_url, tuple(AuditCategory))
    original = create_snapshot(request, site, audit_id="site-audit")
    repository.save(original)
    restored = repository.get("site-audit")
    assert restored == original
    assert restored is not None
    assert restored.audit_kind == "site" and len(restored.pages) == 3
    assert dict(restored.structure)["urls"] == 3


def test_snapshot_does_not_store_pagespeed_api_key() -> None:
    result = snapshot()
    assert "pagespeed_api_key" not in result.options


def test_multiple_audits_same_source_and_other_sources(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="a", target="same.html", offset=0))
    repository.save(snapshot(audit_id="b", target="same.html", offset=1))
    repository.save(snapshot(audit_id="c", target="other.html", offset=2))
    assert {item.audit_id for item in repository.list()} == {"a", "b", "c"}


def test_sort_search_kind_and_score_filters(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot(audit_id="old", target="alpha.html", offset=0))
    repository.save(snapshot(audit_id="new", target="beta.html", offset=1))
    assert [item.audit_id for item in repository.list()] == ["new", "old"]
    assert [item.audit_id for item in repository.list(HistoryFilters(search="ALPHA"))] == ["old"]
    assert len(repository.list(HistoryFilters(audit_kind="html"))) == 2
    assert not repository.list(HistoryFilters(minimum_score=101))
    assert [item.audit_id for item in repository.list(HistoryFilters(sort_by="score"))]


def test_delete_one_and_delete_domain(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    first = replace(snapshot(audit_id="a"), domain="example.com")
    second = replace(snapshot(audit_id="b"), domain="example.com")
    third = replace(snapshot(audit_id="c"), domain="other.example")
    for item in (first, second, third):
        repository.save(item)
    assert repository.delete("a") and repository.get("a") is None
    assert repository.delete_domain("example.com") == 1
    assert repository.get("c") == third


def test_previous_returns_direct_chronological_snapshot(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    base = replace(snapshot(audit_id="a"), domain="example.com")
    middle = replace(
        snapshot(audit_id="b"),
        domain="example.com",
        finished_at=base.finished_at + timedelta(days=1),
    )
    latest = replace(
        snapshot(audit_id="c"),
        domain="example.com",
        finished_at=base.finished_at + timedelta(days=2),
    )
    for item in (latest, base, middle):
        repository.save(item)
    assert repository.previous("c") == middle


def test_duplicate_id_rolls_back_without_damaging_original(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    original = snapshot()
    repository.save(original)
    with pytest.raises(HistoryDatabaseError):
        repository.save(replace(original, overall_score=1))
    assert repository.get(original.audit_id) == original
    assert len(repository.list()) == 1


def test_corrupt_record_isolated_from_list_and_fails_on_open(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot())
    connection = sqlite3.connect(repository.database)
    connection.execute("UPDATE audit_snapshots SET payload=? WHERE audit_id=?", ("{}", "audit-1"))
    connection.commit()
    connection.close()
    assert repository.list()[0].audit_id == "audit-1"
    with pytest.raises(CorruptSnapshotError, match="sumę kontrolną"):
        repository.get("audit-1")


def test_export_import_and_version_validation(tmp_path: Path) -> None:
    source = HistoryRepository(tmp_path / "source.sqlite3")
    original = snapshot()
    source.save(original)
    exported = tmp_path / "snapshot.json"
    source.export_json("audit-1", exported)
    target = HistoryRepository(tmp_path / "target.sqlite3")
    assert target.import_json(exported) == original
    envelope = json.loads(exported.read_text(encoding="utf-8"))
    envelope["schema_version"] = 99
    exported.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(SnapshotValidationError, match="wersja schematu"):
        target.import_json(exported)


def test_historical_score_and_methodology_are_never_recalculated(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    old = replace(
        snapshot(),
        overall_score=37,
        quality_label="Historyczna metoda",
        scoring_version="0.7",
        methodology={"category_weights": {"seo": 1.0}},
    )
    repository.save(old)
    restored = repository.get(old.audit_id)
    assert restored is not None
    assert (restored.overall_score, restored.scoring_version, restored.methodology) == (
        37,
        "0.7",
        {"category_weights": {"seo": 1.0}},
    )


def test_list_audits_keeps_existing_dashboard_contract(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(snapshot())
    item = repository.list_audits()[0]
    assert item.audit_id == "audit-1" and item.kind is AuditKind.HTML
