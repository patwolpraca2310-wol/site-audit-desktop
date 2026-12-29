"""Model raportu (Etapy 16–18): jedno źródło danych dla wykresów, HTML i PDF.

``ReportDocument`` powstaje wyłącznie z zapisanego snapshotu audytu (oraz – opcjonalnie – z
gotowego wyniku porównania i metadanych historii). Zawiera już przycięte, oczyszczone z
sekretów i przetłumaczone na etykiety dane prezentacyjne, ale nie zawiera logiki interfejsu ani
stylu: renderery (SVG, HTML, PDF, podgląd Qt) tylko je wyświetlają. Moduł nie zależy od Qt.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

#: Wersja formatu ``ReportDocument`` (zmienia się, gdy zmienia się znaczenie pól).
REPORT_FORMAT_VERSION = 1


class ReportError(Exception):
    """Błąd generowania raportu z komunikatem dla użytkownika."""


class ReportKind(Enum):
    AUDIT = "audit"
    COMPARISON = "comparison"


class ReportType(Enum):
    """Typ raportu wybierany w sekcji Raporty (Etap 19: drugi typ – raport sprzedażowy)."""

    TECHNICAL = "technical"
    SALES = "sales"

    @property
    def label(self) -> str:
        return {"technical": "Pełny raport techniczny", "sales": "Raport sprzedażowy"}[self.value]


@dataclass(frozen=True)
class ReportLimits:
    """Limity prezentacji. Dane źródłowe w aplikacji i w snapshotcie pozostają pełne – raport
    klienta pokazuje skrócone zestawienia z informacją, ile pozycji pominięto."""

    top_problems: int = 10
    quick_wins: int = 8
    plan_items: int = 12
    section_findings: int = 12
    findings: int = 25  # zwięzłe karty w sekcji „Szczegóły pozostałych problemów”
    findings_table: int = 120  # wiersze tabeli wszystkich problemów
    urls_per_finding: int = 8  # bez opcji „pełna lista URL”
    all_urls_cap: int = 200  # górny limit adresów jednego problemu także przy pełnej liście
    evidence_per_finding: int = 3
    snippet_chars: int = 240
    text_chars: int = 900
    pages_table: int = 60  # wiersze tabeli podstron bez opcji „pełna lista URL”
    pages_table_cap: int = 1000
    page_details: int = 12  # karty stron z ważnymi problemami
    page_detail_issues: int = 5
    manual_review: int = 20
    performance_pages: int = 20
    comparison_items: int = 15  # pozycji na stan (resolved, new, improved, worsened)
    comparison_metrics: int = 40
    page_changes: int = 40
    history_points: int = 12
    chart_rows: int = 20  # najwięcej słupków jednego wykresu


@dataclass(frozen=True)
class ReportLogo:
    """Logo raportu – tylko bitmapy PNG/JPEG/GIF/WebP (SVG mogłoby zawierać skrypt)."""

    mime: str
    data: bytes = field(repr=False)

    MAX_BYTES = 2 * 1024 * 1024

    @classmethod
    def from_bytes(cls, data: bytes) -> ReportLogo:
        if len(data) > cls.MAX_BYTES:
            raise ReportError("Logo jest za duże (limit 2 MB).")
        signatures = (
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff", "image/jpeg"),
            (b"GIF87a", "image/gif"),
            (b"GIF89a", "image/gif"),
        )
        for signature, mime in signatures:
            if data.startswith(signature):
                return cls(mime, data)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return cls("image/webp", data)
        raise ReportError("Logo musi być plikiem PNG, JPEG, GIF albo WebP.")

    @property
    def data_uri(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"


@dataclass(frozen=True)
class ReportBranding:
    """Punkt rozszerzeń brandingu (logo, firma, kolory, stopka, kontakt).

    Wartości domyślne odpowiadają stylowi aplikacji. Kolory muszą mieć postać ``#RRGGBB`` –
    renderer odrzuca inne wartości, więc branding nie może wstrzyknąć CSS.
    """

    company_name: str = ""
    accent: str = "#6352D9"
    accent_secondary: str = "#3E86D9"
    footer_text: str = ""
    contact: str = ""


@dataclass(frozen=True)
class SalesContact:
    """Dane sekcji „Następny krok” raportu sprzedażowego – zwykłe ustawienia raportu (bez ofert
    cenowych i cennika). Sekcja pojawia się tylko wtedy, gdy wypełniono choć jedno pole."""

    company_name: str = ""
    email: str = ""
    phone: str = ""
    website: str = ""
    cta_text: str = ""

    @property
    def filled(self) -> bool:
        return any(
            value.strip()
            for value in (self.company_name, self.email, self.phone, self.website, self.cta_text)
        )


@dataclass(frozen=True)
class SalesLimits:
    """Limity raportu sprzedażowego – raport ma zostać krótki także dla dużej witryny."""

    problems: int = 5
    quick_wins: int = 5
    strengths: int = 3
    opportunities: int = 3
    opportunity_examples: int = 2
    plan_items: int = 3  # pozycje pokazane w każdym kroku „Co warto zrobić dalej”
    comparison_examples: int = 3
    recommendation_chars: int = 220
    title_chars: int = 140
    contact_chars: int = 120
    cta_chars: int = 400


@dataclass(frozen=True)
class ReportSettings:
    client_name: str = ""
    project_name: str = ""
    author: str = ""
    logo: ReportLogo | None = None
    show_manual_review: bool = True
    show_all_urls: bool = False
    show_technical_details: bool = True
    branding: ReportBranding = field(default_factory=ReportBranding)
    limits: ReportLimits = field(default_factory=ReportLimits)
    report_type: ReportType = ReportType.TECHNICAL
    contact: SalesContact = field(default_factory=SalesContact)  # tylko raport sprzedażowy
    sales_limits: SalesLimits = field(default_factory=SalesLimits)
    include_ai: bool = True  # dołącz zapisaną interpretację AI (jeśli istnieje) jako osobną sekcję


# --- części dokumentu ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportMeta:
    kind: ReportKind
    title: str
    site_name: str
    target: str  # adres albo nazwa źródła HTML (oczyszczone)
    target_url: str  # tylko adres http(s) – do linku; w innym przypadku pusty
    audit_kind: str  # "site" | "url" | "html"
    audit_kind_label: str
    audit_id: str
    finished_at: datetime
    generated_at: datetime
    audit_app_version: str
    generator_version: str
    scoring_version: str
    analysed_pages: int
    skipped_pages: int
    duration_s: float
    partial: bool
    client_name: str = ""
    project_name: str = ""
    author: str = ""
    scope: tuple[tuple[str, str], ...] = ()  # bezpieczne parametry zakresu audytu


@dataclass(frozen=True)
class ReportCategory:
    key: str
    label: str
    score: int | None
    quality_label: str
    tone: str  # "good" | "info" | "warn" | "bad" | "none" – do kolorów i ikon
    available: bool
    availability_label: str
    weight: float  # efektywna waga w wyniku ogólnym (0 dla braku danych)


@dataclass(frozen=True)
class ReportCount:
    key: str
    label: str
    value: int
    tone: str = ""


@dataclass(frozen=True)
class ReportEvidence:
    url: str
    detail: str
    snippet: str
    selector: str
    line: int | None


@dataclass(frozen=True)
class ReportFinding:
    rule_id: str
    anchor: str  # identyfikator kotwicy HTML (tylko [a-z0-9-])
    category: str
    category_label: str
    title: str
    description: str
    recommendation: str
    severity: str
    severity_label: str
    priority: str
    priority_label: str
    effort_label: str
    impacts: tuple[str, ...]
    confidence_label: str
    status_label: str
    scope_label: str
    source_label: str
    occurrences: int
    affected_pages: int
    urls: tuple[str, ...]
    urls_omitted: int
    evidence: tuple[ReportEvidence, ...]
    evidence_omitted: int
    quick_win: bool
    manual_review: bool
    # Surowe klucze zapisane w snapshotcie (raport sprzedażowy sortuje i opisuje po kluczach,
    # nie po etykietach): nakład pracy, pewność heurystyki i obszary wpływu.
    effort: str = ""
    confidence: str = ""
    impact_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReportFact:
    label: str
    value: str
    tone: str = ""


@dataclass(frozen=True)
class ReportSection:
    """Sekcja kategorii (SEO, Technical, Performance, Accessibility, UX i konwersja)."""

    key: str
    title: str
    category: ReportCategory | None
    intro: str
    facts: tuple[ReportFact, ...]
    findings: tuple[ReportFinding, ...]
    findings_total: int
    charts: tuple[str, ...] = ()  # klucze wykresów z ``ReportDocument.charts``
    note: str = ""


@dataclass(frozen=True)
class ReportPlanStage:
    key: str
    title: str
    description: str
    items: tuple[ReportFinding, ...]
    total: int


@dataclass(frozen=True)
class ReportCoverageItem:
    key: str
    label: str
    status: str  # "available" | "partial" | "no_data"
    status_label: str
    pages: int | None
    detail: str


@dataclass(frozen=True)
class ReportMetric:
    key: str
    label: str
    mode: str
    mode_label: str
    value: float | None
    display: str
    rating: str  # "good" | "needs_improvement" | "poor" | "unknown"
    rating_label: str
    good: float | None = None
    poor: float | None = None
    source: str = ""


@dataclass(frozen=True)
class ReportModeScore:
    mode: str
    label: str
    score: int | None
    pages: int  # liczba stron z poprawnym pomiarem w tym trybie
    rating: str


@dataclass(frozen=True)
class ReportPagePerformance:
    url: str
    mode_label: str
    score: int | None
    metrics: tuple[tuple[str, str], ...]  # (skrót metryki, wartość sformatowana)


@dataclass(frozen=True)
class ReportPerformance:
    modes: tuple[ReportModeScore, ...]
    lab: tuple[ReportMetric, ...]  # metryki laboratoryjne (dla witryny – mediana stron)
    field: tuple[ReportMetric, ...]  # dane rzeczywistych użytkowników (CrUX), jeśli były
    pages: tuple[ReportPagePerformance, ...]
    pages_omitted: int
    aggregated: bool  # True – wartości są medianą z kilku stron


@dataclass(frozen=True)
class ReportPage:
    url: str
    status: int | None
    score: int | None
    tone: str
    kind: str
    depth: int
    indexability: str  # etykieta albo „—”
    category_scores: tuple[tuple[str, int | None], ...]  # (klucz kategorii, wynik)
    problems: int
    top_issues: tuple[str, ...]  # tytuły najważniejszych problemów strony
    error: str = ""


@dataclass(frozen=True)
class ReportHistoryPoint:
    audit_id: str
    finished_at: datetime
    score: int | None
    quality_label: str
    current: bool


@dataclass(frozen=True)
class ReportDelta:
    key: str
    label: str
    before: str
    after: str
    delta: str
    state: str  # wartość ChangeState
    state_label: str
    numeric_before: float | None = None
    numeric_after: float | None = None


@dataclass(frozen=True)
class ReportChange:
    """Problem w porównaniu (rozwiązany, nowy, poprawiony, pogorszony)."""

    rule_id: str
    title: str
    category_label: str
    state: str
    state_label: str
    before: str  # krótki opis stanu przed (priorytet, severity, strony)
    after: str


@dataclass(frozen=True)
class ReportHighlight:
    title: str
    detail: str
    state: str


@dataclass(frozen=True)
class ReportPageChange:
    url: str
    before_score: int | None
    after_score: int | None
    before_status: int | None
    after_status: int | None
    state: str
    state_label: str


@dataclass(frozen=True)
class ReportComparison:
    before_audit_id: str
    after_audit_id: str
    before_finished_at: datetime
    after_finished_at: datetime
    before_site: str
    after_site: str
    overall: ReportDelta
    categories: tuple[ReportDelta, ...]
    counts: tuple[ReportCount, ...]  # resolved, new, improved, worsened, unchanged, manual
    top_improvements: tuple[ReportHighlight, ...]
    top_regressions: tuple[ReportHighlight, ...]
    changes: tuple[tuple[str, tuple[ReportChange, ...], int], ...]  # (stan, pozycje, łącznie)
    performance: tuple[ReportDelta, ...]
    performance_omitted: int
    accessibility: tuple[ReportDelta, ...]
    ux: tuple[ReportDelta, ...]
    structure: tuple[ReportDelta, ...]
    coverage: tuple[ReportDelta, ...]
    pages: tuple[ReportPageChange, ...]
    pages_omitted: int
    summary: str
    domain_warning: str


@dataclass(frozen=True)
class ReportChart:
    key: str
    title: str
    description: str  # tekst alternatywny (dostępność) i podpis
    svg: str


#: Stały opis sekcji AI w raportach – oddziela interpretację od wyników audytu.
AI_DISCLAIMER = (
    "Ta sekcja jest interpretacją AI przygotowaną na podstawie zapisanych wyników audytu. "
    "Nie zmienia wyników, ocen, priorytetów ani listy problemów – rozstrzygające są dane "
    "audytu w pozostałych sekcjach raportu. Tekst może zawierać uproszczenia; nie stanowi "
    "potwierdzenia zgodności z WCAG ani gwarancji pozycji w wyszukiwarce."
)


@dataclass(frozen=True)
class ReportAIRecommendation:
    title: str
    detail: str
    area_label: str


@dataclass(frozen=True)
class ReportAI:
    """Zapisana interpretacja AI (Etap 21) – osobna, oznaczona sekcja raportu.

    Powstaje wyłącznie z rekordu analizy zapisanego przy audycie (bez nowego zapytania do AI
    podczas eksportu). Teksty są oczyszczone ``Sanitizerem`` i escapowane przez renderer.
    """

    provider_label: str
    model_label: str
    generated_at: datetime
    executive_summary: str
    business_interpretation: str
    client_summary: str
    categories: tuple[tuple[str, str], ...]  # (etykieta kategorii, interpretacja)
    recommendations: tuple[ReportAIRecommendation, ...]
    implementation_order: tuple[str, ...]
    quick_wins_commentary: str
    strengths_commentary: str
    risk_notes: tuple[str, ...]
    data_gaps: tuple[str, ...] = ()
    comparison_summary: str = ""
    biggest_improvements: tuple[str, ...] = ()
    remaining_problems: tuple[str, ...] = ()
    regressions: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()  # wyniki lokalnej kontroli odpowiedzi (np. liczby spoza danych)
    disclaimer: str = AI_DISCLAIMER

    @property
    def is_comparison(self) -> bool:
        return bool(self.comparison_summary)

    @property
    def source_label(self) -> str:
        return f"{self.model_label} ({self.provider_label}), {self.generated_at:%d.%m.%Y %H:%M}"


@dataclass(frozen=True)
class ReportDocument:
    meta: ReportMeta
    settings: ReportSettings
    overall_score: int | None
    quality_label: str
    overall_tone: str
    headline: str
    summary_text: str
    categories: tuple[ReportCategory, ...]
    priorities: tuple[ReportCount, ...]
    severities: tuple[ReportCount, ...]
    manual_review_count: int
    quick_win_count: int
    top_problems: tuple[ReportFinding, ...]
    quick_wins: tuple[ReportFinding, ...]
    strengths: tuple[str, ...]
    improvement_areas: tuple[str, ...]
    plan: tuple[ReportPlanStage, ...]
    coverage: tuple[ReportCoverageItem, ...]
    sections: tuple[ReportSection, ...]
    performance: ReportPerformance | None
    accessibility: tuple[ReportCount, ...]  # liczniki impact axe-core (pusto – brak danych)
    accessibility_facts: tuple[ReportFact, ...]
    ux_facts: tuple[ReportFact, ...]
    structure_facts: tuple[ReportFact, ...]
    manual_review: tuple[ReportFinding, ...]
    manual_review_total: int
    findings: tuple[ReportFinding, ...]  # wszystkie problemy automatyczne (tabela, przycięta)
    findings_total: int
    finding_details: tuple[ReportFinding, ...]  # karty szczegółowe (bez Top Problems)
    pages: tuple[ReportPage, ...]
    pages_total: int
    page_details: tuple[ReportPage, ...]
    history: tuple[ReportHistoryPoint, ...]
    comparison: ReportComparison | None
    charts: tuple[ReportChart, ...]
    methodology: tuple[ReportFact, ...]
    limitations: tuple[str, ...]
    notes: tuple[str, ...]  # informacje o przycięciu list i innych ograniczeniach prezentacji
    format_version: int = REPORT_FORMAT_VERSION
    ai: ReportAI | None = None  # zapisana interpretacja AI (osobna sekcja), jeśli istnieje

    def chart(self, key: str) -> ReportChart | None:
        return next((item for item in self.charts if item.key == key), None)

    def section(self, key: str) -> ReportSection | None:
        return next((item for item in self.sections if item.key == key), None)

    @property
    def is_site(self) -> bool:
        return self.meta.audit_kind == "site"
