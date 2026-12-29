"""Lokalny serwer HTTP do testów (127.0.0.1, losowy port) z kontrolowanymi odpowiedziami.

``keep_alive=True`` włącza HTTP/1.1 z połączeniami trwałymi – potrzebne w testach Chromium
i Lighthouse: w HTTP/1.0 serwer zamyka połączenie od razu po odpowiedzi, a Chromium w Windows
dostaje wtedy czasem ``ERR_CONNECTION_RESET`` i wczytuje zasób dopiero po ok. 19 s.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

Handler = Callable[[BaseHTTPRequestHandler], None]

#: Duże odpowiedzi serwer wysyła porcjami z krótką przerwą. Na komputerze z Windows, na którym
#: ruch loopback przechodzi przez sterownik filtrujący (tu: oprogramowanie antywirusowe), odpowiedź
#: wysłana jednym strumieniem i od razu zamknięta traci ostatnie ok. 4 KB, a klient czeka ok. 19 s
#: na ponowienia TCP i dostaje reset (ConnectionResetError). Dotyczyło to odpowiedzi powyżej ok.
#: 64 KB: surowe gniazda, Node, curl i Python zachowują się tak samo, a wysyłka porcjami po 8 KB z
#: przerwą 1 ms dała 0 błędów w 60 próbach. To obejście infrastruktury testowej; testowany kod
#: (klient PageSpeed) jest bez zmian, a asercje bez zmian.
PACED_FROM_BYTES = 32 * 1024
PACED_CHUNK_BYTES = 8 * 1024
PACED_PAUSE_S = 0.001


@dataclass
class Response:
    body: bytes | str = b""
    status: int = 200
    headers: Mapping[str, str] = field(
        default_factory=lambda: {"Content-Type": "text/html; charset=utf-8"}
    )


def html_page(title: str, body: str = "", links: tuple[str, ...] = ()) -> Response:
    anchors = "".join(f'<a href="{href}">Link {index}</a>' for index, href in enumerate(links))
    return Response(
        f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>{title}</title>'
        f"</head><body><main><h1>{title}</h1><p>{body or 'Treść strony testowej. ' * 20}</p>"
        f"<nav>{anchors}</nav></main></body></html>"
    )


def redirect(location: str, status: int = 302) -> Response:
    return Response(b"", status, {"Location": location})


def delayed(response: Response, seconds: float) -> Handler:
    """Odpowiedź wysyłana z opóźnieniem (wolny serwer) – zgodna z HTTP/1.0 i 1.1."""

    def handler(request: BaseHTTPRequestHandler) -> None:
        time.sleep(seconds)
        send(request, response)

    return handler


def send(request: BaseHTTPRequestHandler, route: Response) -> None:
    body = route.body.encode("utf-8") if isinstance(route.body, str) else route.body
    request.send_response(route.status)
    for name, value in route.headers.items():
        request.send_header(name, value)
    if "Content-Length" not in route.headers:
        request.send_header("Content-Length", str(len(body)))
    request.end_headers()
    if len(body) < PACED_FROM_BYTES:
        request.wfile.write(body)
        return
    for start in range(0, len(body), PACED_CHUNK_BYTES):
        request.wfile.write(body[start : start + PACED_CHUNK_BYTES])
        request.wfile.flush()
        time.sleep(PACED_PAUSE_S)


class _QuietServer(ThreadingHTTPServer):
    #: Domyślna kolejka oczekujących połączeń (5) przepełnia się, gdy przeglądarka otwiera wiele
    #: równoległych połączeń (zasoby strony przez proxy bez keep-alive); Windows zrywa wtedy
    #: połączenia lub zatrzymuje je na ok. 19 s (ponowienia TCP).
    request_queue_size = 128

    def handle_error(self, request: object, client_address: object) -> None:
        # Klient zrywa połączenie w testach limitu czasu, rozmiaru i anulowania – to zamierzone.
        return


class LocalSite:
    def __init__(
        self, routes: Mapping[str, Response | Handler], *, keep_alive: bool = False
    ) -> None:
        self.routes = dict(routes)
        self.requests: list[str] = []
        site = self

        class RequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1" if keep_alive else "HTTP/1.0"

            def do_GET(self) -> None:  # noqa: N802 (nazwa wymagana przez http.server)
                site.requests.append(self.path)
                route = site.routes.get(self.path) or site.routes.get(urlsplit(self.path).path)
                if route is None:
                    route = Response("<html><body>Nie znaleziono</body></html>", 404)
                if callable(route):
                    route(self)
                    return
                send(self, route)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self.server = _QuietServer(("127.0.0.1", 0), RequestHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def url(self, path: str) -> str:
        return f"{self.base}{path}"

    def __enter__(self) -> LocalSite:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
