"""Pochodzenie i licencje zasobów: ikony Lucide (ISC) i czcionki przykładowego PDF (SIL OFL)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "src" / "audyt_stron" / "resources" / "icons"
SVG_FILES = sorted([*(ICONS / "ui").glob("*.svg"), *(ICONS / "qss").glob("*.svg")])


def test_there_are_38_interface_icons() -> None:
    assert len(SVG_FILES) == 38


@pytest.mark.parametrize("path", SVG_FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_icon_names_its_lucide_source_and_is_listed(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pattern = r'<!-- Lucide icon "([a-z0-9-]+)", lucide-static v1\.95\.0, ISC licence'
    match = re.search(pattern, text)
    assert match, "plik nie wskazuje ikony Lucide i wersji pakietu"
    provenance = (ICONS / "PROVENANCE.md").read_text(encoding="utf-8")
    assert f"| `{path.parent.name}/{path.name}` | `{match.group(1)}` |" in provenance
    assert "<svg " in text and 'viewBox="' in text
    assert "<script" not in text and "href=" not in text  # ikona to czysta grafika


def test_icons_render_and_keep_current_color(qapp: QApplication) -> None:
    for path in SVG_FILES:
        source = path.read_text(encoding="utf-8")
        if path.parent.name == "ui":
            assert source.count("currentColor") == 1, path.name  # kolor podstawia aplikacja
        svg = source.replace("currentColor", "#ffffff")
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        assert renderer.isValid(), path.name
        image = QImage(48, 48, QImage.Format.Format_ARGB32)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        assert any(image.pixelColor(x, y).alpha() > 0 for x in range(48) for y in range(48)), (
            path.name
        )


def test_licence_text_of_the_icon_set_is_kept() -> None:
    licence = (ICONS / "LICENSE-LUCIDE.txt").read_text(encoding="utf-8")
    assert licence.startswith("ISC License")
    assert "Lucide Icons and Contributors" in licence
    assert "Cole Bemis" in licence and "The MIT License (MIT)" in licence  # część ikon z Feather


def test_example_pdf_embeds_only_open_licensed_fonts() -> None:
    data = (ROOT / "examples" / "demo-report.pdf").read_bytes()
    names = {m.decode("ascii") for m in re.findall(rb"/BaseFont\s*/([A-Za-z0-9+_-]+)", data)}
    assert names, "nie znaleziono czcionek w PDF"
    for name in names:
        assert re.sub(r"^[A-Z]{6}\+", "", name).startswith(("NotoSans", "NotoSansMono")), name
    forbidden = (b"Segoe", b"Arial", b"Consolas", b"Cascadia", b"Times", b"Calibri")
    assert not any(token in data for token in forbidden)
