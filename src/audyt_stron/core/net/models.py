"""Modele pobierania dokumentów: ustawienia, wynik i błędy z komunikatami dla użytkownika."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from audyt_stron import __version__
from audyt_stron.core.audit.models import Redirect, Subresource
from audyt_stron.core.net.security import NetworkPolicy

USER_AGENT = (
    f"AudytowanieStron/{__version__} (+desktop; audyt stron) "
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
)


class FetchMethod(Enum):
    HTTP = "HTTP"
    BROWSER = "Przeglądarka (JavaScript)"


class FetchErrorKind(Enum):
    INVALID_URL = "invalid_url"
    BLOCKED = "blocked"
    NO_NETWORK = "no_network"
    DNS = "dns"
    CONNECTION_REFUSED = "connection_refused"
    CONNECTION = "connection"
    TIMEOUT = "timeout"
    SSL = "ssl"
    CERTIFICATE = "certificate"
    REDIRECT_LOOP = "redirect_loop"
    TOO_MANY_REDIRECTS = "too_many_redirects"
    HTTP_STATUS = "http_status"
    CONTENT_TYPE = "content_type"
    EMPTY = "empty"
    TOO_LARGE = "too_large"
    PROTOCOL = "protocol"
    BROWSER_UNAVAILABLE = "browser_unavailable"
    BROWSER = "browser"


class FetchError(Exception):
    """Błąd pobierania z komunikatem gotowym do pokazania użytkownikowi."""

    def __init__(
        self, kind: FetchErrorKind, message: str, *, url: str = "", status: int | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.url = url
        self.status = status


@dataclass(frozen=True)
class FetchOptions:
    timeout_s: float = 15.0
    max_bytes: int = 5 * 1024 * 1024
    max_redirects: int = 8
    user_agent: str = USER_AGENT
    policy: NetworkPolicy = field(default_factory=NetworkPolicy)


@dataclass(frozen=True)
class FetchResult:
    requested_url: str
    final_url: str
    status: int
    reason: str
    headers: Mapping[str, str]
    body: bytes
    elapsed_ms: int
    method: FetchMethod = FetchMethod.HTTP
    redirects: tuple[Redirect, ...] = ()
    subresources: tuple[Subresource, ...] = ()  # tylko BrowserFetcher: zasoby wczytane w DOM

    @property
    def content_type(self) -> str:
        """Typ MIME bez parametrów, np. ``text/html``."""
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def charset(self) -> str | None:
        for part in self.headers.get("content-type", "").split(";")[1:]:
            name, _, value = part.strip().partition("=")
            if name.lower() == "charset" and value:
                return value.strip().strip("\"'")
        return None


HTTP_STATUS_MESSAGES = {
    400: "Serwer odrzucił żądanie jako niepoprawne (HTTP 400).",
    401: "Strona wymaga zalogowania (HTTP 401).",
    403: "Serwer odmówił dostępu do strony (HTTP 403). Strona może blokować automatyczne "
    "narzędzia.",
    404: "Nie znaleziono strony pod tym adresem (HTTP 404).",
    410: "Strona została trwale usunięta (HTTP 410).",
    429: "Serwer ogranicza liczbę zapytań (HTTP 429). Spróbuj ponownie za kilka minut.",
    500: "Wewnętrzny błąd serwera (HTTP 500).",
    502: "Błąd bramy serwera (HTTP 502) – serwer pośredniczący nie otrzymał odpowiedzi.",
    503: "Serwis jest chwilowo niedostępny (HTTP 503), np. z powodu przerwy technicznej.",
    504: "Przekroczono czas odpowiedzi bramy serwera (HTTP 504).",
}


def http_status_message(status: int) -> str:
    if status in HTTP_STATUS_MESSAGES:
        return HTTP_STATUS_MESSAGES[status]
    if status >= 500:
        return f"Błąd serwera (HTTP {status})."
    return f"Serwer zwrócił kod HTTP {status}."
