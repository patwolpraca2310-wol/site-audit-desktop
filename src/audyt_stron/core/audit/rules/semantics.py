"""Reguły semantyki i identyfikatorów: obszary strony, duplikaty i puste id, elementy
interaktywne bez nazwy, tabindex, tytuły ramek."""

from __future__ import annotations

from collections import Counter

from audyt_stron.core.audit.models import RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    Outcome,
    RuleContext,
    found,
    occurrences,
    passed,
    rule,
)
from audyt_stron.core.audit.rules.names import accessible_name, is_hidden
from audyt_stron.core.html.model import HtmlDocument

LANDMARKS = ("header", "nav", "main", "footer")


@rule(
    "semantics.landmarks",
    RuleCategory.SEMANTICS,
    "Semantyczne obszary strony",
    severity=Severity.MEDIUM,
    description="Elementy <header>, <nav>, <main> i <footer> pozwalają szybko poruszać się po "
    "stronie czytnikiem ekranu i porządkują strukturę dokumentu.",
    recommendation="Umieść główną treść w jednym <main>, menu w <nav>, a nagłówek i stopkę "
    "w <header> i <footer>.",
)
def check_landmarks(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if document.is_fragment and len(document.elements) < 20:
        return None
    counts = {tag: len(document.find_all(tag)) for tag in LANDMARKS}
    counts["main"] += sum(1 for e in document.elements if e.attr("role").lower() == "main")
    extra = {tag: len(document.find_all(tag)) for tag in ("article", "section", "aside")}
    details = {**counts, **extra}
    missing = [tag for tag in LANDMARKS if not counts[tag]]
    if counts["main"] == 0:
        return Outcome(
            RuleStatus.WARNING,
            f"Brak elementu <main>. Brakujące obszary: {', '.join(missing)}.",
            details=details,
        )
    if counts["main"] > 1:
        mains = document.find_all("main")
        return Outcome(
            RuleStatus.WARNING,
            f"Elementów <main>: {counts['main']} (powinien być jeden).",
            occurrences(mains),
            len(mains),
            details,
        )
    if missing:
        return Outcome(
            RuleStatus.INFO, f"Brakujące obszary: {', '.join(missing)}.", details=details
        )
    summary = ", ".join(f"{t}: {c}" for t, c in extra.items() if c)
    return passed(
        f"Strona ma header, nav, main i footer{f' ({summary})' if summary else ''}.", **details
    )


@rule(
    "tech.ids.duplicate",
    RuleCategory.TECHNICAL,
    "Zduplikowane identyfikatory (id)",
    severity=Severity.MEDIUM,
    description="Wartość id musi być unikalna – duplikaty psują etykiety formularzy, kotwice "
    "i skrypty.",
    recommendation="Nadaj każdemu elementowi unikalne id.",
)
def check_duplicate_ids(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    ids = [e.attr("id") for e in document.elements if e.attr("id")]
    if not ids:
        return None
    counts = Counter(ids)
    duplicated = {value for value, count in counts.items() if count > 1}
    if duplicated:
        elements = [e for e in document.elements if e.attr("id") in duplicated]
        return found(
            RuleStatus.ERROR,
            f"Zduplikowane id: {', '.join(sorted(duplicated)[:8])}"
            f"{' …' if len(duplicated) > 8 else ''}.",
            elements,
            duplicated=sorted(duplicated),
        )
    return passed(f"Identyfikatory ({len(ids)}) są unikalne.")


@rule(
    "tech.ids.empty",
    RuleCategory.TECHNICAL,
    "Puste identyfikatory (id)",
    severity=Severity.LOW,
    description="Pusty atrybut id jest niepoprawny.",
    recommendation="Usuń pusty atrybut id albo nadaj mu wartość.",
)
def check_empty_ids(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    empty = [e for e in document.elements if e.has("id") and not e.attr("id")]
    if not empty:
        return None
    return found(RuleStatus.WARNING, f"Puste atrybuty id: {len(empty)}.", empty)


@rule(
    "a11y.interactive.no_name",
    RuleCategory.ACCESSIBILITY,
    "Elementy interaktywne bez nazwy",
    severity=Severity.HIGH,
    description='Elementy z role="button"/"link" albo z obsługą kliknięcia (onclick) muszą '
    "mieć czytelną nazwę.",
    recommendation="Dodaj tekst lub aria-label; zamiast <div onclick> użyj <button>.",
)
def check_interactive_names(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    interactive = [
        e
        for e in document.elements
        if e.tag not in ("a", "button", "input", "select", "textarea")
        and (e.attr("role").lower() in ("button", "link", "tab", "menuitem") or e.has("onclick"))
        and not is_hidden(e)
    ]
    if not interactive:
        return None
    unnamed = [e for e in interactive if not accessible_name(e, document)]
    clickable_divs = [e for e in interactive if e.has("onclick") and not e.attr("role")]
    if unnamed:
        return found(RuleStatus.ERROR, f"Elementy interaktywne bez nazwy: {len(unnamed)}.", unnamed)
    if clickable_divs:
        return found(
            RuleStatus.WARNING,
            f"Klikalne elementy bez roli (np. <div onclick>): {len(clickable_divs)}.",
            clickable_divs,
            severity=Severity.MEDIUM,
        )
    return passed("Elementy interaktywne mają nazwy.")


@rule(
    "a11y.tabindex",
    RuleCategory.ACCESSIBILITY,
    "Dodatni tabindex",
    severity=Severity.LOW,
    description="tabindex większy od 0 zmienia naturalną kolejność poruszania się klawiszem Tab.",
    recommendation='Używaj tylko tabindex="0" lub "-1" i ustal kolejność kolejnością w HTML.',
)
def check_tabindex(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    positive = [
        e
        for e in document.elements
        if e.attr("tabindex").lstrip("-").isdigit() and int(e.attr("tabindex")) > 0
    ]
    if not positive:
        return None
    return found(RuleStatus.WARNING, f"Elementy z dodatnim tabindex: {len(positive)}.", positive)


@rule(
    "a11y.iframe.title",
    RuleCategory.ACCESSIBILITY,
    "Tytuły ramek (iframe)",
    severity=Severity.MEDIUM,
    description="Ramka <iframe> potrzebuje atrybutu title opisującego jej zawartość.",
    recommendation='Dodaj title, np. <iframe title="Mapa dojazdu">.',
)
def check_iframe_titles(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    frames = [f for f in document.find_all("iframe") if not is_hidden(f)]
    if not frames:
        return None
    untitled = [f for f in frames if not (f.attr("title") or f.attr("aria-label"))]
    if untitled:
        return found(
            RuleStatus.WARNING, f"Ramki bez title: {len(untitled)} z {len(frames)}.", untitled
        )
    return passed("Wszystkie ramki mają tytuł.")
