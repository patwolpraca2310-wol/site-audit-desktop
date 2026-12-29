"""Wyniki axe-core jako wyniki sprawdzeń (``RuleResult``) strony.

Mapowanie wpływu axe-core na model aplikacji (jawne i testowane):

======================  ==============  ==============
impact (axe-core)       status          ważność
======================  ==============  ==============
critical                błąd            krytyczna
serious                 błąd            wysoka
moderate                ostrzeżenie     średnia
minor                   ostrzeżenie     niska
brak                    ostrzeżenie     średnia
======================  ==============  ==============

Oryginalny wpływ zostaje w ``RuleResult.impact`` – ważność nie jest przyszłym priorytetem.
Wyniki niepewne (``incomplete``) mają status „nieweryfikowalne” i trafiają do listy
ręcznej weryfikacji, a nie do błędów. Gdy axe-core zbadał stronę, równoważne reguły HTML
z Etapu 3 są zastępowane jego wynikami (bez dublowania).
"""

from __future__ import annotations

from dataclasses import replace

from audyt_stron.core.a11y import wcag
from audyt_stron.core.a11y.models import AccessibilityResult, AxeNode, AxeRule, Impact
from audyt_stron.core.audit.models import (
    IssueSource,
    Occurrence,
    PageAudit,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
)
from audyt_stron.core.text import plural_pl

