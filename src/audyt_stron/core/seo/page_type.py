"""Heurystyczne rozpoznawanie typu podstrony (strona główna, usługa, produkt, kategoria,
artykuł, kontakt, o nas).

To HEURYSTYKA – wynik zawiera listę sygnałów, na podstawie których go ustalono, i jest
opisywany w interfejsie jako „prawdopodobnie”. Kolejność decyzji:

1. ścieżka „/” (lub /index.html) → strona główna,
2. typ danych strukturalnych schema.org (Product, Article, Service, CollectionPage…),
3. segmenty adresu (np. /kontakt, /o-nas, /uslugi, /blog, /kategoria),
4. sygnały z treści (og:type, <article> z datą, formularz z telefonem na stronie kontaktu).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from urllib.parse import unquote, urlsplit

from audyt_stron.core.html.model import HtmlDocument


class PageType(Enum):
    HOME = "home"
    SERVICE = "service"
    PRODUCT = "product"
    CATEGORY = "category"
    ARTICLE = "article"
    CONTACT = "contact"
    ABOUT = "about"
    OTHER = "other"

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    PageType.HOME: "strona główna",
    PageType.SERVICE: "strona usługi",
    PageType.PRODUCT: "produkt",
    PageType.CATEGORY: "kategoria / lista",
    PageType.ARTICLE: "artykuł / blog",
    PageType.CONTACT: "kontakt",
    PageType.ABOUT: "o nas",
    PageType.OTHER: "inna",
}

#: Minimalna liczba słów treści głównej, poniżej której strona danego typu jest uznawana
#: za „cienką”. Progi są heurystyczne i zależą od roli strony – nie ma jednego minimum.
THIN_CONTENT_WORDS = {
    PageType.HOME: 120,
    PageType.SERVICE: 200,
    PageType.PRODUCT: 50,
    PageType.CATEGORY: 30,
    PageType.ARTICLE: 250,
    PageType.CONTACT: 15,
    PageType.ABOUT: 100,
    PageType.OTHER: 80,
}
#: Poniżej tylu słów strona jest „praktycznie pusta” (poza stroną kontaktu).
NEAR_EMPTY_WORDS = 20

SEGMENTS = {
    PageType.CONTACT: {"kontakt", "kontakty", "contact", "contact-us", "kontakt-z-nami"},
    PageType.ABOUT: {"o-nas", "onas", "about", "about-us", "o-firmie", "kim-jestesmy", "o-mnie"},
    PageType.SERVICE: {"uslugi", "usługi", "usluga", "usługa", "oferta", "services", "service"},
    PageType.CATEGORY: {
        "kategoria",
        "kategorie",
        "category",
        "categories",
        "kategoria-produktu",
        "product-category",
        "collections",
    },
    PageType.PRODUCT: {"produkt", "product", "products", "p", "item"},
    PageType.ARTICLE: {
        "blog",
        "aktualnosci",
        "aktualności",
        "news",
        "artykul",
        "artykuly",
        "artykuły",
        "article",
        "articles",
        "wpis",
        "poradnik",
        "poradniki",
        "post",
        "posts",
    },
}
SCHEMA_TYPES = {
    PageType.PRODUCT: {"product", "productgroup", "offer"},
    PageType.ARTICLE: {"article", "blogposting", "newsarticle", "techarticle", "report"},
    PageType.SERVICE: {"service", "professionalservice", "legalservice"},
    PageType.CATEGORY: {"collectionpage", "itemlist", "offercatalog"},
    PageType.CONTACT: {"contactpage"},
    PageType.ABOUT: {"aboutpage"},
}
_SCHEMA_ORDER = (
    PageType.PRODUCT,
    PageType.ARTICLE,
    PageType.CONTACT,
    PageType.ABOUT,
    PageType.CATEGORY,
    PageType.SERVICE,
)
# Kolejność segmentów: bardziej jednoznaczne najpierw (kontakt, o nas), usługi na końcu,
# bo „oferta” bywa też nazwą katalogu produktów.
_SEGMENT_ORDER = (
    PageType.CONTACT,
    PageType.ABOUT,
    PageType.ARTICLE,
    PageType.CATEGORY,
    PageType.PRODUCT,
    PageType.SERVICE,
)


@dataclass(frozen=True)
class PageTypeGuess:
    page_type: PageType
    signals: tuple[str, ...]

    @property
    def description(self) -> str:
        why = "; ".join(self.signals) if self.signals else "brak wyraźnych sygnałów"
        return f"prawdopodobnie {self.page_type.label} ({why})"


def schema_types(document: HtmlDocument) -> list[str]:
    """Typy schema.org z JSON-LD i mikrodanych (małymi literami)."""
    types: list[str] = []
    for script in document.find_all("script"):
        if script.attr("type").lower() != "application/ld+json":
            continue
        try:
            data = json.loads(script.raw_text())
        except ValueError:
            continue
        stack = [data]
        while stack and len(types) < 50:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                value = item.get("@type")
                values = value if isinstance(value, list) else [value]
                types.extend(v.lower() for v in values if isinstance(v, str))
                if "@graph" in item:
                    stack.append(item["@graph"])
    types.extend(
        e.attr("itemtype").rsplit("/", 1)[-1].lower()
        for e in document.elements
        if e.has("itemscope") and e.attr("itemtype")
    )
    return types


def classify_page(url: str | None, document: HtmlDocument) -> PageTypeGuess:
    segments: list[str] = []
    if url:
        path = urlsplit(url).path
        segments = [unquote(s).lower() for s in path.split("/") if s]
        last = segments[-1] if segments else ""
        if not segments or (len(segments) == 1 and last.startswith(("index.", "default."))):
            return PageTypeGuess(PageType.HOME, ("ścieżka „/”",))
    found_schema = set(schema_types(document))
    for page_type in _SCHEMA_ORDER:
        matched = found_schema & SCHEMA_TYPES[page_type]
        if matched:
            return PageTypeGuess(page_type, (f"schema.org: {', '.join(sorted(matched))}",))
    for page_type in _SEGMENT_ORDER:
        matched_segments = [s for s in segments[:3] if s in SEGMENTS[page_type]]
        if matched_segments:
            return PageTypeGuess(page_type, (f"adres zawiera „/{matched_segments[0]}”",))
    og_type = next(
        (
            m.attr("content").lower()
            for m in document.find_all("meta")
            if m.attr("property").lower() == "og:type"
        ),
        "",
    )
    if og_type in ("article", "product"):
        page_type = PageType.ARTICLE if og_type == "article" else PageType.PRODUCT
        return PageTypeGuess(page_type, (f"og:type = {og_type}",))
    if any(
        child.tag == "time" and child.has("datetime")
        for article in document.find_all("article")
        for child in article.iter()
    ):
        return PageTypeGuess(PageType.ARTICLE, ("<article> z datą publikacji <time>",))
    return PageTypeGuess(PageType.OTHER, ())
