"""Etap 8: moduł Performance bez Chromium i internetu – raport Lighthouse (prawdziwe raporty
przycięte do plików testowych), metryki i progi, zasoby, PageSpeed (lokalny serwer), wykrywanie
narzędzi, procesy Lighthouse/Chromium (atrapy), wybór stron, wynik witryny i pamięć audytu."""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from tests.fake_secrets import fake_google_key
from tests.lab_fakes import (
    SNAPSHOT,
    TOOLS,
    FakeBrowserFetcher,
    FakeLighthouse,
    FakePage,
    FakePageSpeed,
    factories,
    fixture,
    lab_run,
)
from tests.test_crawler import crawl
from tests.test_site_seo import seo_page
from tests.web import LocalSite, Response, delayed, send

from audyt_stron.core.audit.models import IssueScope, RuleResult, RuleStatus, Section, Severity
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import LabPhase, LabTarget, run_page_lab, run_site_lab
from audyt_stron.core.lab.probe import parse_snapshot
from audyt_stron.core.lab.selection import select_pages
from audyt_stron.core.models import AuditCategory, AuditOptions
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf import tools as tools_module
from audyt_stron.core.perf.findings import lazy_loading_result, performance_results
from audyt_stron.core.perf.lighthouse import DEFAULT_TIMEOUT_S, LighthouseRunner
from audyt_stron.core.perf.lighthouse_report import ReportError, parse_report
from audyt_stron.core.perf.models import (
    FieldData,
    FieldMetric,
    FormFactor,
    PagePerformance,
    PageSpeedResult,
    PerfSource,
    Rating,
)
from audyt_stron.core.perf.pagespeed import (
    NO_FIELD_DATA,
    PageSpeedClient,
    endpoint_problem,
    parse_field,
    parse_response,
)
from audyt_stron.core.perf.processes import pid_alive
from audyt_stron.core.perf.summary import merge_into_audit, mode_summary
from audyt_stron.core.perf.tools import LighthouseTools

URL = "https://sklep.example/wolna"
PAGESPEED_SECRET = fake_google_key("PageSpeedTajny")
ALL = tuple(AuditCategory)
FAKE_TOOLS = Path(__file__).parent / "fake_tools"


def results_by_id(performance: PagePerformance) -> dict[str, RuleResult]:
    return {result.rule_id: result for result in performance_results(performance)}


# --- raport Lighthouse ---------------------------------------------------------------------------


def test_parse_mobile_report_metrics_and_conditions() -> None:
    run = parse_report(fixture("lighthouse_mobile.json"), FormFactor.MOBILE)
    assert run.ok and run.source is PerfSource.LIGHTHOUSE and run.form_factor is FormFactor.MOBILE
    assert run.score == 8 and run.lighthouse_version == "13.5.0"
    values = {key: round(metric.value or 0) for key, metric in run.metrics.items()}
    assert values == {"fcp": 10391, "lcp": 40357, "cls": 0, "tbt": 3584, "si": 10391, "tti": 40357}
    assert round(run.value("cls") or 0, 2) == 0.38
    assert "inp" not in run.metrics  # pomiar nawigacji nie mierzy INP – nie zgadujemy
    assert all(metric.rating is Rating.POOR for metric in run.metrics.values())
    lcp = run.metric("lcp")
    assert lcp is not None and lcp.display == "40,4 s"
    assert "emulacja telefonu" in run.conditions and "CPU ×4" in run.conditions
    assert run.lcp_element is not None and run.lcp_element.label == "Duży obraz główny"
    assert len(run.layout_shifts) == 1 and "wkład w CLS" in run.layout_shifts[0].note


def test_parse_desktop_report_is_separate() -> None:
    mobile = parse_report(fixture("lighthouse_mobile.json"), FormFactor.MOBILE)
    desktop = parse_report(fixture("lighthouse_desktop.json"), FormFactor.DESKTOP)
    assert desktop.score == 22 and desktop.form_factor is FormFactor.DESKTOP
    assert "emulacja komputera" in desktop.conditions and "CPU ×1" in desktop.conditions
    cls = desktop.metric("cls")
    assert cls is not None and cls.rating is Rating.NEEDS_IMPROVEMENT
    assert (desktop.value("lcp") or 0) < (mobile.value("lcp") or 0)


