"""Reguły odpowiedzi HTTP jednej strony: przekierowania, HTTPS, Content-Type, kompresja,
pamięć podręczna, nagłówki bezpieczeństwa i struktura adresu URL.

W trybie HTML (brak odpowiedzi HTTP) reguły zwracają „nie dotyczy”. Brak nagłówka
bezpieczeństwa to kwestia bezpieczeństwa, a nie błąd SEO – stąd niskie ważności i statusy
informacyjne tam, gdzie brak nagłówka nie jest realnym zagrożeniem.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import parse_qsl, unquote, urlsplit

from audyt_stron.core.audit.models import (
    IssueSource,
    Occurrence,
    RuleCategory,
    RuleStatus,
    Severity,
)
from audyt_stron.core.audit.rules.base import Outcome, RuleContext, passed, rule
from audyt_stron.core.html.model import HtmlDocument

HSTS_MIN_AGE = 15_552_000  # 180 dni
COMPRESSION_FROM_BYTES = 2048
URL_LONG = 115
URL_MAX = 2000
URL_MANY_PARAMS = 4
_SESSION_PARAMS = frozenset({"jsessionid", "phpsessid", "sid", "sessionid", "aspsessionid"})
_TEMPORARY = frozenset({302, 303, 307})


def _http_only(context: RuleContext) -> bool:
    return context.has_http and bool(context.base_url)


@rule(
    "tech.http.redirects",
    RuleCategory.TECHNICAL,
    "Przekierowania do strony",
    severity=Severity.MEDIUM,
    description="Łańcuch przekierowań (kilka kolejnych) spowalnia wczytanie strony i marnuje "
    "budżet indeksowania. Przekierowania tymczasowe (302/307) nie przenoszą sygnałów tak "
    "pewnie jak stałe (301/308).",
    recommendation="Linkuj bezpośrednio do adresu docelowego i zastąp łańcuch jednym "
    "przekierowaniem 301.",
    subcategory="Przekierowania",
    source=IssueSource.HTTP,
)
def check_redirects(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    hops = context.redirects
    if not hops:
        return passed("Strona odpowiedziała bez przekierowań.")
    chain = [Occurrence(f"{hop.status}: {hop.url} → {hop.target}") for hop in hops]
    details = {"hops": len(hops), "statuses": [hop.status for hop in hops]}
    if len(hops) > 1:
        return Outcome(
            RuleStatus.WARNING,
            f"Łańcuch {len(hops)} przekierowań przed dotarciem do strony.",
            tuple(chain),
            len(hops),
            details,
        )
    if hops[0].status in _TEMPORARY:
        return Outcome(
            RuleStatus.INFO,
            f"Przekierowanie tymczasowe ({hops[0].status}) do tej strony.",
            tuple(chain),
            1,
            details,
        )
    return Outcome(
        RuleStatus.INFO, f"Jedno przekierowanie ({hops[0].status}).", tuple(chain), 1, details
    )


@rule(
    "security.https",
    RuleCategory.SECURITY,
    "Połączenie HTTPS",
    severity=Severity.HIGH,
    description="Strona powinna działać przez HTTPS – przeglądarki oznaczają strony HTTP jako "
    "niezabezpieczone, a formularze na nich narażają dane użytkowników.",
    recommendation="Włącz certyfikat TLS i przekieruj wszystkie adresy http:// na https:// (301).",
    subcategory="HTTPS",
    source=IssueSource.HTTP,
)
def check_https(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    if context.is_https:
        return passed("Strona działa przez HTTPS.")
    return Outcome(RuleStatus.ERROR, f"Strona działa bez szyfrowania: {context.base_url}")


@rule(
    "tech.http.content_type",
    RuleCategory.TECHNICAL,
    "Nagłówek Content-Type",
    severity=Severity.MEDIUM,
    description="Content-Type informuje przeglądarkę o typie i kodowaniu dokumentu. Kodowanie "
    "w nagłówku ma pierwszeństwo przed <meta charset> – niezgodność psuje polskie znaki.",
    recommendation="Wysyłaj nagłówek „Content-Type: text/html; charset=utf-8” zgodny z "
    "deklaracją w HTML.",
    subcategory="Nagłówki HTTP",
    source=IssueSource.HTTP,
)
def check_content_type(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    value = context.header("content-type")
    if not value:
        return Outcome(RuleStatus.WARNING, "Brak nagłówka Content-Type.")
    header_charset = (context.http_charset or "").lower().replace("_", "-")
    meta_charset = ""
    for meta in document.find_all("meta"):
        if meta.has("charset"):
            meta_charset = meta.attr("charset").lower()
            break
        if meta.attr("http-equiv").lower() == "content-type":
            match = re.search(r"charset=([\w-]+)", meta.attr("content"), re.IGNORECASE)
            meta_charset = match.group(1).lower() if match else ""
            break
    details = {"content_type": value}

    def same(a: str, b: str) -> bool:
        return a.replace("utf8", "utf-8") == b.replace("utf8", "utf-8")

    if header_charset and meta_charset and not same(header_charset, meta_charset):
        return Outcome(
            RuleStatus.WARNING,
            f"Kodowanie w nagłówku ({header_charset}) różni się od <meta> ({meta_charset}).",
            details=details,
        )
    if not header_charset and not meta_charset:
        return Outcome(
            RuleStatus.WARNING,
            f"Content-Type „{value}” bez kodowania, a HTML go nie deklaruje.",
            details=details,
        )
    return passed(f"Content-Type: {value}.", **details)


@rule(
    "tech.http.compression",
    RuleCategory.PERFORMANCE,
    "Kompresja odpowiedzi",
    severity=Severity.MEDIUM,
    description="Kompresja gzip lub brotli zmniejsza rozmiar HTML kilkukrotnie. Aplikacja "
    "prosi serwer o gzip/deflate.",
    recommendation="Włącz kompresję gzip lub brotli dla dokumentów HTML, CSS i JavaScript.",
    subcategory="Nagłówki HTTP",
    source=IssueSource.HTTP,
)
def check_compression(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context) or context.rendered:
        return None
    encoding = context.header("content-encoding").lower()
    if encoding and encoding != "identity":
        return passed(f"Odpowiedź jest kompresowana ({encoding}).")
    if document.source_length < COMPRESSION_FROM_BYTES:
        return None
    return Outcome(
        RuleStatus.WARNING,
        f"Odpowiedź nie jest kompresowana ({document.source_length // 1024} KB HTML).",
    )


@rule(
    "tech.http.caching",
    RuleCategory.PERFORMANCE,
    "Nagłówki pamięci podręcznej",
    severity=Severity.LOW,
    description="Cache-Control, Expires, ETag i Last-Modified pozwalają przeglądarce i "
    "serwerom pośredniczącym ponownie użyć odpowiedzi. Dla dokumentów HTML brak długiego "
    "cache bywa zamierzony – to informacja, nie błąd.",
    recommendation="Ustaw Cache-Control (np. krótki czas dla HTML, długi dla plików "
    "statycznych) oraz ETag lub Last-Modified.",
    subcategory="Nagłówki HTTP",
    source=IssueSource.HTTP,
)
def check_caching(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    present = {
        name: context.header(name)
        for name in ("cache-control", "expires", "etag", "last-modified")
        if context.header(name)
    }
    if not present:
        return Outcome(RuleStatus.INFO, "Brak nagłówków pamięci podręcznej.")
    summary = ", ".join(f"{name}: {value}" for name, value in present.items())
    if not ({"etag", "last-modified"} & set(present)):
        return Outcome(
            RuleStatus.INFO,
            f"Brak ETag i Last-Modified (walidacji odpowiedzi); {summary}.",
            details=present,
        )
    return passed(f"Nagłówki pamięci podręcznej: {summary}.", **present)


def _header_rule_meta(name: str) -> str:
    return f"Nagłówek {name}"


@rule(
    "security.headers.hsts",
    RuleCategory.SECURITY,
    _header_rule_meta("Strict-Transport-Security"),
    severity=Severity.MEDIUM,
    description="HSTS nakazuje przeglądarce łączyć się ze stroną wyłącznie przez HTTPS.",
    recommendation="Dodaj „Strict-Transport-Security: max-age=31536000” (a po weryfikacji "
    "także includeSubDomains).",
    subcategory="Nagłówki bezpieczeństwa",
    source=IssueSource.HTTP,
)
def check_hsts(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context) or not context.is_https:
        return None
    value = context.header("strict-transport-security")
    if not value:
        return Outcome(RuleStatus.WARNING, "Brak nagłówka Strict-Transport-Security (HSTS).")
    match = re.search(r"max-age=(\d+)", value, re.IGNORECASE)
    age = int(match.group(1)) if match else 0
    if age < HSTS_MIN_AGE:
        return Outcome(RuleStatus.INFO, f"HSTS z krótkim max-age ({age} s): {value}.")
    return passed(f"HSTS: {value}.")


@rule(
    "security.headers.csp",
    RuleCategory.SECURITY,
    _header_rule_meta("Content-Security-Policy"),
    severity=Severity.LOW,
    description="CSP ogranicza źródła skryptów i stylów, utrudniając ataki XSS. Wdrożenie "
    "wymaga dopasowania do strony, dlatego brak CSP jest informacją.",
    recommendation="Rozważ politykę Content-Security-Policy (zacznij od trybu Report-Only).",
    subcategory="Nagłówki bezpieczeństwa",
    source=IssueSource.HTTP,
)
def check_csp(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    if context.header("content-security-policy"):
        return passed("Content-Security-Policy jest ustawiony.")
    if context.header("content-security-policy-report-only"):
        return Outcome(RuleStatus.INFO, "CSP działa tylko w trybie Report-Only.")
    meta = [
        m
        for m in document.find_all("meta")
        if m.attr("http-equiv").lower() == "content-security-policy"
    ]
    if meta:
        return passed("CSP zadeklarowano w <meta http-equiv>.")
    return Outcome(RuleStatus.INFO, "Brak nagłówka Content-Security-Policy.")


@rule(
    "security.headers.content_type_options",
    RuleCategory.SECURITY,
    _header_rule_meta("X-Content-Type-Options"),
    severity=Severity.LOW,
    description="„X-Content-Type-Options: nosniff” blokuje zgadywanie typu plików przez "
    "przeglądarkę.",
    recommendation="Dodaj nagłówek „X-Content-Type-Options: nosniff”.",
    subcategory="Nagłówki bezpieczeństwa",
    source=IssueSource.HTTP,
)
def check_content_type_options(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    value = context.header("x-content-type-options").lower()
    if value == "nosniff":
        return passed("X-Content-Type-Options: nosniff.")
    return Outcome(RuleStatus.WARNING, "Brak „X-Content-Type-Options: nosniff”.")


@rule(
    "security.headers.referrer_policy",
    RuleCategory.SECURITY,
    _header_rule_meta("Referrer-Policy"),
    severity=Severity.LOW,
    description="Referrer-Policy określa, ile informacji o adresie strony trafia do innych "
    "serwisów. Przeglądarki mają rozsądną wartość domyślną – brak nagłówka to informacja.",
    recommendation="Ustaw np. „Referrer-Policy: strict-origin-when-cross-origin”.",
    subcategory="Nagłówki bezpieczeństwa",
    source=IssueSource.HTTP,
)
def check_referrer_policy(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    value = context.header("referrer-policy").lower()
    if not value:
        return Outcome(RuleStatus.INFO, "Brak nagłówka Referrer-Policy.")
    if "unsafe-url" in value:
        return Outcome(RuleStatus.WARNING, "Referrer-Policy: unsafe-url ujawnia pełne adresy.")
    return passed(f"Referrer-Policy: {value}.")


@rule(
    "security.headers.permissions_policy",
    RuleCategory.SECURITY,
    _header_rule_meta("Permissions-Policy"),
    severity=Severity.LOW,
    description="Permissions-Policy ogranicza dostęp strony i osadzonych ramek do funkcji "
    "przeglądarki (kamera, mikrofon, geolokalizacja).",
    recommendation="Rozważ nagłówek Permissions-Policy wyłączający nieużywane funkcje.",
    subcategory="Nagłówki bezpieczeństwa",
    source=IssueSource.HTTP,
)
def check_permissions_policy(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    if not _http_only(context):
        return None
    if context.header("permissions-policy") or context.header("feature-policy"):
        return passed("Permissions-Policy jest ustawiony.")
    return Outcome(RuleStatus.INFO, "Brak nagłówka Permissions-Policy.")


@rule(
    "tech.url.structure",
    RuleCategory.TECHNICAL,
    "Struktura adresu URL",
    severity=Severity.LOW,
    description="Czytelne adresy: bez spacji i znaków wymagających kodowania, bez powtórzonych "
    "parametrów i identyfikatorów sesji, rozsądnej długości. Wielkie litery w ścieżce mogą "
    "tworzyć duplikaty (serwery często rozróżniają wielkość liter). Podkreślniki nie są "
    "traktowane jako błąd.",
    recommendation="Używaj krótkich adresów z małymi literami i myślnikami; usuń spacje, "
    "powtórzone parametry i identyfikatory sesji.",
    subcategory="URL",
    source=IssueSource.CRAWLER,
)
def check_url_structure(document: HtmlDocument, context: RuleContext) -> Outcome | None:
    url = context.requested_url or context.base_url
    if not url or not context.has_http:
        return None
    parts = urlsplit(url)
    findings: list[tuple[RuleStatus, str]] = []
    if len(url) > URL_MAX:
        findings.append((RuleStatus.ERROR, f"adres ma {len(url)} znaków (limit ok. {URL_MAX})"))
    elif len(url) > URL_LONG:
        findings.append((RuleStatus.INFO, f"długi adres ({len(url)} znaków)"))
    if parts.fragment:
        findings.append((RuleStatus.INFO, "adres zawiera fragment #"))
    params = parse_qsl(parts.query, keep_blank_values=True)
    names = Counter(name.lower() for name, _value in params)
    repeated = sorted(name for name, count in names.items() if count > 1)
    if repeated:
        findings.append((RuleStatus.WARNING, f"powtórzone parametry: {', '.join(repeated)}"))
    if len(params) > URL_MANY_PARAMS:
        findings.append((RuleStatus.INFO, f"wiele parametrów ({len(params)})"))
    sessions = sorted(
        _SESSION_PARAMS & set(names)
        | ({"jsessionid"} if ";jsessionid=" in parts.path.lower() else set())
    )
    if sessions:
        findings.append((RuleStatus.WARNING, f"identyfikator sesji w adresie ({sessions[0]})"))
    raw_path = parts.path
    if " " in url or "%20" in raw_path:
        findings.append((RuleStatus.WARNING, "spacje w adresie"))
    decoded = unquote(raw_path)
    if any(ord(char) > 127 for char in raw_path):
        findings.append((RuleStatus.INFO, "znaki spoza ASCII bez kodowania procentowego"))
    elif any(ord(char) > 127 for char in decoded):
        findings.append((RuleStatus.INFO, "zakodowane znaki narodowe w ścieżce"))
    if any(char.isupper() for char in decoded):
        findings.append((RuleStatus.INFO, "wielkie litery w ścieżce"))
    if "//" in raw_path:
        findings.append((RuleStatus.WARNING, "podwójny ukośnik w ścieżce"))
    if not findings:
        return passed("Adres URL ma czytelną strukturę.")
    status = max(findings, key=lambda item: _RANK[item[0]])[0]
    message = "Adres URL: " + "; ".join(text for _status, text in findings) + "."
    return Outcome(status, message, (Occurrence(url),), 1, {"url": url})


_RANK = {RuleStatus.INFO: 1, RuleStatus.WARNING: 2, RuleStatus.ERROR: 3}
