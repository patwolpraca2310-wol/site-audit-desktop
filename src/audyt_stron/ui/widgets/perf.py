"""Widżety sekcji Wydajność (Etap 8): wskaźnik Performance Score, paski metryk z progami,
dane rzeczywistych użytkowników, sugestie Lighthouse, największe zasoby i podział transferu.

Widżety tylko prezentują dane z ``core.perf.models`` – Mobile i Desktop są pokazywane osobno
(przełącznik trybu), a źródło danych (Lighthouse lokalnie / PageSpeed / przeglądarka) jest
zawsze podpisane.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from audyt_stron.core.perf.findings import format_bytes, format_metric, format_ms
from audyt_stron.core.perf.models import (
    CORE_WEB_VITALS,
    FIELD_METRICS,
    LAB_METRICS,
    METRICS,
    FieldData,
    FormFactor,
    LabRun,
    PagePerformance,
    Rating,
    SitePerformance,
    rate_score,
)
from audyt_stron.core.perf.pagespeed import NO_FIELD_DATA
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, FontSize
from audyt_stron.ui.widgets.buttons import SegmentedControl
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import (
    NEUTRAL_COLOR,
    BreakdownBar,
    InfoGrid,
    Legend,
    MiniStat,
    TileGrid,
    clear_layout,
    plain_label,
)
from audyt_stron.ui.widgets.surfaces import SectionHeader
from audyt_stron.ui.widgets.table import DataTable, TableColumn, TableRow

RATING_COLORS = {
    Rating.GOOD: Colors.SUCCESS,
    Rating.NEEDS_IMPROVEMENT: Colors.WARNING,
    Rating.POOR: Colors.DANGER,
    Rating.UNKNOWN: NEUTRAL_COLOR,
}
_RESOURCE_LABELS = {
    "document": "Dokument HTML",
    "script": "JavaScript",
    "stylesheet": "CSS",
    "image": "Obrazy",
    "font": "Czcionki",
    "media": "Multimedia",
    "fetch": "Dane (fetch/XHR)",
    "other": "Inne",
    "third-party": "Zewnętrzne (third party)",
}
TOP_AUDITS = 8
TOP_RESOURCES = 12


class PerfGauge(QWidget):
    """Pierścień Performance Score 0–100 w kolorach Lighthouse (≥ 90, 50–89, < 50)."""

    THICKNESS = 9.0

    def __init__(self, size: int = 112, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.score: int | None = None
        self._caption = ""
        self._value_font = make_font(28, QFont.Weight.DemiBold, role="display")
        self._caption_font = make_font(FontSize.CAPTION, QFont.Weight.Medium)

    def set_score(self, score: int | None, caption: str = "") -> None:
        self.score = score
        rating = rate_score(score)
        self.setToolTip(
            f"Performance Score: {score}/100 ({rating.label.lower()})"
            if score is not None
            else "Brak wyniku"
        )
        self.setAccessibleName(self.toolTip())
        self._caption = caption
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self.THICKNESS / 2 + 3.0
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        painter.setPen(QPen(qcolor("#FFFFFF", 0.07), self.THICKNESS))
        painter.drawEllipse(rect)
        color = QColor(RATING_COLORS[rate_score(self.score)])
        if self.score is not None and self.score > 0:
            pen = QPen(color, self.THICKNESS)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, 90 * 16, -round(360 * 16 * self.score / 100))
        painter.setFont(self._value_font)
        painter.setPen(QColor(Colors.TEXT) if self.score is not None else QColor(NEUTRAL_COLOR))
        text = str(self.score) if self.score is not None else "–"
        painter.drawText(rect.adjusted(0, -8, 0, -8), Qt.AlignmentFlag.AlignCenter, text)
        if self._caption:
            painter.setFont(self._caption_font)
            painter.setPen(QColor(Colors.TEXT_SECONDARY))
            painter.drawText(
                rect.adjusted(0, 34, 0, 34), Qt.AlignmentFlag.AlignCenter, self._caption
            )


class MetricBar(QWidget):
    """Metryka: nazwa, wartość w kolorze oceny i pasek progów (dobry / do poprawy / słaby)."""

    HEIGHT = 50

    def __init__(
        self,
        key: str,
        value: float | None,
        rating: Rating,
        display: str = "",
        note: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.spec = METRICS[key]
        self.value = value
        self.rating = rating
        self.display = display or format_metric(key, value)
        self.note = note
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._name_font = make_font(FontSize.SMALL, QFont.Weight.Medium)
        self._caption_font = make_font(FontSize.CAPTION)
        self._value_font = make_font(FontSize.BODY, QFont.Weight.DemiBold)
        good = format_metric(key, self.spec.good)
        poor = format_metric(key, self.spec.poor)
        self.setToolTip(
            f"{self.spec.name} ({self.spec.short}): {self.display} – {rating.label.lower()}.\n"
            f"Dobry ≤ {good}, słaby > {poor}.\n{self.spec.description}"
            + (f"\n{note}" if note else "")
        )
        self.setAccessibleName(f"{self.spec.short}: {self.display}, {rating.label}")

    def sizeHint(self) -> QSize:
        return QSize(420, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(240, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self.width())
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.setFont(self._name_font)
        painter.setPen(QColor(Colors.TEXT))
        painter.drawText(QRectF(0, 0, width * 0.6, 22), left, self.spec.short)
        name_width = painter.fontMetrics().horizontalAdvance(self.spec.short) + 8
        painter.setFont(self._caption_font)
        painter.setPen(QColor(Colors.TEXT_MUTED))
        caption = self.note or self.spec.name
        caption = painter.fontMetrics().elidedText(
            caption, Qt.TextElideMode.ElideRight, int(width * 0.62 - name_width)
        )
        painter.drawText(QRectF(name_width, 0, width * 0.62 - name_width, 22), left, caption)
        painter.setFont(self._value_font)
        painter.setPen(QColor(RATING_COLORS[self.rating]))
        painter.drawText(QRectF(width * 0.6, 0, width * 0.4, 22), right, self.display or "–")
        track = QRectF(0, 30, width, 8)
        painter.fillPath(rounded_path(track, 4), qcolor("#FFFFFF", 0.05))
        scale = max(self.spec.poor * 1.6, (self.value or 0) * 1.05, self.spec.poor + 1e-9)
        painter.save()
        painter.setClipPath(rounded_path(track, 4))
        for start, end, color in (
            (0.0, self.spec.good, Colors.SUCCESS),
            (self.spec.good, self.spec.poor, Colors.WARNING),
            (self.spec.poor, scale, Colors.DANGER),
        ):
            painter.fillRect(
                QRectF(
                    track.width() * start / scale,
                    track.top(),
                    track.width() * (end - start) / scale,
                    track.height(),
                ),
                qcolor(color, 0.35),
            )
        painter.restore()
        if self.value is not None:
            x = min(track.width() - 5, max(5.0, track.width() * self.value / scale))
            painter.setPen(QPen(QColor(Colors.BACKGROUND), 2))
            painter.setBrush(QColor(RATING_COLORS[self.rating]))
            painter.drawEllipse(QRectF(x - 6, track.center().y() - 6, 12, 12))


def _source_text(run: LabRun) -> str:
    parts = [f"Źródło: {run.source.label}", "dane laboratoryjne (symulacja)"]
    if run.lighthouse_version:
        parts.append(f"Lighthouse {run.lighthouse_version}")
    if run.fetched_at:
        parts.append(run.fetched_at.replace("T", " ")[:19])
    return " · ".join(parts)


class PerformancePanel(QWidget):
    """Wydajność jednej strony: przełącznik Mobile/Desktop i szczegóły wybranego trybu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.performance: PagePerformance | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        top = QHBoxLayout()
        self.mode_switch = SegmentedControl(small=True)
        for mode in FormFactor:
            self.mode_switch.add_segment(
                mode.value, mode.label, tooltip=f"Wyniki pomiaru w trybie {mode.label}"
            )
        self.mode_switch.changed.connect(self._fill)
        top.addWidget(self.mode_switch)
        top.addStretch(1)
        layout.addLayout(top)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        layout.addLayout(self.body)

    def set_performance(self, performance: PagePerformance | None) -> None:
        self.performance = performance
        modes = performance.modes if performance else ()
        for mode in FormFactor:
            self.mode_switch.button(mode.value).setVisible(mode in modes)
        self.mode_switch.setVisible(len(modes) > 1)
        first = modes[0].value if modes else FormFactor.MOBILE.value
        self.mode_switch.blockSignals(True)
        self.mode_switch.set_current(first)
        self.mode_switch.blockSignals(False)
        self._fill(first)

    def current_mode(self) -> FormFactor:
        return FormFactor(self.mode_switch.current() or FormFactor.MOBILE.value)

    def _fill(self, key: str) -> None:
        clear_layout(self.body)
        performance = self.performance
        if performance is None:
            return
        mode = FormFactor(key) if key else FormFactor.MOBILE
        if performance.tool_error:
            self._warning(performance.tool_error)
        run = performance.lab_run(mode) if mode in performance.modes else None
        if run is not None and not run.ok:
            self._warning(f"Pomiar {mode.label} nie powiódł się: {run.error}")
        if run is not None and run.ok:
            self._fill_lab(run)
        elif not performance.modes:
            self.body.addWidget(
                make_label("Lighthouse wyłączony w ustawieniach audytu.", "secondary", wrap=True)
            )
        self._fill_field(performance, mode)
        if run is not None and run.ok:
            self._fill_audits(run)
            self._fill_resources(run)
        elif performance.browser is not None:
            snapshot = performance.browser
            self.body.addWidget(
                SectionHeader(
                    "Zasoby (pomiar w przeglądarce)",
                    "Bez emulacji wolnego łącza – rozmiar zasobów z innych domen bywa nieznany",
                )
            )
            self.body.addWidget(
                InfoGrid(
                    [
                        ("Żądania", str(snapshot.request_count)),
                        ("Transfer (znany)", format_bytes(snapshot.transfer_bytes)),
                        ("Blokujące renderowanie", str(len(snapshot.render_blocking))),
                        ("Elementy DOM", str(snapshot.dom_elements)),
                    ],
                    columns=4,
                )
            )

    def _warning(self, text: str) -> None:
        label = make_label(f"⚠ {text}", "secondary", tone="warning", wrap=True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        self.body.addWidget(label)

    def _fill_lab(self, run: LabRun) -> None:
        row = QHBoxLayout()
        row.setSpacing(18)
        gauge = PerfGauge()
        gauge.set_score(run.score, run.form_factor.label)
        row.addWidget(gauge, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        rating = rate_score(run.score)
        texts.addWidget(
            make_label(
                f"Performance Score {run.form_factor.label}: {run.score}/100 – "
                f"{rating.label.lower()}",
                "card-title",
                wrap=True,
            )
        )
        texts.addWidget(plain_label(_source_text(run), "secondary"))
        texts.addWidget(plain_label(f"Warunki pomiaru: {run.conditions}", "caption"))
        texts.addWidget(
            plain_label(
                "Wynik laboratoryjny zależy od warunków pomiaru i może różnić się między "
                "uruchomieniami – nie jest to wynik rzeczywistych użytkowników.",
                "caption",
            )
        )
        for warning in run.warnings[:3]:
            texts.addWidget(plain_label(f"Ostrzeżenie Lighthouse: {warning}", "caption"))
        texts.addStretch(1)
        row.addLayout(texts, 1)
        self.body.addLayout(row)
        self.body.addWidget(
            SectionHeader(
                "Core Web Vitals (laboratorium)",
                "LCP i CLS z pomiaru; INP wymaga interakcji – w laboratorium zastępuje go TBT",
            )
        )
        for key in ("lcp", "cls", "tbt"):
            metric = run.metric(key)
            if metric is not None:
                note = "zastępczo dla INP (brak INP w laboratorium)" if key == "tbt" else ""
                self.body.addWidget(
                    MetricBar(key, metric.value, metric.rating, metric.display, note)
                )
        self.body.addWidget(
            plain_label(
                "INP: brak w pomiarze laboratoryjnym (Lighthouse bez interakcji użytkownika) – "
                "zobacz dane rzeczywistych użytkowników poniżej.",
                "caption",
            )
        )
        self.body.addWidget(SectionHeader("Pozostałe metryki", "FCP, Speed Index, TTI"))
        for key in LAB_METRICS:
            if key in CORE_WEB_VITALS or key == "tbt":
                continue
            metric = run.metric(key)
            if metric is not None:
                self.body.addWidget(MetricBar(key, metric.value, metric.rating, metric.display))
        extra = [
            ("Odpowiedź serwera", format_ms(run.server_response_ms)),
            ("Wykonywanie JavaScript", format_ms(run.js_execution_ms)),
            ("Praca wątku głównego", format_ms(run.main_thread_ms)),
            ("Elementy DOM", str(run.dom_elements) if run.dom_elements is not None else "–"),
        ]
        self.body.addWidget(InfoGrid(extra, columns=4))

    def _fill_field(self, performance: PagePerformance, mode: FormFactor) -> None:
        self.body.addWidget(
            SectionHeader(
                "Dane rzeczywistych użytkowników",
                "Chrome UX Report (CrUX) z PageSpeed Insights – 75. percentyl, ostatnie 28 dni",
            )
        )
        psi = performance.pagespeed.get(mode)
        if psi is None:
            self.body.addWidget(
                plain_label(
                    "PageSpeed Insights nie był używany w tym audycie – dane rzeczywistych "
                    "użytkowników są niedostępne (włącz PageSpeed w ustawieniach audytu).",
                    "secondary",
                )
            )
            return
        if psi.skipped or psi.error:
            self.body.addWidget(plain_label(psi.skipped or psi.error, "secondary"))
            return
        field = psi.field
        if field is None:
            self.body.addWidget(make_label(NO_FIELD_DATA, "secondary", tone="warning"))
            return
        self.body.addWidget(FieldDataView(field))

    def _fill_audits(self, run: LabRun) -> None:
        failed = [audit for audit in run.audits if audit.failed]
        failed.sort(key=lambda a: (-(a.savings_ms or 0), -(a.savings_bytes or 0), a.title))
        self.body.addWidget(
            SectionHeader(
                "Najważniejsze sugestie Lighthouse",
                "Szacowany zysk – to wskazówki, a nie osobne błędy krytyczne",
            )
        )
        if not failed:
            self.body.addWidget(
                make_label("Brak niezaliczonych sugestii.", "secondary", tone="positive")
            )
            return
        rows = []
        for audit in failed[:TOP_AUDITS]:
            savings = []
            if audit.savings_ms:
                savings.append(format_ms(audit.savings_ms))
            if audit.savings_bytes:
                savings.append(format_bytes(audit.savings_bytes))
            rows.append(
                TableRow(
                    cells=(audit.title, audit.display or "–", " · ".join(savings) or "–"),
                    tooltip=f"{audit.title}\n{audit.description}",
                )
            )
        table = DataTable(
            (TableColumn("Sugestia"), TableColumn("Wynik", 220), TableColumn("Szacowany zysk", 150))
        )
        table.set_rows(rows)
        self.body.addWidget(table)

    def _fill_resources(self, run: LabRun) -> None:
        self.body.addWidget(
            SectionHeader(
                "Podział transferu",
                f"Żądania: {run.request_count or 0} · transfer: {format_bytes(run.transfer_bytes)}",
            )
        )
        groups = [g for g in run.resource_groups if g.resource_type not in ("total",)]
        largest = max((g.transfer_bytes for g in groups), default=0) or 1
        for group in sorted(groups, key=lambda g: -g.transfer_bytes):
            if not group.requests:
                continue
            color = Colors.WARNING if group.resource_type == "third-party" else Colors.ACCENT_BLUE
            self.body.addWidget(
                BreakdownBar(
                    _RESOURCE_LABELS.get(group.resource_type, group.label),
                    [(group.transfer_bytes, color)],
                    f"{format_bytes(group.transfer_bytes)} · {group.requests} żąd.",
                    scale=largest,
                )
            )
        self.body.addWidget(SectionHeader("Największe zasoby", "Posortowane według transferu"))
        rows = [
            TableRow(
                cells=(
                    resource.url,
                    _RESOURCE_LABELS.get(resource.resource_type, resource.resource_type),
                    format_bytes(resource.transfer_bytes),
                    "tak" if resource.third_party else "nie",
                ),
                sort_keys=(
                    resource.url,
                    resource.resource_type,
                    resource.transfer_bytes or 0,
                    resource.third_party,
                ),
                tooltip=f"{resource.url}\n{resource.mime_type}",
            )
            for resource in run.resources[:TOP_RESOURCES]
        ]
        table = DataTable(
            (
                TableColumn("Adres", elide=Qt.TextElideMode.ElideMiddle, primary=True),
                TableColumn("Typ", 150),
                TableColumn("Transfer", 110),
                TableColumn("Zewnętrzny", 110),
            )
        )
        table.set_rows(rows)
        self.body.addWidget(table)
        if run.third_parties:
            parties = ", ".join(
                f"{party.entity} ({format_bytes(party.transfer_bytes)})"
                for party in run.third_parties[:6]
            )
            self.body.addWidget(plain_label(f"Dostawcy zewnętrzni: {parties}.", "caption"))


class FieldDataView(QWidget):
    """Metryki CrUX: 75. percentyl z oceną oraz rozkład ocen użytkowników."""

    def __init__(self, field: FieldData, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        scope = "dla tego adresu" if field.scope == "url" else "dla całej domeny (origin)"
        overall = field.overall.label.lower()
        layout.addWidget(
            plain_label(
                f"Ocena ogólna {scope}: {overall} · okres: {field.period} · źródło: {field.source}",
                "secondary",
            )
        )
        if field.origin_fallback:
            layout.addWidget(
                plain_label(
                    "Google nie ma wystarczających danych dla tego adresu – pokazano dane całej "
                    "domeny.",
                    "caption",
                )
            )
        for key in FIELD_METRICS:
            metric = field.metrics.get(key)
            if metric is None:
                continue
            layout.addWidget(
                MetricBar(key, metric.percentile, metric.rating, note="75. percentyl użytkowników")
            )
            shares = (metric.good_share, metric.needs_improvement_share, metric.poor_share)
            if all(share is not None for share in shares):
                good, needs, poor = (round((share or 0) * 100) for share in shares)
                layout.addWidget(
                    BreakdownBar(
                        f"Rozkład {METRICS[key].short}",
                        [(good, Colors.SUCCESS), (needs, Colors.WARNING), (poor, Colors.DANGER)],
                        f"{good}% · {needs}% · {poor}%",
                        scale=max(1, good + needs + poor),
                    )
                )
        layout.addWidget(
            Legend(
                [
                    ("dobry", Colors.SUCCESS),
                    ("do poprawy", Colors.WARNING),
                    ("słaby", Colors.DANGER),
                ]
            )
        )


class ModeScores(QWidget):
    """Wskaźniki obu trybów obok siebie (np. w podsumowaniu strony)."""

    def __init__(self, performance: PagePerformance, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for mode in performance.modes:
            gauge = PerfGauge(96)
            gauge.set_score(performance.score(mode), mode.label)
            row.addWidget(gauge)
        row.addStretch(1)


def score_text(score: int | None) -> str:
    return f"{score}" if score is not None else "–"


def score_color(score: int | None) -> str | None:
    return RATING_COLORS[rate_score(score)] if score is not None else None


class SitePerformancePanel(QWidget):
    """Wydajność witryny: osobno dla Mobile i Desktop – średnia, mediana, najlepsza i najgorsza
    strona, LCP/CLS/INP, liczba stron według ocen i tabela zmierzonych stron."""

    open_url = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._site_performance: SitePerformance | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.notes = QVBoxLayout()
        self.notes.setSpacing(4)
        layout.addLayout(self.notes)
        top = QHBoxLayout()
        self.mode_switch = SegmentedControl(small=True)
        for mode in FormFactor:
            self.mode_switch.add_segment(mode.value, mode.label)
        self.mode_switch.changed.connect(self._fill_mode)
        top.addWidget(self.mode_switch)
        top.addStretch(1)
        layout.addLayout(top)
        self.stats = {
            key: MiniStat(label, tooltip)
            for key, label, tooltip in (
                ("average", "Średni wynik", "Średni Performance Score zmierzonych stron"),
                ("median", "Mediana", "Mediana Performance Score"),
                ("best", "Najlepsza", "Najwyższy wynik"),
                ("worst", "Najgorsza", "Najniższy wynik"),
                ("lcp", "Średni LCP", "Laboratoryjny LCP (średnia)"),
                ("cls", "Średni CLS", "Laboratoryjny CLS (średnia)"),
                ("inp", "Średni INP", "Tylko z danych rzeczywistych użytkowników (PageSpeed)"),
                ("lcp_good", "Dobry LCP", "Strony z LCP ≤ 2,5 s (próg Core Web Vitals)"),
                ("lcp_ni", "LCP do poprawy", "Strony z LCP 2,5–4 s"),
                ("poor", "Słaby wynik", "Strony z Performance Score < 50"),
            )
        }
        self.grid = TileGrid(list(self.stats.values()))
        self.grid.set_columns(5)
        layout.addWidget(self.grid)
        self.extremes = make_label("", "caption", wrap=True)
        self.extremes.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.extremes)
        self.distribution = QVBoxLayout()
        layout.addLayout(self.distribution)
        layout.addWidget(
            SectionHeader("Zmierzone strony", "Dwuklik otwiera szczegóły strony (sekcja Wydajność)")
        )
        self.table = DataTable(
            (
                TableColumn("Adres", elide=Qt.TextElideMode.ElideMiddle, primary=True),
                TableColumn("Mobile", 84),
                TableColumn("Desktop", 84),
                TableColumn("LCP", 90),
                TableColumn("CLS", 80),
                TableColumn("TBT", 90),
                TableColumn("Dlaczego wybrana", 230),
            )
        )
        self.table.activated_payload.connect(self._emit)
        layout.addWidget(self.table)

    def set_columns(self, columns: int) -> None:
        self.grid.set_columns(columns)

    def set_site_performance(self, performance: SitePerformance | None) -> None:
        self._site_performance = performance
        clear_layout(self.notes)
        if performance is None:
            return
        texts = []
        if performance.tool_error:
            texts.append(("warning", performance.tool_error))
        if performance.selection is not None and performance.selection.note:
            texts.append(("", performance.selection.note))
        if performance.tools and not performance.tool_error:
            texts.append(("", f"Narzędzia: {performance.tools}."))
        if performance.pagespeed_note:
            texts.append(("", performance.pagespeed_note))
        for tone, text in texts:
            label = make_label(
                ("⚠ " if tone else "") + text, "caption", tone=tone or None, wrap=True
            )
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.notes.addWidget(label)
        for mode in FormFactor:
            self.mode_switch.button(mode.value).setVisible(mode in performance.modes)
        self.mode_switch.setVisible(len(performance.modes) > 1)
        first = performance.modes[0].value if performance.modes else FormFactor.MOBILE.value
        self.mode_switch.blockSignals(True)
        self.mode_switch.set_current(first)
        self.mode_switch.blockSignals(False)
        self._fill_mode(first)
        self._fill_table(performance)

    def _fill_mode(self, key: str) -> None:
        performance = self._site_performance
        if performance is None or not key:
            return
        summary = performance.summaries.get(FormFactor(key))
        clear_layout(self.distribution)
        if summary is None:
            return

        def number(value: float | None, fmt: str = "{:.0f}") -> str:
            return fmt.format(value) if value is not None else "–"

        values = {
            "average": (
                number(summary.average_score),
                rate_score(
                    round(summary.average_score) if summary.average_score is not None else None
                ),
            ),
            "median": (
                number(summary.median_score),
                rate_score(
                    round(summary.median_score) if summary.median_score is not None else None
                ),
            ),
            "best": (
                str(summary.best[1]) if summary.best else "–",
                rate_score(summary.best[1] if summary.best else None),
            ),
            "worst": (
                str(summary.worst[1]) if summary.worst else "–",
                rate_score(summary.worst[1] if summary.worst else None),
            ),
            "lcp": (format_ms(summary.average_lcp_ms), METRICS["lcp"].rate(summary.average_lcp_ms)),
            "cls": (
                format_metric("cls", summary.average_cls),
                METRICS["cls"].rate(summary.average_cls),
            ),
            "inp": (
                format_ms(summary.average_inp_ms) if summary.inp_pages else "brak danych",
                METRICS["inp"].rate(summary.average_inp_ms),
            ),
            "lcp_good": (
                str(summary.lcp_good),
                Rating.GOOD if summary.lcp_good else Rating.UNKNOWN,
            ),
            "lcp_ni": (
                str(summary.lcp_needs_improvement),
                Rating.NEEDS_IMPROVEMENT if summary.lcp_needs_improvement else Rating.UNKNOWN,
            ),
            "poor": (
                str(summary.score_poor),
                Rating.POOR if summary.score_poor else Rating.UNKNOWN,
            ),
        }
        tones = {
            Rating.GOOD: "positive",
            Rating.NEEDS_IMPROVEMENT: "warning",
            Rating.POOR: "negative",
            Rating.UNKNOWN: "",
        }
        for stat_key, (text, rating) in values.items():
            self.stats[stat_key].set_value(text, tone=tones[rating])
        extremes = []
        if summary.best:
            extremes.append(f"Najlepsza: {summary.best[0]} ({summary.best[1]})")
        if summary.worst:
            extremes.append(f"najgorsza: {summary.worst[0]} ({summary.worst[1]})")
        if summary.failed:
            extremes.append(f"nieudane pomiary: {summary.failed}")
        extremes.append(
            f"LCP: dobry {summary.lcp_good}, do poprawy {summary.lcp_needs_improvement}, "
            f"słaby {summary.lcp_poor}"
        )
        self.extremes.setText(" · ".join(extremes) + ".")
        total = summary.score_good + summary.score_needs_improvement + summary.score_poor
        self.distribution.addWidget(
            BreakdownBar(
                f"Wyniki {FormFactor(key).label}",
                [
                    (summary.score_good, Colors.SUCCESS),
                    (summary.score_needs_improvement, Colors.WARNING),
                    (summary.score_poor, Colors.DANGER),
                ],
                f"{summary.score_good} · {summary.score_needs_improvement} · {summary.score_poor}",
                scale=max(1, total),
            )
        )
        self.distribution.addWidget(
            Legend([("≥ 90", Colors.SUCCESS), ("50–89", Colors.WARNING), ("< 50", Colors.DANGER)])
        )

    def _fill_table(self, performance: SitePerformance) -> None:
        rows = []
        for page in performance.pages:
            mobile = page.score(FormFactor.MOBILE)
            desktop = page.score(FormFactor.DESKTOP)
            first = page.modes[0] if page.modes else FormFactor.MOBILE
            run = page.lab_run(first)
            ok = run is not None and run.ok
            lcp = run.value("lcp") if ok and run else None
            cls = run.value("cls") if ok and run else None
            tbt = run.value("tbt") if ok and run else None
            rows.append(
                TableRow(
                    cells=(
                        page.url,
                        score_text(mobile),
                        score_text(desktop),
                        format_ms(lcp),
                        format_metric("cls", cls),
                        format_ms(tbt),
                        page.selected_by or "–",
                    ),
                    sort_keys=(
                        page.url,
                        mobile or -1,
                        desktop or -1,
                        lcp or 0,
                        cls or 0,
                        tbt or 0,
                        page.selected_by,
                    ),
                    colors=(
                        None,
                        score_color(mobile),
                        score_color(desktop),
                        RATING_COLORS[METRICS["lcp"].rate(lcp)] if lcp is not None else None,
                        RATING_COLORS[METRICS["cls"].rate(cls)] if cls is not None else None,
                        None,
                        None,
                    ),
                    tooltip=f"{page.url}\nLCP, CLS i TBT z pomiaru {first.label}.",
                    payload=page.url,
                )
            )
        self.table.set_rows(rows)

    def _emit(self, payload: object) -> None:
        if isinstance(payload, str):
            self.open_url.emit(payload)
