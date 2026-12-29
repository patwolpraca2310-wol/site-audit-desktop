"""Etap 20: klient HTTP warstwy AI na lokalnym serwerze – timeouty, anulowanie, błędy sieci, TLS,
limit rozmiaru i brak pozostawionych gniazd oraz wątków."""

from __future__ import annotations

import gc
import socket
import ssl
import threading
import time
import warnings
from collections.abc import Iterator

import pytest
from tests.ai_fakes import CA_CERT, SERVER_CERT, LocalServer, Recorded, Reply

from audyt_stron.core.ai import AITimeouts
from audyt_stron.core.ai.http import (
    HttpCancelled,
    HttpNetworkError,
    HttpRequest,
    HttpResponseTooLarge,
    HttpTimeout,
    StdlibTransport,
    check_base_url,
)
from audyt_stron.core.cancellation import CancelToken

FAST = AITimeouts(connect_s=5, read_s=5, total_s=10)


@pytest.fixture(autouse=True)
def no_leaks() -> Iterator[None]:
    """Każdy test: zero niezamkniętych gniazd (ResourceWarning) i zero nowych wątków."""
    before = set(threading.enumerate())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        yield
        gc.collect()
    leaked = [item for item in caught if issubclass(item.category, ResourceWarning)]
    assert not leaked, [str(item.message) for item in leaked]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        extra = [thread for thread in threading.enumerate() if thread not in before]
        if not extra:
            break
        time.sleep(0.05)
    assert not extra, extra


def serve(routes: object, *, tls: bool = False) -> LocalServer:
    assert callable(routes)
    return LocalServer(routes, tls=tls)


def deadline(seconds: float = 10) -> float:
    return time.monotonic() + seconds


def echo(request: Recorded) -> Reply:
    return Reply.json(
        {"method": request.method, "path": request.path, "body": request.body.decode()},
        headers=(("Content-Type", "application/json"), ("X-Request-Id", "abc")),
    )


def test_post_and_get_round_trip_with_headers() -> None:
    server = serve(echo)
    try:
        transport = StdlibTransport()
        request = HttpRequest(
            "POST",
            f"{server.url}/v1beta/models/m:generateContent?alt=json",
            (("Content-Type", "application/json"), ("x-goog-api-key", "SEKRET-NAGLOWEK")),
            b'{"a": 1}',
        )
        response = transport.send(request, timeouts=FAST, deadline=deadline(), cancel=None)
        assert response.status == 200 and response.header("X-Request-Id") == "abc"
        assert response.json() == {
            "method": "POST",
            "path": "/v1beta/models/m:generateContent?alt=json",
            "body": '{"a": 1}',
        }
        received = server.requests[0]
        assert received.headers["x-goog-api-key"] == "SEKRET-NAGLOWEK"  # klucz w nagłówku
        assert "SEKRET" not in received.path
        get = transport.send(
            HttpRequest("GET", f"{server.url}/models"),
            timeouts=FAST,
            deadline=deadline(),
            cancel=None,
        )
        assert get.status == 200 and get.json()["method"] == "GET"
    finally:
        server.close()


def test_request_repr_hides_headers_body_and_query() -> None:
    request = HttpRequest(
        "POST",
        "https://api.example.com/chat?key=tajne",
        (("Authorization", "Bearer sk-tajny"),),
        b"prompt z danymi",
    )
    text = repr(request)
    assert "sk-tajny" not in text and "tajne" not in text and "prompt" not in text
    assert text == "HttpRequest(POST https://api.example.com/chat, 15 B)"


def test_chunked_response_is_read_completely() -> None:
    chunks = (b'{"text": "', b"x" * 70000, b'"}')
    server = serve(lambda _request: Reply(chunked=True, chunks=chunks))
    try:
        response = StdlibTransport().send(
            HttpRequest("GET", f"{server.url}/"), timeouts=FAST, deadline=deadline(), cancel=None
        )
        assert len(response.json()["text"]) == 70000
    finally:
        server.close()


def test_read_timeout_does_not_wait_for_slow_model() -> None:
    server = serve(lambda _request: Reply.json({}, delay_s=5))
    try:
        started = time.monotonic()
        with pytest.raises(HttpTimeout) as raised:
            StdlibTransport().send(
                HttpRequest("POST", f"{server.url}/", body=b"{}"),
                timeouts=AITimeouts(connect_s=5, read_s=0.4, total_s=10),
                deadline=deadline(),
                cancel=None,
            )
        assert raised.value.phase == "read" and time.monotonic() - started < 2
    finally:
        server.close()


