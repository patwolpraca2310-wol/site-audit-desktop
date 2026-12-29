"""Tokeny wyglądu: kolory, zaokrąglenia, odstępy i rozmiary.

Jedno źródło wartości dla arkusza stylów (QSS) i widżetów rysowanych ręcznie – zmiana koloru
lub odstępu w tym pliku obejmuje cały interfejs. Moduł nie zależy od Qt.
"""


class Colors:
    # Tła: bardzo ciemne tło okna, grafitowe powierzchnie kart i paneli.
    BACKGROUND = "#0B0D12"
    SIDEBAR = "#0D1016"
    SIDEBAR_TOP = "#10131B"
    SURFACE = "#151923"
    SURFACE_LOW = "#11141C"
    SURFACE_RAISED = "#1A1F2B"
    SURFACE_HOVER = "#212738"
    INPUT = "#0F121A"

    BORDER = "#222838"
    BORDER_STRONG = "#2E364C"

    TEXT = "#E9ECF5"
    TEXT_SECONDARY = "#A3AAC0"
    TEXT_MUTED = "#6E7691"
    TEXT_DISABLED = "#474E65"

    # Akcent: granat → fiolet → chłodny błękit (stonowane, bez neonu).
    ACCENT_NAVY = "#3A48B5"
    ACCENT_VIOLET = "#6352D9"
    ACCENT_BLUE = "#3E86D9"
    ACCENT_SOFT = "#A5AEFF"  # akcent czytelny na ciemnym tle: aktywne ikony, fokus, odnośniki

    SUCCESS = "#3DBA8C"
    GOOD = "#57B6D9"
    WARNING = "#E3A64F"
    DANGER = "#E46C6C"


class Radius:
    HERO = 20
    CARD = 16
    CONTROL = 12
    SMALL = 10


class Spacing:
    PAGE_H = 32  # margines poziomy treści widoku
    PAGE_V = 28  # margines pionowy treści widoku
    GAP = 20  # odstęp między kartami
    CARD = 22  # wewnętrzny margines karty
    STACK = 12  # odstęp między elementami w karcie


class Sizes:
    SIDEBAR_WIDTH = 248
    HEADER_HEIGHT = 84
    NAV_ITEM_HEIGHT = 44
    SCROLLBAR_RESERVE = 14  # szerokość rezerwowana na pasek przewijania przy liczeniu układu


class FontSize:
    HERO = 27
    PAGE_TITLE = 22
    STAT = 30
    CARD_TITLE = 16
    BODY = 14
    SMALL = 13
    CAPTION = 12
