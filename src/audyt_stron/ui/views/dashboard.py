"""Dashboard: szybki start audytu, ostatni wynik, statystyki, ostatnie audyty i szybkie akcje."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import cast

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QWidget

from audyt_stron.core.demo_data import DemoAuditRepository
from audyt_stron.core.history.errors import HistoryError
from audyt_stron.core.models import AuditKind, AuditSummary
from audyt_stron.core.stats import compute_stats
from audyt_stron.paths import user_data_dir
from audyt_stron.ui.theme.tokens import Spacing
from audyt_stron.ui.views.base import ScrollView, ViewContext, demo_data_badge
from audyt_stron.ui.views.dashboard_cards import (
    HeroModule,
    LastResultCard,
    QuickActionsCard,
    RecentAuditsCard,
    StatsGrid,
)

log = logging.getLogger(__name__)

RECENT_LIMIT = 5
WIDE_FROM = 1080  # szerokość treści (px logiczne) dla układu trzykolumnowego
MEDIUM_FROM = 700  # od tej szerokości układ dwukolumnowy, poniżej jedna kolumna
STATS_IN_ROW_FROM = 860  # cztery kafelki statystyk w jednym rzędzie
HERO_SIDE_BY_SIDE_FROM = 560  # karty „Analiza URL/HTML” obok siebie


class DashboardView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._fresh = True
        self._last_url: str | None = None
        self.hero = HeroModule()
        self.hero.analysis_requested.connect(lambda mode: context.navigate("new_audit", mode=mode))
        self._create_data_cards()

        self._grid = QGridLayout()
        self._grid.setSpacing(Spacing.GAP)
        self.content.addLayout(self._grid)
        self.content.addStretch(1)
        self.layout_mode = ""
        self._apply_layout("medium")

    def _load_audits(self) -> list[AuditSummary]:
        try:
            return list(self.context.repository.list_audits())
        except HistoryError:
            # Dashboard nie może zablokować startu aplikacji; szczegóły trafiają do dziennika.
            log.exception("Nie udało się wczytać audytów do Dashboardu")
            return []

    def _create_data_cards(self) -> None:
        """Karty zależne od historii: ostatni wynik, statystyki, ostatnie audyty, szybkie akcje."""
        now = datetime.now()
        audits = self._load_audits()
        self._last_url = next((a.target for a in audits if a.kind is AuditKind.URL), None)
        self.last_result = LastResultCard(audits[0] if audits else None, now)
        self.stats = StatsGrid(compute_stats(audits, now))
        self.recent = RecentAuditsCard(audits[:RECENT_LIMIT], now)
        self.quick_actions = QuickActionsCard()
        self._connect_signals()
        self._configure_quick_actions()

    def refresh(self) -> None:
        """Ponownie wczytuje historię (po zapisie, usunięciu lub imporcie audytu).

        Wymieniane są tylko karty zależne od historii, w tych samych miejscach siatki; moduł
        „Nowy audyt” i układ strony pozostają bez zmian.
        """
        names = ("last_result", "stats", "recent", "quick_actions")
        places: dict[str, tuple[int, int, int, int]] = {}
        for name in names:
            widget = getattr(self, name)
            # Typy PySide6 opisują wynik jako ``object``; w rzeczywistości to krotka czterech liczb.
            places[name] = cast(
                "tuple[int, int, int, int]", self._grid.getItemPosition(self._grid.indexOf(widget))
            )
            self._grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._create_data_cards()
        for name, (row, column, row_span, column_span) in places.items():
            card = getattr(self, name)
            self._grid.addWidget(card, row, column, row_span, column_span)
            card.show()
        if self._content_width > 0:
            self.stats.set_columns(4 if self._content_width >= STATS_IN_ROW_FROM else 2)
        # Nowe karty dostają rozmiar dopiero po pokazaniu: wymuszamy układ od razu oraz po
        # obsłużeniu zdarzeń pokazania, żeby zawijane teksty nie miały zbyt małej wysokości.
        self._relayout()
        QTimer.singleShot(0, self._relayout)

    def _relayout(self) -> None:
        for card in (self.last_result, self.stats, self.recent, self.quick_actions):
            layout = card.layout()
            if layout is not None:
                layout.activate()
        self.content.invalidate()
        self.content.activate()

    def activate(self, **params: object) -> None:
        # Widok jest używany wielokrotnie, więc przy każdym wejściu pokazuje aktualną historię
        # (pierwsze wejście następuje tuż po utworzeniu, więc dane są już świeże).
        if self._fresh:
            self._fresh = False
        else:
            self.refresh()

    def create_header_actions(self) -> list[QWidget]:
        # Etap 23: plakietka tylko przy danych przykładowych – nie przy prawdziwej historii.
        if isinstance(self.context.repository, DemoAuditRepository):
            return [demo_data_badge()]
        return []

    # --- Responsywność ---------------------------------------------------------------------

    def on_content_width_changed(self, width: int) -> None:
        mode = "wide" if width >= WIDE_FROM else "medium" if width >= MEDIUM_FROM else "narrow"
        if mode != self.layout_mode:
            self._apply_layout(mode)
        self.stats.set_columns(4 if width >= STATS_IN_ROW_FROM else 2)
        hero_width = width * 2 / 3 if mode == "wide" else width
        self.hero.set_compact(hero_width < HERO_SIDE_BY_SIDE_FROM)

    def _apply_layout(self, mode: str) -> None:
        cards = (self.hero, self.last_result, self.stats, self.recent, self.quick_actions)
        for card in cards:
            self._grid.removeWidget(card)
        if mode == "wide":
            columns = 3
            placements = [
                (self.hero, 0, 0, 1, 2),
                (self.last_result, 0, 2, 1, 1),
                (self.stats, 1, 0, 1, 3),
                (self.recent, 2, 0, 1, 2),
                (self.quick_actions, 2, 2, 1, 1),
            ]
        elif mode == "medium":
            columns = 2
            placements = [
                (self.hero, 0, 0, 1, 2),
                (self.stats, 1, 0, 1, 2),
                (self.last_result, 2, 0, 1, 1),
                (self.quick_actions, 2, 1, 1, 1),
                (self.recent, 3, 0, 1, 2),
            ]
        else:
            columns = 1
            order = (self.hero, self.stats, self.last_result, self.recent, self.quick_actions)
            placements = [(card, row, 0, 1, 1) for row, card in enumerate(order)]
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        for card, row, column, row_span, column_span in placements:
            self._grid.addWidget(card, row, column, row_span, column_span)
        self.layout_mode = mode

    # --- Akcje -----------------------------------------------------------------------------

    def _connect_signals(self) -> None:
        navigate = self.context.navigate
        self.last_result.details_requested.connect(
            lambda audit_id: navigate("history", audit_id=audit_id)
        )
        self.recent.audit_selected.connect(lambda audit_id: navigate("history", audit_id=audit_id))
        self.recent.show_all_requested.connect(lambda: navigate("history"))
        self.quick_actions.action_triggered.connect(self._on_quick_action)

    def _configure_quick_actions(self) -> None:
        tile = self.quick_actions.tiles["repeat_last"]
        if self._last_url is None:
            tile.setEnabled(False)
            tile.setToolTip("Brak wcześniejszych audytów adresów URL")
        else:
            tile.setToolTip(f"Otwiera formularz z adresem {self._last_url}")

    def _on_quick_action(self, key: str) -> None:
        if key == "repeat_last" and self._last_url:
            self.context.navigate("new_audit", mode="url", url=self._last_url)
        elif key == "paste_html":
            self.context.navigate("new_audit", mode="html", paste=True)
        elif key == "compare":
            self.context.navigate("comparisons")
        elif key == "open_data":
            self.open_path(user_data_dir(), is_dir=True)
