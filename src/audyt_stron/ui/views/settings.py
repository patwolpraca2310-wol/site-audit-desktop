"""Ustawienia: AI i API (Etap 22), dane aplikacji na dysku, narzędzia pomiarów (Lighthouse,
axe-core), skróty klawiszowe i informacje o programie."""

from __future__ import annotations

import platform

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import Qt, qVersion
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from audyt_stron import __version__
from audyt_stron.config import APP_AI_NOTE, APP_NAME, APP_SUMMARY
from audyt_stron.core.a11y.axe import AXE_DIR, axe_available, axe_version
from audyt_stron.core.net.browser_fetcher import INSTALL_HINT as BROWSER_INSTALL_HINT
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.perf.tools import LighthouseTools, tools_dir, tools_help
from audyt_stron.paths import is_frozen, log_file_path, settings_file_path, user_data_dir
from audyt_stron.ui.theme.tokens import Spacing
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.widgets.ai_settings import AISettingsCard
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import ElidedLabel, make_label
from audyt_stron.ui.widgets.surfaces import AppLogo, Card, IconBadge, SectionHeader

TWO_COLUMNS_FROM = 900
_SHORTCUTS = (
    (("Ctrl", "N"), "Nowy audyt – z każdego miejsca programu"),
    (("Ctrl", "1 … 6"), "Przejście do sekcji: Dashboard, Nowy audyt, … Ustawienia"),
    (("Enter",), "Rozpoczęcie audytu w formularzu adresu URL"),
    (("Esc",), "Anulowanie trwającego audytu (widok postępu)"),
    (("Tab",), "Przechodzenie między elementami okna"),
    (("Ctrl", "Q"), "Zamknięcie programu"),
)


