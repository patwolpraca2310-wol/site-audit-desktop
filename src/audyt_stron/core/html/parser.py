"""Odporny parser HTML oparty na ``html.parser`` z biblioteki standardowej.

Radzi sobie z niepełnym i uszkodzonym HTML, fragmentami bez ``html``/``body`` oraz pustymi
danymi. Limity chronią aplikację przed zawieszeniem na ekstremalnie dużych dokumentach.
"""

from __future__ import annotations

import logging
from html.parser import HTMLParser

from audyt_stron.core.html.model import Element, HtmlDocument

log = logging.getLogger(__name__)

#: Maksymalna liczba znaków analizowanego źródła (nadmiar jest odcinany).
MAX_SOURCE_CHARS = 5_000_000
#: Maksymalna liczba elementów w drzewie – dalsze znaczniki są pomijane.
MAX_ELEMENTS = 150_000
#: Maksymalna głębokość zagnieżdżenia; głębsze elementy są dołączane płasko.
MAX_DEPTH = 400

VOID_ELEMENTS = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    ]
)
_CLOSES_PARAGRAPH = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "div",
        "dl",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "main",
        "menu",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    ]
)
_SIBLING_CLOSE = {
    "li": ("li",),
    "dt": ("dt", "dd"),
    "dd": ("dt", "dd"),
    "option": ("option",),
    "tr": ("tr", "td", "th"),
    "td": ("td", "th"),
    "th": ("td", "th"),
}


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document", {})
        self.stack: list[Element] = [self.root]
        self.elements: list[Element] = []
        self.doctype: str | None = None
        self.limit_reached = False
        self.stray_end_tags = 0
        self.implicitly_closed = 0

    # --- znaczniki ---------------------------------------------------------------------------

    def handle_decl(self, decl: str) -> None:
        if decl.lower().startswith("doctype") and self.doctype is None:
            self.doctype = decl

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, self_closing=tag in VOID_ELEMENTS)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.implicitly_closed += len(self.stack) - 1 - index
                del self.stack[index:]
                return
        if tag not in VOID_ELEMENTS:
            self.stray_end_tags += 1

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)

    # --- pomocnicze ---------------------------------------------------------------------------

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], *, self_closing: bool) -> None:
        if len(self.elements) >= MAX_ELEMENTS:
            self.limit_reached = True
            return
        self._close_implied(tag)
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or "")
        parent = self.stack[-1]
        element = Element(tag, attributes, line=self.getpos()[0], parent=parent)
        parent.children.append(element)
        self.elements.append(element)
        if not self_closing and len(self.stack) < MAX_DEPTH:
            self.stack.append(element)

    def _close_implied(self, tag: str) -> None:
        top = self.stack[-1].tag
        if top == "p" and tag in _CLOSES_PARAGRAPH:
            self._pop()
        elif tag in _SIBLING_CLOSE and top in _SIBLING_CLOSE[tag]:
            self._pop()
            if tag == "tr" and self.stack[-1].tag == "tr":
                self._pop()

    def _pop(self) -> None:
        if len(self.stack) > 1:
            self.stack.pop()
            self.implicitly_closed += 1


def parse_html(source: str | None, base_url: str | None = None) -> HtmlDocument:
    """Buduje ``HtmlDocument`` z dowolnego tekstu – nigdy nie zgłasza wyjątku."""
    text = source or ""
    truncated = len(text) > MAX_SOURCE_CHARS
    if truncated:
        text = text[:MAX_SOURCE_CHARS]
    builder = _TreeBuilder()
    errors: list[str] = []
    try:
        builder.feed(text)
        builder.close()
    except Exception as error:  # html.parser bywa zaskakiwany bardzo nietypową składnią
        log.warning("Błąd parsera HTML: %s", error, exc_info=True)
        errors.append(f"Parser przerwał analizę części dokumentu ({type(error).__name__}).")
    return HtmlDocument(
        root=builder.root,
        elements=builder.elements,
        source_length=len(source or ""),
        doctype=builder.doctype,
        base_url=base_url,
        truncated=truncated,
        element_limit_reached=builder.limit_reached,
        stray_end_tags=builder.stray_end_tags,
        implicitly_closed=builder.implicitly_closed,
        parse_errors=errors,
    )
