"""Etap 27: test akceptacyjny gotowego wydania Windows – dokładnie ten EXE, który uruchamia
użytkownik (``dist\\Audytowanie Stron\\Audytowanie Stron.exe``).

Użycie (z katalogu projektu, po ``scripts\\build_windows.py``):

    .venv\\Scripts\\python.exe scripts\\release_acceptance.py [--relocate] [--skip-ui]

Przebieg (wszystko na odizolowanych katalogach danych i TEMP w ``build\\acceptance``; prawdziwe
dane użytkownika, Dokumenty, pulpit i Credential Manager są tylko odczytywane i porównywane):

1. kontrola paczki (pliki, metadane, podsystem GUI, ikona, brak testów i sekretów),
2. skrót „Audytowanie Stron” z pulpitu (cel, katalog roboczy, ikona, uruchomienie),
3. zwykły start EXE dwa razy (czas, okno, tytuł, wersja, „O programie”, brak konsoli,
   Chromium i Node.js, plików tymczasowych) – przez Windows UI Automation,
4. scenariusze autotestu w EXE na lokalnej witrynie testowej (wersje A i B): audyt strony,
   witryny (crawler, robots.txt, sitemap, renderowanie JS), historia po ponownym starcie,
   BEFORE / AFTER, AI bez kluczy, Credential Manager (wpis testowy), anulowanie, a od wersji
   2.8.0 także tryby renderowania JavaScript (z blokadą pobierania plików i service workerów),
   okno „Kod strony” i „Pobierz kod” w trybie „Kod HTML” (osobny katalog danych),
5. cykle START → AUDYT → HISTORIA → RAPORT → ZAMKNIJ i START → USTAWIENIA → HISTORIA →
   ZAMKNIJ przez UI Automation (bez myszy i klawiatury),
6. historia z jednym uszkodzonym zapisem (syntetyczna kopia bazy),
7. układ wszystkich widoków w 1360×860, 980×640 i 1920×1080 @150 %,
8. kontrola raportów HTML/PDF, danych użytkownika, plików tymczasowych, procesów i sekretów.

Wynik: ``build\\acceptance\\acceptance-report.json`` oraz podsumowanie na konsoli (UTF-8).
Bez prawdziwych kluczy AI i bez płatnych zapytań. Witryna testowa działa na 127.0.0.1
(``AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK=1`` tylko dla procesu testowanego programu).
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import http.server
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Audytowanie Stron"
APP_DIR = ROOT / "dist" / APP_NAME
WORK = ROOT / "build" / "acceptance"
UIA_SCRIPT = ROOT / "scripts" / "release_uia.ps1"
SECRET_PATTERN = re.compile(
    rb"AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z]{16,}|Bearer\s+[0-9A-Za-z._\-]{16,}"
)
MOJIBAKE = re.compile(r"Ä[…„™‚]|Å[‚›»„º]|Ã[³©]|�")
CHECK_TIMEOUT = 2400


# --- witryna testowa ------------------------------------------------------------------------------


def _png(width: int, height: int, noise: bool = False) -> bytes:
    """Prawidłowy plik PNG (szum – duży, nieściśliwy obraz do pomiaru transferu)."""
    rows = []
    for row in range(height):
        line = os.urandom(width * 3) if noise else bytes((40 + row % 120, 90, 160) * width)
        rows.append(b"\x00" + line)
    raw = zlib.compress(b"".join(rows), 1 if noise else 9)

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


LOREM = (
    "Kompleksowe remonty mieszkań i domów w Krakowie oraz okolicy. Zajmujemy się wykończeniem "
    "wnętrz pod klucz, gładziami, malowaniem, układaniem płytek i paneli, a także montażem "
    "drzwi i zabudów. Każde zlecenie zaczynamy od bezpłatnej wyceny i harmonogramu prac, a "
    "klient przez cały czas wie, na jakim etapie jest remont. Zażółć gęślą jaźń – sprawdzamy "
    "też polskie znaki w raporcie. "
)


class AcceptanceSite:
    """Lokalna witryna „Firma Remontowa” w dwóch wersjach (A – przed, B – po zmianach)."""

    def __init__(self) -> None:
        self.version = "A"
        self.requests: list[tuple[float, str]] = []
        self._lock = threading.Lock()
        self.small_png = _png(24, 16)
        self.big_png = _png(420, 360, noise=True)
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802 – nazwa z BaseHTTPRequestHandler
                site.record(self.path)
                status, headers, body, delay = site.respond(self.path)
                if delay:
                    time.sleep(delay)
                try:
                    self.send_response(status)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # klient zamknął połączenie (anulowanie, Lighthouse)

            def do_HEAD(self) -> None:  # noqa: N802
                site.record(self.path)
                status, headers, body, _delay = site.respond(self.path)
                try:
                    self.send_response(status)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                except OSError:
                    pass

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request: Any, client_address: Any) -> None:
                if isinstance(sys.exc_info()[1], ConnectionError):
                    return
                super().handle_error(request, client_address)

        self.server = Server(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> AcceptanceSite:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def record(self, path: str) -> None:
        with self._lock:
            self.requests.append((time.monotonic(), path))

    def requested(self, prefix: str, since: float = 0.0) -> list[str]:
        with self._lock:
            return [
                path
                for moment, path in self.requests
                if moment >= since and path.startswith(prefix)
            ]

    # --- treść ---

    def page(
        self, title: str, body: str, *, description: str | None = None, head: str = ""
    ) -> bytes:
        meta = f'<meta name="description" content="{description}">' if description else ""
        nav = (
            '<header><nav><a href="/">Start</a> <a href="/oferta">Oferta</a> '
            '<a href="/kontakt">Kontakt</a> <a href="/blog/">Blog</a> '
            '<a href="/aplikacja">Kalkulator</a></nav></header>'
        )
        html = (
            '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{title}</title>{meta}"
            '<link rel="stylesheet" href="/static/styl.css">'
            f"{head}</head><body>{nav}<main>{body}</main>"
            "<footer><p>Firma Remontowa Zażółć · ul. Przykładowa 1, Kraków · "
            "Telefon: 600 700 800</p></footer></body></html>"
        )
        return html.encode("utf-8")

    def respond(self, raw_path: str) -> tuple[int, dict[str, str], bytes, float]:
        path = urlsplit(raw_path).path
        html = {"Content-Type": "text/html; charset=utf-8"}
        b = self.version == "B"
        if path == "/":
            images = (
                '<img src="/img/remont-1.png" alt="Remont łazienki" width="240" height="160">'
                '<img src="/img/remont-2.png" alt="Remont kuchni" width="240" height="160">'
                '<img src="/img/duze-zdjecie.png" alt="Realizacja" width="420" height="360">'
                if b
                else '<img src="/img/remont-1.png" width="240" height="160">'
                '<img src="/img/remont-2.png" width="240" height="160">'
            )
            body = (
                "<h1>Remonty mieszkań w Krakowie</h1>"
                f"<p>{LOREM * 3}</p>{images}"
                '<p><a class="cta" href="/kontakt">Zamów bezpłatną wycenę</a></p>'
                '<ul><li><a href="/stara-oferta">Poprzednia oferta</a></li>'
                '<li><a href="/oferta?utm_source=newsletter">Oferta z newslettera</a></li>'
                '<li><a href="/oferta#cennik">Cennik</a></li>'
                f'<li><a href="{self.base}kontakt">Kontakt (pełny adres)</a></li>'
                '<li><a href="/prywatne/strefa">Strefa klienta</a></li>'
                '<li><a href="/nie-istnieje">Archiwum</a></li>'
                '<li><a href="/blog/jak-przygotowac-mieszkanie-do-remontu">Poradnik</a></li></ul>'
            )
            return (
                200,
                html,
                self.page(
                    "Remonty mieszkań Kraków – Firma Remontowa Zażółć",
                    body,
                    description="Remonty mieszkań i domów w Krakowie pod klucz – bezpłatna wycena.",
                    head='<script src="/static/app.js" defer></script>',
                ),
                0.0,
            )
        if path == "/oferta":
            title = (
                "Oferta remontowa – wykończenia wnętrz, gładzie, malowanie, płytki, panele, "
                "drzwi i zabudowy w Krakowie i okolicy – Firma Remontowa Zażółć"
                if b
                else "Oferta – Firma Remontowa Zażółć"
            )
            body = (
                f'<h1>Oferta</h1><p>{LOREM * 2}</p><h2 id="cennik">Cennik</h2>'
                "<table><tr><th>Usługa</th><th>Czas</th></tr>"
                "<tr><td>Malowanie</td><td>2 dni</td></tr></table>"
                '<p><a href="/kontakt">Zapytaj o termin</a></p>'
            )
            description = None if b else "Oferta remontowa: wykończenia, gładzie, malowanie."
            return 200, html, self.page(title, body, description=description), 0.0
        if path == "/kontakt":
            field_html = (
                '<label for="email">E-mail</label><input id="email" name="email" type="email">'
                if b
                else '<input name="email" type="email" placeholder="E-mail">'
            )
            body = (
                f"<h1>Kontakt</h1><p>{LOREM}</p>"
                f'<form action="/kontakt" method="get">{field_html}'
                '<button type="submit">Wyślij zapytanie</button></form>'
            )
            return (
                200,
                html,
                self.page("Kontakt – Firma Remontowa Zażółć", body, description="Kontakt z firmą."),
                0.0,
            )
        if path == "/blog/":
            body = (
                f"<h1>Blog</h1><p>{LOREM}</p>"
                '<a href="/blog/jak-przygotowac-mieszkanie-do-remontu">Jak przygotować '
                "mieszkanie do remontu</a>"
            )
            return 200, html, self.page("Blog – Firma Remontowa Zażółć", body), 0.0
        if path == "/blog/jak-przygotowac-mieszkanie-do-remontu":
            body = (
                "<article><h1>Jak przygotować mieszkanie do remontu</h1>"
                f"<p>{LOREM * 2}</p></article>"
            )
            return (
                200,
                html,
                self.page(
                    "Jak przygotować mieszkanie do remontu – poradnik",
                    body,
                    description="Poradnik: przygotowanie mieszkania do remontu krok po kroku.",
                ),
                0.0,
            )
        if path == "/realizacje":
            body = (
                f'<h1>Realizacje</h1><p>{LOREM}</p><img src="/img/remont-1.png" width="240" '
                'height="160">'
            )
            return (
                200,
                html,
                self.page(
                    "Realizacje – Firma Remontowa Zażółć", body, description="Nasze realizacje."
                ),
                0.0,
            )
        if path == "/aplikacja":
            spa = (
                '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                "<title>Kalkulator kosztów remontu</title>"
                '<meta name="description" content="Kalkulator kosztów remontu mieszkania.">'
                '<script src="/static/js/main.4f9a2c1b.chunk.js" defer></script></head>'
                '<body><div id="root"></div><noscript>Ta strona wymaga JavaScript.</noscript>'
                "</body></html>"
            )
            return 200, html, spa.encode("utf-8"), 0.0
        if path == "/prywatne/strefa":
            return 200, html, self.page("Strefa klienta", "<h1>Strefa klienta</h1>"), 0.0
        if path == "/stara-oferta":
            return 301, {"Location": "/oferta"}, b"", 0.0
        if path == "/robots.txt":
            body_text = f"User-agent: *\nDisallow: /prywatne/\nSitemap: {self.base}sitemap.xml\n"
            return 200, {"Content-Type": "text/plain; charset=utf-8"}, body_text.encode(), 0.0
        if path == "/sitemap.xml":
            urls = ("", "oferta", "kontakt", "blog/", "realizacje")
            items = "".join(f"<url><loc>{self.base}{item}</loc></url>" for item in urls)
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'
            )
            return 200, {"Content-Type": "application/xml"}, xml.encode(), 0.0
        if path == "/static/styl.css":
            css = b"body{font-family:Arial,sans-serif;margin:0 auto;max-width:960px;color:#222}"
            return 200, {"Content-Type": "text/css"}, css, 0.0
        if path == "/static/app.js":
            return (
                200,
                {"Content-Type": "text/javascript"},
                b"document.documentElement.dataset.ok='1';",
                0.0,
            )
        if path == "/static/js/main.4f9a2c1b.chunk.js":
            script = (
                "document.getElementById('root').innerHTML='<h1>Kalkulator kosztów remontu</h1>"
                "<p>Oblicz orientacyjny koszt remontu mieszkania: podaj metraż, standard "
                "wykończenia i zakres prac. Wynik to przedział cenowy przygotowany na podstawie "
                "naszych realizacji z ostatnich lat w Krakowie i okolicy.</p>"
                '<a href="/oferta">Zobacz pełną ofertę</a>\';'
            )
            return (
                200,
                {"Content-Type": "text/javascript; charset=utf-8"},
                script.encode("utf-8"),
                0.0,
            )
        if path in ("/img/remont-1.png", "/img/remont-2.png"):
            return 200, {"Content-Type": "image/png"}, self.small_png, 0.0
        if path == "/img/duze-zdjecie.png":
            return 200, {"Content-Type": "image/png"}, self.big_png, 0.0
        # --- anulowanie ---
        if path == "/wolna-witryna/":
            links = "".join(
                f'<a href="/wolna-witryna/strona-{index}">Strona {index}</a> '
                for index in range(40)
            )
            return (
                200,
                html,
                self.page("Wolna witryna", f"<h1>Wolna witryna</h1><p>{LOREM}</p>{links}"),
                0.0,
            )
        if path.startswith("/wolna-witryna/strona-"):
            return 200, html, self.page("Wolna podstrona", f"<h1>Podstrona</h1><p>{LOREM}</p>"), 0.7
        if path == "/wolna-strona":
            return (
                200,
                html,
                self.page(
                    "Wolna strona",
                    f"<h1>Wolna strona</h1><p>{LOREM}</p>",
                    head='<script src="/static/wolny.js"></script>',
                ),
                0.0,
            )
        if path == "/static/wolny.js":
            return 200, {"Content-Type": "text/javascript"}, b"window.wolny=1;", 15.0
        # --- wersja 2.8.0: tryb renderowania „Zawsze” (pobieranie pliku, service worker) ---
        if path == "/pobieranie":
            script = (
                "<script>document.getElementById('dodatek').innerHTML="
                "'<p>Treść dodana przez JavaScript</p>';"
                "if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/sw.js')"
                ".then(function (reg) {"
                " document.body.dataset.sw = reg ? 'registered' : 'blocked'; },"
                " function () { document.body.dataset.sw = 'blocked'; }); }"
                "var a = document.createElement('a'); a.href = '/plik-testowy.zip';"
                " a.download = 'plik-testowy-2.8.0.zip'; document.body.appendChild(a); a.click();"
                "setTimeout(function () { window.location.href = '/plik-testowy.zip'; }, 100);"
                "</script>"
            )
            body = f'<h1>Pobieranie</h1><p>{LOREM}</p><div id="dodatek"></div>{script}'
            return 200, html, self.page("Pobieranie – Firma Remontowa Zażółć", body), 0.0
        if path == "/sw.js":
            return 200, {"Content-Type": "text/javascript"}, b"self.oninstall=function(){};", 0.0
        if path == "/plik-testowy.zip":
            headers = {
                "Content-Type": "application/zip",
                "Content-Disposition": 'attachment; filename="plik-testowy-2.8.0.zip"',
            }
            return 200, headers, b"PK\x05\x06" + b"\x00" * 18, 0.0
        return 404, html, self.page("Nie znaleziono", "<h1>Nie znaleziono strony</h1>"), 0.0


# --- narzędzia --------------------------------------------------------------------------------


@dataclass
class Section:
    name: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def check(self, name: str, passed: object, detail: object = "") -> bool:
        ok = bool(passed)
        text = detail if isinstance(detail, (str, int, float, bool, type(None))) else str(detail)
        self.checks.append({"name": name, "ok": ok, "detail": text})
        return ok

    @property
    def ok(self) -> bool:
        return all(item["ok"] for item in self.checks)


def program_env(data: Path, temp: Path, **extra: str) -> dict[str, str]:
    from scripts.windows_smoke import program_env as base_env

    temp.mkdir(parents=True, exist_ok=True)
    return base_env(data, TEMP=str(temp), TMP=str(temp), **extra)


def bundle_processes() -> list[str]:
    from scripts.windows_smoke import bundle_processes as listed

    return listed(APP_DIR)


def wait_no_processes(timeout: float = 20.0) -> list[str]:
    from scripts.windows_smoke import wait_for_no_processes

    return wait_for_no_processes(APP_DIR, timeout)


def files_under(folder: Path) -> list[str]:
    if not folder.exists():
        return []
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def snapshot_tree(folder: Path) -> dict[str, tuple[int, int]]:
    if not folder.exists():
        return {}
    return {
        str(path.relative_to(folder)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def ai_requests(log: str) -> list[str]:
    """Wersja 2.8.0: zapytania do prawdziwych providerów AI w dzienniku (test nie może ich
    wysyłać – używa pustego magazynu kluczy w pamięci)."""
    return [
        line[:160]
        for line in log.splitlines()
        if "audyt_stron.core.ai.provider" in line and ": zapytanie (" in line
    ]


def log_text(data: Path) -> str:
    folder = data / "AudytowanieStronPublic" / "logs"
    parts = []
    for path in sorted(folder.glob("app.log*")):
        parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def uia(
    pid: int, steps: list[dict[str, Any]], name: str, timeout: float = 900
) -> list[dict[str, Any]]:
    folder = WORK / "uia"
    folder.mkdir(parents=True, exist_ok=True)
    plan = folder / f"{name}.json"
    output = folder / f"{name}-wynik.json"
    output.unlink(missing_ok=True)
    plan.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(UIA_SCRIPT),
            "-ProcessId",
            str(pid),
            "-Steps",
            str(plan),
            "-Output",
            str(output),
        ],
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if not output.exists():
        return [{"op": "uia", "ok": False, "error": "brak wyniku UI Automation"}]
    loaded = json.loads(output.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, list) else [loaded]


def child_processes(pid: int) -> list[str]:
    command = (
        f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | "
        "ForEach-Object { $_.Name }"
    )
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return [line.strip() for line in output.splitlines() if line.strip()]


def window_icon(pid: int) -> bool:
    """Okno programu ma ikonę (WM_GETICON albo ikona klasy okna)."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    user32.GetClassLongPtrW.restype = ctypes.c_size_t
    found: list[bool] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def callback(hwnd: int, _param: int) -> bool:
        owner = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            result = ctypes.c_size_t()
            user32.SendMessageTimeoutW(hwnd, 0x007F, 1, 0, 0x2, 2000, ctypes.byref(result))
            class_icon = user32.GetClassLongPtrW(hwnd, -14)  # GCLP_HICON
            found.append(bool(result.value) or bool(class_icon))
        return True

    user32.EnumWindows(callback_type(callback), 0)
    return any(found)


