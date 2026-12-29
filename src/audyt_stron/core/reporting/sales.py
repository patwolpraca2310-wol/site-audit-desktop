"""Etap 19: transformacja ``ReportDocument`` → ``SalesReportDocument`` (raport sprzedażowy).

Raport sprzedażowy nie ma własnego silnika: powstaje wyłącznie z gotowego ``ReportDocument``
(a ten – z zapisanego snapshotu), więc nie uruchamia crawlera, Lighthouse, axe-core, analizy
UX, scoringu, priorytetyzacji, summary ani porównania. Wszystkie wybory są deterministycznym
sortowaniem istniejących danych (priorytety, Quick Wins, liczba stron, pewność) – bez nowej
punktacji:

* Top Problems – zapisane Top Problems i dalsze problemy w kolejności priorytetu; najpierw po
  jednym problemie P1–P2 z każdej kategorii, potem do dwóch na kategorię, potem pozostałe
  P1–P2, na końcu P3–P4; wynik w kolejności priorytetu (najwyżej 5),
* Quick Wins – zapisana lista Quick Wins; najpierw te, których nie ma wśród Top Problems,
* mocne strony – zapisane mocne strony bez tekstu zastępczego „brak mocnych stron”,
* szanse poprawy – kategorie posortowane według liczby P1, P2, Quick Wins, zasięgu (strony),
  liczby problemów o wysokiej pewności i wpływających na kilka obszarów,
* plan działań – istniejący plan napraw (Najpierw / Następnie / Na końcu) bez zmian logiki,
* BEFORE / AFTER – liczniki i zmiany z gotowego wyniku porównania.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace
from urllib.parse import urlsplit

from audyt_stron.core.assessment.models import PriorityLevel
from audyt_stron.core.assessment.summary import NO_STRENGTHS_TEXT
from audyt_stron.core.reporting.business import (
    AREAS,
    area,
    benefit_text,
    effort_label,
    impact_level,
    impact_text,
    priority_label,
)
from audyt_stron.core.reporting.models import (
    ReportCategory,
    ReportComparison,
    ReportDelta,
    ReportDocument,
    ReportFact,
    ReportFinding,
    ReportSettings,
    SalesLimits,
)
from audyt_stron.core.reporting.privacy import Sanitizer
from audyt_stron.core.reporting.sales_models import (
    SalesAI,
    SalesArea,
    SalesComparison,
    SalesCta,
    SalesMeta,
    SalesOpportunity,
    SalesProblem,
    SalesQuickWin,
    SalesReportDocument,
    SalesStep,
)
from audyt_stron.core.text import plural_pl

#: Bazowy ``ReportDocument`` raportu sprzedażowego obejmuje wszystkie problemy automatyczne
#: (liczniki obszarów nie mogą zależeć od limitu tabeli pełnego raportu).
SALES_FINDINGS_SCAN = 1000
SALES_CHARTS = ("overall", "categories", "priorities", "comparison-scores")
DEFAULT_CTA = (
    "Chętnie omówimy wyniki audytu i pomożemy zaplanować wdrożenie rekomendacji – od zmian o "
    "najwyższym priorytecie po szybkie poprawki."
)
_HIGH = ("p1", "p2")
_STEPS = {
    "first": (
        "Najpierw",
        "Usunięcie problemów o najwyższym priorytecie (P1–P2) – największy wpływ na odbiór "
        "strony i wynik audytu.",
    ),
    "next": (
        "Następnie",
        "Usprawnienia o średnim priorytecie (P3), które porządkują stronę po usunięciu "
        "najważniejszych błędów.",
    ),
    "later": ("Na końcu", "Drobne poprawki i dopracowanie szczegółów (P4)."),
}
_TITLES = {"site": "Audyt witryny", "url": "Audyt strony", "html": "Audyt kodu strony"}
_TOOLS = {"lighthouse": "Lighthouse (szybkość)", "axe": "axe-core (dostępność)"}
_PAREN = re.compile(r"\s*\([^()]*\)")
_EXAMPLE = re.compile(r"[,;]\s*np\.\s.*?(?=[.!?](?:\s|$)|$)")
_TAG = re.compile(r"<\s*/?\s*([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>")
_NAME_ATTR = re.compile(r"""\bname\s*=\s*["']?([\w:.-]+)""")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])")
_EMAIL = re.compile(r"^[^@\s<>\"'(),;:]+@[^@\s<>\"'(),;:]+\.[^@\s<>\"'(),;:.]{2,}$")
_PHONE = re.compile(r"^\+?[0-9][0-9()\s./-]{4,28}$")
_DOMAIN = re.compile(
    r"^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:[/?#][^\s<>\"']*)?$", re.IGNORECASE
)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip(" ,;:–-") + "…"


