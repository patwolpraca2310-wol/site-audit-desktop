"""Informacja o danych przekazywanych do zewnętrznych modeli AI musi zgadzać się z tym, co
faktycznie opuszcza komputer. Test buduje prawdziwe zapytanie analizy AI (bez sieci) i porównuje
je z opisem pokazywanym w interfejsie. Żadne prawdziwe dane nie trafiają do modeli."""

from __future__ import annotations

import json

from PySide6.QtWidgets import QApplication, QLabel
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY
from tests.report_fixtures import site_snapshot
from tests.test_ai_context import PRIVATE, SELECTOR, SNIPPET, with_private_data
from tests.test_ai_ui import AIWindow, ai_window, save_keys, visible_texts  # noqa: F401

from audyt_stron.core.ai.audit_context import build_audit_context
from audyt_stron.core.ai.disclosure import FULL_NOTICE, NOTICE_TITLE, SHORT_NOTICE
from audyt_stron.core.ai.prompts import analysis_request
from audyt_stron.ui.widgets.ai import NO_AI, AIModelDialog

#: Jedyne sekcje kontekstu wysyłanego do modelu. Dodanie nowej sekcji (np. surowego HTML)
#: wymaga świadomej zmiany tej listy oraz tekstu w ``core/ai/disclosure.py``.
DOCUMENTED_SECTIONS = {
    "format_version",
    "audit",
    "deterministic_summary",
    "score",
    "coverage",
    "priorities",
    "top_problems",
    "quick_wins",
    "strengths",
    "repair_plan",
    "categories",
    "performance",
    "accessibility",
    "ux",
    "site",
    "comparison",
    "context_limits",
}


def test_request_sent_to_model_matches_the_notice() -> None:
    snapshot = with_private_data(site_snapshot())
    context = build_audit_context(snapshot, secrets=(GEMINI_KEY, DEEPSEEK_KEY))
    assert set(context.payload) <= DOCUMENTED_SECTIONS
    request = analysis_request(context)
    sent = json.dumps(request.__dict__, default=str, ensure_ascii=False)
    # Opis „co jest wysyłane”: adres i nazwa strony oraz wybrane ustalenia.
    assert snapshot.target in sent
    assert snapshot.findings[0].rule_id in sent or snapshot.findings[0].title.split()[0] in sent
    # Opis „czego nie wysyłamy”: klucze, ciasteczka, tokeny, lokalne ścieżki, kod i selektory.
    for forbidden in (GEMINI_KEY, DEEPSEEK_KEY, SNIPPET, SELECTOR, *PRIVATE):
        assert forbidden not in sent
    assert "tajne-ciasteczko-123" not in sent
    assert "supersekretnytoken123" not in sent
    assert "Jan Kowalski" not in sent


def test_notice_names_providers_and_mentions_local_alternative() -> None:
    text = " ".join(FULL_NOTICE)
    for expected in ("Gemini", "DeepSeek", "Bez analizy AI", "kluczy API", "ciasteczek"):
        assert expected in text
    assert "zewnętrznego dostawcy" in SHORT_NOTICE
    assert "Ustawienia" in SHORT_NOTICE


def test_settings_card_shows_full_notice(ai_window: AIWindow, qapp: QApplication) -> None:  # noqa: F811
    ai_window.window.navigate_to("settings", section="ai")
    qapp.processEvents()
    texts = visible_texts(ai_window.window.view("settings"))
    assert NOTICE_TITLE in texts
    for paragraph in FULL_NOTICE:
        assert paragraph in texts


def test_selector_shows_notice_only_when_ai_will_run(
    ai_window: AIWindow,  # noqa: F811
) -> None:
    ai = ai_window
    view = ai.new_audit()
    selector = view.ai_selector
    assert selector is not None
    # Domyślny model bez zapisanego klucza: zapytanie nie zostanie wysłane, więc bez ostrzeżenia.
    assert selector.privacy.isHidden()
    save_keys(ai.store, "gemini", "deepseek")
    selector.reset_to_default()
    assert not selector.privacy.isHidden()
    assert selector.privacy.text() == SHORT_NOTICE
    selector.select(None)
    assert selector.current_selection() is None
    assert selector.privacy.isHidden()
    index = selector.combo.findData(NO_AI)
    assert index >= 0


def test_retry_dialog_shows_notice(ai_window: AIWindow, qapp: QApplication) -> None:  # noqa: F811
    ai = ai_window
    save_keys(ai.store, "gemini")
    dialog = AIModelDialog(
        ai.services,
        ai.services.default_selection(),
        comparison=False,
        navigate=lambda *_a, **_k: None,
    )
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert SHORT_NOTICE in labels
