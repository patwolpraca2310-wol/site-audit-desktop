"""Deterministyczne porównanie dwóch historycznych snapshotów."""

from audyt_stron.core.comparison.engine import compare_snapshots
from audyt_stron.core.comparison.models import ChangeState, ComparisonResult

__all__ = ["ChangeState", "ComparisonResult", "compare_snapshots"]