def _tag(match: re.Match[str]) -> str:
    name = match.group(1).lower()
    attribute = _NAME_ATTR.search(match.group(2))
    return f"znacznik {name} {attribute.group(1)}" if attribute else name


def plain(text: str) -> str:
    """Tekst bez znaczników HTML: ``<meta name="viewport" …>`` → „znacznik meta viewport”."""
    return " ".join(_TAG.sub(_tag, text).split())


def client_text(text: str, limit: int) -> str:
    """Krótka rekomendacja dla klienta: pierwsze zdanie bez nawiasów, przykładów i kodu."""
    cleaned = _EXAMPLE.sub("", _PAREN.sub("", " ".join(text.split())))
    first = _SENTENCE.split(plain(cleaned), maxsplit=1)[0].strip()
    return _clip(first or plain(text), limit)


def sales_base_settings(settings: ReportSettings) -> ReportSettings:
    """Ustawienia bazowego ``ReportDocument`` raportu sprzedażowego (pełna lista problemów)."""
    limits = settings.limits
    return replace(
        settings,
        limits=replace(limits, findings_table=max(limits.findings_table, SALES_FINDINGS_SCAN)),
    )


def _rank(priority: str) -> int:
    try:
        return PriorityLevel(priority).rank
    except ValueError:
        return 9


def _candidates(document: ReportDocument) -> list[ReportFinding]:
    """Zapisane Top Problems, potem pozostałe problemy automatyczne (kolejność priorytetu)."""
    seen: set[str] = set()
    result = []
    for item in (*document.top_problems, *document.findings):
        if item.manual_review or item.rule_id in seen:
            continue
        seen.add(item.rule_id)
        result.append(item)
    return result


def _pick_problems(candidates: Sequence[ReportFinding], limit: int) -> list[ReportFinding]:
    chosen: list[int] = []
    counts: Counter[str] = Counter()

    def take(cap: int | None, high_only: bool) -> None:
        for index, item in enumerate(candidates):
            if len(chosen) >= limit:
                return
            if index in chosen or (high_only and item.priority not in _HIGH):
                continue
            if cap is not None and counts[item.category] >= cap:
                continue
            chosen.append(index)
            counts[item.category] += 1

    take(1, True)  # różnorodność: po jednym ważnym problemie z każdego obszaru
    take(2, True)
    take(None, True)
    take(None, False)
    chosen.sort(key=lambda index: (_rank(candidates[index].priority), index))
    return [candidates[index] for index in chosen]


def _problem(item: ReportFinding, limits: SalesLimits) -> SalesProblem:
    return SalesProblem(
        title=_clip(plain(item.title), limits.title_chars),
        area_key=item.category,
        area_name=area(item.category).name,
        category_label=item.category_label,
        priority=item.priority,
        priority_label=priority_label(item.priority),
        impact=impact_text(item.category, item.impact_keys),
        recommendation=client_text(item.recommendation, limits.recommendation_chars),
        affected_pages=item.affected_pages,
        quick_win=item.quick_win,
    )


def _quick_wins(
    document: ReportDocument, shown: set[str], limits: SalesLimits
) -> tuple[SalesQuickWin, ...]:
    seen: set[str] = set()
    candidates = []
    for item in (*document.quick_wins, *document.findings):
        if item.quick_win and not item.manual_review and item.rule_id not in seen:
            seen.add(item.rule_id)
            candidates.append(item)
    # Najpierw Quick Wins spoza Top Problems (bez powtórzeń), potem pozostałe; kolejność zapisu.
    order = sorted(range(len(candidates)), key=lambda index: candidates[index].rule_id in shown)
    chosen = sorted(order[: max(0, limits.quick_wins)])
    return tuple(
        SalesQuickWin(
            title=_clip(plain(item.title), limits.title_chars),
            area_name=area(item.category).name,
            why=benefit_text(item.category),
            effort_label=effort_label(item.effort, item.effort_label),
            impact_label=impact_level(item.priority),
            recommendation=client_text(item.recommendation, limits.recommendation_chars),
            affected_pages=item.affected_pages,
        )
        for item in (candidates[index] for index in chosen)
    )


