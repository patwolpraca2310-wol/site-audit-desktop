"""Heurystyka: czy dokument pobrany przez HTTP prawdopodobnie wymaga renderowania JavaScript.

Wynik nie jest pewnikiem – ``confidence`` i lista sygnałów trafiają do wyniku audytu.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from audyt_stron.core.html.model import HtmlDocument
from audyt_stron.core.text import characters

APP_ROOT_IDS = frozenset({"root", "app", "__next", "__nuxt", "svelte", "q-app", "application"})
_BUNDLE_MARKERS = ("/_next/", "/_nuxt/", "chunk", "bundle", "runtime", "vendor")
#: Pliki budowane przez bundlery z hashem w nazwie, np. main.3f9a2c1b.js, app-8d2e41f0.js.
_HASHED_BUNDLE = re.compile(r"(?:^|/)(?:main|app|index)[.-][0-9a-f]{6,}\.js", re.IGNORECASE)
NEEDS_RENDERING_SCORE = 3
#: Tyle widocznego tekstu w HTML oznacza, że treść jest renderowana po stronie serwera.
RICH_TEXT_CHARS = 800


@dataclass(frozen=True)
class RenderingAssessment:
    score: int
    signals: tuple[str, ...]

    @property
    def needs_rendering(self) -> bool:
        return self.score >= NEEDS_RENDERING_SCORE

    @property
    def confidence(self) -> str:
        if self.score >= 5:
            return "wysoka"
        if self.score >= NEEDS_RENDERING_SCORE:
            return "średnia"
        return "niska" if self.score else "brak sygnałów"

    @property
    def uncertain(self) -> bool:
        """Pojedyncze sygnały, ale za mało, by uznać stronę za aplikację JavaScript."""
        return 0 < self.score < NEEDS_RENDERING_SCORE


def assess_rendering(document: HtmlDocument) -> RenderingAssessment:
    score = 0
    signals: list[str] = []
    text_length = len(document.visible_text())
    scripts = document.find_all("script")
    if text_length < 150:
        score += 2
        signals.append(f"bardzo mało tekstu ({characters(text_length)})")
    elif text_length < 500:
        score += 1
        signals.append(f"mało tekstu ({characters(text_length)})")
    empty_root = False
    for element in document.elements:
        is_root = element.attr("id").lower() in APP_ROOT_IDS or element.has("data-reactroot")
        if (is_root or element.tag == "app-root" or element.has("ng-app")) and len(
            element.text()
        ) < 50:
            score += 3
            empty_root = True
            label = f'{element.tag} id="{element.attr("id")}"' if element.has("id") else element.tag
            signals.append(f"pusty kontener aplikacji <{label}>")
            break
    noscript = " ".join(n.raw_text().lower() for n in document.find_all("noscript"))
    if "javascript" in noscript:
        score += 2
        signals.append("komunikat <noscript> o wymaganym JavaScript")
    bundles = [
        s
        for s in scripts
        if any(marker in s.attr("src").lower() for marker in _BUNDLE_MARKERS)
        or _HASHED_BUNDLE.search(s.attr("src"))
    ]
    if len(scripts) >= 5 and text_length < 800:
        score += 1
        signals.append(f"dużo skryptów ({len(scripts)}) przy małej ilości treści")
    if bundles:
        score += 1
        signals.append("skrypty typowe dla aplikacji SPA (bundle/chunk)")
    if text_length >= RICH_TEXT_CHARS and not empty_root and score >= NEEDS_RENDERING_SCORE:
        # Strona renderowana po stronie serwera (np. Gatsby, Next) z komunikatem <noscript>
        # i paczkami JS – treść jest już w HTML, więc same te sygnały nie wystarczą.
        score = NEEDS_RENDERING_SCORE - 1
        signals.append(f"treść jest już w HTML ({characters(text_length)})")
    return RenderingAssessment(score, tuple(signals))
