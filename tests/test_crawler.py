"""Etap 5: crawler, zakres witryny, robots.txt, sitemap, limity, anulowanie i agregacja."""

from __future__ import annotations

import gzip
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

import pytest
from tests.web import LocalSite, Response, html_page

from audyt_stron.core.audit.models import IssueScope
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.crawl.classification import PageKind, classify_url
from audyt_stron.core.crawl.crawler import Crawler, extract_links
from audyt_stron.core.crawl.models import CrawlProgress, SiteAudit
from audyt_stron.core.crawl.robots import load_robots
from audyt_stron.core.crawl.scope import ScopePolicy, registrable_domain
from audyt_stron.core.crawl.sitemap import collect_sitemap_urls, parse_sitemap
from audyt_stron.core.html import parse_html
from audyt_stron.core.models import AuditOptions, ScopeMode
from audyt_stron.core.net.http_fetcher import HTTPFetcher
from audyt_stron.core.net.models import (
    FetchError,
    FetchErrorKind,
    FetchMethod,
    FetchOptions,
    FetchResult,
    Redirect,
)
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.site.issues import sort_issues

HTML = {"content-type": "text/html; charset=utf-8"}
XML = {"content-type": "application/xml"}


def page(title: str, *links: str, extra: str = "") -> str:
    anchors = "".join(f'<a href="{href}">Przejdź {index}</a>' for index, href in enumerate(links))
    return (
        f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><title>{title}</title></head>'
        f"<body><main><h1>{title}</h1><p>{'Treść strony. ' * 30}</p>{extra}<nav>{anchors}</nav>"
        "</main></body></html>"
    )


Route = str | tuple[int, str] | tuple[int, bytes, Mapping[str, str]] | Callable[[], FetchResult]


class FakeHttp:
    """Fetcher bez sieci: adres → HTML, (status, Location) albo (status, treść, nagłówki)."""

    def __init__(self, routes: Mapping[str, Route]) -> None:
        self.routes = dict(routes)
        self.requests: list[str] = []
        self.lock = threading.Lock()

    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        with self.lock:
            self.requests.append(url)
        if cancel:
            cancel.raise_if_cancelled()
        redirects: list[Redirect] = []
        current = url
        for _ in range(5):
            route = self.routes.get(current)
            if callable(route):
                return route()
            if isinstance(route, tuple) and len(route) == 2 and 300 <= route[0] < 400:
                target = route[1]
                redirects.append(Redirect(current, route[0], target))
                current = target
                continue
            if route is None:
                status, body, headers = 404, b"<html>brak</html>", HTML
            elif isinstance(route, str):
                status, body, headers = 200, route.encode(), HTML
            elif len(route) == 3:
                status, body, headers = route
            else:
                status, body, headers = route[0], route[1].encode(), HTML
            return FetchResult(
                url, current, status, "", dict(headers), body, 3, FetchMethod.HTTP, tuple(redirects)
            )
        raise FetchError(FetchErrorKind.TOO_MANY_REDIRECTS, "Za dużo przekierowań.", url=url)


def crawl(
    routes: Mapping[str, Route],
    start: str = "https://example.com/",
    *,
    on_progress: Callable[[CrawlProgress], None] | None = None,
    cancel: CancelToken | None = None,
    **options: Any,
) -> tuple[SiteAudit, FakeHttp]:
    http = FakeHttp(routes)
    settings = replace(AuditOptions(delay_s=0), **options)
    crawler = Crawler(AuditService(http=http), settings, on_progress=on_progress, cancel=cancel)
    return crawler.run(start), http


def analysed(site: SiteAudit) -> set[str]:
    return {record.url for record in site.analysed}


def skipped(site: SiteAudit) -> dict[str, str]:
    return {item.url: item.reason for item in site.skipped}


# --- linki i adresy ---------------------------------------------------------------------------


