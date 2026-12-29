"""Parser i dopasowanie reguł robots.txt zgodne z RFC 9309 i praktyką wyszukiwarek (Google).

Zasady:

- grupa reguł jest wybierana po tokenie produktu robota (np. ``Googlebot`` z pełnego
  User-Agenta), bez rozróżniania wielkości liter; kilka grup dla tego samego robota jest
  łączonych, a gdy żadna nie pasuje – używana jest grupa ``*``; brak obu = brak ograniczeń,
- ``*`` pasuje do dowolnego ciągu znaków, ``$`` na końcu wzorca oznacza koniec adresu,
- ścieżka do porównania to ścieżka adresu razem z parametrami (``/lista?sort=asc``),
- wygrywa najbardziej szczegółowa (najdłuższa) pasująca reguła, a przy remisie Allow
  (reguła najmniej restrykcyjna),
- puste ``Disallow:`` i puste ``Allow:`` niczego nie blokują ani nie odblokowują,
- przed porównaniem wzorce i adresy są sprowadzane do jednej postaci kodowania: znaki spoza
  ASCII są kodowane w UTF-8 (``%C5%9B``), zakodowane znaki niezastrzeżone są dekodowane
  (``%7E`` = ``~``), a pozostałe kody szesnastkowe zapisywane wielkimi literami,
- ``/robots.txt`` jest zawsze dozwolony.
"""

from __future__ import annotations

import re
import string
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

#: Google przetwarza najwyżej 500 KiB pliku robots.txt – dalsza część jest ignorowana.
PARSE_LIMIT_BYTES = 500 * 1024
MAX_REPORTED_INVALID = 20

_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
_HEX = frozenset(string.hexdigits)
_PRODUCT_TOKEN = re.compile(r"[A-Za-z_-]+")
#: Klucze, także z typowymi literówkami tolerowanymi przez Google.
_USER_AGENT_KEYS = frozenset({"user-agent", "useragent", "user agent", "user_agent"})
_ALLOW_KEYS = frozenset({"allow"})
_DISALLOW_KEYS = frozenset(
    {"disallow", "dissallow", "dissalow", "disalow", "diasllow", "disallaw", "disalllow"}
)
_SITEMAP_KEYS = frozenset({"sitemap", "site-map"})
_CRAWL_DELAY_KEYS = frozenset({"crawl-delay", "crawldelay"})
#: Znane klucze spoza RFC 9309 – ignorowane, ale nie oznaczane jako błędne.
_KNOWN_OTHER_KEYS = frozenset({"host", "clean-param", "request-rate", "visit-time", "noindex"})


def normalize_path(text: str) -> str:
    """Jedna postać kodowania ścieżki lub wzorca (RFC 9309, p. 2.2.2)."""
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if (
            char == "%"
            and index + 2 < length
            and text[index + 1] in _HEX
            and text[index + 2] in _HEX
        ):
            code = text[index + 1 : index + 3]
            decoded = chr(int(code, 16))
            out.append(decoded if decoded in _UNRESERVED else f"%{code.upper()}")
            index += 3
            continue
        if ord(char) > 0x7E or ord(char) <= 0x20:
            out.append("".join(f"%{byte:02X}" for byte in char.encode("utf-8", "replace")))
        else:
            out.append(char)
        index += 1
    return "".join(out)


def url_path(url: str) -> str:
    """Ścieżka z parametrami do porównania z regułami (bez schematu, hosta i fragmentu)."""
    if url.startswith("/"):
        path, _, _fragment = url.partition("#")
        return normalize_path(path)
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return normalize_path(path)


def product_token(user_agent: str) -> str:
    """Token produktu robota w małych literach: ``Googlebot/2.1 (…)`` → ``googlebot``."""
    value = user_agent.strip()
    if value.startswith("*"):
        return "*"
    match = _PRODUCT_TOKEN.match(value)
    return match.group(0).lower() if match else ""


