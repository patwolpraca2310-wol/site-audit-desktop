"""Pomiar zasobów na wyrenderowanej stronie (Playwright): Resource Timing, obrazy względem
pierwszego ekranu, czcionki, rozmiar DOM i zasoby blokujące renderowanie.

To pomiar bez emulacji wolnego łącza i CPU (inaczej niż Lighthouse) – służy do analizy zasobów
i leniwego ładowania, nie do oceny czasu ładowania. Transfer zasobów z innych domen bywa
nieznany (przeglądarka ukrywa go bez nagłówka Timing-Allow-Origin) – wtedy jest ``None``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from audyt_stron.core.crawl.scope import registrable_domain
from audyt_stron.core.perf.models import BrowserSnapshot, ImageInfo, NetworkResource

log = logging.getLogger(__name__)

MAX_IMAGES = 500
MAX_RESOURCES = 1000
_PROBE_SCRIPT = r"""
(limits) => {
  const entries = performance.getEntriesByType('resource').slice(0, limits.resources);
  const sizes = new Map();
  for (const entry of entries) {
    sizes.set(entry.name, entry.transferSize || entry.encodedBodySize || 0);
  }
  const images = Array.from(document.images).slice(0, limits.images).map((img) => {
    const rect = img.getBoundingClientRect();
    const url = img.currentSrc || img.src || '';
    return {
      url,
      loading: (img.getAttribute('loading') || '').toLowerCase(),
      top: rect.top + window.scrollY,
      width: rect.width,
      height: rect.height,
      naturalWidth: img.naturalWidth || 0,
      naturalHeight: img.naturalHeight || 0,
      transfer: sizes.has(url) ? sizes.get(url) : null,
    };
  });
  const resources = entries.map((entry) => ({
    url: entry.name,
    initiator: entry.initiatorType || '',
    transfer: entry.transferSize || 0,
    encoded: entry.encodedBodySize || 0,
    blocking: entry.renderBlockingStatus || '',
  }));
  const fonts = [];
  try {
    document.fonts.forEach((font) => {
      if (font.status === 'loaded') fonts.push(font.family.replace(/["']/g, ''));
    });
  } catch (error) { /* brak API czcionek */ }
  const nav = performance.getEntriesByType('navigation')[0];
  return {
    viewport: [window.innerWidth, window.innerHeight],
    images,
    resources,
    fonts,
    dom: document.getElementsByTagName('*').length,
    nav: nav ? {
      ttfb: nav.responseStart,
      dcl: nav.domContentLoadedEventEnd,
      load: nav.loadEventEnd,
    } : null,
  };
}
"""
_EXTENSIONS = {
    "css": "stylesheet",
    "js": "script",
    "mjs": "script",
    "woff": "font",
    "woff2": "font",
    "ttf": "font",
    "otf": "font",
    "eot": "font",
    **dict.fromkeys(("jpg", "jpeg", "png", "gif", "webp", "avif", "svg", "ico", "bmp"), "image"),
    **dict.fromkeys(("mp4", "webm", "mp3", "ogg", "wav", "m4a"), "media"),
}
_INITIATORS = {
    "script": "script",
    "img": "image",
    "image": "image",
    "fetch": "fetch",
    "xmlhttprequest": "fetch",
    "beacon": "fetch",
    "video": "media",
    "audio": "media",
}


def resource_type(url: str, initiator: str) -> str:
    path = urlsplit(url).path.lower()
    extension = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    if extension in _EXTENSIONS:
        return _EXTENSIONS[extension]
    return _INITIATORS.get(initiator, "stylesheet" if initiator == "link" else "other")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def parse_snapshot(raw: Mapping[str, Any], url: str) -> BrowserSnapshot:
    domain = registrable_domain(urlsplit(url).hostname or "")
    viewport_raw = raw.get("viewport")
    viewport = (0, 0)
    if isinstance(viewport_raw, list) and len(viewport_raw) == 2:
        viewport = (int(viewport_raw[0] or 0), int(viewport_raw[1] or 0))
    fold = viewport[1] or 720
    resources = []
    blocking = []
    for item in raw.get("resources") or ():
        if not isinstance(item, Mapping) or not isinstance(item.get("url"), str):
            continue
        address = item["url"]
        if address.startswith(("data:", "blob:")):
            continue
        transfer = _number(item.get("transfer")) or 0
        encoded = _number(item.get("encoded")) or 0
        host = urlsplit(address).hostname or ""
        resources.append(
            NetworkResource(
                url=address,
                resource_type=resource_type(address, str(item.get("initiator") or "")),
                transfer_bytes=int(transfer or encoded) if (transfer or encoded) else None,
                third_party=bool(host) and registrable_domain(host) != domain,
            )
        )
        if item.get("blocking") == "blocking":
            blocking.append(address)
    images = []
    for item in raw.get("images") or ():
        if not isinstance(item, Mapping):
            continue
        top = _number(item.get("top")) or 0.0
        width = _number(item.get("width")) or 0.0
        height = _number(item.get("height")) or 0.0
        transfer = _number(item.get("transfer"))
        images.append(
            ImageInfo(
                url=str(item.get("url") or ""),
                loading=str(item.get("loading") or ""),
                top=top,
                width=width,
                height=height,
                natural_width=int(_number(item.get("naturalWidth")) or 0),
                natural_height=int(_number(item.get("naturalHeight")) or 0),
                transfer_bytes=int(transfer) if transfer else None,
                below_fold=top >= fold and width > 0 and height > 0,
            )
        )
    nav = raw.get("nav") if isinstance(raw.get("nav"), Mapping) else {}
    assert isinstance(nav, Mapping)
    fonts = tuple(dict.fromkeys(f for f in raw.get("fonts") or () if isinstance(f, str)))
    return BrowserSnapshot(
        url=url,
        viewport=viewport,
        resources=tuple(resources),
        render_blocking=tuple(dict.fromkeys(blocking)),
        images=tuple(images),
        fonts=fonts,
        font_files=sum(1 for r in resources if r.resource_type == "font"),
        dom_elements=int(_number(raw.get("dom")) or 0),
        ttfb_ms=_number(nav.get("ttfb")),
        dom_content_loaded_ms=_number(nav.get("dcl")),
        load_ms=_number(nav.get("load")),
    )


def collect_snapshot(page: Any, url: str) -> BrowserSnapshot | None:
    try:
        raw = page.evaluate(_PROBE_SCRIPT, {"images": MAX_IMAGES, "resources": MAX_RESOURCES})
    except Exception as error:
        log.warning("Pomiar zasobów w przeglądarce nie powiódł się: %s", url, exc_info=error)
        return None
    if not isinstance(raw, Mapping):
        return None
    snapshot = parse_snapshot(raw, url)
    log.info(
        "Zasoby strony %s: %d żądań, obrazy %d, DOM %d",
        url,
        snapshot.request_count,
        len(snapshot.images),
        snapshot.dom_elements,
    )
    return snapshot
