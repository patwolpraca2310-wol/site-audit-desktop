"""Etapy 16–18 – integracja: prawdziwy audyt lokalnej witryny → raport bez ponownego audytu.

Audyt witryny przechodzi przez crawler, Lighthouse (Mobile), axe-core i analizę UX na
prawdziwym Chromium. Raport (dokument, HTML, PDF) powstaje potem ze snapshotu, gdy wszystkie
narzędzia pomiarowe, scoring i porównanie są zablokowane – raport niczego nie mierzy ponownie.
Na koniec kontrolowane BEFORE/AFTER: naprawa strony i raport porównawczy.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Iterator
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication
from tests.lab_site import HOME, routes
from tests.test_lab_chromium import TOOLS, wait_for_no_processes
from tests.web import LocalSite, Response

from audyt_stron.core.comparison import ChangeState, compare_snapshots
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.perf.tools import find_chromium
from audyt_stron.core.reporting import ReportRequest, generate_report
from audyt_stron.core.runner import run_audit

pytestmark = [
    pytest.mark.skipif(
        importlib.util.find_spec("playwright") is None or find_chromium() is None,
        reason="Playwright/Chromium nie jest zainstalowany",
    ),
    pytest.mark.skipif(not TOOLS.available, reason=TOOLS.description),
]
MEASUREMENTS = (
    "audyt_stron.core.runner.run_audit",
    "audyt_stron.core.crawl.crawler.Crawler.run",
    "audyt_stron.core.perf.lighthouse.LighthouseRunner.run",
    "audyt_stron.core.net.browser_fetcher.BrowserFetcher.fetch",
    "audyt_stron.core.net.browser_fetcher.BrowserFetcher.session",
    "audyt_stron.core.a11y.axe.run_axe",
    "audyt_stron.core.assessment.scoring.score_site",
    "audyt_stron.core.assessment.scoring.score_page",
    "audyt_stron.core.assessment.priorities.prioritize_site",
    "audyt_stron.core.assessment.summary.summarize_site",
    "audyt_stron.core.comparison.engine.compare_snapshots",
    "audyt_stron.core.reporting.service.compare_snapshots",
)


@pytest.fixture(scope="module")
def local_site() -> Iterator[LocalSite]:
    previous = os.environ.get("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK")
    os.environ["AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK"] = "1"
    try:
        with LocalSite({}, keep_alive=True) as local:
            local.routes.update(routes(local.base.replace("127.0.0.1", "localhost")))
            yield local
    finally:
        if previous is None:
            os.environ.pop("AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK", None)
        else:
            os.environ["AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK"] = previous
    assert wait_for_no_processes() == [], "po testach zostały procesy przeglądarki lub Node.js"


def audit(site: LocalSite) -> tuple[AuditRequest, SiteAudit]:
    options = AuditOptions(
        max_pages=3,
        max_depth=1,
        delay_s=0,
        check_resources=False,
        perf_desktop=False,
        lighthouse_max_pages=1,
        a11y_max_pages=3,
        ux_max_pages=3,
    )
    request = AuditRequest(AuditKind.SITE, site.url("/"), tuple(AuditCategory), options=options)
    result = run_audit(request)
    assert isinstance(result, SiteAudit) and result.assessment is not None
    return request, result


def block_measurements(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("raport nie może uruchamiać audytu, pomiarów ani przeliczeń")

    for target in MEASUREMENTS:
        monkeypatch.setattr(target, forbidden)


@pytest.fixture(scope="module")
def before(local_site: LocalSite) -> tuple[SiteAudit, AuditSnapshot]:
    request, result = audit(local_site)
    return result, create_snapshot(request, result, audit_id="przed")


def test_full_site_audit_report_reuses_stored_results(
    before: tuple[SiteAudit, AuditSnapshot],
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
) -> None:
    site, snapshot = before
    bundle = site.assessment
    assert bundle is not None
    assert snapshot.performance and snapshot.accessibility  # Lighthouse i axe naprawdę działały
    block_measurements(monkeypatch)
    output = generate_report(ReportRequest(snapshot), pdf=True)
    document = output.document
    assert document.overall_score == bundle.score.overall == snapshot.overall_score
    assert {item.key: item.score for item in document.categories} == {
        item.category.value: item.score for item in bundle.score.categories
    }
    assert {item.key: item.value for item in document.priorities} == {
        level.value: count for level, count in bundle.summary.priority_counts
    }
    assert document.headline == bundle.summary.headline
    assert document.summary_text == bundle.summary.text
    assert [(item.key, item.status) for item in document.coverage] == [
        (item.key, item.status.value) for item in bundle.summary.coverage.items
    ]
    automatic = [item.rule_id for item in bundle.priorities.items if not item.manual_review]
    assert [item.rule_id for item in document.findings] == automatic[: len(document.findings)]
    assert document.performance is not None
    mobile = {mode.mode: mode for mode in document.performance.modes}["mobile"]
    assert mobile.score is not None and mobile.pages >= 1
    assert sum(item.value for item in document.accessibility) > 0
    assert output.pdf is not None and output.pdf.startswith(b"%PDF")
    assert snapshot.target in output.html
    assert wait_for_no_processes() == []


def test_before_after_comparison_report(
    before: tuple[SiteAudit, AuditSnapshot],
    local_site: LocalSite,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
) -> None:
    _site, snapshot_before = before
    fixed = HOME.replace("<title>", "<title>Dostępność – ")
    original = local_site.routes["/dostepnosc"]
    local_site.routes["/dostepnosc"] = Response(fixed)  # naprawa strony z błędami dostępności
    try:
        request, result = audit(local_site)
    finally:
        local_site.routes["/dostepnosc"] = original
    snapshot_after = create_snapshot(request, result, audit_id="po")
    snapshot_after = replace(
        snapshot_after, finished_at=max(snapshot_after.finished_at, snapshot_before.finished_at)
    )
    comparison = compare_snapshots(snapshot_before, snapshot_after)
    block_measurements(monkeypatch)
    output = generate_report(
        ReportRequest(snapshot_after, comparison=comparison, historical=True), pdf=True
    )
    section = output.document.comparison
    assert section is not None
    assert section.overall.before == str(snapshot_before.overall_score)
    assert section.overall.after == str(snapshot_after.overall_score)
    resolved = dict((state, total) for state, _items, total in section.changes)["resolved"]
    assert resolved == comparison.count(ChangeState.RESOLVED)
    assert "Porównanie BEFORE / AFTER" in output.html
    assert output.pdf is not None and output.pdf.startswith(b"%PDF")
    assert wait_for_no_processes() == []