def test_parse_resources_transfer_and_breakdown() -> None:
    run = parse_report(fixture("lighthouse_mobile.json"), FormFactor.MOBILE)
    assert run.request_count == 12 and run.transfer_bytes == 7_749_969
    groups = {
        group.resource_type: (group.requests, group.transfer_bytes) for group in run.resource_groups
    }
    assert groups["image"][0] == 3 and groups["font"][0] == 5 and groups["script"][0] == 2
    assert groups["third-party"] == (1, 40187)
    sizes = [resource.transfer_bytes or 0 for resource in run.resources]
    assert sizes == sorted(sizes, reverse=True) and run.resources[0].resource_type == "image"
    third = [resource for resource in run.resources if resource.third_party]
    assert [resource.url for resource in third] == ["https://cdn.widget.example/widget.js"]
    assert run.third_parties[0].entity == "localhost" and run.third_parties[0].requests == 1
    assert run.js_execution_ms is not None and run.js_execution_ms > 3000
    assert run.main_thread and run.main_thread[0][0] == "Wykonywanie skryptów"
    assert run.dom_elements == 15 and run.server_response_ms == pytest.approx(1207)


def test_render_blocking_and_opportunities_are_data_not_errors() -> None:
    run = parse_report(fixture("lighthouse_mobile.json"), FormFactor.MOBILE)
    blocking = run.audit("render-blocking-insight")
    assert blocking is not None and blocking.failed and blocking.savings_ms
    urls = {item.url.rsplit("/", 1)[-1] for item in blocking.items}
    assert urls == {"duzy.css", "duzy.js", "widget.js"}
    unused = run.audit("unused-css-rules")
    assert unused is not None and (unused.savings_bytes or 0) > 300_000
    assert "[" not in unused.description  # odnośniki Markdown usunięte


def test_runtime_error_and_invalid_report() -> None:
    run = parse_report(
        {
            "lighthouseVersion": "13.5.0",
            "runtimeError": {"code": "NO_FCP", "message": "Brak treści"},
            "audits": {},
        },
        FormFactor.MOBILE,
        requested_url=URL,
    )
    assert not run.ok and run.error_code == "NO_FCP" and "Brak treści" in run.error
    with pytest.raises(ReportError):
        parse_report({"audits": {}}, FormFactor.MOBILE)
    with pytest.raises(ReportError):
        parse_report({"categories": {}}, FormFactor.MOBILE)


def test_legacy_audit_ids_from_older_lighthouse() -> None:
    report = {
        "lighthouseVersion": "12.2.0",
        "categories": {
            "performance": {
                "score": 0.61,
                "auditRefs": [
                    {"id": "largest-contentful-paint", "group": "metrics"},
                    {"id": "render-blocking-resources", "group": "load-opportunities"},
                    {"id": "dom-size", "group": "diagnostics"},
                ],
            }
        },
        "audits": {
            "largest-contentful-paint": {
                "score": 0.4,
                "numericValue": 3100,
                "displayValue": "3,1 s",
            },
            "render-blocking-resources": {
                "score": 0.3,
                "details": {
                    "type": "opportunity",
                    "items": [
                        {"url": "https://a.example/s.css", "wastedMs": 450, "totalBytes": 900}
                    ],
                    "overallSavingsMs": 450,
                },
            },
            "dom-size": {"score": 0.5, "numericValue": 2100},
        },
    }
    run = parse_report(report, FormFactor.DESKTOP, source=PerfSource.PAGESPEED)
    assert run.score == 61 and run.dom_elements == 2100
    lcp = run.metric("lcp")
    assert lcp is not None and lcp.rating is Rating.POOR
    results = results_by_id(
        PagePerformance(URL, lab={FormFactor.DESKTOP: run}, modes=(FormFactor.DESKTOP,))
    )
    css = results["perf.render_blocking_css"]
    assert css.status is RuleStatus.WARNING


# --- progi i ważność ----------------------------------------------------------------------------


def test_metric_thresholds_and_severity_mapping() -> None:
    both = PagePerformance(
        URL,
        lab={mode: lab_run(URL, mode) for mode in FormFactor},
        modes=tuple(FormFactor),
    )
    results = results_by_id(both)
    lcp = results["perf.mobile.lcp"]
    assert (lcp.status, lcp.severity) == (RuleStatus.ERROR, Severity.HIGH)
    assert "40,4 s" in lcp.message and lcp.occurrences[0].note == "element LCP"
    cls_desktop = results["perf.desktop.cls"]
    assert (cls_desktop.status, cls_desktop.severity) == (RuleStatus.WARNING, Severity.MEDIUM)
    assert results["perf.mobile.tbt"].severity is Severity.HIGH
    assert results["perf.mobile.fcp"].severity is Severity.MEDIUM
    assert results["perf.mobile.si"].severity is Severity.LOW
    score = results["perf.mobile.score"]
    assert (score.status, score.severity) == (RuleStatus.WARNING, Severity.HIGH)
    # Żadna sugestia Lighthouse nie jest automatycznie krytyczna.
    assert all(r.severity is not Severity.CRITICAL for r in performance_results(both))
    assert {r.section for r in performance_results(both)} == {Section.PERFORMANCE}


