"""Kontrolowane anulowanie długich operacji (pobieranie, crawler) z innego wątku."""

from __future__ import annotations

import threading


class AuditCancelled(Exception):
    """Operację przerwał użytkownik."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise AuditCancelled()

    def wait(self, seconds: float) -> bool:
        """Czeka (np. przerwa między żądaniami); zwraca True, jeśli anulowano w trakcie."""
        return self._event.wait(seconds)
