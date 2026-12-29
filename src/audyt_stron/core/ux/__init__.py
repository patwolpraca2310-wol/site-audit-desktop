"""Etap 10: automatyczna analiza UX i elementów konwersji."""

from audyt_stron.core.ux.analysis import analyze_page
from audyt_stron.core.ux.models import Confidence, PageUxAudit, SiteUxAudit

__all__ = ["Confidence", "PageUxAudit", "SiteUxAudit", "analyze_page"]
