"""Etapy 23–24: historia pod obciążeniem – 1000 rekordów, równoczesne zapisy z dwóch wątków,
przerwanie procesu w trakcie zapisu (zamknięcie aplikacji) i stare snapshoty bez AI.

Snapshoty są syntetyczne (kopie małego audytu HTML z innym identyfikatorem i domeną) – liczy się
liczba rekordów, nie rozmiar audytu. Limity czasu są szerokie (zależą od sprzętu); pomiary
referencyjne są w PROJECT_NOTES (Etap 24).
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from tests.test_history import snapshot

from audyt_stron.core.ai.storage import load_record
from audyt_stron.core.history.models import HistoryFilters
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.reporting import build_report

ROOT = Path(__file__).resolve().parents[1]


def fill(repository: HistoryRepository, count: int, prefix: str = "a") -> None:
    base = snapshot()
    for index in range(count):
        domain = f"firma{index % 25}.example"
        repository.save(
            replace(
                base,
                audit_id=f"{prefix}{index:05d}",
                domain=domain,
                site_name=domain,
                finished_at=base.finished_at + timedelta(minutes=index),
            )
        )


def test_thousand_records_list_filter_dashboard_and_delete(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    fill(repository, 1000)
    timings = {}
    for name, action in (
        ("list", lambda: repository.list()),
        ("dashboard", lambda: repository.list_audits()),
        ("filter", lambda: repository.list(HistoryFilters(domain="firma7.example"))),
        ("search", lambda: repository.list(HistoryFilters(search="firma1"))),
        ("domains", lambda: repository.domains()),
        ("previous", lambda: repository.previous("a00999")),
        ("get", lambda: repository.get("a00500")),
    ):
        started = time.perf_counter()
        action()
        timings[name] = time.perf_counter() - started
    assert len(repository.list()) == 1000 and len(repository.domains()) == 25
    assert len(repository.list(HistoryFilters(domain="firma7.example"))) == 40
    assert all(value < 2.0 for value in timings.values()), timings
    assert repository.delete_group("firma3.example") == 40
    assert len(repository.list()) == 960 and repository.integrity_check()


def test_concurrent_saves_from_worker_and_gui_threads(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    errors: list[BaseException] = []

    def writer(prefix: str) -> None:
        try:
            fill(repository, 40, prefix)
        except BaseException as error:  # noqa: BLE001 – błąd trafia do asercji testu
            errors.append(error)

    threads = [threading.Thread(target=writer, args=(prefix,)) for prefix in ("w", "g")]
    for thread in threads:
        thread.start()
    while any(thread.is_alive() for thread in threads):
        repository.list()  # odczyty listy w trakcie zapisów (jak widok Historia)
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(repository.list()) == 80 and repository.integrity_check()


def test_killed_process_during_saves_leaves_consistent_database(tmp_path: Path) -> None:
    """Zamknięcie aplikacji (zabicie procesu) w trakcie zapisów nie uszkadza historii."""
    database = tmp_path / "history.sqlite3"
    script = textwrap.dedent(
        f"""
        import sys
        from dataclasses import replace
        sys.path.insert(0, {str(ROOT)!r})
        sys.path.insert(0, {str(ROOT / "src")!r})
        from tests.report_fixtures import site_snapshot
        from audyt_stron.core.history.repository import HistoryRepository
        repository = HistoryRepository(__import__("pathlib").Path({str(database)!r}))
        base = site_snapshot(10)
        print("start", flush=True)
        for index in range(1000):
            repository.save(replace(base, audit_id=f"k{{index:04d}}"))
        """
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == b"start"
        time.sleep(1.5)  # kilka zapisów zakończonych, kolejny w toku
    finally:
        process.kill()
        process.wait(10)
        if process.stdout is not None:
            process.stdout.close()
    repository = HistoryRepository(database)
    assert repository.integrity_check()
    summaries = repository.list()
    assert summaries, "żaden zapis nie zdążył się zakończyć"
    for item in summaries:
        assert not item.corrupt
        assert repository.get(item.audit_id) is not None  # każdy zapisany rekord jest pełny


def test_old_snapshots_without_ai_open_and_report(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    fill(repository, 3)
    for item in repository.list():
        loaded = repository.get(item.audit_id)
        assert loaded is not None and load_record(repository, item.audit_id) is None
        document = build_report(loaded)
        assert document.ai is None and document.overall_score == item.overall_score
