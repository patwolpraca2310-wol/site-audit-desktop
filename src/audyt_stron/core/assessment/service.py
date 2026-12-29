"""Spójna fasada Etapów 11–13 wykonywanych wyłącznie na zebranych danych."""

from __future__ import annotations

import time
from dataclasses import replace

from audyt_stron.core.assessment.models import AssessmentBundle
from audyt_stron.core.assessment.priorities import prioritize_page, prioritize_site
from audyt_stron.core.assessment.scoring import score_page, score_site
from audyt_stron.core.assessment.summary import summarize_page, summarize_site
from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.crawl.models import PageRecord, SiteAudit


def assess_page(audit: PageAudit) -> AssessmentBundle:
    started = time.perf_counter()
    score = score_page(audit)
    priorities = prioritize_page(audit)
    summary = summarize_page(audit, score, priorities)
    return AssessmentBundle(score, priorities, summary, (time.perf_counter() - started) * 1000.0)


def assess_site(site: SiteAudit) -> AssessmentBundle:
    started = time.perf_counter()
    score = score_site(site)
    priorities = prioritize_site(site)
    summary = summarize_site(site, score, priorities)
    return AssessmentBundle(score, priorities, summary, (time.perf_counter() - started) * 1000.0)


def with_page_assessment(audit: PageAudit) -> PageAudit:
    return replace(audit, assessment=assess_page(audit))


def with_site_assessment(site: SiteAudit) -> SiteAudit:
    pages: list[PageRecord] = []
    for page in site.pages:
        pages.append(
            replace(page, audit=with_page_assessment(page.audit))
            if page.audit is not None
            else page
        )
    updated = replace(site, pages=tuple(pages))
    return replace(updated, assessment=assess_site(updated))
