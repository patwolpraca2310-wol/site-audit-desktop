"""Etap 19: deterministyczne opisy wpływu biznesowego dla raportu sprzedażowego (bez AI).

Techniczne problemy są tłumaczone na język klienta wyłącznie stałymi szablonami – według
kategorii problemu i zapisanych obszarów wpływu (``ImpactArea``). Teksty nie zawierają danych
finansowych ani obietnic („stracisz 30% klientów”); używają ostrożnych sformułowań: „może
obniżać”, „może utrudniać”, „może zwiększać ryzyko”, „może wpływać na”. Ten sam problem zawsze
dostaje ten sam opis.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BusinessArea:
    key: str
    name: str  # nazwa obszaru dla klienta
    themes: tuple[str, ...]  # czego obszar dotyczy w języku biznesu
    impact: str  # skutek problemu (ostrożnie: „może …”)
    benefit: str  # korzyść z poprawy (ostrożnie: „może …”)


#: Obszary biznesowe kategorii raportu (klucze ``ScoreCategory``) – kolejność jak w raporcie.
AREAS: dict[str, BusinessArea] = {
    "seo": BusinessArea(
        "seo",
        "Widoczność w wyszukiwarkach",
        ("widoczność", "ruch organiczny", "indeksacja"),
        "Może ograniczać widoczność strony w wynikach wyszukiwania i utrudniać pozyskiwanie "
        "ruchu organicznego.",
        "Może poprawić widoczność strony w wyszukiwarkach i ułatwić pozyskiwanie ruchu "
        "organicznego.",
    ),
    "technical": BusinessArea(
        "technical",
        "Stan techniczny i bezpieczeństwo",
        ("stabilność", "bezpieczeństwo", "indeksowanie"),
        "Może wpływać na stabilność i bezpieczeństwo strony oraz utrudniać jej poprawne "
        "indeksowanie.",
        "Może zwiększyć stabilność i bezpieczeństwo strony oraz ułatwić jej poprawne indeksowanie.",
    ),
    "performance": BusinessArea(
        "performance",
        "Szybkość działania",
        ("szybkość", "konwersja", "porzucenia"),
        "Wolniejsze ładowanie może zwiększać liczbę porzuceń strony i obniżać konwersję, "
        "szczególnie na telefonach.",
        "Szybsze ładowanie może zmniejszyć liczbę porzuceń i wspierać konwersję, szczególnie na "
        "telefonach.",
    ),
    "accessibility": BusinessArea(
        "accessibility",
        "Dostępność",
        ("dostępność", "użyteczność", "ryzyko wykluczenia"),
        "Może utrudniać korzystanie ze strony części odbiorców, np. osobom korzystającym z "
        "czytników ekranu, i zwiększać ryzyko ich wykluczenia.",
        "Może ułatwić korzystanie ze strony większej grupie odbiorców i zmniejszyć ryzyko ich "
        "wykluczenia.",
    ),
    "ux": BusinessArea(
        "ux",
        "Użyteczność i konwersja",
        ("kontakt", "CTA", "formularze", "konwersja"),
        "Może utrudniać kontakt i podjęcie działania (zapytanie, zakup), co może obniżać "
        "konwersję.",
        "Może ułatwić odwiedzającym kontakt i podjęcie działania, co może wspierać konwersję.",
    ),
}

#: Obszar zastępczy dla nieznanej kategorii (np. starszy snapshot) – nadal ostrożny opis.
GENERAL = BusinessArea(
    "general",
    "Jakość strony",
    ("jakość", "odbiór strony"),
    "Może wpływać na odbiór strony przez odwiedzających i wyszukiwarki.",
    "Może poprawić odbiór strony przez odwiedzających i wyszukiwarki.",
)

#: Obszary wpływu już opisane przez obszar kategorii – nie powtarzamy ich w zdaniu dodatkowym.
_COVERED = {
    "seo": {"seo"},
    "technical": {"technical", "security"},
    "performance": {"performance", "conversion", "ux"},
    "accessibility": {"accessibility", "ux"},
    "ux": {"ux", "conversion"},
}

#: Zdanie dodatkowe dla obszaru wpływu spoza kategorii (najwyżej jedno, w tej kolejności).
_SECONDARY = (
    ("conversion", "Może też wpływać na liczbę zapytań i konwersję."),
    ("security", "Może też zwiększać ryzyko związane z bezpieczeństwem."),
    ("trust", "Może też obniżać zaufanie odwiedzających."),
    ("seo", "Może też wpływać na widoczność w wyszukiwarkach."),
)

_IMPACT_LEVELS = {"p1": "Wysoki", "p2": "Wysoki", "p3": "Średni", "p4": "Uzupełniający"}
_EFFORT_LABELS = {
    "quick_win": "Niski – szybka zmiana",
    "low": "Niski",
    "medium": "Średni",
    "high": "Wysoki",
    "manual_review": "Do oceny",
}
_PRIORITY_LABELS = {"p1": "Krytyczny", "p2": "Wysoki", "p3": "Średni", "p4": "Niski"}


def area(category: str) -> BusinessArea:
    return AREAS.get(category, GENERAL)


def impact_text(category: str, impact_keys: tuple[str, ...] = ()) -> str:
    """Wpływ biznesowy problemu: zdanie obszaru kategorii i – opcjonalnie – jedno dodatkowe."""
    base = area(category)
    covered = _COVERED.get(category, set())
    for key, sentence in _SECONDARY:
        if key in impact_keys and key not in covered:
            return f"{base.impact} {sentence}"
    return base.impact


def benefit_text(category: str) -> str:
    return area(category).benefit


def impact_level(priority: str) -> str:
    """Potencjalny wpływ jakościowy – bezpośrednio z zapisanego priorytetu (bez nowej oceny)."""
    return _IMPACT_LEVELS.get(priority, "Uzupełniający")


def effort_label(effort: str, fallback: str = "") -> str:
    return _EFFORT_LABELS.get(effort, fallback or "Do oceny")


def priority_label(priority: str) -> str:
    """„P1 · Krytyczny” – priorytet zrozumiały dla klienta, z zachowaniem oznaczenia P1–P4."""
    name = _PRIORITY_LABELS.get(priority)
    return f"{priority.upper()} · {name}" if name else priority.upper()
