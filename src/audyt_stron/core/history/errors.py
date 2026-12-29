"""Jawne błędy warstwy historii."""


class HistoryError(RuntimeError):
    """Bazowy błąd historii możliwy do pokazania użytkownikowi."""


class HistoryDatabaseError(HistoryError):
    """Błąd otwarcia, migracji lub transakcji SQLite."""


class SnapshotValidationError(HistoryError):
    """Snapshot albo importowany JSON ma nieobsługiwany format."""


class CorruptSnapshotError(HistoryError):
    """Jeden rekord ma uszkodzony payload; pozostałe rekordy pozostają dostępne."""
