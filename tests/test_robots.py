"""Poprawka Etapu 6: parser robots.txt (RFC 9309 i praktyka Google) – wildcard ``*``, znacznik
końca ``$``, Allow/Disallow, konflikty, najdłuższa reguła, grupy User-agent, parametry,
zakodowane adresy, puste reguły oraz użycie w crawlerze i analizie witryny."""

from __future__ import annotations

import pytest
from tests.test_crawler import crawl, page, skipped
from tests.test_site_seo import BASE, absolute, issue, robots, seo_page

from audyt_stron.core.crawl.robots import parse_robots
from audyt_stron.core.crawl.robots_rules import (
    RobotsRules,
    normalize_path,
    product_token,
    url_path,
)

UA = "AudytowanieStron/0.9.0 (+desktop; audyt stron) Mozilla/5.0"


def allowed(text: str, path: str, agent: str = "Googlebot") -> bool:
    return RobotsRules.parse(text).allows(f"https://example.com{path}", agent)


# --- wzorce ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/produkty?sort=cena", False),
        ("/kategoria/buty?sort=asc&kolor=czarny", False),
        ("/kategoria/buty?kolor=czarny&sort=asc", True),  # „&sort=” wymaga reguły /*&sort=
        ("/produkty?strona=2", True),
        ("/sort=cena", True),  # bez znaku zapytania wzorzec nie pasuje
        ("/produkty", True),
    ],
)
def test_wildcard_with_query_parameter(path: str, expected: bool) -> None:
    assert allowed("User-agent: *\nDisallow: /*?sort=\n", path) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/pliki/cennik.pdf", False),
        ("/cennik.pdf", False),
        ("/cennik.pdf?wersja=2", True),  # „$” – adres musi się kończyć na .pdf
        ("/cennik.pdf.html", True),
        ("/cennik.PDF", True),  # ścieżki są porównywane z rozróżnianiem wielkości liter
    ],
)
def test_end_anchor(path: str, expected: bool) -> None:
    assert allowed("User-agent: *\nDisallow: /*.pdf$\n", path) is expected


def test_anchor_without_wildcard_matches_exact_path() -> None:
    text = "User-agent: *\nDisallow: /\nAllow: /$\n"
    assert allowed(text, "/") is True  # „/$” (2 znaki) jest dłuższe niż „/”
    assert allowed(text, "/oferta") is False


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/public/", True),
        ("/public/cennik.html", True),
        ("/publiczne", False),
        ("/", False),
        ("/kontakt", False),
    ],
)
def test_allow_inside_disallowed_site(path: str, expected: bool) -> None:
    assert allowed("User-agent: *\nAllow: /public/\nDisallow: /\n", path) is expected


def test_longest_rule_wins_regardless_of_order() -> None:
    text = "User-agent: *\nDisallow: /katalog/\nAllow: /katalog/publiczne/\n"
    reversed_text = "User-agent: *\nAllow: /katalog/publiczne/\nDisallow: /katalog/\n"
    for robots_text in (text, reversed_text):
        assert allowed(robots_text, "/katalog/publiczne/strona") is True
        assert allowed(robots_text, "/katalog/prywatne") is False


def test_more_specific_disallow_beats_shorter_allow() -> None:
    # Przykład z dokumentacji Google: „/*.htm” (6 znaków) jest dłuższe niż „/page” (5).
    text = "User-agent: *\nAllow: /page\nDisallow: /*.htm\n"
    assert allowed(text, "/page.htm") is False
    assert allowed(text, "/page") is True
    assert allowed("User-agent: *\nAllow: /$\nDisallow: /\n", "/page.htm") is False


def test_conflict_of_equal_length_prefers_allow() -> None:
    text = "User-agent: *\nDisallow: /strona\nAllow: /strona\n"
    assert allowed(text, "/strona/a") is True
    wildcard = "User-agent: *\nDisallow: /*.php\nAllow: /a*.php\n"  # obie reguły po 6 znaków
    assert allowed(wildcard, "/a.php") is True


def test_several_matching_rules_use_the_most_specific() -> None:
    text = (
        "User-agent: *\n"
        "Disallow: /sklep\n"
        "Allow: /sklep/produkt\n"
        "Disallow: /sklep/produkt/*?wariant=\n"
        "Allow: /sklep/produkt/*?wariant=domyslny$\n"
    )
    decision = RobotsRules.parse(text).decide(
        "https://example.com/sklep/produkt/1?wariant=czerwony", "Googlebot"
    )
    assert decision.allowed is False and decision.rule is not None and decision.rule.line == 4
    assert allowed(text, "/sklep/produkt/1?wariant=domyslny") is True
    assert allowed(text, "/sklep/produkt/1") is True
    assert allowed(text, "/sklep/koszyk") is False


