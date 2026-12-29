"""Etap 19 – sekcja Raporty: wybór typu raportu, pola CTA, podgląd i eksport raportu
sprzedażowego, historia, porównanie, anulowanie i układ okna 980×640 / 1360×860."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication, QFileDialog
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_report_ui import LONG, FakeRenderer, capture_toasts, reports, save_to, wait_until

from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.reporting import ReportSource, ReportType, SalesContact, SourceKind
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.reports import ReportsView


class RecordingRenderer(FakeRenderer):
    """Atrapa Chromium zapamiętująca HTML i nagłówek przekazane do druku."""

    def __init__(self, pdf: bytes, *, mode: str = "ok") -> None:
        super().__init__(pdf, mode=mode)
        self.html = ""
        self.header = ""

    def render(
        self,
        html: str,
        *,
        header: str = "<div></div>",
        footer: str = "<div></div>",
        cancel: CancelToken | None = None,
    ) -> bytes:
        self.html, self.header = html, header
        return super().render(html, header=header, footer=footer, cancel=cancel)


@pytest.fixture(scope="module")
def tiny_pdf(tmp_path_factory: pytest.TempPathFactory, qapp: QApplication) -> bytes:
    path = tmp_path_factory.mktemp("sales-pdf") / "tiny.pdf"
    writer = QPdfWriter(str(path))
    painter = QPainter(writer)
    painter.drawText(200, 200, "Raport sprzedażowy")
    painter.end()
    return path.read_bytes()


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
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


def select_sales(view: ReportsView, qapp: QApplication) -> None:
    view.report_type.set_current(ReportType.SALES.value)
    qapp.processEvents()
    wait_until(qapp, lambda: not view.runner.busy)


def fill_contact(view: ReportsView) -> None:
    view.company.setText("Studio Granat – Zażółć gęślą jaźń")
    view.email.setText("kontakt@studio-granat.example")
    view.phone.setText("+48 600 700 800")
    view.website.setText("studio-granat.example")
    view.cta.setText("Umówmy krótką rozmowę o wynikach audytu")


# --- typ raportu i pola CTA ----------------------------------------------------------------------


def test_report_type_selector_switches_options(window: MainWindow, qapp: QApplication) -> None:
    view = reports(window, qapp, source="history", audit_id="site-audit")
    assert view.report_type.current() == "technical"
    assert view.current_type() is ReportType.TECHNICAL
    assert view.report_type.button("technical").text() == "Pełny raport techniczny"
    assert view.report_type.button("sales").text() == "Raport sprzedażowy"
    assert view.technical_options.isVisible() and not view.sales_box.isVisible()
    assert view.report_settings().report_type is ReportType.TECHNICAL
    select_sales(view, qapp)
    assert view.sales_box.isVisible() and not view.technical_options.isVisible()
    for edit in (view.company, view.email, view.phone, view.website, view.cta):
        assert edit.isVisible()
    assert "3–8 stron" in view.type_note.text()
    fill_contact(view)
    settings = view.report_settings()
    assert settings.report_type is ReportType.SALES
    assert settings.contact == SalesContact(
        company_name="Studio Granat – Zażółć gęślą jaźń",
        email="kontakt@studio-granat.example",
        phone="+48 600 700 800",
        website="studio-granat.example",
        cta_text="Umówmy krótką rozmowę o wynikach audytu",
    )


def test_cta_fields_are_hidden_and_ignored_for_technical_report(
    window: MainWindow, qapp: QApplication
) -> None:
    view = reports(window, qapp, source="history", audit_id="site-audit")
    select_sales(view, qapp)
    fill_contact(view)
    view.report_type.set_current(ReportType.TECHNICAL.value)
    qapp.processEvents()
    assert not view.sales_box.isVisible() and view.technical_options.isVisible()
    settings = view.report_settings()
    assert settings.report_type is ReportType.TECHNICAL and settings.contact == SalesContact()


def test_sales_type_shows_sales_charts(window: MainWindow, qapp: QApplication) -> None:
    _before, _after, result = comparison_pair()
    view = reports(
        window, qapp, source="comparison", before_id="before", after_id="after", comparison=result
    )
    assert not view.charts["comparison-scores"].isVisible()
    select_sales(view, qapp)
    assert view.last_result is not None and view.last_result.output.sales is not None
    assert view.charts["comparison-scores"].isVisible()
    assert view.charts["comparison-scores"].is_valid()
    assert not view.charts["severity"].isVisible()  # wykres ważności tylko w pełnym raporcie
    for key in ("overall", "categories", "priorities"):
        assert view.charts[key].isVisible(), key


# --- podgląd i eksport ----------------------------------------------------------------------------


def test_sales_preview_prints_sales_html(
    window: MainWindow, qapp: QApplication, tiny_pdf: bytes
) -> None:
    renderer = RecordingRenderer(tiny_pdf)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    view.runner.renderer_factory = lambda: renderer
    select_sales(view, qapp)
    fill_contact(view)
    view.preview()
    wait_until(qapp, lambda: view.preview_dialog is not None and not view.runner.busy)
    dialog = view.preview_dialog
    assert dialog is not None and "najważniejsze wnioski" in dialog.windowTitle()
    assert 'data-report-kind="sales"' in renderer.html and "Następny krok" in renderer.html
    assert "Studio Granat" in renderer.header
    assert renderer.calls == 1
    dialog.close()


def test_sales_export_html_and_pdf_from_history(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    toasts = capture_toasts(window, monkeypatch)
    view = reports(window, qapp, source="history", audit_id="site-audit")
    select_sales(view, qapp)
    fill_contact(view)
    suggested: list[str] = []

    def save(*args: object, **_kwargs: object) -> tuple[str, str]:
        suggested.append(Path(str(args[2])).name)
        return str(tmp_path / "oferta-klient"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
    view.export_html()
    wait_until(qapp, lambda: not view.runner.busy and view.last_path is not None)
    assert suggested[0].startswith("raport-sprzedazowy-example.com-")
    html = (tmp_path / "oferta-klient.html").read_text(encoding="utf-8")
    assert (
        'data-report-kind="sales"' in html and 'href="mailto:kontakt@studio-granat.example"' in html
    )
    assert "Najważniejsze problemy" in html and "Wszystkie problemy" not in html
    assert ("Raport zapisany: oferta-klient.html", "success") in toasts
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf)
    save_to(monkeypatch, tmp_path / "oferta.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: not view.runner.busy and view.last_path == tmp_path / "oferta.pdf")
    assert (tmp_path / "oferta.pdf").read_bytes() == tiny_pdf
    assert not list(tmp_path.glob("*.part"))


def test_sales_report_for_current_audit_and_comparison(
    window: MainWindow,
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window.current_report = ReportSource(SourceKind.CURRENT, snapshot=page_snapshot())
    view = reports(window, qapp, source="current")
    select_sales(view, qapp)
    save_to(monkeypatch, tmp_path / "biezacy.html")
    view.export_html()
    wait_until(qapp, lambda: not view.runner.busy and view.last_path is not None)
    current = (tmp_path / "biezacy.html").read_text(encoding="utf-8")
    assert "Audyt strony – najważniejsze wnioski" in current

    _before, _after, result = comparison_pair()

    def forbidden(*_args: object) -> None:
        raise AssertionError("gotowe porównanie nie może być liczone ponownie")

    monkeypatch.setattr("audyt_stron.core.reporting.service.compare_snapshots", forbidden)
    view = reports(
        window, qapp, source="comparison", before_id="before", after_id="after", comparison=result
    )
    assert view.current_type() is ReportType.SALES  # wybór typu zostaje przy zmianie źródła
    save_to(monkeypatch, tmp_path / "porownanie.html")
    view.export_html()
    wait_until(
        qapp, lambda: not view.runner.busy and view.last_path == tmp_path / "porownanie.html"
    )
    html = (tmp_path / "porownanie.html").read_text(encoding="utf-8")
    assert 'id="before-after"' in html and "efekty zmian (BEFORE / AFTER)" in html


def test_cancel_sales_pdf_export_leaves_no_file(
    window: MainWindow,
    qapp: QApplication,
    tiny_pdf: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = reports(window, qapp, source="history", audit_id="site-audit")
    select_sales(view, qapp)
    view.runner.renderer_factory = lambda: FakeRenderer(tiny_pdf, mode="slow")
    exports = tmp_path / "eksport"
    exports.mkdir()
    save_to(monkeypatch, exports / "anulowany.pdf")
    view.export_pdf()
    wait_until(qapp, lambda: view.cancel_button.isVisible())
    view.cancel()
    wait_until(qapp, lambda: not view.runner.busy)
    assert "anulowano" in view.status.text()
    assert not list(exports.iterdir())


# --- układ okna -----------------------------------------------------------------------------------


def test_sales_settings_without_horizontal_overflow(window: MainWindow, qapp: QApplication) -> None:
    long_snapshot = replace(
        site_snapshot(),
        audit_id="long",
        site_name=LONG.strip(),
        target="https://example.com/" + "x" * 300,
    )
    assert window.history_repository is not None
    window.history_repository.save(long_snapshot)
    view = reports(window, qapp, source="history", audit_id="long")
    select_sales(view, qapp)
    view.client.setText(LONG[:120])
    view.project.setText(LONG[:120])
    view.company.setText(LONG[:120])
    view.cta.setText((LONG * 3)[:300])
    view.email.setText("bardzo.dlugi.adres.kontaktowy.z.wieloma.czlonami@przyklad-firmy.example")
    for size in ((980, 640), (1360, 860)):
        window.resize(*size)
        qapp.processEvents()
        wait_until(qapp, lambda: not view.runner.busy)
        assert view.scroll_area.horizontalScrollBar().maximum() == 0, size
        assert view.canvas.width() <= view.scroll_area.viewport().width(), size
        assert view.sales_box.isVisible() and view.cta.width() > 0
