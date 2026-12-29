"""Etapy 25–26: branding, zasoby i ścieżki wydania Windows, konfiguracja budowy, skrót, autotest.

Testy budowy nie uruchamiają PyInstallera (trwa to kilka minut i zajmuje ~1 GB). Testy gotowego
EXE (``dist\\Audytowanie Stron``) są opcjonalne: uruchamiają się przy
``AUDYT_STRON_PUBLIC_BUILD_TESTS=1`` po zbudowaniu programu skryptem ``scripts/build_windows.py``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from tests.ai_analysis_fakes import MemoryCredentialStore

from audyt_stron import __version__, paths
from audyt_stron.config import APP_AI_NOTE, APP_EXE_NAME, APP_ID, APP_NAME, APP_SUMMARY
from audyt_stron.core.perf import tools
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.settings import SettingsView

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "dist" / APP_NAME
EXE = BUILD / APP_EXE_NAME
SHORTCUT_SCRIPT = ROOT / "packaging" / "windows" / "create_shortcut.ps1"
build_tests = pytest.mark.skipif(
    os.environ.get("AUDYT_STRON_PUBLIC_BUILD_TESTS") != "1" or not EXE.is_file(),
    reason="testy gotowego EXE: AUDYT_STRON_PUBLIC_BUILD_TESTS=1 po scripts/build_windows.py",
)
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="tylko Windows")


def build_module():  # noqa: ANN201 – moduł skryptu budowy (katalog scripts)
    from scripts import build_windows

    return build_windows


# --- branding ------------------------------------------------------------------------------------


def test_product_name_identity_and_version() -> None:
    assert APP_NAME == "Audytowanie Stron" and APP_EXE_NAME == "Audytowanie Stron.exe"
    assert APP_ID == "AudytowanieStronPublic"  # techniczna nazwa danych użytkownika bez zmian
    assert len(__version__.split(".")) == 3 and all(p.isdigit() for p in __version__.split("."))


@pytest.mark.usefixtures("qapp")
def test_application_display_name_and_version() -> None:
    assert QApplication.applicationDisplayName() == APP_NAME
    assert QApplication.applicationVersion() == __version__


def test_about_card_shows_name_version_description_and_ai_note(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    try:
        window.navigate_to("settings")
        view = window.view("settings")
        assert isinstance(view, SettingsView)
        assert view.about_name.text() == APP_NAME
        assert view.about_version.text() == f"Wersja {__version__}"
        assert view.about_summary.text() == APP_SUMMARY
        assert "SEO" in APP_SUMMARY and "interpretacja AI" in APP_SUMMARY
        assert view.about_ai.text() == APP_AI_NOTE and "nie zmienia" in APP_AI_NOTE
        assert "Python" in view.about_technologies.text()
        assert "PySide6" in view.about_technologies.text()
        assert "uruchomienie ze źródeł" in view.about_technologies.text()
        assert view.tools_help.text() == tools.tools_help(False)
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_app_ico_has_all_windows_sizes() -> None:
    data = paths.APP_ICON_ICO.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert reserved == 0 and kind == 1
    sizes = []
    for index in range(count):
        width, height = struct.unpack_from("<BB", data, 6 + 16 * index)
        sizes.append((width or 256, height or 256))
    assert sorted(size for size, _ in sizes) == sorted(paths.APP_ICON_ICO_SIZES)
    for size in paths.APP_ICON_PNG_SIZES:
        assert paths.app_icon_png_path(size).is_file()


def test_reports_carry_product_name_and_version() -> None:
    from tests.report_fixtures import page_snapshot

    from audyt_stron.core.reporting import (
        ReportRequest,
        ReportSettings,
        ReportType,
        generate_report,
    )

    for settings in (ReportSettings(), ReportSettings(report_type=ReportType.SALES)):
        html = generate_report(ReportRequest(page_snapshot(), settings)).html
        assert f'content="Audytowanie Stron {__version__}"' in html
        assert f"Audytowanie Stron {__version__}" in html


# --- ścieżki i narzędzia w wydaniu Windows -------------------------------------------------------


def frozen(monkeypatch: pytest.MonkeyPatch, bundle: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)


def test_bundle_dir_from_sources_and_from_exe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert not paths.is_frozen()
    assert paths.bundle_dir() == ROOT
    assert tools.tools_dir() == ROOT / "tools"
    frozen(monkeypatch, tmp_path / "_internal")
    assert paths.is_frozen()
    assert paths.bundle_dir() == tmp_path / "_internal"
    assert tools.tools_dir() == tmp_path / "_internal" / "tools"
    assert paths.bundled_browsers_dir() == tmp_path / "_internal" / "ms-playwright"


def test_local_browsers_in_source_and_exe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # setenv zapamiętuje pierwotny stan zmiennej, więc wartość ustawiona przez
    # configure_bundled_runtime() nie przecieknie do kolejnych testów.
    monkeypatch.setenv(paths.BROWSERS_ENV, "")
    monkeypatch.delenv(paths.BROWSERS_ENV)
    original_bundle_dir = paths.bundle_dir
    monkeypatch.setattr(paths, "bundle_dir", lambda: tmp_path)
    paths.configure_bundled_runtime()  # brak przeglądarek w źródłach
    assert paths.BROWSERS_ENV not in os.environ
    source_browsers = tmp_path / "tools" / "ms-playwright"
    source_browsers.mkdir(parents=True)
    paths.configure_bundled_runtime()
    assert os.environ[paths.BROWSERS_ENV] == str(source_browsers)
    monkeypatch.delenv(paths.BROWSERS_ENV)
    monkeypatch.setattr(paths, "bundle_dir", original_bundle_dir)
    bundle = tmp_path / "_internal"
    frozen(monkeypatch, bundle)
    paths.configure_bundled_runtime()  # brak katalogu – bez zmian
    assert paths.BROWSERS_ENV not in os.environ
    (bundle / "ms-playwright" / "chromium-1" / "chrome-win64").mkdir(parents=True)
    (bundle / "ms-playwright" / "chromium-1" / "chrome-win64" / "chrome.exe").write_bytes(b"")
    paths.configure_bundled_runtime()
    assert os.environ[paths.BROWSERS_ENV] == str(bundle / "ms-playwright")
    assert tools.find_chromium() == str(
        bundle / "ms-playwright" / "chromium-1" / "chrome-win64" / "chrome.exe"
    )
    monkeypatch.setenv(paths.BROWSERS_ENV, str(tmp_path / "wlasne"))
    paths.configure_bundled_runtime()  # wybór użytkownika nie jest nadpisywany
    assert os.environ[paths.BROWSERS_ENV] == str(tmp_path / "wlasne")


def test_missing_tools_messages_for_exe_users() -> None:
    for text in tools.install_hints(True):
        assert ".venv" not in text and "pip install" not in text
    node, lighthouse, chromium = tools.install_hints(True)
    assert "katalogu programu" in lighthouse and "katalogu programu" in chromium
    assert "krótkiej ścieżki" in lighthouse  # limit długości ścieżek Windows
    assert "nodejs.org" in node
    assert ".venv" in tools.install_hints(False)[2]  # źródła: instrukcja dla programisty


def test_tools_card_help_matches_edition() -> None:
    source = tools.tools_help(False)
    assert "install_tools.bat" in source and "README" in source
    exe = tools.tools_help(True)  # narzędzia są w paczce – bez „Brakuje …” przy każdym starcie
    assert "dołączone do programu" in exe and "Brakuje" not in exe and "README" not in exe


def test_exe_prefers_bundled_node(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(tools.NODE_ENV, raising=False)
    monkeypatch.setattr(tools, "_bundled_node", lambda: "C:/program/_internal/node.exe")
    monkeypatch.setattr(tools.shutil, "which", lambda name: "C:/Program Files/nodejs/node.exe")
    assert tools._node_candidates()[0] == "C:/Program Files/nodejs/node.exe"  # źródła
    monkeypatch.setattr(tools, "is_frozen", lambda: True)
    assert tools._node_candidates()[0] == "C:/program/_internal/node.exe"  # EXE


def test_user_data_never_goes_to_program_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    frozen(monkeypatch, tmp_path / "program" / "_internal")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profil"))
    for path in (paths.user_data_dir(), paths.settings_file_path(), paths.log_file_path()):
        assert tmp_path / "profil" in path.parents
        assert tmp_path / "program" not in path.parents


# --- konfiguracja budowy -------------------------------------------------------------------------


def test_version_resource_describes_product() -> None:
    build = build_module()
    assert build.version_tuple("2.6.0") == (2, 6, 0, 0)
    text = build.version_file_text("2.6.0")
    for expected in (
        "StringStruct('ProductName', 'Audytowanie Stron')",
        "StringStruct('FileDescription', 'Audytowanie Stron')",
        "StringStruct('FileVersion', '2.6.0')",
        "StringStruct('ProductVersion', '2.6.0')",
        "StringStruct('OriginalFilename', 'Audytowanie Stron.exe')",
        "filevers=(2, 6, 0, 0)",
    ):
        assert expected in text
    assert "CompanyName" not in text and "LegalCopyright" not in text
    if importlib.util.find_spec("PyInstaller") is not None:  # zasób parsuje się w PyInstallerze
        namespace: dict[str, object] = {}
        exec("from PyInstaller.utils.win32.versioninfo import *", namespace)  # noqa: S102
        info = eval(text, namespace)  # noqa: S307 – tekst generowany przez skrypt budowy
        assert "Audytowanie Stron" in str(info)


def test_spec_builds_windowed_onedir_with_icon_and_without_tests() -> None:
    spec = (ROOT / "packaging" / "windows" / "audytowanie_stron.spec").read_text(encoding="utf-8")
    assert "console=False" in spec and "exclude_binaries=True" in spec and "COLLECT(" in spec
    assert 'APP_NAME = "Audytowanie Stron"' in spec and '"app.ico"' in spec
    for excluded in ('"tests"', '"pytest"', '"_pytest"'):
        assert excluded in spec
    assert '"audyt_stron/resources"' in spec and 'collect_submodules("playwright")' in spec


def test_required_browsers_follow_installed_playwright() -> None:
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright nie jest zainstalowany")
    build = build_module()
    names = build.required_browser_dirs(build.playwright_manifest())
    assert any(name.startswith("chromium-") for name in names)
    assert any(name.startswith("chromium_headless_shell-") for name in names)
    assert not any(name.startswith(("firefox", "webkit")) for name in names)


def test_build_cleans_only_its_own_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = build_module()
    for forbidden in (
        ROOT / "src",
        ROOT / "dist",
        ROOT / "build",
        Path(os.environ.get("LOCALAPPDATA", str(tmp_path))) / "AudytowanieStronPublic",
    ):
        with pytest.raises(build.BuildError):
            build.safe_clean(forbidden)
    work, app_dir = build.own_output_dirs(ROOT / "dist")
    assert work == ROOT / "build" / "pyinstaller" and app_dir == ROOT / "dist" / build.APP_NAME
    # The test base directory may itself be inside the public project. Simulate a sibling.
    monkeypatch.setattr(build, "ROOT", tmp_path / "project")
    with pytest.raises(build.BuildError):
        build.safe_clean(tmp_path / build.APP_NAME)


def test_secret_scan_detects_keys_and_test_markers() -> None:
    build = build_module()
    from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY

    assert build.scan_secrets(GEMINI_KEY.encode())
    assert build.scan_secrets(DEEPSEEK_KEY.encode())
    assert build.scan_secrets(b"Authorization: Bearer abcdefghijklmnopqrstuvwxyz")
    assert build.scan_secrets(b"Klucz API (fikcyjny-klucz-testowy)") or build.scan_secrets(
        b"fikcyjny-klucz"
    )
    assert build.scan_secrets(b"x-goog-api-key, Authorization: Bearer <klucz>") == []
    source = (ROOT / "src" / "audyt_stron").rglob("*.py")
    assert all(build.scan_secrets(path.read_bytes()) == [] for path in source)


def test_build_requirements_are_reported_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    build = build_module()
    monkeypatch.setattr(build.importlib.util, "find_spec", lambda name: None)
    problems = build.check_requirements()
    assert any("PyInstaller" in item and "requirements-build.txt" in item for item in problems)
    assert any("Playwright" in item for item in problems)


def test_install_path_limit_follows_deepest_bundled_file(tmp_path: Path) -> None:
    build = build_module()
    app = tmp_path / "app"
    deep = app / "_internal" / "tools" / "node" / "node_modules" / "@zakres" / "pakiet" / "plik.js"
    deep.parent.mkdir(parents=True)
    deep.write_text("x", encoding="utf-8")
    (app / APP_EXE_NAME).write_bytes(b"MZ")
    length, name = build.longest_relative_path(app)
    assert name == str(deep.relative_to(app)) and length == len(name)
    assert build.max_install_dir_length(length) + 1 + length + 1 == build.WINDOWS_MAX_PATH
    assert build.max_install_dir_length(168) == 90


# --- skrót na pulpicie (w odizolowanym katalogu) -------------------------------------------------


def run_shortcut(*args: str, shell: str = "powershell") -> subprocess.CompletedProcess[str]:
    command = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    return subprocess.run(
        [*command, str(SHORTCUT_SCRIPT), *args], capture_output=True, text=True, check=False
    )


# Odczyt skrótu przez IShellLinkW (Unicode), niezależnie od testowanego skryptu. Obiekt COM
# WScript.Shell czyta i zapisuje przez ANSI, więc na maszynie z inną stroną kodową (np. 1252)
# zamieniałby polskie litery w ścieżce na ich najbliższe odpowiedniki.
READ_SHORTCUT_SCRIPT = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
namespace TestSkrot {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    internal class CoLink { }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("000214F9-0000-0000-C000-000000000046")]
    internal interface ILink {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder f,
            int c, IntPtr d, uint fl);
        void GetIDList(out IntPtr p);
        void SetIDList(IntPtr p);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder n, int c);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string n);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder d, int c);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string d);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder a, int c);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string a);
        void GetHotkey(out short h);
        void SetHotkey(short h);
        void GetShowCmd(out int s);
        void SetShowCmd(int s);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder i,
            int c, out int x);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string i, int x);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string p, uint r);
        void Resolve(IntPtr h, uint f);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string f);
    }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("0000010B-0000-0000-C000-000000000046")]
    internal interface IFile {
        void GetClassID(out Guid g);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string f, uint m);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string f,
            [MarshalAs(UnmanagedType.Bool)] bool r);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string f);
    }
    public static class Reader {
        public static string[] Read(string link) {
            ILink l = (ILink)new CoLink();
            ((IFile)l).Load(link, 0);
            StringBuilder t = new StringBuilder(32768), w = new StringBuilder(32768);
            StringBuilder i = new StringBuilder(32768);
            int index;
            l.GetPath(t, t.Capacity, IntPtr.Zero, 4);
            l.GetWorkingDirectory(w, w.Capacity);
            l.GetIconLocation(i, i.Capacity, out index);
            return new string[] { t.ToString(), w.ToString(), i.ToString() + "," + index };
        }
    }
}
'@
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$r = [TestSkrot.Reader]::Read($env:LINK)
@{t = $r[0]; w = $r[1]; i = $r[2]} | ConvertTo-Json
"""


