"""Etap 6: analiza SEO całej witryny na danych crawlera – duplikaty i podobieństwa, canonical,
indeksowalność, X-Robots-Tag, hreflang, linkowanie (osierocone, uszkodzone, przekierowania,
głębokość), robots.txt, sitemap, podsumowanie i zakres problemów. Bez internetu (FakeHttp)."""

from __future__ import annotations

import random
from typing import Any

from tests.test_crawler import XML, FakeHttp, Route, crawl

from audyt_stron.core.audit.models import Issue, IssueScope, IssueSource, RuleStatus, Section
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.models import AuditCategory, AuditOptions
from audyt_stron.core.site.models import Indexability

BASE = "https://example.com"
_VOCAB_TEXT = (
    "kawa herbata ciasto remont projekt ogród dach okno drzwi podłoga ściana farba lampa "
    "stół krzesło szafa łóżko dywan zasłona obraz rower samochód pociąg samolot statek góry "
    "morze jezioro rzeka las pole miasto wieś ulica plac park szkoła biuro sklep rynek bank "
    "poczta apteka szpital lekarz nauczyciel student uczeń książka zeszyt długopis komputer"
)
VOCAB = _VOCAB_TEXT.split()
HTML_HEADERS = {"content-type": "text/html; charset=utf-8"}


def text_for(seed: str, words: int = 150) -> str:
    rng = random.Random(seed)
    return " ".join(rng.choice(VOCAB) for _ in range(words))


def seo_page(
    title: str,
    *links: str | tuple[str, str],
    description: str | None = None,
    h1: str | None = None,
    text: str | None = None,
    head: str = "",
    lang: str = "pl",
) -> str:
    anchors = []
    for link in links:
        href, anchor = link if isinstance(link, tuple) else (link, f"Zobacz {link.strip('/')}")
        anchors.append(f'<a href="{href}">{anchor}</a>')
    desc = description if description is not None else f"Opis {title} – {text_for(title, 12)}"
    return (
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><title>{title}</title>'
        f'<meta name="description" content="{desc}">{head}</head><body><main>'
        f"<h1>{title if h1 is None else h1}</h1><p>{text or text_for(title)}</p>"
        f"<nav>{''.join(anchors)}</nav></main></body></html>"
    )


def absolute(routes: dict[str, Route]) -> dict[str, Route]:
    return {
        f"{BASE}{path}" if path.startswith("/") else path: route for path, route in routes.items()
    }


def run(routes: dict[str, Route], **options: Any) -> SiteAudit:
    settings: dict[str, Any] = {"check_resources": False}
    settings.update(options)
    site, _ = crawl(absolute(routes), **settings)
    return site


def issue(site: SiteAudit, rule_id: str) -> Issue:
    found = site.issue(rule_id)
    assert found is not None, f"brak problemu {rule_id}: {[i.rule_id for i in site.issues]}"
    return found


def urls(found: Issue) -> set[str]:
    return {url.removeprefix(BASE) for url in found.affected_urls}


def absent(site: SiteAudit, *rule_ids: str) -> None:
    present = {i.rule_id for i in site.issues} & set(rule_ids)
    assert not present, present


def canonical(path: str) -> str:
    return f'<link rel="canonical" href="{BASE}{path}">'


def robots(text: str) -> Route:
    return (200, text.encode(), {"content-type": "text/plain"})


def sitemap(*entries: str) -> Route:
    locs = "".join(f"<url><loc>{entry}</loc></url>" for entry in entries)
    body = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>'
    return (200, body.encode(), XML)


# --- duplikaty -------------------------------------------------------------------------------


