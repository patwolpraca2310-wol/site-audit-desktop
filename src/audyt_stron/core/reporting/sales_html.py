"""Etap 19: samodzielny raport sprzedażowy HTML z ``SalesReportDocument``.

Te same zasady co w pełnym raporcie (Etap 17): jeden plik UTF-8 bez zasobów zewnętrznych i bez
JavaScriptu, osadzony CSS (``report.css`` + warstwa ``sales.css``), wykresy SVG z dokumentu, logo
jako obraz ``data:``, nagłówek CSP blokujący skrypty i sieć, escapowanie każdego tekstu. Linki
powstają tylko dla adresów http(s) oraz – w sekcji kontaktu – dla zweryfikowanych ``mailto:`` i
``tel:``. Ten sam HTML jest drukowany do PDF przez Chromium (``@media print``).
"""

from __future__ import annotations

from collections.abc import Sequence

from audyt_stron.core.reporting.builder import format_date, format_datetime
from audyt_stron.core.reporting.html import CSP, e, link, safe_color, stylesheet
from audyt_stron.core.reporting.models import ReportChart, ReportFact
from audyt_stron.core.reporting.sales_models import (
    SalesAI,
    SalesComparison,
    SalesCta,
    SalesOpportunity,
    SalesProblem,
    SalesQuickWin,
    SalesReportDocument,
    SalesStep,
)
from audyt_stron.core.text import plural_pl

_PRIORITY_TONE = {"p1": "bad", "p2": "warn", "p3": "blue", "p4": ""}


def _plural(count: int, one: str, few: str, many: str) -> str:
    return f"{count} {plural_pl(count, one, few, many)}"


def _badge(text: str, tone: str = "") -> str:
    return f'<span class="badge {e(tone)}">{e(text)}</span>'


def _figure(chart: ReportChart | None, *, heading: bool = True) -> str:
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
    eyebrow: str = "",
    page_start: bool = False,
    extra_class: str = "",
) -> str:
    cls = "s-block page-start" if page_start else "s-block"
    if extra_class:
        cls += f" {extra_class}"
    eyebrow_html = f'<span class="eyebrow">{e(eyebrow)}</span>' if eyebrow else ""
    intro_html = f"<p>{e(intro)}</p>" if intro else ""
    return (
        f'<section class="{cls}" id="{e(ident)}"><div class="s-head">{eyebrow_html}'
        f"<h2>{e(title)}</h2>{intro_html}</div>{body}</section>"
    )


def _contact_link(href: str, text: str) -> str:
    """Link kontaktowy – tylko adresy przygotowane i zweryfikowane przez builder."""
    lowered = href.lower()
    if lowered.startswith(("mailto:", "tel:", "http://", "https://")):
        return f'<a href="{e(href)}" rel="noopener noreferrer">{e(text)}</a>'
    return e(text)


# --- okładka ----------------------------------------------------------------------------------


def _cover(document: SalesReportDocument) -> str:
    meta = document.meta
    brand_parts = []
    if document.logo is not None:
        brand_parts.append(f'<img src="{e(document.logo.data_uri)}" alt="Logo">')
    if document.company_name:
        brand_parts.append(f"<span>{e(document.company_name)}</span>")
    brand = f'<div class="brand">{"".join(brand_parts)}</div>' if brand_parts else "<div></div>"
    target = link(meta.target_url, meta.target) if meta.target_url else e(meta.target)
    rows = [("Data audytu", format_date(meta.finished_at))]
    if meta.client_name:
        rows.append(("Klient", meta.client_name))
    if meta.project_name:
        rows.append(("Projekt", meta.project_name))
    if meta.author:
        rows.append(("Przygotował(a)", meta.author))
    if meta.audit_kind == "site":
        rows.append(("Zakres", _plural(meta.analysed_pages, "strona", "strony", "stron")))
    else:
        rows.append(("Zakres", meta.audit_kind_label))
    meta_html = "".join(
        f"<div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>" for label, value in rows
    )
    partial = (
        '<p class="s-partial">Audyt został przerwany – raport opisuje wynik częściowy.</p>'
        if meta.partial
        else ""
    )
    gauge = document.chart("overall")
    gauge_html = f'<div class="s-cover-score">{gauge.svg}</div>' if gauge is not None else ""
    lead = (
        "Porównanie dwóch audytów: co się poprawiło, co wymaga uwagi i jakie są kolejne kroki."
        if meta.comparison
        else "Najważniejsze wnioski z audytu, największe szanse poprawy i rekomendowane kolejne "
        "kroki."
    )
    return (
        f'<header class="s-cover" id="top"><div class="s-cover-top">{brand}'
        f'<span class="eyebrow">{e(meta.title)}</span></div>'
        f'<div class="s-cover-main"><div class="s-cover-text">'
        '<span class="eyebrow">Audyt strony internetowej</span>'
        f'<h1>{e(meta.site_name)}</h1><div class="target">{target}</div>'
        f'<p class="s-cover-lead">{e(lead)}</p>{partial}</div>{gauge_html}</div>'
        f'<dl class="s-cover-meta">{meta_html}</dl></header>'
    )