def read_shortcut(link: Path) -> dict[str, str]:
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", READ_SHORTCUT_SCRIPT],
        capture_output=True,
        check=True,
        env=dict(os.environ, LINK=str(link)),
    ).stdout.decode("utf-8")
    return json.loads(output)


@windows_only
def test_shortcut_script_creates_link_without_touching_others(tmp_path: Path) -> None:
    program = tmp_path / "Program – zażółć" / APP_NAME
    program.mkdir(parents=True)
    exe = program / APP_EXE_NAME
    exe.write_bytes(b"MZ")
    desktop = tmp_path / "Pulpit testowy"
    desktop.mkdir()
    other = desktop / "Inny program.lnk"
    other.write_bytes(b"nie ruszac")
    result = run_shortcut("-Target", str(exe), "-Destination", str(desktop))
    assert result.returncode == 0, result.stderr
    link = desktop / f"{APP_NAME} (Public).lnk"
    info = read_shortcut(link)
    assert Path(info["t"]) == exe and Path(info["w"]) == program
    assert info["i"].lower().startswith(str(exe).lower()) and info["i"].endswith(",0")
    assert other.read_bytes() == b"nie ruszac"
    again = run_shortcut("-Target", str(exe), "-Destination", str(desktop))
    assert again.returncode == 0  # ten sam program – bez zmian
    elsewhere = program / "inny.exe"
    elsewhere.write_bytes(b"MZ")
    refused = run_shortcut("-Target", str(elsewhere), "-Destination", str(desktop))
    assert refused.returncode == 2 and Path(read_shortcut(link)["t"]) == exe
    forced = run_shortcut("-Target", str(elsewhere), "-Destination", str(desktop), "-Force")
    assert forced.returncode == 0 and Path(read_shortcut(link)["t"]) == elsewhere