IMPACT_LEVELS: dict[Impact, tuple[RuleStatus, Severity]] = {
    Impact.CRITICAL: (RuleStatus.ERROR, Severity.CRITICAL),
    Impact.SERIOUS: (RuleStatus.ERROR, Severity.HIGH),
    Impact.MODERATE: (RuleStatus.WARNING, Severity.MEDIUM),
    Impact.MINOR: (RuleStatus.WARNING, Severity.LOW),
}
DEFAULT_LEVEL = (RuleStatus.WARNING, Severity.MEDIUM)
#: Reguły HTML (Etap 3) → reguły axe-core, które sprawdzają to samo na renderowanym DOM.
SUPERSEDED_HTML_RULES: dict[str, tuple[str, ...]] = {
    "a11y.img.alt_missing": ("image-alt", "input-image-alt", "role-img-alt"),
    "forms.labels": ("label", "select-name"),
    "a11y.buttons.no_text": ("button-name", "input-button-name"),
    "a11y.links.no_text": ("link-name",),
    "a11y.lang": ("html-has-lang", "html-lang-valid"),
    "a11y.iframe.title": ("frame-title",),
    "a11y.tabindex": ("tabindex",),
    "a11y.headings.hierarchy": ("heading-order",),
    "semantics.landmarks": ("landmark-one-main", "landmark-no-duplicate-main", "region"),
    "a11y.rendering_required": (),  # kontrast i ARIA sprawdził axe-core na renderowanym DOM
}
RECOMMENDATIONS = {
    "image-alt": "Dodaj do obrazu atrybut alt opisujący jego treść lub funkcję (dla obrazów "
    'dekoracyjnych – pusty alt="").',
    "input-image-alt": 'Dodaj do <input type="image"> atrybut alt opisujący akcję przycisku.',
    "role-img-alt": 'Elementom z role="img" nadaj nazwę przez aria-label lub aria-labelledby.',
    "svg-img-alt": 'Nadaj grafice SVG z role="img" nazwę (<title>, aria-label).',
    "area-alt": "Dodaj tekst alternatywny do elementów <area> mapy obrazu.",
    "label": 'Powiąż pole z etykietą: <label for="id-pola"> albo aria-labelledby/aria-label.',
    "select-name": "Nadaj listom wyboru etykietę (<label for> albo aria-label).",
    "button-name": "Nadaj przyciskowi tekst albo aria-label opisujący jego działanie.",
    "input-button-name": "Nadaj przyciskowi <input> atrybut value albo aria-label.",
    "link-name": "Dodaj tekst linku albo aria-label; linkom-obrazom nadaj alt obrazu.",
    "color-contrast": "Zwiększ kontrast tekstu z tłem do co najmniej 4,5:1 (duży tekst – 3:1): "
    "przyciemnij tekst lub rozjaśnij tło.",
    "color-contrast-enhanced": "Dla poziomu AAA zwiększ kontrast do 7:1 (duży tekst – 4,5:1).",
    "html-has-lang": 'Dodaj atrybut lang do elementu <html>, np. <html lang="pl">.',
    "html-lang-valid": "Użyj poprawnego kodu języka w atrybucie lang (np. pl, en-GB).",
    "valid-lang": "Popraw kody języka w atrybutach lang fragmentów strony.",
    "document-title": "Dodaj opisowy element <title>.",
    "frame-title": "Nadaj ramkom <iframe> atrybut title opisujący ich zawartość.",
    "heading-order": "Zachowaj hierarchię nagłówków bez przeskakiwania poziomów (h2 → h3 → h4).",
    "empty-heading": "Usuń puste nagłówki albo nadaj im treść.",
    "page-has-heading-one": "Dodaj na stronie nagłówek główny <h1>.",
    "landmark-one-main": "Oznacz główną treść elementem <main> (jeden na stronie).",
    "region": "Umieść całą treść w landmarkach (header, nav, main, footer) – ułatwia to "
    "nawigację czytnikiem ekranu.",
    "landmark-unique": "Nadaj powtarzającym się landmarkom unikalne nazwy (aria-label).",
    "landmark-no-duplicate-main": "Pozostaw na stronie tylko jeden element <main>.",
    "landmark-banner-is-top-level": "Umieść <header> strony na najwyższym poziomie struktury.",
    "landmark-contentinfo-is-top-level": "Umieść <footer> strony na najwyższym poziomie struktury.",
    "bypass": "Dodaj link „Przejdź do treści” albo landmarki, by można było pominąć powtarzane "
    "bloki.",
    "aria-allowed-attr": "Usuń atrybuty ARIA niedozwolone dla roli elementu.",
    "aria-required-attr": "Dodaj atrybuty ARIA wymagane przez rolę elementu.",
    "aria-valid-attr": "Popraw nazwy atrybutów ARIA (literówki, nieistniejące atrybuty).",
    "aria-valid-attr-value": "Popraw wartości atrybutów ARIA (np. identyfikatory w "
    "aria-labelledby muszą istnieć).",
    "aria-roles": "Używaj wyłącznie poprawnych ról ARIA.",
    "aria-required-children": 'Dodaj elementy potomne wymagane przez rolę (np. role="listitem" '
    'w role="list").',
    "aria-required-parent": "Umieść element w kontenerze wymaganym przez jego rolę.",
    "aria-hidden-focus": 'Elementy z aria-hidden="true" nie mogą zawierać elementów '
    "osiągalnych klawiszem Tab.",
    "aria-hidden-body": 'Usuń aria-hidden="true" z elementu <body>.',
    "aria-command-name": "Nadaj elementom z rolą przycisku, linku lub pozycji menu nazwę dostępną.",
    "aria-input-field-name": "Nadaj polom z rolą ARIA nazwę (aria-label, aria-labelledby).",
    "aria-toggle-field-name": "Nadaj przełącznikom z rolą ARIA nazwę dostępną.",
    "aria-prohibited-attr": "Usuń atrybuty ARIA zabronione dla tego elementu (np. aria-label "
    "na elemencie bez roli).",
    "duplicate-id-aria": "Nadaj unikalne id elementom wskazywanym przez atrybuty ARIA i etykiety.",
    "tabindex": "Usuń dodatnie wartości tabindex – kolejność fokusu powinna wynikać z kodu.",
    "list": "W <ul> i <ol> umieszczaj bezpośrednio tylko elementy <li>.",
    "listitem": "Umieszczaj elementy <li> wyłącznie w <ul> lub <ol>.",
    "td-headers-attr": "Popraw atrybuty headers komórek, by wskazywały nagłówki tej samej tabeli.",
    "th-has-data-cells": "Nagłówki tabeli muszą opisywać komórki z danymi.",
    "table-duplicate-name": "Nie powtarzaj w <caption> tekstu z atrybutu summary.",
    "meta-viewport": "Nie blokuj powiększania: usuń user-scalable=no i maximum-scale < 2.",
    "nested-interactive": "Nie zagnieżdżaj elementów interaktywnych (np. przycisku w linku).",
    "scrollable-region-focusable": "Przewijane obszary muszą być osiągalne klawiaturą "
    '(tabindex="0" lub element fokusowalny w środku).',
    "video-caption": 'Dodaj do wideo napisy (<track kind="captions">).',
    "target-size": "Zwiększ obszar klikalny elementów do co najmniej 24×24 px.",
}


def impact_level(impact: str) -> tuple[RuleStatus, Severity]:
    parsed = Impact.parse(impact)
    return IMPACT_LEVELS[parsed] if parsed is not None else DEFAULT_LEVEL


def _elements(count: int) -> str:
    return f"{count} {plural_pl(count, 'element', 'elementy', 'elementów')}"