def test_no_matching_rule_allows() -> None:
    rules = RobotsRules.parse("User-agent: *\nDisallow: /admin/\n")
    decision = rules.decide("https://example.com/oferta", "Googlebot")
    assert decision.allowed and decision.rule is None
    assert "żadna reguła" in decision.explanation


def test_empty_rules() -> None:
    assert allowed("User-agent: *\nDisallow:\n", "/cokolwiek") is True
    assert allowed("User-agent: *\nAllow:\nDisallow: /tajne\n", "/tajne/plik") is False
    assert allowed("", "/cokolwiek") is True
    assert allowed("# tylko komentarz\n\n", "/admin") is True


def test_robots_txt_itself_is_always_allowed() -> None:
    assert allowed("User-agent: *\nDisallow: /\n", "/robots.txt") is True


def test_wildcards_do_not_backtrack_exponentially() -> None:
    pattern = "/" + "*a" * 30 + "$"
    long_path = "/" + "a" * 3000 + "b"
    assert allowed(f"User-agent: *\nDisallow: {pattern}\n", long_path) is True
    assert allowed(f"User-agent: *\nDisallow: {pattern}\n", "/" + "a" * 3000) is False


# --- grupy User-agent -------------------------------------------------------------------------


def test_specific_user_agent_group_replaces_star_group() -> None:
    text = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: Googlebot\nDisallow: /tylko-dla-ludzi/\n\n"
        "User-agent: Bingbot\nDisallow:\n"
    )
    assert allowed(text, "/oferta", "Googlebot") is True
    assert allowed(text, "/tylko-dla-ludzi/x", "Googlebot/2.1 (+http://www.google.com)") is False
    assert allowed(text, "/oferta", "bingbot") is True  # pusty Disallow w grupie robota
    assert allowed(text, "/oferta", "InnyRobot") is False  # grupa „*”
    assert allowed(text, "/oferta", UA) is False


def test_user_agent_matching_is_case_insensitive_and_uses_product_token() -> None:
    text = "User-agent: AUDYTOWANIESTRON\nDisallow: /test/\n"
    assert allowed(text, "/test/a", UA) is False
    assert allowed(text, "/test/a", "Googlebot") is True  # brak grupy „*” = brak ograniczeń
    assert product_token(UA) == "audytowaniestron"
    assert product_token("Googlebot-Image/1.0") == "googlebot-image"


def test_multiple_user_agents_share_one_group_and_groups_are_merged() -> None:
    text = (
        "User-agent: Googlebot\nUser-agent: Bingbot\nDisallow: /wspolne/\n\n"
        "User-agent: *\nDisallow: /dla-wszystkich/\n\n"
        "User-agent: googlebot\nDisallow: /tylko-google/\n"
    )
    rules = RobotsRules.parse(text)
    assert len(rules.groups) == 3
    assert allowed(text, "/wspolne/a", "Bingbot") is False
    assert allowed(text, "/tylko-google/a", "Googlebot") is False  # grupy połączone
    assert allowed(text, "/wspolne/a", "Googlebot") is False
    assert allowed(text, "/dla-wszystkich/a", "Googlebot") is True  # „*” nie jest dołączana
    assert allowed(text, "/dla-wszystkich/a", "Yandex") is False


def test_sitemap_line_does_not_split_user_agent_group() -> None:
    text = "User-agent: a\nSitemap: /mapa.xml\nUser-agent: b\nDisallow: /x\n"
    assert allowed(text, "/x", "b") is False and allowed(text, "/x", "a") is False


def test_rules_before_user_agent_and_invalid_lines_are_reported() -> None:
    rules = RobotsRules.parse(
        "Disallow: /bez-grupy\n"
        "User-agent: *\n"
        "Disallow: admin\n"
        "Nieznane: wartość\n"
        "Crawl-delay: 2,5\n"
        "Disallow /bez-dwukropka\n"
    )
    assert rules.invalid_count == 3
    reasons = " ".join(reason for _line, reason in rules.invalid_lines)
    assert "przed pierwszym" in reasons and "nie zaczyna się" in reasons and "nieznana" in reasons
    assert rules.crawl_delay("Googlebot") == 2.5
    assert not rules.allows("https://example.com/bez-dwukropka/a", "Googlebot")
    assert rules.allows("https://example.com/bez-grupy", "Googlebot")


