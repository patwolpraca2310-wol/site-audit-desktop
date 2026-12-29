"""Atrapy narzędzi fazy pomiarów (Etapy 8–9) – testy bez Chromium, Node.js i internetu.

Dane pochodzą z prawdziwych przebiegów Lighthouse i axe-core (``tests/fixtures/lab``,
generowane przez ``scripts/generate_lab_fixtures.py``).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.models import AuditOptions
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchOptions, FetchResult
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf.lighthouse_report import parse_report
from audyt_stron.core.perf.models import FormFactor, LabRun, PageSpeedResult
from audyt_stron.core.perf.pagespeed import parse_response
from audyt_stron.core.perf.tools import LighthouseTools

FIXTURES = Path(__file__).parent / "fixtures" / "lab"
TOOLS = LighthouseTools(
    node="node",
    node_version="24.0.0",
    cli="cli.js",
    lighthouse_version="13.5.0",
    chrome="chrome",
    chrome_version="153",
)


@lru_cache(maxsize=8)
def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def lab_run(url: str, mode: FormFactor) -> LabRun:
    run = parse_report(fixture(f"lighthouse_{mode.value}.json"), mode, requested_url=url)
    return replace(run, final_url=url)


# --- strona Playwright ---------------------------------------------------------------------------


@dataclass
class FakeFrame:
    page: FakePage
    url: str = "about:blank"

    def evaluate(self, script: str, arg: object = None) -> object:
        return self.page.evaluate(script, arg)


@dataclass
class FakePage:
    """Obsługuje skrypty axe-core i pomiaru zasobów na podstawie treści skryptu."""

    axe: Mapping[str, Any] | None = None
    axe_error: str = ""
    never_finishes: bool = False
    snapshot: Mapping[str, Any] | None = None
    inject_error: bool = False
    calls: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.main_frame = FakeFrame(self)
        self.frames = [self.main_frame]

    def evaluate(self, script: str, arg: object = None) -> object:
        if "__audytAxe = { done: false }" in script:
            self.calls.append("run")
            return True
        if "window.__audytAxe.done" in script:
            self.calls.append("poll")
            if self.never_finishes:
                return None
            if self.axe_error:
                return {"done": True, "error": self.axe_error}
            return {"done": True, "result": dict(self.axe or fixture("axe_dostepnosc.json"))}
        if "getEntriesByType('resource')" in script:
            self.calls.append("probe")
            return dict(self.snapshot or SNAPSHOT)
        self.calls.append("inject")
        if self.inject_error:
            raise RuntimeError("Refused to evaluate a string as JavaScript")
        return None

    def wait_for_timeout(self, ms: float) -> None:
        time.sleep(ms / 1000)


SNAPSHOT: dict[str, Any] = {
    "viewport": [1280, 720],
    "images": [
        {
            "url": "https://sklep.example/img/hero.png",
            "loading": "",
            "top": 120,
            "width": 1200,
            "height": 700,
            "naturalWidth": 1400,
            "naturalHeight": 900,
            "transfer": 3_800_000,
        },
        {
            "url": "https://sklep.example/img/dol1.png",
            "loading": "",
            "top": 2400,
            "width": 800,
            "height": 500,
            "naturalWidth": 800,
            "naturalHeight": 500,
            "transfer": 1_200_000,
        },
        {
            "url": "https://sklep.example/img/dol2.png",
            "loading": "lazy",
            "top": 2900,
            "width": 800,
            "height": 500,
            "naturalWidth": 800,
            "naturalHeight": 500,
            "transfer": 1_200_000,
        },
    ],
    "resources": [
        {
            "url": "https://sklep.example/static/duzy.css",
            "initiator": "link",
            "transfer": 381_000,
            "encoded": 380_000,
            "blocking": "blocking",
        },
        {
            "url": "https://sklep.example/static/duzy.js",
            "initiator": "script",
            "transfer": 650_000,
            "encoded": 650_000,
            "blocking": "blocking",
        },
        {
            "url": "https://cdn.widget.example/widget.js",
            "initiator": "script",
            "transfer": 0,
            "encoded": 0,
            "blocking": "blocking",
        },
        {
            "url": "https://sklep.example/fonts/f0.woff2",
            "initiator": "css",
            "transfer": 30_000,
            "encoded": 30_000,
            "blocking": "",
        },
    ],
    "fonts": ["Font0"],
    "dom": 15,
    "nav": {"ttfb": 1210.5, "dcl": 2100.0, "load": 2900.0},
}


# --- przeglądarka ---------------------------------------------------------------------------------


class FakeSession:
    def __init__(self, fetcher: FakeBrowserFetcher) -> None:
        self.fetcher = fetcher

    def __enter__(self) -> FakeSession:
        if self.fetcher.unavailable:
            raise FetchError(FetchErrorKind.BROWSER_UNAVAILABLE, "Brak Playwright (atrapa).")
        self.fetcher.sessions += 1
        return self

    def __exit__(self, *exc: object) -> None:
        self.fetcher.closed += 1

    def render(
        self,
        url: str,
        cancel: CancelToken | None = None,
        *,
        hook: Callable[..., None] | None = None,
    ) -> FetchResult:
        self.fetcher.rendered.append(url)
        if cancel is not None and cancel.cancelled:
            raise AuditCancelled()
        if url in self.fetcher.failing:
            raise FetchError(FetchErrorKind.TIMEOUT, "Przeglądarka nie wczytała strony (atrapa).")
        page = self.fetcher.page_factory(url)
        if hook is not None:
            hook(page, url, cancel)
        return FetchResult(url, url, 200, "", {}, b"<html></html>", 5)


class FakeBrowserFetcher:
    def __init__(self, options: FetchOptions | None = None) -> None:
        self.options = options
        self.sessions = 0
        self.closed = 0
        self.rendered: list[str] = []
        self.failing: set[str] = set()
        self.unavailable = False
        self.page_factory: Callable[[str], FakePage] = lambda url: FakePage()

    def session(self) -> FakeSession:
        return FakeSession(self)


# --- Lighthouse i PageSpeed ----------------------------------------------------------------------


class FakeLighthouse:
    """Zwraca pomiary z plików testowych; ``errors`` – adresy z błędem pomiaru."""

    def __init__(self, delay_s: float = 0.0) -> None:
        self.calls: list[tuple[str, FormFactor]] = []
        self.errors: set[str] = set()
        self.delay_s = delay_s
        self.entered = 0
        self.exited = 0
        self.on_run: Callable[[str, FormFactor], None] | None = None

    def factory(
        self, tools: LighthouseTools, options: AuditOptions, policy: NetworkPolicy
    ) -> FakeLighthouse:
        return self

    def __enter__(self) -> FakeLighthouse:
        self.entered += 1
        return self

    def __exit__(self, *exc: object) -> None:
        self.exited += 1

    def run(self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None) -> LabRun:
        self.calls.append((url, form_factor))
        if self.on_run is not None:
            self.on_run(url, form_factor)
        if cancel is not None and cancel.wait(self.delay_s):
            raise AuditCancelled()
        if url in self.errors:
            return LabRun(
                url,
                form_factor,
                lab_run(url, form_factor).source,
                error="Lighthouse zakończył się błędem (atrapa).",
                error_code="EXIT",
            )
        return lab_run(url, form_factor)


class FakePageSpeed:
    def __init__(self, *, with_field: bool = True) -> None:
        self.calls: list[tuple[str, FormFactor]] = []
        self.with_field = with_field

    def factory(self, options: AuditOptions) -> FakePageSpeed:
        return self

    def run(
        self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None
    ) -> PageSpeedResult:
        self.calls.append((url, form_factor))
        name = "pagespeed_mobile.json" if self.with_field else "pagespeed_no_field.json"
        return parse_response(fixture(name), url, form_factor)


def factories(
    lighthouse: FakeLighthouse | None = None,
    browser: FakeBrowserFetcher | None = None,
    pagespeed: FakePageSpeed | None = None,
) -> dict[str, Any]:
    browser = browser or FakeBrowserFetcher()
    lighthouse = lighthouse or FakeLighthouse()
    result: dict[str, Any] = {
        "lighthouse_factory": lighthouse.factory,
        "browser_factory": lambda options: browser,
        "tools": TOOLS,
    }
    if pagespeed is not None:
        result["pagespeed_factory"] = pagespeed.factory
    return result
