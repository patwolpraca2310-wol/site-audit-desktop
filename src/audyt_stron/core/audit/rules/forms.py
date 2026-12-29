"""Reguły formularzy: etykiety pól, przyciski, akcje formularzy i podsumowanie."""

from __future__ import annotations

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

#: Typy pól, które nie wymagają etykiety (niewidoczne albo z własnym tekstem).
_NO_LABEL_TYPES = frozenset({"hidden", "submit", "button", "reset", "image"})


def labelable_fields(document: HtmlDocument) -> list[Element]:
    fields = [
        e
        for e in document.find_all("input", "select", "textarea")
        if not (e.tag == "input" and e.attr("type").lower() in _NO_LABEL_TYPES)
    ]
    return [f for f in fields if not is_hidden(f)]


def has_label(element: Element, document: HtmlDocument, label_targets: set[str]) -> bool:
    if element.attr("aria-label") or element.attr("aria-labelledby") or element.attr("title"):
        return True
    if element.attr("id") and element.attr("id") in label_targets:
        return True
    return element.find_ancestor("label") is not None


@rule(
    "forms.labels",
    RuleCategory.FORMS,
    "Etykiety pól formularzy",
    severity=Severity.HIGH,
    description="Każde pole formularza potrzebuje etykiety – sam placeholder znika po wpisaniu "
    "tekstu i nie zawsze jest odczytywany.",
    recommendation='Powiąż pole z <label for="id-pola"> albo dodaj aria-label.',
)
def check_labels(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    fields = labelable_fields(document)
    if not fields:
        return None
    targets = {label.attr("for") for label in document.find_all("label") if label.attr("for")}
    unlabeled = [f for f in fields if not has_label(f, document, targets)]
    if unlabeled:
        with_placeholder = sum(1 for f in unlabeled if f.attr("placeholder"))
        note = f" ({with_placeholder} ma tylko placeholder)" if with_placeholder else ""
        return found(
            RuleStatus.ERROR,
            f"Pola bez etykiety: {len(unlabeled)} z {len(fields)}{note}.",
            unlabeled,
        )
    return passed(f"Wszystkie pola ({len(fields)}) mają etykiety.")


@rule(
    "a11y.buttons.no_text",
    RuleCategory.ACCESSIBILITY,
    "Przyciski bez czytelnego tekstu",
    severity=Severity.HIGH,
    description="Przycisk z samą ikoną jest niezrozumiały dla czytnika ekranu.",
    recommendation="Dodaj tekst przycisku albo aria-label opisujący akcję.",
)
def check_button_text(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    buttons = [
        b
        for b in document.find_all("button", "input")
        if (b.tag == "button" or b.attr("type").lower() in ("submit", "button", "reset"))
        and not is_hidden(b)
    ]
    if not buttons:
        return None
    unnamed = [
        b
        for b in buttons
        if not accessible_name(b, document)
        and not (b.tag == "input" and b.attr("type").lower() in ("submit", "reset"))
    ]
    if unnamed:
        return found(RuleStatus.ERROR, f"Przyciski bez tekstu: {len(unnamed)}.", unnamed)
    return passed(f"Przyciski ({len(buttons)}) mają czytelny tekst.")


@rule(
    "forms.structure",
    RuleCategory.FORMS,
    "Budowa formularzy",
    severity=Severity.MEDIUM,
    description="Formularz powinien mieć przycisk wysyłania, a pola z hasłem nie mogą być "
    "wysyłane metodą GET ani przez nieszyfrowane połączenie.",
    recommendation='Dodaj przycisk wysyłania, używaj method="post" dla danych wrażliwych i '
    "adresów https w action.",
)
def check_forms(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    forms = document.find_all("form")
    if not forms:
        return None
    problems: list[Element] = []
    notes: list[str] = []
    for form in forms:
        descendants = list(form.iter())
        has_submit = any(
            (e.tag == "button" and e.attr("type").lower() in ("", "submit"))
            or (e.tag == "input" and e.attr("type").lower() in ("submit", "image"))
            for e in descendants
        )
        has_password = any(
            e.tag == "input" and e.attr("type").lower() == "password" for e in descendants
        )
        action = form.attr("action").lower()
        if not has_submit:
            problems.append(form)
            notes.append("brak przycisku wysyłania")
        if has_password and form.attr("method").lower() != "post":
            problems.append(form)
            notes.append("hasło wysyłane metodą GET")
        if action.startswith("http://"):
            problems.append(form)
            notes.append("dane wysyłane przez nieszyfrowane http://")
    if problems:
        return found(
            RuleStatus.WARNING,
            f"Problemy w formularzach: {', '.join(sorted(set(notes)))}.",
            problems,
        )
    return passed(f"Formularze ({len(forms)}) mają poprawną budowę.")


@rule(
    "forms.summary",
    RuleCategory.FORMS,
    "Formularze na stronie",
    severity=Severity.LOW,
    description="Liczba formularzy, pól i przycisków.",
    recommendation="Ogranicz liczbę pól do niezbędnego minimum – krótsze formularze częściej "
    "są wypełniane.",
)
def check_forms_summary(document: HtmlDocument, context: RuleContext) -> Outcome:
    forms = len(document.find_all("form"))
    fields = len(labelable_fields(document))
    buttons = len(document.find_all("button"))
    return Outcome(
        RuleStatus.INFO,
        f"Formularze: {forms}, pola: {fields}, przyciski <button>: {buttons}.",
        details={"forms": forms, "fields": fields, "buttons": buttons},
    )