def _opportunities(document: ReportDocument, limits: SalesLimits) -> tuple[SalesOpportunity, ...]:
    ranked = []
    for order, category in enumerate(document.categories):
        items = [
            item
            for item in document.findings
            if item.category == category.key and not item.manual_review
        ]
        if not items:
            continue
        p1 = sum(item.priority == "p1" for item in items)
        p2 = sum(item.priority == "p2" for item in items)
        quick = sum(item.quick_win for item in items)
        widest = max(item.affected_pages for item in items)
        confident = sum(item.confidence == "high" for item in items)
        multi = sum(len(set(item.impact_keys)) >= 2 for item in items)
        key = (-p1, -p2, -quick, -widest, -confident, -multi, order)
        ranked.append((key, category, items, p1 + p2, quick, widest))
    ranked.sort(key=lambda entry: entry[0])
    return tuple(
        SalesOpportunity(
            area_key=category.key,
            area_name=area(category.key).name,
            text=benefit_text(category.key),
            score=category.score,
            quality_label=category.quality_label,
            tone=category.tone,
            problems=len(items),
            high_priority=high,
            quick_wins=quick,
            widest_pages=widest,
            examples=tuple(
                _clip(plain(item.title), limits.title_chars)
                for item in items[: max(0, limits.opportunity_examples)]
            ),
        )
        for _key, category, items, high, quick, widest in ranked[: max(0, limits.opportunities)]
    )


def _steps(document: ReportDocument, limits: SalesLimits) -> tuple[SalesStep, ...]:
    steps = []
    for stage in document.plan:
        title, description = _STEPS.get(stage.key, (stage.title, stage.description))
        steps.append(
            SalesStep(
                key=stage.key,
                title=title,
                description=description,
                items=tuple(
                    _clip(plain(item.title), limits.title_chars)
                    for item in stage.items[: max(0, limits.plan_items)]
                ),
                total=stage.total,
            )
        )
    return tuple(steps)


def _strengths(document: ReportDocument, limits: SalesLimits) -> tuple[str, ...]:
    real = [item for item in document.strengths if item.strip() and item != NO_STRENGTHS_TEXT]
    return tuple(_clip(item, 240) for item in real[: max(0, limits.strengths)])


def _area_phrase(items: Iterable[ReportCategory]) -> str:
    parts = [f"{area(item.key).name.lower()} ({item.score}/100)" for item in items]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " oraz " + parts[-1]


def _summary(document: ReportDocument, high: int) -> tuple[str, ...]:
    paragraphs = []
    available = [item for item in document.categories if item.available and item.score is not None]
    if document.overall_score is not None:
        label = document.quality_label.lower() or "brak klasy jakości"
        opening = f"Wynik ogólny audytu to {document.overall_score}/100 – {label}."
    else:
        opening = (
            "Audyt nie zebrał danych wystarczających do wyliczenia wyniku ogólnego – wnioski "
            "opierają się na dostępnych pomiarach."
        )
    strong = sorted(
        (item for item in available if item.tone in ("good", "info")),
        key=lambda item: -(item.score or 0),
    )[:2]
    weak = sorted(
        (item for item in available if item.tone in ("warn", "bad")),
        key=lambda item: item.score or 0,
    )[:2]
    sentences = [opening]
    if strong:
        sentences.append(f"Najlepiej wypadają obszary: {_area_phrase(strong)}.")
    if weak:
        sentences.append(f"Najwięcej do zyskania jest w obszarach: {_area_phrase(weak)}.")
    paragraphs.append(" ".join(sentences))
    quick = document.quick_win_count
    if high:
        counts = (
            f"Audyt wskazał {high} {plural_pl(high, 'problem', 'problemy', 'problemów')} o "
            "wysokim priorytecie (P1–P2)"
        )
    else:
        counts = "Audyt nie wykazał problemów o wysokim priorytecie (P1–P2)"
    if quick:
        noun = plural_pl(quick, "szybką poprawkę", "szybkie poprawki", "szybkich poprawek")
        counts += (
            f" oraz {quick} {noun} (Quick Wins), które można wdrożyć niewielkim nakładem pracy"
        )
    paragraphs.append(counts + ".")
    return tuple(paragraphs)


