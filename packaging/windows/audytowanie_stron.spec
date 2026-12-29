# -*- mode: python ; coding: utf-8 -*-
# Etap 26: specyfikacja PyInstaller wydania Windows programu „Audytowanie Stron”.
#
# Uruchamiana wyłącznie przez scripts/build_windows.py (ustawia AUDYT_STRON_PUBLIC_VERSION_FILE).
# Tryb katalogowy (onedir): „Audytowanie Stron.exe” + podkatalog _internal. Przeglądarki
# Playwright (ms-playwright) i Lighthouse (tools/node) dokłada skrypt budowy po PyInstallerze –
# to tysiące gotowych plików, które nie wymagają analizy zależności.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]  # noqa: F821 – SPECPATH dostarcza PyInstaller
SRC = ROOT / "src"
PACKAGE = SRC / "audyt_stron"
APP_NAME = "Audytowanie Stron"
ICON = PACKAGE / "resources" / "icons" / "app.ico"
VERSION_FILE = os.environ["AUDYT_STRON_PUBLIC_VERSION_FILE"]

datas = [(str(PACKAGE / "resources"), "audyt_stron/resources")]
# Sterownik Playwright: node.exe i pakiet JS (renderowanie stron, axe-core na renderowanym DOM).
datas += collect_data_files("playwright", excludes=["**/.local-browsers/**"])
hiddenimports = collect_submodules("playwright") + ["audyt_stron.ui.selftest"]
excludes = [
    "tkinter",
    "_tkinter",
    "pytest",
    "_pytest",
    "tests",
    "PIL",
    "pyrefly",
    "ruff",
    "setuptools",
    "pip",
    "IPython",
    "numpy",
    "matplotlib",
    "PySide6.QtVirtualKeyboard",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "main.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
# Qt hooks collect an optional virtual keyboard plugin even for QWidget-only apps.
# This plugin is GPLv3/commercial-only and is not required by Audytowanie Stron.
a.binaries = [entry for entry in a.binaries if "virtualkeyboard" not in entry[0].lower()]
a.datas = [entry for entry in a.datas if "virtualkeyboard" not in entry[0].lower()]
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # aplikacja okienkowa – bez okna konsoli
    disable_windowed_traceback=False,
    icon=str(ICON),
    version=VERSION_FILE,
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)
