"""Atrapy testów warstwy AI (Etap 20): transport ze scenariuszem i lokalny serwer HTTP(S).

Testy działają offline i bez prawdziwych kluczy: klucze poniżej są fikcyjne, a „providerzy”
to scenariusze odpowiedzi albo lokalny serwer na 127.0.0.1 z odpowiedziami w formacie API.
"""

from __future__ import annotations

import json
import random
import ssl
import sysconfig
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from types import MappingProxyType
from typing import Any

from tests.fake_secrets import fake_deepseek_key, fake_google_key

from audyt_stron.core.ai import (
    AITimeouts,
    APIKey,
    DeepSeekProvider,
    GeminiProvider,
    ProviderConfig,
    RetryPolicy,
)
from audyt_stron.core.ai.config import AITimeouts as _Timeouts
from audyt_stron.core.ai.http import HttpRequest, HttpResponse
from audyt_stron.core.ai.provider import AIProvider
from audyt_stron.core.cancellation import CancelToken

GEMINI_KEY = fake_google_key("Gemini")
DEEPSEEK_KEY = fake_deepseek_key("deepseek")
CERT_DIR = Path(sysconfig.get_paths()["stdlib"]) / "test" / "certdata"
SERVER_CERT = CERT_DIR / "keycert3.pem"  # CN=localhost, podpisany przez pycacert.pem
CA_CERT = CERT_DIR / "pycacert.pem"

Outcome = HttpResponse | BaseException | Callable[[HttpRequest, CancelToken | None], Any]


def response(
    status: int = 200,
    payload: object = None,
    *,
    headers: dict[str, str] | None = None,
    raw: bytes | None = None,
) -> HttpResponse:
    body = raw if raw is not None else json.dumps(payload).encode("utf-8")
    return HttpResponse(
        status, MappingProxyType({k.lower(): v for k, v in (headers or {}).items()}), body
    )


class FakeTransport:
    """Transport z listą wyników (odpowiedź, wyjątek albo funkcja) i zapisem zapytań."""

    def __init__(self, *outcomes: Outcome) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[HttpRequest] = []
        self.timeouts: list[_Timeouts] = []

    def send(
        self,
        request: HttpRequest,
        *,
        timeouts: _Timeouts,
        deadline: float,
        cancel: CancelToken | None,
    ) -> HttpResponse:
        self.requests.append(request)
        self.timeouts.append(timeouts)
        if not self.outcomes:
            raise AssertionError("nieoczekiwane zapytanie do providera")
        outcome = self.outcomes.pop(0)
        if callable(outcome) and not isinstance(outcome, BaseException):
            outcome = outcome(request, cancel)
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, HttpResponse)
        return outcome

    def payload(self, index: int = -1) -> Any:
        body = self.requests[index].body
        return json.loads(body.decode("utf-8")) if body else None

    def headers(self, index: int = -1) -> dict[str, str]:
        return {name.lower(): value for name, value in self.requests[index].headers}


def gemini_ok(
    text: str = "Gotowa odpowiedź",
    *,
    finish: str = "STOP",
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": text}]},
                "finishReason": finish,
            }
        ],
        "usageMetadata": usage
        or {"promptTokenCount": 12, "candidatesTokenCount": 5, "totalTokenCount": 17},
        "responseId": "resp-gemini-1",
        "modelVersion": "gemini-3.8-flash",
    }


def deepseek_ok(
    text: str = "Gotowa odpowiedź",
    *,
    finish: str = "stop",
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-deepseek-1",
        "object": "chat.completion",
        "model": "deepseek-flash",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish,
            }
        ],
        "usage": usage or {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
    }


def ok_payload(provider_id: str, text: str = "Gotowa odpowiedź", **values: Any) -> dict[str, Any]:
    return gemini_ok(text, **values) if provider_id == "gemini" else deepseek_ok(text, **values)


class Sleeps(list[float]):
    """Zapis przerw między ponowieniami (bez czekania w testach)."""

    def __call__(self, delay: float) -> None:
        self.append(delay)


def make_provider(
    provider_class: type[AIProvider],
    transport: Any,
    *,
    key: str | None = None,
    sleeps: Sleeps | None = None,
    timeouts: AITimeouts | None = None,
    retry: RetryPolicy | None = None,
    base_url: str = "",
    model_id: str = "",
) -> AIProvider:
    default_key = GEMINI_KEY if provider_class is GeminiProvider else DEEPSEEK_KEY
    config = ProviderConfig(
        api_key=APIKey(key or default_key),
        model_id=model_id,
        base_url=base_url,
        timeouts=timeouts or AITimeouts(connect_s=5, read_s=5, total_s=10),
        retry=retry or RetryPolicy(),
    )
    return provider_class(config, transport=transport, rng=random.Random(7), sleep=sleeps)


PROVIDERS: tuple[type[AIProvider], ...] = (GeminiProvider, DeepSeekProvider)
KEYS = {"gemini": GEMINI_KEY, "deepseek": DEEPSEEK_KEY}


# --- lokalny serwer HTTP(S) --------------------------------------------------------------------


@dataclass
class Recorded:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


@dataclass
class Reply:
    status: int = 200
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = (("Content-Type", "application/json"),)
    delay_s: float = 0.0  # opóźnienie przed nagłówkami (generowanie modelu)
    drop: bool = False  # zamknięcie połączenia bez odpowiedzi
    chunked: bool = False
    chunks: tuple[bytes, ...] = field(default=())

    @classmethod
    def json(cls, payload: object, status: int = 200, **values: Any) -> Reply:
        return cls(status, json.dumps(payload).encode("utf-8"), **values)


class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = False  # wątki obsługi są dołączane przy zamknięciu (brak wiszących wątków)
    block_on_close = True
    allow_reuse_address = False

    def __init__(self, app: LocalServer) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.app = app


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - sygnatura bazowa
        pass

    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def _handle(self) -> None:
        server = self.server
        assert isinstance(server, _Server)
        app = server.app
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        recorded = Recorded(self.command, self.path, dict(self.headers.items()), body)
        app.requests.append(recorded)
        reply = app.routes(recorded)
        if reply.delay_s and app.stop.wait(reply.delay_s):
            self.close_connection = True
            return
        if reply.drop:
            self.close_connection = True
            return
        self.send_response(reply.status)
        for name, value in reply.headers:
            self.send_header(name, value)
        if reply.chunked:
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for chunk in reply.chunks or (reply.body,):
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.send_header("Content-Length", str(len(reply.body)))
            self.end_headers()
            self.wfile.write(reply.body)
        self.close_connection = True


class LocalServer:
    """Serwer na 127.0.0.1 (opcjonalnie TLS) z odpowiedziami z funkcji ``routes``."""

    def __init__(self, routes: Callable[[Recorded], Reply], *, tls: bool = False) -> None:
        self.routes = routes
        self.requests: list[Recorded] = []
        self.stop = threading.Event()
        self.server = _Server(self)
        self.tls = tls
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(SERVER_CERT)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        self.thread.start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def url(self) -> str:
        host = "localhost" if self.tls else "127.0.0.1"
        return f"{'https' if self.tls else 'http'}://{host}:{self.port}"

    def close(self) -> None:
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()  # dołącza wątki obsługi
        self.thread.join(5)
