"""Analiza całej witryny po zakończeniu crawlera (bez nowych żądań sieciowych).

Łączy: zbiorcze wyniki reguł stron, analizę SEO (duplikaty, canonical, indeksowalność,
linkowanie, robots, sitemap) i techniczną (HTTP, przekierowania, HTTPS, warianty adresów,
zasoby) w jedną listę problemów z zakresem i źródłem, oraz podsumowania dla interfejsu.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Collection, Iterable
from dataclasses import replace

from audyt_stron.core.audit.models import Issue, Section
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.crawl.scope import ScopePolicy
from audyt_stron.core.models import AuditCategory
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.site.context import SiteData
from audyt_stron.core.site.indexability import evaluate
from audyt_stron.core.site.issues import issues_from_pages, sort_issues
from audyt_stron.core.site.linkgraph import build_link_graph
from audyt_stron.core.site.models import (
    Indexability,
    IndexabilityResult,
    PageInsight,
    SeoSummary,
    TechnicalSummary,
)
from audyt_stron.core.site.seo import analyze_seo
from audyt_stron.core.site.technical import analyze_technical
from audyt_stron.core.ux.interop import summarize_site

log = logging.getLogger(__name__)

TOP_ISSUES = 5
_CANONICAL_RULES = frozenset(
    {
        "seo.canonical",
        "site.seo.canonical_broken",
        "site.seo.canonical_redirect",
        "site.seo.canonical_noindex",
        "site.seo.canonical_chain",
    }
)


def _in_categories(issue: Issue, categories: Collection[AuditCategory] | None) -> bool:
    if categories is None:
        return True
    area = issue.category.area
    return area is None or area in categories


def _affected(issues: Iterable[Issue], rule_id: str) -> int:
    issue = next((i for i in issues if i.rule_id == rule_id and i.is_problem), None)
    return issue.affected_url_count if issue else 0


def _top(issues: Iterable[Issue], section: Section) -> tuple[str, ...]:
    problems = [i for i in issues if i.section is section and i.is_problem]
    problems.sort(key=lambda i: (-i.affected_url_count, -i.severity.value, i.title))
    return tuple(i.rule_id for i in problems[:TOP_ISSUES])


def analyze_site(
    site: SiteAudit,
    *,
    categories: Collection[AuditCategory] | None = None,
    scope: ScopePolicy | None = None,
) -> SiteAudit:
    started = time.perf_counter()
    data = SiteData.build(site, scope)
    graph = build_link_graph(data)
    index: dict[str, IndexabilityResult] = {}
    for record in site.pages:
        index[record.address] = evaluate(record, data)
    seo = analyze_seo(data, graph, index)
    technical = analyze_technical(data, graph)
    issues = [
        issue
        for issue in issues_from_pages(site.pages) + seo.issues + technical.issues
        if _in_categories(issue, categories)
    ]
    issues = sort_issues(issues)

    sitemap_keys: set[str] | None = None
    if site.sitemap is not None:
        sitemap_keys = {url_key(url) for url in site.sitemap.urls}
    insights = {}
    for record in site.pages:
        facts = record.facts
        in_sitemap = None
        if sitemap_keys is not None:
            in_sitemap = (
                url_key(record.address) in sitemap_keys or url_key(record.url) in sitemap_keys
            )
        insights[record.address] = PageInsight(
            url=record.address,
            indexability=index[record.address],
            click_depth=graph.click_depth.get(record.address),
            inlinks=graph.inlinks.get(record.address, 0),
            outlinks=graph.outlinks.get(record.address, 0),
            in_sitemap=in_sitemap,
            page_type=facts.page_type_guess.description if facts else "",
            word_count=facts.word_count if facts else 0,
        )

    statuses = [verdict.status for verdict in index.values()]
    canonical_urls = {
        url
        for issue in issues
        if issue.rule_id in _CANONICAL_RULES and issue.is_problem
        for url in issue.affected_urls
    }
    seo_summary = SeoSummary(
        indexable=statuses.count(Indexability.INDEXABLE),
        not_indexable=statuses.count(Indexability.NOT_INDEXABLE),
        conditional=statuses.count(Indexability.CONDITIONAL),
        unknown=statuses.count(Indexability.UNKNOWN),
        noindex=sum(1 for page in data.pages if data.facts(page).noindex),
        canonical_problems=len(canonical_urls),
        duplicate_titles=seo.counts.get("duplicate_titles", 0),
        duplicate_descriptions=seo.counts.get("duplicate_descriptions", 0),
        duplicate_h1=seo.counts.get("duplicate_h1", 0),
        thin_content=_affected(issues, "content.thin"),
        similar_content=seo.counts.get("similar_content", 0),
        orphans=seo.counts.get("orphans", 0),
        broken_internal_links=seo.counts.get("broken_internal_links", 0),
        redirecting_links=seo.counts.get("redirecting_links", 0),
        sitemap_problems=seo.counts.get("sitemap_problems", 0),
        robots_problems=seo.counts.get("robots_problems", 0),
        top_issues=_top(issues, Section.SEO),
    )
    tech_summary = TechnicalSummary(
        status_2xx=technical.counts.get("status_2xx", 0),
        status_3xx=technical.counts.get("status_3xx", 0),
        status_4xx=technical.counts.get("status_4xx", 0),
        status_5xx=technical.counts.get("status_5xx", 0),
        fetch_errors=technical.counts.get("errors", 0),
        redirect_chains=technical.counts.get("redirect_chains", 0),
        https=technical.texts.get("https", ""),
        https_confirmed=technical.flags.get("https_confirmed", False),
        http_to_https=technical.texts.get("http_to_https", ""),
        host_consistency=technical.texts.get("host_consistency", ""),
        mixed_content_pages=_affected(issues, "security.mixed_content"),
        missing_resources=technical.counts.get("missing_resources", 0),
        checked_resources=technical.counts.get("checked_resources", 0),
        top_issues=_top(issues, Section.TECHNICAL),
    )
    log.info(
        "Analiza witryny: %d problemów (%d stron, %d linków) w %.2f s",
        len(issues),
        len(data.pages),
        len(graph.edges),
        time.perf_counter() - started,
    )
    analysed_site = replace(
        site,
        issues=tuple(issues),
        insights=insights,
        link_graph=graph,
        seo=seo_summary,
        technical=tech_summary,
        sitemap_comparison=seo.comparison,
    )
    if categories is None or AuditCategory.UX in categories:
        ux, ux_issues = summarize_site(analysed_site)
        retained = tuple(issue for issue in analysed_site.issues if issue.section is not Section.UX)
        analysed_site = replace(
            analysed_site, ux=ux, issues=tuple(sort_issues(retained + ux_issues))
        )
    return analysed_site
