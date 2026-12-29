"""Lokalna witryna testowa z celowymi problemami wydajności i dostępności (Etapy 8–9).

Używana w testach na prawdziwym Chromium (Lighthouse, axe-core), do generowania plików
testowych (``scripts/generate_lab_fixtures.py``) i do ręcznej weryfikacji aplikacji.

Strony:
- ``/`` – poprawna strona startowa (dobra dostępność, mały transfer),
- ``/wolna`` – wolny serwer, duży i blokujący JavaScript, duży nieużywany CSS, duży obraz
  LCP wczytywany z opóźnieniem, przesunięcie układu (CLS), obrazy poniżej ekranu bez
  loading="lazy", 5 plików czcionek, skrypt z innej domeny (third party),
- ``/dostepnosc`` – brak alt, pole bez etykiety, przycisk i link bez nazwy, błędne ARIA,
  słaby kontrast, brak landmarków i lang, ramka bez tytułu, błędna tabela, przeskok
  nagłówków, element dodany przez JavaScript (widoczny tylko w renderowanym DOM),
- ``/csp`` – strona z restrykcyjnym Content-Security-Policy (axe-core musi zadziałać).
"""

from __future__ import annotations

import random
import struct
import zlib
from functools import lru_cache

from tests.web import Handler, Response, delayed

FONT_FILES = 5


@lru_cache(maxsize=4)
def noise_png(width: int, height: int, seed: int = 7) -> bytes:
    """Poprawny obraz PNG z szumem (słabo kompresowalny, więc duży)."""
    rng = random.Random(seed)
    raw = b"".join(b"\x00" + rng.randbytes(width * 3) for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # RGB, 8 bitów, bez przeplotu
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 1))
        + chunk(b"IEND", b"")
    )


def big_script(kilobytes: int = 600, busy_ms: int = 900) -> str:
    filler = "".join(f"var unused{i}='{'x' * 90}';\n" for i in range(kilobytes * 10))
    return filler + f"(function(){{var t=Date.now();while(Date.now()-t<{busy_ms}){{}}}})();\n"


def big_css(rules: int = 9000) -> str:
    used = "body{font-family:Font0,Font1,Font2,Font3,Font4,sans-serif;margin:0}h1{color:#222}\n"
    fonts = "".join(
        f"@font-face{{font-family:Font{i};src:url(/fonts/f{i}.woff2) format('woff2')}}\n"
        for i in range(FONT_FILES)
    )
    unused = "".join(
        f".nieuzywana-{i}{{margin:{i % 50}px;padding:{i % 30}px}}\n" for i in range(rules)
    )
    return used + fonts + unused


HOME = """<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8"><title>Strona testowa – start</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body><header><nav><a href="/wolna">Wolna strona</a> <a href="/dostepnosc">Dostępność</a>
</nav></header><main><h1>Strona startowa</h1>
<p>Prosta, szybka strona bez problemów dostępności.</p></main>
<footer><p>Stopka</p></footer></body></html>"""

SLOW = """<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8"><title>Wolna strona</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/static/duzy.css">
<script src="/static/duzy.js"></script>
<script src="THIRD_PARTY/widget.js"></script>
</head><body><header><nav><a href="/">Start</a></nav></header>
<main><div id="baner"></div><h1>Wolna strona</h1>
<p>Treść strony, która przesunie się po wstawieniu banera.</p>
<div id="hero"></div>
<div style="height:1800px"></div>
<img src="/img/dol1.png" alt="Obraz poniżej ekranu 1" width="800" height="500">
<img src="/img/dol2.png" alt="Obraz poniżej ekranu 2" width="800" height="500">
</main>
<script>
setTimeout(function () {
  var baner = document.getElementById('baner');
  baner.style.height = '320px';
  baner.style.background = '#ddd';
  baner.textContent = 'Baner wstawiony po załadowaniu';
}, 600);
setTimeout(function () {
  var img = document.createElement('img');
  img.src = '/img/hero.png';
  img.alt = 'Duży obraz główny';
  img.style.width = '100%';
  document.getElementById('hero').appendChild(img);
}, 900);
</script></body></html>"""

A11Y = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Problemy dostępności</title></head>
<body><div class="naglowek"><h1>Sklep testowy</h1></div>
<img src="/img/maly.png">
<form><input type="text" name="szukaj"><button></button></form>
<a href="/wolna"></a>
<p style="color:#b5b5b5;background:#ffffff">Tekst o zbyt słabym kontraście</p>
<div role="przycisk" aria-hiddenn="true">Element z błędną rolą i atrybutem ARIA</div>
<span aria-checked="moze">Błędna wartość ARIA</span>
<h4>Przeskok z H1 do H4</h4>
<iframe src="/ramka"></iframe>
<table><tr><th>Nagłówek</th></tr><tr><td headers="nie-istnieje">Komórka</td></tr></table>
<div id="dynamiczny"></div>
<video src="/film.mp4"></video>
<script>
document.getElementById('dynamiczny').innerHTML = '<img src="/img/maly.png?js">';
</script></body></html>"""

CSP_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>CSP</title></head>
<body><main><h1>Strona z CSP</h1><img src="/img/maly.png"></main></body></html>"""


def routes(third_party_origin: str) -> dict[str, Response | Handler]:
    """Trasy witryny; ``third_party_origin`` – ta sama witryna pod inną nazwą hosta
    (np. http://localhost:PORT), dzięki czemu Lighthouse uzna skrypt za zewnętrzny."""
    css = {"Content-Type": "text/css; charset=utf-8"}
    js = {"Content-Type": "application/javascript; charset=utf-8"}
    png = {"Content-Type": "image/png"}
    result: dict[str, Response | Handler] = {
        "/": Response(HOME),
        "/wolna": delayed(Response(SLOW.replace("THIRD_PARTY", third_party_origin)), 1.2),
        "/dostepnosc": Response(A11Y),
        "/csp": Response(
            CSP_PAGE,
            headers={
                "Content-Type": "text/html; charset=utf-8",
                "Content-Security-Policy": "default-src 'self'; script-src 'none'",
            },
        ),
        "/ramka": Response("<!DOCTYPE html><html lang='pl'><body><p>Ramka</p></body></html>"),
        "/static/duzy.css": Response(big_css(), headers=css),
        "/static/duzy.js": Response(big_script(), headers=js),
        "/widget.js": Response(
            "window.widget = " + "[" + ",".join(["1"] * 20000) + "];", headers=js
        ),
        "/img/hero.png": Response(noise_png(1400, 900), headers=png),
        "/img/dol1.png": Response(noise_png(800, 500, 1), headers=png),
        "/img/dol2.png": Response(noise_png(800, 500, 2), headers=png),
        "/img/maly.png": Response(noise_png(40, 40, 3), headers=png),
        "/film.mp4": Response(b"", 404),
        "/robots.txt": Response(
            "User-agent: *\nAllow: /\n", headers={"Content-Type": "text/plain"}
        ),
    }
    for index in range(FONT_FILES):
        result[f"/fonts/f{index}.woff2"] = Response(
            random.Random(index).randbytes(30_000),
            headers={"Content-Type": "font/woff2"},
        )
    return result
