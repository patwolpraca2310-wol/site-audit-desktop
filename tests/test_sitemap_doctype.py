"""Regresja N-02: sitemap z DOCTYPE lub ENTITY jest odrzucana, zwykłe mapy działają bez zmian."""

from __future__ import annotations

import gzip
import time

import pytest

from audyt_stron.core.crawl.sitemap import (
    DOCTYPE_REJECTED,
    SitemapRejectedError,
    collect_sitemap_urls,
    parse_sitemap,
)
from audyt_stron.core.net.models import FetchResult

PLAIN = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/a</loc></url>
  <url><loc>https://example.com/b</loc></url>
</urlset>"""

WITH_DOCTYPE = b"""<?xml version="1.0"?>
<!DOCTYPE urlset [<!ENTITY loc "https://example.com/z">]>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>&loc;</loc></url></urlset>"""

EMPTY_DOCTYPE = b"""<?xml version="1.0"?>
<!DOCTYPE urlset>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/a</loc></url></urlset>"""

EXTERNAL_ENTITY = b"""<?xml version="1.0"?>
<!DOCTYPE urlset [<!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini">]>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>&xxe;</loc></url></urlset>"""


def laughs(levels: int = 9) -> bytes:
    """Klasyczna „bomba miliarda śmiechów”: kilka poziomów zagnieżdżonych encji."""
    entities = ['<!ENTITY a0 "lol">']
    for level in range(1, levels + 1):
        previous = f"&a{level - 1};"
        entities.append(f'<!ENTITY a{level} "{previous * 10}">')
    return (
        f'<?xml version="1.0"?><!DOCTYPE urlset [{"".join(entities)}]>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>&a{levels};</loc>'
        "</url></urlset>"
    ).encode()


def test_plain_sitemap_still_parses() -> None:
    assert parse_sitemap(PLAIN) == ("urlset", ["https://example.com/a", "https://example.com/b"])
    assert parse_sitemap(gzip.compress(PLAIN))[0] == "urlset"


@pytest.mark.parametrize(
    "document", [WITH_DOCTYPE, EMPTY_DOCTYPE, EXTERNAL_ENTITY, laughs()], ids=lambda d: d[:40].hex()
)
def test_documents_with_doctype_are_rejected(document: bytes) -> None:
    with pytest.raises(SitemapRejectedError):
        parse_sitemap(document)
    with pytest.raises(SitemapRejectedError):
        parse_sitemap(gzip.compress(document))


def test_doctype_is_rejected_in_other_encodings() -> None:
    utf16 = WITH_DOCTYPE.decode().replace('<?xml version="1.0"?>', "").encode("utf-16")
    with pytest.raises(SitemapRejectedError):
        parse_sitemap(utf16)


def test_laughs_bomb_is_rejected_immediately_without_expansion() -> None:
    started = time.monotonic()
    with pytest.raises(SitemapRejectedError):
        parse_sitemap(laughs(levels=20))  # po rozwinięciu miałaby ponad 10^20 znaków
    assert time.monotonic() - started < 1


def test_rejected_sitemap_is_reported_and_does_not_break_the_audit() -> None:
    bodies = {
        "https://example.com/zla.xml": WITH_DOCTYPE,
        "https://example.com/dobra.xml": PLAIN,
    }

    def fetch(url: str, _cancel: object) -> FetchResult:
        return FetchResult(url, url, 200, "OK", {}, bodies[url], 0)

    info = collect_sitemap_urls(
        ["https://example.com/zla.xml", "https://example.com/dobra.xml"], fetch, lambda url: True
    )
    assert info.urls == ("https://example.com/a", "https://example.com/b")
    assert any(DOCTYPE_REJECTED in error for error in info.errors)
    rejected = next(item for item in info.files if item.url.endswith("zla.xml"))
    assert rejected.error == DOCTYPE_REJECTED
