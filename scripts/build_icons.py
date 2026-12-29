"""Generuje ikony aplikacji z grafiki źródłowej assets/IKONA.png.

Tworzone pliki (katalog src/audyt_stron/resources/icons/):
  * app_<N>.png – ikony PNG w wielu rozmiarach, używane przez Qt (okno, pasek zadań),
  * app.ico     – wielorozmiarowa ikona Windows do osadzenia w pliku EXE
                  i do skrótu na pulpicie (kolejny etap projektu).

Uruchomienie z katalogu projektu (po każdej zmianie grafiki źródłowej):
    .venv\\Scripts\\python.exe scripts\\build_icons.py [--source PLIK.png]

Wymaga biblioteki Pillow. Jest ona OPCJONALNA i celowo nie występuje w żadnym pliku
requirements publicznego wydania (jedyny użytkownik to ten skrypt; do uruchamiania, testów
i budowy aplikacji nie jest potrzebna, a gotowe ikony są w repozytorium).

Ograniczenie bezpieczeństwa (stan z 2026-12-22): najnowsze wydanie, Pillow 13.0.0, ma zgłoszoną
podatność GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940, średnia: dzielenie INT32_MIN / -1 w ImageMath
na obrazie trybu I ze spreparowanego TIFF powoduje awarię procesu), a wersji naprawczej nie było.
Ten skrypt nie używa ImageMath i otwiera wyłącznie własny plik PNG projektu (assets/IKONA.png).
Mimo to zainstaluj Pillow w osobnym, tymczasowym środowisku i najpierw sprawdź aktualny stan:

    py -3.12 -m venv .venv-icons
    .venv-icons\\Scripts\\python.exe -m pip install pip-audit Pillow
    .venv-icons\\Scripts\\python.exe -m pip_audit
    .venv-icons\\Scripts\\python.exe scripts\\build_icons.py

Nie otwieraj tym skryptem obrazów z nieznanego źródła (opcja --source).
"""

from __future__ import annotations

import argparse
import io
import struct
import sys
from pathlib import Path

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from audyt_stron.paths import (  # noqa: E402
    APP_ICON_ICO,
    APP_ICON_ICO_SIZES,
    APP_ICON_PNG_SIZES,
    ICONS_DIR,
    app_icon_png_path,
)

DEFAULT_SOURCE = PROJECT_ROOT / "assets" / "IKONA.png"

# Grafika źródłowa ma w obszarze rysunku kanał alfa 250–254 zamiast 255 (ok. 99% krycia).
# Skalujemy alfę tak, by od tego progu rysunek był w pełni kryjący, a wygładzone
# krawędzie zachowały proporcjonalną przezroczystość.
FULL_OPACITY_FROM_ALPHA = 250


def load_source(path: Path) -> Image.Image:
    """Wczytuje grafikę jako kwadratowy obraz RGBA z w pełni kryjącym rysunkiem."""
    with Image.open(path) as source:
        image = source.convert("RGBA")
    if image.width != image.height:
        side = max(image.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
        image = square
    alpha = image.getchannel("A").point(
        lambda a: min(255, round(a * 255 / FULL_OPACITY_FROM_ALPHA))
    )
    image.putalpha(alpha)
    return image


def resized(image: Image.Image, size: int) -> Image.Image:
    """Skaluje obraz filtrem Lanczosa i zeruje kolor pikseli w pełni przezroczystych."""
    small = image.resize((size, size), Image.Resampling.LANCZOS)
    visible = small.getchannel("A").point(lambda a: 255 if a else 0)
    return Image.composite(small, Image.new("RGBA", small.size, (0, 0, 0, 0)), visible)


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def ico_bmp_entry(image: Image.Image) -> bytes:
    """Koduje obraz jako wpis ICO w formacie BMP: 32-bitowy DIB (BGRA) i maska AND."""
    width, height = image.size
    bottom_up = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)  # DIB zapisuje wiersze od dołu
    pixels = bottom_up.tobytes("raw", "BGRA")

    # Maska AND: 1 bit na piksel (1 = przezroczysty), każdy wiersz wyrównany do 4 bajtów.
    mask = bottom_up.getchannel("A").point(lambda a: 255 if a == 0 else 0, mode="1")
    packed_row = (width + 7) // 8
    padded_row = (width + 31) // 32 * 4
    packed = mask.tobytes("raw", "1")
    and_mask = b"".join(
        packed[y * packed_row : (y + 1) * packed_row].ljust(padded_row, b"\0")
        for y in range(height)
    )

    header = struct.pack(
        "<IiiHHIIiiII",
        40,  # rozmiar nagłówka BITMAPINFOHEADER
        width,
        height * 2,  # wysokość obejmuje obraz koloru i maskę AND
        1,  # liczba płaszczyzn
        32,  # bity na piksel
        0,  # BI_RGB – bez kompresji
        len(pixels) + len(and_mask),
        0,  # rozdzielczość pozioma – nieużywana
        0,  # rozdzielczość pionowa – nieużywana
        0,  # paleta – brak
        0,
    )
    return header + pixels + and_mask


def write_ico(path: Path, images: list[Image.Image]) -> None:
    """Zapisuje plik ICO: rozmiary poniżej 256 px jako BMP, 256 px jako PNG.

    Taki układ (jak w ikonach systemu Windows) zapewnia zgodność z Eksploratorem,
    skrótami, zasobami pliku EXE i programami instalacyjnymi.
    """
    entries = [png_bytes(img) if img.width >= 256 else ico_bmp_entry(img) for img in images]
    offset = 6 + 16 * len(entries)
    directory = b""
    for image, data in zip(images, entries, strict=True):
        dimension = image.width if image.width < 256 else 0  # 0 oznacza 256 px
        directory += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    header = struct.pack("<HHH", 0, 1, len(entries))  # zarezerwowane, typ 1 = ikona, liczba
    path.write_bytes(header + directory + b"".join(entries))


def main() -> int:
    parser = argparse.ArgumentParser(description="Generuje ikony aplikacji z grafiki PNG.")
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help="grafika źródłowa PNG (domyślnie: assets/IKONA.png)",
    )
    args = parser.parse_args()

    if not args.source.is_file():
        print(f"Nie znaleziono grafiki źródłowej: {args.source}", file=sys.stderr)
        return 1

    source = load_source(args.source)
    if source.width < max(APP_ICON_PNG_SIZES):
        print(f"Uwaga: grafika ma tylko {source.width} px – największe ikony będą rozmyte.")

    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Źródło: {args.source} ({source.width}x{source.height} px)")
    for size in APP_ICON_PNG_SIZES:
        path = app_icon_png_path(size)
        path.write_bytes(png_bytes(resized(source, size)))
        print(f"  {path.relative_to(PROJECT_ROOT)}")

    write_ico(APP_ICON_ICO, [resized(source, size) for size in APP_ICON_ICO_SIZES])
    sizes = ", ".join(str(size) for size in APP_ICON_ICO_SIZES)
    print(f"  {APP_ICON_ICO.relative_to(PROJECT_ROOT)} (rozmiary: {sizes} px)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
