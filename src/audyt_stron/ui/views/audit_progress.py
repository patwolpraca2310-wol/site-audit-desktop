"""Postęp trwającego audytu: bieżący adres, liczniki crawlera, pomiary Lighthouse/axe-core
(etap, tryb Mobile/Desktop, ukończone i pozostałe), czas, anulowanie i błąd.

Widok tylko wyświetla stan przekazywany przez okno główne (``AuditRunner``); sam niczego nie
pobiera ani nie analizuje.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QHideEvent, QLinearGradient, QPainter, QPaintEvent, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.crawl.models import CrawlProgress, LabProgress
from audyt_stron.core.models import AuditKind, AuditRequest
from audyt_stron.ui.formatting import format_number, plural_pl
from audyt_stron.ui.theme.painting import qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.views.page_result import format_seconds
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label
from audyt_stron.ui.widgets.results import MiniStat, TileGrid
from audyt_stron.ui.widgets.surfaces import Card, IconBadge

_STAT_LABELS = (
    ("discovered", "Znalezione"),
    ("queued", "W kolejce"),
    ("analysed", "Przeanalizowane"),
    ("errors", "Błędy"),
    ("skipped", "Pominięte"),
    ("depth", "Głębokość"),
)


class ProgressBar(QWidget):
    """Pasek postępu: wartość 0–1 albo animacja „w toku”, gdy postępu nie da się zmierzyć."""

    HEIGHT = 10

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.value: float | None = None
        self._phase = 0.0
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._advance)

    def sizeHint(self) -> QSize:
        return QSize(400, self.HEIGHT)

    def set_value(self, value: float | None) -> None:
        self.value = value
        if value is None and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.value is None:
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def _advance(self) -> None:
        self._phase = (self._phase + 0.012) % 1.0
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(self.rect())
        radius = track.height() / 2
        painter.fillPath(rounded_path(track, radius), qcolor("#FFFFFF", 0.07))
        if self.value is None:
            width = track.width() * 0.28
            left = -width + (track.width() + width) * self._phase
            fill = QRectF(left, 0.0, width, track.height())
        else:
            fill = QRectF(0.0, 0.0, track.width() * max(0.0, min(1.0, self.value)), track.height())
        if fill.width() <= 0:
            return
        gradient = QLinearGradient(fill.topLeft(), fill.topRight())
        gradient.setColorAt(0.0, QColor(Colors.ACCENT_VIOLET))
        gradient.setColorAt(1.0, QColor(Colors.ACCENT_BLUE))
        painter.setClipPath(rounded_path(track, radius))
        painter.fillPath(rounded_path(fill, radius), gradient)


class AuditProgressView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.request: AuditRequest | None = None
        self._started = time.monotonic()
        self._max_pages = 0

        self.card = Card(padding=28, spacing=10)
        top = QHBoxLayout()
        top.setSpacing(16)
        self.badge_host = QHBoxLayout()
        top.addLayout(self.badge_host)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        self.title_label = make_label("Audyt w toku", "summary-title")
        texts.addWidget(self.title_label)
        self.target_label = ElidedLabel("", "secondary", elide=Qt.TextElideMode.ElideMiddle)
        texts.addWidget(self.target_label)
        top.addLayout(texts, 1)
        self.elapsed_label = make_label("0,0 s", "mini-value")
        top.addWidget(self.elapsed_label, 0, Qt.AlignmentFlag.AlignTop)
        self.card.body.addLayout(top)
        self.card.body.addSpacing(10)
        self.bar = ProgressBar()
        self.card.body.addWidget(self.bar)
        self.phase_label = make_label("", "secondary", wrap=True)
        self.card.body.addWidget(self.phase_label)
        self.current_label = ElidedLabel("", "caption", elide=Qt.TextElideMode.ElideMiddle)
        self.card.body.addWidget(self.current_label)
        self.error_label = make_label("", "body", tone="negative", wrap=True, selectable=True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.hide()
        self.card.body.addWidget(self.error_label)
        self.card.body.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.hint_label = make_label(
            "Audyt działa w tle – możesz przełączać sekcje programu i zmieniać rozmiar okna.",
            "caption",
            wrap=True,
        )
        buttons.addWidget(self.hint_label, 1)
        self.back_button = Button("Wróć do formularza", icon="arrow-left")
        self.back_button.clicked.connect(lambda _checked=False: self.context.navigate("new_audit"))
        self.retry_button = Button("Spróbuj ponownie", variant="primary", icon="repeat")
        self.retry_button.clicked.connect(self._retry)
        self.cancel_button = Button(
            "Anuluj audyt",
            icon="stop",
            tooltip="Zatrzymaj audyt (Esc). Crawler zwróci wynik częściowy.",
        )
        self.cancel_button.setShortcut("Esc")
        self.cancel_button.clicked.connect(self._cancel)
        for button in (self.back_button, self.retry_button, self.cancel_button):
            buttons.addWidget(button)
        self.card.body.addLayout(buttons)
        self.content.addWidget(self.card)

        self.stats = {key: MiniStat(label) for key, label in _STAT_LABELS}
        self.stats_grid = TileGrid(list(self.stats.values()))
        self.content.addWidget(self.stats_grid)
        self.content.addStretch(1)

        self._clock = QTimer(self)
        self._clock.setInterval(250)
        self._clock.timeout.connect(self._tick)

    # --- stan --------------------------------------------------------------------------------

    def start(self, request: AuditRequest) -> None:
        """Nowe zlecenie: czyści poprzedni stan i uruchamia zegar."""
        self.request = request
        self._started = time.monotonic()
        self._max_pages = request.options.max_pages if request.kind is AuditKind.SITE else 0
        while self.badge_host.count():
            item = self.badge_host.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        icon = {"html": "code", "url": "globe", "site": "layers"}[request.kind.value]
        self.badge_host.addWidget(
            IconBadge(icon, size=48, icon_size=22), 0, Qt.AlignmentFlag.AlignTop
        )
        titles = {
            AuditKind.HTML: "Analiza kodu HTML",
            AuditKind.URL: "Analiza strony",
            AuditKind.SITE: "Skanowanie witryny",
        }
        self.title_label.setText(titles[request.kind])
        if request.kind is AuditKind.HTML:
            self.target_label.set_full_text(request.source_name or "Wklejony kod HTML")
        else:
            self.target_label.set_full_text(request.target)
        phases = {
            AuditKind.HTML: "Analizowanie dokumentu…",
            AuditKind.URL: "Pobieranie i analiza strony…",
            AuditKind.SITE: "Pobieranie strony startowej, robots.txt i sitemap…",
        }
        self.phase_label.setText(phases[request.kind])
        self.phase_label.setProperty("tone", "")
        self.current_label.set_full_text("")
        self.error_label.hide()
        self.stats_grid.setVisible(request.kind is AuditKind.SITE)
        for card in self.stats.values():
            card.set_value("0")
        self.bar.set_value(None)
        self._set_running(True)
        self._clock.start()
        self._tick()

    def show_progress(self, progress: CrawlProgress) -> None:
        if progress.lab is not None:
            self._show_lab(progress, progress.lab)
            return
        self.bar.set_value(progress.limit_used if progress.analysed else None)
        values = {
            "discovered": progress.discovered,
            "queued": progress.queued,
            "analysed": progress.analysed,
            "errors": progress.errors,
            "skipped": progress.skipped,
        }
        for key, value in values.items():
            self.stats[key].set_value(format_number(value))
        self.stats["depth"].set_value(str(progress.depth))
        percent = round(progress.limit_used * 100)
        counted = (
            f"Przeanalizowano {progress.analysed} z limitu {progress.max_pages} "
            f"{plural_pl(progress.max_pages, 'strony', 'stron', 'stron')} ({percent}%)."
        )
        self.phase_label.setText(f"{progress.phase}… {counted}" if progress.phase else counted)
        self.current_label.set_full_text(f"Bieżący adres: {progress.current_url}")

    def _show_lab(self, progress: CrawlProgress, lab: LabProgress) -> None:
        """Faza pomiarów: Lighthouse (Mobile/Desktop), axe-core, PageSpeed."""
        self.bar.set_value(lab.fraction if lab.total else None)
        stage = f"{lab.stage} – {lab.mode}" if lab.mode else lab.stage
        text = (
            f"{progress.phase}: {stage}. Ukończono {lab.done} z {lab.total}, pozostało "
            f"{lab.remaining}"
        )
        if lab.errors:
            text += f", nieudane: {lab.errors}"
        self.phase_label.setText(
            text + ". Jeden pomiar Lighthouse trwa zwykle 10–40 s – możesz go anulować."
        )
        self.current_label.set_full_text(f"Bieżąca strona: {lab.url}")
        if self.request is not None and self.request.kind is AuditKind.SITE:
            self.stats["analysed"].set_value(format_number(progress.analysed))
            self.stats["errors"].set_value(format_number(progress.errors))

    def show_cancelling(self) -> None:
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("Anulowanie…")
        self.phase_label.setText(
            "Kończenie trwających pobrań i zamykanie przeglądarki oraz Lighthouse – to potrwa "
            "najwyżej kilka sekund…"
        )

    def show_failure(self, message: str) -> None:
        self._clock.stop()
        self.bar.set_value(0.0)
        self.title_label.setText("Audyt nie powiódł się")
        self.phase_label.setText("Nie udało się wykonać audytu:")
        self.current_label.set_full_text("")
        self.error_label.setText(message)
        self.error_label.show()
        self._set_running(False)

    def stop(self) -> None:
        self._clock.stop()
        self.bar.stop()

    def _set_running(self, running: bool) -> None:
        self.cancel_button.setVisible(running)
        self.cancel_button.setEnabled(running)
        self.cancel_button.setText("Anuluj audyt")
        self.back_button.setVisible(not running)
        self.retry_button.setVisible(not running)
        self.hint_label.setVisible(running)

    def _tick(self) -> None:
        self.elapsed_label.setText(format_seconds(time.monotonic() - self._started))

    def _cancel(self) -> None:
        if self.cancel_button.isVisible() and self.cancel_button.isEnabled():
            self.context.cancel_audit()

    def _retry(self) -> None:
        if self.request is not None:
            self.context.start_audit(self.request)

    def on_content_width_changed(self, width: int) -> None:
        self.stats_grid.set_columns(6 if width >= 900 else 3)