# --- 27.1 paczka ------------------------------------------------------------------------------


def check_package(report: dict[str, Any]) -> Section:
    from scripts import build_windows

    section = Section("27.1 paczka")
    exe = APP_DIR / f"{APP_NAME}.exe"
    internal = APP_DIR / "_internal"
    section.check("Audytowanie Stron.exe", exe.is_file())
    section.check("_internal", internal.is_dir())
    expected = {
        "app.ico": internal / "audyt_stron" / "resources" / "icons" / "app.ico",
        "ikony UI": internal / "audyt_stron" / "resources" / "icons" / "ui",
        "CSS raportu": internal / "audyt_stron" / "resources" / "report" / "report.css",
        "axe-core": internal / "audyt_stron" / "resources" / "vendor" / "axe-core" / "axe.min.js",
        "Playwright": internal / "playwright" / "driver" / "package" / "browsers.json",
        "Node.js": internal / "playwright" / "driver" / "node.exe",
        "Lighthouse": internal
        / "tools"
        / "node"
        / "node_modules"
        / "lighthouse"
        / "cli"
        / "index.js",
        "qwindows.dll": internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll",
        "qtbase_pl.qm": internal / "PySide6" / "translations" / "qtbase_pl.qm",
        "skrypt skrótu": APP_DIR / "create_shortcut.ps1",
        "plik .bat skrótu": APP_DIR / "Utworz skrot na pulpicie.bat",
    }
    for name, path in expected.items():
        section.check(name, path.exists(), str(path.relative_to(APP_DIR)))
    browsers = internal / "ms-playwright"
    names = sorted(item.name for item in browsers.iterdir()) if browsers.is_dir() else []
    section.data["browsers"] = names
    section.check("Chromium", any(name.startswith("chromium-") for name in names), names)
    section.check(
        "Chromium Headless Shell",
        any(name.startswith("chromium_headless_shell-") for name in names),
    )
    verification = build_windows.verify_bundle(APP_DIR)
    section.data["verification"] = verification.__dict__
    strings = verification.version_strings
    version = build_windows.app_version()
    section.check("ProductName", strings.get("ProductName") == APP_NAME, strings.get("ProductName"))
    section.check("FileDescription", strings.get("FileDescription") == APP_NAME)
    section.check("FileVersion", strings.get("FileVersion") == version, strings.get("FileVersion"))
    section.check("ProductVersion", strings.get("ProductVersion") == version)
    section.check("podsystem GUI", verification.gui_subsystem)
    section.check("brak brakujących plików", not verification.missing, verification.missing)
    section.check(
        "brak testów, .venv, baz, logów", not verification.forbidden, verification.forbidden[:5]
    )
    section.check("brak modułów testów w PYZ", not verification.pyz_test_modules)
    section.check("brak kluczy API", not verification.secrets, verification.secrets[:5])
    section.check("ikona EXE = app.ico", exe_icon_matches(exe, expected["app.ico"]))
    report["version"] = version
    return section