def test_good_metrics_pass_and_modes_are_not_mixed() -> None:
    mobile = lab_run(URL, FormFactor.MOBILE)
    good = replace(
        mobile,
        score=97,
        metrics={
            key: replace(metric, value=10.0, rating=Rating.GOOD, display="0,1 s")
            for key, metric in mobile.metrics.items()
        },
    )
    results = results_by_id(
        PagePerformance(URL, lab={FormFactor.MOBILE: good}, modes=(FormFactor.MOBILE,))
    )
    assert results["perf.mobile.lcp"].status is RuleStatus.PASS
    assert results["perf.mobile.score"].status is RuleStatus.PASS
    assert not any(rule_id.startswith("perf.desktop.") for rule_id in results)


def test_resource_findings_large_js_css_images_fonts_third_party() -> None:
    results = results_by_id(
        PagePerformance(
            URL,
            lab={FormFactor.MOBILE: lab_run(URL, FormFactor.MOBILE)},
            modes=(FormFactor.MOBILE,),
        )
    )
    status = {key: (r.status, r.severity) for key, r in results.items()}
    assert status["perf.render_blocking_css"] == (RuleStatus.WARNING, Severity.MEDIUM)
    assert status["perf.render_blocking_js"] == (RuleStatus.WARNING, Severity.MEDIUM)
    assert status["perf.css_size"] == (RuleStatus.WARNING, Severity.MEDIUM)  # 373 KB CSS
    assert status["perf.js_size"] == (RuleStatus.INFO, Severity.LOW)  # 677 KB (< 1 MB)
    assert status["perf.large_images"] == (RuleStatus.WARNING, Severity.HIGH)  # obrazy ≥ 1 MB
    assert status["perf.unused_css"][0] is RuleStatus.WARNING
    assert status["perf.fonts"] == (RuleStatus.WARNING, Severity.LOW)  # 5 plików czcionek
    assert status["perf.third_party"][0] is RuleStatus.INFO
    assert status["perf.total_transfer"] == (RuleStatus.WARNING, Severity.HIGH)  # 7,4 MB
    assert status["perf.server_response"] == (RuleStatus.WARNING, Severity.MEDIUM)
    js = results["perf.render_blocking_js"]
    assert len(js.occurrences) == 2
    assert "pomiar Mobile" in js.message


def test_lazy_loading_uses_rendered_positions() -> None:
    snapshot = parse_snapshot(SNAPSHOT, URL)
    assert snapshot.viewport == (1280, 720) and snapshot.dom_elements == 15
    assert snapshot.render_blocking == (
        "https://sklep.example/static/duzy.css",
        "https://sklep.example/static/duzy.js",
        "https://cdn.widget.example/widget.js",
    )
    widget = next(r for r in snapshot.resources if "widget" in r.url)
    assert widget.third_party and widget.transfer_bytes is None  # rozmiar nieznany – nie 0
    result = lazy_loading_result(snapshot)
    assert result is not None and result.status is RuleStatus.WARNING
    assert [o.snippet for o in result.occurrences] == ["https://sklep.example/img/dol1.png"]
    assert result.severity is Severity.MEDIUM  # 1,2 MB poza pierwszym ekranem


def test_html_lazy_rule_is_replaced_by_rendered_measurement() -> None:
    from audyt_stron.core.audit.engine import AuditEngine

    images = "".join(f'<img src="{i}.png" alt="obraz {i}">' for i in range(8))
    audit = AuditEngine().analyze_html(images, source="x")
    assert any(r.rule_id == "perf.img.lazy_loading" for r in audit.results)
    performance = PagePerformance(URL, browser=parse_snapshot(SNAPSHOT, URL), modes=())
    merged = merge_into_audit(audit, performance)
    ids = [r.rule_id for r in merged.results]
    assert "perf.lazy_loading" in ids and "perf.img.lazy_loading" not in ids
    assert merged.performance is performance


# --- dane rzeczywistych użytkowników (PageSpeed) --------------------------------------------------


