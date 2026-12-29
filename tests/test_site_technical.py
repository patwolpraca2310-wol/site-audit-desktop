"""Etap 7: analiza techniczna całej witryny – statusy HTTP, łańcuchy i pętle przekierowań,
HTTPS i certyfikat, spójność wariantu www, linki http:// i do drugiego hosta, warianty adresu,
brakujące i duże zasoby (także z przeglądarki), nagłówki na poziomie witryny i wydajność
analizy. Bez internetu (FakeHttp)."""

from __future__ import annotations

import time
from typing import Any

from tests.test_crawler import FakeHttp, Route, crawl
from tests.test_site_seo import BASE, HTML_HEADERS, absolute, issue, seo_page, urls

from audyt_stron.core.audit.models import IssueScope, IssueSource, RuleStatus, Subresource
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.models import AuditOptions, RenderMode
from audyt_stron.core.net.models import FetchError, FetchErrorKind, FetchMethod, FetchResult
from audyt_stron.core.site.analysis import analyze_site

SECURE_HEADERS = {
    **HTML_HEADERS,
    "strict-transport-security": "max-age=31536000",
    "x-content-type-options": "nosniff",
}


def raising(kind: FetchErrorKind, message: str) -> Route:
    def fail() -> FetchResult:
        raise FetchError(kind, message)

    return fail


def run(routes: dict[str, Route], start: str = f"{BASE}/", **options: Any) -> SiteAudit:
    settings: dict[str, Any] = {"check_resources": False, "use_sitemap": False}
    settings.update(options)
    site, _ = crawl(absolute(routes), start, **settings)
    return site


def absent(site: SiteAudit, *rule_ids: str) -> None:
    present = {i.rule_id for i in site.issues} & set(rule_ids)
    assert not present, present


def test_statuses_redirects_and_loops() -> None:
    site = run(
        {
            "/": seo_page(
                "Start", "/brak", "/awaria", "/wolna", "/lancuch", "/tymczasowa", "/petla"
            ),
            "/awaria": (503, "<html>przerwa</html>"),
            "/wolna": raising(FetchErrorKind.TIMEOUT, "Przekroczono limit czasu."),
            "/lancuch": (301, f"{BASE}/krok"),
            "/krok": (301, f"{BASE}/koniec"),
            "/koniec": seo_page("Koniec"),
            "/tymczasowa": (302, f"{BASE}/cel"),
            "/cel": seo_page("Cel"),
            "/petla": raising(FetchErrorKind.REDIRECT_LOOP, "Strona przekierowuje w pętli."),
        }
    )
    client = issue(site, "site.tech.status_4xx")
    assert urls(client) == {"/brak"} and "linkowana z 1 strona" in client.evidence[0].detail
    assert urls(issue(site, "site.tech.status_5xx")) == {"/awaria"}
    assert issue(site, "site.tech.status_5xx").severity.value == 4
    assert urls(issue(site, "site.tech.fetch_errors")) == {"/wolna"}
    chain = issue(site, "site.tech.redirect_chains")
    assert urls(chain) == {"/lancuch"} and "2 przekierowania" in chain.evidence[0].detail
    assert urls(issue(site, "site.tech.redirect_loops")) == {"/petla"}
    temporary = issue(site, "site.tech.temporary_redirects")
    assert urls(temporary) == {"/tymczasowa"} and temporary.status is RuleStatus.INFO
    summary = site.technical
    assert summary is not None
    assert (summary.status_4xx, summary.status_5xx, summary.redirect_chains) == (1, 1, 1)
    assert summary.status_3xx == 2 and summary.fetch_errors == 2 and summary.status_2xx >= 3


def test_https_redirect_from_http() -> None:
    ok = run({"/": seo_page("Start"), "http://example.com/": (301, f"{BASE}/")})
    absent(ok, "site.tech.http_not_redirected", "site.tech.no_https")
    assert ok.technical is not None and "przekierowuje na https" in ok.technical.http_to_https
    served = run({"/": seo_page("Start"), "http://example.com/": seo_page("Start")})
    not_redirected = issue(served, "site.tech.http_not_redirected")
    assert not_redirected.scope is IssueScope.SITE_WIDE
    assert not_redirected.category.value == "security"


def test_site_without_https() -> None:
    http_start = "http://example.com/"
    broken_tls = run(
        {
            http_start: seo_page("Start"),
            "https://example.com/": raising(FetchErrorKind.CERTIFICATE, "Certyfikat wygasł."),
        },
        start=http_start,
    )
    missing = issue(broken_tls, "site.tech.no_https")
    assert missing.status is RuleStatus.ERROR and missing.scope is IssueScope.SITE_WIDE
    assert "Certyfikat wygasł" in issue(broken_tls, "site.tech.certificate").evidence[0].detail
    page_rule = issue(broken_tls, "security.https")
    assert page_rule.status is RuleStatus.ERROR and page_rule.source is IssueSource.HTTP
    available = run(
        {http_start: seo_page("Start"), "https://example.com/": seo_page("Start")},
        start=http_start,
    )
    assert issue(available, "site.tech.https_not_used").status is RuleStatus.ERROR
    absent(available, "site.tech.no_https")


def test_www_consistency_without_preferring_a_version() -> None:
    both = run({"/": seo_page("Start"), "https://www.example.com/": seo_page("Start")})
    inconsistent = issue(both, "site.tech.host_inconsistent")
    assert inconsistent.scope is IssueScope.SITE_WIDE
    assert "https://www.example.com/" in inconsistent.affected_urls
    redirected = run({"/": seo_page("Start"), "https://www.example.com/": (301, f"{BASE}/")})
    absent(redirected, "site.tech.host_inconsistent")
    assert redirected.technical is not None
    assert "przekierowuje na example.com" in redirected.technical.host_consistency
    missing = run({"/": seo_page("Start")})  # wariant www zwraca 404 – to nie duplikat
    absent(missing, "site.tech.host_inconsistent")
    # działa tak samo, gdy wybraną wersją jest www
    www = run(
        {
            "https://www.example.com/": seo_page("Start"),
            f"{BASE}/": (301, "https://www.example.com/"),
        },
        start="https://www.example.com/",
    )
    absent(www, "site.tech.host_inconsistent")