def _scope(document: ReportDocument) -> tuple[ReportFact, ...]:
    meta = document.meta
    facts = [ReportFact("Typ audytu", meta.audit_kind_label)]
    if meta.audit_kind != "html":
        facts.append(ReportFact("Przeanalizowane strony", str(meta.analysed_pages)))
    measured = [item.label for item in document.categories if item.available]
    missing = [item.label for item in document.categories if not item.available]
    if measured:
        facts.append(ReportFact("Zbadane obszary", ", ".join(measured)))
    tools = [
        _TOOLS[item.key]
        for item in document.coverage
        if item.key in _TOOLS and item.status != "no_data"
    ]
    if tools:
        facts.append(ReportFact("Pomiary w przeglądarce", ", ".join(tools)))
    if missing:
        facts.append(ReportFact("Bez danych (nie wliczone jako 0)", ", ".join(missing)))
    return tuple(facts)


def _delta_value(item: ReportDelta) -> float | None:
    if item.numeric_before is None or item.numeric_after is None:
        return None
    return item.numeric_after - item.numeric_before


def _delta_text(item: ReportDelta) -> str:
    name = area(item.key).name if item.key in AREAS else item.label
    return f"{name}: {item.before} → {item.after} ({item.delta})"


def _comparison(comparison: ReportComparison, limits: SalesLimits) -> SalesComparison:
    counts = {item.key: item.value for item in comparison.counts}
    deltas = [
        (value, index, item)
        for index, item in enumerate(comparison.categories)
        if (value := _delta_value(item)) is not None
    ]
    gains = sorted((entry for entry in deltas if entry[0] > 0), key=lambda e: (-e[0], e[1]))
    losses = sorted((entry for entry in deltas if entry[0] < 0), key=lambda e: (e[0], e[1]))
    best = _delta_text(gains[0][2]) if gains else ""
    if not best and comparison.top_improvements:
        best = comparison.top_improvements[0].title  # bez szczegółu z identyfikatorem reguły
    worst = _delta_text(losses[0][2]) if losses else ""
    if not worst and comparison.top_regressions:
        worst = comparison.top_regressions[0].title
    examples = {state: items for state, items, _total in comparison.changes}
    limit = max(0, limits.comparison_examples)
    return SalesComparison(
        before_finished_at=comparison.before_finished_at,
        after_finished_at=comparison.after_finished_at,
        before_score=comparison.overall.before,
        after_score=comparison.overall.after,
        delta=comparison.overall.delta,
        state=comparison.overall.state,
        resolved=counts.get("resolved", 0),
        new=counts.get("new", 0),
        improved=counts.get("improved", 0),
        worsened=counts.get("worsened", 0),
        best_improvement=_clip(plain(best), limits.title_chars),
        worst_regression=_clip(plain(worst), limits.title_chars),
        resolved_examples=tuple(
            _clip(plain(item.title), limits.title_chars)
            for item in examples.get("resolved", ())[:limit]
        ),
        new_examples=tuple(
            _clip(plain(item.title), limits.title_chars) for item in examples.get("new", ())[:limit]
        ),
        domain_warning=comparison.domain_warning,
    )


def _website_href(value: str) -> str:
    lowered = value.lower()
    if lowered.startswith(("http://", "https://")):
        parts = urlsplit(value)
        return value if parts.netloc and not any(char in value for char in " <>\"'") else ""
    return f"https://{value}" if _DOMAIN.match(value) else ""


def _cta(settings: ReportSettings, author: str, clean: Sanitizer) -> SalesCta | None:
    contact = settings.contact
    if not contact.filled:
        return None
    limits = settings.sales_limits

    def field(value: str) -> str:
        return _clip(clean.text(value.strip()), limits.contact_chars)

    email, phone, website = field(contact.email), field(contact.phone), field(contact.website)
    digits = re.sub(r"[^0-9+]", "", phone)
    return SalesCta(
        heading="Następny krok",
        text=_clip(clean.text(contact.cta_text.strip()), limits.cta_chars) or DEFAULT_CTA,
        company=field(contact.company_name),
        author=author,
        email=email,
        email_href=f"mailto:{email}" if _EMAIL.match(email) else "",
        phone=phone,
        phone_href=f"tel:{digits}" if _PHONE.match(phone) and len(digits) >= 5 else "",
        website=website,
        website_href=_website_href(website),
    )


