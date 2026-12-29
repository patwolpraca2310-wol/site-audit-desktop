"""Indeksy danych zebranych przez crawler – wspólne dla analizy SEO i technicznej.

Wszystkie wyszukiwania (adres → strona, adres z linku → strona po przekierowaniu) idą przez
słowniki, więc analiza witryny działa w czasie liniowym względem liczby stron i linków.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.crawl.robots import RobotsInfo
from audyt_stron.core.crawl.scope import ScopePolicy
from audyt_stron.core.net.urls import normalize_url, url_key
from audyt_stron.core.seo.facts import PageFacts

#: Robot, którego reguły robots.txt stosujemy przy ocenie SEO (grupa Googlebot, a gdy jej nie
#: ma – grupa „*”).
SEO_BOT = "Googlebot"


@dataclass
class SiteData:
    site: SiteAudit
    scope: ScopePolicy
    pages: list[PageRecord] = field(default_factory=list)  # przeanalizowane (HTML)
    records: list[PageRecord] = field(default_factory=list)  # wszystkie pobrane adresy
    _by_key: dict[str, PageRecord] = field(default_factory=dict)
    _page_by_key: dict[str, PageRecord] = field(default_factory=dict)

    @classmethod
    def build(cls, site: SiteAudit, scope: ScopePolicy | None = None) -> SiteData:
        policy = scope or ScopePolicy.from_url(site.final_start_url)
        data = cls(site, policy)
        data.records = list(site.pages) + list(site.aliases)
        data.pages = [page for page in site.pages if page.ok and page.facts is not None]
        for record in data.records:
            for address in (record.url, record.final_url):
                if address:
                    data._by_key.setdefault(url_key(address), record)
        for page in data.pages:
            data._page_by_key[url_key(page.address)] = page
            data._page_by_key.setdefault(url_key(page.url), page)
        return data

    @property
    def total(self) -> int:
        return len(self.pages)

    @property
    def robots(self) -> RobotsInfo | None:
        return self.site.robots

    def record_for(self, url: str) -> PageRecord | None:
        """Pobrany rekord dla adresu (także alias przekierowania albo strona z błędem)."""
        return self._by_key.get(url_key(url))

    def page_for(self, url: str) -> PageRecord | None:
        """Przeanalizowana strona, do której prowadzi adres (po przekierowaniach)."""
        key = url_key(url)
        page = self._page_by_key.get(key)
        if page is not None:
            return page
        record = self._by_key.get(key)
        if record is not None and record.final_url:
            return self._page_by_key.get(url_key(record.final_url))
        return None

    def facts(self, page: PageRecord) -> PageFacts:
        assert page.facts is not None
        return page.facts

    def is_internal(self, url: str) -> bool:
        return self.scope.contains(url)

    def robots_allows(self, url: str) -> bool:
        robots = self.robots
        return robots is None or robots.allows(url, SEO_BOT)

    @staticmethod
    def same_url(a: str, b: str) -> bool:
        return normalize_url(a) == normalize_url(b)
