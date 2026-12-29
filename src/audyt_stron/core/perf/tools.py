"""Wykrywanie narzędzi modułu Performance: Node.js, Lighthouse (tools/node) i Chromium.

Brak narzędzia nie jest ukrywany – ``LighthouseTools.problems`` zawiera komunikaty z instrukcją
naprawy, które trafiają do wyniku audytu i do widoku Ustawienia.

Zmienne środowiskowe (opcjonalne): ``AUDYT_STRON_PUBLIC_NODE`` – ścieżka do node(.exe),
``AUDYT_STRON_PUBLIC_LIGHTHOUSE`` – ścieżka do lighthouse/cli/index.js,
``AUDYT_STRON_PUBLIC_CHROME`` albo
``CHROME_PATH`` – przeglądarka Chromium/Chrome, ``AUDYT_STRON_PUBLIC_TOOLS_DIR`` – katalog tools.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from audyt_stron.paths import bundle_dir, bundled_browsers_dir, is_frozen

log = logging.getLogger(__name__)

MIN_NODE = (22, 19)
TOOLS_ENV = "AUDYT_STRON_PUBLIC_TOOLS_DIR"
NODE_ENV = "AUDYT_STRON_PUBLIC_NODE"
LIGHTHOUSE_ENV = "AUDYT_STRON_PUBLIC_LIGHTHOUSE"
CHROME_ENVS = ("AUDYT_STRON_PUBLIC_CHROME", "CHROME_PATH")
#: Wydanie Windows (Etap 26): narzędzia są częścią katalogu programu – zamiast instrukcji dla
#: programisty użytkownik dostaje wskazówkę ponownego rozpakowania programu.
REINSTALL_HINT = (
    "Ten plik jest częścią wydania programu – rozpakuj ponownie pełny katalog „Audytowanie "
    "Stron” (razem z podkatalogiem _internal) do krótkiej ścieżki, np. C:\\Programy."
)


def tools_help(frozen: bool) -> str:
    """Stała podpowiedź w Ustawieniach (karta „Narzędzia pomiarów”)."""
    if frozen:
        return (
            "Node.js, Lighthouse i Chromium są dołączone do programu. Jeśli któregoś brakuje, "
            "rozpakuj ponownie pełny katalog „Audytowanie Stron” (razem z podkatalogiem "
            "_internal) do krótkiej ścieżki, np. C:\\Programy."
        )
    return f"Instalacja brakujących narzędzi: {install_hints(False)[1]} Szczegóły w README."


def install_hints(frozen: bool) -> tuple[str, str, str]:
    """Instrukcje naprawy brakującego Node.js, Lighthouse i Chromium (źródła albo EXE)."""
    if frozen:
        return (
            "Zainstaluj Node.js w wersji LTS (co najmniej 22.19) ze strony https://nodejs.org "
            "albo rozpakuj ponownie program (Node.js jest dołączony do katalogu programu).",
            f"Brakuje Lighthouse w katalogu programu. {REINSTALL_HINT}",
            f"Brakuje przeglądarki Chromium w katalogu programu. {REINSTALL_HINT}",
        )
    return (
        "Zainstaluj Node.js w wersji LTS (co najmniej 22.19) ze strony https://nodejs.org "
        "albo wskaż plik node.exe w zmiennej AUDYT_STRON_PUBLIC_NODE.",
        "Zainstaluj Lighthouse w katalogu projektu: scripts\\install_tools.bat "
        "(albo: cd tools\\node && npm ci).",
        "Zainstaluj przeglądarkę: .venv\\Scripts\\python -m playwright install chromium.",
    )


INSTALL_NODE, INSTALL_LIGHTHOUSE, INSTALL_CHROMIUM = install_hints(is_frozen())
_lock = threading.Lock()
_cached: LighthouseTools | None = None


def tools_dir() -> Path:
    override = os.environ.get(TOOLS_ENV)
    if override:
        return Path(override)
    # Źródła: <projekt>/tools; wydanie Windows: <katalog programu>/_internal/tools.
    return bundle_dir() / "tools"


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


def _bundled_node() -> str | None:
    """Node.js dołączony do pakietu Playwright (także w wydaniu Windows)."""
    try:
        import playwright
    except ImportError:
        return None
    executable = "node.exe" if sys.platform == "win32" else "node"
    bundled = Path(playwright.__file__).parent / "driver" / executable
    return str(bundled) if bundled.exists() else None


def _node_candidates() -> list[str]:
    candidates = []
    override = os.environ.get(NODE_ENV)
    if override:
        candidates.append(override)
    bundled = _bundled_node()
    if bundled and is_frozen():
        # Wydanie Windows: najpierw sprawdzona wersja z katalogu programu (samowystarczalność),
        # systemowy Node.js tylko awaryjnie.
        candidates.append(bundled)
    found = shutil.which("node")
    if found:
        candidates.append(found)
    if bundled:  # uruchomienie ze źródeł: Node.js z Playwright awaryjnie
        candidates.append(bundled)
    return list(dict.fromkeys(candidates))


def _node_version(path: str) -> str:
    try:
        completed = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def browser_root() -> Path:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom and custom != "0":
        return Path(custom)
    return bundled_browsers_dir()


def find_chromium() -> str | None:
    for name in CHROME_ENVS:
        value = os.environ.get(name)
        if value and Path(value).exists():
            return value
    patterns = {
        "win32": ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe"),
        "darwin": ("chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",),
    }.get(sys.platform, ("chromium-*/chrome-linux*/chrome",))
    root = browser_root()
    found: list[tuple[int, str]] = []
    for pattern in patterns:
        for path in glob.glob(str(root / pattern)):
            revision = re.search(r"chromium-(\d+)", path)
            found.append((int(revision.group(1)) if revision else 0, path))
    return max(found)[1] if found else None


def _chrome_version(path: str) -> str:
    manifest = next(iter(Path(path).parent.glob("*.manifest")), None)  # Windows: 153.0.x.manifest
    if manifest is not None and re.match(r"\d+\.", manifest.name):
        return manifest.name.removesuffix(".manifest")
    revision = re.search(r"chromium-(\d+)", path)
    return f"Playwright r{revision.group(1)}" if revision else ""


@dataclass(frozen=True)
class LighthouseTools:
    node: str | None = None
    node_version: str = ""
    cli: str | None = None
    lighthouse_version: str = ""
    chrome: str | None = None
    chrome_version: str = ""
    problems: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return not self.problems and bool(self.node and self.cli and self.chrome)

    @property
    def description(self) -> str:
        if not self.available:
            return "Lighthouse niedostępny: " + " ".join(self.problems)
        return (
            f"Lighthouse {self.lighthouse_version} · Node.js {self.node_version} · "
            f"Chromium {self.chrome_version}"
        )

    @classmethod
    def detect(cls, *, refresh: bool = False) -> LighthouseTools:
        global _cached
        with _lock:
            if _cached is None or refresh:
                _cached = cls._detect()
                log.info("Narzędzia Lighthouse: %s", _cached.description)
            return _cached

    @classmethod
    def _detect(cls) -> LighthouseTools:
        problems: list[str] = []
        node = None
        node_version = ""
        for candidate in _node_candidates():
            version = _node_version(candidate)
            if version and _version_tuple(version) >= MIN_NODE:
                node, node_version = candidate, version.lstrip("v")
                break
            if version and not node_version:
                node_version = version.lstrip("v")
        if node is None:
            if node_version:
                problems.append(
                    f"Node.js {node_version} jest za stary (wymagany co najmniej "
                    f"{MIN_NODE[0]}.{MIN_NODE[1]}). {INSTALL_NODE}"
                )
            else:
                problems.append(f"Nie znaleziono Node.js. {INSTALL_NODE}")
        cli_path = os.environ.get(LIGHTHOUSE_ENV) or str(
            tools_dir() / "node" / "node_modules" / "lighthouse" / "cli" / "index.js"
        )
        cli: str | None = cli_path if Path(cli_path).is_file() else None
        lighthouse_version = ""
        if cli is None:
            problems.append(f"Nie znaleziono Lighthouse ({cli_path}). {INSTALL_LIGHTHOUSE}")
        else:
            package = Path(cli).parents[1] / "package.json"
            try:
                lighthouse_version = json.loads(package.read_text(encoding="utf-8"))["version"]
            except (OSError, ValueError, KeyError):
                lighthouse_version = "?"
        chrome = find_chromium()
        if chrome is None:
            problems.append(f"Nie znaleziono przeglądarki Chromium. {INSTALL_CHROMIUM}")
        return cls(
            node=node,
            node_version=node_version,
            cli=cli,
            lighthouse_version=lighthouse_version,
            chrome=chrome,
            chrome_version=_chrome_version(chrome) if chrome else "",
            problems=tuple(problems),
        )
