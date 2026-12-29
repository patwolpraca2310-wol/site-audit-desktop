"""Status indeksowalności podstrony z powodem.

Uwzględnia: status HTTP, przekierowanie, typ treści, meta robots, X-Robots-Tag, canonical,
robots.txt i treść ładowaną przez JavaScript. Zasady:

* NOT_INDEXABLE – twardy sygnał wykluczenia (kod 4xx/5xx, przekierowanie, brak HTML, noindex,
  blokada w robots.txt, canonical do innego adresu),
* CONDITIONAL – sygnały sprzeczne albo niepewne (kilka różnych canonicali, canonical do
  wariantu adresu lub do strony niedostępnej, noindex tylko dla wybranych robotów, treść
  zależna od JavaScript bez renderowania) – taka strona nie jest nazywana indeksowalną,
* UNKNOWN – brak danych (błąd pobrania),
* INDEXABLE – brak przeciwwskazań.
"""

from __future__ import annotations

from audyt_stron.core.crawl.models import PageRecord
from audyt_stron.core.net.urls import normalize_url, url_key
from audyt_stron.core.seo import extract
from audyt_stron.core.site.context import SiteData
from audyt_stron.core.site.models import Indexability, IndexabilityResult


def evaluate(record: PageRecord, data: SiteData) -> IndexabilityResult:
    if record.status is None:
        reason = record.error or "strony nie udało się pobrać"
        return IndexabilityResult(Indexability.UNKNOWN, (reason,))
    if record.status >= 400:
        return IndexabilityResult(Indexability.NOT_INDEXABLE, (f"HTTP {record.status}",))
    if 300 <= record.status < 400:
        return IndexabilityResult(Indexability.NOT_INDEXABLE, (f"przekierowanie {record.status}",))
    if record.facts is None:
        reason = record.error or "brak dokumentu HTML"
        return IndexabilityResult(Indexability.NOT_INDEXABLE, (reason,))
    facts = record.facts
    hard: list[str] = []
    soft: list[str] = []
    meta_general = extract.directives_for_search(
        {bot: set(values) for bot, values in facts.meta_robots.items()}
    )
    header_general = extract.directives_for_search(
        {bot: set(values) for bot, values in facts.x_robots.items()}
    )
    if extract.is_noindex(meta_general):
        hard.append("noindex w meta robots")
    if extract.is_noindex(header_general):
        hard.append("noindex w nagłówku X-Robots-Tag")
    general = meta_general | header_general
    if "index" in general and "noindex" in general:
        hard.append("sprzeczne dyrektywy index i noindex (obowiązuje noindex)")
    other_bots = sorted(
        bot
        for source in (facts.meta_robots, facts.x_robots)
        for bot, values in source.items()
        if bot not in (extract.GENERIC_BOT, "googlebot") and extract.is_noindex(values)
    )
    if other_bots and not extract.is_noindex(general):
        soft.append(f"noindex tylko dla: {', '.join(dict.fromkeys(other_bots))}")
    if not data.robots_allows(record.address):
        hard.append("zablokowana w robots.txt")
    canonicals = [c for c in facts.canonicals if c]
    distinct = list(dict.fromkeys(canonicals))
    if len(distinct) > 1:
        soft.append(f"{len(distinct)} różne adresy canonical")
    elif distinct:
        target = distinct[0]
        if normalize_url(target) != normalize_url(record.address):
            target_page = data.page_for(target)
            target_record = data.record_for(target)
            if url_key(target) == url_key(record.address):
                soft.append(f"canonical wskazuje wariant adresu: {target}")
            elif target_record is not None and (target_record.status or 0) >= 400:
                soft.append(
                    f"canonical do strony z HTTP {target_record.status} – wyszukiwarka może "
                    "go zignorować"
                )
            elif target_page is not None and target_page.facts and target_page.facts.noindex:
                soft.append("canonical do strony z noindex – sygnały są sprzeczne")
            else:
                hard.append(f"canonical wskazuje inny adres: {target}")
    if facts.needs_rendering and not facts.rendered:
        soft.append("treść prawdopodobnie ładowana przez JavaScript (nie renderowano)")
    if hard:
        return IndexabilityResult(Indexability.NOT_INDEXABLE, tuple(hard + soft))
    if soft:
        return IndexabilityResult(Indexability.CONDITIONAL, tuple(soft))
    return IndexabilityResult(Indexability.INDEXABLE)
