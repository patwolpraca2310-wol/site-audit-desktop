"""Jedno źródło konfiguracji scoringu, priorytetów i klas jakości."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from audyt_stron.core.audit.models import Severity


class ScoreCategory(Enum):
    SEO = "seo"
    TECHNICAL = "technical"
    PERFORMANCE = "performance"
    ACCESSIBILITY = "accessibility"
    UX = "ux"

    @property
    def label(self) -> str:
        return {
            "seo": "SEO",
            "technical": "Technical",
            "performance": "Performance",
            "accessibility": "Accessibility",
            "ux": "UX i konwersja",
        }[self.value]


class RuleWeightProfile(Enum):
    ESSENTIAL = ("kluczowa", 1.45)
    IMPORTANT = ("ważna", 1.10)
    STANDARD = ("standardowa", 0.80)
    ADVISORY = ("pomocnicza", 0.45)

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def multiplier(self) -> float:
        return self.value[1]


@dataclass(frozen=True)
class QualityThreshold:
    minimum: int
    key: str
    label: str


CATEGORY_WEIGHTS: dict[ScoreCategory, float] = {
    ScoreCategory.SEO: 0.25,
    ScoreCategory.TECHNICAL: 0.20,
    ScoreCategory.PERFORMANCE: 0.20,
    ScoreCategory.ACCESSIBILITY: 0.15,
    ScoreCategory.UX: 0.20,
}

# Kara bazowa w punktach kategorii. INFO i UNVERIFIABLE nie korzystają z tej tabeli.
SEVERITY_PENALTIES: dict[Severity, float] = {
    Severity.CRITICAL: 18.0,
    Severity.HIGH: 10.0,
    Severity.MEDIUM: 5.0,
    Severity.LOW: 2.0,
}

CONFIDENCE_MULTIPLIERS: dict[str, float] = {"high": 1.0, "medium": 0.60, "low": 0.25, "": 1.0}
STATUS_MULTIPLIERS = {
    "error": 1.0,
    "warning": 0.72,
    "info": 0.0,
    "pass": 0.0,
    "unverifiable": 0.0,
}
SCOPE_MULTIPLIERS = {"page": 0.85, "multi_page": 0.95, "site_wide": 1.08}
SOURCE_MULTIPLIERS = {
    "axe": 1.0,
    "lighthouse": 1.0,
    "pagespeed": 1.0,
    "http": 1.0,
    "robots": 1.0,
    "sitemap": 1.0,
    "crawler": 0.95,
    "browser": 0.95,
    "html": 0.90,
}

LIGHTHOUSE_SHARE = 0.75
LIGHTHOUSE_MODE_WEIGHTS = {"mobile": 0.60, "desktop": 0.40}
MAX_RULE_PENALTY = 24.0
MAX_REPEAT_MULTIPLIER = 1.25
GLOBAL_SCOPE_THRESHOLD = 0.80

QUALITY_THRESHOLDS: tuple[QualityThreshold, ...] = (
    QualityThreshold(90, "very_good", "Bardzo dobry"),
    QualityThreshold(75, "good", "Dobry"),
    QualityThreshold(60, "needs_improvement", "Wymaga poprawy"),
    QualityThreshold(40, "weak", "Słaby"),
    QualityThreshold(0, "very_weak", "Bardzo słaby"),
)

PRIORITY_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (75.0, "p1"),
    (50.0, "p2"),
    (28.0, "p3"),
    (0.0, "p4"),
)

# Niewielka, znaczeniowa lista wyjątków. Pozostałe reguły są klasyfikowane systemowo według
# severity (CRITICAL → kluczowa, HIGH → ważna, MEDIUM → standardowa, LOW → pomocnicza).
# Każdy wpis musi pasować do istniejącego rule_id – pilnuje tego test tests/test_stability.py.
# Naruszenia axe-core nie mają osobnego wpisu: ich profil wynika z impact → severity
# (critical → kluczowa, serious → ważna, moderate → standardowa, minor → pomocnicza).
ESSENTIAL_RULE_PREFIXES = (
    "site.tech.status_5xx",
    "site.seo.not_indexable",
    "site.robots.blocks_start",
    "security.https",
    "security.mixed_content",
)
IMPORTANT_RULE_PREFIXES = (
    "seo.title",
    "seo.canonical",
    "seo.meta_robots",
    "site.seo.canonical",
    "site.seo.broken",
    "site.tech.status_4xx",
    "perf.",
    "ux.cta.missing",
    "ux.contact.missing",
    "ux.nav.missing",
)
ADVISORY_RULE_PREFIXES = ("social.", "ux.trust.", "ux.readability.")

QUICK_WIN_RULE_TOKENS = (
    "title",
    "description",
    "alt",
    "autocomplete",
    "input_type",
    "labels_missing",
    "submit_missing",
    "broken_link",
    "phone_not_linked",
    "email_not_linked",
)
HIGH_EFFORT_RULE_TOKENS = (
    "deep_pages",
    "main_thread",
    "unused_js",
    "dom.size",
    "mobile.overflow",
    ".cls",
)


def validate_config() -> None:
    if abs(sum(CATEGORY_WEIGHTS.values()) - 1.0) > 1e-9:
        raise ValueError("Wagi kategorii scoringu muszą sumować się do 100%.")


validate_config()
