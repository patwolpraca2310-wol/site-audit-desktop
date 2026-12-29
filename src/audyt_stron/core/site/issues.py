"""Budowanie problemów witryny (``Issue``): zakres, agregacja wyników reguł stron i sortowanie.

Zakres problemu:
* ``PAGE`` – jedna strona,
* ``MULTI_PAGE`` – co najmniej dwie strony,
* ``SITE_WIDE`` – co najmniej 80% przeanalizowanych stron (min. 2) albo konfiguracja całej
  witryny (robots.txt, sitemap, HTTPS, wariant www).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

from audyt_stron.core.audit.models import (
    Evidence,
    Issue,
    IssueScope,
    IssueSource,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.crawl.models import PageRecord
from audyt_stron.core.text import plural_pl

SITE_WIDE_SHARE = 0.8
#: Przyrostek identyfikatora dla informacji reguły, która ma też problemy.
INFO_SUFFIX = ":info"
MAX_EVIDENCE = 1000
EVIDENCE_PER_PAGE = 3
STATUS_RANK = {
    RuleStatus.PASS: 0,
    RuleStatus.UNVERIFIABLE: 0,
    RuleStatus.INFO: 1,
    RuleStatus.WARNING: 2,
    RuleStatus.ERROR: 3,
}


def scope_for(affected: int, total: int) -> IssueScope:
    if affected >= 2 and total >= 2 and affected / total >= SITE_WIDE_SHARE:
        return IssueScope.SITE_WIDE
    return IssueScope.MULTI_PAGE if affected >= 2 else IssueScope.PAGE


def pages_text(count: int) -> str:
    return f"{count} {plural_pl(count, 'strona', 'strony', 'stron')}"


def affected_text(count: int) -> str:
    return f"dotyczy {count} {plural_pl(count, 'strony', 'stron', 'stron')}"


@dataclass(frozen=True)
class IssueSpec:
    """Metadane problemu witryny (odpowiednik ``@rule`` dla analiz międzystronicowych)."""

    rule_id: str
    category: RuleCategory
    subcategory: str
    title: str
    description: str
    recommendation: str
    severity: Severity
    status: RuleStatus
    source: IssueSource
    wcag: tuple[str, ...] = ()
    impact: str = ""


@dataclass
class IssueBuilder:
    """Zbiera dowody problemu i buduje ``Issue`` z unikalną listą adresów."""

    spec: IssueSpec
    evidence: list[Evidence] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    occurrences: int = 0
    _seen: set[str] = field(default_factory=set)

    def add(
        self,
        url: str,
        detail: str,
        snippet: str = "",
        line: int | None = None,
        selector: str = "",
        extra: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.occurrences += 1
        if url not in self._seen:
            self._seen.add(url)
            self.urls.append(url)
        if len(self.evidence) < MAX_EVIDENCE:
            self.evidence.append(Evidence(url, detail, snippet, line, selector, extra))

    def build(
        self,
        total_pages: int,
        *,
        message: str = "",
        scope: IssueScope | None = None,
        status: RuleStatus | None = None,
        severity: Severity | None = None,
    ) -> Issue | None:
        if not self.urls:
            return None
        spec = self.spec
        return Issue(
            rule_id=spec.rule_id,
            category=spec.category,
            subcategory=spec.subcategory,
            title=spec.title,
            description=spec.description,
            severity=severity or spec.severity,
            status=status or spec.status,
            message=message or f"{spec.title}: {affected_text(len(self.urls))}.",
            affected_urls=tuple(self.urls),
            occurrence_count=self.occurrences,
            evidence=tuple(self.evidence),
            recommendation=spec.recommendation,
            scope=scope or scope_for(len(self.urls), total_pages),
            source=spec.source,
            wcag=spec.wcag,
            impact=spec.impact,
        )


def issues_from_pages(pages: Sequence[PageRecord]) -> list[Issue]:
    """Zbiorcze problemy z reguł jednej strony (błędy, ostrzeżenia i informacje, które nie są
    tylko podsumowaniem). Każdy wynik reguły na każdej stronie trafia do dowodów."""
    analysed = [page for page in pages if page.audit is not None]
    total = len(analysed)
    # Osobno problemy (błędy, ostrzeżenia) i informacje tej samej reguły – inaczej np. „brak
    # canonical” (informacja) zawyżałby liczbę stron z problemem canonical.
    builders: dict[tuple[str, bool], IssueBuilder] = {}
    worst: dict[tuple[str, bool], tuple[RuleStatus, Severity]] = {}
    messages: dict[tuple[str, bool], str] = {}
    sources: dict[tuple[str, bool], set[IssueSource]] = {}
    for page in analysed:
        assert page.audit is not None
        url = page.address
        for result in page.audit.results:
            if result.status in (RuleStatus.PASS, RuleStatus.UNVERIFIABLE):
                continue
            if result.status is RuleStatus.INFO and result.summary:
                continue
            key = (result.rule_id, result.is_problem)
            builder = builders.get(key)
            if builder is None:
                spec = IssueSpec(
                    result.rule_id,
                    result.category,
                    result.subcategory,
                    result.title,
                    result.description,
                    result.recommendation,
                    result.severity,
                    result.status,
                    result.source,
                    result.wcag,
                    result.impact,
                )
                builder = builders[key] = IssueBuilder(spec)
                worst[key] = (result.status, result.severity)
                messages[key] = result.message
                sources[key] = set()
            sources[key].add(result.source)
            status, severity = worst[key]
            if STATUS_RANK[result.status] > STATUS_RANK[status]:
                status = result.status
            if result.severity.value > severity.value:
                severity = result.severity
            worst[key] = (status, severity)
            if _impact_rank(result.impact) > _impact_rank(builder.spec.impact):
                builder.spec = replace(builder.spec, impact=result.impact)
            if result.occurrences:
                for occurrence in result.occurrences[:EVIDENCE_PER_PAGE]:
                    detail = result.message
                    if occurrence.note:
                        detail = f"{result.message} – {occurrence.note}"
                    builder.add(
                        url,
                        detail,
                        occurrence.snippet,
                        occurrence.line,
                        occurrence.selector,
                        occurrence.extra,
                    )
                builder.occurrences += max(0, result.count - EVIDENCE_PER_PAGE)
            else:
                builder.add(url, result.message)
    issues = []
    for key, builder in builders.items():
        rule_id, is_problem = key
        status, severity = worst[key]
        if not is_problem and (rule_id, True) in builders:
            # Ta sama reguła ma też problemy – informacje trafiają do osobnej pozycji.
            builder.spec = replace(
                builder.spec,
                rule_id=f"{rule_id}{INFO_SUFFIX}",
                title=f"{builder.spec.title} – informacje",
            )
        count = len(builder.urls)
        message = messages[key] if count == 1 else f"{builder.spec.title}: {affected_text(count)}."
        if len(sources[key]) > 1:  # część stron z przeglądarki, część z HTTP
            builder.spec = replace(builder.spec, source=IssueSource.HTML)
        issue = builder.build(total, message=message, status=status, severity=severity)
        if issue is not None:
            issues.append(issue)
    return issues


def _impact_rank(impact: str) -> int:
    return {"minor": 1, "moderate": 2, "serious": 3, "critical": 4}.get(impact, 0)


def sort_issues(issues: Iterable[Issue]) -> list[Issue]:
    return sorted(
        issues,
        key=lambda issue: (
            -STATUS_RANK[issue.status],
            -issue.severity.value,
            -issue.affected_url_count,
            issue.title,
        ),
    )
