"""Modele danych modułu Accessibility (Etap 9) – wyniki axe-core na renderowanym DOM, lista
aspektów do ręcznej weryfikacji i podsumowanie witryny. Bez zależności od Qt."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum


class Impact(Enum):
    """Wpływ problemu według axe-core (wartości oryginalne, bez przeliczania)."""

    MINOR = "minor"
    MODERATE = "moderate"
    SERIOUS = "serious"
    CRITICAL = "critical"

    @property
    def label(self) -> str:
        return {
            "minor": "Drobny",
            "moderate": "Umiarkowany",
            "serious": "Poważny",
            "critical": "Krytyczny",
        }[self.value]

    @property
    def rank(self) -> int:
        return ("minor", "moderate", "serious", "critical").index(self.value) + 1

    @classmethod
    def parse(cls, value: object) -> Impact | None:
        try:
            return cls(str(value).lower())
        except ValueError:
            return None


@dataclass(frozen=True)
class AxeNode:
    """Element, którego dotyczy wynik reguły."""

    target: str  # selektor CSS (w ramkach: „ramka >> element”)
    html: str  # fragment HTML (przycięty)
    summary: str = ""  # opis niespełnionych warunków (komunikat axe-core)
    impact: str = ""
    text: str = ""  # widoczny tekst elementu (np. dla kontrastu)
    data: tuple[tuple[str, str], ...] = ()  # np. kolory i współczynnik kontrastu


@dataclass(frozen=True)
class AxeRule:
    """Wynik jednej reguły axe-core na stronie: naruszenie albo wynik niepewny."""

    rule_id: str
    impact: str
    tags: tuple[str, ...]
    description: str
    help: str
    help_url: str
    nodes: tuple[AxeNode, ...]
    node_count: int
    outcome: str = "violation"  # "violation" albo "incomplete" (wymaga weryfikacji ręcznej)


@dataclass(frozen=True)
class ManualCheck:
    """Aspekt, którego automatyczny audyt nie potwierdza – do sprawdzenia przez człowieka."""

    key: str
    title: str
    description: str
    reason: str  # dlaczego dotyczy tej strony (np. „strona zawiera 3 formularze”)
    wcag: tuple[str, ...] = ()  # kryteria WCAG, których dotyczy weryfikacja


@dataclass(frozen=True)
class PageFeatures:
    """Elementy strony istotne dla ręcznej weryfikacji (liczone w renderowanym DOM)."""

    images: int = 0
    links: int = 0
    forms: int = 0
    inputs: int = 0
    videos: int = 0
    audios: int = 0
    iframes: int = 0
    tables: int = 0
    focusable: int = 0
    dialogs: int = 0
    tracks: int = 0  # elementy <track> (napisy, audiodeskrypcja)


@dataclass(frozen=True)
class AccessibilityResult:
    """Wynik analizy dostępności jednej strony (axe-core na renderowanym DOM)."""

    url: str
    engine_version: str = ""
    violations: tuple[AxeRule, ...] = ()
    incomplete: tuple[AxeRule, ...] = ()
    passes: int = 0
    inapplicable: int = 0
    features: PageFeatures = field(default_factory=PageFeatures)
    manual_checks: tuple[ManualCheck, ...] = ()
    replaced_rules: tuple[str, ...] = ()  # reguły HTML zastąpione wynikami axe-core
    duration_s: float = 0.0
    error: str = ""
    engine: str = "axe-core"

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def violation_count(self) -> int:
        """Liczba elementów naruszających reguły (wszystkie wystąpienia)."""
        return sum(rule.node_count for rule in self.violations)

    def impact_counts(self) -> dict[Impact, int]:
        counts = dict.fromkeys(Impact, 0)
        for rule in self.violations:
            impact = Impact.parse(rule.impact)
            if impact is not None:
                counts[impact] += 1
        return counts

    @property
    def has_critical(self) -> bool:
        return any(Impact.parse(rule.impact) is Impact.CRITICAL for rule in self.violations)


@dataclass(frozen=True)
class WcagCount:
    """Liczba problemów przypisanych przez narzędzie do kryterium WCAG."""

    criterion: str  # np. „1.4.3” albo "" dla dobrych praktyk spoza WCAG
    name: str
    level: str  # A, AA, AAA albo ""
    rules: int
    pages: int
    elements: int


@dataclass(frozen=True)
class SiteAccessibility:
    """Podsumowanie dostępności witryny (strony zbadane przez axe-core)."""

    analysed: int = 0
    failed: int = 0
    pages_without_issues: int = 0
    pages_with_critical: int = 0
    violations: int = 0  # rodzaje naruszeń (reguły) na wszystkich stronach
    elements: int = 0  # elementy naruszające reguły
    impact_counts: Mapping[str, int] = field(default_factory=dict)  # wpływ → liczba reguł
    by_wcag: tuple[WcagCount, ...] = ()
    by_page: tuple[tuple[str, int, int], ...] = ()  # (adres, reguły, elementy)
    global_issues: tuple[str, ...] = ()  # rule_id problemów na ≥ 80% stron
    single_page_issues: tuple[str, ...] = ()  # rule_id problemów tylko na jednej stronie
    top_issues: tuple[str, ...] = ()
    manual_checks: tuple[ManualCheck, ...] = ()
    needs_review: int = 0  # wyniki niepewne axe-core (wymagają weryfikacji ręcznej)
    selection_note: str = ""
    engine: str = ""
    tool_error: str = ""
    duration_s: float = 0.0
