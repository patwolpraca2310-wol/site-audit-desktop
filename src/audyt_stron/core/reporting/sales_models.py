"""Etap 19: model raportu sprzedażowego – krótki, biznesowy wyciąg z ``ReportDocument``.

``SalesReportDocument`` zawiera wyłącznie dane potrzebne w raporcie dla potencjalnego klienta:
gotowe teksty, liczniki i kilka wykresów (te same SVG co w pełnym raporcie). Nie przechowuje
technicznych struktur (dowody, selektory, fragmenty kodu, identyfikatory reguł, listy adresów,
metryki stron) – raport sprzedażowy nie może ich pokazać, bo ich po prostu nie ma.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from audyt_stron.core.reporting.models import (
    AI_DISCLAIMER,
    ReportChart,
    ReportCount,
    ReportFact,
    ReportLogo,
)

#: Wersja formatu ``SalesReportDocument``.
SALES_FORMAT_VERSION = 1


@dataclass(frozen=True)
class SalesMeta:
    title: str
    site_name: str
    target: str
    target_url: str  # tylko http(s) – do linku
    audit_kind: str  # "site" | "url" | "html"
    audit_kind_label: str
    finished_at: datetime
    generated_at: datetime
    generator_version: str
    analysed_pages: int
    partial: bool
    historical: bool
    comparison: bool
    client_name: str = ""
    project_name: str = ""
    author: str = ""


@dataclass(frozen=True)
class SalesArea:
    """Kategoria wyniku opisana językiem klienta (np. „Widoczność w wyszukiwarkach” = SEO)."""

    key: str
    name: str
    category_label: str
    score: int | None
    quality_label: str
    tone: str
    available: bool


@dataclass(frozen=True)
class SalesProblem:
    title: str
    area_key: str
    area_name: str
    category_label: str
    priority: str
    priority_label: str
    impact: str  # wpływ biznesowy (szablon, ostrożne sformułowania)
    recommendation: str  # krótka rekomendacja bez fragmentów kodu
    affected_pages: int
    quick_win: bool


@dataclass(frozen=True)
class SalesOpportunity:
    """Obszar z największą szansą poprawy – deterministyczne sortowanie istniejących danych."""

    area_key: str
    area_name: str
    text: str
    score: int | None
    quality_label: str
    tone: str
    problems: int
    high_priority: int  # P1 + P2
    quick_wins: int
    widest_pages: int  # najwięcej stron dotkniętych jednym problemem
    examples: tuple[str, ...]


@dataclass(frozen=True)
class SalesQuickWin:
    title: str
    area_name: str
    why: str
    effort_label: str
    impact_label: str  # potencjalny wpływ jakościowy (z priorytetu)
    recommendation: str
    affected_pages: int


@dataclass(frozen=True)
class SalesStep:
    """Krok planu działań (Najpierw / Następnie / Na końcu) z istniejącego planu napraw."""

    key: str
    title: str
    description: str
    items: tuple[str, ...]
    total: int


@dataclass(frozen=True)
class SalesComparison:
    before_finished_at: datetime
    after_finished_at: datetime
    before_score: str
    after_score: str
    delta: str
    state: str
    resolved: int
    new: int
    improved: int
    worsened: int
    best_improvement: str
    worst_regression: str
    resolved_examples: tuple[str, ...]
    new_examples: tuple[str, ...]
    domain_warning: str = ""


@dataclass(frozen=True)
class SalesCta:
    heading: str
    text: str
    company: str
    author: str
    email: str
    email_href: str  # „mailto:…” tylko dla poprawnego adresu
    phone: str
    phone_href: str  # „tel:…” tylko dla poprawnego numeru
    website: str
    website_href: str  # tylko http(s)


@dataclass(frozen=True)
class SalesAI:
    """Komentarz AI w raporcie sprzedażowym (Etap 21) – skrót zapisanej interpretacji AI."""

    source_label: str
    client_summary: str
    business_interpretation: str
    recommendations: tuple[tuple[str, str], ...]  # (tytuł, opis)
    comparison_summary: str = ""
    disclaimer: str = AI_DISCLAIMER


@dataclass(frozen=True)
class SalesReportDocument:
    meta: SalesMeta
    overall_score: int | None
    quality_label: str
    overall_tone: str
    summary: tuple[str, ...]  # krótkie podsumowanie biznesowe (akapity)
    areas: tuple[SalesArea, ...]
    priorities: tuple[ReportCount, ...]
    high_priority_total: int
    quick_win_total: int
    problems: tuple[SalesProblem, ...]
    problems_total: int
    opportunities: tuple[SalesOpportunity, ...]
    quick_wins: tuple[SalesQuickWin, ...]
    strengths: tuple[str, ...]
    steps: tuple[SalesStep, ...]
    scope: tuple[ReportFact, ...]
    comparison: SalesComparison | None
    cta: SalesCta | None
    charts: tuple[ReportChart, ...]
    notes: tuple[str, ...]
    logo: ReportLogo | None = None
    accent: str = "#6352D9"
    accent_secondary: str = "#3E86D9"
    company_name: str = ""  # wykonawca (nagłówek PDF, okładka)
    footer_text: str = ""
    format_version: int = SALES_FORMAT_VERSION
    ai: SalesAI | None = None  # komentarz AI (osobna, oznaczona sekcja), jeśli istnieje

    def chart(self, key: str) -> ReportChart | None:
        return next((item for item in self.charts if item.key == key), None)

    @property
    def is_site(self) -> bool:
        return self.meta.audit_kind == "site"
