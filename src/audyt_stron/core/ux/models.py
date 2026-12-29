"""Modele Etapu 10. Moduł nie zależy od Qt ani od narzędzi pomiarowych."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from audyt_stron.core.audit.models import IssueScope, RuleStatus, Severity


class Confidence(Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def label(self) -> str:
        return {"high": "Wysoka", "medium": "Średnia", "low": "Niska"}[self.value]


class UxCategory(Enum):
    CTA = "cta"
    CONTACT = "contact"
    FORMS = "forms"
    NAVIGATION = "navigation"
    HERO = "hero"
    MOBILE = "mobile"
    TRUST = "trust"
    ECOMMERCE = "ecommerce"
    LOCAL = "local"
    STRUCTURE = "structure"

    @property
    def label(self) -> str:
        return {
            "cta": "CTA",
            "contact": "Kontakt",
            "forms": "Formularze",
            "navigation": "Nawigacja",
            "hero": "Pierwszy ekran",
            "mobile": "Mobile UX",
            "trust": "Zaufanie",
            "ecommerce": "E-commerce",
            "local": "Firma lokalna",
            "structure": "Struktura i czytelność",
        }[self.value]


class UxSource(Enum):
    HTML = "html"
    BROWSER = "browser"
    CRAWLER = "crawler"
    AXE = "axe"
    LIGHTHOUSE = "lighthouse"
    COMBINED = "combined"

    @property
    def label(self) -> str:
        return {
            "html": "kod HTML / DOM",
            "browser": "renderowany DOM i geometria",
            "crawler": "crawler i graf linków",
            "axe": "axe-core",
            "lighthouse": "Lighthouse",
            "combined": "połączone dane audytu",
        }[self.value]


@dataclass(frozen=True)
class UxOccurrence:
    element: str = ""
    snippet: str = ""
    selector: str = ""
    line: int | None = None
    note: str = ""
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class UxEvidence:
    url: str
    detail: str
    element: str = ""
    snippet: str = ""
    selector: str = ""
    line: int | None = None
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class CtaFact:
    text: str
    href: str
    kind: str
    location: str
    snippet: str = ""
    line: int | None = None


@dataclass(frozen=True)
class FormFact:
    selector: str
    fields: int
    required: int
    optional: int
    labels_missing: int
    submit: bool
    checkboxes: int
    consent_checkboxes: int
    textareas: int
    selects: int
    autocomplete_missing: int
    wrong_email_types: int
    wrong_phone_types: int
    long_text_fields: int
    required_info: bool = False
    snippet: str = ""


@dataclass(frozen=True)
class UxFacts:
    url: str
    h1_count: int = 0
    nav_count: int = 0
    nav_items: int = 0
    nav_targets: tuple[str, ...] = ()
    duplicate_nav_items: int = 0
    has_home_link: bool = False
    has_logo_link: bool = False
    has_breadcrumb: bool = False
    has_mobile_menu_hint: bool = False
    footer_links: int = 0
    has_main: bool = False
    long_paragraphs: int = 0
    trust_signals: tuple[str, ...] = ()
    is_local_business: bool = False
    page_type: str = "other"


@dataclass(frozen=True)
class ConversionFacts:
    url: str
    ctas: tuple[CtaFact, ...] = ()
    forms: tuple[FormFact, ...] = ()
    phone_numbers: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    tel_links: tuple[str, ...] = ()
    mailto_links: tuple[str, ...] = ()
    has_address: bool = False
    has_hours: bool = False
    has_map: bool = False
    has_service_area: bool = False
    has_contact_link: bool = False
    contact_in_footer: bool = False
    contact_on_home: bool = False
    has_company_data: bool = False
    has_nip: bool = False
    has_krs: bool = False
    social_media: tuple[str, ...] = ()
    is_ecommerce: bool = False
    has_price: bool = False
    has_cart_action: bool = False
    has_availability: bool = False
    has_variants: bool = False
    has_delivery: bool = False
    has_returns: bool = False
    has_cart: bool = False
    has_checkout: bool = False
    has_product_images: bool = False


@dataclass(frozen=True)
class BrowserUxFacts:
    url: str
    viewport: tuple[int, int] = (0, 0)
    main_top: float | None = None
    cta_above_fold: int = 0
    contact_above_fold: int = 0
    overlay_ratio: float = 0.0
    horizontal_overflow: float = 0.0
    overflowing_elements: tuple[UxOccurrence, ...] = ()
    small_touch_targets: int = 0
    sticky_elements: int = 0
    mobile_menu_visible: bool | None = None
    heuristic: bool = True
    error: str = ""


@dataclass(frozen=True)
class UxFinding:
    rule_id: str
    category: UxCategory
    subcategory: str
    title: str
    description: str
    severity: Severity
    status: RuleStatus
    affected_urls: tuple[str, ...]
    occurrences: tuple[UxOccurrence, ...]
    evidence: tuple[UxEvidence, ...]
    recommendation: str
    scope: IssueScope
    source: UxSource
    confidence: Confidence

    @property
    def occurrence_count(self) -> int:
        return len(self.occurrences) or len(self.evidence)

    @property
    def is_problem(self) -> bool:
        return self.status.is_problem


@dataclass(frozen=True)
class ManualReview:
    rule_id: str
    category: UxCategory
    subcategory: str
    title: str
    description: str
    severity: Severity
    status: RuleStatus
    affected_urls: tuple[str, ...]
    occurrences: tuple[UxOccurrence, ...]
    evidence: tuple[UxEvidence, ...]
    recommendation: str
    scope: IssueScope
    source: UxSource
    confidence: Confidence = Confidence.LOW


@dataclass(frozen=True)
class PageUxAudit:
    url: str
    ux_facts: UxFacts
    conversion_facts: ConversionFacts
    findings: tuple[UxFinding, ...] = ()
    manual_review: tuple[ManualReview, ...] = ()
    browser: BrowserUxFacts | None = None


@dataclass(frozen=True)
class SiteUxAudit:
    analysed: int = 0
    pages_without_cta: int = 0
    pages_without_contact: int = 0
    pages_with_forms: int = 0
    pages_with_navigation_issues: int = 0
    pages_with_mobile_issues: int = 0
    contact_page_exists: bool = False
    findings: tuple[UxFinding, ...] = ()
    manual_review: tuple[ManualReview, ...] = ()
    top_ux_issues: tuple[str, ...] = ()
    top_conversion_issues: tuple[str, ...] = ()
    global_issues: tuple[str, ...] = ()
    single_page_issues: tuple[str, ...] = ()
    measured_pages: int = 0
    selection_note: str = ""
    duration_s: float = 0.0
    tool_error: str = ""
    by_page: tuple[tuple[str, int], ...] = field(default_factory=tuple)
