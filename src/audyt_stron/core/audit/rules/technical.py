"""Reguły techniczne: skrypty, style inline, ramki, mieszana treść, jakość HTML oraz aspekty,
których nie da się ocenić bez renderowania strony."""

from __future__ import annotations

from urllib.parse import urlsplit

from audyt_stron.core.audit.models import Occurrence, RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    Outcome,
    RuleContext,
    found,
    info,
    passed,
    rule,
)
from audyt_stron.core.html.model import Element, HtmlDocument
from audyt_stron.core.text import characters, plural_pl

STYLE_ATTRIBUTE_WARNING = 50
_RESOURCE_ATTRS = (
    ("img", "src"),
    ("script", "src"),
    ("iframe", "src"),
    ("source", "src"),
    ("video", "src"),
    ("audio", "src"),
)


@rule(
    "perf.scripts",
    RuleCategory.PERFORMANCE,
    "Skrypty JavaScript",
    severity=Severity.MEDIUM,
    description="Skrypty w <head> bez async/defer blokują wyświetlanie strony.",
    recommendation="Dodaj defer (lub async) do skryptów zewnętrznych albo przenieś je na koniec "
    "<body>.",
    summary=True,
)
def check_scripts(document: HtmlDocument, context: RuleContext) -> Outcome:
    scripts = [
        s
        for s in document.find_all("script")
        if s.attr("type").lower() in ("", "text/javascript", "module")
    ]
    external = [s for s in scripts if s.attr("src")]
    inline = len(scripts) - len(external)
    head = document.head
    blocking = [
        s
        for s in external
        if head is not None
        and s.find_ancestor("head") is head
        and not (s.has("async") or s.has("defer") or s.attr("type").lower() == "module")
    ]
    details = {"external": len(external), "inline": inline, "blocking": len(blocking)}
    summary = f"Skrypty: {len(scripts)} (zewnętrzne: {len(external)}, osadzone: {inline})"
    if blocking:
        return found(
            RuleStatus.WARNING,
            f"{summary}; blokujące w <head>: {len(blocking)}.",
            blocking,
            **details,
        )
    if not scripts:
        return passed("Brak skryptów JavaScript.", **details)
    return Outcome(RuleStatus.INFO, f"{summary}.", details=details)


@rule(
    "perf.inline_styles",
    RuleCategory.PERFORMANCE,
    "Style osadzone w HTML",
    severity=Severity.LOW,
    description="Bloki <style> i atrybuty style utrudniają utrzymanie strony; duża ich liczba "
    "zwiększa rozmiar HTML.",
    recommendation="Przenieś powtarzające się style do zewnętrznego arkusza CSS.",
    summary=True,
)
def check_inline_styles(document: HtmlDocument, context: RuleContext) -> Outcome:
    blocks = document.find_all("style")
    block_size = sum(len(block.raw_text()) for block in blocks)
    attributes = [e for e in document.elements if e.has("style")]
    details = {
        "style_blocks": len(blocks),
        "style_bytes": block_size,
        "style_attributes": len(attributes),
    }
    message = (
        f"Bloki <style>: {len(blocks)} ({characters(block_size)}), "
        f"atrybuty style: {len(attributes)}."
    )
    if len(attributes) > STYLE_ATTRIBUTE_WARNING:
        return found(RuleStatus.WARNING, message, attributes, severity=Severity.LOW, **details)
    if blocks or attributes:
        return info(message, attributes, **details)
    return passed("Brak stylów osadzonych w HTML.", **details)


