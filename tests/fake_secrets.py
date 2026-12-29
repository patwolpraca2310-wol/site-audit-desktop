"""Sztuczne klucze API do testów, składane dopiero w pamięci podczas uruchomienia testu.

Testy muszą sprawdzać, że klucze nie trafiają do dzienników, raportów, historii i promptów, więc
potrzebują wartości o realistycznym kształcie (prefiks i długość rozpoznawane przez maskowanie
w ``privacy.py``). Gdyby takie wartości stały w kodzie jako jeden literał, skanery sekretów
(Gitleaks, TruffleHog, GitHub Push Protection) uznawałyby je za prawdziwe klucze. Dlatego prefiks
i treść są składane z osobnych, krótkich fragmentów: w plikach źródłowych nie ma żadnego łańcucha
przypominającego klucz, a w pamięci testu powstaje wartość o właściwym kształcie. Wartości są
jednoznacznie fikcyjne (zawierają słowo „TESTOWY”) i nie odpowiadają żadnemu kontu.
"""

from __future__ import annotations

_GOOGLE_PREFIX = "AI" + "za"
_DEEPSEEK_PREFIX = "s" + "k-"


def _pad(text: str, length: int) -> str:
    """Wydłuża tekst znakami alfanumerycznymi (deterministycznie) do żądanej długości."""
    filler = "0123456789abcdefghij"
    out = text
    while len(out) < length:
        out += filler
    return out[:length]


def fake_google_key(label: str = "Testowy") -> str:
    """Klucz o kształcie klucza Google (``AIza`` + 35 znaków), np. Gemini lub PageSpeed."""
    return _GOOGLE_PREFIX + _pad(f"TESTOWY{label}", 35)


def fake_deepseek_key(label: str = "testowy") -> str:
    """Klucz o kształcie klucza DeepSeek (``sk-`` + znaki)."""
    return _DEEPSEEK_PREFIX + _pad(f"TESTOWY-{label}-", 40)


def fake_google_prefix() -> str:
    return _GOOGLE_PREFIX


def fake_password(label: str = "haslo") -> str:
    """Hasło z adresu ``user:hasło@host`` w testach prywatności adresów."""
    return "-".join(("tajne", label, "2026"))