def test_extract_links_resolves_and_filters() -> None:
    document = parse_html(
        '<a href="/a">a</a><a href="b">b</a><a href="../c?x=1#frag">c</a>'
        '<a href="https://example.com/a">dup</a><a href="#top">kotwica</a>'
        '<a href="mailto:x@y.example">m</a>'
        '<a href="tel:+48">t</a><a href="javascript:void(0)">j</a><a>bez href</a>'
        '<map><area href="/obszar"></map>'
    )
    assert extract_links(document, "https://example.com/dir/strona") == [
        "https://example.com/a",
        "https://example.com/dir/b",
        "https://example.com/c?x=1",
        "https://example.com/obszar",
    ]


def test_extract_links_respects_base_element() -> None:
    document = parse_html('<head><base href="https://example.com/baza/"></head><a href="x">x</a>')
    assert extract_links(document, "https://example.com/inna/") == ["https://example.com/baza/x"]


def test_scope_modes() -> None:
    assert registrable_domain("sklep.firma.com.pl") == "firma.com.pl"
    site = ScopePolicy.from_url("https://www.firma.example/", ScopeMode.SAME_SITE)
    assert site.contains("https://firma.example/x") and site.contains("http://www.firma.example/")
    assert not site.contains("https://blog.firma.example/") and not site.contains(
        "mailto:a@firma.example"
    )
    exact = ScopePolicy.from_url("https://www.firma.example/", ScopeMode.EXACT_HOST)
    assert exact.contains("https://www.firma.example/a") and not exact.contains(
        "https://firma.example/a"
    )
    subdomains = ScopePolicy.from_url("https://firma.example/", ScopeMode.SUBDOMAINS)
    assert subdomains.contains("https://blog.firma.example/") and not subdomains.contains(
        "https://firma2.example/"
    )


def test_classification_is_heuristic() -> None:
    assert classify_url("https://x.example/blog/wpis-1") is PageKind.BLOG
    assert classify_url("https://x.example/sklep/kubek") is PageKind.PRODUCT
    assert classify_url("https://x.example/o-nas") is PageKind.OTHER
    assert PageKind.BLOG.label.startswith("prawdopodobnie")


# --- przebieg crawlera ------------------------------------------------------------------------


SITE: dict[str, Route] = {
    "https://example.com/": page(
        "Start",
        "/o-nas",
        "oferta",
        "https://example.com/kontakt#formularz",
        "mailto:biuro@example.com",
        "tel:+48123",
        "javascript:void(0)",
        "https://zewnetrzna.example.org/",
        "/cennik.pdf",
        "/logo.png",
    ),
    "https://example.com/o-nas": page("O nas", "/", "/o-nas", "/zespol"),
    "https://example.com/oferta": page("Oferta", "/o-nas", "/kontakt"),
    "https://example.com/kontakt": page("Kontakt", "/"),
    "https://example.com/zespol": page("Zespół", "/zespol/anna"),
    "https://example.com/zespol/anna": page("Anna", "/"),
}


def test_crawler_visits_internal_pages_once() -> None:
    site, http = crawl(SITE, use_sitemap=False, respect_robots=False)
    assert analysed(site) == {
        "https://example.com/",
        "https://example.com/o-nas",
        "https://example.com/oferta",
        "https://example.com/kontakt",
        "https://example.com/zespol",
        "https://example.com/zespol/anna",
    }
    page_requests = [url for url in http.requests if url in analysed(site)]
    # każda strona pobrana dokładnie raz – cykle i powtórzone linki nie wracają
    assert sorted(page_requests) == sorted(analysed(site))
    assert all("zewnetrzna" not in url for url in http.requests)
    reasons = skipped(site)
    assert reasons["https://example.com/cennik.pdf"] == "plik lub zasób statyczny"
    assert reasons["https://example.com/logo.png"] == "plik lub zasób statyczny"
    assert not site.cancelled and site.duration_s >= 0
    assert site.methods() == {"HTTP": 6}
    start = next(record for record in site.pages if record.source == "start")
    assert start.depth == 0 and start.status == 200 and start.content_type == "text/html"