def test_duplicate_and_similar_metadata() -> None:
    shared = {"description": "Wspólny opis usług firmy.", "h1": "Nasze usługi"}
    site = run(
        {
            "/": seo_page("Strona główna Firma", "/a", "/b", "/c", "/d", "/e"),
            "/a": seo_page("Usługa remontowa | Firma", **shared),
            "/b": seo_page("Usługa remontowa | Firma", **shared),
            "/c": seo_page("Buty męskie czarne skórzane rozmiar 42 | Firma"),
            "/d": seo_page("Buty męskie czarne skórzane rozmiar 43 | Firma"),
            "/e": seo_page("Kontakt z biurem | Firma"),
        }
    )
    title = issue(site, "site.seo.duplicate_title")
    assert urls(title) == {"/a", "/b"} and title.source is IssueSource.CRAWLER
    assert "grupa 1" in title.evidence[0].detail and title.scope is IssueScope.MULTI_PAGE
    assert urls(issue(site, "site.seo.duplicate_description")) == {"/a", "/b"}
    assert urls(issue(site, "site.seo.duplicate_h1")) == {"/a", "/b"}
    assert urls(issue(site, "site.seo.similar_title")) == {"/c", "/d"}  # bez identycznych /a /b
    assert site.seo is not None
    summary = (site.seo.duplicate_titles, site.seo.duplicate_descriptions, site.seo.duplicate_h1)
    assert summary == (2, 2, 2)


def test_duplicate_and_similar_content() -> None:
    words = text_for("wspólna treść", 200).split()
    near = " ".join(words[:192] + ["zupełnie", "inne", "zakończenie", "tekstu"])
    site = run(
        {
            "/": seo_page("Start", "/x", "/y", "/z", "/w"),
            "/x": seo_page("Strona X", text=" ".join(words)),
            "/y": seo_page("Strona Y", text=" ".join(words)),
            "/z": seo_page("Strona Z", text=near),
            "/w": seo_page("Strona W"),
        }
    )
    exact = issue(site, "site.seo.duplicate_content")
    assert urls(exact) == {"/x", "/y"} and exact.category.value == "content"
    similar = issue(site, "site.seo.similar_content")
    assert "/z" in urls(similar) and "/w" not in urls(similar)
    assert site.seo is not None and site.seo.similar_content == 3


# --- canonical i indeksowalność --------------------------------------------------------------


def test_canonical_targets_and_indexability() -> None:
    site = run(
        {
            "/": seo_page(
                "Start", "/p1", "/p2", "/p3", "/p4", "/t", "/stara", "/brak", head=canonical("/")
            ),
            "/p1": seo_page("P1", head=canonical("/brak")),
            "/p2": seo_page("P2", head=canonical("/stara")),
            "/p3": seo_page("P3", head=canonical("/ukryta")),
            "/p4": seo_page("P4", head=canonical("/t")),
            "/t": seo_page("T", "/ukryta", head=canonical("/u")),
            "/u": seo_page("U"),
            "/ukryta": seo_page("Ukryta", head='<meta name="robots" content="noindex">'),
            "/stara": (301, f"{BASE}/nowa"),
            "/nowa": seo_page("Nowa", "/u"),
        }
    )
    assert urls(issue(site, "site.seo.canonical_broken")) == {"/p1"}
    assert urls(issue(site, "site.seo.canonical_redirect")) == {"/p2"}
    assert urls(issue(site, "site.seo.canonical_noindex")) == {"/p3"}
    assert urls(issue(site, "site.seo.canonical_chain")) == {"/p4"}
    assert {"/p1", "/p2", "/p3", "/p4", "/t"} <= urls(issue(site, "site.seo.canonicalized"))
    index = {url.removeprefix(BASE): i.indexability for url, i in site.insights.items()}
    assert index["/"].status is Indexability.INDEXABLE  # canonical do samej siebie
    assert index["/p1"].status is Indexability.CONDITIONAL  # canonical do 404
    assert index["/p3"].status is Indexability.CONDITIONAL  # canonical do noindex
    assert index["/p4"].status is Indexability.NOT_INDEXABLE
    assert "canonical wskazuje inny adres" in index["/p4"].description
    assert index["/ukryta"].status is Indexability.NOT_INDEXABLE
    assert index["/brak"].status is Indexability.NOT_INDEXABLE
    assert "HTTP 404" in index["/brak"].description
    assert site.seo is not None and site.seo.canonical_problems >= 4
    assert urls(issue(site, "site.seo.conditional_indexability")) == {"/p1", "/p3"}


