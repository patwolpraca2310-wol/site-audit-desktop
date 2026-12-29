"""Dekodowanie treści HTML: BOM, nagłówek HTTP, deklaracja w dokumencie, zapasowe UTF-8."""

from __future__ import annotations

import codecs
import re

_META_CHARSET = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.IGNORECASE
)
_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def decode_html(body: bytes, header_charset: str | None = None) -> tuple[str, str]:
    """Zwraca (tekst, użyte kodowanie). Nie zgłasza wyjątków – w ostateczności zamienia
    niepoprawne bajty na znak zastępczy."""
    for bom, encoding in _BOMS:
        if body.startswith(bom):
            return body.decode(encoding, errors="replace"), encoding
    candidates: list[str] = []
    if header_charset:
        candidates.append(header_charset)
    match = _META_CHARSET.search(body[:4096])
    if match:
        candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates.append("utf-8")
    for candidate in candidates:
        try:
            codec = codecs.lookup(candidate).name
        except LookupError:
            continue
        if codec == "latin-1":  # przeglądarki traktują ISO-8859-1 jak windows-1252
            codec = "cp1252"
        try:
            return body.decode(codec), codec
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace"), "utf-8 (z zamianą błędnych bajtów)"
