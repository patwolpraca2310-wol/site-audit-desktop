"""Widżety raportów: wykres SVG w aplikacji i okno podglądu PDF.

Wykres w aplikacji to ten sam tekst SVG, który trafia do HTML i PDF (``ReportChart.svg``) –
rysowany przez QtSvg z zachowaniem proporcji. Podgląd pokazuje wygenerowany PDF z pamięci
(QtPdf) – bez plików tymczasowych; zapis z podglądu nie generuje raportu ponownie.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.reporting import ReportError, write_atomic
from audyt_stron.core.reporting.charts import FONT
from audyt_stron.core.text import plural_pl
from audyt_stron.ui.theme.fonts import font_families
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label


class SvgChart(QWidget):
    """Wykres SVG skalowany do szerokości z zachowaniem proporcji (heightForWidth)."""

    def __init__(self, svg: str = "", parent: QWidget | None = None, *, max_width: int = 0) -> None:
        super().__init__(parent)
        self._renderer = QSvgRenderer(self)
        self._ratio = 0.3
        self._max_width = max_width  # 0 – bez limitu (np. pierścień wyniku ma limit)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(0)
        if svg:
            self.set_svg(svg)

    def set_svg(self, svg: str) -> None:
        # QtSvg nie obsługuje listy krojów w ``font-family`` – w aplikacji podstawiamy jej font.
        svg = svg.replace(f'font-family="{FONT}"', f'font-family="{font_families().text}"')
        self._renderer.load(QByteArray(svg.encode("utf-8")))
        size = self._renderer.defaultSize()
        self._ratio = size.height() / size.width() if size.width() > 0 else 0.3
        self.updateGeometry()
        self.update()

    def is_valid(self) -> bool:
        return self._renderer.isValid()

    def hasHeightForWidth(self) -> bool:
        return True

    def _draw_width(self, width: int) -> int:
        return min(width, self._max_width) if self._max_width else width

    def heightForWidth(self, width: int) -> int:
        return max(1, round(self._draw_width(width) * self._ratio))

    def sizeHint(self) -> QSize:
        return QSize(480, self.heightForWidth(480))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 40)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self._renderer.isValid():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self._draw_width(self.width()))
        height = min(float(self.height()), width * self._ratio)
        left = (self.width() - width) / 2
        self._renderer.render(painter, QRectF(left, 0, width, height))


class ReportPreviewDialog(QDialog):
    """Podgląd gotowego raportu PDF (strony A4) z zapisem PDF/HTML bez ponownego generowania."""

    def __init__(
        self,
        pdf: bytes,
        html: str,
        *,
        title: str,
        pdf_name: str,
        html_name: str,
        directory: Path,
        notify: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ReportPreview")
        self.setWindowTitle(f"Podgląd raportu – {title}")
        self.setModal(False)
        self.resize(1000, 860)
        self.setStyleSheet(
            f"#ReportPreview {{ background: {Colors.BACKGROUND}; }}"
            f"QPdfView {{ background: {Colors.SURFACE_LOW}; border: 0; }}"
        )
        self._pdf = pdf
        self._html = html
        self._pdf_name = pdf_name
        self._html_name = html_name
        self._directory = directory
        self._notify = notify
        self._data = QByteArray(pdf)
        self._buffer = QBuffer(self._data, self)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.document = QPdfDocument(self)
        self.document.load(self._buffer)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        pages = self.document.pageCount()
        self.info = make_label(
            f"{title} · {pages} {plural_pl(pages, 'strona', 'strony', 'stron')} A4", "secondary"
        )
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.info, 1)
        self.save_pdf = Button("Zapisz PDF…", variant="primary", icon="download")
        self.save_html = Button("Zapisz HTML…", icon="download")
        close = Button("Zamknij", variant="ghost", icon="x")
        self.save_pdf.clicked.connect(lambda _checked=False: self.save("pdf"))
        self.save_html.clicked.connect(lambda _checked=False: self.save("html"))
        close.clicked.connect(lambda _checked=False: self.close())
        for button in (self.save_pdf, self.save_html, close):
            bar.addWidget(button)
        layout.addLayout(bar)
        self.view = QPdfView(self)
        self.view.setDocument(self.document)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.setPageSpacing(18)
        layout.addWidget(self.view, 1)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    @property
    def page_count(self) -> int:
        return self.document.pageCount()

    def save(self, kind: str) -> Path | None:
        name = self._pdf_name if kind == "pdf" else self._html_name
        filters = "Dokument PDF (*.pdf)" if kind == "pdf" else "Raport HTML (*.html)"
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Zapisz raport", str(self._directory / name), filters
        )
        if not selected:
            return None
        path = Path(selected)
        data = self._pdf if kind == "pdf" else self._html.encode("utf-8")
        try:
            write_atomic(path, data)
        except ReportError as error:
            self._notify(str(error), "error")
            return None
        self._notify(f"Zapisano raport: {path.name}", "success")
        return path