# Katalog z nazwami spoza każdej zachodniej strony kodowej ANSI (cyrylica, CJK, polskie litery):
# skrót musi zachować ścieżkę dokładnie, niezależnie od ustawień systemu.
UNICODE_FOLDER = "Программа 日本 zażółć gęślą jaźń"


def shortcut_round_trip(tmp_path: Path, shell: str) -> None:
    program = tmp_path / UNICODE_FOLDER / APP_NAME
    program.mkdir(parents=True)
    exe = program / APP_EXE_NAME
    exe.write_bytes(b"MZ")
    desktop = tmp_path / "Pulpit"
    desktop.mkdir()
    result = run_shortcut("-Target", str(exe), "-Destination", str(desktop), shell=shell)
    assert result.returncode == 0, result.stderr
    info = read_shortcut(desktop / f"{APP_NAME} (Public).lnk")
    assert Path(info["t"]) == exe and Path(info["w"]) == program
    assert info["i"] == f"{exe},0"
    again = run_shortcut("-Target", str(exe), "-Destination", str(desktop), shell=shell)
    assert again.returncode == 0  # ten sam program, także ze znakami spoza ANSI
    elsewhere = program / "inny.exe"
    elsewhere.write_bytes(b"MZ")
    refused = run_shortcut("-Target", str(elsewhere), "-Destination", str(desktop), shell=shell)
    assert refused.returncode == 2


