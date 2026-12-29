"""Etapy 16–18 – sekcja Raporty: źródła, wykresy, podgląd, eksport, anulowanie i błędy."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication, QFileDialog
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_report_model import png

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.reporting import PdfRenderer, ReportError, ReportSource, SourceKind
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.report_runner import ReportAction
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.history_detail import HistoricalAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.reports import TECHNICAL_CHARTS, ReportsView

LONG = "Bardzo długa nazwa klienta i projektu z polskimi znakami zażółć gęślą jaźń " * 3


class FakeRenderer(PdfRenderer):
    """Atrapa Chromium: zwraca gotowy PDF, czeka na anulowanie albo zgłasza błąd."""

    def __init__(self, pdf: bytes, *, mode: str = "ok") -> None:
        super().__init__(chrome="atrapa")
        self.pdf = pdf
        self.mode = mode
        self.calls = 0

    def render(
        self,
        html: str,
        *,
        header: str = "<div></div>",
        footer: str = "<div></div>",
        cancel: CancelToken | None = None,
    ) -> bytes:
        self.calls += 1
        assert html.startswith("<!DOCTYPE html>") and "pageNumber" in footer
        if self.mode == "error":
            raise ReportError("Chromium nie wygenerował PDF (test).")
        if self.mode == "slow":
            while cancel is not None and not cancel.wait(0.05):
                pass
            raise AuditCancelled()
        return self.pdf


@pytest.fixture(scope="module")
def tiny_pdf(tmp_path_factory: pytest.TempPathFactory, qapp: QApplication) -> bytes:
    path = tmp_path_factory.mktemp("pdf") / "tiny.pdf"
    writer = QPdfWriter(str(path))
    painter = QPainter(writer)
    painter.drawText(200, 200, "Raport testowy")
    painter.end()
    return path.read_bytes()


@pytest.fixture
def window(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    # Testy używają atrapy renderera, więc wynik nie może zależeć od tego, czy na maszynie
    # jest Chromium (w świeżym checkoucie go nie ma, a widok wyłącza wtedy przyciski PDF).
    monkeypatch.setattr("audyt_stron.ui.views.reports.pdf_problem", lambda: None)
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    before, after, _result = comparison_pair()
    for item in (site_snapshot(), before, after):
        repository.save(item)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main = MainWindow(settings, repository=repository, history_repository=repository)
    main.resize(1360, 860)
    main.show()
    qapp.processEvents()
    yield main
    main.close()
    main.deleteLater()
    qapp.processEvents()


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("przekroczono czas oczekiwania")
        qapp.processEvents()
        time.sleep(0.02)
    qapp.processEvents()


def reports(window: MainWindow, qapp: QApplication, **params: object) -> ReportsView:
    window.navigate_to("reports", **params)
    view = window.view("reports")
    assert isinstance(view, ReportsView)
    wait_until(qapp, lambda: not view.runner.busy)
    return view


def capture_toasts(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window._toasts,
        "show_message",
        lambda message, level="info": messages.append((message, level)),
    )
    return messages


def save_to(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(path), ""))


# --- źródła i wykresy -----------------------------------------------------------------------------


def test_reports_view_offers_three_sources(window: MainWindow, qapp: QApplication) -> None:
    view = reports(window, qapp)
    assert view.source.current() == "history"  # brak audytu w tej sesji
    assert view.history_combo.count() == 3
    view.source.set_current("current")
    qapp.processEvents()
    assert "Brak ukończonego audytu" in view.current_label.text()
    assert view.report_source() is None
    view.source.set_current("comparison")
    qapp.processEvents()
    # Domyślnie: najnowszy audyt i bezpośrednio wcześniejszy audyt tej samej witryny.
    assert view.compare_box.isVisible() and view.after_combo.currentData() == "after"
    assert view.before_combo.currentData() in ("before", "site-audit")


def test_historical_audit_shows_report_charts(window: MainWindow, qapp: QApplication) -> None:
    view = reports(window, qapp, source="history", audit_id="site-audit")
    assert view.history_combo.currentData() == "site-audit"
    assert not view.charts_empty.isVisible()
    for key in TECHNICAL_CHARTS:
        chart = view.charts[key]
        assert chart.is_valid(), key
        assert chart.isVisible() and chart.height() > 0
    # Wykres BEFORE / AFTER pokazuje tylko raport sprzedażowy z porównania (Etap 19).
    assert not view.charts["comparison-scores"].isVisible()
    assert view.chart_titles["categories"].text() == "Wyniki kategorii"
    assert view.last_result is not None
    assert view.last_result.output.document.overall_score == site_snapshot().overall_score


def test_current_audit_uses_session_snapshot(window: MainWindow, qapp: QApplication) -> None:
    window.current_report = ReportSource(SourceKind.CURRENT, snapshot=page_snapshot())
    view = reports(window, qapp, source="current")
    assert view.source.current() == "current"
    assert "example.com" in view.current_label.text()
    assert view.last_result is not None and view.last_result.request.snapshot == page_snapshot()


def test_comparison_source_reuses_ready_result(
    window: MainWindow, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    _before, _after, result = comparison_pair()

    def forbidden(*_args: object) -> None:
        raise AssertionError("gotowe porównanie nie może być liczone ponownie")

    monkeypatch.setattr("audyt_stron.core.reporting.service.compare_snapshots", forbidden)
    view = reports(
        window, qapp, source="comparison", before_id="before", after_id="after", comparison=result
    )
    assert "gotowy wynik" in view.comparison_note.text()
    assert view.last_result is not None and view.last_result.request.comparison is result


# --- podgląd i eksport ----------------------------------------------------------------------------


def test_preview_opens_pdf_without_regenerating_on_save(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renderer = FakeRenderer(tiny_pdf)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: renderer
    view.client.setText("Zażółć sp. z o.o.")
    view.preview()
    wait_until(qapp, lambda: view.preview_dialog is not None and not view.runner.busy)
    dialog = view.preview_dialog
    assert dialog is not None and dialog.page_count >= 1
    assert "Podgląd gotowy" in view.status.text()
    save_to(monkeypatch, tmp_path / "z-podgladu.html")
    saved = dialog.save("html")
    assert saved is not None and "Zażółć sp. z o.o." in saved.read_text(encoding="utf-8")
    assert renderer.calls == 1  # zapis z podglądu nie generuje raportu ponownie
    dialog.close()


def test_export_html_writes_self_contained_file(
    window: MainWindow, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toasts = capture_toasts(window, monkeypatch)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    target = tmp_path / "raport"
    save_to(monkeypatch, target)
    view.author.setText("Anna Nowak")
    view.export_html()
    wait_until(qapp, lambda: not view.runner.busy and view.last_path is not None)
    written = tmp_path / "raport.html"  # rozszerzenie dopisane automatycznie
    html = written.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and "Anna Nowak" in html
    assert "Zapisano" in view.status.text() and view.open_file.isVisible()
    assert ("Raport zapisany: raport.html", "success") in toasts
    assert not list(tmp_path.glob("*.part"))


def test_export_pdf_with_renderer(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = reports(window, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf)
    save_to(monkeypatch, tmp_path / "raport.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: not view.runner.busy and view.last_path is not None)
    assert (tmp_path / "raport.pdf").read_bytes() == tiny_pdf


def test_cancel_pdf_export_leaves_no_file(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    toasts = capture_toasts(window, monkeypatch)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf, mode="slow")
    exports = tmp_path / "eksport"
    exports.mkdir()
    save_to(monkeypatch, exports / "anulowany.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: view.cancel_button.isVisible())
    assert not view.pdf_button.isEnabled() and view.progress.isVisible()
    view.cancel()
    wait_until(qapp, lambda: not view.runner.busy)
    assert "anulowano" in view.status.text()
    assert ("Generowanie raportu anulowano.", "info") in toasts
    assert not view.cancel_button.isVisible() and view.pdf_button.isEnabled()
    assert not list(exports.iterdir())  # ani pliku, ani pozostałości *.part


def test_missing_chromium_disables_pdf_but_not_html(
    window: MainWindow,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regresja: bez Chromium przyciski PDF są wyłączone, a eksport HTML dalej działa."""
    monkeypatch.setattr(
        "audyt_stron.ui.views.reports.pdf_problem", lambda: "Brak przeglądarki Chromium."
    )
    view = ReportsView(window.context)
    assert not view.pdf_button.isEnabled() and not view.preview_button.isEnabled()
    assert view.html_button.isEnabled()
    view._busy(False, visible=False)
    assert not view.pdf_button.isEnabled() and view.html_button.isEnabled()


