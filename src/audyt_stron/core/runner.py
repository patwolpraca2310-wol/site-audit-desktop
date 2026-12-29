"""Wykonanie zlecenia audytu (HTML, URL albo cała witryna) – bez zależności od Qt.

Interfejs uruchamia ``run_audit`` w wątku roboczym; ta sama funkcja służy testom.

Po analizie HTML (tryb URL i witryna) następuje faza pomiarów Etapów 8–10: Lighthouse
(Mobile/Desktop), opcjonalnie PageSpeed Insights, axe-core i geometria UX renderowanej strony –
tylko dla zaznaczonych obszarów i w limitach z ``AuditOptions``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from audyt_stron.core.assessment.service import with_page_assessment, with_site_assessment
from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.audit.service import AuditService
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.crawl.crawler import Crawler
from audyt_stron.core.crawl.models import CrawlProgress, SiteAudit
from audyt_stron.core.lab.cache import LabCache
from audyt_stron.core.lab.phase import make_render_hook, run_page_lab, run_site_lab
from audyt_stron.core.models import (
    AuditCategory,
    AuditKind,
    AuditOptions,
    AuditRequest,
)
from audyt_stron.core.net.browser_fetcher import BrowserFetcher

log = logging.getLogger(__name__)

AuditOutcome = PageAudit | SiteAudit
ServiceFactory = Callable[[AuditOptions], AuditService]


def run_audit(
    request: AuditRequest,
    *,
    cancel: CancelToken | None = None,
    on_progress: Callable[[CrawlProgress], None] | None = None,
    service_factory: ServiceFactory = AuditService.create,
    lab_factories: Mapping[str, Any] | None = None,
) -> AuditOutcome:
    """Wykonuje zlecenie. Błędy pobierania zgłasza jako ``FetchError``, anulowanie jako
    ``AuditCancelled`` – oba z komunikatem gotowym do pokazania użytkownikowi.

    ``lab_factories`` (testy) podmienia narzędzia fazy pomiarów: ``lighthouse_factory``,
    ``browser_factory``, ``pagespeed_factory``, ``tools``.
    """
    cancel = cancel or CancelToken()
    service = service_factory(request.options)
    if request.kind is AuditKind.HTML:
        return with_page_assessment(
            service.audit_html(
                request.target,
                source_name=request.source_name or "Wklejony kod HTML",
                categories=request.categories,
            )
        )
    options = request.options
    categories = request.categories
    cache = LabCache()  # pamięć podręczna tylko dla tego audytu
    performance = AuditCategory.PERFORMANCE in categories and options.lighthouse_enabled
    accessibility = AuditCategory.ACCESSIBILITY in categories and options.run_axe
    ux = AuditCategory.UX in categories and (options.always_render or performance or accessibility)
    browser = getattr(service, "browser", None)
    if (performance or accessibility or ux) and isinstance(browser, BrowserFetcher):
        # Strona renderowana przez BrowserFetcher (JavaScript) od razu przechodzi axe-core
        # i pomiar zasobów – faza pomiarów nie renderuje jej drugi raz.
        limit = (
            1
            if request.kind is AuditKind.URL
            else max(options.a11y_max_pages, options.ux_max_pages)
        )
        browser.render_hook = make_render_hook(
            cache, accessibility=accessibility, performance=performance, ux=ux, limit=limit
        )
    factories = dict(lab_factories or {})
    if request.kind is AuditKind.URL:
        audit = service.audit_url(request.target, categories=categories, cancel=cancel)
        url = audit.fetch.final_url if audit.fetch else request.target
        return with_page_assessment(
            run_page_lab(
                audit,
                url,
                options,
                categories,
                cache=cache,
                cancel=cancel,
                on_progress=on_progress,
                **factories,
            )
        )
    crawler = Crawler(
        service,
        options,
        categories=categories,
        on_progress=on_progress,
        cancel=cancel,
    )
    site = crawler.run(request.target)
    return with_site_assessment(
        run_site_lab(
            site,
            options,
            categories,
            cache=cache,
            cancel=cancel,
            on_progress=on_progress,
            **factories,
        )
    )
