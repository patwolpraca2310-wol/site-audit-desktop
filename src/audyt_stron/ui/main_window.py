"""Główne okno: stały panel nawigacji, górny pasek i wymienne widoki sekcji."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from audyt_stron.config import MAIN_WINDOW_DEFAULT_SIZE, MAIN_WINDOW_MINIMUM_SIZE
from audyt_stron.core.ai.analysis import AUDIT_SCOPE, AIAnalysisRecord
from audyt_stron.core.ai.models import AISelection
from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.crawl.models import CrawlProgress, SiteAudit
from audyt_stron.core.demo_data import DemoAuditRepository
from audyt_stron.core.history.completion import (
    CompletedAudit,
    complete_audit,
    completion_step,
)
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.models import AuditKind, AuditRequest
from audyt_stron.core.reporting import ReportSource, SourceKind
from audyt_stron.core.repository import AuditRepository
from audyt_stron.core.text import characters
from audyt_stron.ui.ai_controller import AIController, AIServices
from audyt_stron.ui.audit_runner import AuditRunner
from audyt_stron.ui.formatting import count_pl
from audyt_stron.ui.theme.tokens import Colors
from audyt_stron.ui.views import VIEW_SPECS, VIEWS_BY_KEY, BaseView, ViewContext
from audyt_stron.ui.views.audit_progress import AuditProgressView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView
from audyt_stron.ui.widgets.header import PageHeader
from audyt_stron.ui.widgets.navigation import Sidebar
from audyt_stron.ui.widgets.toast import ToastHost
from audyt_stron.ui.widgets.transition import FadeOverlay
from audyt_stron.ui.window_chrome import apply_title_bar_colors

log = logging.getLogger(__name__)

GEOMETRY_SETTINGS_KEY = "main_window/geometry"
HOME_VIEW = "dashboard"


class MainWindow(QMainWindow):
    """Powłoka aplikacji; widoki sekcji powstają przy pierwszym otwarciu (``VIEW_SPECS``)."""

    def __init__(
        self,
        settings: QSettings | None = None,
        repository: AuditRepository | None = None,
        runner: AuditRunner | None = None,
        history_repository: HistoryRepository | None = None,
        ai_services: AIServices | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._title_bar_styled = False
        self.setMinimumSize(*MAIN_WINDOW_MINIMUM_SIZE)
        self.runner = runner or AuditRunner()
        self.runner.setParent(self)
        if self.runner.finalize is None:
            # Etap 24: snapshot i zapis historii w wątku roboczym audytu (bez blokady GUI).
            self.runner.finalize = completion_step(history_repository)
        self.runner.progress.connect(self._on_audit_progress)
        self.runner.finished.connect(self._on_audit_finished)
        self.runner.failed.connect(self._on_audit_failed)
        self.runner.cancelled.connect(self._on_audit_cancelled)
        display_repository: AuditRepository = (
            repository or history_repository or DemoAuditRepository()
        )
        self.history_repository = history_repository
        self.current_report: ReportSource | None = None
        # Etapy 21–22: analizy AI w tle; wybór AI audytu jest zamrażany przy starcie audytu.
        self.ai = AIController(
            ai_services or AIServices(settings), history_repository, self.show_notification, self
        )
        self.ai.finished.connect(self._on_ai_finished)
        self._ai_selection: AISelection | None = None
        self.context = ViewContext(
            navigate=self.navigate_to,
            notify=self.show_notification,
            start_audit=self.start_audit,
            repository=display_repository,
            cancel_audit=self.cancel_audit,
            history=history_repository,
            current_report=self.current_report_source,
            ai=self.ai,
            start_ai_audit=self.start_audit,
        )

        shell = QWidget(self)
        shell.setObjectName("AppShell")
        root = QHBoxLayout(shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar()
        root.addWidget(self.sidebar)
        main_area = QWidget()
        main_area.setObjectName("MainArea")
        column = QVBoxLayout(main_area)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.header = PageHeader()
        column.addWidget(self.header)
        self.stack = QStackedWidget()
        # Neutralne miejsce fokusu (poza kolejnością Tab): po zmianie sekcji żaden przycisk
        # nie dostaje fokusu samoczynnie, więc ramka fokusu pojawia się tylko przy użyciu Tab.
        self.stack.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        column.addWidget(self.stack, 1)
        root.addWidget(main_area, 1)
        self.setCentralWidget(shell)

        self._views: dict[str, BaseView] = {}
        self._current_key = ""
        self._transition = FadeOverlay(self.stack)
        self._toasts = ToastHost(main_area)

        for spec in VIEW_SPECS:
            if spec.in_navigation:
                self.sidebar.add_item(
                    spec.key, spec.title, spec.icon, spec.tooltip, pinned_bottom=spec.pinned_bottom
                )
        self.sidebar.navigation_requested.connect(self.navigate_to)
        self.header.new_audit_requested.connect(self._navigator("new_audit"))
        self._create_shortcuts()
        self.navigate_to(HOME_VIEW)
        self._restore_geometry()

    @property
    def current_key(self) -> str:
        return self._current_key

    def view(self, key: str) -> BaseView:
        """Widok sekcji – tworzony przy pierwszym użyciu, później ponownie wykorzystywany."""
        view = self._views.get(key)
        if view is None:
            view = VIEWS_BY_KEY[key].view_class(self.context)
            self.stack.addWidget(view)
            self._views[key] = view
        return view

    def navigate_to(self, key: str, **params: object) -> None:
        """Przełącza sekcję; ``params`` trafiają do ``BaseView.activate`` (np. ``mode="html"``)."""
        if key == "new_audit" and self.runner.busy:
            # Jeden audyt naraz: w trakcie audytu „Nowy audyt” prowadzi do widoku postępu.
            key, params = "audit_progress", {}
        spec = VIEWS_BY_KEY[key]
        view = self.view(key)
        if key != self._current_key:
            previous = self.stack.currentWidget()
            if previous is not None and self.isVisible():
                self._transition.start(previous.grab())
            self.stack.setCurrentWidget(view)
            self.stack.setFocus(Qt.FocusReason.OtherFocusReason)
            self._current_key = key
            self.sidebar.set_current(spec.nav_key or key)
            self.header.set_view(
                key,
                spec.title,
                spec.subtitle,
                view.header_actions(),
                show_new_audit=key not in ("new_audit", "audit_progress"),
            )
            self.setWindowTitle(spec.title)
        view.activate(**params)

    def show_notification(self, message: str, level: str = "info") -> None:
        self._toasts.show_message(message, level)

    # --- audyt w tle -------------------------------------------------------------------------

    def start_audit(self, request: AuditRequest, ai_selection: AISelection | None = None) -> None:
        """Uruchamia audyt w wątku roboczym i pokazuje jego postęp.

        ``ai_selection`` – wybór AI zamrożony w chwili kliknięcia „Rozpocznij audyt”; analiza AI
        powstaje dopiero z zapisanego wyniku audytu (``None`` – audyt bez analizy AI).
        """
        if request.kind is AuditKind.HTML:
            target = characters(len(request.target)) + " HTML"
        else:
            target = request.target
        categories = ", ".join(category.label for category in request.categories)
        if not self.runner.start(request):
            self.show_notification("Trwa inny audyt – poczekaj na wynik albo go anuluj.", "warning")
            self.navigate_to("audit_progress")
            return
        self._ai_selection = ai_selection
        log.info(
            "Zlecenie audytu %s: %s (%s), AI: %s",
            request.kind.label,
            target,
            categories,
            ai_selection.label if ai_selection is not None else "bez analizy",
        )
        progress = self.view("audit_progress")
        if isinstance(progress, AuditProgressView):
            progress.start(request)
        self.navigate_to("audit_progress")

    def cancel_audit(self) -> None:
        if self.runner.busy and not self.runner.cancelling:
            self.runner.cancel()
            progress = self.view("audit_progress")
            if isinstance(progress, AuditProgressView):
                progress.show_cancelling()

    def _on_audit_progress(self, progress: object) -> None:
        view = self._views.get("audit_progress")
        if isinstance(view, AuditProgressView) and isinstance(progress, CrawlProgress):
            view.show_progress(progress)

    def _on_audit_finished(self, request: object, result: object) -> None:
        progress = self._views.get("audit_progress")
        if isinstance(progress, AuditProgressView):
            progress.stop()
        if isinstance(result, SiteAudit):
            self._save_completed_audit(request, result)
            view = self.view("site_result")
            if isinstance(view, SiteResultView):
                view.set_site(result)
                view.ai_panel.bind(self._current_snapshot())
            pages = count_pl(len(result.analysed), "strona", "strony", "stron")
            if result.cancelled:
                message = f"Skanowanie przerwano – wynik częściowy, przeanalizowano: {pages}."
                self.show_notification(message, "warning")
            else:
                message = f"Skanowanie zakończone – przeanalizowano: {pages}."
                self.show_notification(message, "success")
            self.navigate_to("site_result")
        elif isinstance(result, PageAudit):
            self._save_completed_audit(request, result)
            view = self.view("page_result")
            if isinstance(view, PageResultView):
                view.set_audit(result)
                view.ai_panel.bind(self._current_snapshot())
            problems = len(result.problems)
            if problems:
                found = count_pl(problems, "problem", "problemy", "problemów")
                message = f"Audyt zakończony – do przejrzenia: {found}."
            else:
                message = "Audyt zakończony – nie wykryto błędów ani ostrzeżeń."
            self.show_notification(message, "success")
            self.navigate_to("page_result")

    def _current_snapshot(self) -> AuditSnapshot | None:
        source = self.current_report
        return source.snapshot if source is not None else None

    def current_report_source(self) -> ReportSource | None:
        """Źródło raportu „Bieżący audyt”: snapshot ostatniego ukończonego audytu sesji."""
        return self.current_report

    def _save_completed_audit(self, request: object, result: PageAudit | SiteAudit) -> None:
        """Automatyczny zapis wyłącznie pełnego, udanego audytu (i zapamiętanie go dla raportu).

        Raport bieżącego audytu korzysta z tego samego snapshotu, który trafia do historii –
        bez ponownego scoringu. Audyt przerwany nie jest zapisywany w historii, ale można z
        niego utworzyć raport oznaczony jako częściowy. Od Etapu 24 snapshot i zapis powstają
        w wątku roboczym audytu (``complete_audit``); gdy wynik przyszedł inną drogą, ta sama
        praca jest wykonywana tutaj.
        """
        if not isinstance(request, AuditRequest):
            return
        prepared = self.runner.take_prepared(request)
        completed = (
            prepared
            if isinstance(prepared, CompletedAudit)
            else complete_audit(request, result, self.history_repository)
        )
        snapshot = completed.snapshot
        if snapshot is None:
            self.current_report = None
            self._ai_selection = None
            return
        secrets = (request.options.pagespeed_api_key,) if request.options.pagespeed_api_key else ()
        self.current_report = ReportSource(SourceKind.CURRENT, snapshot=snapshot, secrets=secrets)
        if completed.saved:
            for key in ("dashboard", "history", "reports"):
                view = self._views.get(key)
                if view is not None and hasattr(view, "refresh"):
                    view.refresh()
        elif completed.save_error:
            self.show_notification(
                f"Audyt ukończono, ale zapis historii nie powiódł się: {completed.save_error}",
                "warning",
            )
        self._start_ai(snapshot, secrets)

    def _start_ai(self, snapshot: AuditSnapshot, secrets: tuple[str, ...]) -> None:
        """Analiza AI zapisanego wyniku – po audycie, w tle; audyt i historia są już gotowe."""
        selection, self._ai_selection = self._ai_selection, None
        if selection is None:
            self.ai.disable(snapshot.audit_id)
            return
        self.ai.request(snapshot, selection, secrets=secrets)

    def _on_ai_finished(self, record: object) -> None:
        """Raport „Bieżący audyt” korzysta z gotowej analizy (także audytu niezapisanego)."""
        source = self.current_report
        if (
            not isinstance(record, AIAnalysisRecord)
            or source is None
            or source.snapshot is None
            or record.audit_id != source.snapshot.audit_id
            or record.scope != AUDIT_SCOPE
        ):
            return
        self.current_report = replace(
            source, ai=self.ai.analysis_record(record.audit_id, AUDIT_SCOPE)
        )

    def _on_audit_failed(self, request: object, message: str) -> None:
        self._ai_selection = None  # bez wyniku audytu nie ma czego interpretować
        view = self.view("audit_progress")
        if isinstance(view, AuditProgressView):
            view.show_failure(message)
        self.show_notification(message, "error")
        self.navigate_to("audit_progress")

    def _on_audit_cancelled(self, request: object) -> None:
        self._ai_selection = None
        progress = self._views.get("audit_progress")
        if isinstance(progress, AuditProgressView):
            progress.stop()
        self.show_notification("Audyt anulowano.", "info")
        if self._current_key == "audit_progress":
            self.navigate_to("new_audit")

    def _create_shortcuts(self) -> None:
        for spec in VIEW_SPECS:
            if spec.shortcut:
                self._add_shortcut(spec.shortcut, self._navigator(spec.key))
        self._add_shortcut("Ctrl+N", self._navigator("new_audit"))
        self._add_shortcut("Ctrl+Q", self.close)

    def _navigator(self, key: str) -> Callable[[], None]:
        return lambda: self.navigate_to(key)

    def _add_shortcut(self, sequence: str, slot: Callable[[], object]) -> None:
        action = QAction(self)
        action.setShortcut(QKeySequence(sequence))
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.triggered.connect(slot)
        self.addAction(action)

    def _restore_geometry(self) -> None:
        """Przywraca położenie i rozmiar okna z poprzedniego uruchomienia albo centruje okno."""
        geometry = (
            self._settings.value(GEOMETRY_SETTINGS_KEY) if self._settings is not None else None
        )
        if isinstance(geometry, QByteArray) and self.restoreGeometry(geometry):
            return
        available = self.screen().availableGeometry()
        self.resize(
            min(MAIN_WINDOW_DEFAULT_SIZE[0], int(available.width() * 0.9)),
            min(MAIN_WINDOW_DEFAULT_SIZE[1], int(available.height() * 0.9)),
        )
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._title_bar_styled:
            apply_title_bar_colors(
                self, caption=Colors.SIDEBAR_TOP, text=Colors.TEXT, border=Colors.BORDER
            )
            self._title_bar_styled = True

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.runner.busy:
            log.info("Zamykanie programu w trakcie audytu – anulowanie")
        self.runner.shutdown()
        self.ai.shutdown()  # anulowanie trwającej analizy AI (wynik audytu jest już zapisany)
        for view in self._views.values():
            shutdown = getattr(view, "shutdown", None)
            if callable(shutdown):
                shutdown()  # np. Raporty: anulowanie generowania i zamknięcie Chromium
        if self._settings is not None:
            self._settings.setValue(GEOMETRY_SETTINGS_KEY, self.saveGeometry())
            self._settings.sync()
        super().closeEvent(event)