# --- wynik ogólny -------------------------------------------------------------------------------


def _kpis(document: SalesReportDocument) -> str:
    score = str(document.overall_score) if document.overall_score is not None else "—"
    cells = [
        (score, "Wynik ogólny (na 100)", f"score {document.overall_tone}"),
        (
            str(document.high_priority_total),
            plural_pl(
                document.high_priority_total,
                "problem o wysokim priorytecie",
                "problemy o wysokim priorytecie",
                "problemów o wysokim priorytecie",
            ),
            "",
        ),
        (str(document.quick_win_total), "Quick Wins – szybkie poprawki", ""),
    ]
    if document.meta.audit_kind == "site":
        cells.append(
            (
                str(document.meta.analysed_pages),
                plural_pl(
                    document.meta.analysed_pages,
                    "przeanalizowana strona",
                    "przeanalizowane strony",
                    "przeanalizowanych stron",
                ),
                "",
            )
        )
    else:
        cells.append((str(document.problems_total), "wykrytych problemów łącznie", ""))
    return (
        '<div class="s-kpis">'
        + "".join(
            f'<div class="s-kpi"><b class="{e(cls)}">{e(value)}</b><span>{e(label)}</span></div>'
            for value, label, cls in cells
        )
        + "</div>"
    )


def _facts(items: Sequence[ReportFact]) -> str:
    rows = "".join(f"<div><dt>{e(item.label)}</dt><dd>{e(item.value)}</dd></div>" for item in items)
    return f'<dl class="s-facts">{rows}</dl>'


def _overview(document: SalesReportDocument) -> str:
    lead = "".join(f"<p>{e(text)}</p>" for text in document.summary)
    strengths = ""
    if document.strengths:
        items = "".join(f"<li>{e(item)}</li>" for item in document.strengths)
        strengths = (
            f'<div class="card s-strengths" id="strengths"><h3>Mocne strony</h3>'
            f'<ul class="s-check">{items}</ul></div>'
        )
    scope = f'<div class="card s-scope"><h3>Zakres audytu</h3>{_facts(document.scope)}</div>'
    side = strengths or scope
    body = (
        f'<div class="s-lead">{lead}</div>{_kpis(document)}'
        f'<div class="card">{_figure(document.chart("categories"))}</div>'
        f'<div class="grid-2"><div class="card">{_figure(document.chart("priorities"))}</div>'
        f"{side}</div>"
    )
    if strengths:
        body += scope
    return _section("overview", "Wynik ogólny", body, eyebrow="Podsumowanie")


# --- problemy, szanse, Quick Wins ---------------------------------------------------------------


def _problem(index: int, item: SalesProblem) -> str:
    badges = [
        _badge(f"Priorytet {item.priority_label}", _PRIORITY_TONE.get(item.priority, "")),
        _badge(item.area_name, "accent"),
    ]
    if item.quick_win:
        badges.append(_badge("Quick Win", "good"))
    meta = [f"Kategoria: {item.category_label}"]
    if item.affected_pages:
        meta.append("dotyczy " + _plural(item.affected_pages, "strony", "stron", "stron"))
    return (
        f'<article class="s-problem"><div class="s-num">{index}</div><div>'
        f'<div class="badges">{"".join(badges)}'
        f'<span class="s-inline">{e(" · ".join(meta))}</span></div><h3>{e(item.title)}</h3>'
        '<div class="s-cols"><div><div class="s-label">Wpływ biznesowy</div>'
        f'<p>{e(item.impact)}</p></div><div><div class="s-label">Rekomendacja</div>'
        f"<p>{e(item.recommendation)}</p></div></div></div></article>"
    )


