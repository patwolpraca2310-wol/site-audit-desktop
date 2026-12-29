"""Modele danych audytu wspólne dla interfejsu i silnika audytu (bez zależności od Qt)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class AuditKind(Enum):
    """Źródło danych audytu: kod HTML, jedna strona pod adresem URL albo cała witryna."""

    URL = "url"
    HTML = "html"
    SITE = "site"

    @property
    def label(self) -> str:
        return {"url": "URL", "html": "HTML", "site": "Witryna"}[self.value]


class RenderMode(Enum):
    """Renderowanie JavaScript przy analizie treści strony (wersja 2.8.0).

    Status HTTP, nagłówki i przekierowania zawsze pochodzą z pobrania HTTP – przeglądarka
    dostarcza tylko wyrenderowany DOM do analizy SEO, technicznej i UX.
    """

    AUTO = "auto"  # heurystyka: przeglądarka tylko dla stron zależnych od JavaScript
    ALWAYS = "always"  # analiza treści zawsze na wyrenderowanym DOM
    HTTP_ONLY = "http"  # tylko kod HTML z serwera (bez przeglądarki dla analizy treści)

    @property
    def label(self) -> str:
        return {"auto": "Automatycznie", "always": "Zawsze", "http": "Tylko HTTP"}[self.value]

    @classmethod
    def from_options(cls, options: Mapping[str, object]) -> RenderMode:
        """Tryb z zapisanych opcji audytu, także ze starszych wersji (``use_browser``:
        ``True`` – heurystyka, ``False`` albo brak – tylko HTTP)."""
        try:
            return cls(options.get("render_mode"))
        except ValueError:
            return cls.AUTO if options.get("use_browser") is True else cls.HTTP_ONLY


class ScopeMode(Enum):
    """Zakres crawlera względem adresu startowego."""

    SAME_SITE = "site"  # ten sam host; wersja z „www.” i bez traktowana jako jedna witryna
    EXACT_HOST = "host"  # tylko dokładnie ten sam host
    SUBDOMAINS = "subdomains"  # ta sama domena rejestrowalna, łącznie z subdomenami

    @property
    def label(self) -> str:
        return {
            "site": "Ta witryna",
            "host": "Dokładny host",
            "subdomains": "Z subdomenami",
        }[self.value]


class AuditCategory(Enum):
    """Obszar sprawdzany podczas audytu."""

    SEO = "seo"
    PERFORMANCE = "performance"
    ACCESSIBILITY = "accessibility"
    SECURITY = "security"
    UX = "ux"

    @property
    def label(self) -> str:
        return CATEGORY_LABELS[self]

    @property
    def description(self) -> str:
        return CATEGORY_DESCRIPTIONS[self]


CATEGORY_LABELS = {
    AuditCategory.SEO: "SEO",
    AuditCategory.PERFORMANCE: "Wydajność",
    AuditCategory.ACCESSIBILITY: "Dostępność",
    AuditCategory.SECURITY: "Bezpieczeństwo",
    AuditCategory.UX: "UX i konwersja",
}

CATEGORY_DESCRIPTIONS = {
    AuditCategory.SEO: "Znaczniki meta, nagłówki, linki i elementy wpływające na widoczność "
    "w wyszukiwarkach.",
    AuditCategory.PERFORMANCE: "Rozmiar strony, liczba zasobów i elementy spowalniające ładowanie.",
    AuditCategory.ACCESSIBILITY: "Teksty alternatywne, etykiety formularzy, kontrast i struktura "
    "nagłówków.",
    AuditCategory.SECURITY: "HTTPS, nagłówki bezpieczeństwa i potencjalnie niebezpieczne "
    "elementy strony.",
    AuditCategory.UX: "CTA, kontakt, formularze, nawigacja, zaufanie i podstawowe elementy "
    "konwersji.",
}


@dataclass(frozen=True)
class CategoryScore:
    category: AuditCategory
    score: int


@dataclass(frozen=True)
class AuditSummary:
    """Podsumowanie zakończonego audytu – dane list, statystyk i Dashboardu."""

    audit_id: str
    target: str
    kind: AuditKind
    finished_at: datetime
    score: int
    issues: int
    critical_issues: int
    category_scores: tuple[CategoryScore, ...] = ()


@dataclass(frozen=True)
class AuditOptions:
    """Ustawienia pobierania i crawlera (wartości domyślne są bezpieczne i niezbyt agresywne)."""

    timeout_s: int = 15
    # Wersja 2.8.0: zamiast „use_browser” (True → AUTO, False → HTTP_ONLY w starszych zapisach).
    render_mode: RenderMode = RenderMode.AUTO
    max_pages: int = 50
    max_depth: int = 3
    include_params: bool = False
    scope: ScopeMode = ScopeMode.SAME_SITE
    respect_robots: bool = True
    use_sitemap: bool = True
    include_blog: bool = True
    include_products: bool = True
    concurrency: int = 2
    delay_s: float = 0.25
    check_resources: bool = True  # sprawdzanie istnienia CSS/JS witryny (bez obrazów)
    # Etap 8 – wydajność: lokalny Lighthouse (tryby Mobile/Desktop) i opcjonalnie PageSpeed.
    perf_mobile: bool = True
    perf_desktop: bool = True
    lighthouse_max_pages: int = 5  # limit stron witryny mierzonych przez Lighthouse
    lighthouse_timeout_s: int = 150  # limit czasu jednego pomiaru
    use_pagespeed: bool = False  # wysyła adres do Google PageSpeed Insights
    pagespeed_api_key: str = field(default="", repr=False)  # opcjonalny, nigdy nie logowany
    # Etap 9 – dostępność: axe-core na renderowanej stronie (Playwright).
    run_axe: bool = True
    a11y_max_pages: int = 10  # limit stron witryny analizowanych przez axe-core
    # Etap 10 – geometria pierwszego ekranu i mobile UX na już renderowanym DOM.
    ux_max_pages: int = 10

    @property
    def lighthouse_enabled(self) -> bool:
        return self.perf_mobile or self.perf_desktop

    @property
    def always_render(self) -> bool:
        """Tryb „Zawsze”: przeglądarka także dla geometrii UX bez Lighthouse i axe-core (jak
        dawne „use_browser”; tryb automatyczny nie uruchamia jej dla każdej strony)."""
        return self.render_mode is RenderMode.ALWAYS


@dataclass(frozen=True)
class AuditRequest:
    """Zlecenie audytu z widoku „Nowy audyt” – dane wejściowe dla silnika audytu."""

    kind: AuditKind
    target: str
    categories: tuple[AuditCategory, ...]
    source_name: str | None = None
    options: AuditOptions = field(default_factory=AuditOptions)
