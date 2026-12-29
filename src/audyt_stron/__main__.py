"""Umożliwia uruchomienie aplikacji poleceniem: python -m audyt_stron"""

import sys

from audyt_stron.app import main

if __name__ == "__main__":
    sys.exit(main())