@windows_only
def test_shortcut_script_keeps_characters_outside_ansi_code_page(tmp_path: Path) -> None:
    shortcut_round_trip(tmp_path, "powershell")  # Windows PowerShell 5.1


@windows_only
@pytest.mark.skipif(
    shutil.which("pwsh") is None, reason="PowerShell 7 (pwsh) nie jest zainstalowany"
)
def test_shortcut_script_works_in_powershell_7(tmp_path: Path) -> None:
    shortcut_round_trip(tmp_path, "pwsh")


@windows_only
def test_shortcut_script_reports_missing_program(tmp_path: Path) -> None:
    result = run_shortcut("-Target", str(tmp_path / "brak.exe"), "-Destination", str(tmp_path))
    assert result.returncode != 0 and not list(tmp_path.glob("*.lnk"))


# --- autotest instalacji (ze źródeł) -------------------------------------------------------------


def test_self_test_without_audit_checks_navigation_and_ai_section(
    qapp: QApplication, tmp_path: Path
) -> None:
    from audyt_stron.app import parse_options
    from audyt_stron.ui.selftest import run_self_test

    options = parse_options(["program", "--self-test", str(tmp_path / "w.json"), "-style", "x"])
    assert options.self_test == tmp_path / "w.json" and options.url == ""
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    code = run_self_test(qapp, window, tmp_path / "w.json")
    result = json.loads((tmp_path / "w.json").read_text(encoding="utf-8"))
    window.deleteLater()
    qapp.processEvents()
    assert code == 0 and result["ok"] and result["version"] == __version__
    navigation = result["navigation"]
    assert all(navigation[key]["ok"] for key in ("dashboard", "new_audit", "history", "settings"))
    assert navigation["ai_section"]["key_status"] == {
        "gemini": "Brak klucza",
        "deepseek": "Brak klucza",
    }
    assert "Bez analizy AI" in navigation["model_selector"]
    assert navigation["about"]["name"] == APP_NAME
    assert navigation["about"]["version"] == f"Wersja {__version__}"
    assert navigation["version_labels"] == [f"Wersja {__version__}"]  # pasek boczny i karta
    assert Path(result["screenshot"]).is_file()
    assert result["checks"] and not result["failed"]