def test_field_data_is_separate_from_lab_data() -> None:
    result = parse_response(fixture("pagespeed_mobile.json"), URL, FormFactor.MOBILE)
    assert result.ok and result.lab is not None and result.lab.source is PerfSource.PAGESPEED
    field = result.field
    assert isinstance(field, FieldData) and field.scope == "url"
    assert field.value("lcp") == 4600 and field.value("inp") == 240
    assert field.value("cls") == pytest.approx(0.21)  # PSI podaje CLS × 100
    assert field.metrics["lcp"].rating is Rating.POOR and field.overall is Rating.POOR
    assert field.metrics["lcp"].poor_share == pytest.approx(0.39)
    assert result.field_origin is not None and result.field_origin.scope == "origin"
    assert "28 dni" in field.period and "CrUX" in field.source
    finding = results_by_id(
        PagePerformance(URL, pagespeed={FormFactor.MOBILE: result}, modes=(FormFactor.MOBILE,))
    )["perf.field.mobile.cwv"]
    assert finding.status is RuleStatus.ERROR
    assert "dla tego adresu" in finding.message


def test_missing_field_data_is_not_guessed() -> None:
    result = parse_response(fixture("pagespeed_no_field.json"), URL, FormFactor.MOBILE)
    assert result.field is None and result.lab is None
    assert parse_field({"initial_url": URL}, "url") is None
    assert NO_FIELD_DATA == "Brak wystarczających danych terenowych"
    fallback = parse_field(
        {
            "id": "https://sklep.example",
            "origin_fallback": True,
            "overall_category": "FAST",
            "metrics": {"LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 1900, "category": "FAST"}},
        },
        "url",
    )
    assert fallback is not None and fallback.scope == "origin" and fallback.origin_fallback


@pytest.fixture
def psi_server() -> Iterator[tuple[LocalSite, list[dict[str, str]]]]:
    seen: list[dict[str, str]] = []

    def handler(request: BaseHTTPRequestHandler) -> None:
        seen.append({"path": request.path, "key": request.headers.get("X-goog-api-key", "")})
        if "limit" in request.path:
            body = json.dumps({"error": {"code": 429, "message": "Quota exceeded"}})
            send(request, Response(body, 429, {"Content-Type": "application/json"}))
        elif "zly-json" in request.path:
            send(request, Response("{", 200, {"Content-Type": "application/json"}))
        elif "awaria" in request.path:
            send(request, Response("{}", 500, {"Content-Type": "application/json"}))
        else:
            body = json.dumps(fixture("pagespeed_mobile.json"))
            send(request, Response(body, 200, {"Content-Type": "application/json"}))

    routes = {
        f"/runPagespeed{suffix}": handler for suffix in ("", "-limit", "-awaria", "-zly-json")
    }
    with LocalSite({**routes, "/wolne": delayed(Response("{}"), 3)}) as site:
        yield site, seen


def test_pagespeed_success_uses_key_header_not_url(
    psi_server: tuple[LocalSite, list[dict[str, str]]], caplog: pytest.LogCaptureFixture
) -> None:
    site, seen = psi_server
    client = PageSpeedClient(PAGESPEED_SECRET, endpoint=site.url("/runPagespeed"))
    with caplog.at_level("DEBUG"):
        result = client.run(URL, FormFactor.DESKTOP)
    assert result.ok and result.field is not None and result.lab is not None
    assert seen[0]["key"] == PAGESPEED_SECRET and "TAJNY" not in seen[0]["path"]
    assert "strategy=desktop" in seen[0]["path"] and "category=performance" in seen[0]["path"]
    assert "TAJNY" not in caplog.text and "TAJNY" not in repr(client)
    assert "TAJNY" not in repr(AuditOptions(pagespeed_api_key=PAGESPEED_SECRET))


@pytest.mark.parametrize(
    ("marker", "expected"),
    [("limit", "HTTP 429"), ("awaria", "HTTP 500"), ("zly-json", "nie da się odczytać")],
)
def test_pagespeed_errors(
    psi_server: tuple[LocalSite, list[dict[str, str]]], marker: str, expected: str
) -> None:
    site, _ = psi_server
    client = PageSpeedClient(endpoint=site.url(f"/runPagespeed-{marker}"))
    result = client.run(URL, FormFactor.MOBILE)
    assert not result.ok and expected in result.error and result.field is None
    if marker == "limit":
        assert "klucz API" in result.error  # wyjaśnienie limitu bez klucza


def test_pagespeed_skips_local_addresses_timeout_and_cancel(
    psi_server: tuple[LocalSite, list[dict[str, str]]],
) -> None:
    site, seen = psi_server
    client = PageSpeedClient(endpoint=site.url("/runPagespeed"))
    skipped = client.run("http://127.0.0.1:8080/", FormFactor.MOBILE)
    assert skipped.skipped and not seen
    slow = PageSpeedClient(endpoint=site.url("/wolne"), timeout_s=0.5)
    started = time.monotonic()
    timed_out = slow.run(URL, FormFactor.MOBILE)
    assert "nie odpowiedział" in timed_out.error and time.monotonic() - started < 3
    token = CancelToken()
    threading.Timer(0.3, token.cancel).start()
    with pytest.raises(AuditCancelled):
        PageSpeedClient(endpoint=site.url("/wolne"), timeout_s=10).run(
            URL, FormFactor.MOBILE, token
        )


# --- narzędzia i procesy --------------------------------------------------------------------------


def test_missing_tools_are_reported_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools_module, "_node_candidates", lambda: [])
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_LIGHTHOUSE", str(Path("nie-ma") / "index.js"))
    monkeypatch.setattr(tools_module, "find_chromium", lambda: None)
    tools = LighthouseTools.detect(refresh=True)
    try:
        assert not tools.available and len(tools.problems) == 3
        text = tools.description
        assert "Nie znaleziono Node.js" in text and "nodejs.org" in text
        assert "npm ci" in text and "playwright install chromium" in text
        run = LighthouseRunner(tools).run(URL, FormFactor.MOBILE)
        assert not run.ok and run.error_code == "TOOLS_MISSING" and "Node.js" in run.error
    finally:
        monkeypatch.undo()
        LighthouseTools.detect(refresh=True)


