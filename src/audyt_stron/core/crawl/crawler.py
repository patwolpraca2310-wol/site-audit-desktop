"""Crawler witryny: przechodzi po linkach wewnętrznych (BFS) i audytuje każdą podstronę tym
samym silnikiem co tryb URL.

Kolejność: strona startowa (jej finalny adres wyznacza zakres) → robots.txt → sitemap →
kolejka linków. Pobieranie odbywa się z niską współbieżnością i przerwą między żądaniami,
żeby nie obciążać serwera. Anulowanie zwraca częściowy, spójny wynik.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable, Collection
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from audyt_stron.core.audit.models import PageAudit
from audyt_stron.core.audit.service import LoadedPage
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.crawl.classification import PageKind, classify_url
from audyt_stron.core.crawl.models import CrawlProgress, PageRecord, SiteAudit, SkippedUrl
from audyt_stron.core.crawl.robots import RobotsInfo, load_robots
from audyt_stron.core.crawl.scope import ScopePolicy
from audyt_stron.core.crawl.sitemap import SitemapInfo, collect_sitemap_urls
from audyt_stron.core.html.model import HtmlDocument
from audyt_stron.core.models import AuditCategory, AuditKind, AuditOptions
from audyt_stron.core.net.models import USER_AGENT, FetchError, FetchResult
from audyt_stron.core.net.urls import (
    has_query,
    is_static_resource,
    normalize_url,
    origin,
    resolve_link,
    url_key,
)
from audyt_stron.core.seo.facts import extract_facts
from audyt_stron.core.site.analysis import analyze_site
from audyt_stron.core.site.models import ResourceCheck, VariantProbe

log = logging.getLogger(__name__)

#: Górna granica liczby zapamiętanych adresów (ochrona pamięci przy ogromnych witrynach).
MAX_DISCOVERED = 5000
MAX_CONCURRENCY = 4
#: Ile zasobów CSS/JS z tej samej witryny sprawdzamy (istnienie i rozmiar) – bez obrazów.
MAX_RESOURCE_CHECKS = 40


class PageSource(Protocol):
    """Źródło stron dla crawlera – w aplikacji ``AuditService``, w testach atrapa."""

    def load_page(self, url: str, cancel: CancelToken | None = None) -> LoadedPage: ...

    def audit_loaded(
        self,
        page: LoadedPage,
        *,
        kind: AuditKind = AuditKind.URL,
        categories: Collection[AuditCategory] | None = None,
    ) -> PageAudit: ...

    def fetch_resource(self, url: str, cancel: CancelToken | None = None) -> FetchResult: ...


@dataclass(frozen=True)
class _Task:
    url: str
    depth: int
    source: str


def extract_links(document: HtmlDocument, page_url: str) -> list[str]:
    """Absolutne, znormalizowane adresy z <a href> i <area href> (bez mailto, tel, #…)."""
    base = page_url
    base_element = document.first("base")
    if base_element is not None and base_element.attr("href"):
        base = resolve_link(page_url, base_element.attr("href")) or page_url
    links: list[str] = []
    for element in document.find_all("a", "area"):
        resolved = resolve_link(base, element.attr("href")) if element.has("href") else None
        if resolved:
            links.append(resolved)
    return list(dict.fromkeys(links))


class Crawler:
    def __init__(
        self,
        source: PageSource,
        options: AuditOptions,
        *,
        categories: Collection[AuditCategory] | None = None,
        on_progress: Callable[[CrawlProgress], None] | None = None,
        cancel: CancelToken | None = None,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.source = source
        self.options = options
        self.categories = categories
        self.on_progress = on_progress
        self.cancel = cancel or CancelToken()
        self.user_agent = user_agent
        self._queue: deque[_Task] = deque()
        self._seen: set[str] = set()
        self._analysed_keys: set[str] = set()
        self._pages: list[PageRecord] = []
        self._aliases: list[PageRecord] = []
        self._skipped: list[SkippedUrl] = []
        self._scope: ScopePolicy | None = None
        self._robots: RobotsInfo | None = None
        self._started = 0.0
        self._current = ""
        self._current_depth = 0

    # --- przebieg ----------------------------------------------------------------------------

    def run(self, start_url: str) -> SiteAudit:
        started_at = datetime.now()
        self._started = time.monotonic()
        start = normalize_url(start_url)
        max_pages = max(1, self.options.max_pages)
        log.info(
            "Start crawlera: %s (limit stron %d, głębokość %d, zakres %s)",
            start,
            max_pages,
            self.options.max_depth,
            self.options.scope.value,
        )
        cancelled = False
        notes: list[str] = []
        robots: RobotsInfo | None = None
        sitemap = SitemapInfo()
        self._seen.add(url_key(start))
        self._report(start, 0)
        first, first_links = self._visit(_Task(start, 0, "start"), scope=None)
        if first is None:  # anulowano w trakcie pobierania strony startowej
            raise AuditCancelled()
        self._accept(first)
        self._scope = ScopePolicy.from_url(first.final_url or start, self.options.scope)
        variants: list[VariantProbe] = []
        resource_checks: list[ResourceCheck] = []
        try:
            robots = self._load_robots(first.final_url or start)
            if self.options.use_sitemap:
                sitemap = self._load_sitemap(first.final_url or start, robots)
            for link in first_links:
                self._enqueue(link, 1, "link")
            for url in sitemap.urls:
                self._enqueue(normalize_url(url), 1, "sitemap")
            self._crawl(max_pages)
            if not self.cancel.cancelled:
                variants = self._probe_variants(first.final_url or start)
            if self.options.check_resources and not self.cancel.cancelled:
                resource_checks = self._check_resources(robots)
        except AuditCancelled:
            cancelled = True
        if self.cancel.cancelled:
            cancelled = True
            log.info("Crawler zatrzymany przez użytkownika po %d stronach", len(self._pages))
        reason = "nieodwiedzony – audyt anulowano" if cancelled else "nieodwiedzony – limit stron"
        self._skipped.extend(SkippedUrl(task.url, reason) for task in self._queue)
        self._queue.clear()
        if not first.ok:
            notes.append(f"Strona startowa: {first.error}")
        duration = time.monotonic() - self._started
        log.info(
            "Koniec crawlera: %d stron, %d pominiętych, %.1f s%s",
            len(self._pages),
            len(self._skipped),
            duration,
            " (anulowano)" if cancelled else "",
        )
        site = SiteAudit(
            start_url=start,
            final_start_url=first.final_url or start,
            scope=self._scope.description,
            pages=tuple(self._pages),
            skipped=tuple(self._skipped),
            discovered=len(self._seen),
            started_at=started_at,
            duration_s=duration,
            cancelled=cancelled,
            robots_summary=robots.summary if robots else "",
            sitemap_summary=sitemap.summary if self.options.use_sitemap else "Sitemap: wyłączona.",
            notes=tuple(notes),
            aliases=tuple(self._aliases),
            robots=robots,
            sitemap=sitemap if self.options.use_sitemap else None,
            variants=tuple(variants),
            resource_checks=tuple(resource_checks),
        )
        self._report(start, 0, phase="Analiza SEO i techniczna witryny")
        analysed = analyze_site(site, categories=self.categories, scope=self._scope)
        return replace(analysed, duration_s=time.monotonic() - self._started)

    def _crawl(self, max_pages: int) -> None:
        concurrency = max(1, min(self.options.concurrency, MAX_CONCURRENCY))
        submitted = 0
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="crawler") as pool:
            in_flight: dict[Future[tuple[PageRecord | None, list[str]]], _Task] = {}
            while self._queue or in_flight:
                while (
                    self._queue
                    and len(in_flight) < concurrency
                    and len(self._pages) + len(in_flight) < max_pages
                    and not self.cancel.cancelled
                ):
                    task = self._queue.popleft()
                    if (
                        submitted > 0
                        and self.options.delay_s > 0
                        and self.cancel.wait(self.options.delay_s)
                    ):
                        self._queue.appendleft(task)
                        break
                    submitted += 1
                    self._report(task.url, task.depth)
                    in_flight[pool.submit(self._visit, task, self._scope)] = task
                if not in_flight:
                    break
                done, _ = wait(in_flight, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    task = in_flight.pop(future)
                    record, links = future.result()
                    if record is None:  # pobieranie przerwane anulowaniem
                        self._skipped.append(SkippedUrl(task.url, "przerwany – audyt anulowano"))
                        continue
                    if self._accept(record):
                        for link in links:
                            self._enqueue(link, task.depth + 1, "link")
                    self._report(self._current, self._current_depth)
                if self.cancel.cancelled and not in_flight:
                    break

    # --- pojedyncza strona (wątek roboczy) ---------------------------------------------------

    def _visit(self, task: _Task, scope: ScopePolicy | None) -> tuple[PageRecord | None, list[str]]:
        kind = classify_url(task.url)
        try:
            page = self.source.load_page(task.url, self.cancel)
        except AuditCancelled:
            return None, []
        except FetchError as error:
            log.warning("Crawler: %s – %s", task.url, error.message)
            if task.source == "start":
                raise  # bez strony startowej nie ma czego skanować – komunikat trafi do UI
            return PageRecord(
                task.url,
                task.depth,
                kind=kind,
                error=error.message,
                source=task.source,
                error_kind=error.kind.value,
                status=error.status,
            ), []
        except Exception as error:  # błąd jednej strony nie przerywa crawlera
            log.exception("Crawler: nieoczekiwany błąd dla %s", task.url)
            return PageRecord(
                task.url,
                task.depth,
                kind=kind,
                error=f"Nieoczekiwany błąd ({type(error).__name__}).",
                source=task.source,
            ), []
        base = PageRecord(
            url=task.url,
            depth=task.depth,
            final_url=page.final_url,
            status=page.fetch.status,
            content_type=page.fetch.content_type,
            elapsed_ms=page.fetch.elapsed_ms,
            method=page.fetch.method.value,
            kind=kind,
            source=task.source,
            fetch=page.summary(),
            error_kind=page.problem_kind.value if page.problem_kind else "",
        )
        if scope is not None and not scope.contains(page.final_url):
            return replace(base, error=f"Przekierowanie poza zakres witryny: {page.final_url}"), []
        if page.document is None:
            return replace(base, error=page.problem), []
        try:
            audit = self.source.audit_loaded(page, kind=AuditKind.URL, categories=self.categories)
        except Exception as error:
            log.exception("Crawler: błąd analizy %s", task.url)
            return replace(base, error=f"Błąd analizy ({type(error).__name__})."), []
        try:
            facts = extract_facts(
                page.document,
                page.final_url,
                headers=page.fetch.headers,
                rendered=page.fetch.method.value != "HTTP",
                needs_rendering=bool(page.rendering and page.rendering.needs_rendering),
            )
        except Exception:  # fakty są dodatkiem – błąd nie może zatrzymać crawlera
            log.exception("Crawler: nie udało się wyodrębnić danych SEO z %s", task.url)
            facts = None
        record = replace(base, audit=audit, facts=facts)
        return record, extract_links(page.document, page.final_url)

    # --- kolejka i filtry --------------------------------------------------------------------

    def _accept(self, record: PageRecord) -> bool:
        """Zapisuje wynik; zwraca False dla duplikatu (dwa adresy prowadzą do tej samej strony)."""
        final_key = url_key(record.final_url or record.url)
        if record.ok and final_key in self._analysed_keys:
            self._skipped.append(
                SkippedUrl(record.url, f"duplikat – przekierowuje do {record.final_url}")
            )
            self._aliases.append(replace(record, audit=None, facts=None))
            return False
        if record.ok:
            self._analysed_keys.add(final_key)
        self._seen.add(final_key)
        self._pages.append(record)
        return record.ok

    def _enqueue(self, url: str, depth: int, source: str) -> None:
        key = url_key(url)
        if key in self._seen or len(self._seen) >= MAX_DISCOVERED:
            return
        if self._scope is not None and not self._scope.contains(url):
            return  # linki zewnętrzne nie są częścią witryny
        self._seen.add(key)
        reason = self._skip_reason(url, depth)
        if reason:
            self._skipped.append(SkippedUrl(url, reason))
            return
        self._queue.append(_Task(url, depth, source))

    def _skip_reason(self, url: str, depth: int) -> str | None:
        if is_static_resource(url):
            return "plik lub zasób statyczny"
        if depth > self.options.max_depth:
            return f"przekroczona głębokość ({depth} > {self.options.max_depth})"
        if has_query(url) and not self.options.include_params:
            return "adres z parametrami (uwzględnianie parametrów wyłączone)"
        kind = classify_url(url)
        if kind is PageKind.BLOG and not self.options.include_blog:
            return "prawdopodobnie blog (wyłączone w ustawieniach)"
        if kind is PageKind.PRODUCT and not self.options.include_products:
            return "prawdopodobnie produkt (wyłączone w ustawieniach)"
        if (
            self.options.respect_robots
            and self._robots is not None
            and not self._robots.allows(url, self.user_agent)
        ):
            return "zablokowane przez robots.txt"
        return None

    def _load_robots(self, site_url: str) -> RobotsInfo | None:
        # robots.txt jest zawsze wczytywany do analizy; do filtrowania adresów tylko wtedy,
        # gdy użytkownik zostawił włączone respektowanie robots.txt.
        robots = load_robots(site_url, self.source.fetch_resource, self.cancel)
        self._robots = robots if self.options.respect_robots else None
        return robots

    # --- dodatkowe dane dla analizy technicznej ----------------------------------------------

    def _probe_variants(self, start_url: str) -> list[VariantProbe]:
        """Sprawdza wariant http/https i www/bez www adresu startowego (najwyżej 2 żądania)."""
        parts = urlsplit(start_url)
        host = parts.hostname or ""
        candidates: list[tuple[str, str]] = []
        other_scheme = "http" if parts.scheme == "https" else "https"
        candidates.append(("scheme", urlunsplit((other_scheme, parts.netloc, "/", "", ""))))
        if _has_www_variant(host):
            other_host = host.removeprefix("www.") if host.startswith("www.") else f"www.{host}"
            netloc = parts.netloc.replace(host, other_host, 1)
            candidates.append(("host", urlunsplit((parts.scheme, netloc, "/", "", ""))))
        probes = []
        for kind, url in candidates:
            self.cancel.raise_if_cancelled()
            self._report(url, 0, phase="Sprawdzanie wariantów adresu (http/https, www)")
            try:
                result = self.source.fetch_resource(url, self.cancel)
            except FetchError as error:
                probes.append(
                    VariantProbe(kind, url, error=error.message, error_kind=error.kind.value)
                )
                continue
            probes.append(
                VariantProbe(kind, url, result.final_url, result.status, result.redirects)
            )
        return probes

    def _check_resources(self, robots: RobotsInfo | None) -> list[ResourceCheck]:
        """Sprawdza istnienie arkuszy CSS i skryptów JS z tej samej witryny (bez obrazów)."""
        referenced: dict[str, tuple[str, list[str]]] = {}
        for page in self._pages:
            if page.facts is None:
                continue
            for resource in page.facts.resources:
                if resource.kind not in ("css", "js") or not resource.url:
                    continue
                if self._scope is None or not self._scope.contains(resource.url):
                    continue
                entry = referenced.setdefault(normalize_url(resource.url), (resource.kind, []))
                if page.address not in entry[1]:
                    entry[1].append(page.address)
        checks: list[ResourceCheck] = []
        for url, (kind, pages) in list(referenced.items())[:MAX_RESOURCE_CHECKS]:
            self.cancel.raise_if_cancelled()
            if robots is not None and not robots.allows(url, "Googlebot"):
                checks.append(
                    ResourceCheck(
                        url, kind, None, blocked_by_robots=True, referenced_by=tuple(pages)
                    )
                )
                continue
            self._report(url, 0, phase="Sprawdzanie zasobów CSS i JS")
            if checks and self.options.delay_s > 0 and self.cancel.wait(self.options.delay_s):
                raise AuditCancelled()
            try:
                result = self.source.fetch_resource(url, self.cancel)
            except FetchError as error:
                checks.append(
                    ResourceCheck(
                        url, kind, error.status, error=error.message, referenced_by=tuple(pages)
                    )
                )
                continue
            checks.append(
                ResourceCheck(
                    url,
                    kind,
                    result.status,
                    len(result.body),
                    result.content_type,
                    referenced_by=tuple(pages),
                )
            )
        return checks

    def _load_sitemap(self, site_url: str, robots: RobotsInfo | None) -> SitemapInfo:
        candidates = list(robots.sitemaps if robots else ()) + [f"{origin(site_url)}/sitemap.xml"]
        scope = self._scope
        return collect_sitemap_urls(
            candidates,
            self.source.fetch_resource,
            lambda url: scope is not None and scope.contains(url),
            self.cancel,
        )

    def _report(self, url: str, depth: int, *, phase: str = "") -> None:
        self._current, self._current_depth = url, depth
        if self.on_progress is None:
            return
        errors = sum(1 for page in self._pages if not page.ok)
        self.on_progress(
            CrawlProgress(
                current_url=url,
                discovered=len(self._seen),
                queued=len(self._queue),
                analysed=len(self._pages),
                errors=errors,
                skipped=len(self._skipped),
                depth=depth,
                max_pages=self.options.max_pages,
                elapsed_s=time.monotonic() - self._started,
                phase=phase,
            )
        )


def _has_www_variant(host: str) -> bool:
    """Wariant www ma sens tylko dla nazw domen (nie dla adresów IP ani localhost)."""
    if not host or host == "localhost" or host.replace(".", "").isdigit() or ":" in host:
        return False
    return host.count(".") >= 1