def test_noindex_and_x_robots_tag() -> None:
    header_page = seo_page("Header").encode()
    site = run(
        {
            "/": seo_page("Start", "/meta", "/header", "/multi"),
            "/meta": seo_page("Meta", head='<meta name="robots" content="noindex, follow">'),
            "/header": (200, header_page, {**HTML_HEADERS, "x-robots-tag": "noindex"}),
            "/multi": seo_page("Multi", head=canonical("/multi") + canonical("/inna")),
        }
    )
    index = {url.removeprefix(BASE): i.indexability for url, i in site.insights.items()}
    assert index["/meta"].status is Indexability.NOT_INDEXABLE
    assert index["/header"].status is Indexability.NOT_INDEXABLE
    assert "X-Robots-Tag" in index["/header"].description
    assert index["/multi"].status is Indexability.CONDITIONAL
    assert site.seo is not None and site.seo.noindex == 2
    header_issue = issue(site, "seo.x_robots_tag")
    assert urls(header_issue) == {"/header"} and header_issue.source is IssueSource.HTTP
    assert urls(issue(site, "site.seo.not_indexable")) == {"/meta", "/header"}


def test_hreflang_return_links() -> None:
    def alt(lang: str, path: str) -> str:
        return f'<link rel="alternate" hreflang="{lang}" href="{BASE}{path}">'

    site = run(
        {
            "/": seo_page("Start", "/pl", "/en", "/de"),
            "/pl": seo_page("Polski", head=alt("pl", "/pl") + alt("en", "/en") + alt("de", "/de")),
            "/en": seo_page("English", lang="en", head=alt("en", "/en") + alt("pl", "/pl")),
            "/de": seo_page("Deutsch", lang="de", head=alt("de", "/de")),
        }
    )
    missing = issue(site, "site.seo.hreflang_return")
    assert urls(missing) == {"/pl"}
    assert "/de" in missing.evidence[0].detail


# --- linkowanie ------------------------------------------------------------------------------


def test_internal_linking() -> None:
    site = run(
        {
            "/": seo_page("Start", ("/d1", "Oferta"), "/brak", "/awaria", "/stara", "/kanon"),
            "/d1": seo_page("D1", "/d2", ("/kontakt", "Oferta")),
            "/d2": seo_page("D2", "/d3"),
            "/d3": seo_page("D3", "/d4"),
            "/d4": seo_page("D4"),
            "/kontakt": seo_page("Kontakt"),
            "/awaria": (500, "<html>błąd</html>"),
            "/stara": (301, f"{BASE}/nowa"),
            "/nowa": seo_page("Nowa"),
            "/kanon": seo_page("Kanon", head=canonical("/nowa")),
            "/sierota": seo_page("Sierota"),
            "/sitemap.xml": sitemap(f"{BASE}/sierota"),
        },
        max_depth=6,
    )
    broken = issue(site, "site.seo.broken_links")
    assert broken.status is RuleStatus.ERROR and urls(broken) == {"/"}
    details = " ".join(e.detail for e in broken.evidence)
    assert "/brak" in details and "HTTP 404" in details and "HTTP 500" in details
    assert site.seo is not None and site.seo.broken_internal_links == 2
    assert "przekierowuje do" in issue(site, "site.seo.redirect_links").evidence[0].detail
    assert urls(issue(site, "site.seo.links_to_canonicalized")) == {"/"}
    orphan = issue(site, "site.seo.orphans")
    assert urls(orphan) == {"/sierota"} and "sitemap" in orphan.evidence[0].detail
    deep = issue(site, "site.seo.deep_pages")
    assert urls(deep) == {"/d4"} and "4 kliknięć" in deep.evidence[0].detail
    assert {"/d1", "/kontakt"} <= urls(issue(site, "site.seo.ambiguous_anchors"))
    graph = site.link_graph
    assert graph is not None
    assert graph.click_depth[f"{BASE}/d3"] == 3 and graph.inlinks[f"{BASE}/d1"] == 1
    assert graph.outlinks[f"{BASE}/d1"] == 2
    assert any(edge.anchor == "Oferta" for edge in graph.incoming(f"{BASE}/d1"))


# --- robots.txt i sitemap --------------------------------------------------------------------


