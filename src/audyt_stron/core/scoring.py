"""Kompatybilna etykieta wyniku używana przez istniejące widżety pulpitu."""

from __future__ import annotations

from enum import Enum


class ScoreLevel(Enum):
    EXCELLENT = "Bardzo dobry"
    GOOD = "Dobry"
    FAIR = "Wymaga poprawy"
    POOR = "Słaby"

    @property
    def label(self) -> str:
        return self.value


def score_level(score: int) -> ScoreLevel:
    """Starszy próg kart pulpitu, zachowany dla kompatybilności Etapów 1–10."""
    if score >= 90:
        return ScoreLevel.EXCELLENT
    if score >= 70:
        return ScoreLevel.GOOD
    if score >= 50:
        return ScoreLevel.FAIR
    return ScoreLevel.POOR
