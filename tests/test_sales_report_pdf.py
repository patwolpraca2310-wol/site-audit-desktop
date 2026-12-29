"""Etap 19 na prawdziwym Chromium: PDF raportu sprzedażowego – ten sam pipeline co pełny raport.

PDF powstaje z HTML sprzedażowego przez ten sam ``PdfRenderer`` (Chromium bez okna, JavaScript
wyłączony, sieć zablokowana). Sprawdzamy A4, 3–8 stron dla typowych audytów (także witryny 50
stron), treść i polskie znaki (QtPdf), klikalne linki, układ wydruku, anulowanie i sprzątanie
procesów. Testy są pomijane bez Chromium.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_lab_chromium import lab_processes, wait_for_no_processes
from tests.test_report_pdf import (
    A4,
    PRINT_WIDTH,
    PdfFile,
    assert_closed,
    intercept,
    render_in_thread,
)

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    PdfRenderer,
    ReportRequest,
    ReportSettings,
    ReportType,
    SalesContact,
    generate_report,
    sales_page_templates,
)

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None or find_chromium() is None,
    reason="Playwright/Chromium nie jest zainstalowany",
)
CONTACT = SalesContact(
    company_name="Studio Granat – Zażółć gęślą jaźń",
    email="kontakt@studio-granat.example",
    phone="+48 600 700 800",
    website="studio-granat.example",
    cta_text="Umówmy krótką rozmowę o wynikach audytu.",
)


def squash(text: str) -> str:
    """Tekst PDF bez odstępów i wielkości liter (etykiety pisane rozstrzelonymi wersalikami)."""
    return re.sub(r"\s+", "", text).lower()


def sales_settings(**values: Any) -> ReportSettings:
    return ReportSettings(report_type=ReportType.SALES, contact=CONTACT, **values)


@pytest.fixture(scope="module")
def outputs(
    tmp_path_factory: pytest.TempPathFactory, qapp: QApplication
) -> Iterator[dict[str, PdfFile]]:
    _before, after, result = comparison_pair()
    requests = {
        "page": ReportRequest(page_snapshot(), sales_settings(client_name="Zażółć gęślą jaźń")),
        "site": ReportRequest(site_snapshot(), sales_settings()),
        "site50": ReportRequest(site_snapshot(50), sales_settings()),
        "comparison": ReportRequest(after, sales_settings(), comparison=result, historical=True),
    }
    folder = tmp_path_factory.mktemp("sales-pdf")
    files = {}
    for name, request in requests.items():
        output = generate_report(request, pdf=True)
        assert output.pdf is not None and output.sales is not None
        files[name] = PdfFile(output.pdf, folder / f"{name}.pdf")
    yield files
    for item in files.values():
        item.document.close()
    assert wait_for_no_processes() == [], "po PDF zostały procesy przeglądarki lub Node.js"


@pytest.mark.parametrize("name", ["page", "site", "site50", "comparison"])
def test_sales_pdf_is_short_a4_with_numbered_pages(outputs: dict[str, PdfFile], name: str) -> None:
    pdf = outputs[name]
    assert pdf.data.startswith(b"%PDF")
    assert 3 <= pdf.pages <= 8, pdf.pages  # krótki raport także dla witryny 50 stron
    for page in range(pdf.pages):
        size = pdf.document.pagePointSize(page)
        assert abs(size.width() - A4[0]) < 1.5 and abs(size.height() - A4[1]) < 1.5
    assert f"Strona 1 z {pdf.pages}" in pdf.text(0)
    assert f"Strona {pdf.pages} z {pdf.pages}" in pdf.text(pdf.pages - 1)
    assert "example.com" in pdf.text(pdf.pages - 1)  # stopka: witryna i data
    assert "Studio Granat" in pdf.text(1)  # nagłówek: wykonawca


def test_sales_pdf_cover_sections_and_polish_characters(outputs: dict[str, PdfFile]) -> None:
    pdf = outputs["page"]
    cover = pdf.text(0)
    assert "Zażółć gęślą jaźń" in cover and "example.com" in cover
    assert "Wymaga poprawy" in cover or "/100" in cover
    text = squash(pdf.all_text())
    for word in (
        "Wynik ogólny",
        "Najważniejsze problemy",
        "Wpływ biznesowy",
        "Największe szanse poprawy",
        "Quick Wins",
        "Co warto zrobić dalej",
        "Najpierw",
        "Następnie",
        "Na końcu",
        "Następny krok",
        "Mocne strony",
    ):
        assert squash(word) in text, word
    assert "axe.aria" not in text and "dowody" not in text  # bez szczegółów technicznych


def test_sales_pdf_cover_is_a_separate_page(outputs: dict[str, PdfFile]) -> None:
    for pdf in outputs.values():
        assert "Najważniejsze problemy" not in pdf.text(0)
        assert "Wynik ogólny" in pdf.text(1)


def test_comparison_sales_pdf_has_before_after(outputs: dict[str, PdfFile]) -> None:
    text = squash(outputs["comparison"].all_text())
    for word in ("BEFORE / AFTER", "Wynik przed", "Wynik po", "Zmiana punktowa", "+7"):
        assert squash(word) in text, word
    assert squash("Największa poprawa") in text and squash("Rozwiązane problemy") in text


def test_sales_pdf_has_clickable_links(outputs: dict[str, PdfFile]) -> None:
    data = outputs["site"].data
    assert b"/URI" in data and b"https://example.com/" in data
    assert (
        b"mailto:kontakt@studio-granat.example" in data and b"https://studio-granat.example" in data
    )


# --- układ wydruku -----------------------------------------------------------------------------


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
  for (const element of document.querySelectorAll('.report *')) {
    const rect = element.getBoundingClientRect();
    if (rect.width > 0 && getComputedStyle(element).position !== 'absolute') {
      widest = Math.max(widest, rect.right);
    }
  }
  return {
    scrollWidth: root.scrollWidth, clientWidth: root.clientWidth, widest,
    cover: style('.s-cover', 'breakAfter'), problem: style('.s-problem', 'breakInside'),
    quick: style('.s-quick li', 'breakInside'), step: style('.s-step', 'breakInside'),
    cta: style('.s-cta', 'breakInside'), head: style('.s-head', 'breakAfter'),
    pageStart: style('section.page-start', 'breakBefore'),
    background: getComputedStyle(document.body).backgroundColor,
    coverBackground: getComputedStyle(document.querySelector('.s-cover')).backgroundImage,
  };
}"""


