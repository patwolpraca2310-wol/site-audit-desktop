"""Czytelna nazwa elementu (uproszczona „accessible name”) wyznaczana z samego HTML."""

from __future__ import annotations

from audyt_stron.core.html.model import Element, HtmlDocument, normalize_space


def is_hidden(element: Element) -> bool:
    """Element ukryty atrybutami (nie da się tego ocenić dla ukrycia przez CSS)."""
    for node in (element, *element.ancestors()):
        if node.has("hidden") or node.attr("aria-hidden").lower() == "true":
            return True
    return False


def accessible_name(element: Element, document: HtmlDocument) -> str:
    label = element.attr("aria-label")
    if label:
        return label
    labelled_by = element.attr("aria-labelledby")
    if labelled_by:
        texts = [
            target.text(include_alt=True)
            for target_id in labelled_by.split()
            for target in document.elements_with_id(target_id)
        ]
        name = normalize_space(" ".join(texts))
        if name:
            return name
    if element.tag == "input" and element.attr("type").lower() in ("submit", "button", "reset"):
        return element.attr("value") or element.attr("title")
    if element.tag == "input" and element.attr("type").lower() == "image":
        return element.attr("alt") or element.attr("title")
    text = element.text(include_alt=True)
    if not text:
        text = " ".join(
            child.attr("aria-label") or child.attr("title")
            for child in element.iter()
            if child.tag in ("svg", "i", "span")
        ).strip()
    return text or element.attr("title")
