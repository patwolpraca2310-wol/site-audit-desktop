"""Lokalny proxy SOCKS5 dla Chromium: ochrona przed SSRF i DNS rebinding w przeglądarce.

Jednorazowe sprawdzenie nazwy domeny przed nawigacją nie chroni przeglądarki: Chromium
rozwiązuje nazwę ponownie przy każdym połączeniu (także po przekierowaniu i dla każdego zasobu
strony), więc serwer DNS atakującego może za drugim razem zwrócić 127.0.0.1 albo adres sieci
firmowej (DNS rebinding). Dlatego cały ruch przeglądarki (Playwright, Lighthouse) przechodzi
przez ten proxy, nasłuchujący wyłącznie na 127.0.0.1:

* przeglądarka przekazuje proxy nazwę hosta (SOCKS5 ze zdalnym DNS), a nie adres IP, więc nazwa
  jest rozwiązywana dokładnie tutaj, a wszystkie zwrócone adresy sprawdzane według polityki
  sieciowej (loopback, sieci prywatne, link-local, metadane chmury, IPv6 z osadzonym IPv4…);
* połączenie z serwerem jest nawiązywane dokładnie z tym sprawdzonym adresem IP (przypięcie), więc
  między sprawdzeniem a użyciem nie ma drugiego zapytania DNS;
* proxy jest czystym tunelem TCP: nie parsuje, nie zmienia i nie podsłuchuje ruchu (HTTP i HTTPS,
  TLS kończy się w przeglądarce), więc zachowuje keep-alive i wydajność przeglądarki;
* każde przekierowanie i każdy zasób to osobne połączenie, więc przechodzą tę samą kontrolę.

Przeglądarka jest uruchamiana z ``--proxy-bypass-list=<-loopback>`` (także adresy lokalne idą
przez proxy) i ``--host-resolver-rules`` bez własnego DNS, a więc obejście proxy kończy się
błędem rozwiązywania nazwy, a nie połączeniem. Proxy nie zapisuje treści ruchu.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import socket
import threading
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from audyt_stron.core.net.security import (
    BlockedUrlError,
    NetworkPolicy,
    check_url_allowed,
    is_forbidden_ip,
)

log = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT_S = 30.0
RESOLVE_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 15.0
CONNECT_STAGGER_S = 0.25
IDLE_TIMEOUT_S = 120.0
MAX_CONNECTIONS = 256
MAX_ADDRESSES_TRIED = 4
MAX_DECISIONS = 500
# Kody odpowiedzi SOCKS5 (RFC 1928).
REP_SUCCEEDED = 0
REP_FAILURE = 1
REP_NOT_ALLOWED = 2
REP_HOST_UNREACHABLE = 4
REP_REFUSED = 5
REP_TTL_EXPIRED = 6
REP_COMMAND = 7
REP_ADDRESS_TYPE = 8
_REPLY_FOR_OUTCOME = {
    "blocked": REP_NOT_ALLOWED,
    "dns": REP_HOST_UNREACHABLE,
    "refused": REP_REFUSED,
    "timeout": REP_TTL_EXPIRED,
}

Resolver = Callable[[str, int], list[str]]
Connector = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


@dataclass(frozen=True)
class Decision:
    """Rozstrzygnięcie dla jednego połączenia (bez treści żądania)."""

    host: str
    port: int
    outcome: str  # ok | blocked (polityka sieciowa) | dns | refused | timeout | failed
    reason: str = ""
    address: str = ""

    @property
    def allowed(self) -> bool:
        return self.outcome == "ok"


class _Denied(Exception):
    def __init__(self, message: str, outcome: str = "blocked") -> None:
        super().__init__(message)
        self.outcome = outcome


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def _open_connection(address: str, port: int) -> tuple[Any, Any]:
    return await asyncio.open_connection(address, port)


def chromium_proxy_flags(port: int) -> list[str]:
    """Argumenty Chromium kierujące cały ruch przez proxy i wyłączające własny DNS."""
    return [
        f"--proxy-server=socks5://127.0.0.1:{port}",
        "--proxy-bypass-list=<-loopback>",
        "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
        "--disable-quic",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    ]


class GuardProxy:
    """Proxy SOCKS5 (tylko CONNECT) na 127.0.0.1 filtrujące adresy docelowe (zob. opis modułu)."""

    def __init__(
        self,
        policy: NetworkPolicy | None = None,
        *,
        resolver: Resolver | None = None,
        connector: Connector | None = None,
        max_connections: int = MAX_CONNECTIONS,
        idle_timeout_s: float = IDLE_TIMEOUT_S,
    ) -> None:
        self.policy = policy or NetworkPolicy.from_environment()
        self._resolver = resolver or system_resolver
        self._connector = connector or _open_connection
        self._max_connections = max_connections
        self._idle_timeout_s = idle_timeout_s
        self.port = 0
        self.decisions: deque[Decision] = deque(maxlen=MAX_DECISIONS)
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server: asyncio.base_events.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._error: BaseException | None = None

    # --- cykl życia ----------------------------------------------------------------------------

    @property
    def url(self) -> str:
        return f"socks5://127.0.0.1:{self.port}"

    def start(self) -> GuardProxy:
        if self._thread is not None:
            raise RuntimeError("Proxy już działa")
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(ready,), name="GuardProxy", daemon=True
        )
        self._thread.start()
        if not ready.wait(10.0) or self._error is not None:
            self.stop()
            raise OSError("Nie udało się uruchomić lokalnego proxy filtrującego.")
        log.info("Proxy filtrujące nasłuchuje na 127.0.0.1:%d", self.port)
        return self

    def stop(self) -> None:
        loop, thread = self._loop, self._thread
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._shutdown)
        if thread is not None:
            thread.join(10.0)
        self._thread = None
        self._loop = None

    def __enter__(self) -> GuardProxy:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def _run(self, ready: threading.Event) -> None:
        loop = asyncio.SelectorEventLoop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            self._server = loop.run_until_complete(
                asyncio.start_server(self._client, "127.0.0.1", 0, reuse_address=False)
            )
            self.port = self._server.sockets[0].getsockname()[1]
        except BaseException as error:
            self._error = error
            ready.set()
            loop.close()
            return
        ready.set()
        try:
            loop.run_forever()
        finally:
            with contextlib.suppress(Exception):
                pending = [task for task in self._tasks if not task.done()]
                for task in pending:
                    task.cancel()
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def _shutdown(self) -> None:
        if self._server is not None:
            self._server.close()
        if self._loop is not None:
            self._loop.stop()

    # --- diagnostyka ---------------------------------------------------------------------------

    def _record(self, decision: Decision) -> None:
        with self._lock:
            self.decisions.append(decision)
        if decision.outcome == "blocked":
            log.info(
                "Proxy filtrujące: zablokowano %s:%d (%s)",
                decision.host,
                decision.port,
                decision.reason,
            )

    def blocked(self) -> list[Decision]:
        """Połączenia odrzucone przez politykę sieciową (nie błędy sieci)."""
        with self._lock:
            return [decision for decision in self.decisions if decision.outcome == "blocked"]

    def was_blocked(self, host: str) -> bool:
        host = host.rstrip(".").lower()
        return any(decision.host == host for decision in self.blocked())

    def outcome(self, host: str) -> str | None:
        """Wynik ostatniego połączenia z hostem (``ok``, ``blocked``, ``dns``, ``refused``…)."""
        host = host.rstrip(".").lower()
        with self._lock:
            for decision in reversed(self.decisions):
                if decision.host == host:
                    return decision.outcome
        return None

    # --- obsługa połączeń ----------------------------------------------------------------------

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is None:  # niemożliwe w korutynie, ale bez ``assert`` (znika przy ``python -O``)
            return
        self._tasks.add(task)
        try:
            if len(self._tasks) > self._max_connections:
                return
            await self._serve(reader, writer)
        except (
            TimeoutError,
            ConnectionError,
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ValueError,
        ):
            pass
        finally:
            self._tasks.discard(task)
            with contextlib.suppress(Exception):
                writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Uzgodnienie SOCKS5 (bez uwierzytelniania, wyłącznie polecenie CONNECT) i tunel."""
        timeout = HANDSHAKE_TIMEOUT_S
        if (await asyncio.wait_for(reader.readexactly(1), timeout))[0] != 5:
            return  # to nie jest SOCKS5 (np. zwykłe żądanie HTTP skierowane do proxy)
        count = (await asyncio.wait_for(reader.readexactly(1), timeout))[0]
        methods = await asyncio.wait_for(reader.readexactly(count), timeout)
        if 0 not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            return
        writer.write(b"\x05\x00")
        await writer.drain()
        version, command, _reserved, kind = await asyncio.wait_for(reader.readexactly(4), timeout)
        if version != 5:
            return
        if kind == 1:
            host = socket.inet_ntoa(await asyncio.wait_for(reader.readexactly(4), timeout))
        elif kind == 3:
            size = (await asyncio.wait_for(reader.readexactly(1), timeout))[0]
            raw = await asyncio.wait_for(reader.readexactly(size), timeout)
            host = raw.decode("ascii", "replace")
        elif kind == 4:
            raw = await asyncio.wait_for(reader.readexactly(16), timeout)
            host = socket.inet_ntop(socket.AF_INET6, raw)
        else:
            await self._reply(writer, REP_ADDRESS_TYPE)
            return
        port = int.from_bytes(await asyncio.wait_for(reader.readexactly(2), timeout), "big")
        if command != 1:
            await self._reply(writer, REP_COMMAND)
            return
        upstream, outcome = await self._open(host, port)
        if upstream is None:
            await self._reply(writer, _REPLY_FOR_OUTCOME.get(outcome, REP_FAILURE))
            return
        await self._reply(writer, REP_SUCCEEDED)
        await self._relay(reader, writer, *upstream)

    async def _open(
        self, host: str, port: int
    ) -> tuple[tuple[asyncio.StreamReader, asyncio.StreamWriter] | None, str]:
        host = host.rstrip(".").lower()
        try:
            addresses = await self._authorize(host, port)
        except _Denied as error:
            self._record(Decision(host, port, error.outcome, str(error)))
            return None, error.outcome
        address, upstream, last = await self._connect_any(addresses[:MAX_ADDRESSES_TRIED], port)
        if upstream is not None:
            self._record(Decision(host, port, "ok", address=address))
            return upstream, "ok"
        if isinstance(last, ConnectionRefusedError):
            outcome = "refused"
        elif isinstance(last, TimeoutError):
            outcome = "timeout"
        else:
            outcome = "failed"
        self._record(Decision(host, port, outcome, f"połączenie nieudane ({type(last).__name__})"))
        return None, outcome

    async def _connect_any(
        self, addresses: list[str], port: int
    ) -> tuple[str, tuple[asyncio.StreamReader, asyncio.StreamWriter] | None, BaseException | None]:
        """Łączy się z jednym ze SPRAWDZONYCH adresów (bez ponownego DNS), jak Happy Eyeballs.

        Kolejne adresy są próbowane z krótkim opóźnieniem, a nie szeregowo po przekroczeniu
        czasu: w Windows połączenie z zamkniętym portem (np. ``localhost`` po IPv6, gdy serwer
        słucha tylko na IPv4) kończy się odmową dopiero po ok. 2 s, co spowalniałoby każde żądanie.
        """
        queue = list(addresses)
        pending: dict[asyncio.Task[Any], str] = {}
        last: BaseException | None = None
        winner: tuple[str, tuple[asyncio.StreamReader, asyncio.StreamWriter]] | None = None

        async def attempt(address: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            return await asyncio.wait_for(self._connector(address, port), CONNECT_TIMEOUT_S)

        try:
            while winner is None and (queue or pending):
                if queue and (not pending or len(pending) < MAX_ADDRESSES_TRIED):
                    address = queue.pop(0)
                    pending[asyncio.ensure_future(attempt(address))] = address
                done, _ = await asyncio.wait(
                    pending, timeout=CONNECT_STAGGER_S, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    address = pending.pop(task)
                    try:
                        streams = task.result()
                    except (TimeoutError, OSError) as error:
                        last = error
                        continue
                    if winner is None:
                        winner = (address, streams)
                    else:
                        streams[1].close()
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        if winner is None:
            return "", None, last
        return winner[0], winner[1], None

    async def _authorize(self, host: str, port: int) -> list[str]:
        """Sprawdza nazwę i WSZYSTKIE adresy, na które wskazuje; zwraca adresy do połączenia."""
        if not 0 < port < 65536 or not host:
            raise _Denied("niepoprawny adres lub port")
        literal = host.strip("[]")
        try:
            ipaddress.ip_address(literal)
        except ValueError:
            is_literal = False
        else:
            is_literal = True
        shown = f"[{literal}]" if ":" in literal else literal
        try:
            check_url_allowed(f"http://{shown}:{port}/", self.policy)
        except BlockedUrlError as error:
            raise _Denied(str(error)) from None
        if is_literal:
            addresses = [literal]
        else:
            loop = asyncio.get_running_loop()
            try:
                addresses = await asyncio.wait_for(
                    loop.run_in_executor(None, self._resolver, host, port), RESOLVE_TIMEOUT_S
                )
            except (TimeoutError, OSError):
                raise _Denied("nie można rozwiązać nazwy serwera", "dns") from None
        if not addresses:
            raise _Denied("nie można rozwiązać nazwy serwera", "dns")
        if not self.policy.allow_private_networks:
            forbidden = [address for address in addresses if is_forbidden_ip(address)]
            if forbidden:
                raise _Denied("adres lokalny lub z sieci prywatnej")
        return addresses

    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, code: int) -> None:
        with contextlib.suppress(Exception):
            writer.write(bytes((5, code, 0, 1)) + b"\x00\x00\x00\x00\x00\x00")
            await writer.drain()

    async def _relay(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        server_reader: asyncio.StreamReader,
        server_writer: asyncio.StreamWriter,
    ) -> None:
        tasks = [
            asyncio.ensure_future(self._pipe(client_reader, server_writer)),
            asyncio.ensure_future(self._pipe(server_reader, client_writer)),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(Exception):
                server_writer.close()

    async def _pipe(self, source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
        try:
            while True:
                data = await asyncio.wait_for(source.read(65536), self._idle_timeout_s)
                if not data:
                    return
                target.write(data)
                await target.drain()
        except (TimeoutError, OSError, asyncio.IncompleteReadError):
            return