def test_total_deadline_limits_the_whole_call() -> None:
    server = serve(lambda _request: Reply.json({}, delay_s=5))
    try:
        started = time.monotonic()
        with pytest.raises(HttpTimeout) as raised:
            StdlibTransport().send(
                HttpRequest("GET", f"{server.url}/"),
                timeouts=AITimeouts(connect_s=5, read_s=30, total_s=60),
                deadline=deadline(0.4),
                cancel=None,
            )
        assert raised.value.phase == "total" and time.monotonic() - started < 2
    finally:
        server.close()


def test_cancel_while_waiting_for_response() -> None:
    server = serve(lambda _request: Reply.json({}, delay_s=10))
    cancel = CancelToken()
    timer = threading.Timer(0.3, cancel.cancel)
    try:
        timer.start()
        started = time.monotonic()
        with pytest.raises(HttpCancelled):
            StdlibTransport().send(
                HttpRequest("POST", f"{server.url}/", body=b"{}"),
                timeouts=AITimeouts(connect_s=5, read_s=30, total_s=60),
                deadline=deadline(60),
                cancel=cancel,
            )
        assert time.monotonic() - started < 2
        assert len(server.requests) == 1
    finally:
        timer.join()
        server.close()


def test_cancelled_token_prevents_connection() -> None:
    server = serve(echo)
    cancel = CancelToken()
    cancel.cancel()
    try:
        with pytest.raises(HttpCancelled):
            StdlibTransport().send(
                HttpRequest("GET", f"{server.url}/"),
                timeouts=FAST,
                deadline=deadline(),
                cancel=cancel,
            )
        assert server.requests == []
    finally:
        server.close()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_connection_refused_is_a_non_transient_network_error() -> None:
    with pytest.raises(HttpNetworkError) as raised:
        StdlibTransport().send(
            HttpRequest("GET", f"http://127.0.0.1:{free_port()}/"),
            timeouts=FAST,
            deadline=deadline(),
            cancel=None,
        )
    assert not raised.value.transient


def test_dropped_connection_is_transient() -> None:
    server = serve(lambda _request: Reply(drop=True))
    try:
        with pytest.raises(HttpNetworkError) as raised:
            StdlibTransport().send(
                HttpRequest("POST", f"{server.url}/", body=b"{}"),
                timeouts=FAST,
                deadline=deadline(),
                cancel=None,
            )
        assert raised.value.transient  # chwilowy reset – wolno ponowić
    finally:
        server.close()


def test_response_size_is_limited() -> None:
    server = serve(lambda request: Reply(body=b"x" * 5000, chunked=request.path == "/chunked"))
    try:
        transport = StdlibTransport(max_response_bytes=1000)
        for path in ("/length", "/chunked"):
            with pytest.raises(HttpResponseTooLarge):
                transport.send(
                    HttpRequest("GET", f"{server.url}{path}"),
                    timeouts=FAST,
                    deadline=deadline(),
                    cancel=None,
                )
    finally:
        server.close()


