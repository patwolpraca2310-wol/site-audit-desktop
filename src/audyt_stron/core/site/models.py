"""Modele analizy całej witryny: indeksowalność, mapa linkowania, porównanie z sitemap,
podsumowania SEO i techniczne, sondy wariantów adresu i sprawdzenia zasobów."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from audyt_stron.core.audit.models import Redirect


class Indexability(Enum):
    INDEXABLE = "indexable"
    NOT_INDEXABLE = "not_indexable"
    CONDITIONAL = "conditional"  # sprzeczne albo niepewne sygnały
    UNKNOWN = "unknown"  # brak danych (np. błąd pobrania)

    @property
    def label(self) -> str:
        return {
            "indexable": "Indeksowalna",
            "not_indexable": "Nieindeksowalna",
            "conditional": "Warunkowo",
            "unknown": "Nieznana",
        }[self.value]


@dataclass(frozen=True)
class IndexabilityResult:
    status: Indexability
    reasons: tuple[str, ...] = ()

    @property
    def description(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "brak przeciwwskazań"


@dataclass(frozen=True)
class LinkEdge:
    source: str  # adres strony zawierającej link (finalny)
    target: str  # adres docelowy (znormalizowany, przed przekierowaniem)
    anchor: str
    nofollow: bool


@dataclass(frozen=True)
class LinkGraph:
    """Mapa linkowania wewnętrznego – dane do wizualizacji i raportu.

    ``resolved`` zamienia adres z linku na adres przeanalizowanej strony (po przekierowaniach
    i ujednoliceniu http/https, www, ukośnika), jeśli crawler go odwiedził.
    """

    edges: tuple[LinkEdge, ...] = ()
    inlinks: Mapping[str, int] = field(default_factory=dict)  # unikalne strony źródłowe
    outlinks: Mapping[str, int] = field(default_factory=dict)  # unikalne cele wewnętrzne
    click_depth: Mapping[str, int] = field(default_factory=dict)  # tylko osiągalne z startowej
    resolved: Mapping[str, str] = field(default_factory=dict)

    def incoming(self, url: str) -> list[LinkEdge]:
        return [edge for edge in self.edges if self.resolved.get(edge.target) == url]


@dataclass(frozen=True)
class PageInsight:
    """Wynik analizy witryny dla jednej podstrony."""

    url: str
    indexability: IndexabilityResult
    click_depth: int | None
    inlinks: int
    outlinks: int
    in_sitemap: bool | None  # None – sitemap nie była analizowana
    page_type: str = ""
    word_count: int = 0


@dataclass(frozen=True)
class SitemapComparison:
    only_sitemap: tuple[str, ...] = ()
    only_crawl: tuple[str, ...] = ()
    common: tuple[str, ...] = ()


@dataclass(frozen=True)
class VariantProbe:
    """Sprawdzenie innego wariantu adresu startowego (http/https, www/bez www)."""

    kind: str  # "scheme" albo "host"
    url: str
    final_url: str = ""
    status: int | None = None
    redirects: tuple[Redirect, ...] = ()
    error: str = ""
    error_kind: str = ""


@dataclass(frozen=True)
class ResourceCheck:
    """Sprawdzenie istnienia zasobu (CSS/JS) z tej samej witryny."""

    url: str
    kind: str
    status: int | None
    size_bytes: int | None = None
    content_type: str = ""
    error: str = ""
    blocked_by_robots: bool = False
    referenced_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class SeoSummary:
    indexable: int = 0
    not_indexable: int = 0
    conditional: int = 0
    unknown: int = 0
    noindex: int = 0
    canonical_problems: int = 0
    duplicate_titles: int = 0
    duplicate_descriptions: int = 0
    duplicate_h1: int = 0
    thin_content: int = 0
    similar_content: int = 0
    orphans: int = 0
    broken_internal_links: int = 0
    redirecting_links: int = 0
    sitemap_problems: int = 0
    robots_problems: int = 0
    top_issues: tuple[str, ...] = ()  # rule_id najczęstszych problemów SEO


@dataclass(frozen=True)
class TechnicalSummary:
    status_2xx: int = 0
    status_3xx: int = 0
    status_4xx: int = 0
    status_5xx: int = 0
    fetch_errors: int = 0
    redirect_chains: int = 0
    https: str = ""
    https_confirmed: bool = False  # strona startowa pobrana przez https:// bez błędów TLS
    http_to_https: str = ""
    host_consistency: str = ""
    mixed_content_pages: int = 0
    missing_resources: int = 0
    checked_resources: int = 0
    top_issues: tuple[str, ...] = ()
