"""Etap 27: błędy układu znalezione w teście akceptacyjnym gotowego EXE (980 × 640 i więcej).

* zakładki sekcji wyniku strony i witryny miały szerokość 0 – przełącznik był pustą „pigułką”
  (wcześniejszy test sprawdzał tylko ``isVisibleTo``, prawdziwe także dla przycisku 0 px),
* Nowy audyt → Cała witryna przy 980 px: sześć przełączników opcji poszerzało formularz poza
  widok (prawa część niedostępna),
* nagłówek „Historyczny wynik” przy 980 px obcinał przyciski akcji i podtytuł,
* pasek filtrów wyniku strony przy 980 px: pole wyszukiwania nachodziło na listę statusu.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import site_snapshot
from tests.test_crawler import crawl

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.engine import AuditEngine
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView
from audyt_stron.ui.widgets.buttons import SegmentedControl

SIZES = [(980, 640), (1360, 860)]
PAGE = (
    '<!doctype html><html lang="pl"><head><meta charset="utf-8"><title>Oferta usług</title>'
    "</head><body><h1>Oferta</h1><p>Tekst oferty dla firm.</p><img src='a.png'></body></html>"
)


def settle(qapp: QApplication, window: MainWindow, size: tuple[int, int]) -> None:
    window.resize(*size)
    for _ in range(5):
        qapp.processEvents()


def assert_segments_have_width(control: SegmentedControl) -> None:
    widths = {button.text(): button.width() for button in control._buttons.values()}
    assert all(width >= 30 for width in widths.values()), widths
    assert control.width() >= sum(widths.values()), (control.width(), widths)


@pytest.mark.parametrize("size", SIZES)
def test_page_result_section_tabs_and_filters_are_usable(
    main_window: MainWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    audit = with_page_assessment(AuditEngine().analyze_html(PAGE, source="test"))
    main_window.navigate_to("page_result", audit=audit)
    settle(qapp, main_window, size)
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    assert_segments_have_width(view.section_switch)
    search, status = view.search.geometry(), view.status_filter.geometry()
    overlap = search.intersected(status)
    assert overlap.width() <= 1 or overlap.height() <= 1, (search, status)
    assert view.scroll_area.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize("size", SIZES)
def test_site_result_tabs_are_usable(
    main_window: MainWindow, qapp: QApplication, size: tuple[int, int]
) -> None:
    site, _http = crawl(
        {"https://example.com/": PAGE, "https://example.com/oferta": PAGE},
        check_resources=False,
        use_sitemap=False,
    )
    main_window.navigate_to("site_result", site=with_site_assessment(site))
    settle(qapp, main_window, size)
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView)
    assert_segments_have_width(view.tabs)
    view.tabs.button("pages").click()
    qapp.processEvents()
    assert view.tabs.current() == "pages"


def test_new_audit_site_mode_fits_minimum_window(
    main_window: MainWindow, qapp: QApplication
) -> None:
    """Czcionki testów offscreen są szersze niż w Windows (bezwzględne dopasowanie sprawdza
    autotest EXE), więc punktem odniesienia jest tryb „Jedna strona” w tym samym oknie."""
    main_window.navigate_to("new_audit", mode="url")
    settle(qapp, main_window, (980, 640))
    view = main_window.view("new_audit")
    assert isinstance(view, NewAuditView)
    baseline = view.canvas.width()
    main_window.navigate_to("new_audit", mode="site")
    settle(qapp, main_window, (980, 640))
    assert view.site_settings.isVisibleTo(view)
    assert view._option_columns < len(view.option_chips)  # przełączniki w dwóch wierszach
    assert view.canvas.width() <= baseline


def test_history_header_uses_icons_when_window_is_narrow(
    qapp: QApplication, tmp_path: Path
) -> None:
    history = HistoryRepository(tmp_path / "historia.sqlite3")
    snapshot = site_snapshot(3)
    history.save(snapshot)
    window = MainWindow(
        QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat),
        history_repository=history,
        repository=history,
    )
    window.show()
    try:
        window.navigate_to("history_detail", audit_id=snapshot.audit_id)
        settle(qapp, window, (980, 640))
        buttons = window.header._visible_actions()
        assert buttons and all(not button.text() for button in buttons)
        assert {button.accessibleName() for button in buttons} == {
            "Wróć do historii",
            "Porównaj",
            "Raport",
        }
        assert all(button.toolTip() for button in buttons)
        assert all(button.width() >= button.sizeHint().width() for button in buttons)
        settle(qapp, window, (2400, 1000))
        assert [button.text() for button in buttons] == ["Wróć do historii", "Porównaj", "Raport"]
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()
