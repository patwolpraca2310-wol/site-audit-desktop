"""Etap 23: testy regresji dla błędów znalezionych podczas kontroli jakości.

Każdy test opisuje błąd, który występował w wersji 2.2.0 (szczegóły w PROJECT_NOTES):

* Dashboard pokazywał plakietkę „Dane demonstracyjne” („statystyki są przykładowe”) także przy
  prawdziwej historii audytów,
* lista porównań pokazywała surową wartość „site” zamiast „Witryna”,
* przejście do Ustawień → AI i API chowało nagłówek karty nad krawędzią okna,
* (pozostałe błędy mają testy przy swoich modułach: ``test_browser`` – profile Playwright w %TEMP%
  po nieudanym uruchomieniu przeglądarki; ``test_optimizations`` – blokada GUI przy zapisie).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel

from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.ui.main_window import MainWindow


def header_texts(window: MainWindow) -> list[str]:
    window.navigate_to("dashboard")
    return [
        widget.text()
        for widget in window.view("dashboard").header_actions()
        if isinstance(widget, QLabel)
    ]


def test_demo_badge_only_for_demonstration_data(qapp: QApplication, tmp_path: Path) -> None:
    demo = MainWindow(QSettings(str(tmp_path / "a.ini"), QSettings.Format.IniFormat))
    history = HistoryRepository(tmp_path / "history.sqlite3")
    real = MainWindow(
        QSettings(str(tmp_path / "b.ini"), QSettings.Format.IniFormat),
        repository=history,
        history_repository=history,
    )
    try:
        assert header_texts(demo) == ["Dane demonstracyjne"]
        assert "Dane demonstracyjne" not in header_texts(real)
    finally:
        for window in (demo, real):
            window.close()
            window.deleteLater()
        qapp.processEvents()


def test_comparison_selector_uses_polish_audit_kind(qapp: QApplication, tmp_path: Path) -> None:
    from tests.report_fixtures import comparison_pair

    from audyt_stron.ui.views.comparisons import ComparisonsView

    before, after, _result = comparison_pair()
    history = HistoryRepository(tmp_path / "history.sqlite3")
    history.save(before)
    history.save(after)
    window = MainWindow(
        QSettings(str(tmp_path / "c.ini"), QSettings.Format.IniFormat),
        repository=history,
        history_repository=history,
    )
    try:
        window.navigate_to("comparisons")
        view = window.view("comparisons")
        assert isinstance(view, ComparisonsView)
        labels = [view.before.itemText(index) for index in range(view.before.count())]
        assert labels and all(label.endswith("· Witryna") for label in labels)
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_settings_ai_section_shows_card_header(qapp: QApplication, tmp_path: Path) -> None:
    from audyt_stron.ui.views.settings import SettingsView

    window = MainWindow(QSettings(str(tmp_path / "d.ini"), QSettings.Format.IniFormat))
    try:
        window.resize(980, 640)
        window.show()
        window.navigate_to("settings")
        view = window.view("settings")
        assert isinstance(view, SettingsView)
        view.scroll_area.verticalScrollBar().setValue(400)
        window.navigate_to("settings", section="ai")
        qapp.processEvents()
        assert view.scroll_area.verticalScrollBar().value() == 0
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()
