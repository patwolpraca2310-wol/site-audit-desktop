"""Analiza techniczna całej witryny: statusy HTTP, przekierowania, HTTPS, spójność wariantów
adresu (http/https, www), warianty URL i zasoby – na danych zebranych przez crawler.

Nie oceniamy, czy lepsza jest wersja z www czy bez – sprawdzamy tylko spójność (czy drugi
wariant przekierowuje na wybrany).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from audyt_stron.core.audit.models import (
    Issue,
    IssueScope,
    IssueSource,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.net.urls import normalize_url, url_key
from audyt_stron.core.site.context import SiteData
from audyt_stron.core.site.issues import IssueBuilder, IssueSpec, pages_text
from audyt_stron.core.site.models import LinkGraph, VariantProbe

LARGE_RESOURCE_BYTES = 1_000_000
LARGE_IMAGE_BYTES = 500_000
_TEMPORARY = frozenset({302, 303, 307})
_CERTIFICATE_KINDS = frozenset({"ssl", "certificate"})


def _spec(
    rule_id: str,
    title: str,
    description: str,
    recommendation: str,
    severity: Severity,
    status: RuleStatus,
    *,
    subcategory: str,
    category: RuleCategory = RuleCategory.TECHNICAL,
    source: IssueSource = IssueSource.HTTP,
) -> IssueSpec:
    return IssueSpec(
        rule_id,
        category,
        subcategory,
        title,
        description,
        recommendation,
        severity,
        status,
        source,
    )


STATUS_4XX = _spec(
    "site.tech.status_4xx",
    "Strony z błędem 4xx",
    "Adresy w obrębie witryny zwracające błąd klienta (np. 404, 410, 403).",
    "Przywróć strony, przekieruj je (301) na odpowiedniki albo usuń prowadzące do nich linki.",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="HTTP",
)
STATUS_5XX = _spec(
    "site.tech.status_5xx",
    "Strony z błędem serwera 5xx",
    "Adresy zwracające błąd serwera – wyszukiwarki ograniczają indeksowanie witryn z częstymi "
    "błędami 5xx.",
    "Sprawdź dziennik błędów serwera i napraw przyczynę.",
    Severity.CRITICAL,
    RuleStatus.ERROR,
    subcategory="HTTP",
)
FETCH_ERRORS = _spec(
    "site.tech.fetch_errors",
    "Adresy niedostępne (błąd połączenia)",
    "Adresy, których nie udało się pobrać: limit czasu, zerwane połączenie, zbyt duża "
    "odpowiedź, niepoprawny typ treści.",
    "Sprawdź dostępność i czas odpowiedzi tych adresów.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="HTTP",
)
REDIRECT_CHAINS = _spec(
    "site.tech.redirect_chains",
    "Łańcuchy przekierowań",
    "Adresy wymagające kilku kolejnych przekierowań, zanim trafią na stronę docelową.",
    "Zastąp łańcuch jednym przekierowaniem 301 prosto na adres docelowy.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Przekierowania",
)
REDIRECT_LOOPS = _spec(
    "site.tech.redirect_loops",
    "Pętle i nadmiar przekierowań",
    "Adresy przekierowujące w kółko albo przez zbyt wiele kroków – strona się nie otworzy.",
    "Popraw reguły przekierowań na serwerze.",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Przekierowania",
)
TEMPORARY_REDIRECTS = _spec(
    "site.tech.temporary_redirects",
    "Przekierowania tymczasowe (302/307)",
    "Przekierowania tymczasowe nie przenoszą sygnałów SEO tak pewnie jak stałe.",
    "Jeśli przeniesienie jest trwałe, użyj 301 lub 308.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Przekierowania",
)
NO_HTTPS = _spec(
    "site.tech.no_https",
    "Witryna działa bez HTTPS",
    "Strona startowa i witryna są dostępne tylko przez nieszyfrowane HTTP.",
    "Włącz certyfikat TLS i przekieruj cały ruch http:// na https:// (301).",
    Severity.CRITICAL,
    RuleStatus.ERROR,
    category=RuleCategory.SECURITY,
    subcategory="HTTPS",
)
HTTPS_NOT_USED = _spec(
    "site.tech.https_not_used",
    "HTTPS działa, ale witryna go nie wymusza",
    "Wersja https:// odpowiada, a skanowana witryna działa pod http:// bez przekierowania.",
    "Przekieruj wszystkie adresy http:// na https:// (301).",
    Severity.HIGH,
    RuleStatus.ERROR,
    category=RuleCategory.SECURITY,
    subcategory="HTTPS",
)
HTTP_NOT_REDIRECTED = _spec(
    "site.tech.http_not_redirected",
    "HTTP nie przekierowuje na HTTPS",
    "Adres http:// witryny odpowiada treścią zamiast przekierować na https://.",
    "Dodaj stałe przekierowanie (301) z http:// na https:// dla całej witryny.",
    Severity.HIGH,
    RuleStatus.WARNING,
    category=RuleCategory.SECURITY,
    subcategory="HTTPS",
)
CERTIFICATE = _spec(
    "site.tech.certificate",
    "Błąd certyfikatu lub połączenia TLS",
    "Połączenie HTTPS nie powiodło się z powodu certyfikatu albo konfiguracji TLS (wykryte "
    "podczas pobierania – to nie jest pełny skan TLS).",
    "Odnów certyfikat, sprawdź łańcuch certyfikatów i nazwę domeny w certyfikacie.",
    Severity.HIGH,
    RuleStatus.ERROR,
    category=RuleCategory.SECURITY,
    subcategory="HTTPS",
)
INSECURE_LINKS = _spec(
    "site.tech.insecure_internal_links",
    "Linki wewnętrzne przez http://",
    "Na witrynie działającej przez HTTPS linki wewnętrzne wskazują adresy http:// – każdy "
    "wymaga przekierowania albo otwiera stronę bez szyfrowania.",
    "Zmień linki wewnętrzne na https:// (albo na adresy względne).",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    category=RuleCategory.SECURITY,
    subcategory="HTTPS",
)
HOST_INCONSISTENT = _spec(
    "site.tech.host_inconsistent",
    "Dwie wersje witryny (z www i bez www)",
    "Obie wersje adresu (z „www.” i bez) odpowiadają treścią bez przekierowania – powstają "
    "duplikaty całej witryny. Nie oceniamy, która wersja jest lepsza – ważna jest spójność.",
    "Wybierz jedną wersję i przekieruj na nią drugą (301).",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Warianty adresu",
)
MIXED_HOST_LINKS = _spec(
    "site.tech.mixed_host_links",
    "Linki do drugiego wariantu hosta",
    "Linki wewnętrzne raz wskazują wersję z www, raz bez – każdy taki link wymaga "
    "przekierowania albo prowadzi do duplikatu.",
    "Ujednolić linki wewnętrzne do jednej wersji hosta.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Warianty adresu",
    source=IssueSource.CRAWLER,
)
URL_VARIANTS = _spec(
    "site.tech.url_variants",
    "Różne warianty tego samego adresu",
    "Linki prowadzą do adresów różniących się tylko wielkością liter, końcowym ukośnikiem, "
    "schematem lub www – to potencjalne duplikaty.",
    "Linkuj zawsze do jednej, kanonicznej postaci adresu.",
    Severity.LOW,
    RuleStatus.WARNING,
    subcategory="URL",
    source=IssueSource.CRAWLER,
)
MISSING_RESOURCES = _spec(
    "site.tech.missing_resources",
    "Brakujące zasoby (CSS, JS, obrazy)",
    "Pliki dołączone do stron zwracają błąd albo są niedostępne. CSS i JS witryny są "
    "sprawdzane zapytaniem (limit 40 plików); obrazy i zasoby innych domen – tylko na stronach "
    "renderowanych w przeglądarce.",
    "Popraw adresy zasobów albo przywróć brakujące pliki.",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Zasoby",
)
LARGE_RESOURCES = _spec(
    "site.tech.large_resources",
    "Duże pliki CSS/JS i obrazy",
    "Pliki o rozmiarze ponad 1 MB (CSS/JS) lub 500 KB (obrazy z przeglądarki). To tylko "
    "rozmiar – czas wykonania i wpływ na szybkość oceni późniejszy etap.",
    "Zminimalizuj i skompresuj duże pliki, obrazy zapisz w nowoczesnym formacie.",
    Severity.LOW,
    RuleStatus.INFO,
    category=RuleCategory.PERFORMANCE,
    subcategory="Zasoby",
)


@dataclass
class TechnicalAnalysis:
    issues: list[Issue] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    flags: dict[str, bool] = field(default_factory=dict)


def analyze_technical(data: SiteData, graph: LinkGraph) -> TechnicalAnalysis:
    result = TechnicalAnalysis()
    _statuses(data, graph, result)
    _redirects(data, result)
    _https(data, graph, result)
    _hosts(data, graph, result)
    _url_variants(data, graph, result)
    _resources(data, result)
    return result


def _add(
    result: TechnicalAnalysis,
    builder: IssueBuilder,
    total: int,
    *,
    message: str = "",
    scope: IssueScope | None = None,
) -> None:
    issue = builder.build(total, message=message, scope=scope)
    if issue is not None:
        result.issues.append(issue)


def _linked_from(graph: LinkGraph) -> dict[str, set[str]]:
    sources: dict[str, set[str]] = defaultdict(set)
    for edge in graph.edges:
        sources[url_key(edge.target)].add(edge.source)
    return sources


def _statuses(data: SiteData, graph: LinkGraph, result: TechnicalAnalysis) -> None:
    linked = _linked_from(graph)
    counts = {"status_2xx": 0, "status_3xx": 0, "status_4xx": 0, "status_5xx": 0, "errors": 0}
    client = IssueBuilder(STATUS_4XX)
    server = IssueBuilder(STATUS_5XX)
    errors = IssueBuilder(FETCH_ERRORS)
    for record in data.records:
        status = record.status
        sources = linked.get(url_key(record.url), set())
        origin = f"; linkowana z {pages_text(len(sources))}" if sources else ""
        if record.fetch is not None and record.fetch.redirects:
            counts["status_3xx"] += 1
        if status is None:
            counts["errors"] += 1
            if record.error_kind not in (
                "redirect_loop",
                "too_many_redirects",
                "ssl",
                "certificate",
            ):
                errors.add(record.url, (record.error or "błąd pobrania") + origin)
        elif status >= 500:
            counts["status_5xx"] += 1
            server.add(record.url, f"HTTP {status}{origin}")
        elif status >= 400:
            counts["status_4xx"] += 1
            client.add(record.url, f"HTTP {status}{origin}")
        elif record.error and record.error_kind in ("content_type", "empty"):
            counts["status_2xx"] += 1
            errors.add(record.url, record.error + origin)
        elif status < 300:
            counts["status_2xx"] += 1
    for builder in (client, server, errors):
        _add(result, builder, data.total)
    result.counts.update(counts)


def _redirects(data: SiteData, result: TechnicalAnalysis) -> None:
    chains = IssueBuilder(REDIRECT_CHAINS)
    loops = IssueBuilder(REDIRECT_LOOPS)
    temporary = IssueBuilder(TEMPORARY_REDIRECTS)
    for record in data.records:
        if record.error_kind in ("redirect_loop", "too_many_redirects"):
            loops.add(record.url, record.error or "pętla przekierowań")
            continue
        hops = record.fetch.redirects if record.fetch is not None else ()
        if len(hops) > 1:
            chain = " → ".join([hops[0].url, *(f"{hop.target} ({hop.status})" for hop in hops)])
            chains.add(record.url, f"{len(hops)} przekierowania: {chain}")
        for hop in hops:
            if hop.status in _TEMPORARY:
                temporary.add(record.url, f"{hop.status}: {hop.url} → {hop.target}")
                break
    for builder in (chains, loops, temporary):
        _add(result, builder, data.total)
    result.counts["redirect_chains"] = len(chains.urls)


def _probe(data: SiteData, kind: str) -> VariantProbe | None:
    return next((probe for probe in data.site.variants if probe.kind == kind), None)


def _https(data: SiteData, graph: LinkGraph, result: TechnicalAnalysis) -> None:
    start = data.site.final_start_url
    scheme = urlsplit(start).scheme
    probe = _probe(data, "scheme")
    site_wide = IssueScope.SITE_WIDE
    certificate = IssueBuilder(CERTIFICATE)
    for record in data.records:
        if record.error_kind in _CERTIFICATE_KINDS:
            certificate.add(record.url, record.error or "błąd TLS")
    if scheme == "https":
        result.texts["https"] = "Witryna działa przez HTTPS."
        if probe is None:
            result.texts["http_to_https"] = "Nie sprawdzano."
        elif probe.error:
            result.texts["http_to_https"] = f"Adres http:// nie odpowiada ({probe.error})"
        elif urlsplit(probe.final_url).scheme == "https":
            result.texts["http_to_https"] = "http:// przekierowuje na https://."
        elif probe.status is not None and probe.status >= 400:
            result.texts["http_to_https"] = (
                f"http:// odpowiada błędem HTTP {probe.status} zamiast przekierowania."
            )
        else:
            result.texts["http_to_https"] = "http:// NIE przekierowuje na https://."
            builder = IssueBuilder(HTTP_NOT_REDIRECTED)
            builder.add(probe.url, f"HTTP {probe.status} bez przekierowania na https://")
            _add(
                result,
                builder,
                data.total,
                scope=site_wide,
                message="Adres http:// witryny odpowiada treścią zamiast przekierować na https://.",
            )
    else:
        result.texts["http_to_https"] = "Witryna działa pod http://."
        if probe is not None and probe.error_kind in _CERTIFICATE_KINDS:
            certificate.add(probe.url, probe.error)
        https_works = (
            probe is not None
            and not probe.error
            and probe.status is not None
            and probe.status < 400
            and urlsplit(probe.final_url).scheme == "https"  # nie wraca przekierowaniem na http
        )
        if probe is not None and https_works:
            result.texts["https"] = "HTTPS odpowiada, ale nie jest wymuszony."
            builder = IssueBuilder(HTTPS_NOT_USED)
            builder.add(
                start, f"{probe.url} odpowiada (HTTP {probe.status}), witryna działa po http://"
            )
            _add(
                result,
                builder,
                data.total,
                scope=site_wide,
                message="Witryna działa pod http://, choć wersja https:// odpowiada.",
            )
        else:
            reason = (
                probe.error if probe is not None and probe.error else "brak odpowiedzi https://"
            )
            result.texts["https"] = "Brak działającego HTTPS."
            builder = IssueBuilder(NO_HTTPS)
            builder.add(start, f"strona startowa po http://; wersja https://: {reason}")
            _add(
                result,
                builder,
                data.total,
                scope=site_wide,
                message="Cała witryna działa bez szyfrowania – wersja https:// nie odpowiada.",
            )
    _add(result, certificate, data.total, scope=site_wide)
    # HTTPS jest potwierdzone tylko danymi: strona startowa została pobrana przez https://
    # (status < 400) i nie wystąpił żaden błąd certyfikatu/TLS. Sam adres nie wystarcza.
    start_record = data.record_for(start)
    result.flags["https_confirmed"] = (
        scheme == "https"
        and start_record is not None
        and start_record.status is not None
        and start_record.status < 400
        and urlsplit(start_record.final_url or start_record.url).scheme == "https"
        and not certificate.urls
    )
    if scheme == "https":
        insecure = IssueBuilder(INSECURE_LINKS)
        for edge in graph.edges:
            if urlsplit(edge.target).scheme == "http":
                insecure.add(edge.source, f"link → {edge.target}")
        _add(result, insecure, data.total)


def _hosts(data: SiteData, graph: LinkGraph, result: TechnicalAnalysis) -> None:
    start_host = (urlsplit(data.site.final_start_url).hostname or "").lower()
    probe = _probe(data, "host")
    if probe is None:
        result.texts["host_consistency"] = "Nie dotyczy (adres IP lub brak wariantu www)."
    elif probe.error:
        result.texts["host_consistency"] = (
            f"Wariant {urlsplit(probe.url).hostname} nie odpowiada – brak duplikatu."
        )
    else:
        final_host = (urlsplit(probe.final_url).hostname or "").lower()
        if probe.status is not None and probe.status >= 400:
            result.texts["host_consistency"] = (
                f"Wariant {urlsplit(probe.url).hostname} zwraca HTTP {probe.status} – brak "
                "duplikatu."
            )
        elif final_host == start_host:
            result.texts["host_consistency"] = (
                f"{urlsplit(probe.url).hostname} przekierowuje na {start_host}."
            )
        else:
            result.texts["host_consistency"] = "Obie wersje hosta odpowiadają bez przekierowania."
            builder = IssueBuilder(HOST_INCONSISTENT)
            builder.add(probe.url, f"HTTP {probe.status}, adres końcowy {probe.final_url}")
            builder.add(data.site.final_start_url, "wersja skanowana")
            _add(
                result,
                builder,
                data.total,
                scope=IssueScope.SITE_WIDE,
                message="Witryna odpowiada w dwóch wersjach hosta bez przekierowania.",
            )
    mixed = IssueBuilder(MIXED_HOST_LINKS)
    for edge in graph.edges:
        host = (urlsplit(edge.target).hostname or "").lower()
        if (
            host
            and host != start_host
            and host.removeprefix("www.") == start_host.removeprefix("www.")
        ):
            mixed.add(edge.source, f"link → {edge.target}")
    _add(result, mixed, data.total)


def _url_variants(data: SiteData, graph: LinkGraph, result: TechnicalAnalysis) -> None:
    variants: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for edge in graph.edges:
        variants[url_key(edge.target).lower()][normalize_url(edge.target)].add(edge.source)
    builder = IssueBuilder(URL_VARIANTS)
    for group in variants.values():
        if len(group) < 2:
            continue
        forms = sorted(group)
        for form in forms:
            others = ", ".join(other for other in forms if other != form)
            builder.add(
                form, f"linkowany z {pages_text(len(group[form]))}; inne warianty: {others}"
            )
    _add(result, builder, data.total)


def _resources(data: SiteData, result: TechnicalAnalysis) -> None:
    missing = IssueBuilder(MISSING_RESOURCES)
    large = IssueBuilder(LARGE_RESOURCES)
    for check in data.site.resource_checks:
        where = f"używany na {pages_text(len(check.referenced_by))}"
        if check.blocked_by_robots:
            continue  # raportuje analiza robots.txt
        if check.status is None or check.status >= 400:
            state = f"HTTP {check.status}" if check.status else (check.error or "błąd pobrania")
            missing.add(check.url, f"{check.kind.upper()}: {state}; {where}")
        elif check.size_bytes and check.size_bytes > LARGE_RESOURCE_BYTES:
            large.add(check.url, f"{check.kind.upper()}: {check.size_bytes // 1024} KB; {where}")
    browser_missing: dict[str, list[str]] = defaultdict(list)
    for page in data.pages:
        fetch = page.fetch
        if fetch is None:
            continue
        for resource in fetch.subresources:
            failed = (
                resource.status is None
                and resource.failure
                # net::ERR_BLOCKED_BY_CLIENT – zasób zablokowany celowo (ochrona SSRF)
                and "blockedbyclient" not in resource.failure.lower().replace("_", "")
            )
            if failed or (resource.status is not None and resource.status >= 400):
                browser_missing[resource.url].append(page.address)
            elif (
                resource.resource_type == "image"
                and resource.size_bytes
                and resource.size_bytes > LARGE_IMAGE_BYTES
            ):
                large.add(resource.url, f"obraz {resource.size_bytes // 1024} KB (przeglądarka)")
    for url, pages in browser_missing.items():
        missing.add(url, f"błąd w przeglądarce; na {pages_text(len(set(pages)))}")
    _add(result, missing, data.total)
    _add(result, large, data.total)
    result.counts["missing_resources"] = len(missing.urls)
    result.counts["checked_resources"] = sum(
        1 for check in data.site.resource_checks if not check.blocked_by_robots
    )