def test_insecure_host_and_variant_links() -> None:
    site = run(
        {
            "/": seo_page(
                "Start",
                "http://example.com/a",
                "https://www.example.com/b",
                "/Oferta",
                "/oferta",
                "/oferta/",
            ),
            "/a": seo_page("A"),
            "/b": seo_page("B"),
            "/oferta": seo_page("Oferta"),
            "/Oferta": seo_page("Oferta wielka"),
        }
    )
    insecure = issue(site, "site.tech.insecure_internal_links")
    assert urls(insecure) == {"/"} and "http://example.com/a" in insecure.evidence[0].detail
    assert "www.example.com" in issue(site, "site.tech.mixed_host_links").evidence[0].detail
    variants = issue(site, "site.tech.url_variants")
    assert {"/Oferta", "/oferta", "/oferta/"} <= urls(variants)


def test_missing_and_large_resources() -> None:
    head = '<link rel="stylesheet" href="/style.css"><script src="/app.js"></script>'
    routes: dict[str, Route] = {
        "/": seo_page("Start", "/a", head=head),
        "/a": seo_page("A", head=head),
        "/app.js": (200, b"x" * 1_200_000, {"content-type": "text/javascript"}),
    }
    site = run(routes, check_resources=True)
    missing = issue(site, "site.tech.missing_resources")
    assert urls(missing) == {"/style.css"} and "używany na 2 strony" in missing.evidence[0].detail
    large = issue(site, "site.tech.large_resources")
    assert urls(large) == {"/app.js"} and "1171 KB" in large.evidence[0].detail
    assert {check.url.removeprefix(BASE) for check in site.resource_checks} == {
        "/style.css",
        "/app.js",
    }
    assert site.technical is not None and site.technical.checked_resources == 2
    skipped = run(routes, check_resources=False)
    assert skipped.resource_checks == () and skipped.issue("site.tech.missing_resources") is None


class FakeBrowser:
    def fetch(self, url: str, cancel: CancelToken | None = None) -> FetchResult:
        body = seo_page("Wyrenderowana").encode()
        return FetchResult(
            url,
            url,
            200,
            "",
            HTML_HEADERS,
            body,
            5,
            FetchMethod.BROWSER,
            subresources=(
                Subresource(f"{BASE}/brak.png", "image", 404),
                Subresource(f"{BASE}/duze.jpg", "image", 200, 900_000),
                Subresource(
                    "https://tracker.example.org/t.js",
                    "script",
                    None,
                    failure="net::ERR_BLOCKED_BY_CLIENT",
                ),
            ),
        )


def test_browser_subresources_are_reported() -> None:
    spa = (
        '<!DOCTYPE html><html><body><div id="root"></div>'
        '<script src="/static/js/main.1a2b3c4d.js"></script></body></html>'
    )
    service = AuditService(
        http=FakeHttp(absolute({"/": spa})), browser=FakeBrowser(), render_mode=RenderMode.AUTO
    )
    site = Crawler(service, AuditOptions(delay_s=0, check_resources=False)).run(f"{BASE}/")
    missing = issue(site, "site.tech.missing_resources")
    assert urls(missing) == {"/brak.png"} and "przeglądarce" in missing.evidence[0].detail
    assert "/duze.jpg" in urls(issue(site, "site.tech.large_resources"))
    assert site.methods() == {FetchMethod.BROWSER.value: 1}


def test_security_headers_single_and_site_wide() -> None:
    page = {"/": "", "/a": "", "/b": ""}
    all_missing = run({path: seo_page(path or "Start", "/a", "/b") for path in page})
    hsts = issue(all_missing, "security.headers.hsts")
    assert hsts.scope is IssueScope.SITE_WIDE and hsts.affected_url_count == 3
    assert hsts.category.value == "security" and hsts.severity.value <= 2
    one_missing = run(
        {
            "/": (200, seo_page("Start", "/a", "/b").encode(), SECURE_HEADERS),
            "/a": (200, seo_page("A").encode(), SECURE_HEADERS),
            "/b": seo_page("B"),
        }
    )
    single = issue(one_missing, "security.headers.hsts")
    assert single.scope is IssueScope.PAGE and urls(single) == {"/b"}


def test_mixed_content_counted_for_site() -> None:
    site = run(
        {
            "/": seo_page(
                "Start", "/a", head='<script src="http://cdn.example.org/x.js"></script>'
            ),
            "/a": seo_page("A", head='<link rel="stylesheet" href="http://cdn.example.org/a.css">'),
        }
    )
    mixed = issue(site, "security.mixed_content")
    assert mixed.affected_url_count == 2 and mixed.status is RuleStatus.ERROR
    assert site.technical is not None and site.technical.mixed_content_pages == 2


def test_site_analysis_scales() -> None:
    pages = 200
    routes: dict[str, Route] = {
        f"/p{i}": seo_page(f"Strona {i}", *(f"/p{j}" for j in range(i + 1, min(i + 6, pages))))
        for i in range(pages)
    }
    routes["/"] = seo_page("Start", *(f"/p{i}" for i in range(0, pages, 10)))
    site = run(routes, max_pages=pages + 1, max_depth=10)
    assert len(site.analysed) == pages + 1
    started = time.perf_counter()
    analyze_site(site)
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0, elapsed
