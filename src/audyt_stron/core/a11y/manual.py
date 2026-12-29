"""Aspekty dostępności, których automatyczny audyt nie potwierdza – lista do ręcznej weryfikacji.

Te pozycje nie są błędami: opisują, co trzeba sprawdzić samodzielnie (klawiaturą, czytnikiem
ekranu, oceną treści). Lista zależy od elementów strony (obrazy, formularze, multimedia…).
Numery kryteriów WCAG wskazują, którego kryterium dotyczy dana weryfikacja.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from audyt_stron.core.a11y.models import AxeRule, ManualCheck, PageFeatures
from audyt_stron.core.a11y.wcag import criteria
from audyt_stron.core.text import plural_pl

MANUAL_STATUS = "Wymaga weryfikacji ręcznej"


def _count(value: int, one: str, few: str, many: str) -> str:
    return f"{value} {plural_pl(value, one, few, many)}"


_ALWAYS = (
    ManualCheck(
        "keyboard",
        "Obsługa strony wyłącznie klawiaturą",
        "Przejdź całą stronę klawiszami Tab, Shift+Tab, Enter, spacją i strzałkami: każdy element "
        "interaktywny musi być osiągalny i działać, a fokus nie może utknąć (pułapka klawiatury).",
        "automatyczny audyt nie wykonuje interakcji klawiaturą",
        ("2.1.1", "2.1.2"),
    ),
    ManualCheck(
        "focus_order",
        "Logiczna kolejność fokusu",
        "Kolejność przechodzenia klawiszem Tab powinna odpowiadać kolejności czytania i układowi "
        "strony (także po otwarciu menu i okien).",
        "kolejność ma sens tylko w ocenie człowieka",
        ("2.4.3",),
    ),
    ManualCheck(
        "focus_visible",
        "Widoczny wskaźnik fokusu",
        "Aktywny element musi być wyraźnie oznaczony (obramowanie, podkreślenie) na każdym tle.",
        "axe-core nie ocenia widoczności fokusu",
        ("2.4.7",),
    ),
    ManualCheck(
        "screen_reader",
        "Obsługa czytnikiem ekranu",
        "Sprawdź stronę czytnikiem ekranu (NVDA, JAWS, VoiceOver): nagłówki, landmarki, nazwy "
        "przycisków i linków oraz komunikaty dynamiczne powinny być odczytywane zrozumiale.",
        "doświadczenie użytkownika czytnika wymaga testu z czytnikiem",
        ("1.3.1", "4.1.2", "4.1.3"),
    ),
    ManualCheck(
        "zoom",
        "Powiększenie i dopasowanie do ekranu",
        "Przy powiększeniu 200% i szerokości 320 px treść nie może być ucinana ani wymagać "
        "przewijania w dwóch kierunkach.",
        "wymaga oceny wyglądu przy różnych rozmiarach",
        ("1.4.4", "1.4.10"),
    ),
    ManualCheck(
        "messages",
        "Zrozumiałość komunikatów i instrukcji",
        "Komunikaty, instrukcje i opisy powinny być jasne, a informacje nie mogą być przekazywane "
        "wyłącznie kolorem ani położeniem.",
        "zrozumiałość treści ocenia człowiek",
        ("1.3.3", "1.4.1", "3.3.2"),
    ),
)


def manual_checks(
    features: PageFeatures, incomplete: Sequence[AxeRule] = ()
) -> tuple[ManualCheck, ...]:
    checks = list(_ALWAYS)
    if features.images:
        checks.append(
            ManualCheck(
                "alt_meaning",
                "Sens tekstów alternatywnych",
                "Teksty alternatywne muszą opisywać treść lub funkcję obrazu; obrazy dekoracyjne "
                "powinny mieć pusty alt. axe-core sprawdza tylko obecność tekstu, nie jego sens.",
                f"strona zawiera {_count(features.images, 'obraz', 'obrazy', 'obrazów')}",
                ("1.1.1",),
            )
        )
    if features.links:
        checks.append(
            ManualCheck(
                "link_purpose",
                "Jakość opisów linków",
                "Cel każdego linku powinien wynikać z jego tekstu (lub kontekstu) – unikaj "
                "„kliknij tutaj”, „więcej” bez dodatkowego opisu.",
                f"strona zawiera {_count(features.links, 'link', 'linki', 'linków')}",
                ("2.4.4",),
            )
        )
    if features.forms or features.inputs:
        checks.append(
            ManualCheck(
                "form_errors",
                "Formularze: komunikaty błędów i podpowiedzi",
                "Wyślij formularz z błędami: błędy muszą być opisane tekstem, wskazywać pole i "
                "sposób poprawy, a fokus lub komunikat powinien trafić do użytkownika.",
                f"strona zawiera {_count(features.inputs, 'pole', 'pola', 'pól')} formularza",
                ("3.3.1", "3.3.3", "4.1.3"),
            )
        )
    if features.videos or features.audios:
        media = _count(features.videos + features.audios, "element", "elementy", "elementów")
        tracks = f"; znalezione ścieżki <track>: {features.tracks}"
        checks.extend(
            (
                ManualCheck(
                    "captions",
                    "Multimedia: napisy",
                    "Nagrania z dźwiękiem potrzebują napisów rozszerzonych (dialogi i istotne "
                    "dźwięki), a transmisje na żywo – napisów na żywo.",
                    f"strona zawiera {media} audio/wideo{tracks}",
                    ("1.2.2", "1.2.4"),
                ),
                ManualCheck(
                    "audio_description",
                    "Multimedia: audiodeskrypcja lub transkrypcja",
                    "Wideo z istotną treścią wizualną wymaga audiodeskrypcji albo alternatywy "
                    "tekstowej; nagrania tylko audio – transkrypcji.",
                    f"strona zawiera {media} audio/wideo",
                    ("1.2.1", "1.2.3", "1.2.5"),
                ),
                ManualCheck(
                    "media_control",
                    "Multimedia: sterowanie odtwarzaniem",
                    "Dźwięk odtwarzany automatycznie dłużej niż 3 s musi dać się zatrzymać lub "
                    "wyciszyć; ruchome treści – zatrzymać.",
                    f"strona zawiera {media} audio/wideo",
                    ("1.4.2", "2.2.2"),
                ),
            )
        )
    if features.iframes:
        checks.append(
            ManualCheck(
                "frames",
                "Treść osadzona w ramkach",
                "Treść ramek (mapy, filmy, widżety) musi być dostępna klawiaturą i czytnikiem "
                "ekranu – axe-core analizuje ramki tylko wtedy, gdy może wstrzyknąć do nich "
                "skrypt.",
                f"strona zawiera {_count(features.iframes, 'ramkę', 'ramki', 'ramek')}",
                ("4.1.2",),
            )
        )
    if features.tables:
        checks.append(
            ManualCheck(
                "tables",
                "Tabele danych",
                "Sprawdź, czy tabele danych mają nagłówki i czy czytnik odczytuje komórki razem z "
                "nagłówkami; tabele układu strony nie powinny udawać tabel danych.",
                f"strona zawiera {_count(features.tables, 'tabelę', 'tabele', 'tabel')}",
                ("1.3.1",),
            )
        )
    if features.dialogs:
        checks.append(
            ManualCheck(
                "dialogs",
                "Okna dialogowe",
                "Po otwarciu okna fokus powinien trafić do okna, Esc powinien je zamykać, a po "
                "zamknięciu fokus powinien wrócić do elementu, który je otworzył.",
                f"strona zawiera {_count(features.dialogs, 'okno', 'okna', 'okien')} dialogowe",
                ("2.1.2", "2.4.3"),
            )
        )
    if incomplete:
        checks.append(
            ManualCheck(
                "axe_incomplete",
                "Wyniki niepewne axe-core",
                "axe-core nie rozstrzygnął części reguł (np. kontrastu na tle obrazu lub "
                "gradientu) – sprawdź wskazane elementy samodzielnie.",
                "reguły: " + ", ".join(rule.rule_id for rule in incomplete[:8]),
                tuple(sorted({c for rule in incomplete for c in criteria(rule.tags)})),
            )
        )
    return tuple(checks)


def merge_checks(groups: Iterable[Sequence[ManualCheck]]) -> tuple[ManualCheck, ...]:
    """Lista dla całej witryny: każda pozycja raz, z liczbą stron, których dotyczy."""
    counts: dict[str, int] = {}
    first: dict[str, ManualCheck] = {}
    for checks in groups:
        for check in checks:
            counts[check.key] = counts.get(check.key, 0) + 1
            first.setdefault(check.key, check)
    merged = []
    for key, check in first.items():
        pages = counts[key]
        reason = f"dotyczy {_count(pages, 'strony', 'stron', 'stron')}"
        if key == "axe_incomplete":
            reason = f"niepewne wyniki na {_count(pages, 'stronie', 'stronach', 'stronach')}"
        merged.append(ManualCheck(check.key, check.title, check.description, reason, check.wcag))
    return tuple(merged)
