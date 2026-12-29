"""Etap 23: macierz raportów – rozmiary audytu, brakujące kategorie, AI, porównanie, branding.

Dla każdego wariantu (1 / 5 / 20 / 50 stron, witryna bez pomiarów Performance i dostępności, audyt
bez UX, z zapisaną analizą AI, porównanie BEFORE / AFTER, bardzo długie nazwy z logo) sprawdzamy
raport techniczny i sprzedażowy:

* HTML – samodzielny (bez zasobów zewnętrznych i skryptów), poprawne kotwice spisu treści,
  wykresy SVG o ograniczonym rozmiarze, polskie znaki,
* PDF (prawdziwy Chromium, gdy dostępny) – A4, numer strony „Strona X z Y” na każdej stronie,
  brak pustych stron, rozsądna liczba stron.

Raport nigdy nie uruchamia audytu ani AI – dane pochodzą wyłącznie ze snapshotu i zapisu analizy.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Iterator
from dataclasses import replace
from functools import cache

import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication
from tests import report_fixtures as fx
from tests.ai_analysis_fakes import ready_record
from tests.lab_fakes import FakeBrowserFetcher, FakeLighthouse, FakePage, factories
from tests.test_report_model import png

from audyt_stron.core.assessment.service import with_site_assessment
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import run_site_lab
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    ReportLogo,
    ReportRequest,
    ReportSettings,
    ReportType,
    SalesContact,
    generate_report,
)

HAS_CHROMIUM = importlib.util.find_spec("playwright") is not None and find_chromium() is not None
A4 = (595.3, 841.9)
LONG = "Zażółć gęślą jaźń – Przedsiębiorstwo Usługowo-Handlowe " * 4


@cache
def site_with(categories: tuple[AuditCategory, ...], pages: int = 6) -> AuditSnapshot:
    """Audyt witryny tylko z wybranymi obszarami (brakujące kategorie = brak danych)."""
    site, _http = fx.crawl(
        fx.site_routes(pages), f"{fx.BASE}/", check_resources=False, max_pages=pages + 2
    )
    options = AuditOptions(lighthouse_max_pages=3, a11y_max_pages=5, ux_max_pages=5)
    browser = FakeBrowserFetcher()
    browser.page_factory = lambda url: FakePage()
    site = run_site_lab(
        site,
        options,
        categories,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser),
    )
    site = with_site_assessment(site)
    request = AuditRequest(AuditKind.SITE, f"{fx.BASE}/", categories, options=options)
    return create_snapshot(request, site, audit_id=f"cat-{len(categories)}", created_at=fx.CREATED)


def variant(name: str) -> ReportRequest:
    _before, after, comparison = fx.comparison_pair()
    technical = ReportSettings()
    if name == "1 strona":
        return ReportRequest(fx.page_snapshot(), technical)
    if name in ("5 stron", "20 stron", "50 stron"):
        return ReportRequest(fx.site_snapshot(int(name.split()[0])), technical)
    if name == "bez Performance i dostępności":
        return ReportRequest(fx.site_snapshot(6, lab=False), technical)
    if name == "bez UX":
        categories = tuple(item for item in AuditCategory if item is not AuditCategory.UX)
        return ReportRequest(site_with(categories), technical)
    if name == "z AI":
        snapshot = fx.site_snapshot()
        return ReportRequest(snapshot, technical, ai=ready_record(snapshot))
    if name == "porównanie":
        return ReportRequest(after, technical, comparison=comparison, historical=True)
    if name == "długie nazwy i logo":
        snapshot = replace(
            fx.site_snapshot(), site_name=LONG.strip(), target=fx.BASE + "/" + "x" * 400
        )
        settings = replace(
            technical,
            client_name=LONG[:120],
            project_name=LONG[:120],
            author=LONG[:120],
            logo=ReportLogo.from_bytes(png()),
            contact=SalesContact(company_name=LONG[:100], email="kontakt@firma.example"),
        )
        return ReportRequest(snapshot, settings)
    raise AssertionError(name)


VARIANTS = (
    "1 strona",
    "5 stron",
    "20 stron",
    "50 stron",
    "bez Performance i dostępności",
    "bez UX",
    "z AI",
    "porównanie",
    "długie nazwy i logo",
)


def as_type(request: ReportRequest, report_type: ReportType) -> ReportRequest:
    return replace(request, settings=replace(request.settings, report_type=report_type))


@pytest.mark.parametrize("report_type", [ReportType.TECHNICAL, ReportType.SALES])
@pytest.mark.parametrize("name", VARIANTS)
def test_html_report_matrix(name: str, report_type: ReportType) -> None:
    request = as_type(variant(name), report_type)
    output = generate_report(request)
    html = output.html
    lowered = html.lower()
    assert html.startswith("<!DOCTYPE html>") and "<script" not in lowered
    assert not re.search(
        r"""(?:src|href)=["']https?://(?!example\.com)""", html.replace(fx.BASE, "")
    )
    assert "@import" not in lowered and "url(http" not in lowered
    for anchor in re.findall(r'href="#([^"]+)"', html):
        assert f'id="{anchor}"' in html, f"{name}: kotwica #{anchor} bez celu"
    for svg in re.findall(r"<svg.*?</svg>", html, flags=re.S):
        assert len(svg) < 150_000, f"{name}: wykres SVG {len(svg)} znaków"
        width = re.search(r'width="(\d+)', svg)
        assert width is None or int(width.group(1)) <= 2000
    assert len(html.encode()) < 3_000_000
    if name == "z AI":
        marker = "Interpretacja AI" if report_type is ReportType.TECHNICAL else "Komentarz AI"
        assert marker in html
    if name == "długie nazwy i logo":
        # Pełny adres zostaje w atrybucie linku; widoczne długie teksty łamią się (overflow-wrap).
        assert "data:image/png;base64," in html and "overflow-wrap: anywhere" in html


