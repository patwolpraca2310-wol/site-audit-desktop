"""Regresja N-07: dziennik aplikacji nie ujawnia nazwy konta ani prywatnych ścieżek systemowych."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from audyt_stron.logging_setup import LOG_FORMAT, RedactingFormatter, redact_private_paths
from audyt_stron.paths import bundle_dir, user_data_dir

ACCOUNT = "Zofia.Testowa"


def format_message(message: str, *args: object, exc_info: object = None) -> str:
    record = logging.LogRecord(
        "audyt_stron.test",
        logging.INFO,
        __file__,
        1,
        message,
        args,
        exc_info,  # type: ignore[arg-type]
    )
    return RedactingFormatter(LOG_FORMAT).format(record)


@pytest.mark.parametrize(
    "path",
    [
        rf"C:\Users\{ACCOUNT}\Documents\raport.pdf",
        f"C:/Users/{ACCOUNT}/Documents/raport.pdf",
        rf"c:\users\{ACCOUNT.lower()}\Documents\raport.pdf",
        rf"D:\Users\{ACCOUNT}\Desktop",
        f"file:///C:/Users/{ACCOUNT}/Desktop/plik.html",
    ],
)
def test_windows_profile_name_is_hidden(path: str) -> None:
    text = redact_private_paths(f"Nie można zapisać {path}")
    assert ACCOUNT.lower() not in text.lower()
    assert "%USERPROFILE%" in text


def test_doubled_backslashes_in_repr_are_hidden() -> None:
    shown = repr(rf"C:\Users\{ACCOUNT}\AppData\Local\x")
    assert ACCOUNT not in redact_private_paths(shown)


@pytest.mark.parametrize("path", [f"/home/{ACCOUNT}/projekt", f"/Users/{ACCOUNT}/projekt"])
def test_unix_home_is_hidden(path: str) -> None:
    text = redact_private_paths(f"Brak pliku {path}/a.txt")
    assert ACCOUNT not in text and "~/projekt/a.txt" in text


def test_urls_with_home_segments_are_untouched() -> None:
    url = "https://example.com/home/jan/Users/x oraz https://example.com/a/Users/b"
    assert redact_private_paths(url) == url


def test_ordinary_text_and_other_paths_are_untouched() -> None:
    text = "Audyt https://example.com/ zakończony; plik raport.pdf; C:\\Program Files\\Tool"
    assert redact_private_paths(text) == text


def test_program_and_data_dirs_get_labels() -> None:
    program = f"Przeglądarki: {bundle_dir() / 'tools' / 'ms-playwright'}"
    shown = redact_private_paths(program)
    assert str(bundle_dir()) not in shown and "<katalog programu>" in shown
    assert shown.endswith("ms-playwright")

    data = redact_private_paths(f"Dziennik: {user_data_dir() / 'logs' / 'app.log'}")
    assert str(user_data_dir()) not in data
    assert data.endswith("AudytowanieStronPublic\\logs\\app.log")


def test_environment_directories_get_labels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    profile = tmp_path / "profil" / ACCOUNT
    temp = profile / "AppData" / "Local" / "Temp"
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("TEMP", str(temp))
    shown = redact_private_paths(f"Plik tymczasowy {temp / 'a.tmp'}; dokument {profile / 'd.txt'}")
    assert ACCOUNT not in shown
    assert "%TEMP%" in shown and "%USERPROFILE%" in shown


def test_prefix_of_longer_name_is_not_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERPROFILE", "Z:\\osoby\\konto")
    other = "Z:\\osoby\\konto-inne\\plik.txt"
    assert redact_private_paths(other) == other
    assert redact_private_paths("Z:\\osoby\\konto\\plik.txt") == "%USERPROFILE%\\plik.txt"


def test_formatter_hides_paths_in_message_arguments() -> None:
    line = format_message("Brak katalogu %s", rf"C:\Users\{ACCOUNT}\AppData\Local\Cache")
    assert ACCOUNT not in line and "Brak katalogu" in line


def test_formatter_hides_paths_in_tracebacks() -> None:
    fake = rf"C:\Users\{ACCOUNT}\Projekty\program\modul.py"
    with pytest.raises(ValueError) as caught:
        exec(compile("raise ValueError('błąd w pliku')", fake, "exec"))  # noqa: S102
    error = caught.value
    line = format_message("Nieoczekiwany błąd", exc_info=(type(error), error, error.__traceback__))
    assert ACCOUNT not in line
    assert "ValueError: błąd w pliku" in line and "modul.py" in line


def test_formatter_still_hides_url_credentials() -> None:
    line = format_message("Adres %s", "https://jan:haslo123@example.com/x")
    assert "haslo123" not in line and "https://example.com/x" in line


def test_log_file_written_by_configure_logging_hides_paths(tmp_path: Path) -> None:
    from audyt_stron.logging_setup import configure_logging

    log_file = tmp_path / "logs" / "app.log"
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    try:
        configure_logging(log_file)
        logging.getLogger("audyt_stron.paths").info(
            "Przeglądarki dołączone do programu: %s", bundle_dir() / "tools" / "ms-playwright"
        )
        logging.getLogger("audyt_stron.test").warning(r"Plik C:\Users\%s\Desktop\a.txt", ACCOUNT)
        for handler in root.handlers:
            handler.flush()
    finally:
        for handler in root.handlers:
            if handler not in saved_handlers:
                handler.close()
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
    content = log_file.read_text(encoding="utf-8")
    assert ACCOUNT not in content and str(bundle_dir()) not in content
    assert "<katalog programu>" in content and "%USERPROFILE%" in content