def test_old_node_version_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools_module, "_node_candidates", lambda: ["node-stary"])
    monkeypatch.setattr(tools_module, "_node_version", lambda path: "v18.20.0")
    tools = LighthouseTools._detect()
    assert any("18.20.0 jest za stary" in problem for problem in tools.problems)


def fake_runner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> LighthouseRunner:
    monkeypatch.setenv("FAKE_LH_MODE", mode)
    monkeypatch.setenv("FAKE_LH_ARGS", str(tmp_path / "args.jsonl"))
    monkeypatch.setenv("FAKE_PIDS_FILE", str(tmp_path / "pids.txt"))
    tools = LighthouseTools(
        node=sys.executable,
        node_version="test",
        cli=str(FAKE_TOOLS / "fake_lighthouse.py"),
        lighthouse_version="13.5.0",
        chrome=str(FAKE_TOOLS / "fake_chrome.py"),
        chrome_version="test",
    )
    return LighthouseRunner(
        tools,
        policy=NetworkPolicy(allow_private_networks=False),
        chrome_command=[sys.executable, str(FAKE_TOOLS / "fake_chrome.py")],
        timeout_s=timeout_s,
    )


def recorded_pids(tmp_path: Path) -> list[int]:
    path = tmp_path / "pids.txt"
    return [int(line.split()[1]) for line in path.read_text().splitlines()] if path.exists() else []


def wait_dead(pids: list[int], timeout: float = 5.0) -> list[int]:
    deadline = time.monotonic() + timeout
    alive = [pid for pid in pids if pid_alive(pid)]
    while alive and time.monotonic() < deadline:
        time.sleep(0.1)
        alive = [pid for pid in alive if pid_alive(pid)]
    return alive


def test_runner_success_reuses_one_chrome_and_closes_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = fake_runner(tmp_path, monkeypatch, "ok")
    with runner:
        mobile = runner.run("https://example.com/", FormFactor.MOBILE)
        desktop = runner.run("https://example.com/", FormFactor.DESKTOP)
        assert runner._chrome is not None
        profile = runner._chrome.profile
    assert mobile.ok and mobile.score == 8 and desktop.score == 22
    calls = [json.loads(line) for line in (tmp_path / "args.jsonl").read_text().splitlines()]
    assert all("--port=45678" in call and "--only-categories=performance" in call for call in calls)
    assert "--preset=desktop" in calls[1] and "--preset=desktop" not in calls[0]
    assert any(arg.startswith("--blocked-url-patterns=*://127.") for arg in calls[0])
    pids = recorded_pids(tmp_path)
    assert len(pids) == 2  # jedna przeglądarka (i jej proces potomny) na oba pomiary
    assert wait_dead(pids) == [] and not profile.exists()