def test_robots_analysis() -> None:
    css = '<link rel="stylesheet" href="/assets/style.css">'
    site = run(
        {
            "/": seo_page("Start", "/prywatne", "/ok", head=css),
            "/ok": seo_page("OK", head=css),
            "/prywatne": seo_page("Prywatne"),
            "/robots.txt": robots("User-agent: *\nDisallow: /prywatne\nDisallow: /assets/\n"),
        },
        use_sitemap=False,
    )
    assert issue(site, "site.robots.no_sitemap").scope is IssueScope.SITE_WIDE
    linked = issue(site, "site.robots.blocks_linked")
    assert urls(linked) == {"/prywatne"} and linked.source is IssueSource.ROBOTS
    resources = issue(site, "site.robots.blocks_resources")
    assert urls(resources) == {"/assets/style.css"} and "2 strony" in resources.evidence[0].detail
    assert site.seo is not None and site.seo.robots_problems == 2
    absent(site, "site.robots.blocks_start", "site.robots.error")


def test_robots_blocking_everything_and_errors() -> None:
    blocked = run(
        {"/": seo_page("Start"), "/robots.txt": robots("User-agent: *\nDisallow: /\n")},
        respect_robots=False,
        use_sitemap=False,
    )
    critical = issue(blocked, "site.robots.blocks_start")
    assert critical.severity.value == 4 and critical.status is RuleStatus.ERROR
    index = next(iter(blocked.insights.values())).indexability
    assert index.status is Indexability.NOT_INDEXABLE and "robots.txt" in index.description
    broken = run({"/": seo_page("Start"), "/robots.txt": (503, "przerwa")}, use_sitemap=False)
    assert issue(broken, "site.robots.error").status is RuleStatus.ERROR
    missing = run({"/": seo_page("Start")}, use_sitemap=False)
    assert issue(missing, "site.robots.missing").status is RuleStatus.INFO


def test_sitemap_analysis_and_comparison() -> None:
    site = run(
        {
            "/": seo_page("Start", "/dobra", "/poza-sitemap"),
            "/dobra": seo_page("Dobra"),
            "/poza-sitemap": seo_page("Poza"),
            "/noindex": seo_page("Noindex", head='<meta name="robots" content="noindex">'),
            "/kanon": seo_page("Kanon", head=canonical("/dobra")),
            "/stara": (301, f"{BASE}/dobra"),
            "/blokada": seo_page("Blokada"),
            "/robots.txt": robots(f"User-agent: *\nDisallow: /blokada\nSitemap: {BASE}/mapa.xml\n"),
            "/mapa.xml": sitemap(
                f"{BASE}/",
                f"{BASE}/dobra",
                f"{BASE}/dobra",
                f"{BASE}/brak",
                f"{BASE}/noindex",
                f"{BASE}/kanon",
                f"{BASE}/stara",
                "https://obca-domena.example/x",
                "ftp://example.com/f",
                f"{BASE}/blokada",
            ),
        }
    )
    assert urls(issue(site, "site.sitemap.error_urls")) == {"/brak"}
    assert urls(issue(site, "site.sitemap.noindex")) == {"/noindex"}
    assert urls(issue(site, "site.sitemap.canonicalized")) == {"/kanon"}
    assert urls(issue(site, "site.sitemap.redirects")) == {"/stara"}
    assert issue(site, "site.sitemap.out_of_scope").affected_urls == (
        "https://obca-domena.example/x",
    )
    assert issue(site, "site.sitemap.invalid_entries").affected_urls == ("ftp://example.com/f",)
    assert urls(issue(site, "site.sitemap.duplicates")) == {"/dobra"}
    assert urls(issue(site, "site.robots.blocks_sitemap_urls")) == {"/blokada"}
    sitemap_issues = [
        i
        for i in site.issues
        if i.rule_id.startswith("site.sitemap.") and i.rule_id != "site.sitemap.missing_pages"
    ]
    assert sitemap_issues and all(i.scope is IssueScope.SITE_WIDE for i in sitemap_issues)
    assert all(i.source is IssueSource.SITEMAP for i in sitemap_issues)
    comparison = site.sitemap_comparison
    assert comparison is not None
    assert f"{BASE}/poza-sitemap" in comparison.only_crawl
    assert f"{BASE}/brak" in comparison.only_sitemap
    assert f"{BASE}/dobra" in comparison.common
    assert urls(issue(site, "site.sitemap.missing_pages")) == {"/poza-sitemap"}
    assert site.seo is not None and site.seo.sitemap_problems >= 6


