"""Modele crawlera: postęp, wynik podstrony, pominięte adresy i wynik całej witryny."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from audyt_stron.core.a11y.models import SiteAccessibility
from audyt_stron.core.audit.models import FetchSummary, Issue, PageAudit, Section
from audyt_stron.core.crawl.classification import PageKind
from audyt_stron.core.crawl.robots import RobotsInfo
from audyt_stron.core.crawl.sitemap import SitemapInfo
from audyt_stron.core.perf.models import SitePerformance
from audyt_stron.core.seo.facts import PageFacts
from audyt_stron.core.site.models import (
    LinkGraph,
    PageInsight,
    ResourceCheck,
    SeoSummary,
    SitemapComparison,
    TechnicalSummary,
    VariantProbe,
)

if TYPE_CHECKING:
    from audyt_stron.core.assessment.models import AssessmentBundle
    from audyt_stron.core.ux.models import SiteUxAudit


@dataclass(frozen=True)
class LabProgress:
    """Postęp kosztownych pomiarów Lighthouse, axe-core, PageSpeed i UX – Etapy 8–10."""

    stage: str  # „Lighthouse”, „axe-core”, „PageSpeed Insights”, „Przeglądarka”
    url: str
    mode: str = ""  # „Mobile”, „Desktop” albo "" (pomiar niezależny od trybu)
    done: int = 0
    total: int = 0
    errors: int = 0
    elapsed_s: float = 0.0

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.done)

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0


@dataclass(frozen=True)
class CrawlProgress:
    current_url: str
    discovered: int
    queued: int
    analysed: int
    errors: int
    skipped: int
    depth: int
    max_pages: int
    elapsed_s: float
    phase: str = ""  # np. „Sprawdzanie zasobów”, „Analiza SEO i techniczna”
    lab: LabProgress | None = None  # faza pomiarów wydajności i dostępności

    @property
    def limit_used(self) -> float:
        """Wykorzystanie limitu stron (0–1)."""
        return min(1.0, self.analysed / self.max_pages) if self.max_pages else 0.0


@dataclass(frozen=True)
class PageRecord:
    """Jedna odwiedzona podstrona: dane pobrania i wynik audytu albo powód błędu."""

    url: str
    depth: int
    final_url: str = ""
    status: int | None = None
    content_type: str = ""
    elapsed_ms: int | None = None
    method: str = ""
    kind: PageKind = PageKind.OTHER
    audit: PageAudit | None = None
    error: str | None = None
    source: str = "link"  # skąd pochodzi adres: start, link, sitemap
    error_kind: str = ""
    fetch: FetchSummary | None = None  # nagłówki, przekierowania (także dla stron 4xx/5xx)
    facts: PageFacts | None = None  # dane do analizy witryny (tylko strony HTML)

    @property
    def ok(self) -> bool:
        return self.audit is not None

    @property
    def unavailable(self) -> bool:
        """Strona odpowiedziała kodem błędu HTTP (4xx/5xx)."""
        return self.status is not None and self.status >= 400

    @property
    def address(self) -> str:
        return self.final_url or self.url

    @property
    def problem_count(self) -> int:
        return len(self.audit.problems) if self.audit else 0

    @property
    def error_count(self) -> int:
        return len(self.audit.errors) if self.audit else 0

    @property
    def warning_count(self) -> int:
        return len(self.audit.warnings) if self.audit else 0


@dataclass(frozen=True)
class SkippedUrl:
    url: str
    reason: str


@dataclass(frozen=True)
class SiteAudit:
    start_url: str
    final_start_url: str
    scope: str
    pages: tuple[PageRecord, ...]
    skipped: tuple[SkippedUrl, ...]
    discovered: int
    started_at: datetime
    duration_s: float
    cancelled: bool = False
    robots_summary: str = ""
    sitemap_summary: str = ""
    notes: tuple[str, ...] = ()
    issues: tuple[Issue, ...] = field(default_factory=tuple)
    # Dane zebrane przez crawler do analizy witryny.
    aliases: tuple[PageRecord, ...] = ()  # adresy przekierowujące do już przeanalizowanych stron
    robots: RobotsInfo | None = None
    sitemap: SitemapInfo | None = None
    variants: tuple[VariantProbe, ...] = ()
    resource_checks: tuple[ResourceCheck, ...] = ()
    # Wyniki analizy SEO i technicznej.
    insights: Mapping[str, PageInsight] = field(default_factory=dict)
    link_graph: LinkGraph | None = None
    seo: SeoSummary | None = None
    technical: TechnicalSummary | None = None
    sitemap_comparison: SitemapComparison | None = None
    # Etapy 8–9: wydajność (Lighthouse, PageSpeed) i dostępność (axe-core).
    performance: SitePerformance | None = None
    accessibility: SiteAccessibility | None = None
    # Etap 10: UX, conversion i agregacja heurystyk całej witryny.
    ux: SiteUxAudit | None = None
    # Etapy 11–13: gotowy pakiet prezentacyjny, policzony poza UI.
    assessment: AssessmentBundle | None = None

    @property
    def analysed(self) -> list[PageRecord]:
        return [page for page in self.pages if page.ok]

    @property
    def unavailable(self) -> list[PageRecord]:
        return [page for page in self.pages if page.unavailable]

    @property
    def failed(self) -> list[PageRecord]:
        """Strony, których nie udało się pobrać ani przeanalizować (bez kodów 4xx/5xx)."""
        return [page for page in self.pages if not page.ok and not page.unavailable]

    def methods(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for page in self.pages:
            if page.method:
                counts[page.method] = counts.get(page.method, 0) + 1
        return counts

    def issues_in(self, section: Section) -> list[Issue]:
        return [issue for issue in self.issues if issue.section is section]

    def issue(self, rule_id: str) -> Issue | None:
        return next((issue for issue in self.issues if issue.rule_id == rule_id), None)

    def page(self, url: str) -> PageRecord | None:
        return next((page for page in self.pages if url in (page.url, page.final_url)), None)
