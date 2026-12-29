"""Etapy 8–9 na prawdziwym Chromium: axe-core na renderowanym DOM, pomiar zasobów, Lighthouse
(Mobile i Desktop), limit czasu, anulowanie i zamykanie procesów (Chromium, Playwright, Node.js).

Lokalna witryna testowa (``tests/lab_site.py``) działa na 127.0.0.1 z HTTP/1.1 keep-alive.
Testy są pomijane, gdy brakuje Playwright/Chromium; testy Lighthouse – gdy brakuje Node.js
albo Lighthouse (``scripts/install_tools.bat``).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import threading
import time
from collections.abc import Iterator

import pytest
from tests.lab_site import routes
from tests.web import LocalSite

from audyt_stron.core.a11y.axe import run_axe
from audyt_stron.core.audit.models import PageAudit, RuleStatus
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import LabPhase, LabTarget
from audyt_stron.core.lab.probe import collect_snapshot
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest
from audyt_stron.core.net.browser_fetcher import BrowserFetcher
from audyt_stron.core.net.models import FetchOptions
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf.findings import lazy_loading_result
from audyt_stron.core.perf.lighthouse import LighthouseRunner
from audyt_stron.core.perf.models import FormFactor, Rating
from audyt_stron.core.perf.processes import pid_alive
from audyt_stron.core.perf.tools import LighthouseTools, find_chromium
from audyt_stron.core.runner import run_audit
from audyt_stron.core.ux.browser import collect_browser_ux

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None or find_chromium() is None,
    reason="Playwright/Chromium nie jest zainstalowany",
)
TOOLS = LighthouseTools.detect()
needs_lighthouse = pytest.mark.skipif(not TOOLS.available, reason=TOOLS.description)
POLICY = NetworkPolicy(allow_private_networks=True)


def lab_processes() -> list[str]:
    """Chromium z Playwright (także uruchamiany dla Lighthouse) oraz Node.js Lighthouse i
    sterownika Playwright."""
    command = (
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*ms-playwright*'"
        " -or ($_.Name -eq 'node.exe' -and ($_.CommandLine -like '*playwright*' -or "
        "$_.CommandLine -like '*lighthouse*')) } | "
        "ForEach-Object { $_.ProcessId.ToString() + ':' + $_.Name }"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True
    )
    return result.stdout.split()


def wait_for_no_processes(timeout: float = 8.0) -> list[str]:
    deadline = time.monotonic() + timeout
    while (left := lab_processes()) and time.monotonic() < deadline:
        time.sleep(0.3)
    return left


@pytest.fixture(scope="module")
def site() -> Iterator[LocalSite]:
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


def fetcher() -> BrowserFetcher:
    return BrowserFetcher(FetchOptions(timeout_s=20, policy=POLICY))


# --- axe-core na renderowanym DOM ---------------------------------------------------------------


def test_axe_on_rendered_page_finds_deliberate_problems(site: LocalSite) -> None:
    results = {}
    with fetcher().session() as session:
        session.render(
            site.url("/dostepnosc"),
            hook=lambda page, url, cancel: results.update(axe=run_axe(page, url, cancel)),
        )
    result = results["axe"]
    assert result.ok, result.error
    violations = {rule.rule_id: rule for rule in result.violations}
    expected = {
        "image-alt",  # brak alt
        "label",  # pole bez etykiety
        "button-name",  # przycisk bez nazwy
        "link-name",  # link bez nazwy
        "aria-roles",  # błędna rola
        "aria-valid-attr",  # nieistniejący atrybut ARIA
        "aria-valid-attr-value",  # błędna wartość ARIA
        "color-contrast",  # kontrast
        "heading-order",  # nagłówki
        "landmark-one-main",  # landmarki
        "region",
        "html-has-lang",  # język dokumentu
        "frame-title",  # ramka bez tytułu
        "td-headers-attr",  # tabela
    }
    assert expected <= set(violations), expected - set(violations)
    # Obraz dodany przez JavaScript istnieje tylko w renderowanym DOM.
    image_targets = [node.html for node in violations["image-alt"].nodes]
    assert any("?js" in html for html in image_targets)
    contrast = dict(violations["color-contrast"].nodes[0].data)
    assert contrast["Kolor tekstu"] == "#b5b5b5" and contrast["Wymagany próg"] == "4.5:1"
    assert [rule.rule_id for rule in result.incomplete] == ["video-caption"]
    assert result.duration_s < 30


def test_axe_works_despite_content_security_policy(site: LocalSite) -> None:
    results = {}
    with fetcher().session() as session:
        session.render(
            site.url("/csp"),
            hook=lambda page, url, cancel: results.update(axe=run_axe(page, url, cancel)),
        )
    assert results["axe"].ok and "image-alt" in {r.rule_id for r in results["axe"].violations}


def test_good_page_has_no_axe_violations(site: LocalSite) -> None:
    results = {}
    with fetcher().session() as session:
        session.render(
            site.url("/"),
            hook=lambda page, url, cancel: results.update(axe=run_axe(page, url, cancel)),
        )
    assert results["axe"].ok and results["axe"].violations == ()


def test_rendered_snapshot_measures_resources(site: LocalSite) -> None:
    snapshots = {}
    with fetcher().session() as session:
        session.render(
            site.url("/wolna"),
            hook=lambda page, url, cancel: snapshots.update(value=collect_snapshot(page, url)),
        )
    snapshot = snapshots["value"]
    assert snapshot is not None and snapshot.font_files == 5
    assert any(url.endswith("duzy.css") for url in snapshot.render_blocking)
    assert any(url.endswith("duzy.js") for url in snapshot.render_blocking)
    widget = next(r for r in snapshot.resources if r.url.endswith("widget.js"))
    assert widget.third_party
    lazy = lazy_loading_result(snapshot)
    assert lazy is not None and lazy.status is RuleStatus.WARNING
    assert {o.snippet.rsplit("/", 1)[-1] for o in lazy.occurrences} == {"dol1.png", "dol2.png"}


def test_ux_geometry_reuses_rendered_dom_and_restores_viewport(site: LocalSite) -> None:
    measured = {}
    with fetcher().session() as session:
        session.render(
            site.url("/dostepnosc"),
            hook=lambda page, url, cancel: measured.update(value=collect_browser_ux(page, url)),
        )
    result = measured["value"]
    assert result is not None and not result.error
    assert result.viewport == (390, 844)
    assert result.small_touch_targets >= 0
    assert wait_for_no_processes() == []


def test_cancel_during_browser_phase_closes_browser(site: LocalSite) -> None:
    token = CancelToken()
    threading.Timer(0.8, token.cancel).start()
    phase = LabPhase(
        AuditOptions(perf_mobile=False, perf_desktop=False),
        cancel=token,
        policy=POLICY,
        cache=LabCache(),
    )
    targets = [LabTarget(site.url("/wolna") + f"?kopia={i}", accessibility=True) for i in range(6)]
    started = time.monotonic()
    results = phase.run(targets)
    assert results.cancelled and time.monotonic() - started < 10
    assert len(results.accessibility) < len(targets)
    assert wait_for_no_processes() == []


# --- Lighthouse ------------------------------------------------------------------------------


@needs_lighthouse
def test_lighthouse_mobile_and_desktop_on_real_chromium(site: LocalSite) -> None:
    runner = LighthouseRunner(TOOLS, policy=POLICY)
    with runner:
        runs = {mode: runner.run(site.url("/wolna"), mode) for mode in FormFactor}
    for mode, run in runs.items():
        assert run.ok, run.error
        assert run.form_factor is mode and run.score is not None and run.score < 60
        assert {"fcp", "lcp", "cls", "tbt", "si"} <= set(run.metrics)
        cls = run.metric("cls")
        assert cls is not None and cls.rating is not Rating.GOOD
        assert (run.transfer_bytes or 0) > 3_000_000 and (run.request_count or 0) >= 10
        fonts = run.group("font")
        assert fonts is not None and fonts.requests == 5
        assert run.audit("render-blocking-insight") is not None
    assert runs[FormFactor.MOBILE].conditions != runs[FormFactor.DESKTOP].conditions
    assert [pid for pid in runner.pids if pid_alive(pid)] == []


@needs_lighthouse
def test_lighthouse_timeout_and_cancel_close_processes(site: LocalSite) -> None:
    runner = LighthouseRunner(TOOLS, policy=POLICY, timeout_s=2)
    with runner:
        timed_out = runner.run(site.url("/wolna"), FormFactor.MOBILE)
    assert timed_out.error_code == "TIMEOUT"
    token = CancelToken()
    threading.Timer(2.5, token.cancel).start()
    cancelled = LighthouseRunner(TOOLS, policy=POLICY)
    started = time.monotonic()
    with cancelled, pytest.raises(AuditCancelled):
        cancelled.run(site.url("/wolna"), FormFactor.DESKTOP, token)
    assert time.monotonic() - started < 10
    time.sleep(0.5)
    left = [pid for pid in runner.pids | cancelled.pids if pid_alive(pid)]
    assert left == []
    assert wait_for_no_processes() == []


@needs_lighthouse
def test_full_url_audit_with_performance_and_accessibility(site: LocalSite) -> None:
    request = AuditRequest(
        AuditKind.URL,
        site.url("/dostepnosc"),
        tuple(AuditCategory),
        options=AuditOptions(perf_desktop=False),
    )
    progress = []
    audit = run_audit(request, on_progress=progress.append)
    assert isinstance(audit, PageAudit)
    assert audit.performance is not None and set(audit.performance.lab) == {FormFactor.MOBILE}
    assert audit.performance.lab[FormFactor.MOBILE].ok
    assert audit.accessibility is not None and audit.accessibility.ok
    assert audit.ux is not None and audit.ux.browser is not None
    ids = {result.rule_id for result in audit.results}
    assert {"perf.mobile.score", "axe.image-alt", "axe.color-contrast"} <= ids
    assert "a11y.img.alt_missing" not in ids  # zastąpione wynikiem axe-core
    stages = {p.lab.stage for p in progress if p.lab}
    assert {"axe-core", "Lighthouse"} <= stages
    assert wait_for_no_processes() == []
