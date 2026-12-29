"""Regresja niestabilności testów PageSpeed: duże odpowiedzi lokalnego serwera testowego.

Na tym komputerze (Windows, filtr ruchu loopback antywirusa) odpowiedź większa niż ok. 64 KB,
wysłana jednym strumieniem i od razu zamknięta, traciła ostatnie ok. 4 KB, a klient po ok. 19 s
dostawał reset połączenia. Serwer testowy wysyła duże odpowiedzi porcjami (``tests/web.py``).
Test pobiera ją wielokrotnie i wymaga pełnej treści bez zawieszeń.
"""

from __future__ import annotations

import time
import urllib.request

from tests.web import LocalSite, Response

SIZE = 200_000
ATTEMPTS = 40


def test_large_local_responses_arrive_complete_and_without_stalls() -> None:
    body = b"x" * SIZE
    with LocalSite(
        {"/big": Response(body, 200, {"Content-Type": "application/octet-stream"})}
    ) as site:
        for _ in range(ATTEMPTS):
            started = time.monotonic()
            with urllib.request.urlopen(site.url("/big"), timeout=30) as response:
                data = response.read()
            assert len(data) == SIZE
            assert time.monotonic() - started < 5
