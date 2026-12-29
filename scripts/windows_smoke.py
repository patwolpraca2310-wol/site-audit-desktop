"""Etap 26: testy dymne gotowego wydania Windows (uruchamiane na pliku EXE, nie na źródłach).

* ``launch_and_close`` – zwykłe uruchomienie programu (natywna platforma Qt): czy proces startuje,
  czy pojawia się główne okno z nazwą „Audytowanie Stron”, czy zamknięcie okna kończy proces z
  kodem 0 i czy sam start nie zostawia procesów Chromium ani Node.js,
* ``self_test`` – autotest instalacji wewnątrz EXE (``--self-test``): przejścia między widokami,
  sekcja AI i API bez kluczy, wykrycie dołączonych narzędzi, audyt lokalnej strony „Bez analizy
  AI” z Lighthouse i axe-core, historia, raport techniczny i sprzedażowy w HTML i PDF,
* kontrola, że program nie zapisuje niczego w katalogu instalacyjnym (dane trafiają do profilu
  użytkownika – tu: do odizolowanego katalogu testowego) i że po pracy nie zostają procesy.

Testy nie używają kluczy AI ani prawdziwych API. Strona testowa działa na 127.0.0.1 (zmienna
``AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK=1`` dotyczy wyłącznie procesu testowanego programu).
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

APP_NAME = "Audytowanie Stron"
TEST_PAGE = """<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Firma Remontowa – Kraków | autotest</title>
<meta name="description" content="Strona testowa autotestu programu Audytowanie Stron."></head>
<body><header><nav><a href="/">Start</a> <a href="/oferta.html">Oferta</a></nav></header>
<main><h1>Remonty mieszkań w Krakowie</h1>
<p>Kompleksowe remonty mieszkań i domów. Zapytaj o bezpłatną wycenę – zażółć gęślą jaźń.</p>
<img src="zdjecie.png" width="10" height="10">
<form><label>Imię <input name="imie"></label><button>Wyślij</button></form></main>
<footer><p>Telefon: 600 700 800</p></footer></body></html>
"""
WM_CLOSE = 0x0010


def bundle_processes(app_dir: Path) -> list[str]:
    """Procesy uruchomione z katalogu programu (Chromium, Node.js, sam program)."""
    command = (
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and "
        f"$_.ExecutablePath.StartsWith('{app_dir}', 'OrdinalIgnoreCase') }} | "
        "ForEach-Object { $_.ProcessId.ToString() + ':' + $_.Name }"
    )
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return [line.strip() for line in output.splitlines() if line.strip()]


def wait_for_no_processes(app_dir: Path, timeout: float = 15.0) -> list[str]:
    deadline = time.monotonic() + timeout
    while (left := bundle_processes(app_dir)) and time.monotonic() < deadline:
        time.sleep(0.5)
    return left


def window_titles(pid: int) -> list[str]:
    """Tytuły widocznych okien najwyższego poziomu należących do procesu."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    titles: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def callback(hwnd: int, _param: int) -> bool:
        owner = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            buffer = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buffer, 512)
            if buffer.value:
                titles.append(buffer.value)
        return True

    user32.EnumWindows(callback_type(callback), 0)
    return titles


def close_windows(pid: int) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    closed = 0
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def callback(hwnd: int, _param: int) -> bool:
        nonlocal closed
        owner = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            closed += 1
        return True

    user32.EnumWindows(callback_type(callback), 0)
    return closed


