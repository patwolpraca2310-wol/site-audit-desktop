"""Klucze API warstwy AI (Etap 20): wyłącznie w pamięci, nigdy w repr, logach ani na dysku.

``APIKey`` ukrywa wartość w ``repr``/``str``/``format`` i nie daje się serializować (pickle,
``copy``, ``json``), więc klucz nie może przypadkiem trafić do snapshotu, raportu, ustawień
ani dziennika. Wartość odczytuje tylko adapter providera przy budowie nagłówka HTTP.

``CredentialSource`` to punkt rozszerzeń: na Etapie 20 klucz przychodzi jako sekret
uruchomieniowy (``StaticCredentials``); Etap 22 doda źródło oparte o Windows Credential Manager
bez zmian w providerach.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol, runtime_checkable

MASK = "<ukryty>"


class APIKey:
    """Sekret API. Jedyny dostęp do wartości: ``reveal()`` (adapter – nagłówek zapytania)."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Klucz API jest pusty.")
        if any(char in cleaned for char in "\r\n\x00"):
            raise ValueError("Klucz API zawiera niedozwolone znaki.")  # wstrzyknięcie nagłówka
        self._value = cleaned

    def reveal(self) -> str:
        return self._value

    def masked(self) -> str:
        """Podgląd dla interfejsu: tylko cztery ostatnie znaki długiego klucza."""
        return "••••" + self._value[-4:] if len(self._value) >= 16 else "••••"

    def __repr__(self) -> str:
        return f"APIKey({MASK})"

    __str__ = __repr__

    def __format__(self, _spec: str) -> str:
        return repr(self)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, APIKey) and other._value == self._value

    def __hash__(self) -> int:
        return hash((APIKey, self._value))

    def __reduce__(self) -> str | tuple[object, ...]:
        raise TypeError("Klucza API nie można serializować ani kopiować.")

    def __copy__(self) -> APIKey:
        raise TypeError("Klucza API nie można serializować ani kopiować.")

    def __deepcopy__(self, _memo: object) -> APIKey:
        raise TypeError("Klucza API nie można serializować ani kopiować.")


@runtime_checkable
class CredentialSource(Protocol):
    """Źródło kluczy API według ``provider_id`` (Etap 22: Windows Credential Manager)."""

    def api_key(self, provider_id: str) -> APIKey | None: ...


class StaticCredentials:
    """Klucze przekazane w czasie działania (Etap 20) – tylko w pamięci procesu."""

    def __init__(self, keys: Mapping[str, APIKey] | None = None) -> None:
        self._keys = dict(keys or {})

    def api_key(self, provider_id: str) -> APIKey | None:
        return self._keys.get(provider_id)

    def __repr__(self) -> str:
        return f"StaticCredentials(providers={sorted(self._keys)!r})"


class EnvironmentCredentials:
    """Klucze ze zmiennych środowiskowych – dla testów ręcznych i deweloperskich.

    Aplikacja nie używa tego źródła automatycznie; wartości nie są nigdzie zapisywane.
    """

    def __init__(self, variables: Mapping[str, str]) -> None:
        self._variables = dict(variables)

    def api_key(self, provider_id: str) -> APIKey | None:
        name = self._variables.get(provider_id)
        value = os.environ.get(name, "") if name else ""
        return APIKey(value) if value.strip() else None

    def __repr__(self) -> str:
        return f"EnvironmentCredentials(variables={self._variables!r})"
