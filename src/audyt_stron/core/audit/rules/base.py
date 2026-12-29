"""Deklaracja reguł audytu.

Reguła to metadane (identyfikator, kategoria, tytuł, ważność, rekomendacja) i mała funkcja
sprawdzająca, która zwraca ``Outcome`` albo ``None`` („nie dotyczy tego dokumentu”).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from audyt_stron.core.audit.models import (
    IssueSource,
    Occurrence,
    Redirect,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.html.model import Element, HtmlDocument

#: Maksymalna liczba zapisanych wystąpień jednej reguły (pełna liczba trafia do ``count``).
MAX_OCCURRENCES = 25


@dataclass(frozen=True)
class RuleContext:
    """Informacje spoza dokumentu: adres strony i odpowiedź HTTP.

    W trybie HTML (kod wklejony lub z pliku) nie ma odpowiedzi HTTP – ``headers`` jest ``None``
    i reguły oparte na nagłówkach zwracają „nie dotyczy”.
    """

    base_url: str | None = None
    http_charset: str | None = None
    headers: Mapping[str, str] | None = None
    status: int | None = None
    requested_url: str | None = None
    redirects: tuple[Redirect, ...] = ()
    rendered: bool = False  # dokument pochodzi z przeglądarki (DOM po JavaScript)

    @property
    def has_http(self) -> bool:
        return self.headers is not None

    def header(self, name: str) -> str:
        return (self.headers or {}).get(name.lower(), "").strip()

    @property
    def is_https(self) -> bool:
        return bool(self.base_url) and urlsplit(self.base_url or "").scheme == "https"

    @property
    def host(self) -> str | None:
        return urlsplit(self.base_url).hostname if self.base_url else None


@dataclass(frozen=True)
class Outcome:
    status: RuleStatus
    message: str
    occurrences: tuple[Occurrence, ...] = ()
    count: int | None = None
    details: Mapping[str, object] = field(default_factory=dict)
    severity: Severity | None = None


Check = Callable[[HtmlDocument, RuleContext], Outcome | None]


@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: RuleCategory
    title: str
    description: str
    severity: Severity
    recommendation: str
    check: Check
    subcategory: str = ""
    source: IssueSource = IssueSource.HTML
    #: Reguła tylko podsumowuje stronę (np. liczba linków) – jej informacje nie są problemami
    #: i nie trafiają do zbiorczej listy problemów witryny.
    summary: bool = False


#: Podkategoria z identyfikatora reguły (drugi człon), gdy reguła nie podaje jej jawnie.
_SUBCATEGORIES = {
    "title": "Title",
    "description": "Meta description",
    "meta_robots": "Indeksowanie",
    "x_robots_tag": "Indeksowanie",
    "canonical": "Canonical",
    "hreflang": "Hreflang",
    "favicon": "Favicon",
    "h1": "Nagłówki",
    "headings": "Nagłówki",
    "open_graph": "Open Graph",
    "twitter_card": "Twitter Card",
    "json_ld": "Schema.org",
    "schema": "Schema.org",
    "links": "Linki",
    "img": "Obrazy",
    "images": "Obrazy",
    "alt": "Obrazy",
    "lang": "Język",
    "charset": "HTML",
    "viewport": "HTML",
    "doctype": "HTML",
    "meta_refresh": "HTML",
    "html_quality": "HTML",
    "ids": "HTML",
    "dom": "HTML",
    "base": "HTML",
    "deprecated": "HTML",
    "inline_handlers": "HTML",
    "http": "HTTP",
    "headers": "Nagłówki HTTP",
    "https": "HTTPS",
    "mixed_content": "HTTPS",
    "url": "URL",
    "resources": "Zasoby",
    "scripts": "Zasoby",
    "inline_styles": "Zasoby",
    "iframes": "Zasoby",
    "thin": "Treść",
    "words": "Treść",
}


def default_subcategory(rule_id: str, category: RuleCategory) -> str:
    parts = rule_id.split(".")
    return _SUBCATEGORIES.get(parts[1] if len(parts) > 1 else "", category.label)


RULES: list[Rule] = []


def rule(
    rule_id: str,
    category: RuleCategory,
    title: str,
    *,
    severity: Severity,
    description: str,
    recommendation: str,
    subcategory: str = "",
    source: IssueSource = IssueSource.HTML,
    summary: bool = False,
) -> Callable[[Check], Check]:
    """Rejestruje funkcję sprawdzającą jako regułę audytu."""

    def register(check: Check) -> Check:
        if any(existing.rule_id == rule_id for existing in RULES):
            raise ValueError(f"Zduplikowany identyfikator reguły: {rule_id}")
        RULES.append(
            Rule(
                rule_id,
                category,
                title,
                description,
                severity,
                recommendation,
                check,
                subcategory or default_subcategory(rule_id, category),
                source,
                summary,
            )
        )
        return check

    return register


# --- Pomocnicze konstruktory wyników ------------------------------------------------------


def occurrences(elements: Iterable[Element], note: str = "") -> tuple[Occurrence, ...]:
    found = []
    for element in elements:
        if len(found) >= MAX_OCCURRENCES:
            break
        found.append(Occurrence(element.snippet(), element.line or None, note))
    return tuple(found)


def passed(message: str, **details: object) -> Outcome:
    return Outcome(RuleStatus.PASS, message, details=details)


def info(message: str, items: Iterable[Element] = (), **details: object) -> Outcome:
    elements = list(items)
    return Outcome(RuleStatus.INFO, message, occurrences(elements), len(elements), details)


def found(
    status: RuleStatus,
    message: str,
    elements: Iterable[Element],
    *,
    severity: Severity | None = None,
    **details: object,
) -> Outcome:
    """Wynik z listą elementów, których dotyczy (ostrzeżenie albo błąd)."""
    items = list(elements)
    return Outcome(status, message, occurrences(items), len(items), details, severity)
