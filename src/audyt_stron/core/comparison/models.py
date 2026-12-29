"""Modele porównania niezależne od Qt i magazynu SQLite."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from audyt_stron.core.history.models import AuditSnapshot, SnapshotFinding


class ChangeState(Enum):
    NEW = "new"
    RESOLVED = "resolved"
    UNCHANGED = "unchanged"
    IMPROVED = "improved"
    WORSENED = "worsened"
    MANUAL_REVIEW = "manual_review"

    @property
    def label(self) -> str:
        return {
            "new": "Nowy",
            "resolved": "Rozwiązany",
            "unchanged": "Bez zmian",
            "improved": "Poprawiony",
            "worsened": "Pogorszony",
            "manual_review": "Wymaga ręcznej weryfikacji",
        }[self.value]


@dataclass(frozen=True)
class ScoreDelta:
    key: str
    label: str
    before: int | None
    after: int | None
    delta: int | None
    comparable: bool


@dataclass(frozen=True)
class FindingChange:
    key: str
    state: ChangeState
    before: SnapshotFinding | None
    after: SnapshotFinding | None
    severity_changed: bool = False
    priority_changed: bool = False
    occurrences_delta: int = 0
    affected_urls_delta: int = 0

    @property
    def finding(self) -> SnapshotFinding:
        value = self.after or self.before
        if value is None:  # pragma: no cover - konstruktor domenowy zawsze przekazuje jedną stronę
            raise RuntimeError("Zmiana bez findingu")
        return value


@dataclass(frozen=True)
class MetricDelta:
    key: str
    label: str
    mode: str
    source: str
    before: float | None
    after: float | None
    delta: float | None
    tolerance: float
    significant: bool
    state: ChangeState
    unit: str = ""


@dataclass(frozen=True)
class CounterDelta:
    key: str
    label: str
    before: int | float | str | None
    after: int | float | str | None
    delta: int | float | None
    comparable: bool = True


@dataclass(frozen=True)
class PageChange:
    normalized_url: str
    before_url: str
    after_url: str
    before_score: int | None
    after_score: int | None
    before_status: int | None
    after_status: int | None
    state: ChangeState


@dataclass(frozen=True)
class Highlight:
    key: str
    title: str
    detail: str
    weight: float
    state: ChangeState


@dataclass(frozen=True)
class ComparisonResult:
    before: AuditSnapshot
    after: AuditSnapshot
    domain_warning: str
    overall: ScoreDelta
    categories: tuple[ScoreDelta, ...]
    findings: tuple[FindingChange, ...]
    performance: tuple[MetricDelta, ...]
    accessibility: tuple[CounterDelta, ...]
    ux: tuple[CounterDelta, ...]
    structure: tuple[CounterDelta, ...]
    coverage: tuple[CounterDelta, ...]
    pages: tuple[PageChange, ...]
    top_improvements: tuple[Highlight, ...]
    top_regressions: tuple[Highlight, ...]
    summary: str
    duration_ms: float = 0.0

    def count(self, state: ChangeState) -> int:
        return sum(item.state is state for item in self.findings)
