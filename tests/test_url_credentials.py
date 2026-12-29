"""Wersja 2.8.0: adresy z danymi logowania (``https://użytkownik:hasło@host/``).

Nowe adresy z loginem i hasłem są odrzucane (formularz, ochrona sieciowa, przekierowania,
odnośniki crawlera), a raporty i porównania ze starszych zapisów historii nie pokazują danych
logowania (sanityzacja tekstów raportu).
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication
from tests.fake_secrets import fake_password
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot
from tests.test_crawler import FakeHttp
from tests.web import LocalSite, html_page, redirect

from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.comparison import compare_snapshots
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.serialization import snapshot_from_json, snapshot_json
from audyt_stron.core.models import AuditOptions, RenderMode
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.net.http_fetcher import HTTPFetcher
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchOptions
from audyt_stron.core.net.security import (
    CREDENTIALS_MESSAGE,
    BlockedUrlError,
    NetworkPolicy,
    check_url_allowed,
)
from audyt_stron.core.net.urls import normalize_url as normalize_link
from audyt_stron.core.net.urls import resolve_link
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import (
    ReportRequest,
    build_comparison_report,
    build_report,
    generate_report,
    render_html,
)
from audyt_stron.core.reporting.privacy import Sanitizer
from audyt_stron.core.validation import (
    INVALID_URL_MESSAGE,
    has_credentials,
    normalize_url,
    url_problem,
)
from audyt_stron.logging_setup import LOG_FORMAT, RedactingFormatter
from audyt_stron.ui.main_window import MainWindow
from audyt_stron.ui.views.new_audit import NewAuditView

LOCAL = NetworkPolicy(allow_private_networks=True)
SECRET = fake_password("haslo")
CREDENTIAL_URLS = (
    f"https://jan:{SECRET}@example.com/",
    f"jan:{SECRET}@example.com",
    "http://jan@example.com/panel",
    f"https://:{SECRET}@example.com",
    f"HTTPS://Jan:{SECRET}@Example.com:8443/a?b=1",
)


# --- formularz i walidacja ---------------------------------------------------------------------


@pytest.mark.parametrize("text", CREDENTIAL_URLS)
def test_address_with_credentials_is_rejected(text: str) -> None:
    assert normalize_url(text) is None
    assert has_credentials(text)
    assert url_problem(text) == CREDENTIALS_MESSAGE


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/kontakt@biuro",  # „@” w ścieżce to nie dane logowania
        "https://example.com/?email=biuro@example.com",
        "example.com/a@b",
    ],
)
def test_at_sign_outside_server_part_is_allowed(text: str) -> None:
    assert normalize_url(text) is not None
    assert not has_credentials(text) and url_problem(text) is None


def test_invalid_address_keeps_its_own_message() -> None:
    assert url_problem("to nie jest adres") == INVALID_URL_MESSAGE
    assert url_problem("https://example.com") is None


def test_network_policy_blocks_credentials_even_for_private_network_tests() -> None:
    for policy in (NetworkPolicy(), LOCAL):
        with pytest.raises(BlockedUrlError) as error:
            check_url_allowed(f"https://jan:{SECRET}@example.com/", policy)
        assert str(error.value) == CREDENTIALS_MESSAGE


def test_form_shows_credentials_message(main_window: MainWindow, qapp: QApplication) -> None:
    main_window.navigate_to("new_audit", mode="url")
    view = main_window.view("new_audit")
    assert isinstance(view, NewAuditView)
    view.url_input.setText(f"https://jan:{SECRET}@example.com/")
    qapp.processEvents()
    assert view.url_feedback.text() == CREDENTIALS_MESSAGE
    assert view.url_feedback.property("tone") == "negative"
    assert not view.start_button.isEnabled() and view.build_request() is None
    view.url_input.returnPressed.emit()  # Enter nie uruchamia audytu
    qapp.processEvents()
    assert main_window.current_key == "new_audit" and not main_window.runner.busy
    view.url_input.setText("https://example.com/")
    qapp.processEvents()
    assert view.url_feedback.text() == "Zostanie sprawdzony adres: https://example.com/"


# --- pobieranie i crawler ------------------------------------------------------------------------


def test_http_fetcher_never_sends_credentials() -> None:
    with LocalSite({"/": html_page("Start")}) as site:
        url = site.url("/").replace("://", f"://jan:{SECRET}@")
        with pytest.raises(FetchError) as error:
            HTTPFetcher(FetchOptions(policy=LOCAL)).fetch(url)
        assert error.value.kind is FetchErrorKind.BLOCKED
        assert error.value.message == CREDENTIALS_MESSAGE
        assert site.requests == []


def test_redirect_to_address_with_credentials_is_blocked(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with LocalSite({"/": html_page("Start"), "/panel": html_page("Panel")}) as site:
        target = site.url("/panel").replace("://", f"://jan:{SECRET}@")
        site.routes["/stary"] = redirect(target)
        options = AuditOptions(render_mode=RenderMode.HTTP_ONLY)
        service = AuditService.create(options, policy=LOCAL)
        with pytest.raises(FetchError) as error:
            service.audit_url(site.url("/stary"))
        assert error.value.message == CREDENTIALS_MESSAGE
        assert site.requests == ["/stary"]  # „/panel” z danymi logowania nie został pobrany
    assert SECRET not in caplog.text  # ani w dzienniku


@pytest.mark.skipif(not BrowserFetcher.is_available(), reason="Playwright nie jest zainstalowany")
def test_browser_rejects_credentials_before_launch() -> None:
    fetcher = BrowserFetcher(FetchOptions(policy=LOCAL))
    with pytest.raises(FetchError) as error:
        fetcher.fetch(f"http://jan:{SECRET}@127.0.0.1:9/")
    assert error.value.kind is FetchErrorKind.BLOCKED


def test_links_with_credentials_are_not_followed() -> None:
    base = "https://example.com/"
    assert resolve_link(base, f"https://jan:{SECRET}@example.com/panel") is None
    assert resolve_link(base, "//jan@example.com/panel") is None
    assert resolve_link(base, "/oferta") == "https://example.com/oferta"
    assert SECRET not in normalize_link(f"https://jan:{SECRET}@example.com/a")
    page = (
        "<html><head><title>Start</title></head><body><main><h1>Start</h1>"
        f'<a href="https://jan:{SECRET}@example.com/panel">Panel</a>'
        '<a href="/oferta">Oferta</a></main></body></html>'
    )
    http = FakeHttp({base: page, "https://example.com/oferta": page})
    site = Crawler(AuditService(http=http), AuditOptions(delay_s=0)).run(base)
    assert not [url for url in http.requests if SECRET in url]
    assert {record.url for record in site.analysed} == {base, "https://example.com/oferta"}


# --- starsze zapisy historii: raporty i porównania -----------------------------------------------


def with_credentials(snapshot: AuditSnapshot) -> AuditSnapshot:
    """Snapshot „sprzed wersji 2.8.0”: adresy witryny zawierają login i hasło."""
    payload = snapshot_json(snapshot).replace(
        "https://example.com", f"https://jan:{SECRET}@example.com"
    )
    assert SECRET in payload
    return snapshot_from_json(payload)


def test_sanitizer_removes_credentials_from_any_text() -> None:
    clean = Sanitizer()
    assert clean.text(f"Zobacz https://jan:{SECRET}@example.com/a?b=1") == (
        "Zobacz https://example.com/a?b=1"
    )
    assert clean.text(f"http://jan@example.com i HTTPS://x:{SECRET}@a.example/") == (
        "http://example.com i HTTPS://a.example/"
    )
    assert clean.text("Napisz: biuro@example.com") == "Napisz: biuro@example.com"  # e-mail zostaje


@pytest.mark.parametrize("kind", ["page", "site"])
def test_old_snapshot_reports_hide_credentials(kind: str) -> None:
    snapshot = with_credentials(page_snapshot() if kind == "page" else site_snapshot())
    html = render_html(build_report(snapshot))
    assert SECRET not in html and "jan:" not in html
    assert "https://example.com" in html


def test_old_snapshot_comparison_hides_credentials() -> None:
    before, after, _result = comparison_pair()
    result = compare_snapshots(with_credentials(before), with_credentials(after))
    html = render_html(build_comparison_report(result))
    assert SECRET not in html and "jan:" not in html
    assert "https://example.com" in html


@pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None or find_chromium() is None,
    reason="Playwright/Chromium nie jest zainstalowany",
)
def test_old_snapshot_pdf_hides_credentials(tmp_path: Path, qapp: QApplication) -> None:
    output = generate_report(ReportRequest(with_credentials(page_snapshot())), pdf=True)
    assert output.pdf is not None
    path = tmp_path / "raport.pdf"
    path.write_bytes(output.pdf)
    document = QPdfDocument()
    document.load(str(path))
    pages = document.pageCount()
    text = "\n".join(document.getAllText(page).text() for page in range(pages))
    document.close()
    assert pages >= 1 and "example.com" in text
    assert SECRET not in text and "jan:" not in text


def test_application_log_hides_credentials() -> None:
    formatter = RedactingFormatter(LOG_FORMAT)
    record = logging.LogRecord(
        "audyt_stron.test",
        logging.WARNING,
        __file__,
        1,
        "Przeglądarka: zablokowano żądanie %s",
        (f"https://jan:{SECRET}@example.com/panel",),
        None,
    )
    line = formatter.format(record)
    assert SECRET not in line and "https://example.com/panel" in line
