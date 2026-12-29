"""Stałe konfiguracyjne aplikacji."""

#: Nazwa widoczna dla użytkownika: tytuł okna, okno „O programie”, przyszły skrót na pulpicie.
APP_NAME = "Audytowanie Stron"
APP_DESCRIPTION = "Narzędzie do audytu stron internetowych"
#: Opis programu w oknie „O programie” i w metadanych wydania Windows (Etap 25).
APP_SUMMARY = (
    "Profesjonalna aplikacja do audytu stron internetowych: SEO, technika, wydajność, "
    "dostępność, UX, raporty i interpretacja AI."
)
#: Stała informacja o roli AI (Etapy 20–22): interpretacja, nie silnik audytu.
APP_AI_NOTE = (
    "Analiza AI interpretuje gotowe wyniki audytu i nie zmienia deterministycznego scoringu, "
    "priorytetów ani listy problemów."
)
#: Nazwa pliku programu w wydaniu Windows i skrótu na pulpicie.
APP_EXE_NAME = f"{APP_NAME}.exe"

#: Nazwa techniczna bez spacji: katalog danych użytkownika, pliki ustawień i logów.
APP_ID = "AudytowanieStronPublic"

#: Identyfikator aplikacji w Windows (AppUserModelID). Dzięki niemu pasek zadań pokazuje
#: ikonę aplikacji zamiast ikony Pythona. Ten sam identyfikator należy nadać skrótowi
#: na pulpicie, aby okno i skrót były traktowane przez Windows jako jedna aplikacja.
APP_USER_MODEL_ID = "AudytowanieStronPublic.Desktop"

#: Język interfejsu – również standardowych okien dialogowych Qt.
UI_LOCALE = "pl_PL"

#: Domyślny rozmiar okna (ograniczany do 90% ekranu) i rozmiar minimalny, przy którym
#: układ widoków pozostaje czytelny bez nachodzenia elementów.
MAIN_WINDOW_DEFAULT_SIZE = (1360, 860)
MAIN_WINDOW_MINIMUM_SIZE = (980, 640)
