"""Opcjonalna integracja z Google PageSpeed Insights API (v5).

- Klucz API nie jest wymagany; bez klucza Google stosuje niski, wspólny limit zapytań
  (odpowiedź 429). Klucz można podać w zmiennej ``AUDYT_STRON_PUBLIC_PAGESPEED_KEY`` albo przekazać
  z przyszłych ustawień aplikacji (``AuditOptions.pagespeed_api_key``). Klucz jest wysyłany
  w nagłówku ``X-goog-api-key`` i nigdy nie trafia do dziennika.
- Wynik laboratoryjny PSI (``lighthouseResult``) i dane rzeczywistych użytkowników (Chrome UX
  Report: ``loadingExperience`` dla adresu, ``originLoadingExperience`` dla domeny) są
  zapisywane osobno ze źródłem ``PAGESPEED``.
- PSI mierzy tylko adresy publiczne – adresy lokalne i prywatne są pomijane z wyjaśnieniem.
- Błąd lub brak odpowiedzi PSI nie wpływa na lokalny Lighthouse.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode, urlsplit

from audyt_stron import __version__
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.core.net.security import BlockedUrlError, NetworkPolicy, check_url_allowed
from audyt_stron.core.perf.lighthouse_report import ReportError, parse_report
from audyt_stron.core.perf.models import (
    FieldData,
    FieldMetric,
    FormFactor,
    PageSpeedResult,
    PerfSource,
    Rating,
)

log = logging.getLogger(__name__)

PSI_ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
ENDPOINT_ENV = "AUDYT_STRON_PUBLIC_PAGESPEED_ENDPOINT"  # np. serwer testowy
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def endpoint_problem(endpoint: str) -> str | None:
    """Opis problemu z adresem usługi albo ``None``, gdy adres jest dopuszczalny.

    Klucz API jest wysyłany w nagłówku, więc usługa musi używać https; zwykły http jest dozwolony
    tylko dla adresów lokalnych (serwer testowy). Inne schematy (``file:``, ``ftp:``) są odrzucane.
    """
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return None
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        return None
    return (
        f"Adres usługi PageSpeed ({ENDPOINT_ENV}) musi zaczynać się od https:// "
        "(http:// jest dozwolone tylko dla adresów lokalnych)."
    )


API_KEY_ENV = "AUDYT_STRON_PUBLIC_PAGESPEED_KEY"
TIMEOUT_S = 120.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
NO_FIELD_DATA = "Brak wystarczających danych terenowych"
#: Klucze metryk CrUX w odpowiedzi PSI → nasze klucze metryk (i dzielnik wartości).
FIELD_KEYS = {
    "LARGEST_CONTENTFUL_PAINT_MS": ("lcp", 1.0),
    "INTERACTION_TO_NEXT_PAINT": ("inp", 1.0),
    "CUMULATIVE_LAYOUT_SHIFT_SCORE": ("cls", 100.0),  # PSI podaje CLS × 100
    "FIRST_CONTENTFUL_PAINT_MS": ("fcp", 1.0),
    "EXPERIMENTAL_TIME_TO_FIRST_BYTE": ("ttfb", 1.0),
}
_CATEGORIES = {
    "FAST": Rating.GOOD,
    "AVERAGE": Rating.NEEDS_IMPROVEMENT,
    "SLOW": Rating.POOR,
}


def api_key_from_environment() -> str:
    return os.environ.get(API_KEY_ENV, "").strip()


def is_public_url(url: str) -> bool:
    try:
        check_url_allowed(url, NetworkPolicy(allow_private_networks=False))
    except BlockedUrlError:
        return False
    return True


def _date(value: object) -> str:
    if isinstance(value, Mapping):
        try:
            return f"{int(value['year']):04d}-{int(value['month']):02d}-{int(value['day']):02d}"
        except (KeyError, TypeError, ValueError):
            return ""
    return ""


def parse_field(data: object, scope: str) -> FieldData | None:
    """Dane CrUX z ``loadingExperience``/``originLoadingExperience`` albo ``None``, gdy Google
    nie ma wystarczających danych rzeczywistych użytkowników."""
    if not isinstance(data, Mapping):
        return None
    raw_metrics = data.get("metrics")
    if not isinstance(raw_metrics, Mapping) or not raw_metrics:
        return None
    metrics: dict[str, FieldMetric] = {}
    for name, (key, divisor) in FIELD_KEYS.items():
        entry = raw_metrics.get(name)
        if not isinstance(entry, Mapping):
            continue
        percentile = entry.get("percentile")
        if isinstance(percentile, bool) or not isinstance(percentile, (int, float)):
            continue
        shares: list[float | None] = [None, None, None]
        distributions = entry.get("distributions")
        if isinstance(distributions, list):
            for index, bucket in enumerate(distributions[:3]):
                if isinstance(bucket, Mapping) and isinstance(
                    bucket.get("proportion"), (int, float)
                ):
                    shares[index] = float(bucket["proportion"])
        metrics[key] = FieldMetric(
            key=key,
            percentile=float(percentile) / divisor,
            rating=_CATEGORIES.get(str(entry.get("category")), Rating.UNKNOWN),
            good_share=shares[0],
            needs_improvement_share=shares[1],
            poor_share=shares[2],
        )
    if not metrics:
        return None
    fallback = bool(data.get("origin_fallback"))
    period = ""
    raw_period = data.get("collectionPeriod")
    if isinstance(raw_period, Mapping):
        first, last = _date(raw_period.get("firstDate")), _date(raw_period.get("lastDate"))
        if first and last:
            period = f"{first} – {last}"
    return FieldData(
        scope="origin" if fallback else scope,
        target=str(data.get("id") or data.get("initial_url") or ""),
        overall=_CATEGORIES.get(str(data.get("overall_category")), Rating.UNKNOWN),
        metrics=metrics,
        period=period or "ostatnie 28 dni (okres zbierania danych CrUX)",
        origin_fallback=fallback,
    )


def parse_response(
    data: Mapping[str, Any], url: str, form_factor: FormFactor, *, duration_s: float = 0.0
) -> PageSpeedResult:
    lab = None
    lighthouse = data.get("lighthouseResult")
    if isinstance(lighthouse, Mapping):
        try:
            lab = parse_report(
                lighthouse,
                form_factor,
                source=PerfSource.PAGESPEED,
                requested_url=url,
                duration_s=duration_s,
            )
        except ReportError as error:
            log.warning("PageSpeed: niepełny wynik Lighthouse dla %s: %s", url, error)
    field_url = parse_field(data.get("loadingExperience"), "url")
    field_origin = parse_field(data.get("originLoadingExperience"), "origin")
    if field_url is not None and field_url.origin_fallback:
        field_origin, field_url = field_origin or field_url, None
    if field_url is None and field_origin is None:
        log.info(
            "PageSpeed %s: brak danych rzeczywistych użytkowników dla %s", form_factor.label, url
        )
    return PageSpeedResult(
        url=url,
        form_factor=form_factor,
        lab=lab,
        field_url=field_url,
        field_origin=field_origin,
        duration_s=duration_s,
    )


def _error_message(status: int, body: bytes) -> str:
    detail = ""
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
        error = payload.get("error") if isinstance(payload, Mapping) else None
        if isinstance(error, Mapping) and isinstance(error.get("message"), str):
            detail = error["message"].splitlines()[0][:300]
    except ValueError:
        pass
    if status == 429:
        return (
            "Wyczerpano limit zapytań PageSpeed Insights (HTTP 429). Bez klucza API limit jest "
            "niski – spróbuj później albo dodaj klucz API."
        )
    if status in (401, 403):
        return f"PageSpeed Insights odrzucił zapytanie (HTTP {status}) – sprawdź klucz API."
    if status == 400:
        return (
            f"PageSpeed Insights nie zmierzył strony (HTTP 400){': ' + detail if detail else ''}."
        )
    if status >= 500:
        return f"Serwer PageSpeed Insights zwrócił błąd (HTTP {status}) – spróbuj później."
    return f"PageSpeed Insights zwrócił HTTP {status}{': ' + detail if detail else ''}."


class PageSpeedClient:
    def __init__(
        self,
        api_key: str = "",
        *,
        endpoint: str | None = None,
        timeout_s: float = TIMEOUT_S,
        locale: str = "pl",
    ) -> None:
        self._api_key = api_key or api_key_from_environment()
        self.endpoint = endpoint or os.environ.get(ENDPOINT_ENV) or PSI_ENDPOINT
        self.timeout_s = timeout_s
        self.locale = locale

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    def __repr__(self) -> str:  # bez klucza API
        return (
            f"PageSpeedClient(endpoint={self.endpoint!r}, key={'tak' if self._api_key else 'nie'})"
        )

    def request_url(self, url: str, form_factor: FormFactor) -> str:
        query = urlencode(
            {
                "url": url,
                "strategy": form_factor.value,
                "category": "performance",
                "locale": self.locale,
            }
        )
        return f"{self.endpoint}?{query}"

    def run(
        self, url: str, form_factor: FormFactor, cancel: CancelToken | None = None
    ) -> PageSpeedResult:
        if not is_public_url(url):
            return PageSpeedResult(
                url,
                form_factor,
                skipped="PageSpeed Insights mierzy tylko adresy publiczne – adres lokalny lub "
                "prywatny pominięto.",
            )
        problem = endpoint_problem(self.endpoint)
        if problem is not None:
            log.warning("PageSpeed Insights: odrzucono adres usługi (schemat lub host)")
            return PageSpeedResult(url, form_factor, error=problem)
        started = time.monotonic()
        log.info(
            "PageSpeed Insights %s: %s (klucz API: %s)",
            form_factor.label,
            url,
            "tak" if self._api_key else "nie",
        )
        try:
            status, body = self._fetch(self.request_url(url, form_factor), cancel)
        except AuditCancelled:
            log.info("PageSpeed Insights anulowany: %s", url)
            raise
        except TimeoutError:
            log.warning("PageSpeed Insights: przekroczono limit czasu dla %s", url)
            return PageSpeedResult(
                url,
                form_factor,
                error=f"PageSpeed Insights nie odpowiedział w ciągu {self.timeout_s:g} s.",
            )
        except OSError as error:
            log.warning("PageSpeed Insights: błąd połączenia (%s)", type(error).__name__)
            return PageSpeedResult(
                url,
                form_factor,
                error="Brak połączenia z PageSpeed Insights (sprawdź dostęp do internetu).",
            )
        elapsed = time.monotonic() - started
        if status != 200:
            message = _error_message(status, body)
            if self._api_key:
                message = message.replace(self._api_key, "<ukryty>")
            log.warning("PageSpeed Insights %s: HTTP %d dla %s", form_factor.label, status, url)
            return PageSpeedResult(url, form_factor, error=message, duration_s=elapsed)
        try:
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, Mapping):
                raise ValueError("oczekiwano obiektu JSON")
        except ValueError as error:
            log.warning("PageSpeed Insights: niepoprawna odpowiedź (%s)", error)
            return PageSpeedResult(
                url,
                form_factor,
                error="PageSpeed Insights zwrócił odpowiedź, której nie da się odczytać.",
                duration_s=elapsed,
            )
        result = parse_response(data, url, form_factor, duration_s=elapsed)
        log.info("PageSpeed Insights %s: %s – %.1f s", form_factor.label, url, elapsed)
        return result

    def _fetch(self, request_url: str, cancel: CancelToken | None) -> tuple[int, bytes]:
        headers = {
            "Accept": "application/json",
            "User-Agent": f"AudytowanieStron/{__version__}",
        }
        if self._api_key:
            headers["X-goog-api-key"] = self._api_key
        outcome: dict[str, Any] = {}

        def worker() -> None:
            request = urllib.request.Request(request_url, headers=headers)
            if self._api_key:
                request.remove_header("X-goog-api-key")
                request.add_unredirected_header("X-goog-api-key", self._api_key)
            try:
                # Schemat adresu sprawdza ``endpoint_problem`` w ``run`` (tylko https albo lokalny
                # http), więc ``file:`` i inne schematy nie dochodzą tu; adres jest stały.
                with urllib.request.urlopen(  # nosec B310
                    request, timeout=self.timeout_s
                ) as response:
                    outcome["status"] = response.status
                    outcome["body"] = response.read(MAX_RESPONSE_BYTES)
            except urllib.error.HTTPError as error:
                outcome["status"] = error.code
                outcome["body"] = error.read(64 * 1024)
            except Exception as error:  # przekazywany do wątku wywołującego
                outcome["error"] = error

        thread = threading.Thread(target=worker, name="pagespeed", daemon=True)
        thread.start()
        deadline = time.monotonic() + self.timeout_s + 5
        while thread.is_alive():
            if cancel is not None and cancel.cancelled:
                raise AuditCancelled()  # wątek zakończy się sam po odpowiedzi lub limicie czasu
            if time.monotonic() > deadline:
                raise TimeoutError()
            thread.join(0.1)
        error = outcome.get("error")
        if isinstance(error, TimeoutError) or (
            isinstance(error, urllib.error.URLError) and isinstance(error.reason, TimeoutError)
        ):
            raise TimeoutError()
        if isinstance(error, OSError):
            raise error
        if error is not None:
            raise OSError(str(error))
        return int(outcome["status"]), bytes(outcome.get("body", b""))