def _problems(document: SalesReportDocument) -> str:
    if document.problems:
        body = "".join(_problem(index, item) for index, item in enumerate(document.problems, 1))
        if document.problems_total > len(document.problems):
            body += (
                f'<p class="note">Pokazano {len(document.problems)} najważniejszych z '
                f"{document.problems_total} wykrytych problemów – pełna lista jest w raporcie "
                "technicznym.</p>"
            )
    else:
        body = '<div class="card"><p>Audyt nie wykrył problemów wymagających poprawy.</p></div>'
    return _section(
        "problems",
        "Najważniejsze problemy",
        body,
        eyebrow="Co wymaga uwagi",
        intro="Najważniejsze ustalenia z różnych obszarów, w kolejności priorytetu.",
        page_start=True,
    )


def _opportunity(item: SalesOpportunity, *, site: bool) -> str:
    pill = (
        f'<span class="s-pill {e(item.tone)}">{item.score}/100 · {e(item.quality_label)}</span>'
        if item.score is not None
        else '<span class="s-pill none">brak danych</span>'
    )
    figures = [
        (item.high_priority, "o wysokim priorytecie (P1–P2)"),
        (item.quick_wins, "Quick Wins"),
        (item.problems, plural_pl(item.problems, "problem", "problemy", "problemów") + " łącznie"),
    ]
    if site:
        pages = plural_pl(item.widest_pages, "strona", "strony", "stron")
        figures.append((item.widest_pages, f"{pages} – największy zasięg"))
    figures_html = "".join(f"<li><b>{value}</b> {e(label)}</li>" for value, label in figures)
    examples = (
        '<p class="s-examples"><b>Przykłady:</b> ' + e("; ".join(item.examples)) + "</p>"
        if item.examples
        else ""
    )
    return (
        f'<article class="s-opportunity tone-{e(item.tone)}"><div class="s-opp-head">'
        f"<h3>{e(item.area_name)}</h3>{pill}</div><p>{e(item.text)}</p>"
        f'<ul class="s-figures">{figures_html}</ul>{examples}</article>'
    )


def _opportunities(document: SalesReportDocument) -> str:
    if document.opportunities:
        body = "".join(_opportunity(item, site=document.is_site) for item in document.opportunities)
    else:
        body = '<div class="card"><p>Brak obszarów wymagających poprawy.</p></div>'
    return _section(
        "opportunities",
        "Największe szanse poprawy",
        body,
        eyebrow="Gdzie warto działać",
        intro="Obszary, w których poprawa może dać najwięcej – według priorytetów, szybkich "
        "poprawek i zasięgu problemów.",
        page_start=True,
    )


def _quick_win(item: SalesQuickWin) -> str:
    badges = (
        _badge(item.area_name, "accent")
        + _badge(f"Nakład: {item.effort_label}", "good")
        + _badge(f"Potencjalny wpływ: {item.impact_label}", "blue")
    )
    pages = (
        f'<span class="s-inline">dotyczy {item.affected_pages} stron</span>'
        if item.affected_pages > 1
        else ""
    )
    return (
        f'<li><h3>{e(item.title)}</h3><div class="badges">{badges}{pages}</div>'
        f"<p><b>Dlaczego warto:</b> {e(item.why)}</p>"
        f'<p class="s-what"><b>Co zrobić:</b> {e(item.recommendation)}</p></li>'
    )


def _quick_wins(document: SalesReportDocument) -> str:
    if document.quick_wins:
        items = "".join(_quick_win(item) for item in document.quick_wins)
        body = f'<ol class="s-quick">{items}</ol>'
    else:
        body = '<div class="card"><p>Audyt nie wskazał zadań typu Quick Win.</p></div>'
    return _section(
        "quick-wins",
        "Quick Wins",
        body,
        eyebrow="Szybkie efekty",
        intro="Zmiany o niskim nakładzie pracy, od których warto zacząć.",
    )


# --- plan, BEFORE / AFTER, kontakt --------------------------------------------------------------


