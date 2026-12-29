"""Minimalny klient HTTP warstwy AI – biblioteka standardowa, bez SDK providerów (Etap 20).

Jedno zapytanie = jedno połączenie (bez puli). Każdy etap ma jawny limit czasu i co ``POLL_S``
sprawdza anulowanie oraz termin całego wywołania:

* połączenie TCP – nieblokujące ``connect`` + ``select`` (limit ``connect_s``),
* uzgadnianie TLS – nieblokujące ``do_handshake`` (ten sam limit),
* oczekiwanie na odpowiedź – ``select`` na gnieździe (``read_s``; generowanie bez strumieniowania
  zwraca nagłówki dopiero po wygenerowaniu całej odpowiedzi),
* odczyt treści – porcjami z limitem ``read_s`` na porcję i rozmiarem ``max_response_bytes``.

Gniazdo jest zawsze zamykane; klient nie tworzy wątków. ``HttpRequest`` nie pokazuje nagłówków
ani treści w ``repr`` (nagłówki zawierają klucz API).
"""

from __future__ import annotations

import errno
import http.client
import json
import os
import select
import socket
import ssl
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlsplit

from audyt_stron.core.ai.config import AITimeouts
from audyt_stron.core.cancellation import CancelToken

POLL_S = 0.1
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_CHUNK = 64 * 1024
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_IN_PROGRESS = frozenset(
    code
    for code in (
        errno.EINPROGRESS,
        errno.EWOULDBLOCK,
        errno.EALREADY,
        getattr(errno, "WSAEWOULDBLOCK", None),
        getattr(errno, "WSAEINPROGRESS", None),
    )
    if code is not None
)


class HttpCancelled(Exception):
    """Anulowano w trakcie zapytania."""


class HttpTimeout(Exception):
    def __init__(self, phase: str) -> None:
        super().__init__(phase)
        self.phase = phase  # "connect" | "read" | "total"


