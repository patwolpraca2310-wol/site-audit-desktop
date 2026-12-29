"""Wartości użytkownika trafiają do zapytań SQL historii wyłącznie jako parametry.

Zapytania w ``HistoryRepository`` składają się ze stałych modułu; Bandit zgłasza je jako B608
(fałszywie pozytywnie). Ten test sprawdza zachowanie: wrogie ciągi w filtrach, kluczu sortowania
i nazwach grup nie zmieniają zapytania, nie psują bazy i nie usuwają cudzych rekordów.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.test_history import snapshot

from audyt_stron.core.history.models import HistoryFilters
from audyt_stron.core.history.repository import HistoryRepository

HOSTILE = (
    "x'; DROP TABLE audit_snapshots; --",
    '" OR 1=1 --',
    "%' UNION SELECT payload FROM audit_snapshots --",
    "a\x00b",
)


@pytest.fixture
def repository(tmp_path: Path) -> HistoryRepository:
    repo = HistoryRepository(tmp_path / "history.sqlite3")
    repo.save(replace(snapshot(audit_id="a", offset=0), domain="example.com"))
    repo.save(replace(snapshot(audit_id="b", offset=1), domain="other.example"))
    return repo


@pytest.mark.parametrize("hostile", HOSTILE)
def test_filters_and_sort_key_are_only_parameters(
    repository: HistoryRepository, hostile: str
) -> None:
    assert repository.list(HistoryFilters(search=hostile)) == ()
    assert repository.list(HistoryFilters(domain=hostile)) == ()
    assert repository.list(HistoryFilters(audit_kind=hostile)) == ()
    # Nieznany klucz sortowania wraca do sortowania po dacie (słownik o stałych kluczach).
    ordered = repository.list(HistoryFilters(sort_by=hostile))
    assert [item.audit_id for item in ordered] == ["b", "a"]
    assert len(repository.list()) == 2 and repository.integrity_check()


@pytest.mark.parametrize("hostile", HOSTILE)
def test_hostile_group_keys_do_not_touch_other_records(tmp_path: Path, hostile: str) -> None:
    repo = HistoryRepository(tmp_path / "history.sqlite3")
    repo.save(replace(snapshot(audit_id="victim", offset=0), domain="example.com"))
    repo.save(replace(snapshot(audit_id="hostile", offset=1), domain=hostile))
    assert hostile in repo.domains()
    assert repo.count_group(hostile) == 1
    assert repo.count_group("example.com") == 1
    assert repo.previous("hostile") is None
    assert repo.delete_group(hostile) == 1
    assert [item.audit_id for item in repo.list()] == ["victim"]
    assert repo.integrity_check()