def exe_icon_matches(exe: Path, ico: Path) -> bool:
    import pefile

    data = ico.read_bytes()
    _reserved, _kind, count = struct.unpack_from("<HHH", data, 0)
    images = []
    for index in range(count):
        size, offset = struct.unpack_from("<II", data, 6 + 16 * index + 8)
        images.append(data[offset : offset + size])
    image = pefile.PE(str(exe), fast_load=True)
    image.parse_data_directories(
        directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
    )
    resources: list[bytes] = []
    root = getattr(image, "DIRECTORY_ENTRY_RESOURCE", None)
    for entry in getattr(root, "entries", []):
        if entry.id != pefile.RESOURCE_TYPE["RT_ICON"]:
            continue
        for item in entry.directory.entries:
            for language in item.directory.entries:
                struct_data = language.data.struct
                resources.append(bytes(image.get_data(struct_data.OffsetToData, struct_data.Size)))
    image.close()
    return bool(images) and all(item in resources for item in images)


# --- 27.2 / 27.18 zwykły start ----------------------------------------------------------------


def normal_start(label: str, data: Path) -> dict[str, Any]:
    from scripts.windows_smoke import window_titles

    exe = APP_DIR / f"{APP_NAME}.exe"
    temp = WORK / "temp" / label
    started = time.monotonic()
    process = subprocess.Popen([str(exe)], env=program_env(data, temp), cwd=str(APP_DIR))
    titles: list[str] = []
    while time.monotonic() - started < 180 and process.poll() is None:
        titles = window_titles(process.pid)
        if any(APP_NAME in title for title in titles):
            break
        time.sleep(0.1)
    window_s = round(time.monotonic() - started, 2)
    steps = [
        {"op": "wait_window", "timeout": 60},
        {"op": "wait_text", "contains": "Wersja "},
        {"op": "texts"},
        {"op": "click", "name": "Ustawienia", "type": "CheckBox"},
        {"op": "wait_title", "contains": "Ustawienia"},
        {"op": "wait_text", "contains": "Profesjonalna aplikacja do audytu stron internetowych"},
        {"op": "wait_text", "contains": "nie zmienia deterministycznego scoringu"},
        {"op": "wait_text", "contains": "wydanie Windows (EXE)"},
        {"op": "click", "name": "Dashboard", "type": "CheckBox"},
        {"op": "wait_title", "contains": "Dashboard"},
    ]
    time.sleep(1.0)
    result: dict[str, Any] = {"window_seconds": window_s, "titles": titles}
    result["children"] = child_processes(process.pid)
    result["icon"] = window_icon(process.pid)
    result["uia"] = uia(process.pid, steps, f"start-{label}")
    time.sleep(2.0)
    result["helpers_after_start"] = [
        item for item in bundle_processes() if not item.endswith(f"{APP_NAME}.exe")
    ]
    result["temp_while_running"] = files_under(temp)
    result["close"] = uia(process.pid, [{"op": "close"}], f"start-{label}-zamkniecie")
    try:
        result["exit_code"] = process.wait(60)
    except subprocess.TimeoutExpired:
        process.kill()
        result["exit_code"] = None
    result["seconds"] = round(time.monotonic() - started, 1)
    result["leftover"] = wait_no_processes()
    result["temp_after"] = files_under(temp)
    texts = next((step.get("items", []) for step in result["uia"] if step.get("op") == "texts"), [])
    result["dashboard_texts"] = [
        item.split("|", 1)[1] for item in texts if item.startswith("Text|")
    ][:40]
    result["uia_ok"] = all(step.get("ok") for step in result["uia"])
    return result


# --- 27.3 skrót -------------------------------------------------------------------------------


def desktop_shortcut() -> Path:
    command = "[Environment]::GetFolderPath('Desktop')"
    desktop = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return Path(desktop) / f"{APP_NAME} (Public).lnk"


