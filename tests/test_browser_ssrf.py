"""SSRF i DNS rebinding w prawdziwym Chromium oraz uruchamianie przeglądarki bez ``--no-sandbox``.

Nazwy domen są symulowane lokalnie (``socket.getaddrinfo`` podmienione na skryptowaną atrapę
DNS), a „publiczny” adres 8.8.8.8 jest przekierowywany przez atrapę konektora proxy do lokalnego
serwera testowego. Serwer „tajny” oznacza zasób wewnętrzny: jakiekolwiek żądanie do niego
oznacza przełamanie zabezpieczeń. Testy są pomijane bez Playwright/Chromium.
"""

from __future__ import annotations

import asyncio
import importlib.util
import socket
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from tests.test_guard_proxy import ScriptedDns
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.net.browser_fetcher import (
    UNSAFE_NO_SANDBOX_ENV,
    BrowserFetcher,
    BrowserSession,
)
from audyt_stron.core.net.guard_proxy import GuardProxy
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchOptions
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf.tools import find_chromium

pytestmark = [
    pytest.mark.skipif(
        importlib.util.find_spec("playwright") is None or find_chromium() is None,
        reason="Playwright/Chromium nie jest zainstalowany",
    ),
    pytest.mark.skipif(sys.platform != "win32", reason="aplikacja działa w Windows"),
]
PUBLIC_IP = "8.8.8.8"


@pytest.fixture
def secret() -> Iterator[LocalSite]:
    """Zasób „wewnętrzny”: nie może otrzymać żadnego żądania od audytowanej strony."""
    with LocalSite({"/": html_page("Tajne"), "/img.png": html_page("Tajne")}) as site:
        yield site


def fetcher(**kwargs: object) -> BrowserFetcher:
    return BrowserFetcher(FetchOptions(timeout_s=25, policy=NetworkPolicy()), **kwargs)  # type: ignore[arg-type]


def test_navigation_with_dns_rebinding_never_reaches_local_server(
    monkeypatch: pytest.MonkeyPatch, secret: LocalSite
) -> None:
    """Klasyczny rebinding: pierwsze zapytanie DNS (kontrola przed nawigacją) zwraca adres
    publiczny, kolejne (połączenie przeglądarki) adres 127.0.0.1."""
    dns = ScriptedDns({"rebind.example.com": [[PUBLIC_IP], ["127.0.0.1"]]})
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    port = secret.server.server_address[1]
    with pytest.raises(FetchError) as caught:
        fetcher().fetch(f"http://rebind.example.com:{port}/")
    assert caught.value.kind is FetchErrorKind.BLOCKED
    assert secret.requests == []
    assert dns.calls["rebind.example.com"] >= 2


def test_https_navigation_with_dns_rebinding_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dns = ScriptedDns({"rebind.example.com": [[PUBLIC_IP], ["10.0.0.7"]]})
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    with pytest.raises(FetchError) as caught:
        fetcher().fetch("https://rebind.example.com/")
    assert caught.value.kind is FetchErrorKind.BLOCKED


@pytest.mark.parametrize(
    "target", ["http://127.0.0.1:{port}/", "http://127.1:{port}/", "http://2130706433:{port}/"]
)
def test_navigation_to_local_address_forms_is_blocked(secret: LocalSite, target: str) -> None:
    port = secret.server.server_address[1]
    with pytest.raises(FetchError) as caught:
        fetcher().fetch(target.format(port=port))
    # Skrócone i dziesiętne zapisy 127.0.0.1 są odrzucane (zablokowane albo nierozwiązywalne).
    assert caught.value.kind in (FetchErrorKind.BLOCKED, FetchErrorKind.DNS)
    assert secret.requests == []


def test_page_cannot_reach_internal_resources_or_rebind_subresources(
    monkeypatch: pytest.MonkeyPatch, secret: LocalSite
) -> None:
    """Strona „publiczna” próbuje pobrać zasoby lokalne: literałem IP, ``localhost``, IPv6,
    nazwą wskazującą na sieć prywatną, nazwą z rebindingiem oraz przez ``fetch()``."""
    dns = ScriptedDns(
        {
            "pub.example.com": [[PUBLIC_IP]],
            "evil.example.net": [[PUBLIC_IP], ["127.0.0.1"]],
            "intranet.example.org": [["10.1.2.3"]],
            "metadata.example.org": [["169.254.169.254"]],
        }
    )
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo(dns))
    internal_port = secret.server.server_address[1]
    proxies: list[GuardProxy] = []
    connected: list[tuple[str, int]] = []

    with LocalSite({}) as site:
        port = site.server.server_address[1]
        page = f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<title>Publiczna</title></head>