@pytest.mark.parametrize(
    ("mode", "code", "text"),
    [
        ("runtime", "NO_FCP", "nie wyświetliła"),
        ("fail", "EXIT", "ECONNREFUSED"),
        ("garbage", "PARSE", "Nie udało się odczytać"),
    ],
)
def test_runner_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, code: str, text: str
) -> None:
    with fake_runner(tmp_path, monkeypatch, mode) as runner:
        run = runner.run("https://example.com/", FormFactor.MOBILE)
    assert not run.ok and run.error_code == code and text in run.error
    assert "at TCPConnectWrap" not in run.error  # bez śladu stosu Node.js


def test_runner_timeout_kills_process_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = fake_runner(tmp_path, monkeypatch, "sleep", timeout_s=1.5)
    with runner:
        started = time.monotonic()
        run = runner.run("https://example.com/", FormFactor.MOBILE)
    assert run.error_code == "TIMEOUT" and "limit czasu" in run.error
    assert time.monotonic() - started < 8
    pids = recorded_pids(tmp_path)
    assert len(pids) == 4 and wait_dead(pids) == []  # Chromium, Node i ich procesy potomne


def test_runner_cancel_kills_process_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = fake_runner(tmp_path, monkeypatch, "sleep")
    token = CancelToken()
    threading.Timer(1.5, token.cancel).start()
    started = time.monotonic()
    with runner, pytest.raises(AuditCancelled):
        runner.run("https://example.com/", FormFactor.MOBILE, token)
    assert time.monotonic() - started < 6
    assert wait_dead(recorded_pids(tmp_path)) == []


def test_runner_blocks_private_addresses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with fake_runner(tmp_path, monkeypatch, "ok") as runner:
        run = runner.run("http://192.168.1.10/", FormFactor.MOBILE)
    assert run.error_code == "BLOCKED" and not (tmp_path / "args.jsonl").exists()


def test_chrome_start_failure_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CHROME_MODE", "exit")
    with fake_runner(tmp_path, monkeypatch, "ok") as runner:
        run = runner.run("https://example.com/", FormFactor.MOBILE)
    assert run.error_code == "CHROME" and "kod 3" in run.error


# --- wybór stron, wynik witryny, faza pomiarów ---------------------------------------------------


SITE_ROUTES = {
    "https://example.com/": seo_page(
        "Firma",
        "/uslugi/remonty",
        "/produkt/kubek",
        "/blog/wpis",
        "/kategoria/kubki",
        "/kontakt",
        "/o-nas",
        "/inne",
    ),
    "https://example.com/uslugi/remonty": seo_page("Remonty | Firma", "/"),
    "https://example.com/produkt/kubek": seo_page("Kubek | Firma", "/"),
    "https://example.com/blog/wpis": seo_page("Wpis | Firma", "/"),
    "https://example.com/kategoria/kubki": seo_page("Kubki | Firma", "/"),
    "https://example.com/kontakt": seo_page("Kontakt | Firma", "/"),
    "https://example.com/o-nas": seo_page("O nas | Firma", "/"),
    "https://example.com/inne": seo_page("Inne | Firma", "/"),
}


def test_page_selection_is_representative_and_limited() -> None:
    site, _ = crawl(SITE_ROUTES, check_resources=False)
    selection = select_pages(site, 4)
    urls = [url.removeprefix("https://example.com") for url, _ in selection.selected]
    assert urls == ["/", "/uslugi/remonty", "/produkt/kubek", "/kategoria/kubki"]
    assert selection.heuristic and "heurystyczny" in selection.note and selection.candidates == 8
    assert "strona usługi (typ rozpoznany heurystycznie)" in selection.selected[1][1]
    everything = select_pages(site, 20)
    assert not everything.heuristic and len(everything.selected) == 8
    preferred = select_pages(site, 3, preferred=["https://example.com/inne"])
    assert [url for url, _ in preferred.selected][1] == "https://example.com/inne"


def test_mode_summary_statistics() -> None:
    pages = [
        PagePerformance(
            f"{URL}{i}",
            lab={
                FormFactor.MOBILE: replace(
                    lab_run(URL, FormFactor.MOBILE),
                    score=score,
                    metrics={
                        **lab_run(URL, FormFactor.MOBILE).metrics,
                        "lcp": replace(lab_run(URL, FormFactor.MOBILE).metrics["lcp"], value=lcp),
                    },
                )
            },
            modes=(FormFactor.MOBILE,),
        )
        for i, (score, lcp) in enumerate(((95, 1800.0), (60, 3000.0), (20, 9000.0)))
    ]
    field = FieldData("url", URL, Rating.GOOD, {"inp": FieldMetric("inp", 180, Rating.GOOD)})
    pages[0] = replace(
        pages[0],
        pagespeed={FormFactor.MOBILE: PageSpeedResult(URL, FormFactor.MOBILE, field_url=field)},
    )
    summary = mode_summary(pages, FormFactor.MOBILE)
    assert summary.pages == 3 and summary.average_score == pytest.approx(58.33, abs=0.01)
    assert summary.median_score == 60 and summary.best == (f"{URL}0", 95)
    assert summary.worst == (f"{URL}2", 20)
    assert (summary.lcp_good, summary.lcp_needs_improvement, summary.lcp_poor) == (1, 1, 1)
    assert (summary.score_good, summary.score_needs_improvement, summary.score_poor) == (1, 1, 1)
    assert summary.average_inp_ms == 180 and summary.inp_pages == 1
    assert mode_summary(pages, FormFactor.DESKTOP).average_score is None


