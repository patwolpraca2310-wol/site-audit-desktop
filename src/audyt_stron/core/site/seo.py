"""Analiza SEO całej witryny: duplikaty i podobieństwa, canonical, indeksowalność, hreflang,
linkowanie wewnętrzne, robots.txt i sitemap – wyłącznie na danych zebranych przez crawler.

Adresy, których crawler nie odwiedził (limit stron, filtry), są raportowane jako
„niesprawdzone” – analiza nie zgaduje ich stanu.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from audyt_stron.core.audit.models import (
    Issue,
    IssueScope,
    IssueSource,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.audit.rules.links import GENERIC_TEXTS
from audyt_stron.core.crawl.models import PageRecord
from audyt_stron.core.net.urls import normalize_url, url_key
from audyt_stron.core.seo import similarity
from audyt_stron.core.site.context import SEO_BOT, SiteData
from audyt_stron.core.site.issues import IssueBuilder, IssueSpec, affected_text, pages_text
from audyt_stron.core.site.models import (
    Indexability,
    IndexabilityResult,
    LinkGraph,
    SitemapComparison,
)

SIMILAR_TITLE_THRESHOLD = 0.7
SIMILAR_DESCRIPTION_THRESHOLD = 0.8
SIMILAR_CONTENT_THRESHOLD = 0.85
DUPLICATE_CONTENT_THRESHOLD = 0.95
MIN_WORDS_FOR_CONTENT = 50
MIN_WORDS_FOR_DUPLICATE = 30
DEEP_PAGE = 4  # od tylu kliknięć od strony startowej strona jest „głęboko”
ROBOTS_LIMIT = 500 * 1024  # Google przetwarza najwyżej 500 KiB robots.txt


def _spec(
    rule_id: str,
    title: str,
    description: str,
    recommendation: str,
    severity: Severity,
    status: RuleStatus,
    *,
    subcategory: str,
    category: RuleCategory = RuleCategory.SEO,
    source: IssueSource = IssueSource.CRAWLER,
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


# --- Duplikaty -------------------------------------------------------------------------------

DUPLICATE_TITLE = _spec(
    "site.seo.duplicate_title",
    "Zduplikowane tytuły (title)",
    "Kilka indeksowalnych stron ma identyczny title – wyszukiwarka nie wie, która odpowiada "
    "na zapytanie, a w wynikach wyglądają tak samo.",
    "Nadaj każdej stronie unikalny tytuł opisujący jej treść.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Duplikaty",
)
SIMILAR_TITLES = _spec(
    "site.seo.similar_title",
    "Bardzo podobne tytuły",
    "Tytuły różniące się tylko pojedynczym słowem (podobieństwo zbiorów słów ≥ 70%, co "
    "najmniej 4 znaczące słowa, bez słów powtarzanych w większości tytułów, np. nazwy "
    "firmy). To heurystyka – sprawdź, czy strony faktycznie się dublują.",
    "Wyróżnij tytuły tym, co odróżnia strony (usługa, produkt, lokalizacja).",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Duplikaty",
)
DUPLICATE_DESCRIPTION = _spec(
    "site.seo.duplicate_description",
    "Zduplikowane opisy (meta description)",
    "Kilka indeksowalnych stron ma identyczny meta description.",
    "Napisz unikalny opis dla każdej ważnej strony.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Duplikaty",
)
SIMILAR_DESCRIPTIONS = _spec(
    "site.seo.similar_description",
    "Bardzo podobne opisy",
    "Opisy różniące się tylko pojedynczymi słowami (podobieństwo ≥ 80%).",
    "Dopasuj opisy do treści konkretnych stron.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Duplikaty",
)
DUPLICATE_H1 = _spec(
    "site.seo.duplicate_h1",
    "Zduplikowane nagłówki H1",
    "Kilka indeksowalnych stron ma ten sam nagłówek H1.",
    "Nadaj stronom nagłówki H1 opisujące ich unikalny temat.",
    Severity.LOW,
    RuleStatus.WARNING,
    subcategory="Duplikaty",
)
DUPLICATE_CONTENT = _spec(
    "site.seo.duplicate_content",
    "Zduplikowana treść",
    "Strony o identycznej lub prawie identycznej treści głównej (podobieństwo ≥ 95%, bez "
    "menu, nagłówka i stopki).",
    "Połącz duplikaty w jedną stronę (przekierowanie 301) albo wskaż wersję główną przez "
    "canonical.",
    Severity.HIGH,
    RuleStatus.WARNING,
    category=RuleCategory.CONTENT,
    subcategory="Duplikaty",
)
SIMILAR_CONTENT = _spec(
    "site.seo.similar_content",
    "Bardzo podobna treść",
    "Strony, których treść główna pokrywa się w 85–95% (porównanie ciągów 5 słów, "
    "szkic bottom-k – metoda przybliżona, deterministyczna).",
    "Rozbuduj strony o unikalną treść albo połącz je, jeśli dotyczą tego samego.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    category=RuleCategory.CONTENT,
    subcategory="Duplikaty",
)
SHARED_CANONICAL = _spec(
    "site.seo.canonicalized",
    "Strony wskazujące inny adres kanoniczny",
    "Strony, których canonical prowadzi do innego adresu – wyszukiwarka zwykle zaindeksuje "
    "tylko adres kanoniczny.",
    "Sprawdź, czy to zamierzone (np. warianty z parametrami). Linkuj bezpośrednio do adresów "
    "kanonicznych.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Canonical",
)

# --- Canonical, indeksowalność, hreflang ------------------------------------------------------

CANONICAL_BROKEN = _spec(
    "site.seo.canonical_broken",
    "Canonical do nieistniejącej strony",
    "Adres kanoniczny zwraca błąd (4xx/5xx) albo nie da się go pobrać.",
    "Wskaż w canonical istniejący adres (zwykle adres tej samej strony).",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Canonical",
)
CANONICAL_REDIRECT = _spec(
    "site.seo.canonical_redirect",
    "Canonical do przekierowania",
    "Adres kanoniczny przekierowuje dalej – canonical powinien wskazywać adres docelowy.",
    "Wpisz w canonical adres, pod którym strona odpowiada bez przekierowań.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Canonical",
)
CANONICAL_NOINDEX = _spec(
    "site.seo.canonical_noindex",
    "Canonical do strony z noindex",
    "Canonical wskazuje stronę wyłączoną z indeksowania – sygnały są sprzeczne.",
    "Usuń noindex ze strony kanonicznej albo zmień adres kanoniczny.",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Canonical",
)
CANONICAL_CHAIN = _spec(
    "site.seo.canonical_chain",
    "Łańcuch canonicali",
    "Strona kanoniczna sama wskazuje inny canonical (A → B → C).",
    "Ustaw canonical bezpośrednio na adres docelowy.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Canonical",
)
NOT_INDEXABLE = _spec(
    "site.seo.not_indexable",
    "Strony nieindeksowalne",
    "Przeanalizowane strony HTML, które nie trafią do indeksu (noindex, canonical do innego "
    "adresu, robots.txt). Często to zamierzone – sprawdź listę powodów.",
    "Upewnij się, że ważne strony nie są wyłączone z indeksowania.",
    Severity.MEDIUM,
    RuleStatus.INFO,
    subcategory="Indeksowalność",
)
CONDITIONAL = _spec(
    "site.seo.conditional_indexability",
    "Strony o niepewnej indeksowalności",
    "Strony ze sprzecznymi albo niepewnymi sygnałami (np. kilka różnych canonicali, canonical "
    "do strony z błędem, treść zależna od JavaScript) – nie są uznawane za indeksowalne.",
    "Ujednolić sygnały: jeden poprawny canonical, spójne dyrektywy robots.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Indeksowalność",
)
HREFLANG_RETURN = _spec(
    "site.seo.hreflang_return",
    "Hreflang bez odwołania zwrotnego",
    "Wersja językowa nie wskazuje z powrotem strony, która do niej linkuje – wyszukiwarki "
    "mogą zignorować taką parę.",
    "Dodaj na każdej wersji językowej komplet wzajemnych odwołań hreflang.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Hreflang",
)
HREFLANG_TARGET = _spec(
    "site.seo.hreflang_target",
    "Hreflang do niedziałającego adresu",
    "Adres wersji językowej zwraca błąd albo przekierowuje.",
    "Wskaż w hreflang działające adresy docelowe.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Hreflang",
)

# --- Linkowanie wewnętrzne -------------------------------------------------------------------

BROKEN_LINKS = _spec(
    "site.seo.broken_links",
    "Linki wewnętrzne do błędów (4xx/5xx)",
    "Linki prowadzące do stron zwracających błąd albo niedostępnych.",
    "Popraw adresy linków albo przywróć strony (ewentualnie przekieruj je 301).",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Linkowanie wewnętrzne",
)
REDIRECT_LINKS = _spec(
    "site.seo.redirect_links",
    "Linki wewnętrzne do przekierowań",
    "Linki prowadzące do adresów, które przekierowują – spowalniają nawigację i marnują "
    "budżet indeksowania.",
    "Zmień linki na adresy docelowe.",
    Severity.LOW,
    RuleStatus.WARNING,
    subcategory="Linkowanie wewnętrzne",
)
CANONICALIZED_LINKS = _spec(
    "site.seo.links_to_canonicalized",
    "Linki do adresów z innym canonical",
    "Linki prowadzą do stron, których canonical wskazuje inny adres.",
    "Linkuj bezpośrednio do adresów kanonicznych.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Linkowanie wewnętrzne",
)
ORPHANS = _spec(
    "site.seo.orphans",
    "Strony osierocone",
    "Strony bez żadnego linku z innych przeskanowanych stron (np. dostępne tylko przez "
    "sitemap). Linki ze stron nieprzeskanowanych (limit) nie są znane.",
    "Dodaj linki do tych stron z menu, kategorii albo powiązanych treści – albo usuń je.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Linkowanie wewnętrzne",
)
DEEP_PAGES = _spec(
    "site.seo.deep_pages",
    "Strony głęboko w strukturze",
    f"Strony, do których trzeba kliknąć co najmniej {DEEP_PAGE} razy od strony startowej.",
    "Skróć ścieżkę do ważnych stron (menu, kategorie, linki kontekstowe).",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Linkowanie wewnętrzne",
)
AMBIGUOUS_ANCHORS = _spec(
    "site.seo.ambiguous_anchors",
    "Ten sam tekst linku do różnych adresów",
    "Identyczny tekst kotwicy prowadzi do różnych stron – utrudnia to zrozumienie, która "
    "strona dotyczy danego tematu.",
    "Używaj opisowych, różnych tekstów linków dla różnych stron.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Linkowanie wewnętrzne",
)

# --- robots.txt ------------------------------------------------------------------------------

ROBOTS_ERROR = _spec(
    "site.robots.error",
    "robots.txt niedostępny (błąd serwera lub sieci)",
    "Przy błędzie 5xx robots.txt wyszukiwarki mogą wstrzymać indeksowanie całej witryny.",
    "Napraw serwer tak, by robots.txt zwracał 200 (albo 404, jeśli pliku ma nie być).",
    Severity.HIGH,
    RuleStatus.ERROR,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_MISSING = _spec(
    "site.robots.missing",
    "Brak pliku robots.txt",
    "Bez robots.txt wszystko może być indeksowane – to poprawne, ale plik pozwala wskazać "
    "sitemap i wykluczyć zbędne sekcje.",
    "Dodaj robots.txt z wpisem „Sitemap: …”.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_BLOCKS_SITE = _spec(
    "site.robots.blocks_start",
    "robots.txt blokuje stronę startową",
    "Reguły robots.txt nie pozwalają wyszukiwarce (Googlebot) pobrać strony startowej.",
    "Usuń regułę Disallow blokującą stronę startową (np. „Disallow: /”).",
    Severity.CRITICAL,
    RuleStatus.ERROR,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_NO_SITEMAP = _spec(
    "site.robots.no_sitemap",
    "robots.txt bez wpisu Sitemap",
    "Wpis „Sitemap:” w robots.txt ułatwia wyszukiwarkom znalezienie mapy strony.",
    "Dodaj do robots.txt wiersz „Sitemap: https://…/sitemap.xml”.",
    Severity.LOW,
    RuleStatus.INFO,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_BLOCKS_LINKED = _spec(
    "site.robots.blocks_linked",
    "robots.txt blokuje linkowane strony",
    "Strony linkowane wewnętrznie są zablokowane w robots.txt – wyszukiwarka nie pozna ich treści.",
    "Sprawdź, czy blokada jest zamierzona; jeśli strona ma być w wynikach, odblokuj ją.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_BLOCKS_SITEMAP = _spec(
    "site.robots.blocks_sitemap_urls",
    "robots.txt blokuje adresy z sitemap",
    "Sitemap zgłasza adresy do indeksowania, a robots.txt zabrania ich pobierania – sprzeczne "
    "sygnały.",
    "Usuń zablokowane adresy z sitemap albo odblokuj je w robots.txt.",
    Severity.MEDIUM,
    RuleStatus.ERROR,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_BLOCKS_RESOURCES = _spec(
    "site.robots.blocks_resources",
    "robots.txt blokuje CSS lub JavaScript",
    "Zablokowane arkusze stylów i skrypty uniemożliwiają wyszukiwarce poprawne wyrenderowanie "
    "strony.",
    "Zezwól w robots.txt na pobieranie plików CSS i JS potrzebnych do wyświetlenia strony.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)
ROBOTS_FORMAT = _spec(
    "site.robots.format",
    "Format pliku robots.txt",
    "robots.txt powinien mieć typ text/plain, nie przekraczać 500 KiB (dalsza część jest "
    "ignorowana przez Google) i zawierać tylko rozpoznawane dyrektywy (User-agent, Allow, "
    "Disallow, Sitemap). Nierozpoznane wiersze są pomijane przez roboty.",
    "Serwuj robots.txt jako text/plain, popraw lub usuń nierozpoznane wiersze i skróć plik, "
    "jeśli jest bardzo duży.",
    Severity.LOW,
    RuleStatus.WARNING,
    subcategory="Robots.txt",
    source=IssueSource.ROBOTS,
)

# --- sitemap ---------------------------------------------------------------------------------


def _sitemap_spec(
    rule_id: str,
    title: str,
    description: str,
    recommendation: str,
    severity: Severity,
    status: RuleStatus,
) -> IssueSpec:
    return _spec(
        rule_id,
        title,
        description,
        recommendation,
        severity,
        status,
        subcategory="Sitemap",
        source=IssueSource.SITEMAP,
    )


SITEMAP_MISSING = _sitemap_spec(
    "site.sitemap.missing",
    "Nie znaleziono sitemap",
    "Nie znaleziono mapy strony (ani w robots.txt, ani pod /sitemap.xml).",
    "Przygotuj sitemap.xml z adresami indeksowalnych stron i wskaż ją w robots.txt.",
    Severity.LOW,
    RuleStatus.WARNING,
)
SITEMAP_FILE_ERRORS = _sitemap_spec(
    "site.sitemap.file_errors",
    "Błędne pliki sitemap",
    "Pliki sitemap, których nie udało się pobrać albo które nie są poprawnym XML.",
    "Popraw adres albo składnię pliku sitemap (walidator XML).",
    Severity.MEDIUM,
    RuleStatus.ERROR,
)
SITEMAP_INVALID = _sitemap_spec(
    "site.sitemap.invalid_entries",
    "Niepoprawne wpisy w sitemap",
    "Wpisy <loc>, które nie są pełnymi adresami http(s).",
    "Podawaj w <loc> pełne adresy z https://.",
    Severity.MEDIUM,
    RuleStatus.ERROR,
)
SITEMAP_OUT_OF_SCOPE = _sitemap_spec(
    "site.sitemap.out_of_scope",
    "Adresy spoza witryny w sitemap",
    "Sitemap zawiera adresy z innej domeny lub hosta niż skanowana witryna.",
    "Umieszczaj w sitemap tylko adresy tej witryny.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
)
SITEMAP_DUPLICATES = _sitemap_spec(
    "site.sitemap.duplicates",
    "Powtórzone adresy w sitemap",
    "Ten sam adres występuje w sitemap kilka razy.",
    "Usuń powtórzenia z sitemap.",
    Severity.LOW,
    RuleStatus.INFO,
)
SITEMAP_ERRORS = _sitemap_spec(
    "site.sitemap.error_urls",
    "Adresy z błędem w sitemap (4xx/5xx)",
    "Sitemap zawiera adresy zwracające błąd albo niedostępne.",
    "Usuń z sitemap adresy, które nie działają.",
    Severity.HIGH,
    RuleStatus.ERROR,
)
SITEMAP_REDIRECTS = _sitemap_spec(
    "site.sitemap.redirects",
    "Przekierowania w sitemap",
    "Sitemap zawiera adresy, które przekierowują – powinna zawierać adresy docelowe.",
    "Zastąp w sitemap adresy przekierowujące adresami docelowymi.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
)
SITEMAP_NOINDEX = _sitemap_spec(
    "site.sitemap.noindex",
    "Strony noindex w sitemap",
    "Sitemap zgłasza do indeksowania strony z noindex – sprzeczne sygnały.",
    "Usuń strony noindex z sitemap albo zdejmij z nich noindex.",
    Severity.HIGH,
    RuleStatus.ERROR,
)
SITEMAP_CANONICALIZED = _sitemap_spec(
    "site.sitemap.canonicalized",
    "Adresy z innym canonical w sitemap",
    "Sitemap zawiera adresy, których canonical wskazuje inną stronę.",
    "Umieszczaj w sitemap tylko adresy kanoniczne.",
    Severity.MEDIUM,
    RuleStatus.WARNING,
)
SITEMAP_UNCHECKED = _sitemap_spec(
    "site.sitemap.unchecked",
    "Adresy z sitemap niesprawdzone",
    "Adresy z sitemap, których crawler nie odwiedził (limit stron, głębokości lub filtry) – ich "
    "stanu nie znamy.",
    "Zwiększ limit stron, aby sprawdzić całą sitemap.",
    Severity.LOW,
    RuleStatus.INFO,
)
SITEMAP_MISSING_PAGES = _sitemap_spec(
    "site.sitemap.missing_pages",
    "Indeksowalne strony spoza sitemap",
    "Strony znalezione przez crawler i indeksowalne, których nie ma w sitemap.",
    "Dodaj ważne strony do sitemap.",
    Severity.LOW,
    RuleStatus.INFO,
)


@dataclass
class SeoAnalysis:
    issues: list[Issue] = field(default_factory=list)
    comparison: SitemapComparison | None = None
    counts: dict[str, int] = field(default_factory=dict)


def analyze_seo(
    data: SiteData, graph: LinkGraph, index: dict[str, IndexabilityResult]
) -> SeoAnalysis:
    result = SeoAnalysis()
    candidates = [
        page
        for page in data.pages
        if index[page.address].status in (Indexability.INDEXABLE, Indexability.CONDITIONAL)
    ]
    _duplicates(data, candidates, result)
    _canonicals(data, result)
    _indexability(data, index, result)
    _hreflang(data, result)
    _links(data, graph, result)
    _robots(data, graph, result)
    _sitemap(data, index, result)
    return result


def _add(
    result: SeoAnalysis,
    builder: IssueBuilder,
    total: int,
    *,
    message: str = "",
    scope: IssueScope | None = None,
) -> None:
    issue = builder.build(total, message=message, scope=scope)
    if issue is not None:
        result.issues.append(issue)


# --- duplikaty -------------------------------------------------------------------------------


def _exact(
    result: SeoAnalysis,
    spec: IssueSpec,
    values: dict[str, str],
    total: int,
    label: str,
    count_key: str,
) -> set[str]:
    groups = similarity.exact_groups(values)
    builder = IssueBuilder(spec)
    for number, group in enumerate(groups, 1):
        value = values[group[0]]
        for url in group:
            builder.add(url, f"grupa {number} ({pages_text(len(group))}): {label} „{value[:120]}”")
    affected = {url for group in groups for url in group}
    result.counts[count_key] = len(affected)
    _add(
        result,
        builder,
        total,
        message=f"{spec.title}: {len(groups)} grup(y), {affected_text(len(affected))}.",
    )
    return affected


def _similar_short(
    result: SeoAnalysis,
    spec: IssueSpec,
    values: dict[str, str],
    threshold: float,
    min_tokens: int,
    total: int,
    label: str,
) -> None:
    tokens = {
        url: [w for w in similarity.normalize_text(text).split() if w]
        for url, text in values.items()
    }
    frequency = Counter(word for words in tokens.values() for word in set(words))
    common = {
        word for word, count in frequency.items() if len(tokens) >= 4 and count / len(tokens) > 0.5
    }
    sets = {
        url: [w for w in words if w not in common]
        for url, words in tokens.items()
        if len([w for w in words if w not in common]) >= min_tokens
    }
    pairs = [
        pair
        for pair in similarity.similar_pairs(sets, threshold)
        if similarity.normalize_text(values[pair[0]]) != similarity.normalize_text(values[pair[1]])
    ]
    builder = IssueBuilder(spec)
    for number, group in enumerate(similarity.group_pairs(pairs), 1):
        for url in group:
            builder.add(url, f"grupa {number}: {label} „{values[url][:120]}”")
    _add(result, builder, total)


def _duplicates(data: SiteData, candidates: list[PageRecord], result: SeoAnalysis) -> None:
    total = data.total
    titles = {p.address: data.facts(p).title for p in candidates if data.facts(p).title}
    descriptions = {
        p.address: data.facts(p).description for p in candidates if data.facts(p).description
    }
    h1 = {
        p.address: data.facts(p).h1[0]
        for p in candidates
        if data.facts(p).h1 and data.facts(p).h1[0]
    }
    _exact(result, DUPLICATE_TITLE, titles, total, "title", "duplicate_titles")
    _similar_short(result, SIMILAR_TITLES, titles, SIMILAR_TITLE_THRESHOLD, 4, total, "title")
    _exact(result, DUPLICATE_DESCRIPTION, descriptions, total, "opis", "duplicate_descriptions")
    _similar_short(
        result, SIMILAR_DESCRIPTIONS, descriptions, SIMILAR_DESCRIPTION_THRESHOLD, 5, total, "opis"
    )
    _exact(result, DUPLICATE_H1, h1, total, "H1", "duplicate_h1")

    # Duplikat: identyczna treść główna (skrót) albo podobieństwo ≥ 95% (np. inny tylko H1);
    # bardzo podobna treść: 85–95%.
    hashes = {
        p.address: data.facts(p).content_hash
        for p in candidates
        if data.facts(p).word_count >= MIN_WORDS_FOR_DUPLICATE and data.facts(p).content_hash
    }
    duplicate_pairs: list[tuple[str, str, float]] = [
        (group[0], other, 1.0) for group in similarity.exact_groups(hashes) for other in group[1:]
    ]
    sketches = {
        p.address: data.facts(p).content_sketch
        for p in candidates
        if data.facts(p).word_count >= MIN_WORDS_FOR_CONTENT and data.facts(p).content_sketch
    }
    similar_pairs: list[tuple[str, str, float]] = []
    for first, second, score in similarity.similar_sketches(sketches, SIMILAR_CONTENT_THRESHOLD):
        target = duplicate_pairs if score >= DUPLICATE_CONTENT_THRESHOLD else similar_pairs
        target.append((first, second, score))
    best: dict[str, float] = defaultdict(float)
    for first, second, score in duplicate_pairs + similar_pairs:
        best[first] = max(best[first], score)
        best[second] = max(best[second], score)
    duplicate_groups = similarity.group_pairs(duplicate_pairs)
    duplicated = {url for group in duplicate_groups for url in group}
    builder = IssueBuilder(DUPLICATE_CONTENT)
    for number, group in enumerate(duplicate_groups, 1):
        for url in group:
            builder.add(
                url, f"grupa {number} ({pages_text(len(group))}): podobieństwo {best[url]:.0%}"
            )
    _add(result, builder, total)
    remaining = [pair for pair in similar_pairs if not {pair[0], pair[1]} <= duplicated]
    builder = IssueBuilder(SIMILAR_CONTENT)
    for number, group in enumerate(similarity.group_pairs(remaining), 1):
        for url in group:
            builder.add(url, f"grupa {number}: podobieństwo do {best[url]:.0%}")
    _add(result, builder, total)
    result.counts["similar_content"] = len(best)


# --- canonical -------------------------------------------------------------------------------


def _canonicals(data: SiteData, result: SeoAnalysis) -> None:
    total = data.total
    builders = {
        spec.rule_id: IssueBuilder(spec)
        for spec in (
            CANONICAL_BROKEN,
            CANONICAL_REDIRECT,
            CANONICAL_NOINDEX,
            CANONICAL_CHAIN,
            SHARED_CANONICAL,
        )
    }
    for page in data.pages:
        facts = data.facts(page)
        targets = list(dict.fromkeys(c for c in facts.canonicals if c))
        if len(targets) != 1:
            continue
        target = targets[0]
        if normalize_url(target) == normalize_url(page.address) or not data.is_internal(target):
            continue
        builders[SHARED_CANONICAL.rule_id].add(page.address, f"canonical → {target}")
        record = data.record_for(target)
        if record is None:
            continue  # cel nieodwiedzony – stan nieznany
        if record.status is None or record.status >= 400:
            state = f"HTTP {record.status}" if record.status else (record.error or "błąd pobrania")
            builders[CANONICAL_BROKEN.rule_id].add(page.address, f"canonical → {target} ({state})")
            continue
        if record.final_url and normalize_url(record.final_url) != normalize_url(target):
            builders[CANONICAL_REDIRECT.rule_id].add(
                page.address, f"canonical → {target} przekierowuje do {record.final_url}"
            )
        target_page = data.page_for(target)
        if target_page is None or target_page.facts is None:
            continue
        if target_page.facts.noindex:
            builders[CANONICAL_NOINDEX.rule_id].add(
                page.address, f"canonical → {target} (strona ma noindex)"
            )
        next_targets = [c for c in target_page.facts.canonicals if c]
        if next_targets and normalize_url(next_targets[0]) != normalize_url(target_page.address):
            builders[CANONICAL_CHAIN.rule_id].add(
                page.address, f"{page.address} → {target} → {next_targets[0]}"
            )
    for builder in builders.values():
        _add(result, builder, total)
    result.counts["canonical_site_problems_urls"] = len(
        {
            url
            for rule_id, builder in builders.items()
            if rule_id != SHARED_CANONICAL.rule_id
            for url in builder.urls
        }
    )


# --- indeksowalność i hreflang ---------------------------------------------------------------


def _indexability(
    data: SiteData, index: dict[str, IndexabilityResult], result: SeoAnalysis
) -> None:
    not_indexable = IssueBuilder(NOT_INDEXABLE)
    conditional = IssueBuilder(CONDITIONAL)
    for page in data.pages:
        verdict = index[page.address]
        if verdict.status is Indexability.NOT_INDEXABLE:
            not_indexable.add(page.address, verdict.description)
        elif verdict.status is Indexability.CONDITIONAL:
            conditional.add(page.address, verdict.description)
    _add(result, not_indexable, data.total)
    _add(result, conditional, data.total)


def _hreflang(data: SiteData, result: SeoAnalysis) -> None:
    missing_return = IssueBuilder(HREFLANG_RETURN)
    bad_target = IssueBuilder(HREFLANG_TARGET)
    for page in data.pages:
        facts = data.facts(page)
        own_key = url_key(page.address)
        for lang, url in facts.hreflang:
            if not url or url_key(url) == own_key or not data.is_internal(url):
                continue
            record = data.record_for(url)
            if record is None:
                continue
            if record.status is None or record.status >= 400:
                bad_target.add(page.address, f"{lang} → {url} (HTTP {record.status or 'błąd'})")
                continue
            if record.final_url and normalize_url(record.final_url) != normalize_url(url):
                bad_target.add(page.address, f"{lang} → {url} przekierowuje do {record.final_url}")
            target = data.page_for(url)
            if target is None or target.facts is None:
                continue
            back = {url_key(other) for _lang, other in target.facts.hreflang if other}
            if own_key not in back:
                missing_return.add(
                    page.address, f"{lang} → {target.address} nie wskazuje z powrotem tej strony"
                )
    _add(result, missing_return, data.total)
    _add(result, bad_target, data.total)


# --- linkowanie ------------------------------------------------------------------------------


def _links(data: SiteData, graph: LinkGraph, result: SeoAnalysis) -> None:
    total = data.total
    broken = IssueBuilder(BROKEN_LINKS)
    redirects = IssueBuilder(REDIRECT_LINKS)
    canonicalized = IssueBuilder(CANONICALIZED_LINKS)
    seen: set[tuple[str, str]] = set()
    broken_pairs = redirect_pairs = 0
    for edge in graph.edges:
        pair = (edge.source, edge.target)
        if pair in seen:
            continue
        seen.add(pair)
        record = data.record_for(edge.target)
        if record is None:
            continue
        anchor = f"„{edge.anchor[:60]}”" if edge.anchor else "(bez tekstu)"
        if record.status is None or record.status >= 400:
            state = f"HTTP {record.status}" if record.status else (record.error or "błąd pobrania")
            broken.add(edge.source, f"link {anchor} → {edge.target} ({state})")
            broken_pairs += 1
            continue
        if record.final_url and normalize_url(record.final_url) != normalize_url(edge.target):
            redirects.add(
                edge.source, f"link {anchor} → {edge.target} przekierowuje do {record.final_url}"
            )
            redirect_pairs += 1
        target = data.page_for(edge.target)
        if target is not None and target.facts is not None:
            canon = [c for c in target.facts.canonicals if c]
            if canon and url_key(canon[0]) != url_key(target.address):
                canonicalized.add(
                    edge.source, f"link {anchor} → {target.address} (canonical: {canon[0]})"
                )
    _add(
        result,
        broken,
        total,
        message=f"Linki do błędów: {broken_pairs}; {affected_text(len(broken.urls))}.",
    )
    _add(result, redirects, total)
    _add(result, canonicalized, total)
    result.counts["broken_internal_links"] = broken_pairs
    result.counts["redirecting_links"] = redirect_pairs

    start = data.page_for(data.site.final_start_url)
    orphans = IssueBuilder(ORPHANS)
    deep = IssueBuilder(DEEP_PAGES)
    for page in data.pages:
        if start is not None and page.address == start.address:
            continue
        if graph.inlinks.get(page.address, 0) == 0:
            origin = (
                "znaleziona tylko w sitemap"
                if page.source == "sitemap"
                else ("brak linków z przeskanowanych stron")
            )
            orphans.add(page.address, origin)
        depth = graph.click_depth.get(page.address)
        if depth is not None and depth >= DEEP_PAGE:
            deep.add(page.address, f"{depth} kliknięć od strony startowej")
    _add(result, orphans, total)
    _add(result, deep, total)
    result.counts["orphans"] = len(orphans.urls)

    anchors: dict[str, set[str]] = defaultdict(set)
    for edge in graph.edges:
        text = similarity.normalize_text(edge.anchor)
        if len(text) >= 3 and text not in GENERIC_TEXTS:
            anchors[text].add(graph.resolved.get(edge.target, edge.target))
    ambiguous = IssueBuilder(AMBIGUOUS_ANCHORS)
    for text, targets in sorted(anchors.items()):
        if len(targets) > 1:
            for target in sorted(targets):
                ambiguous.add(target, f"„{text[:60]}” prowadzi do {len(targets)} różnych adresów")
    _add(result, ambiguous, total)


# --- robots.txt ------------------------------------------------------------------------------


def _robots(data: SiteData, graph: LinkGraph, result: SeoAnalysis) -> None:
    robots = data.robots
    problems_before = len(result.issues)
    if robots is None:
        result.counts["robots_problems"] = 0
        return
    site_wide = IssueScope.SITE_WIDE
    if robots.error:
        builder = IssueBuilder(ROBOTS_ERROR)
        builder.add(robots.url, robots.error)
        _add(result, builder, data.total, scope=site_wide)
    elif not robots.found:
        builder = IssueBuilder(ROBOTS_MISSING)
        builder.add(robots.url, f"HTTP {robots.status}")
        _add(result, builder, data.total, scope=site_wide)
    else:
        start = data.site.final_start_url
        start_decision = robots.decide(start, SEO_BOT)
        if not start_decision.allowed:
            builder = IssueBuilder(ROBOTS_BLOCKS_SITE)
            builder.add(
                robots.url, f"Googlebot nie może pobrać {start} – {start_decision.explanation}"
            )
            _add(result, builder, data.total, scope=site_wide)
        if not robots.sitemaps:
            builder = IssueBuilder(ROBOTS_NO_SITEMAP)
            builder.add(robots.url, "brak wiersza „Sitemap:”")
            _add(result, builder, data.total, scope=site_wide)
        format_problems = []
        if robots.size_bytes > ROBOTS_LIMIT:
            format_problems.append(f"rozmiar {robots.size_bytes // 1024} KiB (limit 500 KiB)")
        if robots.content_type and robots.content_type != "text/plain":
            format_problems.append(f"typ treści {robots.content_type}")
        rules = robots.rules
        if rules is not None and rules.invalid_count:
            line, reason = rules.invalid_lines[0]
            format_problems.append(
                f"nierozpoznane wiersze: {rules.invalid_count} (np. wiersz {line}: {reason})"
            )
        if format_problems:
            builder = IssueBuilder(ROBOTS_FORMAT)
            builder.add(robots.url, "; ".join(format_problems))
            _add(result, builder, data.total, scope=site_wide)
        blocked_links = IssueBuilder(ROBOTS_BLOCKS_LINKED)
        linked_from: dict[str, set[str]] = defaultdict(set)
        for edge in graph.edges:
            linked_from[edge.target].add(edge.source)
        for target, sources in sorted(linked_from.items()):
            decision = robots.decide(target, SEO_BOT)
            if not decision.allowed:
                blocked_links.add(
                    target, f"linkowana z {pages_text(len(sources))}; {decision.explanation}"
                )
        _add(result, blocked_links, data.total)
        sitemap = data.site.sitemap
        if sitemap is not None:
            blocked_sitemap = IssueBuilder(ROBOTS_BLOCKS_SITEMAP)
            for url in sitemap.urls:
                decision = robots.decide(url, SEO_BOT)
                if not decision.allowed:
                    blocked_sitemap.add(
                        url, f"adres z sitemap zablokowany w robots.txt – {decision.explanation}"
                    )
            _add(result, blocked_sitemap, data.total)
        resources: dict[str, set[str]] = defaultdict(set)
        for page in data.pages:
            for resource in data.facts(page).resources:
                if (
                    resource.kind in ("css", "js")
                    and resource.url
                    and data.is_internal(resource.url)
                ):
                    resources[resource.url].add(page.address)
        blocked_resources = IssueBuilder(ROBOTS_BLOCKS_RESOURCES)
        for url, pages in sorted(resources.items()):
            decision = robots.decide(url, SEO_BOT)
            if not decision.allowed:
                blocked_resources.add(
                    url, f"używany na {pages_text(len(pages))}; {decision.explanation}"
                )
        _add(result, blocked_resources, data.total, scope=site_wide)
    result.counts["robots_problems"] = sum(
        1 for issue in result.issues[problems_before:] if issue.is_problem
    )


# --- sitemap ---------------------------------------------------------------------------------


def _sitemap(data: SiteData, index: dict[str, IndexabilityResult], result: SeoAnalysis) -> None:
    sitemap = data.site.sitemap
    before = len(result.issues)
    if sitemap is None:
        result.counts["sitemap_problems"] = 0
        return
    total = data.total
    site_wide = IssueScope.SITE_WIDE
    if not sitemap.found:
        builder = IssueBuilder(SITEMAP_MISSING)
        for url in sitemap.checked or (f"{data.site.final_start_url.rstrip('/')}/sitemap.xml",):
            builder.add(url, "nie znaleziono")
        _add(result, builder, total, scope=site_wide)
    declared = set(data.robots.sitemaps) if data.robots else set()
    file_errors = IssueBuilder(SITEMAP_FILE_ERRORS)
    for file in sitemap.files:
        if not file.error:
            continue
        default_missing = file.status == 404 and file.url not in declared
        if default_missing:
            continue  # brak domyślnej /sitemap.xml raportuje „Nie znaleziono sitemap”
        file_errors.add(file.url, file.error)
    _add(result, file_errors, total, scope=site_wide)
    invalid = IssueBuilder(SITEMAP_INVALID)
    for entry in sitemap.invalid:
        invalid.add(entry, "to nie jest adres http(s)")
    _add(result, invalid, total, scope=site_wide)
    out_of_scope = IssueBuilder(SITEMAP_OUT_OF_SCOPE)
    for entry in dict.fromkeys(sitemap.out_of_scope):
        out_of_scope.add(entry, f"poza zakresem witryny ({data.scope.description})")
    _add(result, out_of_scope, total, scope=site_wide)
    duplicates = IssueBuilder(SITEMAP_DUPLICATES)
    for entry, count in Counter(sitemap.entries).items():
        if count > 1:
            duplicates.add(entry, f"występuje {count}×")
    _add(result, duplicates, total, scope=site_wide)

    errors = IssueBuilder(SITEMAP_ERRORS)
    redirects = IssueBuilder(SITEMAP_REDIRECTS)
    noindex = IssueBuilder(SITEMAP_NOINDEX)
    canonicalized = IssueBuilder(SITEMAP_CANONICALIZED)
    unchecked = IssueBuilder(SITEMAP_UNCHECKED)
    for url in sitemap.urls:
        record = data.record_for(url)
        if record is None:
            unchecked.add(url, "nie odwiedzono")
            continue
        if record.status is None or record.status >= 400:
            state = f"HTTP {record.status}" if record.status else (record.error or "błąd pobrania")
            errors.add(url, state)
            continue
        if record.final_url and normalize_url(record.final_url) != normalize_url(url):
            redirects.add(url, f"przekierowuje do {record.final_url}")
        page = data.page_for(url)
        if page is None or page.facts is None:
            continue
        if page.facts.noindex:
            noindex.add(url, "strona ma noindex")
        canon = [c for c in page.facts.canonicals if c]
        if canon and url_key(canon[0]) != url_key(page.address):
            canonicalized.add(url, f"canonical → {canon[0]}")
    for builder in (errors, redirects, noindex, canonicalized, unchecked):
        _add(result, builder, total, scope=site_wide)

    sitemap_keys = {url_key(url): url for url in sitemap.urls}
    crawl_keys = {
        url_key(page.address): page.address
        for page in data.pages
        if index[page.address].status is Indexability.INDEXABLE
    }
    all_page_keys = {url_key(page.address) for page in data.pages} | {
        url_key(page.url) for page in data.pages
    }
    result.comparison = SitemapComparison(
        only_sitemap=tuple(url for key, url in sitemap_keys.items() if key not in all_page_keys),
        only_crawl=tuple(url for key, url in crawl_keys.items() if key not in sitemap_keys),
        common=tuple(url for key, url in crawl_keys.items() if key in sitemap_keys),
    )
    if sitemap.found:
        missing = IssueBuilder(SITEMAP_MISSING_PAGES)
        for url in result.comparison.only_crawl:
            missing.add(url, "strona indeksowalna, brak w sitemap")
        _add(result, missing, total)
    result.counts["sitemap_problems"] = sum(
        1 for issue in result.issues[before:] if issue.is_problem
    )
