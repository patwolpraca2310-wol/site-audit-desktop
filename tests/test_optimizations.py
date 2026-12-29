"""Etap 24: zabezpieczenia optymalizacji – wynik funkcjonalny identyczny jak przed zmianą.

* szybka konwersja snapshotu (``_plain``) daje bajt w bajt ten sam JSON co implementacja z wersji
  2.2.0 (wierna kopia poniżej) – także dla typów spoza szybkich ścieżek (Enum, podklasy ``str`` i
  ``int``, ``datetime``, zbiory, mapowania tylko do odczytu, klucze niebędące tekstem),
* snapshot i zapis w historii powstają w wątku roboczym audytu (``AuditRunner.finalize``), a nie
  w wątku GUI; zasady zapisu (tylko pełny audyt) i obsługa błędów się nie zmieniły.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import datetime, timezone
from enum import Enum, IntEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import comparison_pair, page_snapshot, site_routes, site_snapshot
from tests.test_crawler import crawl

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.history import serialization
from audyt_stron.core.history.completion import CompletedAudit, complete_audit
from audyt_stron.core.history.errors import HistoryDatabaseError, HistoryError
from audyt_stron.core.history.models import SnapshotStatus
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.core.runner import AuditOutcome
from audyt_stron.ui.audit_runner import AuditRunner
from audyt_stron.ui.main_window import MainWindow

ALL = tuple(AuditCategory)
HTML = "<!DOCTYPE html><html lang='pl'><head><title>Test</title></head><body><h1>A</h1></body>"


def reference_plain(value: Any) -> Any:
    """Implementacja ``_plain`` z wersji 2.2.0 (przed Etapem 24) – wzorzec porównania."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: reference_plain(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {
            str(key.value if isinstance(key, Enum) else key): reference_plain(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple | list | set | frozenset):
        return [reference_plain(item) for item in value]
    return str(value)


def reference_json(snapshot: Any) -> str:
    data = reference_plain(snapshot)
    data["status"] = snapshot.status.value
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Color(Enum):
    RED = "czerwony"


class Level(IntEnum):
    HIGH = 3


class Tag(str):
    pass


@dataclass(frozen=True)
class Inner:
    when: datetime
    level: Level
    tags: frozenset[str]


@dataclass(frozen=True)
class Outer:
    name: Tag
    color: Color
    inner: Inner
    mapping: Mapping[Any, Any]
    items: tuple[Any, ...]
    other: object


@pytest.mark.parametrize("name", ["page", "site", "site50", "comparison_after"])
def test_snapshot_json_is_byte_identical_to_previous_implementation(name: str) -> None:
    snapshot = {
        "page": page_snapshot,
        "site": site_snapshot,
        "site50": lambda: site_snapshot(50),
        "comparison_after": lambda: comparison_pair()[1],
    }[name]()
    assert serialization.snapshot_json(snapshot) == reference_json(snapshot)


def test_fast_conversion_matches_reference_for_unusual_types() -> None:
    moment = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)
    value = Outer(
        name=Tag("etykieta"),
        color=Color.RED,
        inner=Inner(moment, Level.HIGH, frozenset({"a"})),
        mapping=MappingProxyType({Color.RED: [1, (2, 3)], 7: None, "x": {"y": Level.HIGH}}),
        items=(moment, Color.RED, {"z": 1.5}, [True, None]),
        other=Path("plik.txt"),
    )
    assert serialization._plain(value) == reference_plain(value)
    assert json.dumps(serialization._plain(value)) == json.dumps(reference_plain(value))
    site, _http = crawl(site_routes(6), "https://example.com/", check_resources=False, max_pages=8)
    audit = with_site_assessment(site)
    assert json.dumps(serialization._plain(audit), sort_keys=True) == json.dumps(
        reference_plain(audit), sort_keys=True
    )


def test_serialized_snapshot_round_trips() -> None:
    snapshot = site_snapshot()
    restored = serialization.snapshot_from_json(serialization.snapshot_json(snapshot))
    assert restored == snapshot


# --- domknięcie audytu poza wątkiem GUI ---------------------------------------------------------


def page_audit() -> Any:
    return with_page_assessment(AuditEngine().analyze_html(HTML, source="test.html"))


def test_complete_audit_saves_only_full_results(tmp_path: Path) -> None:
    history = HistoryRepository(tmp_path / "h.sqlite3")
    request = AuditRequest(AuditKind.HTML, HTML, ALL, source_name="test.html")
    done = complete_audit(request, page_audit(), history)
    assert done.saved and done.snapshot is not None and not done.partial
    assert history.get(done.snapshot.audit_id) == done.snapshot
    site, _http = crawl(site_routes(6), "https://example.com/", check_resources=False, max_pages=8)
    partial = replace(with_site_assessment(site), cancelled=True)
    site_request = AuditRequest(AuditKind.SITE, "https://example.com/", ALL)
    cancelled = complete_audit(site_request, partial, history)
    assert cancelled.partial and not cancelled.saved and cancelled.snapshot is not None
    assert cancelled.snapshot.status is SnapshotStatus.CANCELLED
    assert len(history.list()) == 1
    without_history = complete_audit(request, page_audit(), None)
    assert without_history.snapshot is not None
    assert not without_history.saved and not without_history.save_error


