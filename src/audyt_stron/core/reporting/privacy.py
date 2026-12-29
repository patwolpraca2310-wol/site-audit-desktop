"""Ochrona prywatności raportu: sekrety i lokalne ścieżki nie trafiają do dokumentu klienta.

Wszystkie teksty pochodzące ze snapshotu (adresy, tytuły, opisy, dowody) przechodzą przez
``Sanitizer`` w jednym miejscu – podczas budowania ``ReportDocument``. Usuwane są:

* znane sekrety przekazane jawnie (np. klucz PageSpeed z bieżącej sesji lub zmiennej
  środowiskowej),
* wartości nagłówków ``Authorization``, ``Cookie``, ``Set-Cookie`` i kluczy API oraz tokeny
  ``Bearer``/``Basic``,
* wartości parametrów adresów o nazwach typowych dla sekretów (``key``, ``token``, ``session``…),
* katalogi lokalnych ścieżek (``C:\\Users\\…``, ``/home/…``, ``file:///…``) – zostaje nazwa pliku,
* dane logowania w adresach (``https://użytkownik:hasło@host`` → ``https://host``) – także w
  starszych zapisach historii sprzed wersji 2.8.0.

Escapowanie HTML jest osobną warstwą (renderer HTML); tutaj chronimy treść, nie składnię.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from audyt_stron.core.net.security import redact_credentials

REDACTED = "[ukryto]"

_SECRET_PARAMS = (
    "api[_-]?key|apikey|key|token|access[_-]?token|refresh[_-]?token|id[_-]?token|auth|"
    "authorization|password|passwd|pwd|secret|client[_-]?secret|signature|sig|session|"
    "session[_-]?id|sessid|sid|jsessionid|phpsessid|code"
)
_QUERY_SECRET = re.compile(rf"(?i)([?&;](?:{_SECRET_PARAMS})=)[^&#;\s\"'<>]*")
#: Nagłówki z jednym sekretem: ukrywana jest wartość (z ewentualnym schematem Bearer/Basic).
_HEADER_SECRET = re.compile(
    r"(?i)\b((?:proxy-)?authorization|x-api-key|x-goog-api-key|x-auth-token|api-key)"
    r"(\s*[:=]\s*)(?:(?:bearer|basic|digest|token)\s+)?[^\s;,\"'<>]+"
)
#: Ciasteczka mają wiele par nazwa=wartość – ukrywamy całą wartość do końca linii lub cudzysłowu.
_COOKIE_SECRET = re.compile(r"(?im)\b(cookie|set-cookie)(\s*[:=]\s*)[^\r\n\"'<>]*")
_TOKEN_SECRET = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}")
_GOOGLE_KEY = re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")
#: Klucze w stylu „sk-…” (m.in. DeepSeek) – ukrywane także wtedy, gdy nie podano ich jawnie.
_SK_KEY = re.compile(r"\bsk-[0-9A-Za-z_\-]{16,}")
_FILE_URL = re.compile(r"(?i)\bfile:/{2,3}(?:[^\s\"'<>]*/)?([^/\s\"'<>]*)")
_WINDOWS_PATH = re.compile(r"(?i)\b[a-z]:[\\/](?:[^\\/:*?\"<>|\r\n]+[\\/])+")
_UNC_PATH = re.compile(r"\\\\[^\\/\s\"'<>]+\\(?:[^\\/:*?\"<>|\r\n]+\\)+")
_POSIX_HOME = re.compile(r"(?<![\w.:/])/(?:home|Users|root)/(?:[^/\s\"'<>]+/)*")


class Sanitizer:
    """Usuwa sekrety i lokalne ścieżki z tekstów raportu (deterministycznie)."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Najdłuższe najpierw – krótszy sekret nie może „przeciąć” dłuższego.
        self._secrets = tuple(
            sorted({item for item in secrets if item and len(item) >= 6}, key=len, reverse=True)
        )

    def text(self, value: object) -> str:
        text = "" if value is None else str(value)
        if not text:
            return text
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        text = redact_credentials(text)  # wersja 2.8.0 – także w starszych zapisach
        text = _HEADER_SECRET.sub(lambda match: match.group(1) + match.group(2) + REDACTED, text)
        text = _COOKIE_SECRET.sub(lambda match: match.group(1) + match.group(2) + REDACTED, text)
        text = _TOKEN_SECRET.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
        text = _GOOGLE_KEY.sub(REDACTED, text)
        text = _SK_KEY.sub(REDACTED, text)
        text = _QUERY_SECRET.sub(lambda match: match.group(1) + REDACTED, text)
        text = _FILE_URL.sub(lambda match: "…/" + match.group(1), text)
        text = _WINDOWS_PATH.sub("…\\\\", text)
        text = _UNC_PATH.sub("…\\\\", text)
        return _POSIX_HOME.sub("…/", text)

    def texts(self, values: Iterable[object]) -> tuple[str, ...]:
        return tuple(self.text(value) for value in values)
