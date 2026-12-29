"""Pamięć podręczna kosztownych wyników w obrębie JEDNEGO audytu (bez cache globalnego).

Przechowuje pomiary Lighthouse i PageSpeed (adres + tryb) oraz wyniki analizy renderowanej
strony (axe-core, pomiar zasobów) – np. strona wyrenderowana już przez BrowserFetcher w trakcie
crawlera nie jest renderowana drugi raz, a adres, który przekierowuje do już zmierzonej strony,
nie jest mierzony ponownie. Obiekt jest bezpieczny wątkowo.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, replace

from audyt_stron.core.a11y.models import AccessibilityResult
from audyt_stron.core.net.urls import normalize_url
from audyt_stron.core.perf.models import BrowserSnapshot, FormFactor, LabRun, PageSpeedResult
from audyt_stron.core.ux.models import BrowserUxFacts


@dataclass(frozen=True)
class RenderedData:
    accessibility: AccessibilityResult | None = None
    snapshot: BrowserSnapshot | None = None
    ux: BrowserUxFacts | None = None


def cache_key(url: str) -> str:
    return normalize_url(url)


class LabCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lab: dict[tuple[str, FormFactor], LabRun] = {}
        self._pagespeed: dict[tuple[str, FormFactor], PageSpeedResult] = {}
        self._rendered: dict[str, RenderedData] = {}
        self.hits = 0

    def get_lab(self, url: str, mode: FormFactor) -> LabRun | None:
        with self._lock:
            run = self._lab.get((cache_key(url), mode))
            self.hits += run is not None
            return run

    def put_lab(self, urls: Iterable[str], mode: FormFactor, run: LabRun) -> None:
        with self._lock:
            for url in urls:
                if url:
                    self._lab[(cache_key(url), mode)] = run

    def get_pagespeed(self, url: str, mode: FormFactor) -> PageSpeedResult | None:
        with self._lock:
            result = self._pagespeed.get((cache_key(url), mode))
            self.hits += result is not None
            return result

    def put_pagespeed(self, urls: Iterable[str], mode: FormFactor, result: PageSpeedResult) -> None:
        with self._lock:
            for url in urls:
                if url:
                    self._pagespeed[(cache_key(url), mode)] = result

    def get_rendered(self, url: str) -> RenderedData | None:
        with self._lock:
            data = self._rendered.get(cache_key(url))
            self.hits += data is not None
            return data

    def put_rendered(
        self,
        urls: Iterable[str],
        *,
        accessibility: AccessibilityResult | None = None,
        snapshot: BrowserSnapshot | None = None,
        ux: BrowserUxFacts | None = None,
    ) -> None:
        """Zapisuje wyniki renderowania (częściowe wyniki są łączone z już zapisanymi)."""
        with self._lock:
            for url in urls:
                if not url:
                    continue
                key = cache_key(url)
                current = self._rendered.get(key, RenderedData())
                if accessibility is not None:
                    current = replace(current, accessibility=accessibility)
                if snapshot is not None:
                    current = replace(current, snapshot=snapshot)
                if ux is not None:
                    current = replace(current, ux=ux)
                self._rendered[key] = current