def sales_html(name: str) -> str:
    _before, after, result = comparison_pair()
    long_settings = sales_settings(
        client_name="Bardzo długa nazwa klienta zażółć gęślą jaźń " * 4,
        project_name="Projekt " * 20,
    )
    requests = {
        "site": ReportRequest(site_snapshot(), sales_settings()),
        "comparison": ReportRequest(after, sales_settings(), comparison=result, historical=True),
        "long": ReportRequest(
            page_snapshot(),
            long_settings,
        ),
    }
    return generate_report(requests[name]).html


@pytest.mark.parametrize(
    ("media", "width"), [("print", PRINT_WIDTH), ("screen", 1280), ("screen", 820), ("screen", 390)]
)
def test_sales_report_has_no_horizontal_overflow(chromium: Any, media: str, width: int) -> None:
    for name in ("site", "comparison", "long"):
        page = chromium.new_page(viewport={"width": width, "height": 1000})
        try:
            page.set_content(sales_html(name))
            page.emulate_media(media=media)
            result = dict(page.evaluate(LAYOUT_SCRIPT))
        finally:
            page.close()
        assert result["scrollWidth"] <= result["clientWidth"] + 1, (name, result)
        assert result["widest"] <= result["clientWidth"] + 1, (name, result)


def test_sales_print_layout_keeps_cards_whole(chromium: Any) -> None:
    page = chromium.new_page(viewport={"width": PRINT_WIDTH, "height": 1000})
    try:
        page.set_content(sales_html("comparison"))
        page.emulate_media(media="print")
        result = dict(page.evaluate(LAYOUT_SCRIPT))
    finally:
        page.close()
    assert result["cover"] == "page" and result["pageStart"] == "page"
    for key in ("problem", "quick", "step", "cta"):
        assert result[key] == "avoid", key
    assert result["head"] == "avoid"
    assert result["background"] == "rgb(255, 255, 255)"  # jasne strony do druku
    assert "gradient" in result["coverBackground"]  # granatowa okładka premium


# --- anulowanie i procesy -------------------------------------------------------------------------


def test_cancel_sales_pdf_closes_chromium(monkeypatch: pytest.MonkeyPatch) -> None:
    html = sales_html("site")
    baseline = set(lab_processes())
    cancel = CancelToken()
    intercept(monkeypatch, "Page.printToPDF", cancel.cancel)
    renderer = PdfRenderer()
    result = render_in_thread(renderer, html, cancel)
    assert isinstance(result, AuditCancelled)
    assert_closed(renderer, baseline)


def test_cancelled_sales_export_never_starts_chromium(tmp_path: Path) -> None:
    cancel = CancelToken()
    cancel.cancel()
    renderer = PdfRenderer()
    with pytest.raises(AuditCancelled):
        generate_report(
            ReportRequest(site_snapshot(), sales_settings()),
            pdf=True,
            renderer=renderer,
            cancel=cancel,
        )
    assert not renderer.pids and not renderer.profiles
    assert not list(tmp_path.iterdir())


def test_sales_pdf_uses_same_renderer_and_cleans_up(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []
    original = PdfRenderer.render

    def render(self: PdfRenderer, html: str, **kwargs: Any) -> bytes:
        calls.append((html[:200], kwargs.get("header", "")))
        return original(self, html, **kwargs)

    monkeypatch.setattr(PdfRenderer, "render", render)
    baseline = set(lab_processes())
    renderer = PdfRenderer()
    request = ReportRequest(site_snapshot(), sales_settings())
    output = generate_report(request, pdf=True, renderer=renderer)
    assert output.pdf is not None and output.sales is not None
    header, _footer = sales_page_templates(output.sales)
    assert len(calls) == 1 and calls[0][1] == header
    assert_closed(renderer, baseline)
