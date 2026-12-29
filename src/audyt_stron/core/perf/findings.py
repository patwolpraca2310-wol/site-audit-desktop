"""Wyniki sprawdzeń wydajności (``RuleResult``) z danych Lighthouse, PageSpeed i przeglądarki.

Zasady ważności (jawne i testowane):

- metryki laboratoryjne: ocena Lighthouse „słaba” → LCP/CLS: błąd (wysoka), TBT: ostrzeżenie
  (wysoka), FCP: ostrzeżenie (średnia), SI: ostrzeżenie (niska); „do poprawy” – o stopień
  łagodniej; żadna sugestia Lighthouse nie jest oznaczana jako krytyczna,
- Performance Score < 50 → ostrzeżenie (wysoka), 50–89 → informacja,
- rozmiary zasobów – progi aplikacji (heurystyka opisana w każdym sprawdzeniu),
- dane rzeczywistych użytkowników (CrUX): słaba metryka Core Web Vitals → błąd (wysoka).

Metryki czasowe są oceniane osobno dla Mobile i Desktop (``perf.mobile.lcp``,
``perf.desktop.lcp``). Rozmiary i liczba zasobów prawie nie zależą od trybu – ocenia je jeden
pomiar (Mobile, a gdy go brak – Desktop), co zaznacza komunikat.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from audyt_stron.core.audit.models import (
    IssueSource,
    Occurrence,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
)
from audyt_stron.core.perf.models import (
    METRICS,
    AuditItem,
    BrowserSnapshot,
    FieldData,
    FormFactor,
    LabRun,
    PagePerformance,
    PerfSource,
    Rating,
    rate_score,
)
from audyt_stron.core.text import plural_pl

KIB = 1024
MIB = 1024 * 1024
MAX_OCCURRENCES = 10
#: Reguły HTML zastępowane pomiarem w przeglądarce (bez dublowania wyników).
SUPERSEDED_HTML_RULES = {"perf.img.lazy_loading": "perf.lazy_loading"}
#: (status, ważność) dla metryki przy ocenie „słaba” i „do poprawy”.
METRIC_LEVELS: dict[str, tuple[tuple[RuleStatus, Severity], tuple[RuleStatus, Severity]]] = {
    "lcp": ((RuleStatus.ERROR, Severity.HIGH), (RuleStatus.WARNING, Severity.MEDIUM)),
    "cls": ((RuleStatus.ERROR, Severity.HIGH), (RuleStatus.WARNING, Severity.MEDIUM)),
    "tbt": ((RuleStatus.WARNING, Severity.HIGH), (RuleStatus.WARNING, Severity.MEDIUM)),
    "fcp": ((RuleStatus.WARNING, Severity.MEDIUM), (RuleStatus.INFO, Severity.LOW)),
    "si": ((RuleStatus.WARNING, Severity.LOW), (RuleStatus.INFO, Severity.LOW)),
}
_SOURCES = {
    PerfSource.LIGHTHOUSE: IssueSource.LIGHTHOUSE,
    PerfSource.PAGESPEED: IssueSource.PAGESPEED,
    PerfSource.BROWSER: IssueSource.BROWSER,
}
_LAB_NOTE = (
    " Pomiar laboratoryjny w symulowanych warunkach (emulacja urządzenia i łącza) – nie jest "
    "to wynik rzeczywistych użytkowników."
)


def format_bytes(size: float | None) -> str:
    if size is None:
        return "nieznany"
    if size >= MIB:
        return f"{size / MIB:.1f} MB".replace(".", ",")
    if size >= KIB:
        return f"{size / KIB:.0f} KB"
    return f"{size:.0f} B"


def format_ms(value: float | None) -> str:
    if value is None:
        return "–"
    if value >= 1000:
        return f"{value / 1000:.1f} s".replace(".", ",")
    return f"{value:.0f} ms"


def format_metric(key: str, value: float | None) -> str:
    if value is None:
        return "–"
    if key == "cls":
        return f"{value:.3f}".replace(".", ",")
    return format_ms(value)


def _result(
    rule_id: str,
    title: str,
    description: str,
    status: RuleStatus,
    severity: Severity,
    message: str,
    recommendation: str,
    *,
    subcategory: str,
    source: IssueSource,
    occurrences: Sequence[Occurrence] = (),
    count: int | None = None,
    summary: bool = False,
) -> RuleResult:
    return RuleResult(
        rule_id=rule_id,
        category=RuleCategory.PERFORMANCE,
        title=title,
        description=description,
        status=status,
        severity=severity,
        message=message,
        count=count if count is not None else len(occurrences),
        occurrences=tuple(occurrences[:MAX_OCCURRENCES]),
        recommendation=recommendation,
        subcategory=subcategory,
        source=source,
        summary=summary,
    )


def _item_occurrence(item: AuditItem) -> Occurrence:
    parts = []
    if item.total_bytes:
        parts.append(f"rozmiar {format_bytes(item.total_bytes)}")
    if item.wasted_bytes:
        parts.append(f"do oszczędzenia {format_bytes(item.wasted_bytes)}")
    if item.wasted_ms:
        parts.append(f"opóźnienie {format_ms(item.wasted_ms)}")
    if item.note:
        parts.append(item.note)
    return Occurrence(
        snippet=item.snippet or item.url or item.label,
        note=" · ".join(parts),
        selector=item.label if item.snippet else "",
    )


# --- metryki i wynik (osobno dla trybów) -------------------------------------------------------


def _score_result(run: LabRun) -> RuleResult | None:
    if run.score is None:
        return None
    mode = run.form_factor
    rating = rate_score(run.score)
    status, severity = {
        Rating.GOOD: (RuleStatus.PASS, Severity.LOW),
        Rating.NEEDS_IMPROVEMENT: (RuleStatus.INFO, Severity.LOW),
        Rating.POOR: (RuleStatus.WARNING, Severity.HIGH),
    }[rating]
    return _result(
        f"perf.{mode.value}.score",
        f"Wynik Performance ({mode.label})",
        "Performance Score Lighthouse (0–100) – średnia ważona metryk FCP, LCP, TBT, CLS i "
        "Speed Index. ≥ 90 dobry, 50–89 do poprawy, < 50 słaby." + _LAB_NOTE,
        status,
        severity,
        f"Performance Score {mode.label}: {run.score}/100 ({rating.label.lower()}) – "
        f"{run.source.label}.",
        "Zacznij od metryk z najgorszą oceną i sugestii z największym szacowanym zyskiem.",
        subcategory="Wynik Lighthouse",
        source=_SOURCES[run.source],
        summary=rating is Rating.GOOD,
    )


def _metric_result(run: LabRun, key: str) -> RuleResult | None:
    metric = run.metric(key)
    if metric is None or metric.value is None or metric.rating is Rating.UNKNOWN:
        return None
    spec = METRICS[key]
    mode = run.form_factor
    poor, needs = METRIC_LEVELS[key]
    status, severity = {
        Rating.GOOD: (RuleStatus.PASS, Severity.LOW),
        Rating.NEEDS_IMPROVEMENT: needs,
        Rating.POOR: poor,
    }[metric.rating]
    shown = metric.display or format_metric(key, metric.value)
    good = format_metric(key, spec.good)
    message = (
        f"{spec.short} ({mode.label}): {shown} – {metric.rating.label.lower()} (dobry ≤ {good})."
    )
    occurrences: list[Occurrence] = []
    if key == "lcp" and run.lcp_element is not None:
        occurrences.append(
            Occurrence(
                run.lcp_element.snippet or run.lcp_element.label,
                note="element LCP",
                selector=run.lcp_element.label,
            )
        )
        breakdown = run.audit("lcp-breakdown-insight")
        if breakdown and breakdown.items:
            parts = [
                f"{item.label}: {format_ms(item.wasted_ms)}"
                for item in breakdown.items
                if item.label
            ]
            if parts:
                message += " Składowe: " + "; ".join(parts) + "."
    if key == "cls":
        occurrences.extend(
            Occurrence(item.snippet or item.label, note=item.note, selector=item.label)
            for item in run.layout_shifts
        )
    recommendations = {
        "lcp": "Przyspiesz odpowiedź serwera, usuń zasoby blokujące renderowanie, zoptymalizuj i "
        "wcześnie wczytuj element LCP (bez loading=lazy, z fetchpriority=high).",
        "cls": "Rezerwuj miejsce na obrazy, reklamy i elementy wstawiane skryptem (width/height, "
        "aspect-ratio), unikaj wstawiania treści nad istniejącą.",
        "tbt": "Ogranicz i podziel długie zadania JavaScript, usuń nieużywany kod, opóźnij skrypty "
        "zewnętrzne.",
        "fcp": "Usuń zasoby blokujące renderowanie i przyspiesz odpowiedź serwera.",
        "si": "Wyświetlaj treść wcześniej: mniej blokujących zasobów, lżejsze style i skrypty.",
    }
    subcategory = "Core Web Vitals (lab)" if spec.core_web_vital else "Metryki laboratoryjne"
    return _result(
        f"perf.{mode.value}.{key}",
        f"{spec.short} – {spec.name} ({mode.label})",
        spec.description + _LAB_NOTE,
        status,
        severity,
        message,
        recommendations[key],
        subcategory=subcategory,
        source=_SOURCES[run.source],
        occurrences=occurrences,
        count=len(occurrences),
    )


def _main_thread_result(run: LabRun) -> RuleResult | None:
    js = run.js_execution_ms
    work = run.main_thread_ms
    if js is None and work is None:
        return None
    mode = run.form_factor
    status, severity = RuleStatus.PASS, Severity.LOW
    if (js or 0) >= 2000 or (work or 0) >= 4000:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif (js or 0) >= 1000:
        status = RuleStatus.INFO
    top = ", ".join(f"{name}: {format_ms(ms)}" for name, ms in run.main_thread[:4])
    message = (
        f"Wykonywanie JavaScript: {format_ms(js)}; praca wątku głównego: {format_ms(work)}"
        f"{' (' + top + ')' if top else ''} – {mode.label}."
    )
    bootup = run.audit("bootup-time")
    occurrences = [_item_occurrence(item) for item in bootup.items] if bootup else []
    return _result(
        f"perf.{mode.value}.main_thread",
        f"Praca wątku głównego i czas JavaScript ({mode.label})",
        "Czas analizy, kompilacji i wykonywania skryptów oraz łączna praca wątku głównego. "
        "Progi aplikacji: JavaScript ≥ 2 s albo wątek główny ≥ 4 s – ostrzeżenie; JavaScript "
        "≥ 1 s – informacja." + _LAB_NOTE,
        status,
        severity,
        message,
        "Usuń nieużywany kod, podziel paczki JavaScript, opóźnij skrypty niepotrzebne na starcie.",
        subcategory="JavaScript",
        source=_SOURCES[run.source],
        occurrences=occurrences if status is not RuleStatus.PASS else (),
    )


# --- zasoby (jeden pomiar) ---------------------------------------------------------------------


def _mode_note(run: LabRun) -> str:
    return f" (pomiar {run.form_factor.label}, {run.source.label})"


def _render_blocking(run: LabRun) -> list[RuleResult]:
    audit = run.audit("render-blocking-insight") or run.audit("render-blocking-resources")
    if audit is None:
        return []
    types = {resource.url: resource.resource_type for resource in run.resources}
    results = []
    for kind, label, rule in (
        ("stylesheet", "CSS", "perf.render_blocking_css"),
        ("script", "JavaScript", "perf.render_blocking_js"),
    ):
        items = []
        for item in audit.items:
            resource_type = types.get(item.url) or (
                "stylesheet" if ".css" in item.url.lower() else "script"
            )
            if resource_type == kind:
                items.append(item)
        if items:
            delay = sum(item.wasted_ms or 0 for item in items)
            status = RuleStatus.WARNING if delay >= 300 else RuleStatus.INFO
            severity = Severity.MEDIUM if delay >= 300 else Severity.LOW
            message = (
                f"Zasoby {label} blokujące renderowanie: {len(items)}, szacowane opóźnienie "
                f"{format_ms(delay)}{_mode_note(run)}."
            )
        else:
            status, severity = RuleStatus.PASS, Severity.LOW
            message = f"Brak zasobów {label} blokujących renderowanie{_mode_note(run)}."
        results.append(
            _result(
                rule,
                f"{label} blokujący renderowanie",
                f"Pliki {label} w <head> wczytywane przed pierwszym wyświetleniem strony opóźniają "
                "FCP i LCP. Opóźnienie ≥ 300 ms – ostrzeżenie (próg aplikacji).",
                status,
                severity,
                message,
                "Wstaw krytyczny CSS bezpośrednio, resztę wczytuj asynchronicznie; skryptom dodaj "
                "defer/async albo przenieś je na koniec dokumentu."
                if kind == "stylesheet"
                else "Dodaj do skryptów atrybut defer lub async albo wczytuj je po renderowaniu.",
                subcategory="Zasoby blokujące",
                source=_SOURCES[run.source],
                occurrences=[_item_occurrence(item) for item in items],
            )
        )
    return results


def _unused(
    run: LabRun, audit_id: str, rule: str, label: str, warn_severity: Severity
) -> RuleResult | None:
    audit = run.audit(audit_id)
    if audit is None:
        return None
    saving = audit.savings_bytes or 0
    if saving >= 50 * KIB:
        status, severity = RuleStatus.WARNING, warn_severity
    elif saving >= 20 * KIB:
        status, severity = RuleStatus.INFO, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    return _result(
        rule,
        f"Nieużywany kod {label}",
        f"Kod {label} pobierany, ale nieużywany podczas wczytywania strony. Progi aplikacji: "
        "≥ 50 KB – ostrzeżenie, ≥ 20 KB – informacja.",
        status,
        severity,
        f"Nieużywany kod {label}: {format_bytes(saving)} do oszczędzenia{_mode_note(run)}.",
        f"Usuń nieużywany kod {label} albo dziel go na części wczytywane tylko tam, gdzie są "
        "potrzebne.",
        subcategory="JavaScript" if label == "JavaScript" else "CSS",
        source=_SOURCES[run.source],
        occurrences=[_item_occurrence(item) for item in audit.items]
        if status is not RuleStatus.PASS
        else (),
    )


def _size_result(
    run: LabRun,
    resource_type: str,
    rule: str,
    title: str,
    warn: int,
    info: int,
    subcategory: str,
    recommendation: str,
) -> RuleResult | None:
    group = run.group(resource_type)
    if group is None:
        return None
    size = group.transfer_bytes
    if size >= warn:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif size >= info:
        status, severity = RuleStatus.INFO, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    largest = [r for r in run.resources if r.resource_type == resource_type][:5]
    return _result(
        rule,
        title,
        f"Łączny transfer zasobów tego typu. Progi aplikacji (heurystyka): ≥ {format_bytes(warn)} "
        f"– ostrzeżenie, ≥ {format_bytes(info)} – informacja.",
        status,
        severity,
        f"{group.requests} {plural_pl(group.requests, 'plik', 'pliki', 'plików')}, łącznie "
        f"{format_bytes(size)}{_mode_note(run)}.",
        recommendation,
        subcategory=subcategory,
        source=_SOURCES[run.source],
        occurrences=[
            Occurrence(r.url, note=f"transfer {format_bytes(r.transfer_bytes)}") for r in largest
        ]
        if status is not RuleStatus.PASS
        else (),
    )


def _large_images(run: LabRun) -> RuleResult | None:
    images = [r for r in run.resources if r.resource_type == "image"]
    if run.group("image") is None and not images:
        return None
    large = [r for r in images if (r.transfer_bytes or 0) >= 300 * KIB]
    huge = [r for r in large if (r.transfer_bytes or 0) >= MIB]
    if huge:
        status, severity = RuleStatus.WARNING, Severity.HIGH
    elif large:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    return _result(
        "perf.large_images",
        "Bardzo duże obrazy",
        "Pojedyncze obrazy o dużym transferze. Progi aplikacji: ≥ 300 KB – ostrzeżenie, ≥ 1 MB "
        "– ostrzeżenie o wysokiej ważności.",
        status,
        severity,
        f"Obrazy ≥ 300 KB: {len(large)} (w tym ≥ 1 MB: {len(huge)}){_mode_note(run)}."
        if large
        else f"Brak obrazów ≥ 300 KB{_mode_note(run)}.",
        "Zmniejsz wymiary obrazów do wyświetlanych, użyj kompresji i formatów WebP/AVIF.",
        subcategory="Obrazy",
        source=_SOURCES[run.source],
        occurrences=[
            Occurrence(r.url, note=f"transfer {format_bytes(r.transfer_bytes)}") for r in large
        ],
    )


def _image_delivery(run: LabRun) -> RuleResult | None:
    audit = run.audit("image-delivery-insight")
    if audit is None:
        for legacy in ("modern-image-formats", "uses-optimized-images", "uses-responsive-images"):
            audit = run.audit(legacy)
            if audit is not None:
                break
    if audit is None:
        return None
    saving = audit.savings_bytes or 0
    if saving >= 100 * KIB:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif saving > 0 and audit.failed:
        status, severity = RuleStatus.INFO, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    return _result(
        "perf.image_delivery",
        "Nieoptymalne obrazy (format, kompresja, wymiary)",
        "Lighthouse szacuje, ile danych można oszczędzić dzięki nowoczesnym formatom (WebP, "
        "AVIF), lepszej kompresji i obrazom dopasowanym do wyświetlanego rozmiaru. Próg "
        "aplikacji: ≥ 100 KB – ostrzeżenie.",
        status,
        severity,
        f"Możliwa oszczędność: {format_bytes(saving)}{_mode_note(run)}."
        if saving
        else f"Obrazy są dostarczane optymalnie{_mode_note(run)}.",
        "Serwuj obrazy w WebP/AVIF, kompresuj je i dopasuj wymiary (srcset, sizes).",
        subcategory="Obrazy",
        source=_SOURCES[run.source],
        occurrences=[_item_occurrence(item) for item in audit.items]
        if status is not RuleStatus.PASS
        else (),
    )


def _fonts(run: LabRun) -> RuleResult | None:
    group = run.group("font")
    display = run.audit("font-display-insight")
    if group is None and display is None:
        return None
    files = group.requests if group else 0
    problems = []
    status, severity = RuleStatus.PASS, Severity.LOW
    if files >= 5:
        status, severity = RuleStatus.WARNING, Severity.LOW
        problems.append(f"{files} {plural_pl(files, 'plik', 'pliki', 'plików')} czcionek")
    if display is not None and display.failed and display.items:
        if status is RuleStatus.PASS:
            status = RuleStatus.INFO
        problems.append(f"czcionki bez font-display: {len(display.items)}")
    message = "; ".join(problems) if problems else f"Pliki czcionek: {files}, font-display poprawne"
    return _result(
        "perf.fonts",
        "Czcionki (liczba plików i font-display)",
        "Wiele plików czcionek wydłuża ładowanie, a brak font-display może ukrywać tekst do czasu "
        "wczytania czcionki. Próg aplikacji: ≥ 5 plików – ostrzeżenie.",
        status,
        severity,
        message + _mode_note(run) + ".",
        "Ogranicz liczbę krojów i odmian, używaj WOFF2, ustaw font-display: swap lub optional.",
        subcategory="Czcionki",
        source=_SOURCES[run.source],
        occurrences=[_item_occurrence(item) for item in display.items]
        if display is not None and display.failed
        else (),
    )


def _third_party(run: LabRun) -> RuleResult | None:
    group = run.group("third-party")
    if group is None and not run.third_parties:
        return None
    transfer = group.transfer_bytes if group else sum(p.transfer_bytes for p in run.third_parties)
    requests = group.requests if group else sum(p.requests for p in run.third_parties)
    blocking = sum(party.main_thread_ms for party in run.third_parties)
    if transfer >= 500 * KIB or blocking >= 250:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif requests >= 15:
        status, severity = RuleStatus.WARNING, Severity.LOW
    elif requests:
        status, severity = RuleStatus.INFO, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    return _result(
        "perf.third_party",
        "Zasoby zewnętrzne (third party)",
        "Skrypty i pliki z innych domen (analityka, reklamy, widżety) zwiększają transfer i pracę "
        "przeglądarki. Progi aplikacji: ≥ 500 KB lub ≥ 250 ms wątku głównego – ostrzeżenie "
        "(średnia), ≥ 15 żądań – ostrzeżenie (niska).",
        status,
        severity,
        f"Żądania zewnętrzne: {requests}, transfer {format_bytes(transfer)}, wątek główny "
        f"{format_ms(blocking)}{_mode_note(run)}.",
        "Usuń zbędne skrypty zewnętrzne, a pozostałe wczytuj z opóźnieniem (async, po interakcji).",
        subcategory="Zasoby zewnętrzne",
        source=_SOURCES[run.source],
        occurrences=[
            Occurrence(
                party.entity,
                note=f"transfer {format_bytes(party.transfer_bytes)}, wątek główny "
                f"{format_ms(party.main_thread_ms)}",
            )
            for party in run.third_parties
        ],
    )


def _total_transfer(run: LabRun) -> RuleResult | None:
    total = run.transfer_bytes
    if total is None:
        return None
    if total >= 5 * MIB:
        status, severity = RuleStatus.WARNING, Severity.HIGH
    elif total >= int(2.5 * MIB):
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif total >= int(1.6 * MIB):
        status, severity = RuleStatus.INFO, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    return _result(
        "perf.total_transfer",
        "Całkowity transfer strony",
        "Suma danych przesłanych podczas wczytywania strony. Progi aplikacji: ≥ 5 MB – "
        "ostrzeżenie (wysoka), ≥ 2,5 MB – ostrzeżenie, ≥ 1,6 MB – informacja.",
        status,
        severity,
        f"Transfer {format_bytes(total)} w {run.request_count or 0} żądaniach{_mode_note(run)}.",
        "Zmniejsz obrazy i paczki JavaScript/CSS, usuń zbędne zasoby zewnętrzne.",
        subcategory="Zasoby",
        source=_SOURCES[run.source],
        occurrences=[
            Occurrence(r.url, note=f"transfer {format_bytes(r.transfer_bytes)}")
            for r in run.resources[:5]
        ]
        if status is not RuleStatus.PASS
        else (),
    )


def _server(run: LabRun) -> RuleResult | None:
    value = run.server_response_ms
    if value is None:
        return None
    status, severity = (
        (RuleStatus.WARNING, Severity.MEDIUM) if value > 600 else (RuleStatus.PASS, Severity.LOW)
    )
    return _result(
        "perf.server_response",
        "Czas odpowiedzi serwera (dokument główny)",
        "Czas oczekiwania na odpowiedź serwera na żądanie dokumentu HTML. Powyżej 600 ms – "
        "ostrzeżenie (próg Lighthouse).",
        status,
        severity,
        f"Odpowiedź serwera: {format_ms(value)}{_mode_note(run)}.",
        "Włącz pamięć podręczną stron, zoptymalizuj zapytania do bazy i rozważ CDN.",
        subcategory="Serwer",
        source=_SOURCES[run.source],
    )


def _lcp_lazy(run: LabRun) -> RuleResult | None:
    if run.lcp_lazy_loaded is not True:
        return None
    occurrences = []
    if run.lcp_element is not None:
        occurrences.append(
            Occurrence(run.lcp_element.snippet, note="element LCP", selector=run.lcp_element.label)
        )
    return _result(
        "perf.lcp_lazy",
        "Obraz LCP ładowany leniwie",
        'Największy element strony (LCP) ma loading="lazy", więc przeglądarka wczytuje go '
        "z opóźnieniem.",
        RuleStatus.WARNING,
        Severity.MEDIUM,
        f'Obraz LCP ma loading="lazy"{_mode_note(run)}.',
        'Usuń loading="lazy" z obrazu LCP i dodaj mu fetchpriority="high".',
        subcategory="Obrazy",
        source=_SOURCES[run.source],
        occurrences=occurrences,
    )


# --- przeglądarka (bez Lighthouse) ------------------------------------------------------------


def lazy_loading_result(snapshot: BrowserSnapshot) -> RuleResult | None:
    if not snapshot.images:
        return None
    candidates = [
        image
        for image in snapshot.images
        if image.below_fold
        and image.loading.lower() != "lazy"
        and (
            (image.transfer_bytes or 0) >= 30 * KIB
            or image.natural_width * image.natural_height >= 400 * 300
        )
    ]
    total = sum(image.transfer_bytes or 0 for image in candidates)
    if total >= 100 * KIB:
        status, severity = RuleStatus.WARNING, Severity.MEDIUM
    elif candidates:
        status, severity = RuleStatus.WARNING, Severity.LOW
    else:
        status, severity = RuleStatus.PASS, Severity.LOW
    height = snapshot.viewport[1]
    return _result(
        "perf.lazy_loading",
        "Leniwe ładowanie obrazów poza pierwszym ekranem",
        f"Obrazy poniżej pierwszego ekranu (widok {snapshot.viewport[0]}×{height} px w "
        'przeglądarce) bez loading="lazy" są pobierane od razu. Liczone są obrazy ≥ 30 KB albo '
        "≥ 400×300 px. Łącznie ≥ 100 KB – ostrzeżenie (średnia).",
        status,
        severity,
        f'Obrazy poza pierwszym ekranem bez loading="lazy": {len(candidates)} '
        f"({format_bytes(total)})."
        if candidates
        else "Obrazy poza pierwszym ekranem są ładowane leniwie albo są małe.",
        'Dodaj loading="lazy" do obrazów poniżej pierwszego ekranu (nie do obrazu LCP).',
        subcategory="Obrazy",
        source=IssueSource.BROWSER,
        occurrences=[
            Occurrence(
                image.url,
                note=f"{round(image.top)} px od góry, {image.natural_width}×{image.natural_height}"
                f" px, transfer {format_bytes(image.transfer_bytes)}",
            )
            for image in candidates
        ],
    )


def _browser_render_blocking(snapshot: BrowserSnapshot) -> list[RuleResult]:
    types = {resource.url: resource.resource_type for resource in snapshot.resources}
    results = []
    for kind, label, rule in (
        ("stylesheet", "CSS", "perf.render_blocking_css"),
        ("script", "JavaScript", "perf.render_blocking_js"),
    ):
        urls = [
            url
            for url in snapshot.render_blocking
            if (types.get(url) or ("stylesheet" if ".css" in url.lower() else "script")) == kind
        ]
        results.append(
            _result(
                rule,
                f"{label} blokujący renderowanie",
                f"Pliki {label} oznaczone przez przeglądarkę jako blokujące renderowanie "
                "(bez Lighthouse – bez szacunku opóźnienia).",
                RuleStatus.INFO if urls else RuleStatus.PASS,
                Severity.LOW,
                f"Zasoby {label} blokujące renderowanie: {len(urls)} (pomiar w przeglądarce)."
                if urls
                else f"Brak zasobów {label} blokujących renderowanie (pomiar w przeglądarce).",
                "Wczytuj skrypty z defer/async, a krytyczny CSS wstaw bezpośrednio.",
                subcategory="Zasoby blokujące",
                source=IssueSource.BROWSER,
                occurrences=[Occurrence(url) for url in urls],
            )
        )
    return results


# --- dane rzeczywistych użytkowników ---------------------------------------------------------


def field_result(field: FieldData, form_factor: FormFactor) -> RuleResult:
    ratings = {
        key: field.metrics[key].rating for key in ("lcp", "inp", "cls") if key in field.metrics
    }
    if any(rating is Rating.POOR for rating in ratings.values()):
        status, severity, verdict = RuleStatus.ERROR, Severity.HIGH, "niezaliczone"
    elif any(rating is Rating.NEEDS_IMPROVEMENT for rating in ratings.values()):
        status, severity, verdict = RuleStatus.WARNING, Severity.MEDIUM, "wymagają poprawy"
    elif ratings:
        status, severity, verdict = RuleStatus.PASS, Severity.LOW, "zaliczone"
    else:
        status, severity, verdict = RuleStatus.INFO, Severity.LOW, "niepełne dane"
    parts = [
        f"{METRICS[key].short} {format_metric(key, field.metrics[key].percentile)} "
        f"({field.metrics[key].rating.label.lower()})"
        for key in ("lcp", "inp", "cls")
        if key in field.metrics
    ]
    scope = "dla tego adresu" if field.scope == "url" else "dla całej domeny (brak danych adresu)"
    return _result(
        f"perf.field.{form_factor.value}.cwv",
        f"Core Web Vitals – dane rzeczywistych użytkowników ({form_factor.label})",
        "75. percentyl pomiarów użytkowników Chrome z ostatnich 28 dni (Chrome UX Report) "
        "pobrany z PageSpeed Insights. Ocena: wszystkie metryki LCP, INP i CLS dobre – zaliczone.",
        status,
        severity,
        f"Core Web Vitals {verdict} {scope}: " + "; ".join(parts) + f". Okres: {field.period}.",
        "Popraw metryki z oceną „słaby” – dane pochodzą od rzeczywistych użytkowników.",
        subcategory="Core Web Vitals (użytkownicy)",
        source=IssueSource.PAGESPEED,
    )


# --- całość ------------------------------------------------------------------------------------


def _preferred(performance: PagePerformance) -> LabRun | None:
    for mode in (FormFactor.MOBILE, FormFactor.DESKTOP):
        run = performance.lab_run(mode)
        if run is not None and run.ok:
            return run
    return None


def _tool_problem(performance: PagePerformance) -> RuleResult | None:
    errors = [f"{mode.label}: {run.error}" for mode, run in performance.lab.items() if not run.ok]
    if performance.tool_error:
        errors.insert(0, performance.tool_error)
    if not errors:
        return None
    return _result(
        "perf.lighthouse",
        "Pomiar Lighthouse",
        "Pomiar laboratoryjny lokalnym Lighthouse. Gdy się nie udał, metryki strony nie są "
        "oceniane (nie zgadujemy wartości).",
        RuleStatus.UNVERIFIABLE,
        Severity.MEDIUM,
        " ".join(dict.fromkeys(errors)),
        "Sprawdź konfigurację narzędzi w Ustawieniach (Node.js, Lighthouse, Chromium) i dostęp "
        "do strony.",
        subcategory="Narzędzia",
        source=IssueSource.LIGHTHOUSE,
    )


def performance_results(performance: PagePerformance) -> list[RuleResult]:
    """Wszystkie wyniki sprawdzeń wydajności strony (dla modes z ``performance.modes``)."""
    results: list[RuleResult] = []
    problem = _tool_problem(performance)
    if problem is not None:
        results.append(problem)
    for mode in performance.modes:
        run = performance.lab_run(mode)
        if run is not None and run.ok:
            for result in (
                _score_result(run),
                *(_metric_result(run, key) for key in ("lcp", "cls", "tbt", "fcp", "si")),
                _main_thread_result(run),
            ):
                if result is not None:
                    results.append(result)
        field = performance.field(mode)
        if field is not None:
            results.append(field_result(field, mode))
    preferred = _preferred(performance)
    if preferred is not None:
        results.extend(_render_blocking(preferred))
        extra: Iterable[RuleResult | None] = (
            _server(preferred),
            _unused(
                preferred, "unused-javascript", "perf.unused_js", "JavaScript", Severity.MEDIUM
            ),
            _unused(preferred, "unused-css-rules", "perf.unused_css", "CSS", Severity.LOW),
            _size_result(
                preferred,
                "script",
                "perf.js_size",
                "Dużo JavaScript",
                MIB,
                500 * KIB,
                "JavaScript",
                "Usuń nieużywane biblioteki, dziel kod na części i wczytuj je dopiero, gdy są "
                "potrzebne.",
            ),
            _size_result(
                preferred,
                "stylesheet",
                "perf.css_size",
                "Dużo CSS",
                200 * KIB,
                100 * KIB,
                "CSS",
                "Usuń nieużywane style, podziel CSS na krytyczny i resztę, minifikuj pliki.",
            ),
            _large_images(preferred),
            _image_delivery(preferred),
            _lcp_lazy(preferred),
            _fonts(preferred),
            _third_party(preferred),
            _total_transfer(preferred),
        )
        results.extend(result for result in extra if result is not None)
    elif performance.browser is not None:
        results.extend(_browser_render_blocking(performance.browser))
    if performance.browser is not None:
        lazy = lazy_loading_result(performance.browser)
        if lazy is not None:
            results.append(lazy)
    return results