# --- PDF na prawdziwym Chromium -------------------------------------------------------------------

PDF_VARIANTS = ("1 strona", "5 stron", "20 stron", "50 stron", "bez UX", "z AI", "porównanie")


@pytest.fixture(scope="module")
def pdfs(
    tmp_path_factory: pytest.TempPathFactory, qapp: QApplication
) -> Iterator[dict[tuple[str, ReportType], QPdfDocument]]:
    if not HAS_CHROMIUM:
        pytest.skip("Playwright/Chromium nie jest zainstalowany")
    folder = tmp_path_factory.mktemp("matrix-pdf")
    documents: dict[tuple[str, ReportType], QPdfDocument] = {}
    for name in PDF_VARIANTS:
        for report_type in (ReportType.TECHNICAL, ReportType.SALES):
            output = generate_report(as_type(variant(name), report_type), pdf=True)
            assert output.pdf is not None
            path = folder / f"{len(documents)}.pdf"
            path.write_bytes(output.pdf)
            document = QPdfDocument()
            document.load(str(path))
            documents[(name, report_type)] = document
    yield documents
    for document in documents.values():
        document.close()


@pytest.mark.parametrize("report_type", [ReportType.TECHNICAL, ReportType.SALES])
@pytest.mark.parametrize("name", PDF_VARIANTS)
def test_pdf_report_matrix(
    pdfs: dict[tuple[str, ReportType], QPdfDocument], name: str, report_type: ReportType
) -> None:
    document = pdfs[(name, report_type)]
    pages = document.pageCount()
    limit = 12 if report_type is ReportType.SALES else 60
    assert 2 <= pages <= limit, f"{name}: {pages} stron"
    for index in range(pages):
        size = document.pagePointSize(index)
        assert abs(size.width() - A4[0]) < 1.5 and abs(size.height() - A4[1]) < 1.5
        text = document.getAllText(index).text()
        assert f"Strona {index + 1} z {pages}" in text, f"{name}: brak numeru strony {index + 1}"
        body = text.replace(f"Strona {index + 1} z {pages}", "").strip()
        assert len(body) > 80, f"{name}: pusta strona {index + 1}"
    all_text = "".join(document.getAllText(index).text() for index in range(pages))
    assert "ż" in all_text or "ą" in all_text  # polskie znaki