def program_env(data_dir: Path, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PLAYWRIGHT_BROWSERS_PATH"):
        env.pop(name, None)  # wydanie nie może zależeć od środowiska deweloperskiego
    for name in [name for name in env if name.upper().startswith("QT_")]:
        env.pop(name)  # np. QT_QPA_PLATFORM=offscreen z pytest – program ma pokazać prawdziwe okno
    env["PATH"] = os.pathsep.join(
        part for part in env.get("PATH", "").split(os.pathsep) if ".venv" not in part
    )
    env["LOCALAPPDATA"] = str(data_dir)
    # Wersja 2.8.0: test nie widzi prawdziwych kluczy AI z Credential Manager (pusty magazyn w
    # pamięci) – audyt w teście nie może wysłać płatnego zapytania. Wyjątek: scenariusz „klucze”.
    env["AUDYT_STRON_PUBLIC_ISOLATED_CREDENTIALS"] = "1"
    env.update(extra)
    return env


def launch_and_close(exe: Path, data_dir: Path, timeout: float = 90.0) -> dict[str, Any]:
    """Zwykłe uruchomienie EXE: okno, tytuł, zamknięcie, kod wyjścia, procesy."""
    app_dir = exe.parent
    started = time.monotonic()
    process = subprocess.Popen([str(exe)], env=program_env(data_dir), cwd=str(app_dir))
    result: dict[str, Any] = {"pid": process.pid}
    titles: list[str] = []
    while time.monotonic() - started < timeout and process.poll() is None:
        titles = window_titles(process.pid)
        if any(APP_NAME in title for title in titles):
            break
        time.sleep(0.25)
    result["window_seconds"] = round(time.monotonic() - started, 2)
    result["titles"] = titles
    result["window"] = any(APP_NAME in title for title in titles)
    time.sleep(2.0)  # chwila pracy okna (Dashboard) przed kontrolą procesów
    result["helper_processes_after_start"] = [
        item for item in bundle_processes(app_dir) if not item.endswith(exe.name)
    ]
    result["close_messages"] = close_windows(process.pid)
    try:
        result["exit_code"] = process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        result["exit_code"] = None
    result["leftover_processes"] = wait_for_no_processes(app_dir)
    result["ok"] = (
        result["window"]
        and result["exit_code"] == 0
        and not result["helper_processes_after_start"]
        and not result["leftover_processes"]
    )
    return result


@contextlib.contextmanager
def local_site() -> Generator[str, None, None]:
    """Statyczna strona testowa na 127.0.0.1 (losowy port)."""
    folder = Path(tempfile.mkdtemp(prefix="audyt-autotest-site-"))
    for name in ("index.html", "oferta.html"):
        (folder / name).write_text(TEST_PAGE, encoding="utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(folder), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, request: Any, client_address: Any) -> None:
            if isinstance(sys.exc_info()[1], ConnectionError):
                return  # przeglądarka zamknęła połączenie (Lighthouse) – bez znaczenia dla testu
            super().handle_error(request, client_address)

    server = Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        shutil.rmtree(folder, ignore_errors=True)


def self_test(exe: Path, data_dir: Path, out_dir: Path, url: str = "") -> dict[str, Any]:
    """Autotest instalacji wewnątrz EXE (wynik w JSON)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / "autotest.json"
    command = [str(exe), "--self-test", str(report), "--out", str(out_dir / "raporty")]
    if url:
        command += ["--url", url]
    env = program_env(data_dir, AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK="1")
    started = time.monotonic()
    completed = subprocess.run(command, env=env, cwd=str(exe.parent), timeout=1200, check=False)
    result: dict[str, Any] = {
        "exit_code": completed.returncode,
        "seconds": round(time.monotonic() - started, 1),
    }
    if report.is_file():
        result["report"] = json.loads(report.read_text(encoding="utf-8"))
    result["leftover_processes"] = wait_for_no_processes(exe.parent)
    result["ok"] = (
        completed.returncode == 0
        and bool(result.get("report", {}).get("ok"))
        and not result["leftover_processes"]
    )
    return result


def snapshot_dir(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(path.relative_to(folder)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def run_all(exe: Path, work_dir: Path, relocate: bool = False) -> dict[str, Any]:
    """Pełny zestaw testów dymnych gotowego EXE (z opcjonalną kopią w katalogu ze spacją i
    polskimi znakami)."""
    if work_dir.exists():
        shutil.rmtree(work_dir)
    data_dir = work_dir / "dane użytkownika – zażółć"
    data_dir.mkdir(parents=True)
    app_dir = exe.parent
    before = snapshot_dir(app_dir)
    result: dict[str, Any] = {"exe": str(exe)}
    result["launch"] = launch_and_close(exe, data_dir)
    with local_site() as url:
        result["self_test"] = self_test(exe, data_dir, work_dir / "autotest", url)
    after = snapshot_dir(app_dir)
    changed = sorted(set(after.items()) ^ set(before.items()))
    result["install_dir_changes"] = sorted({name for name, _value in changed})
    user_data = data_dir / "AudytowanieStronPublic"
    result["user_data_files"] = sorted(
        str(path.relative_to(user_data)) for path in user_data.rglob("*") if path.is_file()
    )
    if relocate:
        # Krótka ścieżka w katalogu tymczasowym: najgłębsze pliki paczki (node_modules Lighthouse)
        # mają ~170 znaków, a Windows bez obsługi długich ścieżek ogranicza całość do 260.
        root = Path(__file__).resolve().parents[1]
        base = Path(tempfile.mkdtemp(prefix=".r-", dir=root))
        target = base / "Kopia ąęś"
        try:
            shutil.copytree(app_dir, target)
            moved = target / exe.name
            result["relocated"] = {
                "path": str(moved),
                "path_length": len(str(target)),
                "launch": launch_and_close(moved, data_dir),
            }
            with local_site() as url:
                result["relocated"]["self_test"] = self_test(
                    moved, work_dir / "dane-kopia", work_dir / "autotest-kopia", url
                )
        finally:
            if base.resolve().parent == root.resolve():
                shutil.rmtree(base, ignore_errors=True)
    result["ok"] = (
        result["launch"]["ok"]
        and result["self_test"]["ok"]
        and not result["install_dir_changes"]
        and "history.sqlite3" not in " ".join(result["install_dir_changes"])
        and (
            not relocate
            or (result["relocated"]["launch"]["ok"] and result["relocated"]["self_test"]["ok"])
        )
    )
    return result


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    executable = root / "dist" / APP_NAME / f"{APP_NAME}.exe"
    outcome = run_all(
        executable, root / "build" / "pyinstaller" / "smoke", "--relocate" in sys.argv
    )
    text = json.dumps(outcome, ensure_ascii=False, indent=2)
    report_file = root / "build" / "pyinstaller" / "smoke-report.json"
    report_file.write_text(text, encoding="utf-8")
    print(f"Testy dymne: {'OK' if outcome['ok'] else 'BŁĄD'} – szczegóły: {report_file}")
    sys.exit(0 if outcome["ok"] else 1)
