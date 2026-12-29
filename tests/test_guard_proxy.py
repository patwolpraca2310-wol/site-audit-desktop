"""Proxy filtrujące Chromium (SSRF i DNS rebinding): testy regresyjne bez przeglądarki.

Wszystko dzieje się lokalnie: „publiczne” adresy z odpowiedzi DNS są podstawiane przez atrapę
resolvera, a atrapa konektora zamiast łączyć się z internetem kieruje połączenie do lokalnego
serwera. Dzięki temu test sprawdza dokładnie ten adres IP, z którym proxy chciało się połączyć.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import threading
from collections.abc import Iterator

import pytest
from tests.web import LocalSite, html_page

from audyt_stron.core.net.guard_proxy import GuardProxy, chromium_proxy_flags
from audyt_stron.core.net.security import NetworkPolicy, is_forbidden_ip

PUBLIC_IP = "8.8.8.8"


class Upstream:
    """Prosty serwer TCP: odpowiada na GET, a po CONNECT odsyła odebrane bajty (echo)."""

    def __init__(self) -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.heads: list[bytes] = []
        self.connections = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        with client:
            client.settimeout(5)
            try:
                data = client.recv(65536)
                if data.startswith(b"GET "):
                    self.heads.append(data)
                    client.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
                    )
                    return
                while data:
                    client.sendall(data)
                    data = client.recv(65536)
            except OSError:
                return

    def close(self) -> None:
        self.server.close()


class ScriptedDns:
    """Odpowiedzi DNS zależne od numeru zapytania (symulacja DNS rebinding)."""

    def __init__(self, answers: dict[str, list[list[str]]]) -> None:
        self.answers = answers
        self.calls: dict[str, int] = {}

    def __call__(self, host: str, port: int) -> list[str]:
        sequence = self.answers.get(host)
        if sequence is None:
            raise socket.gaierror(socket.EAI_NONAME, "brak wpisu")
        index = self.calls.get(host, 0)
        self.calls[host] = index + 1
        return list(sequence[min(index, len(sequence) - 1)])


@pytest.fixture
def upstream() -> Iterator[Upstream]:
    server = Upstream()
    yield server
    server.close()


class Harness:
    def __init__(self, upstream: Upstream, dns: ScriptedDns, policy: NetworkPolicy) -> None:
        self.connected: list[tuple[str, int]] = []

        async def connector(
            address: str, port: int
        ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            self.connected.append((address, port))
            return await asyncio.open_connection("127.0.0.1", upstream.port)

        self.proxy = GuardProxy(policy, resolver=dns, connector=connector)


@pytest.fixture
def dns() -> ScriptedDns:
    return ScriptedDns(
        {
            "pub.example.com": [[PUBLIC_IP]],
            "rebind.example.com": [[PUBLIC_IP], ["127.0.0.1"]],
            "mixed.example.com": [[PUBLIC_IP, "10.0.0.5"]],
            "internal.example.com": [["192.168.1.10"]],
            "metadata.example.com": [["169.254.169.254"]],
            "v6.example.com": [["::1"]],
            "mapped.example.com": [["::ffff:127.0.0.1"]],
        }
    )


@pytest.fixture
def harness(upstream: Upstream, dns: ScriptedDns) -> Iterator[Harness]:
    result = Harness(upstream, dns, NetworkPolicy())
    result.proxy.start()
    yield result
    result.proxy.stop()


def read_exactly(client: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = client.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


def socks_connect(
    proxy: GuardProxy, host: str, port: int, *, as_domain: bool = False, command: int = 1
) -> tuple[socket.socket, int]:
    """Uzgodnienie SOCKS5 jak w Chromium; zwraca gniazdo i kod odpowiedzi (0 = tunel gotowy)."""
    client = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
    client.sendall(b"\x05\x01\x00")
    assert read_exactly(client, 2) == b"\x05\x00"
    try:
        address = ipaddress.ip_address(host.strip("[]").split("%")[0])
    except ValueError:
        address = None
    if address is not None and not as_domain:
        kind = b"\x01" if address.version == 4 else b"\x04"
        target = kind + address.packed
    else:
        name = host.encode("ascii")
        target = b"\x03" + bytes([len(name)]) + name
    client.sendall(bytes((5, command, 0)) + target + port.to_bytes(2, "big"))
    reply = read_exactly(client, 10)
    return client, reply[1] if len(reply) == 10 else -1


BLOCKED_TARGETS = [
    "127.0.0.1",
    "127.1.2.3",
    "localhost",
    "LOCALHOST.",
    "app.localhost",
    "printer.local",
    "intranet.internal",
    "::1",
    "::ffff:127.0.0.1",
    "::ffff:7f00:1",
    "64:ff9b::7f00:1",
    "2002:7f00:1::",
    "fe80::1",
    "fd00::1",
    "10.0.0.1",
    "172.16.5.5",
    "192.168.0.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",
    "224.0.0.1",
    "255.255.255.255",
    "internal.example.com",
    "metadata.example.com",
    "v6.example.com",
    "mapped.example.com",
    "mixed.example.com",
]


@pytest.mark.parametrize("as_domain", [False, True])
@pytest.mark.parametrize("host", BLOCKED_TARGETS)
def test_tunnel_to_local_and_private_targets_is_refused(
    harness: Harness, upstream: Upstream, host: str, as_domain: bool
) -> None:
    client, code = socks_connect(harness.proxy, host, 80, as_domain=as_domain)
    client.close()
    assert code == 2  # SOCKS5: połączenie niedozwolone przez zestaw reguł
    assert harness.connected == [] and upstream.connections == 0
    assert harness.proxy.blocked(), "odmowa powinna być zapisana w dzienniku decyzji"


def test_port_zero_is_refused(harness: Harness) -> None:
    client, code = socks_connect(harness.proxy, PUBLIC_IP, 0)
    client.close()
    assert code == 2 and harness.connected == []


def test_tunnel_to_public_address_is_pinned_and_relays_bytes(
    harness: Harness, dns: ScriptedDns
) -> None:
    client, code = socks_connect(harness.proxy, "pub.example.com", 443)
    with client:
        assert code == 0
        client.sendall(b"dowolne bajty tunelu")
        assert client.recv(100) == b"dowolne bajty tunelu"
    assert harness.connected == [(PUBLIC_IP, 443)]
    assert dns.calls["pub.example.com"] == 1


def test_http_over_the_tunnel_keeps_the_connection_alive(
    harness: Harness, upstream: Upstream
) -> None:
    """Proxy jest czystym tunelem: kolejne żądania w jednym połączeniu nie są zmieniane."""
    client, code = socks_connect(harness.proxy, "pub.example.com", 8080)
    with client:
        assert code == 0
        client.sendall(b"GET /a HTTP/1.1\r\nHost: pub.example.com:8080\r\n\r\n")
        assert read_exactly(client, 40).startswith(b"HTTP/1.1 200 OK")
    head = upstream.heads[0].decode("latin-1")
    assert head.startswith("GET /a HTTP/1.1\r\n") and "Connection: close" not in head


def test_dns_rebinding_second_lookup_to_loopback_is_refused(
    harness: Harness, dns: ScriptedDns, upstream: Upstream
) -> None:
    first, code = socks_connect(harness.proxy, "rebind.example.com", 443)
    first.close()
    assert code == 0 and harness.connected == [(PUBLIC_IP, 443)]

    second, code = socks_connect(harness.proxy, "rebind.example.com", 443)
    second.close()
    assert code == 2
    assert harness.connected == [(PUBLIC_IP, 443)], "drugie połączenie nie może dotrzeć do sieci"
    assert dns.calls["rebind.example.com"] == 2
    assert harness.proxy.was_blocked("rebind.example.com")
    assert harness.proxy.outcome("rebind.example.com") == "blocked"


def test_every_connection_resolves_once_and_connects_to_exactly_that_address(
    harness: Harness, dns: ScriptedDns
) -> None:
    for _ in range(3):
        client, code = socks_connect(harness.proxy, "pub.example.com", 8443)
        client.close()
        assert code == 0
    assert dns.calls["pub.example.com"] == 3
    assert harness.connected == [(PUBLIC_IP, 8443)] * 3


def test_unresolvable_host_is_reported_as_dns_not_as_block(harness: Harness) -> None:
    client, code = socks_connect(harness.proxy, "nie-istnieje.example.com", 443)
    client.close()
    assert code == 4  # SOCKS5: host nieosiągalny
    assert harness.proxy.outcome("nie-istnieje.example.com") == "dns"
    assert not harness.proxy.was_blocked("nie-istnieje.example.com")


@pytest.mark.parametrize("command", [2, 3])
def test_only_connect_command_is_supported(harness: Harness, command: int) -> None:
    client, code = socks_connect(harness.proxy, PUBLIC_IP, 80, command=command)
    client.close()
    assert code == 7 and harness.connected == []


def test_plain_http_request_sent_to_the_proxy_is_dropped(harness: Harness) -> None:
    with socket.create_connection(("127.0.0.1", harness.proxy.port), timeout=5) as client:
        client.sendall(b"GET http://127.0.0.1/ HTTP/1.1\r\nHost: x\r\n\r\n")
        assert client.recv(100) == b""
    assert harness.connected == []


def test_proxy_listens_only_on_loopback_and_stop_releases_port() -> None:
    proxy = GuardProxy(NetworkPolicy()).start()
    port = proxy.port
    try:
        assert proxy._server is not None
        assert {sock.getsockname()[0] for sock in proxy._server.sockets} == {"127.0.0.1"}
        assert proxy.url == f"socks5://127.0.0.1:{port}"
    finally:
        proxy.stop()
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass


def test_explicit_private_network_policy_allows_local_site_through_proxy() -> None:
    with (
        LocalSite({"/": html_page("Lokalna")}) as site,
        GuardProxy(NetworkPolicy(allow_private_networks=True)) as proxy,
    ):
        port = site.server.server_address[1]
        client, code = socks_connect(proxy, "localhost", port)
        with client:
            assert code == 0
            client.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            data = b""
            while chunk := client.recv(4096):
                data += chunk
    assert b"200 OK" in data and b"Lokalna" in data


def test_default_policy_blocks_local_site_even_through_default_connector() -> None:
    with LocalSite({"/": html_page("Tajne")}) as site, GuardProxy(NetworkPolicy()) as proxy:
        port = site.server.server_address[1]
        for host in ("127.0.0.1", "localhost"):
            client, code = socks_connect(proxy, host, port)
            client.close()
            assert code == 2
        assert site.requests == []


def test_refused_connection_is_reported_as_such() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    with GuardProxy(NetworkPolicy(allow_private_networks=True)) as proxy:
        client, code = socks_connect(proxy, "127.0.0.1", closed_port)
        client.close()
        assert code == 5 and proxy.outcome("127.0.0.1") == "refused"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "192.0.0.8",
        "198.18.0.1",
        "224.0.0.251",
        "0.0.0.0",
        "::1",
        "::",
        "fe80::1",
        "fe80::1%5",
        "fc00::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b::a00:1",
        "64:ff9b:1::1",
        "2002:7f00:1::",
        "2002:a9fe:a9fe::",
        "2001:db8::1",
    ],
)
def test_forbidden_addresses(address: str) -> None:
    assert is_forbidden_ip(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", "93.184.216.34", "::ffff:8.8.8.8"])
def test_global_addresses_are_not_forbidden(address: str) -> None:
    assert not is_forbidden_ip(address)


def test_chromium_proxy_flags_force_traffic_through_proxy_and_disable_own_dns() -> None:
    flags = chromium_proxy_flags(4321)
    assert "--proxy-server=socks5://127.0.0.1:4321" in flags
    assert "--proxy-bypass-list=<-loopback>" in flags
    assert any(flag.startswith("--host-resolver-rules=MAP * ~NOTFOUND") for flag in flags)
    assert "--disable-quic" in flags
