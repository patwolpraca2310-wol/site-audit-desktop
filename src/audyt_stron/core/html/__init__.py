"""Model dokumentu HTML i odporny parser (bez zależności od Qt)."""

from audyt_stron.core.html.model import Element, HtmlDocument
from audyt_stron.core.html.parser import MAX_ELEMENTS, MAX_SOURCE_CHARS, parse_html

__all__ = ["MAX_ELEMENTS", "MAX_SOURCE_CHARS", "Element", "HtmlDocument", "parse_html"]
