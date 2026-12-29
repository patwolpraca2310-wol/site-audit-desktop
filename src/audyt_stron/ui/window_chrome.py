"""Kolory paska tytułu Windows 11 dopasowane do motywu aplikacji."""

from __future__ import annotations

import ctypes
import logging
import sys

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

log = logging.getLogger(__name__)

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_BORDER_COLOR = 34
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36


def _colorref(value: str) -> int:
    color = QColor(value)
    return color.red() | (color.green() << 8) | (color.blue() << 16)


def apply_title_bar_colors(window: QWidget, *, caption: str, text: str, border: str) -> None:
    """Ciemny pasek tytułu w kolorach motywu (Windows 11; starsze systemy go pomijają)."""
    if sys.platform != "win32":
        return
    hwnd = ctypes.c_void_p(window.winId())
    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
    for attribute, value in (
        (_DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
        (_DWMWA_CAPTION_COLOR, _colorref(caption)),
        (_DWMWA_TEXT_COLOR, _colorref(text)),
        (_DWMWA_BORDER_COLOR, _colorref(border)),
    ):
        data = ctypes.c_uint32(value)
        result = set_attribute(
            hwnd, ctypes.c_uint32(attribute), ctypes.byref(data), ctypes.sizeof(data)
        )
        if result != 0:
            log.debug("DwmSetWindowAttribute(%s) zwróciło 0x%08X", attribute, result & 0xFFFFFFFF)
