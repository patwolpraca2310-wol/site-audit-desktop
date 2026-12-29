"""Ochrona przed SSRF: aplikacja domyślnie nie pobiera adresów lokalnych ani prywatnych.

Blokowane są schematy inne niż http/https, adresy z danymi logowania (``user:hasło@``), nazwy
lokalne (localhost, *.local…) oraz adresy IP loopback, prywatne, link-local, zarezerwowane i
wewnętrzne IPv6 – także wtedy, gdy wskazuje na nie publiczna nazwa domeny. Świadome wyłączenie
blokady (np. do testów lokalnej strony): zmienna środowiskowa
``AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK=1`` albo ``NetworkPolicy(True)``.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

ALLOWED_SCHEMES = ("http", "https")
PRIVATE_NETWORK_ENV = "AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK"
#: Wersja 2.8.0: adresy z danymi logowania (``https://użytkownik:hasło@host/``) są odrzucane –
#: login i hasło trafiłyby do historii, dziennika, raportów i porównań.
CREDENTIALS_MESSAGE = "Adres zawiera dane logowania — usuń je z adresu."
_BLOCKED_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet")


class BlockedUrlError(Exception):
    """Adres niedozwolony przez politykę sieciową (komunikat dla użytkownika)."""


@dataclass(frozen=True)
class NetworkPolicy:
    allow_private_networks: bool = False

    @classmethod
    def from_environment(cls) -> NetworkPolicy:
        value = os.environ.get(PRIVATE_NETWORK_ENV, "").strip().lower()
        return cls(allow_private_networks=value in ("1", "true", "tak", "yes"))


#: Zakresy IPv6 z osadzonym adresem IPv4 (tłumaczenie NAT64 i 6to4). Zależnie od wersji Pythona
#: bywają „globalne”, a prowadzą do adresów lokalnych i prywatnych.
_NAT64_NETWORKS = (ipaddress.IPv6Network("64:ff9b::/96"), ipaddress.IPv6Network("64:ff9b:1::/48"))
_SIXTOFOUR_NETWORK = ipaddress.IPv6Network("2002::/16")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if any(ip in network for network in _NAT64_NETWORKS):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _SIXTOFOUR_NETWORK:
        return ip.sixtofour
    return None


def is_forbidden_ip(address: str) -> bool:
    """Czy adres jest lokalny, prywatny, zarezerwowany, multicast albo nie jest globalny.

    IPv6 z osadzonym IPv4 (mapowany, NAT64, 6to4) jest oceniany po adresie wewnętrznym, więc
    ``64:ff9b::7f00:1`` i ``2002:7f00:1::`` nie omijają blokady 127.0.0.1 niezależnie od wersji
    Pythona. Zakresy NAT64 i 6to4 są traktowane ostrożnie: adresy zewnętrzne tłumaczone przez
    NAT64 są również odrzucane (zob. docs/security.md).
    """
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            if ip.ipv4_mapped is not None:
                return is_forbidden_ip(str(embedded))
            return True  # NAT64 i 6to4: nie ufamy tłumaczeniu na adresy wewnętrzne
    return not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved


def has_credentials(parts: SplitResult) -> bool:
    """Czy adres zawiera dane logowania (``użytkownik[:hasło]@``) w części serwera."""
    return "@" in parts.netloc


_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^\s/?#@\"'<>]+@")


def redact_credentials(text: str) -> str:
    """Usuwa dane logowania z adresów w tekście (``https://jan:hasło@host`` → ``https://host``);
    adresy e-mail bez schematu zostają bez zmian. Dziennik aplikacji i raporty (także ze starszych
    zapisów historii) nie pokazują loginów ani haseł."""
    return _URL_USERINFO.sub(lambda match: match.group(1), text) if "@" in text else text


def check_url_allowed(url: str, policy: NetworkPolicy) -> SplitResult:
    """Sprawdza schemat i nazwę hosta (bez zapytań DNS)."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        shown = scheme or "brak"
        raise BlockedUrlError(
            f"Nieobsługiwany schemat adresu ({shown}). Dozwolone są tylko http:// i https://."
        )
    if has_credentials(parts):
        raise BlockedUrlError(CREDENTIALS_MESSAGE)
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedUrlError("Adres nie zawiera nazwy serwera.")
    if policy.allow_private_networks:
        return parts
    if host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise BlockedUrlError(_blocked_message(host))
    try:
        if is_forbidden_ip(host):
            raise BlockedUrlError(_blocked_message(host))
    except ValueError:
        pass  # to nazwa domeny, nie adres IP
    return parts


def resolve_allowed(host: str, port: int, policy: NetworkPolicy) -> list[str]:
    """Rozwiązuje nazwę hosta i odrzuca adresy wewnętrzne (także dla ataków DNS rebinding,
    bo połączenie jest następnie nawiązywane dokładnie z tym sprawdzonym adresem)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not policy.allow_private_networks:
        forbidden = [address for address in addresses if is_forbidden_ip(address)]
        if forbidden:
            raise BlockedUrlError(_blocked_message(host, forbidden[0]))
    return addresses


def _blocked_message(host: str, address: str | None = None) -> str:
    target = f"{host} ({address})" if address and address != host else host
    return (
        f"Adres {target} wskazuje na komputer lokalny lub sieć prywatną. Ze względów "
        "bezpieczeństwa takie adresy nie są pobierane automatycznie."
    )
