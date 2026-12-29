"""Raporty (Etapy 16–19): wybór źródła i typu raportu, ustawienia, podgląd, eksport HTML i PDF.

Widok niczego nie liczy ani nie renderuje sam – zlecenia trafiają do ``ReportRunner`` (wątek
roboczy), a wykresy w aplikacji to te same SVG z ``ReportDocument``, które trafiają do raportu.
Typ raportu: pełny raport techniczny albo raport sprzedażowy (Etap 19) – ten drugi ma własne,
opcjonalne dane sekcji „Następny krok” (firma, e-mail, telefon, WWW, krótkie CTA).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.comparison import ComparisonResult
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.history.models import SnapshotSummary
from audyt_stron.core.models import AuditKind
from audyt_stron.core.reporting import (
    ReportError,
    ReportLogo,
    ReportSettings,
    ReportSource,
    ReportType,
    SalesContact,
    SourceKind,
    pdf_problem,
    report_file_name,
)
from audyt_stron.ui.formatting import format_full_datetime, format_number
from audyt_stron.ui.report_runner import ReportAction, ReportJob, ReportJobResult, ReportRunner
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import GlowLineEdit
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.report import ReportPreviewDialog, SvgChart
from audyt_stron.ui.widgets.surfaces import Card, SectionHeader

#: Wykresy w aplikacji: pełny raport – priorytety i ważność; sprzedażowy – priorytety i (dla
#: porównania) BEFORE / AFTER. Pierwszy wiersz: wynik ogólny i kategorie.
CHART_KEYS = ("overall", "categories", "priorities", "severity", "comparison-scores")
TECHNICAL_CHARTS = ("overall", "categories", "priorities", "severity")
SALES_CHARTS = ("overall", "categories", "priorities", "comparison-scores")
MAX_TEXT = 120
MAX_CTA = 300


def _describe(item: SnapshotSummary) -> str:
    score = f"{item.overall_score}/100" if item.overall_score is not None else "brak wyniku"
    kind = AuditKind(item.audit_kind).label if item.audit_kind in ("url", "html", "site") else ""
    name = item.site_name or item.target
    return f"{name} · {format_full_datetime(item.finished_at)} · {score} · {kind}"


def _size(value: int) -> str:
    return f"{format_number(round(value / 1024))} KB" if value >= 1024 else f"{value} B"


class ReportsView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.runner = ReportRunner(context.history, self)
        self.runner.started.connect(self._on_started)
        self.runner.stage.connect(self._on_stage)
        self.runner.finished.connect(self._on_finished)
        self.runner.failed.connect(self._on_failed)
        self.runner.cancelled.connect(self._on_cancelled)
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        self.directory = Path(documents) if documents else Path.home()
        self.logo: ReportLogo | None = None
        self.comparison: ComparisonResult | None = None
        self.last_path: Path | None = None
        self.preview_dialog: ReportPreviewDialog | None = None
        self.last_result: ReportJobResult | None = None
        self._pending: ReportJob | None = None
        self._summaries: dict[str, SnapshotSummary] = {}
        self._pdf_problem = pdf_problem()

        self._build_source_card()
        self._build_settings_card()
        self._build_actions_card()
        self._build_charts_card()
        self.content.addStretch(1)
        self.refresh()

    # --- budowa widoku -------------------------------------------------------------------------

    @staticmethod
    def _field(label: str, widget: QWidget) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(make_label(label, "caption"))
        layout.addWidget(widget)
        return host

    @staticmethod
    def _combo() -> QComboBox:
        combo = QComboBox()
        combo.setMinimumWidth(0)
        # Długie opisy audytów nie mogą poszerzać widoku – pełny tekst jest w podpowiedzi.
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        return combo

    def _build_source_card(self) -> None:
        card = Card(padding=20, spacing=12)
        card.body.addWidget(
            SectionHeader(
                "Źródło raportu",
                "Bieżący audyt, zapisany audyt z historii albo porównanie BEFORE / AFTER",
            )
        )
        self.source = SegmentedControl(small=True)
        self.source.add_segment("current", "Bieżący audyt", icon="new-audit")
        self.source.add_segment("history", "Z historii", icon="history")
        self.source.add_segment("comparison", "Porównanie", icon="compare")
        card.body.addWidget(self.source)
        self.current_label = make_label("", "secondary", wrap=True)
        self.current_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        card.body.addWidget(self.current_label)
        self.history_combo = self._combo()
        self.history_box = self._field("Audyt z historii", self.history_combo)
        card.body.addWidget(self.history_box)
        self.before_combo = self._combo()
        self.after_combo = self._combo()
        self.compare_box = QWidget()
        compare = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.compare_box)
        compare.setContentsMargins(0, 0, 0, 0)
        compare.setSpacing(10)
        compare.addWidget(self._field("BEFORE", self.before_combo), 1)
        compare.addWidget(self._field("AFTER", self.after_combo), 1)
        self.compare_layout = compare
        card.body.addWidget(self.compare_box)
        self.comparison_note = make_label("", "caption", wrap=True)
        card.body.addWidget(self.comparison_note)
        self.content.addWidget(card)
        self.source.changed.connect(self._source_changed)
        self.history_combo.currentIndexChanged.connect(self._selection_changed)
        self.before_combo.currentIndexChanged.connect(self._selection_changed)
        self.after_combo.currentIndexChanged.connect(self._selection_changed)

    def _build_settings_card(self) -> None:
        card = Card(padding=20, spacing=12)
        card.body.addWidget(
            SectionHeader(
                "Ustawienia raportu", "Typ raportu, dane na okładce i zakres pokazywanych treści"
            )
        )
        self.report_type = SegmentedControl(small=True)
        self.report_type.add_segment(
            ReportType.TECHNICAL.value,
            ReportType.TECHNICAL.label,
            icon="list",
            tooltip="Wszystkie problemy, podstrony, pomiary i szczegóły techniczne",
        )
        self.report_type.add_segment(
            ReportType.SALES.value,
            ReportType.SALES.label,
            icon="reports",
            tooltip="Krótki raport dla potencjalnego klienta: najważniejsze problemy, wpływ "
            "biznesowy, szanse poprawy, Quick Wins i plan działań",
        )
        self.report_type.set_current(ReportType.TECHNICAL.value)
        card.body.addWidget(self._field("Typ raportu", self.report_type))
        self.type_note = make_label("", "caption", wrap=True)
        self.type_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        card.body.addWidget(self.type_note)
        self.client = GlowLineEdit()
        self.project = GlowLineEdit()
        self.author = GlowLineEdit()
        for edit, placeholder in (
            (self.client, "np. Firma Kowalski sp. z o.o."),
            (self.project, "np. Audyt przed relaunchem"),
            (self.author, "Imię i nazwisko"),
        ):
            edit.setPlaceholderText(placeholder)
            edit.setMaxLength(MAX_TEXT)
        self.fields = QGridLayout()
        self.fields.setHorizontalSpacing(12)
        self.fields.setVerticalSpacing(10)
        self.field_widgets = [
            self._field("Nazwa klienta", self.client),
            self._field("Nazwa projektu", self.project),
            self._field("Autor raportu", self.author),
        ]
        card.body.addLayout(self.fields)
        logo_row = QHBoxLayout()
        logo_row.setSpacing(10)
        self.logo_button = Button("Wybierz logo…", icon="upload")
        self.logo_label = make_label("Bez logo (opcjonalne: PNG, JPEG, GIF, WebP)", "secondary")
        self.logo_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.logo_clear = Button("Usuń logo", variant="ghost", icon="x")
        self.logo_clear.hide()
        self.logo_button.clicked.connect(lambda _checked=False: self.choose_logo())
        self.logo_clear.clicked.connect(lambda _checked=False: self.clear_logo())
        logo_row.addWidget(self.logo_button)
        logo_row.addWidget(self.logo_label, 1)
        logo_row.addWidget(self.logo_clear)
        card.body.addLayout(logo_row)
        self.show_manual = QCheckBox("Pokaż ręczną weryfikację")
        self.show_manual.setChecked(True)
        self.show_urls = QCheckBox("Pokaż pełną listę URL")
        self.show_technical = QCheckBox("Pokaż szczegóły techniczne")
        self.show_technical.setToolTip("Fragmenty kodu, selektory, wiersze i identyfikatory reguł")
        self.show_technical.setChecked(True)
        self.technical_options = QWidget()
        self.checks = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.technical_options)
        self.checks.setContentsMargins(0, 0, 0, 0)
        self.checks.setSpacing(18)
        for check in (self.show_manual, self.show_urls, self.show_technical):
            self.checks.addWidget(check)
        self.checks.addStretch(1)
        card.body.addWidget(self.technical_options)
        self.include_ai = QCheckBox("Dołącz zapisaną interpretację AI")
        self.include_ai.setToolTip(
            "Osobna, oznaczona sekcja z analizą AI zapisaną przy audycie (jeśli istnieje). "
            "Eksport nigdy nie generuje nowej analizy."
        )
        self.include_ai.setChecked(True)
        card.body.addWidget(self.include_ai)
        self._build_sales_fields(card)
        self.content.addWidget(card)
        self._arrange_fields(3)
        self._arrange_sales_fields(3)
        self.report_type.changed.connect(self._type_changed)
        self._update_type_widgets()

    def _build_sales_fields(self, card: Card) -> None:
        """Opcjonalna sekcja „Następny krok” raportu sprzedażowego (bez ofert i cennika)."""
        self.sales_box = QWidget()
        layout = QVBoxLayout(self.sales_box)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)
        hint = make_label(
            "Sekcja „Następny krok” (opcjonalna) – pojawi się w raporcie, gdy wypełnisz choć "
            "jedno pole. Autor raportu jest pokazywany jako osoba kontaktowa.",
            "caption",
            wrap=True,
        )
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(hint)
        self.company = GlowLineEdit()
        self.email = GlowLineEdit()
        self.phone = GlowLineEdit()
        self.website = GlowLineEdit()
        self.cta = GlowLineEdit()
        for edit, placeholder, limit in (
            (self.company, "np. Studio Projektowe Granat", MAX_TEXT),
            (self.email, "np. kontakt@example.com", MAX_TEXT),
            (self.phone, "np. +48 600 700 800", 40),
            (self.website, "np. example.com", MAX_TEXT),
            (self.cta, "np. Umówmy krótką rozmowę o wynikach audytu", MAX_CTA),
        ):
            edit.setPlaceholderText(placeholder)
            edit.setMaxLength(limit)
        self.sales_fields = QGridLayout()
        self.sales_fields.setHorizontalSpacing(12)
        self.sales_fields.setVerticalSpacing(10)
        self.sales_field_widgets = [
            self._field("Firma wykonawcy", self.company),
            self._field("E-mail kontaktowy", self.email),
            self._field("Telefon", self.phone),
            self._field("Strona WWW", self.website),
            self._field("Krótki tekst CTA", self.cta),
        ]
        layout.addLayout(self.sales_fields)
        card.body.addWidget(self.sales_box)

    def _build_actions_card(self) -> None:
        card = Card(padding=20, spacing=12)
        card.body.addWidget(
            SectionHeader(
                "Podgląd i eksport",
                "Raport powstaje z zapisanych danych – bez ponownego audytu i pomiarów",
            )
        )
        self.preview_button = Button("Podgląd raportu", variant="primary", icon="reports")
        self.html_button = Button("Eksport HTML", icon="download")
        self.pdf_button = Button("Eksport PDF", icon="download")
        self.cancel_button = Button("Anuluj", variant="ghost", icon="stop")
        self.cancel_button.hide()
        self.preview_button.clicked.connect(lambda _checked=False: self.preview())
        self.html_button.clicked.connect(lambda _checked=False: self.export_html())
        self.pdf_button.clicked.connect(lambda _checked=False: self.export_pdf())
        self.cancel_button.clicked.connect(lambda _checked=False: self.cancel())
        self.buttons = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.buttons.setSpacing(10)
        for button in (self.preview_button, self.html_button, self.pdf_button):
            self.buttons.addWidget(button)
        self.buttons.addStretch(1)
        self.buttons.addWidget(self.cancel_button)
        card.body.addLayout(self.buttons)
        if self._pdf_problem:
            for button in (self.preview_button, self.pdf_button):
                button.setEnabled(False)
                button.setToolTip(self._pdf_problem)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        card.body.addWidget(self.progress)
        self.status = make_label(self._pdf_problem or "", "secondary", wrap=True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(self.status)
        result_row = QHBoxLayout()
        result_row.setSpacing(10)
        self.open_file = Button("Otwórz plik", icon="reports")
        self.open_folder = Button("Pokaż w folderze", icon="folder")
        self.open_file.clicked.connect(lambda _checked=False: self._open_last(folder=False))
        self.open_folder.clicked.connect(lambda _checked=False: self._open_last(folder=True))
        result_row.addWidget(self.open_file)
        result_row.addWidget(self.open_folder)
        result_row.addStretch(1)
        self.open_file.hide()
        self.open_folder.hide()
        card.body.addLayout(result_row)
        self.content.addWidget(card)

    def _build_charts_card(self) -> None:
        card = Card(padding=20, spacing=12)
        card.body.addWidget(
            SectionHeader("Wykresy raportu", "Te same wykresy SVG trafiają do raportu HTML i PDF")
        )
        self.charts_empty = make_label(
            "Wybierz źródło raportu – wykresy pojawią się tutaj.", "secondary", wrap=True
        )
        card.body.addWidget(self.charts_empty)
        # Dwa wiersze: wynik ogólny (1/3) + kategorie (2/3), potem priorytety i ważność (1/2).
        self.chart_rows = [
            QBoxLayout(QBoxLayout.Direction.LeftToRight),
            QBoxLayout(QBoxLayout.Direction.LeftToRight),
        ]
        self.chart_titles: dict[str, QLabel] = {}
        self.charts: dict[str, SvgChart] = {}
        self.chart_boxes: list[QWidget] = []
        for key in CHART_KEYS:
            box = QWidget()
            layout = QVBoxLayout(box)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            title = make_label("", "card-subtitle")
            chart = SvgChart(max_width=250 if key == "overall" else 0)
            layout.addWidget(title)
            layout.addWidget(chart)
            box.hide()
            self.chart_titles[key] = title
            self.charts[key] = chart
            self.chart_boxes.append(box)
        stretches = (1, 2, 1, 1, 2)
        rows = (0, 0, 1, 1, 1)
        for index, box in enumerate(self.chart_boxes):
            row = self.chart_rows[rows[index]]
            row.setSpacing(18)
            row.addWidget(box, stretches[index], Qt.AlignmentFlag.AlignTop)
        for row in self.chart_rows:
            card.body.addLayout(row)
        self.content.addWidget(card)

    # --- układ responsywny -----------------------------------------------------------------------

    def _arrange_fields(self, columns: int) -> None:
        for widget in self.field_widgets:
            self.fields.removeWidget(widget)
        for index, widget in enumerate(self.field_widgets):
            self.fields.addWidget(widget, index // columns, index % columns)

    def _arrange_sales_fields(self, columns: int) -> None:
        """Szeroko: firma, e-mail, telefon / WWW i CTA (na dwie kolumny); wąsko: jedna kolumna."""
        for widget in self.sales_field_widgets:
            self.sales_fields.removeWidget(widget)
        for column in range(3):
            self.sales_fields.setColumnStretch(column, 1 if columns == 3 or column == 0 else 0)
        if columns == 3:
            for index, widget in enumerate(self.sales_field_widgets[:4]):
                self.sales_fields.addWidget(widget, index // 3, index % 3)
            self.sales_fields.addWidget(self.sales_field_widgets[4], 1, 1, 1, 2)
            return
        for index, widget in enumerate(self.sales_field_widgets):
            self.sales_fields.addWidget(widget, index, 0)

    def on_content_width_changed(self, width: int) -> None:
        wide = width >= 760
        self._arrange_fields(3 if wide else 1)
        self._arrange_sales_fields(3 if wide else 1)
        for row in self.chart_rows:
            row.setDirection(
                QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
            )
        horizontal = QBoxLayout.Direction.LeftToRight
        vertical = QBoxLayout.Direction.TopToBottom
        inner = width - 2 * 20  # wewnętrzny margines kart
        # Układ poziomy tylko wtedy, gdy elementy faktycznie się mieszczą (czcionka, skalowanie).
        buttons = (self.preview_button, self.html_button, self.pdf_button, self.cancel_button)
        needed = sum(button.sizeHint().width() for button in buttons) + 4 * 10
        self.buttons.setDirection(horizontal if needed <= inner else vertical)
        checks = (self.show_manual, self.show_urls, self.show_technical)
        needed = sum(check.sizeHint().width() for check in checks) + 3 * 18
        self.checks.setDirection(horizontal if needed <= inner else vertical)
        self.compare_layout.setDirection(horizontal if width >= 560 else vertical)
        for control in (self.source, self.report_type):
            control.set_vertical(False)
            control.set_icons_visible(True)
            control.set_icons_visible(control.sizeHint().width() <= inner)
            control.set_vertical(control.sizeHint().width() > inner)

    # --- źródło raportu --------------------------------------------------------------------------

    def create_header_actions(self) -> list[QWidget]:
        history = Button("Historia", icon="history")
        history.clicked.connect(lambda _checked=False: self.context.navigate("history"))
        return [history]

    def activate(self, **params: object) -> None:
        self.refresh()
        source = params.get("source")
        comparison = params.get("comparison")
        if isinstance(comparison, ComparisonResult):
            self.comparison = comparison
        audit_id = params.get("audit_id")
        if source == "history" and isinstance(audit_id, str):
            self._select(self.history_combo, audit_id)
            self.source.set_current("history")
        elif source == "comparison":
            before, after = params.get("before_id"), params.get("after_id")
            if isinstance(before, str) and isinstance(after, str):
                self._select(self.before_combo, before)
                self._select(self.after_combo, after)
            self.source.set_current("comparison")
        elif source == "current" or not self.source.current():
            self.source.set_current("current" if self._current() is not None else "history")
        self._update_source_widgets()
        self.request_document()

    def refresh(self) -> None:
        rows: tuple[SnapshotSummary, ...] = ()
        if self.context.history is not None:
            try:
                rows = tuple(item for item in self.context.history.list() if not item.corrupt)
            except HistoryError as error:
                self.context.notify(str(error), "error")
        self._summaries = {item.audit_id: item for item in rows}
        for combo in (self.history_combo, self.before_combo, self.after_combo):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for item in rows:
                combo.addItem(_describe(item), item.audit_id)
                combo.setItemData(combo.count() - 1, _describe(item), Qt.ItemDataRole.ToolTipRole)
            if combo.count() == 0:
                combo.addItem("Brak zapisanych audytów", "")
            index = combo.findData(current)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        if self.before_combo.currentData() == self.after_combo.currentData():
            self._default_pair(rows)
        if not self.source.current():
            self.source.set_current("current" if self._current() is not None else "history")
        self._update_source_widgets()

    def _default_pair(self, rows: tuple[SnapshotSummary, ...]) -> None:
        if not rows:
            return
        after = rows[0]
        before = next(
            (
                item
                for item in rows[1:]
                if item.group_key == after.group_key and item.audit_kind == after.audit_kind
            ),
            rows[1] if len(rows) > 1 else None,
        )
        self._select(self.after_combo, after.audit_id)
        if before is not None:
            self._select(self.before_combo, before.audit_id)

    @staticmethod
    def _select(combo: QComboBox, audit_id: str) -> None:
        index = combo.findData(audit_id)
        if index >= 0:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

    def _current(self) -> ReportSource | None:
        source = self.context.current_report()
        return source if isinstance(source, ReportSource) else None

    def _source_changed(self, _key: str) -> None:
        self._update_source_widgets()
        self.request_document()

    # --- typ raportu ---------------------------------------------------------------------------

    def current_type(self) -> ReportType:
        return ReportType(self.report_type.current() or ReportType.TECHNICAL.value)

    def _type_changed(self, _key: str) -> None:
        self._update_type_widgets()
        self.request_document()  # wykresy zależą od typu raportu (ułamek sekundy)

    def _update_type_widgets(self) -> None:
        sales = self.current_type() is ReportType.SALES
        self.technical_options.setVisible(not sales)
        self.sales_box.setVisible(sales)
        self.type_note.setText(
            "Krótki raport (zwykle 3–8 stron PDF) dla potencjalnego klienta: wynik, najważniejsze "
            "problemy z wpływem biznesowym, szanse poprawy, Quick Wins i plan działań – bez "
            "szczegółów technicznych. Powstaje z tych samych zapisanych danych."
            if sales
            else "Wszystkie problemy, podstrony, pomiary Performance, dostępność, UX, metodologia "
            "i szczegóły techniczne."
        )

    def _selection_changed(self, _index: int) -> None:
        self._update_source_widgets()
        self.request_document()

    def _update_source_widgets(self) -> None:
        kind = self.source.current()
        current = self._current()
        self.current_label.setVisible(kind == "current")
        self.history_box.setVisible(kind == "history")
        self.compare_box.setVisible(kind == "comparison")
        if current is not None and current.snapshot is not None:
            snapshot = current.snapshot
            score = (
                f"{snapshot.overall_score}/100" if snapshot.overall_score is not None else "brak"
            )
            partial = (
                " · audyt przerwany (wynik częściowy)"
                if snapshot.status.value != "completed"
                else ""
            )
            self.current_label.setText(
                f"{snapshot.site_name or snapshot.target} · "
                f"{format_full_datetime(snapshot.finished_at)} · wynik {score}{partial}"
            )
        else:
            self.current_label.setText(
                "Brak ukończonego audytu w tej sesji – uruchom audyt albo wybierz audyt z historii."
            )
        note = ""
        if kind == "comparison":
            before, after = self.before_combo.currentData(), self.after_combo.currentData()
            if before and before == after:
                note = "Wybierz dwa różne audyty."
            elif self._matching_comparison() is not None:
                note = "Użyty zostanie gotowy wynik z sekcji Porównania."
            else:
                note = (
                    "Porównanie zostanie wyliczone z zapisanych snapshotów (bez nowych pomiarów)."
                )
        self.comparison_note.setText(note)
        self.comparison_note.setVisible(bool(note))

    def _matching_comparison(self) -> ComparisonResult | None:
        comparison = self.comparison
        if (
            comparison is not None
            and comparison.before.audit_id == self.before_combo.currentData()
            and comparison.after.audit_id == self.after_combo.currentData()
        ):
            return comparison
        return None

    def report_source(self) -> ReportSource | None:
        kind = self.source.current()
        if kind == "current":
            return self._current()
        if kind == "history":
            audit_id = self.history_combo.currentData()
            if not audit_id:
                return None
            return ReportSource(SourceKind.HISTORY, audit_id=str(audit_id))
        before, after = self.before_combo.currentData(), self.after_combo.currentData()
        if not before or not after or before == after:
            return None
        return ReportSource(
            SourceKind.COMPARISON,
            before_id=str(before),
            after_id=str(after),
            comparison=self._matching_comparison(),
        )

    def report_settings(self) -> ReportSettings:
        report_type = self.current_type()
        contact = SalesContact()
        if report_type is ReportType.SALES:
            contact = SalesContact(
                company_name=self.company.text().strip(),
                email=self.email.text().strip(),
                phone=self.phone.text().strip(),
                website=self.website.text().strip(),
                cta_text=self.cta.text().strip(),
            )
        return ReportSettings(
            client_name=self.client.text().strip(),
            project_name=self.project.text().strip(),
            author=self.author.text().strip(),
            logo=self.logo,
            show_manual_review=self.show_manual.isChecked(),
            show_all_urls=self.show_urls.isChecked(),
            show_technical_details=self.show_technical.isChecked(),
            report_type=report_type,
            contact=contact,
            include_ai=self.include_ai.isChecked(),
        )

    # --- logo ----------------------------------------------------------------------------------

    def choose_logo(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self, "Wybierz logo", str(self.directory), "Obrazy (*.png *.jpg *.jpeg *.gif *.webp)"
        )
        if selected:
            self.set_logo(Path(selected))

    def set_logo(self, path: Path) -> bool:
        try:
            self.logo = ReportLogo.from_bytes(path.read_bytes())
        except (OSError, ReportError) as error:
            message = str(error) if isinstance(error, ReportError) else "Nie można odczytać pliku."
            self.context.notify(message, "error")
            return False
        self.logo_label.setText(f"{path.name} · {_size(len(self.logo.data))}")
        self.logo_clear.show()
        return True

    def clear_logo(self) -> None:
        self.logo = None
        self.logo_label.setText("Bez logo (opcjonalne: PNG, JPEG, GIF, WebP)")
        self.logo_clear.hide()

    # --- zlecenia ------------------------------------------------------------------------------

    def _file_name(self, extension: str) -> str:
        kind = self.source.current()
        current = self._current()
        sales = self.current_type() is ReportType.SALES
        if kind == "current" and current is not None and current.snapshot is not None:
            snapshot = current.snapshot
            return report_file_name(
                snapshot.site_name or snapshot.target, snapshot.finished_at, extension, sales=sales
            )
        audit_id = (
            self.after_combo.currentData()
            if kind == "comparison"
            else self.history_combo.currentData()
        )
        summary = self._summaries.get(str(audit_id or ""))
        if summary is None:
            return f"raport-sprzedazowy.{extension}" if sales else f"raport.{extension}"
        return report_file_name(
            summary.site_name or summary.target,
            summary.finished_at,
            extension,
            comparison=kind == "comparison",
            sales=sales,
        )

    def _submit(self, action: ReportAction, path: Path | None = None) -> None:
        source = self.report_source()
        if source is None:
            self.context.notify("Wybierz audyt albo dwa różne audyty do porównania.", "warning")
            return
        job = ReportJob(action, source, self.report_settings(), path)
        if self.runner.busy:
            current = self.runner.job
            if current is not None and current.action is ReportAction.DOCUMENT:
                self._pending = job  # wykresy kończą się w ułamku sekundy – zlecenie poczeka
                return
            self.context.notify("Trwa generowanie raportu – poczekaj albo je anuluj.", "warning")
            return
        self.runner.start(job)

    def request_document(self) -> None:
        source = self.report_source()
        if source is None:
            self._show_charts(None)
            return
        job = ReportJob(ReportAction.DOCUMENT, source, self.report_settings())
        if self.runner.busy:
            if self._pending is None:
                self._pending = job
            return
        self.runner.start(job)

    def preview(self) -> None:
        self._submit(ReportAction.PREVIEW)

    def export_html(self) -> None:
        path = self._ask_path("html", "Raport HTML (*.html)")
        if path is not None:
            self._submit(ReportAction.HTML, path)

    def export_pdf(self) -> None:
        path = self._ask_path("pdf", "Dokument PDF (*.pdf)")
        if path is not None:
            self._submit(ReportAction.PDF, path)

    def _ask_path(self, extension: str, filters: str) -> Path | None:
        if self.report_source() is None:
            self.context.notify("Wybierz audyt albo dwa różne audyty do porównania.", "warning")
            return None
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Eksport raportu", str(self.directory / self._file_name(extension)), filters
        )
        if not selected:
            return None
        path = Path(selected)
        if path.suffix.lower() != f".{extension}":
            path = path.with_name(path.name + f".{extension}")
        self.directory = path.parent
        return path

    def cancel(self) -> None:
        if self.runner.busy:
            self.status.setText("Anulowanie…")
            self.runner.cancel()

    def shutdown(self) -> None:
        self._pending = None
        self.runner.shutdown()
        if self.preview_dialog is not None:
            self.preview_dialog.close()

    # --- sygnały zleceń --------------------------------------------------------------------------

    def _busy(self, busy: bool, *, visible: bool) -> None:
        for button in (self.preview_button, self.html_button, self.pdf_button):
            button.setEnabled(
                not busy and not (self._pdf_problem and button is not self.html_button)
            )
        self.cancel_button.setVisible(busy and visible)
        self.progress.setVisible(busy and visible)

    def _on_started(self, job: object) -> None:
        if isinstance(job, ReportJob) and job.action is not ReportAction.DOCUMENT:
            self._busy(True, visible=True)
            self.open_file.hide()
            self.open_folder.hide()
            self.status.setText("Przygotowanie raportu…")

    def _on_stage(self, text: str) -> None:
        job = self.runner.job
        if job is not None and job.action is not ReportAction.DOCUMENT:
            self.status.setText(text)

    def _run_pending(self) -> None:
        job, self._pending = self._pending, None
        if job is not None:
            self.runner.start(job)

    def _on_finished(self, result: object) -> None:
        self._busy(False, visible=False)
        if not isinstance(result, ReportJobResult):
            self._run_pending()
            return
        self.last_result = result
        if result.request.comparison is not None:
            self.comparison = result.request.comparison  # kolejne eksporty nie liczą go ponownie
        self._show_charts(result)
        output = result.output
        action = result.job.action
        timings = output.timings
        if action is ReportAction.PREVIEW and output.pdf is not None:
            self.status.setText(
                f"Podgląd gotowy: PDF {_size(output.pdf_bytes)}, HTML {_size(output.html_bytes)} "
                f"(dokument {timings.document_ms:.0f} ms, PDF {timings.pdf_ms / 1000:.1f} s)."
            )
            self._open_preview(result)
        elif action in (ReportAction.HTML, ReportAction.PDF) and result.path is not None:
            size = output.html_bytes if action is ReportAction.HTML else output.pdf_bytes
            self.last_path = result.path
            self.status.setText(f"Zapisano: {result.path} ({_size(size)}).")
            self.open_file.show()
            self.open_folder.show()
            self.context.notify(f"Raport zapisany: {result.path.name}", "success")
        self._run_pending()

    def _on_failed(self, job: object, message: str) -> None:
        self._busy(False, visible=False)
        if isinstance(job, ReportJob) and job.action is ReportAction.DOCUMENT:
            self._show_charts(None, message)
        else:
            self.status.setText(f"Błąd: {message}")
            self.context.notify(message, "error")
        self._run_pending()

    def _on_cancelled(self, job: object) -> None:
        self._busy(False, visible=False)
        if isinstance(job, ReportJob) and job.action is not ReportAction.DOCUMENT:
            self.status.setText("Generowanie raportu anulowano.")
            self.context.notify("Generowanie raportu anulowano.", "info")
        self._run_pending()

    def _show_charts(self, result: ReportJobResult | None, message: str = "") -> None:
        document = result.output.document if result is not None else None
        sales = result.output.sales if result is not None else None
        keys = SALES_CHARTS if sales is not None else TECHNICAL_CHARTS
        for box, key in zip(self.chart_boxes, CHART_KEYS, strict=True):
            source = sales if sales is not None else document
            chart = source.chart(key) if source is not None and key in keys else None
            box.setVisible(chart is not None)
            if chart is not None:
                self.chart_titles[key].setText(chart.title)
                self.charts[key].set_svg(chart.svg)
                self.charts[key].setToolTip(chart.description)
        self.charts_empty.setVisible(document is None)
        if document is None:
            self.charts_empty.setText(
                message or "Wybierz źródło raportu – wykresy pojawią się tutaj."
            )

    def _open_preview(self, result: ReportJobResult) -> None:
        output = result.output
        if output.pdf is None:
            return
        if self.preview_dialog is not None:
            self.preview_dialog.close()
        dialog = ReportPreviewDialog(
            output.pdf,
            output.html,
            title=output.title,
            pdf_name=self._file_name("pdf"),
            html_name=self._file_name("html"),
            directory=self.directory,
            notify=self.context.notify,
            parent=self.window(),
        )
        dialog.destroyed.connect(self._preview_closed)
        self.preview_dialog = dialog
        dialog.show()

    def _preview_closed(self) -> None:
        self.preview_dialog = None

    def _open_last(self, *, folder: bool) -> None:
        if self.last_path is not None:
            self.open_path(self.last_path.parent if folder else self.last_path, is_dir=folder)
