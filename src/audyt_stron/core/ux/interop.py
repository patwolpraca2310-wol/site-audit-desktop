"""Połączenie modeli UX z istniejącym kontraktem wyników i agregacją witryny."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import replace

from audyt_stron.core.audit.models import (
    Evidence,
    Issue,
    IssueScope,
    IssueSource,
    Occurrence,
    PageAudit,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
)
from audyt_stron.core.crawl.models import SiteAudit
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.ux.models import (
    Confidence,
    ManualReview,
    PageUxAudit,
    SiteUxAudit,
    UxCategory,
    UxEvidence,
    UxFinding,
    UxOccurrence,
    UxSource,
)


def _issue_source(source: UxSource) -> IssueSource:
    return {
        UxSource.HTML: IssueSource.HTML,
        UxSource.BROWSER: IssueSource.BROWSER,
        UxSource.CRAWLER: IssueSource.CRAWLER,
        UxSource.AXE: IssueSource.AXE,
        UxSource.LIGHTHOUSE: IssueSource.LIGHTHOUSE,
        UxSource.COMBINED: IssueSource.BROWSER,
    }[source]


def _occurrence(value: UxOccurrence) -> Occurrence:
    return Occurrence(value.snippet, value.line, value.note, value.selector, value.extra)


def to_rule_result(finding: UxFinding) -> RuleResult:
    return RuleResult(
        finding.rule_id,
        RuleCategory.UX,
        finding.title,
        finding.description,
        finding.status,
        finding.severity,
        finding.evidence[0].detail if finding.evidence else finding.title,
        finding.occurrence_count,
        tuple(_occurrence(item) for item in finding.occurrences),
        finding.recommendation,
        {"kategoria UX": finding.category.label},
        finding.subcategory,
        _issue_source(finding.source),
        confidence=finding.confidence.value,
    )


def manual_to_rule(item: ManualReview) -> RuleResult:
    return RuleResult(
        item.rule_id,
        RuleCategory.UX,
        item.title,
        item.description,
        item.status,
        item.severity,
        "Wymaga ręcznej weryfikacji",
        0,
        (),
        item.recommendation,
        {"kategoria UX": item.category.label},
        item.subcategory,
        _issue_source(item.source),
        confidence=item.confidence.value,
    )


def merge_into_audit(audit: PageAudit, ux: PageUxAudit) -> PageAudit:
    retained = tuple(result for result in audit.results if result.category is not RuleCategory.UX)
    results = (
        retained
        + tuple(to_rule_result(item) for item in ux.findings)
        + tuple(manual_to_rule(item) for item in ux.manual_review)
    )
    return replace(audit, results=results, ux=ux)


def _aggregate_group(group: list[UxFinding], total_pages: int) -> UxFinding:
    first = group[0]
    urls = tuple(dict.fromkeys(url for item in group for url in item.affected_urls))
    occurrences = tuple(item for finding in group for item in finding.occurrences)[:500]
    evidence = tuple(item for finding in group for item in finding.evidence)[:500]
    scope = (
        IssueScope.SITE_WIDE
        if total_pages and len(urls) / total_pages >= 0.8
        else (IssueScope.MULTI_PAGE if len(urls) > 1 else IssueScope.PAGE)
    )
    confidence = min(
        (item.confidence for item in group),
        key=lambda value: {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}[value],
    )
    return replace(
        first,
        affected_urls=urls,
        occurrences=occurrences,
        evidence=evidence,
        scope=scope,
        confidence=confidence,
    )


def _to_issue(finding: UxFinding) -> Issue:
    return Issue(
        finding.rule_id,
        RuleCategory.UX,
        finding.subcategory,
        finding.title,
        finding.description,
        finding.severity,
        finding.status,
        finding.evidence[0].detail if finding.evidence else finding.title,
        finding.affected_urls,
        finding.occurrence_count,
        tuple(
            Evidence(item.url, item.detail, item.snippet, item.line, item.selector, item.extra)
            for item in finding.evidence
        ),
        finding.recommendation,
        finding.scope,
        _issue_source(finding.source),
        confidence=finding.confidence.value,
    )


def summarize_site(
    site: SiteAudit, *, selection_note: str = "", duration_s: float = 0.0, tool_error: str = ""
) -> tuple[SiteUxAudit, tuple[Issue, ...]]:
    started = time.perf_counter()
    pages = [page for page in site.analysed if page.audit and page.audit.ux]
    page_ux = [page.audit.ux for page in pages if page.audit and page.audit.ux]
    groups: dict[str, list[UxFinding]] = defaultdict(list)
    for ux in page_ux:
        for finding in ux.findings:
            groups[finding.rule_id].append(finding)
    if site.link_graph is not None:
        for ux in page_ux:
            depth = site.link_graph.click_depth.get(ux.url)
            if depth is None or depth > 3:
                detail = (
                    "Strona nieosiągalna z linków"
                    if depth is None
                    else f"Głębokość kliknięć: {depth}"
                )
                groups["ux.navigation.deep"].append(
                    UxFinding(
                        "ux.navigation.deep",
                        UxCategory.NAVIGATION,
                        "Osiągalność podstron",
                        "Strona jest trudna do osiągnięcia",
                        "Crawler wykrył podstronę poza trzema kliknięciami od strony "
                        "startowej albo bez ścieżki linków.",
                        Severity.MEDIUM,
                        RuleStatus.WARNING,
                        (ux.url,),
                        (),
                        (UxEvidence(ux.url, detail),),
                        "Dodaj sensowne linki wewnętrzne z menu, kategorii lub powiązanej treści.",
                        IssueScope.PAGE,
                        UxSource.CRAWLER,
                        Confidence.HIGH,
                    )
                )

    # Wykrycie błędnych adresów CTA/nawigacji wykorzystuje już gotowe odpowiedzi crawlera.
    statuses = {url_key(page.address): page.status for page in site.pages}
    for ux in page_ux:
        bad = []
        targets = [
            cta.href
            for cta in ux.conversion_facts.ctas
            if cta.href.startswith(("http://", "https://"))
        ]
        targets += list(ux.ux_facts.nav_targets)
        for target in dict.fromkeys(targets):
            status = statuses.get(url_key(target))
            if status is not None and status >= 400:
                bad.append(UxOccurrence("a", selector="a", note=f"{target} → HTTP {status}"))
        if bad:
            evidence = tuple(
                UxEvidence(ux.url, item.note, "a", selector=item.selector) for item in bad
            )
            groups["ux.navigation.broken"].append(
                UxFinding(
                    "ux.navigation.broken",
                    UxCategory.NAVIGATION,
                    "Nawigacja i CTA",
                    "Link akcji lub nawigacji prowadzi do błędu",
                    "Crawler otrzymał odpowiedź HTTP 4xx/5xx dla wykrytego celu.",
                    Severity.HIGH,
                    RuleStatus.ERROR,
                    (ux.url,),
                    tuple(bad),
                    evidence,
                    "Napraw adres docelowy albo usuń niedziałający link.",
                    IssueScope.PAGE,
                    UxSource.CRAWLER,
                    Confidence.HIGH,
                )
            )
    aggregated = tuple(_aggregate_group(group, len(page_ux)) for group in groups.values())
    contact_page_exists = any(ux.ux_facts.page_type == "contact" for ux in page_ux)
    if page_ux and not contact_page_exists:
        aggregated += (
            UxFinding(
                "ux.site.contact_page",
                UxCategory.CONTACT,
                "Kontakt w witrynie",
                "Nie wykryto osobnej strony kontaktowej",
                "Crawler nie rozpoznał podstrony typu kontakt. Nie każda witryna musi ją mieć.",
                Severity.LOW,
                RuleStatus.INFO,
                tuple(ux.url for ux in page_ux),
                (),
                tuple(UxEvidence(ux.url, "Brak rozpoznanej strony kontaktowej") for ux in page_ux),
                "Jeżeli użytkownicy potrzebują kontaktu, rozważ osobną podstronę z pełnymi danymi.",
                IssueScope.SITE_WIDE,
                UxSource.CRAWLER,
                Confidence.MEDIUM,
            ),
        )
    counts = Counter(f.rule_id for ux in page_ux for f in ux.findings if f.is_problem)
    ux_rules = [
        rule
        for rule, _count in counts.most_common()
        if not rule.startswith(("ux.cta", "ux.contact", "ux.form", "ux.ecommerce", "ux.local"))
    ]
    conversion_rules = [
        rule
        for rule, _count in counts.most_common()
        if rule.startswith(("ux.cta", "ux.contact", "ux.form", "ux.ecommerce", "ux.local"))
    ]
    global_issues = tuple(
        f.rule_id for f in aggregated if f.scope is IssueScope.SITE_WIDE and f.is_problem
    )
    single = tuple(f.rule_id for f in aggregated if len(f.affected_urls) == 1 and f.is_problem)
    manual_by_rule: dict[str, ManualReview] = {}
    for ux in page_ux:
        for item in ux.manual_review:
            current = manual_by_rule.get(item.rule_id)
            if current is None:
                manual_by_rule[item.rule_id] = item
            else:
                manual_by_rule[item.rule_id] = replace(
                    current,
                    affected_urls=tuple(dict.fromkeys(current.affected_urls + item.affected_urls)),
                    scope=IssueScope.MULTI_PAGE,
                )
    summary = SiteUxAudit(
        analysed=len(page_ux),
        pages_without_cta=sum(not ux.conversion_facts.ctas for ux in page_ux),
        pages_without_contact=sum(
            not (
                ux.conversion_facts.phone_numbers
                or ux.conversion_facts.emails
                or ux.conversion_facts.forms
                or ux.conversion_facts.has_contact_link
            )
            for ux in page_ux
        ),
        pages_with_forms=sum(bool(ux.conversion_facts.forms) for ux in page_ux),
        pages_with_navigation_issues=sum(
            any(f.category is UxCategory.NAVIGATION and f.is_problem for f in ux.findings)
            for ux in page_ux
        ),
        pages_with_mobile_issues=sum(
            any(f.category is UxCategory.MOBILE and f.is_problem for f in ux.findings)
            for ux in page_ux
        ),
        contact_page_exists=contact_page_exists,
        findings=aggregated,
        manual_review=tuple(manual_by_rule.values()),
        top_ux_issues=tuple(ux_rules[:5]),
        top_conversion_issues=tuple(conversion_rules[:5]),
        global_issues=global_issues,
        single_page_issues=single,
        measured_pages=sum(ux.browser is not None for ux in page_ux),
        selection_note=selection_note,
        duration_s=duration_s + time.perf_counter() - started,
        tool_error=tool_error,
        by_page=tuple((ux.url, sum(f.is_problem for f in ux.findings)) for ux in page_ux),
    )
    return summary, tuple(_to_issue(finding) for finding in aggregated)