def test_comments_bom_and_line_endings() -> None:
    text = "﻿User-agent: * # wszyscy\r\nDisallow: /tmp/ # tymczasowe\rAllow: /tmp/ok\n"
    assert allowed(text, "/tmp/plik") is False
    assert allowed(text, "/tmp/ok") is True


def test_large_file_is_truncated_at_500_kib() -> None:
    padding = "# " + "x" * 1000 + "\n"
    text = "User-agent: *\n" + padding * 520 + "Disallow: /za-limitem/\n"
    rules = RobotsRules.parse(text)
    assert rules.truncated
    assert rules.allows("https://example.com/za-limitem/a", "Googlebot")


# --- kodowanie adresów -------------------------------------------------------------------------


def test_percent_encoding_is_normalized() -> None:
    assert normalize_path("/%7euser/%c5%9b") == "/~user/%C5%9B"
    assert normalize_path("/ścieżka z spacją") == "/%C5%9Bcie%C5%BCka%20z%20spacj%C4%85"
    assert normalize_path("/a%2Fb") == "/a%2Fb"  # zastrzeżony „/” pozostaje zakodowany
    text = "User-agent: *\nDisallow: /ścieżka\nDisallow: /~prywatne/\n"
    assert allowed(text, "/%C5%9Bcie%C5%BCka/dalej") is False
    assert allowed(text, "/%c5%9bcie%c5%bcka") is False
    assert allowed(text, "/%7Eprywatne/plik") is False
    assert allowed("User-agent: *\nDisallow: /a/b\n", "/a%2Fb") is True


def test_url_path_includes_query_and_skips_fragment() -> None:
    assert url_path("https://example.com") == "/"
    assert url_path("https://example.com/a?b=1#sekcja") == "/a?b=1"
    assert url_path("/lista?sort=asc#x") == "/lista?sort=asc"


# --- crawler i analiza witryny -----------------------------------------------------------------


def test_crawler_respects_wildcard_rules() -> None:
    routes = {
        f"{BASE}/": page("Start", "/lista?sort=cena", "/lista?strona=2", "/cennik.pdf", "/oferta"),
        f"{BASE}/lista?strona=2": page("Lista 2"),
        f"{BASE}/lista?sort=cena": page("Lista sort"),
        f"{BASE}/oferta": page("Oferta"),
        f"{BASE}/robots.txt": (
            200,
            b"User-agent: *\nDisallow: /*?sort=\nDisallow: /*.pdf$\n",
            {"content-type": "text/plain"},
        ),
    }
    site, http = crawl(routes, use_sitemap=False, include_params=True)
    reasons = skipped(site)
    assert reasons[f"{BASE}/lista?sort=cena"] == "zablokowane przez robots.txt"
    assert f"{BASE}/lista?sort=cena" not in http.requests
    assert f"{BASE}/lista?strona=2" in http.requests and f"{BASE}/oferta" in http.requests
    assert "grupy reguł: 1" in site.robots_summary


def test_site_analysis_explains_blocking_rule() -> None:
    site_audit, _ = crawl(
        absolute(
            {
                "/": seo_page("Start", "/public/cennik", "/sklep/koszyk"),
                "/public/cennik": seo_page("Cennik", "/"),
                "/sklep/koszyk": seo_page("Koszyk", "/"),
                "/robots.txt": robots(
                    "User-agent: *\nAllow: /$\nAllow: /public/\nDisallow: /\nPlik: zły\n"
                ),
            }
        ),
        check_resources=False,
        respect_robots=False,
    )
    blocked = issue(site_audit, "site.robots.blocks_linked")
    assert {e.url.removeprefix(BASE) for e in blocked.evidence} == {"/sklep/koszyk"}
    assert "Disallow: /" in blocked.evidence[0].detail and "wiersz 4" in blocked.evidence[0].detail
    assert site_audit.issue("site.robots.blocks_start") is None
    fmt = issue(site_audit, "site.robots.format")
    assert "nierozpoznane wiersze: 1" in fmt.evidence[0].detail


def test_parse_robots_resolves_relative_sitemaps() -> None:
    info = parse_robots(
        "https://example.com/robots.txt",
        "Sitemap: /mapa.xml\nSitemap: https://example.com/mapa.xml\nUser-agent: *\nDisallow:\n",
    )
    assert info.sitemaps == ("https://example.com/mapa.xml",)
    assert info.allows("https://example.com/cokolwiek", UA)
