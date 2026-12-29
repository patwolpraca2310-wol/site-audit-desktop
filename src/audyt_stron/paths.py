"""Ścieżki do zasobów aplikacji oraz do katalogu danych użytkownika.

Zasoby są wyszukiwane względem katalogu pakietu, więc ścieżki działają zarówno przy
uruchomieniu ze źródeł, jak i w wydaniu Windows (PyInstaller odtwarza ten sam układ katalogów –
``resources`` jest dołączony jako ``audyt_stron/resources``).

Etap 26 – wydanie Windows (PyInstaller, tryb katalogowy): ``bundle_dir()`` to katalog z plikami
programu (``_internal`` obok ``Audytowanie Stron.exe``), w którym leżą też narzędzia pomiarów
(``tools/node`` – Lighthouse) i przeglądarki Playwright (``ms-playwright``). Przy uruchomieniu ze
źródeł ``bundle_dir()`` to katalog projektu. Dane użytkownika (historia, ustawienia, dziennik)
zawsze trafiają do profilu użytkownika, nigdy do katalogu programu.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from audyt_stron.config import APP_ID

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
RESOURCES_DIR = PACKAGE_DIR / "resources"
ICONS_DIR = RESOURCES_DIR / "icons"
#: Wektorowe ikony interfejsu (SVG z obrysem ``currentColor``, kolorowane przy rysowaniu).
UI_ICONS_DIR = ICONS_DIR / "ui"

#: Rozmiary ikon PNG, z których Qt składa ikonę okna (pasek tytułu, pasek zadań, Alt+Tab).
APP_ICON_PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)

#: Wielorozmiarowa ikona Windows – do osadzenia w pliku EXE i do skrótu na pulpicie.
APP_ICON_ICO = ICONS_DIR / "app.ico"
#: Rozmiary zapisane w app.ico: widoki Eksploratora i pulpitu przy skalowaniu 100–200%.
APP_ICON_ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 72, 96, 128, 256)

#: Katalog przeglądarek Playwright dołączonych do wydania Windows (w ``bundle_dir()``).
BUNDLED_BROWSERS_DIRNAME = "ms-playwright"
BROWSERS_ENV = "PLAYWRIGHT_BROWSERS_PATH"


def app_icon_png_path(size: int) -> Path:
    """Zwraca ścieżkę ikony PNG o podanym rozmiarze (w pikselach)."""
    return ICONS_DIR / f"app_{size}.png"


def is_frozen() -> bool:
    """``True`` w wydaniu Windows (PyInstaller), ``False`` przy uruchomieniu ze źródeł."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Katalog plików programu: ``_internal`` wydania Windows albo katalog projektu."""
    bundle = getattr(sys, "_MEIPASS", None)
    if is_frozen() and isinstance(bundle, str):
        return Path(bundle)
    return PACKAGE_DIR.parents[1]


def bundled_browsers_dir() -> Path:
    base = bundle_dir() if is_frozen() else bundle_dir() / "tools"
    return base / BUNDLED_BROWSERS_DIRNAME


def configure_bundled_runtime() -> None:
    """Wydanie Windows: przeglądarki z katalogu programu dla Playwright, Lighthouse i PDF.

    Ustawia ``PLAYWRIGHT_BROWSERS_PATH`` dla lokalnych przeglądarek, tylko gdy katalog istnieje i
    wtedy, gdy użytkownik nie wskazał własnych przeglądarek. Nic nie jest pobierane.
    """
    if os.environ.get(BROWSERS_ENV):
        return
    browsers = bundled_browsers_dir()
    if browsers.is_dir():
        os.environ[BROWSERS_ENV] = str(browsers)
        log.info("Przeglądarki dołączone do programu: %s", browsers)
    elif is_frozen():
        log.warning("Brak katalogu przeglądarek w wydaniu programu: %s", browsers)


def user_data_dir() -> Path:
    """Katalog danych użytkownika; w Windows: %LOCALAPPDATA%\\AudytowanieStronPublic."""
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / APP_ID


def settings_file_path() -> Path:
    return user_data_dir() / "settings.ini"


def log_file_path() -> Path:
    return user_data_dir() / "logs" / "app.log"
