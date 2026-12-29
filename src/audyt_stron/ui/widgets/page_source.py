"""Okno „Kod strony”: podgląd pobranego kodu HTML (tylko do odczytu) – wersja 2.8.0.

Dwie karty: kod HTML z serwera i (gdy strona była renderowana w przeglądarce) kod po
wyrenderowaniu JavaScript, a nad nimi dane pobrania: adresy, status HTTP, przekierowania,
typ treści, kodowanie, rozmiar, metoda i czasy. Kod można skopiować albo zapisać jako plik
.html. Okno pokazuje kod z pamięci bieżącej sesji – kod nie jest zapisywany w historii.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

from audyt_stron.core.audit.page_source import PageSource
from audyt_stron.core.models import RenderMode
from audyt_stron.core.reporting import ReportError, write_atomic
from audyt_stron.ui.formatting import count_pl, format_number, format_size
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import CodeEditor
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import InfoGrid

SERVER_TAB = "server"
RENDERED_TAB = "rendered"
_NOT_RENDERED = "Strona nie była renderowana w przeglądarce – audyt analizował kod HTML z serwera."


def describe_method(source: PageSource) -> str:
    """Metoda pobrania analizowanego kodu i tryb renderowania audytu (np. „HTTP · Tylko HTTP”)."""
    method = "HTTP + przeglądarka (JavaScript)" if source.rendered else "HTTP"
    if source.render_mode:
        try:
            return f"{method} · tryb: {RenderMode(source.render_mode).label}"
        except ValueError:
            pass
    return method


def source_items(source: PageSource) -> list[tuple[str, str]]:
    """Dane pobrania pokazywane nad kodem strony."""
    redirects = (
        count_pl(len(source.redirects), "przekierowanie", "przekierowania", "przekierowań")
        if source.redirects
        else "brak"
    )
    render = f"{format_number(source.render_ms)} ms" if source.render_ms is not None else "–"
    return [
        ("Adres początkowy", source.requested_url),
        ("Adres końcowy", source.final_url),
        ("Status HTTP", str(source.status)),
        ("Przekierowania", redirects),
        ("Content-Type", source.content_type),
        ("Kodowanie", source.encoding or "–"),
        ("Rozmiar (z serwera)", format_size(source.server_bytes)),
        ("Metoda", describe_method(source)),
        ("Czas pobrania", f"{format_number(source.http_ms)} ms"),
        ("Czas renderowania", render),
    ]


def default_file_name(source: PageSource, tab: str) -> str:
    """Nazwa pliku dla „Zapisz jako .html”, np. ``kod-strony-example.com.html``."""
    host = urlsplit(source.final_url).hostname or "strona"
    safe = "".join(char if char.isalnum() or char in ".-" else "-" for char in host)
    suffix = "-po-renderowaniu" if tab == RENDERED_TAB else ""
    return f"kod-strony-{safe}{suffix}.html"


class PageSourceDialog(QDialog):
    """Podgląd kodu strony (tylko do odczytu) z kopiowaniem i zapisem do pliku .html."""

    def __init__(
        self,
        source: PageSource,
        *,
        directory: Path,
        notify: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PageSource")
        self.setWindowTitle(f"Kod strony – {source.final_url}")
        self.setModal(False)
        self.setStyleSheet(f"#PageSource {{ background: {Colors.BACKGROUND}; }}")
        self.source = source
        self.directory = directory
        self._notify = notify
        self._fit_to_screen(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(10)
        # Opis w osobnym wierszu z zawijaniem – w wąskim oknie nie jest obcinany.
        info = make_label(
            "Kod tylko do odczytu – dostępny w bieżącej sesji, nie jest zapisywany w historii.",
            "secondary",
            wrap=True,
        )
        layout.addWidget(info)
        layout.addWidget(InfoGrid(source_items(source), columns=5 if self.width() >= 900 else 2))
        if source.redirects:
            chain = " → ".join([source.redirects[0].url, *(r.target for r in source.redirects)])
            label = make_label(
                f"Łańcuch przekierowań: {chain}", "caption", wrap=True, selectable=True
            )
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
        if source.note:
            note = make_label(f"⚠ {source.note}", "secondary", tone="warning", wrap=True)
            note.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(note)

        tabs_row = QHBoxLayout()
        self.tabs = SegmentedControl(small=True)
        self.tabs.add_segment(
            SERVER_TAB,
            "HTML z serwera",
            icon="globe",
            tooltip="Kod HTML w postaci zwróconej przez serwer (pobranie HTTP)",
        )
        rendered = self.tabs.add_segment(
            RENDERED_TAB,
            "HTML po wyrenderowaniu",
            icon="code",
            tooltip="Kod DOM po wykonaniu JavaScript w przeglądarce Chromium"
            if source.rendered
            else _NOT_RENDERED,
        )
        rendered.setEnabled(source.rendered)
        tabs_row.addWidget(self.tabs)
        tabs_row.addStretch(1)
        self.size_label = make_label("", "caption")
        tabs_row.addWidget(self.size_label)
        layout.addLayout(tabs_row)

        self.editor = CodeEditor()
        self.editor.setReadOnly(True)
        self.editor.setMinimumHeight(140)
        layout.addWidget(self.editor, 1)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addStretch(1)
        self.copy_button = Button(
            "Kopiuj", icon="clipboard", tooltip="Skopiuj kod z bieżącej karty do schowka"
        )
        self.save_button = Button(
            "Zapisz jako .html…",
            variant="primary",
            icon="download",
            tooltip="Zapisz kod z bieżącej karty jako plik .html",
        )
        close = Button("Zamknij", variant="ghost", icon="x")
        self.copy_button.clicked.connect(lambda _checked=False: self.copy())
        self.save_button.clicked.connect(lambda _checked=False: self.save())
        close.clicked.connect(lambda _checked=False: self.close())
        for button in (self.copy_button, self.save_button, close):
            bar.addWidget(button)
        layout.addLayout(bar)
        self.tabs.changed.connect(self._show_tab)
        self.tabs.set_current(RENDERED_TAB if source.rendered else SERVER_TAB)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    def _fit_to_screen(self, parent: QWidget | None) -> None:
        # 1920×1080 przy skali 150% to tylko 1280×720 punktów – okno nie może wyjść poza ekran.
        screen = parent.screen() if parent is not None else QGuiApplication.primaryScreen()
        available = screen.availableGeometry()
        self.resize(
            min(1040, round(available.width() * 0.9)), min(780, round(available.height() * 0.88))
        )

    @property
    def current_tab(self) -> str:
        return self.tabs.current()

    def current_html(self) -> str:
        if self.current_tab == RENDERED_TAB and self.source.rendered_html is not None:
            return self.source.rendered_html
        return self.source.server_html

    def _show_tab(self, _key: str = "") -> None:
        html = self.current_html()
        self.editor.setPlainText(html)
        self.size_label.setText(count_pl(len(html), "znak", "znaki", "znaków"))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.current_html())
        self._notify("Skopiowano kod strony do schowka.", "success")

    def save(self) -> Path | None:
        name = default_file_name(self.source, self.current_tab)
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Zapisz kod strony", str(self.directory / name), "Plik HTML (*.html *.htm)"
        )
        if not selected:
            return None
        path = Path(selected)
        if path.suffix.lower() not in (".html", ".htm"):
            path = path.with_name(f"{path.name}.html")
        try:
            write_atomic(path, self.current_html().encode("utf-8"))
        except ReportError as error:
            self._notify(str(error), "error")
            return None
        self.directory = path.parent
        self._notify(f"Zapisano kod strony: {path.name}", "success")
        return path