def test_complete_audit_reports_database_errors_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    history = HistoryRepository(tmp_path / "h.sqlite3")

    def broken(_snapshot: object) -> None:
        raise HistoryDatabaseError("Błąd bazy historii: dysk pełny")

    monkeypatch.setattr(history, "save", broken)
    request = AuditRequest(AuditKind.HTML, HTML, ALL)
    done = complete_audit(request, page_audit(), history)
    assert done.snapshot is not None and not done.saved
    assert "dysk pełny" in done.save_error


def test_complete_audit_handles_snapshot_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(*_args: object, **_kwargs: object) -> None:
        raise HistoryError("niepoprawny wynik")

    monkeypatch.setattr("audyt_stron.core.history.completion.create_snapshot", failing)
    done = complete_audit(AuditRequest(AuditKind.HTML, HTML, ALL), page_audit(), None)
    assert done == CompletedAudit(None)


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.01)


def test_runner_finalizes_in_worker_thread_and_hands_result_once(qapp: QApplication) -> None:
    threads: list[int] = []

    def finalize(request: AuditRequest, result: object) -> object:
        threads.append(threading.get_ident())
        return ("gotowe", request.target)

    runner = AuditRunner(finalize=finalize)
    finished: list[tuple[object, object]] = []
    runner.finished.connect(lambda request, result: finished.append((request, result)))
    request = AuditRequest(AuditKind.HTML, HTML, ALL)
    assert runner.start(request)
    wait_until(qapp, lambda: bool(finished) and runner.running_threads() == 0)
    assert threads and threads[0] != threading.get_ident()
    assert runner.take_prepared(AuditRequest(AuditKind.HTML, HTML, ALL)) is None  # inne zlecenie
    assert runner.take_prepared(request) == ("gotowe", HTML)
    assert runner.take_prepared(request) is None  # jednorazowo


def test_finalize_error_does_not_break_finished_audit(
    qapp: QApplication, caplog: pytest.LogCaptureFixture
) -> None:
    def finalize(_request: AuditRequest, _result: object) -> object:
        raise RuntimeError("awaria zapisu")

    runner = AuditRunner(finalize=finalize)
    finished: list[object] = []
    runner.finished.connect(lambda _request, result: finished.append(result))
    request = AuditRequest(AuditKind.HTML, HTML, ALL)
    with caplog.at_level("ERROR"):
        assert runner.start(request)
        wait_until(qapp, lambda: bool(finished) and runner.running_threads() == 0)
    assert finished and runner.take_prepared(request) is None
    assert "Nie udało się domknąć wyniku audytu" in caplog.text


def test_main_window_saves_history_in_audit_worker(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    history = HistoryRepository(tmp_path / "h.sqlite3")
    saved_in: list[int] = []
    original = history.save

    def recording(snapshot: Any) -> None:
        saved_in.append(threading.get_ident())
        original(snapshot)

    monkeypatch.setattr(history, "save", recording)
    window = MainWindow(
        QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat),
        repository=history,
        history_repository=history,
    )
    try:
        window.start_audit(AuditRequest(AuditKind.HTML, HTML, ALL, "worker.html"))
        wait_until(qapp, lambda: window.current_key == "page_result")
        assert len(saved_in) == 1 and saved_in[0] != threading.get_ident()
        assert len(history.list()) == 1
        source = window.current_report_source()
        assert source is not None and source.snapshot is not None
        assert history.get(source.snapshot.audit_id) == source.snapshot
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_custom_runner_without_finalize_keeps_previous_behaviour(
    qapp: QApplication, tmp_path: Path
) -> None:
    def audit(request: AuditRequest, **_kwargs: object) -> AuditOutcome:
        return page_audit()

    history = HistoryRepository(tmp_path / "h.sqlite3")
    runner = AuditRunner(audit=audit)
    window = MainWindow(
        QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat),
        runner=runner,
        repository=history,
        history_repository=history,
    )
    try:
        assert runner.finalize is not None  # okno dodaje krok domknięcia w wątku roboczym
        window.start_audit(AuditRequest(AuditKind.HTML, HTML, ALL, "own.html"))
        wait_until(qapp, lambda: window.current_key == "page_result")
        assert len(history.list()) == 1
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()
