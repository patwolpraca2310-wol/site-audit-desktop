"""Wersja 2.8.0: zamykanie programu nie może zgłaszać wyjątków z animacji i powiadomień.

W gotowym EXE zamknięcie okna z fokusem w edytorze kodu HTML (i z widocznym powiadomieniem)
kończyło się czasem wyjątkiem „Internal C++ object already deleted” – globalny handler
pokazywał wtedy modalne okno błędu, a zamykanie trwało nawet kilkadziesiąt sekund. Animacja
poświaty pola i układ powiadomień pomijają już usunięte obiekty Qt.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from audyt_stron.ui.widgets.inputs import CodeEditor, FocusGlow, GlowLineEdit
from audyt_stron.ui.widgets.toast import ToastHost


class GlowHost(QWidget):
    paints_glows = True  # kontener rysujący poświaty (jak karty i widoki aplikacji)


def test_focus_glow_ignores_deleted_field(qapp: QApplication) -> None:
    host = GlowHost()
    layout = QVBoxLayout(host)
    for field in (CodeEditor(), GlowLineEdit()):
        layout.addWidget(field)
        glows = field.findChildren(FocusGlow)
        assert len(glows) == 1
        glow = glows[0]
        glow.eventFilter(field, QFocusEvent(QEvent.Type.FocusIn))  # animacja poświaty
        shiboken6.delete(field)
        assert not shiboken6.isValid(field)
        # Sygnał animacji po usunięciu pola (np. FocusOut w trakcie niszczenia okna).
        FocusGlow._on_changed(glow, 0.5)
    shiboken6.delete(host)
    qapp.processEvents()


def test_toast_host_ignores_deleted_area(qapp: QApplication) -> None:
    area = QWidget()
    area.resize(800, 600)
    host = ToastHost(area)
    host.show_message("Kod strony trafił do edytora.", "success")
    qapp.processEvents()
    shiboken6.delete(area)  # okno zamknięte, a powiadomienie jeszcze znika
    ToastHost._reposition(host)
    qapp.processEvents()
