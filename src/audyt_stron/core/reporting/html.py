"""Etap 17: samodzielny raport HTML z ``ReportDocument``.

Jeden plik bez zasobów zewnętrznych: CSS i wykresy SVG są osadzone, logo jest obrazem
``data:``, raport nie zawiera JavaScriptu. Nagłówek CSP (``default-src 'none'``) blokuje skrypty
i pobieranie czegokolwiek z sieci – nawet gdyby jakiś tekst ominął escapowanie. Każdy tekst z
dokumentu przechodzi przez ``html.escape``; adresy stają się linkami tylko dla http(s).
Ten sam HTML służy do druku i PDF (arkusz ``@media print``).
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Sequence

from audyt_stron.core.reporting.builder import format_date, format_datetime, format_duration
from audyt_stron.core.reporting.models import (
    ReportAI,
    ReportCategory,
    ReportChart,
    ReportComparison,
    ReportDelta,
    ReportDocument,
    ReportFact,
    ReportFinding,
    ReportHighlight,
    ReportKind,
    ReportPage,
    ReportSection,
)
from audyt_stron.core.text import plural_pl
from audyt_stron.paths import RESOURCES_DIR

CSS_DIR = RESOURCES_DIR / "report"
CSS_PATH = CSS_DIR / "report.css"
CSP = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; "
    "base-uri 'none'; form-action 'none'"
)
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_CSS_CACHE: dict[str, str] = {}


def stylesheet(name: str = "report.css") -> str:
    """Arkusz z ``resources/report`` (wczytywany raz) – osadzany w raporcie, bez sieci."""
    if name not in _CSS_CACHE:
        _CSS_CACHE[name] = (CSS_DIR / name).read_text(encoding="utf-8")
    return _CSS_CACHE[name]


def _css() -> str:
    return stylesheet("report.css")


def e(value: object) -> str:
    """Escapowanie tekstu i atrybutów HTML (także cudzysłowów)."""
    return html.escape("" if value is None else str(value), quote=True)


def _href(address: str) -> str | None:
    lowered = address.strip().lower()
    if lowered.startswith(("http://", "https://")):
        return e(address.strip())
    return None


def link(address: str, text: str | None = None) -> str:
    label = e(text if text is not None else address)
    href = _href(address)
    if href is None:
        return f'<span class="url">{label}</span>'
    return f'<a class="url" href="{href}" rel="noopener noreferrer" target="_blank">{label}</a>'


def safe_color(value: str, default: str) -> str:
    return value if _HEX.match(value or "") else default


def _plural(count: int, one: str, few: str, many: str) -> str:
    return f"{count} {plural_pl(count, one, few, many)}"


def _badge(text: str, tone: str = "") -> str:
    return f'<span class="badge {e(tone)}">{e(text)}</span>'


def _dash(value: object) -> str:
    return "—" if value is None else e(value)


def _card(title: str, content: str, *, title_class: str = "") -> str:
    cls = f' class="{e(title_class)}"' if title_class else ""
    return f'<div class="card"><h3{cls}>{e(title)}</h3>{content}</div>'


_PRIORITY_TONE = {"p1": "bad", "p2": "warn", "p3": "blue", "p4": ""}
_SEVERITY_TONE = {"critical": "bad", "high": "warn", "medium": "blue", "low": ""}


def _priority_badge(item: ReportFinding) -> str:
    return _badge(item.priority_label.split()[0], _PRIORITY_TONE.get(item.priority, ""))


def _score(value: int | None, tone: str) -> str:
    if value is None:
        return '<span class="score none">brak danych</span>'
    return f'<span class="score {e(tone)}">{value}/100</span>'


def _fact_row(item: ReportFact) -> str:
    wide = ' class="wide"' if len(item.value) > 40 else ""
    return (
        f'<div{wide}><dt>{e(item.label)}</dt><dd class="{e(item.tone)}">{e(item.value)}</dd></div>'
    )


def _facts(items: Sequence[ReportFact]) -> str:
    if not items:
        return ""
    return f'<dl class="facts">{"".join(_fact_row(item) for item in items)}</dl>'


def _chart(chart: ReportChart | None, *, heading: bool = True) -> str:
    if chart is None:
        return ""
    title = f"<h3>{e(chart.title)}</h3>" if heading else ""
    # SVG pochodzi z rendererów wykresów, które escapują każdy tekst (charts.render_svg).
    return (
        f'<figure class="chart" id="chart-{e(chart.key)}">{title}{chart.svg}'
        f'<figcaption class="sr-caption">{e(chart.description)}</figcaption></figure>'
    )


def _section(
    ident: str,
    title: str,
    body: str,
    *,
    intro: str = "",
    page_start: bool = False,
    extra_class: str = "",
) -> str:
    cls = "block page-start" if page_start else "block"
    if extra_class:
        cls += f" {extra_class}"
    intro_html = f"<p>{e(intro)}</p>" if intro else ""
    return (
        f'<section class="{cls}" id="{e(ident)}"><div class="section-head"><div>'
        f"<h2>{e(title)}</h2>{intro_html}</div></div>{body}</section>"
    )


# --- problemy ------------------------------------------------------------------------------------


def _finding(item: ReportFinding, document: ReportDocument, *, anchor: bool = True) -> str:
    settings = document.settings
    badges = [
        _badge(item.priority_label, _PRIORITY_TONE.get(item.priority, "")),
        _badge(f"Ważność: {item.severity_label}", _SEVERITY_TONE.get(item.severity, "")),
        _badge(item.category_label, "accent"),
    ]
    if item.quick_win:
        badges.append(_badge("Quick Win", "good"))
    if item.manual_review:
        badges.append(_badge("Wymaga ręcznej weryfikacji", "warn"))
    kv = [
        ("Nakład pracy", item.effort_label),
        ("Wpływ", ", ".join(item.impacts) or "—"),
        ("Pewność", item.confidence_label or "—"),
        ("Dotknięte strony", str(item.affected_pages)),
        ("Wystąpienia", str(item.occurrences)),
        ("Zakres", item.scope_label),
        ("Źródło", item.source_label),
        ("Status", item.status_label),
    ]
    if settings.show_technical_details:
        kv.append(("Reguła", item.rule_id))
    kv_html = "".join(f"<div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>" for label, value in kv)
    urls = ""
    if item.urls:
        entries = "".join(f"<li>{link(url)}</li>" for url in item.urls)
        more = (
            f'<li class="muted">… i {item.urls_omitted} kolejnych adresów</li>'
            if item.urls_omitted
            else ""
        )
        urls = f'<div class="label">Adresy</div><ul class="urls">{entries}{more}</ul>'
    evidence = ""
    if item.evidence:
        rows = []
        for entry in item.evidence:
            parts = []
            if entry.detail:
                parts.append(e(entry.detail))
            if entry.url and entry.url not in item.urls:
                parts.append(f'<span class="small muted">{link(entry.url)}</span>')
            if entry.selector:
                parts.append(f'<code class="small">{e(entry.selector)}</code>')
            if entry.line is not None:
                parts.append(f'<span class="small muted">wiersz {entry.line}</span>')
            snippet = f'<pre class="snippet">{e(entry.snippet)}</pre>' if entry.snippet else ""
            rows.append(f"<li>{' · '.join(parts)}{snippet}</li>")
        more = (
            f'<li class="muted">… i {item.evidence_omitted} kolejnych dowodów</li>'
            if item.evidence_omitted
            else ""
        )
        evidence = f'<div class="label">Dowody</div><ul class="evidence">{"".join(rows)}{more}</ul>'
    ident = f' id="{e(item.anchor)}"' if anchor else ""
    return (
        f'<article class="finding"{ident}><div class="badges">{"".join(badges)}</div>'
        f'<h3>{e(item.title)}</h3><div class="cols"><div>'
        f'<div class="label">Dlaczego to ma znaczenie</div><p>{e(item.description)}</p></div>'
        f'<div><div class="label">Rekomendacja</div><p>{e(item.recommendation)}</p></div></div>'
        f'<dl class="kv">{kv_html}</dl>{urls}{evidence}</article>'
    )


def _short(text: str, limit: int = 320) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _finding_compact(item: ReportFinding, *, anchor: bool = True) -> str:
    """Zwięzła karta problemu (szczegóły pozostałych problemów i Quick Wins spoza Top)."""
    badges = [
        _priority_badge(item),
        _badge(f"Ważność: {item.severity_label}", _SEVERITY_TONE.get(item.severity, "")),
        _badge(item.category_label, "accent"),
    ]
    if item.quick_win:
        badges.append(_badge("Quick Win", "good"))
    meta = (
        f"Nakład: {item.effort_label} · Wpływ: {', '.join(item.impacts) or '—'} · "
        f"{_plural(item.affected_pages, 'strona', 'strony', 'stron')} · "
        f"Źródło: {item.source_label}"
    )
    urls = ""
    if item.urls:
        shown = item.urls[:3]
        hidden = len(item.urls) - len(shown) + item.urls_omitted
        entries = "".join(f"<li>{link(url)}</li>" for url in shown)
        more = f'<li class="muted">… i {hidden} kolejnych adresów</li>' if hidden else ""
        urls = f'<ul class="urls">{entries}{more}</ul>'
    ident = f' id="{e(item.anchor)}"' if anchor else ""
    return (
        f'<article class="finding compact"{ident}><div class="badges">{"".join(badges)}</div>'
        f"<h3>{e(item.title)}</h3><p>{e(_short(item.description))}</p>"
        f"<p><b>Rekomendacja:</b> {e(_short(item.recommendation))}</p>"
        f'<div class="meta-line">{e(meta)}</div>{urls}</article>'
    )


def _finding_rows(items: Sequence[ReportFinding], detail_ids: set[str]) -> str:
    rows = []
    for index, item in enumerate(items, 1):
        title = e(item.title)
        if item.anchor in detail_ids:
            title = f'<a href="#{e(item.anchor)}">{title}</a>'
        rows.append(
            f'<tr><td class="num">{index}</td><td>{_priority_badge(item)}</td>'
            f"<td>{e(item.severity_label)}</td><td>{e(item.category_label)}</td>"
            f'<td class="wrap">{title}</td><td class="num">{item.affected_pages}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table><thead><tr><th class="num">#</th><th>Priorytet</th>'
        '<th>Ważność</th><th>Kategoria</th><th>Problem</th><th class="num">Strony</th></tr>'
        f"</thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


# --- części raportu ------------------------------------------------------------------------------


def _cover(document: ReportDocument) -> str:
    meta = document.meta
    settings = document.settings
    branding = settings.branding
    brand_parts = []
    if settings.logo is not None:
        brand_parts.append(f'<img src="{e(settings.logo.data_uri)}" alt="Logo">')
    company = branding.company_name or meta.client_name
    if company:
        brand_parts.append(f"<span>{e(company)}</span>")
    brand = f'<div class="brand">{"".join(brand_parts)}</div>' if brand_parts else "<div></div>"
    target = link(meta.target_url, meta.target) if meta.target_url else e(meta.target)
    rows = [
        ("Data audytu", format_datetime(meta.finished_at)),
        ("Typ audytu", meta.audit_kind_label),
        ("Przeanalizowane strony", str(meta.analysed_pages)),
        ("Czas audytu", format_duration(meta.duration_s)),
        ("Wersja aplikacji (audyt)", meta.audit_app_version),
        ("Metodologia scoringu", meta.scoring_version),
    ]
    if meta.skipped_pages:
        rows.append(("Pominięte adresy", str(meta.skipped_pages)))
    if meta.client_name:
        rows.append(("Klient", meta.client_name))
    if meta.project_name:
        rows.append(("Projekt", meta.project_name))
    if meta.author:
        rows.append(("Autor raportu", meta.author))
    rows.append(("Wygenerowano", format_datetime(meta.generated_at)))
    meta_html = "".join(
        f"<div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>" for label, value in rows
    )
    partial = (
        '<div class="partial">Audyt został przerwany – raport opisuje wynik częściowy.</div>'
        if meta.partial
        else ""
    )
    gauge = document.chart("overall")
    gauge_html = f'<div class="gauge">{gauge.svg}</div>' if gauge else ""
    return (
        f'<header class="cover" id="top"><div class="cover-top">{brand}'
        f'<span class="eyebrow">{e(meta.title)}</span></div>'
        f'<div class="cover-grid"><div><span class="eyebrow">Audytowanie Stron</span>'
        f'<h1>{e(meta.site_name)}</h1><div class="target">{target}</div>'
        f'<p class="headline" style="margin-top:18px">{e(document.headline)}</p>'
        f'<dl class="meta">{meta_html}</dl>{partial}</div>{gauge_html}</div></header>'
    )


def _toc(entries: Sequence[tuple[str, str]]) -> str:
    items = "".join(f'<li><a href="#{e(ident)}">{e(title)}</a></li>' for ident, title in entries)
    return f'<nav class="toc" aria-label="Spis treści"><h4>Spis treści</h4><ol>{items}</ol></nav>'


def _stats(document: ReportDocument) -> str:
    values: list[tuple[str, str]] = [(str(item.value), item.label) for item in document.priorities]
    values.append((str(document.quick_win_count), "Quick Wins"))
    values.append((str(document.manual_review_count), "Do ręcznej weryfikacji"))
    cells = "".join(f'<div class="stat"><b>{e(a)}</b><span>{e(b)}</span></div>' for a, b in values)
    return f'<div class="stats">{cells}</div>'


def _summary(document: ReportDocument) -> str:
    strengths = "".join(f"<li>{e(item)}</li>" for item in document.strengths) or (
        '<li class="muted">Brak wyróżnionych mocnych stron.</li>'
    )
    areas = "".join(f"<li>{e(item)}</li>" for item in document.improvement_areas) or (
        '<li class="muted">Nie wykryto problemów wymagających priorytetowej poprawy.</li>'
    )
    notes = "".join(f'<p class="note">{e(note)}</p>' for note in document.notes)
    body = (
        f'<div class="card"><p class="headline">{e(document.headline)}</p>'
        f"<p>{e(document.summary_text)}</p>{_stats(document)}{notes}</div>"
        f'<div class="grid-2"><div class="card" id="strengths"><h3>Mocne strony</h3>'
        f'<ul class="compact-list">{strengths}</ul></div>'
        f'<div class="card"><h3>Najważniejsze obszary do poprawy</h3>'
        f'<ul class="compact-list">{areas}</ul></div></div>'
    )
    return _section("summary", "Executive Summary", body)


def _category_tile(item: ReportCategory) -> str:
    value = str(item.score) if item.score is not None else "—"
    band = item.quality_label if item.available else "brak danych"
    cls = "category" if item.available else "category nodata"
    return (
        f'<div class="{cls}"><span class="name">{e(item.label)}</span>'
        f'<b class="score {e(item.tone)}">{e(value)}</b>'
        f'<span class="band muted">{e(band)}</span></div>'
    )


def _scores(document: ReportDocument) -> str:
    tiles = "".join(_category_tile(item) for item in document.categories)
    rows = "".join(
        f"<tr><td>{e(item.label)}</td><td>{_score(item.score, item.tone)}</td>"
        f"<td>{e(item.quality_label or '—')}</td><td>{e(item.availability_label)}</td>"
        f'<td class="num">{round(item.weight * 100)}%</td></tr>'
        for item in document.categories
    )
    table = (
        '<div class="table-wrap"><table><thead><tr><th>Kategoria</th><th>Wynik</th>'
        '<th>Klasa jakości</th><th>Dane</th><th class="num">Waga w wyniku</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )
    body = (
        f'<div class="categories">{tiles}</div>'
        f'<div class="card">{_chart(document.chart("categories"))}</div>'
        f'<div class="grid-2"><div class="card">{_chart(document.chart("priorities"))}</div>'
        f'<div class="card">{_chart(document.chart("severity"))}</div></div>'
        f'<div class="card">{table}</div>'
    )
    return _section(
        "scores",
        "Wyniki kategorii i wykresy",
        body,
        intro="Skala 0–100. Kategoria bez danych nie jest liczona jako 0 i nie wpływa na wynik "
        "ogólny.",
    )


def _problems(document: ReportDocument) -> str:
    if not document.top_problems:
        body = '<div class="card"><p>Nie wykryto problemów wymagających poprawy.</p></div>'
    else:
        body = "".join(_finding(item, document) for item in document.top_problems)
    return _section(
        "problems",
        "Najważniejsze problemy",
        body,
        intro="Problemy o największym wpływie – w kolejności priorytetu (P1 → P4).",
        page_start=True,
    )


def _quick_wins(document: ReportDocument) -> str:
    top = {item.anchor for item in document.top_problems}
    if not document.quick_wins:
        body = '<div class="card"><p>Brak zadań oznaczonych jako Quick Win.</p></div>'
    else:
        parts = []
        for item in document.quick_wins:
            if item.anchor in top:
                parts.append(
                    f'<div class="card"><div class="badges">{_badge(item.priority_label)}'
                    f'{_badge("Quick Win", "good")}</div><h3><a href="#{e(item.anchor)}">'
                    f"{e(item.title)}</a></h3><p>{e(item.recommendation)}</p></div>"
                )
            else:
                parts.append(_finding_compact(item))
        body = "".join(parts)
    return _section(
        "quick-wins",
        "Quick Wins",
        body,
        intro="Zmiany o niskim nakładzie pracy i zauważalnym efekcie.",
    )


def _plan(document: ReportDocument) -> str:
    cards = []
    for stage in document.plan:
        if stage.items:
            entries = "".join(
                f"<li>{_priority_badge(item)} "
                f'{e(item.title)} <span class="muted small">· {e(item.effort_label)} · '
                f"{_plural(item.affected_pages, 'strona', 'strony', 'stron')}</span></li>"
                for item in stage.items
            )
            more = (
                f'<li class="muted">… i {stage.total - len(stage.items)} kolejnych</li>'
                if stage.total > len(stage.items)
                else ""
            )
            content = f'<ul class="compact-list">{entries}{more}</ul>'
        else:
            content = '<p class="muted">Brak pozycji.</p>'
        cards.append(
            f'<div class="card"><h3>{e(stage.title)} ({stage.total})</h3>'
            f'<p class="muted small">{e(stage.description)}</p>{content}</div>'
        )
    if document.manual_review_total and document.settings.show_manual_review:
        cards.append(
            f'<div class="card"><h3>Ręczna weryfikacja ({document.manual_review_total})</h3>'
            '<p class="muted small">Elementy, których automat nie może rozstrzygnąć – lista w '
            'sekcji <a href="#manual-review">Ręczna weryfikacja</a>.</p></div>'
        )
    return _section(
        "plan",
        "Plan napraw",
        "".join(cards),
        intro="Rekomendowana kolejność działań według zapisanych priorytetów.",
    )


def _coverage(document: ReportDocument) -> str:
    rows = "".join(
        f"<tr><td>{e(item.label)}</td><td>{e(item.status_label)}</td>"
        f'<td class="num">{e(item.pages if item.pages is not None else "—")}</td>'
        f'<td class="wrap">{e(item.detail or "—")}</td></tr>'
        for item in document.coverage
    )
    scope = _facts([ReportFact(label, value) for label, value in document.meta.scope])
    body = (
        f'<div class="card">{_chart(document.chart("coverage"))}</div>'
        '<div class="card"><div class="table-wrap"><table><thead><tr><th>Obszar</th>'
        '<th>Dane</th><th class="num">Strony</th><th>Szczegóły</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></div>"
    )
    if scope:
        body += f'<div class="card"><h3>Parametry audytu</h3>{scope}</div>'
    return _section(
        "coverage",
        "Zakres audytu (coverage)",
        body,
        intro="Co zostało zmierzone, a czego zabrakło – brak danych jest pokazywany jawnie.",
    )


def _category_section(section: ReportSection, document: ReportDocument) -> str:
    category = section.category
    header = ""
    if category is not None:
        header = (
            f'<div class="badges">{_badge(category.availability_label)}</div>'
            f'<p class="headline">{e(section.title)}: {_score(category.score, category.tone)}'
            f"{' · ' + e(category.quality_label) if category.quality_label else ''}</p>"
        )
    note = f'<div class="callout warn">{e(section.note)}</div>' if section.note else ""
    charts = "".join(
        f'<div class="card">{_chart(document.chart(key))}</div>' for key in section.charts
    )
    extra = ""
    if section.key == "performance":
        extra = _performance_details(document)
    detail_ids = {item.anchor for item in (*document.top_problems, *document.finding_details)}
    if section.findings:
        more = (
            f'<p class="note">Pokazano {len(section.findings)} z {section.findings_total} '
            "problemów tej kategorii.</p>"
            if section.findings_total > len(section.findings)
            else ""
        )
        findings = (
            f'<div class="card"><h3>Problemy ({section.findings_total})</h3>'
            f"{_finding_rows(section.findings, detail_ids)}{more}</div>"
        )
    else:
        findings = (
            '<div class="card"><p class="muted">Brak wykrytych problemów w tej kategorii.</p></div>'
        )
    body = f'<div class="card">{header}{note}{_facts(section.facts)}</div>{charts}{extra}{findings}'
    return _section(section.key, section.title, body, intro=section.intro)


def _performance_details(document: ReportDocument) -> str:
    performance = document.performance
    if performance is None:
        return ""
    parts = []
    if performance.lab:
        rows = "".join(
            f"<tr><td>{e(item.label)}</td><td>{e(item.mode_label)}</td>"
            f'<td class="num">{e(item.display)}</td><td>{e(item.rating_label)}</td></tr>'
            for item in performance.lab
        )
        caption = " (mediana stron)" if performance.aggregated else ""
        parts.append(
            f'<div class="card"><h3>Metryki laboratoryjne{e(caption)}</h3><div class="table-wrap">'
            '<table><thead><tr><th>Metryka</th><th>Profil</th><th class="num">Wartość</th>'
            f"<th>Ocena</th></tr></thead><tbody>{rows}</tbody></table></div></div>"
        )
    if performance.field:
        rows = "".join(
            f"<tr><td>{e(item.label)}</td><td>{e(item.mode_label)}</td>"
            f'<td class="num">{e(item.display)}</td><td>{e(item.rating_label)}</td></tr>'
            for item in performance.field
        )
        parts.append(
            '<div class="card"><h3>Dane rzeczywistych użytkowników (CrUX)</h3>'
            '<div class="table-wrap">'
            '<table><thead><tr><th>Metryka</th><th>Profil</th><th class="num">Wartość</th>'
            f"<th>Ocena</th></tr></thead><tbody>{rows}</tbody></table></div></div>"
        )
    if performance.pages and document.is_site:
        headers = "".join(
            f'<th class="num">{e(label)}</th>' for label, _ in performance.pages[0].metrics
        )
        rows = "".join(
            f'<tr><td class="url">{link(item.url)}</td><td>{e(item.mode_label)}</td>'
            f'<td class="num">{e(item.score if item.score is not None else "—")}</td>'
            + "".join(f'<td class="num">{e(value)}</td>' for _label, value in item.metrics)
            + "</tr>"
            for item in performance.pages
        )
        more = (
            f'<p class="note">Pominięto {performance.pages_omitted} pomiarów.</p>'
            if performance.pages_omitted
            else ""
        )
        parts.append(
            '<div class="card"><h3>Pomiary stron</h3><div class="table-wrap"><table><thead><tr>'
            '<th class="col-url">Adres</th><th>Profil</th>'
            f'<th class="num">Score</th>{headers}</tr></thead>'
            f"<tbody>{rows}</tbody></table></div>{more}</div>"
        )
    return "".join(parts)


def _manual_review(document: ReportDocument) -> str:
    if not document.manual_review:
        return ""
    items = (
        '<div class="card"><ul class="manual-list">'
        + "".join(
            f"<li><b>{e(item.title)}</b>{e(_short(item.description, 260))} "
            f'<span class="muted small">· {e(item.category_label)} · '
            f"{_plural(item.affected_pages, 'strona', 'strony', 'stron')}</span>"
            f'<div class="small">Co sprawdzić: {e(_short(item.recommendation, 260))}</div></li>'
            for item in document.manual_review
        )
        + "</ul></div>"
    )
    more = (
        f'<p class="note">Pokazano {len(document.manual_review)} z '
        f"{document.manual_review_total} pozycji.</p>"
        if document.manual_review_total > len(document.manual_review)
        else ""
    )
    return _section(
        "manual-review",
        "Ręczna weryfikacja",
        items + more,
        intro="Kwestie, których narzędzia nie mogą jednoznacznie ocenić – wymagają sprawdzenia "
        "przez człowieka. Nie obniżają wyniku.",
    )


def _page_scores(page: ReportPage) -> dict[str, int | None]:
    return dict(page.category_scores)


def _pages(document: ReportDocument) -> str:
    if not document.is_site or not document.pages:
        return ""
    rows = []
    for page in document.pages:
        scores = _page_scores(page)

        def cell(key: str, scores: dict[str, int | None] = scores) -> str:
            value = scores.get(key)
            return e(value) if value is not None else '<span class="muted">—</span>'

        rows.append(
            f'<tr><td class="url">{link(page.url)}</td>'
            f'<td class="num">{e(page.status if page.status is not None else "—")}</td>'
            f'<td class="num">{_score(page.score, page.tone)}</td>'
            f'<td>{e(page.indexability)}</td><td class="num">{cell("performance")}</td>'
            f'<td class="num">{cell("accessibility")}</td><td class="num">{cell("ux")}</td>'
            f'<td class="num">{page.problems}</td>'
            f'<td class="wrap small">{e(page.top_issues[0]) if page.top_issues else "—"}</td></tr>'
        )
    table = (
        '<div class="table-wrap"><table><thead><tr><th class="col-url">Adres</th>'
        '<th class="num">HTTP</th>'
        '<th class="num">Wynik</th><th>Indeksowanie</th><th class="num">Perf.</th>'
        '<th class="num">A11y</th><th class="num">UX</th><th class="num">Problemy</th>'
        f"<th>Najważniejszy problem</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )
    note = (
        f'<p class="note">Pokazano {len(document.pages)} z {document.pages_total} adresów.</p>'
        if document.pages_total > len(document.pages)
        else ""
    )
    details = ""
    if document.page_details:
        cards = []
        for page in document.page_details:
            issues = "".join(f"<li>{e(title)}</li>" for title in page.top_issues) or (
                '<li class="muted">Brak problemów automatycznych.</li>'
            )
            error = f'<p class="muted small">Błąd: {e(page.error)}</p>' if page.error else ""
            cards.append(
                f'<div class="card"><h3 class="wrap">{link(page.url)}</h3>'
                f'<p class="small muted">HTTP {_dash(page.status)} · '
                f"wynik {_score(page.score, page.tone)} · {e(page.indexability)} · "
                f"{_plural(page.problems, 'problem', 'problemy', 'problemów')}</p>{error}"
                f'<ul class="compact-list">{issues}</ul></div>'
            )
        details = '<h3 style="margin:18px 0 10px">Strony z ważnymi problemami</h3>' + "".join(cards)
    body = f'<div class="card">{table}{note}</div>{details}'
    return _section(
        "pages",
        "Podstrony",
        body,
        intro="Wynik, status HTTP, indeksowanie i wyniki kategorii każdej przeanalizowanej strony.",
        page_start=True,
    )


def _findings(document: ReportDocument) -> str:
    detail_ids = {item.anchor for item in (*document.top_problems, *document.finding_details)}
    if not document.findings:
        body = '<div class="card"><p>Nie wykryto problemów automatycznych.</p></div>'
    else:
        note = (
            f'<p class="note">Pokazano {len(document.findings)} z {document.findings_total} '
            "problemów.</p>"
            if document.findings_total > len(document.findings)
            else ""
        )
        body = f'<div class="card">{_finding_rows(document.findings, detail_ids)}{note}</div>'
        if document.finding_details:
            body += '<h3 style="margin:18px 0 10px">Szczegóły pozostałych problemów</h3>'
            body += "".join(_finding_compact(item) for item in document.finding_details)
    return _section(
        "findings",
        "Wszystkie problemy",
        body,
        intro="Pełna lista problemów automatycznych w kolejności priorytetu.",
        page_start=True,
    )


def _deltas_table(items: Iterable[ReportDelta], *, show_state: bool = True) -> str:
    rows = "".join(
        f'<tr><td class="wrap">{e(item.label)}</td><td class="num">{e(item.before)}</td>'
        f'<td class="num">{e(item.after)}</td>'
        f'<td class="num state-{e(item.state)}">{e(item.delta)}</td>'
        + (f"<td>{e(item.state_label)}</td>" if show_state else "")
        + "</tr>"
        for item in items
    )
    if not rows:
        return '<p class="muted">Brak danych do porównania.</p>'
    state = "<th>Stan</th>" if show_state else ""
    return (
        '<div class="table-wrap"><table><thead><tr><th>Pozycja</th><th class="num">BEFORE</th>'
        f'<th class="num">AFTER</th><th class="num">Zmiana</th>{state}</tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )


def _comparison(document: ReportDocument, comparison: ReportComparison) -> str:
    warning = (
        f'<div class="callout warn">{e(comparison.domain_warning)}</div>'
        if comparison.domain_warning
        else ""
    )
    head = (
        f'<div class="grid-2"><div class="card"><h4>BEFORE</h4><p class="headline">'
        f'{e(comparison.before_site)}</p><p class="muted">'
        f"{format_datetime(comparison.before_finished_at)}"
        f" · wynik {e(comparison.overall.before)}</p></div>"
        f'<div class="card"><h4>AFTER</h4><p class="headline">{e(comparison.after_site)}</p>'
        f'<p class="muted">{format_datetime(comparison.after_finished_at)} · wynik '
        f"{e(comparison.overall.after)}</p></div></div>"
    )
    overall = comparison.overall
    summary = (
        f'<div class="card"><p class="headline">Zmiana wyniku ogólnego: '
        f'<span class="state-{e(overall.state)}">{e(overall.delta)}</span> '
        f"({e(overall.state_label)})</p><p>{e(comparison.summary)}</p></div>"
    )
    charts = (
        f'<div class="card">{_chart(document.chart("comparison-scores"))}</div>'
        f'<div class="card">{_chart(document.chart("comparison-changes"))}</div>'
    )

    def highlights(title: str, items: Sequence[ReportHighlight]) -> str:
        entries = (
            "".join(f"<li><b>{e(item.title)}</b> – {e(item.detail)}</li>" for item in items)
            or '<li class="muted">Brak pozycji.</li>'
        )
        return _card(title, f'<ul class="compact-list">{entries}</ul>')

    lists = (
        '<div class="grid-2">'
        + highlights("Top Improvements", comparison.top_improvements)
        + highlights("Top Regressions", comparison.top_regressions)
        + "</div>"
    )
    titles = {
        "resolved": "Rozwiązane (Resolved)",
        "new": "Nowe (New)",
        "improved": "Poprawione (Improved)",
        "worsened": "Pogorszone (Worsened)",
    }
    change_cards = []
    for state, items, total in comparison.changes:
        if items:
            rows = "".join(
                f'<tr><td class="wrap">{e(item.title)}</td><td>{e(item.category_label)}</td>'
                f'<td class="small">{e(item.before)}</td>'
                f'<td class="small">{e(item.after)}</td></tr>'
                for item in items
            )
            more = (
                f'<p class="note">Pokazano {len(items)} z {total}.</p>'
                if total > len(items)
                else ""
            )
            content = (
                '<div class="table-wrap"><table><thead><tr><th>Problem</th><th>Kategoria</th>'
                f"<th>BEFORE</th><th>AFTER</th></tr></thead><tbody>{rows}</tbody></table></div>{more}"
            )
        else:
            content = '<p class="muted">Brak pozycji.</p>'
        change_cards.append(
            _card(f"{titles.get(state, state)} ({total})", content, title_class=f"state-{state}")
        )
    categories = _card(
        "Wyniki kategorii", _deltas_table((comparison.overall, *comparison.categories))
    )
    perf_more = (
        f'<p class="note">Pominięto {comparison.performance_omitted} metryk.</p>'
        if comparison.performance_omitted
        else ""
    )
    perf = _card("Performance", _deltas_table(comparison.performance) + perf_more)
    a11y = _card("Accessibility", _deltas_table(comparison.accessibility, show_state=False))
    ux = _card("UX i konwersja", _deltas_table(comparison.ux, show_state=False))
    structure = (
        _card("Struktura witryny", _deltas_table(comparison.structure, show_state=False))
        if comparison.structure
        else ""
    )
    coverage = _card(
        "Różnice zakresu (coverage)", _deltas_table(comparison.coverage, show_state=False)
    )
    pages = ""
    if comparison.pages:
        rows = "".join(
            f'<tr><td class="url">{link(item.url)}</td>'
            f'<td class="num">{_dash(item.before_score)}</td>'
            f'<td class="num">{_dash(item.after_score)}</td>'
            f'<td class="num">{_dash(item.before_status)}</td>'
            f'<td class="num">{_dash(item.after_status)}</td>'
            f'<td class="state-{e(item.state)}">{e(item.state_label)}</td></tr>'
            for item in comparison.pages
        )
        more = (
            f'<p class="note">Pominięto {comparison.pages_omitted} '
            f"{plural_pl(comparison.pages_omitted, 'stronę', 'strony', 'stron')} bez zmian.</p>"
            if comparison.pages_omitted
            else ""
        )
        pages = (
            '<div class="card"><h3>Zmiany stron</h3><div class="table-wrap"><table><thead><tr>'
            '<th class="col-url">Adres</th><th class="num">Wynik przed</th>'
            '<th class="num">Wynik po</th>'
            '<th class="num">HTTP przed</th><th class="num">HTTP po</th><th>Stan</th></tr>'
            f"</thead><tbody>{rows}</tbody></table></div>{more}</div>"
        )
    body = (
        warning
        + head
        + summary
        + charts
        + lists
        + categories
        + "".join(change_cards)
        + perf
        + a11y
        + ux
        + structure
        + pages
        + coverage
    )
    return _section(
        "comparison",
        "Porównanie BEFORE / AFTER",
        body,
        intro="Zmiany między dwoma zapisanymi audytami. Wartości pochodzą ze snapshotów – nic "
        "nie zostało zmierzone ponownie.",
        page_start=True,
    )


def _history(document: ReportDocument) -> str:
    if not document.history:
        return ""
    rows = "".join(
        f"<tr><td>{format_date(point.finished_at)}</td>"
        f'<td class="num">{e(point.score if point.score is not None else "brak")}</td>'
        f"<td>{'ten raport' if point.current else ''}</td></tr>"
        for point in document.history
    )
    body = (
        f'<div class="card">{_chart(document.chart("history"))}</div>'
        '<div class="card"><div class="table-wrap"><table><thead><tr><th>Data</th>'
        f'<th class="num">Wynik</th><th></th></tr></thead><tbody>{rows}</tbody></table></div></div>'
    )
    return _section(
        "history",
        "Historia wyników",
        body,
        intro="Wcześniejsze audyty tej samej witryny lub źródła (wartości zapisane w historii).",
    )


def _methodology(document: ReportDocument) -> str:
    limitations = "".join(f"<li>{e(item)}</li>" for item in document.limitations)
    body = (
        f'<div class="card">{_facts(document.methodology)}</div>'
        f'<div class="card"><h3>Ograniczenia</h3><ul class="compact-list">{limitations}</ul></div>'
    )
    return _section("methodology", "Metodologia i ograniczenia", body, page_start=True)


def _footer(document: ReportDocument) -> str:
    meta = document.meta
    branding = document.settings.branding
    left = (
        f"Raport wygenerowany przez Audytowanie Stron {e(meta.generator_version)} · "
        f"{format_datetime(meta.generated_at)}"
    )
    parts = [f"<span>{left}</span>"]
    if document.settings.show_technical_details:
        parts.append(f"<span>ID audytu: {e(meta.audit_id)}</span>")
    if branding.footer_text:
        parts.append(f"<span>{e(branding.footer_text)}</span>")
    if branding.contact:
        parts.append(f"<span>{e(branding.contact)}</span>")
    return f'<footer class="footer">{"".join(parts)}</footer>'


def _list(items: Sequence[str], *, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    return f'<{tag} class="compact-list">{"".join(f"<li>{e(item)}</li>" for item in items)}</{tag}>'


def _ai(document: ReportDocument, ai: ReportAI) -> str:
    """Sekcja „Interpretacja AI” – osobna i oznaczona; nie zastępuje Executive Summary."""
    cards = [
        f'<p class="ai-source">Wygenerowano: {e(ai.source_label)}</p>'
        f'<p class="callout ai-disclaimer">{e(ai.disclaimer)}</p>',
        _card("Podsumowanie AI", f"<p>{e(ai.executive_summary)}</p>"),
    ]
    if ai.is_comparison:
        lists = "".join(
            f"<h4>{e(title)}</h4>{_list(items)}"
            for title, items in (
                ("Największe poprawy", ai.biggest_improvements),
                ("Pozostałe problemy", ai.remaining_problems),
                ("Regresje", ai.regressions),
            )
            if items
        )
        cards.append(_card("Zmiany BEFORE / AFTER", f"<p>{e(ai.comparison_summary)}</p>{lists}"))
    cards.append(_card("Znaczenie dla biznesu", f"<p>{e(ai.business_interpretation)}</p>"))
    categories = "".join(f"<h4>{e(label)}</h4><p>{e(text)}</p>" for label, text in ai.categories)
    cards.append(_card("Interpretacja kategorii", categories))
    if ai.recommendations:
        items = "".join(
            f"<li><b>{e(item.title)}</b>{_badge(item.area_label, 'accent')} {e(item.detail)}</li>"
            for item in ai.recommendations
        )
        cards.append(_card("Rekomendacje AI", f'<ol class="ai-recommendations">{items}</ol>'))
    if ai.implementation_order:
        order = _list(ai.implementation_order, ordered=True)
        cards.append(_card("Proponowana kolejność wdrożenia", order))
    cards.append(
        '<div class="grid-2">'
        + _card("Komentarz do Quick Wins", f"<p>{e(ai.quick_wins_commentary)}</p>")
        + _card("Komentarz do mocnych stron", f"<p>{e(ai.strengths_commentary)}</p>")
        + "</div>"
    )
    if ai.risk_notes:
        cards.append(_card("Ryzyka i zastrzeżenia", _list(ai.risk_notes)))
    if ai.data_gaps:
        cards.append(_card("Brakujące dane", _list(ai.data_gaps)))
    if ai.warnings and document.settings.show_technical_details:
        cards.append(
            _card(
                "Kontrola odpowiedzi AI",
                '<p class="note">Lokalna kontrola wykryła sformułowania do weryfikacji:</p>'
                + _list(ai.warnings),
            )
        )
    return _section(
        "ai",
        "Interpretacja AI",
        "".join(cards),
        intro="Dodatek do wyników audytu – komentarz modelu AI do zapisanych danych.",
        page_start=True,
        extra_class="ai-block",
    )


def _sections_toc(document: ReportDocument) -> list[tuple[str, str]]:
    entries = [("summary", "Executive Summary")]
    if document.comparison is not None:
        entries.append(("comparison", "Porównanie BEFORE / AFTER"))
    entries += [
        ("scores", "Wyniki kategorii i wykresy"),
        ("problems", "Najważniejsze problemy"),
        ("quick-wins", "Quick Wins"),
        ("strengths", "Mocne strony"),
        ("plan", "Plan napraw"),
        ("coverage", "Zakres audytu"),
    ]
    if document.ai is not None:
        entries.append(("ai", "Interpretacja AI"))
    entries += [(section.key, section.title) for section in document.sections]
    if document.manual_review:
        entries.append(("manual-review", "Ręczna weryfikacja"))
    if document.is_site and document.pages:
        entries.append(("pages", "Podstrony"))
    entries.append(("findings", "Wszystkie problemy"))
    if document.history:
        entries.append(("history", "Historia wyników"))
    entries.append(("methodology", "Metodologia i ograniczenia"))
    return entries


def render_html(document: ReportDocument) -> str:
    """Pełny, samodzielny raport HTML (UTF-8, bez JavaScriptu i zasobów zewnętrznych)."""
    meta = document.meta
    branding = document.settings.branding
    accent = safe_color(branding.accent, "#6352D9")
    accent_2 = safe_color(branding.accent_secondary, "#3E86D9")
    title = f"{meta.title} – {meta.site_name}"
    sections = [_summary(document)]
    if document.comparison is not None:
        sections.append(_comparison(document, document.comparison))
    sections += [
        _scores(document),
        _problems(document),
        _quick_wins(document),
        _plan(document),
        _coverage(document),
    ]
    if document.ai is not None:
        sections.append(_ai(document, document.ai))
    sections += [_category_section(section, document) for section in document.sections]
    sections += [
        _manual_review(document),
        _pages(document),
        _findings(document),
        _history(document),
        _methodology(document),
    ]
    kind = "comparison" if meta.kind is ReportKind.COMPARISON else "audit"
    return (
        '<!DOCTYPE html>\n<html lang="pl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="referrer" content="no-referrer">'
        f'<meta name="generator" content="Audytowanie Stron {e(meta.generator_version)}">'
        f"<title>{e(title)}</title>"
        f"<style>{_css()}\n:root{{--accent:{accent};--accent-2:{accent_2};}}"
        "\n.sr-caption{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);}"
        "</style></head>"
        f'<body><div class="report" data-report-kind="{kind}">'
        + _cover(document)
        + _toc(_sections_toc(document))
        + "<main>"
        + "".join(sections)
        + "</main>"
        + _footer(document)
        + "</div></body></html>\n"
    )
