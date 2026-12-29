"""Fakty o podstronie potrzebne do analizy całej witryny.

Crawler wyodrębnia je raz, gdy dokument jest w pamięci, a analiza SEO i techniczna witryny
korzysta już tylko z nich – bez przechowywania pełnego HTML i bez ponownych żądań sieciowych.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urljoin

from audyt_stron.core.html.model import HtmlDocument
from audyt_stron.core.net.urls import normalize_url
from audyt_stron.core.seo import extract
from audyt_stron.core.seo.extract import LinkRef
from audyt_stron.core.seo.page_type import PageType, PageTypeGuess, classify_page, schema_types
from audyt_stron.core.seo.similarity import normalize_text, sketch

MAX_LINKS = 1000
MAX_RESOURCES = 500


@dataclass(frozen=True)
class ResourceFact:
    kind: str  # css, js, img, font, iframe
    url: str  # adres absolutny ("" dla data URI i niepoprawnych)
    raw: str


@dataclass(frozen=True)
class PageFacts:
    url: str
    title: str = ""
    title_count: int = 0
    description: str = ""
    description_count: int = 0
    h1: tuple[str, ...] = ()
    lang: str = ""
    canonicals: tuple[str, ...] = ()  # adresy absolutne z <link rel="canonical"> i nagłówka Link
    canonical_raw: tuple[str, ...] = ()
    meta_robots: Mapping[str, frozenset[str]] = field(default_factory=dict)
    x_robots: Mapping[str, frozenset[str]] = field(default_factory=dict)
    hreflang: tuple[tuple[str, str], ...] = ()  # (kod języka, adres absolutny)
    links: tuple[LinkRef, ...] = ()
    link_count: int = 0
    word_count: int = 0
    content_hash: str = ""
    content_sketch: tuple[int, ...] = ()
    page_type: PageType = PageType.OTHER
    page_type_signals: tuple[str, ...] = ()
    schema_types: tuple[str, ...] = ()
    resources: tuple[ResourceFact, ...] = ()
    html_bytes: int = 0
    dom_elements: int = 0
    rendered: bool = False
    needs_rendering: bool = False

    @property
    def search_directives(self) -> set[str]:
        """Dyrektywy robots (meta i X-Robots-Tag) dla ogólnych wyszukiwarek."""
        merged: dict[str, set[str]] = {}
        for source in (self.meta_robots, self.x_robots):
            for bot, values in source.items():
                merged.setdefault(bot, set()).update(values)
        return extract.directives_for_search(merged)

    @property
    def noindex(self) -> bool:
        return extract.is_noindex(self.search_directives)

    @property
    def nofollow(self) -> bool:
        return extract.is_nofollow(self.search_directives)

    @property
    def page_type_guess(self) -> PageTypeGuess:
        return PageTypeGuess(self.page_type, self.page_type_signals)


def extract_facts(
    document: HtmlDocument,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    rendered: bool = False,
    needs_rendering: bool = False,
) -> PageFacts:
    headers = headers or {}
    titles = document.find_all("title")
    descriptions = extract.meta_by_name(document, "description")
    canonical_elements = extract.canonical_elements(document)
    canonical_raw = [element.attr("href") for element in canonical_elements]
    canonicals = [normalize_url(urljoin(url, raw)) if raw else "" for raw in canonical_raw]
    link_header = headers.get("link", "")
    if link_header:
        for value in extract.header_canonicals(link_header, url):
            canonical_raw.append(value)
            canonicals.append(normalize_url(value))
    main_text = extract.main_content_text(document)
    words = extract.words(main_text)
    links = extract.link_refs(document, url)
    guess = classify_page(url, document)
    html = document.html
    return PageFacts(
        url=url,
        title=extract.title_text(document),
        title_count=len(titles),
        description=extract.description_text(document),
        description_count=len(descriptions),
        h1=tuple(extract.h1_texts(document)),
        lang=html.attr("lang") if html is not None else "",
        canonicals=tuple(canonicals),
        canonical_raw=tuple(canonical_raw),
        meta_robots={k: frozenset(v) for k, v in extract.meta_robots(document).items()},
        x_robots={
            k: frozenset(v)
            for k, v in extract.parse_x_robots_tag(headers.get("x-robots-tag", "")).items()
        },
        hreflang=tuple(
            (entry.lang, entry.url) for entry in extract.hreflang_entries(document, url)
        ),
        links=tuple(links[:MAX_LINKS]),
        link_count=len(links),
        word_count=len(words),
        content_hash=hashlib.sha1(
            normalize_text(main_text).encode(), usedforsecurity=False
        ).hexdigest()
        if words
        else "",
        content_sketch=sketch(main_text),
        page_type=guess.page_type,
        page_type_signals=guess.signals,
        schema_types=tuple(dict.fromkeys(schema_types(document))),
        resources=tuple(
            ResourceFact(ref.kind, ref.url, ref.raw)
            for ref in extract.resource_refs(document, url)[:MAX_RESOURCES]
        ),
        html_bytes=document.source_length,
        dom_elements=len(document.elements),
        rendered=rendered,
        needs_rendering=needs_rendering,
    )
