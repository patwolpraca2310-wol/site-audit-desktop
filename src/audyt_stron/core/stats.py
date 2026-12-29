"""Statystyki zbiorcze audytów (np. dla Dashboardu)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from audyt_stron.core.models import AuditSummary

WEEK = timedelta(days=7)


@dataclass(frozen=True)
class AuditStats:
    total: int
    average_score: int | None
    issues: int
    critical_issues: int
    last_week: int
    previous_week: int

    @property
    def weekly_change(self) -> int:
        return self.last_week - self.previous_week


def compute_stats(audits: Sequence[AuditSummary], now: datetime) -> AuditStats:
    """Liczy statystyki; „ostatni tydzień” to 7 dni przed chwilą ``now``."""
    scores = [audit.score for audit in audits]
    return AuditStats(
        total=len(audits),
        average_score=round(sum(scores) / len(scores)) if scores else None,
        issues=sum(audit.issues for audit in audits),
        critical_issues=sum(audit.critical_issues for audit in audits),
        last_week=sum(1 for audit in audits if now - WEEK < audit.finished_at <= now),
        previous_week=sum(
            1 for audit in audits if now - 2 * WEEK < audit.finished_at <= now - WEEK
        ),
    )