def test_page_limit() -> None:
    site, _ = crawl(SITE, use_sitemap=False, respect_robots=False, max_pages=3)
    assert len(site.pages) == 3
    assert any(reason == "nieodwiedzony – limit stron" for reason in skipped(site).values())


def test_depth_limit() -> None:
    site, http = crawl(SITE, use_sitemap=False, respect_robots=False, max_depth=1)
    assert "https://example.com/zespol" not in analysed(site)
    assert skipped(site)["https://example.com/zespol"].startswith("przekroczona głębokość")
    assert "https://example.com/zespol" not in http.requests
    assert max(record.depth for record in site.pages) == 1


def test_depth_zero_scans_only_start_page() -> None:
    site, _ = crawl(SITE, use_sitemap=False, respect_robots=False, max_depth=0)
    assert analysed(site) == {"https://example.com/"}


def test_url_parameters_option() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": page(
            "Start", "/lista?strona=2", "/lista?strona=2&strona=2", "/lista?utm_source=x"
        ),
        "https://example.com/lista?strona=2": page("Lista 2"),
        "https://example.com/lista": page("Lista"),
    }
    without, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    assert "https://example.com/lista?strona=2" in skipped(without)
    assert "https://example.com/lista" in analysed(without)  # parametry śledzące usunięte
    with_params, http = crawl(routes, use_sitemap=False, respect_robots=False, include_params=True)
    assert "https://example.com/lista?strona=2" in analysed(with_params)
    assert http.requests.count("https://example.com/lista?strona=2") == 1


def test_subdomains_scope() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": page(
            "Start", "https://blog.example.com/", "https://www.example.com/o-nas"
        ),
        "https://blog.example.com/": page("Blog"),
        "https://www.example.com/o-nas": page("O nas"),
    }
    same_site, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    assert analysed(same_site) == {"https://example.com/", "https://www.example.com/o-nas"}
    exact, _ = crawl(routes, use_sitemap=False, respect_robots=False, scope=ScopeMode.EXACT_HOST)
    assert analysed(exact) == {"https://example.com/"}
    subdomains, _ = crawl(
        routes, use_sitemap=False, respect_robots=False, scope=ScopeMode.SUBDOMAINS
    )
    assert "https://blog.example.com/" in analysed(subdomains)


def test_redirects_resolve_duplicates_and_scope() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": (301, "https://www.example.com/"),
        "https://www.example.com/": page("Start", "/stara", "/nowa", "/wyjscie"),
        "https://www.example.com/stara": (301, "https://www.example.com/nowa"),
        "https://www.example.com/nowa": page("Nowa"),
        "https://www.example.com/wyjscie": (302, "https://inna-firma.example.org/"),
        "https://inna-firma.example.org/": page("Obca"),
    }
    site, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    assert site.final_start_url == "https://www.example.com/"
    assert (
        sum(1 for record in site.analysed if record.final_url == "https://www.example.com/nowa")
        == 1
    )
    assert any(reason.startswith("duplikat") for reason in skipped(site).values())
    outside = next(record for record in site.pages if record.url.endswith("/wyjscie"))
    assert not outside.ok and "poza zakres" in (outside.error or "")


def test_unavailable_pages_are_recorded() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": page("Start", "/brak", "/awaria", "/plik"),
        "https://example.com/awaria": (500, "<html>błąd</html>"),
        "https://example.com/plik": (200, b"%PDF", {"content-type": "application/pdf"}),
    }
    site, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    statuses = {record.url.rsplit("/", 1)[-1]: record for record in site.pages}
    assert statuses["brak"].status == 404 and statuses["brak"].unavailable
    assert statuses["awaria"].status == 500 and "HTTP 500" in (statuses["awaria"].error or "")
    assert not statuses["plik"].ok and statuses["plik"] in site.failed
    assert len(site.analysed) == 1