def _matches(path: str, pattern: str) -> bool:
    """Dopasowanie wzorca z ``*`` i końcowym ``$`` (algorytm pozycji jak w parserze Google –
    czas liniowy względem długości wzorca i ścieżki, bez wykładniczego nawracania)."""
    if "*" not in pattern:
        if pattern.endswith("$"):
            return path == pattern[:-1]
        return path.startswith(pattern)
    path_length = len(path)
    positions = [0]
    last = len(pattern) - 1
    for index, char in enumerate(pattern):
        if char == "$" and index == last:
            return positions[-1] == path_length
        if char == "*":
            positions = list(range(positions[0], path_length + 1))
            continue
        positions = [p + 1 for p in positions if p < path_length and path[p] == char]
        if not positions:
            return False
    return True


@dataclass(frozen=True)
class RobotsRule:
    allow: bool
    pattern: str  # znormalizowany wzorzec (z ``*`` i ewentualnym ``$``)
    line: int  # numer wiersza w pliku (od 1)

    @property
    def specificity(self) -> int:
        return len(self.pattern)

    @property
    def text(self) -> str:
        return f"{'Allow' if self.allow else 'Disallow'}: {self.pattern}"

    def matches(self, path: str) -> bool:
        return _matches(path, self.pattern)


@dataclass(frozen=True)
class RobotsGroup:
    user_agents: tuple[str, ...]  # tokeny w małych literach albo „*”
    rules: tuple[RobotsRule, ...]
    crawl_delay: float | None = None


@dataclass(frozen=True)
class RobotsDecision:
    """Wynik sprawdzenia adresu: decyzja, reguła, która ją wyznaczyła, i użyta grupa."""

    allowed: bool
    rule: RobotsRule | None = None  # None – żadna reguła nie pasuje (adres dozwolony)
    group: str = ""  # token grupy („*” albo nazwa robota); "" – brak pasującej grupy

    @property
    def explanation(self) -> str:
        if self.rule is None:
            if not self.group:
                return "brak grupy reguł dla tego robota"
            return f"żadna reguła grupy „{self.group}” nie pasuje"
        return f"reguła „{self.rule.text}” (wiersz {self.rule.line}, grupa „{self.group}”)"


@dataclass(frozen=True)
class RobotsRules:
    groups: tuple[RobotsGroup, ...] = ()
    sitemaps: tuple[str, ...] = ()  # wartości wpisów „Sitemap:” w kolejności z pliku
    invalid_lines: tuple[tuple[int, str], ...] = ()  # (wiersz, powód) – najwyżej 20
    invalid_count: int = 0
    truncated: bool = False  # plik dłuższy niż 500 KiB – dalsza część pominięta
    _cache: dict[str, tuple[str, tuple[RobotsRule, ...]]] = field(
        default_factory=dict, repr=False, compare=False
    )

    @classmethod
    def parse(cls, text: str) -> RobotsRules:
        return _Parser().parse(text)

    def rules_for(self, user_agent: str) -> tuple[str, tuple[RobotsRule, ...]]:
        """Reguły grupy dla robota (połączone, jeśli grup jest kilka) i jej token."""
        token = product_token(user_agent)
        cached = self._cache.get(token)
        if cached is not None:
            return cached
        chosen: tuple[str, tuple[RobotsRule, ...]] = ("", ())
        for candidate in (token, "*"):
            if not candidate:
                continue
            groups = [group for group in self.groups if candidate in group.user_agents]
            if groups:
                rules = tuple(rule for group in groups for rule in group.rules)
                chosen = (candidate, rules)
                break
        self._cache[token] = chosen
        return chosen

    def decide(self, url: str, user_agent: str) -> RobotsDecision:
        path = url_path(url)
        if path == "/robots.txt":
            return RobotsDecision(True)
        group, rules = self.rules_for(user_agent)
        best: RobotsRule | None = None
        for rule in rules:
            if not rule.matches(path):
                continue
            if (
                best is None
                or rule.specificity > best.specificity
                or (rule.specificity == best.specificity and rule.allow and not best.allow)
            ):
                best = rule
        if best is None:
            return RobotsDecision(True, None, group)
        return RobotsDecision(best.allow, best, group)

    def allows(self, url: str, user_agent: str) -> bool:
        return self.decide(url, user_agent).allowed

    def crawl_delay(self, user_agent: str) -> float | None:
        token = product_token(user_agent)
        for candidate in (token, "*"):
            for group in self.groups:
                if candidate in group.user_agents and group.crawl_delay is not None:
                    return group.crawl_delay
        return None