# Odczyt skrótu przez IShellLinkW (Unicode), tak samo jak zapis w create_shortcut.ps1.
# Obiekt COM WScript.Shell czyta przez stronę kodową ANSI i zniekształca polskie litery w ścieżce,
# gdy strona kodowa systemu ich nie zawiera.
READ_SHORTCUT_SCRIPT = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
namespace AcceptanceShortcut {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    internal class ShellLinkCoClass { }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("000214F9-0000-0000-C000-000000000046")]
    internal interface IShellLinkW {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file,
            int cch, IntPtr findData, uint flags);
        void GetIDList(out IntPtr pidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short hotkey);
        void SetHotkey(short hotkey);
        void GetShowCmd(out int showCmd);
        void SetShowCmd(int showCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder icon,
            int cch, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string icon, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("0000010B-0000-0000-C000-000000000046")]
    internal interface IPersistFile {
        void GetClassID(out Guid classId);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string file, uint mode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string file,
            [MarshalAs(UnmanagedType.Bool)] bool remember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string file);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string file);
    }
    public static class Reader {
        public static string[] Read(string link) {
            IShellLinkW shell = (IShellLinkW)new ShellLinkCoClass();
            try {
                ((IPersistFile)shell).Load(link, 0);
                StringBuilder target = new StringBuilder(32768);
                StringBuilder work = new StringBuilder(32768);
                StringBuilder icon = new StringBuilder(32768);
                StringBuilder args = new StringBuilder(32768);
                int index;
                shell.GetPath(target, target.Capacity, IntPtr.Zero, 4);  // SLGP_RAWPATH
                shell.GetWorkingDirectory(work, work.Capacity);
                shell.GetIconLocation(icon, icon.Capacity, out index);
                shell.GetArguments(args, args.Capacity);
                return new string[] {
                    target.ToString(), work.ToString(), icon.ToString() + "," + index,
                    args.ToString() };
            } finally {
                Marshal.ReleaseComObject(shell);
            }
        }
    }
}
'@
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$r = [AcceptanceShortcut.Reader]::Read($env:LINK)
@{t = $r[0]; w = $r[1]; i = $r[2]; a = $r[3]} | ConvertTo-Json
"""


def read_shortcut(link: Path) -> dict[str, str]:
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", READ_SHORTCUT_SCRIPT],
        capture_output=True,
        check=False,
        env=dict(os.environ, LINK=str(link)),
    ).stdout.decode("utf-8")
    return json.loads(output) if output.strip() else {}


def check_shortcut(data: Path) -> Section:
    section = Section("27.3 skrót na pulpicie")
    link = desktop_shortcut()
    exe = (APP_DIR / f"{APP_NAME}.exe").resolve()
    section.check("skrót istnieje", link.is_file(), str(link))
    if not link.is_file():
        return section
    info = read_shortcut(link)
    section.data["shortcut"] = info
    target = Path(info.get("t", ""))
    section.check(
        "cel = finalny EXE", target.resolve() == exe if info.get("t") else False, info.get("t")
    )
    section.check(
        "katalog roboczy = katalog programu",
        Path(info.get("w", "")).resolve() == APP_DIR.resolve(),
        info.get("w"),
    )
    icon = info.get("i", "")
    icon_path = icon.rsplit(",", 1)[0]
    section.check(
        "ikona programu",
        Path(icon_path).resolve() == exe or (not icon_path and target.resolve() == exe),
        icon,
    )
    # Uruchomienie skrótu (ShellExecute) z odizolowanymi danymi: środowisko dziedziczy proces.
    temp = WORK / "temp" / "skrot"
    saved = dict(os.environ)
    isolated = program_env(data, temp)  # przed podmianą – kopia pełnego środowiska
    before = set(bundle_processes())
    try:
        os.environ.clear()
        os.environ.update(isolated)
        started = time.monotonic()
        os.startfile(str(link))  # noqa: S606 – właśnie to robi dwuklik skrótu
        pid = None
        while time.monotonic() - started < 120 and pid is None:
            for item in set(bundle_processes()) - before:
                number, _, name = item.partition(":")
                if name == f"{APP_NAME}.exe":
                    pid = int(number)
            time.sleep(0.2)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    section.check("program uruchomiony ze skrótu", pid is not None)
    if pid is not None:
        steps = [
            {"op": "wait_window", "timeout": 120},
            {"op": "wait_text", "contains": "Wersja "},
            {"op": "close"},
        ]
        result = uia(pid, steps, "skrot")
        section.data["uia"] = result
        section.data["seconds"] = round(time.monotonic() - started, 1)
        section.check("okno programu ze skrótu", all(step.get("ok") for step in result), result)
        section.check(
            "dane w izolowanym katalogu",
            (data / "AudytowanieStronPublic" / "settings.ini").exists(),
        )
    section.check("brak procesów po zamknięciu", not wait_no_processes())
    return section


# --- scenariusze autotestu --------------------------------------------------------------------


def run_scenario(
    index: int,
    scenario: str,
    data: Path,
    site: AcceptanceSite,
    *,
    url: str = "",
    size: str = "",
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    exe = APP_DIR / f"{APP_NAME}.exe"
    label = f"{index:02d}-{scenario}" + (f"-{size}" if size else "")
    out = WORK / "wyniki" / label
    temp = WORK / "temp" / label
    report = out / "autotest.json"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    command = [str(exe), "--self-test", str(report), "--scenario", scenario, "--out", str(out)]
    if url:
        command += ["--url", url]
    if size:
        command += ["--size", size]
    extra = dict(extra_env or {})
    if scenario == "klucze":  # jedyny scenariusz z prawdziwym Credential Manager (wpis testowy)
        extra["AUDYT_STRON_PUBLIC_ISOLATED_CREDENTIALS"] = ""
    env = program_env(data, temp, AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK="1", **extra)
    log_before = len(log_text(data))
    since = time.monotonic()
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command, env=env, cwd=str(APP_DIR), timeout=CHECK_TIMEOUT, check=False
        )
        exit_code: int | None = completed.returncode
    except subprocess.TimeoutExpired:
        exit_code = None
    result: dict[str, Any] = {
        "label": label,
        "exit_code": exit_code,
        "seconds": round(time.monotonic() - started, 1),
        "out": str(out),
    }
    if report.is_file():
        result["report"] = json.loads(report.read_text(encoding="utf-8"))
    result["leftover"] = wait_no_processes()
    result["temp_after"] = files_under(temp)
    new_log = log_text(data)[log_before:]
    result["log_tracebacks"] = new_log.count("Traceback")
    result["ai_requests"] = ai_requests(new_log)
    result["log_errors"] = [
        line[:240] for line in new_log.splitlines() if "| ERROR" in line or "| CRITICAL" in line
    ][:20]
    result["site_requests"] = len(site.requested("/", since))
    result["robots_violations"] = site.requested("/prywatne/", since)
    failed = result.get("report", {}).get("failed", [])
    result["ok"] = (
        exit_code == 0
        and bool(result.get("report", {}).get("ok"))
        and not result["leftover"]
        and not result["temp_after"]
        and result["log_tracebacks"] == 0
    )
    print(
        f"  {label}: {'OK' if result['ok'] else 'BŁĄD'} ({result['seconds']} s)"
        + (f" – nie przeszło: {failed}" if failed else "")
        + (
            f" – błędy: {result['report'].get('errors')}"
            if result.get("report", {}).get("errors")
            else ""
        ),
        flush=True,
    )
    return result


def scenario_section(name: str, run: dict[str, Any]) -> Section:
    section = Section(name)
    section.data["run"] = run
    report = run.get("report", {})
    section.check("kod wyjścia 0", run.get("exit_code") == 0, run.get("exit_code"))
    for item in report.get("checks", []):
        section.check(item["name"], item["ok"], item.get("detail"))
    section.check("brak błędów autotestu", not report.get("errors"), report.get("errors"))
    section.check(
        "brak procesów Chromium/Node po zamknięciu", not run.get("leftover"), run.get("leftover")
    )
    section.check(
        "brak plików w TEMP",
        not run.get("temp_after"),
        run.get("temp_after")[:5] if run.get("temp_after") else "",
    )
    section.check(
        "brak tracebacków w dzienniku", run.get("log_tracebacks") == 0, run.get("log_tracebacks")
    )
    section.check(
        "brak zapytań do prawdziwego AI", not run.get("ai_requests"), run.get("ai_requests")
    )
    section.check(
        "robots.txt respektowany", not run.get("robots_violations"), run.get("robots_violations")
    )
    return section


def metric_map(snapshot: dict[str, Any]) -> dict[tuple[str, str], Any]:
    return {
        (mode, key): value
        for mode, key, value, _unit, source in snapshot.get("performance", [])
        if source == "lighthouse"
    }


def check_page_audit(section: Section, run: dict[str, Any], data: Path) -> None:
    report = run.get("report", {})
    snapshot = report.get("snapshot", {})
    categories = snapshot.get("categories", {})
    for key in ("seo", "technical", "performance", "accessibility", "ux"):
        score, availability = categories.get(key, [None, "no_data"])
        section.check(
            f"kategoria {key}",
            score is not None and availability == "available",
            f"{score} ({availability})",
        )
    section.check("wynik ogólny", snapshot.get("score") is not None, snapshot.get("score"))
    section.check(
        "priorytety",
        sum(snapshot.get("priority_counts", {}).values()) > 0,
        snapshot.get("priority_counts"),
    )
    section.check("Quick Wins", bool(snapshot.get("quick_wins")), snapshot.get("quick_wins"))
    section.check(
        "podsumowanie", bool(snapshot.get("summary_text")), snapshot.get("summary_headline")
    )
    section.check(
        "odmiana w podsumowaniu",
        "1 stronę" in snapshot.get("summary_text", ""),
        snapshot.get("summary_text", "")[:120],
    )
    metrics = metric_map(snapshot)
    for mode in ("mobile", "desktop"):
        for key in ("score", "lcp", "cls", "fcp", "tbt", "si", "requests", "transfer"):
            section.check(
                f"{mode}: {key}", metrics.get((mode, key)) is not None, metrics.get((mode, key))
            )
    lab = lighthouse_lab(data, snapshot.get("audit_id", ""))
    section.data["lighthouse"] = lab
    mobile, desktop = lab.get("mobile", {}), lab.get("desktop", {})
    section.check(
        "Mobile i Desktop mierzone osobno",
        mobile.get("form_factor") == "mobile"
        and desktop.get("form_factor") == "desktop"
        and mobile.get("fetched_at") != desktop.get("fetched_at")
        and mobile.get("conditions") != desktop.get("conditions"),
        f"{mobile.get('conditions', '')[:60]} | {desktop.get('conditions', '')[:60]}",
    )
    live = report.get("live", {})
    section.check("pobranie HTTP", live.get("method") == "HTTP", live.get("method"))
    accessibility = snapshot.get("accessibility", {})
    section.check("axe-core: wyniki", accessibility.get("pages", 0) >= 1, accessibility)


def lighthouse_lab(data: Path, audit_id: str) -> dict[str, Any]:
    from audyt_stron.core.history.repository import HistoryRepository

    database = data / "AudytowanieStronPublic" / "audit-history.sqlite3"
    snapshot = HistoryRepository(database).get(audit_id) if database.exists() and audit_id else None
    if snapshot is None:
        return {}
    performance = snapshot.source_data.get("performance", {})
    lab = performance.get("lab", {}) if isinstance(performance, dict) else {}
    keys = (
        "form_factor",
        "conditions",
        "fetched_at",
        "score",
        "duration_s",
        "lighthouse_version",
        "request_count",
        "transfer_bytes",
    )
    return {
        mode: {key: values.get(key) for key in keys}
        for mode, values in (lab.items() if isinstance(lab, dict) else [])
        if isinstance(values, dict)
    }


def check_site_audit(
    section: Section, run: dict[str, Any], site: AcceptanceSite, version: str
) -> None:
    report = run.get("report", {})
    details = report.get("site", {})
    base = site.base
    analysed = {item["address"] for item in details.get("analysed", [])}
    section.data["analysed"] = sorted(analysed)
    section.data["skipped"] = details.get("skipped", [])
    expected = {base, f"{base}oferta", f"{base}kontakt", f"{base}blog/", f"{base}aplikacja"}
    section.check("BFS: strony z nawigacji", expected <= analysed, sorted(expected - analysed))
    section.check("sitemap: /realizacje", f"{base}realizacje" in analysed)
    section.check(
        "blog: wpis z linku", f"{base}blog/jak-przygotowac-mieszkanie-do-remontu" in analysed
    )
    section.check(
        "limit stron (≤ 12)",
        len(details.get("analysed", [])) <= 12,
        len(details.get("analysed", [])),
    )
    normalized = [item["address"].rstrip("/") for item in details.get("analysed", [])]
    section.check("brak duplikatów", len(normalized) == len(set(normalized)), normalized)
    section.check(
        "parametr utm i #fragment scalone", not any("utm_" in url or "#" in url for url in analysed)
    )
    skipped = {item["url"]: item["reason"] for item in details.get("skipped", [])}
    private = [url for url in skipped if "/prywatne/" in url]
    section.check(
        "robots.txt: /prywatne/ pominięte", bool(private), [skipped[url] for url in private]
    )
    unavailable = {item["url"] for item in details.get("unavailable", [])}
    section.check(
        "404 wykryte",
        any("nie-istnieje" in url for url in unavailable | set(skipped)),
        sorted(unavailable),
    )
    aliases = [item["url"] for item in details.get("aliases", [])]
    section.check(
        "przekierowanie scalone ze stroną docelową",
        any("stara-oferta" in url for url in aliases) or f"{base}stara-oferta" not in analysed,
        aliases,
    )
    spa = next(
        (item for item in details.get("analysed", []) if item["address"] == f"{base}aplikacja"), {}
    )
    section.check(
        "renderowanie JavaScript (BrowserFetcher)",
        spa.get("method", "").startswith("Przeglądarka"),
        spa.get("method"),
    )
    section.check(
        "robots i sitemap w wyniku",
        bool(details.get("robots")) and bool(details.get("sitemap")),
        f"{details.get('robots')} | {details.get('sitemap')}",
    )
    snapshot = report.get("snapshot", {})
    section.check("wynik witryny", snapshot.get("score") is not None, snapshot.get("score"))
    section.check(
        "wyniki podstron",
        len(snapshot.get("pages", []))
        == len(details.get("analysed", [])) + len(details.get("unavailable", []))
        or bool(snapshot.get("pages")),
        len(snapshot.get("pages", [])),
    )
    categories = snapshot.get("categories", {})
    for key in ("seo", "technical", "performance", "accessibility", "ux"):
        score, availability = categories.get(key, [None, "no_data"])
        section.check(f"kategoria {key}", score is not None, f"{score} ({availability})")
    section.data["version"] = version


def check_history(
    section: Section, run: dict[str, Any], expected: dict[str, dict[str, Any]]
) -> None:
    report = run.get("report", {})
    details = report.get("details", {})
    compared = 0
    for audit_id, before in expected.items():
        after = details.get(audit_id)
        if after is None:
            section.check(f"zapis {audit_id[:8]} po restarcie", False)
            continue
        same = {
            key: after.get(key) == before.get(key)
            for key in (
                "score",
                "categories",
                "priority_counts",
                "quick_wins",
                "summary_text",
                "performance",
                "pages",
                "findings",
            )
        }
        compared += 1
        section.check(
            f"zapis {before.get('kind')} {audit_id[:8]} identyczny po restarcie",
            all(same.values()),
            {k: v for k, v in same.items() if not v},
        )
    section.check("porównane zapisy", compared == len(expected), compared)
    section.check(
        "brak ponownych pomiarów (żądań do witryny)",
        run.get("site_requests") == 0,
        run.get("site_requests"),
    )
    comparison = report.get("comparison", {})
    counts = comparison.get("counts", {})
    section.data["comparison_counts"] = counts
    for state in ("new", "resolved", "unchanged", "improved", "worsened"):
        section.check(f"BEFORE/AFTER: {state}", counts.get(state, 0) > 0, counts.get(state))
    section.check(
        "największe poprawy", bool(comparison.get("improvements")), comparison.get("improvements")
    )
    section.check(
        "największe regresje", bool(comparison.get("regressions")), comparison.get("regressions")
    )


def check_missing_category(section: Section, run: dict[str, Any]) -> None:
    """Drugie porównanie: AFTER bez kategorii Wydajność – bez fałszywych zmian."""
    report = run.get("report", {})
    extra = report.get("comparison_missing", {})
    performance = extra.get("categories", {}).get("performance")
    section.check(
        "brak danych Wydajności → delta pusta",
        performance is not None and performance[2] is None and performance[3] is False,
        performance,
    )
    significant = [item for item in extra.get("metrics", []) if item[4]]
    section.check("brak danych Wydajności → brak zmian metryk", not significant, significant[:3])


# --- raporty ----------------------------------------------------------------------------------


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.scripts = 0
        self.lang = ""
        self.generator = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self.links.append(values["href"] or "")
        if tag == "script":
            self.scripts += 1
        if tag == "html":
            self.lang = values.get("lang") or ""
        if tag == "meta" and values.get("name") == "generator":
            self.generator = values.get("content") or ""


def private_markers() -> list[str]:
    home = str(Path.home())
    return [home, home.replace("\\", "/"), "AppData", str(WORK), "file://"]


def check_html(section: Section, label: str, path: Path, *, sales: bool, version: str) -> str:
    if not path.is_file():
        section.check(f"{label}: plik", False, str(path))
        return ""
    text = path.read_text(encoding="utf-8")
    parser = LinkParser()
    parser.feed(text)
    schemes = sorted(
        {
            urlsplit(link).scheme or ("#" if link.startswith("#") else "względny")
            for link in parser.links
        }
    )
    section.check(f"{label}: lang=pl", parser.lang == "pl")
    section.check(
        f"{label}: generator", parser.generator == f"Audytowanie Stron {version}", parser.generator
    )
    section.check(f"{label}: brak skryptów", parser.scripts == 0, parser.scripts)
    section.check(
        f"{label}: tylko linki http/https", set(schemes) <= {"http", "https", "#"}, schemes
    )
    section.check(f"{label}: brak tracebacku", "Traceback" not in text and "Exception" not in text)
    section.check(f"{label}: polskie znaki", "ą" in text or "ę" in text or "ł" in text)
    section.check(f"{label}: brak krzaczków", not MOJIBAKE.search(text), MOJIBAKE.findall(text)[:5])
    leaks = [marker for marker in private_markers() if marker and marker in text]
    section.check(f"{label}: brak lokalnych ścieżek", not leaks, leaks)
    section.check(f"{label}: brak sekretów", not SECRET_PATTERN.search(text.encode("utf-8")))
    if sales:
        shown = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
        markers = ("selector", "Selektor", "<code", "Dowody techniczne", "querySelector")
        technical = [word for word in markers if word in shown]
        plain = re.sub(r"<[^>]+>", " ", shown)
        technical += [word for word in ("evidence", "Traceback") if word in plain]
        section.check(f"{label}: bez technicznego śmiecia", not technical, technical)
        visible = re.sub(r"<style.*?</style>|<[^>]+>", " ", text, flags=re.S)
        amounts = re.findall(r"\d[\d\s]*(?:zł|PLN|EUR|€|\$)", visible)
        section.check(f"{label}: brak kwot", not amounts, amounts[:5])
        percents = re.findall(r"\d+(?:[,.]\d+)?\s?%", visible)
        section.data[f"{label}: procenty"] = percents[:10]
        section.check(f"{label}: brak wymyślonych procentów", not percents, percents[:5])
    return text


def pdf_text(path: Path) -> tuple[list[str], list[tuple[float, float]]]:
    from PySide6.QtPdf import QPdfDocument

    document = QPdfDocument()
    document.load(str(path))
    texts, sizes = [], []
    for page in range(document.pageCount()):
        texts.append(document.getAllText(page).text())
        size = document.pagePointSize(page)
        sizes.append((round(size.width(), 1), round(size.height(), 1)))
    document.close()
    return texts, sizes


def check_pdf(section: Section, label: str, path: Path) -> list[str]:
    if not path.is_file():
        section.check(f"{label}: plik", False, str(path))
        return []
    texts, sizes = pdf_text(path)
    count = len(texts)
    section.data[f"{label}: strony"] = count
    section.check(f"{label}: strony", count >= 1, count)
    section.check(
        f"{label}: A4",
        all(abs(w - 595.3) < 2 and abs(h - 841.9) < 2 for w, h in sizes),
        sorted(set(sizes)),
    )
    numbering = [
        index + 1 for index, text in enumerate(texts) if f"Strona {index + 1} z {count}" not in text
    ]
    section.check(f"{label}: numeracja stron", not numbering, numbering[:5])
    blank = [
        index + 1
        for index, text in enumerate(texts)
        if len(re.sub(r"Strona \d+ z \d+|\s", "", text)) < 40
    ]
    section.check(f"{label}: brak pustych stron", not blank, blank)
    joined = "\n".join(texts)
    section.check(f"{label}: polskie znaki", "ą" in joined or "ł" in joined)
    section.check(
        f"{label}: brak krzaczków", not MOJIBAKE.search(joined), MOJIBAKE.findall(joined)[:5]
    )
    leaks = [marker for marker in private_markers() if marker and marker in joined]
    section.check(f"{label}: brak lokalnych ścieżek", not leaks, leaks)
    section.check(f"{label}: brak tracebacku", "Traceback" not in joined)
    section.check(f"{label}: brak sekretów", not SECRET_PATTERN.search(joined.encode("utf-8")))
    return texts


def check_reports(runs: dict[str, dict[str, Any]], version: str) -> tuple[Section, Section]:
    technical = Section("27.8 raport techniczny")
    sales = Section("27.9 raport sprzedażowy")
    for key, prefix in (("strona", "strona"), ("witryna-A", "witryna"), ("witryna-B", "witryna")):
        run = runs.get(key)
        if run is None:
            continue
        out = Path(run["out"])
        html = check_html(
            technical,
            f"{key} HTML",
            out / f"{prefix}-techniczny.html",
            sales=False,
            version=version,
        )
        pages = check_pdf(technical, f"{key} PDF", out / f"{prefix}-techniczny.pdf")
        joined = html + "\n".join(pages)
        for words in (
            ("Mobile", "Desktop"),
            ("LCP", "CLS", "FCP", "TBT"),
            ("UX",),
            ("Quick Win",),
            ("P1", "P2"),
        ):
            section_ok = all(word in joined for word in words)
            technical.check(f"{key}: zawiera {'/'.join(words)}", section_ok)
        technical.check(
            f"{key}: sekcja dostępności (Accessibility, axe-core)",
            ("Accessibility" in joined or "Dostępność" in joined) and "axe-core" in joined,
        )
        technical.check(f"{key}: wykresy SVG", html.count("<svg") >= 2, html.count("<svg"))
        check_html(
            sales, f"{key} HTML", out / f"{prefix}-sprzedazowy.html", sales=True, version=version
        )
        check_pdf(sales, f"{key} PDF", out / f"{prefix}-sprzedazowy.pdf")
    comparison = runs.get("historia")
    if comparison is not None:
        out = Path(comparison["out"])
        html = check_html(
            technical,
            "porównanie HTML",
            out / "porownanie-techniczny.html",
            sales=False,
            version=version,
        )
        check_pdf(technical, "porównanie PDF", out / "porownanie-techniczny.pdf")
        technical.check("porównanie: BEFORE / AFTER", "BEFORE / AFTER" in html)
    return technical, sales


# --- 27.6 uszkodzona historia -----------------------------------------------------------------


def corrupt_copy(source: Path, target: Path) -> str:
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target)
    database = target / "AudytowanieStronPublic" / "audit-history.sqlite3"
    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            "SELECT audit_id, payload FROM audit_snapshots ORDER BY finished_at ASC LIMIT 1"
        ).fetchone()
        audit_id, payload = row[0], row[1]
        damaged = payload[: len(payload) // 2] if isinstance(payload, (bytes, str)) else payload
        connection.execute(
            "UPDATE audit_snapshots SET payload=? WHERE audit_id=?", (damaged, audit_id)
        )
        connection.commit()
    finally:
        connection.close()
    return str(audit_id)


# --- 27.13 cykle UI ---------------------------------------------------------------------------


def ui_cycle(label: str, data: Path, url: str, *, audit: bool) -> dict[str, Any]:
    exe = APP_DIR / f"{APP_NAME}.exe"
    temp = WORK / "temp" / label
    before = snapshot_tree(data)
    log_before = len(log_text(data))
    started = time.monotonic()
    process = subprocess.Popen(
        [str(exe)],
        env=program_env(data, temp, AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK="1"),
        cwd=str(APP_DIR),
    )
    if audit:
        steps = [
            {"op": "wait_window", "timeout": 120},
            {"op": "click", "name": "Nowy audyt", "type": "CheckBox"},
            {"op": "wait_title", "contains": "Nowy audyt"},
            {"op": "set_edit", "index": 0, "value": url},
            {"op": "click", "name": "Bez Lighthouse"},
            {"op": "click", "name": "Rozpocznij audyt", "type": "Button"},
            {"op": "wait_title", "contains": "Wynik audytu", "timeout": 300},
            {"op": "click", "name": "Historia", "type": "CheckBox"},
            {"op": "wait_title", "contains": "Historia"},
            {"op": "wait_text", "contains": "audyt"},
            {"op": "click", "name": "Raporty", "type": "CheckBox"},
            {"op": "wait_title", "contains": "Raporty"},
            {"op": "click", "name": "Podgląd raportu", "type": "Button", "timeout": 60},
            {"op": "wait_top", "contains": "Podgląd raportu", "timeout": 180},
            {"op": "wait_text", "contains": "stron A4"},
            {"op": "close_top", "contains": "Podgląd raportu"},
            {"op": "close"},
        ]
    else:
        steps = [
            {"op": "wait_window", "timeout": 120},
            {"op": "click", "name": "Ustawienia", "type": "CheckBox"},
            {"op": "wait_title", "contains": "Ustawienia"},
            {"op": "wait_text", "contains": "Brak klucza"},
            {"op": "click", "name": "Historia", "type": "CheckBox"},
            {"op": "wait_title", "contains": "Historia"},
            {"op": "close"},
        ]
    result: dict[str, Any] = {"steps": uia(process.pid, steps, label)}
    try:
        result["exit_code"] = process.wait(120)
    except subprocess.TimeoutExpired:
        process.kill()
        result["exit_code"] = None
    result["seconds"] = round(time.monotonic() - started, 1)
    result["leftover"] = wait_no_processes()
    result["temp_after"] = files_under(temp)
    after = snapshot_tree(data)
    result["new_files"] = sorted(set(after) - set(before))
    result["ai_requests"] = ai_requests(log_text(data)[log_before:])
    result["ok"] = (
        not result["ai_requests"]
        and all(step.get("ok") for step in result["steps"])
        and result["exit_code"] == 0
        and not result["leftover"]
        and not result["temp_after"]
        and not [
            name for name in result["new_files"] if not name.startswith("AudytowanieStronPublic")
        ]
    )
    print(f"  cykl {label}: {'OK' if result['ok'] else 'BŁĄD'} ({result['seconds']} s)", flush=True)
    return result


def screen_info() -> dict[str, float]:
    """DPR i dostępny obszar ekranu głównego (natywna platforma Qt, osobny proces)."""
    script = (
        "from PySide6.QtGui import QGuiApplication;import json;a=QGuiApplication([]);"
        "s=a.primaryScreen();g=s.availableGeometry();"
        "print(json.dumps({'dpr':s.devicePixelRatio(),'w':g.width(),'h':g.height()}))"
    )
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("QT_")}
    output = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False
    ).stdout
    try:
        return json.loads(output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"dpr": 1.0, "w": 0, "h": 0}


def ui_environments() -> list[tuple[str, dict[str, str]]]:
    """1360×860 i 980×640 natywnie przy DPR 1,0 (QT_SCALE_FACTOR = 1/DPR monitora);
    1920×1080 @150 % natywnie tylko wtedy, gdy okno mieści się na ekranie – inaczej platforma
    offscreen gotowego EXE z czcionkami Windows (ten sam kod i Qt, bez ograniczenia ekranu)."""
    info = screen_info()
    dpr = float(info.get("dpr") or 1.0)
    width, height = float(info.get("w") or 0) * dpr, float(info.get("h") or 0) * dpr
    frame = 60  # pasek tytułu i ramka okna (px fizyczne, z zapasem)
    offscreen = {"QT_QPA_PLATFORM": "offscreen", "QT_QPA_FONTDIR": "C:/Windows/Fonts"}
    result: list[tuple[str, dict[str, str]]] = []
    for size, scale in (("1360x860", 1.0), ("980x640", 1.0), ("1280x720", 1.5)):
        logical_w, logical_h = (int(part) for part in size.split("x"))
        fits = logical_w * scale <= width and logical_h * scale + frame <= height
        if fits:
            result.append((size, {"QT_SCALE_FACTOR": f"{scale / dpr:.4f}"}))
        else:
            result.append((size, offscreen | {"QT_SCALE_FACTOR": f"{scale:g}"}))
    return result


# --- 27.14 / 27.15 dane i bezpieczeństwo ------------------------------------------------------


def real_user_state() -> dict[str, Any]:
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "AudytowanieStronPublic"
    documents = Path.home() / "Documents"
    desktop = desktop_shortcut().parent
    listing = subprocess.run(
        ["cmdkey", "/list"], capture_output=True, text=True, check=False
    ).stdout
    targets = sorted(
        line.split("target=", 1)[1].strip()
        for line in listing.splitlines()
        if "target=" in line and "AudytowanieStronPublic" in line
    )
    return {
        "localappdata": {name: list(value) for name, value in snapshot_tree(local).items()},
        "documents": sorted(item.name for item in documents.iterdir())
        if documents.is_dir()
        else [],
        "desktop_links": sorted(item.name for item in desktop.glob("*.lnk")),
        "credential_targets": targets,
    }


def scan_secrets(paths: list[Path], extra: list[str]) -> list[str]:
    found = []
    needles = [value.encode("utf-8") for value in extra if value]
    for path in paths:
        if not path.is_file():
            continue
        data = path.read_bytes()
        if SECRET_PATTERN.search(data):
            found.append(f"{path.name}: wzorzec klucza")
        for needle in needles:
            if needle in data:
                found.append(f"{path.name}: wpis testowy Credential Manager")
    return found


def source_audit() -> dict[str, list[str]]:
    patterns = {
        "shell=True": re.compile(r"shell\s*=\s*True"),
        "eval(": re.compile(r"(?<![\w.])eval\("),
        "exec(": re.compile(r"(?<![\w.])exec\("),
        "pickle": re.compile(r"^\s*(import|from)\s+pickle\b|\bpickle\.(loads?|dumps?)\("),
    }
    hits: dict[str, list[str]] = {name: [] for name in patterns}
    for path in (ROOT / "src" / "audyt_stron").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name, pattern in patterns.items():
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line) and not line.strip().startswith("#"):
                    hits[name].append(f"{path.relative_to(ROOT)}:{number}")
    return hits


# --- przebieg ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test akceptacyjny wydania Windows")
    parser.add_argument("--relocate", action="store_true", help="także kopia w ścieżce z „ąęś”")
    parser.add_argument("--skip-ui", action="store_true", help="bez scenariuszy układu okna")
    options = parser.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    _qt = QGuiApplication(["akceptacja"])
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    started = time.monotonic()
    report: dict[str, Any] = {"exe": str(APP_DIR / f"{APP_NAME}.exe"), "sections": []}
    sections: list[Section] = []
    user_before = real_user_state()
    install_before = snapshot_tree(APP_DIR)
    print("27.1 paczka", flush=True)
    sections.append(check_package(report))
    version = report["version"]

    print("27.2 zwykły start (2×)", flush=True)
    start = Section("27.2 zwykły start")
    data0 = WORK / "dane-start – zażółć"
    for label in ("pierwszy", "drugi"):
        result = normal_start(label, data0)
        start.data[label] = result
        start.check(
            f"{label}: okno",
            any(APP_NAME in title for title in result["titles"]),
            result["window_seconds"],
        )
        start.check(
            f"{label}: tytuł",
            any(title == f"Dashboard - {APP_NAME}" for title in result["titles"]),
            result["titles"],
        )
        start.check(
            f"{label}: UI Automation (wersja, O programie, nawigacja)",
            result["uia_ok"],
            [s for s in result["uia"] if not s.get("ok")],
        )
        start.check(
            f"{label}: wersja {version} widoczna",
            f"Wersja {version}" in result["dashboard_texts"],
            result["dashboard_texts"][:5],
        )
        start.check(f"{label}: ikona okna", result["icon"])
        start.check(
            f"{label}: brak konsoli (conhost)",
            "conhost.exe" not in result["children"],
            result["children"],
        )
        start.check(
            f"{label}: Chromium/Node nie działają po starcie",
            not result["helpers_after_start"],
            result["helpers_after_start"],
        )
        start.check(f"{label}: zamknięcie → kod 0", result["exit_code"] == 0, result["exit_code"])
        start.check(
            f"{label}: brak procesów po zamknięciu", not result["leftover"], result["leftover"]
        )
        start.check(
            f"{label}: brak plików tymczasowych",
            not result["temp_after"] and not result["temp_while_running"],
            result["temp_after"],
        )
    start.data["files"] = files_under(data0)
    start.check(
        "dane tylko w profilu",
        set(start.data["files"])
        <= {
            "AudytowanieStronPublic\\settings.ini",
            "AudytowanieStronPublic\\logs\\app.log",
            "AudytowanieStronPublic\\audit-history.sqlite3",
        },
        start.data["files"],
    )
    sections.append(start)

    print("27.3 skrót", flush=True)
    sections.append(check_shortcut(WORK / "dane-skrot"))

    runs: dict[str, dict[str, Any]] = {}
    data = WORK / "dane użytkownika – zażółć"
    with AcceptanceSite() as site:
        url = site.base
        print(f"Witryna testowa: {url}", flush=True)
        print("27.4–27.12 scenariusze w EXE", flush=True)
        runs["strona"] = run_scenario(1, "strona", data, site, url=url)
        runs["witryna-A"] = run_scenario(2, "witryna", data, site, url=url)
        site.version = "B"
        runs["witryna-B"] = run_scenario(3, "witryna", data, site, url=url)
        runs["witryna-C"] = run_scenario(4, "witryna-bez-wydajnosci", data, site, url=url)
        expected: dict[str, dict[str, Any]] = {}
        for key in ("strona", "witryna-A", "witryna-B", "witryna-C"):
            snapshot = runs[key].get("report", {}).get("snapshot")
            if snapshot:
                expected[snapshot["audit_id"]] = snapshot
        runs["historia"] = run_scenario(5, "historia", data, site)
        runs["ai"] = run_scenario(6, "ai", data, site, url=url)
        runs["klucze"] = run_scenario(7, "klucze", data, site)
        runs["anulowanie"] = run_scenario(8, "anulowanie", data, site, url=url)
        # Wersja 2.8.0 – osobny katalog danych (te audyty nie zmieniają oczekiwanej historii).
        print("2.8.0 kod strony i renderowanie JavaScript", flush=True)
        source_data = WORK / "dane-kod-strony"
        source_since = time.monotonic()
        runs["kod-strony"] = run_scenario(20, "kod-strony", source_data, site, url=url)
        source_section = scenario_section(
            "2.8.0 kod strony i tryby renderowania", runs["kod-strony"]
        )
        worker_requests = site.requested("/sw.js", source_since)
        source_section.check("service worker nie pobrany", not worker_requests, worker_requests)
        source_log = log_text(source_data)
        source_section.check(
            "dane logowania z adresu nie trafiają do dziennika",
            "uzytkownik" not in source_log and "haslo@" not in source_log,
        )

        page = scenario_section("27.4 audyt strony", runs["strona"])
        check_page_audit(page, runs["strona"], data)
        sections.append(page)
        for key, version_label in (("witryna-A", "A"), ("witryna-B", "B")):
            section = scenario_section(f"27.5 audyt witryny ({version_label})", runs[key])
            check_site_audit(section, runs[key], site, version_label)
            sections.append(section)
        sections.append(
            scenario_section("27.5 audyt witryny bez Wydajności (C)", runs["witryna-C"])
        )
        history = scenario_section("27.6–27.7 historia i BEFORE / AFTER", runs["historia"])
        check_history(history, runs["historia"], expected)
        check_missing_category(history, runs["historia"])
        sections.append(history)
        sections.append(scenario_section("27.10 AI bez kluczy", runs["ai"]))
        credentials = scenario_section("27.11 Credential Manager", runs["klucze"])
        sections.append(credentials)
        sections.append(scenario_section("27.12 anulowanie", runs["anulowanie"]))
        sections.append(source_section)

        print("27.13 restarty (UI Automation)", flush=True)
        cycles = Section("27.13 restarty")
        for index in range(2):
            result = ui_cycle(f"cykl-audyt-{index + 1}", data, url, audit=True)
            cycles.data[f"audyt-{index + 1}"] = result
            cycles.check(
                f"START → AUDYT → HISTORIA → RAPORT → ZAMKNIJ ({index + 1})",
                result["ok"],
                [s for s in result["steps"] if not s.get("ok")],
            )
        for index in range(2):
            result = ui_cycle(f"cykl-ustawienia-{index + 1}", data, url, audit=False)
            cycles.data[f"ustawienia-{index + 1}"] = result
            cycles.check(
                f"START → USTAWIENIA → HISTORIA → ZAMKNIJ ({index + 1})",
                result["ok"],
                [s for s in result["steps"] if not s.get("ok")],
            )
        sections.append(cycles)

        print("27.6 uszkodzony zapis (kopia syntetyczna)", flush=True)
        damaged = WORK / "dane-uszkodzone"
        broken_id = corrupt_copy(data, damaged)
        broken = run_scenario(9, "historia", damaged, site)
        corrupt = Section("27.6 uszkodzony zapis historii")
        corrupt.data["run"] = broken
        report_broken = broken.get("report", {})
        rows = report_broken.get("rows", [])
        corrupt.check(
            "program działa (kod wyjścia, bez wyjątku)",
            broken.get("exit_code") in (0, 1) and not report_broken.get("errors"),
            report_broken.get("errors"),
        )
        corrupt.check(
            "uszkodzony zapis oznaczony",
            any(row["audit_id"] == broken_id and row["corrupt"] for row in rows)
            or report_broken.get("details", {}).get(broken_id, {}).get("opened") is False,
            broken_id[:8],
        )
        opened = [aid for aid, item in report_broken.get("details", {}).items() if "score" in item]
        corrupt.check(
            "pozostałe zapisy otwierają się",
            len(opened) == len(rows) - 1,
            f"{len(opened)} z {len(rows)}",
        )
        corrupt.check(
            "program działa po otwarciu uszkodzonego",
            any(
                item["name"] == "program działa po otwarciu wszystkich zapisów" and item["ok"]
                for item in report_broken.get("checks", [])
            ),
        )
        corrupt.check("brak procesów", not broken.get("leftover"))
        sections.append(corrupt)

        if not options.skip_ui:
            print("27.16 UI", flush=True)
            ui = Section("27.16 UI")
            environments = ui_environments()
            ui.data["environments"] = environments
            for index, (size, env) in enumerate(environments, start=10):
                ui_data = WORK / f"dane-ui-{size}"
                shutil.rmtree(ui_data, ignore_errors=True)
                shutil.copytree(data, ui_data)
                run = run_scenario(index, "ui", ui_data, site, url=url, size=size, extra_env=env)
                ui.data[size] = run
                window = run.get("report", {}).get("window", {})
                ui.check(
                    f"{size}: rozmiar okna", window.get("size") == window.get("requested"), window
                )
                for item in run.get("report", {}).get("checks", []):
                    ui.check(f"{size}: {item['name']}", item["ok"], item.get("detail"))
                ui.check(f"{size}: brak procesów", not run.get("leftover"))
            sections.append(ui)

        if options.relocate:
            print("27.17 kopia w ścieżce ze spacją i polskimi znakami", flush=True)
            sections.append(relocated_check(url))

    technical, sales = check_reports(runs, version)
    sections.extend((technical, sales))

    print("27.14–27.15 dane i bezpieczeństwo", flush=True)
    security = Section("27.14–27.15 dane użytkownika i bezpieczeństwo")
    install_after = snapshot_tree(APP_DIR)
    changed = sorted(set(install_after.items()) ^ set(install_before.items()))
    security.check(
        "nic nie zapisano w katalogu programu", not changed, [name for name, _ in changed][:5]
    )
    user_after = real_user_state()
    for key in user_before:
        security.check(
            f"prawdziwe dane użytkownika bez zmian: {key}", user_before[key] == user_after[key], key
        )
    data_files = files_under(data)
    security.data["data_files"] = data_files
    security.check(
        "historia w %LOCALAPPDATA%\\AudytowanieStronPublic",
        "AudytowanieStronPublic\\audit-history.sqlite3" in data_files,
    )
    security.check(
        "ustawienia i dziennik w profilu",
        {"AudytowanieStronPublic\\settings.ini", "AudytowanieStronPublic\\logs\\app.log"}
        <= set(data_files),
    )
    test_secret = runs.get("klucze", {}).get("report", {}).get("test_secret", "")
    scanned = [data / "AudytowanieStronPublic" / name for name in data_files_relative(data)]
    for folder in (WORK / "wyniki",):
        scanned += [
            path for path in folder.rglob("*") if path.is_file() and path.name != "autotest.json"
        ]
    secrets = scan_secrets(scanned, [test_secret])
    security.check(
        "brak sekretów w dzienniku, bazie, ustawieniach, HTML i PDF", not secrets, secrets[:5]
    )
    security.check(
        "wpis testowy Credential Manager nie trafił do plików",
        not [item for item in secrets if "wpis testowy" in item],
    )
    log = log_text(data)
    security.check("dziennik bez nagłówków Authorization", "Authorization" not in log)
    audit = source_audit()
    security.data["source"] = audit
    for name, hits in audit.items():
        security.check(f"kod: brak {name}", not hits, hits[:5])
    security.check(
        "TEMP testów pusty",
        not [p for p in (WORK / "temp").rglob("*") if p.is_file()],
        [str(p) for p in (WORK / "temp").rglob("*") if p.is_file()][:5],
    )
    security.check("brak procesów programu", not wait_no_processes())
    sections.append(security)

    report["seconds"] = round(time.monotonic() - started, 1)
    report["sections"] = [
        {"name": item.name, "ok": item.ok, "checks": item.checks, "data": item.data}
        for item in sections
    ]
    report["ok"] = all(item.ok for item in sections)
    (WORK / "acceptance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print()
    for item in sections:
        failed = [check for check in item.checks if not check["ok"]]
        passed = len(item.checks) - len(failed)
        print(f"{'OK ' if item.ok else 'BŁĄD'} {item.name} ({passed}/{len(item.checks)})")
        for check in failed[:12]:
            print(f"      ✗ {check['name']}: {str(check['detail'])[:200]}")
    verdict = "OK" if report["ok"] else "BŁĄD"
    print(f"\nWynik: {verdict} – {report['seconds']} s – {WORK / 'acceptance-report.json'}")
    return 0 if report["ok"] else 1


def data_files_relative(data: Path) -> list[str]:
    folder = data / "AudytowanieStronPublic"
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def relocated_check(url: str) -> Section:
    from scripts.windows_smoke import launch_and_close, self_test

    section = Section("27.17 ścieżki")
    base = Path(tempfile.mkdtemp(prefix="as-"))
    target = base / "Program – ąęś łóż" / APP_NAME
    try:
        shutil.copytree(APP_DIR, target)
        exe = target / f"{APP_NAME}.exe"
        section.data["path"] = str(target)
        section.check("długość ścieżki ≤ 90", len(str(target)) <= 90, len(str(target)))
        first = launch_and_close(exe, WORK / "dane-kopia")
        second = launch_and_close(exe, WORK / "dane-kopia")
        section.data["first_start_s"] = first["window_seconds"]
        section.data["second_start_s"] = second["window_seconds"]
        section.check(
            "start kopii",
            first["ok"] and second["ok"],
            f"{first['window_seconds']} s / {second['window_seconds']} s",
        )
        result = self_test(exe, WORK / "dane-kopia", WORK / "wyniki" / "kopia", url)
        section.check(
            "audyt i raporty z kopii", result["ok"], result.get("report", {}).get("failed")
        )
    finally:
        shutil.rmtree(base, ignore_errors=True)
    final = len(str(APP_DIR))
    section.data["final_path_length"] = final
    section.check("aktualna ścieżka programu ≤ 90 znaków", final <= 90, f"{final}: {APP_DIR}")
    return section


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "src"))
    sys.exit(main())
