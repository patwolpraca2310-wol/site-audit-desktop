"""Polska odmiana liczebników – wspólna dla silnika audytu i interfejsu."""

from __future__ import annotations


def plural_pl(count: int, one: str, few: str, many: str) -> str:
    """Dobiera formę rzeczownika do liczby: 1 problem, 2 problemy, 5 problemów, 22 problemy."""
    number = abs(count)
    if number == 1:
        return one
    if number % 10 in (2, 3, 4) and number % 100 not in (12, 13, 14):
        return few
    return many


def characters(count: int) -> str:
    return f"{count} {plural_pl(count, 'znak', 'znaki', 'znaków')}"
