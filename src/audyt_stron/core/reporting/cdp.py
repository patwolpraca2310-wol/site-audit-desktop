"""Minimalny klient Chrome DevTools Protocol (WebSocket z biblioteki standardowej).

Służy wyłącznie do druku raportu do PDF: bez Playwright i bez procesu Node.js. Każde
oczekiwanie na dane z gniazda trwa najwyżej ``POLL_S`` i sprawdza anulowanie oraz termin, więc
żadne wywołanie nie może zawisnąć – nawet gdy Chromium przestanie odpowiadać. Połączenia są
wyłącznie lokalne (127.0.0.1, port debugowania uruchomionej instancji).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from audyt_stron.core.cancellation import AuditCancelled, CancelToken

POLL_S = 0.2
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CdpError(Exception):
    """Błąd protokołu albo połączenia z Chromium."""


class CdpTimeout(CdpError):
    """Przekroczono termin całej operacji."""


def _check(cancel: CancelToken | None, deadline: float) -> None:
    if cancel is not None and cancel.cancelled:
        raise AuditCancelled()
    if time.monotonic() > deadline:
        raise CdpTimeout("Przekroczono limit czasu.")


def page_websocket(port: int, *, cancel: CancelToken | None, deadline: float) -> str:
    """Adres WebSocket karty uruchomionej instancji (lista celów z ``/json/list``)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while True:
        _check(cancel, deadline)
        try:
            with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                targets = json.loads(response.read())
        except (OSError, ValueError):
            time.sleep(POLL_S)
            continue
        for target in targets if isinstance(targets, list) else ():
            if isinstance(target, dict) and target.get("type") == "page":
                address = target.get("webSocketDebuggerUrl")
                if isinstance(address, str) and address.startswith("ws://127.0.0.1:"):
                    return address
        time.sleep(POLL_S)


class CdpSession:
    """Sesja CDP jednej karty: wywołania ``call`` i oczekiwanie na zdarzenia ``wait_for``."""

    def __init__(self, url: str, *, cancel: CancelToken | None, deadline: float) -> None:
        self._cancel = cancel
        self._deadline = deadline
        self._buffer = b""
        self._next_id = 0
        self.events: deque[dict[str, Any]] = deque(maxlen=500)
        parts = urlsplit(url)
        if parts.scheme != "ws" or parts.hostname != "127.0.0.1" or parts.port is None:
            raise CdpError("Nieprawidłowy adres DevTools.")
        _check(cancel, deadline)
        self._socket = socket.create_connection(("127.0.0.1", parts.port), timeout=POLL_S * 10)
        self._socket.settimeout(POLL_S)
        try:
            self._handshake(f"127.0.0.1:{parts.port}", parts.path or "/")
        except BaseException:
            self._socket.close()
            raise

    def __enter__(self) -> CdpSession:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._send(b"", opcode=0x8)
        except OSError:
            pass
        finally:
            self._socket.close()

    # --- WebSocket ------------------------------------------------------------------------------

    def _handshake(self, host: str, path: str) -> None:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._socket.sendall(request.encode("ascii"))
        while b"\r\n\r\n" not in self._buffer:
            self._fill()
            if len(self._buffer) > 65536:
                raise CdpError("Nieprawidłowa odpowiedź DevTools.")
        head, self._buffer = self._buffer.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        expected = base64.b64encode(
            hashlib.sha1((key + _GUID).encode(), usedforsecurity=False).digest()
        ).decode()
        headers = {
            name.strip().lower(): value.strip()
            for name, _, value in (line.partition(":") for line in lines[1:])
        }
        if " 101 " not in lines[0] or headers.get("sec-websocket-accept") != expected:
            raise CdpError("Chromium odrzucił połączenie DevTools.")

    def _fill(self) -> None:
        while True:
            _check(self._cancel, self._deadline)
            try:
                chunk = self._socket.recv(65536)
            except TimeoutError:
                continue
            if not chunk:
                raise CdpError("Chromium zamknął połączenie DevTools.")
            self._buffer += chunk
            return

    def _exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            self._fill()
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _send(self, payload: bytes, *, opcode: int = 0x1) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        repeated = (mask * (length // 4 + 1))[:length]
        masked = bytes(a ^ b for a, b in zip(payload, repeated, strict=True))
        self._socket.settimeout(None)
        try:
            self._socket.sendall(bytes(header) + mask + masked)
        finally:
            self._socket.settimeout(POLL_S)

    def _message(self) -> dict[str, Any]:
        fragments: list[bytes] = []
        while True:
            first, second = self._exact(2)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._exact(8))[0]
            if second & 0x80:  # serwer nie powinien maskować ramek – obsługa defensywna
                mask = self._exact(4)
                payload = bytes(
                    byte ^ mask[index % 4] for index, byte in enumerate(self._exact(length))
                )
            else:
                payload = self._exact(length)
            opcode = first & 0x0F
            if opcode == 0x8:
                raise CdpError("Chromium zamknął połączenie DevTools.")
            if opcode == 0x9:
                self._send(payload, opcode=0xA)
                continue
            if opcode == 0xA:
                continue
            fragments.append(payload)
            if first & 0x80:
                try:
                    message = json.loads(b"".join(fragments))
                except ValueError as error:
                    raise CdpError("Nieprawidłowa wiadomość DevTools.") from error
                if not isinstance(message, dict):
                    raise CdpError("Nieprawidłowa wiadomość DevTools.")
                return message

    # --- CDP ------------------------------------------------------------------------------------

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        ident = self._next_id
        command = {"id": ident, "method": method, "params": params or {}}
        self._send(json.dumps(command).encode("utf-8"))
        while True:
            message = self._message()
            if message.get("id") == ident:
                error = message.get("error")
                if isinstance(error, dict):
                    raise CdpError(f"{method}: {error.get('message', 'błąd')}")
                result = message.get("result")
                return result if isinstance(result, dict) else {}
            if "method" in message:
                self.events.append(message)

    def wait_for(self, predicate: Callable[[dict[str, Any]], bool], timeout_s: float) -> bool:
        """Czeka na zdarzenie (także już odebrane); False po ``timeout_s`` bez błędu."""
        if any(predicate(event) for event in self.events):
            return True
        limit = time.monotonic() + timeout_s
        original = self._deadline
        self._deadline = min(original, limit)
        try:
            while True:
                message = self._message()
                if "method" in message:
                    self.events.append(message)
                    if predicate(message):
                        return True
        except CdpTimeout:
            if time.monotonic() > original:
                raise
            return False
        finally:
            self._deadline = original
