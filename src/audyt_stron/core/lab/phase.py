"""Faza kosztownych pomiarów (Etapy 8–10) po analizie HTML: axe-core, geometria UX i zasoby w
przeglądarce, lokalny Lighthouse (Mobile/Desktop) i opcjonalnie PageSpeed Insights.

Kolejność: zapytania PageSpeed ruszają w tle (sieć, do 2 naraz), potem jedna sesja przeglądarki
renderuje kolejne strony (axe-core + UX + pomiar zasobów na tym samym renderowaniu), a na końcu
jedna instancja Chromium obsługuje wszystkie pomiary Lighthouse. Wyniki trafiają do pamięci
podręcznej audytu – ten sam adres (albo adres przekierowujący do już zmierzonej strony) nie
jest mierzony drugi raz. Błąd jednego pomiaru nie przerywa pozostałych; anulowanie zamyka
przeglądarki i procesy Node.js i zwraca wyniki częściowe (``LabResults.cancelled``).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from audyt_stron.core.a11y.axe import axe_available, failed_result, run_axe
from audyt_stron.core.a11y.findings import merge_into_audit as merge_accessibility
from audyt_stron.core.a11y.models import AccessibilityResult
from audyt_stron.core.a11y.summary import summarize as summarize_accessibility
from audyt_stron.core.audit.models import IssueSource, PageAudit, RuleCategory
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.crawl.models import CrawlProgress, LabProgress, PageRecord, SiteAudit
from audyt_stron.core.crawl.scope import ScopePolicy
from audyt_stron.core.lab.cache import LabCache, RenderedData
from audyt_stron.core.lab.probe import collect_snapshot
from audyt_stron.core.lab.selection import select_pages
from audyt_stron.core.models import AuditCategory, AuditOptions
from audyt_stron.core.net.browser_fetcher import BrowserFetcher, RenderHook
from audyt_stron.core.net.models import FetchError, FetchOptions, FetchResult
from audyt_stron.core.net.security import NetworkPolicy
from audyt_stron.core.perf.lighthouse import LighthouseRunner
from audyt_stron.core.perf.models import (
    BrowserSnapshot,
    FormFactor,
    LabRun,
    PagePerformance,
    PageSelection,
    PageSpeedResult,
)
from audyt_stron.core.perf.pagespeed import PageSpeedClient
from audyt_stron.core.perf.summary import merge_into_audit as merge_performance
from audyt_stron.core.perf.summary import summarize as summarize_performance
from audyt_stron.core.perf.tools import LighthouseTools
from audyt_stron.core.site.analysis import analyze_site
from audyt_stron.core.site.issues import sort_issues
from audyt_stron.core.ux.browser import collect_browser_ux, merge_browser
from audyt_stron.core.ux.interop import merge_into_audit as merge_ux
from audyt_stron.core.ux.interop import summarize_site as summarize_ux
from audyt_stron.core.ux.models import BrowserUxFacts

log = logging.getLogger(__name__)

PAGESPEED_WORKERS = 2
LAB_PHASE = "Pomiary wydajności, dostępności i UX"


class LabRunner(Protocol):
    def __enter__(self) -> LabRunner: ...

    def __exit__(self, *exc: object) -> None: ...

    def run(
        self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None
    ) -> LabRun: ...


class PageSpeedRunner(Protocol):
    def run(
        self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None
    ) -> PageSpeedResult: ...


class BrowserSessionRunner(Protocol):
    def __enter__(self) -> BrowserSessionRunner: ...

    def __exit__(self, *exc: object) -> None: ...

    def render(
        self,
        url: str,
        cancel: CancelToken | None = None,
        *,
        hook: RenderHook | None = None,
    ) -> FetchResult: ...


class BrowserRunner(Protocol):
    def session(self) -> BrowserSessionRunner: ...


LighthouseFactory = Callable[[LighthouseTools, AuditOptions, NetworkPolicy], LabRunner]
BrowserFactory = Callable[[FetchOptions], BrowserRunner]
PageSpeedFactory = Callable[[AuditOptions], PageSpeedRunner]


def _default_lighthouse(
    tools: LighthouseTools, options: AuditOptions, policy: NetworkPolicy
) -> LabRunner:
    return LighthouseRunner(tools, policy=policy, timeout_s=float(options.lighthouse_timeout_s))


def _default_pagespeed(options: AuditOptions) -> PageSpeedRunner:
    return PageSpeedClient(options.pagespeed_api_key)


@dataclass(frozen=True)
class LabTarget:
    url: str
    reason: str = ""
    performance: bool = False
    accessibility: bool = False
    ux: bool = False


@dataclass
class LabResults:
    performance: dict[str, PagePerformance] = field(default_factory=dict)
    accessibility: dict[str, AccessibilityResult] = field(default_factory=dict)
    ux: dict[str, BrowserUxFacts] = field(default_factory=dict)
    lighthouse_error: str = ""
    browser_error: str = ""
    tools: str = ""
    pagespeed_note: str = ""
    cancelled: bool = False
    timings: dict[str, float] = field(default_factory=dict)
    duration_s: float = 0.0


def modes_for(options: AuditOptions) -> tuple[FormFactor, ...]:
    modes = []
    if options.perf_mobile:
        modes.append(FormFactor.MOBILE)
    if options.perf_desktop:
        modes.append(FormFactor.DESKTOP)
    return tuple(modes)


def make_render_hook(
    cache: LabCache, *, accessibility: bool, performance: bool, ux: bool = False, limit: int
) -> RenderHook:
    """Analiza stron renderowanych już przez BrowserFetcher (crawler, tryb URL) – wynik trafia
    do pamięci podręcznej, więc faza pomiarów nie renderuje ich drugi raz. axe-core działa
    najwyżej dla ``limit`` stron (tyle, ile i tak zostałoby zbadanych)."""
    lock = threading.Lock()
    counter = {"axe": 0}

    def hook(page: Any, url: str, cancel: CancelToken | None) -> None:
        run_accessibility = False
        if accessibility and axe_available():
            with lock:
                if counter["axe"] < limit:
                    counter["axe"] += 1
                    run_accessibility = True
        result = run_axe(page, url, cancel) if run_accessibility else None
        snapshot = collect_snapshot(page, url) if performance else None
        ux_result = collect_browser_ux(page, url) if ux else None
        cache.put_rendered([url], accessibility=result, snapshot=snapshot, ux=ux_result)

    return hook


class LabPhase:
    def __init__(
        self,
        options: AuditOptions,
        *,
        cache: LabCache | None = None,
        cancel: CancelToken | None = None,
        on_progress: Callable[[LabProgress], None] | None = None,
        policy: NetworkPolicy | None = None,
        tools: LighthouseTools | None = None,
        lighthouse_factory: LighthouseFactory = _default_lighthouse,
        browser_factory: BrowserFactory = BrowserFetcher,
        pagespeed_factory: PageSpeedFactory = _default_pagespeed,
    ) -> None:
        self.options = options
        self.cache = cache or LabCache()
        self.cancel = cancel or CancelToken()
        self.on_progress = on_progress
        self.policy = policy or NetworkPolicy.from_environment()
        self.tools = tools
        self.lighthouse_factory = lighthouse_factory
        self.browser_factory = browser_factory
        self.pagespeed_factory = pagespeed_factory
        self.modes = modes_for(options)
        self._lock = threading.Lock()
        self._done = 0
        self._total = 0
        self._errors = 0
        self._started = 0.0
        self._pagespeed_time = 0.0

    # --- postęp ------------------------------------------------------------------------------

    def _report(
        self, stage: str, url: str, mode: str = "", *, finished: bool = False, failed: bool = False
    ) -> None:
        with self._lock:
            if finished:
                self._done += 1
            if failed:
                self._errors += 1
            progress = LabProgress(
                stage=stage,
                url=url,
                mode=mode,
                done=self._done,
                total=self._total,
                errors=self._errors,
                elapsed_s=time.monotonic() - self._started,
            )
            if self.on_progress is not None:
                self.on_progress(progress)

    # --- przebieg ----------------------------------------------------------------------------

    def run(self, targets: Sequence[LabTarget]) -> LabResults:
        self._started = time.monotonic()
        results = LabResults()
        perf_targets = [t for t in targets if t.performance] if self.modes else []
        browser_targets = [t for t in targets if t.accessibility or t.performance or t.ux]
        psi_jobs = (
            [(t, mode) for t in perf_targets for mode in self.modes]
            if self.options.use_pagespeed
            else []
        )
        self._total = len(browser_targets) + len(perf_targets) * len(self.modes) + len(psi_jobs)
        log.info(
            "Faza pomiarów: %d stron (Lighthouse: %d × %s, axe/przeglądarka: %d, PageSpeed: %d)",
            len(targets),
            len(perf_targets),
            "/".join(mode.label for mode in self.modes) or "–",
            len(browser_targets),
            len(psi_jobs),
        )
        rendered: dict[str, RenderedData] = {}
        lab: dict[tuple[str, FormFactor], LabRun] = {}
        pagespeed: dict[tuple[str, FormFactor], PageSpeedResult] = {}
        executor: ThreadPoolExecutor | None = None
        futures: list[tuple[LabTarget, FormFactor, Future[PageSpeedResult]]] = []
        try:
            if psi_jobs:
                client = self.pagespeed_factory(self.options)
                executor = ThreadPoolExecutor(PAGESPEED_WORKERS, thread_name_prefix="pagespeed")
                for target, mode in psi_jobs:
                    futures.append(
                        (target, mode, executor.submit(self._pagespeed, client, target, mode))
                    )
            if browser_targets:
                self._browser_pass(browser_targets, rendered, results)
            if perf_targets:
                self._lighthouse_pass(perf_targets, lab, results)
            for target, mode, future in futures:
                pagespeed[(target.url, mode)] = self._wait_future(future, target, mode)
        except AuditCancelled:
            results.cancelled = True
            log.info("Faza pomiarów anulowana")
        finally:
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)
        if psi_jobs:
            results.pagespeed_note = self._pagespeed_note(list(pagespeed.values()))
            if self._pagespeed_time:
                results.timings["PageSpeed Insights"] = self._pagespeed_time
        elif self.options.use_pagespeed:
            results.pagespeed_note = "PageSpeed Insights: brak stron do pomiaru."
        else:
            results.pagespeed_note = "PageSpeed Insights wyłączony w ustawieniach audytu."
        for target in targets:
            data = rendered.get(target.url) or RenderedData()
            if target.accessibility and data.accessibility is not None:
                results.accessibility[target.url] = data.accessibility
            if target.ux and data.ux is not None:
                results.ux[target.url] = data.ux
            if target.performance and self.modes:
                results.performance[target.url] = PagePerformance(
                    url=target.url,
                    lab={m: lab[(target.url, m)] for m in self.modes if (target.url, m) in lab},
                    pagespeed={
                        m: pagespeed[(target.url, m)]
                        for m in self.modes
                        if (target.url, m) in pagespeed
                    },
                    browser=data.snapshot,
                    tool_error=results.lighthouse_error,
                    selected_by=target.reason,
                    modes=self.modes,
                )
        results.duration_s = time.monotonic() - self._started
        log.info(
            "Koniec fazy pomiarów: %.1f s (%s)%s",
            results.duration_s,
            ", ".join(f"{k}: {v:.1f} s" for k, v in results.timings.items()) or "–",
            " – anulowano" if results.cancelled else "",
        )
        return results

    # --- przeglądarka: axe-core i pomiar zasobów ---------------------------------------------

    def _browser_pass(
        self,
        targets: Sequence[LabTarget],
        rendered: dict[str, RenderedData],
        results: LabResults,
    ) -> None:
        started = time.monotonic()
        pending = []
        for target in targets:
            cached = self.cache.get_rendered(target.url) or RenderedData()
            need_axe = target.accessibility and cached.accessibility is None
            need_snapshot = target.performance and cached.snapshot is None
            need_ux = target.ux and cached.ux is None
            if need_axe or need_snapshot or need_ux:
                pending.append((target, cached, need_axe, need_snapshot, need_ux))
            else:
                rendered[target.url] = cached
                self._report("Przeglądarka (z pamięci audytu)", target.url, finished=True)
        if not pending:
            return
        wants_axe = any(need_axe for _t, _c, need_axe, _s, _u in pending)
        if wants_axe and not axe_available():
            results.browser_error = "Brak pliku axe-core w zasobach aplikacji."
        fetch_options = FetchOptions(timeout_s=float(self.options.timeout_s), policy=self.policy)
        fetcher = self.browser_factory(fetch_options)
        axe_time = 0.0
        try:
            with fetcher.session() as session:
                for target, cached, need_axe, need_snapshot, need_ux in pending:
                    stage = (
                        "axe-core"
                        if need_axe
                        else "Przeglądarka (UX)"
                        if need_ux
                        else "Przeglądarka (zasoby)"
                    )
                    self._report(stage, target.url)
                    outcome: dict[str, Any] = {}

                    def hook(
                        page: Any,
                        url: str,
                        cancel: CancelToken | None,
                        need_axe: bool = need_axe,
                        need_snapshot: bool = need_snapshot,
                        need_ux: bool = need_ux,
                        outcome: dict[str, Any] = outcome,
                    ) -> None:
                        if need_axe and not results.browser_error:
                            outcome["axe"] = run_axe(page, url, cancel)
                        if need_snapshot:
                            outcome["snapshot"] = collect_snapshot(page, url)
                        if need_ux:
                            outcome["ux"] = collect_browser_ux(page, url)

                    failed = False
                    try:
                        fetched = session.render(target.url, self.cancel, hook=hook)
                        final_urls = [target.url, fetched.final_url]
                    except FetchError as error:
                        failed = True
                        final_urls = [target.url]
                        if need_axe:
                            outcome["axe"] = failed_result(target.url, error.message)
                    accessibility = outcome.get("axe")
                    if need_axe and accessibility is None:
                        accessibility = failed_result(
                            target.url, results.browser_error or "axe-core nie zwrócił wyniku."
                        )
                    snapshot: BrowserSnapshot | None = outcome.get("snapshot")
                    ux_result: BrowserUxFacts | None = outcome.get("ux")
                    if isinstance(accessibility, AccessibilityResult):
                        axe_time += accessibility.duration_s
                        failed = failed or not accessibility.ok
                    self.cache.put_rendered(
                        final_urls, accessibility=accessibility, snapshot=snapshot, ux=ux_result
                    )
                    rendered[target.url] = RenderedData(
                        accessibility=accessibility or cached.accessibility,
                        snapshot=snapshot or cached.snapshot,
                        ux=ux_result or cached.ux,
                    )
                    self._report(stage, target.url, finished=True, failed=failed)
        except FetchError as error:  # brak Playwright/Chromium – błąd konfiguracji, nie ukrywany
            log.warning("Faza pomiarów: przeglądarka niedostępna – %s", error.message)
            results.browser_error = error.message
            for target, cached, need_axe, _need_snapshot, _need_ux in pending:
                if target.url in rendered:
                    continue
                accessibility = failed_result(target.url, error.message) if need_axe else None
                rendered[target.url] = RenderedData(
                    accessibility=accessibility or cached.accessibility,
                    snapshot=cached.snapshot,
                    ux=cached.ux,
                )
                self._report("Przeglądarka", target.url, finished=True, failed=True)
        finally:
            results.timings["przeglądarka"] = time.monotonic() - started
            if axe_time:
                results.timings["axe-core"] = axe_time

    # --- Lighthouse ----------------------------------------------------------------------------

    def _lighthouse_pass(
        self,
        targets: Sequence[LabTarget],
        lab: dict[tuple[str, FormFactor], LabRun],
        results: LabResults,
    ) -> None:
        tools = self.tools or LighthouseTools.detect()
        results.tools = tools.description
        if not tools.available:
            results.lighthouse_error = tools.description
            log.warning("Lighthouse niedostępny: %s", "; ".join(tools.problems))
            for target in targets:
                for mode in self.modes:
                    self._report("Lighthouse", target.url, mode.label, finished=True, failed=True)
            return
        with self.lighthouse_factory(tools, self.options, self.policy) as runner:
            for target in targets:
                for mode in self.modes:
                    cached = self.cache.get_lab(target.url, mode)
                    if cached is not None:
                        lab[(target.url, mode)] = cached
                        self._report(
                            "Lighthouse (z pamięci audytu)", target.url, mode.label, finished=True
                        )
                        continue
                    self._report("Lighthouse", target.url, mode.label)
                    started = time.monotonic()
                    run = runner.run(target.url, mode, self.cancel)
                    key = f"Lighthouse {mode.label}"
                    results.timings[key] = results.timings.get(key, 0.0) + (
                        time.monotonic() - started
                    )
                    lab[(target.url, mode)] = run
                    self.cache.put_lab([target.url, run.final_url], mode, run)
                    self._report(
                        "Lighthouse", target.url, mode.label, finished=True, failed=not run.ok
                    )

    # --- PageSpeed Insights -------------------------------------------------------------------

    def _pagespeed(
        self, client: PageSpeedRunner, target: LabTarget, mode: FormFactor
    ) -> PageSpeedResult:
        cached = self.cache.get_pagespeed(target.url, mode)
        if cached is not None:
            self._report(
                "PageSpeed Insights (z pamięci audytu)", target.url, mode.label, finished=True
            )
            return cached
        started = time.monotonic()
        result = client.run(target.url, mode, self.cancel)
        with self._lock:
            self._pagespeed_time += time.monotonic() - started
        self.cache.put_pagespeed([target.url], mode, result)
        self._report(
            "PageSpeed Insights", target.url, mode.label, finished=True, failed=bool(result.error)
        )
        return result

    def _wait_future(
        self, future: Future[PageSpeedResult], target: LabTarget, mode: FormFactor
    ) -> PageSpeedResult:
        while True:
            if self.cancel.cancelled:
                raise AuditCancelled()
            try:
                return future.result(timeout=0.2)
            except TimeoutError:
                continue
            except AuditCancelled:
                raise
            except Exception as error:  # błąd wątku PageSpeed nie przerywa audytu
                log.warning("PageSpeed Insights: nieoczekiwany błąd", exc_info=error)
                return PageSpeedResult(
                    target.url,
                    mode,
                    error=f"Nieoczekiwany błąd PageSpeed Insights ({type(error).__name__}).",
                )

    @staticmethod
    def _pagespeed_note(results: Sequence[PageSpeedResult]) -> str:
        if not results:
            return "PageSpeed Insights: brak wyników."
        ok = [r for r in results if r.ok]
        skipped = [r for r in results if r.skipped]
        errors = [r.error for r in results if r.error]
        field = sum(1 for r in ok if r.field is not None)
        parts = [f"PageSpeed Insights: pomiary {len(ok)} z {len(results)}"]
        if ok:
            parts.append(f"dane rzeczywistych użytkowników: {field}")
        if skipped:
            parts.append(f"pominięte: {len(skipped)} ({skipped[0].skipped})")
        if errors:
            parts.append(f"błędy: {len(errors)} ({errors[0]})")
        return "; ".join(parts) + "."


# --- zastosowanie wyników ----------------------------------------------------------------------


def apply_to_audit(audit: PageAudit, results: LabResults, url: str) -> PageAudit:
    performance = results.performance.get(url)
    if performance is not None:
        audit = merge_performance(audit, performance)
    accessibility = results.accessibility.get(url)
    if accessibility is not None:
        audit = merge_accessibility(audit, accessibility)
    browser_ux = results.ux.get(url)
    if browser_ux is not None and audit.ux is not None:
        has_touch_result = any(
            result.source in (IssueSource.AXE, IssueSource.LIGHTHOUSE)
            and any(key in result.rule_id for key in ("target-size", "tap-targets"))
            for result in audit.results
        )
        audit = merge_ux(
            audit,
            merge_browser(audit.ux, browser_ux, suppress_touch_targets=has_touch_result),
        )
    return audit


def run_page_lab(
    audit: PageAudit,
    url: str,
    options: AuditOptions,
    categories: Collection[AuditCategory],
    *,
    cache: LabCache,
    cancel: CancelToken,
    on_progress: Callable[[CrawlProgress], None] | None = None,
    **factories: Any,
) -> PageAudit:
    """Pomiary jednej strony (tryb URL). Anulowanie zgłasza ``AuditCancelled``."""
    performance = AuditCategory.PERFORMANCE in categories and options.lighthouse_enabled
    accessibility = AuditCategory.ACCESSIBILITY in categories and options.run_axe
    ux = AuditCategory.UX in categories and (options.always_render or performance or accessibility)
    if not (performance or accessibility or ux):
        return audit
    started = time.monotonic()

    def report(lab: LabProgress) -> None:
        if on_progress is not None:
            on_progress(
                CrawlProgress(
                    current_url=lab.url,
                    discovered=1,
                    queued=0,
                    analysed=1,
                    errors=0,
                    skipped=0,
                    depth=0,
                    max_pages=1,
                    elapsed_s=time.monotonic() - started,
                    phase=LAB_PHASE,
                    lab=lab,
                )
            )

    phase = LabPhase(options, cache=cache, cancel=cancel, on_progress=report, **factories)
    target = LabTarget(url, "badany adres", performance, accessibility, ux)
    results = phase.run([target])
    if results.cancelled:
        raise AuditCancelled()
    return replace(
        apply_to_audit(audit, results, url), duration_s=audit.duration_s + results.duration_s
    )


def _targets(
    site: SiteAudit,
    options: AuditOptions,
    performance: bool,
    accessibility: bool,
    ux: bool,
    cache: LabCache,
) -> tuple[list[LabTarget], str, str, str, PageSelection | None]:
    perf_selection = select_pages(site, options.lighthouse_max_pages) if performance else None
    rendered = [
        page.address
        for page in site.analysed
        if (data := cache.get_rendered(page.address)) is not None and data.accessibility
    ]
    a11y_selection = (
        select_pages(site, options.a11y_max_pages, preferred=rendered) if accessibility else None
    )
    # Gdy Lighthouse albo axe i tak wybierają strony, geometria UX korzysta dokładnie z tego
    # samego renderowania. Osobny wybór jest potrzebny tylko dla audytu wyłącznie UX.
    ux_selection = (
        select_pages(site, options.ux_max_pages, preferred=rendered)
        if ux and not (performance or accessibility)
        else None
    )
    order: dict[str, LabTarget] = {}
    for selection, key in (
        (perf_selection, "performance"),
        (a11y_selection, "accessibility"),
        (ux_selection, "ux"),
    ):
        if selection is None:
            continue
        for url, reason in selection.selected:
            current = order.get(url) or LabTarget(url, reason)
            order[url] = replace(
                current,
                performance=current.performance or key == "performance",
                accessibility=current.accessibility or key == "accessibility",
                ux=current.ux or key == "ux",
            )
    if ux:
        order = {url: replace(target, ux=True) for url, target in order.items()}
    return (
        list(order.values()),
        perf_selection.note if perf_selection else "",
        a11y_selection.note if a11y_selection else "",
        ux_selection.note
        if ux_selection
        else "Geometria UX wykorzystała strony wybrane do wspólnego renderowania.",
        perf_selection,
    )


def run_site_lab(
    site: SiteAudit,
    options: AuditOptions,
    categories: Collection[AuditCategory],
    *,
    cache: LabCache,
    cancel: CancelToken,
    on_progress: Callable[[CrawlProgress], None] | None = None,
    **factories: Any,
) -> SiteAudit:
    """Pomiary wybranych podstron witryny i ponowna agregacja problemów. Anulowanie zwraca
    wynik częściowy (``SiteAudit.cancelled``)."""
    performance = AuditCategory.PERFORMANCE in categories and options.lighthouse_enabled
    accessibility = AuditCategory.ACCESSIBILITY in categories and options.run_axe
    ux_enabled = AuditCategory.UX in categories
    ux_browser = ux_enabled and (options.always_render or performance or accessibility)
    if not (performance or accessibility or ux_browser) or not site.analysed or cancel.cancelled:
        return site
    started = time.monotonic()
    targets, _perf_note, a11y_note, ux_note, perf_selection = _targets(
        site, options, performance, accessibility, ux_browser, cache
    )

    def report(lab: LabProgress) -> None:
        if on_progress is not None:
            on_progress(
                CrawlProgress(
                    current_url=lab.url,
                    discovered=site.discovered,
                    queued=0,
                    analysed=len(site.pages),
                    errors=sum(1 for page in site.pages if not page.ok),
                    skipped=len(site.skipped),
                    depth=0,
                    max_pages=options.max_pages,
                    elapsed_s=site.duration_s + time.monotonic() - started,
                    phase=LAB_PHASE,
                    lab=lab,
                )
            )

    phase = LabPhase(options, cache=cache, cancel=cancel, on_progress=report, **factories)
    results = phase.run(targets)
    pages: list[PageRecord] = []
    for record in site.pages:
        if record.audit is not None:
            record = replace(record, audit=apply_to_audit(record.audit, results, record.address))
        pages.append(record)
    updated = replace(site, pages=tuple(pages))
    scope = ScopePolicy.from_url(site.final_start_url, options.scope)
    analysed = analyze_site(updated, categories=categories, scope=scope)
    notes = list(site.notes)
    if results.cancelled:
        notes.append("Pomiary wydajności i dostępności przerwano – wyniki częściowe.")
    site_performance = None
    if performance:
        ordered = [results.performance[t.url] for t in targets if t.url in results.performance]
        site_performance = summarize_performance(
            ordered,
            phase.modes,
            selection=perf_selection,
            issues=analysed.issues,
            tools=results.tools,
            tool_error=results.lighthouse_error,
            pagespeed_note=results.pagespeed_note,
            duration_s=results.timings.get("Lighthouse Mobile", 0.0)
            + results.timings.get("Lighthouse Desktop", 0.0),
        )
    site_accessibility = None
    if accessibility:
        site_accessibility = summarize_accessibility(
            results.accessibility,
            analysed.issues,
            selection_note=a11y_note,
            tool_error=results.browser_error,
            duration_s=results.timings.get("axe-core", 0.0),
        )
    site_ux = analysed.ux
    if ux_enabled:
        site_ux, ux_issues = summarize_ux(
            analysed,
            selection_note=ux_note,
            duration_s=results.timings.get("przeglądarka", 0.0),
            tool_error=results.browser_error,
        )
        retained = tuple(
            issue for issue in analysed.issues if issue.category is not RuleCategory.UX
        )
        analysed = replace(analysed, issues=tuple(sort_issues(retained + ux_issues)))
    return replace(
        analysed,
        performance=site_performance,
        accessibility=site_accessibility,
        ux=site_ux,
        cancelled=site.cancelled or results.cancelled,
        notes=tuple(notes),
        duration_s=site.duration_s + (time.monotonic() - started),
    )
