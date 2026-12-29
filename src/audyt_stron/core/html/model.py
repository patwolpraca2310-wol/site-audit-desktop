"""Lekkie drzewo elementów HTML.

Przechodzenie po drzewie jest iteracyjne (bez rekurencji), więc głęboko zagnieżdżony albo
uszkodzony dokument nie przepełni stosu wywołań.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

_WHITESPACE = re.compile(r"\s+")
#: Elementy, których zawartość nie jest widocznym tekstem strony.
NON_TEXT_TAGS = frozenset({"script", "style", "template", "noscript"})


def normalize_space(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


@dataclass(eq=False)
class Element:
    tag: str
    attrs: dict[str, str]
    line: int = 0
    parent: Element | None = None
    children: list[Element | str] = field(default_factory=list)

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrs.get(name, default)

    def has(self, name: str) -> bool:
        return name in self.attrs

    def attr(self, name: str) -> str:
        """Wartość atrybutu bez białych znaków na brzegach ('' gdy brak)."""
        return (self.attrs.get(name) or "").strip()

    def iter(self) -> Iterator[Element]:
        """Potomkowie w kolejności dokumentu (bez samego elementu)."""
        stack = [child for child in reversed(self.children) if isinstance(child, Element)]
        while stack:
            element = stack.pop()
            yield element
            stack.extend(c for c in reversed(element.children) if isinstance(c, Element))

    def ancestors(self) -> Iterator[Element]:
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def find_ancestor(self, *tags: str) -> Element | None:
        return next((node for node in self.ancestors() if node.tag in tags), None)

    def text(self, *, include_alt: bool = False) -> str:
        """Tekst elementu (bez skryptów i stylów), ze znormalizowanymi odstępami."""
        parts: list[str] = []
        stack: list[Element | str] = list(reversed(self.children))
        while stack:
            node = stack.pop()
            if isinstance(node, str):
                parts.append(node)
            elif node.tag not in NON_TEXT_TAGS:
                if include_alt and node.tag == "img":
                    parts.append(f" {node.attr('alt')} ")
                stack.extend(reversed(node.children))
        return normalize_space(" ".join(parts))

    def raw_text(self) -> str:
        """Surowa zawartość tekstowa (np. treść skryptu JSON-LD)."""
        return "".join(child for child in self.children if isinstance(child, str))

    def start_tag(self) -> str:
        attrs = "".join(
            f' {name}="{value}"' if value else f" {name}" for name, value in self.attrs.items()
        )
        return f"<{self.tag}{attrs}>"

    def snippet(self, limit: int = 180) -> str:
        """Skrócony fragment HTML elementu do pokazania w wynikach."""
        text = self.text(include_alt=True)
        body = self.start_tag()
        if text:
            body += f"{text[:80]}{'…' if len(text) > 80 else ''}</{self.tag}>"
        return body if len(body) <= limit else body[: limit - 1] + "…"


@dataclass(eq=False)
class HtmlDocument:
    root: Element
    elements: list[Element]
    source_length: int
    doctype: str | None = None
    base_url: str | None = None
    truncated: bool = False
    element_limit_reached: bool = False
    stray_end_tags: int = 0
    implicitly_closed: int = 0
    parse_errors: list[str] = field(default_factory=list)
    _by_tag: dict[str, list[Element]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for element in self.elements:
            self._by_tag.setdefault(element.tag, []).append(element)

    def find_all(self, *tags: str) -> list[Element]:
        if len(tags) == 1:
            return list(self._by_tag.get(tags[0], ()))
        wanted = set(tags)
        return [element for element in self.elements if element.tag in wanted]

    def first(self, tag: str) -> Element | None:
        found = self._by_tag.get(tag)
        return found[0] if found else None

    def has_tag(self, tag: str) -> bool:
        return bool(self._by_tag.get(tag))

    def elements_with_id(self, element_id: str) -> list[Element]:
        return [element for element in self.elements if element.get("id") == element_id]

    @property
    def html(self) -> Element | None:
        return self.first("html")

    @property
    def head(self) -> Element | None:
        return self.first("head")

    @property
    def body(self) -> Element | None:
        return self.first("body")

    def visible_text(self) -> str:
        """Tekst treści strony (body albo cały fragment, bez head, skryptów i stylów)."""
        container = self.body or self.root
        if container is self.root:
            head = self.head
            texts = [
                child if isinstance(child, str) else child.text()
                for child in self.root.children
                if not (isinstance(child, Element) and (child is head or child.tag == "title"))
            ]
            return normalize_space(" ".join(texts))
        return container.text()

    @property
    def is_fragment(self) -> bool:
        return self.html is None and self.body is None
