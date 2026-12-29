"""Walidacja danych wejściowych audytu."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

from audyt_stron.core.net.security import CREDENTIALS_MESSAGE

_HOST_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
INVALID_URL_MESSAGE = "To nie wygląda na poprawny adres strony – przykład: https://www.example.com"


def _split(text: str) -> tuple[str, str] | None:
    """(kandydat z dopisanym ``https://``, część serwera) albo ``None`` dla pustego tekstu."""
    candidate = text.strip()
    if not candidate or any(char.isspace() for char in candidate):
        return None
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    try:
        return candidate, urlsplit(candidate).netloc
    except ValueError:
        return None


def has_credentials(text: str) -> bool:
    """Czy wpisany adres zawiera dane logowania (``użytkownik:hasło@host``)."""
    split = _split(text)
    return split is not None and "@" in split[1]


def url_problem(text: str) -> str | None:
    """Komunikat o niepoprawnym adresie (``None`` – adres jest poprawny)."""
    if normalize_url(text) is not None:
        return None
    return CREDENTIALS_MESSAGE if has_credentials(text) else INVALID_URL_MESSAGE


def normalize_url(text: str) -> str | None:
    """Zwraca poprawny adres http(s) albo ``None``.

    Adres bez schematu otrzymuje ``https://``, schemat i nazwa hosta są zamieniane na małe
    litery, a fragment (``#...``) jest pomijany, bo nie ma znaczenia dla audytu. Adres z danymi
    logowania (``użytkownik:hasło@host``) jest odrzucany – nie może trafić do historii, dziennika
    ani raportów (wersja 2.8.0).
    """
    split = _split(text)
    if split is None:
        return None
    candidate, netloc = split
    if "@" in netloc:
        return None
    try:
        parts = urlsplit(candidate)
        _ = parts.port  # zgłasza ValueError przy niepoprawnym numerze portu
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    if not _is_valid_host(parts.hostname):
        return None
    return urlunsplit((parts.scheme.lower(), netloc.lower(), parts.path, parts.query, ""))


def _is_valid_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    labels = ascii_host.split(".")
    return (
        len(labels) >= 2
        and not labels[-1].isdigit()
        and all(_HOST_LABEL.match(label) for label in labels)
    )