def test_sitemap_missing_invalid_and_unchecked() -> None:
    missing = run({"/": seo_page("Start")})
    assert issue(missing, "site.sitemap.missing").status is RuleStatus.WARNING
    broken = run(
        {
            "/": seo_page("Start"),
            "/robots.txt": robots(f"User-agent: *\nSitemap: {BASE}/zla.xml\n"),
            "/zla.xml": (200, b"<urlset><url>", XML),
        }
    )
    assert "niepoprawny XML" in issue(broken, "site.sitemap.file_errors").evidence[0].detail
    pages: dict[str, Route] = {f"/s{i}": seo_page(f"S{i}") for i in range(6)}
    pages["/"] = seo_page("Start")
    pages["/sitemap.xml"] = sitemap(*(f"{BASE}/s{i}" for i in range(6)))
    many = run(pages, max_pages=3)
    assert issue(many, "site.sitemap.unchecked").affected_url_count >= 3


# --- podsumowanie, zakres, filtry ------------------------------------------------------------


def test_summary_scope_and_sections() -> None:
    site = run(
        {
            "/": seo_page("Start", "/a", "/b", "/c", description=""),
            "/a": seo_page("A", description=""),
            "/b": seo_page("B", description=""),
            "/c": seo_page("C", description="", h1=""),
        }
    )
    assert issue(site, "seo.h1").scope is IssueScope.PAGE  # jedna strona
    description = issue(site, "seo.description.presence")
    assert description.affected_url_count == 4 and description.scope is IssueScope.SITE_WIDE
    viewport = issue(site, "tech.viewport")  # brak viewport na wszystkich stronach
    assert viewport.scope is IssueScope.SITE_WIDE
    assert all(i.section is Section.SEO for i in site.issues_in(Section.SEO))
    assert site.seo is not None and site.seo.indexable == 4 and site.seo.top_issues
    assert site.technical is not None
    for found in site.issues:
        assert found.affected_urls and found.evidence and found.recommendation
        assert found.subcategory and found.occurrence_count >= found.affected_url_count


def test_multi_page_scope() -> None:
    site = run(
        {
            "/": seo_page("Start", "/a", "/b", "/c", "/d"),
            "/a": seo_page("A", h1=""),
            "/b": seo_page("B", h1=""),
            "/c": seo_page("C"),
            "/d": seo_page("D"),
        }
    )
    assert issue(site, "seo.h1").scope is IssueScope.MULTI_PAGE


def test_problems_and_infos_of_one_rule_are_separate() -> None:
    # Regresja z weryfikacji ręcznej: „brak canonical” (informacja na wielu stronach) zawyżał
    # liczbę „Problemy canonical” i trafiał na listę najczęstszych problemów.
    site = run(
        {
            "/": seo_page("Start", "/a", "/b", "/c"),
            "/a": seo_page("A", head='<link rel="canonical" href="/a">'),  # względny – ostrzeżenie
            "/b": seo_page("B"),
            "/c": seo_page("C"),
        }
    )
    problem = issue(site, "seo.canonical")
    assert problem.is_problem and urls(problem) == {"/a"}
    info = issue(site, "seo.canonical:info")
    assert info.status is RuleStatus.INFO and urls(info) == {"/", "/b", "/c"}
    assert info.title.endswith("– informacje")
    assert site.seo is not None and site.seo.canonical_problems == 1
    assert "seo.canonical:info" not in site.seo.top_issues


def test_seo_area_can_be_switched_off() -> None:
    routes = absolute({"/": seo_page("Start", "/a"), "/a": seo_page("Start")})
    full, _ = crawl(routes, check_resources=False)
    assert full.issue("site.seo.duplicate_title") is not None
    crawler = Crawler(
        AuditService(http=FakeHttp(routes)),
        AuditOptions(delay_s=0, check_resources=False),
        categories=(AuditCategory.SECURITY,),
    )
    limited = crawler.run(f"{BASE}/")
    assert all(i.category.area in (None, AuditCategory.SECURITY) for i in limited.issues)
    assert limited.issue("site.seo.duplicate_title") is None
