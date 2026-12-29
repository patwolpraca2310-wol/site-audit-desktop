"""Odczyt skrótu w skrypcie odbioru wydania obsługuje Unicode (IShellLinkW), nie WScript.Shell.

Obiekt COM WScript.Shell czyta ścieżki przez stronę kodową ANSI i zamienia polskie litery na
najbliższe odpowiedniki, gdy strona kodowa systemu ich nie zawiera. Skrypt odbioru porównuje
cel skrótu ze ścieżką programu, więc takie zniekształcenie dawałoby fałszywy wynik.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from scripts import release_acceptance
from tests.test_packaging import UNICODE_FOLDER, run_shortcut

from audyt_stron.config import APP_EXE_NAME, APP_NAME

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="tylko Windows")

POLISH_FOLDER = "Program – zażółć gęślą jaźń ŻÓŁĆ"


def make_shortcut(tmp_path: Path, folder: str) -> tuple[Path, Path, Path]:
    program = tmp_path / folder / APP_NAME
    program.mkdir(parents=True)
    exe = program / APP_EXE_NAME
    exe.write_bytes(b"MZ")
    desktop = tmp_path / "Pulpit"
    desktop.mkdir()
    result = run_shortcut("-Target", str(exe), "-Destination", str(desktop))
    assert result.returncode == 0, result.stderr
    return desktop / f"{APP_NAME} (Public).lnk", exe, program


@windows_only
@pytest.mark.parametrize("folder", [POLISH_FOLDER, UNICODE_FOLDER], ids=["polskie", "spoza-ansi"])
def test_read_shortcut_returns_exact_unicode_paths(tmp_path: Path, folder: str) -> None:
    link, exe, program = make_shortcut(tmp_path, folder)
    info = release_acceptance.read_shortcut(link)
    assert Path(info["t"]) == exe
    assert Path(info["w"]) == program
    assert info["i"] == f"{exe},0"
    assert info["a"] == ""


@windows_only
def test_read_shortcut_missing_file_gives_empty_result(tmp_path: Path) -> None:
    assert release_acceptance.read_shortcut(tmp_path / "brak.lnk") == {}


def test_release_acceptance_no_longer_uses_wscript_shell_objects() -> None:
    code = Path(release_acceptance.__file__).read_text(encoding="utf-8")
    assert "New-Object -ComObject WScript.Shell" not in code
    assert "IShellLinkW" in code
