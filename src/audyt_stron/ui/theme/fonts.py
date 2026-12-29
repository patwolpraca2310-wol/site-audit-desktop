"""Dobór krojów pisma: Segoe UI Variable (Windows 11) z bezpiecznymi zamiennikami."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from PySide6.QtGui import QFont, QFontDatabase

_TEXT = ("Segoe UI Variable Text", "Segoe UI", "Arial")
_DISPLAY = ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", "Arial")
_MONO = ("Cascadia Mono", "Cascadia Code", "Consolas", "Courier New")


@dataclass(frozen=True)
class FontFamilies:
    text: str
    display: str
    mono: str


@cache
def font_families() -> FontFamilies:
    """Zwraca pierwsze dostępne w systemie kroje (wymaga istniejącej QGuiApplication)."""
    available = set(QFontDatabase.families())

    def pick(candidates: tuple[str, ...]) -> str:
        return next((name for name in candidates if name in available), candidates[-1])

    return FontFamilies(text=pick(_TEXT), display=pick(_DISPLAY), mono=pick(_MONO))


def make_font(
    pixel_size: int, weight: QFont.Weight = QFont.Weight.Normal, *, role: str = "text"
) -> QFont:
    """Font w pikselach logicznych (Qt przelicza je dla skalowania ekranu)."""
    families = font_families()
    family = {"text": families.text, "display": families.display, "mono": families.mono}[role]
    font = QFont(family)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    return font
