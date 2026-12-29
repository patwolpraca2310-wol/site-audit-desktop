"""Etap 24: domknięcie ukończonego audytu – snapshot i zapis w historii poza wątkiem GUI.

Snapshot dużej witryny to kilka–kilkadziesiąt MB JSON (pełne drzewo wyników w ``source_data``),
więc jego utworzenie i zapis trwały w wątku GUI od kilkuset ms (50 stron) do kilku sekund
(500 stron). ``complete_audit`` wykonuje tę samą pracę co wcześniej ``MainWindow`` – w wątku
roboczym audytu. Zasady się nie zmieniają: zapisywany jest tylko pełny, udany audyt (wynik
częściowy dostaje status ``CANCELLED`` i trafia wyłącznie do raportu bieżącej sesji), zapis jest
transakcją SQLite, a błąd snapshotu albo bazy nie przerywa pracy aplikacji.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import AuditSnapshot, SnapshotStatus
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.models import AuditRequest

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CompletedAudit:
    """Wynik domknięcia: snapshot (``None`` – nie udało się go utworzyć) i stan zapisu."""

    snapshot: AuditSnapshot | None
    partial: bool = False
    saved: bool = False
    save_error: str = ""


def complete_audit(
    request: AuditRequest,
    result: PageAudit | SiteAudit,
    history: HistoryRepository | None,
) -> CompletedAudit:
    """Tworzy snapshot ukończonego audytu i – dla pełnego wyniku – zapisuje go w historii."""
    try:
        snapshot = create_snapshot(request, result)
    except HistoryError:
        log.exception("Nie udało się utworzyć snapshotu ukończonego audytu")
        return CompletedAudit(None)
    partial = isinstance(result, SiteAudit) and result.cancelled
    if partial:
        return CompletedAudit(replace(snapshot, status=SnapshotStatus.CANCELLED), partial=True)
    if history is None:
        return CompletedAudit(snapshot)
    try:
        history.save(snapshot)
    except HistoryError as exc:
        log.exception("Nie udało się zapisać audytu w historii")
        return CompletedAudit(snapshot, save_error=str(exc))
    return CompletedAudit(snapshot, saved=True)


def completion_step(history: HistoryRepository | None) -> Callable[[AuditRequest, object], object]:
    """Krok ``finalize`` dla wątku roboczego audytu – trzyma tylko repozytorium historii."""

    def step(request: AuditRequest, result: object) -> object:
        if not isinstance(result, PageAudit | SiteAudit):
            return None
        return complete_audit(request, result, history)

    return step
