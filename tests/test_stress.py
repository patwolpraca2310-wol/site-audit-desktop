"""Etap 23: testy powtarzalności (stress) – wycieki wątków, obiektów i plików tymczasowych.

Operacje, które w aplikacji powtarza się wielokrotnie w jednej sesji, są wykonywane seriami:
lekkie audyty przez okno, raporty (wykresy i HTML), otwieranie historii, wykresy, anulowanie
zadań i test połączenia AI. Po serii liczba działających wątków roboczych wraca do zera, w pamięci
nie zostają wyniki poprzednich audytów, a w katalogu tymczasowym nie przybywa plików.
"""

from __future__ import annotations

import gc
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from tests.ai_analysis_fakes import MemoryCredentialStore, selection
from tests.ai_fakes import GEMINI_KEY, FakeTransport, response
from tests.report_fixtures import site_snapshot

from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.credentials import TARGETS
from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.core.reporting import (
    ReportSettings,
    ReportSource,
    SourceKind,
    build_report,
    render_html,
)
from audyt_stron.core.runner import AuditOutcome, run_audit
from audyt_stron.ui.ai_controller import AIServices
from audyt_stron.ui.ai_runner import AIRuntime
from audyt_stron.ui.audit_runner import AuditRunner
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.report_runner import ReportAction, ReportJob, ReportRunner
from audyt_stron.ui.views.history_detail import HistoricalAuditView

ALL = tuple(AuditCategory)
GEMINI_MODEL = {
    "name": "models/gemini-3.8-flash",
    "supportedGenerationMethods": ["generateContent"],
}


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()


def live(kind: type) -> int:
    gc.collect()
    return sum(1 for item in gc.get_objects() if type(item) is kind)


def temp_entries() -> set[str]:
    return {item.name for item in Path(tempfile.gettempdir()).iterdir()}


@pytest.fixture
def window(
    qapp: QApplication, tmp_path: Path, credential_store: MemoryCredentialStore
) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    history = HistoryRepository(tmp_path / "history.sqlite3")
    runtime = AIRuntime(
        transport=FakeTransport(),
        retry=RetryPolicy(max_retries=0),
        timeouts=AITimeouts(connect_s=2, read_s=5, total_s=10),
    )
    instance = MainWindow(
        settings,
        repository=history,
        history_repository=history,
        ai_services=AIServices(settings, runtime=runtime),
    )
    instance.resize(1360, 860)
    instance.show()
    qapp.processEvents()
    yield instance
    instance.close()
    instance.deleteLater()
    qapp.processEvents()


def test_thirty_light_audits_do_not_accumulate_threads_or_results(
    window: MainWindow, qapp: QApplication
) -> None:
    temp_before = temp_entries()
    threads_before = threading.active_count()
    # Przyrost względem stanu sprzed serii – w pełnej sesji pytest inne testy i bufory fikstur
    # (functools.cache) trzymają własne obiekty tego typu.
    audits_before, snapshots_before = live(PageAudit), live(AuditSnapshot)
    for index in range(30):
        html = f"<html lang='pl'><head><title>Strona {index}</title></head><body><h1>{index}</h1>"
        window.start_audit(AuditRequest(AuditKind.HTML, html, ALL, f"strona-{index}.html"))
        wait_until(qapp, lambda: not window.runner.busy)
        wait_until(qapp, lambda: window.runner.running_threads() == 0)
    assert window.history_repository is not None
    assert len(window.history_repository.list()) == 30
    # W pamięci zostaje tylko wynik ostatniego audytu (widok wyniku i raport bieżący).
    assert live(PageAudit) - audits_before <= 2
    assert live(AuditSnapshot) - snapshots_before <= 2
    assert threading.active_count() <= threads_before
    assert temp_entries() - temp_before == set()


