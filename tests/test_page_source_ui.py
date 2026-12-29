"""Wersja 2.8.0 – interfejs: tryb renderowania JavaScript, okno „Kod strony” i „Pobierz kod”.

Testy działają na lokalnym serwerze HTTP (bez internetu) i nigdy nie otwierają systemowego
okna „Zapisz jako” – odpowiedź okna jest podstawiana na czas testu.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QWidget
from tests.web import LocalSite, Response, delayed, html_page, redirect

from audyt_stron.core.audit.models import Redirect
from audyt_stron.core.audit.page_source import PAGE_SOURCES, PageSource, PageSourceStore
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
    RenderMode,
)
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.net.security import CREDENTIALS_MESSAGE
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.source_fetch_runner import SourceFetchJob, SourceFetchRunner
from audyt_stron.ui.views.new_audit import BROWSER_MISSING, HTML_MODE_WARNING, NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.widgets.page_source import (
    PageSourceDialog,
    default_file_name,
    describe_method,
    source_items,
)

PAGE = html_page("Kod strony testowej", "Remonty mieszkań – Zażółć gęślą jaźń. " * 10)
PAGE_HTML = str(PAGE.body)
NO_CATEGORIES_EXCEPT_SEO = (AuditCategory.SEO,)


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "przekroczono czas oczekiwania"
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalSite]:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    routes = {
        "/nowa": PAGE,
        "/stara": redirect("/nowa", 301),
        "/plik.pdf": Response(b"%PDF-1.4", headers={"Content-Type": "application/pdf"}),
        "/duza": Response(b"<html><body>" + b"a" * (5 * 1024 * 1024 + 100) + b"</body></html>"),
        "/wolna": delayed(PAGE, 20),
    }
    with LocalSite(routes) as local:
        yield local


@pytest.fixture
def save_answer(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], None]:
    """Podstawia odpowiedź okna „Zapisz jako” (bez okna systemowego)."""

    def answer(path: Path) -> None:
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", staticmethod(lambda *_args, **_kw: (str(path), ""))
        )

    return answer


def form(main_window: MainWindow, mode: str = "url") -> NewAuditView:
    main_window.navigate_to("new_audit", mode=mode)
    view = main_window.view("new_audit")
    assert isinstance(view, NewAuditView)
    return view


def labels(widget: QWidget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel)]


# --- tryb renderowania w formularzu ---------------------------------------------------------------


def test_render_mode_selector(main_window: MainWindow, qapp: QApplication) -> None:
    view = form(main_window)
    assert view.render_switch.current() == "auto"
    assert view.audit_options().render_mode is RenderMode.AUTO
    texts = {}
    for mode in RenderMode:
        view.render_switch.set_current(mode.value)
        qapp.processEvents()
        assert view.audit_options().render_mode is mode
        texts[mode] = view.render_status.text()
        assert view.render_switch.button(mode.value).text() == mode.label
    assert len(set(texts.values())) == 3
    view.url_input.setText("https://example.com/")
    view.render_switch.set_current("always")
    request = view.build_request()
    assert request is not None and request.options.render_mode is RenderMode.ALWAYS


def test_render_status_warns_when_chromium_is_missing(
    main_window: MainWindow, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = form(main_window)
    monkeypatch.setattr(BrowserFetcher, "is_available", staticmethod(lambda: False))
    view.render_switch.set_current("always")
    qapp.processEvents()
    assert view.render_status.text() == BROWSER_MISSING
    assert view.render_status.property("tone") == "warning"
    view.render_switch.set_current("http")
    qapp.processEvents()
    assert view.render_status.property("tone") == ""


# --- „Kod strony” w wyniku audytu -----------------------------------------------------------------


def run_url_audit(main_window: MainWindow, qapp: QApplication, url: str) -> PageResultView:
    request = AuditRequest(
        AuditKind.URL,
        url,
        NO_CATEGORIES_EXCEPT_SEO,
        options=AuditOptions(render_mode=RenderMode.HTTP_ONLY),
    )
    main_window.start_audit(request)
    wait_until(
        qapp, lambda: main_window.current_key == "page_result" and not main_window.runner.busy
    )
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView) and view.audit is not None
    return view


def test_page_source_dialog_after_url_audit(
    main_window: MainWindow,
    qapp: QApplication,
    site: LocalSite,
    tmp_path: Path,
    save_answer: Callable[[Path], None],
) -> None:
    view = run_url_audit(main_window, qapp, site.url("/stara"))
    assert not view.source_button.isHidden() and view.source_button.isEnabled()
    assert "Tylko HTTP" in labels(view.summary)  # tryb renderowania w danych pobrania
    dialog = view.show_source()
    assert isinstance(dialog, PageSourceDialog)
    qapp.processEvents()
    assert dialog.current_tab == "server"
    assert not dialog.tabs.button("rendered").isEnabled()  # strona nie była renderowana
    assert dialog.editor.isReadOnly() and dialog.editor.toPlainText() == PAGE_HTML
    items = dict(source_items(dialog.source))
    assert items["Adres początkowy"] == site.url("/stara")
    assert items["Adres końcowy"] == site.url("/nowa")
    assert items["Status HTTP"] == "200" and items["Przekierowania"] == "1 przekierowanie"
    assert items["Content-Type"] == "text/html" and items["Kodowanie"] == "utf-8"
    assert items["Metoda"] == "HTTP · tryb: Tylko HTTP" and items["Czas renderowania"] == "–"
    assert any(text.startswith("Łańcuch przekierowań:") for text in labels(dialog))
    # Kopiuj
    dialog.copy()
    assert QApplication.clipboard().text() == PAGE_HTML
    # Zapisz jako .html (bez rozszerzenia w nazwie – zostaje dopisane)
    save_answer(tmp_path / "kod")
    saved = dialog.save()
    assert saved == tmp_path / "kod.html"
    assert saved is not None and saved.read_text(encoding="utf-8") == PAGE_HTML
    # Rozmiar okna względem ekranu i układ w prawdziwych czcionkach sprawdza scenariusz „ui”
    # autotestu w EXE (980×640, 1360×860, 1920×1080 @150 %) – tutaj czcionki są szersze.
    assert dialog.isVisible()
    # Ponowne otwarcie zamyka poprzednie okno, a jego usunięcie nie „gubi” nowego.
    again = view.show_source()
    for _ in range(5):
        qapp.processEvents()
    assert again is not None and view.source_dialog is again and again.isVisible()
    again.close()
    wait_until(qapp, lambda: view.source_dialog is None)


def test_page_source_is_session_only(
    main_window: MainWindow, qapp: QApplication, site: LocalSite
) -> None:
    view = run_url_audit(main_window, qapp, site.url("/nowa"))
    assert view.audit is not None and PAGE_SOURCES.get(view.audit) is not None
    view.sources = PageSourceStore()  # np. audyt z poprzedniej sesji albo usunięty z limitu
    view.set_audit(view.audit)
    assert not view.source_button.isHidden() and not view.source_button.isEnabled()
    assert "nie jest zapisywany w historii" in view.source_button.toolTip()
    assert view.show_source() is None


def test_page_source_button_is_hidden_for_html_audit(
    main_window: MainWindow, qapp: QApplication
) -> None:
    main_window.start_audit(
        AuditRequest(AuditKind.HTML, PAGE_HTML, NO_CATEGORIES_EXCEPT_SEO, "strona.html")
    )
    wait_until(
        qapp, lambda: main_window.current_key == "page_result" and not main_window.runner.busy
    )
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    assert view.source_button.isHidden()


def test_dialog_with_rendered_code(qapp: QApplication, tmp_path: Path) -> None:
    source = PageSource(
        requested_url="https://example.com/app",
        final_url="https://example.com/",
        status=200,
        content_type="text/html",
        encoding="utf-8",
        server_html='<div id="root"></div>',
        server_bytes=21,
        http_ms=12,
        redirects=(Redirect("https://example.com/app", 301, "https://example.com/"),),
        rendered_html='<div id="root"><h1>Po renderowaniu</h1></div>',
        rendered_url="https://example.com/",
        render_ms=840,
        render_mode="always",
        method="Przeglądarka (JavaScript)",
        note="Przykładowa uwaga o renderowaniu.",
    )
    messages: list[tuple[str, str]] = []
    dialog = PageSourceDialog(
        source, directory=tmp_path, notify=lambda text, level: messages.append((text, level))
    )
    dialog.show()
    qapp.processEvents()
    assert dialog.current_tab == "rendered" and "Po renderowaniu" in dialog.editor.toPlainText()
    dialog.tabs.set_current("server")
    qapp.processEvents()
    assert dialog.editor.toPlainText() == '<div id="root"></div>'
    assert "21 znaków" in dialog.size_label.text()
    assert describe_method(source) == "HTTP + przeglądarka (JavaScript) · tryb: Zawsze"
    assert dict(source_items(source))["Czas renderowania"] == "840 ms"
    assert default_file_name(source, "rendered") == "kod-strony-example.com-po-renderowaniu.html"
    assert default_file_name(source, "server") == "kod-strony-example.com.html"
    assert any("Przykładowa uwaga" in text for text in labels(dialog))
    dialog.copy()
    assert messages[-1][1] == "success"
    dialog.close()
    qapp.processEvents()


# --- „Pobierz kod” w trybie „Kod HTML” ------------------------------------------------------------


def fetch(view: NewAuditView, qapp: QApplication, url: str, *, rendered: bool = False) -> bool:
    view.fetch_url_input.setText(url)
    view.fetch_mode.set_current("rendered" if rendered else "server")
    started = view.fetch_source()
    wait_until(qapp, lambda: not view.fetch_runner.busy, 30)
    return started


def test_fetch_code_into_html_editor(
    main_window: MainWindow, qapp: QApplication, site: LocalSite
) -> None:
    view = form(main_window, "html")
    assert view.html_warning.isVisibleTo(view) and view.html_warning.text() == HTML_MODE_WARNING
    assert fetch(view, qapp, site.url("/stara"))
    assert view.html_edit.toPlainText() == PAGE_HTML
    assert view.fetch_status.property("tone") == "positive"
    request = view.build_request()
    assert request is not None and request.kind is AuditKind.HTML
    assert request.source_name == site.url("/nowa")  # adres końcowy (po przekierowaniu)
    assert view.start_button.isEnabled() and not view.fetch_cancel_button.isVisibleTo(view)
    # Audyt pobranego kodu: źródłem w wyniku jest adres strony.
    view.start_button.click()
    wait_until(
        qapp, lambda: main_window.current_key == "page_result" and not main_window.runner.busy
    )
    result = main_window.view("page_result")
    assert isinstance(result, PageResultView) and result.audit is not None
    assert result.audit.kind is AuditKind.HTML and result.audit.source == site.url("/nowa")


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/nie-istnieje", "404"),
        ("/plik.pdf", "dokument PDF"),
        ("/duza", "5 MB"),
    ],
)
def test_fetch_errors_keep_editor_content(
    main_window: MainWindow, qapp: QApplication, site: LocalSite, path: str, expected: str
) -> None:
    view = form(main_window, "html")
    view.html_edit.setPlainText("<p>mój kod</p>")
    assert fetch(view, qapp, site.url(path))
    assert expected in view.fetch_status.text()
    assert view.fetch_status.property("tone") == "negative"
    assert view.html_edit.toPlainText() == "<p>mój kod</p>"


def test_fetch_rejects_credentials_and_private_address(
    main_window: MainWindow, qapp: QApplication, site: LocalSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = form(main_window, "html")
    assert not fetch(view, qapp, site.url("/nowa").replace("://", "://jan:tajne@"))
    assert view.fetch_status.text() == CREDENTIALS_MESSAGE
    assert not fetch(view, qapp, "")
    assert "Wpisz adres" in view.fetch_status.text()
    # Te same zabezpieczenia sieciowe co audyt adresu URL: bez zgody – adresy prywatne zablokowane.
    monkeypatch.delenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK")
    assert fetch(view, qapp, site.url("/nowa"))
    assert "sieć prywatną" in view.fetch_status.text()
    assert site.requests == []
    assert view.html_edit.toPlainText() == ""


def test_cancel_fetch_returns_immediately(
    main_window: MainWindow, qapp: QApplication, site: LocalSite
) -> None:
    view = form(main_window, "html")
    view.fetch_url_input.setText(site.url("/wolna"))
    assert view.fetch_source()
    assert view.fetch_runner.busy and view.fetch_cancel_button.isVisibleTo(view)
    assert not view.start_button.isEnabled()  # audyt kodu czeka na koniec pobierania
    wait_until(qapp, lambda: bool(site.requests))
    started = time.monotonic()
    view.fetch_cancel_button.click()
    qapp.processEvents()
    assert time.monotonic() - started < 1.0
    assert not view.fetch_runner.busy
    assert view.fetch_status.text() == "Pobieranie kodu przerwane."
    assert view.fetch_button.isVisibleTo(view) and view.html_edit.toPlainText() == ""
    view.fetch_runner.shutdown(30000)  # wątek kończy się w tle (limit czasu serwera)
    assert view.fetch_runner.running_threads() == 0


def test_fetch_runner_reports_timeout(qapp: QApplication, site: LocalSite) -> None:
    runner = SourceFetchRunner()
    failures: list[str] = []
    runner.failed.connect(lambda _job, message: failures.append(message))
    assert runner.start(SourceFetchJob(site.url("/wolna"), timeout_s=1))
    assert not runner.start(SourceFetchJob(site.url("/nowa")))  # jedno pobranie naraz
    wait_until(qapp, lambda: not runner.busy, 15)
    assert failures and "1 s" in failures[0]
    runner.shutdown()
    assert runner.running_threads() == 0


def test_rendered_fetch_is_disabled_without_playwright(
    main_window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(BrowserFetcher, "is_available", staticmethod(lambda: False))
    view = NewAuditView(form(main_window).context)
    assert not view.fetch_mode.button("rendered").isEnabled()
    assert "Chromium" in view.fetch_mode.button("rendered").toolTip()
    view.shutdown()
    view.deleteLater()


# --- układ okna -----------------------------------------------------------------------------------


def test_new_controls_do_not_widen_the_form(main_window: MainWindow, qapp: QApplication) -> None:
    """Nowe elementy 2.8.0 nie poszerzają formularza: strona „Kod HTML” (z „Pobierz kod”) i
    przełącznik renderowania są węższe niż istniejące wiersze trybu „Adres URL” (pomiary
    Lighthouse). Układ w prawdziwych czcionkach sprawdza scenariusz „ui” autotestu w EXE."""
    view = form(main_window, "url")
    view.fetch_url_input.setText("https://www.example.com/bardzo/dlugi/adres/strony?parametr=1")
    qapp.processEvents()
    url_page, html_page_widget = (view.inputs.widget(index) for index in (0, 1))
    assert url_page is not None and html_page_widget is not None
    lighthouse = view.lighthouse_mode.minimumSizeHint().width()
    assert view.render_switch.minimumSizeHint().width() <= lighthouse
    assert html_page_widget.minimumSizeHint().width() <= url_page.minimumSizeHint().width()
    for widget in (view.html_warning, view.fetch_status, view.render_status):
        assert widget.wordWrap()  # długie komunikaty zawijają się zamiast poszerzać formularz
