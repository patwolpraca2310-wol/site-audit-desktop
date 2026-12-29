"""Reguły treści i konwersji: wezwania do działania (CTA), adresy e-mail i numery telefonów.

Wykrywanie CTA i numerów telefonów jest heurystyczne – wyniki są informacjami, nie oceną.
"""

from __future__ import annotations

import re

from audyt_stron.core.audit.models import Occurrence, RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import MAX_OCCURRENCES, Outcome, RuleContext, rule
from audyt_stron.core.html.model import HtmlDocument

CTA_PHRASES = (
    "kup",
    "zamów",
    "zamow",
    "dodaj do koszyka",
    "kontakt",
    "skontaktuj",
    "napisz",
    "zadzwoń",
    "zadzwon",
    "umów",
    "umow",
    "zarezerwuj",
    "zapisz się",
    "zapisz sie",
    "zarejestruj",
    "pobierz",
    "wypróbuj",
    "sprawdź ofertę",
    "wyceń",
    "wycena",
    "zapytaj",
    "wyślij",
    "buy",
    "order",
    "contact",
    "sign up",
    "subscribe",
    "download",
    "get started",
    "book",
    "try",
)
# Początek tylko na granicy „słowa” i ograniczone długości – bez tego długi ciąg znaków bez „@”
# (np. zakodowane dane w tekście) powodował kwadratowe cofanie wyrażenia.
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.[a-zA-Z]{2,24}")
_PHONE = re.compile(
    r"(?<![\w/])(?:\+?\d{2,3}[ -]?)?(?:\(?\d{2,3}\)?[ -]?)\d{3}[ -]?\d{2,3}[ -]?\d{0,3}(?!\w)"
)


def _cta_phrase(text: str) -> str | None:
    lowered = text.lower()
    if not lowered or len(lowered) > 60:
        return None
    return next((p for p in CTA_PHRASES if re.search(rf"(^|\W){re.escape(p)}", lowered)), None)


@rule(
    "content.cta",
    RuleCategory.CONTENT,
    "Wezwania do działania (CTA)",
    severity=Severity.LOW,
    description="Przyciski i linki zachęcające do działania (np. „Zamów”, „Skontaktuj się”). "
    "Wykrywanie opiera się na słowach kluczowych i jest przybliżone.",
    recommendation="Umieść wyraźne wezwanie do działania w widocznym miejscu strony.",
)
def check_cta(document: HtmlDocument, context: RuleContext) -> Outcome:
    candidates = document.find_all("a", "button") + [
        e for e in document.find_all("input") if e.attr("type").lower() in ("submit", "button")
    ]
    hits: list[Occurrence] = []
    for element in candidates:
        text = element.text() or element.attr("value") or element.attr("aria-label")
        phrase = _cta_phrase(text)
        if phrase and len(hits) < MAX_OCCURRENCES:
            hits.append(Occurrence(element.snippet(), element.line or None, f"„{phrase}”"))
    if not hits:
        return Outcome(
            RuleStatus.WARNING,
            "Nie wykryto typowych wezwań do działania (wynik heurystyczny).",
            severity=Severity.LOW,
        )
    return Outcome(
        RuleStatus.INFO, f"Wykryte CTA (heurystycznie): {len(hits)}.", tuple(hits), len(hits)
    )


@rule(
    "content.contact.email",
    RuleCategory.CONTENT,
    "Adresy e-mail",
    severity=Severity.LOW,
    description="Adresy e-mail widoczne w treści i w linkach mailto.",
    recommendation="Udostępnij łatwy kontakt – link mailto albo formularz kontaktowy.",
)
def check_emails(document: HtmlDocument, context: RuleContext) -> Outcome:
    addresses = set(_EMAIL.findall(document.visible_text()))
    for anchor in document.find_all("a"):
        href = anchor.attr("href")
        if href.lower().startswith("mailto:"):
            addresses.add(href[7:].split("?")[0])
    if not addresses:
        return Outcome(RuleStatus.INFO, "Nie znaleziono adresów e-mail.")
    listed = sorted(addresses)
    return Outcome(
        RuleStatus.INFO,
        f"Adresy e-mail: {', '.join(listed[:5])}{' …' if len(listed) > 5 else ''}.",
        tuple(Occurrence(a) for a in listed[:MAX_OCCURRENCES]),
        len(listed),
        {"emails": listed},
    )


@rule(
    "content.contact.phone",
    RuleCategory.CONTENT,
    "Numery telefonów",
    severity=Severity.LOW,
    description="Numery w linkach tel: i w treści (wykrywanie w treści jest heurystyczne).",
    recommendation="Numer telefonu warto podlinkować przez tel:, by można go wybrać jednym "
    "dotknięciem na telefonie.",
)
def check_phones(document: HtmlDocument, context: RuleContext) -> Outcome:
    linked = {
        a.attr("href")[4:].strip()
        for a in document.find_all("a")
        if a.attr("href").lower().startswith("tel:")
    }
    in_text = {
        m.strip()
        for m in _PHONE.findall(document.visible_text())
        if 9 <= sum(ch.isdigit() for ch in m) <= 13
    }
    numbers = sorted(linked | in_text)
    if not numbers:
        return Outcome(RuleStatus.INFO, "Nie znaleziono numerów telefonów.")
    status = RuleStatus.INFO
    message = f"Numery telefonów: {len(numbers)} (linki tel: {len(linked)})."
    return Outcome(
        status,
        message,
        tuple(Occurrence(n) for n in numbers[:MAX_OCCURRENCES]),
        len(numbers),
        {"linked": sorted(linked), "in_text": sorted(in_text)},
    )
