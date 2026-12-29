"""Etapy 26–27: autotest instalacji i test akceptacyjny wydania – diagnostyka uruchamiana jawnie.

``Audytowanie Stron.exe --self-test WYNIK.json [--scenario NAZWA] [--url ADRES] [--out KATALOG]
[--size SZERxWYS]`` uruchamia w tym samym procesie co program (w spakowanym środowisku: dołączony
Python, Qt, przeglądarki, Node.js, Lighthouse i axe-core) kontrolę przez prawdziwe okno i widoki.
Wynik trafia do pliku JSON (wydanie okienkowe nie ma konsoli); kod wyjścia 0 oznacza, że wszystkie
kontrole scenariusza przeszły. Scenariusze:

* ``podstawowy`` (domyślny, Etap 26) – wersja, przejścia między widokami, AI i API bez kluczy,
  narzędzia pomiarów, a z ``--url`` audyt strony „Bez analizy AI”, historia i raporty,
* ``strona`` – audyt adresu z formularza „Nowy audyt” (wszystkie obszary, Lighthouse Mobile i
  Desktop, axe-core, renderowanie JavaScript), wynik, historia, raport techniczny i sprzedażowy
  w HTML i PDF przyciskami eksportu sekcji Raporty,
* ``witryna`` – audyt witryny z formularza (crawler z limitami, robots.txt, sitemap,
  renderowanie JavaScript, pomiary), wynik witryny, historia i raporty;
  ``witryna-bez-wydajnosci`` – to samo bez obszaru Wydajność (kontrola porównania z brakiem
  danych),
* ``historia`` – po ponownym uruchomieniu: lista, szczegóły każdego zapisu, filtry, porównanie
  BEFORE / AFTER dwóch ostatnich audytów witryny i raport porównania,
* ``anulowanie`` – anulowanie crawlera, Lighthouse i eksportu PDF, potem kolejny audyt,
* ``ai`` – AI bez kluczy: „Brak klucza”, audyt z modelem bez klucza i „Bez analizy AI”,
  okno ponowienia, „Skonfiguruj klucz API”, raport,
* ``klucze`` – Windows Credential Manager na unikalnym wpisie testowym (zapis, odczyt, usunięcie),
* ``kod-strony`` (wersja 2.8.0) – adres z danymi logowania, tryby renderowania JavaScript
  (Automatycznie, Zawsze, Tylko HTTP), okno „Kod strony” (karty, kopiowanie, zapis .html),
  „Pobierz kod” w trybie „Kod HTML” (z serwera, po wyrenderowaniu, błąd, anulowanie) i audyt
  pobranego kodu,
* ``ui`` – zrzuty i kontrola układu wszystkich widoków w rozmiarze ``--size``.

Autotest nie wysyła zapytań do AI i nie używa kluczy. Działa na bieżącym katalogu danych
użytkownika – testy wydania uruchamiają go z odizolowanym ``LOCALAPPDATA``.
"""

from __future__ import annotations

import contextlib
import ctypes
import inspect
import json
import logging
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFileDialog,
    QLabel,
    QLayout,
    QScrollArea,
    QWidget,
)

from audyt_stron import __version__
from audyt_stron.config import APP_NAME
from audyt_stron.core.a11y.axe import axe_available
from audyt_stron.core.ai import credentials
from audyt_stron.core.ai.analysis import AIAnalysisStatus
from audyt_stron.core.ai.credentials import TARGET_PREFIX, CredentialManagerSource
from audyt_stron.core.comparison.models import ChangeState, ComparisonResult
from audyt_stron.core.crawl.models import CrawlProgress
from audyt_stron.core.history.models import AuditSnapshot, SnapshotSummary
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
    RenderMode,
)
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.net.security import CREDENTIALS_MESSAGE
from audyt_stron.core.perf.tools import LighthouseTools, find_chromium
from audyt_stron.core.reporting import (
    ReportError,
    ReportSettings,
    ReportSource,
    ReportType,
    SourceKind,
    generate_report,
)
from audyt_stron.core.reporting.service import prepare_request
from audyt_stron.paths import bundle_dir, is_frozen, user_data_dir
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.history import HistoryView
from audyt_stron.ui.views.history_detail import HistoricalAuditView
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.reports import ReportsView
from audyt_stron.ui.views.settings import SettingsView
from audyt_stron.ui.views.site_result import SiteResultView
from audyt_stron.ui.widgets.ai import AIModelDialog
from audyt_stron.ui.widgets.labels import ElidedLabel

log = logging.getLogger(__name__)

VIEWS = ("dashboard", "new_audit", "history", "comparisons", "reports", "settings")
SCENARIOS = (
    "podstawowy",
    "strona",
    "witryna",
    "witryna-bez-wydajnosci",
    "historia",
    "anulowanie",
    "ai",
    "klucze",
    "kod-strony",
    "ui",
)
#: Ścieżki witryny testowej scenariusza ``anulowanie`` (względem ``--url``).
SLOW_SITE_PATH = "wolna-witryna/"
SLOW_PAGE_PATH = "wolna-strona"
_SAVE_DIALOG = "getSaveFileName"  # statyczna metoda okna „Zapisz jako”


