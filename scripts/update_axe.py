"""Kopiuje axe-core z tools/node/node_modules do zasobów aplikacji (resources/vendor/axe-core).

axe-core jest dołączony do aplikacji, więc analiza dostępności działa bez Node.js. Aktualizacja:
zmień wersję axe-core w tools/node/package.json, uruchom ``npm install`` w tools/node, a potem
ten skrypt (``python scripts/update_axe.py``). Kopiowane są: axe.min.js, polska lokalizacja
komunikatów (locales/pl.json) i pliki licencji (MPL-2.0).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tools" / "node" / "node_modules" / "axe-core"
TARGET = ROOT / "src" / "audyt_stron" / "resources" / "vendor" / "axe-core"
FILES = {
    "axe.min.js": "axe.min.js",
    "locales/pl.json": "pl.json",
    "LICENSE": "LICENSE.txt",
    "LICENSE-3RD-PARTY.txt": "LICENSE-3RD-PARTY.txt",
}


def main() -> int:
    if not SOURCE.is_dir():
        print(f"Brak {SOURCE} – najpierw uruchom: npm ci (w katalogu tools/node).")
        return 1
    version = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))["version"]
    TARGET.mkdir(parents=True, exist_ok=True)
    for source, target in FILES.items():
        shutil.copyfile(SOURCE / source, TARGET / target)
    # LF jak w repozytorium (.gitattributes) – po instalacji narzędzi „git status” jest czysty.
    (TARGET / "VERSION").write_text(f"{version}\n", encoding="utf-8", newline="\n")
    print(f"Skopiowano axe-core {version} do {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
