"""Reguły sekcji head: tytuł, opis, robots, canonical, język, kodowanie, viewport, favicon,
Open Graph, Twitter Card i dane strukturalne."""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from audyt_stron.core.audit.models import (
    IssueSource,
    Occurrence,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.audit.rules.base import (
    Outcome,
    RuleContext,
    found,
    info,
    occurrences,
    passed,
    rule,
)
from audyt_stron.core.html.model import Element, HtmlDocument
from audyt_stron.core.net.urls import normalize_url
from audyt_stron.core.seo import extract
from audyt_stron.core.text import characters

TITLE_MIN, TITLE_MAX = 30, 60
DESCRIPTION_MIN, DESCRIPTION_MAX = 70, 160
_LANG = re.compile(r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*$")


_meta = extract.meta_by_name
_links_with_rel = extract.links_with_rel
#: Kody hreflang: język ISO 639-1 (2 litery), opcjonalnie skrypt (4 litery) i region (2 litery
#: albo 3 cyfry), albo „x-default”.
_HREFLANG = re.compile(r"^[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|\d{3}))?$", re.IGNORECASE)


def _meta_property(document: HtmlDocument, prefix: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for meta in document.find_all("meta"):
        key = (meta.attr("property") or meta.attr("name")).lower()
        if key.startswith(prefix):
            values.setdefault(key, meta.attr("content"))
    return values


@rule(
    "seo.title.presence",
    RuleCategory.SEO,
    "Tytuł strony (title)",
    severity=Severity.HIGH,
    description="Znacznik <title> to tytuł wyświetlany w wynikach wyszukiwania i na karcie "
    "przeglądarki.",
    recommendation="Dodaj jeden, unikalny znacznik <title> w sekcji <head>, opisujący treść "
    "strony.",
)
def check_title(document: HtmlDocument, context: RuleContext) -> Outcome:
    titles = document.find_all("title")
    if not titles:
        return Outcome(RuleStatus.ERROR, "Brak znacznika <title>.")
    text = titles[0].text()
    if not text:
        return found(RuleStatus.ERROR, "Znacznik <title> jest pusty.", titles[:1])
    if len(titles) > 1:
        return found(
            RuleStatus.WARNING,
            f"Dokument ma {len(titles)} znaczniki <title> – wyszukiwarki użyją tylko jednego.",
            titles,
            title=text,
        )
    return passed(f"Tytuł: „{text}”.", title=text, length=len(text))


@rule(
    "seo.title.length",
    RuleCategory.SEO,
    "Długość tytułu",
    severity=Severity.MEDIUM,
    description=f"Tytuł o długości {TITLE_MIN}–{TITLE_MAX} znaków zwykle mieści się w całości "
    "w wynikach wyszukiwania.",
    recommendation=f"Skróć albo rozwiń tytuł do około {TITLE_MIN}–{TITLE_MAX} znaków, zaczynając "
    "od najważniejszych słów.",
)
def check_title_length(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    title = document.first("title")
    text = title.text() if title else ""
    if not text:
        return None
    length = len(text)
    if length < TITLE_MIN:
        return Outcome(
            RuleStatus.WARNING,
            f"Tytuł jest krótki ({characters(length)}).",
            details={"length": length},
        )
    if length > TITLE_MAX:
        return Outcome(
            RuleStatus.WARNING,
            f"Tytuł jest długi ({characters(length)}) i może zostać obcięty.",
            details={"length": length},
        )
    return passed(f"Tytuł ma {characters(length)}.", length=length)


@rule(
    "seo.description.presence",
    RuleCategory.SEO,
    "Opis strony (meta description)",
    severity=Severity.MEDIUM,
    description="Meta description często jest wyświetlany jako opis strony w wynikach "
    "wyszukiwania.",
    recommendation='Dodaj <meta name="description" content="…"> z zachęcającym opisem strony.',
)
def check_description(document: HtmlDocument, context: RuleContext) -> Outcome:
    metas = _meta(document, "description")
    if not metas:
        return Outcome(RuleStatus.WARNING, "Brak meta description.")
    content = metas[0].attr("content")
    if not content:
        return found(RuleStatus.WARNING, "Meta description jest pusty.", metas[:1])
    if len(metas) > 1:
        return found(RuleStatus.WARNING, f"Znaleziono {len(metas)} meta description.", metas)
    return passed("Meta description jest obecny.", description=content)


@rule(
    "seo.description.length",
    RuleCategory.SEO,
    "Długość opisu strony",
    severity=Severity.LOW,
    description=f"Opis o długości {DESCRIPTION_MIN}–{DESCRIPTION_MAX} znaków zwykle wyświetla się "
    "w całości.",
    recommendation=f"Dopasuj opis do około {DESCRIPTION_MIN}–{DESCRIPTION_MAX} znaków.",
)
def check_description_length(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    metas = _meta(document, "description")
    content = metas[0].attr("content") if metas else ""
    if not content:
        return None
    length = len(content)
    if length < DESCRIPTION_MIN:
        return Outcome(
            RuleStatus.WARNING,
            f"Opis jest krótki ({characters(length)}).",
            details={"length": length},
        )
    if length > DESCRIPTION_MAX:
        return Outcome(
            RuleStatus.WARNING,
            f"Opis jest długi ({characters(length)}) i może zostać obcięty.",
            details={"length": length},
        )
    return passed(f"Opis ma {characters(length)}.", length=length)


@rule(
    "seo.meta_robots",
    RuleCategory.SEO,
    "Meta robots",
    severity=Severity.HIGH,
    description="Dyrektywy robots (index/noindex, follow/nofollow, none) decydują, czy strona "
    "może być indeksowana i czy linki są śledzone. Dyrektywy dla konkretnych robotów "
    "(np. bingbot) dotyczą tylko ich.",
    recommendation="Usuń „noindex”/„none”, jeśli strona ma być widoczna w wyszukiwarce, i nie "
    "łącz sprzecznych dyrektyw (np. index z noindex).",
)
def check_meta_robots(document: HtmlDocument, context: RuleContext) -> Outcome:
    per_bot = extract.meta_robots(document)
    elements = [
        m
        for m in document.find_all("meta")
        if m.attr("name").lower()
        in {"robots", "googlebot", "googlebot-news", "bingbot", "yandex", "slurp", "duckduckbot"}
    ]
    if not per_bot:
        return passed("Brak meta robots – domyślnie strona może być indeksowana.")
    general = extract.directives_for_search(per_bot)
    details = {bot: sorted(values) for bot, values in per_bot.items()}
    conflicts = [
        pair
        for pair in (("index", "noindex"), ("follow", "nofollow"), ("all", "none"))
        if pair[0] in general and pair[1] in general
    ]
    notes = []
    if conflicts:
        notes.append(
            "sprzeczne dyrektywy: "
            + ", ".join(f"{a} + {b}" for a, b in conflicts)
            + " – wyszukiwarki zastosują bardziej restrykcyjną"
        )
    if extract.is_noindex(general):
        text = "Strona jest wyłączona z indeksowania (noindex)."
        return found(RuleStatus.WARNING, " ".join([text, *notes]), elements, directives=details)
    if conflicts:
        return found(RuleStatus.WARNING, notes[0].capitalize() + ".", elements, directives=details)
    other_bots = {
        bot: values
        for bot, values in per_bot.items()
        if bot not in (extract.GENERIC_BOT, "googlebot") and extract.is_noindex(values)
    }
    if other_bots:
        return info(
            f"Noindex tylko dla wybranych robotów: {', '.join(sorted(other_bots))}.",
            elements,
            directives=details,
        )
    if extract.is_nofollow(general):
        return info("Linki na stronie nie są śledzone (nofollow).", elements, directives=details)
    listed = ", ".join(sorted(general)) or "brak"
    return passed(f"Dyrektywy: {listed} (strona może być indeksowana).", directives=details)


@rule(
    "seo.x_robots_tag",
    RuleCategory.SEO,
    "Nagłówek X-Robots-Tag",
    severity=Severity.HIGH,
    description="Nagłówek HTTP X-Robots-Tag działa jak meta robots, ale jest niewidoczny w kodu "
    "strony – noindex w nagłówku łatwo przeoczyć.",
    recommendation="Usuń noindex z nagłówka X-Robots-Tag (konfiguracja serwera), jeśli strona "
    "ma być indeksowana.",
    source=IssueSource.HTTP,
)
def check_x_robots_tag(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not context.has_http:
        return None
    value = context.header("x-robots-tag")
    if not value:
        return passed("Brak nagłówka X-Robots-Tag.")
    per_bot = extract.parse_x_robots_tag(value)
    general = extract.directives_for_search(per_bot)
    details = {"header": value}
    meta_general = extract.directives_for_search(extract.meta_robots(document))
    if extract.is_noindex(general):
        conflict = (
            " Meta robots w HTML tego nie pokazuje." if not extract.is_noindex(meta_general) else ""
        )
        return Outcome(
            RuleStatus.WARNING,
            f"Nagłówek X-Robots-Tag wyłącza stronę z indeksowania: „{value}”.{conflict}",
            (Occurrence(f"X-Robots-Tag: {value}"),),
            1,
            details,
        )
    if extract.is_nofollow(general):
        return Outcome(RuleStatus.INFO, f"X-Robots-Tag: {value} (nofollow).", details=details)
    return passed(f"X-Robots-Tag: {value}.", **details)


@rule(
    "seo.canonical",
    RuleCategory.SEO,
    "Adres kanoniczny (canonical)",
    severity=Severity.MEDIUM,
    description='Link rel="canonical" wskazuje wyszukiwarkom preferowany adres strony. Powinien '
    "być jeden, w <head>, z pełnym adresem bez fragmentu #.",
    recommendation='Dodaj jeden <link rel="canonical" href="…"> w <head> z pełnym adresem '
    "docelowym (zwykle adresem tej samej strony).",
)
def check_canonical(document: HtmlDocument, context: RuleContext) -> Outcome:
    links = _links_with_rel(document, "canonical")
    header_values = (
        extract.header_canonicals(context.header("link"), context.base_url or "")
        if context.has_http and context.header("link")
        else []
    )
    if not links and not header_values:
        return Outcome(RuleStatus.INFO, "Brak adresu kanonicznego.")
    hrefs = [link.attr("href") for link in links]
    if links and not all(hrefs):
        return found(RuleStatus.ERROR, "Canonical ma pusty atrybut href.", links)
    base = context.base_url
    targets = [urljoin(base, href) if base else href for href in hrefs] + header_values
    distinct = {urlsplit(t)._replace(fragment="").geturl() for t in targets}
    findings: list[tuple[RuleStatus, Severity, str]] = []
    if len(distinct) > 1:
        findings.append(
            (
                RuleStatus.ERROR,
                Severity.HIGH,
                f"{len(targets)} różne adresy kanoniczne – wyszukiwarki mogą zignorować wszystkie",
            )
        )
    elif len(targets) > 1:
        findings.append((RuleStatus.WARNING, Severity.LOW, f"canonical powtórzony {len(targets)}×"))
    outside_head = [link for link in links if link.find_ancestor("head") is None]
    if outside_head and document.head is not None:
        findings.append(
            (RuleStatus.WARNING, Severity.MEDIUM, "canonical poza <head> jest ignorowany")
        )
    if any(href and not urlsplit(href).scheme for href in hrefs):
        findings.append((RuleStatus.WARNING, Severity.LOW, "adres względny (zalecany pełny)"))
    if any("#" in href for href in hrefs):
        findings.append((RuleStatus.WARNING, Severity.MEDIUM, "adres zawiera fragment #"))
    target = targets[0]
    parts = urlsplit(target)
    if parts.query:
        findings.append((RuleStatus.INFO, Severity.LOW, "adres kanoniczny zawiera parametry"))
    details: dict[str, object] = {"canonical": target, "all": targets}
    if base:
        own_host = (urlsplit(base).hostname or "").removeprefix("www.")
        target_host = (parts.hostname or "").removeprefix("www.")
        if target_host and target_host != own_host:
            findings.append(
                (
                    RuleStatus.WARNING,
                    Severity.HIGH,
                    f"canonical wskazuje inną domenę ({parts.hostname})",
                )
            )
        elif normalize_url(target) != normalize_url(base):
            findings.append(
                (RuleStatus.INFO, Severity.MEDIUM, f"canonical wskazuje inny adres: {target}")
            )
    if not findings:
        kind = "adres tej strony" if base else "adres"
        return passed(f"Canonical ({kind}): {target}", **details)
    worst = max(findings, key=lambda f: (_STATUS_RANK[f[0]], f[1].value))
    message = "Canonical: " + "; ".join(text for _s, _v, text in findings) + "."
    items = links or []
    return Outcome(worst[0], message, occurrences(items), len(items) or 1, details, worst[1])


_STATUS_RANK = {RuleStatus.PASS: 0, RuleStatus.INFO: 1, RuleStatus.WARNING: 2, RuleStatus.ERROR: 3}


@rule(
    "seo.hreflang",
    RuleCategory.SEO,
    "Wersje językowe (hreflang)",
    severity=Severity.MEDIUM,
    description='Linki rel="alternate" hreflang wskazują wersje strony w innych językach. Kody '
    "muszą być poprawne (np. pl, en-GB, x-default), a adresy pełne. Zwrotne odwołania "
    "sprawdza analiza całej witryny.",
    recommendation="Popraw kody języków (ISO 639-1, opcjonalnie region ISO 3166-1), podawaj "
    "pełne adresy, dodaj odwołanie do samej siebie i rozważ x-default.",
)
def check_hreflang(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    entries = extract.hreflang_entries(document, context.base_url)
    if not entries:
        return None
    invalid = [e for e in entries if e.lang.lower() != "x-default" and not _HREFLANG.match(e.lang)]
    no_url = [e for e in entries if not e.url]
    relative = [e for e in entries if e.href and not urlsplit(e.href).scheme]
    langs = [e.lang.lower() for e in entries]
    duplicated = sorted({lang for lang in langs if langs.count(lang) > 1})
    problems: list[Occurrence] = []
    for entry in invalid:
        problems.append(
            Occurrence(
                entry.element.snippet(),
                entry.element.line or None,
                f"niepoprawny kod „{entry.lang}”",
            )
        )
    for entry in no_url:
        problems.append(
            Occurrence(
                entry.element.snippet(), entry.element.line or None, "brak lub niepoprawny adres"
            )
        )
    notes = []
    if duplicated:
        notes.append(f"powtórzone kody: {', '.join(duplicated)}")
    if relative:
        notes.append(f"adresy względne: {len(relative)}")
    details: dict[str, object] = {"entries": [f"{e.lang} → {e.url or e.href}" for e in entries]}
    own = normalize_url(context.base_url) if context.base_url else None
    if own is not None and not any(e.url == own for e in entries):
        notes.append("brak odwołania do samej siebie")
    if "x-default" not in langs:
        notes.append("brak x-default")
    doc_lang = (document.html.attr("lang") if document.html is not None else "").lower()
    if own is not None and doc_lang:
        self_langs = {e.lang.lower() for e in entries if e.url == own}
        mismatched = [
            lang
            for lang in self_langs
            if lang != "x-default" and lang.split("-")[0] != doc_lang.split("-")[0]
        ]
        if mismatched:
            problems.append(
                Occurrence(
                    f'<html lang="{doc_lang}">',
                    note=f"hreflang tej strony to „{mismatched[0]}”, a lang dokumentu „{doc_lang}”",
                )
            )
    summary = f"Wersje językowe: {len(entries)} ({', '.join(sorted(set(langs)))})."
    if problems:
        return Outcome(
            RuleStatus.ERROR if invalid or no_url else RuleStatus.WARNING,
            f"{summary} Problemy: {len(problems)}" + (f"; {'; '.join(notes)}." if notes else "."),
            tuple(problems),
            len(problems),
            details,
        )
    if duplicated or relative:
        return Outcome(
            RuleStatus.WARNING, f"{summary} " + "; ".join(notes).capitalize() + ".", details=details
        )
    if notes:
        return Outcome(
            RuleStatus.INFO, f"{summary} " + "; ".join(notes).capitalize() + ".", details=details
        )
    return passed(summary, **details)


@rule(
    "a11y.lang",
    RuleCategory.ACCESSIBILITY,
    "Język dokumentu (lang)",
    severity=Severity.MEDIUM,
    description="Atrybut lang pozwala czytnikom ekranu i wyszukiwarkom rozpoznać język strony.",
    recommendation='Dodaj język do znacznika html, np. <html lang="pl">.',
)
def check_lang(document: HtmlDocument, context: RuleContext) -> Outcome:
    html = document.html
    if html is None:
        return Outcome(RuleStatus.WARNING, "Brak znacznika <html> – nie określono języka.")
    lang = html.attr("lang")
    if not lang:
        return found(RuleStatus.WARNING, "Znacznik <html> nie ma atrybutu lang.", [html])
    if not _LANG.match(lang):
        return found(RuleStatus.WARNING, f"Niepoprawny kod języka: „{lang}”.", [html])
    return passed(f"Język dokumentu: {lang}.", lang=lang)


@rule(
    "tech.charset",
    RuleCategory.TECHNICAL,
    "Kodowanie znaków",
    severity=Severity.MEDIUM,
    description="Zadeklarowane kodowanie (najlepiej UTF-8) zapobiega błędnemu wyświetlaniu "
    "polskich znaków.",
    recommendation='Dodaj <meta charset="utf-8"> na początku sekcji <head>.',
)
def check_charset(document: HtmlDocument, context: RuleContext) -> Outcome:
    declared = ""
    for meta in document.find_all("meta"):
        if meta.has("charset"):
            declared = meta.attr("charset")
            break
        if meta.attr("http-equiv").lower() == "content-type":
            match = re.search(r"charset=([\w-]+)", meta.attr("content"), re.IGNORECASE)
            declared = match.group(1) if match else ""
            break
    source = "HTML" if declared else ""
    if not declared and context.http_charset:
        declared, source = context.http_charset, "nagłówek HTTP"
    if not declared:
        return Outcome(RuleStatus.WARNING, "Nie zadeklarowano kodowania znaków.")
    if declared.lower().replace("_", "-") not in ("utf-8", "utf8"):
        return Outcome(RuleStatus.INFO, f"Kodowanie {declared} ({source}) – zalecane UTF-8.")
    return passed(f"Kodowanie UTF-8 ({source}).", charset=declared)


@rule(
    "tech.viewport",
    RuleCategory.TECHNICAL,
    "Meta viewport (urządzenia mobilne)",
    severity=Severity.HIGH,
    description="Meta viewport jest potrzebny, by strona poprawnie skalowała się na telefonach.",
    recommendation='Dodaj <meta name="viewport" content="width=device-width, initial-scale=1"> '
    "i nie blokuj powiększania.",
)
def check_viewport(document: HtmlDocument, context: RuleContext) -> Outcome:
    metas = _meta(document, "viewport")
    if not metas:
        return Outcome(
            RuleStatus.WARNING, "Brak meta viewport – strona może źle wyglądać na telefonach."
        )
    content = metas[0].attr("content").lower().replace(" ", "")
    if (
        "user-scalable=no" in content
        or "user-scalable=0" in content
        or "maximum-scale=1" in content
    ):
        return found(
            RuleStatus.WARNING,
            "Viewport blokuje powiększanie strony – utrudnia to czytanie osobom słabowidzącym.",
            metas,
            severity=Severity.MEDIUM,
        )
    if "width=device-width" not in content:
        return found(RuleStatus.WARNING, "Viewport nie zawiera width=device-width.", metas)
    return passed("Meta viewport jest poprawny.")


@rule(
    "seo.favicon",
    RuleCategory.SEO,
    "Ikona strony (favicon)",
    severity=Severity.LOW,
    description="Favicon wyświetla się na karcie przeglądarki i w wynikach wyszukiwania.",
    recommendation='Dodaj <link rel="icon" href="/favicon.ico"> (i opcjonalnie apple-touch-icon).',
)
def check_favicon(document: HtmlDocument, context: RuleContext) -> Outcome:
    icons = _links_with_rel(document, "icon", "apple-touch-icon")
    if icons:
        return passed(f"Zadeklarowano {len(icons)} ikon(y) strony.")
    return Outcome(
        RuleStatus.INFO,
        "Brak deklaracji ikony w HTML. Plik /favicon.ico może istnieć na serwerze – "
        "nie jest to sprawdzane na tym etapie.",
    )


@rule(
    "social.open_graph",
    RuleCategory.SOCIAL,
    "Open Graph",
    severity=Severity.LOW,
    description="Znaczniki Open Graph (og:title, og:description, og:image, og:url, og:type) "
    "określają wygląd strony przy udostępnianiu w mediach społecznościowych.",
    recommendation="Dodaj og:title, og:description, og:image (pełny adres), og:url i og:type.",
)
def check_open_graph(document: HtmlDocument, context: RuleContext) -> Outcome:
    values = _meta_property(document, "og:")
    if not values:
        return Outcome(RuleStatus.WARNING, "Brak znaczników Open Graph.")
    core = ("og:title", "og:description", "og:image")
    extra = ("og:url", "og:type")
    missing_core = [name for name in core if not values.get(name)]
    missing_extra = [name for name in extra if not values.get(name)]
    details: dict[str, object] = {
        "found": sorted(values),
        "missing": missing_core + missing_extra,
    }
    image = values.get("og:image", "")
    notes = []
    if image and not urlsplit(image).scheme:
        notes.append("og:image ma adres względny (wymagany pełny)")
    if missing_core:
        return Outcome(
            RuleStatus.WARNING,
            f"Brakuje: {', '.join(missing_core + missing_extra)}.",
            details=details,
        )
    if missing_extra or notes:
        text = "; ".join(
            ([f"brakuje: {', '.join(missing_extra)}"] if missing_extra else []) + notes
        )
        return Outcome(RuleStatus.INFO, text.capitalize() + ".", details=details)
    return passed("Komplet podstawowych znaczników Open Graph.", **details)


@rule(
    "social.twitter_card",
    RuleCategory.SOCIAL,
    "Twitter Card",
    severity=Severity.LOW,
    description="Twitter Card (X) określa wygląd podglądu linku.",
    recommendation='Dodaj <meta name="twitter:card" content="summary_large_image">.',
)
def check_twitter_card(document: HtmlDocument, context: RuleContext) -> Outcome:
    values = _meta_property(document, "twitter:")
    if not values.get("twitter:card"):
        note = " (przy braku serwis użyje Open Graph)" if _meta_property(document, "og:") else ""
        return Outcome(RuleStatus.INFO, f"Brak twitter:card{note}.")
    return passed(f"Twitter Card: {values['twitter:card']}.", found=sorted(values))


@rule(
    "structured.json_ld",
    RuleCategory.STRUCTURED_DATA,
    "Dane strukturalne (JSON-LD, schema.org)",
    severity=Severity.MEDIUM,
    description="Dane strukturalne pomagają wyszukiwarkom zrozumieć treść (firma, produkt, "
    "artykuł) i mogą dawać rozszerzone wyniki.",
    recommendation="Dodaj poprawny JSON-LD schema.org odpowiedni do typu strony i popraw błędy "
    "składni.",
)
def check_json_ld(document: HtmlDocument, context: RuleContext) -> Outcome:
    scripts = [
        s for s in document.find_all("script") if s.attr("type").lower() == "application/ld+json"
    ]
    microdata = [e for e in document.elements if e.has("itemscope") and e.attr("itemtype")]
    types: list[str] = []
    invalid: list[Element] = []
    for script in scripts:
        try:
            data = json.loads(script.raw_text())
        except ValueError:
            invalid.append(script)
            continue
        types.extend(_schema_types(data))
    types.extend(e.attr("itemtype").rsplit("/", 1)[-1] for e in microdata)
    if invalid:
        return Outcome(
            RuleStatus.ERROR,
            f"{len(invalid)} blok(i) JSON-LD zawiera błąd składni.",
            occurrences(invalid),
            len(invalid),
            {"types": types},
        )
    if not scripts and not microdata:
        return Outcome(RuleStatus.INFO, "Nie znaleziono danych strukturalnych schema.org.")
    return passed(f"Typy schema.org: {', '.join(sorted(set(types))) or 'bez typu'}.", types=types)


#: Minimalne właściwości znanych typów (wymagane do wyników rozszerzonych Google).
SCHEMA_REQUIRED: dict[str, tuple[tuple[str, ...], ...]] = {
    "product": (("name",), ("offers", "review", "aggregaterating")),
    "article": (("headline",),),
    "blogposting": (("headline",),),
    "newsarticle": (("headline",),),
    "organization": (("name",),),
    "localbusiness": (("name",), ("address",)),
    "breadcrumblist": (("itemlistelement",),),
    "faqpage": (("mainentity",),),
    "event": (("name",), ("startdate",), ("location",)),
    "recipe": (("name",), ("image",)),
    "jobposting": (("title",), ("dateposted",)),
}
_NAME_KEYS = {
    "product": "name",
    "article": "headline",
    "blogposting": "headline",
    "newsarticle": "headline",
}


def _schema_objects(data: object) -> list[dict[str, object]]:
    objects: list[dict[str, object]] = []
    stack = [data]
    while stack and len(objects) < 100:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            if "@type" in item:
                objects.append(item)
            if "@graph" in item:
                stack.append(item["@graph"])
    return objects


@rule(
    "structured.schema",
    RuleCategory.STRUCTURED_DATA,
    "Kompletność danych strukturalnych",
    severity=Severity.MEDIUM,
    description="Sprawdza bloki JSON-LD: puste bloki, brak @context schema.org i minimalne "
    "właściwości znanych typów (Product, Article, Organization, LocalBusiness, BreadcrumbList, "
    "FAQPage, Event, Recipe, JobPosting). Zgodność z treścią ocenia tylko ostrożnie "
    "(nazwa/nagłówek a title i H1) – to heurystyka.",
    recommendation='Usuń puste bloki, dodaj "@context": "https://schema.org" i uzupełnij '
    "wymagane właściwości typu.",
)
def check_schema_quality(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    scripts = [
        s for s in document.find_all("script") if s.attr("type").lower() == "application/ld+json"
    ]
    if not scripts:
        return None
    problems: list[Occurrence] = []
    hints: list[Occurrence] = []
    types: list[str] = []
    page_words = set(
        extract.words(extract.title_text(document) + " " + " ".join(extract.h1_texts(document)))
    )
    for script in scripts:
        raw = script.raw_text().strip()
        where = script.line or None
        if not raw:
            problems.append(Occurrence(script.snippet(), where, "pusty blok JSON-LD"))
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue  # błąd składni raportuje structured.json_ld
        if data in ({}, []):
            problems.append(Occurrence(script.snippet(), where, "pusty obiekt JSON-LD"))
            continue
        contexts = (
            [data.get("@context")]
            if isinstance(data, dict)
            else [item.get("@context") for item in data if isinstance(item, dict)]
        )
        if not any("schema.org" in str(value) for value in contexts if value):
            problems.append(Occurrence(script.snippet(), where, "brak @context schema.org"))
        objects = _schema_objects(data)
        if not objects:
            problems.append(Occurrence(script.snippet(), where, "brak @type"))
        for obj in objects:
            type_value = obj.get("@type")
            names = type_value if isinstance(type_value, list) else [type_value]
            keys = {key.lower() for key in obj}
            for name in (str(n) for n in names if n):
                types.append(name)
                for alternatives in SCHEMA_REQUIRED.get(name.lower(), ()):
                    if not keys & set(alternatives):
                        problems.append(
                            Occurrence(
                                script.snippet(),
                                where,
                                f"{name}: brak {' / '.join(alternatives)}",
                            )
                        )
                name_key = _NAME_KEYS.get(name.lower())
                value = obj.get(name_key) if name_key else None
                if (
                    isinstance(value, str)
                    and page_words
                    and not (set(extract.words(value)) & page_words)
                ):
                    hints.append(
                        Occurrence(
                            value[:120],
                            where,
                            f"{name}.{name_key} nie ma wspólnych słów z title ani H1 "
                            "(heurystyka – sprawdź)",
                        )
                    )
    details: dict[str, object] = {"types": types, "blocks": len(scripts)}
    if problems:
        return Outcome(
            RuleStatus.WARNING,
            f"Problemy danych strukturalnych: {len(problems)}.",
            tuple(problems + hints)[:25],
            len(problems),
            details,
        )
    if hints:
        return Outcome(
            RuleStatus.INFO,
            "Nazwa w schema.org różni się od tytułu strony.",
            tuple(hints),
            len(hints),
            details,
        )
    note = f" w {len(scripts)} blokach" if len(scripts) > 1 else ""
    return passed(f"Dane strukturalne są kompletne{note}.", **details)


def _schema_types(data: object) -> list[str]:
    types: list[str] = []
    stack = [data]
    while stack and len(types) < 50:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            value = item.get("@type")
            if isinstance(value, str):
                types.append(value)
            elif isinstance(value, list):
                types.extend(str(v) for v in value)
            graph = item.get("@graph")
            if graph is not None:
                stack.append(graph)
    return types


@rule(
    "tech.doctype",
    RuleCategory.TECHNICAL,
    "Deklaracja DOCTYPE",
    severity=Severity.LOW,
    description="Bez <!DOCTYPE html> przeglądarka może włączyć tryb zgodności (quirks mode).",
    recommendation="Dodaj <!DOCTYPE html> w pierwszym wierszu dokumentu.",
)
def check_doctype(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if document.is_fragment:
        return None
    if not document.doctype:
        return Outcome(RuleStatus.WARNING, "Brak deklaracji <!DOCTYPE html>.")
    return passed(f"DOCTYPE: <!{document.doctype}>.")


@rule(
    "tech.meta_refresh",
    RuleCategory.TECHNICAL,
    "Przekierowanie meta refresh",
    severity=Severity.MEDIUM,
    description="Automatyczne odświeżanie/przekierowanie przez meta refresh jest mylące dla "
    "użytkowników i gorsze dla SEO niż przekierowanie HTTP.",
    recommendation="Zastąp meta refresh przekierowaniem 301 po stronie serwera.",
)
def check_meta_refresh(document: HtmlDocument, context: RuleContext) -> Outcome:
    refresh = [m for m in document.find_all("meta") if m.attr("http-equiv").lower() == "refresh"]
    if refresh:
        return found(RuleStatus.WARNING, "Strona używa meta refresh.", refresh)
    return passed("Brak meta refresh.")
