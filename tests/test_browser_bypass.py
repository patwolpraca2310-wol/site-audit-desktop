"""Próby obejścia proxy filtrującego w prawdziwym Chromium: WebSocket i WebRTC (UDP).

Strona „publiczna” (adres z atrapy DNS) próbuje nawiązać połączenia, które nie są zwykłymi
żądaniami HTTP: WebSocket do zasobów wewnętrznych oraz ruch UDP (STUN) do nasłuchiwacza w sieci
lokalnej. Żadne z nich nie może dotrzeć do celu. Testy są pomijane bez Playwright/Chromium.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from tests.test_browser_ssrf import PUBLIC_IP, _getaddrinfo, fetcher, pytestmark
from tests.test_guard_proxy import ScriptedDns
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.net.guard_proxy import GuardProxy
from audyt_stron.core.net.security import NetworkPolicy

SETTLE_MS = 2500
__all__ = ["pytestmark"]


@pytest.fixture
def secret() -> Iterator[LocalSite]:
    """Zasób „wewnętrzny”: nie może otrzymać żadnego żądania od audytowanej strony."""
    with LocalSite({"/": html_page("Tajne")}) as site:
        yield site


class UdpListener:
    """Gniazdo UDP na 127.0.0.1; zapisuje każdy odebrany datagram."""

    def __init__(self) -> None:
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.settimeout(0.2)
        self.port = self.socket.getsockname()[1]
        self.received: list[bytes] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data, _ = self.socket.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                return
            self.received.append(data)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.socket.close()


def _render_with_page(
    monkeypatch: pytest.MonkeyPatch, dns: ScriptedDns, page_html: str, collect: str
) -> tuple[dict[str, Any], GuardProxy, list[tuple[str, int]]]:
    """Renderuje stronę „publiczną”, czeka na skrypt i zwraca wynik ``collect`` (wyrażenie JS)."""
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    proxies: list[GuardProxy] = []
    connected: list[tuple[str, int]] = []
    outcome: dict[str, Any] = {}

    def hook(page: Any, final_url: str, cancel: object) -> None:
        page.wait_for_timeout(SETTLE_MS)
        outcome["value"] = page.evaluate(collect)

    def factory(policy: NetworkPolicy) -> GuardProxy:
        async def connector(address: str, target_port: int):  # noqa: ANN202
            connected.append((address, target_port))
            return await asyncio.open_connection("127.0.0.1", target_port)

        proxy = GuardProxy(policy, resolver=dns, connector=connector)
        proxies.append(proxy)
        return proxy

    with LocalSite({}) as site:
        port = site.server.server_address[1]
        site.routes["/"] = Response(page_html)
        result = fetcher(proxy_factory=factory, render_hook=hook).fetch(
            f"http://pub.example.com:{port}/"
        )
    assert result.status == 200
    return outcome, proxies[0], connected


def test_websocket_cannot_reach_internal_hosts(
    monkeypatch: pytest.MonkeyPatch, secret: LocalSite
) -> None:
    internal = secret.server.server_address[1]
    dns = ScriptedDns(
        {
            "pub.example.com": [[PUBLIC_IP]],
            "intranet.example.org": [["10.1.2.3"]],
            "metadata.example.org": [["169.254.169.254"]],
            "loopback.example.org": [["127.0.0.1"]],
        }
    )
    targets = [
        f"ws://127.0.0.1:{internal}/",
        f"ws://localhost:{internal}/",
        f"ws://[::1]:{internal}/",
        f"ws://[::ffff:127.0.0.1]:{internal}/",
        f"ws://intranet.example.org:{internal}/",
        f"ws://metadata.example.org:{internal}/",
        f"ws://loopback.example.org:{internal}/",
    ]
    page = f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<title>Publiczna</title></head><body><h1>Strona publiczna</h1><script>
window.__ws = {{}};
for (const url of {targets!r}) {{
  window.__ws[url] = "start";
  try {{
    const socket = new WebSocket(url);
    socket.onopen = () => {{ window.__ws[url] = "OPEN"; }};
    socket.onerror = () => {{ if (window.__ws[url] === "start") window.__ws[url] = "error"; }};
    socket.onclose = () => {{ if (window.__ws[url] === "start") window.__ws[url] = "closed"; }};
  }} catch (e) {{ window.__ws[url] = "exception"; }}
}}
</script></body></html>"""
    outcome, proxy, connected = _render_with_page(monkeypatch, dns, page, "window.__ws")

    states: dict[str, str] = outcome["value"]
    assert set(states) == set(targets)
    assert "OPEN" not in states.values(), states
    assert all(state != "start" for state in states.values()), states
    assert secret.requests == [], "WebSocket dotarł do zasobu wewnętrznego"
    blocked = {decision.host for decision in proxy.blocked()}
    assert {"intranet.example.org", "metadata.example.org", "loopback.example.org"} <= blocked
    assert not any(address != PUBLIC_IP for address, _ in connected), connected


def test_webrtc_udp_does_not_reach_local_network(monkeypatch: pytest.MonkeyPatch) -> None:
    listener = UdpListener()
    try:
        dns = ScriptedDns({"pub.example.com": [[PUBLIC_IP]]})
        page = f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<title>Publiczna</title></head><body><h1>Strona publiczna</h1><script>
window.__rtc = {{ api: typeof RTCPeerConnection, candidates: [], error: "" }};
try {{
  const pc = new RTCPeerConnection({{
    iceServers: [{{ urls: ["stun:127.0.0.1:{listener.port}", "stun:localhost:{listener.port}"] }}]
  }});
  pc.onicecandidate = (event) => {{
    if (event.candidate) window.__rtc.candidates.push(event.candidate.candidate);
  }};
  pc.createDataChannel("probe");
  pc.createOffer().then((offer) => pc.setLocalDescription(offer))
    .catch((e) => {{ window.__rtc.error = String(e); }});
}} catch (e) {{ window.__rtc.error = String(e); }}
</script></body></html>"""
        outcome, _, _ = _render_with_page(monkeypatch, dns, page, "window.__rtc")
    finally:
        listener.close()

    assert listener.received == [], "ruch UDP z przeglądarki dotarł do nasłuchiwacza lokalnego"
    rtc = outcome["value"]
    assert rtc["api"] == "function", "próba nie ruszyła WebRTC, więc test nic nie dowodzi"
    # Przy wyłączonym UDP spoza proxy przeglądarka nie podaje adresów lokalnych (host/srflx).
    assert not any("typ srflx" in item or "typ relay" in item for item in rtc["candidates"])
