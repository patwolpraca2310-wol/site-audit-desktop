"""Lekki odczyt geometrii UX z tej samej strony Playwright, bez ponownej nawigacji."""
# ruff: noqa: E501 -- skrypt JavaScript zachowuje czytelne selektory i warunki w jednej linii

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from audyt_stron.core.audit.models import IssueScope, RuleStatus, Severity
from audyt_stron.core.text import plural_pl
from audyt_stron.core.ux.models import (
    BrowserUxFacts,
    Confidence,
    PageUxAudit,
    UxCategory,
    UxEvidence,
    UxFinding,
    UxOccurrence,
    UxSource,
)

log = logging.getLogger(__name__)

_SCRIPT = r"""
() => {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const selector = (el) => {
    if (el.id) return '#' + CSS.escape(el.id);
    const cls = Array.from(el.classList || []).slice(0, 2).map(x => '.' + CSS.escape(x)).join('');
    return el.tagName.toLowerCase() + cls;
  };
  const actionText = /kontakt|zadzwoń|napisz|umów|wycen|ofert|kup|koszyk|rezerw|dowiedz/i;
  const actions = Array.from(document.querySelectorAll('a,button,input[type="submit"],[role="button"]'))
    .filter(visible).filter(el => actionText.test((el.innerText || el.value || el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('href') || '')));
  const contacts = Array.from(document.querySelectorAll('a[href^="tel:"],a[href^="mailto:"]')).filter(visible);
  const overflow = Array.from(document.querySelectorAll('body *')).filter(visible).filter(el => {
    const r = el.getBoundingClientRect(); return r.right > window.innerWidth + 2 || r.left < -2;
  }).slice(0, 30).map(el => ({selector: selector(el), html: el.outerHTML.slice(0, 300)}));
  let overlay = 0;
  let sticky = 0;
  for (const el of Array.from(document.querySelectorAll('body *')).filter(visible)) {
    const style = getComputedStyle(el); const r = el.getBoundingClientRect();
    if (style.position === 'fixed' || style.position === 'sticky') sticky++;
    if ((style.position === 'fixed' || el.getAttribute('role') === 'dialog' || el.getAttribute('aria-modal') === 'true') && r.width > 0 && r.height > 0) {
      overlay = Math.max(overlay, Math.min(1, (r.width * r.height) / (window.innerWidth * window.innerHeight)));
    }
  }
  const touch = Array.from(document.querySelectorAll('a,button,input,select,textarea,[role="button"]')).filter(visible)
    .filter(el => { const r = el.getBoundingClientRect(); return r.width < 24 || r.height < 24; }).length;
  const main = document.querySelector('main,h1');
  const mobileMenu = Array.from(document.querySelectorAll('[aria-label],button,[class*="menu" i]')).find(el => visible(el) && /menu|hamburger|nawigac/i.test((el.getAttribute('aria-label') || '') + ' ' + (el.className || '')));
  return {
    viewport: [window.innerWidth, window.innerHeight],
    mainTop: main ? main.getBoundingClientRect().top : null,
    ctaAbove: actions.filter(el => el.getBoundingClientRect().top < window.innerHeight).length,
    contactAbove: contacts.filter(el => el.getBoundingClientRect().top < window.innerHeight).length,
    overlay, overflowWidth: Math.max(0, document.documentElement.scrollWidth - window.innerWidth), overflow,
    touch, sticky, mobileMenu: Boolean(mobileMenu)
  };
}
"""


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _parse(raw: Mapping[str, Any], url: str) -> BrowserUxFacts:
    viewport_raw = raw.get("viewport")
    viewport = (0, 0)
    if isinstance(viewport_raw, list) and len(viewport_raw) == 2:
        viewport = (int(_number(viewport_raw[0]) or 0), int(_number(viewport_raw[1]) or 0))
    occurrences = []
    for item in raw.get("overflow") or ():
        if isinstance(item, Mapping):
            occurrences.append(
                UxOccurrence(
                    "element",
                    str(item.get("html") or ""),
                    str(item.get("selector") or ""),
                    note="Element wychodzi poza viewport",
                )
            )
    return BrowserUxFacts(
        url,
        viewport,
        _number(raw.get("mainTop")),
        int(_number(raw.get("ctaAbove")) or 0),
        int(_number(raw.get("contactAbove")) or 0),
        _number(raw.get("overlay")) or 0.0,
        _number(raw.get("overflowWidth")) or 0.0,
        tuple(occurrences),
        int(_number(raw.get("touch")) or 0),
        int(_number(raw.get("sticky")) or 0),
        bool(raw.get("mobileMenu")),
        True,
    )


