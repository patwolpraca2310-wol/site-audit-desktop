"""Mapa linkowania wewnętrznego: krawędzie, linki przychodzące i wychodzące, głębokość
kliknięć (BFS od strony startowej) – dane do analizy, wizualizacji i raportu."""

from __future__ import annotations

from collections import defaultdict, deque

from audyt_stron.core.site.context import SiteData
from audyt_stron.core.site.models import LinkEdge, LinkGraph

MAX_EDGES = 100_000


def build_link_graph(data: SiteData) -> LinkGraph:
    edges: list[LinkEdge] = []
    resolved: dict[str, str] = {}
    sources_of: dict[str, set[str]] = defaultdict(set)
    targets_of: dict[str, set[str]] = defaultdict(set)
    for page in data.pages:
        facts = data.facts(page)
        source = page.address
        for link in facts.links:
            if not data.is_internal(link.target):
                continue
            if len(edges) < MAX_EDGES:
                edges.append(LinkEdge(source, link.target, link.anchor, link.nofollow))
            if link.target not in resolved:
                target_page = data.page_for(link.target)
                if target_page is not None:
                    resolved[link.target] = target_page.address
            target = resolved.get(link.target, link.target)
            if target == source:
                continue
            targets_of[source].add(target)
            if link.target in resolved:
                sources_of[target].add(source)
    start = data.page_for(data.site.final_start_url) or data.page_for(data.site.start_url)
    analysed = {page.address for page in data.pages}
    depth: dict[str, int] = {}
    if start is not None:
        depth[start.address] = 0
        queue = deque([start.address])
        while queue:
            current = queue.popleft()
            for target in targets_of.get(current, ()):
                if target in analysed and target not in depth:
                    depth[target] = depth[current] + 1
                    queue.append(target)
    return LinkGraph(
        edges=tuple(edges),
        inlinks={page.address: len(sources_of.get(page.address, ())) for page in data.pages},
        outlinks={page.address: len(targets_of.get(page.address, ())) for page in data.pages},
        click_depth=depth,
        resolved=resolved,
    )
