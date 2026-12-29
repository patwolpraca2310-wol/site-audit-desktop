"""Kryteria WCAG z tagów axe-core.

Przypisanie kryterium pochodzi wyłącznie z tagów reguły axe-core (np. ``wcag143`` → 1.4.3,
``wcag2aa`` → poziom AA). Aplikacja nie przypisuje kryteriów samodzielnie – słownik nazw służy
tylko do czytelnego opisu numeru kryterium podanego przez narzędzie. Reguły z tagiem
``best-practice`` bez kryterium są oznaczane jako dobre praktyki spoza WCAG.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_CRITERION_TAG = re.compile(r"^wcag(\d)(\d)(\d{1,2})$")
_LEVEL_TAG = re.compile(r"^wcag(2|21|22)(a{1,3})$")
_VERSIONS = {"2": "2.0", "21": "2.1", "22": "2.2"}
PRINCIPLES = {
    "1": "Postrzegalność",
    "2": "Funkcjonalność",
    "3": "Zrozumiałość",
    "4": "Solidność",
}
#: Nazwy kryteriów sukcesu (według polskiego tłumaczenia WCAG 2.1/2.2).
CRITERIA = {
    "1.1.1": "Treść nietekstowa",
    "1.2.1": "Tylko audio lub tylko wideo (nagranie)",
    "1.2.2": "Napisy rozszerzone (nagranie)",
    "1.2.3": "Audiodeskrypcja lub alternatywa tekstowa dla mediów (nagranie)",
    "1.2.4": "Napisy rozszerzone (na żywo)",
    "1.2.5": "Audiodeskrypcja (nagranie)",
    "1.3.1": "Informacje i relacje",
    "1.3.2": "Zrozumiała kolejność",
    "1.3.3": "Właściwości zmysłowe",
    "1.3.4": "Orientacja",
    "1.3.5": "Określenie pożądanej wartości",
    "1.4.1": "Użycie koloru",
    "1.4.2": "Kontrola odtwarzania dźwięku",
    "1.4.3": "Kontrast (minimum)",
    "1.4.4": "Zmiana rozmiaru tekstu",
    "1.4.5": "Obrazy tekstu",
    "1.4.6": "Kontrast (podwyższony)",
    "1.4.10": "Dopasowanie do ekranu",
    "1.4.11": "Kontrast elementów nietekstowych",
    "1.4.12": "Odstępy w tekście",
    "1.4.13": "Treść spod kursora lub fokusu",
    "2.1.1": "Klawiatura",
    "2.1.2": "Bez pułapki na klawiaturę",
    "2.1.4": "Jednoznakowe skróty klawiaturowe",
    "2.2.1": "Dostosowanie czasu",
    "2.2.2": "Pauza, zatrzymanie, ukrycie",
    "2.2.4": "Przerwy",
    "2.3.1": "Trzy błyski lub wartości poniżej progu",
    "2.4.1": "Możliwość pominięcia bloków",
    "2.4.2": "Tytuł strony",
    "2.4.3": "Kolejność fokusu",
    "2.4.4": "Cel linku (w kontekście)",
    "2.4.5": "Wiele dróg",
    "2.4.6": "Nagłówki i etykiety",
    "2.4.7": "Widoczny fokus",
    "2.4.9": "Cel linku (tylko link)",
    "2.4.10": "Nagłówki sekcji",
    "2.4.11": "Fokus niezasłonięty (minimum)",
    "2.5.1": "Gesty dotykowe",
    "2.5.2": "Rezygnacja ze wskazania",
    "2.5.3": "Etykieta w nazwie",
    "2.5.4": "Aktywowanie ruchem",
    "2.5.7": "Przeciąganie",
    "2.5.8": "Rozmiar celu (minimum)",
    "3.1.1": "Język strony",
    "3.1.2": "Język części",
    "3.2.1": "Po otrzymaniu fokusu",
    "3.2.2": "Podczas wprowadzania danych",
    "3.2.3": "Spójna nawigacja",
    "3.2.4": "Spójna identyfikacja",
    "3.2.5": "Zmiana na żądanie",
    "3.2.6": "Spójna pomoc",
    "3.3.1": "Identyfikacja błędu",
    "3.3.2": "Etykiety lub instrukcje",
    "3.3.3": "Sugestie korekty błędów",
    "3.3.4": "Zapobieganie błędom (prawnym, finansowym, dotyczącym danych)",
    "3.3.7": "Zbędne powtórzenia",
    "3.3.8": "Dostępne uwierzytelnianie (minimum)",
    "4.1.1": "Poprawność kodu (usunięte w WCAG 2.2)",
    "4.1.2": "Nazwa, rola, wartość",
    "4.1.3": "Komunikaty o stanie",
}
#: Kategorie reguł axe-core (tagi „cat.*”) → podkategoria w wynikach.
CATEGORY_LABELS = {
    "cat.aria": "ARIA",
    "cat.color": "Kontrast i kolory",
    "cat.forms": "Formularze i etykiety",
    "cat.keyboard": "Klawiatura i fokus",
    "cat.language": "Język",
    "cat.name-role-value": "Nazwy dostępne i role",
    "cat.parsing": "Poprawność kodu (np. duplikaty id)",
    "cat.semantics": "Nagłówki, landmarki i semantyka",
    "cat.sensory-and-visual-cues": "Wskazówki wizualne",
    "cat.structure": "Struktura strony",
    "cat.tables": "Tabele",
    "cat.text-alternatives": "Teksty alternatywne",
    "cat.time-and-media": "Czas i multimedia",
}
BEST_PRACTICE = "Dobra praktyka (poza WCAG)"


def _key(criterion: str) -> tuple[int, ...]:
    return tuple(int(part) for part in criterion.split("."))


def criteria(tags: Iterable[str]) -> tuple[str, ...]:
    """Numery kryteriów WCAG z tagów reguły, np. ``("1.4.3",)``."""
    found = set()
    for tag in tags:
        match = _CRITERION_TAG.match(tag)
        if match:
            principle, guideline, number = match.groups()
            found.add(f"{principle}.{guideline}.{int(number)}")
    return tuple(sorted(found, key=_key))


def level(tags: Iterable[str]) -> str:
    """Poziom zgodności z tagu reguły (A, AA, AAA) albo "" dla dobrych praktyk."""
    levels = [match.group(2).upper() for tag in tags if (match := _LEVEL_TAG.match(tag))]
    return min(levels, key=len) if levels else ""


def version(tags: Iterable[str]) -> str:
    versions = [_VERSIONS[match.group(1)] for tag in tags if (match := _LEVEL_TAG.match(tag))]
    return min(versions) if versions else ""


def is_best_practice(tags: Iterable[str]) -> bool:
    tags = tuple(tags)
    return "best-practice" in tags and not criteria(tags)


def criterion_name(criterion: str) -> str:
    return CRITERIA.get(criterion, "")


def criterion_label(criterion: str) -> str:
    name = criterion_name(criterion)
    return f"{criterion} {name}" if name else criterion


def principle(criterion: str) -> str:
    return PRINCIPLES.get(criterion.split(".")[0], "")


def describe(tags: Iterable[str]) -> str:
    """Krótki opis dla interfejsu, np. „WCAG 1.4.3 Kontrast (minimum) · poziom AA (WCAG 2.0)”."""
    tags = tuple(tags)
    found = criteria(tags)
    if not found:
        return BEST_PRACTICE if "best-practice" in tags else "Bez przypisanego kryterium WCAG"
    names = ", ".join(criterion_label(item) for item in found)
    suffix = ""
    if level(tags):
        suffix = f" · poziom {level(tags)}"
        if version(tags):
            suffix += f" (WCAG {version(tags)})"
    return f"WCAG {names}{suffix}"


def category(tags: Iterable[str]) -> str:
    for tag in tags:
        if tag in CATEGORY_LABELS:
            return CATEGORY_LABELS[tag]
    return "Dostępność"
