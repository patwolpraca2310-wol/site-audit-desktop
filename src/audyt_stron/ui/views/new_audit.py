"""Nowy audyt: wybór źródła (URL, cała witryna albo HTML), ustawienia i uruchomienie.

Widok tylko przygotowuje zlecenie (``AuditRequest``) i przekazuje je przez
``context.start_audit`` – analizę wykonuje silnik w wątku roboczym.

Etap 22: lista „Model AI” obok „Rozpocznij audyt” pokazuje model domyślny z Ustawień → AI i API.
Zmiana dotyczy tylko jednego audytu (ustawienie globalne się nie zmienia), a wybór jest
zamrażany w chwili kliknięcia (``AISelection``); kolejny audyt znów zaczyna od modelu domyślnego.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QBoxLayout,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.a11y.axe import axe_available, axe_version
from audyt_stron.core.audit.page_source import PageSource
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
    RenderMode,
    ScopeMode,
)
from audyt_stron.core.net.browser_fetcher import INSTALL_HINT, BrowserFetcher
from audyt_stron.core.perf.tools import LighthouseTools
from audyt_stron.core.validation import INVALID_URL_MESSAGE, normalize_url, url_problem
from audyt_stron.ui.formatting import count_pl, format_size, plural_pl
from audyt_stron.ui.icons import svg_icon
from audyt_stron.ui.source_fetch_runner import SourceFetchJob, SourceFetchRunner
from audyt_stron.ui.theme import repolish
from audyt_stron.ui.theme.tokens import Colors, Spacing
from audyt_stron.ui.views.base import ScrollView, ViewContext
from audyt_stron.ui.widgets.ai import AIModelSelector
from audyt_stron.ui.widgets.buttons import Button, SegmentedControl
from audyt_stron.ui.widgets.inputs import CodeEditor, GlowLineEdit
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.surfaces import Card, SectionHeader

MAX_HTML_BYTES = 5 * 1024 * 1024
TWO_COLUMNS_FROM = 1000
_STEPS = (
    ("Wybierz źródło", "Adres strony, cała witryna albo kod HTML – np. szablon przed publikacją."),
    ("Określ zakres", "Zaznacz obszary: SEO, wydajność, dostępność i bezpieczeństwo."),
    (
        "Uruchom audyt",
        "Audyt działa w tle – widzisz postęp i możesz go anulować. Wynik to lista sprawdzeń "
        "z zaleceniami.",
    ),
)
_DEFAULTS = AuditOptions()
#: Przełączniki ustawień: atrybut ``AuditOptions``, etykieta i podpowiedź.
_OPTION_CHIPS = (
    (
        "respect_robots",
        "robots.txt",
        "Respektuj reguły Disallow z robots.txt (zalecane). Brak lub błąd pliku nie "
        "przerywa skanu.",
    ),
    ("use_sitemap", "Sitemap", "Dodaj adresy z sitemap.xml (także wskazanych w robots.txt)."),
    (
        "include_params",
        "Parametry URL",
        "Skanuj adresy z parametrami (?strona=2). Parametry śledzące (utm_…) są zawsze pomijane.",
    ),
    (
        "check_resources",
        "Zasoby CSS/JS",
        "Sprawdź, czy pliki CSS i JavaScript witryny istnieją (do 40 plików, bez obrazów).",
    ),
    ("include_blog", "Blog", "Skanuj strony, które wyglądają na wpisy bloga (heurystyka adresu)."),
    (
        "include_products",
        "Produkty",
        "Skanuj strony, które wyglądają na karty produktów (heurystyka adresu).",
    ),
)


#: Wersja 2.8.0 – tryby renderowania JavaScript: tryb, podpowiedź i opis pod przełącznikiem.
RENDER_MODES = (
    (
        RenderMode.AUTO,
        "Przeglądarka tylko dla stron, które wyglądają na zależne od JavaScript (heurystyka). "
        "Zwykłe strony są pobierane przez HTTP – szybko.",
        "Przeglądarka uruchomi się tylko dla stron zależnych od JavaScript.",
    ),
    (
        RenderMode.ALWAYS,
        "Analiza SEO i treści zawsze na kodzie po wyrenderowaniu JavaScript (wolniej). Status, "
        "nagłówki i przekierowania pochodzą z pobrania HTTP.",
        "Każda strona zostanie wyrenderowana w przeglądarce Chromium (wolniej).",
    ),
    (
        RenderMode.HTTP_ONLY,
        "Tylko kod HTML z serwera – bez przeglądarki dla analizy treści. Strony zależne od "
        "JavaScript są oznaczane w wyniku.",
        "Analiza kodu HTML z serwera – bez renderowania JavaScript.",
    ),
)
BROWSER_MISSING = (
    "Przeglądarka Chromium jest niedostępna – strony zostaną przeanalizowane przez HTTP, "
    "a wynik pokaże, że nie były renderowane."
)
HTML_MODE_WARNING = (
    "Tryb „Kod HTML” analizuje sam kod: bez nagłówków HTTP, przekierowań, TLS/HTTPS i części "
    "danych technicznych. Pełny audyt adresu wykonasz w trybie „Adres URL”."
)

#: Tryby pomiaru Lighthouse: klucz, etykieta, podpowiedź.
LIGHTHOUSE_MODES = (
    ("both", "Mobile i Desktop", "Dwa osobne pomiary: emulacja telefonu i komputera"),
    ("mobile", "Tylko Mobile", "Emulacja telefonu z wolniejszym łączem i procesorem"),
    ("desktop", "Tylko Desktop", "Emulacja komputera z szybkim łączem"),
    ("off", "Bez Lighthouse", "Bez pomiaru Lighthouse – tylko sprawdzenia wydajności z HTML"),
)


#: Informacja o ruchu własnym Chrome uruchamianego przez Lighthouse (opisuje rzeczywisty przepływ:
#: README „Data sent to external services” i docs/security.md). Widoczna, gdy pomiar jest włączony.
LIGHTHOUSE_GOOGLE_NOTE = (
    "Lighthouse uruchamia w tle przeglądarkę Chrome. Poza badaną stroną Chrome może sam łączyć "
    "się z usługami Google (aktualizacje komponentów, konta, powiadomienia, wyszukiwarka). "
    "To ruch własny Chrome, przechodzi przez ochronę sieci aplikacji; aplikacja nie wysyła tam "
    "wyników audytu ani kluczy API."
)


def _pages(count: int) -> str:
    """„do 1 strony”, „do 5 stron” (dopełniacz po „do”)."""
    return f"{count} {plural_pl(count, 'strony', 'stron', 'stron')}"


class NewAuditView(ScrollView):
    def __init__(self, context: ViewContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._source_name: str | None = None
        self.form = Card(padding=28, spacing=0)
        self._build_source_section()
        self.form.body.addSpacing(26)
        self._build_scope_section()
        self.form.body.addSpacing(30)
        self._build_footer()
        self.guide = self._build_guide()

        self._columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._columns.setSpacing(Spacing.GAP)
        self._columns.addWidget(self.form, 3)
        self._columns.addWidget(self.guide, 2)
        self.content.addLayout(self._columns)
        self.content.addStretch(1)
        self.mode_switch.set_current("url")
        self._update_state()

    # --- Budowa formularza -----------------------------------------------------------------

    def _build_source_section(self) -> None:
        body = self.form.body
        body.addWidget(make_label("Źródło danych", "field-label"))
        body.addSpacing(10)
        self.mode_switch = SegmentedControl()
        self.mode_switch.add_segment(
            "url", "Adres URL", icon="globe", tooltip="Audyt działającej strony internetowej"
        )
        self.mode_switch.add_segment(
            "html",
            "Kod HTML",
            icon="code",
            tooltip="Audyt kodu HTML wklejonego ze schowka lub wczytanego z pliku",
        )
        self.mode_switch.changed.connect(self._on_mode_changed)
        body.addWidget(self.mode_switch)
        body.addSpacing(22)
        self.inputs = QStackedWidget()
        self._input_pages = (self._build_url_page(), self._build_html_page())
        for page in self._input_pages:
            self.inputs.addWidget(page)
        body.addWidget(self.inputs)

    def _build_url_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(make_label("Adres strony", "field-label"))
        self.url_input = GlowLineEdit(large=True)
        self.url_input.setPlaceholderText("https://www.example.com")
        self.url_input.setClearButtonEnabled(True)
        self.url_input.addAction(
            svg_icon("globe", 18, Colors.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition
        )
        self.url_input.textChanged.connect(self._update_state)
        self.url_input.returnPressed.connect(self._start_if_ready)
        layout.addWidget(self.url_input)
        self.url_feedback = make_label("", "caption", wrap=True)
        layout.addWidget(self.url_feedback)
        layout.addSpacing(14)
        layout.addWidget(make_label("Co sprawdzić", "field-label"))
        self.url_scope = SegmentedControl(small=True)
        self.url_scope.add_segment(
            "page", "Jedna strona", icon="globe", tooltip="Audyt tylko podanego adresu"
        )
        self.url_scope.add_segment(
            "site",
            "Cała witryna",
            icon="layers",
            tooltip="Crawler przejdzie po linkach wewnętrznych i zbada kolejne podstrony",
        )
        self.url_scope.set_current("page")
        self.url_scope.changed.connect(self._on_url_scope_changed)
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.url_scope)
        scope_row.addStretch(1)
        layout.addLayout(scope_row)
        layout.addSpacing(8)
        layout.addWidget(self._build_settings())
        layout.addStretch(1)
        return page

    def _build_settings(self) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        self.max_pages = self._spin_box(
            1, 500, _DEFAULTS.max_pages, "Najwięcej stron do przeanalizowania"
        )
        self.max_depth = self._spin_box(
            0,
            10,
            _DEFAULTS.max_depth,
            "0 – tylko strona startowa, 1 – także strony z niej linkowane…",
        )
        self.timeout = self._spin_box(
            5, 60, _DEFAULTS.timeout_s, "Maksymalny czas oczekiwania na odpowiedź serwera"
        )
        self.timeout.setSuffix(" s")
        for index, (label, spin) in enumerate(
            (
                ("Limit stron", self.max_pages),
                ("Głębokość", self.max_depth),
                ("Limit czasu", self.timeout),
            )
        ):
            grid.addWidget(make_label(label, "caption"), 0, index)
            grid.addWidget(spin, 1, index)
        grid.setColumnStretch(3, 1)
        column.addLayout(grid)

        self.site_settings = QWidget()
        site_column = QVBoxLayout(self.site_settings)
        site_column.setContentsMargins(0, 4, 0, 0)
        site_column.setSpacing(8)
        site_column.addWidget(make_label("Zakres witryny", "caption"))
        self.scope_mode = SegmentedControl(small=True)
        for mode, tooltip in (
            (
                ScopeMode.SAME_SITE,
                "Ten sam host – wersja z www i bez traktowana jako jedna witryna",
            ),
            (ScopeMode.EXACT_HOST, "Tylko dokładnie ten sam host"),
            (ScopeMode.SUBDOMAINS, "Cała domena razem z subdomenami (np. blog.example.com)"),
        ):
            self.scope_mode.add_segment(mode.value, mode.label, tooltip=tooltip)
        self.scope_mode.set_current(_DEFAULTS.scope.value)
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.scope_mode)
        scope_row.addStretch(1)
        site_column.addLayout(scope_row)
        self.option_grid = QGridLayout()
        self.option_grid.setHorizontalSpacing(8)
        self.option_grid.setVerticalSpacing(8)
        self._option_columns = 0
        self.option_chips: dict[str, Button] = {}
        for name, label, tooltip in _OPTION_CHIPS:
            chip = Button(
                label,
                variant="chip",
                icon="plus",
                checked_icon="check",
                icon_size=14,
                checkable=True,
                tooltip=tooltip,
            )
            chip.setChecked(bool(getattr(_DEFAULTS, name)))
            self.option_chips[name] = chip
        self._arrange_option_chips(len(self.option_chips))
        site_column.addLayout(self.option_grid)
        column.addWidget(self.site_settings)

        column.addWidget(self._build_render_settings())
        column.addWidget(self._build_lab_settings())
        self._on_url_scope_changed("page")
        return box

    def _build_render_settings(self) -> QWidget:
        """Wersja 2.8.0: tryb renderowania JavaScript (Automatycznie / Zawsze / Tylko HTTP)."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(6)
        column.addWidget(make_label("Renderowanie JavaScript", "caption"))
        self.render_switch = SegmentedControl(small=True)
        for mode, tooltip, _description in RENDER_MODES:
            self.render_switch.add_segment(mode.value, mode.label, tooltip=tooltip)
        self.render_switch.set_current(_DEFAULTS.render_mode.value)
        self.render_switch.changed.connect(self._update_render_status)
        row = QHBoxLayout()
        row.addWidget(self.render_switch)
        row.addStretch(1)
        column.addLayout(row)
        self.render_status = make_label("", "caption", wrap=True)
        self.render_status.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.render_status)
        self._update_render_status()
        return box

    def render_mode(self) -> RenderMode:
        return RenderMode(self.render_switch.current())

    def _update_render_status(self, _key: str = "") -> None:
        mode = self.render_mode()
        text = next(description for item, _tip, description in RENDER_MODES if item is mode)
        tone = ""
        if mode is not RenderMode.HTTP_ONLY and not BrowserFetcher.is_available():
            text, tone = BROWSER_MISSING, "warning"
        self.render_status.setText(text)
        self.render_status.setProperty("tone", tone)
        repolish(self.render_status)

    def _build_lab_settings(self) -> QWidget:
        """Wspólne pomiary Lighthouse, axe-core i geometrii UX oraz limity stron."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 6, 0, 0)
        column.setSpacing(8)
        column.addWidget(make_label("Pomiary wydajności, dostępności i UX", "caption"))
        mode_row = QHBoxLayout()
        self.lighthouse_mode = SegmentedControl(small=True)
        for key, label, tooltip in LIGHTHOUSE_MODES:
            self.lighthouse_mode.add_segment(key, label, tooltip=tooltip)
        self.lighthouse_mode.set_current("both")
        self.lighthouse_mode.changed.connect(self._update_state)
        mode_row.addWidget(self.lighthouse_mode)
        mode_row.addStretch(1)
        column.addLayout(mode_row)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.axe_chip = Button(
            "axe-core (dostępność)",
            variant="chip",
            icon="plus",
            checked_icon="check",
            icon_size=14,
            checkable=True,
            tooltip="Analiza dostępności renderowanej strony (kontrast, ARIA, nazwy, etykiety, "
            "landmarki) – wymaga Playwright i Chromium.",
        )
        self.axe_chip.setChecked(_DEFAULTS.run_axe)
        self.axe_chip.toggled.connect(self._update_state)
        self.pagespeed_chip = Button(
            "PageSpeed Insights (Google)",
            variant="chip",
            icon="plus",
            checked_icon="check",
            icon_size=14,
            checkable=True,
            tooltip="Wysyła adres strony do Google PageSpeed Insights, aby pobrać dane "
            "rzeczywistych użytkowników (Chrome UX Report). Klucz API nie jest wymagany, ale bez "
            "niego limit zapytań jest niski. Adresy lokalne są pomijane.",
        )
        self.pagespeed_chip.setChecked(_DEFAULTS.use_pagespeed)
        self.pagespeed_chip.toggled.connect(self._update_state)
        chips.addWidget(self.axe_chip)
        chips.addWidget(self.pagespeed_chip)
        chips.addStretch(1)
        column.addLayout(chips)
        self.google_note = make_label(LIGHTHOUSE_GOOGLE_NOTE, "caption", wrap=True)
        self.google_note.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.google_note)
        self.lab_limits = QWidget()
        grid = QGridLayout(self.lab_limits)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        self.lighthouse_pages = self._spin_box(
            1,
            50,
            _DEFAULTS.lighthouse_max_pages,
            "Najwięcej podstron mierzonych przez Lighthouse – przy większej witrynie wybierany "
            "jest reprezentatywny zestaw (heurystyka). Jeden pomiar trwa 10–40 s.",
        )
        self.axe_pages = self._spin_box(
            1,
            200,
            _DEFAULTS.a11y_max_pages,
            "Najwięcej podstron analizowanych przez axe-core (ok. 1–3 s na stronę).",
        )
        self.ux_pages = self._spin_box(
            1,
            200,
            _DEFAULTS.ux_max_pages,
            "Najwięcej reprezentatywnych podstron z pomiarem geometrii pierwszego ekranu "
            "i mobile UX. Pomiar korzysta z tego samego renderowania co axe-core.",
        )
        for index, (label, spin) in enumerate(
            (
                ("Lighthouse – limit stron", self.lighthouse_pages),
                ("axe-core – limit stron", self.axe_pages),
                ("UX – limit stron", self.ux_pages),
            )
        ):
            grid.addWidget(make_label(label, "caption"), 0, index)
            grid.addWidget(spin, 1, index)
        grid.setColumnStretch(2, 1)
        column.addWidget(self.lab_limits)
        self.tools_label = make_label("", "caption", wrap=True)
        self.tools_label.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.tools_label)
        return box

    def refresh_tools(self) -> None:
        """Stan narzędzi pomiarowych (wykrywany przy otwarciu formularza)."""
        tools = LighthouseTools.detect()
        parts = [tools.description]
        tone = "positive" if tools.available else "warning"
        if not BrowserFetcher.is_available():
            parts.append("axe-core wymaga Playwright i Chromium (pip install playwright).")
            tone = "warning"
        elif axe_available():
            parts.append(f"axe-core {axe_version()} – gotowy.")
        else:
            parts.append("Brak pliku axe-core w zasobach aplikacji.")
            tone = "warning"
        self.tools_label.setText(" ".join(parts))
        self.tools_label.setProperty("tone", tone)
        repolish(self.tools_label)

    def _spin_box(self, minimum: int, maximum: int, value: int, tooltip: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setToolTip(tooltip)
        spin.setMinimumWidth(110)
        spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        spin.valueChanged.connect(self._update_state)
        return spin

    def _on_url_scope_changed(self, scope: str) -> None:
        site = scope == "site"
        self.site_settings.setVisible(site)
        self.max_pages.setEnabled(site)
        self.max_depth.setEnabled(site)
        self.lab_limits.setVisible(site)
        if hasattr(self, "start_button"):
            self._update_state()

    def audit_options(self) -> AuditOptions:
        """Ustawienia z formularza (niewidoczne pola zachowują wartości domyślne)."""
        chips = {name: chip.isChecked() for name, chip in self.option_chips.items()}
        mode = self.lighthouse_mode.current()
        return AuditOptions(
            timeout_s=self.timeout.value(),
            render_mode=self.render_mode(),
            max_pages=self.max_pages.value(),
            max_depth=self.max_depth.value(),
            include_params=chips["include_params"],
            scope=ScopeMode(self.scope_mode.current()),
            respect_robots=chips["respect_robots"],
            use_sitemap=chips["use_sitemap"],
            include_blog=chips["include_blog"],
            include_products=chips["include_products"],
            check_resources=chips["check_resources"],
            perf_mobile=mode in ("both", "mobile"),
            perf_desktop=mode in ("both", "desktop"),
            lighthouse_max_pages=self.lighthouse_pages.value(),
            use_pagespeed=self.pagespeed_chip.isChecked(),
            run_axe=self.axe_chip.isChecked(),
            a11y_max_pages=self.axe_pages.value(),
            ux_max_pages=self.ux_pages.value(),
        )

    def _build_html_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.html_warning = make_label(HTML_MODE_WARNING, "secondary", tone="warning", wrap=True)
        layout.addWidget(self.html_warning)
        layout.addSpacing(6)
        self._build_fetch_row(layout)
        layout.addSpacing(10)
        top = QHBoxLayout()
        top.addWidget(make_label("Kod HTML", "field-label"))
        top.addStretch(1)
        self.html_counter = make_label("", "caption")
        top.addWidget(self.html_counter)
        layout.addLayout(top)
        self.html_edit = CodeEditor()
        self.html_edit.setPlaceholderText(
            '<!DOCTYPE html>\n<html lang="pl">\n  <head>…</head>\n  <body>…</body>\n</html>'
        )
        self.html_edit.setMinimumHeight(240)
        self.html_edit.textChanged.connect(self._on_html_changed)
        layout.addWidget(self.html_edit)
        tools = QHBoxLayout()
        tools.setSpacing(10)
        paste = Button(
            "Wklej ze schowka", icon="clipboard", tooltip="Wstaw kod HTML skopiowany do schowka"
        )
        paste.clicked.connect(self.paste_from_clipboard)
        load = Button(
            "Wczytaj plik…", icon="upload", tooltip="Wczytaj plik .html lub .htm z dysku (do 5 MB)"
        )
        load.clicked.connect(self._choose_file)
        self.clear_button = Button(
            "Wyczyść", variant="ghost", icon="x", tooltip="Usuń wprowadzony kod HTML"
        )
        self.clear_button.clicked.connect(self._clear_html)
        for button in (paste, load, self.clear_button):
            tools.addWidget(button)
        tools.addStretch(1)
        layout.addLayout(tools)
        return page

    def _build_fetch_row(self, layout: QVBoxLayout) -> None:
        """Wersja 2.8.0: „Pobierz kod” – kod strony z adresu URL do edytora (w tle, z anulowaniem).

        Pobranie przechodzi przez ten sam HTTPFetcher/BrowserFetcher co audyt adresu URL: te same
        zabezpieczenia sieciowe, limit 5 MB i limit czasu z ustawień audytu.
        """
        self.fetch_runner = SourceFetchRunner(self)
        self.fetch_runner.started.connect(self._on_fetch_started)
        self.fetch_runner.finished.connect(self._on_fetch_finished)
        self.fetch_runner.failed.connect(self._on_fetch_failed)
        self.fetch_runner.cancelled.connect(self._on_fetch_cancelled)
        layout.addWidget(make_label("Pobierz kod ze strony", "field-label"))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.fetch_url_input = GlowLineEdit()
        self.fetch_url_input.setPlaceholderText("https://www.example.com")
        self.fetch_url_input.setClearButtonEnabled(True)
        self.fetch_url_input.setToolTip("Adres strony, której kod HTML ma trafić do edytora")
        self.fetch_url_input.addAction(
            svg_icon("globe", 16, Colors.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition
        )
        self.fetch_url_input.textChanged.connect(self._on_fetch_url_changed)
        self.fetch_url_input.returnPressed.connect(self.fetch_source)
        row.addWidget(self.fetch_url_input, 1)
        self.fetch_button = Button(
            "Pobierz kod",
            icon="download",
            tooltip="Pobierz kod HTML strony do edytora (te same zabezpieczenia i limity co "
            "audyt adresu URL)",
        )
        self.fetch_button.clicked.connect(lambda _checked=False: self.fetch_source())
        self.fetch_cancel_button = Button(
            "Anuluj", variant="ghost", icon="stop", tooltip="Przerwij pobieranie kodu strony"
        )
        self.fetch_cancel_button.clicked.connect(self.fetch_runner.cancel)
        self.fetch_cancel_button.hide()
        row.addWidget(self.fetch_button)
        row.addWidget(self.fetch_cancel_button)
        layout.addLayout(row)
        options = QHBoxLayout()
        self.fetch_mode = SegmentedControl(small=True)
        self.fetch_mode.add_segment(
            "server", "HTML z serwera", tooltip="Kod HTML w postaci zwróconej przez serwer (HTTP)"
        )
        rendered = self.fetch_mode.add_segment(
            "rendered",
            "Po wyrenderowaniu",
            tooltip="Kod po wykonaniu JavaScript w przeglądarce Chromium (wolniej)",
        )
        if not BrowserFetcher.is_available():
            rendered.setEnabled(False)
            rendered.setToolTip(INSTALL_HINT)
        self.fetch_mode.set_current("server")
        options.addWidget(self.fetch_mode)
        options.addStretch(1)
        layout.addLayout(options)
        self.fetch_status = make_label("", "caption", wrap=True)
        self.fetch_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.fetch_status)

    def _build_scope_section(self) -> None:
        body = self.form.body
        body.addWidget(make_label("Zakres audytu", "field-label"))
        body.addSpacing(10)
        # Siatka zamiast jednego wiersza: przy wąskim oknie (980×640) przyciski przechodzą do
        # drugiego wiersza zamiast poszerzać formularz (bez przewijania w poziomie).
        self.chips_grid = QGridLayout()
        self.chips_grid.setHorizontalSpacing(10)
        self.chips_grid.setVerticalSpacing(10)
        self._chip_columns = 0
        self.category_chips: dict[AuditCategory, Button] = {}
        for category in AuditCategory:
            chip = Button(
                category.label,
                variant="chip",
                icon="plus",
                checked_icon="check",
                icon_size=16,
                checkable=True,
                tooltip=category.description,
            )
            chip.setChecked(True)
            chip.toggled.connect(self._update_state)
            self.category_chips[category] = chip
        self._arrange_chips(len(self.category_chips))
        body.addLayout(self.chips_grid)

    def _arrange_chips(self, columns: int) -> None:
        if columns == self._chip_columns:
            return
        for chip in self.category_chips.values():
            self.chips_grid.removeWidget(chip)
        for index, chip in enumerate(self.category_chips.values()):
            self.chips_grid.addWidget(chip, index // columns, index % columns)
        for column in range(len(self.category_chips) + 1):
            self.chips_grid.setColumnStretch(column, 0)
        self.chips_grid.setColumnStretch(columns, 1)
        self._chip_columns = columns

    def _arrange_option_chips(self, columns: int) -> None:
        if columns == self._option_columns:
            return
        for chip in self.option_chips.values():
            self.option_grid.removeWidget(chip)
        for index, chip in enumerate(self.option_chips.values()):
            self.option_grid.addWidget(chip, index // columns, index % columns)
        for column in range(len(self.option_chips) + 1):
            self.option_grid.setColumnStretch(column, 0)
        self.option_grid.setColumnStretch(columns, 1)
        self._option_columns = columns

    def _build_footer(self) -> None:
        self.start_hint = make_label("", "secondary", wrap=True)
        self.form.body.addWidget(self.start_hint)
        self.form.body.addSpacing(12)
        footer = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        footer.setSpacing(16)
        self.footer = footer
        self.ai_selector: AIModelSelector | None = None
        if self.context.ai is not None and self.context.start_ai_audit is not None:
            self.ai_selector = AIModelSelector(self.context.ai.services, self.context.navigate)
            footer.addWidget(self.ai_selector, 1)
        else:
            footer.addStretch(1)
        self.start_button = Button(
            "Rozpocznij audyt",
            variant="primary",
            icon="arrow-right",
            icon_on_right=True,
            large=True,
        )
        self.start_button.clicked.connect(self._start_if_ready)
        footer.addWidget(
            self.start_button, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight
        )
        self.form.body.addLayout(footer)

    def _build_guide(self) -> Card:
        card = Card(padding=26, spacing=0)
        card.body.addWidget(SectionHeader("Jak to działa", "Trzy kroki do wyniku audytu"))
        card.body.addSpacing(18)
        for number, (title, text) in enumerate(_STEPS, start=1):
            row = QHBoxLayout()
            row.setSpacing(14)
            bubble = make_label(str(number), "step")
            bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(bubble, 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(3)
            texts.addWidget(make_label(title, "step-title"))
            texts.addWidget(make_label(text, "secondary", wrap=True))
            row.addLayout(texts, 1)
            card.body.addLayout(row)
            card.body.addSpacing(16)
        card.body.addWidget(
            make_label(
                "Wskazówka: Ctrl+N otwiera ten formularz z każdego miejsca programu, "
                "a Enter w polu adresu uruchamia audyt.",
                "caption",
                wrap=True,
            )
        )
        card.body.addStretch(1)
        return card

    # --- Stan formularza -------------------------------------------------------------------

    def activate(self, **params: object) -> None:
        mode = params.get("mode")
        if mode in ("url", "html"):
            self.mode_switch.set_current(str(mode))
        if mode == "site":
            self.mode_switch.set_current("url")
            self.url_scope.set_current("site")
        url = params.get("url")
        if isinstance(url, str) and url:
            self.url_input.setText(url)
        if params.get("paste"):
            self.paste_from_clipboard()
        if self.ai_selector is not None:
            self.ai_selector.reset_to_default()  # każdy audyt zaczyna od modelu domyślnego
        self.refresh_tools()
        self._focus_input()

    def on_content_width_changed(self, width: int) -> None:
        wide = width >= TWO_COLUMNS_FROM
        self._columns.setDirection(
            QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        )
        available = width - 2 * 28  # wewnętrzny margines formularza
        if wide:
            available -= Spacing.GAP + self.guide.minimumSizeHint().width()
        chips = list(self.category_chips.values())
        needed = sum(chip.sizeHint().width() for chip in chips) + 10 * (len(chips) - 1)
        self._arrange_chips(len(chips) if needed <= available else 3)
        options = list(self.option_chips.values())
        needed = sum(chip.sizeHint().width() for chip in options) + 8 * (len(options) - 1)
        self._arrange_option_chips(len(options) if needed <= available else 3)
        if self.ai_selector is not None:
            # „Model AI” obok przycisku startu; w wąskim oknie – nad nim (bez poszerzania).
            needed = (
                self.ai_selector.minimumSizeHint().width()
                + 16
                + self.start_button.sizeHint().width()
            )
            self.footer.setDirection(
                QBoxLayout.Direction.LeftToRight
                if needed <= available
                else QBoxLayout.Direction.TopToBottom
            )

    def selected_categories(self) -> tuple[AuditCategory, ...]:
        return tuple(category for category, chip in self.category_chips.items() if chip.isChecked())

    def build_request(self) -> AuditRequest | None:
        """Zlecenie audytu z bieżących danych formularza albo ``None``, gdy są niekompletne."""
        categories = self.selected_categories()
        if not categories:
            return None
        if self.mode_switch.current() == "html":
            html = self.html_edit.toPlainText()
            if not html.strip():
                return None
            return AuditRequest(AuditKind.HTML, html, categories, self._source_name)
        url = normalize_url(self.url_input.text())
        if not url:
            return None
        kind = AuditKind.SITE if self.url_scope.current() == "site" else AuditKind.URL
        return AuditRequest(kind, url, categories, options=self.audit_options())

    def _on_mode_changed(self, mode: str) -> None:
        index = 1 if mode == "html" else 0
        # Nieaktywna strona nie wpływa na wysokość – formularz nie ma pustej przestrzeni.
        for page_index, page in enumerate(self._input_pages):
            policy = (
                QSizePolicy.Policy.Preferred if page_index == index else QSizePolicy.Policy.Ignored
            )
            page.setSizePolicy(policy, policy)
        self.inputs.setCurrentIndex(index)
        self.inputs.adjustSize()
        self._update_state()
        if self.isVisible():
            self._focus_input()

    def _focus_input(self) -> None:
        target = self.html_edit if self.mode_switch.current() == "html" else self.url_input
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        # Fokus przewija widok do pola; początek formularza (źródło danych, ostrzeżenie trybu
        # „Kod HTML” i „Pobierz kod”) ma pozostać widoczny także w oknie 980 × 640.
        self.scroll_area.verticalScrollBar().setValue(0)

    def _on_html_changed(self) -> None:
        length = len(self.html_edit.toPlainText())
        self.html_counter.setText(count_pl(length, "znak", "znaki", "znaków"))
        self._update_state()

    def _update_state(self) -> None:
        if self.mode_switch.current() == "html":
            has_html = bool(self.html_edit.toPlainText().strip())
            problem = (
                None
                if has_html
                else "Wklej kod HTML, wczytaj plik z dysku albo pobierz kod ze strony."
            )
            if self.fetch_runner.busy:
                problem = "Trwa pobieranie kodu strony – poczekaj na koniec albo je anuluj."
        else:
            problem = self._validate_url()
        if problem is None and not self.selected_categories():
            problem = "Zaznacz przynajmniej jeden obszar audytu."
        ready = problem is None
        self._update_lab_controls()
        self.start_button.setEnabled(ready)
        self.start_button.setToolTip(problem or "Rozpocznij audyt (Enter)")
        ready_text = "Wszystko gotowe – możesz rozpocząć audyt."
        if self.mode_switch.current() == "url" and self.url_scope.current() == "site":
            ready_text = (
                f"Wszystko gotowe – crawler przeanalizuje do {_pages(self.max_pages.value())} "
                f"(głębokość {self.max_depth.value()})."
            )
        if self.mode_switch.current() == "url":
            ready_text += self._lab_hint()
        self.start_hint.setText(problem or ready_text)
        self.start_hint.setProperty("tone", "positive" if ready else "")
        repolish(self.start_hint)

    def _lab_hint(self) -> str:
        options = self.audit_options()
        categories = self.selected_categories()
        site = self.url_scope.current() == "site"
        parts = []
        if AuditCategory.PERFORMANCE in categories and options.lighthouse_enabled:
            modes = self.lighthouse_mode.button(self.lighthouse_mode.current()).text()
            pages = f"do {_pages(options.lighthouse_max_pages)}, " if site else ""
            parts.append(f"Lighthouse: {pages}{modes.lower()}")
        if AuditCategory.ACCESSIBILITY in categories and options.run_axe:
            parts.append(f"axe-core: do {_pages(options.a11y_max_pages)}" if site else "axe-core")
        if AuditCategory.UX in categories:
            parts.append(
                f"geometria UX: do {_pages(options.ux_max_pages)}"
                if site
                else "geometria UX na renderowanym DOM"
            )
        return f" Pomiary: {'; '.join(parts)}." if parts else ""

    def _update_lab_controls(self) -> None:
        categories = self.selected_categories()
        performance = AuditCategory.PERFORMANCE in categories
        lighthouse = performance and self.lighthouse_mode.current() != "off"
        self.lighthouse_mode.setEnabled(performance)
        self.pagespeed_chip.setEnabled(lighthouse)
        self.google_note.setVisible(lighthouse)
        self.lighthouse_pages.setEnabled(lighthouse)
        accessibility = AuditCategory.ACCESSIBILITY in categories
        self.axe_chip.setEnabled(accessibility)
        self.axe_pages.setEnabled(accessibility and self.axe_chip.isChecked())

    def _validate_url(self) -> str | None:
        text = self.url_input.text().strip()
        normalized = normalize_url(text) if text else None
        self.url_input.set_invalid(bool(text) and normalized is None)
        if not text:
            self._set_url_feedback("Przedrostek https:// zostanie dodany, jeśli go pominiesz.", "")
            return "Wpisz adres strony, którą chcesz sprawdzić."
        if normalized is None:
            # Wersja 2.8.0: adres z danymi logowania ma własny komunikat (nie trafia nigdzie dalej).
            self._set_url_feedback(url_problem(text) or INVALID_URL_MESSAGE, "negative")
            return "Popraw adres strony."
        self._set_url_feedback(f"Zostanie sprawdzony adres: {normalized}", "positive")
        return None

    def _set_url_feedback(self, text: str, tone: str) -> None:
        self.url_feedback.setText(text)
        self.url_feedback.setProperty("tone", tone)
        repolish(self.url_feedback)

    # --- Akcje -----------------------------------------------------------------------------

    def _start_if_ready(self) -> None:
        request = self.build_request()
        if request is None:
            return
        start_ai_audit = self.context.start_ai_audit
        if self.ai_selector is None or start_ai_audit is None:
            self.context.start_audit(request)
            return
        # Wybór AI powstaje w chwili kliknięcia i nie zmienia się do końca audytu.
        selection = self.ai_selector.current_selection()
        start_ai_audit(request, selection)
        self.ai_selector.reset_to_default()

    def paste_from_clipboard(self) -> None:
        text = QGuiApplication.clipboard().text()
        if not text.strip():
            self.context.notify("Schowek nie zawiera tekstu do wklejenia.", "warning")
            return
        self.mode_switch.set_current("html")
        self.html_edit.setPlainText(text)
        self._source_name = None

    def _choose_file(self) -> None:
        file_name, _ = QFileDialog.getOpenFileName(
            self, "Wczytaj plik HTML", "", "Pliki HTML (*.html *.htm);;Wszystkie pliki (*.*)"
        )
        if file_name:
            self.load_html_file(Path(file_name))

    def load_html_file(self, path: Path) -> None:
        try:
            if path.stat().st_size > MAX_HTML_BYTES:
                self.context.notify(
                    "Plik jest większy niż 5 MB – wybierz mniejszy plik HTML.", "warning"
                )
                return
            data = path.read_bytes()
        except OSError as error:
            self.context.notify(f"Nie udało się wczytać pliku: {error.strerror or error}", "error")
            return
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1250", errors="replace")
        self.mode_switch.set_current("html")
        self.html_edit.setPlainText(text)
        self._source_name = path.name
        self.context.notify(f"Wczytano plik {path.name}.", "success")

    def _clear_html(self) -> None:
        self.html_edit.clear()
        self._source_name = None
        self.html_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    # --- „Pobierz kod” (wersja 2.8.0) ----------------------------------------------------------

    def fetch_source(self) -> bool:
        """Uruchamia pobieranie kodu strony w tle; ``False`` – niepoprawny adres albo trwa
        poprzednie pobieranie."""
        if self.fetch_runner.busy:
            return False
        text = self.fetch_url_input.text().strip()
        url = normalize_url(text) if text else None
        if url is None:
            message = (
                url_problem(text) or INVALID_URL_MESSAGE
                if text
                else "Wpisz adres strony, z której chcesz pobrać kod."
            )
            self.fetch_url_input.set_invalid(bool(text))
            self._set_fetch_status(message, "negative")
            return False
        render = self.fetch_mode.current() == "rendered"
        return self.fetch_runner.start(
            SourceFetchJob(url, render=render, timeout_s=self.timeout.value())
        )

    def cancel_fetch(self) -> None:
        self.fetch_runner.cancel()

    def shutdown(self) -> None:
        """Zamknięcie okna: przerwanie pobierania kodu (wątek i przeglądarka są zamykane)."""
        self.fetch_runner.shutdown()

    def _on_fetch_url_changed(self, _text: str) -> None:
        self.fetch_url_input.set_invalid(False)
        if not self.fetch_runner.busy:
            self._set_fetch_status("", "")

    def _set_fetch_busy(self, busy: bool) -> None:
        self.fetch_button.setVisible(not busy)
        self.fetch_cancel_button.setVisible(busy)
        self.fetch_url_input.setReadOnly(busy)
        self.fetch_mode.setEnabled(not busy)
        self._update_state()

    def _set_fetch_status(self, text: str, tone: str) -> None:
        self.fetch_status.setText(text)
        self.fetch_status.setProperty("tone", tone)
        repolish(self.fetch_status)

    def _on_fetch_started(self, job: SourceFetchJob) -> None:
        action = "Pobieranie i renderowanie kodu" if job.render else "Pobieranie kodu"
        self._set_fetch_busy(True)
        self._set_fetch_status(f"{action}: {job.url}…", "")

    def _on_fetch_finished(self, job: SourceFetchJob, source: PageSource) -> None:
        self._set_fetch_busy(False)
        html = source.html if job.render else source.server_html
        self.html_edit.setPlainText(html)
        self._source_name = source.final_url  # nazwa źródła audytu HTML – adres strony
        kind = "po wyrenderowaniu" if job.render else "z serwera"
        size = format_size(len(html.encode("utf-8")))
        self._set_fetch_status(
            f"Pobrano kod {kind} ({size}, HTTP {source.status}) z {source.final_url}.", "positive"
        )
        self.context.notify("Kod strony trafił do edytora.", "success")
        self.html_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_fetch_failed(self, _job: SourceFetchJob, message: str) -> None:
        self._set_fetch_busy(False)
        self._set_fetch_status(message, "negative")
        self.context.notify("Nie udało się pobrać kodu strony.", "error")

    def _on_fetch_cancelled(self, _job: SourceFetchJob) -> None:
        self._set_fetch_busy(False)
        self._set_fetch_status("Pobieranie kodu przerwane.", "")
