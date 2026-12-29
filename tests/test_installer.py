"""Instalator Windows (Inno Setup 6): brak kluczy API i danych użytkownika, kontrole budowy.

Klucze AI są w Menedżerze poświadczeń Windows danego użytkownika – instalator ich nie zawiera i
nie zapisuje, a instalacja, aktualizacja ani odinstalowanie ich nie zmieniają. Na nowym komputerze
program startuje bez kluczy.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest
from scripts import build_installer, build_windows
from scripts.build_windows import BuildError
from tests.ai_fakes import GEMINI_KEY

from audyt_stron import __version__

ISS_TEXT = build_installer.ISS.read_text(encoding="utf-8-sig")
built_only = pytest.mark.skipif(
    os.environ.get("AUDYT_STRON_PUBLIC_BUILD_TESTS") != "1",
    reason="test instalatora: AUDYT_STRON_PUBLIC_BUILD_TESTS=1 po scripts/build_installer.py",
)


def sections(text: str) -> dict[str, list[str]]:
    """Sekcje skryptu Inno Setup bez komentarzy (``;`` i ``//``)."""
    result: dict[str, list[str]] = {}
    current = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "//")):
            continue
        match = re.fullmatch(r"\[(\w+)\]", line)
        if match:
            current = match.group(1)
            result.setdefault(current, [])
        elif current:
            result[current].append(line)
    return result


SECTIONS = sections(ISS_TEXT)


def test_installer_never_touches_keys_or_user_data() -> None:
    for forbidden in ("Registry", "UninstallRun", "InstallDelete", "UninstallDelete", "Dirs"):
        assert forbidden not in SECTIONS, forbidden
    code = "\n".join(line for lines in SECTIONS.values() for line in lines).lower()
    for marker in (
        "cmdkey",
        "credential",
        "audytowaniestronpublic/ai",
        "{localappdata}",
        "settings.ini",
    ):
        assert marker not in code, marker
    # Jedyne pliki instalatora: katalog wydania (bez skryptów skrótu wersji przenośnej).
    files = SECTIONS["Files"]
    assert len(files) == 1 and files[0].startswith('Source: "{#DistDir}\\*"')
    for name in build_installer.PORTABLE_ONLY:
        assert name in files[0]
    assert "klucze" in " ".join(SECTIONS["Messages"]).lower()


def test_installer_is_per_user_polish_and_checks_path_length() -> None:
    setup = SECTIONS["Setup"]
    assert (
        "PrivilegesRequired=lowest" in setup
        and "DefaultDirName={autopf}\\{#PublicInstallName}" in setup
    )
    assert any("Polish.isl" in line for line in SECTIONS["Languages"])
    code = "\n".join(SECTIONS["Code"])
    assert "PrepareToInstall" in code and "NextButtonClick" in code
    assert "{#MaxDirLength}" in code
    assert {line.split(";")[0] for line in SECTIONS["Tasks"]} == {
        'Name: "startmenuicon"',
        'Name: "desktopicon"',
    }


def test_release_check_rejects_user_data_and_secrets(tmp_path: Path) -> None:
    app = tmp_path / "Audytowanie Stron"
    (app / "_internal" / "AudytowanieStronPublic").mkdir(parents=True)
    (app / "_internal" / "AudytowanieStronPublic" / "notatka.txt").write_text("x", encoding="utf-8")
    (app / "settings.ini").write_text("[ai]\ndefault_provider=gemini\n", encoding="utf-8")
    (app / "app.log").write_text("log", encoding="utf-8")
    (app / "audit-history.sqlite3").write_bytes(b"SQLite format 3\x00")
    (app / "_internal" / "konfiguracja.json").write_text(
        f'{{"klucz": "{GEMINI_KEY}"}}', encoding="utf-8"
    )
    (app / "_internal" / "dobry.json").write_text('{"ok": true}', encoding="utf-8")
    found = set(build_installer.user_data_files(app))
    assert found == {
        str(Path("_internal/AudytowanieStronPublic/notatka.txt")),
        "settings.ini",
        "app.log",
        "audit-history.sqlite3",
    }
    secrets = build_installer.text_secrets(app)
    assert len(secrets) == 1 and secrets[0].startswith(str(Path("_internal/konfiguracja.json")))
    assert GEMINI_KEY not in " ".join(secrets)  # raport nie powtarza wartości klucza


def test_release_check_requires_built_program(tmp_path: Path) -> None:
    problems = build_installer.check_release(tmp_path / "Audytowanie Stron", __version__)
    assert len(problems) == 1 and "build_windows.py" in problems[0]


def test_iscc_location_and_clear_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    iscc = tmp_path / "ISCC.exe"
    iscc.write_bytes(b"")
    monkeypatch.setenv(build_installer.ISCC_ENV, str(iscc))
    assert build_installer.find_iscc() == iscc
    monkeypatch.setenv(build_installer.ISCC_ENV, str(tmp_path / "brak" / "ISCC.exe"))
    with pytest.raises(BuildError, match="Inno Setup 6"):
        build_installer.find_iscc()


def test_installer_name_contains_version() -> None:
    assert build_installer.installer_name("2.8.0") == "Audytowanie-Stron-Public-2.8.0-instalator"


@built_only
def test_built_installer_exists_for_current_version() -> None:
    target = build_installer.DIST_DIR / f"{build_installer.installer_name(__version__)}.exe"
    assert target.is_file() and target.stat().st_size > 100 * 1024 * 1024


def test_browser_logs_from_build_machine_never_reach_release(tmp_path: Path) -> None:
    """Chromium zapisuje debug.log (z lokalnymi ścieżkami) obok swoich plików – budowa ich nie
    kopiuje, a kontrola wydania je wykrywa także w katalogu przeglądarek."""
    browsers = tmp_path / "ms-playwright" / "chromium-1" / "chrome-win64"
    browsers.mkdir(parents=True)
    (browsers / "chrome.exe").write_bytes(b"MZ")
    (browsers / "debug.log").write_text(r"C:\Users\ktos\AppData\Local\Temp\x", encoding="utf-8")
    copied = tmp_path / "wydanie" / "_internal" / "ms-playwright" / "chromium-1"
    shutil.copytree(
        tmp_path / "ms-playwright" / "chromium-1",
        copied,
        ignore=shutil.ignore_patterns(*build_windows.RUNTIME_COPY_IGNORE),
    )
    assert (copied / "chrome-win64" / "chrome.exe").is_file()
    assert not (copied / "chrome-win64" / "debug.log").exists()
    (copied / "chrome-win64" / "debug.log").write_text("log", encoding="utf-8")
    forbidden = build_windows.verify_bundle(tmp_path / "wydanie").forbidden
    assert str(Path("_internal/ms-playwright/chromium-1/chrome-win64/debug.log")) in forbidden