def test_start_page_failure_is_raised() -> None:
    def refuse() -> FetchResult:
        raise FetchError(FetchErrorKind.CONNECTION_REFUSED, "Serwer odmówił połączenia.")

    with pytest.raises(FetchError, match="odmówił"):
        crawl({"https://example.com/": refuse})


def test_blog_and_products_can_be_excluded() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": page("Start", "/blog/wpis", "/produkt/kubek", "/o-nas"),
        "https://example.com/blog/wpis": page("Wpis"),
        "https://example.com/produkt/kubek": page("Kubek"),
        "https://example.com/o-nas": page("O nas"),
    }
    everything, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    kinds = {record.url: record.kind for record in everything.pages}
    assert kinds["https://example.com/blog/wpis"] is PageKind.BLOG
    assert kinds["https://example.com/produkt/kubek"] is PageKind.PRODUCT
    limited, _ = crawl(
        routes, use_sitemap=False, respect_robots=False, include_blog=False, include_products=False
    )
    assert analysed(limited) == {"https://example.com/", "https://example.com/o-nas"}
    assert "blog" in skipped(limited)["https://example.com/blog/wpis"]


# --- robots.txt i sitemap ---------------------------------------------------------------------


ROBOTS_SITE: dict[str, Route] = {
    "https://example.com/": page("Start", "/publiczna", "/admin/panel", "/prywatne"),
    "https://example.com/publiczna": page("Publiczna"),
    "https://example.com/admin/panel": page("Panel"),
    "https://example.com/prywatne": page("Prywatne"),
    "https://example.com/robots.txt": (
        200,
        b"User-agent: *\nDisallow: /admin/\nDisallow: /prywatne\n\nSitemap: https://example.com/mapa.xml\n",
        {"content-type": "text/plain"},
    ),
}


def test_robots_disallow_is_respected_by_default() -> None:
    site, http = crawl(ROBOTS_SITE, use_sitemap=False)
    assert analysed(site) == {"https://example.com/", "https://example.com/publiczna"}
    assert skipped(site)["https://example.com/admin/panel"] == "zablokowane przez robots.txt"
    assert "https://example.com/admin/panel" not in http.requests
    assert "znaleziony" in site.robots_summary


def test_robots_can_be_ignored() -> None:
    site, _ = crawl(ROBOTS_SITE, use_sitemap=False, respect_robots=False)
    assert "https://example.com/admin/panel" in analysed(site)


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        (None, "brak pliku"),
        ((503, "<html>przerwa</html>"), "błąd serwera HTTP 503"),
        (
            (200, b"\x00\xff\xfe to nie jest robots \x00", {"content-type": "text/plain"}),
            "sitemapy: 0",
        ),
    ],
)
def test_missing_or_broken_robots_does_not_block(route: Route | None, expected: str) -> None:
    routes = dict(ROBOTS_SITE)
    routes.pop("https://example.com/robots.txt")
    if route is not None:
        routes["https://example.com/robots.txt"] = route
    site, _ = crawl(routes, use_sitemap=False)
    assert len(site.analysed) == 4
    assert expected in site.robots_summary


def test_robots_network_error_allows_everything() -> None:
    def unreachable(url: str, cancel: CancelToken | None) -> FetchResult:
        raise FetchError(FetchErrorKind.TIMEOUT, "Przekroczono czas.")

    info = load_robots("https://example.com/", unreachable)
    assert (
        info.allows("https://example.com/admin/", "AudytowanieStron")
        and "Przekroczono" in info.summary
    )


URLSET = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/ukryta</loc></url>
  <url><loc> https://example.com/z-mapy </loc></url>
  <url><loc>https://obca.example.org/x</loc></url>
