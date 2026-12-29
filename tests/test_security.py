"""Etap 23: zbiorcza kontrola bezpieczeństwa całego przepływu.

* klucze API (Gemini, DeepSeek i PageSpeed) po pełnym audycie z analizą AI, zapisie historii i
  raportach nie występują w: bazie SQLite, ``settings.ini``, dzienniku, snapshotach, kontekście
  AI, rekordzie analizy, ``ReportDocument``/``SalesReportDocument``, HTML, PDF, plikach
  tymczasowych, ``repr``/``str`` obiektów ani w adresach zapytań – klucz AI jest tylko w nagłówku,
* raport nie tworzy linków innych niż http(s) (``javascript:``, ``file:``, ``data:``),
* kod aplikacji nie uruchamia poleceń przez powłokę, ``eval``/``exec`` ani ``pickle``.
"""

from __future__ import annotations

import ast
import importlib.util
import tempfile
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication
from tests.ai_analysis_fakes import (
    MemoryCredentialStore,
    analysis_payload,
    provider_reply,
    selection,
)
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY, FakeTransport
from tests.fake_secrets import fake_google_key

from audyt_stron.core.ai.audit_context import build_audit_context
from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.credentials import TARGETS
from audyt_stron.core.ai.storage import load_record
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import snapshot_json
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    ReportRequest,
    ReportSettings,
    ReportType,
    build_report,
    generate_report,
    render_html,
)
from audyt_stron.ui.ai_controller import AIServices
from audyt_stron.ui.ai_runner import AIRuntime
from audyt_stron.ui.main_window import MainWindow

SRC = Path(__file__).resolve().parents[1] / "src" / "audyt_stron"
PAGESPEED_KEY = fake_google_key("PageSpeed")
KEYS = (GEMINI_KEY, DEEPSEEK_KEY, PAGESPEED_KEY)
HOSTILE = (
    "<!DOCTYPE html><html lang='pl'><head><title>Sklep</title></head><body><h1>Oferta</h1>"
    "<a href='javascript:alert(1)'>a</a><a href='file:///C:/Users/Jan/tajne.txt'>b</a>"
    "<a href='data:text/html,<script>alert(1)</script>'>c</a>"
    f"<p>Authorization: Bearer {DEEPSEEK_KEY}</p><img src='a.png'></body></html>"
)


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.01)


def assert_no_keys(text: str, where: str) -> None:
    for key in KEYS:
        assert key not in text, f"klucz w: {where}"


