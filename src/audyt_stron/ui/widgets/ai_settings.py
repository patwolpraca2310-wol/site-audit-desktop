"""Etap 22: karta „AI i API” w Ustawieniach.

Dla każdego providera (Google Gemini, DeepSeek): nazwa, model, stan klucza z maskowaną końcówką,
zapis / zmiana / usunięcie klucza w Windows Credential Manager, bezpłatny test połączenia
(klucz, model i – u DeepSeek – saldo), opcjonalny płatny test generowania (tylko na jawne
polecenie) oraz oficjalne strony, na których uzyskuje się klucz. Pełny klucz nigdy nie jest
wyświetlany ani kopiowany: pole wpisywania działa w trybie hasła i jest czyszczone po zapisie, a
stan pokazuje wyłącznie cztery ostatnie znaki. Aplikacja nie doładowuje kont i nie kupuje
kredytów.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.ai.credentials import CredentialStoreError
from audyt_stron.core.ai.disclosure import FULL_NOTICE, NOTICE_TITLE
from audyt_stron.core.ai.models import ConnectionCheck
from audyt_stron.core.ai.presentation import connection_message
from audyt_stron.core.ai.registry import ProviderSpec
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.ui.ai_controller import AIController
from audyt_stron.ui.theme import repolish
from audyt_stron.ui.theme.tokens import Colors, Spacing
from audyt_stron.ui.widgets.ai import fill_models, selection_from_key, selection_key
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import Card, IconBadge, SectionHeader

log = logging.getLogger(__name__)

#: Oficjalne strony uzyskania klucza i dokumentacji (wyłącznie domeny providerów).
OFFICIAL_LINKS: dict[str, tuple[tuple[str, str], ...]] = {
    "gemini": (
        ("Google AI Studio – klucze API", "https://aistudio.google.com/app/apikey"),
        ("Dokumentacja klucza Gemini API", "https://ai.google.dev/gemini-api/docs/api-key"),
    ),
    "deepseek": (
        ("DeepSeek Platform – klucze API", "https://platform.deepseek.com/api_keys"),
        ("Dokumentacja DeepSeek API", "https://api-docs.deepseek.com/"),
    ),
}
_KEY_MIN, _KEY_MAX = 16, 512


def validate_key_text(text: str) -> str | None:
    """Lokalna kontrola wklejonego klucza (bez sieci); zwraca opis problemu albo ``None``."""
    if not text:
        return "Wklej klucz API."
    if any(character.isspace() for character in text):
        return "Klucz API nie może zawierać spacji ani znaków nowej linii."
    if not text.isascii() or not text.isprintable():
        return "Klucz API zawiera niedozwolone znaki."
    if not _KEY_MIN <= len(text) <= _KEY_MAX:
        return "Klucz API ma nieprawidłową długość."
    return None


class ProviderKeyRow(QFrame):
    """Wiersz providera: stan klucza, zapis / usunięcie i test połączenia."""

    key_changed = Signal(str)  # provider_id

    def __init__(
        self,
        spec: ProviderSpec,
        controller: AIController,
        notify: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.spec = spec
        self.controller = controller
        self.notify = notify
        self.setObjectName("AIProviderRow")
        self.setStyleSheet(
            f"#AIProviderRow {{ background: {Colors.SURFACE_RAISED}; "
            f"border: 1px solid {Colors.BORDER}; border-radius: 14px; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(IconBadge("layers", tone="accent", size=38, icon_size=18))
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(make_label(spec.display_name, "step-title"))
        models = ", ".join(model.display_name for model in spec.models)
        names.addWidget(make_label(f"Model: {models}", "caption", wrap=True))
        top.addLayout(names, 1)
        self.key_badge = make_label("", "grade")
        top.addWidget(self.key_badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        self.key_info = make_label("", "secondary", wrap=True)
        layout.addWidget(self.key_info)

        entry = QHBoxLayout()
        entry.setSpacing(8)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText(f"Wklej klucz API {spec.account_name}")
        self.key_input.setAccessibleName(f"Nowy klucz API {spec.account_name}")
        self.key_input.setClearButtonEnabled(True)
        self.key_input.setMinimumWidth(160)
        self.key_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.key_input.returnPressed.connect(self.save_key)
        entry.addWidget(self.key_input, 1)
        self.save_button = Button("Zapisz klucz", variant="primary", icon="check")
        self.save_button.clicked.connect(lambda _checked=False: self.save_key())
        entry.addWidget(self.save_button)
        layout.addLayout(entry)

        actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        actions.setSpacing(8)
        self.action_row = actions
        self.test_button = Button(
            "Testuj połączenie",
            icon="gauge",
            tooltip="Bezpłatny test: klucz i model"
            + (" oraz saldo" if spec.provider_id == "deepseek" else "")
            + " – bez generowania treści",
        )
        self.test_button.clicked.connect(lambda _checked=False: self.test_connection())
        self.delete_button = Button("Usuń klucz", variant="ghost", icon="x")
        self.delete_button.clicked.connect(lambda _checked=False: self.delete_key())
        self.probe_button = Button(
            "Test generowania (płatny)",
            variant="ghost",
            tooltip="Wysyła jedno minimalne zapytanie generujące – zużywa środki konta",
        )
        self.probe_button.clicked.connect(lambda _checked=False: self.test_connection(probe=True))
        self.help_button = Button("Jak uzyskać klucz API?", variant="ghost", icon="help-circle")
        self.help_button.clicked.connect(lambda _checked=False: self._toggle_help())
        for button in (self.test_button, self.delete_button, self.probe_button):
            actions.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        actions.addStretch(1)
        layout.addLayout(actions)
        help_row = QHBoxLayout()
        help_row.addWidget(self.help_button)
        help_row.addStretch(1)
        layout.addLayout(help_row)

        # Tytuł wyniku testu (np. „Doładuj API AI!”) osobno – czytelny także w wąskim oknie.
        self.connection_title = make_label("", "info-value", wrap=True)
        self.connection_title.hide()
        layout.addWidget(self.connection_title)
        self.connection = make_label("Połączenie nie było jeszcze testowane.", "caption", wrap=True)
        self.connection.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.connection)
        self.balance = make_label("", "secondary", wrap=True)
        self.balance.hide()
        layout.addWidget(self.balance)
        self.help = self._build_help()
        self.help.hide()
        layout.addWidget(self.help)
        self.refresh()

    @property
    def provider_id(self) -> str:
        return self.spec.provider_id

    def _build_help(self) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(
            make_label(
                f"Klucz API tworzysz na oficjalnej stronie {self.spec.display_name}, a następnie "
                "wklejasz go powyżej. Klucz trafia wyłącznie do Windows Credential Manager. "
                "Nigdy nie wysyłaj klucza w wiadomościach, logach ani raportach.",
                "caption",
                wrap=True,
            )
        )
        links = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        links.setSpacing(8)
        self.links = links
        self.link_buttons: list[Button] = []
        for title, url in OFFICIAL_LINKS.get(self.provider_id, ()):
            button = Button(title, variant="ghost", icon="link", tooltip=url)
            button.clicked.connect(lambda _checked=False, url=url: self.open_link(url))
            links.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
            self.link_buttons.append(button)
        links.addStretch(1)
        column.addLayout(links)
        return box

    def arrange(self, width: int) -> None:
        """Przyciski w wierszu albo jeden pod drugim – bez przewijania w poziomie."""
        inner = width - 2 * 18
        for layout, buttons in (
            (self.action_row, (self.test_button, self.delete_button, self.probe_button)),
            (self.links, tuple(self.link_buttons)),
        ):
            needed = sum(button.sizeHint().width() for button in buttons) + 8 * len(buttons)
            layout.setDirection(
                QBoxLayout.Direction.LeftToRight
                if needed <= inner
                else QBoxLayout.Direction.TopToBottom
            )

    def _toggle_help(self) -> None:
        self.help.setVisible(not self.help.isVisible())

    def open_link(self, url: str) -> bool:
        """Otwiera wyłącznie oficjalny adres z ``OFFICIAL_LINKS``."""
        allowed = {link for _title, link in OFFICIAL_LINKS.get(self.provider_id, ())}
        if url not in allowed:
            return False
        return QDesktopServices.openUrl(QUrl(url))

    # --- stan klucza -------------------------------------------------------------------------

    def refresh(self) -> None:
        services = self.controller.services
        available = services.credentials.available
        status = services.key_status(self.provider_id)
        if not available:
            self.key_badge.setText("Magazyn niedostępny")
            self.key_badge.setProperty("level", "poor")
            self.key_info.setText(
                "Windows Credential Manager jest niedostępny – klucza nie można zapisać. "
                "Aplikacja nie przechowuje kluczy w plikach."
            )
        elif status.configured:
            self.key_badge.setText("Klucz zapisany")
            self.key_badge.setProperty("level", "excellent")
            self.key_info.setText(
                f"Zapisany klucz: {status.masked} (Windows Credential Manager). "
                "Pełny klucz nie jest wyświetlany."
            )
        else:
            self.key_badge.setText("Brak klucza")
            self.key_badge.setProperty("level", "fair")
            self.key_info.setText(
                status.error or f"Brak zapisanego klucza API {self.spec.account_name}."
            )
        repolish(self.key_badge)
        configured = available and status.configured
        self.save_button.setText("Zmień klucz" if configured else "Zapisz klucz")
        self.save_button.setEnabled(available)
        self.key_input.setEnabled(available)
        self.delete_button.setVisible(configured)
        testing = self.controller.tester.provider_id == self.provider_id
        self.test_button.setEnabled(configured and not self.controller.tester.busy)
        self.probe_button.setEnabled(configured and not self.controller.tester.busy)
        self.test_button.setText("Testowanie…" if testing else "Testuj połączenie")

    def save_key(self) -> bool:
        text = self.key_input.text().strip()
        problem = validate_key_text(text)
        if problem is not None:
            self.notify(problem, "warning")
            return False
        try:
            self.controller.services.credentials.save(self.provider_id, APIKey(text))
        except CredentialStoreError as error:
            self.notify(str(error), "error")
            return False
        finally:
            self.key_input.clear()  # klucz nie zostaje w polu tekstowym
        self.notify(f"Zapisano klucz API {self.spec.account_name}.", "success")
        self._reset_connection()
        self.refresh()
        self.key_changed.emit(self.provider_id)
        return True

    def delete_key(self, *, confirm: bool = True) -> bool:
        if confirm:
            answer = QMessageBox.question(
                self,
                "Usuń klucz API",
                f"Usunąć klucz API {self.spec.account_name} z Windows Credential Manager?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            removed = self.controller.services.credentials.delete(self.provider_id)
        except CredentialStoreError as error:
            self.notify(str(error), "error")
            return False
        if removed:
            self.notify(f"Usunięto klucz API {self.spec.account_name}.", "info")
        self._reset_connection()
        self.refresh()
        self.key_changed.emit(self.provider_id)
        return removed

    # --- test połączenia ---------------------------------------------------------------------

    def test_connection(self, *, probe: bool = False, confirm: bool = True) -> bool:
        """Test bezpłatny (klucz, model, saldo DeepSeek); ``probe`` – płatny test generowania."""
        services = self.controller.services
        if probe and confirm:
            answer = QMessageBox.question(
                self,
                "Płatny test generowania",
                f"Test wyśle jedno minimalne zapytanie generujące do {self.spec.display_name} "
                "i zużyje niewielką ilość środków konta. Kontynuować?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        model = services.default_selection()
        selection = (
            model
            if model.provider_id == self.provider_id
            else services.selection(self.provider_id, self.spec.default_model.model_id)
        )
        if not self.controller.tester.start(selection, probe=probe):
            self.notify("Trwa inny test połączenia – poczekaj na wynik.", "warning")
            return False
        self.connection_title.hide()
        self.connection.setText(f"Sprawdzanie połączenia z {self.spec.display_name}…")
        self.balance.hide()
        self.refresh()
        return True

    def show_check(self, check: ConnectionCheck) -> None:
        message = connection_message(check, self.spec.account_name)
        latency = f" ({check.latency_ms / 1000:.1f} s)".replace(".", ",")
        self.connection_title.setText(message.title)
        self.connection_title.setProperty("tone", message.tone or None)
        repolish(self.connection_title)
        self.connection_title.show()
        self.connection.setText(f"{message.message}{latency}")
        self.balance.setText(f"Saldo: {message.balance}" if message.balance else "")
        self.balance.setProperty("tone", "positive" if message.tone == "positive" else "negative")
        repolish(self.balance)
        self.balance.setVisible(bool(message.balance))
        self.refresh()

    def show_cancelled(self) -> None:
        self.connection_title.hide()
        self.connection.setText("Test połączenia przerwano.")
        self.refresh()

    def _reset_connection(self) -> None:
        self.connection_title.hide()
        self.connection.setText("Połączenie nie było jeszcze testowane.")
        self.balance.hide()


class AISettingsCard(Card):
    """Ustawienia → AI i API: model domyślny i klucze providerów."""

    keys_changed = Signal()

    def __init__(
        self,
        controller: AIController,
        notify: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.notify = notify
        services = controller.services
        self.body.addWidget(
            SectionHeader(
                "AI i API",
                "Interpretacja wyników audytu przez AI – klucze w Windows Credential Manager",
            )
        )
        self.body.addSpacing(4)
        default_row = QHBoxLayout()
        default_row.setSpacing(12)
        default_row.addWidget(make_label("Domyślny model AI", "field-label"))
        self.default_model = QComboBox()
        self.default_model.setAccessibleName("Domyślny model AI")
        self.default_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        fill_models(
            self.default_model,
            services,
            include_none=False,
            current=selection_key(services.default_selection()),
        )
        self.default_model.currentIndexChanged.connect(self._on_default_changed)
        default_row.addWidget(self.default_model)
        default_row.addStretch(1)
        self.body.addLayout(default_row)
        self.body.addWidget(
            make_label(
                "Każdy nowy audyt zaczyna od tego modelu. W „Nowym audycie” możesz wybrać inny "
                "model tylko dla jednego audytu (albo „Bez analizy AI”). Jeden audyt korzysta z "
                "jednego providera – bez automatycznego przełączania na innego.",
                "caption",
                wrap=True,
            )
        )
        self.privacy_title = make_label(NOTICE_TITLE, "field-label")
        self.body.addWidget(self.privacy_title)
        self.privacy_paragraphs: list[QLabel] = []
        for paragraph in FULL_NOTICE:
            label = make_label(paragraph, "secondary", wrap=True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.privacy_paragraphs.append(label)
            self.body.addWidget(label)
        self.rows: dict[str, ProviderKeyRow] = {}
        for spec in services.registry.providers:
            row = ProviderKeyRow(spec, controller, notify)
            row.key_changed.connect(self._on_key_changed)
            self.rows[spec.provider_id] = row
            self.body.addWidget(row)
        self.body.addWidget(
            make_label(
                "Klucze są przechowywane wyłącznie w Windows Credential Manager (rekordy "
                "AudytowanieStronPublic/AI/Gemini i AudytowanieStronPublic/AI/DeepSeek) "
                "– nie trafiają do "
                "ustawień, historii, raportów ani dziennika. Aplikacja nie doładowuje kont "
                "automatycznie i nie kupuje kredytów; saldo uzupełniasz na stronie providera.",
                "caption",
                wrap=True,
            )
        )
        controller.tester.finished.connect(self._on_test_finished)
        controller.tester.cancelled.connect(self._on_test_cancelled)

    def arrange(self, width: int) -> None:
        """Dopasowanie do szerokości treści widoku Ustawień (``on_content_width_changed``)."""
        inner = width - 2 * Spacing.CARD
        for row in self.rows.values():
            row.arrange(inner)

    def refresh(self) -> None:
        services = self.controller.services
        fill_models(
            self.default_model,
            services,
            include_none=False,
            current=selection_key(services.default_selection()),
        )
        for row in self.rows.values():
            row.refresh()

    def _on_default_changed(self, _index: int) -> None:
        selection = selection_from_key(self.controller.services, self.default_model.currentData())
        if selection is not None:
            self.controller.services.set_default(selection)
            self.notify(f"Domyślny model AI: {selection.label}.", "success")
            self.keys_changed.emit()

    def _on_key_changed(self, _provider_id: str) -> None:
        self.keys_changed.emit()

    def _on_test_finished(self, provider_id: str, check: object) -> None:
        row = self.rows.get(provider_id)
        if row is not None and isinstance(check, ConnectionCheck):
            row.show_check(check)
        for other in self.rows.values():
            other.refresh()

    def _on_test_cancelled(self, provider_id: str) -> None:
        row = self.rows.get(provider_id)
        if row is not None:
            row.show_cancelled()
        for other in self.rows.values():
            other.refresh()
