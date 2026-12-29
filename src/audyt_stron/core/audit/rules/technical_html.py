"""Techniczne reguły HTML: <base>, niepoprawne odnośniki, rozmiar i głębokość DOM, rozmiar
dokumentu, obsługa zdarzeń w atrybutach, elementy przestarzałe, zasoby (CSS, JS, fonty,
ramki) oraz atrybuty obrazów (src, srcset, sizes, formaty, data URI, obrazy zewnętrzne).

Czasu wykonania skryptów i wagi zasobów nie oceniamy – to zadanie późniejszego etapu
(pomiary wydajności).
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit

from audyt_stron.core.audit.models import Occurrence, RuleCategory, RuleStatus, Severity
from audyt_stron.core.audit.rules.base import (
    MAX_OCCURRENCES,
    Outcome,
    RuleContext,
    found,
    info,
    passed,
    rule,
)
from audyt_stron.core.html.model import Element, HtmlDocument
from audyt_stron.core.seo import extract
from audyt_stron.core.text import plural_pl

DOM_WARNING = 1500
DOM_ERROR = 3000
DEPTH_WARNING = 32
HTML_WARNING = 1_000_000
HTML_ERROR = 3_000_000
MANY_SCRIPTS = 40
MANY_STYLESHEETS = 15
MANY_INLINE_SCRIPTS = 15
MANY_IMAGES = 100
DATA_URI_LARGE = 10_000
INLINE_HANDLERS_WARNING = 20
DEPRECATED_TAGS = frozenset(
    {
        "acronym",
        "applet",
        "basefont",
        "big",
        "blink",
        "center",
        "dir",
        "font",
        "frame",
        "frameset",
        "isindex",
        "marquee",
        "noframes",
        "strike",
        "tt",
    }
)
IMAGE_FORMATS = ("webp", "avif", "jpg", "jpeg", "png", "gif", "svg", "bmp", "tif", "tiff", "ico")
_BAD_HREF = re.compile(r"^(https?:/[^/]|https?//|htp:|htps:|http:\\\\|www\.)", re.IGNORECASE)
_SRCSET_DESCRIPTOR = re.compile(r"^\d+(\.\d+)?[wx]$")


@rule(
    "tech.base",
    RuleCategory.TECHNICAL,
    "Element <base>",
    severity=Severity.MEDIUM,
    description="<base href> zmienia sposób rozwiązywania wszystkich adresów względnych na "
    "stronie – błędna wartość psuje linki i zasoby.",
    recommendation="Używaj najwyżej jednego <base> w <head> i upewnij się, że wskazuje "
    "właściwą domenę; najlepiej zrezygnuj z niego.",
)
def check_base(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    bases = document.find_all("base")
    if not bases:
        return None
    if len(bases) > 1:
        return found(
            RuleStatus.WARNING, f"Elementów <base>: {len(bases)} (dozwolony jeden).", bases
        )
    href = bases[0].attr("href")
    if context.base_url and href:
        target = urlsplit(href).hostname
        own = urlsplit(context.base_url).hostname
        if target and own and target.removeprefix("www.") != own.removeprefix("www."):
            return found(
                RuleStatus.WARNING,
                f"<base> wskazuje inną domenę: {href} – adresy względne prowadzą poza stronę.",
                bases,
            )
    return info(f'Strona używa <base href="{href}">.', bases)


@rule(
    "tech.links.invalid",
    RuleCategory.TECHNICAL,
    "Niepoprawne odnośniki",
    severity=Severity.MEDIUM,
    description="Odnośniki ze spacjami, ukośnikami wstecznymi albo literówkami w schemacie "
    "(np. „http//”, „htp:”, „www.” bez schematu) prowadzą w złe miejsce.",
    recommendation="Popraw adresy: pełny schemat https://, bez spacji (koduj jako %20) i bez "
    "ukośników wstecznych.",
    subcategory="Linki",
)
def check_invalid_links(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    anchors = [a for a in document.find_all("a", "area") if a.has("href")]
    if not anchors:
        return None
    invalid = []
    for anchor in anchors:
        href = anchor.attr("href")
        lowered = href.lower()
        if lowered.startswith(("mailto:", "tel:", "javascript:", "#", "sms:", "data:")):
            continue
        if " " in href or "\\" in href or _BAD_HREF.match(href):
            invalid.append(anchor)
    if invalid:
        return found(RuleStatus.WARNING, f"Niepoprawne odnośniki: {len(invalid)}.", invalid)
    return passed("Odnośniki mają poprawną postać.")


@rule(
    "tech.dom.size",
    RuleCategory.TECHNICAL,
    "Rozmiar DOM",
    severity=Severity.MEDIUM,
    description=f"Bardzo duża liczba elementów (ponad {DOM_WARNING}) spowalnia renderowanie "
    "i zwiększa zużycie pamięci.",
    recommendation="Uprość strukturę strony: usuń zbędne kontenery, dziel długie listy na "
    "strony, ładuj rzadko używane sekcje na żądanie.",
    subcategory="HTML",
)
def check_dom_size(document: HtmlDocument, context: RuleContext) -> Outcome:
    count = len(document.elements)
    details = {"elements": count}
    elements = f"{count} {plural_pl(count, 'element', 'elementy', 'elementów')}"
    if count > DOM_ERROR or document.element_limit_reached:
        return Outcome(RuleStatus.ERROR, f"Bardzo duży DOM: {elements}.", details=details)
    if count > DOM_WARNING:
        return Outcome(RuleStatus.WARNING, f"Duży DOM: {elements}.", details=details)
    return passed(f"Elementów DOM: {count}.", **details)


@rule(
    "tech.dom.depth",
    RuleCategory.TECHNICAL,
    "Głębokość DOM",
    severity=Severity.LOW,
    description=f"Zagnieżdżenie głębsze niż {DEPTH_WARNING} poziomy utrudnia renderowanie "
    "i zwykle wynika z nadmiaru kontenerów.",
    recommendation="Spłaszcz strukturę HTML (mniej zagnieżdżonych elementów div).",
    subcategory="HTML",
)
def check_dom_depth(document: HtmlDocument, context: RuleContext) -> Outcome:
    depth = extract.dom_depth(document)
    if depth > DEPTH_WARNING:
        return Outcome(
            RuleStatus.WARNING, f"Głębokość DOM: {depth} poziomów.", details={"depth": depth}
        )
    return passed(f"Głębokość DOM: {depth} poziomów.", depth=depth)


@rule(
    "tech.html.size",
    RuleCategory.TECHNICAL,
    "Rozmiar dokumentu HTML",
    severity=Severity.MEDIUM,
    description="Bardzo duży HTML (ponad 1 MB) wydłuża pobieranie i przetwarzanie strony; "
    "wyszukiwarki mogą nie przetworzyć całości.",
    recommendation="Przenieś osadzone skrypty, style i dane do osobnych plików, dziel długie "
    "strony.",
    subcategory="HTML",
)
def check_html_size(document: HtmlDocument, context: RuleContext) -> Outcome:
    size = document.source_length
    details = {"characters": size}
    if size > HTML_ERROR or document.truncated:
        return Outcome(RuleStatus.ERROR, f"Bardzo duży HTML: {size // 1024} KB.", details=details)
    if size > HTML_WARNING:
        return Outcome(RuleStatus.WARNING, f"Duży HTML: {size // 1024} KB.", details=details)
    return passed(f"Rozmiar HTML: {max(1, size // 1024)} KB.", **details)


@rule(
    "tech.inline_handlers",
    RuleCategory.TECHNICAL,
    "Obsługa zdarzeń w atrybutach (onclick…)",
    severity=Severity.LOW,
    description="Atrybuty onclick, onload itp. mieszają logikę z HTML i utrudniają "
    "wprowadzenie Content-Security-Policy.",
    recommendation="Przenieś obsługę zdarzeń do skryptów (addEventListener).",
    subcategory="HTML",
)
def check_inline_handlers(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    handlers = [e for e in document.elements if any(name.startswith("on") for name in e.attrs)]
    if not handlers:
        return None
    if len(handlers) > INLINE_HANDLERS_WARNING:
        return found(RuleStatus.WARNING, f"Elementy z atrybutami on*: {len(handlers)}.", handlers)
    return info(f"Elementy z atrybutami on*: {len(handlers)}.", handlers)


@rule(
    "tech.deprecated",
    RuleCategory.TECHNICAL,
    "Przestarzałe elementy HTML",
    severity=Severity.LOW,
    description="Elementy takie jak <font>, <center>, <marquee> czy <frame> nie należą do "
    "współczesnego HTML i mogą być różnie wyświetlane.",
    recommendation="Zastąp przestarzałe elementy znacznikami semantycznymi i CSS.",
    subcategory="HTML",
)
def check_deprecated(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    old = [e for e in document.elements if e.tag in DEPRECATED_TAGS]
    if not old:
        return None
    tags = ", ".join(f"<{tag}>" for tag in sorted({e.tag for e in old}))
    return found(RuleStatus.WARNING, f"Przestarzałe elementy: {len(old)} ({tags}).", old)


@rule(
    "tech.resources",
    RuleCategory.PERFORMANCE,
    "Zasoby strony (CSS, JS, fonty, ramki)",
    severity=Severity.MEDIUM,
    description="Liczba arkuszy CSS i skryptów, zasoby dołączane wielokrotnie, puste lub "
    "niepoprawne adresy oraz duża liczba skryptów osadzonych. Istnienie zasobów sprawdza "
    "analiza witryny (bez pobierania obrazów).",
    recommendation="Usuń duplikaty, łącz drobne pliki, popraw puste adresy i ogranicz liczbę "
    "skryptów.",
    subcategory="Zasoby",
    summary=True,
)
def check_resources(document: HtmlDocument, context: RuleContext) -> Outcome:
    refs = [ref for ref in extract.resource_refs(document, context.base_url) if ref.kind != "img"]
    counts = Counter(ref.kind for ref in refs)
    inline_scripts = [
        s
        for s in document.find_all("script")
        if not s.has("src") and s.attr("type").lower() in ("", "text/javascript", "module")
    ]
    keyed = Counter((ref.kind, ref.url or ref.raw) for ref in refs if ref.url or ref.raw)
    duplicates = [
        ref for ref in refs if (ref.url or ref.raw) and keyed[(ref.kind, ref.url or ref.raw)] > 1
    ]
    empty = [ref for ref in refs if not ref.raw]
    details: dict[str, object] = {
        "css": counts.get("css", 0),
        "js": counts.get("js", 0),
        "fonts": counts.get("font", 0),
        "iframes": counts.get("iframe", 0),
        "inline_scripts": len(inline_scripts),
        "duplicates": len(duplicates),
    }
    summary = (
        f"CSS: {details['css']}, JS: {details['js']} (osadzone: {len(inline_scripts)}), "
        f"fonty: {details['fonts']}, ramki: {details['iframes']}"
    )
    problems: list[Occurrence] = []
    seen: set[tuple[str, str]] = set()
    for ref in duplicates:
        key = (ref.kind, ref.url or ref.raw)
        if key not in seen and len(problems) < MAX_OCCURRENCES:
            seen.add(key)
            problems.append(
                Occurrence(
                    ref.element.snippet(), ref.element.line or None, f"dołączony {keyed[key]}×"
                )
            )
    for ref in empty[: MAX_OCCURRENCES - len(problems)]:
        problems.append(Occurrence(ref.element.snippet(), ref.element.line or None, "pusty adres"))
    notes = []
    if counts.get("js", 0) > MANY_SCRIPTS:
        notes.append(f"bardzo dużo skryptów ({counts['js']})")
    if counts.get("css", 0) > MANY_STYLESHEETS:
        notes.append(f"bardzo dużo arkuszy CSS ({counts['css']})")
    if problems or notes:
        text = "; ".join(
            ([f"zasoby dołączone wielokrotnie: {len(seen)}"] if seen else [])
            + ([f"puste adresy: {len(empty)}"] if empty else [])
            + notes
        )
        return Outcome(
            RuleStatus.WARNING,
            f"{summary}. {text.capitalize()}.",
            tuple(problems),
            len(problems) or 1,
            details,
        )
    if len(inline_scripts) > MANY_INLINE_SCRIPTS:
        return Outcome(
            RuleStatus.INFO, f"{summary}. Dużo skryptów osadzonych w HTML.", details=details
        )
    return passed(f"{summary}.", **details)


def _srcset_problems(value: str) -> list[str]:
    problems = []
    for candidate in (part.strip() for part in value.split(",")):
        if not candidate:
            continue
        pieces = candidate.split()
        if len(pieces) > 2 or (len(pieces) == 2 and not _SRCSET_DESCRIPTOR.match(pieces[1])):
            problems.append(f"niepoprawny kandydat „{candidate[:60]}”")
    return problems


def _image_format(src: str) -> str:
    if src.startswith("data:"):
        return "data URI"
    path = urlsplit(src).path.lower()
    extension = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    return extension if extension in IMAGE_FORMATS else "inny/nieznany"


@rule(
    "tech.images",
    RuleCategory.PERFORMANCE,
    "Obrazy: src, srcset, sizes, formaty",
    severity=Severity.MEDIUM,
    description="Obraz musi mieć poprawne src; srcset z szerokościami (w) wymaga atrybutu sizes. "
    "Reguła podaje też formaty plików (po rozszerzeniu), obrazy z innych domen i duże obrazy "
    "osadzone jako data URI. Waga plików nie jest mierzona (obrazy nie są pobierane).",
    recommendation="Uzupełnij src, dodaj sizes do srcset z deskryptorami w, zamień duże data "
    "URI na pliki i rozważ nowoczesne formaty (WebP, AVIF).",
    subcategory="Obrazy",
    summary=True,
)
def check_images(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    images = document.find_all("img")
    if not images:
        return None
    problems: list[Occurrence] = []
    formats: Counter[str] = Counter()
    external = 0
    own = (
        (urlsplit(context.base_url).hostname or "").removeprefix("www.") if context.base_url else ""
    )

    def problem(element: Element, note: str) -> None:
        if len(problems) < MAX_OCCURRENCES:
            problems.append(Occurrence(element.snippet(), element.line or None, note))

    errors = 0
    for image in images:
        src = image.attr("src")
        srcset = image.attr("srcset")
        if not src and not srcset and not image.attr("data-src"):
            problem(image, "brak src")
            errors += 1
        if srcset:
            for text in _srcset_problems(srcset):
                problem(image, f"srcset: {text}")
            if (
                re.search(r"\d+w\b", srcset)
                and not image.attr("sizes")
                and not image.find_ancestor("picture")
            ):
                problem(image, "srcset z deskryptorami w bez atrybutu sizes")
        if src:
            formats[_image_format(src)] += 1
            if src.startswith("data:") and len(src) > DATA_URI_LARGE:
                problem(image, f"duży obraz data URI ({len(src) // 1024} KB w HTML)")
            host = (urlsplit(src).hostname or "").removeprefix("www.")
            if host and own and host != own:
                external += 1
    details: dict[str, object] = {
        "images": len(images),
        "formats": dict(formats),
        "external": external,
    }
    summary = (
        f"Obrazy: {len(images)}; formaty: "
        + ", ".join(f"{name} {count}" for name, count in formats.most_common())
        + (f"; z innych domen: {external}" if external else "")
    )
    if errors:
        return Outcome(
            RuleStatus.ERROR,
            f"{summary}. Obrazy bez src: {errors}.",
            tuple(problems),
            len(problems),
            details,
        )
    if problems:
        return Outcome(
            RuleStatus.WARNING,
            f"{summary}. Problemy: {len(problems)}.",
            tuple(problems),
            len(problems),
            details,
        )
    if len(images) > MANY_IMAGES:
        return Outcome(
            RuleStatus.WARNING,
            f"{summary}. Bardzo dużo obrazów na stronie.",
            details=details,
            severity=Severity.LOW,
        )
    return Outcome(RuleStatus.INFO, summary + ".", details=details)
