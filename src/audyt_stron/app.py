"""Uruchamianie aplikacji: logowanie, obiekt QApplication, ikona i główne okno."""

from __future__ import annotations

import argparse
import ctypes
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import (
    QLibraryInfo,
    QLocale,
    QMessageLogContext,
    QSettings,
    QtMsgType,
    QTranslator,
    qInstallMessageHandler,
)
from PySide6.QtWidgets import QApplication, QMessageBox

from audyt_stron import __version__
from audyt_stron.config import APP_ID, APP_NAME, APP_USER_MODEL_ID, UI_LOCALE
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.logging_setup import configure_logging
from audyt_stron.paths import configure_bundled_runtime, log_file_path, settings_file_path
from audyt_stron.ui.ai_controller import isolate_test_credentials
from audyt_stron.ui.icons import load_app_icon
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.theme import apply_theme

log = logging.getLogger(__name__)

_QT_LOG_LEVELS = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}


def set_windows_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Nadaje procesowi jawny AppUserModelID (tylko Windows).

    Bez tego Windows traktuje okno jako część python.exe i na pasku zadań pokazuje ikonę
    Pythona zamiast ikony aplikacji. Wywołanie musi nastąpić przed utworzeniem okna.
    """
    if sys.platform != "win32":
        return
    set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    set_app_id.argtypes = [ctypes.c_wchar_p]
    set_app_id.restype = ctypes.HRESULT
    try:
        set_app_id(app_id)
    except OSError:
        log.warning("Nie udało się ustawić AppUserModelID.", exc_info=True)


def install_exception_hook() -> None:
    """Loguje nieobsłużone wyjątki i pokazuje użytkownikowi komunikat o błędzie.

    W aplikacji okienkowej (np. EXE bez konsoli) błąd zniknąłby inaczej bez śladu.
    """

    def handle_exception(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        log.critical("Nieobsłużony wyjątek", exc_info=(exc_type, exc_value, exc_tb))
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "Nieoczekiwany błąd",
                f"Wystąpił nieoczekiwany błąd:\n{exc_value}\n\n"
                f"Szczegóły zapisano w pliku:\n{log_file_path()}",
            )

    sys.excepthook = handle_exception


def install_qt_message_handler() -> None:
    """Kieruje komunikaty Qt (np. ostrzeżenia arkusza stylów) do dziennika aplikacji."""
    qt_log = logging.getLogger("qt")

    def handle_message(mode: QtMsgType, _context: QMessageLogContext, message: str) -> None:
        qt_log.log(_QT_LOG_LEVELS.get(mode, logging.WARNING), message)

    qInstallMessageHandler(handle_message)


def install_qt_translations(app: QApplication) -> None:
    """Ładuje polskie tłumaczenia standardowych elementów Qt (przyciski, menu kontekstowe)."""
    translator = QTranslator(app)
    translations_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(QLocale(UI_LOCALE), "qtbase", "_", translations_dir):
        app.installTranslator(translator)
    else:
        log.warning("Brak tłumaczeń Qt (%s) w katalogu %s", UI_LOCALE, translations_dir)


def create_application(argv: Sequence[str]) -> QApplication:
    """Tworzy QApplication z metadanymi, ciemnym motywem, tłumaczeniami i ikoną aplikacji."""
    app = QApplication(list(argv))
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(load_app_icon())
    apply_theme(app)
    install_qt_translations(app)
    return app


def parse_options(argv: Sequence[str]) -> argparse.Namespace:
    """Opcje diagnostyczne (autotest instalacji); pozostałe argumenty trafiają do Qt."""
    parser = argparse.ArgumentParser(prog=APP_NAME, add_help=False)
    parser.add_argument("--self-test", dest="self_test", type=Path)
    parser.add_argument("--url", default="")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--scenario", default="podstawowy")
    parser.add_argument("--size", default="")
    options, _rest = parser.parse_known_args(list(argv)[1:])
    return options


def main(argv: Sequence[str] | None = None) -> int:
    """Uruchamia aplikację i zwraca kod wyjścia pętli zdarzeń Qt."""
    arguments = list(sys.argv if argv is None else argv)
    options = parse_options(arguments)
    configure_logging(log_file_path())
    install_exception_hook()
    install_qt_message_handler()
    log.info("Uruchamianie: %s %s", APP_NAME, __version__)
    configure_bundled_runtime()  # wydanie Windows: przeglądarki z katalogu programu
    set_windows_app_user_model_id()

    # Wersja 2.8.0: autotest i testy wydania nie widzą prawdziwych kluczy AI.
    isolate_test_credentials(self_test=options.self_test is not None, scenario=options.scenario)
    app = create_application(arguments)
    settings = QSettings(str(settings_file_path()), QSettings.Format.IniFormat)
    try:
        history = HistoryRepository()
    except HistoryError:
        log.exception("Nie udało się otworzyć lokalnej historii audytów")
        history = None
    window = MainWindow(settings, repository=history, history_repository=history)
    if history is None:
        window.show_notification(
            "Nie udało się otworzyć lokalnej historii. Baza nie została usunięta; "
            "szczegóły zapisano w logu.",
            "error",
        )
    if options.self_test is not None:
        from audyt_stron.ui.selftest import run_self_test

        return run_self_test(
            app,
            window,
            options.self_test,
            options.url,
            options.out,
            scenario=options.scenario,
            size=options.size,
        )
    window.show()

    exit_code = app.exec()
    log.info("Zamknięto aplikację (kod wyjścia: %s)", exit_code)
    return exit_code
