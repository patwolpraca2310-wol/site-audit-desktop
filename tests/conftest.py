"""Wspólne fikstury testów."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QMessageLogContext, QSettings, QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication
from tests.ai_analysis_fakes import MemoryCredentialStore
from tests.netguard import NetworkGuard, network_allowed

from audyt_stron.app import create_application
from audyt_stron.core.ai import credentials as credentials_module
from audyt_stron.ui.main_window import MainWindow


@pytest.fixture(autouse=True, scope="session")
def isolated_profile(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Cała sesja testów pracuje na tymczasowym profilu: ``%LOCALAPPDATA%`` i ``%APPDATA%``.

    Dzięki temu żaden test nie zapisze ustawień, historii ani dziennika w prawdziwych danych
    użytkownika (``%LOCALAPPDATA%\\AudytowanieStronPublic``), nawet gdy zapomni o własnym
    przekierowaniu. Katalog przeglądarek Playwright zostaje wskazany jawnie, żeby przekierowanie
    nie ukryło już zainstalowanego Chromium.
    """
    profile = tmp_path_factory.mktemp("profile")
    names = ("LOCALAPPDATA", "APPDATA")
    saved = {name: os.environ.get(name) for name in names}
    real_browsers = Path(saved["LOCALAPPDATA"] or "") / "ms-playwright"
    if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ and real_browsers.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(real_browsers)
    for name in names:
        folder = profile / name.lower()
        folder.mkdir()
        os.environ[name] = str(folder)
    try:
        yield profile
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@pytest.fixture(autouse=True)
def credential_store(monkeypatch: pytest.MonkeyPatch) -> MemoryCredentialStore:
    """Etap 22: testy nigdy nie dotykają prawdziwego Windows Credential Manager.

    Domyślny magazyn kluczy aplikacji jest w każdym teście pustym magazynem w pamięci – bez
    kluczy analiza AI kończy się statusem „Nie skonfigurowano” bez żadnego zapytania sieciowego.
    """
    store = MemoryCredentialStore()
    monkeypatch.setattr(credentials_module, "default_credential_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def no_real_network(request: pytest.FixtureRequest) -> Iterator[NetworkGuard | None]:
    """Testy nie łączą się z rzeczywistymi stronami: tylko loopback (zob. ``tests/netguard.py``).

    Wyjątek zgłoszony w miejscu próby bywa połykany przez testowany kod (np. jako „błąd sieci”),
    dlatego fikstura po teście sprawdza także listę prób i zawodzi, jeśli jakakolwiek była.
    Test, który celowo sprawdza blokadę rzeczywistej sieci, oznacza się ``allow_blocked_network``.
    """
    if network_allowed():
        yield None
        return
    guard = NetworkGuard().install()
    try:
        yield guard
    finally:
        guard.uninstall()
    if guard.attempts and request.node.get_closest_marker("allow_blocked_network") is None:
        pytest.fail(
            "Test próbował użyć rzeczywistej sieci: " + "; ".join(dict.fromkeys(guard.attempts))
        )


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    """Jedna instancja QApplication na całą sesję testów, bez wyświetlania okien."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    existing = QApplication.instance()
    return existing if isinstance(existing, QApplication) else create_application(["pytest"])


@pytest.fixture
def qt_warnings() -> Iterator[list[str]]:
    """Zbiera ostrzeżenia i błędy zgłaszane przez Qt w trakcie testu."""
    messages: list[str] = []

    def handler(mode: QtMsgType, _context: QMessageLogContext, message: str) -> None:
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            messages.append(message)

    previous = qInstallMessageHandler(handler)
    yield messages
    qInstallMessageHandler(previous)


@pytest.fixture
def main_window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    """Główne okno z ustawieniami w katalogu tymczasowym i danymi demonstracyjnymi."""
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings)
    window.resize(1360, 860)
    window.show()
    qapp.processEvents()
    yield window
    window.close()
    window.deleteLater()
    qapp.processEvents()
