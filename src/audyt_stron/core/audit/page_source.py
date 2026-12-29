"""Pobrany kod strony – tylko w pamięci bieżącej sesji (wersja 2.8.0).

Kod HTML z serwera i (gdy użyto przeglądarki) kod po wyrenderowaniu JavaScript są potrzebne do
podglądu „Kod strony” i do „Pobierz kod” w trybie ręcznym. Nie są częścią ``PageAudit`` – ten
trafia do snapshotu historii, a kod strony ze względu na prywatność i rozmiar bazy nie może
być zapisywany. Magazyn ma wspólny limit znaków: przy audycie dużej witryny najstarsze strony
są usuwane, więc pamięć nie rośnie bez końca.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass

from audyt_stron.core.audit.models import PageAudit, Redirect
from audyt_stron.core.net.models import FetchMethod

#: Łączny limit znaków kodu stron trzymanych w pamięci (HTML z serwera + po renderowaniu).
DEFAULT_BUDGET_CHARS = 32 * 1024 * 1024


@dataclass(frozen=True)
class PageSource:
    """Kod strony i dane jego pobrania (adresy, status, przekierowania, czasy)."""

    requested_url: str
    final_url: str
    status: int
    content_type: str
    encoding: str
    server_html: str
    server_bytes: int
    http_ms: int
    redirects: tuple[Redirect, ...] = ()
    rendered_html: str | None = None
    rendered_url: str = ""
    render_ms: int | None = None
    render_mode: str = ""  # RenderMode.value albo "" (pobranie bez trybu audytu)
    method: str = FetchMethod.HTTP.value  # źródło treści analizowanej przez audyt
    note: str = ""  # np. dlaczego renderowanie nie było możliwe

    @property
    def rendered(self) -> bool:
        return self.rendered_html is not None

    @property
    def size_chars(self) -> int:
        return len(self.server_html) + len(self.rendered_html or "")

    @property
    def html(self) -> str:
        """Kod analizowany przez audyt: po wyrenderowaniu, jeśli był renderowany."""
        return self.rendered_html if self.rendered_html is not None else self.server_html


def source_key(audit: PageAudit) -> tuple[str, str]:
    """Klucz strony: adres i chwila analizy (stałe także po ``dataclasses.replace``)."""
    return audit.source, audit.started_at.isoformat()


class PageSourceStore:
    """Kod ostatnio pobranych stron (LRU z limitem znaków), bezpieczny dla wątków."""

    def __init__(self, budget_chars: int = DEFAULT_BUDGET_CHARS) -> None:
        self.budget_chars = budget_chars
        self._items: OrderedDict[tuple[str, str], PageSource] = OrderedDict()
        self._used = 0
        self._lock = threading.Lock()

    def remember(self, audit: PageAudit, source: PageSource) -> bool:
        """Zapamiętuje kod strony; ``False`` – pojedyncza strona przekracza cały limit."""
        cost = source.size_chars
        if cost > self.budget_chars:
            return False
        key = source_key(audit)
        with self._lock:
            previous = self._items.pop(key, None)
            if previous is not None:
                self._used -= previous.size_chars
            self._items[key] = source
            self._used += cost
            while self._used > self.budget_chars and self._items:
                _key, removed = self._items.popitem(last=False)
                self._used -= removed.size_chars
        return True

    def get(self, audit: PageAudit) -> PageSource | None:
        with self._lock:
            key = source_key(audit)
            source = self._items.get(key)
            if source is not None:
                self._items.move_to_end(key)
            return source

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._used = 0

    @property
    def used_chars(self) -> int:
        return self._used

    def __len__(self) -> int:
        return len(self._items)


#: Magazyn aplikacji (jeden na proces – kod istnieje tylko w bieżącej sesji).
PAGE_SOURCES = PageSourceStore()
