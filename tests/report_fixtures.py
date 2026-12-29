"""Dane testowe raportów (Etapy 16–18): realistyczne snapshoty strony, witryny i porównania.

Snapshoty powstają tą samą drogą co w aplikacji – audyt (atrapy sieci i narzędzi pomiarowych,
bez internetu) → assessment → ``create_snapshot`` – i są buforowane, bo są niezmienne.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import cache

from tests.lab_fakes import (
    FakeBrowserFetcher,
    FakeLighthouse,
    FakePage,
    FakePageSpeed,
    factories,
)
from tests.test_crawler import FakeHttp, Route, crawl
from tests.test_site_seo import seo_page

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.comparison import ComparisonResult, compare_snapshots
from audyt_stron.core.history.models import AuditSnapshot
from audyt_stron.core.history.serialization import create_snapshot
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import run_page_lab, run_site_lab
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions, AuditRequest

BASE = "https://example.com"
ALL = tuple(AuditCategory)
CREATED = datetime(2026, 9, 1, 10, 0, tzinfo=timezone.utc)

PAGE_HTML = """<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<title>Oferta usług remontowych – Zażółć Gęślą Jaźń</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body><header><nav><a href="/">Start</a><a href="/oferta">Oferta</a></nav></header>
<main><h1>Remonty mieszkań w Krakowie</h1>
<p>Kompleksowe remonty mieszkań i domów. Zapytaj o bezpłatną wycenę – odpowiadamy w 24 h.</p>
<img src="/zdjecie.jpg"><form><input type="text" name="imie"><button>Wyślij</button></form>
<p>Telefon: 600 700 800, e-mail: biuro@example.com</p></main></body></html>"""


@cache
def page_snapshot(*, desktop: bool = True, pagespeed: bool = True) -> AuditSnapshot:
    """Audyt URL jednej strony z Lighthouse (Mobile i opcjonalnie Desktop), axe-core i UX."""
    url = f"{BASE}/"
    options = AuditOptions(perf_desktop=desktop, use_pagespeed=pagespeed)
    audit = AuditService(http=FakeHttp({url: PAGE_HTML})).audit_url(url)
    browser = FakeBrowserFetcher()
    browser.page_factory = lambda address: FakePage()
    audit = run_page_lab(
        audit,
        url,
        options,
        ALL,
        cache=LabCache(),
        cancel=CancelToken(),
        **factories(FakeLighthouse(), browser, FakePageSpeed() if pagespeed else None),
    )
    audit = with_page_assessment(audit)
    request = AuditRequest(AuditKind.URL, url, ALL, options=options)
    return create_snapshot(request, audit, audit_id="page-audit", created_at=CREATED)


def site_routes(pages: int, *, fixed: bool = False) -> dict[str, Route]:
    """Witryna testowa: strony z treścią, uszkodzony link, strona noindex i bez opisu.

    ``fixed=True`` – stan „po naprawach” (bez uszkodzonego linku, z opisem i bez noindex).
    """
    links = [f"/s{index}" for index in range(max(0, pages - 1))]
    if not fixed:
        links.append("/usunieta-strona")
    routes: dict[str, Route] = {f"{BASE}/": seo_page("Start | Firma", *links)}
    for index in range(max(0, pages - 1)):
        title = f"Usługa {index} | Firma"
        if index == 1 and not fixed:
            routes[f"{BASE}/s{index}"] = seo_page(title, "/", description="")
        elif index == 2 and not fixed:
            routes[f"{BASE}/s{index}"] = seo_page(
                title, "/", head='<meta name="robots" content="noindex">'
            )
        else:
            routes[f"{BASE}/s{index}"] = seo_page(title, "/", "/s0")
    return routes


def _site(pages: int, *, fixed: bool = False, lab: bool = True, audit_id: str = "site-audit"):
    site, _http = crawl(
        site_routes(pages, fixed=fixed),
        f"{BASE}/",
        check_resources=False,
        max_pages=pages + 2,
        max_depth=3,
    )
    options = AuditOptions(lighthouse_max_pages=3, a11y_max_pages=5, ux_max_pages=5)
    if lab:
        browser = FakeBrowserFetcher()
        browser.page_factory = lambda url: FakePage()
        site = run_site_lab(
            site,
            options,
            ALL,
            cache=LabCache(),
            cancel=CancelToken(),
            **factories(FakeLighthouse(), browser),
        )
    site = with_site_assessment(site)
    request = AuditRequest(AuditKind.SITE, f"{BASE}/", ALL, options=options)
    return create_snapshot(request, site, audit_id=audit_id, created_at=CREATED)


@cache
def site_snapshot(pages: int = 6, *, lab: bool = True) -> AuditSnapshot:
    return _site(pages, lab=lab)


@cache
def comparison_pair() -> tuple[AuditSnapshot, AuditSnapshot, ComparisonResult]:
    """BEFORE (z problemami) i AFTER (po naprawach, tydzień później) z gotowym porównaniem."""
    before = _site(5, audit_id="before")
    after = _site(5, fixed=True, audit_id="after")
    after = replace(after, finished_at=before.finished_at + timedelta(days=7))
    return before, after, compare_snapshots(before, after)
