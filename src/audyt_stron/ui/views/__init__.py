"""Rejestr widoków (sekcji) aplikacji.

Dodanie modułu: utwórz podklasę ``BaseView`` (lub ``ScrollView``) i dopisz ``ViewSpec`` poniżej –
panel nawigacji, skrót klawiszowy, podpowiedź i górny pasek skonfigurują się automatycznie.
Widoki pomocnicze (postęp i wyniki audytu) mają ``nav_key`` – nie mają własnej pozycji w panelu.
"""

from audyt_stron.ui.views.audit_progress import AuditProgressView
from audyt_stron.ui.views.base import BaseView, ViewContext, ViewSpec
from audyt_stron.ui.views.comparisons import ComparisonsView
from audyt_stron.ui.views.dashboard import DashboardView
from audyt_stron.ui.views.history import HistoryView
from audyt_stron.ui.views.history_detail import HistoricalAuditView
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.reports import ReportsView
from audyt_stron.ui.views.settings import SettingsView
from audyt_stron.ui.views.site_result import SiteResultView

VIEW_SPECS: tuple[ViewSpec, ...] = (
    ViewSpec(
        "dashboard",
        "Dashboard",
        "Przegląd audytów i szybki start",
        "dashboard",
        DashboardView,
        "Ctrl+1",
        "przegląd wyników i szybki start",
    ),
    ViewSpec(
        "new_audit",
        "Nowy audyt",
        "Sprawdź stronę internetową albo kod HTML",
        "new-audit",
        NewAuditView,
        "Ctrl+2",
        "audyt adresu URL lub kodu HTML",
    ),
    ViewSpec(
        "history",
        "Historia",
        "Wszystkie wykonane audyty",
        "history",
        HistoryView,
        "Ctrl+3",
        "lista wykonanych audytów",
    ),
    ViewSpec(
        "comparisons",
        "Porównania",
        "Zestawienia wyników audytów",
        "compare",
        ComparisonsView,
        "Ctrl+4",
        "porównywanie wyników audytów",
    ),
    ViewSpec(
        "reports",
        "Raporty",
        "Raporty z wyników audytów",
        "reports",
        ReportsView,
        "Ctrl+5",
        "raporty z audytów",
    ),
    ViewSpec(
        "settings",
        "Ustawienia",
        "AI i API, dane aplikacji, skróty i informacje o programie",
        "settings",
        SettingsView,
        "Ctrl+6",
        "AI i API, dane aplikacji i informacje o programie",
        pinned_bottom=True,
    ),
    ViewSpec(
        "audit_progress",
        "Audyt w toku",
        "Postęp analizy – możesz go anulować w dowolnej chwili",
        "new-audit",
        AuditProgressView,
        "",
        "postęp audytu",
        nav_key="new_audit",
    ),
    ViewSpec(
        "page_result",
        "Wynik audytu",
        "Sprawdzenia strony z zaleceniami",
        "new-audit",
        PageResultView,
        "",
        "wynik audytu strony",
        nav_key="new_audit",
    ),
    ViewSpec(
        "site_result",
        "Wynik skanowania witryny",
        "Podstrony, problemy zbiorcze i pominięte adresy",
        "new-audit",
        SiteResultView,
        "",
        "wynik skanowania witryny",
        nav_key="new_audit",
    ),
    ViewSpec(
        "history_detail",
        "Historyczny wynik",
        "Niezmienny snapshot audytu · tryb tylko do odczytu",
        "history",
        HistoricalAuditView,
        "",
        "historyczny wynik audytu",
        nav_key="history",
    ),
)
VIEWS_BY_KEY = {spec.key: spec for spec in VIEW_SPECS}

__all__ = ["VIEWS_BY_KEY", "VIEW_SPECS", "BaseView", "ViewContext", "ViewSpec"]