def test_keys_never_leave_credential_store_and_request_header(
    qapp: QApplication,
    tmp_path: Path,
    credential_store: MemoryCredentialStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    credential_store.secrets[TARGETS["gemini"]] = GEMINI_KEY
    credential_store.secrets[TARGETS["deepseek"]] = DEEPSEEK_KEY
    temp_before = {item.name for item in Path(tempfile.gettempdir()).iterdir()}
    ini = tmp_path / "settings.ini"
    settings = QSettings(str(ini), QSettings.Format.IniFormat)
    history = HistoryRepository(tmp_path / "history.sqlite3")
    transport = FakeTransport(provider_reply("gemini", analysis_payload()))
    services = AIServices(
        settings,
        runtime=AIRuntime(
            transport=transport, retry=RetryPolicy(max_retries=0), timeouts=AITimeouts(2, 5, 10)
        ),
    )
    window = MainWindow(
        settings, repository=history, history_repository=history, ai_services=services
    )
    options = AuditOptions(pagespeed_api_key=PAGESPEED_KEY)
    request = AuditRequest(AuditKind.HTML, HOSTILE, tuple(AuditCategory), "sklep.html", options)
    try:
        with caplog.at_level("DEBUG"):
            window.start_audit(request, selection("gemini"))
            wait_until(qapp, lambda: len(history.list()) == 1)
            audit_id = history.list()[0].audit_id
            wait_until(qapp, lambda: (load_record(history, audit_id) or None) is not None)
        settings.sync()
        record = load_record(history, audit_id)
        snapshot = history.get(audit_id)
        assert record is not None and record.ready and snapshot is not None
        # Klucz AI wyłącznie w nagłówku zapytania – nigdy w adresie ani treści.
        sent = transport.requests[0]
        assert dict(sent.headers)["x-goog-api-key"] == GEMINI_KEY
        assert GEMINI_KEY not in sent.url and GEMINI_KEY not in (sent.body or b"").decode()
        assert DEEPSEEK_KEY not in (sent.body or b"").decode()  # z treści strony też usunięty
        assert_no_keys(caplog.text, "dziennik")
        assert_no_keys(ini.read_text(encoding="utf-8") if ini.exists() else "", "settings.ini")
        assert_no_keys(snapshot_json(snapshot), "snapshot")
        database = history.database.read_bytes().decode("utf-8", errors="ignore")
        assert_no_keys(database, "SQLite")
        context = build_audit_context(snapshot, secrets=(GEMINI_KEY, PAGESPEED_KEY))
        assert_no_keys(context.to_json(), "AuditAIContext")
        assert_no_keys(record.to_json() + repr(record), "AIAnalysisRecord")
        assert_no_keys(repr(services) + repr(services.credentials) + str(window.ai), "repr")
        document = build_report(snapshot, ai=record)
        assert_no_keys(repr(document) + render_html(document), "raport techniczny")
        sales = generate_report(
            ReportRequest(snapshot, ReportSettings(report_type=ReportType.SALES), ai=record)
        )
        assert_no_keys(repr(sales.sales) + sales.html, "raport sprzedażowy")
        if importlib.util.find_spec("playwright") is not None and find_chromium() is not None:
            output = generate_report(ReportRequest(snapshot, ai=record), pdf=True)
            assert output.pdf is not None
            pdf_path = tmp_path / "raport.pdf"
            pdf_path.write_bytes(output.pdf)
            pdf = QPdfDocument()
            pdf.load(str(pdf_path))
            text = "".join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
            pdf.close()
            assert_no_keys(text + output.pdf.decode("latin-1"), "PDF")
        new_temp = {item.name for item in Path(tempfile.gettempdir()).iterdir()} - temp_before
        for name in new_temp:
            path = Path(tempfile.gettempdir()) / name
            if path.is_file() and path.stat().st_size < 50_000_000:
                assert_no_keys(path.read_bytes().decode("utf-8", errors="ignore"), name)
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_report_never_links_to_unsafe_schemes(tmp_path: Path) -> None:
    from audyt_stron.core.assessment.service import with_page_assessment
    from audyt_stron.core.audit.engine import AuditEngine
    from audyt_stron.core.history.serialization import create_snapshot

    audit = with_page_assessment(AuditEngine().analyze_html(HOSTILE, source="file:///C:/x.html"))
    snapshot = create_snapshot(
        AuditRequest(AuditKind.HTML, HOSTILE, tuple(AuditCategory), "file:///C:/x.html"), audit
    )
    snapshot = replace(snapshot, target="javascript:alert(1)")
    for settings in (ReportSettings(), ReportSettings(report_type=ReportType.SALES)):
        html = generate_report(ReportRequest(snapshot, settings)).html.lower()
        for scheme in ('href="javascript:', 'href="file:', 'href="data:', 'src="file:'):
            assert scheme not in html, scheme
        assert "<script" not in html
        assert "c:\\users\\jan" not in html


def _calls(tree: ast.AST) -> list[tuple[str, ast.Call]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            found.append((name, node))
    return found


def test_application_code_has_no_shell_eval_or_pickle_loading() -> None:
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for name, call in _calls(tree):
            assert name not in ("system", "popen", "eval", "loads_pickle"), (path.name, name)
            if name == "exec" and isinstance(call.func, ast.Name):
                raise AssertionError(f"exec() w {path.name}")
            for keyword in call.keywords:
                if keyword.arg == "shell":
                    value = keyword.value
                    assert isinstance(value, ast.Constant) and value.value is False, path.name
        imports = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert "pickle" not in imports and "marshal" not in imports, path.name
