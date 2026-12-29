"""Reguły nagłówków: H1, puste nagłówki, hierarchia i jej przeskoki, liczba nagłówków."""

from __future__ import annotations

from audyt_stron.core.audit.models import Occurrence, RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    MAX_OCCURRENCES,
    Outcome,
    RuleContext,
    found,
    info,
    passed,
    rule,
)
from audyt_stron.core.html.model import Element, HtmlDocument
from audyt_stron.core.seo import extract

HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def _headings(document: HtmlDocument) -> list[Element]:
    return document.find_all(*HEADINGS)


def _level(heading: Element) -> int:
    return int(heading.tag[1])


@rule(
    "seo.h1",
    RuleCategory.SEO,
    "Nagłówek H1",
    severity=Severity.HIGH,
    description="Strona powinna mieć jeden nagłówek H1 opisujący jej główny temat.",
    recommendation="Użyj dokładnie jednego H1 z najważniejszą frazą strony; pozostałe sekcje "
    "oznacz H2–H6.",
)
def check_h1(document: HtmlDocument, context: RuleContext) -> Outcome:
    h1 = document.find_all("h1")
    if not h1:
        return Outcome(RuleStatus.ERROR, "Brak nagłówka H1.")
    if len(h1) > 1:
        return found(RuleStatus.WARNING, f"Strona ma {len(h1)} nagłówki H1.", h1)
    text = h1[0].text(include_alt=True)
    if not text:
        return found(RuleStatus.ERROR, "Nagłówek H1 jest pusty.", h1)
    return passed(f"H1: „{text[:120]}”.", h1=text)


@rule(
    "content.headings.empty",
    RuleCategory.CONTENT,
    "Puste nagłówki",
    severity=Severity.MEDIUM,
    description="Nagłówek bez tekstu nic nie mówi czytnikom ekranu ani wyszukiwarkom.",
    recommendation="Uzupełnij tekst nagłówków albo zamień je na zwykłe elementy, jeśli pełnią "
    "tylko rolę ozdobną.",
)
def check_empty_headings(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    headings = _headings(document)
    if not headings:
        return None
    empty = [h for h in headings if not h.text(include_alt=True) and not h.attr("aria-label")]
    if empty:
        return found(RuleStatus.WARNING, f"Puste nagłówki: {len(empty)}.", empty)
    return passed("Wszystkie nagłówki mają tekst.")


@rule(
    "a11y.headings.hierarchy",
    RuleCategory.ACCESSIBILITY,
    "Hierarchia nagłówków",
    severity=Severity.MEDIUM,
    description="Nagłówki powinny tworzyć logiczny spis treści bez przeskakiwania poziomów "
    "(np. z H2 od razu do H4).",
    recommendation="Uporządkuj poziomy nagłówków tak, by każdy kolejny był najwyżej o jeden "
    "poziom niższy od poprzedniego.",
)
def check_heading_hierarchy(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    headings = _headings(document)
    if not headings:
        return None
    skips: list[Occurrence] = []
    previous = 0
    for heading in headings:
        level = _level(heading)
        if previous and level > previous + 1 and len(skips) < MAX_OCCURRENCES:
            skips.append(
                Occurrence(heading.snippet(), heading.line or None, f"H{previous} → H{level}")
            )
        previous = level
    first = _level(headings[0])
    if skips:
        return Outcome(
            RuleStatus.WARNING,
            f"Przeskoki poziomów nagłówków: {len(skips)}.",
            tuple(skips),
            len(skips),
        )
    if first != 1:
        return info(f"Pierwszy nagłówek to H{first}, a nie H1.", headings[:1])
    return passed("Hierarchia nagłówków jest poprawna.")


@rule(
    "content.headings.outline",
    RuleCategory.CONTENT,
    "Struktura nagłówków",
    severity=Severity.LOW,
    description="Liczba nagłówków na każdym poziomie – szybki obraz struktury treści.",
    recommendation="Dziel dłuższe treści na sekcje z nagłówkami H2 i H3.",
    summary=True,
)
def check_outline(document: HtmlDocument, context: RuleContext) -> Outcome:
    counts = {tag.upper(): len(document.find_all(tag)) for tag in HEADINGS}
    total = sum(counts.values())
    summary = ", ".join(f"{tag}: {count}" for tag, count in counts.items() if count) or "brak"
    if total == 0:
        return Outcome(
            RuleStatus.WARNING, "Dokument nie zawiera żadnych nagłówków.", details=counts
        )
    if counts["H2"] == 0 and len(document.visible_text()) > 1500:
        return Outcome(
            RuleStatus.INFO,
            f"Długa treść bez nagłówków H2 ({summary}).",
            details=counts,
        )
    return Outcome(RuleStatus.INFO, f"Nagłówków: {total} ({summary}).", details=counts)


@rule(
    "seo.h1.title_relation",
    RuleCategory.SEO,
    "Zgodność H1 z tytułem",
    severity=Severity.LOW,
    description="H1 i title powinny opisywać ten sam temat (nie muszą być identyczne). Ocena "
    "opiera się na wspólnych słowach – to heurystyka, nie ocena merytoryczna.",
    recommendation="Upewnij się, że H1 i title dotyczą tego samego tematu strony.",
)
def check_h1_title_relation(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    title = extract.title_text(document)
    headings = [text for text in extract.h1_texts(document) if text]
    if not title or len(headings) != 1:
        return None
    title_words = {w for w in extract.words(title) if len(w) > 2}
    h1_words = {w for w in extract.words(headings[0]) if len(w) > 2}
    if not title_words or not h1_words:
        return None
    if title.strip().lower() == headings[0].strip().lower():
        return passed("H1 jest identyczny z tytułem strony.")
    shared = title_words & h1_words
    if shared:
        return passed(f"H1 i title mają wspólne słowa ({', '.join(sorted(shared)[:5])}).")
    return Outcome(
        RuleStatus.INFO,
        f"H1 („{headings[0][:80]}”) i title („{title[:80]}”) nie mają wspólnych słów – "
        "sprawdź, czy opisują ten sam temat.",
        details={"h1": headings[0], "title": title},
    )
