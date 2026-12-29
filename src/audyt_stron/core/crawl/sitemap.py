"""Sitemap XML: zwykła mapa (urlset) i indeks map (sitemapindex), także skompresowane gzip.

Sitemap jest dodatkowym źródłem adresów – crawler i tak podąża za linkami na stronach.
Limity chronią przed bardzo dużymi i zagnieżdżonymi mapami.
"""

from __future__ import annotations

import gzip
import io
import logging
import xml.etree.ElementTree as ElementTree  # nosec B405
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from xml.parsers.expat import ExpatError, ParserCreate

from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.net.models import FetchError, FetchResult

log = logging.getLogger(__name__)

MAX_SITEMAP_FILES = 10
MAX_SITEMAP_URLS = 2000
MAX_SITEMAP_BYTES = 10 * 1024 * 1024
ResourceFetch = Callable[[str, CancelToken | None], FetchResult]
DOCTYPE_REJECTED = "niedozwolona deklaracja DOCTYPE"


class SitemapRejectedError(ValueError):
    """Sitemap z deklaracją typu dokumentu (DOCTYPE, ENTITY) jest odrzucana w całości.

    Prawdziwe mapy witryn (protokół sitemaps.org) nie mają DTD, a encje własne służą w XML do
    ataków typu „billion laughs” i odczytu zasobów zewnętrznych. Odrzucenie nie zależy od wersji
    Pythona ani biblioteki expat.
    """


def _reject_doctype(*_args: object) -> None:
    raise SitemapRejectedError(DOCTYPE_REJECTED)


def _reject_external_entity(*_args: str | None) -> int:
    raise SitemapRejectedError(DOCTYPE_REJECTED)


def _reject_doctype_declarations(data: bytes) -> None:
    """Przegląd dokumentu parserem expat, który zgłasza błąd przy pierwszej deklaracji DTD.

    Wywołania zwrotne działają na tokenach, więc wykrywają deklarację w każdym kodowaniu
    (UTF-8, UTF-16 itd.), a nie tylko jako ciąg bajtów ``<!DOCTYPE``. Niepoprawny XML pomijamy:
    jego błąd zgłosi właściwy parser.
    """
    expat = ParserCreate()
    expat.StartDoctypeDeclHandler = _reject_doctype
    expat.EntityDeclHandler = _reject_doctype
    expat.UnparsedEntityDeclHandler = _reject_doctype
    expat.ExternalEntityRefHandler = _reject_external_entity
    try:
        expat.Parse(data, True)
    except ExpatError:
        return


@dataclass(frozen=True)
class SitemapFile:
    url: str
    status: int | None = None
    kind: str = ""  # urlset, sitemapindex albo "" (nie wczytano)
    entries: int = 0
    error: str = ""


@dataclass(frozen=True)
class SitemapInfo:
    checked: tuple[str, ...] = ()
    loaded: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()  # unikalne adresy w zakresie witryny (źródło dla crawlera)
    errors: tuple[str, ...] = ()
    files: tuple[SitemapFile, ...] = ()
    entries: tuple[str, ...] = ()  # wszystkie wpisy <loc> z map adresów (z duplikatami)
    out_of_scope: tuple[str, ...] = ()
    invalid: tuple[str, ...] = ()  # wpisy, które nie są adresami http(s)
    truncated: bool = False  # osiągnięto limit plików lub adresów

    @property
    def found(self) -> bool:
        return bool(self.loaded)

    @property
    def summary(self) -> str:
        if self.loaded:
            return f"Sitemap: {len(self.loaded)} plik(i), adresów: {len(self.urls)}."
        if self.errors:
            return "Sitemap: " + "; ".join(self.errors[:2])
        return "Sitemap: nie znaleziono."