class SettingsView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.ai_card: AISettingsCard | None = None
        if context.ai is not None:
            self.ai_card = AISettingsCard(context.ai, context.notify)
            self.content.addWidget(self.ai_card)
        self.data_card = self._build_data_card()
        self.tools_card = self._build_tools_card()
        self.shortcuts_card = self._build_shortcuts_card()
        self.about_card = self._build_about_card()
        self._grid = QGridLayout()
        self._grid.setSpacing(Spacing.GAP)
        self.content.addLayout(self._grid)
        self.content.addStretch(1)
        self._wide: bool | None = None
        self._arrange(wide=True)

    def activate(self, **params: object) -> None:
        if self.ai_card is None:
            return
        self.ai_card.refresh()
        if params.get("section") == "ai":
            # Karta AI jest pierwsza – początek widoku pokazuje jej nagłówek (ensureWidgetVisible
            # przewijał wysoką kartę tak, że nagłówek chował się nad krawędzią okna).
            self.scroll_area.verticalScrollBar().setValue(0)

    def shutdown(self) -> None:
        if self.context.ai is not None:
            self.context.ai.tester.shutdown()

    def on_content_width_changed(self, width: int) -> None:
        if self.ai_card is not None:
            self.ai_card.arrange(width)
        self._arrange(wide=width >= TWO_COLUMNS_FROM)

    def _arrange(self, *, wide: bool) -> None:
        if wide == self._wide:
            return
        cards = (self.data_card, self.shortcuts_card, self.tools_card, self.about_card)
        for card in cards:
            self._grid.removeWidget(card)
        if wide:
            self._grid.addWidget(self.data_card, 0, 0)
            self._grid.addWidget(self.shortcuts_card, 0, 1)
            self._grid.addWidget(self.tools_card, 1, 0, 1, 2)
            self._grid.addWidget(self.about_card, 2, 0, 1, 2)
        else:
            for row, card in enumerate(cards):
                self._grid.addWidget(card, row, 0)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1 if wide else 0)
        self._wide = wide

    def _build_data_card(self) -> Card:
        card = Card()
        card.body.addWidget(
            SectionHeader("Dane aplikacji", "Ustawienia i dziennik są zapisywane na tym komputerze")
        )
        card.body.addSpacing(6)
        for icon, label, path, is_dir in (
            ("folder", "Folder danych", user_data_dir(), True),
            ("reports", "Dziennik aplikacji", log_file_path(), False),
            ("settings", "Ustawienia okna", settings_file_path(), False),
        ):
            row = QHBoxLayout()
            row.setSpacing(14)
            row.addWidget(IconBadge(icon, tone="info", size=38, icon_size=18))
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(make_label(label, "stat-label"))
            texts.addWidget(ElidedLabel(str(path), "caption", elide=Qt.TextElideMode.ElideMiddle))
            row.addLayout(texts, 1)
            button = Button("Otwórz", tooltip=f"Otwórz: {path}")
            button.clicked.connect(
                lambda _checked=False, path=path, is_dir=is_dir: self.open_path(path, is_dir=is_dir)
            )
            row.addWidget(button)
            card.body.addLayout(row)
        card.body.addStretch(1)
        return card

    def _build_tools_card(self) -> Card:
        """Stan narzędzi Etapów 8–9 – błędy konfiguracji są pokazywane wprost."""
        card = Card()
        card.body.addWidget(
            SectionHeader(
                "Narzędzia pomiarów",
                "Lighthouse (wydajność) i axe-core (dostępność) na przeglądarce Chromium",
            )
        )
        card.body.addSpacing(6)
        self.tools_grid = QGridLayout()
        self.tools_grid.setHorizontalSpacing(16)
        self.tools_grid.setVerticalSpacing(8)
        card.body.addLayout(self.tools_grid)
        self.tools_problems = make_label("", "secondary", tone="warning", wrap=True)
        self.tools_problems.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(self.tools_problems)
        refresh = Button("Sprawdź ponownie", tooltip="Wykryj narzędzia jeszcze raz")
        refresh.clicked.connect(lambda _checked=False: self.refresh_tools(refresh=True))
        row = QHBoxLayout()
        self.tools_help = make_label(tools_help(is_frozen()), "caption", wrap=True)
        row.addWidget(self.tools_help, 1)
        row.addWidget(refresh)
        card.body.addLayout(row)
        self.refresh_tools()
        return card

    def refresh_tools(self, *, refresh: bool = False) -> None:
        tools = LighthouseTools.detect(refresh=refresh)
        while self.tools_grid.count():
            item = self.tools_grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        rows = (
            ("Node.js", tools.node_version or "nie znaleziono", tools.node or ""),
            (
                "Lighthouse",
                tools.lighthouse_version or "nie zainstalowano",
                tools.cli or str(tools_dir() / "node"),
            ),
            ("Chromium", tools.chrome_version or "nie znaleziono", tools.chrome or ""),
            (
                "axe-core",
                axe_version() if axe_available() else "brak pliku",
                str(AXE_DIR),
            ),
            (
                "Playwright",
                "zainstalowany" if BrowserFetcher.is_available() else "nie zainstalowano",
                "renderowanie stron i axe-core",
            ),
        )
        for index, (name, version, path) in enumerate(rows):
            self.tools_grid.addWidget(make_label(name, "stat-label"), index, 0)
            self.tools_grid.addWidget(make_label(version, "info-value"), index, 1)
            self.tools_grid.addWidget(
                ElidedLabel(path, "caption", elide=Qt.TextElideMode.ElideMiddle), index, 2
            )
        self.tools_grid.setColumnStretch(2, 1)
        problems = list(tools.problems)
        if not BrowserFetcher.is_available():
            problems.append(
                BROWSER_INSTALL_HINT
                if is_frozen()
                else "Brak Playwright: pip install playwright, potem playwright install chromium."
            )
        self.tools_problems.setText("\n".join(problems))
        self.tools_problems.setVisible(bool(problems))

    def _build_shortcuts_card(self) -> Card:
        card = Card()
        card.body.addWidget(
            SectionHeader("Skróty klawiszowe", "Najważniejsze funkcje bez sięgania po mysz")
        )
        card.body.addSpacing(6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        for row, (keys, description) in enumerate(_SHORTCUTS):
            key_row = QHBoxLayout()
            key_row.setSpacing(4)
            for index, key in enumerate(keys):
                if index:
                    key_row.addWidget(make_label("+", "caption"))
                key_row.addWidget(make_label(key, "kbd"))
            key_row.addStretch(1)
            grid.addLayout(key_row, row, 0)
            grid.addWidget(make_label(description, "secondary", wrap=True), row, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addStretch(1)
        return card

    def _build_about_card(self) -> Card:
        """„O programie” (Etap 25): nazwa, wersja, opis, rola AI, technologie i rodzaj wydania."""
        card = Card()
        card.body.addWidget(SectionHeader("O programie"))
        card.body.addSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(AppLogo(56), 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        self.about_name = make_label(APP_NAME, "card-title")
        texts.addWidget(self.about_name)
        self.about_version = make_label(f"Wersja {__version__}", "info-value", selectable=True)
        texts.addWidget(self.about_version)
        self.about_summary = make_label(APP_SUMMARY, "secondary", wrap=True)
        texts.addWidget(self.about_summary)
        self.about_ai = make_label(APP_AI_NOTE, "caption", wrap=True)
        texts.addWidget(self.about_ai)
        edition = "wydanie Windows (EXE)" if is_frozen() else "uruchomienie ze źródeł"
        technologies = (
            f"Python {platform.python_version()} · Qt {qVersion()} · PySide6 {pyside_version}"
            f" · {edition}"
        )
        self.about_technologies = make_label(technologies, "caption", selectable=True)
        texts.addWidget(self.about_technologies)
        row.addLayout(texts, 1)
        about_qt = Button(
            "Informacje o Qt", variant="ghost", tooltip="Wersja i licencja biblioteki Qt"
        )
        about_qt.clicked.connect(lambda _checked=False: QApplication.aboutQt())
        row.addWidget(about_qt, 0, Qt.AlignmentFlag.AlignVCenter)
        card.body.addLayout(row)
        return card