def test_pdf_error_is_shown_to_user(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    toasts = capture_toasts(window, monkeypatch)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf, mode="error")
    exports = tmp_path / "eksport"
    exports.mkdir()
    save_to(monkeypatch, exports / "blad.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: not view.runner.busy and "Błąd" in view.status.text())
    assert "Chromium nie wygenerował PDF (test)." in view.status.text()
    assert ("Chromium nie wygenerował PDF (test).", "error") in toasts
    assert not list(exports.iterdir())


def test_logo_selection_validates_file(
    window: MainWindow, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toasts = capture_toasts(window, monkeypatch)
    view = reports(window, qapp)
    logo = tmp_path / "logo.png"
    logo.write_bytes(png())
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(logo), ""))
    view.choose_logo()
    assert view.logo is not None and "logo.png" in view.logo_label.text()
    assert view.report_settings().logo == view.logo
    fake = tmp_path / "logo.svg.png"
    fake.write_text("<svg><script/></svg>", encoding="utf-8")
    assert not view.set_logo(fake)
    assert any(level == "error" for _message, level in toasts)
    view.clear_logo()
    assert view.logo is None and view.report_settings().logo is None


def test_long_names_and_window_sizes_without_horizontal_overflow(
    window: MainWindow, qapp: QApplication
) -> None:
    long_snapshot = replace(
        site_snapshot(),
        audit_id="long",
        site_name=LONG.strip(),
        target="https://example.com/" + "x" * 300,
    )
    assert window.history_repository is not None
    window.history_repository.save(long_snapshot)
    view = reports(window, qapp, source="history", audit_id="long")
    view.client.setText(LONG[:120])
    view.project.setText(LONG[:120])
    for size in ((980, 640), (1360, 860)):
        window.resize(*size)
        qapp.processEvents()
        wait_until(qapp, lambda: not view.runner.busy)
        assert view.scroll_area.horizontalScrollBar().maximum() == 0, size
        assert view.canvas.width() <= view.scroll_area.viewport().width(), size


