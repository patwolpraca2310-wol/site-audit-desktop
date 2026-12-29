"""Reguły obrazów: teksty alternatywne, lazy loading, wymiary i podsumowanie."""

from __future__ import annotations

from audyt_stron.core.audit.models import RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    Outcome,
    RuleContext,
    found,
    info,
    passed,
    rule,
)
from audyt_stron.core.audit.rules.names import is_hidden
from audyt_stron.core.html.model import HtmlDocument

LAZY_FROM = 4  # od tylu obrazów warto rozważać lazy loading


@rule(
    "a11y.img.alt_missing",
    RuleCategory.ACCESSIBILITY,
    "Obrazy bez atrybutu alt",
    severity=Severity.HIGH,
    description="Atrybut alt opisuje obraz osobom korzystającym z czytników ekranu i "
    "wyszukiwarkom.",
    recommendation="Dodaj alt z opisem treści obrazu; dla obrazów czysto dekoracyjnych użyj "
    'alt="".',
)
def check_alt_missing(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    images = document.find_all("img")
    if not images:
        return None
    missing = [img for img in images if not img.has("alt") and not is_hidden(img)]
    if missing:
        return found(RuleStatus.ERROR, f"Obrazy bez alt: {len(missing)} z {len(images)}.", missing)
    return passed(f"Wszystkie obrazy ({len(images)}) mają atrybut alt.")


@rule(
    "a11y.img.alt_empty",
    RuleCategory.ACCESSIBILITY,
    "Obrazy z pustym alt",
    severity=Severity.LOW,
    description="Pusty alt jest poprawny dla obrazów dekoracyjnych, ale błędny dla obrazów "
    "niosących treść. Z samego HTML nie da się tego rozstrzygnąć.",
    recommendation="Sprawdź, czy obrazy z pustym alt są wyłącznie ozdobne.",
)
def check_alt_empty(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    empty = [img for img in document.find_all("img") if img.has("alt") and not img.attr("alt")]
    if not empty:
        return None
    return info(f"Obrazy z pustym alt: {len(empty)} – sprawdź, czy są dekoracyjne.", empty)


@rule(
    "a11y.alt.other_elements",
    RuleCategory.ACCESSIBILITY,
    "Tekst alternatywny innych elementów",
    severity=Severity.HIGH,
    description='Tekstu alternatywnego wymagają także <input type="image">, <area> w mapach '
    'obrazów oraz elementy z role="img".',
    recommendation='Dodaj alt (input, area) albo aria-label (role="img").',
)
def check_other_alt(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    candidates = [
        e
        for e in document.elements
        if (e.tag == "input" and e.attr("type").lower() == "image")
        or (e.tag == "area" and e.has("href"))
        or e.attr("role").lower() == "img"
    ]
    if not candidates:
        return None
    missing = [
        e
        for e in candidates
        if not (e.attr("alt") or e.attr("aria-label") or e.attr("aria-labelledby"))
    ]
    if missing:
        return found(
            RuleStatus.ERROR, f"Elementy bez tekstu alternatywnego: {len(missing)}.", missing
        )
    return passed("Elementy graficzne mają tekst alternatywny.")


@rule(
    "perf.img.lazy_loading",
    RuleCategory.PERFORMANCE,
    "Leniwe ładowanie obrazów",
    severity=Severity.LOW,
    description='loading="lazy" odkłada pobieranie obrazów spoza ekranu i przyspiesza '
    "wczytanie strony. Które obrazy są poza ekranem, wymaga renderowania – ocena jest "
    "przybliżona.",
    recommendation='Dodaj loading="lazy" do obrazów niżej na stronie (nie do głównego obrazu '
    "na górze).",
)
def check_lazy_loading(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    images = document.find_all("img")
    if len(images) < LAZY_FROM:
        return None
    eager = [img for img in images[1:] if img.attr("loading").lower() != "lazy"]
    lazy = len(images) - 1 - len(eager)
    if eager:
        return found(
            RuleStatus.INFO,
            f'Obrazów bez loading="lazy": {len(eager)} (pominięto pierwszy obraz).',
            eager,
            lazy=lazy,
        )
    return passed("Obrazy poniżej pierwszego używają leniwego ładowania.")


@rule(
    "perf.img.dimensions",
    RuleCategory.PERFORMANCE,
    "Wymiary obrazów",
    severity=Severity.LOW,
    description="Atrybuty width i height rezerwują miejsce na obraz i ograniczają przesuwanie "
    "się treści podczas ładowania.",
    recommendation="Podaj width i height (albo zarezerwuj miejsce w CSS przez aspect-ratio).",
)
def check_dimensions(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    images = document.find_all("img")
    if not images:
        return None
    missing = [img for img in images if not (img.has("width") and img.has("height"))]
    if missing:
        return found(RuleStatus.INFO, f"Obrazy bez width/height: {len(missing)}.", missing)
    return passed("Wszystkie obrazy mają wymiary.")


@rule(
    "content.images.summary",
    RuleCategory.CONTENT,
    "Obrazy na stronie",
    severity=Severity.LOW,
    description="Liczba obrazów i ich podstawowe atrybuty.",
    recommendation="Dbaj o opisy alt i lekkie formaty (WebP, AVIF).",
    summary=True,
)
def check_images_summary(document: HtmlDocument, context: RuleContext) -> Outcome:
    images = document.find_all("img")
    pictures = len(document.find_all("picture"))
    svgs = len(document.find_all("svg"))
    return Outcome(
        RuleStatus.INFO,
        f"Obrazy <img>: {len(images)}, <picture>: {pictures}, <svg>: {svgs}.",
        details={"img": len(images), "picture": pictures, "svg": svgs},
    )
