"""Etap 23: testy end-to-end pełnych przepływów przez okno aplikacji.

Audyty idą prawdziwą drogą (``MainWindow`` → ``AuditRunner`` → silnik → historia → widoki →
raporty) na lokalnej witrynie (127.0.0.1, świadomie dopuszczonej zmienną testową). Pomiary
laboratoryjne są wyłączone tam, gdzie scenariusz ich nie dotyczy; scenariusz F z Lighthouse i
axe-core wymaga Chromium i jest wtedy pomijany. AI działa na lokalnym transporcie z kluczami w
magazynie w pamięci – bez prawdziwych zapytań.

Scenariusze:

* A – audyt strony → wynik → historia → raport HTML i PDF,
* B – audyt witryny → wynik witryny → historia → ponowne otwarcie → raport,
* C – dwa audyty → BEFORE / AFTER → raport porównania,
* D – audyt z analizą AI → historia → nowe okno (ponowne uruchomienie) → raport z zapisaną analizą,
* E – awaria providera AI → audyt, historia i raport bez AI działają → „Ponów analizę AI”,
* F – anulowanie (crawler, Lighthouse/axe, AI, PDF) bez pozostawionych wątków, procesów i plików.
"""

from __future__ import annotations

import importlib.util
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication, QFileDialog
from tests.ai_analysis_fakes import (
    MemoryCredentialStore,
    analysis_payload,
    provider_reply,
    selection,
)
from tests.ai_fakes import GEMINI_KEY, FakeTransport, response
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.ai.analysis import AIAnalysisStatus
from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.credentials import TARGETS
from audyt_stron.core.ai.http import HttpCancelled, HttpRequest
from audyt_stron.core.ai.storage import load_record
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.perf.tools import LighthouseTools, find_chromium
from audyt_stron.ui.ai_controller import AIServices
from audyt_stron.ui.ai_runner import AIRuntime
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.history_detail import HistoricalAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.reports import ReportsView
from audyt_stron.ui.views.site_result import SiteResultView

ALL = tuple(AuditCategory)
NO_LAB = AuditOptions(delay_s=0.0, perf_mobile=False, perf_desktop=False, run_axe=False)
HAS_CHROMIUM = importlib.util.find_spec("playwright") is not None and find_chromium() is not None
PAGE = html_page(
    "Usługi remontowe – Kraków",
    body="<h1>Remonty mieszkań</h1><p>Zażółć gęślą jaźń 🙂</p><img src='/a.png'>",
    links=("/oferta", "/kontakt", "/blog/wpis"),
)
ROUTES: dict[str, Any] = {
    "/": PAGE,
    "/oferta": html_page("Oferta", body="<h1>Oferta</h1>", links=("/", "/kontakt")),
    "/kontakt": html_page("Kontakt", body="<h1>Kontakt</h1><form><input></form>", links=("/",)),
    "/blog/wpis": html_page("Wpis", body="<h1>Wpis</h1>"),
}


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()


def ai_ready(panel: Any) -> bool:
    state = panel.current_state()
    return state is not None and state.status is AIAnalysisStatus.READY


def temp_entries() -> set[str]:
    return {item.name for item in Path(tempfile.gettempdir()).iterdir()}


@dataclass
class App:
    window: MainWindow
    history: HistoryRepository
    transport: FakeTransport
    settings: QSettings
    folder: Path
    qapp: QApplication

    def audit(self, request: AuditRequest, result_view: str) -> None:
        self.window.start_audit(request)
        wait_until(self.qapp, lambda: self.window.current_key == result_view)
        wait_until(self.qapp, lambda: not self.window.runner.busy)

    def reports(self, **params: object) -> ReportsView:
        self.window.navigate_to("reports", **params)
        view = self.window.view("reports")
        assert isinstance(view, ReportsView)
        wait_until(self.qapp, lambda: not view.runner.busy)
        return view

    def export(
        self, view: ReportsView, kind: str, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> Path:
        path = self.folder / f"{name}.{kind}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(path), ""))
        (view.export_html if kind == "html" else view.export_pdf)()
        wait_until(self.qapp, lambda: not view.runner.busy, timeout=120)
        assert path.is_file(), f"brak pliku {path.name}"
        return path


def make_app(qapp: QApplication, folder: Path, transport: FakeTransport | None = None) -> App:
    folder.mkdir(parents=True, exist_ok=True)
    settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
    history = HistoryRepository(folder / "history.sqlite3")
    transport = transport or FakeTransport()
    runtime = AIRuntime(
        transport=transport,
        retry=RetryPolicy(max_retries=0),
        timeouts=AITimeouts(connect_s=2, read_s=10, total_s=20),
    )
    window = MainWindow(
        settings,
        repository=history,
        history_repository=history,
        ai_services=AIServices(settings, runtime=runtime),
    )
    window.resize(1360, 860)
    window.show()
    qapp.processEvents()
    return App(window, history, transport, settings, folder, qapp)


def close(app: App) -> None:
    app.window.close()
    app.window.deleteLater()
    app.qapp.processEvents()


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalSite]:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    with LocalSite(dict(ROUTES)) as local:
        yield local


