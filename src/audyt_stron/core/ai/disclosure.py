"""Informacja dla użytkownika: jakie dane trafiają do zewnętrznych modeli AI.

Teksty opisują rzeczywisty przepływ danych, czyli zawartość ``AuditAIContext`` z
``audit_context.py`` (jedno zapytanie na audyt) oraz zapytań diagnostycznych kart kluczy.
Test ``tests/test_ai_disclosure.py`` porównuje te opisy z faktycznie zbudowanym kontekstem,
więc zmiana kontekstu bez zmiany tekstu zakończy się niezaliczonym testem.
"""

from __future__ import annotations

#: Jedno zdanie przy wyborze modelu (Nowy audyt, ponowna analiza).
SHORT_NOTICE = (
    "Wybrany model działa u zewnętrznego dostawcy: do niego zostanie wysłane streszczenie "
    "wyników audytu (adres strony, oceny, wybrane ustalenia), bez pełnej treści stron i bez "
    "kluczy. Szczegóły: Ustawienia → AI i API."
)

NOTICE_TITLE = "Dane przekazywane do zewnętrznych modeli AI"

#: Pełny opis w Ustawieniach → AI i API (kolejne akapity).
FULL_NOTICE: tuple[str, ...] = (
    "Co jest wysyłane: po audycie powstaje jedno zapytanie do wybranego dostawcy (Google "
    "Gemini albo DeepSeek). Zawiera adres i nazwę audytowanej strony, oceny i liczniki, "
    "wybrane najważniejsze ustalenia (tytuł, opis, zalecenie, do trzech przykładowych adresów "
    "URL), adresy najważniejszych podstron, wskaźniki wydajności, a przy porównaniu także "
    "wyniki wcześniejszego audytu. Opisy ustaleń mogą zawierać krótkie fragmenty audytowanej "
    "strony, na przykład tytuł albo nagłówek.",
    "Czego nie wysyłamy: kluczy API, ciasteczek, tokenów, lokalnych ścieżek, pełnego kodu HTML "
    "ani treści stron, dziennika i bazy historii. Wartości wyglądające na sekrety są "
    "maskowane przed wysłaniem.",
    "Test połączenia sprawdza klucz i dostępność modelu, a opcjonalna próba generowania wysyła "
    "stałe, krótkie polecenie bez żadnych danych audytu.",
    "Dostawca przetwarza zapytanie na własnych warunkach. Nie analizuj w ten sposób stron "
    "ani intranetów, których wyników nie wolno Ci przekazywać osobom trzecim. Bez AI wybierz "
    "„Bez analizy AI”: audyt, raporty i historia działają wtedy w całości lokalnie.",
)
