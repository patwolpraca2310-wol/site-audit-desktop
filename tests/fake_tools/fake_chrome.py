"""Atrapa Chromium dla testów LighthouseRunner: zapisuje DevToolsActivePort w katalogu profilu,
uruchamia proces potomny (sprawdzenie zamykania całego drzewa) i czeka na zakończenie.

Tryby (zmienna FAKE_CHROME_MODE): ``ok`` (domyślny), ``exit`` – kończy się od razu z kodem 3.
Plik z PID-ami procesów: zmienna FAKE_PIDS_FILE (dopisywane wiersze). Argumenty uruchomienia
(po jednym w wierszu): zmienna FAKE_CHROME_ARGS.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    if os.environ.get("FAKE_CHROME_MODE") == "exit":
        return 3
    profile = next(
        (arg.split("=", 1)[1] for arg in sys.argv[1:] if arg.startswith("--user-data-dir=")), ""
    )
    args_file = os.environ.get("FAKE_CHROME_ARGS")
    if args_file:
        with open(args_file, "w", encoding="utf-8") as handle:
            handle.write("\n".join(sys.argv[1:]))
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pids_file = os.environ.get("FAKE_PIDS_FILE")
    if pids_file:
        with open(pids_file, "a", encoding="utf-8") as handle:
            handle.write(f"chrome {os.getpid()}\nchrome-child {child.pid}\n")
    Path(profile, "DevToolsActivePort").write_text("45678\n/devtools/browser/test\n", "utf-8")
    time.sleep(120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
