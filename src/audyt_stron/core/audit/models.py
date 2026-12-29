"""Modele wyników audytu: wynik reguły na jednej stronie i problem na poziomie witryny.

Wynik każdej reguły to ``RuleResult``. Problem, ostrzeżenie i informacja nie są osobnymi
klasami – to wyniki reguł o statusie ``ERROR``, ``WARNING`` i ``INFO`` (``PageAudit.errors``,
``.warnings``, ``.infos``), dzięki czemu raport, filtry i agregacja korzystają z jednego modelu.

Na poziomie witryny problemem jest ``Issue`` – zbiorczy wynik reguły dla wielu adresów
(z zakresem, źródłem danych, listą dotkniętych adresów i dowodami).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from audyt_stron.core.a11y.models import AccessibilityResult
from audyt_stron.core.models import AuditCategory, AuditKind
from audyt_stron.core.perf.models import PagePerformance

if TYPE_CHECKING:
    from audyt_stron.core.assessment.models import AssessmentBundle
    from audyt_stron.core.ux.models import PageUxAudit


class RuleStatus(Enum):
    PASS = "pass"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    UNVERIFIABLE = "unverifiable"  # nie da się ocenić bez renderowania lub danych zewnętrznych

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]

    @property
    def is_problem(self) -> bool:
        return self in (RuleStatus.WARNING, RuleStatus.ERROR)


_STATUS_LABELS = {
    RuleStatus.PASS: "Poprawne",
    RuleStatus.INFO: "Informacja",
    RuleStatus.WARNING: "Ostrzeżenie",
    RuleStatus.ERROR: "Błąd",
    RuleStatus.UNVERIFIABLE: "Nieweryfikowalne",
}


class Severity(Enum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4

    @property
    def label(self) -> str:
        return {1: "Niska", 2: "Średnia", 3: "Wysoka", 4: "Krytyczna"}[self.value]


class RuleCategory(Enum):
    SEO = "seo"
    CONTENT = "content"
    SOCIAL = "social"
    STRUCTURED_DATA = "structured"
    SEMANTICS = "semantics"
    ACCESSIBILITY = "accessibility"
    FORMS = "forms"
    PERFORMANCE = "performance"
    SECURITY = "security"
    TECHNICAL = "technical"
    UX = "ux"

    @property
    def label(self) -> str:
        return _CATEGORY_LABELS[self]

    @property
    def area(self) -> AuditCategory | None:
        """Obszar z formularza „Zakres audytu”; ``None`` = reguła uruchamiana zawsze."""
        return _CATEGORY_AREAS[self]


_CATEGORY_LABELS = {
    RuleCategory.SEO: "SEO",
    RuleCategory.CONTENT: "Treść i konwersja",
    RuleCategory.SOCIAL: "Media społecznościowe",
    RuleCategory.STRUCTURED_DATA: "Dane strukturalne",
    RuleCategory.SEMANTICS: "Semantyka",
    RuleCategory.ACCESSIBILITY: "Dostępność",
    RuleCategory.FORMS: "Formularze",
    RuleCategory.PERFORMANCE: "Wydajność",
    RuleCategory.SECURITY: "Bezpieczeństwo",
    RuleCategory.TECHNICAL: "Techniczne",
    RuleCategory.UX: "UX i konwersja",
}
_CATEGORY_AREAS = {
    RuleCategory.SEO: AuditCategory.SEO,
    RuleCategory.CONTENT: AuditCategory.SEO,
    RuleCategory.SOCIAL: AuditCategory.SEO,
    RuleCategory.STRUCTURED_DATA: AuditCategory.SEO,
    RuleCategory.SEMANTICS: AuditCategory.ACCESSIBILITY,
    RuleCategory.ACCESSIBILITY: AuditCategory.ACCESSIBILITY,
    RuleCategory.FORMS: AuditCategory.ACCESSIBILITY,
    RuleCategory.PERFORMANCE: AuditCategory.PERFORMANCE,
    RuleCategory.SECURITY: AuditCategory.SECURITY,
    RuleCategory.TECHNICAL: None,
    RuleCategory.UX: AuditCategory.UX,
}


class Section(Enum):
    """Sekcja wyników w interfejsie i raporcie."""

    SEO = "seo"
    TECHNICAL = "technical"
    PERFORMANCE = "performance"
    ACCESSIBILITY = "accessibility"
    UX = "ux"

    @property
    def label(self) -> str:
        return {
            "seo": "SEO",
            "technical": "Techniczne",
            "performance": "Wydajność",
            "accessibility": "Dostępność",
            "ux": "UX i konwersja",
        }[self.value]


_CATEGORY_SECTIONS = {
    RuleCategory.SEO: Section.SEO,
    RuleCategory.CONTENT: Section.SEO,
    RuleCategory.SOCIAL: Section.SEO,
    RuleCategory.STRUCTURED_DATA: Section.SEO,
    RuleCategory.TECHNICAL: Section.TECHNICAL,
    RuleCategory.PERFORMANCE: Section.PERFORMANCE,
    RuleCategory.SECURITY: Section.TECHNICAL,
    RuleCategory.SEMANTICS: Section.ACCESSIBILITY,
    RuleCategory.ACCESSIBILITY: Section.ACCESSIBILITY,
    RuleCategory.FORMS: Section.ACCESSIBILITY,
    RuleCategory.UX: Section.UX,
}


def section_of(category: RuleCategory) -> Section:
    return _CATEGORY_SECTIONS[category]


class IssueSource(Enum):
    """Skąd pochodzi informacja o problemie."""

    HTML = "html"
    HTTP = "http"
    CRAWLER = "crawler"
    ROBOTS = "robots"
    SITEMAP = "sitemap"
    BROWSER = "browser"
    LIGHTHOUSE = "lighthouse"
    PAGESPEED = "pagespeed"
    AXE = "axe"

    @property
    def label(self) -> str:
        return {
            "html": "kod HTML",
            "http": "odpowiedź HTTP",
            "crawler": "crawler (struktura witryny)",
            "robots": "robots.txt",
            "sitemap": "sitemap.xml",
            "browser": "przeglądarka (DOM po renderowaniu)",
            "lighthouse": "lokalny Lighthouse (pomiar laboratoryjny)",
            "pagespeed": "PageSpeed Insights (Google)",
            "axe": "axe-core (renderowany DOM)",
        }[self.value]


class IssueScope(Enum):
    PAGE = "page"  # jedna strona
    MULTI_PAGE = "multi_page"  # kilka stron
    SITE_WIDE = "site_wide"  # cała witryna albo jej konfiguracja (robots, sitemap, HTTPS)

    @property
    def label(self) -> str:
        return {"page": "Jedna strona", "multi_page": "Wiele stron", "site_wide": "Cała witryna"}[
            self.value
        ]


@dataclass(frozen=True)
class Occurrence:
    """Konkretne wystąpienie: fragment HTML, numer wiersza źródła i opcjonalna uwaga.

    ``selector`` – selektor CSS elementu w renderowanym DOM (axe-core, Lighthouse),
    ``extra`` – uporządkowane dane dodatkowe, np. kolory i współczynnik kontrastu.
    """

    snippet: str
    line: int | None = None
    note: str = ""
    selector: str = ""
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    category: RuleCategory
    title: str
    description: str
    status: RuleStatus
    severity: Severity
    message: str
    count: int
    occurrences: tuple[Occurrence, ...]
    recommendation: str
    details: Mapping[str, object] = field(default_factory=dict)
    subcategory: str = ""
    source: IssueSource = IssueSource.HTML
    summary: bool = False  # wynik podsumowujący (liczby), a nie problem
    wcag: tuple[str, ...] = ()  # kryteria WCAG podane przez narzędzie (np. „1.4.3”)
    impact: str = ""  # wpływ według axe-core: minor, moderate, serious, critical
    confidence: str = ""  # Etap 10: high, medium, low

    @property
    def is_problem(self) -> bool:
        return self.status.is_problem

    @property
    def section(self) -> Section:
        return section_of(self.category)


@dataclass(frozen=True)
class Evidence:
    """Dowód problemu: adres, opis, a opcjonalnie fragment kodu i numer wiersza."""

    url: str
    detail: str
    snippet: str = ""
    line: int | None = None
    selector: str = ""
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Issue:
    """Problem SEO/techniczny na poziomie witryny (zbiorczy dla wszystkich dotkniętych stron)."""

    rule_id: str
    category: RuleCategory
    subcategory: str
    title: str
    description: str
    severity: Severity
    status: RuleStatus
    message: str
    affected_urls: tuple[str, ...]
    occurrence_count: int
    evidence: tuple[Evidence, ...]
    recommendation: str
    scope: IssueScope
    source: IssueSource
    wcag: tuple[str, ...] = ()
    impact: str = ""
    confidence: str = ""  # Etap 10: high, medium, low

    @property
    def affected_url_count(self) -> int:
        return len(self.affected_urls)

    @property
    def section(self) -> Section:
        return section_of(self.category)

    @property
    def is_problem(self) -> bool:
        return self.status.is_problem


@dataclass(frozen=True)
class DocumentStats:
    characters: int
    elements: int
    text_characters: int
    truncated: bool = False
    element_limit_reached: bool = False


@dataclass(frozen=True)
class Redirect:
    url: str
    status: int
    target: str


@dataclass(frozen=True)
class FetchSummary:
    """Jak pobrano stronę (tryb URL i crawler)."""

    requested_url: str
    final_url: str
    status: int
    content_type: str
    elapsed_ms: int
    size_bytes: int
    method: str  # "HTTP" albo "Przeglądarka (JavaScript)"
    encoding: str = ""
    redirects: tuple[Redirect, ...] = ()
    headers: Mapping[str, str] = field(default_factory=dict)
    subresources: tuple[Subresource, ...] = ()
    render_mode: str = ""  # wersja 2.8.0: RenderMode.value ("" – starsze zapisy)


@dataclass(frozen=True)
class Subresource:
    """Zasób pobrany przez przeglądarkę podczas renderowania (status i rozmiar, jeśli znany)."""

    url: str
    resource_type: str
    status: int | None
    size_bytes: int | None = None
    failure: str = ""


@dataclass(frozen=True)
class PageAudit:
    """Wynik audytu jednej strony (kod HTML, adres URL albo podstrona witryny)."""

    source: str
    kind: AuditKind
    results: tuple[RuleResult, ...]
    stats: DocumentStats
    started_at: datetime
    duration_s: float
    fetch: FetchSummary | None = None
    notes: tuple[str, ...] = ()
    performance: PagePerformance | None = None  # Etap 8: Lighthouse, PageSpeed, zasoby
    accessibility: AccessibilityResult | None = None  # Etap 9: axe-core na renderowanym DOM
    ux: PageUxAudit | None = None  # Etap 10: UX i conversion
    assessment: AssessmentBundle | None = None  # Etapy 11–13: scoring, priorytety, summary

    def with_status(self, *statuses: RuleStatus) -> list[RuleResult]:
        return [result for result in self.results if result.status in statuses]

    @property
    def errors(self) -> list[RuleResult]:
        return self.with_status(RuleStatus.ERROR)

    @property
    def warnings(self) -> list[RuleResult]:
        return self.with_status(RuleStatus.WARNING)

    @property
    def infos(self) -> list[RuleResult]:
        return self.with_status(RuleStatus.INFO)

    @property
    def problems(self) -> list[RuleResult]:
        return self.with_status(RuleStatus.ERROR, RuleStatus.WARNING)

    def status_counts(self) -> dict[RuleStatus, int]:
        counts = Counter(result.status for result in self.results)
        return {status: counts.get(status, 0) for status in RuleStatus}

    def severity_counts(self) -> dict[Severity, int]:
        """Liczba problemów (błędy i ostrzeżenia) według ważności."""
        counts = Counter(result.severity for result in self.problems)
        return {severity: counts.get(severity, 0) for severity in Severity}

    def category_counts(self) -> dict[RuleCategory, dict[RuleStatus, int]]:
        table: dict[RuleCategory, dict[RuleStatus, int]] = {}
        for result in self.results:
            row = table.setdefault(result.category, dict.fromkeys(RuleStatus, 0))
            row[result.status] += 1
        return table
