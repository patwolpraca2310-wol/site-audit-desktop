"""Wspólna podstawa widoków (sekcji) aplikacji i kontekst przekazywany modułom."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from audyt_stron.core.ai.models import AISelection
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditRequest
from audyt_stron.core.reporting import ReportSource
from audyt_stron.core.repository import AuditRepository
from audyt_stron.ui.ai_controller import AIController
from audyt_stron.ui.theme.tokens import Sizes, Spacing
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import ShadowCanvas


@dataclass(frozen=True)
class ViewContext:
    """Usługi aplikacji dostępne dla widoków – moduły nie zależą bezpośrednio od okna.

    ``navigate(key, **params)`` przełącza sekcję, ``notify(message, level)`` pokazuje
    powiadomienie, ``start_audit(request)`` uruchamia audyt w tle, ``cancel_audit()``
    przerywa trwający audyt, a ``current_report()`` zwraca źródło raportu bieżącego audytu
    (snapshot ukończonego audytu tej sesji) albo ``None``. ``ai`` – analizy AI (Etapy 21–22) –
    oraz ``start_ai_audit(request, selection)``, który uruchamia audyt z wyborem AI zamrożonym
    w chwili kliknięcia (``None`` – bez analizy AI); bez nich widoki działają bez AI.
    """

    navigate: Callable[..., None]
    notify: Callable[[str, str], None]
    start_audit: Callable[[AuditRequest], None]
    repository: AuditRepository
    cancel_audit: Callable[[], None] = lambda: None
    history: HistoryRepository | None = None
    current_report: Callable[[], ReportSource | None] = lambda: None
    ai: AIController | None = None
    start_ai_audit: Callable[[AuditRequest, AISelection | None], None] | None = None


class BaseView(QWidget):
    """Widok (sekcja) aplikacji.

    Nowy moduł to podklasa tej klasy i jeden wpis w ``VIEW_SPECS`` (``ui/views/__init__.py``) –
    panel nawigacji, skrót klawiszowy i górny pasek konfigurują się same.
    """

    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.context = context
        self._header_actions: list[QWidget] | None = None

    def header_actions(self) -> list[QWidget]:
        """Akcje widoku w górnym pasku (tworzone przy pierwszym wyświetleniu widoku)."""
        if self._header_actions is None:
            self._header_actions = self.create_header_actions()
        return self._header_actions

    def create_header_actions(self) -> list[QWidget]:
        """Nadpisz, aby dodać własne akcje do górnego paska."""
        return []

    def activate(self, **params: object) -> None:
        """Wywoływane przy każdym przejściu do widoku, np. z parametrami z Dashboardu."""

    def open_path(self, path: Path, *, is_dir: bool = False) -> None:
        """Otwiera folder w Eksploratorze albo plik w domyślnym programie."""
        if is_dir:
            path.mkdir(parents=True, exist_ok=True)
        elif not path.exists():
            path = path.parent
            path.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.context.notify(f"Nie udało się otworzyć: {path}", "error")


@dataclass(frozen=True)
class ViewSpec:
    """Wpis rejestru widoków: nazwa w nawigacji, ikona, skrót i klasa widoku."""

    key: str
    title: str
    subtitle: str
    icon: str
    view_class: type[BaseView]
    shortcut: str
    description: str
    pinned_bottom: bool = False
    #: Widok pomocniczy (np. wyniki) nie ma pozycji w panelu – podświetla sekcję ``nav_key``.
    nav_key: str | None = None

    @property
    def in_navigation(self) -> bool:
        return self.nav_key is None

    @property
    def tooltip(self) -> str:
        return f"{self.title} – {self.description} ({self.shortcut})"


class ScrollView(BaseView):
    """Widok z przewijaną treścią na płótnie z cieniami kart, reagujący na szerokość okna."""

    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("ViewScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas = ShadowCanvas()
        self.canvas.setObjectName("ViewCanvas")
        self.scroll_area.setWidget(self.canvas)
        self.content = QVBoxLayout(self.canvas)
        self.content.setContentsMargins(
            Spacing.PAGE_H, Spacing.PAGE_V, Spacing.PAGE_H, Spacing.PAGE_V
        )
        self.content.setSpacing(Spacing.GAP)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll_area)
        self._content_width = -1
        self.scroll_area.installEventFilter(self)

    def content_width(self) -> int:
        """Szerokość treści z rezerwą na pasek przewijania – układ nie „skacze”, gdy się pojawi."""
        return max(0, self.scroll_area.width() - Sizes.SCROLLBAR_RESERVE - 2 * Spacing.PAGE_H)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.scroll_area and event.type() == QEvent.Type.Resize:
            width = self.content_width()
            if width != self._content_width:
                self._content_width = width
                self.on_content_width_changed(width)
        return super().eventFilter(watched, event)

    def on_content_width_changed(self, width: int) -> None:
        """Nadpisz, aby dopasować układ do dostępnej szerokości (responsywność)."""


def demo_data_badge() -> QLabel:
    badge = make_label("Dane demonstracyjne", "badge")
    badge.setToolTip(
        "Statystyki i lista audytów są przykładowe.\n"
        "Prawdziwe wyniki pojawią się po podłączeniu silnika audytu."
    )
    return badge
