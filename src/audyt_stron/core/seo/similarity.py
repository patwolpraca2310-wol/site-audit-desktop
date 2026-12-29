"""Wykrywanie duplikatów i podobieństwa tekstu – szybko, deterministycznie, bez modeli AI.

* duplikaty dokładne: grupowanie po znormalizowanej wartości (słownik – O(n)),
* podobne krótkie teksty (title, description): podobieństwo Jaccarda zbiorów słów,
* podobna treść stron: shingle po 5 słów, szkic bottom-k (k najmniejszych skrótów CRC32)
  i estymator Jaccarda na szkicach.

Kandydatów do porównania wyznacza filtrowanie prefiksowe (All-Pairs): dwa zbiory o
podobieństwie ≥ t muszą mieć wspólny element wśród pierwszych ``len - ceil(t·len) + 1``
elementów w globalnym porządku rzadkości. Dzięki temu nie porównujemy każdej pary stron.
"""

from __future__ import annotations

import math
import re
import zlib
from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from typing import TypeVar

K = TypeVar("K", bound=Hashable)
T = TypeVar("T", bound=Hashable)

SHINGLE_WORDS = 5
SKETCH_SIZE = 128
_NORMALIZE = re.compile(r"[\s ]+")
_WORD = re.compile(r"\w+", re.UNICODE)


def normalize_text(value: str) -> str:
    """Wartość do porównań: małe litery, pojedyncze spacje, bez znaków na brzegach."""
    return _NORMALIZE.sub(" ", value).strip(" .,;:-–—|•").lower()


def exact_groups(values: Mapping[K, str]) -> list[list[K]]:
    """Grupy kluczy o identycznej (znormalizowanej, niepustej) wartości."""
    buckets: dict[str, list[K]] = defaultdict(list)
    for key, value in values.items():
        normalized = normalize_text(value)
        if normalized:
            buckets[normalized].append(key)
    return [group for group in buckets.values() if len(group) > 1]


def jaccard(a: Iterable[T], b: Iterable[T]) -> float:
    first, second = set(a), set(b)
    if not first and not second:
        return 1.0
    return len(first & second) / len(first | second)


def similar_pairs(
    sets: Mapping[K, Sequence[T] | frozenset[T] | set[T]], threshold: float
) -> list[tuple[K, K, float]]:
    """Pary kluczy, których zbiory mają podobieństwo Jaccarda ≥ ``threshold``.

    Filtrowanie prefiksowe: elementy każdego zbioru porządkujemy od najrzadszych; para może
    osiągnąć próg tylko wtedy, gdy dzieli element w prefiksie któregoś ze zbiorów.
    """
    frequency: dict[T, int] = defaultdict(int)
    prepared: dict[K, list[T]] = {}
    for key, items in sets.items():
        unique = list(dict.fromkeys(items))
        if unique:
            prepared[key] = unique
            for item in unique:
                frequency[item] += 1
    index: dict[T, list[K]] = defaultdict(list)
    candidates: set[tuple[K, K]] = set()
    order = {key: position for position, key in enumerate(prepared)}
    for key, items in prepared.items():
        items.sort(key=lambda item: (frequency[item], repr(item)))
        prefix = len(items) - math.ceil(threshold * len(items)) + 1
        for item in items[: max(1, prefix)]:
            for other in index[item]:
                pair = (other, key) if order[other] < order[key] else (key, other)
                candidates.add(pair)
            index[item].append(key)
    result = []
    for first, second in sorted(candidates, key=lambda pair: (order[pair[0]], order[pair[1]])):
        score = jaccard(prepared[first], prepared[second])
        if score >= threshold:
            result.append((first, second, score))
    return result


def group_pairs(pairs: Iterable[tuple[K, K, float]]) -> list[list[K]]:
    """Łączy pary podobnych elementów w grupy (union-find); kolejność deterministyczna."""
    parent: dict[K, K] = {}
    seen: list[K] = []

    def find(item: K) -> K:
        if item not in parent:
            parent[item] = item
            seen.append(item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for first, second, _score in pairs:
        root_a, root_b = find(first), find(second)
        if root_a != root_b:
            parent[root_b] = root_a
    groups: dict[K, list[K]] = defaultdict(list)
    for item in seen:
        groups[find(item)].append(item)
    return [group for group in groups.values() if len(group) > 1]


# --- treść stron -----------------------------------------------------------------------------


def shingles(text: str, size: int = SHINGLE_WORDS) -> set[int]:
    """Zbiór skrótów CRC32 kolejnych ciągów ``size`` słów (deterministyczny)."""
    tokens = _WORD.findall(text.lower())
    if len(tokens) < size:
        return {zlib.crc32(" ".join(tokens).encode())} if tokens else set()
    return {
        zlib.crc32(" ".join(tokens[index : index + size]).encode())
        for index in range(len(tokens) - size + 1)
    }


def sketch(text: str, size: int = SKETCH_SIZE) -> tuple[int, ...]:
    """Szkic bottom-k: ``size`` najmniejszych skrótów shingli (posortowanych rosnąco)."""
    return tuple(sorted(shingles(text))[:size])


def sketch_similarity(a: Sequence[int], b: Sequence[int], size: int = SKETCH_SIZE) -> float:
    """Estymator Jaccarda z dwóch szkiców bottom-k."""
    if not a or not b:
        return 0.0
    first, second = set(a), set(b)
    union_bottom = sorted(first | second)[:size]
    shared = sum(1 for value in union_bottom if value in first and value in second)
    return shared / len(union_bottom)


def similar_sketches(
    sketches: Mapping[K, Sequence[int]], threshold: float
) -> list[tuple[K, K, float]]:
    """Pary stron o podobnej treści: kandydaci z filtrowania prefiksowego na szkicach,
    weryfikacja estymatorem bottom-k."""
    # Luźniejszy próg dla kandydatów – szkice jako zbiory mają nieco niższy Jaccard.
    loose = similar_pairs(sketches, max(0.0, threshold - 0.15))
    result = []
    for first, second, _score in loose:
        score = sketch_similarity(sketches[first], sketches[second])
        if score >= threshold:
            result.append((first, second, score))
    return result
