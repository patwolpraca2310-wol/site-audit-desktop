"""Heurystyczne rozpoznawanie typu podstrony po ścieżce adresu (blog, produkt).

To przybliżenie – interfejs opisuje wynik jako „prawdopodobnie blog/produkt”. Moduł jest
oddzielony od rdzenia crawlera i łatwo go rozbudować albo zastąpić.
"""

from __future__ import annotations

from enum import Enum
from urllib.parse import unquote, urlsplit

BLOG_MARKERS = frozenset(
    {
        "blog",
        "aktualnosci",
        "aktualności",
        "news",
        "article",
        "articles",
        "artykul",
        "artykuly",
        "artykuły",
        "wpis",
        "wpisy",
        "poradnik",
        "poradniki",
        "post",
        "posts",
    }
)
PRODUCT_MARKERS = frozenset(
    {
        "produkt",
        "produkty",
        "product",
        "products",
        "shop",
        "sklep",
        "woocommerce",
        "item",
        "items",
        "p",
        "kategoria-produktu",
        "product-category",
    }
)


class PageKind(Enum):
    BLOG = "blog"
    PRODUCT = "product"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {"blog": "prawdopodobnie blog", "product": "prawdopodobnie produkt", "other": "–"}[
            self.value
        ]


def classify_url(url: str) -> PageKind:
    segments = [unquote(s).lower() for s in urlsplit(url).path.split("/") if s]
    if any(segment in BLOG_MARKERS for segment in segments[:3]):
        return PageKind.BLOG
    if any(segment in PRODUCT_MARKERS for segment in segments[:3]):
        return PageKind.PRODUCT
    return PageKind.OTHER