class _Parser:
    def __init__(self) -> None:
        self.groups: list[RobotsGroup] = []
        self.sitemaps: list[str] = []
        self.invalid: list[tuple[int, str]] = []
        self.invalid_count = 0
        self._agents: list[str] = []
        self._rules: list[RobotsRule] = []
        self._delay: float | None = None
        self._collecting_agents = False  # ostatni istotny wiersz był „User-agent”

    def parse(self, text: str) -> RobotsRules:
        data = text.encode("utf-8", "replace")
        truncated = len(data) > PARSE_LIMIT_BYTES
        if truncated:
            text = data[:PARSE_LIMIT_BYTES].decode("utf-8", "ignore")
        text = text.removeprefix("﻿")
        for number, raw in enumerate(_lines(text), start=1):
            self._line(number, raw)
        self._close_group()
        return RobotsRules(
            groups=tuple(self.groups),
            sitemaps=tuple(dict.fromkeys(self.sitemaps)),
            invalid_lines=tuple(self.invalid[:MAX_REPORTED_INVALID]),
            invalid_count=self.invalid_count,
            truncated=truncated,
        )

    def _mark_invalid(self, number: int, reason: str) -> None:
        self.invalid_count += 1
        if len(self.invalid) < MAX_REPORTED_INVALID:
            self.invalid.append((number, reason))

    def _line(self, number: int, raw: str) -> None:
        line = raw.split("#", 1)[0].strip()
        if not line:
            return
        key, separator, value = line.partition(":")
        if not separator:
            # Google toleruje brak dwukropka („Disallow /admin”) – separatorem jest odstęp.
            key, _, value = line.partition(" ")
            if not value.strip():
                self._mark_invalid(number, f"wiersz bez dwukropka: {line[:60]}")
                return
        key = " ".join(key.strip().lower().split())
        value = value.strip()
        if key in _USER_AGENT_KEYS:
            if not self._collecting_agents:
                self._close_group()
                self._collecting_agents = True
            token = product_token(value)
            if token:
                self._agents.append(token)
            else:
                self._mark_invalid(number, "pusta lub niepoprawna nazwa robota w User-agent")
            return
        if key in _SITEMAP_KEYS:
            if value:
                self.sitemaps.append(value)
            return  # wpis spoza grup – nie zamyka listy User-agent
        if key in _ALLOW_KEYS or key in _DISALLOW_KEYS:
            self._collecting_agents = False
            if not self._agents:
                self._mark_invalid(number, "reguła przed pierwszym wierszem User-agent")
                return
            if not value:
                return  # puste Allow/Disallow – brak ograniczenia
            if not value.startswith(("/", "*")):
                self._mark_invalid(number, f"wzorzec nie zaczyna się od „/” ani „*”: {value[:60]}")
                return
            pattern = normalize_path(re.sub(r"\*+", "*", value))
            self._rules.append(RobotsRule(key in _ALLOW_KEYS, pattern, number))
            return
        if key in _CRAWL_DELAY_KEYS:
            self._collecting_agents = False
            try:
                self._delay = max(0.0, float(value.replace(",", ".")))
            except ValueError:
                self._mark_invalid(number, f"niepoprawna wartość Crawl-delay: {value[:30]}")
            return
        if key not in _KNOWN_OTHER_KEYS:
            self._mark_invalid(number, f"nieznana dyrektywa: {key[:40]}")

    def _close_group(self) -> None:
        if self._agents:
            self.groups.append(RobotsGroup(tuple(self._agents), tuple(self._rules), self._delay))
        self._agents = []
        self._rules = []
        self._delay = None
        self._collecting_agents = False


def _lines(text: str) -> Iterable[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