def _wait(app: QApplication, condition: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    return True


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _pdf_pages(path: Path) -> int:
    document = QPdfDocument()
    document.load(str(path))
    pages = document.pageCount()
    document.close()
    return pages


class Checks:
    """Lista nazwanych kontroli scenariusza – wynik JSON pokazuje, która nie przeszła."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, name: str, passed: object, detail: object = "") -> bool:
        ok = bool(passed)
        value = detail if isinstance(detail, (str, int, float, bool, type(None))) else str(detail)
        self.items.append({"name": name, "ok": ok, "detail": value})
        if not ok:
            log.warning("Autotest: kontrola %s nie przeszła (%s)", name, value)
        return ok

    @property
    def failed(self) -> list[str]:
        return [item["name"] for item in self.items if not item["ok"]]


class LoopMonitor:
    """Najdłuższa przerwa pętli zdarzeń (czy okno odpowiada podczas pracy w tle)."""

    def __init__(self, interval_ms: int = 50) -> None:
        self._last = time.monotonic()
        self.max_gap_s = 0.0
        self._timer = QTimer()
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        now = time.monotonic()
        self.max_gap_s = max(self.max_gap_s, now - self._last)
        self._last = now

    def stop(self) -> float:
        self._timer.stop()
        return round(self.max_gap_s, 3)


def bundle_processes() -> list[str]:
    """Procesy uruchomione z katalogu ``_internal`` wydania (Chromium, Node.js) – bez programu."""
    if sys.platform != "win32" or not is_frozen():
        return []
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return []
    prefix = str(bundle_dir()).lower()
    found: list[str] = []
    entry = Entry()
    entry.dwSize = ctypes.sizeof(Entry)
    try:
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            handle = kernel32.OpenProcess(0x1000, False, entry.th32ProcessID)
            if handle:
                buffer = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                named = kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
                if named and buffer.value.lower().startswith(prefix):
                    found.append(f"{entry.th32ProcessID}:{entry.szExeFile}")
                kernel32.CloseHandle(handle)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def _no_bundle_processes(app: QApplication, timeout: float = 15.0) -> list[str]:
    left = bundle_processes()
    deadline = time.monotonic() + timeout
    while left and time.monotonic() < deadline:
        _pump(app, 0.3)
        left = bundle_processes()
    return left


@contextlib.contextmanager
def save_dialog_answer(path: Path) -> Generator[None, None, None]:
    """Odpowiedź okna „Zapisz jako” na czas jednego eksportu (przycisk eksportu działa bez
    zmian – wybór pliku zastępuje użytkownika)."""
    original = inspect.getattr_static(QFileDialog, _SAVE_DIALOG)

    def answer(*_args: object, **_kwargs: object) -> tuple[str, str]:
        return str(path), ""

    setattr(QFileDialog, _SAVE_DIALOG, answer)
    try:
        yield
    finally:
        setattr(QFileDialog, _SAVE_DIALOG, original)


# --- dane wyniku ------------------------------------------------------------------------------


def snapshot_info(snapshot: AuditSnapshot) -> dict[str, Any]:
    """Porównywalny opis zapisanego audytu (wynik, kategorie, priorytety, pomiary, strony)."""
    return {
        "audit_id": snapshot.audit_id,
        "kind": snapshot.audit_kind,
        "target": snapshot.target,
        "status": snapshot.status.value,
        "app_version": snapshot.app_version,
        "finished_at": snapshot.finished_at.isoformat(),
        "score": snapshot.overall_score,
        "quality": snapshot.quality_label,
        "categories": {item.key: [item.score, item.availability] for item in snapshot.categories},
        "priority_counts": dict(snapshot.priority_counts),
        "quick_wins": list(snapshot.quick_wins),
        "top_problems": list(snapshot.top_problems),
        "strengths": list(snapshot.strengths),
        "summary_headline": snapshot.summary_headline,
        "summary_text": snapshot.summary_text,
        "coverage": {
            item.key: [item.status, item.pages, item.detail] for item in snapshot.coverage
        },
        "performance": [
            [item.mode, item.key, item.value, item.unit, item.source]
            for item in snapshot.performance
        ],
        "accessibility": dict(snapshot.accessibility),
        "ux": dict(snapshot.ux),
        "structure": dict(snapshot.structure),
        "analysed_pages": snapshot.analysed_pages,
        "skipped_pages": snapshot.skipped_pages,
        "pages": [
            [page.url, page.normalized_url, page.status, page.depth, page.kind, page.score]
            for page in snapshot.pages
        ],
        "findings": len(snapshot.findings),
        "findings_by_category": dict(Counter(item.category for item in snapshot.findings)),
        "findings_by_priority": dict(Counter(item.priority for item in snapshot.findings)),
    }


def _latest(window: MainWindow) -> AuditSnapshot | None:
    history = window.history_repository
    if history is None:
        return None
    rows = history.list()
    return history.get(rows[0].audit_id) if rows else None


def _history_count(window: MainWindow) -> int:
    history = window.history_repository
    return len(history.list()) if history is not None else 0


# --- przepływy przez okno ---------------------------------------------------------------------


def form_audit(
    window: MainWindow,
    app: QApplication,
    url: str,
    *,
    site: bool = False,
    lab: bool = True,
    render: RenderMode = RenderMode.HTTP_ONLY,
    ai_default: bool = False,
    max_pages: int | None = None,
    max_depth: int | None = None,
    lighthouse_pages: int | None = None,
    a11y_pages: int | None = None,
    ux_pages: int | None = None,
    skip: tuple[AuditCategory, ...] = (),
    timeout: float = 900.0,
    on_started: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Audyt uruchomiony przyciskiem „Rozpocznij audyt” formularza „Nowy audyt”."""
    window.navigate_to("new_audit", url=url, mode="site" if site else "url")
    view = window.view("new_audit")
    if not isinstance(view, NewAuditView):
        return {"started": False, "error": "brak widoku Nowy audyt"}
    view.url_input.setText(url)
    view.url_scope.set_current("site" if site else "page")
    for category, chip in view.category_chips.items():
        chip.setChecked(category not in skip)
    view.lighthouse_mode.set_current("both" if lab else "off")
    view.axe_chip.setChecked(lab)
    view.render_switch.set_current(render.value)
    for spin, value in (
        (view.max_pages, max_pages),
        (view.max_depth, max_depth),
        (view.lighthouse_pages, lighthouse_pages),
        (view.axe_pages, a11y_pages),
        (view.ux_pages, ux_pages),
    ):
        if value is not None:
            spin.setValue(value)
    selector = view.ai_selector
    if selector is not None:
        selector.reset_to_default()
        if not ai_default:
            selector.select(None)  # „Bez analizy AI”
    phases: set[str] = set()
    stages: set[str] = set()
    progress_seen = False

    def on_progress(progress: object) -> None:
        nonlocal progress_seen
        if isinstance(progress, CrawlProgress):
            progress_seen = True
            if progress.phase:
                phases.add(progress.phase)
            if progress.lab is not None:
                stages.add(f"{progress.lab.stage} {progress.lab.mode}".strip())

    window.runner.progress.connect(on_progress)
    before = _history_count(window)
    result: dict[str, Any] = {
        "url": url,
        "site": site,
        "start_enabled": view.start_button.isEnabled(),
        "start_hint": view.start_hint.text(),
        "ai_hint": selector.hint.text() if selector is not None else "",
        "ai_selection": (
            label.label if selector and (label := selector.current_selection()) else "Bez AI"
        ),
    }
    started = time.monotonic()
    view.start_button.click()
    result["progress_view"] = window.current_key == "audit_progress"
    if on_started is not None:
        on_started()
    finished = _wait(app, lambda: not window.runner.busy, timeout)
    _pump(app, 0.3)
    window.runner.progress.disconnect(on_progress)
    result.update(
        finished=finished,
        seconds=round(time.monotonic() - started, 1),
        final_view=window.current_key,
        progress_seen=progress_seen,
        phases=sorted(phases),
        lab_stages=sorted(stages),
        history_added=_history_count(window) - before,
    )
    return result


def export_reports(
    window: MainWindow,
    app: QApplication,
    out: Path,
    prefix: str,
    *,
    types: tuple[ReportType, ...] = (ReportType.TECHNICAL, ReportType.SALES),
    **source: object,
) -> dict[str, Any]:
    """Eksport HTML i PDF przyciskami sekcji Raporty dla wskazanego źródła."""
    window.navigate_to("reports", **source)
    view = window.view("reports")
    if not isinstance(view, ReportsView):
        return {"error": "brak widoku Raporty"}
    results: dict[str, Any] = {}
    for report_type in types:
        view.report_type.set_current(report_type.value)
        _wait(app, lambda: not view.runner.busy, 120)
        name = "sprzedazowy" if report_type is ReportType.SALES else "techniczny"
        for kind in ("html", "pdf"):
            path = out / f"{prefix}-{name}.{kind}"
            path.unlink(missing_ok=True)
            started = time.monotonic()
            with save_dialog_answer(path):
                (view.export_html if kind == "html" else view.export_pdf)()
            _wait(app, lambda path=path: path.is_file() and not view.runner.busy, 300)
            _wait(app, lambda: not view.runner.busy, 60)
            entry: dict[str, Any] = {
                "path": str(path),
                "exists": path.is_file(),
                "seconds": round(time.monotonic() - started, 1),
                "status": view.status.text(),
            }
            if path.is_file():
                entry["bytes"] = path.stat().st_size
                if kind == "pdf":
                    entry["pages"] = _pdf_pages(path)
            results[f"{name}-{kind}"] = entry
    results["parts_left"] = sorted(item.name for item in out.glob("*.part"))
    return results


def _report_checks(checks: Checks, prefix: str, reports: dict[str, Any], names: tuple[str, ...]):
    for name in names:
        entry = reports.get(name, {})
        checks.add(f"{prefix}: raport {name} zapisany", entry.get("exists"), entry.get("status"))
        if name.endswith("pdf"):
            checks.add(f"{prefix}: PDF {name} ma strony", entry.get("pages", 0) >= 1)
    checks.add(f"{prefix}: brak plików .part", not reports.get("parts_left"))


# --- scenariusze ------------------------------------------------------------------------------


def _navigation(window: MainWindow, app: QApplication) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in VIEWS:
        started = time.perf_counter()
        window.navigate_to(key)
        app.processEvents()
        result[key] = {
            "ok": window.current_key == key,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    settings = window.view("settings")
    card = getattr(settings, "ai_card", None)
    rows = getattr(card, "rows", {})
    result["ai_section"] = {
        "present": card is not None,
        "providers": sorted(rows),
        "key_status": {name: row.key_badge.text() for name, row in rows.items()},
    }
    if isinstance(settings, SettingsView):  # branding widoczny w oknie (Etap 25)
        result["about"] = {
            "name": settings.about_name.text(),
            "version": settings.about_version.text(),
            "summary": settings.about_summary.text(),
            "technologies": settings.about_technologies.text(),
            "tools_help": settings.tools_help.text(),
        }
    result["version_labels"] = sorted(
        {
            label.text()
            for label in window.findChildren(QLabel)
            if label.text().startswith("Wersja ")
        }
    )
    new_audit = window.view("new_audit")
    selector = getattr(new_audit, "ai_selector", None)
    result["model_selector"] = (
        [selector.combo.itemText(index) for index in range(selector.combo.count())]
        if selector is not None
        else []
    )
    return result


def _about_screenshot(window: MainWindow, app: QApplication, out: Path) -> str:
    """Zrzut okna z kartą „O programie” (przegląd ręczny wydania)."""
    window.navigate_to("settings")
    settings = window.view("settings")
    app.processEvents()
    if isinstance(settings, SettingsView):
        for area in settings.findChildren(QScrollArea):
            area.ensureWidgetVisible(settings.about_technologies, 0, 40)
    app.processEvents()
    path = out / "ustawienia-o-programie.png"
    window.grab().save(str(path))
    return str(path)


def _tools() -> dict[str, Any]:
    tools = LighthouseTools.detect(refresh=True)
    chromium = find_chromium()
    return {
        "lighthouse_available": tools.available,
        "lighthouse": tools.description,
        "node": tools.node or "",
        "chromium": chromium or "",
        "chromium_in_bundle": bool(chromium and Path(chromium).is_relative_to(bundle_dir())),
        "playwright_available": BrowserFetcher.is_available(),
        "axe_available": axe_available(),
    }


def _audit(window: MainWindow, app: QApplication, url: str, out: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"url": url}
    request = AuditRequest(AuditKind.URL, url, tuple(AuditCategory), options=AuditOptions())
    started = time.monotonic()
    window.start_audit(request, None)  # „Bez analizy AI”
    finished = _wait(app, lambda: not window.runner.busy, timeout=900)
    result["finished"] = finished and window.current_key == "page_result"
    result["seconds"] = round(time.monotonic() - started, 1)
    history = window.history_repository
    stored = history.list() if history is not None else ()
    result["history_records"] = len(stored)
    if not stored:
        return result
    audit_id = stored[0].audit_id
    snapshot = history.get(audit_id) if history is not None else None
    if snapshot is not None:
        result["score"] = snapshot.overall_score
        result["categories"] = {
            item.key: {"score": item.score, "data": item.availability}
            for item in snapshot.categories
        }
    state = window.ai.state(audit_id)
    result["ai_status"] = state.status.value
    result["ai_disabled"] = state.status is AIAnalysisStatus.DISABLED
    window.navigate_to("history_detail", audit_id=audit_id)
    app.processEvents()
    result["history_detail_opened"] = window.current_key == "history_detail"
    reports: dict[str, Any] = {}
    kinds = (("techniczny", ReportType.TECHNICAL), ("sprzedazowy", ReportType.SALES))
    for name, report_type in kinds:
        settings = ReportSettings(report_type=report_type)
        request_report = prepare_request(
            ReportSource(SourceKind.HISTORY, audit_id=audit_id), settings, history
        )
        entry: dict[str, Any] = {}
        try:
            output = generate_report(request_report, pdf=True)
        except ReportError as error:  # np. brak Chromium – HTML nadal powstaje
            entry["pdf_error"] = str(error)
            output = generate_report(request_report)
        html_path = out / f"raport-{name}.html"
        html_path.write_text(output.html, encoding="utf-8")
        entry["html_bytes"] = output.html_bytes
        if output.pdf:
            pdf_path = out / f"raport-{name}.pdf"
            pdf_path.write_bytes(output.pdf)
            entry["pdf_bytes"] = len(output.pdf)
            entry["pdf_pages"] = _pdf_pages(pdf_path)
        reports[name] = entry
    result["reports"] = reports
    return result


def scenario_basic(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    result["navigation"] = _navigation(window, app)
    result["tools"] = _tools()
    result["screenshot"] = _about_screenshot(window, app, out)
    if url:
        result["audit"] = _audit(window, app, url, out)
        audit = result["audit"]
        checks.add("audyt zakończony", audit.get("finished"))
        checks.add("jeden zapis historii", audit.get("history_records") == 1)
        reports = audit.get("reports", {})
        checks.add("bez analizy AI", audit.get("ai_disabled"))
        checks.add("dwa raporty", len(reports) == 2)
        checks.add("PDF raportów", all(item.get("pdf_pages", 0) >= 1 for item in reports.values()))
    navigation = result["navigation"]
    checks.add("nawigacja", all(navigation[key]["ok"] for key in VIEWS))
    about = navigation.get("about", {})
    checks.add("wersja w oknie", about.get("version") == f"Wersja {__version__}")
    return checks


def scenario_page(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    audit = form_audit(window, app, url, lab=True, render=RenderMode.AUTO)
    result["audit"] = audit
    checks.add("formularz gotowy do startu", audit.get("start_enabled"), audit.get("start_hint"))
    checks.add("widok postępu po starcie", audit.get("progress_view"))
    checks.add("audyt zakończony", audit.get("finished"))
    checks.add("wynik strony", audit.get("final_view") == "page_result", audit.get("final_view"))
    checks.add("zapis w historii", audit.get("history_added") == 1)
    stages = set(audit.get("lab_stages", []))
    checks.add("Lighthouse Mobile", "Lighthouse Mobile" in stages, sorted(stages))
    checks.add("Lighthouse Desktop", "Lighthouse Desktop" in stages, sorted(stages))
    checks.add("axe-core", any(stage.startswith("axe-core") for stage in stages))
    view = window.view("page_result")
    if isinstance(view, PageResultView) and view.audit is not None:
        page = view.audit
        result["live"] = {
            "method": page.fetch.method if page.fetch is not None else "",
            "problems": len(page.problems),
            "assessment": page.assessment is not None,
            "notes": list(page.notes),
        }
        checks.add("ocena w wyniku", page.assessment is not None)
        state = view.ai_panel.current_state()
        result["ai_status"] = state.status.value if state is not None else ""
        checks.add("AI wyłączone", state is not None and state.status is AIAnalysisStatus.DISABLED)
    snapshot = _latest(window)
    if snapshot is not None:
        result["snapshot"] = snapshot_info(snapshot)
        checks.add("wersja w zapisie", snapshot.app_version == __version__)
    result["reports"] = export_reports(window, app, out, "strona", source="current")
    _report_checks(
        checks,
        "strona",
        result["reports"],
        ("techniczny-html", "techniczny-pdf", "sprzedazowy-html", "sprzedazowy-pdf"),
    )
    left = _no_bundle_processes(app)
    checks.add("brak Chromium/Node po pracy", not left, left)
    return checks


def scenario_site(
    window: MainWindow,
    app: QApplication,
    result: dict[str, Any],
    url: str,
    out: Path,
    *,
    skip: tuple[AuditCategory, ...] = (),
) -> Checks:
    checks = Checks()
    audit = form_audit(
        window,
        app,
        url,
        site=True,
        lab=True,
        render=RenderMode.AUTO,
        max_pages=12,
        max_depth=3,
        lighthouse_pages=2,
        a11y_pages=6,
        ux_pages=6,
        skip=skip,
    )
    result["audit"] = audit
    checks.add("audyt witryny zakończony", audit.get("finished"))
    checks.add("wynik witryny", audit.get("final_view") == "site_result", audit.get("final_view"))
    checks.add("zapis w historii", audit.get("history_added") == 1)
    view = window.view("site_result")
    if isinstance(view, SiteResultView) and view.site is not None:
        site = view.site
        result["site"] = {
            "start_url": site.start_url,
            "final_start_url": site.final_start_url,
            "discovered": site.discovered,
            "cancelled": site.cancelled,
            "analysed": [
                {
                    "url": record.url,
                    "final_url": record.final_url,
                    "address": record.address,
                    "status": record.status,
                    "depth": record.depth,
                    "source": record.source,
                    "method": record.method,
                    "kind": record.kind.value,
                    "notes": list(record.audit.notes) if record.audit is not None else [],
                }
                for record in site.analysed
            ],
            "unavailable": [
                {"url": record.url, "status": record.status, "error": record.error or ""}
                for record in site.unavailable
            ],
            "skipped": [{"url": item.url, "reason": item.reason} for item in site.skipped],
            "aliases": [
                {"url": record.url, "final_url": record.final_url} for record in site.aliases
            ],
            "robots": site.robots_summary,
            "sitemap": site.sitemap_summary,
            "methods": site.methods(),
            "notes": list(site.notes),
        }
        checks.add("audyt nie przerwany", not site.cancelled)
        state = view.ai_panel.current_state()
        checks.add("AI wyłączone", state is not None and state.status is AIAnalysisStatus.DISABLED)
    snapshot = _latest(window)
    if snapshot is not None:
        result["snapshot"] = snapshot_info(snapshot)
    result["reports"] = export_reports(window, app, out, "witryna", source="current")
    _report_checks(
        checks,
        "witryna",
        result["reports"],
        ("techniczny-html", "techniczny-pdf", "sprzedazowy-html", "sprzedazowy-pdf"),
    )
    left = _no_bundle_processes(app)
    checks.add("brak Chromium/Node po pracy", not left, left)
    return checks


def scenario_site_without_performance(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    return scenario_site(window, app, result, url, out, skip=(AuditCategory.PERFORMANCE,))


def comparison_info(comparison: ComparisonResult) -> dict[str, Any]:
    return {
        "before": comparison.before.audit_id,
        "after": comparison.after.audit_id,
        "counts": {state.value: comparison.count(state) for state in ChangeState},
        "overall": [comparison.overall.before, comparison.overall.after, comparison.overall.delta],
        "categories": {
            item.key: [item.before, item.after, item.delta, item.comparable]
            for item in comparison.categories
        },
        "findings": [
            [change.key, change.state.value, change.finding.title] for change in comparison.findings
        ],
        "improvements": [
            [item.title, item.detail, item.state.value] for item in comparison.top_improvements
        ],
        "regressions": [
            [item.title, item.detail, item.state.value] for item in comparison.top_regressions
        ],
        "metrics": [
            [item.mode, item.key, item.before, item.after, item.significant, item.state.value]
            for item in comparison.performance
        ],
        "pages": [
            [page.normalized_url, page.state.value, page.before_score, page.after_score]
            for page in comparison.pages
        ],
        "summary": comparison.summary,
        "domain_warning": comparison.domain_warning,
    }


def _compare(
    window: MainWindow, app: QApplication, before_id: str, after_id: str
) -> tuple[ComparisonsView | None, ComparisonResult | None]:
    window.navigate_to("comparisons", before_id=before_id, after_id=after_id)
    view = window.view("comparisons")
    if not isinstance(view, ComparisonsView):
        return None, None
    _wait(
        app,
        lambda: (
            view.result is not None
            and view.result.before.audit_id == before_id
            and view.result.after.audit_id == after_id
        ),
        60,
    )
    return view, view.result


def _has_performance(row: SnapshotSummary) -> bool:
    return any(item.key == "performance" and item.score is not None for item in row.categories)


def scenario_history(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    history = window.history_repository
    if history is None:
        checks.add("historia dostępna", False)
        return checks
    window.navigate_to("history")
    view = window.view("history")
    rows = history.list()
    result["rows"] = [
        {
            "audit_id": row.audit_id,
            "kind": row.audit_kind,
            "target": row.target,
            "score": row.overall_score,
            "corrupt": row.corrupt,
            "finished_at": row.finished_at.isoformat(),
        }
        for row in rows
    ]
    if isinstance(view, HistoryView):
        result["table_rows"] = view.model.rowCount()
        result["count_label"] = view.count_label.text()
        checks.add("tabela historii", view.model.rowCount() == len(rows), result["count_label"])
        filters: dict[str, int] = {}
        for kind in ("site", "url", "all"):
            view.kind_filter.set_current(kind)
            app.processEvents()
            filters[f"rodzaj:{kind}"] = view.proxy.rowCount()
        domain = next((row.domain for row in rows if row.domain), "")
        view.search.setText(domain or "nie-ma-takiej-witryny")
        app.processEvents()
        filters["szukaj:domena"] = view.proxy.rowCount()
        view.search.setText("nie-ma-takiej-witryny.example")
        app.processEvents()
        filters["szukaj:brak"] = view.proxy.rowCount()
        result["filter_empty_label"] = view.empty_label.isVisibleTo(view)
        view.search.clear()
        view.p1_filter.setChecked(True)
        app.processEvents()
        filters["tylko-p1"] = view.proxy.rowCount()
        view.p1_filter.setChecked(False)
        app.processEvents()
        filters["po-wyczyszczeniu"] = view.proxy.rowCount()
        result["filters"] = filters
        checks.add("filtr: brak wyników", filters["szukaj:brak"] == 0)
        checks.add("filtr: komunikat pustej listy", result["filter_empty_label"])
        checks.add("filtr: wyczyszczenie", filters["po-wyczyszczeniu"] == len(rows))
        checks.add(
            "filtr: rodzaje",
            filters["rodzaj:site"] + filters["rodzaj:url"] <= len(rows)
            and filters["rodzaj:all"] == len(rows),
        )
    details: dict[str, Any] = {}
    for row in rows:
        window.navigate_to("history_detail", audit_id=row.audit_id)
        app.processEvents()
        detail = window.view("history_detail")
        snapshot = detail.snapshot if isinstance(detail, HistoricalAuditView) else None
        details[row.audit_id] = (
            snapshot_info(snapshot) | {"view": window.current_key}
            if snapshot is not None and snapshot.audit_id == row.audit_id
            else {"opened": False, "view": window.current_key, "corrupt": row.corrupt}
        )
    result["details"] = details
    healthy = [row for row in rows if not row.corrupt]
    checks.add(
        "szczegóły zapisów",
        all("score" in details[row.audit_id] for row in healthy),
        f"{len(healthy)} poprawnych z {len(rows)}",
    )
    window.navigate_to("dashboard")
    checks.add("program działa po otwarciu wszystkich zapisów", window.current_key == "dashboard")
    sites = [row for row in healthy if row.audit_kind == "site"]  # od najnowszego
    measured = [row for row in sites if _has_performance(row)]
    if len(measured) >= 2:
        after, before = measured[0], measured[1]
        comparisons, comparison = _compare(window, app, before.audit_id, after.audit_id)
        if comparisons is not None and comparison is not None:
            result["comparison"] = comparison_info(comparison)
            checks.add(
                "porównanie wybranej pary",
                comparison.before.audit_id == before.audit_id
                and comparison.after.audit_id == after.audit_id,
            )
            comparisons.open_report()
            _pump(app, 0.3)
            result["comparison_reports"] = export_reports(
                window, app, out, "porownanie", types=(ReportType.TECHNICAL,)
            )
            _report_checks(
                checks,
                "porównanie",
                result["comparison_reports"],
                ("techniczny-html", "techniczny-pdf"),
            )
        checks.add("wynik porównania", "comparison" in result)
    if len(sites) >= 2 and not _has_performance(sites[0]):
        # AFTER bez obszaru Wydajność: brak danych nie może dawać fałszywych zmian.
        _view, missing = _compare(window, app, sites[1].audit_id, sites[0].audit_id)
        if missing is not None:
            result["comparison_missing"] = comparison_info(missing)
        checks.add("porównanie z brakiem danych", "comparison_missing" in result)
    if healthy:
        result["history_reports"] = export_reports(
            window,
            app,
            out,
            "historia",
            types=(ReportType.TECHNICAL,),
            source="history",
            audit_id=healthy[-1].audit_id,
        )
        _report_checks(checks, "historia", result["history_reports"], ("techniczny-html",))
    return checks


def scenario_cancel(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    base = url if url.endswith("/") else url + "/"
    history_before = _history_count(window)
    monitor = LoopMonitor()

    # 1. Crawler: kilka stron witryny z wolnymi odpowiedziami, potem „Anuluj”.
    crawled: list[int] = []

    def on_crawl(progress: object) -> None:
        if isinstance(progress, CrawlProgress):
            crawled.append(progress.analysed)

    window.runner.progress.connect(on_crawl)

    def cancel_when_crawling() -> None:
        _wait(app, lambda: bool(crawled) and max(crawled) >= 2, 60)
        window.cancel_audit()

    crawler = form_audit(
        window,
        app,
        base + SLOW_SITE_PATH,
        site=True,
        lab=False,
        max_pages=40,
        on_started=cancel_when_crawling,
        timeout=120,
    )
    window.runner.progress.disconnect(on_crawl)
    crawler["threads_after"] = window.runner.running_threads()
    _wait(app, lambda: window.runner.running_threads() == 0, 15)
    crawler["threads_settled"] = window.runner.running_threads()
    crawler["bundle_processes"] = _no_bundle_processes(app)
    result["crawler"] = crawler
    checks.add("crawler: anulowanie zakończone", crawler.get("finished"))
    checks.add("crawler: brak wątków", crawler["threads_settled"] == 0)
    checks.add("crawler: wynik częściowy nie w historii", crawler.get("history_added") == 0)
    checks.add("crawler: brak procesów", not crawler["bundle_processes"])

    # 2. Lighthouse: anulowanie w trakcie pomiaru (strona z wolnym zasobem).
    measuring: list[str] = []

    def on_lab(progress: object) -> None:
        if isinstance(progress, CrawlProgress) and progress.lab is not None:
            measuring.append(progress.lab.stage)

    window.runner.progress.connect(on_lab)
    seen_processes: list[str] = []

    def cancel_when_measuring() -> None:
        _wait(app, lambda: "Lighthouse" in measuring, 120)
        _wait(app, lambda: bool(bundle_processes()), 30)
        _pump(app, 1.0)
        seen_processes.extend(bundle_processes())
        window.cancel_audit()

    lighthouse = form_audit(
        window,
        app,
        base + SLOW_PAGE_PATH,
        lab=True,
        on_started=cancel_when_measuring,
        timeout=180,
    )
    window.runner.progress.disconnect(on_lab)
    _wait(app, lambda: window.runner.running_threads() == 0, 15)
    lighthouse["processes_during"] = seen_processes
    lighthouse["threads_settled"] = window.runner.running_threads()
    lighthouse["bundle_processes"] = _no_bundle_processes(app)
    lighthouse["view_after"] = window.current_key
    result["lighthouse"] = lighthouse
    checks.add("Lighthouse: pomiar trwał przed anulowaniem", "Lighthouse" in measuring)
    checks.add("Lighthouse: procesy działały", bool(seen_processes), seen_processes)
    checks.add("Lighthouse: anulowanie zakończone", lighthouse.get("finished"))
    checks.add("Lighthouse: brak wątków", lighthouse["threads_settled"] == 0)
    checks.add("Lighthouse: brak procesów", not lighthouse["bundle_processes"])
    checks.add("Lighthouse: nic w historii", lighthouse.get("history_added") == 0)

    # 3. PDF: anulowanie eksportu raportu zapisanego audytu.
    history = window.history_repository
    rows = history.list() if history is not None else ()
    pdf: dict[str, Any] = {"available": bool(rows)}
    if rows:
        largest = max(rows, key=lambda row: row.analysed_pages)
        window.navigate_to("reports", source="history", audit_id=largest.audit_id)
        view = window.view("reports")
        if isinstance(view, ReportsView):
            view.report_type.set_current(ReportType.TECHNICAL.value)
            _wait(app, lambda: not view.runner.busy, 120)
            target = out / "anulowany.pdf"
            target.unlink(missing_ok=True)
            with save_dialog_answer(target):
                view.export_pdf()
            pdf["busy"] = _wait(app, lambda: view.runner.busy, 10)
            _pump(app, 0.4)
            view.cancel()
            pdf["finished"] = _wait(app, lambda: not view.runner.busy, 60)
            _pump(app, 0.3)
            pdf["status"] = view.status.text()
            pdf["file_left"] = target.exists()
            pdf["parts_left"] = sorted(item.name for item in out.glob("*.part"))
            pdf["threads"] = view.runner.running_threads()
            pdf["bundle_processes"] = _no_bundle_processes(app)
            checks.add("PDF: anulowanie", pdf["finished"] and "anulowano" in pdf["status"].lower())
            checks.add("PDF: brak pliku", not pdf["file_left"] and not pdf["parts_left"])
            checks.add("PDF: brak procesów", not pdf["bundle_processes"])
    result["pdf"] = pdf

    # 4. Program przyjmuje kolejne zadanie.
    after = form_audit(window, app, base, lab=False, timeout=180)
    result["after_cancel"] = after
    checks.add("kolejny audyt po anulowaniach", after.get("final_view") == "page_result")
    checks.add("historia: tylko ukończony audyt", _history_count(window) == history_before + 1)
    result["max_event_loop_gap_s"] = monitor.stop()
    checks.add(
        "okno odpowiada (przerwa pętli zdarzeń < 2 s)",
        result["max_event_loop_gap_s"] < 2.0,
        result["max_event_loop_gap_s"],
    )
    return checks


def scenario_ai(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    services = window.ai.services
    navigation = _navigation(window, app)
    result["key_status"] = navigation["ai_section"]["key_status"]
    checks.add(
        "Brak klucza Gemini i DeepSeek",
        result["key_status"] == {"gemini": "Brak klucza", "deepseek": "Brak klucza"},
        result["key_status"],
    )
    default = services.default_selection()
    result["default_model"] = default.label
    checks.add("domyślnie Gemini", default.provider_id == "gemini", default.label)

    # Audyt z domyślnym modelem bez klucza – audyt się wykonuje, analiza AI jest pomijana.
    audit = form_audit(window, app, url, lab=False, ai_default=True, timeout=300)
    result["audit_default_model"] = audit
    checks.add("podpowiedź o braku klucza", "Skonfiguruj klucz API" in audit.get("ai_hint", ""))
    checks.add("audyt z modelem bez klucza", audit.get("final_view") == "page_result")
    checks.add("zapis w historii", audit.get("history_added") == 1)
    view = window.view("page_result")
    if isinstance(view, PageResultView):
        panel = view.ai_panel
        _wait(app, lambda: window.ai.running_threads() == 0, 30)
        state = panel.current_state()
        result["state_without_key"] = {
            "status": state.status.value if state is not None else "",
            "title": state.title if state is not None else "",
            "message": state.message if state is not None else "",
            "settings_button": panel.settings_button.isVisibleTo(panel),
            "retry_button": panel.retry_button.text(),
        }
        checks.add(
            "AI: brak konfiguracji",
            state is not None and state.status is AIAnalysisStatus.NOT_CONFIGURED,
            result["state_without_key"]["status"],
        )
        checks.add("AI: przycisk Skonfiguruj klucz API", panel.settings_button.isVisibleTo(panel))
        dialog = AIModelDialog(services, default, navigate=window.navigate_to, parent=window)
        result["retry_dialog"] = {
            "generate_enabled": dialog.generate_button.isEnabled(),
            "hint": dialog.key_hint.text(),
            "settings_button": dialog.settings_button.isVisibleTo(dialog),
        }
        dialog.reject()
        dialog.deleteLater()
        checks.add("Ponów: bez klucza nie wysyła", not result["retry_dialog"]["generate_enabled"])
        checks.add("Ponów: komunikat", "Skonfiguruj klucz API" in result["retry_dialog"]["hint"])
        panel.settings_button.click()
        app.processEvents()
        checks.add("Skonfiguruj klucz API → Ustawienia", window.current_key == "settings")
    reports = export_reports(
        window, app, out, "ai-bez-klucza", types=(ReportType.TECHNICAL,), source="current"
    )
    result["reports"] = reports
    _report_checks(checks, "AI", reports, ("techniczny-html", "techniczny-pdf"))

    # „Bez analizy AI” – stan DISABLED, „Generuj analizę AI” zamiast „Ponów”.
    disabled = form_audit(window, app, url, lab=False, timeout=300)
    result["audit_without_ai"] = disabled
    view = window.view("page_result")
    if isinstance(view, PageResultView):
        state = view.ai_panel.current_state()
        result["state_disabled"] = state.status.value if state is not None else ""
        checks.add(
            "Bez analizy AI", state is not None and state.status is AIAnalysisStatus.DISABLED
        )
        checks.add("Generuj analizę AI", view.ai_panel.retry_button.text() == "Generuj analizę AI")
    checks.add("brak wątków AI", window.ai.running_threads() == 0)
    return checks


def scenario_credentials(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    checks = Checks()
    store = credentials.default_credential_store()
    source = CredentialManagerSource(store)
    result["available"] = store.available
    checks.add("Credential Manager dostępny", store.available)
    if not store.available:
        return checks
    providers = ("gemini", "deepseek")
    before = {name: source.status(name).configured for name in providers}
    target = f"{TARGET_PREFIX}Test-{uuid.uuid4().hex}"
    secret = f"autotest-{uuid.uuid4().hex}"
    result["target"] = target
    result["test_secret"] = secret  # wpis testowy (nie klucz API) – do kontroli wycieków
    try:
        store.write(target, secret)
        checks.add("zapis wpisu testowego", True)
        checks.add("odczyt wpisu testowego", store.read(target) == secret)
    finally:
        removed = store.delete(target)
    checks.add("usunięcie wpisu testowego", removed)
    checks.add("wpis testowy nie istnieje", store.read(target) is None)
    checks.add("ponowne usunięcie zwraca False", store.delete(target) is False)
    after = {name: source.status(name).configured for name in providers}
    result["real_entries"] = {"before": before, "after": after}
    checks.add("prawdziwe wpisy bez zmian", before == after, after)
    return checks


def _json_strings(value: object) -> Generator[str, None, None]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_strings(item)


def _page_audit(window: MainWindow) -> tuple[PageResultView | None, dict[str, Any]]:
    view = window.view("page_result")
    if not isinstance(view, PageResultView) or view.audit is None:
        return None, {}
    audit = view.audit
    fetch = audit.fetch
    return view, {
        "source": audit.source,
        "kind": audit.kind.value,
        "method": fetch.method if fetch is not None else "",
        "render_mode": fetch.render_mode if fetch is not None else "",
        "notes": list(audit.notes),
        "source_button": {
            "visible": not view.source_button.isHidden(),
            "enabled": view.source_button.isEnabled(),
        },
    }


def _fetch_into_editor(
    view: NewAuditView, app: QApplication, url: str, *, rendered: bool, cancel_after: float = 0.0
) -> dict[str, Any]:
    """„Pobierz kod” w trybie „Kod HTML” (opcjonalnie anulowane po ``cancel_after`` s)."""
    view.fetch_url_input.setText(url)
    view.fetch_mode.set_current("rendered" if rendered else "server")
    started = time.monotonic()
    view.fetch_button.click()
    running = view.fetch_runner.busy
    cancel_seconds = None
    if cancel_after and running:
        _pump(app, cancel_after)
        view.fetch_cancel_button.click()
        cancelled_at = time.monotonic()
        _wait(app, lambda: not view.fetch_runner.busy, 30)
        cancel_seconds = round(time.monotonic() - cancelled_at, 1)
    finished = _wait(app, lambda: not view.fetch_runner.busy, 90)
    _wait(app, lambda: view.fetch_runner.running_threads() == 0, 10)
    request = view.build_request()
    return {
        "url": url,
        "rendered": rendered,
        "started": running,
        "finished": finished,
        "seconds": round(time.monotonic() - started, 1),
        "cancel_seconds": cancel_seconds,
        "status": view.fetch_status.text(),
        "tone": view.fetch_status.property("tone") or "",
        "html": view.html_edit.toPlainText(),
        "source_name": request.source_name if request is not None else None,
        "threads": view.fetch_runner.running_threads(),
    }


def scenario_page_source(
    window: MainWindow, app: QApplication, result: dict[str, Any], url: str, out: Path
) -> Checks:
    """Wersja 2.8.0: dane logowania w adresie, tryby renderowania, „Kod strony”, „Pobierz kod”."""
    checks = Checks()
    base = url if url.endswith("/") else url + "/"
    window.navigate_to("new_audit", mode="url")
    form = window.view("new_audit")
    if not isinstance(form, NewAuditView):
        checks.add("widok Nowy audyt", False)
        return checks
    form.url_input.setText("https://uzytkownik:haslo@example.com/")
    app.processEvents()
    feedback = form.url_feedback.text()
    checks.add(
        "adres z danymi logowania odrzucony",
        feedback == CREDENTIALS_MESSAGE and not form.start_button.isEnabled(),
        feedback,
    )
    checks.add(
        "domyślny tryb renderowania: Automatycznie",
        form.render_switch.current() == RenderMode.AUTO.value,
        form.render_switch.current(),
    )

    # Tryb „Automatycznie”: SPA renderowana, „Kod strony” z obiema kartami.
    spa_url = base + "aplikacja"
    audit = form_audit(window, app, spa_url, lab=False, render=RenderMode.AUTO, timeout=300)
    view, info = _page_audit(window)
    result["auto"] = {**audit, "page": info}
    checks.add("SPA – audyt zakończony", audit.get("finished") and view is not None)
    checks.add(
        "SPA – analiza wyrenderowanego DOM",
        info.get("method") == "Przeglądarka (JavaScript)" and info.get("render_mode") == "auto",
        info.get("method"),
    )
    checks.add("„Kod strony” dostępny", info.get("source_button", {}).get("enabled"))
    if view is not None:
        dialog = view.show_source()
        _pump(app, 0.3)
        checks.add("okno „Kod strony”", dialog is not None)
        if dialog is not None:
            source = dialog.source
            rendered_tab = dialog.tabs.button("rendered")
            checks.add(
                "karta „HTML po wyrenderowaniu”",
                rendered_tab.isEnabled() and dialog.current_tab == "rendered",
            )
            checks.add(
                "kod po wyrenderowaniu zawiera treść z JavaScript",
                "Kalkulator kosztów remontu</h1>" in dialog.editor.toPlainText(),
            )
            dialog.tabs.set_current("server")
            _pump(app, 0.2)
            server_text = dialog.editor.toPlainText()
            checks.add(
                "kod z serwera bez treści z JavaScript",
                '<div id="root"></div>' in server_text and "Oblicz orientacyjny" not in server_text,
            )
            dialog.copy()
            clipboard = QApplication.clipboard().text()
            checks.add("Kopiuj", clipboard == source.server_html, len(clipboard))
            target = out / "kod-strony-serwer.html"
            target.unlink(missing_ok=True)
            with save_dialog_answer(target):
                saved = dialog.save()
            content = target.read_text(encoding="utf-8") if target.is_file() else ""
            checks.add("Zapisz jako .html", saved == target and content == source.server_html)
            dialog.close()
            _pump(app, 0.3)
            snapshot = _latest(window)
            history = window.history_repository
            if snapshot is not None and history is not None:
                exported = out / "kod-strony-historia.json"
                history.export_json(snapshot.audit_id, exported)
                data = json.loads(exported.read_text(encoding="utf-8"))
                stored = [
                    text
                    for text in _json_strings(data)
                    if source.server_html in text
                    or (source.rendered_html is not None and source.rendered_html in text)
                ]
                checks.add("kod strony nie trafia do historii", not stored, len(stored))
                exported.unlink(missing_ok=True)

    # Tryb „Tylko HTTP”: ta sama SPA bez przeglądarki (z ostrzeżeniem w wyniku).
    audit = form_audit(window, app, spa_url, lab=False, render=RenderMode.HTTP_ONLY, timeout=300)
    _view, info = _page_audit(window)
    result["http_only"] = {**audit, "page": info}
    checks.add(
        "Tylko HTTP – bez przeglądarki",
        audit.get("finished") and info.get("method") == "HTTP",
        info.get("method"),
    )
    checks.add(
        "Tylko HTTP – ostrzeżenie o JavaScript",
        any("Tylko HTTP" in note for note in info.get("notes", [])),
    )

    # Tryb „Zawsze”: strona próbująca pobrać plik i zarejestrować service worker.
    downloads = Path.home() / "Downloads"
    before = set(downloads.iterdir()) if downloads.is_dir() else set()
    audit = form_audit(
        window, app, base + "pobieranie", lab=False, render=RenderMode.ALWAYS, timeout=300
    )
    view, info = _page_audit(window)
    result["always"] = {**audit, "page": info}
    checks.add(
        "Zawsze – strona wyrenderowana",
        audit.get("finished") and info.get("method") == "Przeglądarka (JavaScript)",
        info.get("method"),
    )
    source = view.sources.get(view.audit) if view is not None and view.audit else None
    rendered_html = source.rendered_html or "" if source is not None else ""
    checks.add(
        "service worker zablokowany, treść wyrenderowana",
        'data-sw="blocked"' in rendered_html and "Treść dodana przez JavaScript" in rendered_html,
    )
    after = set(downloads.iterdir()) if downloads.is_dir() else set()
    checks.add(
        "brak pobranych plików", not (after - before), sorted(str(p) for p in after - before)
    )

    # „Pobierz kod” w trybie „Kod HTML”.
    window.navigate_to("new_audit", mode="html")
    _pump(app, 0.3)
    checks.add("ostrzeżenie trybu „Kod HTML”", form.html_warning.isVisibleTo(form))
    fetches = {
        "serwer": _fetch_into_editor(form, app, base, rendered=False),
        "renderowany": _fetch_into_editor(form, app, spa_url, rendered=True),
    }
    server, rendered = fetches["serwer"], fetches["renderowany"]
    checks.add(
        "Pobierz kod – z serwera",
        server["finished"] and "Remonty mieszkań w Krakowie" in server["html"],
        server["status"],
    )
    checks.add(
        "Pobierz kod – po wyrenderowaniu",
        rendered["finished"] and "Kalkulator kosztów remontu</h1>" in rendered["html"],
        rendered["status"],
    )
    checks.add(
        "Pobierz kod – nazwa źródła to adres",
        rendered["source_name"] == spa_url,
        rendered["source_name"],
    )
    fetches["404"] = missing = _fetch_into_editor(form, app, base + "nie-istnieje", rendered=False)
    checks.add(
        "Pobierz kod – błąd 404 bez zmiany edytora",
        missing["tone"] == "negative" and missing["html"] == rendered["html"],
        missing["status"],
    )
    fetches["anulowanie"] = cancelled = _fetch_into_editor(
        form, app, base + SLOW_PAGE_PATH, rendered=True, cancel_after=1.0
    )
    checks.add(
        "Pobierz kod – anulowanie",
        cancelled["started"]
        and cancelled["status"] == "Pobieranie kodu przerwane."
        and cancelled["cancel_seconds"] is not None
        and cancelled["cancel_seconds"] < 10
        and cancelled["threads"] == 0,
        f"{cancelled['status']} ({cancelled['cancel_seconds']} s)",
    )
    result["fetch"] = {
        name: {key: value for key, value in item.items() if key != "html"}
        | {"html_chars": len(item["html"])}
        for name, item in fetches.items()
    }

    # Audyt pobranego kodu (tryb „Kod HTML”): źródłem jest adres strony.
    for category, chip in form.category_chips.items():
        chip.setChecked(category is not AuditCategory.PERFORMANCE)
    selector = form.ai_selector
    if selector is not None:
        selector.select(None)
    form.start_button.click()
    finished = _wait(app, lambda: not window.runner.busy, 120)
    _pump(app, 0.3)
    _view, info = _page_audit(window)
    result["html_audit"] = info
    checks.add(
        "audyt pobranego kodu",
        finished and info.get("kind") == AuditKind.HTML.value and info.get("source") == spa_url,
        info.get("source"),
    )
    checks.add(
        "„Kod strony” ukryty dla audytu HTML",
        not info.get("source_button", {}).get("visible"),
    )
    left = _no_bundle_processes(app)
    checks.add("brak Chromium/Node po pracy", not left, left)
    return checks


# --- układ okna -------------------------------------------------------------------------------


def _layout_widgets(layout: QLayout) -> list[QWidget]:
    widgets: list[QWidget] = []
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            widgets.append(widget)
        child = item.layout()
        if child is not None:
            widgets.extend(_layout_widgets(child))
    return widgets


def layout_problems(root: QWidget) -> list[str]:
    """Poziome przepełnienie, obcięte teksty, nachodzące elementy i brak przewijania."""
    problems: list[str] = []
    for area in root.findChildren(QScrollArea):
        if not area.isVisibleTo(root):
            continue
        inner = area.widget()
        if inner is None:
            continue
        viewport = area.viewport()
        if inner.width() > viewport.width() + 1:
            problems.append(
                f"przepełnienie w poziomie: treść {inner.width()} > widok {viewport.width()}"
            )
        if inner.height() > viewport.height() + 1 and area.verticalScrollBar().maximum() == 0:
            problems.append("brak przewijania w pionie przy wysokiej treści")
    for label in root.findChildren(QLabel):
        if (
            not label.isVisibleTo(root)
            or not label.text()
            or isinstance(label, ElidedLabel)
            or label.width() <= 0
        ):
            continue
        text = label.text().replace("\n", " ")[:70]
        if label.wordWrap():
            needed = label.heightForWidth(label.width())
            if needed > label.height() + 2:
                problems.append(f"obcięty tekst ({needed} > {label.height()} px): {text}")
        elif label.sizeHint().width() > label.width() + 2:
            problems.append(
                f"obcięty tekst ({label.sizeHint().width()} > {label.width()} px): {text}"
            )
    for button in root.findChildren(QAbstractButton):
        if not button.isVisibleTo(root) or not button.text():
            continue
        if button.sizeHint().width() > button.width() + 2:
            problems.append(
                f"obcięty przycisk ({button.sizeHint().width()} > {button.width()} px): "
                f"{button.text()[:50]}"
            )
    for widget in [root, *root.findChildren(QWidget)]:
        layout = widget.layout()
        if layout is None or not widget.isVisibleTo(root):
            continue
        visible = [
            child
            for child in _layout_widgets(layout)
            if child.isVisibleTo(root) and child.parentWidget() is widget
        ]
        for index, first in enumerate(visible):
            for second in visible[index + 1 :]:
                overlap = first.geometry().intersected(second.geometry())
                if overlap.width() > 1 and overlap.height() > 1:
                    problems.append(
                        f"nachodzące elementy: {type(first).__name__} i {type(second).__name__} "
                        f"({overlap.width()}×{overlap.height()} px)"
                    )
    return problems


def scenario_ui(
    window: MainWindow,
    app: QApplication,
    result: dict[str, Any],
    url: str,
    out: Path,
    size: tuple[int, int],
) -> Checks:
    checks = Checks()
    window.showNormal()
    window.resize(*size)
    _pump(app, 0.5)
    result["window"] = {
        "requested": list(size),
        "size": [window.width(), window.height()],
        "minimum": [window.minimumWidth(), window.minimumHeight()],
        "device_pixel_ratio": window.devicePixelRatio(),
    }
    label = f"{size[0]}x{size[1]}@{window.devicePixelRatio():g}"
    shots: dict[str, Any] = {}

    def check(name: str) -> None:
        _pump(app, 0.6)
        view = window.stack.currentWidget()
        problems = layout_problems(view) if view is not None else ["brak widoku"]
        problems += [f"pasek boczny: {item}" for item in layout_problems(window.sidebar)] + [
            f"nagłówek: {item}" for item in layout_problems(window.header)
        ]
        path = out / f"ui-{label}-{name}.png"
        window.grab().save(str(path))
        shots[name] = {"view": window.current_key, "problems": problems, "path": str(path)}
        checks.add(f"układ: {name}", not problems, "; ".join(problems[:4]))

    window.navigate_to("dashboard")
    check("dashboard")
    window.navigate_to("new_audit", mode="url")
    check("nowy-audyt")
    window.navigate_to("new_audit", mode="site")
    check("nowy-audyt-witryna")
    window.navigate_to("new_audit", mode="html")  # wersja 2.8.0: „Pobierz kod” i ostrzeżenie
    form = window.view("new_audit")
    if isinstance(form, NewAuditView):
        form.fetch_url_input.setText("https://www.example.com/bardzo/dlugi/adres/strony?id=1")
    check("nowy-audyt-html")
    if isinstance(form, NewAuditView):
        offset = form.scroll_area.verticalScrollBar().value()
        checks.add("Kod HTML: początek formularza widoczny", offset == 0, offset)

    def dialog_check(name: str) -> None:
        """Okno „Kod strony” (wersja 2.8.0): mieści się na ekranie, bez problemów układu."""
        view = window.view("page_result")
        dialog = view.show_source() if isinstance(view, PageResultView) else None
        if dialog is None:
            checks.add(f"układ: {name}", False, "brak kodu strony w sesji")
            return
        _pump(app, 0.6)
        problems = layout_problems(dialog)
        # Platforma offscreen (1920 × 1080 @150 %) ma umowny ekran mniejszy niż samo okno
        # programu – wtedy „ekranem” jest okno programu (1280 × 720 punktów).
        offscreen = QApplication.platformName() == "offscreen"
        available = window.geometry() if offscreen else dialog.screen().availableGeometry()
        frame = dialog.frameGeometry()
        if frame.width() > available.width() or frame.height() > available.height():
            problems.append(
                f"okno większe niż ekran: {frame.width()}×{frame.height()} > "
                f"{available.width()}×{available.height()}"
            )
        path = out / f"ui-{label}-{name}.png"
        dialog.grab().save(str(path))
        shots[name] = {"view": "page_source", "problems": problems, "path": str(path)}
        checks.add(f"układ: {name}", not problems, "; ".join(problems[:4]))
        dialog.close()
        _pump(app, 0.3)

    def progress_shot() -> None:
        _wait(app, lambda: window.current_key == "audit_progress", 10)
        _pump(app, 1.5)
        check("postep")
        window.cancel_audit()

    if url:
        base = url if url.endswith("/") else url + "/"
        form_audit(
            window,
            app,
            base + SLOW_SITE_PATH,
            site=True,
            lab=False,
            max_pages=40,
            on_started=progress_shot,
            timeout=180,
        )
        form_audit(window, app, url, lab=False, timeout=300)
        check("wynik-strony")
        dialog_check("kod-strony")
        form_audit(window, app, url, site=True, lab=False, max_pages=6, timeout=300)
        check("wynik-witryny")
    window.navigate_to("history")
    check("historia")
    history = window.history_repository
    rows = [row for row in history.list() if not row.corrupt] if history is not None else []
    sites = [row for row in rows if row.audit_kind == "site"]
    if rows:
        detail = max(rows, key=lambda row: row.analysed_pages)
        window.navigate_to("history_detail", audit_id=detail.audit_id)
        check("historia-szczegoly")
    if len(sites) >= 2:
        window.navigate_to("comparisons", before_id=sites[1].audit_id, after_id=sites[0].audit_id)
        comparisons = window.view("comparisons")
        if isinstance(comparisons, ComparisonsView):
            _wait(app, lambda: comparisons.result is not None, 60)
        check("porownania")
    window.navigate_to("reports")
    reports = window.view("reports")
    if isinstance(reports, ReportsView):
        _wait(app, lambda: not reports.runner.busy, 120)
        check("raporty")
        reports.report_type.set_current(ReportType.SALES.value)
        _wait(app, lambda: not reports.runner.busy, 120)
        check("raporty-sprzedazowy")
        reports.report_type.set_current(ReportType.TECHNICAL.value)
    window.navigate_to("settings")
    check("ustawienia")
    window.navigate_to("settings", section="ai")
    check("ustawienia-ai")
    settings = window.view("settings")
    if isinstance(settings, SettingsView):
        settings.scroll_area.ensureWidgetVisible(settings.about_technologies, 0, 40)
    check("o-programie")
    result["views"] = shots
    left = _no_bundle_processes(app)
    checks.add("brak Chromium/Node po pracy", not left, left)
    return checks


def _parse_size(text: str) -> tuple[int, int]:
    width, _, height = text.lower().partition("x")
    return (int(width), int(height)) if width.isdigit() and height.isdigit() else (1360, 860)


def run_self_test(
    app: QApplication,
    window: MainWindow,
    report: Path,
    url: str = "",
    out: Path | None = None,
    scenario: str = "podstawowy",
    size: str = "",
) -> int:
    """Wykonuje scenariusz autotestu i zapisuje wynik JSON; zwraca 0, gdy wszystko przeszło."""
    out = out or report.parent
    out.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "app": APP_NAME,
        "version": __version__,
        "scenario": scenario,
        "display_name": QApplication.applicationDisplayName(),
        "frozen": is_frozen(),
        "user_data_dir": str(user_data_dir()),
        "errors": [],
    }
    checks = Checks()
    started = time.monotonic()
    try:
        if scenario not in SCENARIOS:
            raise ValueError(f"nieznany scenariusz: {scenario}")
        if scenario == "ui":
            checks = scenario_ui(window, app, result, url, out, _parse_size(size))
        else:
            window.showMinimized()  # bez zabierania fokusu podczas autotestu
            app.processEvents()
            runner = {
                "podstawowy": scenario_basic,
                "strona": scenario_page,
                "witryna": scenario_site,
                "witryna-bez-wydajnosci": scenario_site_without_performance,
                "historia": scenario_history,
                "anulowanie": scenario_cancel,
                "ai": scenario_ai,
                "klucze": scenario_credentials,
                "kod-strony": scenario_page_source,
            }[scenario]
            checks = runner(window, app, result, url, out)
    except Exception as error:  # wynik autotestu ma opisać błąd, a nie zakończyć się bez śladu
        log.exception("Autotest %s nie powiódł się", scenario)
        result["errors"].append(f"{type(error).__name__}: {error}")
    finally:
        window.close()
        app.processEvents()
    result["seconds"] = round(time.monotonic() - started, 1)
    result["checks"] = checks.items
    result["failed"] = checks.failed
    ok = not result["errors"] and not checks.failed and bool(checks.items)
    result["ok"] = ok
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok else 1
