"""Obsługa robots.txt: pobranie, reguły Allow/Disallow i wskazane sitemapy.

Reguły dopasowuje ``robots_rules`` (RFC 9309 i praktyka Google: ``*``, ``$``, najdłuższa
pasująca reguła, przy remisie Allow). Niedostępny (4xx) robots.txt oznacza brak ograniczeń.
Błąd serwera albo sieci nie przerywa crawlera – wszystkie ścieżki są wtedy dozwolone,
a problem trafia do wyniku.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin

from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.crawl.robots_rules import RobotsDecision, RobotsRules
from audyt_stron.core.net.decoding import decode_html
from audyt_stron.core.net.models import FetchError, FetchResult
from audyt_stron.core.net.urls import origin

log = logging.getLogger(__name__)

ROBOTS_MAX_BYTES = 512 * 1024
ResourceFetch = Callable[[str, CancelToken | None], FetchResult]


@dataclass
class RobotsInfo:
    url: str
    found: bool = False
    status: int | None = None
    error: str | None = None
    sitemaps: tuple[str, ...] = ()
    rules: RobotsRules | None = field(default=None, repr=False)
    size_bytes: int = 0
    content_type: str = ""
    final_url: str = ""

    def decide(self, url: str, user_agent: str) -> RobotsDecision:
        if self.rules is None:
            return RobotsDecision(True)
        return self.rules.decide(url, user_agent)

    def allows(self, url: str, user_agent: str) -> bool:
        # Grupa reguł naszego robota (token produktu z User-Agenta), a w jej braku grupa „*”.
        return self.decide(url, user_agent).allowed

    @property
    def summary(self) -> str:
        if self.error:
            return f"robots.txt: {self.error} – przyjęto brak ograniczeń."
        if not self.found:
            return f"robots.txt: brak pliku (HTTP {self.status}) – brak ograniczeń."
        groups = len(self.rules.groups) if self.rules else 0
        return f"robots.txt: znaleziony, grupy reguł: {groups}, sitemapy: {len(self.sitemaps)}."


def parse_robots(url: str, text: str) -> RobotsInfo:
    rules = RobotsRules.parse(text)
    # Wpisy „Sitemap:” bywają względne (np. /sitemap.xml) – rozwiązywane względem robots.txt.
    sitemaps = tuple(dict.fromkeys(urljoin(url, entry) for entry in rules.sitemaps))
    if rules.invalid_count:
        log.info("robots.txt %s: nierozpoznane wiersze: %d", url, rules.invalid_count)
    return RobotsInfo(url, found=True, status=200, sitemaps=sitemaps, rules=rules)


def load_robots(
    site_url: str, fetch: ResourceFetch, cancel: CancelToken | None = None
) -> RobotsInfo:
    url = f"{origin(site_url)}/robots.txt"
    try:
        result = fetch(url, cancel)
    except FetchError as error:
        log.warning("robots.txt niedostępny (%s): %s", url, error.message)
        return RobotsInfo(url, error=f"nie udało się pobrać ({error.message})")
    if result.status >= 500:
        log.warning("robots.txt: błąd serwera HTTP %s", result.status)
        return RobotsInfo(url, status=result.status, error=f"błąd serwera HTTP {result.status}")
    if result.status >= 400:
        return RobotsInfo(url, status=result.status)
    try:
        text, _ = decode_html(result.body[:ROBOTS_MAX_BYTES], result.charset)
        info = parse_robots(url, text)
    except Exception as error:  # uszkodzony plik nie może zatrzymać crawlera
        log.warning("Nie udało się odczytać robots.txt %s", url, exc_info=error)
        return RobotsInfo(url, status=result.status, error="plik jest uszkodzony")
    info.status = result.status
    info.size_bytes = len(result.body)
    info.content_type = result.content_type
    info.final_url = result.final_url
    return info
