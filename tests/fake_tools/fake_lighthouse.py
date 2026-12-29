"""Atrapa Lighthouse CLI dla testów LighthouseRunner (bez Node.js i bez przeglądarki).

Tryb z FAKE_LH_MODE:
- ``ok`` – zapisuje raport z tests/fixtures/lab (desktop przy ``--preset=desktop``),
- ``runtime`` – raport z ``runtimeError`` i kod wyjścia 1,
- ``fail`` – komunikat błędu na stderr, bez raportu, kod 1,
- ``garbage`` – niepoprawny JSON,
- ``sleep`` – uruchamia proces potomny i czeka (limit czasu, anulowanie, zamykanie drzewa).
Argumenty wywołania zapisuje w FAKE_LH_ARGS, a PID-y – w FAKE_PIDS_FILE.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "lab"


def main() -> int:
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_LH_MODE", "ok")
    log = os.environ.get("FAKE_LH_ARGS")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(args) + "\n")
    output = next((a.split("=", 1)[1] for a in args if a.startswith("--output-path=")), "")
    desktop = "--preset=desktop" in args
    if mode == "ok":
        name = "lighthouse_desktop.json" if desktop else "lighthouse_mobile.json"
        shutil.copyfile(FIXTURES / name, output)
        return 0
    if mode == "runtime":
        report = {
            "lighthouseVersion": "13.5.0",
            "requestedUrl": args[0],
            "runtimeError": {"code": "NO_FCP", "message": "Strona nie wyświetliła treści."},
            "audits": {},
            "categories": {"performance": {"score": None, "auditRefs": []}},
        }
        Path(output).write_text(json.dumps(report), encoding="utf-8")
        return 1
    if mode == "fail":
        sys.stderr.write(
            "Runtime error encountered: Error: connect ECONNREFUSED 127.0.0.1:45678\n"
            "    at TCPConnectWrap.afterConnect (node:net:1555:16)\n"
        )
        return 1
    if mode == "garbage":
        Path(output).write_text("{to nie jest json", encoding="utf-8")
        return 0
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pids_file = os.environ.get("FAKE_PIDS_FILE")
    if pids_file:
        with open(pids_file, "a", encoding="utf-8") as handle:
            handle.write(f"lighthouse {os.getpid()}\nlighthouse-child {child.pid}\n")
    time.sleep(120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
