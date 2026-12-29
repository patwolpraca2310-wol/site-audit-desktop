"""Kontrolowane limity narzutu historii i comparison, bez prawdziwych audytów sieciowych."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from time import perf_counter

from tests.test_comparison import finding, page, snapshot

from audyt_stron.core.comparison import compare_snapshots
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import snapshot_json


def test_serialization_write_read_and_list_100_are_lightweight(tmp_path: Path) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    base = snapshot("base", findings=tuple(finding(f"rule.{index}") for index in range(20)))
    started = perf_counter()
    payload = snapshot_json(base)
    serialization_s = perf_counter() - started
    started = perf_counter()
    for index in range(100):
        repository.save(replace(base, audit_id=f"audit-{index:03d}"))
    write_s = perf_counter() - started
    started = perf_counter()
    restored = repository.get("audit-050")
    read_s = perf_counter() - started
    started = perf_counter()
    rows = repository.list()
    list_s = perf_counter() - started
    assert payload and restored is not None and len(rows) == 100
    assert serialization_s < 1.0 and write_s < 10.0 and read_s < 1.0 and list_s < 3.0


def test_large_snapshot_comparison_is_linear_and_fast() -> None:
    pages_before = tuple(page(f"https://example.com/{index}", score=70) for index in range(1000))
    pages_after = tuple(page(f"https://example.com/{index}", score=75) for index in range(1000))
    issues_before = tuple(finding(f"rule.{index}", occurrences=10) for index in range(500))
    issues_after = tuple(finding(f"rule.{index}", occurrences=5) for index in range(500))
    before = snapshot("a", findings=issues_before, pages=pages_before)
    after = snapshot("b", findings=issues_after, pages=pages_after)
    started = perf_counter()
    result = compare_snapshots(before, after)
    elapsed_s = perf_counter() - started
    assert len(result.findings) == 500 and len(result.pages) == 1000
    assert all(item.state.value == "improved" for item in result.findings)
    assert elapsed_s < 3.0
