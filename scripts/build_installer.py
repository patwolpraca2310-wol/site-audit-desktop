"""Instalator Windows programu „Audytowanie Stron” (Inno Setup 6) z gotowego wydania.

Użycie (z katalogu projektu, po ``scripts\\build_windows.py``):

    .venv\\Scripts\\python.exe scripts\\build_installer.py

Wymagania: Inno Setup 6 – ``ISCC.exe`` w ``tools\\innosetup`` (tryb przenośny, poza
repozytorium), w zmiennej ``AUDYT_STRON_PUBLIC_ISCC`` albo w standardowej instalacji.

Przed kompilacją sprawdzany jest katalog ``dist\\Audytowanie Stron``: wersja EXE równa wersji
źródeł, komplet plików, brak danych użytkownika (ustawienia, historia, dzienniki, ``.env``) i brak
sekretów (klucze API, tokeny) w plikach programu. Instalator nie zawiera kluczy i ich nie zapisuje –
klucze AI są w Menedżerze poświadczeń Windows danego użytkownika, więc na nowym komputerze program
startuje bez kluczy. Wynik: ``dist\\Audytowanie-Stron-<wersja>-instalator.exe`` i raport
``build\\installer\\installer-report.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

if __package__ in (None, ""):  # uruchomienie jako plik: python scripts\build_installer.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.build_windows import (
    APP_NAME,
    DIST_DIR,
    EXE_NAME,
    ROOT,
    BuildError,
    app_version,
    longest_relative_path,
    max_install_dir_length,
    scan_secrets,
    verify_bundle,
)

ISS = ROOT / "packaging" / "windows" / "installer.iss"
ICON = ROOT / "src" / "audyt_stron" / "resources" / "icons" / "app.ico"
WORK_DIR = ROOT / "build" / "installer"
ISCC_ENV = "AUDYT_STRON_PUBLIC_ISCC"
ISCC_CANDIDATES = (
    ROOT / "tools" / "innosetup" / "ISCC.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    / "Inno Setup 6"
    / "ISCC.exe",
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
)
#: Pliki danych użytkownika, które nigdy nie mogą trafić do instalatora (zapisuje je program w
#: %LOCALAPPDATA%\AudytowanieStronPublic, a klucze AI – Menedżer poświadczeń Windows).
USER_DATA_NAMES = frozenset({"settings.ini", "audit-history.sqlite3", "app.log", ".env"})
USER_DATA_SUFFIXES = (".sqlite3", ".sqlite3-journal", ".sqlite3-wal", ".sqlite3-shm", ".log")
#: Pliki wersji przenośnej, których instalator nie kopiuje (skróty tworzy sam).
PORTABLE_ONLY = ("Utworz skrot na pulpicie.bat", "create_shortcut.ps1")
#: Pliki tekstowe sprawdzane w całości pod kątem sekretów (pozostałe sprawdza ``verify_bundle``).
TEXT_SUFFIXES = (".ini", ".cfg", ".json", ".txt", ".env", ".ps1", ".bat", ".xml", ".yaml", ".yml")


def installer_name(version: str) -> str:
    return f"Audytowanie-Stron-Public-{version}-instalator"


def find_iscc() -> Path:
    configured = os.environ.get(ISCC_ENV, "").strip()
    candidates = (Path(configured),) if configured else ISCC_CANDIDATES
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise BuildError(
        "Brak kompilatora Inno Setup 6 (ISCC.exe). Zainstaluj Inno Setup 6 (np. w trybie "
        "przenośnym do tools\\innosetup) albo wskaż ISCC.exe w zmiennej " + ISCC_ENV + "."
    )


def _files(app_dir: Path) -> Iterator[Path]:
    return (path for path in app_dir.rglob("*") if path.is_file())


def user_data_files(app_dir: Path) -> list[str]:
    """Pliki wyglądające na dane użytkownika (ustawienia, historia, dzienniki, sekrety)."""
    found = []
    for path in _files(app_dir):
        relative = path.relative_to(app_dir)
        name = path.name.lower()
        if (
            name in USER_DATA_NAMES
            or name.endswith(USER_DATA_SUFFIXES)
            or "audytowaniestronpublic" in {part.lower() for part in relative.parts[:-1]}
        ):
            found.append(str(relative))
    return found


def text_secrets(app_dir: Path) -> list[str]:
    """Wzorce kluczy API i tokenów w plikach konfiguracyjnych i tekstowych katalogu wydania."""
    found = []
    for path in _files(app_dir):
        if path.suffix.lower() in TEXT_SUFFIXES or path.name.lower() in USER_DATA_NAMES:
            matches = scan_secrets(path.read_bytes())
            if matches:
                found.append(f"{path.relative_to(app_dir)}: {matches}")
    return found


def check_release(app_dir: Path, version: str) -> list[str]:
    """Problemy katalogu wydania, które blokują budowę instalatora."""
    if not (app_dir / EXE_NAME).is_file():
        return [f"Brak {app_dir / EXE_NAME} – najpierw uruchom scripts\\build_windows.py."]
    problems: list[str] = []
    verification = verify_bundle(app_dir)
    problems += [f"brak pliku: {name}" for name in verification.missing]
    problems += [f"niedozwolony plik: {name}" for name in verification.forbidden]
    problems += [f"sekret: {item}" for item in verification.secrets]
    problems += [f"moduł testów w EXE: {name}" for name in verification.pyz_test_modules]
    built = verification.version_strings.get("ProductVersion", "")
    if built != version:
        problems.append(
            f"EXE ma wersję {built or '(brak)'}, a źródła {version} – przebuduj wydanie."
        )
    problems += [f"dane użytkownika: {name}" for name in user_data_files(app_dir)]
    problems += [f"sekret: {item}" for item in text_secrets(app_dir)]
    return problems


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compile_installer(iscc: Path, app_dir: Path, version: str, max_dir: int) -> Path:
    output_dir = DIST_DIR
    name = installer_name(version)
    target = output_dir / f"{name}.exe"
    target.unlink(missing_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        str(iscc),
        "/Qp",
        f"/DAppVersion={version}",
        f"/DDistDir={app_dir}",
        f"/DOutputDir={output_dir}",
        f"/DOutputName={name}",
        f"/DIconFile={ICON}",
        f"/DMaxDirLength={max_dir}",
        str(ISS),
    ]
    log = WORK_DIR / "iscc.log"
    with log.open("w", encoding="utf-8", errors="replace") as handle:
        completed = subprocess.run(
            command, stdout=handle, stderr=subprocess.STDOUT, check=False, cwd=str(ROOT)
        )
    if completed.returncode != 0 or not target.is_file():
        tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-15:]
        raise BuildError(
            f"Kompilacja Inno Setup nie powiodła się (kod {completed.returncode}):\n"
            + "\n".join(tail)
        )
    return target


def build() -> int:
    version = app_version()
    app_dir = DIST_DIR / APP_NAME
    print(f"Instalator {APP_NAME} {version}: sprawdzanie wydania {app_dir}", flush=True)
    problems = check_release(app_dir, version)
    if problems:
        print("Wydanie nie nadaje się do instalatora:", *problems, sep="\n  ")
        return 1
    longest, _path = longest_relative_path(app_dir)
    max_dir = max_install_dir_length(longest)
    iscc = find_iscc()
    started = time.monotonic()
    print(f"Kompilacja ({iscc}) – kompresja ok. 1 GB może potrwać kilka minut…", flush=True)
    target = compile_installer(iscc, app_dir, version, max_dir)
    report = {
        "version": version,
        "installer": str(target),
        "size_mb": round(target.stat().st_size / 1024 / 1024, 1),
        "sha256": sha256(target),
        "seconds": round(time.monotonic() - started, 1),
        "max_install_dir_length": max_dir,
        "keys_in_installer": False,  # sprawdzone: brak danych użytkownika i sekretów w wydaniu
    }
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    (WORK_DIR / "installer-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nInstalator: {target}")
    print(f"  rozmiar: {report['size_mb']} MB, czas: {report['seconds']} s")
    print(f"  SHA-256: {report['sha256']}")
    print(f"  katalog instalacji: najwyżej {max_dir} znaków ścieżki")
    print("  klucze API, historia i ustawienia: nie są częścią instalatora")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Budowa instalatora Windows (Inno Setup 6)")
    parser.parse_args(argv)
    try:
        return build()
    except BuildError as error:
        print(f"BŁĄD: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
