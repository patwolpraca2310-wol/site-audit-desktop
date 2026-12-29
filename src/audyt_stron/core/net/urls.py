"""Normalizacja i kanonizacja adresów URL (tryb URL i crawler).

``normalize_url`` zwraca adres do pobrania: małe litery w schemacie i hoście, bez domyślnego
portu i fragmentu ``#``, bez duplikatów parametrów i parametrów śledzących (utm_*, fbclid…).
Kolejność i wartości pozostałych parametrów są zachowane, bo mogą zmieniać treść strony.

``url_key`` służy tylko do wykrywania duplikatów: traktuje jako ten sam adres wersje
http/https, z „www.” i bez oraz z końcowym ukośnikiem i bez niego.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
#: Rozszerzenia plików, które nie są podstronami HTML (crawler ich nie pobiera).
SKIPPED_EXTENSIONS = frozenset(
    [
        "jpg",
        "jpeg",
        "png",
        "gif",
        "webp",
        "svg",
        "avif",
        "bmp",
        "ico",
        "tif",
        "tiff",
        "pdf",
        "zip",
        "rar",
        "7z",
        "gz",
        "tar",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "odt",
        "ods",
        "mp3",
        "mp4",
        "avi",
        "mov",
        "wmv",
        "webm",
        "wav",
        "ogg",
        "css",
        "js",
        "mjs",
        "map",
        "json",
        "xml",
        "txt",
        "woff",
        "woff2",
        "ttf",
        "otf",
        "eot",
        "exe",
        "msi",
        "dmg",
        "apk",
        "iso",
    ]
)
IGNORED_SCHEMES = frozenset(
    {"mailto", "tel", "javascript", "data", "ftp", "file", "sms", "callto", "skype", "whatsapp"}
)
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_NAMES = frozenset({"fbclid", "gclid", "msclkid", "mc_eid", "mc_cid", "yclid", "_ga"})


def link_scheme(href: str) -> str:
    """Schemat odnośnika w małych literach ('' dla adresów względnych)."""
    parts = urlsplit(href.strip())
    return parts.scheme.lower() if parts.scheme and not parts.netloc.startswith("//") else ""


def resolve_link(base_url: str, href: str) -> str | None:
    """Adres absolutny odnośnika albo ``None`` dla kotwic na tej samej stronie i schematów
    innych niż http(s)."""
    value = href.strip()
    if not value or value.startswith("#"):
        return None
    scheme = link_scheme(value)
    if scheme and scheme not in ("http", "https"):
        return None
    absolute = urljoin(base_url, value)
    parts = urlsplit(absolute)
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if "@" in parts.netloc:  # dane logowania w odnośniku – nie trafiają do kolejki ani historii
        return None
    return normalize_url(absolute)


def _clean_query(query: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for name, value in parse_qsl(query, keep_blank_values=True):
        lowered = name.lower()
        if lowered in _TRACKING_NAMES or lowered.startswith(_TRACKING_PREFIXES):
            continue
        if (name, value) not in pairs:
            pairs.append((name, value))
    return pairs


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".").lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    # Bez danych logowania (wersja 2.8.0) – adres jest kluczem historii i trafia do raportów.
    netloc = host if port in (None, DEFAULT_PORTS.get(scheme)) else f"{host}:{port}"
    path = urlsplit(urljoin(f"{scheme}://{netloc}", parts.path or "/")).path or "/"
    query = urlencode(_clean_query(parts.query), doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def has_query(url: str) -> bool:
    return bool(urlsplit(url).query)


def url_key(url: str) -> str:
    parts = urlsplit(normalize_url(url))
    host = (parts.hostname or "").removeprefix("www.")
    port = f":{parts.port}" if parts.port else ""
    path = parts.path.rstrip("/") or "/"
    query = "&".join(sorted(parts.query.split("&"))) if parts.query else ""
    return f"{host}{port}{path}" + (f"?{query}" if query else "")


def is_static_resource(url: str) -> bool:
    last = urlsplit(url).path.rsplit("/", 1)[-1]
    if "." not in last:
        return False
    return last.rsplit(".", 1)[-1].lower() in SKIPPED_EXTENSIONS


def origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"