class HttpNetworkError(Exception):
    def __init__(self, reason: str, *, transient: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.transient = transient  # chwilowy reset połączenia – wolno ponowić


class HttpResponseTooLarge(Exception):
    """Odpowiedź przekracza limit rozmiaru."""


def safe_url(url: str) -> str:
    """Adres bez zapytania i fragmentu (do dziennika i ``repr``)."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def check_base_url(url: str) -> str:
    """Adres API: tylko https; http wyłącznie dla adresu lokalnego (testy z serwerem lokalnym)."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.username or parts.password or parts.query or parts.fragment or not host:
        raise ValueError("Nieprawidłowy adres API AI.")
    if parts.scheme == "https" or (parts.scheme == "http" and host in LOOPBACK_HOSTS):
        return url.strip().rstrip("/")
    raise ValueError("Adres API AI musi używać HTTPS.")


@dataclass(frozen=True, repr=False)
class HttpRequest:
    method: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes | None = None

    def __repr__(self) -> str:  # bez nagłówków (klucz API) i treści (prompt)
        return f"HttpRequest({self.method} {safe_url(self.url)}, {len(self.body or b'')} B)"


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    body: bytes = field(default=b"", repr=False)

    def header(self, name: str) -> str:
        return self.headers.get(name.lower(), "")

    def json(self) -> Any:
        """Treść jako JSON (``ValueError`` dla treści, która nie jest JSON)."""
        return json.loads(self.body.decode("utf-8"))


class Transport(Protocol):
    def send(
        self,
        request: HttpRequest,
        *,
        timeouts: AITimeouts,
        deadline: float,
        cancel: CancelToken | None,
    ) -> HttpResponse: ...


def _wait_step(cancel: CancelToken | None, until: float, deadline: float, phase: str) -> float:
    """Sprawdza anulowanie i terminy; zwraca czas najbliższego oczekiwania."""
    if cancel is not None and cancel.cancelled:
        raise HttpCancelled()
    now = time.monotonic()
    if now >= deadline:
        raise HttpTimeout("total")
    if now >= until:
        raise HttpTimeout(phase)
    return max(0.0, min(POLL_S, until - now, deadline - now))


class StdlibTransport:
    """Klient HTTP/1.1 na ``socket``/``ssl``/``http.client`` z anulowaniem i limitami czasu."""

    def __init__(
        self,
        *,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.max_response_bytes = max_response_bytes
        self._ssl_context = ssl_context

    def send(
        self,
        request: HttpRequest,
        *,
        timeouts: AITimeouts,
        deadline: float,
        cancel: CancelToken | None,
    ) -> HttpResponse:
        parts = urlsplit(request.url)
        https = parts.scheme == "https"
        host = parts.hostname or ""
        if not https and host not in LOOPBACK_HOSTS:
            raise HttpNetworkError("insecure-url", transient=False)
        port = parts.port or (443 if https else 80)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connect_until = min(deadline, time.monotonic() + timeouts.connect_s)
        sock = self._connect(host, port, connect_until, deadline, cancel)
        connection: http.client.HTTPConnection | None = None
        try:
            if https:
                context = self._context()
                sock = self._handshake(sock, host, context, connect_until, deadline, cancel)
                # Gniazdo jest już połączone – HTTPSConnection tylko poprawnie buduje nagłówek Host.
                connection = http.client.HTTPSConnection(host, port, context=context)
            else:
                connection = http.client.HTTPConnection(host, port)
            connection.sock = sock
            sock.settimeout(self._io_timeout(timeouts, deadline))
            connection.request(
                request.method, path, body=request.body, headers=dict(request.headers)
            )
            self._wait_readable(sock, timeouts, deadline, cancel)
            sock.settimeout(self._io_timeout(timeouts, deadline))
            response = connection.getresponse()
            body = self._read_body(response, sock, timeouts, deadline, cancel)
            headers = {name.lower(): value for name, value in response.getheaders()}
            return HttpResponse(response.status, MappingProxyType(headers), body)
        except (HttpCancelled, HttpTimeout, HttpNetworkError, HttpResponseTooLarge):
            raise
        except TimeoutError:
            raise HttpTimeout("read") from None
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as error:
            raise HttpNetworkError(type(error).__name__, transient=True) from None
        except http.client.IncompleteRead:
            raise HttpNetworkError("IncompleteRead", transient=True) from None
        except ssl.SSLError as error:
            raise HttpNetworkError(f"TLS:{type(error).__name__}", transient=False) from None
        except (http.client.HTTPException, OSError) as error:
            raise HttpNetworkError(type(error).__name__, transient=False) from None
        finally:
            if connection is not None:
                connection.close()  # zamyka też gniazdo
            else:
                sock.close()

    @staticmethod
    def _io_timeout(timeouts: AITimeouts, deadline: float) -> float:
        return max(0.01, min(timeouts.read_s, deadline - time.monotonic()))

    def _connect(
        self,
        host: str,
        port: int,
        until: float,
        deadline: float,
        cancel: CancelToken | None,
    ) -> socket.socket:
        _wait_step(cancel, until, deadline, "connect")
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise HttpNetworkError("dns", transient=False) from None
        reason = "connect"
        for family, kind, proto, _name, address in infos:
            sock = socket.socket(family, kind, proto)
            try:
                sock.setblocking(False)
                code = sock.connect_ex(address)
                if code and code not in _IN_PROGRESS:
                    raise OSError(code, os.strerror(code))
                while code:
                    wait = _wait_step(cancel, until, deadline, "connect")
                    _readable, writable, failed = select.select([], [sock], [sock], wait)
                    if writable or failed:
                        code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        if code:
                            raise OSError(code, os.strerror(code))
                        break
                sock.setblocking(True)
                return sock
            except (HttpCancelled, HttpTimeout):
                sock.close()
                raise
            except OSError as error:
                sock.close()
                reason = type(error).__name__
        raise HttpNetworkError(reason, transient=False)

    def _context(self) -> ssl.SSLContext:
        if self._ssl_context is None:
            self._ssl_context = ssl.create_default_context()  # weryfikacja certyfikatu i nazwy
        context = self._ssl_context
        # Żądania niosą klucze API: nigdy przez TLS 1.0 ani 1.1. Od Pythona 3.10 domyślnie jest
        # to 1.2, ale dolna granica jest ustawiana jawnie, także dla kontekstu podanego z zewnątrz
        # (podnosi tylko minimum, nigdy go nie obniża).
        if context.minimum_version < ssl.TLSVersion.TLSv1_2:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context

    @staticmethod
    def _handshake(
        sock: socket.socket,
        host: str,
        context: ssl.SSLContext,
        until: float,
        deadline: float,
        cancel: CancelToken | None,
    ) -> ssl.SSLSocket:
        tls = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
        try:
            tls.setblocking(False)
            while True:
                try:
                    tls.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    select.select([tls], [], [], _wait_step(cancel, until, deadline, "connect"))
                except ssl.SSLWantWriteError:
                    select.select([], [tls], [], _wait_step(cancel, until, deadline, "connect"))
            tls.setblocking(True)
            return tls
        except BaseException:
            tls.close()
            raise

    @staticmethod
    def _wait_readable(
        sock: socket.socket, timeouts: AITimeouts, deadline: float, cancel: CancelToken | None
    ) -> None:
        """Czeka na początek odpowiedzi, co ``POLL_S`` sprawdzając anulowanie i termin."""
        until = min(deadline, time.monotonic() + timeouts.read_s)
        while True:
            wait = _wait_step(cancel, until, deadline, "read")
            if isinstance(sock, ssl.SSLSocket) and sock.pending():
                return
            readable, _writable, _failed = select.select([sock], [], [], wait)
            if readable:
                return

    def _read_body(
        self,
        response: http.client.HTTPResponse,
        sock: socket.socket,
        timeouts: AITimeouts,
        deadline: float,
        cancel: CancelToken | None,
    ) -> bytes:
        length = response.getheader("Content-Length")
        if length and length.isdigit() and int(length) > self.max_response_bytes:
            raise HttpResponseTooLarge()
        chunks: list[bytes] = []
        total = 0
        while True:
            _wait_step(cancel, deadline, deadline, "read")
            sock.settimeout(self._io_timeout(timeouts, deadline))
            chunk = response.read1(_CHUNK)
            if not chunk:
                return b"".join(chunks)
            total += len(chunk)
            if total > self.max_response_bytes:
                raise HttpResponseTooLarge()
            chunks.append(chunk)