def test_plain_http_is_allowed_only_for_loopback() -> None:
    with pytest.raises(HttpNetworkError, match="insecure-url"):
        StdlibTransport().send(
            HttpRequest("GET", "http://example.com/"),
            timeouts=FAST,
            deadline=deadline(),
            cancel=None,
        )
    assert check_base_url("https://api.deepseek.com/") == "https://api.deepseek.com"
    assert check_base_url("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080/v1"
    for bad in (
        "http://api.deepseek.com",
        "ftp://example.com",
        "https://user:haslo@example.com",
        "https://example.com/?key=1",
        "https://",
    ):
        with pytest.raises(ValueError):
            check_base_url(bad)


# --- TLS ------------------------------------------------------------------------------------


tls_available = pytest.mark.skipif(
    not (SERVER_CERT.exists() and CA_CERT.exists()),
    reason="brak testowych certyfikatów biblioteki standardowej",
)


def tls_intercepted(port: int) -> bool:
    """Czy certyfikat lokalnego serwera podmienia pośrednik (np. skaner HTTPS antywirusa)."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with (
        socket.create_connection(("127.0.0.1", port), timeout=5) as raw,
        context.wrap_socket(raw, server_hostname="localhost") as tls,
    ):
        der = tls.getpeercert(binary_form=True) or b""
    pem = SERVER_CERT.read_text(encoding="ascii")
    certificate = pem[pem.index("-----BEGIN CERTIFICATE-----") :]
    return der != ssl.PEM_cert_to_DER_cert(certificate)


@tls_available
def test_tls_rejects_untrusted_certificate() -> None:
    server = serve(echo, tls=True)
    try:
        with pytest.raises(HttpNetworkError) as raised:  # certyfikat spoza zaufanych CA
            StdlibTransport().send(
                HttpRequest("GET", f"{server.url}/"),
                timeouts=FAST,
                deadline=deadline(),
                cancel=None,
            )
        assert raised.value.reason.startswith("TLS") and not raised.value.transient
    finally:
        server.close()


@tls_available
def test_tls_request_verifies_certificate_and_hostname() -> None:
    server = serve(echo, tls=True)
    try:
        if tls_intercepted(server.port):
            pytest.skip("TLS na 127.0.0.1 przechwytuje skaner HTTPS (np. antywirus)")
        trusted = StdlibTransport(ssl_context=ssl.create_default_context(cafile=str(CA_CERT)))
        response = trusted.send(
            HttpRequest("POST", f"{server.url}/tls", body=b"{}"),
            timeouts=FAST,
            deadline=deadline(),
            cancel=None,
        )
        assert response.status == 200 and response.json()["path"] == "/tls"
    finally:
        server.close()


def silent_tcp_server() -> tuple[socket.socket, threading.Thread, list[socket.socket]]:
    """Serwer TCP, który przyjmuje połączenie i milczy (uzgadnianie TLS nigdy się nie kończy)."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    accepted: list[socket.socket] = []

    def accept() -> None:
        try:
            connection, _address = listener.accept()
            accepted.append(connection)
        except OSError:
            pass

    thread = threading.Thread(target=accept)
    thread.start()
    return listener, thread, accepted


def test_tls_handshake_respects_connect_timeout_and_cancel() -> None:
    for cancel_after in (None, 0.2):
        listener, thread, accepted = silent_tcp_server()
        cancel = CancelToken()
        timer = threading.Timer(cancel_after, cancel.cancel) if cancel_after else None
        port = listener.getsockname()[1]
        try:
            if timer is not None:
                timer.start()
            started = time.monotonic()
            expected = HttpCancelled if cancel_after else HttpTimeout
            with pytest.raises(expected):
                StdlibTransport().send(
                    HttpRequest("GET", f"https://127.0.0.1:{port}/"),
                    timeouts=AITimeouts(connect_s=0.5, read_s=5, total_s=10),
                    deadline=deadline(),
                    cancel=cancel,
                )
            assert time.monotonic() - started < 2
        finally:
            if timer is not None:
                timer.join()
            listener.close()
            thread.join(5)
            for connection in accepted:
                connection.close()


def handshake_floor(context: ssl.SSLContext) -> ssl.TLSVersion:
    """Podnosi dolną granicę TLS przez prawdziwe wywołanie ``_handshake`` na milczącym gnieździe."""
    left, right = socket.socketpair()
    now = time.monotonic()
    try:
        with pytest.raises(Exception):  # noqa: B017, PT011 - oczekiwany błąd limitu czasu
            StdlibTransport._handshake(left, "localhost", context, now + 0.3, now + 0.3, None)
    finally:
        left.close()
        right.close()
    return context.minimum_version


def test_default_tls_context_verifies_certificates() -> None:
    """Klucze API nie mogą pójść do serwera bez sprawdzonego certyfikatu i nazwy hosta."""
    context = StdlibTransport()._context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_handshake_requires_tls_1_2_for_default_and_injected_contexts() -> None:
    assert handshake_floor(StdlibTransport()._context()) >= ssl.TLSVersion.TLSv1_2
    weak = ssl.create_default_context()
    weak.minimum_version = ssl.TLSVersion.TLSv1
    assert handshake_floor(weak) == ssl.TLSVersion.TLSv1_2


def test_handshake_never_lowers_a_stricter_minimum_version() -> None:
    strict = ssl.create_default_context()
    strict.minimum_version = ssl.TLSVersion.TLSv1_3
    assert handshake_floor(strict) == ssl.TLSVersion.TLSv1_3
