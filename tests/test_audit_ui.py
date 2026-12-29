"""Etapy 3–5 w interfejsie: audyt w tle, widok postępu, wyniki strony i witryny, anulowanie,
błędy bez tracebacków i responsywność okna w trakcie skanowania."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.audit.models import IssueScope, PageAudit, RuleStatus
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.demo_data import DemoAuditRepository
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
    RenderMode,
    ScopeMode,
)
from audyt_stron.core.runner import AuditOutcome, run_audit
from audyt_stron.ui.audit_runner import UNEXPECTED_ERROR, AuditRunner
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.audit_progress import AuditProgressView
from audyt_stron.ui.views.base import ViewContext
from audyt_stron.ui.views.new_audit import NewAuditView
from audyt_stron.ui.views.page_result import PageResultView
from audyt_stron.ui.views.site_result import SiteResultView

FIXTURES = Path(__file__).parent / "fixtures"
ALL = tuple(AuditCategory)


def wait_until(qapp: QApplication, condition: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Przekroczono czas oczekiwania w teście")
        qapp.processEvents()
        time.sleep(0.01)


def slow_page(
    title: str, links: tuple[str, ...], delay: float
) -> Callable[[BaseHTTPRequestHandler], None]:
    body = html_page(title, links=links).body
    data = body.encode() if isinstance(body, str) else body

    def handler(request: BaseHTTPRequestHandler) -> None:
        time.sleep(delay)
        request.send_response(200)
        request.send_header("Content-Type", "text/html; charset=utf-8")
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)

    return handler


SITE_ROUTES = {
    "/": html_page("Start", links=("/a", "/b", "/blog/wpis")),
    "/a": html_page("A", links=("/", "/c")),
    "/b": html_page("B", body='<img src="x.jpg">'),
    "/c": html_page("C"),
    "/blog/wpis": html_page("Wpis"),
    "/404": Response("<html>brak</html>", 404),
}


@pytest.fixture
def local_site(monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalSite]:
    # Lokalny serwer testowy działa na 127.0.0.1 – domyślnie blokowanym (ochrona SSRF).
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    with LocalSite(SITE_ROUTES) as site:
        yield site


#: Bez kosztownych pomiarów Etapów 8–9 (Lighthouse, axe-core) – mają własne testy.
NO_LAB = AuditOptions(delay_s=0.0, perf_mobile=False, perf_desktop=False, run_axe=False)


def site_request(url: str, **options: Any) -> AuditRequest:
    settings = replace(NO_LAB, **options)
    return AuditRequest(AuditKind.SITE, url, ALL, options=settings)


def url_request(url: str) -> AuditRequest:
    return AuditRequest(AuditKind.URL, url, ALL, options=NO_LAB)


# --- warstwa wykonania bez Qt -----------------------------------------------------------------


def test_run_audit_dispatches_by_kind(local_site: LocalSite) -> None:
    html = run_audit(AuditRequest(AuditKind.HTML, "<title>x</title>", ALL, "plik.html"))
    assert isinstance(html, PageAudit) and html.source == "plik.html" and html.fetch is None
    page = run_audit(url_request(local_site.url("/a")))
    assert isinstance(page, PageAudit) and page.fetch is not None and page.fetch.status == 200
    site = run_audit(site_request(local_site.url("/")))
    assert isinstance(site, SiteAudit) and len(site.analysed) == 5


def test_run_audit_respects_selected_categories() -> None:
    audit = run_audit(AuditRequest(AuditKind.HTML, "<p>x</p>", (AuditCategory.SEO,)))
    assert isinstance(audit, PageAudit)
    areas = {result.category.area for result in audit.results}
    assert areas <= {AuditCategory.SEO, None}


# --- AuditRunner ------------------------------------------------------------------------------


def test_runner_reports_unexpected_errors_without_traceback(
    qapp: QApplication, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(request: AuditRequest, **kwargs: object) -> PageAudit:
        raise RuntimeError("wewnętrzny szczegół")

    runner = AuditRunner(audit=broken)
    failures: list[str] = []
    runner.failed.connect(lambda _request, message: failures.append(message))
    with caplog.at_level(logging.ERROR):
        assert runner.start(AuditRequest(AuditKind.HTML, "<p>", ALL))
        wait_until(qapp, lambda: bool(failures) and runner.running_threads() == 0)
    assert failures == [UNEXPECTED_ERROR]
    assert "Traceback" not in failures[0] and "wewnętrzny" not in failures[0]
    assert any(record.exc_info for record in caplog.records)  # traceback w dzienniku


def test_runner_allows_one_audit_at_a_time(qapp: QApplication) -> None:
    started: list[CancelToken] = []

    def waiting(request: AuditRequest, *, cancel: CancelToken, **kwargs: object) -> AuditOutcome:
        started.append(cancel)
        cancel.wait(5)
        return run_audit(request)

    runner = AuditRunner(audit=waiting)
    request = AuditRequest(AuditKind.HTML, "<p>", ALL)
    assert runner.start(request)
    assert not runner.start(request)
    wait_until(qapp, lambda: bool(started))
    runner.shutdown()
    assert runner.running_threads() == 0
    wait_until(qapp, lambda: not runner.busy)


# --- okno główne: HTML i URL ------------------------------------------------------------------


def test_html_audit_shows_real_results(main_window: MainWindow, qapp: QApplication) -> None:
    html = (FIXTURES / "broken_page.html").read_text(encoding="utf-8")
    main_window.start_audit(AuditRequest(AuditKind.HTML, html, ALL, "broken_page.html"))
    assert main_window.current_key == "audit_progress"
    wait_until(qapp, lambda: main_window.current_key == "page_result")
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView) and view.audit is not None
    audit = view.audit
    assert audit.source == "broken_page.html"
    counts = audit.status_counts()
    assert view.tiles[RuleStatus.ERROR].value_label.text() == str(counts[RuleStatus.ERROR])
    assert view.tiles[None].value_label.text() == str(len(audit.results))
    # domyślnie widać tylko problemy, najpierw błędy
    visible = view.visible_items()
    assert visible and all(item.result.status.is_problem for item in visible)
    assert visible[0].result.status is RuleStatus.ERROR
    view.set_status_filter("all")
    assert len(view.visible_items()) == len(audit.results)
    view.set_status_filter(RuleStatus.PASS.value)
    assert all(item.result.status is RuleStatus.PASS for item in view.visible_items())
    view.set_status_filter("all")
    view.search.setText("alt")
    assert view.visible_items() and all(item.matches("alt") for item in view.visible_items())
    view.search.clear()
    item = next(i for i in view.items if i.result.rule_id == "a11y.img.alt_missing")
    item.header.click()
    assert item.expanded and item.details is not None
    texts = " ".join(label.text() for label in item.details.findChildren(type(view.count_label)))
    assert item.result.recommendation in texts and '<img src="a.jpg">' in texts
    assert view.back_button.isHidden()


def test_category_filter(main_window: MainWindow, qapp: QApplication) -> None:
    main_window.start_audit(AuditRequest(AuditKind.HTML, "<img src=a.png><h1></h1>", ALL))
    wait_until(qapp, lambda: main_window.current_key == "page_result")
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView)
    view.set_status_filter("all")
    first = view.items[0].result.category
    view.set_category_filter(first)
    assert all(item.result.category is first for item in view.visible_items())


def test_url_audit_and_failure_messages(
    main_window: MainWindow, qapp: QApplication, local_site: LocalSite
) -> None:
    main_window.start_audit(url_request(local_site.url("/a")))
    wait_until(qapp, lambda: main_window.current_key == "page_result")
    view = main_window.view("page_result")
    assert isinstance(view, PageResultView) and view.audit is not None
    assert view.audit.fetch is not None and view.audit.fetch.method == "HTTP"

    main_window.start_audit(url_request(local_site.url("/404")))
    progress = main_window.view("audit_progress")
    assert isinstance(progress, AuditProgressView)
    wait_until(qapp, lambda: progress.error_label.isVisibleTo(progress))
    assert main_window.current_key == "audit_progress"
    assert "HTTP 404" in progress.error_label.text()
    assert "Traceback" not in progress.error_label.text()
    assert progress.retry_button.isVisibleTo(progress) and not progress.cancel_button.isVisibleTo(
        progress
    )


def test_blocked_address_is_reported(main_window: MainWindow, qapp: QApplication) -> None:
    main_window.start_audit(url_request("http://192.168.1.1/"))
    progress = main_window.view("audit_progress")
    assert isinstance(progress, AuditProgressView)
    wait_until(qapp, lambda: progress.error_label.isVisibleTo(progress))
    assert "prywatn" in progress.error_label.text() or "lokaln" in progress.error_label.text()


# --- okno główne: witryna ---------------------------------------------------------------------


def test_site_crawl_results_and_page_details(
    main_window: MainWindow, qapp: QApplication, local_site: LocalSite
) -> None:
    main_window.start_audit(site_request(local_site.url("/"), include_blog=False))
    wait_until(qapp, lambda: main_window.current_key == "site_result")
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView) and view.site is not None
    site = view.site
    assert {page.url.rsplit("/", 1)[-1] for page in site.analysed} == {"", "a", "b", "c"}
    assert any("blog" in item.reason for item in site.skipped)
    assert view.pages_table.row_count() == len(site.pages)
    assert view.tiles["analysed"].value_label.text() == "4"
    # problem jednej strony w zakładce Dostępność: filtr podstrony i dowody z adresem
    issue = next(i for i in site.issues if i.rule_id == "a11y.img.alt_missing")
    assert issue.scope is IssueScope.PAGE and issue.affected_url_count == 1
    target = issue.affected_urls[0]
    view.a11y_issues.select_page(target)
    assert any(item.issue.rule_id == issue.rule_id for item in view.a11y_issues.visible_items())
    assert all(target in item.issue.affected_urls for item in view.a11y_issues.visible_items())
    view.a11y_issues.select_page(None)
    item = next(i for i in view.a11y_issues.items if i.issue.rule_id == issue.rule_id)
    item.set_expanded(True)
    assert item.details is not None and '<img src="x.jpg">' in issue.evidence[0].snippet
    # otwarcie strony z dowodu problemu: szczegóły z kontekstem witryny i powrót
    item.open_url.emit(target)
    assert main_window.current_key == "page_result"
    page_view = main_window.view("page_result")
    assert isinstance(page_view, PageResultView)
    assert not page_view.back_button.isHidden()
    assert page_view.context_card.isVisibleTo(page_view)
    page_view.back_button.click()
    assert main_window.current_key == "site_result"
    # szczegóły podstrony z tabeli podstron
    view._open_page(view.pages_table.payload_at(0))
    assert main_window.current_key == "page_result"


def test_limits_from_the_form_are_used(
    main_window: MainWindow, qapp: QApplication, local_site: LocalSite
) -> None:
    main_window.start_audit(site_request(local_site.url("/"), max_pages=2))
    wait_until(qapp, lambda: main_window.current_key == "site_result")
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView) and view.site is not None
    assert len(view.site.pages) == 2
    main_window.start_audit(site_request(local_site.url("/"), max_depth=0))
    wait_until(
        qapp, lambda: main_window.current_key == "site_result" and not main_window.runner.busy
    )
    assert view.site is not None and len(view.site.pages) == 1


def test_cancel_crawl_and_gui_stays_responsive(
    main_window: MainWindow, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    links = tuple(f"/s{i}" for i in range(20))
    routes = {"/": slow_page("Start", links, 0.05)}
    routes.update({link: slow_page(link, (), 0.3) for link in links})
    ticks: list[float] = []
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    with LocalSite(routes) as site:
        main_window.start_audit(site_request(site.url("/"), use_sitemap=False))
        progress = main_window.view("audit_progress")
        assert isinstance(progress, AuditProgressView)
        timer.start()
        wait_until(qapp, lambda: int(progress.stats["analysed"].value_label.text()) >= 2)
        for size in ((980, 640), (1600, 900), (1200, 760)):  # zmiana rozmiaru w trakcie audytu
            main_window.resize(*size)
            qapp.processEvents()
        main_window.navigate_to("new_audit")  # w trakcie audytu prowadzi do postępu
        assert main_window.current_key == "audit_progress"
        progress.cancel_button.click()
        assert not progress.cancel_button.isEnabled()
        wait_until(qapp, lambda: not main_window.runner.busy)
        timer.stop()
    assert main_window.current_key == "site_result"
    view = main_window.view("site_result")
    assert isinstance(view, SiteResultView) and view.site is not None
    assert view.site.cancelled and len(view.site.pages) < 21
    gaps = [later - earlier for earlier, later in pairwise(ticks)]
    assert gaps and max(gaps) < 0.5  # pętla zdarzeń nie była blokowana


def test_closing_window_during_audit_stops_worker(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", "1")
    routes = {"/": slow_page("Start", tuple(f"/s{i}" for i in range(10)), 0.1)}
    routes.update({f"/s{i}": slow_page("S", (), 0.5) for i in range(10)})
    with LocalSite(routes) as site:
        window = MainWindow()
        window.start_audit(site_request(site.url("/")))
        wait_until(qapp, lambda: window.runner.busy)
        started = time.monotonic()
        window.close()
        assert time.monotonic() - started < 5
        assert window.runner.running_threads() == 0
        window.deleteLater()
        qapp.processEvents()


# --- formularz ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("qapp")
def test_form_builds_site_request_with_settings() -> None:
    requests: list[AuditRequest] = []
    context = ViewContext(
        navigate=lambda key, **params: None,
        notify=lambda message, level: None,
        start_audit=requests.append,
        repository=DemoAuditRepository(),
    )
    view = NewAuditView(context)
    view.url_input.setText("firma.example")
    assert view.site_settings.isHidden() and not view.max_pages.isEnabled()
    view.activate(mode="site")
    assert view.url_scope.current() == "site" and not view.site_settings.isHidden()
    view.max_pages.setValue(7)
    view.max_depth.setValue(1)
    view.timeout.setValue(20)
    view.scope_mode.set_current(ScopeMode.SUBDOMAINS.value)
    view.option_chips["respect_robots"].setChecked(False)
    view.option_chips["include_params"].setChecked(True)
    assert "do 7 stron" in view.start_hint.text()
    view.start_button.click()
    request = requests[-1]
    assert request.kind is AuditKind.SITE and request.target == "https://firma.example"
    options = request.options
    assert (options.max_pages, options.max_depth, options.timeout_s) == (7, 1, 20)
    assert options.scope is ScopeMode.SUBDOMAINS
    assert not options.respect_robots and options.include_params and options.use_sitemap
    # Wersja 2.8.0: renderowanie JavaScript domyślnie „Automatycznie” (wcześniej wyłączone).
    assert options.render_mode is RenderMode.AUTO
    view.url_scope.set_current("page")
    view.start_button.click()
    assert requests[-1].kind is AuditKind.URL


@pytest.mark.usefixtures("qapp")
def test_rule_details_show_html_tags_as_text() -> None:
    from audyt_stron.core.audit.engine import AuditEngine
    from audyt_stron.ui.widgets.results import RuleItem

    audit = AuditEngine().analyze_html('<div onclick="go()"></div>', source="x")
    result = next(r for r in audit.results if r.rule_id == "a11y.interactive.no_name")
    item = RuleItem(result)
    item.set_expanded(True)
    assert item.details is not None
    labels = item.details.findChildren(QLabel)
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
    assert any("<button>" in label.text() for label in labels)
    assert any('<div onclick="go()">' in label.text() for label in labels)
