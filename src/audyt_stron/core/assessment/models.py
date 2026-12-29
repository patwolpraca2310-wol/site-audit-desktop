"""Modele domenowe Etapów 11–13; bez zależności od Qt."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from audyt_stron.core.assessment.config import ScoreCategory
from audyt_stron.core.audit.models import IssueScope, IssueSource, RuleStatus, Severity


class DataAvailability(Enum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    NO_DATA = "no_data"

    @property
    def label(self) -> str:
        return {
            "available": "Dostępne",
            "partial": "Dane częściowe",
            "no_data": "Brak danych",
        }[self.value]


@dataclass(frozen=True)
class QualityBand:
    key: str
    label: str


@dataclass(frozen=True)
class ScoreContribution:
    rule_id: str
    title: str
    category: ScoreCategory
    status: RuleStatus
    severity: Severity
    rule_profile: str
    rule_weight: float
    affected_pages: int
    total_pages: int
    occurrences: int
    scope: IssueScope
    confidence: str
    source: IssueSource
    penalty: float
    explanation: str


@dataclass(frozen=True)
class CategoryScore:
    category: ScoreCategory
    configured_weight: float
    effective_weight: float
    availability: DataAvailability
    score: int | None
    band: QualityBand | None
    starting_score: float = 100.0
    penalties: float = 0.0
    bonuses: float = 0.0
    contributions: tuple[ScoreContribution, ...] = ()
    components: tuple[tuple[str, float], ...] = ()
    note: str = ""


@dataclass(frozen=True)
class AuditScore:
    overall: int | None
    band: QualityBand | None
    categories: tuple[CategoryScore, ...]
    included_categories: tuple[ScoreCategory, ...]
    excluded_categories: tuple[ScoreCategory, ...]
    duration_ms: float = 0.0

    def category(self, category: ScoreCategory) -> CategoryScore:
        return next(item for item in self.categories if item.category is category)


class PriorityLevel(Enum):
    P1 = "p1"
    P2 = "p2"
    P3 = "p3"
    P4 = "p4"

    @property
    def label(self) -> str:
        return {"p1": "P1 Krytyczny", "p2": "P2 Wysoki", "p3": "P3 Średni", "p4": "P4 Niski"}[
            self.value
        ]

    @property
    def rank(self) -> int:
        return (PriorityLevel.P1, PriorityLevel.P2, PriorityLevel.P3, PriorityLevel.P4).index(self)


class ImpactArea(Enum):
    SEO = "seo"
    PERFORMANCE = "performance"
    ACCESSIBILITY = "accessibility"
    UX = "ux"
    CONVERSION = "conversion"
    TECHNICAL = "technical"
    SECURITY = "security"
    TRUST = "trust"

    @property
    def label(self) -> str:
        return {
            "seo": "SEO",
            "performance": "Performance",
            "accessibility": "Accessibility",
            "ux": "UX",
            "conversion": "Conversion",
            "technical": "Technical",
            "security": "Security",
            "trust": "Trust",
        }[self.value]


class Effort(Enum):
    QUICK_WIN = "quick_win"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    MANUAL_REVIEW = "manual_review"

    @property
    def label(self) -> str:
        return {
            "quick_win": "Quick Win",
            "low": "Niski",
            "medium": "Średni",
            "high": "Wysoki",
            "manual_review": "Wymaga ręcznej weryfikacji",
        }[self.value]


@dataclass(frozen=True)
class PrioritizedIssue:
    rule_id: str
    category: ScoreCategory
    title: str
    description: str
    recommendation: str
    severity: Severity
    status: RuleStatus
    priority: PriorityLevel
    priority_score: float
    impacts: tuple[ImpactArea, ...]
    effort: Effort
    quick_win: bool
    confidence: str
    affected_urls: tuple[str, ...]
    occurrence_count: int
    scope: IssueScope
    source: IssueSource
    manual_review: bool = False


#: Etapy planu napraw: które priorytety trafiają do kolejnych etapów. Jedno źródło reguły dla
#: ``RepairPlan`` (assessment) i raportu klienta (reporting).
REPAIR_PLAN_STAGES: tuple[tuple[str, tuple[PriorityLevel, ...]], ...] = (
    ("first", (PriorityLevel.P1, PriorityLevel.P2)),
    ("next", (PriorityLevel.P3,)),
    ("later", (PriorityLevel.P4,)),
)


@dataclass(frozen=True)
class RepairPlan:
    first: tuple[PrioritizedIssue, ...] = ()
    next: tuple[PrioritizedIssue, ...] = ()
    later: tuple[PrioritizedIssue, ...] = ()
    manual_review: tuple[PrioritizedIssue, ...] = ()


@dataclass(frozen=True)
class PrioritySummary:
    items: tuple[PrioritizedIssue, ...]
    top_issues: tuple[PrioritizedIssue, ...]
    quick_wins: tuple[PrioritizedIssue, ...]
    global_issues: tuple[PrioritizedIssue, ...]
    widespread_issues: tuple[PrioritizedIssue, ...]
    plan: RepairPlan
    duration_ms: float = 0.0

    def count(self, level: PriorityLevel) -> int:
        return sum(item.priority is level and not item.manual_review for item in self.items)


@dataclass(frozen=True)
class CoverageItem:
    key: str
    label: str
    status: DataAvailability
    pages: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class Coverage:
    analysed_pages: int
    skipped_pages: int
    items: tuple[CoverageItem, ...]


@dataclass(frozen=True)
class ExecutiveSummary:
    headline: str
    text: str
    strengths: tuple[str, ...]
    improvement_areas: tuple[str, ...]
    coverage: Coverage
    priority_counts: tuple[tuple[PriorityLevel, int], ...]
    quick_win_count: int
    manual_review_count: int
    analysed_pages: int
    skipped_pages: int
    audit_duration_s: float
    duration_ms: float = 0.0


@dataclass(frozen=True)
class AssessmentBundle:
    score: AuditScore
    priorities: PrioritySummary
    summary: ExecutiveSummary
    duration_ms: float = 0.0
