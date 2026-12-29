"""Etapy 21–22 w interfejsie: „Model AI” w Nowym audycie (domyślny, zmiana dla jednego audytu,
zamrożenie wyboru), statusy analizy, brak klucza, brak środków, anulowanie, ponowienie z historii
bez ponownego audytu, porównanie, Ustawienia → AI i API oraz układ okna.

Wszystkie zapytania AI trafiają do lokalnego ``FakeTransport``; klucze leżą w magazynie w
pamięci (``conftest``). Żaden test nie łączy się z prawdziwym API.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget
from tests.ai_analysis_fakes import (
    MemoryCredentialStore,
    analysis_payload,
    provider_reply,
    ready_record,
    selection,
)
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY, FakeTransport, response
from tests.report_fixtures import comparison_pair
from tests.test_history import snapshot

from audyt_stron.core.ai.analysis import AUDIT_SCOPE, AIAnalysisStatus, comparison_scope
from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.credentials import TARGETS
from audyt_stron.core.ai.http import HttpCancelled, HttpRequest
from audyt_stron.core.ai.presentation import GEMINI_BALANCE_NOTE
from audyt_stron.core.ai.storage import load_record, save_record
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.history.serialization import snapshot_checksum, snapshot_json
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.core.reporting import ReportSettings, generate_report
from audyt_stron.core.reporting.service import prepare_request
from audyt_stron.ui.ai_controller import SETTINGS_MODEL, SETTINGS_PROVIDER, AIServices
from audyt_stron.ui.ai_runner import AIRuntime
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.theme.tokens import Spacing
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.history import HistoryView
from audyt_stron.ui.views.history_detail import HistoricalAuditView
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.settings import SettingsView
from audyt_stron.ui.widgets.ai import NO_AI, AIAnalysisDialog, AIStatusPanel, selection_key
from audyt_stron.ui.widgets.ai_settings import OFFICIAL_LINKS, validate_key_text

HTML = "<!DOCTYPE html><html lang='pl'><head><title>Test</title></head><body><h1>A</h1></body>"
GEMINI_MODEL = {
    "name": "models/gemini-3.8-flash",
    "supportedGenerationMethods": ["generateContent"],
}
DEEPSEEK_MODELS = {"object": "list", "data": [{"id": "deepseek-flash", "object": "model"}]}


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.01)


@dataclass
class AIWindow:
    window: MainWindow
    transport: FakeTransport
    settings: QSettings
    history: HistoryRepository
    store: MemoryCredentialStore
    ini: Path

    @property
    def services(self) -> AIServices:
        return self.window.ai.services

    def new_audit(self) -> NewAuditView:
        self.window.navigate_to("new_audit", mode="html")
        view = self.window.view("new_audit")
        assert isinstance(view, NewAuditView)
        return view

    def page_panel(self) -> AIStatusPanel:
        view = self.window.view("page_result")
        assert isinstance(view, PageResultView)
        return view.ai_panel


@pytest.fixture
def ai_window(
    qapp: QApplication, tmp_path: Path, credential_store: MemoryCredentialStore
) -> Iterator[AIWindow]:
    ini = tmp_path / "settings.ini"
    settings = QSettings(str(ini), QSettings.Format.IniFormat)
    history = HistoryRepository(tmp_path / "history.sqlite3")
    transport = FakeTransport()
    runtime = AIRuntime(
        transport=transport,
        retry=RetryPolicy(max_retries=0),
        timeouts=AITimeouts(connect_s=2, read_s=10, total_s=20),
    )
    window = MainWindow(
        settings,
        history_repository=history,
        ai_services=AIServices(settings, runtime=runtime),
    )
    window.resize(1360, 860)
    window.show()
    qapp.processEvents()
    yield AIWindow(window, transport, settings, history, credential_store, ini)
    window.close()
    window.deleteLater()
    qapp.processEvents()


def save_keys(store: MemoryCredentialStore, *providers: str) -> None:
    keys = {"gemini": GEMINI_KEY, "deepseek": DEEPSEEK_KEY}
    for provider_id in providers:
        store.secrets[TARGETS[provider_id]] = keys[provider_id]


def run_html_audit(ai: AIWindow, qapp: QApplication, choice: str | None = None) -> NewAuditView:
    view = ai.new_audit()
    if choice is not None:
        assert view.ai_selector is not None
        index = view.ai_selector.combo.findData(choice)
        assert index >= 0
        view.ai_selector.combo.setCurrentIndex(index)
    view.html_edit.setPlainText(HTML)
    view.start_button.click()
    wait_until(qapp, lambda: ai.window.current_key == "page_result")
    return view


def wait_ai(ai: AIWindow, qapp: QApplication, panel: AIStatusPanel) -> Any:
    def done() -> bool:
        state = panel.current_state()
        return state is not None and not state.active

    wait_until(qapp, done)
    state = panel.current_state()
    assert state is not None
    return state


def visible_texts(root: QWidget) -> str:
    return "\n".join(label.text() for label in root.findChildren(QLabel))


# --- Nowy audyt: „Model AI” ------------------------------------------------------------------


def test_selector_shows_default_and_override_does_not_change_settings(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini", "deepseek")
    ai.services.set_default(selection("deepseek"))
    view = ai.new_audit()
    selector = view.ai_selector
    assert selector is not None
    assert selector.combo.currentData() == "deepseek:deepseek-flash"
    assert selector.combo.findData(NO_AI) >= 0
    labels = [selector.combo.itemText(index) for index in range(selector.combo.count())]
    assert "Gemini 3.8 Flash (Google Gemini)" in labels
    assert "DeepSeek V4.1 Flash (DeepSeek)" in labels and "Bez analizy AI" in labels
    ai.transport.outcomes.append(provider_reply("gemini", analysis_payload()))
    run_html_audit(ai, qapp, "gemini:gemini-3.8-flash")
    state = wait_ai(ai, qapp, ai.page_panel())
    assert state.status is AIAnalysisStatus.READY
    assert state.selection == selection("gemini")
    assert "generativelanguage" in ai.transport.requests[0].url
    # Zmiana dotyczyła tylko jednego audytu: ustawienie globalne i kolejny formularz – bez zmian.
    assert ai.settings.value(SETTINGS_PROVIDER) == "deepseek"
    assert ai.new_audit().ai_selector is not None
    assert view.ai_selector is not None
    assert view.ai_selector.combo.currentData() == "deepseek:deepseek-flash"


def test_selection_is_frozen_at_click(ai_window: AIWindow, qapp: QApplication) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini", "deepseek")
    gate = CancelToken()

    def slow_reply(_request: HttpRequest, _cancel: CancelToken | None) -> Any:
        deadline = time.monotonic() + 10
        while not gate.cancelled and time.monotonic() < deadline:
            time.sleep(0.01)
        return provider_reply("gemini", analysis_payload())

    ai.transport.outcomes.append(slow_reply)
    view = ai.new_audit()
    view.html_edit.setPlainText(HTML)
    view.start_button.click()  # domyślnie Gemini – wybór zamrożony teraz
    ai.services.set_default(selection("deepseek"))  # zmiana ustawień w trakcie zadania
    wait_until(qapp, lambda: ai.window.current_key == "page_result")
    gate.cancel()
    state = wait_ai(ai, qapp, ai.page_panel())
    assert state.status is AIAnalysisStatus.READY and state.selection == selection("gemini")
    assert len(ai.transport.requests) == 1
    assert "generativelanguage" in ai.transport.requests[0].url


def test_missing_key_shows_configure_message_and_sends_nothing(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    view = ai.new_audit()
    selector = view.ai_selector
    assert selector is not None
    assert "Skonfiguruj klucz API" in selector.hint.text()
    assert "brak zapisanego klucza API Gemini" in selector.hint.text()
    assert not selector.settings_button.isHidden()
    run_html_audit(ai, qapp)
    panel = ai.page_panel()
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.NOT_CONFIGURED
    assert state.title == "Skonfiguruj klucz API"
    assert "Brak zapisanego klucza API Gemini." in state.message
    assert not panel.settings_button.isHidden() and panel.view_button.isHidden()
    assert ai.transport.requests == []  # bez klucza – bez płatnego zapytania
    assert state.selection == selection("gemini")  # bez przełączenia na DeepSeek
    record = load_record(ai.history, panel.audit_id)
    assert record is not None and record.status is AIAnalysisStatus.NOT_CONFIGURED
    panel.settings_button.click()
    assert ai.window.current_key == "settings"
    settings_view = ai.window.view("settings")
    assert isinstance(settings_view, SettingsView) and settings_view.ai_card is not None


def test_no_ai_option_runs_audit_without_ai(ai_window: AIWindow, qapp: QApplication) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini")
    run_html_audit(ai, qapp, NO_AI)
    panel = ai.page_panel()
    state = panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.DISABLED
    assert panel.retry_button.text() == "Generuj analizę AI"
    assert ai.transport.requests == []
    source = ai.window.current_report_source()
    assert source is not None
    output = generate_report(prepare_request(source, ReportSettings(), ai.history))
    assert "Interpretacja AI" not in output.html


def test_ready_analysis_can_be_viewed_and_is_in_current_report(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "deepseek")
    ai.services.set_default(selection("deepseek"))
    ai.transport.outcomes.append(provider_reply("deepseek", analysis_payload()))
    run_html_audit(ai, qapp)
    panel = ai.page_panel()
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.READY and panel.status.text() == "Gotowa"
    assert not panel.view_button.isHidden() and panel.cancel_button.isHidden()
    assert "Tokeny: wejście 12" in panel.usage.text() and "wywołania: 1" in panel.usage.text()
    dialog = panel.show_analysis()
    assert isinstance(dialog, AIAnalysisDialog)
    texts = visible_texts(dialog)
    assert "Uzupełnij teksty alternatywne" in texts and "Podsumowanie dla klienta" in texts
    dialog.copy()
    clipboard = QApplication.clipboard().text()
    assert "Witryna ma solidne podstawy" in clipboard and DEEPSEEK_KEY not in clipboard
    dialog.close()
    source = ai.window.current_report_source()
    assert source is not None and source.ai is not None and source.ai.ready
    output = generate_report(prepare_request(source, ReportSettings(), ai.history))
    assert "Interpretacja AI" in output.html


def test_no_balance_shows_top_up_message_without_switching(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini", "deepseek")
    ai.transport.outcomes.append(response(402, {"error": {"message": "prepay depleted"}}))
    run_html_audit(ai, qapp)
    panel = ai.page_panel()
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.NO_BALANCE and panel.status.text() == "Brak środków"
    assert state.title == "Doładuj API AI!"
    assert state.message == (
        "Brak środków na koncie Gemini. Doładuj saldo providera i spróbuj ponownie."
    )
    assert "Doładuj API AI!" in panel.headline.text()
    assert len(ai.transport.requests) == 1
    assert "deepseek" not in ai.transport.requests[0].url  # bez automatycznego fallbacku
    assert not panel.retry_button.isHidden()


def test_running_analysis_can_be_cancelled(ai_window: AIWindow, qapp: QApplication) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini")
    started = CancelToken()

    def blocking(_request: HttpRequest, cancel: CancelToken | None) -> Any:
        started.cancel()
        deadline = time.monotonic() + 10
        while cancel is not None and not cancel.cancelled and time.monotonic() < deadline:
            time.sleep(0.01)
        raise HttpCancelled()

    ai.transport.outcomes.append(blocking)
    run_html_audit(ai, qapp)
    panel = ai.page_panel()
    wait_until(qapp, lambda: started.cancelled)
    state = panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.RUNNING
    assert panel.status.text() == "Generowanie" and not panel.cancel_button.isHidden()
    panel.cancel_button.click()
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.CANCELLED and panel.status.text() == "Anulowano"
    assert ai.history.get(panel.audit_id) is not None  # audyt zapisany niezależnie od AI
    wait_until(qapp, lambda: ai.window.ai.running_threads() == 0)


# --- historia i porównanie -------------------------------------------------------------------


def test_retry_from_history_uses_saved_snapshot_and_keeps_good_analysis(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini", "deepseek")
    saved = snapshot(audit_id="historyczny")
    ai.history.save(saved)
    save_record(ai.history, ready_record(saved))
    checksum = snapshot_checksum(snapshot_json(saved))
    ai.window.navigate_to("history_detail", audit_id="historyczny")
    view = ai.window.view("history_detail")
    assert isinstance(view, HistoricalAuditView)
    panel = view.ai_panel
    state = panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.READY
    assert ai.transport.requests == []  # otwarcie historii nie generuje analizy
    ai.transport.outcomes.append(provider_reply("deepseek", analysis_payload()))
    assert panel.retry(selection("deepseek"))
    assert not ai.window.runner.busy  # bez crawlera, Lighthouse, axe-core i scoringu
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.READY and state.selection == selection("deepseek")
    stored = load_record(ai.history, "historyczny")
    assert stored is not None and stored.selection == selection("deepseek")
    # Nieudana próba nie usuwa wcześniejszej gotowej analizy.
    ai.transport.outcomes.append(response(503, {"error": {"message": "busy"}}))
    assert panel.retry(selection("gemini"))
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.FAILED
    assert state.title == "Usługa AI chwilowo niedostępna"
    assert state.analysis is not None and not panel.view_button.isHidden()
    assert "wcześniejsza analiza" in panel.message.text()
    kept = load_record(ai.history, "historyczny")
    assert kept is not None and kept.ready and kept.selection == selection("deepseek")
    loaded = ai.history.get("historyczny")
    assert loaded is not None and snapshot_checksum(snapshot_json(loaded)) == checksum


def test_comparison_analysis_is_generated_on_request(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini")
    before, after, result = comparison_pair()
    ai.history.save(before)
    ai.history.save(after)
    ai.window.navigate_to("comparisons")
    view = ai.window.view("comparisons")
    assert isinstance(view, ComparisonsView)
    view.set_result(result)
    panel = view.ai_panel
    state = panel.current_state()
    assert state is not None and state.status is AIAnalysisStatus.DISABLED
    assert panel.retry_button.text() == "Generuj analizę AI" and ai.transport.requests == []
    ai.transport.outcomes.append(provider_reply("gemini", analysis_payload(comparison=True)))
    assert panel.retry(selection("gemini"))
    state = wait_ai(ai, qapp, panel)
    assert state.status is AIAnalysisStatus.READY
    scope = comparison_scope(before.audit_id)
    stored = load_record(ai.history, after.audit_id, scope)
    assert stored is not None and stored.analysis is not None
    assert stored.analysis.comparison is not None
    assert load_record(ai.history, after.audit_id, AUDIT_SCOPE) is None


def test_deleting_audit_removes_its_ai_analysis(
    ai_window: AIWindow, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    ai = ai_window
    saved = snapshot(audit_id="do-usuniecia")
    ai.history.save(saved)
    save_record(ai.history, ready_record(saved))
    state = ai.window.ai.state("do-usuniecia")
    assert state.status is AIAnalysisStatus.READY  # odczyt z historii, zapamiętany w sesji
    ai.window.navigate_to("history")
    qapp.processEvents()
    view = ai.window.view("history")
    assert isinstance(view, HistoryView)
    view.select_audit("do-usuniecia")
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
    )
    view.delete_selected()
    assert ai.history.get("do-usuniecia") is None
    assert load_record(ai.history, "do-usuniecia") is None  # kaskada w bazie
    assert ai.window.ai.state("do-usuniecia").status is AIAnalysisStatus.DISABLED


# --- Ustawienia → AI i API -------------------------------------------------------------------


def settings_view(ai: AIWindow) -> SettingsView:
    ai.window.navigate_to("settings", section="ai")
    view = ai.window.view("settings")
    assert isinstance(view, SettingsView) and view.ai_card is not None
    return view


def test_settings_save_change_and_delete_key_without_showing_it(ai_window: AIWindow) -> None:
    ai = ai_window
    view = settings_view(ai)
    assert view.ai_card is not None
    row = view.ai_card.rows["gemini"]
    assert row.key_badge.text() == "Brak klucza" and row.save_button.text() == "Zapisz klucz"
    assert not row.test_button.isEnabled()
    row.key_input.setText(GEMINI_KEY)
    assert row.key_input.echoMode() == row.key_input.EchoMode.Password
    assert row.save_key()
    assert ai.store.secrets == {"AudytowanieStronPublic/AI/Gemini": GEMINI_KEY}
    assert row.key_input.text() == ""  # klucz nie zostaje w polu
    assert row.key_badge.text() == "Klucz zapisany" and row.save_button.text() == "Zmień klucz"
    assert GEMINI_KEY[-4:] in row.key_info.text()
    texts = visible_texts(ai.window)
    assert GEMINI_KEY not in texts and GEMINI_KEY[:12] not in texts
    ai.settings.sync()
    ini = ai.ini.read_text(encoding="utf-8") if ai.ini.exists() else ""
    assert GEMINI_KEY not in ini and "AIza" not in ini
    assert row.delete_key(confirm=False)
    assert ai.store.secrets == {} and row.key_badge.text() == "Brak klucza"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "Wklej klucz API."),
        ("abc def ghijklmnopqrstu", "spacji"),
        ("krotki", "długość"),
        ("klucz-z-polskim-znakiem-ą-123456", "niedozwolone"),
    ],
)
def test_key_input_is_validated_locally(text: str, problem: str) -> None:
    result = validate_key_text(text)
    assert result is not None and problem in result
    assert validate_key_text(GEMINI_KEY) is None


def test_invalid_key_is_not_saved(ai_window: AIWindow) -> None:
    ai = ai_window
    view = settings_view(ai)
    assert view.ai_card is not None
    row = view.ai_card.rows["deepseek"]
    row.key_input.setText("za krótki")
    assert not row.save_key() and ai.store.secrets == {}


def test_connection_test_gemini_is_free_and_explains_balance(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "gemini")
    view = settings_view(ai)
    assert view.ai_card is not None
    row = view.ai_card.rows["gemini"]
    row.refresh()
    ai.transport.outcomes.append(response(200, GEMINI_MODEL))
    assert row.test_connection()
    wait_until(qapp, lambda: not ai.window.ai.tester.busy)
    qapp.processEvents()
    assert row.connection_title.text() == "Połączenie działa"
    assert GEMINI_BALANCE_NOTE in row.connection.text()
    assert [item.method for item in ai.transport.requests] == ["GET"]  # bez generowania


def test_connection_test_deepseek_shows_balance_state(
    ai_window: AIWindow, qapp: QApplication
) -> None:
    ai = ai_window
    save_keys(ai.store, "deepseek")
    view = settings_view(ai)
    assert view.ai_card is not None
    row = view.ai_card.rows["deepseek"]
    row.refresh()
    ai.transport.outcomes += [
        response(200, DEEPSEEK_MODELS),
        response(200, {"is_available": True, "balance_infos": []}),
    ]
    assert row.test_connection()
    wait_until(qapp, lambda: not ai.window.ai.tester.busy)
    qapp.processEvents()
    assert row.balance.text() == "Saldo: Środki dostępne" and not row.balance.isHidden()
    ai.transport.outcomes += [
        response(200, DEEPSEEK_MODELS),
        response(200, {"is_available": False, "balance_infos": []}),
    ]
    assert row.test_connection()
    wait_until(qapp, lambda: not ai.window.ai.tester.busy)
    qapp.processEvents()
    assert row.connection_title.text() == "Doładuj API AI!"
    assert row.connection.text().startswith(
        "Brak środków na koncie DeepSeek. Doładuj saldo providera i spróbuj ponownie."
    )
    assert row.balance.text() == "Saldo: Brak środków"
    assert {item.method for item in ai.transport.requests} == {"GET"}


def test_default_model_is_saved_as_ids_only(ai_window: AIWindow) -> None:
    ai = ai_window
    view = settings_view(ai)
    card = view.ai_card
    assert card is not None
    index = card.default_model.findData("deepseek:deepseek-flash")
    card.default_model.setCurrentIndex(index)
    assert ai.settings.value(SETTINGS_PROVIDER) == "deepseek"
    assert ai.settings.value(SETTINGS_MODEL) == "deepseek-flash"
    assert ai.services.default_selection() == selection("deepseek")
    new_audit = ai.new_audit()
    assert new_audit.ai_selector is not None
    assert new_audit.ai_selector.combo.currentData() == selection_key(selection("deepseek"))


def test_unknown_default_in_settings_falls_back_to_gemini(ai_window: AIWindow) -> None:
    ai = ai_window
    ai.settings.setValue(SETTINGS_PROVIDER, "nieznany")
    assert ai.services.default_selection() == selection("gemini")


def test_only_official_links_are_offered(ai_window: AIWindow) -> None:
    allowed = (
        "aistudio.google.com",
        "ai.google.dev",
        "platform.deepseek.com",
        "api-docs.deepseek.com",
    )
    for links in OFFICIAL_LINKS.values():
        for _title, url in links:
            parts = urlsplit(url)
            assert parts.scheme == "https" and parts.hostname in allowed
    view = settings_view(ai_window)
    assert view.ai_card is not None
    row = view.ai_card.rows["gemini"]
    assert not row.open_link("https://example.com/klucze")  # spoza listy – nie jest otwierany


# --- układ i sprzątanie -----------------------------------------------------------------------


@pytest.mark.parametrize("size", [(1360, 860), (980, 640)])
def test_ai_widgets_do_not_widen_views(
    ai_window: AIWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    """Elementy AI nie poszerzają widoków ponad stan bez AI (brak przewijania w poziomie).

    Testy działają na platformie „offscreen” bez fontów systemowych (szersze glify), więc
    porównujemy z tym samym widokiem bez AI, a nie z absolutną szerokością okna; zrzuty ekranu
    z fontami Windows sprawdzają rozmiary 1360×860 i 980×640 bezwzględnie.
    """
    ai = ai_window
    save_keys(ai.store, "gemini")
    ai.window.resize(*size)
    view = ai.new_audit()
    qapp.processEvents()
    plain = NewAuditView(replace(ai.window.context, ai=None, start_ai_audit=None))
    plain.resize(view.size())
    assert plain.ai_selector is None
    baseline = max(plain.canvas.minimumSizeHint().width(), view.scroll_area.viewport().width())
    assert view.canvas.minimumSizeHint().width() <= baseline
    plain.deleteLater()
    settings = settings_view(ai)
    qapp.processEvents()
    assert settings.ai_card is not None
    others = (settings.data_card, settings.tools_card, settings.shortcuts_card, settings.about_card)
    widest = max(card.minimumSizeHint().width() for card in others)
    allowed = max(widest, settings.content_width())
    assert settings.ai_card.minimumSizeHint().width() <= allowed
    ai.transport.outcomes.append(provider_reply("gemini", analysis_payload()))
    run_html_audit(ai, qapp)
    panel = ai.page_panel()
    wait_ai(ai, qapp, panel)
    result = ai.window.view("page_result")
    assert isinstance(result, PageResultView)
    qapp.processEvents()
    with_panel = result.canvas.minimumSizeHint().width()
    panel.hide()
    without = result.canvas.minimumSizeHint().width()
    panel.show()
    assert with_panel <= max(without, result.content_width() + 2 * Spacing.PAGE_H)


def test_closing_window_cancels_running_analysis(
    qapp: QApplication, tmp_path: Path, credential_store: MemoryCredentialStore
) -> None:
    save_keys(credential_store, "gemini")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    started = CancelToken()

    def blocking(_request: HttpRequest, cancel: CancelToken | None) -> Any:
        started.cancel()
        deadline = time.monotonic() + 10
        while cancel is not None and not cancel.cancelled and time.monotonic() < deadline:
            time.sleep(0.01)
        raise HttpCancelled()

    runtime = AIRuntime(transport=FakeTransport(blocking), retry=RetryPolicy(max_retries=0))
    window = MainWindow(
        settings,
        history_repository=HistoryRepository(tmp_path / "history.sqlite3"),
        ai_services=AIServices(settings, runtime=runtime),
    )
    window.show()
    window.start_audit(
        AuditRequest(AuditKind.HTML, HTML, tuple(AuditCategory)), selection("gemini")
    )
    wait_until(qapp, lambda: started.cancelled)
    began = time.monotonic()
    window.close()
    assert time.monotonic() - began < 10
    assert window.ai.running_threads() == 0
    window.deleteLater()
    qapp.processEvents()
