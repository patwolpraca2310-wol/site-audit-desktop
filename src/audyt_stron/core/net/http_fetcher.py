"""Lekki fetcher HTTP (biblioteka standardowa) z pełną kontrolą przekierowań i limitów."""

from __future__ import annotations

import errno
import http.client
import logging
import socket
import ssl
import time
import zlib
from urllib.parse import urljoin, urlsplit

from audyt_stron.core.audit.models import Redirect
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
)
from audyt_stron.core.net.security import (
    CREDENTIALS_MESSAGE,
    BlockedUrlError,
    check_url_allowed,
    has_credentials,
    resolve_allowed,
)

log = logging.getLogger(__name__)

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CHUNK = 64 * 1024
_NO_NETWORK_ERRNOS = frozenset(
    {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, 10050, 10051, 10065}
)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Łączy się z wcześniej sprawdzonym adresem IP, zachowując nazwę hosta w nagłówku."""

    def __init__(self, host: str, port: int, address: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((self._address, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self, host: str, port: int, address: str, timeout: float, context: ssl.SSLContext
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._address = address
        self._ssl_context = context

    def connect(self) -> None:
        raw = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._ssl_context.wrap_socket(raw, server_hostname=self.host)


class HTTPFetcher:
    def __init__(self, options: FetchOptions | None = None) -> None:
        self.options = options or FetchOptions()
        self._ssl_context = ssl.create_default_context()

    def fetch(
        self,
        url: str,
        cancel: CancelToken | None = None,
        *,
        max_bytes: int | None = None,
    ) -> FetchResult:
        """Pobiera adres, podążając za przekierowaniami. Kody HTTP ≥ 400 nie są wyjątkiem –
        o ich znaczeniu decyduje wywołujący."""
        started = time.monotonic()
        limit = max_bytes or self.options.max_bytes
        current = url
        seen = {current}
        redirects: list[Redirect] = []
        for _ in range(self.options.max_redirects + 1):
            if cancel:
                cancel.raise_if_cancelled()
            status, reason, headers, body = self._request(current, limit, started, cancel)
            location = headers.get("location")
            if status in REDIRECT_STATUSES and location:
                target = urljoin(current, location.strip())
                if has_credentials(urlsplit(target)):
                    # Wersja 2.8.0: login i hasło z przekierowania nie trafiają do dziennika,
                    # łańcucha przekierowań ani do kolejnego żądania.
                    log.info("Przekierowanie %s: %s -> adres z danymi logowania", status, current)
                    raise FetchError(FetchErrorKind.BLOCKED, CREDENTIALS_MESSAGE, url=url)
                redirects.append(Redirect(current, status, target))
                log.info("Przekierowanie %s: %s -> %s", status, current, target)
                if target in seen:
                    raise FetchError(
                        FetchErrorKind.REDIRECT_LOOP,
                        "Strona przekierowuje w pętli (adresy wskazują na siebie nawzajem).",
                        url=url,
                    )
                seen.add(target)
                current = target
                continue
            return FetchResult(
                requested_url=url,
                final_url=current,
                status=status,
                reason=reason,
                headers=headers,
                body=body,
                elapsed_ms=round((time.monotonic() - started) * 1000),
                method=FetchMethod.HTTP,
                redirects=tuple(redirects),
            )
        raise FetchError(
            FetchErrorKind.TOO_MANY_REDIRECTS,
            f"Zbyt wiele przekierowań (ponad {self.options.max_redirects}).",
            url=url,
        )

    # --- pojedyncze żądanie -------------------------------------------------------------------

    def _request(
        self, url: str, limit: int, started: float, cancel: CancelToken | None
    ) -> tuple[int, str, dict[str, str], bytes]:
        try:
            parts = check_url_allowed(url, self.options.policy)
        except BlockedUrlError as error:
            raise FetchError(FetchErrorKind.BLOCKED, str(error), url=url) from None
        host = parts.hostname or ""
        try:
            port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        except ValueError:
            raise FetchError(
                FetchErrorKind.INVALID_URL, "Adres zawiera niepoprawny numer portu.", url=url
            ) from None
        path = parts.path or "/"
        if parts.query:
            path += f"?{parts.query}"
        connection: http.client.HTTPConnection | None = None
        try:
            addresses = resolve_allowed(host, port, self.options.policy)
            connection = self._connect(parts.scheme.lower(), host, port, addresses[0])
            connection.request("GET", path, headers=self._headers())
            response = connection.getresponse()
            headers: dict[str, str] = {}
            for name, value in response.getheaders():  # powtórzone nagłówki łączymy przecinkiem
                key = name.lower()
                headers[key] = f"{headers[key]}, {value}" if key in headers else value
            if response.status in REDIRECT_STATUSES:
                return response.status, response.reason, headers, b""
            body = self._read_body(response, headers, limit, started, cancel, url)
            return response.status, response.reason, headers, body
        except (FetchError, AuditCancelled):
            raise  # anulowanie to nie błąd sieci – przechodzi dalej bez zapisu w dzienniku
        except BlockedUrlError as error:
            raise FetchError(FetchErrorKind.BLOCKED, str(error), url=url) from None
        except Exception as error:
            raise self._translate(error, url, host) from None
        finally:
            if connection is not None:
                connection.close()

    def _connect(
        self, scheme: str, host: str, port: int, address: str
    ) -> http.client.HTTPConnection:
        timeout = self.options.timeout_s
        if scheme == "https":
            return _PinnedHTTPSConnection(host, port, address, timeout, self._ssl_context)
        return _PinnedHTTPConnection(host, port, address, timeout)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.options.user_agent,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
            "Accept-Language": "pl,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "close",
        }

    def _read_body(
        self,
        response: http.client.HTTPResponse,
        headers: dict[str, str],
        limit: int,
        started: float,
        cancel: CancelToken | None,
        url: str,
    ) -> bytes:
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            raise self._too_large(url, limit)
        encoding = headers.get("content-encoding", "").lower()
        decompressor = None
        if encoding in ("gzip", "x-gzip"):
            decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            decompressor = zlib.decompressobj()
        chunks: list[bytes] = []
        size = 0
        while True:
            if cancel:
                cancel.raise_if_cancelled()
            if time.monotonic() - started > self.options.timeout_s * 2:
                raise FetchError(FetchErrorKind.TIMEOUT, self._timeout_message(), url=url)
            chunk = response.read(_CHUNK)
            if not chunk:
                break
            if decompressor is not None:
                chunk = decompressor.decompress(chunk, limit + 1 - size)
            size += len(chunk)
            if size > limit:
                raise self._too_large(url, limit)
            chunks.append(chunk)
        return b"".join(chunks)

    def _too_large(self, url: str, limit: int) -> FetchError:
        return FetchError(
            FetchErrorKind.TOO_LARGE,
            f"Dokument jest zbyt duży (limit {limit // (1024 * 1024)} MB).",
            url=url,
        )

    def _timeout_message(self) -> str:
        return (
            f"Serwer nie odpowiedział w ciągu {self.options.timeout_s:g} s. Spróbuj ponownie "
            "albo zwiększ limit czasu."
        )

    def _translate(self, error: Exception, url: str, host: str) -> FetchError:
        """Zamienia wyjątek sieciowy na zrozumiały komunikat (szczegóły trafiają do dziennika)."""
        log.warning("Błąd pobierania %s: %r", url, error)
        if isinstance(error, socket.gaierror):
            return FetchError(
                FetchErrorKind.DNS,
                f"Nie można odnaleźć serwera „{host}”. Sprawdź adres i połączenie z internetem.",
                url=url,
            )
        if isinstance(error, ssl.SSLCertVerificationError):
            return FetchError(
                FetchErrorKind.CERTIFICATE,
                "Certyfikat bezpieczeństwa strony jest nieprawidłowy (np. wygasł albo nie pasuje "
                "do adresu). Połączenie przerwano.",
                url=url,
            )
        if isinstance(error, ssl.SSLError):
            return FetchError(
                FetchErrorKind.SSL,
                "Nie udało się nawiązać bezpiecznego połączenia (błąd SSL/TLS).",
                url=url,
            )
        if isinstance(error, TimeoutError | socket.timeout):
            return FetchError(FetchErrorKind.TIMEOUT, self._timeout_message(), url=url)
        if isinstance(error, ConnectionRefusedError):
            return FetchError(
                FetchErrorKind.CONNECTION_REFUSED,
                f"Serwer {host} odrzucił połączenie (usługa może nie działać).",
                url=url,
            )
        if isinstance(error, OSError) and error.errno in _NO_NETWORK_ERRNOS:
            return FetchError(
                FetchErrorKind.NO_NETWORK,
                "Brak połączenia z siecią. Sprawdź połączenie z internetem.",
                url=url,
            )
        if isinstance(error, http.client.HTTPException):
            return FetchError(
                FetchErrorKind.PROTOCOL, "Serwer zwrócił niepoprawną odpowiedź HTTP.", url=url
            )
        log.warning("Szczegóły błędu pobierania %s", url, exc_info=error)
        if isinstance(error, OSError):
            return FetchError(
                FetchErrorKind.CONNECTION,
                f"Połączenie z serwerem {host} zostało przerwane.",
                url=url,
            )
        return FetchError(FetchErrorKind.CONNECTION, "Nie udało się pobrać strony.", url=url)
