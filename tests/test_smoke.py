"""Testy dymne szkieletu aplikacji: metadane, ikony i główne okno."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from audyt_stron import __version__
from audyt_stron.paths import (
    APP_ICON_ICO,
    APP_ICON_ICO_SIZES,
    APP_ICON_PNG_SIZES,
    app_icon_png_path,
)
from audyt_stron.ui.main_window import GEOMETRY_SETTINGS_KEY, MainWindow
from audyt_stron.ui.views import VIEWS_BY_KEY

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def test_version_has_three_parts() -> None:
    assert len(__version__.split(".")) == 3


def test_png_icons_exist_for_all_sizes() -> None:
    missing = [size for size in APP_ICON_PNG_SIZES if not app_icon_png_path(size).is_file()]
    assert missing == []


def test_ico_contains_all_sizes_in_valid_format() -> None:
    data = APP_ICON_ICO.read_bytes()
    reserved, icon_type, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, icon_type) == (0, 1)

    sizes = []
    for index in range(count):
        width, height, _, _, _, bits, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * index
        )
        size = width or 256
        assert width == height and bits == 32
        image = data[offset : offset + length]
        if size == 256:
            assert image.startswith(PNG_SIGNATURE)
        else:
            header_size, bmp_width, bmp_height = struct.unpack_from("<Iii", image, 0)
            assert (header_size, bmp_width, bmp_height) == (40, size, size * 2)
        sizes.append(size)
    assert tuple(sizes) == APP_ICON_ICO_SIZES


def test_application_has_window_icon(qapp: QApplication) -> None:
    available = {size.width() for size in qapp.windowIcon().availableSizes()}
    assert set(APP_ICON_PNG_SIZES) <= available


@pytest.mark.usefixtures("qapp")
def test_main_window_saves_geometry_on_close(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings)
    assert window.windowTitle() == VIEWS_BY_KEY["dashboard"].title
    assert not window.windowIcon().isNull()

    window.show()
    window.close()

    reloaded = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    assert reloaded.contains(GEOMETRY_SETTINGS_KEY)
