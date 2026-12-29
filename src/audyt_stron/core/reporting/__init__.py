"""Etapy 16–19: wspólny system raportowy (wykresy SVG, raport HTML, eksport PDF, raport
sprzedażowy).

``ReportDocument`` (``models``) jest jedynym źródłem danych dla wszystkich formatów i powstaje
z zapisanego snapshotu audytu (``builder``). Wykresy (``charts``), HTML (``html``) i PDF
(``pdf``) tylko go prezentują; ``service`` łączy etapy dla interfejsu. Raport sprzedażowy
(``sales``) to transformacja gotowego ``ReportDocument`` w krótszy ``SalesReportDocument``
renderowany przez ``sales_html`` i ten sam ``PdfRenderer``. Moduł nie zależy od Qt.
"""

from audyt_stron.core.reporting.builder import build_comparison_report, build_report
from audyt_stron.core.reporting.html import render_html
from audyt_stron.core.reporting.models import (
    REPORT_FORMAT_VERSION,
    ReportBranding,
    ReportDocument,
    ReportError,
    ReportKind,
    ReportLimits,
    ReportLogo,
    ReportSettings,
    ReportType,
    SalesContact,
    SalesLimits,
)
from audyt_stron.core.reporting.pdf import (
    PdfRenderer,
    page_templates,
    pdf_problem,
    sales_page_templates,
)
from audyt_stron.core.reporting.sales import build_sales_report
from audyt_stron.core.reporting.sales_html import render_sales_html
from audyt_stron.core.reporting.sales_models import SALES_FORMAT_VERSION, SalesReportDocument
from audyt_stron.core.reporting.service import (
    ReportOutput,
    ReportRequest,
    ReportSource,
    ReportTimings,
    SourceKind,
    build_sales_document,
    generate_report,
    known_secrets,
    prepare_request,
    report_file_name,
    suggested_file_name,
    write_atomic,
)

__all__ = [
    "REPORT_FORMAT_VERSION",
    "SALES_FORMAT_VERSION",
    "PdfRenderer",
    "ReportBranding",
    "ReportDocument",
    "ReportError",
    "ReportKind",
    "ReportLimits",
    "ReportLogo",
    "ReportOutput",
    "ReportRequest",
    "ReportSettings",
    "ReportSource",
    "ReportTimings",
    "ReportType",
    "SalesContact",
    "SalesLimits",
    "SalesReportDocument",
    "SourceKind",
    "build_comparison_report",
    "build_report",
    "build_sales_document",
    "build_sales_report",
    "generate_report",
    "known_secrets",
    "page_templates",
    "pdf_problem",
    "prepare_request",
    "render_html",
    "render_sales_html",
    "report_file_name",
    "sales_page_templates",
    "suggested_file_name",
    "write_atomic",
]
