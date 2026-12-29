"""Jedno źródło jawnych tolerancji szumu pomiarowego."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricTolerance:
    absolute: float
    relative: float = 0.0
    lower_is_better: bool = True

    def threshold(self, before: float) -> float:
        return max(self.absolute, abs(before) * self.relative)


PERFORMANCE_TOLERANCES: dict[str, MetricTolerance] = {
    "score": MetricTolerance(2.0, lower_is_better=False),
    "lcp": MetricTolerance(200.0, 0.05),
    "cls": MetricTolerance(0.02, 0.05),
    "fcp": MetricTolerance(150.0, 0.05),
    "tbt": MetricTolerance(100.0, 0.08),
    "si": MetricTolerance(200.0, 0.05),
    # TTI jest metryką pomocniczą i bardziej zaszumioną niż LCP (zależy od ciszy CPU i sieci).
    "tti": MetricTolerance(300.0, 0.08),
    "inp": MetricTolerance(50.0, 0.05),
    "ttfb": MetricTolerance(100.0, 0.08),
    "requests": MetricTolerance(3.0, 0.05),
    "transfer": MetricTolerance(50 * 1024.0, 0.05),
}

PAGE_SCORE_TOLERANCE = 2