def _notes(document: ReportDocument, historical: bool) -> tuple[str, ...]:
    notes = [
        "Raport przedstawia najważniejsze wnioski z automatycznego audytu. Opisy wpływu "
        "biznesowego są ostrożną, jakościową interpretacją wyników – nie są prognozą finansową "
        "ani gwarancją efektów.",
        "Pełny raport techniczny zawiera wszystkie wykryte problemy, adresy stron, pomiary i "
        "szczegóły techniczne.",
    ]
    if historical:
        notes.append(
            "Wyniki pochodzą z zapisanego audytu i nie zostały przeliczone ponownie "
            f"(wersja metodologii {document.meta.scoring_version or '—'})."
        )
    if document.meta.partial:
        notes.append("Audyt został przerwany – raport opisuje wynik częściowy.")
    return tuple(notes)


def build_sales_report(
    document: ReportDocument, *, secrets: Iterable[str] = (), historical: bool = False
) -> SalesReportDocument:
    """Raport sprzedażowy z gotowego dokumentu – bez pomiarów, przeliczeń i dostępu do sieci.

    ``secrets`` – wartości, których nie mogą zawierać dane kontaktowe wpisane w ustawieniach
    (treść dokumentu jest już oczyszczona przez ``build_report``).
    """
    settings = document.settings
    limits = settings.sales_limits
    meta = document.meta
    clean = Sanitizer(secrets)
    high = sum(item.value for item in document.priorities if item.key in _HIGH)
    candidates = _candidates(document)
    problems = _pick_problems(candidates, max(0, limits.problems))
    noun = _TITLES.get(meta.audit_kind, "Audyt strony")
    comparison = document.comparison
    title = f"{noun} – " + (
        "efekty zmian (BEFORE / AFTER)" if comparison is not None else "najważniejsze wnioski"
    )
    branding = settings.branding
    return SalesReportDocument(
        meta=SalesMeta(
            title=title,
            site_name=meta.site_name,
            target=meta.target,
            target_url=meta.target_url,
            audit_kind=meta.audit_kind,
            audit_kind_label=meta.audit_kind_label,
            finished_at=meta.finished_at,
            generated_at=meta.generated_at,
            generator_version=meta.generator_version,
            analysed_pages=meta.analysed_pages,
            partial=meta.partial,
            historical=historical,
            comparison=comparison is not None,
            client_name=meta.client_name,
            project_name=meta.project_name,
            author=meta.author,
        ),
        overall_score=document.overall_score,
        quality_label=document.quality_label,
        overall_tone=document.overall_tone,
        summary=_summary(document, high),
        areas=tuple(
            SalesArea(
                key=item.key,
                name=area(item.key).name,
                category_label=item.label,
                score=item.score,
                quality_label=item.quality_label,
                tone=item.tone,
                available=item.available,
            )
            for item in document.categories
        ),
        priorities=document.priorities,
        high_priority_total=high,
        quick_win_total=document.quick_win_count,
        problems=tuple(_problem(item, limits) for item in problems),
        problems_total=document.findings_total,
        opportunities=_opportunities(document, limits),
        quick_wins=_quick_wins(document, {item.rule_id for item in problems}, limits),
        strengths=_strengths(document, limits),
        steps=_steps(document, limits),
        scope=_scope(document),
        comparison=_comparison(comparison, limits) if comparison is not None else None,
        cta=_cta(settings, meta.author, clean),
        charts=tuple(chart for key in SALES_CHARTS if (chart := document.chart(key)) is not None),
        notes=_notes(document, historical),
        logo=settings.logo,
        accent=branding.accent,
        accent_secondary=branding.accent_secondary,
        company_name=_clip(clean.text(settings.contact.company_name or branding.company_name), 120),
        footer_text=branding.footer_text,
        ai=_ai(document, limits),
    )


def _ai(document: ReportDocument, limits: SalesLimits) -> SalesAI | None:
    """Skrót zapisanej interpretacji AI (teksty już oczyszczone w ``ReportDocument``)."""
    ai = document.ai
    if ai is None:
        return None
    return SalesAI(
        source_label=ai.source_label,
        client_summary=ai.client_summary,
        business_interpretation=ai.business_interpretation,
        recommendations=tuple(
            (item.title, _clip(item.detail, limits.recommendation_chars * 2))
            for item in ai.recommendations[: max(0, limits.problems)]
        ),
        comparison_summary=ai.comparison_summary,
    )