def collect_browser_ux(page: Any, url: str) -> BrowserUxFacts | None:
    """Mierzy pierwszy ekran oraz viewport 390×844, po czym przywraca wcześniejszy rozmiar."""
    try:
        desktop_raw = page.evaluate(_SCRIPT)
        if not isinstance(desktop_raw, Mapping):
            return None
        desktop = _parse(desktop_raw, url)
        viewport = desktop.viewport
        page.set_viewport_size({"width": 390, "height": 844})
        mobile_raw = page.evaluate(_SCRIPT)
        if viewport[0] and viewport[1]:
            page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
        if not isinstance(mobile_raw, Mapping):
            return desktop
        mobile = _parse(mobile_raw, url)
        return replace(
            mobile,
            main_top=desktop.main_top,
            cta_above_fold=desktop.cta_above_fold,
            contact_above_fold=desktop.contact_above_fold,
            overlay_ratio=max(desktop.overlay_ratio, mobile.overlay_ratio),
            sticky_elements=max(desktop.sticky_elements, mobile.sticky_elements),
        )
    except Exception as error:
        log.warning("Pomiar geometrii UX nie powiódł się: %s", url, exc_info=error)
        return BrowserUxFacts(url, error=f"{type(error).__name__}: {error}")


def merge_browser(
    ux: PageUxAudit, browser: BrowserUxFacts, *, suppress_touch_targets: bool = False
) -> PageUxAudit:
    findings = list(ux.findings)
    url = ux.url

    def add(
        rule_id: str,
        category: UxCategory,
        title: str,
        description: str,
        recommendation: str,
        *,
        severity: Severity = Severity.MEDIUM,
        occurrences: tuple[UxOccurrence, ...] = (),
    ) -> None:
        evidence = tuple(
            UxEvidence(
                url,
                item.note or title,
                item.element,
                item.snippet,
                item.selector,
                item.line,
                item.extra,
            )
            for item in occurrences
        ) or (UxEvidence(url, title),)
        findings.append(
            UxFinding(
                rule_id,
                category,
                category.label,
                title,
                description,
                severity,
                RuleStatus.WARNING,
                (url,),
                occurrences,
                evidence,
                recommendation,
                IssueScope.PAGE,
                UxSource.BROWSER,
                Confidence.MEDIUM,
            )
        )

    if not browser.error:
        if browser.main_top is not None and browser.main_top > max(900, browser.viewport[1] * 1.2):
            add(
                "ux.hero.content_low",
                UxCategory.HERO,
                "Główna treść zaczyna się bardzo nisko",
                "Pierwszy H1 lub main zaczyna się poniżej typowego pierwszego ekranu.",
                "Ogranicz elementy poprzedzające główną treść i sprawdź pierwszy ekran.",
            )
        if browser.overlay_ratio >= 0.6:
            add(
                "ux.hero.overlay",
                UxCategory.HERO,
                "Duży overlay zasłania pierwszy ekran",
                f"Wykryty element stały/modal zajmuje około {browser.overlay_ratio:.0%} viewportu.",
                "Zmniejsz modal lub pozwól łatwo go zamknąć; zweryfikuj ręcznie kontekst.",
                severity=Severity.HIGH,
            )
        if browser.horizontal_overflow > 2:
            add(
                "ux.mobile.overflow",
                UxCategory.MOBILE,
                "Poziomy overflow na mobile",
                "Dokument jest szerszy od viewportu 390 px o "
                f"{browser.horizontal_overflow:.0f} px.",
                "Dopasuj szerokości elementów i usuń poziome przewijanie.",
                severity=Severity.HIGH,
                occurrences=browser.overflowing_elements,
            )
        if browser.small_touch_targets and not suppress_touch_targets:
            add(
                "ux.mobile.touch_targets",
                UxCategory.MOBILE,
                "Bardzo małe cele dotykowe",
                f"Na viewportcie mobilnym wykryto {browser.small_touch_targets} "
                + plural_pl(
                    browser.small_touch_targets,
                    "element mniejszy",
                    "elementy mniejsze",
                    "elementów mniejszych",
                )
                + " niż 24×24 px.",
                "Powiększ obszary klikalne; wynik axe-core lub Lighthouse dla tej samej "
                "reguły pozostaje źródłem nadrzędnym.",
            )
        if ux.conversion_facts.ctas and browser.cta_above_fold == 0:
            add(
                "ux.hero.cta_below_fold",
                UxCategory.HERO,
                "Brak wykrywalnego CTA w pierwszym ekranie",
                "CTA istnieje w DOM, ale żadne nie było widoczne na starcie pomiaru.",
                "Rozważ pokazanie głównej akcji w pierwszym ekranie.",
            )
        if (
            ux.ux_facts.nav_count
            and browser.viewport[0] <= 480
            and browser.mobile_menu_visible is False
        ):
            add(
                "ux.mobile.menu",
                UxCategory.MOBILE,
                "Nie wykryto widocznego sterowania menu mobilnym",
                "Na viewportcie mobilnym nie znaleziono widocznego elementu "
                "sugerującego otwarcie menu.",
                "Sprawdź ręcznie dostępność nawigacji mobilnej.",
                severity=Severity.LOW,
            )
    return replace(ux, browser=browser, findings=tuple(findings))
