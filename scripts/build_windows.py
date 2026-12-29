"""Budowa wydania Windows programu „Audytowanie Stron” (Etap 26).

Użycie (z katalogu projektu, w środowisku .venv):

    .venv\\Scripts\\python.exe scripts\\build_windows.py            # budowa i autotest
    .venv\\Scripts\\python.exe scripts\\build_windows.py --no-smoke # bez uruchamiania programu
    .venv\\Scripts\\python.exe scripts\\build_windows.py --relocate # + kopia w ścieżce z „ąęś”

Wymagania (sprawdzane przed budową, z czytelnym komunikatem):

* Windows i Python z ``.venv`` z pakietami ``requirements-build.txt`` (PySide6, Playwright,
  PyInstaller),
* przeglądarki Playwright: ``.venv\\Scripts\\python -m playwright install chromium``
  (Chromium i Chromium Headless Shell w wersji wymaganej przez zainstalowany Playwright),
* Lighthouse w ``tools\\node`` (``scripts\\install_tools.bat``).

Wynik: ``dist\\Audytowanie Stron\\Audytowanie Stron.exe`` (tryb katalogowy PyInstaller) razem z
przeglądarkami (``_internal\\ms-playwright``), Lighthouse (``_internal\\tools\\node``) i skryptem
tworzenia skrótu na pulpicie. Skrypt czyści wyłącznie własne katalogi ``build\\pyinstaller`` i
``dist\\Audytowanie Stron`` – nigdy danych użytkownika ani innych plików projektu. Nic nie jest
pobierane z internetu ani w trakcie budowy, ani przy starcie programu.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SPEC = ROOT / "packaging" / "windows" / "audytowanie_stron.spec"
SHORTCUT_FILES = (
    ROOT / "packaging" / "windows" / "create_shortcut.ps1",
    ROOT / "packaging" / "windows" / "Utworz skrot na pulpicie.bat",
)
APP_NAME = "Audytowanie Stron"
EXE_NAME = f"{APP_NAME}.exe"
WORK_DIR = ROOT / "build" / "pyinstaller"
DIST_DIR = ROOT / "dist"
INTERNAL = "_internal"
#: Przeglądarki Playwright potrzebne programowi: Chromium (Lighthouse, PDF), Chromium Headless
#: Shell (renderowanie JS i axe-core w trybie headless) oraz narzędzia pomocnicze Playwright.
BROWSER_NAMES = ("chromium", "chromium-headless-shell", "ffmpeg", "winldd")
#: Wzorce sekretów, których nie może zawierać kod i zasoby programu w paczce.
SECRET_PATTERNS = (
    re.compile(rb"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(rb"\bsk-[0-9A-Za-z_\-]{16,}"),
    re.compile(rb"Bearer [0-9A-Za-z._\-]{16,}"),
    re.compile(rb"Fikcyjny|fikcyjny-klucz|FikcyjnyKlucz"),
)
#: Pliki i katalogi, które nie mogą trafić do paczki.
FORBIDDEN_PARTS = ("tests", "__pytest", ".pytest_cache", "scratchpad", ".venv", ".test-tmp")
FORBIDDEN_SUFFIXES = (".sqlite3", ".sqlite3-journal", ".log", ".spec")
# Limit długości ścieżki w Windows bez włączonej obsługi długich ścieżek (MAX_PATH).
WINDOWS_MAX_PATH = 260
#: Dzienniki, które Chromium zapisuje obok swoich plików na komputerze budującym (np. debug.log z
#: lokalnymi ścieżkami) – nie trafiają do wydania (wersja 2.8.0).
RUNTIME_COPY_IGNORE = ("*.log",)


class BuildError(RuntimeError):
    """Czytelny błąd budowy (bez śladu stosu dla użytkownika)."""


def app_version() -> str:
    text = (SRC / "audyt_stron" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if match is None:
        raise BuildError("Nie znaleziono __version__ w src/audyt_stron/__init__.py.")
    return match.group(1)


def version_tuple(version: str) -> tuple[int, int, int, int]:
    parts = [int(part) for part in re.findall(r"\d+", version)[:4]]
    if not parts:
        raise BuildError(f"Nieprawidłowa wersja: {version!r}")
    parts += [0] * (4 - len(parts))
    return parts[0], parts[1], parts[2], parts[3]


def version_file_text(version: str) -> str:
    """Zasób wersji Windows: ProductName, FileDescription, FileVersion i ProductVersion."""
    numbers = version_tuple(version)
    strings = {
        "FileDescription": APP_NAME,
        "FileVersion": version,
        "InternalName": "AudytowanieStronPublic",
        "OriginalFilename": EXE_NAME,
        "ProductName": APP_NAME,
        "ProductVersion": version,
    }
    entries = ",\n".join(
        f"          StringStruct({key!r}, {value!r})" for key, value in strings.items()
    )
    return (
        "# Generowane przez scripts/build_windows.py\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={numbers},\n"
        f"    prodvers={numbers},\n"
        "    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable('041504B0', [\n"
        f"{entries}\n"
        "      ])\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct('Translation', [0x0415, 1200])])\n"
        "  ]\n"
        ")\n"
    )


def browsers_root() -> Path:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom and custom != "0":
        return Path(custom)
    return ROOT / "tools" / "ms-playwright"


def required_browser_dirs(manifest: Path) -> list[str]:
    """Katalogi przeglądarek wymaganych przez zainstalowany Playwright (``browsers.json``)."""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    names = []
    for entry in data.get("browsers", ()):
        if entry.get("name") in BROWSER_NAMES:
            names.append(f"{str(entry['name']).replace('-', '_')}-{entry['revision']}")
    return sorted(names)


def playwright_manifest() -> Path:
    spec = importlib.util.find_spec("playwright")
    if spec is None or spec.origin is None:
        raise BuildError(
            "Brak pakietu Playwright. Zainstaluj: .venv\\Scripts\\python -m pip install "
            "-r requirements-build.txt"
        )
    return Path(spec.origin).parent / "driver" / "package" / "browsers.json"


def lighthouse_dir() -> Path:
    return ROOT / "tools" / "node"


def check_requirements() -> list[str]:
    """Problemy uniemożliwiające budowę (pusta lista – można budować)."""
    problems = []
    if sys.platform != "win32":
        problems.append("Wydanie Windows buduje się tylko w systemie Windows.")
    if importlib.util.find_spec("PyInstaller") is None:
        problems.append(
            "Brak PyInstaller. Zainstaluj: .venv\\Scripts\\python -m pip install "
            "-r requirements-build.txt"
        )
    try:
        missing = [
            name
            for name in required_browser_dirs(playwright_manifest())
            if not (browsers_root() / name).is_dir()
        ]
        if missing:
            problems.append(
                f"Brak przeglądarek Playwright ({', '.join(missing)}) w {browsers_root()}. "
                "Zainstaluj: .venv\\Scripts\\python -m playwright install chromium"
            )
    except BuildError as error:
        problems.append(str(error))
    cli = lighthouse_dir() / "node_modules" / "lighthouse" / "cli" / "index.js"
    if not cli.is_file():
        problems.append(f"Brak Lighthouse ({cli}). Uruchom: scripts\\install_tools.bat")
    if not SPEC.is_file():
        problems.append(f"Brak pliku specyfikacji: {SPEC}")
    return problems


def own_output_dirs(dist_root: Path) -> tuple[Path, Path]:
    return WORK_DIR, dist_root / APP_NAME


def safe_clean(path: Path) -> None:
    """Usuwa wyłącznie katalog budowy tego skryptu (``build/pyinstaller``, ``dist/…/Audytowanie
    Stron``) – nigdy nic poza katalogiem projektu ani katalogów o innych nazwach."""
    resolved = path.resolve()
    allowed = resolved == WORK_DIR.resolve() or resolved.name == APP_NAME
    if not allowed or ROOT.resolve() not in resolved.parents:
        raise BuildError(f"Odmowa usunięcia katalogu spoza wyjścia budowy: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def run_pyinstaller(dist_root: Path, version_file: Path) -> None:
    env = dict(os.environ, AUDYT_STRON_PUBLIC_VERSION_FILE=str(version_file))
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(SPEC),
        "--noconfirm",
        "--clean",
        "--log-level",
        "WARN",
        "--distpath",
        str(dist_root),
        "--workpath",
        str(WORK_DIR / "work"),
    ]
    print("PyInstaller:", " ".join(command[3:]))
    completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
    if completed.returncode != 0:
        raise BuildError(f"PyInstaller zakończył się błędem (kod {completed.returncode}).")


def copy_runtime_tools(app_dir: Path) -> None:
    """Przeglądarki Playwright i Lighthouse do ``_internal`` (bez pobierania)."""
    internal = app_dir / INTERNAL
    target = internal / "ms-playwright"
    for name in required_browser_dirs(playwright_manifest()):
        print(f"Kopiowanie przeglądarki: {name}")
        shutil.copytree(
            browsers_root() / name,
            target / name,
            ignore=shutil.ignore_patterns(*RUNTIME_COPY_IGNORE),
        )
    source = lighthouse_dir()
    destination = internal / "tools" / "node"
    destination.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        if (source / name).is_file():
            shutil.copy2(source / name, destination / name)
    print("Kopiowanie Lighthouse (tools/node/node_modules)")
    shutil.copytree(source / "node_modules", destination / "node_modules")
    notices = app_dir / "third-party-notices"
    notices.mkdir(exist_ok=True)
    shutil.copy2(ROOT / "docs" / "dependencies.md", notices / "dependency-inventory.md")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, notices / "Python-LICENSE.txt")
    for package in (
        "PySide6",
        "PySide6_Essentials",
        "PySide6_Addons",
        "shiboken6",
        "playwright",
        "greenlet",
        "pyee",
        "typing_extensions",
    ):
        distribution = importlib.metadata.distribution(package)
        for item in distribution.files or ():
            if "licenses" in item.parts or (
                item.parent.name.endswith(".dist-info") and item.name.lower().startswith("license")
            ):
                source_file = Path(str(distribution.locate_file(item)))
                if source_file.is_file():
                    target_file = notices / package / item.name
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_file, target_file)
    (app_dir / "public-edition.txt").write_text("AudytowanieStronPublic\n", encoding="utf-8")
    for path in SHORTCUT_FILES:
        data = path.read_bytes()
        if path.suffix == ".bat":  # cmd.exe: końce linii CRLF
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (app_dir / path.name).write_bytes(data)


@dataclass
class Verification:
    missing: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    secrets: list[str] = field(default_factory=list)
    pyz_test_modules: list[str] = field(default_factory=list)
    gui_subsystem: bool = False
    version_strings: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.forbidden or self.secrets or self.pyz_test_modules) and (
            self.gui_subsystem
        )


def required_files(app_dir: Path) -> list[Path]:
    internal = app_dir / INTERNAL
    resources = internal / "audyt_stron" / "resources"
    files = [
        app_dir / EXE_NAME,
        resources / "icons" / "app.ico",
        resources / "icons" / "app_256.png",
        resources / "report" / "report.css",
        resources / "report" / "sales.css",
        resources / "vendor" / "axe-core" / "axe.min.js",
        internal / "playwright" / "driver" / "node.exe",
        internal / "playwright" / "driver" / "package" / "cli.js",
        internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll",
        internal / "tools" / "node" / "node_modules" / "lighthouse" / "cli" / "index.js",
        app_dir / "create_shortcut.ps1",
        app_dir / "public-edition.txt",
        app_dir / "third-party-notices" / "dependency-inventory.md",
    ]
    for name in required_browser_dirs(playwright_manifest()):
        if name.startswith("chromium_headless_shell"):
            files.append(
                internal
                / "ms-playwright"
                / name
                / "chrome-headless-shell-win64"
                / "chrome-headless-shell.exe"
            )
        elif name.startswith("chromium-"):
            files.append(internal / "ms-playwright" / name / "chrome-win64" / "chrome.exe")
    return files


def _app_files(app_dir: Path) -> Iterator[Path]:
    """Pliki programu (bez przeglądarek i node_modules – to gotowe zewnętrzne dystrybucje)."""
    skip = (app_dir / INTERNAL / "ms-playwright", app_dir / INTERNAL / "tools")
    for path in app_dir.rglob("*"):
        if path.is_file() and not any(part in path.parents for part in skip):
            yield path


def pyz_entries(exe: Path) -> Iterator[tuple[str, bytes]]:
    """Moduły Pythona z archiwum PYZ wbudowanego w EXE (nazwa, zdekompresowany kod)."""
    from PyInstaller.archive.readers import CArchiveReader

    package = CArchiveReader(str(exe))
    for name, entry in package.toc.items():
        if entry[-1] != "z":  # PKG_ITEM_PYZ
            continue
        archive = package.open_embedded_archive(name)
        for module in archive.toc:
            data = archive.extract(module, raw=True)
            yield module, data if isinstance(data, bytes) else b""


def scan_secrets(data: bytes) -> list[str]:
    return [pattern.pattern.decode() for pattern in SECRET_PATTERNS if pattern.search(data)]


def verify_bundle(app_dir: Path) -> Verification:
    result = Verification()
    for path in required_files(app_dir):
        if not path.is_file():
            result.missing.append(str(path.relative_to(app_dir)))
    for path in _app_files(app_dir):
        relative = path.relative_to(app_dir)
        parts = {part.lower() for part in relative.parts}
        if (
            any(part in parts for part in FORBIDDEN_PARTS)
            or path.suffix in FORBIDDEN_SUFFIXES
            or "virtualkeyboard" in path.name.lower()
        ):
            result.forbidden.append(str(relative))
        if path.suffix.lower() in (".py", ".pyc", ".json", ".txt", ".css", ".js", ".html", ".ps1"):
            found = scan_secrets(path.read_bytes())
            if found:
                result.secrets.append(f"{relative}: {found}")
    for path in app_dir.rglob("*.log"):  # także w przeglądarkach i Lighthouse (pomijanych wyżej)
        relative = str(path.relative_to(app_dir))
        if relative not in result.forbidden:
            result.forbidden.append(relative)
    exe = app_dir / EXE_NAME
    for name, data in pyz_entries(exe) if exe.is_file() else ():
        if name == "tests" or name.startswith(("tests.", "pytest", "_pytest")):
            result.pyz_test_modules.append(name)
        found = scan_secrets(data)
        if found:
            result.secrets.append(f"PYZ {name}: {found}")
    if exe.is_file():
        import pefile

        image = pefile.PE(str(exe), fast_load=True)
        image.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
        )
        subsystem = getattr(image.OPTIONAL_HEADER, "Subsystem", None)
        result.gui_subsystem = subsystem == 2  # IMAGE_SUBSYSTEM_WINDOWS_GUI
        for info in getattr(image, "FileInfo", None) or []:
            for entry in info:
                for table in getattr(entry, "StringTable", []):
                    for key, value in table.entries.items():
                        result.version_strings[key.decode()] = value.decode()
        image.close()
    return result


def directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def longest_relative_path(app_dir: Path) -> tuple[int, str]:
    """Najdłuższa ścieżka pliku względem katalogu programu (głębokie node_modules, Chromium)."""
    longest = max(
        (str(item.relative_to(app_dir)) for item in app_dir.rglob("*") if item.is_file()),
        key=len,
        default="",
    )
    return len(longest), longest


def max_install_dir_length(longest: int) -> int:
    """Najdłuższa ścieżka katalogu programu, przy której wszystkie pliki mieszczą się w MAX_PATH
    (separator i kończące zero)."""
    return WINDOWS_MAX_PATH - 2 - longest


def size_report(app_dir: Path) -> dict[str, object]:
    internal = app_dir / INTERNAL
    components = {
        f"_internal/{item.name}": directory_size(item) if item.is_dir() else item.stat().st_size
        for item in internal.iterdir()
    }
    for name in ("ms-playwright", "tools"):
        folder = internal / name
        if folder.is_dir():
            for item in folder.iterdir():
                components[f"_internal/{name}/{item.name}"] = directory_size(item)
    largest = sorted(components.items(), key=lambda item: item[1], reverse=True)[:12]
    longest, longest_file = longest_relative_path(app_dir)
    return {
        "longest_relative_path": longest,
        "longest_relative_file": longest_file,
        "max_install_dir_length": max_install_dir_length(longest),
        "total_bytes": directory_size(app_dir),
        "exe_bytes": (app_dir / EXE_NAME).stat().st_size,
        "files": sum(1 for item in app_dir.rglob("*") if item.is_file()),
        "largest": largest,
    }


def mb(value: object) -> str:
    return f"{int(str(value)) / 1024 / 1024:,.1f} MB".replace(",", " ")


def build(dist_root: Path, smoke: bool, relocate: bool = False) -> int:
    started = time.monotonic()
    problems = check_requirements()
    if problems:
        print("Nie można zbudować wydania Windows:")
        for problem in problems:
            print(f"  - {problem}")
        return 2
    version = app_version()
    work, app_dir = own_output_dirs(dist_root)
    for path in (work, app_dir):
        safe_clean(path)
    work.mkdir(parents=True)
    version_file = work / "version_info.txt"
    version_file.write_text(version_file_text(version), encoding="utf-8")
    run_pyinstaller(dist_root, version_file)
    copy_runtime_tools(app_dir)
    verification = verify_bundle(app_dir)
    sizes = size_report(app_dir)
    report = {
        "version": version,
        "app_dir": str(app_dir),
        "verification": verification.__dict__,
        "verification_ok": verification.ok,
        "sizes": sizes,
        "build_seconds": round(time.monotonic() - started, 1),
    }
    print(f"\nWydanie {APP_NAME} {version}: {app_dir}")
    print(f"  rozmiar: {mb(sizes['total_bytes'])}, EXE: {mb(sizes['exe_bytes'])}")
    print(f"  weryfikacja paczki: {'OK' if verification.ok else 'BŁĄD'}")
    print(
        f"  najdłuższa ścieżka w paczce: {sizes['longest_relative_path']} znaków – katalog "
        f"programu może mieć najwyżej {sizes['max_install_dir_length']} znaków (Windows bez "
        "obsługi długich ścieżek)"
    )
    for label in ("missing", "forbidden", "secrets", "pyz_test_modules"):
        values = getattr(verification, label)
        if values:
            print(f"  {label}: {values[:10]}")
    smoke_ok = True
    if smoke and verification.ok:
        from scripts.windows_smoke import run_all

        smoke_result = run_all(app_dir / EXE_NAME, WORK_DIR / "smoke", relocate)
        report["smoke"] = smoke_result
        smoke_ok = bool(smoke_result.get("ok"))
        print(f"  autotest programu: {'OK' if smoke_ok else 'BŁĄD'}")
    (WORK_DIR / "build-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  raport budowy: {WORK_DIR / 'build-report.json'}")
    return 0 if verification.ok and smoke_ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Budowa wydania Windows: {APP_NAME}")
    parser.add_argument("--output", type=Path, default=DIST_DIR, help="katalog dist")
    parser.add_argument("--no-smoke", action="store_true", help="bez autotestu programu")
    parser.add_argument(
        "--relocate",
        action="store_true",
        help="autotest także kopii programu w katalogu ze spacją i polskimi znakami",
    )
    options = parser.parse_args(argv)
    try:
        return build(options.output.resolve(), not options.no_smoke, options.relocate)
    except BuildError as error:
        print(f"BŁĄD: {error}")
        return 2


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))  # import scripts.windows_smoke przy uruchomieniu skryptu
    sys.exit(main())