def _step(index: int, item: SalesStep, *, quick_hint: bool) -> str:
    if item.items:
        entries = "".join(f"<li>{e(title)}</li>" for title in item.items)
        more = (
            f'<li class="muted">… i {item.total - len(item.items)} kolejnych</li>'
            if item.total > len(item.items)
            else ""
        )
        content = f"<ul>{entries}{more}</ul>"
    else:
        content = '<p class="muted small">Brak zadań na tym etapie.</p>'
    hint = (
        '<p class="s-hint">Równolegle warto wdrożyć Quick Wins – zmiany o niskim nakładzie '
        "pracy.</p>"
        if quick_hint
        else ""
    )
    count = _plural(item.total, "zadanie", "zadania", "zadań")
    return (
        f'<div class="s-step {e(item.key)}"><div class="s-step-head"><span class="s-step-n">'
        f'{index}</span><div><h3>{e(item.title)}</h3><span class="s-count">{e(count)}</span>'
        f'</div></div><p class="s-step-desc">{e(item.description)}</p>{content}{hint}</div>'
    )


def _steps(document: SalesReportDocument) -> str:
    cards = "".join(
        _step(index, item, quick_hint=item.key == "first" and document.quick_win_total > 0)
        for index, item in enumerate(document.steps, 1)
    )
    return _section(
        "next-steps",
        "Co warto zrobić dalej",
        f'<div class="s-steps">{cards}</div>',
        eyebrow="Plan działań",
        intro="Rekomendowana kolejność prac według priorytetów zapisanych w audycie.",
    )


def _ai(ai: SalesAI) -> str:
    """Komentarz AI – osobna, oznaczona sekcja (nie zastępuje podsumowania audytu)."""
    parts = [
        f'<p class="ai-source">Wygenerowano: {e(ai.source_label)}</p>',
        f'<p class="callout ai-disclaimer">{e(ai.disclaimer)}</p>',
        f'<div class="card"><h3>Podsumowanie dla klienta</h3><p>{e(ai.client_summary)}</p></div>',
    ]
    if ai.comparison_summary:
        parts.append(
            f'<div class="card"><h3>Efekty zmian</h3><p>{e(ai.comparison_summary)}</p></div>'
        )
    parts.append(
        '<div class="card"><h3>Znaczenie dla biznesu</h3>'
        f"<p>{e(ai.business_interpretation)}</p></div>"
    )
    if ai.recommendations:
        items = "".join(
            f"<li><b>{e(title)}</b>{e(detail)}</li>" for title, detail in ai.recommendations
        )
        parts.append(
            '<div class="card"><h3>Rekomendacje</h3>'
            f'<ol class="ai-recommendations">{items}</ol></div>'
        )
    return _section(
        "ai-commentary",
        "Komentarz AI",
        "".join(parts),
        eyebrow="Interpretacja AI",
        intro="Dodatek do wyników audytu – komentarz modelu AI do zapisanych danych.",
        extra_class="ai-block",
    )


def _comparison(comparison: SalesComparison, document: SalesReportDocument) -> str:
    warning = (
        f'<div class="callout warn">{e(comparison.domain_warning)}</div>'
        if comparison.domain_warning
        else ""
    )
    head = (
        '<div class="s-ba"><div class="s-ba-score"><span class="s-label">Wynik przed</span>'
        f"<b>{e(comparison.before_score)}</b>"
        f'<span class="muted small">{format_date(comparison.before_finished_at)}</span></div>'
        '<div class="s-ba-arrow" aria-hidden="true">→</div>'
        '<div class="s-ba-score"><span class="s-label">Wynik po</span>'
        f"<b>{e(comparison.after_score)}</b>"
        f'<span class="muted small">{format_date(comparison.after_finished_at)}</span></div>'
        f'<div class="s-ba-score s-ba-delta state-{e(comparison.state)}">'
        '<span class="s-label">Zmiana punktowa</span>'
        f'<b>{e(comparison.delta)}</b><span class="small">pkt</span></div></div>'
    )
    counts = (
        ("Rozwiązane problemy", comparison.resolved, "state-resolved"),
        ("Nowe problemy", comparison.new, "state-new"),
        ("Poprawione", comparison.improved, "state-improved"),
        ("Pogorszone", comparison.worsened, "state-worsened"),
    )
    tiles = "".join(
        f'<div class="s-kpi"><b class="{cls}">{value}</b><span>{e(label)}</span></div>'
        for label, value, cls in counts
    )
    best = e(comparison.best_improvement) or '<span class="muted">Brak wyraźnej poprawy.</span>'
    worst = e(comparison.worst_regression) or '<span class="muted">Brak pogorszeń.</span>'
    cards = [
        f'<div class="card s-highlight good"><h3>Największa poprawa</h3><p>{best}</p></div>',
        f'<div class="card s-highlight warn"><h3>Największa regresja</h3><p>{worst}</p></div>',
    ]
    for title, items in (
        ("Przykłady rozwiązanych problemów", comparison.resolved_examples),
        ("Przykłady nowych problemów", comparison.new_examples),
    ):
        if items:
            entries = "".join(f"<li>{e(item)}</li>" for item in items)
            cards.append(
                f'<div class="card"><h3>{e(title)}</h3><ul class="s-check">{entries}</ul></div>'
            )
    grid = "grid-3" if len(cards) == 3 else "grid-2"
    body = (
        warning
        + head
        + f'<div class="s-kpis">{tiles}</div>'
        + f'<div class="card">{_figure(document.chart("comparison-scores"))}</div>'
        + f'<div class="{grid} s-ba-notes">{"".join(cards)}</div>'
    )
    return _section(
        "before-after",
        "BEFORE / AFTER",
        body,
        eyebrow="Efekty zmian",
        intro="Porównanie dwóch zapisanych audytów – wartości pochodzą z zapisanych wyników, "
        "nic nie zostało zmierzone ponownie.",
    )


