"""Testy interfejsu: nawigacja, formularz audytu, historia, responsywność i ostrzeżenia Qt."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray, QPoint, QRect
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from audyt_stron.core.demo_data import DemoAuditRepository
from audyt_stron.core.models import AuditCategory, AuditKind, AuditRequest
from audyt_stron.paths import UI_ICONS_DIR
from audyt_stron.ui.icons import svg_source
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views import VIEW_SPECS
from audyt_stron.ui.views.base import ViewContext
from audyt_stron.ui.views.dashboard import DashboardView
from audyt_stron.ui.views.history import AuditTableModel, HistoryView
from audyt_stron.ui.views.new_audit import NewAuditView

# Od minimalnego rozmiaru okna, przez typowe ekrany (także 125% i 150%), po duży monitor.
WINDOW_SIZES = [(980, 640), (1280, 800), (1536, 816), (1707, 960), (2560, 1400)]
# Ostrzeżenia platformy testowej „offscreen”, niezwiązane z kodem aplikacji.
PLATFORM_NOISE = ("propagateSizeHints",)


def _dashboard(window: MainWindow) -> DashboardView:
    view = window.view("dashboard")
    assert isinstance(view, DashboardView)
    return view


def _new_audit_view() -> tuple[NewAuditView, list[AuditRequest], list[tuple[str, str]]]:
    requests: list[AuditRequest] = []
    notes: list[tuple[str, str]] = []
    context = ViewContext(
        navigate=lambda key, **params: None,
        notify=lambda message, level: notes.append((message, level)),
        start_audit=requests.append,
        repository=DemoAuditRepository(),
    )
    return NewAuditView(context), requests, notes


def test_every_view_is_reachable_from_navigation(main_window: MainWindow) -> None:
    for spec in VIEW_SPECS:
        if not spec.in_navigation:
            continue  # widoki pomocnicze (postęp, wyniki) – osobny test poniżej
        main_window.sidebar.button(spec.key).click()
        assert main_window.current_key == spec.key
        assert isinstance(main_window.stack.currentWidget(), spec.view_class)
        assert main_window.header.title_label.text() == spec.title
        assert main_window.windowTitle() == spec.title
        assert main_window.sidebar.button(spec.key).isChecked()


def test_helper_views_highlight_their_section(main_window: MainWindow) -> None:
    helpers = [spec for spec in VIEW_SPECS if not spec.in_navigation]
    assert {spec.key for spec in helpers} == {
        "audit_progress",
        "history_detail",
        "page_result",
        "site_result",
    }
    for spec in helpers:
        main_window.navigate_to(spec.key)
        assert isinstance(main_window.stack.currentWidget(), spec.view_class)
        assert spec.nav_key is not None
        assert main_window.sidebar.button(spec.nav_key).isChecked()
        assert main_window.header.title_label.text() == spec.title


def test_new_audit_button_is_hidden_only_in_new_audit_view(main_window: MainWindow) -> None:
    main_window.navigate_to("new_audit")
    assert main_window.header.new_audit_button.isHidden()
    main_window.navigate_to("history")
    assert not main_window.header.new_audit_button.isHidden()


def test_navigation_never_puts_keyboard_focus_on_a_button(main_window: MainWindow) -> None:
    for key in ("dashboard", "history", "new_audit", "settings", "dashboard"):
        main_window.navigate_to(key)
        focus = main_window.focusWidget()
        view = main_window.view(key)
        if isinstance(view, NewAuditView):
            assert focus is view.url_input  # od razu można wpisywać adres
        else:
            assert focus is main_window.stack
            assert not isinstance(focus, QAbstractButton)


def test_dashboard_cards_open_new_audit_in_selected_mode(main_window: MainWindow) -> None:
    dashboard = _dashboard(main_window)
    dashboard.hero.html_card.click()
    view = main_window.view("new_audit")
    assert isinstance(view, NewAuditView)
    assert main_window.current_key == "new_audit"
    assert view.mode_switch.current() == "html"
    main_window.navigate_to("dashboard")
    dashboard.hero.url_card.click()
    assert view.mode_switch.current() == "url"


def test_recent_audit_opens_history_with_that_audit_selected(main_window: MainWindow) -> None:
    row = _dashboard(main_window).recent.rows[2]
    row.click()
    history = main_window.view("history")
    assert isinstance(history, HistoryView)
    assert main_window.current_key == "history"
    selected = history.table.selectionModel().selectedRows()
    assert len(selected) == 1
    assert selected[0].data(AuditTableModel.AUDIT_ROLE) == row.audit


@pytest.mark.usefixtures("qapp")
def test_url_form_validates_input_and_builds_request() -> None:
    view, requests, _ = _new_audit_view()
    assert not view.start_button.isEnabled()
    view.url_input.setText("nie adres")
    assert not view.start_button.isEnabled()
    assert view.url_input.property("invalid") is True
    view.url_input.setText("Example.com/oferta")
    assert view.start_button.isEnabled()
    view.start_button.click()
    assert requests == [
        AuditRequest(AuditKind.URL, "https://example.com/oferta", tuple(AuditCategory))
    ]


@pytest.mark.usefixtures("qapp")
def test_audit_needs_at_least_one_category() -> None:
    view, _, _ = _new_audit_view()
    view.url_input.setText("example.com")
    for chip in view.category_chips.values():
        chip.setChecked(False)
    assert not view.start_button.isEnabled()
    assert "obszar" in view.start_button.toolTip()
    view.category_chips[AuditCategory.SEO].setChecked(True)
    request = view.build_request()
    assert request is not None and request.categories == (AuditCategory.SEO,)


@pytest.mark.usefixtures("qapp")
def test_html_mode_requires_code_and_loads_files(tmp_path: Path) -> None:
    view, requests, notes = _new_audit_view()
    view.mode_switch.set_current("html")
    assert not view.start_button.isEnabled()
    page = tmp_path / "strona.html"
    page.write_text("<!DOCTYPE html><title>Zażółć</title>", encoding="utf-8")
    view.load_html_file(page)
    assert view.start_button.isEnabled()
    assert notes[-1] == ("Wczytano plik strona.html.", "success")
    view.start_button.click()
    assert requests[-1].kind is AuditKind.HTML
    assert requests[-1].source_name == "strona.html"
    assert "Zażółć" in requests[-1].target


def test_history_filters_by_text_and_kind(main_window: MainWindow) -> None:
    history = main_window.view("history")
    assert isinstance(history, HistoryView)
    assert history.proxy.rowCount() == 12
    history.search.setText("blog.example.org")
    assert history.proxy.rowCount() == 2
    history.search.clear()
    history.kind_filter.set_current("html")
    assert history.proxy.rowCount() == 4
    history.search.setText("nie-ma-takiego-audytu")
    assert history.empty_label.isVisibleTo(history)
    assert not history.table.isVisibleTo(history)


@pytest.mark.parametrize("size", WINDOW_SIZES)
def test_dashboard_cards_never_overlap(
    main_window: MainWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    main_window.resize(*size)
    qapp.processEvents()
    dashboard = _dashboard(main_window)
    sections: list[QWidget] = [
        dashboard.hero,
        dashboard.last_result,
        dashboard.stats,
        dashboard.recent,
        dashboard.quick_actions,
    ]
    stat_cards: list[QWidget] = list(dashboard.stats.cards)
    rects = {
        widget: QRect(widget.mapTo(dashboard.canvas, QPoint(0, 0)), widget.size())
        for widget in sections + stat_cards
    }
    canvas_width = dashboard.canvas.width()
    for widget, rect in rects.items():
        assert rect.left() >= 0 and rect.right() < canvas_width, type(widget).__name__
    for group in (sections, stat_cards):
        for first, second in itertools.combinations(group, 2):
            assert not rects[first].intersects(rects[second])
    expected_mode = "narrow" if size[0] < 1100 else "medium" if size[0] < 1400 else "wide"
    assert dashboard.layout_mode == expected_mode


@pytest.mark.parametrize("size", [WINDOW_SIZES[0], WINDOW_SIZES[-1]])
def test_wrapped_texts_are_never_clipped(
    main_window: MainWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    main_window.resize(*size)
    for spec in VIEW_SPECS:
        main_window.navigate_to(spec.key)
        qapp.processEvents()
        view = main_window.view(spec.key)
        for label in view.findChildren(QLabel):
            if label.wordWrap() and label.text() and label.isVisible():
                needed = label.heightForWidth(label.width())
                assert label.height() >= needed, f"{spec.key}: {label.text()[:40]!r}"


def test_ui_produces_no_qt_warnings(
    qt_warnings: list[str], main_window: MainWindow, qapp: QApplication
) -> None:
    for spec in VIEW_SPECS:
        main_window.navigate_to(spec.key)
        qapp.processEvents()
    for size in WINDOW_SIZES:
        main_window.resize(*size)
        qapp.processEvents()
    main_window.show_notification("Powiadomienie testowe", "success")
    qapp.processEvents()
    relevant = [m for m in qt_warnings if not any(noise in m for noise in PLATFORM_NOISE)]
    assert relevant == []


@pytest.mark.usefixtures("qapp")
def test_ui_icons_are_valid_and_complete() -> None:
    files = sorted(UI_ICONS_DIR.glob("*.svg"))
    assert len(files) >= 20
    for path in files:
        svg = svg_source(path.stem).replace("currentColor", "#FFFFFF")
        assert QSvgRenderer(QByteArray(svg.encode())).isValid(), path.name
    for spec in VIEW_SPECS:
        assert (UI_ICONS_DIR / f"{spec.icon}.svg").is_file(), spec.icon
