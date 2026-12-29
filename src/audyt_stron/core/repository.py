"""Źródło danych o audytach, z którego korzysta interfejs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from audyt_stron.core.models import AuditSummary


class AuditRepository(Protocol):
    """Dostęp do zapisanych audytów.

    Etap 2 używa danych demonstracyjnych (``DemoAuditRepository``); kolejne etapy dostarczą
    implementację z prawdziwymi wynikami bez zmian w interfejsie.
    """

    def list_audits(self) -> Sequence[AuditSummary]:
        """Zwraca audyty od najnowszego."""
        ...
