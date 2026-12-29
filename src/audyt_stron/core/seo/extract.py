"""Wyodrębnianie danych SEO z dokumentu HTML.

Jedno miejsce parsowania title, meta robots, canonical, hreflang, linków, zasobów i treści –
korzystają z niego reguły jednej strony i fakty zbierane przez crawler do analizy witryny.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from audyt_stron.core.html.model import NON_TEXT_TAGS, Element, HtmlDocument, normalize_space
from audyt_stron.core.net.urls import normalize_url, resolve_link

#: Elementy „szablonu” (menu, nagłówek, stopka) pomijane przy liczeniu treści głównej.
BOILERPLATE_TAGS = frozenset({"header", "nav", "footer", "aside"})
BOILERPLATE_ROLES = frozenset({"navigation", "banner", "contentinfo", "complementary"})
#: Dyrektywy robots z wartością po dwukropku (nie są nazwą robota).
_VALUE_DIRECTIVES = frozenset(
    {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}
)
_WORD = re.compile(r"\w+", re.UNICODE)
GENERIC_BOT = "*"
_ROBOT_META_NAMES = frozenset(
    {"robots", "googlebot", "googlebot-news", "bingbot", "yandex", "slurp", "duckduckbot"}
)


def meta_by_name(document: HtmlDocument, name: str) -> list[Element]:
    return [m for m in document.find_all("meta") if m.attr("name").lower() == name]


def links_with_rel(document: HtmlDocument, *rels: str) -> list[Element]:
    wanted = set(rels)
    return [
        link for link in document.find_all("link") if wanted & set(link.attr("rel").lower().split())
    ]


def title_text(document: HtmlDocument) -> str:
    title = document.first("title")
    return title.text() if title is not None else ""


def description_text(document: HtmlDocument) -> str:
    metas = meta_by_name(document, "description")
    return normalize_space(metas[0].attr("content")) if metas else ""


def h1_texts(document: HtmlDocument) -> list[str]:
    return [h.text(include_alt=True) for h in document.find_all("h1")]


# --- robots ----------------------------------------------------------------------------------


def _split_directives(content: str) -> set[str]:
    directives = set()
    for part in content.split(","):
        token = part.strip().lower()
        if not token:
            continue
        name = token.split(":", 1)[0].strip()
        directives.add(name if name in _VALUE_DIRECTIVES else token)
    return directives


def meta_robots(document: HtmlDocument) -> dict[str, set[str]]:
    """Dyrektywy z <meta name="robots|googlebot|…">: nazwa robota → zbiór dyrektyw."""
    result: dict[str, set[str]] = {}
    for meta in document.find_all("meta"):
        name = meta.attr("name").lower()
        if name in _ROBOT_META_NAMES:
            bot = GENERIC_BOT if name == "robots" else name
            result.setdefault(bot, set()).update(_split_directives(meta.attr("content")))
    return result


def parse_x_robots_tag(value: str) -> dict[str, set[str]]:
    """Nagłówek X-Robots-Tag, np. „noindex, nofollow” albo „googlebot: noindex”.

    Kilka wystąpień nagłówka jest łączonych przecinkiem – prefiks „robot:” obowiązuje do
    kolejnego prefiksu (to przybliżenie zachowania wyszukiwarek przy łączeniu nagłówków).
    """
    result: dict[str, set[str]] = {}
    bot = GENERIC_BOT
    for part in value.split(","):
        token = part.strip().lower()
        if not token:
            continue
        head, sep, rest = token.partition(":")
        head = head.strip()
        if sep and head not in _VALUE_DIRECTIVES and " " not in head:
            bot = head
            token = rest.strip()
            if not token:
                continue
        name = token.split(":", 1)[0].strip()
        result.setdefault(bot, set()).add(name if name in _VALUE_DIRECTIVES else token)
    return result


def directives_for_search(directives: Mapping[str, set[str]]) -> set[str]:
    """Dyrektywy obowiązujące ogólne wyszukiwarki (robots/* oraz googlebot)."""
    return set(directives.get(GENERIC_BOT, set())) | set(directives.get("googlebot", set()))


def is_noindex(directives: Iterable[str]) -> bool:
    values = set(directives)
    return "noindex" in values or "none" in values


def is_nofollow(directives: Iterable[str]) -> bool:
    values = set(directives)
    return "nofollow" in values or "none" in values


# --- canonical i hreflang --------------------------------------------------------------------


def canonical_elements(document: HtmlDocument) -> list[Element]:
    return links_with_rel(document, "canonical")


def header_canonicals(link_header: str, base_url: str) -> list[str]:
    """Adresy z nagłówka HTTP ``Link: <…>; rel="canonical"``."""
    found = []
    for match in re.finditer(r"<([^>]*)>\s*;([^,]*)", link_header):
        params = match.group(2).lower().replace(" ", "")
        if 'rel="canonical"' in params or "rel=canonical" in params:
            found.append(urljoin(base_url, match.group(1).strip()))
    return found


@dataclass(frozen=True)
class HreflangEntry:
    lang: str
    href: str
    url: str  # adres absolutny (znormalizowany) albo "" gdy niepoprawny
    element: Element


def hreflang_entries(document: HtmlDocument, base_url: str | None) -> list[HreflangEntry]:
    entries = []
    for link in links_with_rel(document, "alternate"):
        if not link.has("hreflang"):
            continue
        href = link.attr("href")
        url = ""
        if href:
            absolute = urljoin(base_url, href) if base_url else href
            if urlsplit(absolute).scheme in ("http", "https"):
                url = normalize_url(absolute)
        entries.append(HreflangEntry(link.attr("hreflang"), href, url, link))
    return entries


# --- treść -----------------------------------------------------------------------------------


def _collect_text(container: Element, skip_boilerplate: bool) -> str:
    parts: list[str] = []
    stack: list[Element | str] = list(reversed(container.children))
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            parts.append(node)
            continue
        if node.tag in NON_TEXT_TAGS:
            continue
        if skip_boilerplate and (
            node.tag in BOILERPLATE_TAGS or node.attr("role").lower() in BOILERPLATE_ROLES
        ):
            continue
        stack.extend(reversed(node.children))
    return normalize_space(" ".join(parts))


def main_content_text(document: HtmlDocument) -> str:
    """Treść główna: <main> (albo role="main"), a bez niego body bez menu, nagłówka i stopki."""
    main = document.first("main") or next(
        (e for e in document.elements if e.attr("role").lower() == "main"), None
    )
    if main is not None:
        return main.text()
    container = document.body or document.root
    return _collect_text(container, skip_boilerplate=True)


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


# --- linki i zasoby --------------------------------------------------------------------------


@dataclass(frozen=True)
class LinkRef:
    target: str  # znormalizowany adres absolutny
    anchor: str
    nofollow: bool
    raw_href: str


def link_refs(document: HtmlDocument, page_url: str) -> list[LinkRef]:
    """Linki <a>/<area> do stron http(s) z tekstem kotwicy i informacją o nofollow."""
    base = page_url
    base_element = document.first("base")
    if base_element is not None and base_element.attr("href"):
        base = resolve_link(page_url, base_element.attr("href")) or page_url
    refs = []
    for element in document.find_all("a", "area"):
        if not element.has("href"):
            continue
        target = resolve_link(base, element.attr("href"))
        if not target:
            continue
        anchor = (
            element.text(include_alt=True) or element.attr("aria-label") or element.attr("title")
        )
        nofollow = "nofollow" in element.attr("rel").lower().split()
        refs.append(LinkRef(target, anchor[:200], nofollow, element.attr("href")))
    return refs


@dataclass(frozen=True)
class ResourceRef:
    kind: str  # css, js, img, font, iframe
    url: str  # adres absolutny ("" gdy niepoprawny)
    raw: str
    element: Element


_FONT_EXTENSIONS = (".woff2", ".woff", ".ttf", ".otf", ".eot")


def resource_refs(document: HtmlDocument, page_url: str | None) -> list[ResourceRef]:
    refs: list[ResourceRef] = []

    def add(kind: str, raw: str, element: Element) -> None:
        raw = raw.strip()
        if not raw or raw.lower().startswith(("data:", "blob:", "javascript:")):
            url = ""
        else:
            absolute = urljoin(page_url, raw) if page_url else raw
            url = absolute if urlsplit(absolute).scheme in ("http", "https") else ""
        refs.append(ResourceRef(kind, url, raw, element))

    for link in document.find_all("link"):
        rels = set(link.attr("rel").lower().split())
        href = link.attr("href")
        if "stylesheet" in rels:
            add("css", href, link)
        elif ("preload" in rels and link.attr("as").lower() == "font") or href.lower().split("?")[
            0
        ].endswith(_FONT_EXTENSIONS):
            add("font", href, link)
    for script in document.find_all("script"):
        if script.has("src"):
            add("js", script.attr("src"), script)
    for image in document.find_all("img"):
        if image.has("src"):
            add("img", image.attr("src"), image)
    for frame in document.find_all("iframe"):
        if frame.has("src"):
            add("iframe", frame.attr("src"), frame)
    return refs


def dom_depth(document: HtmlDocument) -> int:
    """Największa głębokość zagnieżdżenia elementów (liczona od korzenia dokumentu)."""
    depth: dict[int, int] = {}
    deepest = 0
    for element in document.elements:  # rodzic występuje przed dziećmi (kolejność dokumentu)
        parent = element.parent
        level = depth.get(id(parent), 0) + 1 if parent is not None else 1
        depth[id(element)] = level
        deepest = max(deepest, level)
    return deepest
