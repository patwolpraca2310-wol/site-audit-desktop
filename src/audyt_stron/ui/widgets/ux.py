"""Panele podsumowania Etapu 10 dla strony i całej witryny."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from audyt_stron.core.ux.models import PageUxAudit, SiteUxAudit
from audyt_stron.ui.widgets.labels import make_label
from audyt_stron.ui.widgets.results import InfoGrid, MiniStat, TileGrid, clear_layout
from audyt_stron.ui.widgets.surfaces import SectionHeader


class PageUxPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(10)

    def set_result(self, result: PageUxAudit | None) -> None:
        clear_layout(self.column)
        if result is None:
            self.column.addWidget(
                make_label("Moduł UX i konwersji nie był uruchomiony.", "secondary")
            )
            return
        ux = result.ux_facts
        conversion = result.conversion_facts
        self.column.addWidget(
            InfoGrid(
                [
                    ("CTA", str(len(conversion.ctas))),
                    ("Formularze", str(len(conversion.forms))),
                    (
                        "Telefon / tel",
                        f"{len(conversion.phone_numbers)} / {len(conversion.tel_links)}",
                    ),
                    (
                        "E-mail / mailto",
                        f"{len(conversion.emails)} / {len(conversion.mailto_links)}",
                    ),
                    ("Pozycje menu", str(ux.nav_items)),
                    ("Linki stopki", str(ux.footer_links)),
                    ("Sygnały zaufania", ", ".join(ux.trust_signals) or "nie wykryto"),
                    ("Typ strony", ux.page_type),
                ],
                columns=4,
            )
        )
        categories: dict[str, int] = {}
        for finding in result.findings:
            categories[finding.category.label] = categories.get(finding.category.label, 0) + 1
        if categories:
            self.column.addWidget(
                SectionHeader("Obszary analizy", "Automatyczne wyniki i heurystyki")
            )
            self.column.addWidget(
                make_label(
                    " · ".join(f"{name}: {count}" for name, count in sorted(categories.items())),
                    "secondary",
                    wrap=True,
                )
            )
        self.column.addWidget(
            SectionHeader(
                "Wymaga ręcznej weryfikacji",
                "Wyniki jakościowe nie są przedstawiane jako automatyczne błędy",
            )
        )
        self.column.addWidget(
            make_label(
                " · ".join(item.title for item in result.manual_review), "secondary", wrap=True
            )
        )
        if result.browser is not None:
            browser = result.browser
            text = "Geometria renderowanego DOM"
            if browser.error:
                text += f": pomiar niedostępny ({browser.error})"
            else:
                text += (
                    f": viewport mobile {browser.viewport[0]}×{browser.viewport[1]}, "
                    f"overflow {browser.horizontal_overflow:.0f} px, "
                    f"overlay {browser.overlay_ratio:.0%}"
                )
            self.column.addWidget(make_label(text, "caption", wrap=True))


class SiteUxPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.stats = {
            "pages_without_cta": MiniStat("Strony bez CTA"),
            "pages_without_contact": MiniStat("Strony bez kontaktu"),
            "pages_with_forms": MiniStat("Strony z formularzem"),
            "pages_with_navigation_issues": MiniStat("Problemy nawigacji"),
            "pages_with_mobile_issues": MiniStat("Problemy mobile UX"),
            "measured_pages": MiniStat("Pomiar geometrii"),
        }
        self.grid = TileGrid(list(self.stats.values()))
        layout.addWidget(self.grid)
        self.note = make_label("", "secondary", wrap=True)
        layout.addWidget(self.note)
        layout.addWidget(
            SectionHeader(
                "Manual review", "Osobna lista ocen, których nie da się wiarygodnie zautomatyzować"
            )
        )
        self.manual = make_label("", "secondary", wrap=True)
        layout.addWidget(self.manual)

    def set_summary(self, summary: SiteUxAudit | None) -> None:
        for key, stat in self.stats.items():
            stat.set_value(str(getattr(summary, key, 0) if summary else 0))
        if summary is None:
            self.note.setText("Moduł UX i konwersji nie był uruchomiony.")
            self.manual.setText("")
            return
        notes = [f"Przeanalizowane strony: {summary.analysed}."]
        if summary.selection_note:
            notes.append(summary.selection_note)
        if summary.tool_error:
            notes.append(f"Pomiar renderowanego DOM: {summary.tool_error}")
        self.note.setText(" ".join(notes))
        self.manual.setText(" · ".join(item.title for item in summary.manual_review))

    def set_columns(self, columns: int) -> None:
        self.grid.set_columns(columns)