@rule(
    "security.iframes",
    RuleCategory.SECURITY,
    "Ramki zewnętrzne (iframe)",
    severity=Severity.LOW,
    description="Osadzone ramki ładują treść z innych serwisów; atrybut sandbox ogranicza ich "
    "uprawnienia.",
    recommendation='Osadzaj tylko zaufane źródła; rozważ sandbox i loading="lazy".',
    summary=True,
)
def check_iframes(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    frames = document.find_all("iframe")
    if not frames:
        return None
    sources = sorted(
        {urlsplit(f.attr("src")).hostname or f.attr("src") for f in frames if f.attr("src")}
    )
    return info(
        f"Ramki iframe: {len(frames)} (źródła: {', '.join(sources[:5]) or 'brak'}).",
        frames,
        sources=sources,
    )


@rule(
    "security.mixed_content",
    RuleCategory.SECURITY,
    "Mieszana treść (http na stronie https)",
    severity=Severity.HIGH,
    description="Zasoby ładowane przez http:// na stronie https:// są blokowane przez "
    "przeglądarki albo osłabiają bezpieczeństwo.",
    recommendation="Zmień adresy zasobów na https://.",
)
def check_mixed_content(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not context.is_https:
        return None
    insecure: list[Element] = []
    for tag, attribute in _RESOURCE_ATTRS:
        insecure.extend(
            e for e in document.find_all(tag) if e.attr(attribute).lower().startswith("http://")
        )
    insecure.extend(
        link
        for link in document.find_all("link")
        if {"stylesheet", "icon", "preload", "modulepreload", "manifest"}
        & set(link.attr("rel").lower().split())
        and link.attr("href").lower().startswith("http://")
    )
    for tag, attribute in (("video", "poster"), ("object", "data"), ("embed", "src")):
        insecure.extend(
            e for e in document.find_all(tag) if e.attr(attribute).lower().startswith("http://")
        )
    insecure.extend(
        e
        for e in document.find_all("img", "source")
        if "http://" in e.attr("srcset").lower() and e not in insecure
    )
    forms = [f for f in document.find_all("form") if f.attr("action").lower().startswith("http://")]
    if insecure:
        return found(
            RuleStatus.ERROR,
            f"Zasoby ładowane przez http://: {len(insecure)}"
            + (f"; formularze wysyłane przez http://: {len(forms)}" if forms else "")
            + ".",
            insecure + forms,
        )
    if forms:
        return found(RuleStatus.WARNING, f"Formularze wysyłane przez http://: {len(forms)}.", forms)
    return passed("Wszystkie zasoby są ładowane bezpiecznie.")


@rule(
    "tech.html_quality",
    RuleCategory.TECHNICAL,
    "Poprawność składni HTML",
    severity=Severity.LOW,
    description="Niezamknięte i nadmiarowe znaczniki przeglądarki naprawiają po swojemu, co "
    "może zmieniać wygląd i strukturę strony. To przybliżenie, nie pełna walidacja W3C.",
    recommendation="Sprawdź kod walidatorem HTML i popraw niedomknięte znaczniki.",
)
def check_html_quality(document: HtmlDocument, context: RuleContext) -> Outcome:
    notes = list(document.parse_errors)
    if document.truncated:
        notes.append("dokument przekroczył limit rozmiaru i został skrócony")
    if document.element_limit_reached:
        notes.append("osiągnięto limit liczby elementów – część dokumentu pominięto")
    if document.is_fragment:
        notes.append("fragment HTML bez znaczników <html> i <body>")
    if document.stray_end_tags:
        notes.append(f"nadmiarowe znaczniki zamykające: {document.stray_end_tags}")
    details = {
        "stray_end_tags": document.stray_end_tags,
        "implicitly_closed": document.implicitly_closed,
        "elements": len(document.elements),
        "truncated": document.truncated,
    }
    if document.truncated or document.element_limit_reached or document.parse_errors:
        return Outcome(RuleStatus.WARNING, "; ".join(notes).capitalize() + ".", details=details)
    if notes:
        return Outcome(RuleStatus.INFO, "; ".join(notes).capitalize() + ".", details=details)
    count = len(document.elements)
    elements = f"{count} {plural_pl(count, 'element', 'elementy', 'elementów')}"
    return passed(f"Nie wykryto problemów składni ({elements}).", **details)


@rule(
    "a11y.rendering_required",
    RuleCategory.ACCESSIBILITY,
    "Aspekty wymagające renderowania",
    severity=Severity.MEDIUM,
    description="Części dostępności nie da się wiarygodnie ocenić z samego kodu HTML.",
    recommendation="Sprawdź te aspekty ręcznie albo narzędziem renderującym stronę (kolejne "
    "etapy projektu).",
)
def check_rendering_required(document: HtmlDocument, context: RuleContext) -> Outcome:
    aspects = (
        "kontrast kolorów tekstu",
        "widoczność fokusu klawiatury",
        "elementy ukryte przez CSS",
        "czytelność przy powiększeniu 200%",
    )
    return Outcome(
        RuleStatus.UNVERIFIABLE,
        "Nieweryfikowalne na podstawie samego HTML: " + ", ".join(aspects) + ".",
        tuple(Occurrence(aspect) for aspect in aspects),
        len(aspects),
    )