def test_site_lab_limit_modes_issues_and_cache() -> None:
    site, _ = crawl(SITE_ROUTES, check_resources=False)
    lighthouse = FakeLighthouse()
    browser = FakeBrowserFetcher()
    options = AuditOptions(lighthouse_max_pages=3, a11y_max_pages=2, perf_desktop=False)
    progress = []
    result = run_site_lab(
        site,
        options,
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        on_progress=progress.append,
        **factories(lighthouse, browser),
    )
    assert len(lighthouse.calls) == 3 and {mode for _u, mode in lighthouse.calls} == {
        FormFactor.MOBILE
    }
    assert result.performance is not None and result.performance.modes == (FormFactor.MOBILE,)
    summary = result.performance.summaries[FormFactor.MOBILE]
    assert summary.pages == 3 and summary.average_score == 8
    assert FormFactor.DESKTOP not in result.performance.summaries
    assert result.performance.selection is not None and result.performance.selection.heuristic
    lcp = result.issue("perf.mobile.lcp")
    assert lcp is not None and lcp.scope is IssueScope.MULTI_PAGE and lcp.affected_url_count == 3
    assert result.performance.top_issues and lcp.section is Section.PERFORMANCE
    assert result.accessibility is not None and result.accessibility.analysed == 2
    assert browser.sessions == 1 and browser.closed == 1  # jedna przeglądarka dla wszystkich stron
    assert progress and progress[-1].lab is not None
    last = progress[-1].lab
    assert last.done == last.total == 6  # 3 strony w przeglądarce (axe/zasoby) + 3 pomiary
    assert {p.lab.stage for p in progress if p.lab} >= {"Lighthouse", "axe-core"}
    assert any(p.lab.mode == "Mobile" for p in progress if p.lab)


def test_lab_phase_cache_and_error_isolation() -> None:
    lighthouse = FakeLighthouse()
    lighthouse.errors.add("https://example.com/b")
    cache = LabCache()
    options = AuditOptions()
    phase = LabPhase(options, cache=cache, **factories(lighthouse))
    targets = [
        LabTarget("https://example.com/a", performance=True),
        LabTarget("https://example.com/b", performance=True),
    ]
    first = phase.run(targets)
    assert first.performance["https://example.com/a"].lab[FormFactor.MOBILE].ok
    failed = first.performance["https://example.com/b"].lab[FormFactor.DESKTOP]
    assert not failed.ok  # błąd jednej strony nie przerywa pozostałych
    calls = len(lighthouse.calls)
    second = LabPhase(options, cache=cache, **factories(lighthouse)).run(targets[:1])
    assert len(lighthouse.calls) == calls  # ten sam adres w tym samym audycie – z pamięci
    assert second.performance["https://example.com/a"].score(FormFactor.DESKTOP) == 22
    assert cache.hits >= 2


def test_lab_phase_reports_missing_tools_in_results() -> None:
    missing = LighthouseTools(problems=("Nie znaleziono Node.js.",))
    results = LabPhase(
        AuditOptions(), tools=missing, browser_factory=lambda options: FakeBrowserFetcher()
    ).run([LabTarget(URL, performance=True)])
    performance = results.performance[URL]
    assert results.lighthouse_error.startswith("Lighthouse niedostępny")
    assert performance.tool_error and performance.lab == {}
    problem = results_by_id(performance)["perf.lighthouse"]
    assert problem.status is RuleStatus.UNVERIFIABLE and "Node.js" in problem.message


def test_pagespeed_runs_in_background_and_is_labelled() -> None:
    pagespeed = FakePageSpeed(with_field=False)
    options = AuditOptions(use_pagespeed=True)
    results = LabPhase(options, **factories(pagespeed=pagespeed)).run(
        [LabTarget(URL, performance=True)]
    )
    assert len(pagespeed.calls) == 2
    performance = results.performance[URL]
    assert performance.field(FormFactor.MOBILE) is None  # brak danych terenowych – bez zgadywania
    assert "dane rzeczywistych użytkowników: 0" in results.pagespeed_note
    assert performance.lab[FormFactor.MOBILE].source is PerfSource.LIGHTHOUSE


