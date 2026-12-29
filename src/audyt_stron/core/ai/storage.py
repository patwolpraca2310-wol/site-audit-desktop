"""Etap 21: zapis i odczyt analiz AI w historii (tabela ``audit_ai``, schema v3).

Analiza jest przechowywana obok audytu, nie w nim: snapshot i jego suma kontrolna pozostają
niezmienione, a ponowienie analizy zastępuje wyłącznie rekord AI tego audytu i zakresu. Rekord nie
zawiera klucza API ani kontekstu wysłanego do modelu – tylko wybór AI, wynik, zużycie i status.
Uszkodzony lub nieobsługiwany zapis nie blokuje audytu ani raportu: jest pomijany z wpisem w
dzienniku (raport powstaje wtedy bez sekcji AI).
"""

from __future__ import annotations

import logging

from audyt_stron.core.ai.analysis import AUDIT_SCOPE, AIAnalysisRecord, comparison_scope
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.repository import HistoryRepository

log = logging.getLogger(__name__)


def save_record(repository: HistoryRepository, record: AIAnalysisRecord) -> None:
    """Zapisuje (zastępuje) analizę AI audytu; audyt musi już być w historii."""
    repository.save_ai(record.audit_id, record.scope, record.to_json())


def load_record(
    repository: HistoryRepository | None, audit_id: str, scope: str = AUDIT_SCOPE
) -> AIAnalysisRecord | None:
    """Zapisana analiza AI audytu (bez ponownego generowania) albo ``None``."""
    if repository is None or not audit_id:
        return None
    try:
        payload = repository.get_ai(audit_id, scope)
    except HistoryError as error:
        log.warning("Nie udało się odczytać analizy AI %s (%s): %s", audit_id, scope, error)
        return None
    if payload is None:
        return None
    try:
        record = AIAnalysisRecord.from_json(payload)
    except ValueError as error:
        log.warning("Pominięto zapis analizy AI %s (%s): %s", audit_id, scope, error)
        return None
    if record.audit_id != audit_id or record.scope != scope:
        log.warning("Zapis analizy AI %s (%s) opisuje inny audyt – pominięto", audit_id, scope)
        return None
    return record


def load_comparison_record(
    repository: HistoryRepository | None, before_id: str, after_id: str
) -> AIAnalysisRecord | None:
    """Analiza AI porównania BEFORE / AFTER (zapisana przy audycie AFTER)."""
    return load_record(repository, after_id, comparison_scope(before_id))
