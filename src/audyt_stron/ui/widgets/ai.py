"""Etapy 21–22: widżety analizy AI – status, podgląd analizy, wybór modelu.

* ``AIStatusPanel`` – karta „Analiza AI” przy wyniku audytu (bieżącego, historycznego albo
  porównania): status, provider i model, zużycie tokenów oraz akcje „Wyświetl analizę AI”,
  „Ponów analizę AI”, „Anuluj” i „Skonfiguruj klucz API”,
* ``AIAnalysisDialog`` – czytelny podgląd zapisanej analizy (oddzielonej od wyników audytu),
* ``AIModelDialog`` – jawny wybór providera i modelu przed ponowieniem analizy,
* ``AIModelSelector`` – lista „Model AI” obok przycisku „Rozpocznij audyt”.

Widżety nie wysyłają zapytań same – zlecają je ``AIController``, który pracuje w tle.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.ai.analysis import (
    AREA_LABELS,
    AUDIT_SCOPE,
    AIAnalysisRecord,
    AIAnalysisStatus,
    comparison_scope,
)
from audyt_stron.core.ai.disclosure import SHORT_NOTICE
from audyt_stron.core.ai.models import AISelection, TokenUsage
from audyt_stron.core.ai.presentation import ACTION_SETTINGS
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.reporting.models import AI_DISCLAIMER
from audyt_stron.ui.ai_controller import AIController, AIServices, AIState
from audyt_stron.ui.formatting import format_full_datetime, format_number
from audyt_stron.ui.theme import repolish
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import Card, IconBadge

#: Opcja listy „Model AI” bez analizy (audyt deterministyczny bez zapytania do AI).
NO_AI = "none"
DIALOG_WIDTH = 560
#: Kolor statusu (poziom etykiety „grade” z arkusza stylów).
_LEVELS = {
    AIAnalysisStatus.READY: "excellent",
    AIAnalysisStatus.RUNNING: "good",
    AIAnalysisStatus.PENDING: "good",
    AIAnalysisStatus.NOT_CONFIGURED: "fair",
    AIAnalysisStatus.CANCELLED: "fair",
    AIAnalysisStatus.DISABLED: "",
    AIAnalysisStatus.NO_BALANCE: "poor",
    AIAnalysisStatus.FAILED: "poor",
}
_HEADLINE_TONES = {
    AIAnalysisStatus.READY: "success",
    AIAnalysisStatus.RUNNING: "info",
    AIAnalysisStatus.PENDING: "info",
    AIAnalysisStatus.NOT_CONFIGURED: "warning",
    AIAnalysisStatus.CANCELLED: "neutral",
    AIAnalysisStatus.DISABLED: "neutral",
    AIAnalysisStatus.NO_BALANCE: "danger",
    AIAnalysisStatus.FAILED: "danger",
}


def status_label(status: AIAnalysisStatus) -> QLabel:
    label = make_label(status.label, "grade")
    set_status(label, status)
    return label


def set_status(label: QLabel, status: AIAnalysisStatus) -> None:
    label.setText(status.label)
    level = _LEVELS[status]
    if level:
        label.setProperty("role", "grade")
        label.setProperty("level", level)
    else:
        label.setProperty("role", "badge")
        label.setProperty("level", None)
    repolish(label)


def usage_text(record: AIAnalysisRecord) -> str:
    """Zużycie tokenów i czas – bez cen (koszty zależą od cennika providera)."""
    usage: TokenUsage = record.usage

    def value(number: int | None) -> str:
        return format_number(number) if number is not None else "—"

    parts = [
        f"Tokeny: wejście {value(usage.input_tokens)}",
        f"wyjście {value(usage.output_tokens)}",
        f"łącznie {value(usage.total_tokens)}",
    ]
    if usage.reasoning_tokens:
        parts.append(f"rozumowanie {value(usage.reasoning_tokens)}")
    if usage.cached_input_tokens:
        parts.append(f"z pamięci podręcznej {value(usage.cached_input_tokens)}")
    parts.append(f"wywołania: {record.calls}")
    parts.append(f"czas: {record.duration_ms / 1000:.1f} s".replace(".", ","))
    return " · ".join(parts)


class AIStatusPanel(Card):
    """Karta „Analiza AI” jednego audytu (albo porównania) – działa bez ponownego audytu."""

    def __init__(
        self,
        controller: AIController | None,
        navigate: Callable[..., None],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, padding=22, spacing=10)
        self.controller = controller
        self._navigate = navigate
        self.snapshot: AuditSnapshot | None = None
        self.comparison: ComparisonResult | None = None
        self.secrets: tuple[str, ...] = ()
        self.scope = AUDIT_SCOPE
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        top = QHBoxLayout()
        top.setSpacing(14)
        self.icon = IconBadge("layers", tone="accent", size=40, icon_size=20)
        top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(make_label("Analiza AI", "card-title"))
        self.status = status_label(AIAnalysisStatus.DISABLED)
        title_row.addWidget(self.status)
        title_row.addStretch(1)
        texts.addLayout(title_row)
        self.headline = make_label("", "info-value", wrap=True)
        self.message = make_label("", "secondary", wrap=True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.usage = make_label("", "caption", wrap=True)
        self.note = make_label(
            "AI interpretuje zapisane wyniki audytu – nie zmienia ocen, priorytetów ani listy "
            "problemów.",
            "caption",
            wrap=True,
        )
        for label in (self.headline, self.message, self.usage, self.note):
            texts.addWidget(label)
        top.addLayout(texts, 1)
        self.body.addLayout(top)

        actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        actions.setSpacing(10)
        self.action_row = actions
        self._width = 0
        self.view_button = Button(
            "Wyświetl analizę AI", variant="primary", icon="list", tooltip="Pokaż analizę AI"
        )
        self.retry_button = Button(
            "Ponów analizę AI",
            icon="repeat",
            tooltip="Nowa analiza z zapisanych wyników – bez ponownego audytu",
        )
        self.cancel_button = Button("Anuluj analizę", variant="ghost", icon="stop")
        self.settings_button = Button(
            "Skonfiguruj klucz API", icon="settings", tooltip="Ustawienia → AI i API"
        )
        self.view_button.clicked.connect(lambda _checked=False: self.show_analysis())
        self.retry_button.clicked.connect(lambda _checked=False: self.retry())
        self.cancel_button.clicked.connect(lambda _checked=False: self.cancel())
        self.settings_button.clicked.connect(
            lambda _checked=False: self._navigate("settings", section="ai")
        )
        for button in self._buttons():
            actions.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        actions.addStretch(1)
        self.body.addLayout(actions)
        self.dialog: QDialog | None = None
        if controller is not None:
            controller.changed.connect(self._on_changed)
        self.setVisible(controller is not None)

    def _buttons(self) -> tuple[Button, ...]:
        return (self.view_button, self.retry_button, self.settings_button, self.cancel_button)

    def arrange(self, width: int | None = None) -> None:
        """Akcje w wierszu albo jedna pod drugą – karta nie poszerza widoku (bez przewijania
        w poziomie). ``width`` – szerokość treści widoku (``on_content_width_changed``)."""
        if width is not None:
            self._width = width
        if self._width <= 0:
            return
        shown = [button for button in self._buttons() if not button.isHidden()]
        needed = sum(button.sizeHint().width() for button in shown) + 10 * len(shown)
        self.action_row.setDirection(
            QBoxLayout.Direction.LeftToRight
            if needed <= self._width - 2 * 22
            else QBoxLayout.Direction.TopToBottom
        )

    # --- powiązanie z audytem ----------------------------------------------------------------

    def bind(
        self,
        snapshot: AuditSnapshot | None,
        *,
        comparison: ComparisonResult | None = None,
        secrets: tuple[str, ...] = (),
    ) -> None:
        """Wskazuje audyt (albo porównanie), którego analizę pokazuje karta."""
        self.snapshot = snapshot
        self.comparison = comparison
        self.secrets = secrets
        self.scope = (
            comparison_scope(comparison.before.audit_id) if comparison is not None else AUDIT_SCOPE
        )
        self.refresh()

    @property
    def audit_id(self) -> str:
        return self.snapshot.audit_id if self.snapshot is not None else ""

    def current_state(self) -> AIState | None:
        if self.controller is None or self.snapshot is None:
            return None
        return self.controller.state(self.audit_id, self.scope)

    def _on_changed(self, audit_id: str, scope: str) -> None:
        if audit_id == self.audit_id and scope == self.scope:
            self.refresh()

    def refresh(self) -> None:
        state = self.current_state()
        self.setVisible(state is not None)
        if state is None:
            return
        set_status(self.status, state.status)
        self.icon.setToolTip(state.status.label)
        selection = state.selection
        headline = state.title
        if selection is not None and state.status is not AIAnalysisStatus.READY:
            headline = f"{state.title} · {selection.label}"
        if state.status is AIAnalysisStatus.DISABLED:
            headline = state.title or "Brak analizy AI"
            message = (
                "Analizę AI możesz wygenerować z zapisanych wyników – bez ponownego audytu."
                if self.comparison is None
                else "Analizę AI porównania możesz wygenerować z zapisanych wyników obu audytów."
            )
        else:
            message = state.message
        if (
            state.analysis is not None
            and state.status is not AIAnalysisStatus.READY
            and not state.active
        ):
            message += (
                f"\nDostępna jest wcześniejsza analiza ({state.analysis.selection.label}, "
                f"{format_full_datetime(state.analysis.generated_at)})."
            )
        self.headline.setText(headline)
        self.headline.setProperty("tone", _HEADLINE_TONES.get(state.status))
        repolish(self.headline)
        self.message.setText(message)
        self.message.setVisible(bool(message))
        record = state.analysis if state.status is AIAnalysisStatus.READY else state.record
        shown = record is not None and record.calls > 0 and not state.active
        self.usage.setText(usage_text(record) if record is not None and shown else "")
        self.usage.setVisible(shown)
        self.view_button.setVisible(state.analysis is not None)
        self.retry_button.setVisible(not state.active)
        self.retry_button.setText(
            "Generuj analizę AI"
            if state.status is AIAnalysisStatus.DISABLED and state.analysis is None
            else "Ponów analizę AI"
        )
        self.cancel_button.setVisible(state.active)
        self.settings_button.setVisible(
            state.status is AIAnalysisStatus.NOT_CONFIGURED or state.action == ACTION_SETTINGS
        )
        self.arrange()

    # --- akcje --------------------------------------------------------------------------------

    def show_analysis(self) -> AIAnalysisDialog | None:
        state = self.current_state()
        if state is None or state.analysis is None:
            return None
        dialog = AIAnalysisDialog(state.analysis, parent=self.window())
        self.dialog = dialog
        dialog.show()
        return dialog

    def retry(self, selection: AISelection | None = None) -> bool:
        """„Ponów analizę AI”: jawny wybór modelu (okno) i analiza zapisanych wyników."""
        state = self.current_state()
        if state is None or self.controller is None or self.snapshot is None or state.active:
            return False
        if selection is None:
            initial = state.selection or self.controller.services.default_selection()
            dialog = AIModelDialog(
                self.controller.services,
                initial,
                navigate=self._navigate,
                comparison=self.comparison is not None,
                parent=self.window(),
            )
            self.dialog = dialog
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            selection = dialog.selection()
        self.controller.request(
            self.snapshot, selection, comparison=self.comparison, secrets=self.secrets
        )
        return True

    def cancel(self) -> None:
        if self.controller is not None and self.snapshot is not None:
            self.controller.cancel(self.audit_id, self.scope)


# --- podgląd analizy -----------------------------------------------------------------------------


def _section(layout: QVBoxLayout, title: str, text: str) -> None:
    if not text:
        return
    layout.addWidget(make_label(title, "step-title"))
    label = make_label(text, "body", wrap=True, selectable=True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(label)


def _items(layout: QVBoxLayout, title: str, items: Sequence[str], *, ordered: bool = False) -> None:
    if not items:
        return
    lines = (f"{index}. {item}" if ordered else f"• {item}" for index, item in enumerate(items, 1))
    _section(layout, title, "\n".join(lines))


def analysis_plain_text(record: AIAnalysisRecord) -> str:
    """Tekst analizy do schowka (jawna akcja użytkownika; bez kluczy i danych technicznych)."""
    analysis = record.analysis
    if analysis is None:
        return ""
    lines = [
        f"Analiza AI – {record.selection.label}, {format_full_datetime(record.generated_at)}",
        AI_DISCLAIMER,
        "",
        "Podsumowanie AI",
        analysis.executive_summary,
    ]
    if analysis.comparison is not None:
        lines += ["", "Zmiany BEFORE / AFTER", analysis.comparison.summary]
        for title, items in (
            ("Największe poprawy", analysis.comparison.biggest_improvements),
            ("Pozostałe problemy", analysis.comparison.remaining_problems),
            ("Regresje", analysis.comparison.regressions),
        ):
            if items:
                lines += [title, *(f"• {item}" for item in items)]
    lines += ["", "Znaczenie dla biznesu", analysis.business_interpretation]
    for key, text in analysis.category_texts():
        lines += ["", AREA_LABELS.get(key, key), text]
    lines += ["", "Rekomendacje AI"]
    lines += [
        f"{index}. {item.title} ({item.area_label}) – {item.detail}"
        for index, item in enumerate(analysis.top_recommendations, 1)
    ]
    if analysis.implementation_order:
        lines += ["", "Proponowana kolejność wdrożenia"]
        lines += [f"{i}. {item}" for i, item in enumerate(analysis.implementation_order, 1)]
    lines += ["", "Komentarz do Quick Wins", analysis.quick_wins_commentary]
    lines += ["", "Komentarz do mocnych stron", analysis.strengths_commentary]
    if analysis.risk_notes:
        lines += ["", "Ryzyka i zastrzeżenia", *(f"• {item}" for item in analysis.risk_notes)]
    if analysis.data_gaps:
        lines += ["", "Brakujące dane", *(f"• {item}" for item in analysis.data_gaps)]
    lines += ["", "Podsumowanie dla klienta", analysis.client_summary]
    return "\n".join(lines)


class AIAnalysisDialog(QDialog):
    """Podgląd zapisanej analizy AI – osobno od wyników audytu, z jawną informacją o źródle."""

    def __init__(self, record: AIAnalysisRecord, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.record = record
        self.setObjectName("AIAnalysisDialog")
        self.setWindowTitle("Analiza AI")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(f"#AIAnalysisDialog {{ background: {Colors.BACKGROUND}; }}")
        available = parent.screen().availableGeometry() if parent is not None else None
        width, height = 820, 720
        if available is not None:
            width = min(width, int(available.width() * 0.92))
            height = min(height, int(available.height() * 0.9))
        self.resize(width, height)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        info = make_label(
            f"{record.selection.label} · {format_full_datetime(record.generated_at)}",
            "secondary",
            wrap=True,
        )
        info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(info, 1)
        self.copy_button = Button("Kopiuj tekst", icon="clipboard")
        self.copy_button.clicked.connect(lambda _checked=False: self.copy())
        close = Button("Zamknij", variant="ghost", icon="x")
        close.clicked.connect(lambda _checked=False: self.close())
        bar.addWidget(self.copy_button)
        bar.addWidget(close)
        layout.addLayout(bar)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("AIAnalysisContent")
        column = QVBoxLayout(content)
        column.setContentsMargins(4, 4, 12, 4)
        column.setSpacing(8)
        self._fill(column, record)
        column.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

    def _fill(self, column: QVBoxLayout, record: AIAnalysisRecord) -> None:
        analysis = record.analysis
        if analysis is None:
            return
        disclaimer = make_label(AI_DISCLAIMER, "recommendation", wrap=True)
        column.addWidget(disclaimer)
        _section(column, "Podsumowanie AI", analysis.executive_summary)
        insight = analysis.comparison
        if insight is not None:
            _section(column, "Zmiany BEFORE / AFTER", insight.summary)
            _items(column, "Największe poprawy", insight.biggest_improvements)
            _items(column, "Pozostałe problemy", insight.remaining_problems)
            _items(column, "Regresje", insight.regressions)
        _section(column, "Znaczenie dla biznesu", analysis.business_interpretation)
        for key, text in analysis.category_texts():
            _section(column, f"Interpretacja: {AREA_LABELS.get(key, key)}", text)
        _items(
            column,
            "Rekomendacje AI",
            [
                f"{item.title} ({item.area_label}) – {item.detail}"
                for item in analysis.top_recommendations
            ],
            ordered=True,
        )
        _items(
            column, "Proponowana kolejność wdrożenia", analysis.implementation_order, ordered=True
        )
        _section(column, "Komentarz do Quick Wins", analysis.quick_wins_commentary)
        _section(column, "Komentarz do mocnych stron", analysis.strengths_commentary)
        _items(column, "Ryzyka i zastrzeżenia", analysis.risk_notes)
        _items(column, "Brakujące dane", analysis.data_gaps)
        _section(column, "Podsumowanie dla klienta", analysis.client_summary)
        _items(column, "Kontrola odpowiedzi AI", record.warnings)
        column.addWidget(make_label(usage_text(record), "caption", wrap=True))

    def copy(self) -> None:
        """Kopiowanie tylko na jawne polecenie użytkownika (tekst analizy, bez kluczy)."""
        QGuiApplication.clipboard().setText(analysis_plain_text(self.record))


# --- wybór modelu --------------------------------------------------------------------------------


def fill_models(
    combo: QComboBox, services: AIServices, *, include_none: bool, current: str = ""
) -> None:
    """Lista modeli: „Model (Provider)”; dane elementu = ``provider_id:model_id``."""
    combo.blockSignals(True)
    combo.clear()
    for selection in services.options():
        key = f"{selection.provider_id}:{selection.model_id}"
        combo.addItem(selection.label, key)
    if include_none:
        combo.addItem("Bez analizy AI", NO_AI)
    index = combo.findData(current) if current else -1
    combo.setCurrentIndex(max(0, index))
    combo.blockSignals(False)


def selection_key(selection: AISelection | None) -> str:
    return f"{selection.provider_id}:{selection.model_id}" if selection is not None else NO_AI


def selection_from_key(services: AIServices, key: object) -> AISelection | None:
    if not isinstance(key, str) or key == NO_AI or ":" not in key:
        return None
    provider_id, model_id = key.split(":", 1)
    return services.selection(provider_id, model_id)


class AIModelSelector(QWidget):
    """„Model AI” przy „Rozpocznij audyt”: domyślny model z ustawień, zmiana tylko dla audytu."""

    changed = Signal()

    def __init__(
        self,
        services: AIServices,
        navigate: Callable[..., None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.services = services
        self._navigate = navigate
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(make_label("Model AI", "field-label"))
        self.combo = QComboBox()
        self.combo.setAccessibleName("Model AI dla tego audytu")
        self.combo.setToolTip(
            "Model AI tylko dla tego audytu. Domyślny model ustawisz w Ustawieniach → AI i API."
        )
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo.currentIndexChanged.connect(self._on_changed)
        row.addWidget(self.combo)
        row.addStretch(1)
        layout.addLayout(row)
        hint_row = QHBoxLayout()
        hint_row.setSpacing(10)
        self.hint = make_label("", "caption", wrap=True)
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        hint_row.addWidget(self.hint, 1)
        self.settings_button = Button(
            "Skonfiguruj klucz API",
            variant="ghost",
            icon="settings",
            tooltip="Ustawienia → AI i API",
        )
        self.settings_button.clicked.connect(
            lambda _checked=False: self._navigate("settings", section="ai")
        )
        hint_row.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(hint_row)
        self.privacy = make_label(SHORT_NOTICE, "caption", wrap=True)
        self.privacy.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.privacy)
        self.reset_to_default()

    def reset_to_default(self) -> None:
        """Wraca do domyślnego modelu z ustawień (każdy nowy audyt zaczyna od domyślnego)."""
        fill_models(
            self.combo,
            self.services,
            include_none=True,
            current=selection_key(self.services.default_selection()),
        )
        self._update_hint()

    def current_selection(self) -> AISelection | None:
        """Nowy, niezmienny ``AISelection`` w chwili kliknięcia (``None`` – bez AI)."""
        return selection_from_key(self.services, self.combo.currentData())

    def select(self, selection: AISelection | None) -> None:
        index = self.combo.findData(selection_key(selection))
        if index >= 0:
            self.combo.setCurrentIndex(index)

    def _on_changed(self, _index: int) -> None:
        self._update_hint()
        self.changed.emit()

    def _update_hint(self) -> None:
        selection = self.current_selection()
        missing = False
        if selection is None:
            text = "Audyt bez analizy AI – wyniki i raporty są w pełni dostępne."
            tone = ""
        else:
            default = self.services.default_selection()
            is_default = selection_key(selection) == selection_key(default)
            if self.services.has_key(selection.provider_id):
                text = (
                    "Po audycie AI zinterpretuje zapisane wyniki (jedno zapytanie)."
                    if is_default
                    else "Model tylko dla tego audytu – ustawienie domyślne się nie zmienia."
                )
                tone = ""
            else:
                account = self.services.account_name(selection.provider_id)
                text = (
                    f"Skonfiguruj klucz API – brak zapisanego klucza API {account}. "
                    "Audyt się wykona, a analiza AI zostanie pominięta."
                )
                tone = "warning"
                missing = True
        self.hint.setText(text)
        self.hint.setProperty("tone", tone or None)
        repolish(self.hint)
        self.settings_button.setVisible(missing)
        # Informacja o danych dla zewnętrznego dostawcy tylko wtedy, gdy AI faktycznie ruszy.
        self.privacy.setVisible(selection is not None and not missing)


class AIModelDialog(QDialog):
    """Jawny wybór providera i modelu przed ponowieniem analizy AI (bez ponownego audytu)."""

    def __init__(
        self,
        services: AIServices,
        initial: AISelection,
        *,
        navigate: Callable[..., None],
        comparison: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.services = services
        self._navigate = navigate
        self.setObjectName("AIModelDialog")
        self.setWindowTitle("Ponów analizę AI")
        self.setModal(True)
        self.setStyleSheet(f"#AIModelDialog {{ background: {Colors.BACKGROUND}; }}")
        self.setMinimumWidth(DIALOG_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        # Wysokość okna wynika z zawijanych opisów (bez nachodzenia tekstu na siebie).
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        subject = "porównania BEFORE / AFTER" if comparison else "audytu"
        layout.addWidget(make_label("Ponów analizę AI", "card-title"))
        layout.addWidget(
            make_label(
                f"Nowa interpretacja zapisanych wyników {subject} – bez ponownego audytu.",
                "secondary",
                wrap=True,
            )
        )
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(make_label("Model AI", "field-label"))
        self.combo = QComboBox()
        self.combo.setAccessibleName("Model AI dla ponownej analizy")
        fill_models(self.combo, services, include_none=False, current=selection_key(initial))
        self.combo.currentIndexChanged.connect(lambda _index: self._update())
        row.addWidget(self.combo, 1)
        layout.addLayout(row)
        self.info = make_label(
            "Wysyłane jest jedno zapytanie do wybranego providera. Gotowy wynik zastąpi obecną "
            "analizę AI tego audytu; wyniki audytu, oceny i historia pozostają bez zmian.",
            "secondary",
            wrap=True,
        )
        layout.addWidget(self.info)
        self.privacy = make_label(SHORT_NOTICE, "caption", wrap=True)
        self.privacy.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.privacy)
        self.key_hint = make_label("", "secondary", tone="warning", wrap=True)
        layout.addWidget(self.key_hint)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.settings_button = Button("Skonfiguruj klucz API", icon="settings")
        self.settings_button.clicked.connect(lambda _checked=False: self._open_settings())
        buttons.addWidget(self.settings_button)
        buttons.addStretch(1)
        cancel = Button("Anuluj", variant="ghost")
        cancel.clicked.connect(lambda _checked=False: self.reject())
        self.generate_button = Button("Generuj analizę", variant="primary", icon="repeat")
        self.generate_button.clicked.connect(lambda _checked=False: self.accept())
        buttons.addWidget(cancel)
        buttons.addWidget(self.generate_button)
        layout.addLayout(buttons)
        self._update()

    def selection(self) -> AISelection:
        selection = selection_from_key(self.services, self.combo.currentData())
        return selection if selection is not None else self.services.default_selection()

    def _update(self) -> None:
        selection = self.selection()
        configured = self.services.has_key(selection.provider_id)
        account = self.services.account_name(selection.provider_id)
        self.key_hint.setText(
            ""
            if configured
            else f"Skonfiguruj klucz API – brak zapisanego klucza API {account}. "
            "Bez klucza zapytanie nie zostanie wysłane."
        )
        self.key_hint.setVisible(not configured)
        self.settings_button.setVisible(not configured)
        self.generate_button.setEnabled(configured)
        self.adjustSize()

    def _open_settings(self) -> None:
        self.reject()
        self._navigate("settings", section="ai")
