"""Wybór reprezentatywnych podstron do kosztownych pomiarów (Lighthouse, axe-core).

Gdy crawler znalazł więcej stron niż limit, wybór jest HEURYSTYCZNY: najpierw strona główna,
potem po kolei po jednej stronie każdego typu – usługa, produkt, kategoria, artykuł, kontakt,
o nas, inne – i kolejne rundy, aż do limitu. W obrębie typu pierwszeństwo mają strony
indeksowalne, płytsze (mniej kliknięć od startowej) i częściej linkowane. Typ strony to
heurystyka Etapu 6 (adres, schema.org, treść).
"""

from __future__ import annotations

from collections.abc import Sequence

from audyt_stron.core.crawl.models import PageRecord, SiteAudit
from audyt_stron.core.net.urls import url_key
from audyt_stron.core.perf.models import PageSelection
from audyt_stron.core.seo.page_type import PageType
from audyt_stron.core.site.models import Indexability

TYPE_ORDER = (
    PageType.SERVICE,
    PageType.PRODUCT,
    PageType.CATEGORY,
    PageType.ARTICLE,
    PageType.CONTACT,
    PageType.ABOUT,
    PageType.OTHER,
    PageType.HOME,
)
HEURISTIC_NOTE = (
    "Wybór heurystyczny: strona główna, a potem kolejno strony usług, produktów, kategorii, "
    "artykułów i pozostałe (typ strony rozpoznany heurystycznie), w obrębie typu najpłytsze "
    "i najczęściej linkowane strony indeksowalne."
)


def _page_type(page: PageRecord) -> PageType:
    return page.facts.page_type if page.facts is not None else PageType.OTHER


def select_pages(site: SiteAudit, limit: int, *, preferred: Sequence[str] = ()) -> PageSelection:
    """Wybiera do ``limit`` stron. ``preferred`` – adresy już przeanalizowane w przeglądarce
    podczas skanowania (np. axe-core przy renderowaniu JavaScript) – trafiają do wyboru zaraz
    po stronie startowej, bez ponownego renderowania."""
    candidates = [page for page in site.pages if page.ok and not page.unavailable]
    limit = max(0, limit)
    if not candidates or limit == 0:
        return PageSelection(limit=limit, candidates=len(candidates))

    def weight(page: PageRecord) -> tuple[int, int, int, str]:
        insight = site.insights.get(page.address)
        indexable = insight is not None and insight.indexability.status is Indexability.INDEXABLE
        depth = insight.click_depth if insight and insight.click_depth is not None else page.depth
        inlinks = insight.inlinks if insight else 0
        return (0 if indexable else 1, depth, -inlinks, page.address)

    start_key = url_key(site.final_start_url)
    start = next((p for p in candidates if url_key(p.address) == start_key), None)
    if start is None:
        start = min(candidates, key=lambda p: (p.depth, p.address))
    chosen: list[tuple[str, str]] = [(start.address, "strona główna / startowa")]
    if len(candidates) <= limit:
        for page in sorted(candidates, key=weight):
            if page is not start:
                chosen.append((page.address, _page_type(page).label))
        return PageSelection(
            limit=limit,
            candidates=len(candidates),
            selected=tuple(chosen[:limit]),
            note=f"Zbadano wszystkie strony ({len(chosen)}) – mieszczą się w limicie {limit}.",
        )
    chosen_urls = {start.address}
    for url in preferred:
        if len(chosen) >= limit:
            break
        page = next((p for p in candidates if p.address == url), None)
        if page is not None and page.address not in chosen_urls:
            chosen.append((page.address, "wyrenderowana już podczas skanowania"))
            chosen_urls.add(page.address)
    buckets: dict[PageType, list[PageRecord]] = {kind: [] for kind in TYPE_ORDER}
    for page in sorted(candidates, key=weight):
        if page.address not in chosen_urls:
            buckets[_page_type(page)].append(page)
    while len(chosen) < limit and any(buckets.values()):
        for kind in TYPE_ORDER:
            if buckets[kind] and len(chosen) < limit:
                page = buckets[kind].pop(0)
                chosen.append((page.address, f"{kind.label} (typ rozpoznany heurystycznie)"))
    return PageSelection(
        limit=limit,
        candidates=len(candidates),
        selected=tuple(chosen),
        heuristic=True,
        note=f"Zbadano {len(chosen)} z {len(candidates)} stron (limit {limit}). {HEURISTIC_NOTE}",
    )


def single_page(url: str) -> PageSelection:
    return PageSelection(limit=1, candidates=1, selected=((url, "badany adres"),))


def selected_urls(selection: PageSelection | None) -> Sequence[str]:
    return [url for url, _reason in selection.selected] if selection else []
