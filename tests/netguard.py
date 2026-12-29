"""Blokada rzeczywistej sieci w testach: żaden test nie może przypadkiem odpytać prawdziwej strony.

Dozwolone są wyłącznie lokalne adresy (loopback, ``localhost``) i rozwiązywanie literałów IP
(bez połączenia). Próba połączenia z innym adresem albo rozwiązania zwykłej nazwy domeny kończy
się błędem w miejscu wywołania, a test dodatkowo zawodzi w fikstury (``tests/conftest.py``),
nawet gdyby testowany kod połknął wyjątek. Chromium działa w osobnym procesie, ale jego ruch
przechodzi przez proxy filtrujące aplikacji (też w procesie testu), więc jest objęty tą samą
blokadą. Świadome użycie sieci: ``AUDYT_STRON_PUBLIC_TEST_ALLOW_NETWORK=1`` (ręczne kontrole).
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from collections.abc import Callable
from typing import Any

ALLOW_NETWORK_ENV = "AUDYT_STRON_PUBLIC_TEST_ALLOW_NETWORK"
_LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain"})
#: Domeny zarezerwowane (RFC 2606/6761) nie mają prawdziwych wpisów: symulujemy NXDOMAIN lokalnie,
#: bez zapytania do sieci, więc testy błędów DNS nie liczą się jako użycie sieci.
_NXDOMAIN_SUFFIXES = (".invalid", ".test", ".example")
#: Własny ruch pełnego Chrome w tle (aktualizacje komponentów, logowanie, wykrywanie portalu
#: przechwytującego, GCM) przechodzi przez proxy aplikacji i bez tej listy zawodziłby testy
#: Lighthouse. Nie są to żądania audytowanej strony ani kodu aplikacji; odpowiadamy lokalnie
#: „nie znaleziono”, bez użycia sieci. Hosty usług, z których korzysta aplikacja
#: (np. ``generativelanguage.googleapis.com``, ``pagespeedonline.googleapis.com``), celowo nie
#: są na liście – próba połączenia z nimi nadal zawodzi test.
_CHROME_BACKGROUND_HOSTS = frozenset(
    {
        "update.googleapis.com",
        "accounts.google.com",
        "www.google.com",
        "android.clients.google.com",
        "clients1.google.com",
        "clients2.google.com",
        "optimizationguide-pa.googleapis.com",
        "safebrowsing.googleapis.com",
        "content-autofill.googleapis.com",
    }
)
#: Domeny przykładowe (RFC 2606) dostają lokalnie stałą odpowiedź „publiczną”: kod, który sprawdza
#: adres (np. polityka SSRF), widzi adres globalny, ale połączenie z nim jest blokowane.
_SYNTHETIC_PUBLIC_SUFFIXES = ("example.com", "example.net", "example.org")
SYNTHETIC_PUBLIC_IP = "93.184.216.34"


class NetworkAccessBlocked(OSError):
    """Test próbował użyć rzeczywistej sieci."""


def _literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Literał IP, także skrócone i dziesiętne formy IPv4 (``127.1``, ``2130706433``)."""
    text = host.strip("[]").split("%", 1)[0]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(text))
    except OSError:
        return None


def is_local_host(host: Any) -> bool:
    if host is None or host == "":
        return True
    text = host.decode("ascii", "ignore") if isinstance(host, bytes) else str(host)
    address = _literal(text)
    if address is not None:
        mapped = getattr(address, "ipv4_mapped", None)
        return (mapped or address).is_loopback or address.is_unspecified
    return text.lower().rstrip(".") in _LOCAL_NAMES


class NetworkGuard:
    def __init__(self) -> None:
        self.attempts: list[str] = []
        self._patches: list[tuple[object, str, object]] = []

    def _patch(self, owner: object, name: str, value: object) -> None:
        self._patches.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)

    def _deny(self, what: str, host: Any) -> NetworkAccessBlocked:
        text = f"{what}: {host}"
        self.attempts.append(text)
        return NetworkAccessBlocked(f"Test próbował użyć rzeczywistej sieci ({text})")

    def install(self) -> NetworkGuard:
        guard = self
        real_getaddrinfo: Callable[..., Any] = socket.getaddrinfo

        def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
            if is_local_host(host) or _literal(str(host)) is not None:
                return real_getaddrinfo(host, *args, **kwargs)
            name = str(host).lower().rstrip(".")
            if name.endswith(_NXDOMAIN_SUFFIXES) or name in _CHROME_BACKGROUND_HOSTS:
                raise socket.gaierror(
                    socket.EAI_NONAME, "nazwa zarezerwowana (symulowany NXDOMAIN)"
                )
            if any(
                name == domain or name.endswith("." + domain)
                for domain in _SYNTHETIC_PUBLIC_SUFFIXES
            ):
                return [
                    (
                        socket.AF_INET,
                        socket.SOCK_STREAM,
                        6,
                        "",
                        (SYNTHETIC_PUBLIC_IP, int(args[0]) if args and args[0] else 0),
                    )
                ]
            raise guard._deny("DNS", host)

        real_connect = socket.socket.connect
        real_connect_ex = socket.socket.connect_ex

        def connect(sock: socket.socket, address: Any) -> Any:
            if isinstance(address, tuple) and not is_local_host(address[0]):
                raise guard._deny("połączenie", address[0])
            return real_connect(sock, address)

        def connect_ex(sock: socket.socket, address: Any) -> Any:
            if isinstance(address, tuple) and not is_local_host(address[0]):
                raise guard._deny("połączenie", address[0])
            return real_connect_ex(sock, address)

        loop_class = asyncio.base_events.BaseEventLoop
        real_create_connection = loop_class.create_connection

        async def create_connection(loop: Any, factory: Any, host: Any = None, *a: Any, **k: Any):
            if host is not None and not is_local_host(host):
                raise guard._deny("połączenie asyncio", host)
            return await real_create_connection(loop, factory, host, *a, **k)

        self._patch(socket, "getaddrinfo", getaddrinfo)
        self._patch(socket.socket, "connect", connect)
        self._patch(socket.socket, "connect_ex", connect_ex)
        self._patch(loop_class, "create_connection", create_connection)
        return self

    def uninstall(self) -> None:
        for owner, name, value in reversed(self._patches):
            setattr(owner, name, value)
        self._patches.clear()


def network_allowed() -> bool:
    return os.environ.get(ALLOW_NETWORK_ENV, "").strip().lower() in ("1", "true", "tak")