def test_repeated_report_jobs_and_history_opening(
    window: MainWindow, qapp: QApplication, tmp_path: Path
) -> None:
    history = window.history_repository
    assert history is not None
    snapshot = site_snapshot()
    history.save(snapshot)
    snapshots_before = live(AuditSnapshot)
    runner = ReportRunner(history)
    source = ReportSource(SourceKind.HISTORY, audit_id=snapshot.audit_id)
    for index in range(15):
        action = ReportAction.DOCUMENT if index % 3 else ReportAction.HTML
        path = tmp_path / f"r{index}.html" if action is ReportAction.HTML else None
        assert runner.start(ReportJob(action, source, ReportSettings(), path))
        wait_until(qapp, lambda: not runner.busy)
    wait_until(qapp, lambda: runner.running_threads() == 0)
    assert len(list(tmp_path.glob("r*.html"))) == 5 and not list(tmp_path.glob("*.part"))
    for _ in range(20):
        window.navigate_to("history_detail", audit_id=snapshot.audit_id)
        window.navigate_to("history")
        qapp.processEvents()
    detail = window.view("history_detail")
    assert isinstance(detail, HistoricalAuditView) and detail.snapshot == snapshot
    assert live(AuditSnapshot) - snapshots_before <= 3  # widok szczegółów i zadania raportów


def test_fifty_chart_and_report_renders_are_stable() -> None:
    snapshot = site_snapshot(10)
    sizes = set()
    started = time.perf_counter()
    for _ in range(50):
        document = build_report(snapshot, generated_at=snapshot.finished_at)
        sizes.add(len(render_html(document)))
    elapsed = time.perf_counter() - started
    assert len(sizes) == 1  # ten sam snapshot – ten sam raport (bez narastania danych)
    assert elapsed < 30


def test_twenty_cancelled_audits_leave_no_workers(qapp: QApplication) -> None:
    started: list[CancelToken] = []

    def waiting(request: AuditRequest, *, cancel: CancelToken, **kwargs: object) -> AuditOutcome:
        started.append(cancel)
        cancel.wait(5)
        cancel.raise_if_cancelled()
        return run_audit(request)

    runner = AuditRunner(audit=waiting)
    cancelled: list[object] = []
    runner.cancelled.connect(lambda request: cancelled.append(request))
    for index in range(20):
        assert runner.start(AuditRequest(AuditKind.HTML, f"<p>{index}</p>", ALL))
        expected = index + 1
        wait_until(qapp, lambda expected=expected: len(started) == expected)
        runner.cancel()
        wait_until(qapp, lambda: not runner.busy)
    wait_until(qapp, lambda: runner.running_threads() == 0)
    assert len(cancelled) == 20


def test_repeated_ai_connection_tests_and_analyses(
    window: MainWindow, qapp: QApplication, credential_store: MemoryCredentialStore
) -> None:
    credential_store.secrets[TARGETS["gemini"]] = GEMINI_KEY
    controller = window.ai
    transport = controller.services.runtime.transport
    assert isinstance(transport, FakeTransport)
    for _ in range(20):
        transport.outcomes.append(response(200, GEMINI_MODEL))
        assert controller.tester.start(selection("gemini"))
        wait_until(qapp, lambda: not controller.tester.busy)
    wait_until(qapp, lambda: controller.running_threads() == 0)
    assert len(transport.requests) == 20 and transport.outcomes == []
    history = window.history_repository
    assert history is not None
    snapshot = site_snapshot()
    history.save(snapshot)
    for _ in range(10):
        transport.outcomes.append(response(503, {"error": {"message": "przeciążenie"}}))
        controller.request(snapshot, selection("gemini"))
        wait_until(qapp, lambda: not controller.state(snapshot.audit_id).active)
    wait_until(qapp, lambda: controller.running_threads() == 0)
    assert controller.state(snapshot.audit_id).title == "Usługa AI chwilowo niedostępna"


def test_log_volume_of_an_audit_is_small(
    window: MainWindow, qapp: QApplication, caplog: pytest.LogCaptureFixture
) -> None:
    html = "<html lang='pl'><head><title>Log</title></head><body>" + "<p>tekst</p>" * 5000
    with caplog.at_level("DEBUG", logger="audyt_stron"):
        window.start_audit(AuditRequest(AuditKind.HTML, html, ALL, "log.html"))
        wait_until(qapp, lambda: not window.runner.busy)
    text = caplog.text
    assert len(caplog.records) < 40 and len(text) < 8_000
    assert "<p>tekst</p>" not in text  # treść audytowanej strony nie trafia do dziennika
