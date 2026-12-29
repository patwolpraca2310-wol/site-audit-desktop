"""Konfiguracja logowania: plik w katalogu danych użytkownika oraz konsola (jeśli istnieje)."""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from audyt_stron.core.net.security import redact_credentials
from audyt_stron.paths import bundle_dir, user_data_dir

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"

#: Katalog użytkownika w dowolnym zapisie: ``C:\Users\jan``, ``C:/Users/jan``, ``C:\\Users\\jan``
#: (tak widać ścieżki w ``repr``), także w adresach ``file:///C:/Users/jan``. Bez rozróżniania
#: wielkości liter; nazwa konta jest zastępowana, reszta ścieżki zostaje (przydatna w diagnostyce).
_WINDOWS_PROFILE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}[^\\/\s\"'<>|:*?]+", re.IGNORECASE
)
#: Katalogi domowe systemów uniksowych (``/home/jan``, ``/Users/jan``); adresy internetowe
#: (``https://host/home/jan``) nie są ruszane dzięki wykluczeniu znaków przed ukośnikiem.
_POSIX_HOME = re.compile(r"(?<![\w.:/\-])/(?:home|Users)/[^/\s\"'<>:]+")
_PROFILE_LABEL = "%USERPROFILE%"
_HOME_LABEL = "~"
_PATH_SEPARATORS = re.compile(r"[\\/]+")


def _literal_path(path: str, label: str) -> tuple[re.Pattern[str], str] | None:
    """Wzorzec dokładnej ścieżki (oba rodzaje ukośników, pojedyncze i podwójne, bez rozróżniania
    wielkości liter) zastępowanej etykietą; ``None`` dla ścieżki pustej lub zbyt krótkiej."""
    parts = [part for part in _PATH_SEPARATORS.split(path.strip()) if part]
    if len(parts) < 2:
        return None
    body = r"[\\/]{1,2}".join(re.escape(part) for part in parts)
    prefix = r"(?<![A-Za-z0-9])" if re.match(r"[A-Za-z]:$", parts[0]) else r"(?<![\w.:\-])/"
    return re.compile(prefix + body + r"(?![\w\-]|\.\w)", re.IGNORECASE), label


def private_path_rules() -> list[tuple[re.Pattern[str], str]]:
    """Reguły zastępowania znanych katalogów, od najdłuższego: katalog programu, dane programu,
    profil i katalogi tymczasowe użytkownika. Obliczane przy każdym wywołaniu, bo zmienne
    środowiskowe mogą się zmienić po starcie (testy, instalacje przenośne)."""
    candidates: list[tuple[str, str]] = [
        (str(bundle_dir()), "<katalog programu>"),
        (str(user_data_dir()), "%LOCALAPPDATA%\\AudytowanieStronPublic"),
    ]
    for name in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "USERPROFILE", "HOME"):
        value = os.environ.get(name)
        if value:
            candidates.append((value, f"%{name}%"))
    candidates.append((str(Path.home()), _PROFILE_LABEL))
    rules = []
    for path, label in sorted(candidates, key=lambda item: len(item[0]), reverse=True):
        rule = _literal_path(path, label)
        if rule is not None:
            rules.append(rule)
    return rules


def redact_private_paths(text: str) -> str:
    """Zastępuje prywatne ścieżki systemowe (nazwa konta, katalog profilu i projektu) etykietami,
    np. ``C:\\Users\\jan\\AppData\\Local\\x`` → ``%LOCALAPPDATA%\\x``. Dziennik, który
    użytkownik może wysłać w zgłoszeniu błędu, nie zdradza nazwy konta ani układu dysku."""
    if not text:
        return text
    for pattern, label in private_path_rules():
        text = pattern.sub(lambda _match, label=label: label, text)
    text = _WINDOWS_PROFILE.sub(lambda _match: _PROFILE_LABEL, text)
    return _POSIX_HOME.sub(lambda _match: _HOME_LABEL, text)


class RedactingFormatter(logging.Formatter):
    """Wersja 2.8.0: dane logowania z adresów (``https://jan:hasło@host``) nie trafiają do
    dziennika – także z komunikatów bibliotek i opisów wyjątków. Prywatne ścieżki systemowe (nazwa
    konta, katalog profilu i projektu) są zastępowane etykietami, także w śladach wyjątków."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_private_paths(redact_credentials(super().format(record)))


def configure_logging(log_file: Path, level: int = logging.INFO) -> None:
    """Kieruje logi do pliku z rotacją (3 × 1 MB) oraz na konsolę."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"),
    ]
    # W trybie okienkowym (pythonw.exe, EXE bez konsoli) sys.stderr ma wartość None.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    formatter = RedactingFormatter(LOG_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=handlers, force=True)
