"""Reguły linków: wewnętrzne i zewnętrzne, linki bez tekstu, puste href, nofollow, mailto, tel."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

from audyt_stron.core.audit.models import RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    Outcome,
    RuleContext,
    found,
    passed,
    rule,
)
from audyt_stron.core.audit.rules.names import accessible_name, is_hidden
from audyt_stron.core.html.model import Element, HtmlDocument

GENERIC_TEXTS = frozenset(
    {
        "kliknij",
        "kliknij tutaj",
        "tutaj",
        "więcej",
        "czytaj więcej",
        "zobacz więcej",
        "link",
        "click here",
        "here",
        "more",
        "read more",
    }
)


def _anchors(document: HtmlDocument) -> list[Element]:
    return [a for a in document.find_all("a") if a.has("href")]


def classify_link(href: str, context: RuleContext, document: HtmlDocument) -> str:
    """Rodzaj linku: internal, external, mailto, tel, javascript, anchor, empty, other."""
    value = href.strip()
    lowered = value.lower()
    if not value:
        return "empty"
    for scheme in ("mailto", "tel", "javascript"):
        if lowered.startswith(f"{scheme}:"):
            return scheme
    if value.startswith("#"):
        return "anchor"
    base = _base_href(document, context)
    absolute = urljoin(base, value) if base else value
    parts = urlsplit(absolute)
    if parts.scheme and parts.scheme not in ("http", "https"):
        return "other"
    if not parts.netloc:
        return "internal"
    host = (parts.hostname or "").removeprefix("www.")
    own = (urlsplit(base).hostname or "").removeprefix("www.") if base else ""
    return "internal" if own and host == own else "external"


def _base_href(document: HtmlDocument, context: RuleContext) -> str | None:
    base = document.first("base")
    if base is not None and base.attr("href"):
        return urljoin(context.base_url or "", base.attr("href")) or None
    return context.base_url


@rule(
    "links.summary",
    RuleCategory.SEO,
    "Linki na stronie",
    severity=Severity.LOW,
    description="Podział linków na wewnętrzne, zewnętrzne, e-mail i telefoniczne. Bez adresu "
    "strony (tryb HTML) linki absolutne są traktowane jako zewnętrzne.",
    recommendation="Linkuj wewnętrznie do ważnych podstron, aby ułatwić nawigację i indeksowanie.",
    summary=True,
)
def check_links_summary(document: HtmlDocument, context: RuleContext) -> Outcome:
    counts: dict[str, int] = {}
    for anchor in _anchors(document):
        kind = classify_link(anchor.attr("href"), context, document)
        counts[kind] = counts.get(kind, 0) + 1
    labels = {
        "internal": "wewnętrzne",
        "external": "zewnętrzne",
        "mailto": "e-mail",
        "tel": "telefon",
        "anchor": "kotwice",
    }
    summary = ", ".join(f"{labels[k]}: {counts[k]}" for k in labels if counts.get(k))
    total = sum(counts.values())
    if total == 0:
        return Outcome(RuleStatus.INFO, "Brak linków na stronie.", details=counts)
    if not counts.get("internal") and context.base_url:
        return Outcome(RuleStatus.WARNING, f"Brak linków wewnętrznych ({summary}).", details=counts)
    return Outcome(RuleStatus.INFO, f"Linków: {total} ({summary}).", details=counts)


@rule(
    "a11y.links.no_text",
    RuleCategory.ACCESSIBILITY,
    "Linki bez czytelnego tekstu",
    severity=Severity.HIGH,
    description="Link bez tekstu (np. sama ikona) jest niezrozumiały dla czytnika ekranu.",
    recommendation="Dodaj tekst linku, aria-label albo alt obrazu wewnątrz linku.",
)
def check_links_without_text(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    anchors = [a for a in _anchors(document) if not is_hidden(a)]
    if not anchors:
        return None
    empty = [a for a in anchors if not accessible_name(a, document)]
    if empty:
        return found(RuleStatus.ERROR, f"Linki bez tekstu: {len(empty)}.", empty)
    return passed("Wszystkie linki mają czytelny tekst.")


@rule(
    "links.empty_href",
    RuleCategory.SEO,
    "Puste lub niedziałające odnośniki",
    severity=Severity.MEDIUM,
    description="Linki z pustym href, samym „#” lub „javascript:” nie prowadzą do żadnej strony.",
    recommendation="Podaj prawidłowy adres albo użyj przycisku <button> dla akcji na stronie.",
)
def check_empty_href(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    anchors = document.find_all("a")
    if not anchors:
        return None
    broken = [
        a
        for a in anchors
        if a.has("href")
        and (a.attr("href") in ("", "#") or a.attr("href").lower().startswith("javascript:"))
    ]
    if broken:
        return found(RuleStatus.WARNING, f"Linki bez docelowego adresu: {len(broken)}.", broken)
    return passed("Wszystkie linki mają docelowy adres.")


@rule(
    "seo.links.nofollow",
    RuleCategory.SEO,
    "Linki nofollow",
    severity=Severity.LOW,
    description='rel="nofollow" prosi wyszukiwarki o niepodążanie za linkiem. Na linkach '
    "wewnętrznych zwykle jest niepotrzebny.",
    recommendation="Usuń nofollow z linków wewnętrznych do stron, które mają być indeksowane.",
)
def check_nofollow(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    nofollow = [a for a in _anchors(document) if "nofollow" in a.attr("rel").lower().split()]
    if not nofollow:
        return None
    internal = [
        a for a in nofollow if classify_link(a.attr("href"), context, document) == "internal"
    ]
    if internal:
        return found(
            RuleStatus.WARNING,
            f"Wewnętrzne linki z nofollow: {len(internal)} (wszystkich nofollow: {len(nofollow)}).",
            internal,
            severity=Severity.LOW,
        )
    return found(RuleStatus.INFO, f"Linki zewnętrzne z nofollow: {len(nofollow)}.", nofollow)


@rule(
    "a11y.links.generic_text",
    RuleCategory.ACCESSIBILITY,
    "Mało opisowe teksty linków",
    severity=Severity.LOW,
    description="Teksty w rodzaju „kliknij tutaj” czy „więcej” nie mówią, dokąd prowadzi link.",
    recommendation="Opisz cel linku, np. „Zobacz cennik usług” zamiast „więcej”.",
)
def check_generic_link_text(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    anchors = _anchors(document)
    if not anchors:
        return None
    generic = [
        a
        for a in anchors
        if a.text().lower().strip(" .…»›>") in GENERIC_TEXTS and not a.attr("aria-label")
    ]
    if generic:
        return found(RuleStatus.WARNING, f"Mało opisowe linki: {len(generic)}.", generic)
    return passed("Teksty linków są opisowe.")


@rule(
    "security.links.target_blank",
    RuleCategory.SECURITY,
    "Linki otwierane w nowej karcie",
    severity=Severity.LOW,
    description='target="_blank" bez rel="noopener" w starszych przeglądarkach daje nowej '
    "karcie dostęp do strony źródłowej.",
    recommendation='Dodaj rel="noopener noreferrer" do linków z target="_blank".',
)
def check_target_blank(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    blank = [a for a in _anchors(document) if a.attr("target").lower() == "_blank"]
    if not blank:
        return None
    unsafe = [
        a for a in blank if not {"noopener", "noreferrer"} & set(a.attr("rel").lower().split())
    ]
    if unsafe:
        return found(RuleStatus.INFO, f"Linki _blank bez noopener: {len(unsafe)}.", unsafe)
    return passed('Linki otwierane w nowej karcie mają rel="noopener".')
