"""Ikony: ikona programu (PNG/ICO) oraz wektorowe ikony interfejsu (SVG).

Ikony interfejsu są plikami SVG z obrysem ``currentColor`` – kolor podstawiany jest przy
rysowaniu, więc jedna ikona służy we wszystkich stanach (zwykły, najechanie, aktywny, wyłączony).
"""

from __future__ import annotations

import logging
from functools import cache

from PySide6.QtCore import QByteArray, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from audyt_stron.paths import APP_ICON_PNG_SIZES, UI_ICONS_DIR, app_icon_png_path

log = logging.getLogger(__name__)


def load_app_icon() -> QIcon:
    """Składa ikonę aplikacji z plików PNG w wielu rozmiarach.

    Qt dobiera rozmiar do miejsca użycia (pasek tytułu, pasek zadań, Alt+Tab) i skali
    ekranu, dzięki czemu ikona jest ostra również na monitorach o wysokiej rozdzielczości.
    """
    icon = QIcon()
    for size in APP_ICON_PNG_SIZES:
        path = app_icon_png_path(size)
        if path.is_file():
            icon.addFile(str(path), QSize(size, size))
    if icon.isNull():
        log.warning("Brak plików ikony aplikacji – uruchom scripts/build_icons.py.")
    return icon


@cache
def svg_source(name: str) -> str:
    """Kod SVG ikony interfejsu o podanej nazwie (plik ``resources/icons/ui/<name>.svg``)."""
    return (UI_ICONS_DIR / f"{name}.svg").read_text(encoding="utf-8")


def _colored_svg(name: str, color: QColor) -> QByteArray:
    return QByteArray(svg_source(name).replace("currentColor", color.name()).encode())


def _render_pixmap(name: str, size: int, color: QColor, scale: float) -> QPixmap:
    pixels = max(1, round(size * scale))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setOpacity(color.alphaF())
    QSvgRenderer(_colored_svg(name, color)).render(painter, QRectF(0, 0, pixels, pixels))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def _screen_scales() -> list[float]:
    scales = {1.0, 2.0}
    scales.update(screen.devicePixelRatio() for screen in QGuiApplication.screens())
    return sorted(scales)


def svg_icon(
    name: str,
    size: int,
    color: str | QColor,
    *,
    disabled: str | QColor | None = None,
    checked: str | QColor | None = None,
    checked_name: str | None = None,
) -> QIcon:
    """Ikona SVG jako QIcon dla standardowych przycisków.

    ``checked``/``checked_name`` ustawiają kolor i (opcjonalnie) inną ikonę dla stanu
    zaznaczenia, np. „+” → „✓”. Ikona zawiera obrazy dla skal wszystkich podłączonych ekranów
    (np. 125% i 150%), więc jest ostra na każdym monitorze. Celowo nie używa własnego
    QIconEngine – w PySide6 6.11 zwolnienie takiego silnika kończy się awarią procesu.
    """
    variants = [(name, QIcon.Mode.Normal, QIcon.State.Off, QColor(color))]
    if disabled is not None:
        variants.append((name, QIcon.Mode.Disabled, QIcon.State.Off, QColor(disabled)))
    if checked is not None or checked_name is not None:
        checked_color = QColor(checked if checked is not None else color)
        variants.append((checked_name or name, QIcon.Mode.Normal, QIcon.State.On, checked_color))
    icon = QIcon()
    for scale in _screen_scales():
        for icon_name, mode, state, variant_color in variants:
            icon.addPixmap(_render_pixmap(icon_name, size, variant_color, scale), mode, state)
    return icon


class SvgIconPainter:
    """Rysuje ikonę SVG wektorowo (ostro przy każdym DPI) w dowolnym kolorze.

    Przeznaczony dla widżetów rysowanych ręcznie. Kolory są zaokrąglane, więc płynne
    animacje koloru korzystają z kilku zbuforowanych rendererów zamiast tworzyć nowe.
    """

    def __init__(self, name: str, owner: QObject) -> None:
        self.name = name
        self._owner = owner
        self._renderers: dict[str, QSvgRenderer] = {}

    def paint(self, painter: QPainter, rect: QRectF, color: QColor) -> None:
        channels = (color.red(), color.green(), color.blue())
        opaque = QColor(*(min(255, round(channel / 8) * 8) for channel in channels))
        key = opaque.name()
        renderer = self._renderers.get(key)
        if renderer is None:
            renderer = QSvgRenderer(_colored_svg(self.name, opaque), self._owner)
            self._renderers[key] = renderer
        painter.save()
        painter.setOpacity(painter.opacity() * color.alphaF())
        renderer.render(painter, rect)
        painter.restore()