<body><h1>Strona publiczna</h1>
<img src="http://127.0.0.1:{internal_port}/img.png">
<img src="http://localhost:{internal_port}/img.png">
<img src="http://[::1]:{internal_port}/img.png">
<img src="http://intranet.example.org:{internal_port}/img.png">
<img src="http://metadata.example.org/latest/meta-data/">
<script>
const a = new Image();
a.onload = a.onerror = () => {{
  new Image().src = "http://evil.example.net:{internal_port}/img.png";
}};
a.src = "http://evil.example.net:{port}/a.png";
fetch("http://127.0.0.1:{internal_port}/").catch(() => {{}});
</script></body></html>"""
        site.routes.update({"/": Response(page), "/a.png": html_page("a")})

        def factory(policy: NetworkPolicy) -> GuardProxy:
            async def connector(address: str, target_port: int):  # noqa: ANN202
                connected.append((address, target_port))
                return await asyncio.open_connection("127.0.0.1", target_port)

            proxy = GuardProxy(policy, resolver=dns, connector=connector)
            proxies.append(proxy)
            return proxy

        result = fetcher(proxy_factory=factory).fetch(f"http://pub.example.com:{port}/")

    assert result.status == 200 and "Strona publiczna" in result.body.decode("utf-8")
    assert secret.requests == [], "żądanie dotarło do zasobu wewnętrznego"
    proxy = proxies[0]
    # Nazwy domen wskazujące na adresy wewnętrzne (w tym rebinding) odrzuca proxy; literalne adresy
    # lokalne odrzuca wcześniej sama przeglądarka (Playwright route), więc nie docierają do proxy.
    blocked_hosts = {decision.host for decision in proxy.blocked()}
    assert {"intranet.example.org", "metadata.example.org", "evil.example.net"} <= blocked_hosts
    failed = {item.url for item in result.subresources if item.failure}
    assert any("127.0.0.1" in url for url in failed) and any("localhost" in url for url in failed)
    # Jedyne połączenia nawiązane z siecią to adres publiczny z odpowiedzi DNS.
    assert {address for address, _ in connected} == {PUBLIC_IP}


def _chromium_command_lines() -> list[str]:
    command = (
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*ms-playwright*'"
        " } | ForEach-Object { $_.CommandLine }"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def _launch_and_inspect(site: LocalSite) -> tuple[list[str], int]:
    seen: list[list[str]] = []
    ports: list[int] = []

    def hook(page: object, final_url: str, cancel: object) -> None:
        seen.append(_chromium_command_lines())

    class Spy(GuardProxy):
        def start(self) -> GuardProxy:
            super().start()
            ports.append(self.port)
            return self

    policy = NetworkPolicy(allow_private_networks=True)
    BrowserFetcher(
        FetchOptions(timeout_s=25, policy=policy), render_hook=hook, proxy_factory=Spy
    ).fetch(site.url("/"))
    return seen[0], ports[0]


def test_chromium_runs_with_sandbox_and_through_the_filtering_proxy() -> None:
    with LocalSite({"/": html_page("Piaskownica")}) as site:
        lines, port = _launch_and_inspect(site)
    assert lines, "nie znaleziono procesów Chromium z Playwright"
    joined = "\n".join(lines)
    assert "--no-sandbox" not in joined
    assert f"--proxy-server=socks5://127.0.0.1:{port}" in joined
    assert "--proxy-bypass-list=<-loopback>" in joined
    assert "--host-resolver-rules=" in joined


def test_sandbox_can_only_be_disabled_with_explicit_unsafe_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(UNSAFE_NO_SANDBOX_ENV, "1")
    with LocalSite({"/": html_page("Bez piaskownicy")}) as site:
        lines, _ = _launch_and_inspect(site)
    assert "--no-sandbox" in "\n".join(lines)


def test_session_reuses_one_proxy_and_stops_it_afterwards() -> None:
    policy = NetworkPolicy(allow_private_networks=True)
    with LocalSite({"/": html_page("Sesja")}) as site:
        browser = BrowserFetcher(FetchOptions(timeout_s=25, policy=policy))
        with browser.session() as session:
            assert isinstance(session, BrowserSession)
            proxy = session._proxy
            assert proxy is not None and proxy.port
            session.render(site.url("/"))
            session.render(site.url("/"))
            port = proxy.port
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass


def _getaddrinfo(dns: ScriptedDns):  # noqa: ANN202
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any):  # noqa: ANN202
        if isinstance(host, str) and host in dns.answers:
            return [
                (
                    socket.AF_INET6 if ":" in address else socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    (address, port or 0),
                )
                for address in dns(host, int(port or 0))
            ]
        return real(host, port, *args, **kwargs)

    return getaddrinfo
