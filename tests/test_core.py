"""Testy logiki bez interfejsu: walidacja adresów, statystyki, oceny i polskie formatowanie."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from audyt_stron.core.demo_data import DemoAuditRepository
from audyt_stron.core.scoring import ScoreLevel, score_level
from audyt_stron.core.stats import compute_stats
from audyt_stron.core.validation import normalize_url
from audyt_stron.ui.formatting import count_pl, format_relative_datetime, plural_pl

NOW = datetime(2026, 9, 26, 14, 30)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("example.com", "https://example.com"),
        ("  HTTPS://Example.COM/Oferta?x=1#sekcja ", "https://example.com/Oferta?x=1"),
        ("http://localhost:8000/panel", "http://localhost:8000/panel"),
        ("https://zażółć.pl", "https://zażółć.pl"),
        ("192.168.1.10", "https://192.168.1.10"),
        ("", None),
        ("nie adres", None),
        ("example", None),
        ("ftp://example.com", None),
        ("https://example.com:99999", None),
        ("https://-zly-.pl", None),
        ("https://", None),
    ],
)
def test_normalize_url(text: str, expected: str | None) -> None:
    assert normalize_url(text) == expected


def test_demo_statistics() -> None:
    audits = DemoAuditRepository(now=NOW).list_audits()
    stats = compute_stats(audits, NOW)
    assert (stats.total, stats.average_score) == (12, 78)
    assert (stats.issues, stats.critical_issues) == (220, 23)
    assert (stats.last_week, stats.previous_week, stats.weekly_change) == (7, 3, 4)


def test_demo_audits_are_sorted_newest_first() -> None:
    audits = DemoAuditRepository(now=NOW).list_audits()
    dates = [audit.finished_at for audit in audits]
    assert dates == sorted(dates, reverse=True)
    assert len({audit.audit_id for audit in audits}) == len(audits)


@pytest.mark.parametrize(
    ("score", "level"),
    [
        (100, ScoreLevel.EXCELLENT),
        (90, ScoreLevel.EXCELLENT),
        (89, ScoreLevel.GOOD),
        (70, ScoreLevel.GOOD),
        (69, ScoreLevel.FAIR),
        (50, ScoreLevel.FAIR),
        (49, ScoreLevel.POOR),
    ],
)
def test_score_level_thresholds(score: int, level: ScoreLevel) -> None:
    assert score_level(score) is level


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "problemów"),
        (1, "problem"),
        (2, "problemy"),
        (5, "problemów"),
        (12, "problemów"),
        (22, "problemy"),
        (104, "problemy"),
        (111, "problemów"),
    ],
)
def test_polish_plural_forms(count: int, expected: str) -> None:
    assert plural_pl(count, "problem", "problemy", "problemów") == expected


def test_count_groups_thousands_with_non_breaking_space() -> None:
    assert count_pl(12480, "znak", "znaki", "znaków") == "12 480 znaków"


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(hours=1), "Dzisiaj, 13:30"),
        (timedelta(days=1), "Wczoraj, 14:30"),
        (timedelta(days=3), "3 dni temu"),
        (timedelta(days=10), "16 wrz 2026"),
    ],
)
def test_relative_dates(age: timedelta, expected: str) -> None:
    assert format_relative_datetime(NOW - age, NOW) == expected
