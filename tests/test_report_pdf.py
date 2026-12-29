"""Etap 18 na prawdziwym Chromium: PDF raportu, układ wydruku, anulowanie i zamykanie procesów.

PDF powstaje z tego samego HTML co eksport HTML (Chromium bez okna, JavaScript wyłączony).
Treść PDF jest sprawdzana przez QtPdf (tekst, liczba i rozmiar stron), a układ wydruku –
przez emulację ``@media print`` w Chromium. Testy są pomijane bez Playwright/Chromium.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_lab_chromium import lab_processes, wait_for_no_processes
from tests.test_report_html import hostile_snapshot

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.perf.processes import pid_alive
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    PdfRenderer,
    ReportError,
    ReportRequest,
    ReportSettings,
    build_report,
    generate_report,
    page_templates,
    render_html,
)
from audyt_stron.core.reporting.cdp import CdpSession

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None or find_chromium() is None,
    reason="Playwright/Chromium nie jest zainstalowany",
)
A4 = (595.3, 841.9)  # 210 × 297 mm w punktach PDF
PRINT_WIDTH = 688  # szerokość treści A4 przy marginesach 14 mm (96 dpi)


class PdfFile:
    def __init__(self, data: bytes, path: Path) -> None:
        path.write_bytes(data)
        self.data = data
        self.document = QPdfDocument()
        self.document.load(str(path))

    @property
    def pages(self) -> int:
        return self.document.pageCount()

    def text(self, page: int) -> str:
        return self.document.getAllText(page).text()

    def all_text(self) -> str:
        return "\n".join(self.text(index) for index in range(self.pages))


@pytest.fixture(scope="module")
def outputs(
    tmp_path_factory: pytest.TempPathFactory, qapp: QApplication
) -> Iterator[dict[str, PdfFile]]:
    _before, after, result = comparison_pair()
    requests = {
        "page": ReportRequest(page_snapshot(), ReportSettings(client_name="Zażółć gęślą jaźń")),
        "site": ReportRequest(site_snapshot()),
        "comparison": ReportRequest(after, comparison=result, historical=True),
    }
    folder = tmp_path_factory.mktemp("pdf")
    files = {}
    for name, request in requests.items():
        output = generate_report(request, pdf=True)
        assert output.pdf is not None
        files[name] = PdfFile(output.pdf, folder / f"{name}.pdf")
    yield files
    for item in files.values():
        item.document.close()
    assert wait_for_no_processes() == [], "po PDF zostały procesy przeglądarki lub Node.js"


# --- treść PDF -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["page", "site", "comparison"])
def test_pdf_is_a4_with_numbered_pages(outputs: dict[str, PdfFile], name: str) -> None:
    pdf = outputs[name]
    assert pdf.data.startswith(b"%PDF") and pdf.pages >= 3
    size = pdf.document.pagePointSize(0)
    assert abs(size.width() - A4[0]) < 1.5 and abs(size.height() - A4[1]) < 1.5
    assert f"Strona 1 z {pdf.pages}" in pdf.text(0)
    assert f"Strona {pdf.pages} z {pdf.pages}" in pdf.text(pdf.pages - 1)
    assert "example.com" in pdf.text(pdf.pages - 1)  # stopka: nazwa witryny i data


def test_pdf_keeps_polish_characters_and_cover(outputs: dict[str, PdfFile]) -> None:
    pdf = outputs["page"]
    cover = pdf.text(0)
    assert "Zażółć gęślą jaźń" in cover and "RAPORT AUDYTU STRONY" in cover.upper()
    text = pdf.all_text()
    for word in ("Najważniejsze problemy", "Ważność", "Rekomendacja", "Metodologia i ograniczenia"):
        assert word in text


def test_pdf_contains_vector_charts(outputs: dict[str, PdfFile]) -> None:
    text = outputs["site"].all_text()
    doc = build_report(site_snapshot())
    for title in ("Wyniki kategorii", "Problemy według priorytetu", "Zakres audytu (coverage)"):
        assert title in text
    for category in doc.categories:
        if category.score is not None:
            assert f"{category.score}/100" in text  # etykiety wykresu są tekstem w PDF


def test_pdf_has_clickable_links(outputs: dict[str, PdfFile]) -> None:
    data = outputs["site"].data
    assert b"/URI" in data and b"https://example.com/" in data


def test_comparison_pdf_has_before_after(outputs: dict[str, PdfFile]) -> None:
    text = outputs["comparison"].all_text()
    for word in ("Porównanie BEFORE / AFTER", "BEFORE", "AFTER", "Top Improvements"):
        assert word in text


def test_fifty_page_site_pdf_stays_bounded(tmp_path: Path, qapp: QApplication) -> None:
    started = time.perf_counter()
    output = generate_report(ReportRequest(site_snapshot(50)), pdf=True)
    elapsed = time.perf_counter() - started
    assert output.pdf is not None
    pdf = PdfFile(output.pdf, tmp_path / "50.pdf")
    assert pdf.pages < 80, pdf.pages  # bez setek niepotrzebnych stron
    assert len(output.pdf) < 8 * 1024 * 1024 and elapsed < 60
    pdf.document.close()
    assert wait_for_no_processes() == []


# --- układ wydruku -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def chromium() -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()
    assert wait_for_no_processes() == []


LAYOUT_SCRIPT = """() => {
  const style = (selector, prop) => {
    const element = document.querySelector(selector);
    return element ? getComputedStyle(element)[prop] : null;
  };
  const root = document.documentElement;
  let widest = 0;
  for (const element of document.querySelectorAll('main *')) {
    const rect = element.getBoundingClientRect();
    if (rect.width > 0 && getComputedStyle(element).position !== 'absolute') {
      widest = Math.max(widest, rect.right);
    }
  }
  return {
    scrollWidth: root.scrollWidth, clientWidth: root.clientWidth, widest,
    finding: style('.finding', 'breakInside'), card: style('.card', 'breakInside'),
    chart: style('figure.chart', 'breakInside'),
    pageStart: style('section.page-start', 'breakBefore'),
    heading: style('h2', 'breakAfter'), thead: style('thead', 'display'),
    background: getComputedStyle(document.body).backgroundColor,
  };
}"""


def layout(browser: Any, html: str, *, media: str, width: int) -> dict[str, Any]:
    page = browser.new_page(viewport={"width": width, "height": 1000})
    try:
        page.set_content(html)
        page.emulate_media(media=media)
        return dict(page.evaluate(LAYOUT_SCRIPT))
    finally:
        page.close()


def long_content_html() -> str:
    snapshot = page_snapshot()
    long_url = "https://example.com/" + "segment-adresu/" * 80
    finding = snapshot.findings[0]
    from dataclasses import replace

    finding = replace(finding, title="Tytuł " * 80, affected_urls=(long_url,))
    return render_html(
        build_report(replace(snapshot, findings=(finding, *snapshot.findings[1:]), target=long_url))
    )


def test_print_layout_avoids_split_cards_and_orphan_headings(chromium: Any) -> None:
    result = layout(
        chromium, render_html(build_report(site_snapshot())), media="print", width=PRINT_WIDTH
    )
    assert result["finding"] == "avoid" and result["card"] == "avoid" and result["chart"] == "avoid"
    assert result["pageStart"] == "page" and result["heading"] == "avoid"
    assert result["thead"] == "table-header-group"
    assert result["background"] == "rgb(255, 255, 255)"  # jasna wersja do druku (oszczędza tusz)


@pytest.mark.parametrize(
    ("media", "width"), [("print", PRINT_WIDTH), ("screen", 1280), ("screen", 820)]
)
def test_report_has_no_horizontal_overflow(chromium: Any, media: str, width: int) -> None:
    for html in (render_html(build_report(site_snapshot())), long_content_html()):
        result = layout(chromium, html, media=media, width=width)
        assert result["scrollWidth"] <= result["clientWidth"] + 1, result
        assert result["widest"] <= result["clientWidth"] + 1, result


def test_hostile_content_never_executes_in_browser(chromium: Any) -> None:
    html = render_html(
        build_report(hostile_snapshot(), ReportSettings(client_name="<script>alert(9)</script>"))
    )
    page = chromium.new_page()  # JavaScript włączony – sprawdzamy sam dokument, nie renderer PDF
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    try:
        page.set_content(html)
        page.wait_for_timeout(300)
        assert dialogs == []
        assert page.evaluate("document.querySelectorAll('script').length") == 0
        assert (
            page.evaluate("document.querySelectorAll('[onerror],[onload],[onclick]').length") == 0
        )
    finally:
        page.close()


# --- anulowanie, limit czasu, błędy i procesy ---------------------------------------------------


def big_html() -> str:
    return render_html(build_report(site_snapshot(50), ReportSettings(show_all_urls=True)))


def render_in_thread(
    renderer: PdfRenderer, html: str, cancel: CancelToken | None = None
) -> BaseException | bytes:
    """Renderowanie w osobnym wątku – jak w aplikacji (wątek roboczy raportu)."""
    outcome: list[BaseException | bytes] = []

    def run() -> None:
        try:
            outcome.append(renderer.render(html, cancel=cancel))
        except BaseException as error:  # noqa: BLE001 - wynik sprawdza test
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)  # zawieszenie nie blokuje pytest
    thread.start()
    thread.join(60)
    assert not thread.is_alive() and len(outcome) == 1
    return outcome[0]


def assert_closed(renderer: PdfRenderer, baseline: set[str]) -> None:
    """Wszystkie procesy renderowania zakończone, profile usunięte; procesy istniejące przed
    testem (np. przeglądarka testów układu) pomijamy."""
    assert renderer.pids, "renderer powinien zarejestrować procesy Chromium"
    deadline = time.monotonic() + 10
    alive: list[int] = []
    extra: set[str] = set()
    while time.monotonic() < deadline:
        alive = [pid for pid in renderer.pids if pid_alive(pid)]
        extra = set(lab_processes()) - baseline
        if not alive and not extra:
            assert renderer.profiles and not any(path.exists() for path in renderer.profiles)
            return
        time.sleep(0.2)
    raise AssertionError(f"zostały procesy: {alive} {extra}")


def intercept(monkeypatch: pytest.MonkeyPatch, method: str, action: Callable[[], None]) -> None:
    """Wykonuje ``action`` tuż przed wysłaniem wybranego polecenia CDP (np. druku)."""
    original = CdpSession.call

    def call(self: CdpSession, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if name == method:
            action()
        return original(self, name, params)

    monkeypatch.setattr(CdpSession, "call", call)


def test_cancel_during_printing_closes_chromium(monkeypatch: pytest.MonkeyPatch) -> None:
    html = big_html()
    baseline = set(lab_processes())
    cancel = CancelToken()
    intercept(monkeypatch, "Page.printToPDF", cancel.cancel)
    renderer = PdfRenderer()
    started = time.monotonic()
    result = render_in_thread(renderer, html, cancel)
    assert isinstance(result, AuditCancelled)
    assert time.monotonic() - started < 15
    assert_closed(renderer, baseline)


def test_cancel_before_start_does_not_launch_chromium() -> None:
    cancel = CancelToken()
    cancel.cancel()
    renderer = PdfRenderer()
    with pytest.raises(AuditCancelled):
        renderer.render("<html></html>", cancel=cancel)
    assert not renderer.pids and not renderer.profiles


def test_pdf_timeout_is_reported_and_closes_chromium(monkeypatch: pytest.MonkeyPatch) -> None:
    html = big_html()
    baseline = set(lab_processes())
    intercept(monkeypatch, "Page.printToPDF", lambda: time.sleep(2.5))  # „zawieszony” druk
    renderer = PdfRenderer(timeout_s=2.0)
    started = time.monotonic()
    result = render_in_thread(renderer, html)
    assert isinstance(result, ReportError) and "nie powstał w ciągu 2 s" in str(result)
    assert time.monotonic() - started < 10
    assert_closed(renderer, baseline)


def test_chromium_crash_during_printing_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = set(lab_processes())
    renderer = PdfRenderer()
    crashed: list[int] = []

    def crash() -> None:
        for pid in renderer.pids:  # proces główny i potomne – jak awaria przeglądarki
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
            crashed.append(pid)

    intercept(monkeypatch, "Page.printToPDF", crash)
    result = render_in_thread(renderer, big_html())
    assert crashed and isinstance(result, ReportError)
    assert "Chromium nie wygenerował PDF" in str(result)
    assert_closed(renderer, baseline)


def test_pdf_does_not_need_playwright_or_node(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("playwright", "playwright.sync_api"):
        monkeypatch.setitem(sys.modules, name, None)  # import Playwright byłby błędem
    baseline = set(lab_processes())
    renderer = PdfRenderer()
    result = render_in_thread(renderer, render_html(build_report(page_snapshot())))
    assert isinstance(result, bytes) and result.startswith(b"%PDF")
    assert_closed(renderer, baseline)  # w tym: brak procesu node.exe sterownika Playwright


def chrome_profiles() -> set[Path]:
    import tempfile

    return set(Path(tempfile.gettempdir()).glob("audyt-pdf-chrome-*"))


def test_chromium_start_failure_is_reported(tmp_path: Path) -> None:
    profiles = chrome_profiles()
    crashing = PdfRenderer(chrome=[sys.executable, "-c", "raise SystemExit(3)"])
    with pytest.raises(ReportError, match="Nie udało się uruchomić Chromium"):
        crashing.render("<html></html>")
    missing = PdfRenderer(chrome=str(tmp_path / "brak-chromium.exe"))
    with pytest.raises(ReportError, match="Chromium"):
        missing.render("<html></html>")
    assert not list(tmp_path.glob("*.pdf"))
    assert chrome_profiles() <= profiles  # nieudany start nie zostawia profilu w %TEMP%


def test_header_and_footer_templates_escape_user_data() -> None:
    doc = build_report(
        site_snapshot(), ReportSettings(client_name="<img src=x onerror=alert(1)> Klient")
    )
    header, footer = page_templates(doc)
    assert "<img" not in header and "&lt;img" in header
    assert 'class="pageNumber"' in footer and 'class="totalPages"' in footer