def _cta(cta: SalesCta) -> str:
    rows = []
    if cta.company:
        rows.append(("Firma", e(cta.company)))
    if cta.author:
        rows.append(("Osoba kontaktowa", e(cta.author)))
    if cta.email:
        rows.append(("E-mail", _contact_link(cta.email_href, cta.email)))
    if cta.phone:
        rows.append(("Telefon", _contact_link(cta.phone_href, cta.phone)))
    if cta.website:
        rows.append(("Strona WWW", _contact_link(cta.website_href, cta.website)))
    contact = "".join(f"<div><dt>{e(label)}</dt><dd>{value}</dd></div>" for label, value in rows)
    contact_html = f'<dl class="s-contact">{contact}</dl>' if rows else ""
    return (
        '<section class="s-block" id="contact"><div class="s-cta">'
        '<span class="eyebrow">Kontakt</span>'
        f'<h2>{e(cta.heading)}</h2><p class="s-cta-text">{e(cta.text)}</p>{contact_html}'
        "</div></section>"
    )


def _footer(document: SalesReportDocument) -> str:
    meta = document.meta
    parts = [
        f"<span>Raport przygotowany w aplikacji Audytowanie Stron {e(meta.generator_version)} · "
        f"{format_datetime(meta.generated_at)}</span>"
    ]
    if document.footer_text:
        parts.append(f"<span>{e(document.footer_text)}</span>")
    notes = "".join(f"<p>{e(note)}</p>" for note in document.notes)
    return (
        f'<footer class="footer s-footer"><div class="s-notes">{notes}</div>'
        f'<div class="s-footer-line">{"".join(parts)}</div></footer>'
    )


def render_sales_html(document: SalesReportDocument) -> str:
    """Samodzielny raport sprzedażowy HTML (UTF-8, bez JavaScriptu i zasobów zewnętrznych)."""
    meta = document.meta
    accent = safe_color(document.accent, "#6352D9")
    accent_2 = safe_color(document.accent_secondary, "#3E86D9")
    title = f"{meta.title} – {meta.site_name}"
    sections = [
        _overview(document),
        _problems(document),
        _opportunities(document),
        _quick_wins(document),
        _steps(document),
    ]
    if document.comparison is not None:
        sections.append(_comparison(document.comparison, document))
    if document.ai is not None:
        sections.append(_ai(document.ai))
    if document.cta is not None:
        sections.append(_cta(document.cta))
    variant = "comparison" if meta.comparison else "audit"
    return (
        '<!DOCTYPE html>\n<html lang="pl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="referrer" content="no-referrer">'
        f'<meta name="generator" content="Audytowanie Stron {e(meta.generator_version)}">'
        f"<title>{e(title)}</title>"
        f"<style>{stylesheet('report.css')}\n{stylesheet('sales.css')}"
        f"\n:root{{--accent:{accent};--accent-2:{accent_2};}}"
        "\n.sr-caption{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);}"
        "</style></head>"
        f'<body><div class="report sales" data-report-kind="sales" data-variant="{variant}">'
        + _cover(document)
        + "<main>"
        + "".join(sections)
        + "</main>"
        + _footer(document)
        + "</div></body></html>\n"
    )