# --- integracja z innymi widokami i zamykanie ---------------------------------------------------


def test_report_actions_in_comparison_history_and_result_views(
    window: MainWindow, qapp: QApplication
) -> None:
    _before, _after, result = comparison_pair()
    comparisons = window.view("comparisons")
    assert isinstance(comparisons, ComparisonsView)
    comparisons.set_result(result)
    comparisons.open_report()
    qapp.processEvents()
    view = window.view("reports")
    assert isinstance(view, ReportsView)
    assert window.current_key == "reports" and view.source.current() == "comparison"
    assert view.comparison is result
    detail = window.view("history_detail")
    assert isinstance(detail, HistoricalAuditView)
    window.navigate_to("history_detail", audit_id="site-audit")
    detail._report()
    qapp.processEvents()
    assert view.source.current() == "history" and view.history_combo.currentData() == "site-audit"
    page = window.view("page_result")
    assert isinstance(page, PageResultView)
    assert page.report_button in page.header_actions() and page.report_button.text() == "Raport"


def test_closing_window_cancels_report_generation(
    qapp: QApplication, tmp_path: Path, tiny_pdf: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = HistoryRepository(tmp_path / "history.sqlite3")
    repository.save(site_snapshot())
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main = MainWindow(settings, repository=repository, history_repository=repository)
    main.show()
    view = reports(main, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf, mode="slow")
    save_to(monkeypatch, tmp_path / "przy-zamknieciu.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: view.runner.busy and view.runner.job is not None)
    assert view.runner.job is not None and view.runner.job.action is ReportAction.PDF
    main.close()
    assert view.runner.running_threads() == 0
    main.deleteLater()
    qapp.processEvents()
    assert not (tmp_path / "przy-zamknieciu.pdf").exists()