@pytest.fixture
def app(qapp: QApplication, tmp_path: Path) -> Iterator[App]:
    instance = make_app(qapp, tmp_path / "app")
    yield instance
    close(instance)


def url_request(url: str) -> AuditRequest:
    return AuditRequest(AuditKind.URL, url, ALL, options=NO_LAB)


def site_request(url: str) -> AuditRequest:
    return AuditRequest(AuditKind.SITE, url, ALL, options=NO_LAB)


def pdf_pages(path: Path) -> int:
    document = QPdfDocument()
    document.load(str(path))
    pages = document.pageCount()
    document.close()
    return pages


# --- A: audyt strony → historia → raport HTML i PDF ---------------------------------------------


def test_scenario_a_single_page_audit_to_html_and_pdf_report(
    app: App, site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.audit(url_request(site.url("/")), "page_result")
    view = app.window.view("page_result")
    assert isinstance(view, PageResultView) and view.audit is not None
    assert view.audit.assessment is not None
    stored = app.history.list()
    assert len(stored) == 1 and stored[0].overall_score == view.audit.assessment.score.overall
    requests_before = len(site.requests)
    reports = app.reports(source="current")
    html = app.export(reports, "html", monkeypatch, "raport-strony").read_text(encoding="utf-8")
    assert "Raport audytu strony" in html
    assert site.url("/") in html and "<script" not in html.lower()
    if HAS_CHROMIUM:
        pdf = app.export(reports, "pdf", monkeypatch, "raport-strony")
        assert pdf.read_bytes().startswith(b"%PDF") and pdf_pages(pdf) >= 2
    # Raport nie uruchamia ponownie audytu (brak nowych żądań do witryny) ani AI.
    assert len(site.requests) == requests_before and app.transport.requests == []
    assert len(app.history.list()) == 1


# --- B: witryna → historia → ponowne otwarcie → raport --------------------------------------------


def test_scenario_b_site_audit_history_reopen_and_report(
    app: App, site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.audit(site_request(site.url("/")), "site_result")
    result = app.window.view("site_result")
    assert isinstance(result, SiteResultView) and result.site is not None
    analysed = {record.url for record in result.site.analysed}
    assert {site.url("/"), site.url("/oferta"), site.url("/kontakt")} <= analysed
    stored = app.history.list()
    assert len(stored) == 1 and stored[0].analysed_pages == len(result.site.analysed)
    audit_id = stored[0].audit_id
    app.window.navigate_to("history_detail", audit_id=audit_id)
    detail = app.window.view("history_detail")
    assert isinstance(detail, HistoricalAuditView) and detail.snapshot is not None
    assert detail.snapshot.overall_score == stored[0].overall_score  # wynik zapisany, nieliczony
    reports = app.reports(source="history", audit_id=audit_id)
    html = app.export(reports, "html", monkeypatch, "raport-witryny").read_text(encoding="utf-8")
    assert "Raport audytu witryny" in html and site.url("/kontakt") in html


# --- C: dwa audyty → BEFORE / AFTER → raport porównania -------------------------------------------


def test_scenario_c_before_after_comparison_report(
    app: App, site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.audit(site_request(site.url("/")), "site_result")
    site.routes["/"] = html_page(
        "Usługi remontowe – Kraków",
        body="<h1>Remonty mieszkań</h1><img src='/a.png' alt='Zdjęcie realizacji'>",
        links=("/oferta", "/kontakt"),
    )
    app.audit(site_request(site.url("/")), "site_result")
    audits = sorted(app.history.list(), key=lambda item: item.finished_at)
    assert len(audits) == 2
    before, after = audits
    app.window.navigate_to("comparisons", before_id=before.audit_id, after_id=after.audit_id)
    comparisons = app.window.view("comparisons")
    assert isinstance(comparisons, ComparisonsView)
    wait_until(app.qapp, lambda: comparisons.result is not None)
    assert comparisons.result is not None
    assert comparisons.result.before.audit_id == before.audit_id
    assert comparisons.result.after.audit_id == after.audit_id
    comparisons.open_report()
    reports = app.window.view("reports")
    assert isinstance(reports, ReportsView)
    wait_until(app.qapp, lambda: not reports.runner.busy)
    html = app.export(reports, "html", monkeypatch, "porownanie").read_text(encoding="utf-8")
    assert "Raport porównawczy BEFORE / AFTER" in html


# --- D: AI → historia → ponowne otwarcie → raport z zapisaną analizą ----------------------------


def test_scenario_d_ai_analysis_survives_restart_and_reaches_report(
    qapp: QApplication,
    tmp_path: Path,
    site: LocalSite,
    credential_store: MemoryCredentialStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credential_store.secrets[TARGETS["gemini"]] = GEMINI_KEY
    first = make_app(
        qapp, tmp_path / "app", FakeTransport(provider_reply("gemini", analysis_payload()))
    )
    try:
        first.window.start_audit(url_request(site.url("/")), selection("gemini"))
        wait_until(qapp, lambda: first.window.current_key == "page_result")
        panel = first.window.view("page_result")
        assert isinstance(panel, PageResultView)
        wait_until(
            qapp,
            lambda: (
                (state := panel.ai_panel.current_state()) is not None
                and state.status is AIAnalysisStatus.READY
            ),
        )
        audit_id = first.history.list()[0].audit_id
    finally:
        close(first)
    record = load_record(HistoryRepository(tmp_path / "app" / "history.sqlite3"), audit_id)
    assert record is not None and record.ready
    second = make_app(qapp, tmp_path / "app")  # „ponowne uruchomienie” na tej samej bazie
    try:
        second.window.navigate_to("history_detail", audit_id=audit_id)
        detail = second.window.view("history_detail")
        assert isinstance(detail, HistoricalAuditView)
        state = detail.ai_panel.current_state()
        assert state is not None and state.status is AIAnalysisStatus.READY
        assert second.transport.requests == []  # odczyt z historii, bez nowego zapytania
        reports = second.reports(source="history", audit_id=audit_id)
        html = second.export(reports, "html", monkeypatch, "z-ai").read_text(encoding="utf-8")
        assert "Interpretacja AI" in html and "Uzupełnij teksty alternatywne" in html
        assert GEMINI_KEY not in html
    finally:
        close(second)


# --- E: awaria AI nie psuje audytu; później „Ponów analizę AI” -----------------------------------


def test_scenario_e_ai_outage_keeps_audit_history_and_report(
    app: App,
    site: LocalSite,
    credential_store: MemoryCredentialStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credential_store.secrets[TARGETS["gemini"]] = GEMINI_KEY
    app.transport.outcomes.append(response(503, {"error": {"message": "przeciążenie"}}))
    app.window.start_audit(url_request(site.url("/")), selection("gemini"))
    wait_until(app.qapp, lambda: app.window.current_key == "page_result")
    result = app.window.view("page_result")
    assert isinstance(result, PageResultView)
    panel = result.ai_panel
    wait_until(app.qapp, lambda: (state := panel.current_state()) is not None and not state.active)
    state = panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.FAILED
    assert state.title == "Usługa AI chwilowo niedostępna"
    stored = app.history.list()
    assert len(stored) == 1  # deterministyczny audyt zapisany mimo awarii AI
    reports = app.reports(source="current")
    html = app.export(reports, "html", monkeypatch, "bez-ai").read_text(encoding="utf-8")
    assert "Interpretacja AI" not in html and "Raport audytu strony" in html
    requests_before = len(site.requests)
    app.transport.outcomes.append(provider_reply("gemini", analysis_payload()))
    assert panel.retry(selection("gemini"))
    wait_until(
        app.qapp,
        lambda: (
            (state := panel.current_state()) is not None and state.status is AIAnalysisStatus.READY
        ),
    )
    assert len(site.requests) == requests_before  # ponowienie bez ponownego audytu
    html = app.export(reports, "html", monkeypatch, "z-ai").read_text(encoding="utf-8")
    assert "Interpretacja AI" in html


# --- F: anulowanie bez pozostawionych zasobów ----------------------------------------------------


def slow(body: Response, delay: float) -> Callable[[BaseHTTPRequestHandler], None]:
    data = body.body.encode() if isinstance(body.body, str) else body.body

    def handler(request: BaseHTTPRequestHandler) -> None:
        time.sleep(delay)
        try:
            request.send_response(200)
            request.send_header("Content-Type", "text/html; charset=utf-8")
            request.send_header("Content-Length", str(len(data)))
            request.end_headers()
            request.wfile.write(data)
        except OSError:
            pass  # klient anulował

    return handler


def test_scenario_f_cancel_crawler_and_ai_leave_no_threads_or_files(
    app: App,
    site: LocalSite,
    credential_store: MemoryCredentialStore,
) -> None:
    temp_before = temp_entries()
    for index in range(30):
        site.routes[f"/wolna{index}"] = slow(html_page(f"W{index}"), 0.3)
    site.routes["/"] = html_page("Start", links=tuple(f"/wolna{index}" for index in range(30)))
    app.window.start_audit(site_request(site.url("/")))
    wait_until(app.qapp, lambda: len(site.requests) >= 4)
    app.window.cancel_audit()
    wait_until(app.qapp, lambda: not app.window.runner.busy)
    wait_until(app.qapp, lambda: app.window.runner.running_threads() == 0)
    assert app.history.list() == ()  # wynik częściowy nie trafia do historii

    credential_store.secrets[TARGETS["gemini"]] = GEMINI_KEY
    started = CancelToken()

    def blocking(_request: HttpRequest, cancel: CancelToken | None) -> Any:
        started.cancel()
        deadline = time.monotonic() + 10
        while cancel is not None and not cancel.cancelled and time.monotonic() < deadline:
            time.sleep(0.01)
        raise HttpCancelled()

    app.transport.outcomes.append(blocking)
    site.routes["/"] = PAGE
    app.window.start_audit(url_request(site.url("/")), selection("gemini"))
    wait_until(app.qapp, lambda: app.window.current_key == "page_result")
    wait_until(app.qapp, lambda: started.cancelled)
    view = app.window.view("page_result")
    assert isinstance(view, PageResultView)
    view.ai_panel.cancel()
    wait_until(app.qapp, lambda: app.window.ai.running_threads() == 0)
    state = view.ai_panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.CANCELLED
    assert app.window.runner.running_threads() == 0
    assert {name for name in temp_entries() - temp_before if "playwright" in name} == set()


@pytest.mark.skipif(not HAS_CHROMIUM, reason="Playwright/Chromium nie jest zainstalowany")
def test_scenario_f_cancel_pdf_leaves_no_chromium_or_partial_file(
    app: App, site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_lab_chromium import wait_for_no_processes

    app.audit(url_request(site.url("/")), "page_result")
    reports = app.reports(source="current")
    target = app.folder / "anulowany.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
    reports.export_pdf()
    wait_until(app.qapp, lambda: reports.runner.busy)
    time.sleep(0.3)
    reports.cancel()
    wait_until(app.qapp, lambda: not reports.runner.busy, timeout=60)
    assert not target.exists() and not list(app.folder.glob("*.part"))
    assert wait_for_no_processes() == []


@pytest.mark.skipif(
    not HAS_CHROMIUM or not LighthouseTools.detect().available,
    reason="Lighthouse/Chromium nie jest zainstalowany",
)
def test_scenario_f_cancel_during_lighthouse_and_axe_closes_processes(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.lab_site import routes
    from tests.test_lab_chromium import lab_processes, wait_for_no_processes

    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    temp_before = temp_entries()
    with LocalSite({}, keep_alive=True) as local:
        local.routes.update(routes(local.base.replace("127.0.0.1", "localhost")))
        app = make_app(qapp, tmp_path / "lab")
        try:
            options = AuditOptions(delay_s=0.0, perf_mobile=True, perf_desktop=True, run_axe=True)
            app.window.start_audit(
                AuditRequest(AuditKind.URL, local.url("/wolna"), ALL, options=options)
            )
            wait_until(qapp, lambda: bool(lab_processes()), timeout=60)
            app.window.cancel_audit()
            wait_until(qapp, lambda: not app.window.runner.busy, timeout=60)
            assert app.window.runner.running_threads() == 0
            assert app.history.list() == ()
        finally:
            close(app)
    assert wait_for_no_processes() == []
    leftovers = {
        name
        for name in temp_entries() - temp_before
        if "playwright" in name or "lighthouse" in name
    }
    assert leftovers == set()