# --- test akceptacyjny wydania (Etap 27) – pomocnicy autotestu -----------------------------------


@pytest.mark.usefixtures("qapp")
def test_layout_check_finds_clipped_text_and_horizontal_overflow() -> None:
    from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

    from audyt_stron.ui.selftest import layout_problems

    root = QWidget()
    root.resize(300, 200)
    layout = QVBoxLayout(root)
    clipped = QLabel("Bardzo długi tekst etykiety, który nie zmieści się w wąskim polu")
    clipped.setFixedWidth(60)
    layout.addWidget(clipped)
    area = QScrollArea()
    inner = QWidget()
    inner.setMinimumWidth(900)
    area.setWidget(inner)
    area.setWidgetResizable(True)
    layout.addWidget(area)
    root.show()
    QApplication.processEvents()
    problems = layout_problems(root)
    root.close()
    assert any(item.startswith("obcięty tekst") for item in problems)
    assert any(item.startswith("przepełnienie w poziomie") for item in problems)
    fine = QWidget()
    QVBoxLayout(fine).addWidget(QLabel("Krótko"))
    fine.resize(300, 100)
    fine.show()
    QApplication.processEvents()
    assert layout_problems(fine) == []
    fine.close()


def test_save_dialog_answer_is_restored(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QFileDialog

    from audyt_stron.ui.selftest import save_dialog_answer

    original = QFileDialog.getSaveFileName
    with save_dialog_answer(tmp_path / "raport.html"):
        assert QFileDialog.getSaveFileName(None, "", "", "") == (str(tmp_path / "raport.html"), "")
    assert QFileDialog.getSaveFileName == original


def test_unknown_self_test_scenario_is_reported(qapp: QApplication, tmp_path: Path) -> None:
    from audyt_stron.app import parse_options
    from audyt_stron.ui.selftest import SCENARIOS, run_self_test

    options = parse_options(["p", "--self-test", "w.json", "--scenario", "ui", "--size", "980x640"])
    assert options.scenario == "ui" and options.size == "980x640"
    assert {"strona", "witryna", "historia", "anulowanie", "ai", "klucze", "ui"} <= set(SCENARIOS)
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    code = run_self_test(qapp, window, tmp_path / "w.json", scenario="nie-ma-takiego")
    window.deleteLater()
    qapp.processEvents()
    result = json.loads((tmp_path / "w.json").read_text(encoding="utf-8"))
    assert code == 1 and not result["ok"] and "nieznany scenariusz" in result["errors"][0]


def test_credentials_scenario_cleans_up_test_entry(
    qapp: QApplication, tmp_path: Path, credential_store: MemoryCredentialStore
) -> None:
    from audyt_stron.ui.selftest import run_self_test

    store = credential_store  # conftest: magazyn w pamięci zamiast Credential Manager
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    code = run_self_test(qapp, window, tmp_path / "k.json", scenario="klucze")
    window.deleteLater()
    qapp.processEvents()
    result = json.loads((tmp_path / "k.json").read_text(encoding="utf-8"))
    assert code == 0 and result["ok"], result["failed"]
    assert not [target for target in store.secrets if "Test-" in target]


# --- gotowe EXE (opcjonalnie, po budowie) --------------------------------------------------------


@build_tests
def test_built_exe_is_windowed_with_product_metadata() -> None:
    build = build_module()
    verification = build.verify_bundle(BUILD)
    assert verification.gui_subsystem
    assert verification.version_strings["ProductName"] == APP_NAME
    assert verification.version_strings["FileDescription"] == APP_NAME
    assert verification.version_strings["ProductVersion"] == __version__
    assert verification.version_strings["FileVersion"] == __version__
    assert verification.ok, verification


@build_tests
def test_built_exe_starts_shows_window_and_closes(tmp_path: Path) -> None:
    from scripts.windows_smoke import launch_and_close

    result = launch_and_close(EXE, tmp_path / "dane")
    assert result["ok"], result
    assert any(APP_NAME in title for title in result["titles"])


@build_tests
def test_built_exe_audits_local_site_and_writes_reports(tmp_path: Path) -> None:
    from scripts.windows_smoke import local_site, self_test

    with local_site() as url:
        result = self_test(EXE, tmp_path / "dane", tmp_path / "autotest", url)
    assert result["ok"], result
    report = result["report"]
    assert report["frozen"] and report["version"] == __version__
    about = report["navigation"]["about"]
    assert about["version"] == f"Wersja {__version__}"
    assert "wydanie Windows (EXE)" in about["technologies"]
    assert about["tools_help"] == tools.tools_help(True)
    assert report["tools"]["chromium_in_bundle"] and report["tools"]["lighthouse_available"]
    assert report["audit"]["ai_disabled"] and report["audit"]["history_records"] == 1
    assert all(item["pdf_pages"] >= 1 for item in report["audit"]["reports"].values())
    shutil.rmtree(tmp_path / "autotest", ignore_errors=True)
