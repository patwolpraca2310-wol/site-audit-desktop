"""Modele danych modułu Performance (Etap 8) – stabilny kontrakt dla kolejnych etapów.

Zasady:

- wyniki Mobile i Desktop są przechowywane osobno (słowniki według ``FormFactor``),
- dane laboratoryjne (``LabRun`` – lokalny Lighthouse albo Lighthouse w PageSpeed Insights)
  i dane rzeczywistych użytkowników (``FieldData`` – Chrome UX Report) to osobne typy,
- źródło każdej liczby jest zapisane (``PerfSource``), a brak danych to ``None`` – nie zero.

Moduł nie zależy od Qt ani od innych części aplikacji.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum


class FormFactor(Enum):
    MOBILE = "mobile"
    DESKTOP = "desktop"

    @property
    def label(self) -> str:
        return {"mobile": "Mobile", "desktop": "Desktop"}[self.value]


class PerfSource(Enum):
    LIGHTHOUSE = "lighthouse"  # lokalny Lighthouse na tym komputerze
    PAGESPEED = "pagespeed"  # Google PageSpeed Insights API
    BROWSER = "browser"  # pomiar w przeglądarce (Playwright) bez ograniczania łącza i CPU

    @property
    def label(self) -> str:
        return {
            "lighthouse": "Lighthouse (lokalnie)",
            "pagespeed": "PageSpeed Insights (Google)",
            "browser": "Przeglądarka (Playwright)",
        }[self.value]


class DataKind(Enum):
    LAB = "lab"
    FIELD = "field"

    @property
    def label(self) -> str:
        return {
            "lab": "Dane laboratoryjne (symulacja)",
            "field": "Dane rzeczywistych użytkowników",
        }[self.value]


class Rating(Enum):
    GOOD = "good"
    NEEDS_IMPROVEMENT = "needs_improvement"
    POOR = "poor"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return {
            "good": "Dobry",
            "needs_improvement": "Wymaga poprawy",
            "poor": "Słaby",
            "unknown": "Brak danych",
        }[self.value]


@dataclass(frozen=True)
class MetricSpec:
    """Metryka z progami oceny (wartość ≤ ``good`` – dobra, > ``poor`` – słaba)."""

    key: str
    short: str
    name: str
    unit: str  # "ms" albo "" (CLS)
    good: float
    poor: float
    core_web_vital: bool
    description: str

    def rate(self, value: float | None) -> Rating:
        if value is None:
            return Rating.UNKNOWN
        if value <= self.good:
            return Rating.GOOD
        if value <= self.poor:
            return Rating.NEEDS_IMPROVEMENT
        return Rating.POOR


#: Progi Core Web Vitals (web.dev) i progi kolorów metryk laboratoryjnych Lighthouse.
METRICS: dict[str, MetricSpec] = {
    spec.key: spec
    for spec in (
        MetricSpec(
            "lcp",
            "LCP",
            "Largest Contentful Paint",
            "ms",
            2500,
            4000,
            True,
            "Czas wyświetlenia największego elementu treści (obrazu lub bloku tekstu).",
        ),
        MetricSpec(
            "cls",
            "CLS",
            "Cumulative Layout Shift",
            "",
            0.1,
            0.25,
            True,
            "Suma nieoczekiwanych przesunięć układu strony podczas ładowania.",
        ),
        MetricSpec(
            "inp",
            "INP",
            "Interaction to Next Paint",
            "ms",
            200,
            500,
            True,
            "Opóźnienie reakcji strony na interakcje użytkownika. Mierzone tylko u rzeczywistych "
            "użytkowników – pomiar laboratoryjny bez interakcji go nie dostarcza.",
        ),
        MetricSpec(
            "fcp",
            "FCP",
            "First Contentful Paint",
            "ms",
            1800,
            3000,
            False,
            "Czas wyświetlenia pierwszego fragmentu treści.",
        ),
        MetricSpec(
            "ttfb",
            "TTFB",
            "Time to First Byte",
            "ms",
            800,
            1800,
            False,
            "Czas do otrzymania pierwszego bajtu odpowiedzi serwera.",
        ),
        MetricSpec(
            "tbt",
            "TBT",
            "Total Blocking Time",
            "ms",
            200,
            600,
            False,
            "Łączny czas blokowania wątku głównego między FCP a TTI – laboratoryjny "
            "odpowiednik responsywności (INP).",
        ),
        MetricSpec(
            "si",
            "SI",
            "Speed Index",
            "ms",
            3400,
            5800,
            False,
            "Jak szybko treść strony jest wizualnie wypełniana podczas ładowania.",
        ),
        MetricSpec(
            "tti",
            "TTI",
            "Time to Interactive",
            "ms",
            3800,
            7300,
            False,
            "Czas do pełnej interaktywności (metryka pomocnicza – nie wpływa już na wynik "
            "Lighthouse).",
        ),
    )
}
LAB_METRICS = ("fcp", "lcp", "tbt", "cls", "si", "tti")
FIELD_METRICS = ("lcp", "inp", "cls", "fcp", "ttfb")
CORE_WEB_VITALS = ("lcp", "inp", "cls")


def rate_score(score: int | None) -> Rating:
    """Ocena Performance Score jak w Lighthouse: ≥ 90 dobra, 50–89 do poprawy, < 50 słaba."""
    if score is None:
        return Rating.UNKNOWN
    if score >= 90:
        return Rating.GOOD
    if score >= 50:
        return Rating.NEEDS_IMPROVEMENT
    return Rating.POOR


@dataclass(frozen=True)
class Metric:
    key: str
    value: float | None
    display: str = ""  # tekst z Lighthouse (np. „2,4 s”) albo sformatowany przez nas
    score: float | None = None  # ocena metryki w Lighthouse (0–1)
    rating: Rating = Rating.UNKNOWN

    @property
    def spec(self) -> MetricSpec:
        return METRICS[self.key]


@dataclass(frozen=True)
class AuditItem:
    """Wiersz szczegółów audytu Lighthouse: zasób albo element strony."""

    url: str = ""
    label: str = ""  # selektor, opis elementu albo nazwa dostawcy
    snippet: str = ""
    total_bytes: int | None = None
    wasted_bytes: int | None = None
    wasted_ms: float | None = None
    note: str = ""


@dataclass(frozen=True)
class LabAudit:
    """Sugestia (insight) albo diagnostyka Lighthouse – dane, a nie osobny „błąd”."""

    audit_id: str
    title: str
    description: str  # bez odnośników Markdown
    display: str
    score: float | None
    group: str  # "insights" albo "diagnostics"
    savings_ms: float | None = None
    savings_bytes: int | None = None
    metric_savings: Mapping[str, float] = field(default_factory=dict)
    items: tuple[AuditItem, ...] = ()

    @property
    def failed(self) -> bool:
        """Lighthouse uznaje audyt za zaliczony od wyniku 0,9."""
        return self.score is not None and self.score < 0.9


@dataclass(frozen=True)
class ResourceGroup:
    """Podział żądań i transferu według typu zasobu."""

    resource_type: str  # total, document, script, stylesheet, image, font, media, other, …
    label: str
    requests: int
    transfer_bytes: int


@dataclass(frozen=True)
class NetworkResource:
    url: str
    resource_type: str  # document, script, stylesheet, image, font, media, fetch, other
    transfer_bytes: int | None  # None – nieznany (np. zasób z innej domeny bez nagłówka TAO)
    resource_bytes: int | None = None
    status: int | None = None
    mime_type: str = ""
    third_party: bool = False
    entity: str = ""


@dataclass(frozen=True)
class ThirdParty:
    entity: str
    transfer_bytes: int
    main_thread_ms: float
    requests: int = 0


@dataclass(frozen=True)
class LabRun:
    """Jeden pomiar laboratoryjny (Lighthouse) strony w jednym trybie."""

    url: str
    form_factor: FormFactor
    source: PerfSource
    final_url: str = ""
    score: int | None = None
    metrics: Mapping[str, Metric] = field(default_factory=dict)
    audits: tuple[LabAudit, ...] = ()
    resource_groups: tuple[ResourceGroup, ...] = ()
    resources: tuple[NetworkResource, ...] = ()  # największe zasoby (malejąco)
    request_count: int | None = None
    transfer_bytes: int | None = None
    third_parties: tuple[ThirdParty, ...] = ()
    main_thread: tuple[tuple[str, float], ...] = ()  # kategoria pracy → ms
    main_thread_ms: float | None = None
    js_execution_ms: float | None = None
    dom_elements: int | None = None
    server_response_ms: float | None = None
    lcp_element: AuditItem | None = None  # element Largest Contentful Paint
    lcp_lazy_loaded: bool | None = None  # obraz LCP ma loading=lazy (None – nie dotyczy)
    layout_shifts: tuple[AuditItem, ...] = ()  # elementy przesunięć układu (CLS)
    lighthouse_version: str = ""
    fetched_at: str = ""
    conditions: str = ""  # opis emulacji urządzenia i ograniczeń sieci/CPU
    warnings: tuple[str, ...] = ()
    duration_s: float = 0.0
    error: str = ""
    error_code: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    def metric(self, key: str) -> Metric | None:
        return self.metrics.get(key)

    def value(self, key: str) -> float | None:
        metric = self.metrics.get(key)
        return metric.value if metric else None

    def audit(self, audit_id: str) -> LabAudit | None:
        return next((audit for audit in self.audits if audit.audit_id == audit_id), None)

    def group(self, resource_type: str) -> ResourceGroup | None:
        return next((g for g in self.resource_groups if g.resource_type == resource_type), None)


@dataclass(frozen=True)
class FieldMetric:
    """Metryka rzeczywistych użytkowników: 75. percentyl i udział ocen."""

    key: str
    percentile: float  # w jednostkach metryki (ms albo wartość CLS)
    rating: Rating
    good_share: float | None = None
    needs_improvement_share: float | None = None
    poor_share: float | None = None


@dataclass(frozen=True)
class FieldData:
    """Dane rzeczywistych użytkowników (Chrome UX Report) z PageSpeed Insights."""

    scope: str  # "url" – dla tego adresu, "origin" – dla całej domeny
    target: str
    overall: Rating
    metrics: Mapping[str, FieldMetric] = field(default_factory=dict)
    period: str = ""  # zakres dat, jeśli API go podało
    source: str = "Chrome UX Report (CrUX) przez PageSpeed Insights"
    origin_fallback: bool = False  # Google zwróciło dane domeny zamiast adresu

    @property
    def scope_label(self) -> str:
        return "ten adres" if self.scope == "url" else "cała domena (origin)"

    def value(self, key: str) -> float | None:
        metric = self.metrics.get(key)
        return metric.percentile if metric else None


@dataclass(frozen=True)
class PageSpeedResult:
    url: str
    form_factor: FormFactor
    lab: LabRun | None = None
    field_url: FieldData | None = None
    field_origin: FieldData | None = None
    error: str = ""
    skipped: str = ""  # powód, dla którego nie wysłano zapytania (np. adres lokalny)
    duration_s: float = 0.0

    @property
    def field(self) -> FieldData | None:
        return self.field_url or self.field_origin

    @property
    def ok(self) -> bool:
        return not self.error and not self.skipped


@dataclass(frozen=True)
class ImageInfo:
    """Obraz w renderowanym DOM (pozycja względem pierwszego ekranu i rozmiary)."""

    url: str
    loading: str  # wartość atrybutu loading ("" – brak)
    top: float  # położenie od góry dokumentu (px)
    width: float  # wyświetlany rozmiar (px)
    height: float
    natural_width: int
    natural_height: int
    transfer_bytes: int | None = None
    below_fold: bool = False


@dataclass(frozen=True)
class BrowserSnapshot:
    """Dane o zasobach z renderowania w przeglądarce (bez emulacji wolnego łącza)."""

    url: str
    viewport: tuple[int, int] = (0, 0)
    resources: tuple[NetworkResource, ...] = ()
    render_blocking: tuple[str, ...] = ()
    images: tuple[ImageInfo, ...] = ()
    fonts: tuple[str, ...] = ()  # rodziny czcionek wczytane przez stronę
    font_files: int = 0
    dom_elements: int = 0
    ttfb_ms: float | None = None
    dom_content_loaded_ms: float | None = None
    load_ms: float | None = None

    @property
    def request_count(self) -> int:
        return len(self.resources)

    @property
    def transfer_bytes(self) -> int:
        return sum(resource.transfer_bytes or 0 for resource in self.resources)


@dataclass(frozen=True)
class PagePerformance:
    """Wszystkie dane wydajności jednej strony – osobno dla każdego trybu i źródła."""

    url: str
    lab: Mapping[FormFactor, LabRun] = field(default_factory=dict)  # lokalny Lighthouse
    pagespeed: Mapping[FormFactor, PageSpeedResult] = field(default_factory=dict)
    browser: BrowserSnapshot | None = None
    tool_error: str = ""  # błąd konfiguracji narzędzi (np. brak Node.js) – pokazywany w UI
    selected_by: str = ""  # dlaczego strona trafiła do pomiaru (np. „strona główna”)
    modes: tuple[FormFactor, ...] = ()

    def lab_run(self, form_factor: FormFactor) -> LabRun | None:
        """Pomiar laboratoryjny trybu: lokalny Lighthouse, a gdy go brak – Lighthouse z PSI."""
        local = self.lab.get(form_factor)
        if local is not None and local.ok:
            return local
        psi = self.pagespeed.get(form_factor)
        if psi is not None and psi.lab is not None and psi.lab.ok:
            return psi.lab
        return local

    def field(self, form_factor: FormFactor) -> FieldData | None:
        psi = self.pagespeed.get(form_factor)
        return psi.field if psi else None

    def score(self, form_factor: FormFactor) -> int | None:
        run = self.lab_run(form_factor)
        return run.score if run is not None and run.ok else None


@dataclass(frozen=True)
class PageSelection:
    """Wybór stron do kosztownych pomiarów (limit ustawiony przez użytkownika)."""

    limit: int
    candidates: int
    selected: tuple[tuple[str, str], ...] = ()  # (adres, powód wyboru)
    heuristic: bool = False
    note: str = ""


@dataclass(frozen=True)
class ModeSummary:
    """Wyniki witryny dla jednego trybu (Mobile albo Desktop)."""

    form_factor: FormFactor
    pages: int = 0  # strony z poprawnym pomiarem
    failed: int = 0
    average_score: float | None = None
    median_score: float | None = None
    best: tuple[str, int] | None = None
    worst: tuple[str, int] | None = None
    average_lcp_ms: float | None = None
    average_cls: float | None = None
    average_tbt_ms: float | None = None
    average_inp_ms: float | None = None  # tylko z danych rzeczywistych użytkowników
    inp_pages: int = 0
    lcp_good: int = 0
    lcp_needs_improvement: int = 0
    lcp_poor: int = 0
    score_good: int = 0
    score_needs_improvement: int = 0
    score_poor: int = 0


@dataclass(frozen=True)
class SitePerformance:
    modes: tuple[FormFactor, ...]
    summaries: Mapping[FormFactor, ModeSummary] = field(default_factory=dict)
    pages: tuple[PagePerformance, ...] = ()
    selection: PageSelection | None = None
    top_issues: tuple[str, ...] = ()  # rule_id najczęstszych problemów wydajności
    tools: str = ""  # wersje użytych narzędzi
    tool_error: str = ""
    pagespeed_note: str = ""
    duration_s: float = 0.0
