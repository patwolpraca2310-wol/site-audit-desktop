"""Plik startowy aplikacji „Audytowanie Stron”.

Uruchomienie z katalogu projektu:
    .venv\\Scripts\\python.exe main.py

W kolejnym etapie ten plik posłuży jako punkt wejścia przy budowaniu pliku EXE.
"""

import sys
from pathlib import Path

# Pozwala uruchomić aplikację ze źródeł także bez instalacji pakietu (pip install -e .).
SRC_DIR = Path(__file__).resolve().parent / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from audyt_stron.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
