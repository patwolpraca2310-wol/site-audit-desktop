"""Etap 6: podobieństwo tekstu – duplikaty dokładne, podobne krótkie teksty (filtrowanie
prefiksowe zgodne z porównaniem każdy-z-każdym), szkice bottom-k treści, determinizm i
skalowanie dla kilkuset stron."""

from __future__ import annotations

import itertools
import random
import time
import zlib

from audyt_stron.core.seo import similarity

WORDS = [f"slowo{i}" for i in range(300)]


def test_exact_groups_normalize_values() -> None:
    groups = similarity.exact_groups(
        {"a": "Kawa  ziarnista | Firma", "b": "kawa ziarnista | firma ", "c": "Herbata", "d": ""}
    )
    assert groups == [["a", "b"]]


def test_prefix_filtering_matches_brute_force() -> None:
    rng = random.Random(7)
    sets = {f"s{i}": rng.sample(WORDS[:40], rng.randint(3, 12)) for i in range(120)}
    for threshold in (0.5, 0.7, 0.8):
        fast = {(a, b) for a, b, _ in similarity.similar_pairs(sets, threshold)}
        brute = {
            (a, b)
            for a, b in itertools.combinations(sets, 2)
            if similarity.jaccard(sets[a], sets[b]) >= threshold
        }
        assert fast == brute, threshold


def test_group_pairs_is_transitive_and_deterministic() -> None:
    pairs = [("a", "b", 1.0), ("b", "c", 0.9), ("x", "y", 0.8)]
    assert similarity.group_pairs(pairs) == [["a", "b", "c"], ["x", "y"]]


def text(seed: int, words: int = 300) -> str:
    rng = random.Random(seed)
    return " ".join(rng.choice(WORDS) for _ in range(words))


def test_sketches_detect_near_duplicates_only() -> None:
    base = text(1)
    tokens = base.split()
    near = " ".join(tokens[:285] + ["inne"] * 15)
    other = text(2)
    s_base, s_near, s_other = (similarity.sketch(t) for t in (base, near, other))
    assert similarity.sketch_similarity(s_base, s_base) == 1.0
    assert similarity.sketch_similarity(s_base, s_near) > 0.85
    assert similarity.sketch_similarity(s_base, s_other) < 0.2
    pairs = similarity.similar_sketches({"a": s_base, "b": s_near, "c": s_other}, 0.85)
    assert [(a, b) for a, b, _ in pairs] == [("a", "b")]


def test_sketch_is_deterministic() -> None:
    # CRC32 – te same wartości w każdym uruchomieniu (nie zależą od PYTHONHASHSEED)
    assert similarity.sketch("ala ma kota i psa oraz rybki w akwarium") == similarity.sketch(
        "Ala ma kota i psa oraz rybki w akwarium"
    )
    assert similarity.shingles("a b c d e f") == {
        zlib.crc32(b"a b c d e"),
        zlib.crc32(b"b c d e f"),
    }


def test_similarity_scales_to_hundreds_of_pages() -> None:
    sketches = {f"p{i}": similarity.sketch(text(i, 400)) for i in range(500)}
    sketches["dup"] = sketches["p10"]
    started = time.perf_counter()
    pairs = similarity.similar_sketches(sketches, 0.85)
    elapsed = time.perf_counter() - started
    assert [(a, b) for a, b, _ in pairs] == [("p10", "dup")]
    assert elapsed < 3.0, elapsed
