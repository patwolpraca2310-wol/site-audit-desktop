"""axe-core na renderowanym DOM (Playwright): wstrzyknięcie, uruchomienie i odczyt wyników.

axe-core (MPL-2.0) jest dołączony do aplikacji w ``resources/vendor/axe-core`` razem z polską
lokalizacją komunikatów, więc nie wymaga Node.js. Wynik jest przycinany już w przeglądarce
(najwyżej 25 elementów na regułę, fragment HTML do 500 znaków) – surowy JSON nie trafia ani
do interfejsu, ani do dziennika.

Analiza uruchamiana jest bez blokowania; pętla co ~100 ms sprawdza anulowanie i limit czasu.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from audyt_stron.core.a11y.manual import manual_checks
from audyt_stron.core.a11y.models import AccessibilityResult, AxeNode, AxeRule, PageFeatures
from audyt_stron.core.cancellation import AuditCancelled, CancelToken
from audyt_stron.paths import RESOURCES_DIR

log = logging.getLogger(__name__)

AXE_DIR = RESOURCES_DIR / "vendor" / "axe-core"
AXE_TIMEOUT_S = 60.0
MAX_NODES = 25
MAX_HTML = 500
MAX_FRAMES = 20
POLL_S = 0.1

#: Uruchomienie axe-core i przycięcie wyniku (wykonywane w przeglądarce).
_RUN_SCRIPT = r"""
(args) => {
  const flat = (target) => Array.isArray(target)
    ? target.map((part) => Array.isArray(part) ? part.join(' ') : String(part)).join(' >> ')
    : String(target || '');
  const textOf = (target) => {
    try {
      if (!Array.isArray(target) || target.length !== 1 || typeof target[0] !== 'string') {
        return '';
      }
      const element = document.querySelector(target[0]);
      const text = element ? (element.innerText || element.textContent || '') : '';
      return text.trim().replace(/\s+/g, ' ').slice(0, 160);
    } catch (error) {
      return '';
    }
  };
  const keys = ['fgColor', 'bgColor', 'contrastRatio', 'expectedContrastRatio', 'fontSize',
    'fontWeight'];
  const trim = (rule) => ({
    id: rule.id,
    impact: rule.impact || '',
    tags: rule.tags || [],
    description: rule.description || '',
    help: rule.help || '',
    helpUrl: rule.helpUrl || '',
    nodeCount: (rule.nodes || []).length,
    nodes: (rule.nodes || []).slice(0, args.maxNodes).map((node) => {
      const data = {};
      for (const check of [...(node.any || []), ...(node.all || []), ...(node.none || [])]) {
        if (check && check.data && typeof check.data === 'object') {
          for (const key of keys) {
            if (check.data[key] !== undefined && check.data[key] !== null) {
              data[key] = String(check.data[key]);
            }
          }
        }
      }
      return {
        target: flat(node.target),
        html: String(node.html || '').slice(0, args.maxHtml),
        summary: String(node.failureSummary || '').slice(0, 800),
        impact: node.impact || '',
        text: rule.id.indexOf('contrast') >= 0 ? textOf(node.target) : '',
        data,
      };
    }),
  });
  const count = (selector) => document.querySelectorAll(selector).length;
  const features = {
    images: count('img, [role=img], svg[aria-label]'),
    links: count('a[href]'),
    forms: count('form'),
    inputs: count('input:not([type=hidden]), select, textarea'),
    videos: count('video'),
    audios: count('audio'),
    iframes: count('iframe, frame'),
    tables: count('table'),
    focusable: count('a[href], button, input, select, textarea, [tabindex]'),
    dialogs: count('dialog, [role=dialog], [role=alertdialog]'),
    tracks: count('track'),
  };
  window.__audytAxe = { done: false };
  (async () => {
    if (typeof window.axe === 'undefined') {
      throw new Error('axe-core nie został wczytany na stronie');
    }
    if (args.locale) {
      try { window.axe.configure({ locale: args.locale }); } catch (error) { /* bez lokalizacji */ }
    }
    const raw = await window.axe.run(document, {
      resultTypes: ['violations', 'incomplete'],
      elementRef: false,
      iframes: true,
      performanceTimer: false,
    });
    return {
      version: window.axe.version,
      url: location.href,
      violations: raw.violations.map(trim),
      incomplete: raw.incomplete.map(trim),
      passes: raw.passes.length,
      inapplicable: raw.inapplicable.length,
      features,
    };
  })().then(
    (result) => { window.__audytAxe = { done: true, result }; },
    (error) => {
      window.__audytAxe = { done: true, error: String((error && error.message) || error) };
    },
  );
  return true;
}
"""
_POLL_SCRIPT = "() => (window.__audytAxe && window.__audytAxe.done) ? window.__audytAxe : null"
_CONTRAST_LABELS = (
    ("fgColor", "Kolor tekstu"),
    ("bgColor", "Kolor tła"),
    ("contrastRatio", "Współczynnik kontrastu"),
    ("expectedContrastRatio", "Wymagany próg"),
    ("fontSize", "Rozmiar czcionki"),
    ("fontWeight", "Grubość czcionki"),
)


class AxeError(Exception):
    """Błąd axe-core (brak pliku, błąd wstrzyknięcia, wyjątek w przeglądarce, limit czasu)."""


@lru_cache(maxsize=1)
def axe_source() -> str:
    path = AXE_DIR / "axe.min.js"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise AxeError(f"Brak pliku axe-core ({path}).") from error


@lru_cache(maxsize=1)
def axe_locale() -> dict[str, Any] | None:
    try:
        data = json.loads((AXE_DIR / "pl.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("Brak polskiej lokalizacji axe-core – komunikaty będą po angielsku")
        return None
    return data if isinstance(data, dict) else None


def axe_version() -> str:
    try:
        return (AXE_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def axe_available() -> bool:
    return (AXE_DIR / "axe.min.js").is_file()


def _format_ratio(value: str) -> str:
    try:
        return f"{float(value):.2f}:1".replace(".", ",")
    except ValueError:
        return value


def _node(raw: Mapping[str, Any]) -> AxeNode:
    data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
    assert isinstance(data, Mapping)
    pairs: list[tuple[str, str]] = []
    text = str(raw.get("text") or "")
    if text:
        pairs.append(("Tekst", text))
    for key, label in _CONTRAST_LABELS:
        value = data.get(key)
        if value in (None, ""):
            continue
        value = str(value)
        if key == "contrastRatio":
            value = _format_ratio(value)
        pairs.append((label, value))
    return AxeNode(
        target=str(raw.get("target") or ""),
        html=str(raw.get("html") or "")[:MAX_HTML],
        summary=str(raw.get("summary") or "").strip(),
        impact=str(raw.get("impact") or ""),
        text=text,
        data=tuple(pairs),
    )


def _rule(raw: Mapping[str, Any], outcome: str) -> AxeRule:
    nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    assert isinstance(nodes, list)
    parsed = tuple(_node(node) for node in nodes if isinstance(node, Mapping))
    tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
    assert isinstance(tags, list)
    count = raw.get("nodeCount")
    return AxeRule(
        rule_id=str(raw.get("id") or ""),
        impact=str(raw.get("impact") or ""),
        tags=tuple(str(tag) for tag in tags),
        description=str(raw.get("description") or ""),
        help=str(raw.get("help") or "").rstrip("."),
        help_url=str(raw.get("helpUrl") or ""),
        nodes=parsed,
        node_count=count if isinstance(count, int) else len(parsed),
        outcome=outcome,
    )


def parse_axe(raw: Mapping[str, Any], url: str, *, duration_s: float = 0.0) -> AccessibilityResult:
    """Zamienia przycięty wynik axe-core (z przeglądarki albo z pliku testowego) na model."""
    violations = raw.get("violations") if isinstance(raw.get("violations"), list) else []
    incomplete = raw.get("incomplete") if isinstance(raw.get("incomplete"), list) else []
    assert isinstance(violations, list) and isinstance(incomplete, list)
    raw_features = raw.get("features") if isinstance(raw.get("features"), Mapping) else {}
    assert isinstance(raw_features, Mapping)
    names = PageFeatures.__dataclass_fields__
    features = PageFeatures(
        **{
            key: value
            for key, value in raw_features.items()
            if key in names and isinstance(value, int)
        }
    )
    parsed_violations = tuple(
        _rule(rule, "violation") for rule in violations if isinstance(rule, Mapping)
    )
    parsed_incomplete = tuple(
        _rule(rule, "incomplete") for rule in incomplete if isinstance(rule, Mapping)
    )
    passes = raw.get("passes")
    inapplicable = raw.get("inapplicable")
    return AccessibilityResult(
        url=url,
        engine_version=str(raw.get("version") or axe_version()),
        violations=parsed_violations,
        incomplete=parsed_incomplete,
        passes=passes if isinstance(passes, int) else 0,
        inapplicable=inapplicable if isinstance(inapplicable, int) else 0,
        features=features,
        manual_checks=manual_checks(features, parsed_incomplete),
        duration_s=duration_s,
    )


def failed_result(url: str, message: str, *, duration_s: float = 0.0) -> AccessibilityResult:
    return AccessibilityResult(
        url=url, engine_version=axe_version(), error=message, duration_s=duration_s
    )


def execute_axe(
    page: Any, url: str, cancel: CancelToken | None = None, *, timeout_s: float = AXE_TIMEOUT_S
) -> Mapping[str, Any]:
    """Wstrzykuje axe-core i zwraca przycięty wynik z przeglądarki (słownik). Błędy zgłasza jako
    ``AxeError``, anulowanie jako ``AuditCancelled``."""
    source = axe_source()
    started = time.monotonic()
    for index, frame in enumerate(page.frames):
        if index >= MAX_FRAMES:
            break
        try:
            frame.evaluate(source)
        except Exception as error:  # ramka mogła zniknąć albo odrzucić skrypt
            if frame == page.main_frame:
                raise AxeError(f"Nie udało się wczytać axe-core na stronie ({error}).") from None
            log.info("axe-core: pominięto ramkę %s (%s)", frame.url, type(error).__name__)
    page.evaluate(_RUN_SCRIPT, {"locale": axe_locale(), "maxNodes": MAX_NODES, "maxHtml": MAX_HTML})
    deadline = started + timeout_s
    while True:
        if cancel is not None and cancel.cancelled:
            log.info("axe-core anulowany: %s", url)
            raise AuditCancelled()
        state = page.evaluate(_POLL_SCRIPT)
        if isinstance(state, Mapping):
            break
        if time.monotonic() > deadline:
            raise AxeError(f"axe-core nie zakończył analizy w ciągu {timeout_s:g} s.")
        page.wait_for_timeout(POLL_S * 1000)
    if state.get("error"):
        raise AxeError(f"axe-core zgłosił błąd: {str(state['error'])[:300]}")
    result = state.get("result")
    if not isinstance(result, Mapping):
        raise AxeError("axe-core nie zwrócił wyniku.")
    return result


def run_axe(
    page: Any,
    url: str,
    cancel: CancelToken | None = None,
    *,
    timeout_s: float = AXE_TIMEOUT_S,
) -> AccessibilityResult:
    """Uruchamia axe-core na wyrenderowanej stronie Playwright. Błędy axe-core zwraca jako
    ``AccessibilityResult.error``; anulowanie – ``AuditCancelled``."""
    started = time.monotonic()
    try:
        raw = execute_axe(page, url, cancel, timeout_s=timeout_s)
    except AuditCancelled:
        raise
    except AxeError as error:
        log.warning("axe-core: %s – %s", url, error)
        return failed_result(url, str(error), duration_s=time.monotonic() - started)
    except Exception as error:
        log.warning("axe-core: błąd analizy %s", url, exc_info=error)
        return failed_result(
            url,
            f"Analiza axe-core nie powiodła się ({type(error).__name__}).",
            duration_s=time.monotonic() - started,
        )
    elapsed = time.monotonic() - started
    parsed = parse_axe(raw, url, duration_s=elapsed)
    log.info(
        "axe-core %s: %s – naruszenia: %d reguł (%d elementów), niepewne: %d, %.1f s",
        parsed.engine_version,
        url,
        len(parsed.violations),
        parsed.violation_count,
        len(parsed.incomplete),
        elapsed,
    )
    return parsed


def vendored_files() -> list[Path]:
    return sorted(AXE_DIR.glob("*"))
