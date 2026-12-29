"""Modele historii. Snapshot nie zależy od bieżących klas silnika ani od Qt."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TypeAlias

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]

#: Wersja schematu rekordu historii (pola ``AuditSnapshot`` i koperta eksportu JSON).
HISTORY_SCHEMA_VERSION = 1
#: Wersja schematu bazy SQLite (``PRAGMA user_version``). v2 dodaje lekkie kolumny metadanych,
#: dzięki którym lista historii i Dashboard nie deserializują pełnych payloadów; v3 (Etap 21)
#: dodaje osobną tabelę zapisanych analiz AI – snapshot audytu pozostaje niezmieniony; v4 dodaje
#: do metadanych liczbę problemów (błędy i ostrzeżenia), z której korzysta Dashboard – dotąd
#: Dashboard liczył także pozycje „do weryfikacji ręcznej”, więc pokazywał więcej niż wynik audytu.
DATABASE_SCHEMA_VERSION = 4
SNAPSHOT_FORMAT_VERSION = 1
#: 1.1 – profile reguł dopasowane do rzeczywistych rule_id (1.5.1); jedyna zmiana wyniku:
#: ux.nav.missing dostaje zamierzony profil „ważna” (≈0,5 pkt kategorii UX).
SCORING_METHODOLOGY_VERSION = "1.1"


class SnapshotStatus(Enum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class SnapshotCategory:
    key: str
    label: str
    score: int | None
    quality_label: str = ""
    availability: str = "no_data"
    configured_weight: float = 0.0
    effective_weight: float = 0.0


@dataclass(frozen=True)
class SnapshotEvidence:
    url: str = ""
    detail: str = ""
    snippet: str = ""
    selector: str = ""
    line: int | None = None
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SnapshotFinding:
    rule_id: str
    category: str
    title: str
    description: str
    recommendation: str
    severity: str
    status: str
    priority: str
    priority_score: float
    impacts: tuple[str, ...]
    effort: str
    quick_win: bool
    confidence: str
    affected_urls: tuple[str, ...]
    occurrences: int
    scope: str
    source: str
    manual_review: bool = False
    evidence: tuple[SnapshotEvidence, ...] = ()


@dataclass(frozen=True)
class SnapshotMetric:
    key: str
    label: str
    value: float | None
    unit: str = ""
    source: str = ""
    mode: str = ""


@dataclass(frozen=True)
class PageSnapshot:
    url: str
    normalized_url: str
    status: int | None
    depth: int
    kind: str
    score: int | None
    category_scores: tuple[SnapshotCategory, ...] = ()
    findings: tuple[SnapshotFinding, ...] = ()
    error: str = ""


@dataclass(frozen=True)
class SnapshotCoverage:
    key: str
    label: str
    status: str
    pages: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class AuditSnapshot:
    audit_id: str
    created_at: datetime
    finished_at: datetime
    target: str
    source_name: str
    audit_kind: str
    site_name: str
    domain: str
    app_version: str
    schema_version: int
    snapshot_version: int
    scoring_version: str
    status: SnapshotStatus
    analysed_pages: int
    skipped_pages: int
    duration_s: float
    overall_score: int | None
    quality_label: str
    categories: tuple[SnapshotCategory, ...]
    priority_counts: tuple[tuple[str, int], ...]
    quick_wins: tuple[str, ...]
    top_problems: tuple[str, ...]
    strengths: tuple[str, ...]
    coverage: tuple[SnapshotCoverage, ...]
    summary_headline: str
    summary_text: str
    findings: tuple[SnapshotFinding, ...]
    pages: tuple[PageSnapshot, ...]
    performance: tuple[SnapshotMetric, ...] = ()
    accessibility: tuple[tuple[str, int], ...] = ()
    ux: tuple[tuple[str, JsonScalar], ...] = ()
    structure: tuple[tuple[str, JsonScalar], ...] = ()
    options: dict[str, JsonValue] = field(default_factory=dict)
    methodology: dict[str, JsonValue] = field(default_factory=dict)
    source_data: dict[str, JsonValue] = field(default_factory=dict)

    def category(self, key: str) -> SnapshotCategory | None:
        return next((item for item in self.categories if item.key == key), None)

    def priority_count(self, key: str) -> int:
        return dict(self.priority_counts).get(key, 0)


@dataclass(frozen=True)
class SnapshotSummary:
    audit_id: str
    target: str
    site_name: str
    domain: str
    audit_kind: str
    finished_at: datetime
    overall_score: int | None
    categories: tuple[SnapshotCategory, ...]
    p1_count: int
    p2_count: int
    quick_win_count: int
    analysed_pages: int
    duration_s: float
    app_version: str
    status: str
    findings_count: int = 0
    critical_count: int = 0
    corrupt: bool = False  # payload nie przeszedł kontroli (suma kontrolna albo format)
    #: Problemy w rozumieniu wyniku audytu: ustalenia o statusie „błąd” albo „ostrzeżenie”
    #: (bez pozycji „do weryfikacji”); ``critical_problem_count`` – z nich o ważności krytycznej.
    problem_count: int = 0
    critical_problem_count: int = 0

    @property
    def group_key(self) -> str:
        """Grupa historii: domena witryny albo – dla audytu HTML bez domeny – nazwa źródła."""
        return self.domain or self.site_name or self.target

    @property
    def has_domain(self) -> bool:
        return bool(self.domain)


@dataclass(frozen=True)
class HistoryFilters:
    search: str = ""
    domain: str = ""
    audit_kind: str = ""
    minimum_score: int | None = None
    maximum_score: int | None = None
    has_p1: bool | None = None
    sort_by: str = "date"
    descending: bool = True
    limit: int | None = None