def test_lab_phase_cancel_returns_partial_results() -> None:
    lighthouse = FakeLighthouse(delay_s=0.05)
    token = CancelToken()
    lighthouse.on_run = lambda url, mode: token.cancel() if len(lighthouse.calls) == 2 else None
    results = LabPhase(AuditOptions(), cancel=token, **factories(lighthouse)).run(
        [LabTarget(f"https://example.com/{i}", performance=True) for i in range(3)]
    )
    assert results.cancelled and len(lighthouse.calls) == 2 and lighthouse.exited == 1


def test_page_lab_attaches_results_and_cancel_raises() -> None:
    from audyt_stron.core.audit.engine import AuditEngine

    audit = AuditEngine().analyze_html("<title>x</title><p>x</p>", source=URL)
    lighthouse = FakeLighthouse()
    browser = FakeBrowserFetcher()
    browser.page_factory = lambda url: FakePage()
    merged = run_page_lab(
        audit,
        URL,
        AuditOptions(),
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(lighthouse, browser),
    )
    assert merged.performance is not None and merged.accessibility is not None
    assert set(merged.performance.lab) == {FormFactor.MOBILE, FormFactor.DESKTOP}
    assert any(r.rule_id == "perf.desktop.score" for r in merged.results)
    assert any(r.rule_id.startswith("axe.") for r in merged.results)
    only_seo = run_page_lab(
        audit,
        URL,
        AuditOptions(),
        (AuditCategory.SEO,),
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(lighthouse, browser),
    )
    assert only_seo is audit  # bez obszarów Wydajność/Dostępność – bez kosztownych pomiarów
    token = CancelToken()
    token.cancel()
    with pytest.raises(AuditCancelled):
        run_page_lab(
            audit,
            URL,
            AuditOptions(),
            ALL,
            cache=LabCache(),
            cancel=token,
            **factories(FakeLighthouse(), FakeBrowserFetcher()),
        )


def test_tools_fixture_is_available() -> None:
    assert TOOLS.available and "Lighthouse 13.5.0" in TOOLS.description


def test_pagespeed_key_is_not_forwarded_on_redirect() -> None:
    seen: list[str] = []

    def destination(request: BaseHTTPRequestHandler) -> None:
        seen.append(request.headers.get("X-goog-api-key", ""))
        send(request, Response(json.dumps(fixture("pagespeed_mobile.json"))))

    with LocalSite({"/result": destination}) as target:
        redirect = Response("", 302, {"Location": target.url("/result")})
        with LocalSite({"/redirect": redirect}) as origin:
            client = PageSpeedClient("synthetic-redirect-key", endpoint=origin.url("/redirect"))
            assert client.run(URL, FormFactor.MOBILE).ok
    assert seen == [""]


def test_pagespeed_error_does_not_expose_echoed_key() -> None:
    key = "synthetic-echoed-key"
    response = Response(json.dumps({"error": {"message": f"Invalid key {key}"}}), 400)
    with LocalSite({"/error": response}) as site:
        result = PageSpeedClient(key, endpoint=site.url("/error")).run(URL, FormFactor.MOBILE)
    assert not result.ok and "HTTP 400" in result.error
    assert key not in result.error


@pytest.mark.parametrize(
    "endpoint",
    [
        "file:///C:/Windows/win.ini",
        "ftp://example.com/psi",
        "http://example.com/psi",  # klucz w nagłówku nie może iść zwykłym http do obcego hosta
        "https:///bez-hosta",
        "//example.com/psi",
        "przyklad",
    ],
)
def test_pagespeed_rejects_unsafe_endpoints_without_a_request(endpoint: str) -> None:
    assert endpoint_problem(endpoint) is not None
    client = PageSpeedClient("synthetic-endpoint-key", endpoint=endpoint)
    result = client.run(URL, FormFactor.MOBILE)
    assert not result.ok and "https://" in result.error
    assert "synthetic-endpoint-key" not in result.error


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://www.googleapis.com/pagespeedonline/v5/runPagespeed",
        "http://127.0.0.1:8080/runPagespeed",
        "http://localhost/runPagespeed",
    ],
)
def test_pagespeed_accepts_https_and_local_test_endpoints(endpoint: str) -> None:
    assert endpoint_problem(endpoint) is None