</urlset>"""
INDEX = b"""<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://example.com/mapa-stron.xml.gz</loc></sitemap>
  <sitemap><loc>https://example.com/mapa-stron.xml.gz</loc></sitemap>
</sitemapindex>"""


def test_parse_sitemap_kinds() -> None:
    assert parse_sitemap(URLSET) == (
        "urlset",
        ["https://example.com/ukryta", "https://example.com/z-mapy", "https://obca.example.org/x"],
    )
    assert parse_sitemap(gzip.compress(INDEX))[0] == "sitemapindex"


def test_sitemap_index_and_scope() -> None:
    routes: dict[str, Route] = {
        "https://example.com/mapa.xml": (200, INDEX, XML),
        "https://example.com/mapa-stron.xml.gz": (
            200,
            gzip.compress(URLSET),
            {"content-type": "application/gzip"},
        ),
    }
    http = FakeHttp(routes)
    scope = ScopePolicy.from_url("https://example.com/")
    info = collect_sitemap_urls(["https://example.com/mapa.xml"], http.fetch, scope.contains)
    assert info.urls == ("https://example.com/ukryta", "https://example.com/z-mapy")
    assert (
        len(info.loaded) == 2 and http.requests.count("https://example.com/mapa-stron.xml.gz") == 1
    )


def test_broken_sitemap_is_reported_not_fatal() -> None:
    http = FakeHttp({"https://example.com/sitemap.xml": (200, b"<urlset><url>", XML)})
    info = collect_sitemap_urls(["https://example.com/sitemap.xml"], http.fetch, lambda url: True)
    assert info.urls == () and "niepoprawny XML" in info.summary


def test_sitemap_adds_pages_without_links() -> None:
    routes = dict(ROBOTS_SITE)
    routes.update(
        {
            "https://example.com/mapa.xml": (200, URLSET, XML),
            "https://example.com/ukryta": page("Ukryta"),
            "https://example.com/z-mapy": page("Z mapy"),
        }
    )
    site, http = crawl(routes)
    assert {"https://example.com/ukryta", "https://example.com/z-mapy"} <= analysed(site)
    assert "https://example.com/sitemap.xml" in http.requests  # domyślna lokalizacja też sprawdzana
    assert all("obca" not in url for url in http.requests)
    sources = {record.url: record.source for record in site.pages}
    assert sources["https://example.com/ukryta"] == "sitemap"
    assert "Sitemap: 1" in site.sitemap_summary
    without, _ = crawl(routes, use_sitemap=False)
    assert "https://example.com/ukryta" not in analysed(without)
    assert without.sitemap_summary == "Sitemap: wyłączona."


# --- postęp, anulowanie, agregacja ------------------------------------------------------------


def test_progress_is_reported() -> None:
    updates: list[CrawlProgress] = []
    crawl(SITE, use_sitemap=False, respect_robots=False, on_progress=updates.append, max_pages=4)
    assert updates and updates[-1].analysed == 4
    assert updates[-1].limit_used == 1.0 and updates[-1].max_pages == 4
    assert any(update.current_url.endswith("/o-nas") for update in updates)
    assert max(update.discovered for update in updates) >= 6


def test_cancel_returns_partial_result() -> None:
    token = CancelToken()
    routes: dict[str, Route] = {
        "https://example.com/": page("Start", *(f"/s{i}" for i in range(30)))
    }
    routes.update({f"https://example.com/s{i}": page(f"Strona {i}") for i in range(30)})

    def on_progress(progress: CrawlProgress) -> None:
        if progress.analysed >= 3:
            token.cancel()

    site, http = crawl(
        routes, use_sitemap=False, respect_robots=False, cancel=token, on_progress=on_progress
    )
    assert site.cancelled
    assert 3 <= len(site.pages) < 10 and len(http.requests) < 12
    assert any(reason.endswith("anulowano") for reason in skipped(site).values())


def test_cancel_before_start() -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(AuditCancelled):
        crawl(SITE, cancel=token)


def test_aggregated_issues() -> None:
    routes: dict[str, Route] = {
        "https://example.com/": page("Start", "/a", "/b", extra='<img src="x.jpg">'),
        "https://example.com/a": page("A", extra='<img src="y.jpg">'),
        "https://example.com/b": page("B"),
    }
    site, _ = crawl(routes, use_sitemap=False, respect_robots=False)
    issues = {issue.rule_id: issue for issue in site.issues}
    missing_alt = issues["a11y.img.alt_missing"]
    assert missing_alt.affected_url_count == 2 and missing_alt.scope is IssueScope.MULTI_PAGE
    assert set(missing_alt.affected_urls) == {"https://example.com/", "https://example.com/a"}
    assert missing_alt.occurrence_count >= 2 and missing_alt.evidence
    description = issues["seo.description.presence"]
    assert description.affected_url_count == 3 and description.scope is IssueScope.SITE_WIDE
    assert list(site.issues) == sort_issues(site.issues)


# --- integracja z prawdziwym HTTP (lokalny serwer) --------------------------------------------


def test_crawl_local_http_site() -> None:
    routes = {
        "/": html_page("Start", links=("/a", "/b", "/b#sekcja", "/plik.zip")),
        "/a": html_page("A", links=("/", "/c")),
        "/b": html_page("B", links=("/a",)),
        "/c": html_page("C", links=("/prywatne",)),
        "/prywatne": html_page("Prywatne"),
        "/robots.txt": Response(
            "User-agent: *\nDisallow: /prywatne\n", headers={"Content-Type": "text/plain"}
        ),
    }
    with LocalSite(routes) as local:
        service = AuditService(
            http=HTTPFetcher(FetchOptions(policy=NetworkPolicy(allow_private_networks=True)))
        )
        site = Crawler(service, AuditOptions(delay_s=0.01)).run(local.url("/"))
        visited = [path for path in local.requests if path not in ("/robots.txt", "/sitemap.xml")]
    assert sorted(visited) == ["/", "/a", "/b", "/c"]
    assert skipped(site)[local.url("/prywatne")] == "zablokowane przez robots.txt"
    assert all(record.elapsed_ms is not None and record.status == 200 for record in site.pages)


# --- regresje z weryfikacji manualnej ---------------------------------------------------------


def test_relative_sitemap_in_robots_is_resolved() -> None:
    routes = dict(ROBOTS_SITE)
    routes["https://example.com/robots.txt"] = (
        200,
        b"User-agent: *\nDisallow: /admin/\nSitemap: /mapy/strony.xml\n",
        {"content-type": "text/plain"},
    )
    routes["https://example.com/mapy/strony.xml"] = (
        200,
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<url><loc>/ukryta</loc></url></urlset>",
        XML,
    )
    routes["https://example.com/ukryta"] = page("Ukryta")
    site, http = crawl(routes)
    assert "https://example.com/mapy/strony.xml" in http.requests
    assert "https://example.com/ukryta" in analysed(site)


def test_cancelled_page_is_not_reported_as_error() -> None:
    token = CancelToken()

    def cancelling() -> FetchResult:
        token.cancel()
        raise AuditCancelled()

    routes: dict[str, Route] = {
        "https://example.com/": page("Start", "/przerwana"),
        "https://example.com/przerwana": cancelling,
    }
    site, _ = crawl(routes, use_sitemap=False, respect_robots=False, cancel=token)
    assert site.cancelled and not site.failed
    assert skipped(site)["https://example.com/przerwana"] == "przerwany – audyt anulowano"


def test_scope_description_for_ip_address() -> None:
    assert ScopePolicy.from_url("http://127.0.0.1:8000/").description == "127.0.0.1"
    assert (
        ScopePolicy.from_url("https://www.firma.example/").description
        == "firma.example (z www i bez)"
    )