def parse_sitemap(data: bytes) -> tuple[str, list[str]]:
    """Zwraca rodzaj mapy ('urlset' albo 'sitemapindex') i adresy z elementów <loc>."""
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
            data = archive.read(MAX_SITEMAP_BYTES + 1)  # limit chroni przed „bombą” gzip
        if len(data) > MAX_SITEMAP_BYTES:
            raise ValueError("sitemap po rozpakowaniu przekracza limit rozmiaru")
    _reject_doctype_declarations(data)
    # DOCTYPE i ENTITY odrzucono wyżej, więc parser nie rozwija encji (Bandit B314).
    root = ElementTree.fromstring(data)  # nosec B314
    kind = root.tag.rsplit("}", 1)[-1].lower()
    locations = [
        element.text.strip()
        for element in root.iter()
        if element.tag.rsplit("}", 1)[-1].lower() == "loc" and element.text and element.text.strip()
    ]
    return kind, locations


def collect_sitemap_urls(
    candidates: Iterable[str],
    fetch: ResourceFetch,
    accept: Callable[[str], bool],
    cancel: CancelToken | None = None,
) -> SitemapInfo:
    """Wczytuje mapy (z indeksami) i zwraca adresy akceptowane przez ``accept`` (zakres).

    Zapisuje też wszystkie wpisy (także duplikaty, spoza zakresu i niepoprawne) oraz stan
    każdego pliku – do analizy jakości sitemap.
    """
    queue = list(dict.fromkeys(candidates))
    checked: list[str] = []
    loaded: list[str] = []
    urls: list[str] = []
    errors: list[str] = []
    files: list[SitemapFile] = []
    entries: list[str] = []
    out_of_scope: list[str] = []
    invalid: list[str] = []
    while queue and len(checked) < MAX_SITEMAP_FILES and len(entries) < MAX_SITEMAP_URLS:
        if cancel:
            cancel.raise_if_cancelled()
        sitemap_url = queue.pop(0)
        checked.append(sitemap_url)
        status: int | None = None
        try:
            result = fetch(sitemap_url, cancel)
            status = result.status
            if result.status >= 400:
                if result.status != 404:
                    errors.append(f"{sitemap_url}: HTTP {result.status}")
                files.append(SitemapFile(sitemap_url, status, error=f"HTTP {result.status}"))
                continue
            kind, locations = parse_sitemap(result.body)
        except FetchError as error:
            log.warning("Sitemap niedostępna %s: %s", sitemap_url, error.message)
            errors.append(f"{sitemap_url}: {error.message}")
            files.append(SitemapFile(sitemap_url, status, error=error.message))
            continue
        except SitemapRejectedError as error:
            log.warning("Sitemap odrzucona %s: %s", sitemap_url, error)
            errors.append(f"{sitemap_url}: {DOCTYPE_REJECTED}")
            files.append(SitemapFile(sitemap_url, status, error=DOCTYPE_REJECTED))
            continue
        except (ElementTree.ParseError, OSError, EOFError, ValueError) as error:
            log.warning("Uszkodzona sitemap %s: %s", sitemap_url, error)
            errors.append(f"{sitemap_url}: niepoprawny XML")
            files.append(SitemapFile(sitemap_url, status, error="niepoprawny XML"))
            continue
        if kind not in ("urlset", "sitemapindex"):
            errors.append(f"{sitemap_url}: nieznany format ({kind})")
            files.append(SitemapFile(sitemap_url, status, kind, error=f"nieznany format ({kind})"))
            continue
        loaded.append(sitemap_url)
        files.append(SitemapFile(sitemap_url, status, kind, len(locations)))
        locations = [urljoin(sitemap_url, location) for location in locations]
        if kind == "sitemapindex":
            queue.extend(loc for loc in locations if loc not in checked and loc not in queue)
            continue
        for location in locations:
            if len(entries) >= MAX_SITEMAP_URLS:
                break
            entries.append(location)
            if urlsplit(location).scheme not in ("http", "https"):
                invalid.append(location)
            elif not accept(location):
                out_of_scope.append(location)
            elif location not in urls:
                urls.append(location)
    truncated = bool(queue) or len(entries) >= MAX_SITEMAP_URLS
    return SitemapInfo(
        tuple(checked),
        tuple(loaded),
        tuple(urls),
        tuple(errors),
        tuple(files),
        tuple(entries),
        tuple(out_of_scope),
        tuple(invalid),
        truncated,
    )
