"""Reguły treści SEO: ilość treści zależna od typu strony, stosunek tekstu do HTML, nadmiar
linków. Typ strony i progi „cienkiej treści” są heurystyczne (``core/seo/page_type.py``) –
nie ma jednego minimum słów dla każdej strony, a jakość merytoryczna nie jest oceniana."""

from __future__ import annotations

from audyt_stron.core.audit.models import RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import Outcome, RuleContext, passed, rule
from audyt_stron.core.html.model import HtmlDocument
from audyt_stron.core.net.rendering import assess_rendering
from audyt_stron.core.seo import extract
from audyt_stron.core.seo.page_type import (
    NEAR_EMPTY_WORDS,
    THIN_CONTENT_WORDS,
    PageType,
    classify_page,
)
from audyt_stron.core.text import plural_pl

LINKS_WARNING = 300
LINKS_INFO = 150


def _words(count: int) -> str:
    return f"{count} {plural_pl(count, 'słowo', 'słowa', 'słów')}"


@rule(
    "content.thin",
    RuleCategory.CONTENT,
    "Ilość treści (thin content)",
    severity=Severity.MEDIUM,
    description="Liczba słów treści głównej (bez menu, nagłówka i stopki) porównana z progiem "
    "dla rozpoznanego typu strony, np. artykuł 250, usługa 200, produkt 50, kontakt 15. Typ "
    "strony i progi są heurystyczne; jakość tekstu nie jest oceniana.",
    recommendation="Rozbuduj treść o informacje przydatne dla odwiedzających (opis oferty, "
    "odpowiedzi na pytania, szczegóły) albo połącz podobne, krótkie strony.",
    subcategory="Treść",
)
def check_thin_content(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if document.is_fragment and len(document.elements) < 20:
        return None
    guess = classify_page(context.base_url, document)
    count = len(extract.words(extract.main_content_text(document)))
    threshold = THIN_CONTENT_WORDS[guess.page_type]
    details: dict[str, object] = {
        "words": count,
        "page_type": guess.page_type.value,
        "page_type_description": guess.description,
        "threshold": threshold,
    }
    if count < threshold and not context.rendered and assess_rendering(document).needs_rendering:
        return Outcome(
            RuleStatus.UNVERIFIABLE,
            f"Treść główna: {_words(count)}, ale strona prawdopodobnie ładuje treść przez "
            "JavaScript – ilości treści nie da się ocenić bez renderowania.",
            details=details,
        )
    kind = guess.description
    if count < NEAR_EMPTY_WORDS and guess.page_type is not PageType.CONTACT:
        return Outcome(
            RuleStatus.WARNING,
            f"Strona jest praktycznie pusta: {_words(count)} treści głównej ({kind}).",
            details=details,
            severity=Severity.HIGH,
        )
    if count < threshold:
        return Outcome(
            RuleStatus.WARNING,
            f"Mało treści: {_words(count)} przy progu {threshold} dla typu „"
            f"{guess.page_type.label}” ({kind}; próg heurystyczny).",
            details=details,
        )
    return passed(f"Treść główna: {_words(count)} ({kind}).", **details)


@rule(
    "content.words",
    RuleCategory.CONTENT,
    "Treść a kod HTML",
    severity=Severity.LOW,
    description="Liczba słów całej strony i udział widocznego tekstu w kodzie HTML. Niski "
    "udział (np. poniżej 10%) oznacza zwykle dużo kodu przy małej ilości treści – to wskaźnik, "
    "nie błąd.",
    recommendation="Ogranicz nadmiarowy kod (osadzone skrypty i style) i dbaj o wartościową treść.",
    subcategory="Treść",
    summary=True,
)
def check_words(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not document.source_length:
        return None
    text = document.visible_text()
    ratio = len(text) / document.source_length
    total = len(extract.words(text))
    main = len(extract.words(extract.main_content_text(document)))
    details = {"words": total, "main_words": main, "text_ratio": round(ratio, 3)}
    return Outcome(
        RuleStatus.INFO,
        f"Słowa na stronie: {total} (treść główna: {main}); tekst to {ratio:.0%} kodu HTML.",
        details=details,
    )


@rule(
    "seo.links.too_many",
    RuleCategory.SEO,
    "Liczba linków na stronie",
    severity=Severity.LOW,
    description=f"Bardzo wiele linków (ponad {LINKS_WARNING}) rozprasza użytkowników i "
    "rozmywa znaczenie linkowania wewnętrznego.",
    recommendation="Ogranicz linki do najważniejszych (np. uprość rozbudowane menu i stopkę).",
    subcategory="Linkowanie wewnętrzne",
)
def check_too_many_links(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    anchors = [a for a in document.find_all("a") if a.has("href")]
    count = len(anchors)
    if count > LINKS_WARNING:
        return Outcome(RuleStatus.WARNING, f"Linków na stronie: {count}.", details={"links": count})
    if count > LINKS_INFO:
        return Outcome(
            RuleStatus.INFO, f"Dużo linków na stronie: {count}.", details={"links": count}
        )
    return None
