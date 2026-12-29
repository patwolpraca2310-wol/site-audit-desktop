"""Silnik audytu: uruchamia zestaw reguł na dokumencie HTML.

Ten sam silnik obsługuje kod HTML, stronę pobraną z adresu URL i każdą podstronę crawlera.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Collection, Sequence
from datetime import datetime

from audyt_stron.core.audit.models import (
    DocumentStats,
    FetchSummary,
    IssueSource,
    PageAudit,
    RuleResult,
    RuleStatus,
)
from audyt_stron.core.audit.rules import RULES, Outcome, Rule, RuleContext
from audyt_stron.core.html import HtmlDocument, parse_html
from audyt_stron.core.models import AuditCategory, AuditKind
from audyt_stron.core.ux.analysis import analyze_page as analyze_ux
from audyt_stron.core.ux.interop import merge_into_audit as merge_ux

log = logging.getLogger(__name__)


class AuditEngine:
    def __init__(self, rules: Sequence[Rule] | None = None) -> None:
        self._rules = tuple(RULES if rules is None else rules)

    @property
    def rules(self) -> tuple[Rule, ...]:
        return self._rules

    def analyze_html(
        self,
        html: str,
        *,
        source: str,
        kind: AuditKind = AuditKind.HTML,
        base_url: str | None = None,
        categories: Collection[AuditCategory] | None = None,
    ) -> PageAudit:
        return self.analyze(
            parse_html(html, base_url),
            source=source,
            kind=kind,
            context=RuleContext(base_url=base_url),
            categories=categories,
        )

    def analyze(
        self,
        document: HtmlDocument,
        *,
        source: str,
        kind: AuditKind,
        context: RuleContext | None = None,
        categories: Collection[AuditCategory] | None = None,
        fetch: FetchSummary | None = None,
        notes: Sequence[str] = (),
    ) -> PageAudit:
        started_at = datetime.now()
        started = time.perf_counter()
        context = context or RuleContext(base_url=document.base_url)
        results = []
        for rule in self._rules:
            area = rule.category.area
            if categories is not None and area is not None and area not in categories:
                continue
            outcome = self._run(rule, document, context)
            if outcome is not None:
                results.append(self._to_result(rule, outcome, rendered=context.rendered))
        stats = DocumentStats(
            characters=document.source_length,
            elements=len(document.elements),
            text_characters=len(document.visible_text()),
            truncated=document.truncated,
            element_limit_reached=document.element_limit_reached,
        )
        audit = PageAudit(
            source=source,
            kind=kind,
            results=tuple(results),
            stats=stats,
            started_at=started_at,
            duration_s=time.perf_counter() - started,
            fetch=fetch,
            notes=tuple(notes),
        )
        if categories is None or AuditCategory.UX in categories:
            audit = merge_ux(audit, analyze_ux(document, source))
        return audit

    @staticmethod
    def _run(rule: Rule, document: HtmlDocument, context: RuleContext) -> Outcome | None:
        try:
            return rule.check(document, context)
        except Exception:  # błąd jednej reguły nie może przerwać całego audytu
            log.exception("Reguła %s zakończyła się błędem", rule.rule_id)
            return Outcome(
                RuleStatus.UNVERIFIABLE,
                "Reguły nie udało się wykonać (błąd wewnętrzny – szczegóły w dzienniku).",
            )

    @staticmethod
    def _to_result(rule: Rule, outcome: Outcome, *, rendered: bool = False) -> RuleResult:
        # Reguły HTML na stronie wyrenderowanej w przeglądarce opisują DOM po JavaScript.
        source = (
            IssueSource.BROWSER if rendered and rule.source is IssueSource.HTML else rule.source
        )
        return RuleResult(
            rule_id=rule.rule_id,
            category=rule.category,
            title=rule.title,
            description=rule.description,
            status=outcome.status,
            severity=outcome.severity or rule.severity,
            message=outcome.message,
            count=outcome.count if outcome.count is not None else len(outcome.occurrences),
            occurrences=outcome.occurrences,
            recommendation=rule.recommendation,
            details=dict(outcome.details),
            subcategory=rule.subcategory,
            source=source,
            summary=rule.summary,
        )