def _occurrence(node: AxeNode) -> Occurrence:
    summary = " ".join(node.summary.split())
    return Occurrence(
        snippet=node.html or node.target,
        note=summary[:400],
        selector=node.target,
        extra=node.data,
    )


def rule_result(rule: AxeRule) -> RuleResult:
    """Wynik reguły axe-core na stronie – naruszenie albo wynik wymagający weryfikacji."""
    criteria = wcag.criteria(rule.tags)
    review = rule.outcome == "incomplete"
    if review:
        status, severity = RuleStatus.UNVERIFIABLE, impact_level(rule.impact)[1]
    else:
        status, severity = impact_level(rule.impact)
    impact = Impact.parse(rule.impact)
    wcag_text = wcag.describe(rule.tags)
    if review:
        message = (
            "Wymaga weryfikacji ręcznej: axe-core nie rozstrzygnął dla "
            f"{_elements(rule.node_count)} · {wcag_text}."
        )
    else:
        message = f"{_elements(rule.node_count)} · {wcag_text}."
    details: dict[str, object] = {
        "Wpływ (axe-core)": impact.label if impact else "brak",
        "WCAG": wcag_text,
        "Tagi axe-core": ", ".join(rule.tags),
        "Dokumentacja reguły": rule.help_url,
    }
    title = rule.help or rule.rule_id
    return RuleResult(
        rule_id=f"axe.{rule.rule_id}" + (".review" if review else ""),
        category=RuleCategory.ACCESSIBILITY,
        title=f"Do sprawdzenia: {title}" if review else title,
        description=f"{rule.description} (reguła axe-core „{rule.rule_id}” na renderowanym DOM).",
        status=status,
        severity=severity,
        message=message,
        count=rule.node_count,
        occurrences=tuple(_occurrence(node) for node in rule.nodes),
        recommendation=RECOMMENDATIONS.get(
            rule.rule_id,
            "Popraw wskazane elementy zgodnie z opisem reguły – szczegóły w dokumentacji axe-core.",
        ),
        details=details,
        subcategory=wcag.category(rule.tags),
        source=IssueSource.AXE,
        wcag=criteria,
        impact=rule.impact,
    )


def accessibility_results(result: AccessibilityResult) -> list[RuleResult]:
    if not result.ok:
        return [
            RuleResult(
                rule_id="axe.run",
                category=RuleCategory.ACCESSIBILITY,
                title="Analiza axe-core",
                description="Analiza dostępności renderowanej strony przez axe-core.",
                status=RuleStatus.UNVERIFIABLE,
                severity=Severity.MEDIUM,
                message=result.error,
                count=0,
                occurrences=(),
                recommendation="Sprawdź, czy strona otwiera się w przeglądarce (Playwright).",
                subcategory="Narzędzia",
                source=IssueSource.AXE,
            )
        ]
    results = [rule_result(rule) for rule in result.violations]
    results.extend(rule_result(rule) for rule in result.incomplete)
    results.append(
        RuleResult(
            rule_id="axe.summary",
            category=RuleCategory.ACCESSIBILITY,
            title="Automatyczna analiza dostępności (axe-core)",
            description="Liczba reguł axe-core spełnionych, naruszonych i niepewnych na "
            "renderowanej stronie. Automatyczna analiza wykrywa tylko część problemów – "
            "zobacz listę „Wymaga ręcznej weryfikacji”.",
            status=RuleStatus.INFO,
            severity=Severity.LOW,
            message=(
                f"axe-core {result.engine_version}: naruszone reguły {len(result.violations)} "
                f"({_elements(result.violation_count)}), spełnione {result.passes}, niepewne "
                f"{len(result.incomplete)}, nie dotyczy {result.inapplicable}."
            ),
            count=0,
            occurrences=(),
            recommendation="",
            subcategory="Podsumowanie",
            source=IssueSource.AXE,
            summary=True,
        )
    )
    return results


def merge_into_audit(audit: PageAudit, result: AccessibilityResult) -> PageAudit:
    """Dołącza wyniki axe-core do audytu strony i usuwa zastąpione reguły HTML."""
    replaced: tuple[str, ...] = ()
    kept = list(audit.results)
    if result.ok:
        replaced = tuple(
            rule.rule_id for rule in audit.results if rule.rule_id in SUPERSEDED_HTML_RULES
        )
        kept = [rule for rule in audit.results if rule.rule_id not in SUPERSEDED_HTML_RULES]
    kept = [rule for rule in kept if not rule.rule_id.startswith("axe.")]
    stored = replace(result, replaced_rules=replaced)
    return replace(audit, results=tuple(kept + accessibility_results(stored)), accessibility=stored)
