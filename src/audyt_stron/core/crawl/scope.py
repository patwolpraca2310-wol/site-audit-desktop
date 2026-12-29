"""Zakres crawlera: które adresy należą do audytowanej witryny.

* ``SAME_SITE`` (domyślnie) – ten sam host; ``www.example.com`` i ``example.com`` to jedna witryna,
* ``EXACT_HOST`` – wyłącznie dokładnie ten sam host,
* ``SUBDOMAINS`` – cała domena rejestrowalna, np. ``blog.example.com`` dla ``example.com``.

Domena rejestrowalna jest wyznaczana uproszczoną listą przyrostków wielopoziomowych (np.
``com.pl``, ``co.uk``) – bez pełnej Public Suffix List, co przy rzadkich domenach może dać
szerszy lub węższy zakres niż w rzeczywistości.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

from audyt_stron.core.models import ScopeMode

MULTI_LEVEL_SUFFIXES = frozenset(
    [
        "com.pl",
        "net.pl",
        "org.pl",
        "edu.pl",
        "gov.pl",
        "info.pl",
        "biz.pl",
        "waw.pl",
        "krakow.pl",
        "wroc.pl",
        "poznan.pl",
        "gda.pl",
        "lodz.pl",
        "szczecin.pl",
        "katowice.pl",
        "lublin.pl",
        "co.uk",
        "org.uk",
        "ac.uk",
        "gov.uk",
        "com.au",
        "net.au",
        "org.au",
        "co.nz",
        "co.jp",
        "com.br",
        "com.mx",
        "co.za",
        "com.tr",
        "com.cn",
        "com.hk",
        "co.in",
        "co.kr",
    ]
)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def registrable_domain(host: str) -> str:
    labels = host.lower().rstrip(".").split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in MULTI_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


@dataclass(frozen=True)
class ScopePolicy:
    mode: ScopeMode
    host: str

    @classmethod
    def from_url(cls, url: str, mode: ScopeMode = ScopeMode.SAME_SITE) -> ScopePolicy:
        return cls(mode, (urlsplit(url).hostname or "").lower())

    @property
    def description(self) -> str:
        if self.mode is ScopeMode.SUBDOMAINS:
            return f"{registrable_domain(self.host)} i subdomeny"
        if self.mode is ScopeMode.EXACT_HOST or _is_ip(self.host):
            return self.host
        return f"{self.host.removeprefix('www.')} (z www i bez)"

    def contains(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https"):
            return False
        host = (parts.hostname or "").lower()
        if not host:
            return False
        if self.mode is ScopeMode.EXACT_HOST:
            return host == self.host
        if self.mode is ScopeMode.SUBDOMAINS:
            return registrable_domain(host) == registrable_domain(self.host)
        return host.removeprefix("www.") == self.host.removeprefix("www.")
