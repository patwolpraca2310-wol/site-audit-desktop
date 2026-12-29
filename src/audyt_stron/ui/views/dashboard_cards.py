"""Karty Dashboardu: „Nowy audyt”, ostatni wynik, statystyki, ostatnie audyty, szybkie akcje."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from audyt_stron.core.models import AuditKind, AuditSummary
from audyt_stron.core.scoring import score_level
from audyt_stron.core.stats import AuditStats
from audyt_stron.ui.formatting import (
    count_pl,
    display_target,
    format_full_datetime,
    format_number,
    format_relative_datetime,
    plural_pl,
)
from audyt_stron.ui.icons import SvgIconPainter
from audyt_stron.ui.theme import repolish
from audyt_stron.ui.theme.fonts import make_font
from audyt_stron.ui.theme.painting import blend, qcolor, rounded_path
from audyt_stron.ui.theme.tokens import Colors, FontSize, Spacing
from audyt_stron.ui.widgets.buttons import Button
from audyt_stron.ui.widgets.effects import GlowSpec, track_glow_geometry
from audyt_stron.ui.widgets.interactive import InteractiveSurface
from audyt_stron.ui.widgets.labels import make_label, set_spaced_font
from audyt_stron.ui.widgets.score import MetricBar, ScoreRing, paint_score_pill
from audyt_stron.ui.widgets.surfaces import Card, HeroCard, IconBadge, SectionHeader

_LEFT_CENTER = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def _critical_text(count: int) -> str:
    if not count:
        return "brak krytycznych"
    return f"w tym {count} {plural_pl(count, 'krytyczny', 'krytyczne', 'krytycznych')}"


# --- Moduł „Nowy audyt” -----------------------------------------------------------------


class ActionCard(InteractiveSurface):
    """Duża klikalna karta wyboru analizy (URL / HTML) w module „Nowy audyt”."""

    BADGE = 46.0
    RADIUS = 16.0
    PADDING = 20

    def __init__(
        self,
        icon: str,
        title: str,
        description: str,
        *,
        gradient: tuple[str, str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon = SvgIconPainter(icon, self)
        self._arrow = SvgIconPainter("arrow-right", self)
        self._gradient = gradient
        # Karta rośnie razem z modułem (np. obok wyższej karty „Ostatni wynik”) jak duży kafel.
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(158)
        layout = QVBoxLayout(self)
        top = self.PADDING + int(self.BADGE) + 16
        layout.setContentsMargins(self.PADDING, top, self.PADDING, self.PADDING)
        layout.setSpacing(4)
        layout.addStretch(1)  # tytuł i opis przy dolnej krawędzi, ikona u góry
        for label in (
            make_label(title, "action-title"),
            make_label(description, "action-text", wrap=True),
        ):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label)
        track_glow_geometry(self, spread=22.0)

    def glow_spec(self) -> GlowSpec:
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        return GlowSpec(rect, self.RADIUS, QColor(Colors.ACCENT_VIOLET), 0.8 * self.hover, 20.0)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(rect, self.RADIUS)
        hover = self.hover
        painter.fillPath(path, qcolor("#FFFFFF", 0.035 + 0.03 * hover))
        if self.isDown():
            painter.fillPath(path, qcolor("#000000", 0.12))
        edge = QLinearGradient(rect.topLeft(), rect.bottomRight())
        edge.setColorAt(0.0, blend(qcolor("#FFFFFF", 0.11), qcolor(Colors.ACCENT_SOFT, 0.6), hover))
        edge.setColorAt(1.0, blend(qcolor("#FFFFFF", 0.04), qcolor(Colors.ACCENT_BLUE, 0.3), hover))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(edge), 1.0))
        painter.drawPath(path)

        badge = QRectF(self.PADDING, self.PADDING, self.BADGE, self.BADGE)
        badge_fill = QLinearGradient(badge.topLeft(), badge.bottomRight())
        badge_fill.setColorAt(0.0, QColor(self._gradient[0]))
        badge_fill.setColorAt(1.0, QColor(self._gradient[1]))
        badge_path = rounded_path(badge, 13.0)
        painter.fillPath(badge_path, badge_fill)
        painter.setPen(QPen(qcolor("#FFFFFF", 0.2), 1.0))
        painter.drawPath(badge_path)
        self._icon.paint(painter, badge.adjusted(12.0, 12.0, -12.0, -12.0), QColor("#FFFFFF"))

        arrow_y = self.PADDING + (self.BADGE - 20.0) / 2
        arrow = QRectF(rect.right() - self.PADDING - 20.0 + 4.0 * hover, arrow_y, 20.0, 20.0)
        self._arrow.paint(
            painter, arrow, blend(QColor(Colors.TEXT_MUTED), QColor("#FFFFFF"), hover)
        )
        self.paint_focus_ring(painter, rect, self.RADIUS)


class HeroModule(HeroCard):
    """Największy moduł Dashboardu: szybki start nowego audytu adresu URL albo kodu HTML."""

    analysis_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=30, spacing=0)
        eyebrow = make_label("SZYBKI START", "eyebrow")
        set_spaced_font(eyebrow, 12, 1.6)
        self.body.addWidget(eyebrow)
        self.body.addSpacing(10)
        self.body.addWidget(make_label("Rozpocznij nowy audyt", "hero-title", wrap=True))
        self.body.addSpacing(6)
        self.body.addWidget(
            make_label(
                "Sprawdź SEO, wydajność, dostępność i bezpieczeństwo strony. "
                "Wybierz, co chcesz przeanalizować:",
                "hero-text",
                wrap=True,
            )
        )
        self.body.addSpacing(22)
        self.url_card = ActionCard(
            "globe",
            "Analiza URL",
            "Podaj adres strony – program pobierze ją i sprawdzi najważniejsze obszary.",
            gradient=(Colors.ACCENT_VIOLET, Colors.ACCENT_BLUE),
        )
        self.url_card.setToolTip("Audyt strony internetowej na podstawie adresu URL")
        self.html_card = ActionCard(
            "code",
            "Analiza HTML",
            "Wklej kod HTML lub wczytaj plik z dysku – np. przed publikacją strony.",
            gradient=(Colors.ACCENT_BLUE, "#2F9FB8"),
        )
        self.html_card.setToolTip("Audyt kodu HTML wklejonego ze schowka lub wczytanego z pliku")
        self.url_card.clicked.connect(lambda _checked=False: self.analysis_requested.emit("url"))
        self.html_card.clicked.connect(lambda _checked=False: self.analysis_requested.emit("html"))
        self._cards = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._cards.setSpacing(16)
        self._cards.addWidget(self.url_card)
        self._cards.addWidget(self.html_card)
        self.body.addLayout(self._cards, 1)

    def set_compact(self, compact: bool) -> None:
        """W wąskim oknie karty analiz układają się jedna pod drugą."""
        direction = (
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self._cards.setDirection(direction)


# --- Ostatni wynik ------------------------------------------------------------------------


class LastResultCard(Card):
    """Wynik ostatniego audytu: pierścień wyniku, ocena, problemy i wyniki obszarów."""

    details_requested = Signal(str)

    def __init__(
        self, audit: AuditSummary | None, now: datetime, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        details = Button(
            "Szczegóły",
            variant="ghost",
            icon="arrow-right",
            icon_on_right=True,
            tooltip="Pokaż ten audyt w historii",
        )
        subtitle = display_target(audit) if audit else "Brak audytów"
        self.body.addWidget(SectionHeader("Ostatni wynik", subtitle, action=details))
        if audit is None:
            details.setEnabled(False)
            self.body.addWidget(
                make_label("Wyniki pojawią się tutaj po pierwszym audycie.", "secondary", wrap=True)
            )
            self.body.addStretch(1)
            return
        details.clicked.connect(lambda _checked=False: self.details_requested.emit(audit.audit_id))

        row = QHBoxLayout()
        row.setSpacing(18)
        self.ring = ScoreRing()
        self.ring.set_score(audit.score)
        row.addWidget(self.ring)
        info = QVBoxLayout()
        info.setSpacing(8)
        info.addStretch(1)
        level = score_level(audit.score)
        grade = make_label(level.label, "grade")
        grade.setProperty("level", level.name.lower())
        badges = QHBoxLayout()
        badges.setSpacing(8)
        badges.addWidget(grade)
        badges.addWidget(make_label(audit.kind.label, "kind"))
        badges.addStretch(1)
        info.addLayout(badges)
        info.addWidget(make_label(format_relative_datetime(audit.finished_at, now), "secondary"))
        issues = count_pl(audit.issues, "problem", "problemy", "problemów")
        info.addWidget(
            make_label(f"{issues}, {_critical_text(audit.critical_issues)}", "secondary", wrap=True)
        )
        info.addStretch(1)
        row.addLayout(info, 1)
        self.body.addLayout(row)
        self.body.addSpacing(4)
        for category_score in audit.category_scores:
            self.body.addWidget(MetricBar(category_score.category.label, category_score.score))
        self.body.addStretch(1)


# --- Statystyki ---------------------------------------------------------------------------


class StatCard(Card):
    """Kafelek statystyki: nazwa, ikona, duża wartość i podpis (opcjonalnie zabarwiony)."""

    def __init__(self, label: str, icon: str, tone: str, parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=20, spacing=4)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(make_label(label, "stat-label", wrap=True), 1, Qt.AlignmentFlag.AlignTop)
        top.addWidget(
            IconBadge(icon, tone=tone, size=38, icon_size=18), 0, Qt.AlignmentFlag.AlignTop
        )
        self.body.addLayout(top)
        self.body.addSpacing(6)
        self.value_label = make_label("", "stat-value")
        self.caption_label = make_label("", "caption", wrap=True)
        self.body.addWidget(self.value_label)
        self.body.addWidget(self.caption_label)
        self.body.addStretch(1)

    def set_value(self, value: str, caption: str, *, tone: str | None = None) -> None:
        self.value_label.setText(value)
        self.caption_label.setText(caption)
        self.caption_label.setProperty("tone", tone or "")
        repolish(self.caption_label)


class StatsGrid(QWidget):
    """Cztery kafelki statystyk w 4 albo 2 kolumnach, zależnie od szerokości okna."""

    def __init__(self, stats: AuditStats, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(Spacing.GAP)

        total = StatCard("Wszystkie audyty", "bar-chart", "accent")
        total.set_value(format_number(stats.total), "zapisanych w historii")
        average = StatCard("Średni wynik", "gauge", "info")
        if stats.average_score is None:
            average.set_value("–", "brak danych")
        else:
            suffix = f'<span style="font-size:16px; color:{Colors.TEXT_MUTED};"> / 100</span>'
            level = score_level(stats.average_score).label.lower()
            average.set_value(f"{stats.average_score}{suffix}", f"Poziom: {level}")
        issues = StatCard("Wykryte problemy", "alert-triangle", "warning")
        issues.set_value(
            format_number(stats.issues),
            _critical_text(stats.critical_issues),
            tone="warning" if stats.critical_issues else None,
        )
        week = StatCard("Ostatnie 7 dni", "calendar", "success")
        change = stats.weekly_change
        if change > 0:
            week.set_value(
                str(stats.last_week), f"+{change} względem poprzedniego tygodnia", tone="positive"
            )
        elif change < 0:
            week.set_value(
                str(stats.last_week), f"−{-change} względem poprzedniego tygodnia", tone="negative"
            )
        else:
            week.set_value(str(stats.last_week), "tyle samo co tydzień wcześniej")
        self.cards = (total, average, issues, week)
        self.columns = 0
        self.set_columns(4)

    def set_columns(self, columns: int) -> None:
        if columns == self.columns:
            return
        for card in self.cards:
            self._grid.removeWidget(card)
        for column in range(len(self.cards)):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        for index, card in enumerate(self.cards):
            self._grid.addWidget(card, index // columns, index % columns)
        self.columns = columns


# --- Ostatnie audyty ----------------------------------------------------------------------


class AuditRow(InteractiveSurface):
    """Wiersz listy ostatnich audytów: rodzaj, cel, data, liczba problemów i wynik."""

    HEIGHT = 60

    def __init__(self, audit: AuditSummary, now: datetime, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.audit = audit
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._title = display_target(audit)
        self._meta = f"{audit.kind.label} · {format_relative_datetime(audit.finished_at, now)}"
        self._issues = count_pl(audit.issues, "problem", "problemy", "problemów")
        icon = "globe" if audit.kind is AuditKind.URL else "code"
        self._icon = SvgIconPainter(icon, self)
        self._chevron = SvgIconPainter("chevron-right", self)
        self._title_font = make_font(FontSize.BODY, QFont.Weight.Medium)
        self._meta_font = make_font(FontSize.CAPTION)
        self._issues_font = make_font(FontSize.SMALL)
        self._pill_font = make_font(FontSize.SMALL, QFont.Weight.DemiBold)
        level = score_level(audit.score).label.lower()
        self.setToolTip(
            f"{audit.target}\n"
            f"Wynik: {audit.score}/100 ({level}) · {self._issues}\n"
            f"{format_full_datetime(audit.finished_at)} – kliknij, aby otworzyć w historii"
        )

    def sizeHint(self) -> QSize:
        return QSize(520, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(240, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(rect, 12.0)
        hover = self.hover
        if hover > 0.0:
            painter.fillPath(path, qcolor("#FFFFFF", 0.045 * hover))
        if self.isDown():
            painter.fillPath(path, qcolor("#000000", 0.1))
        height = rect.height()

        badge = QRectF(10.0, (height - 38.0) / 2, 38.0, 38.0)
        badge_path = rounded_path(badge, 11.0)
        painter.fillPath(badge_path, QColor(Colors.SURFACE_RAISED))
        painter.setPen(QPen(qcolor("#FFFFFF", 0.06), 1.0))
        painter.drawPath(badge_path)
        self._icon.paint(
            painter, badge.adjusted(10.0, 10.0, -10.0, -10.0), QColor(Colors.ACCENT_SOFT)
        )

        right = rect.right() - 12.0
        chevron = QRectF(right - 16.0 + 3.0 * hover, (height - 16.0) / 2, 16.0, 16.0)
        self._chevron.paint(
            painter, chevron, blend(QColor(Colors.TEXT_MUTED), QColor(Colors.TEXT), hover)
        )
        pill = QRectF(chevron.left() - 3.0 * hover - 14.0 - 46.0, (height - 26.0) / 2, 46.0, 26.0)
        paint_score_pill(painter, pill, self.audit.score, self._pill_font)
        right = pill.left() - 16.0
        if rect.width() >= 460:
            issues_rect = QRectF(right - 120.0, 0.0, 120.0, height)
            painter.setFont(self._issues_font)
            painter.setPen(QColor(Colors.TEXT_SECONDARY))
            painter.drawText(
                issues_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                self._issues,
            )
            right = issues_rect.left() - 12.0

        text_left = badge.right() + 14.0
        text_width = max(0.0, right - text_left)
        painter.setFont(self._title_font)
        painter.setPen(QColor(Colors.TEXT))
        title = painter.fontMetrics().elidedText(
            self._title, Qt.TextElideMode.ElideMiddle, int(text_width)
        )
        painter.drawText(
            QRectF(text_left, height / 2 - 21.0, text_width, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
            title,
        )
        painter.setFont(self._meta_font)
        painter.setPen(QColor(Colors.TEXT_MUTED))
        painter.drawText(
            QRectF(text_left, height / 2 + 2.0, text_width, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            self._meta,
        )
        self.paint_focus_ring(painter, rect, 12.0)


class RecentAuditsCard(Card):
    """Lista najnowszych audytów; wiersz otwiera audyt w historii."""

    audit_selected = Signal(str)
    show_all_requested = Signal()

    def __init__(
        self, audits: Sequence[AuditSummary], now: datetime, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent, spacing=2)
        show_all = Button(
            "Zobacz wszystkie",
            variant="ghost",
            icon="arrow-right",
            icon_on_right=True,
            tooltip="Przejdź do pełnej historii audytów (Ctrl+3)",
        )
        show_all.clicked.connect(lambda _checked=False: self.show_all_requested.emit())
        self.body.addWidget(
            SectionHeader(
                "Ostatnie audyty", "Kliknij audyt, aby zobaczyć go w historii", action=show_all
            )
        )
        self.body.addSpacing(10)
        self.rows: list[AuditRow] = []
        for audit in audits:
            row = AuditRow(audit, now)
            row.clicked.connect(
                lambda _checked=False, audit_id=audit.audit_id: self.audit_selected.emit(audit_id)
            )
            self.body.addWidget(row)
            self.rows.append(row)
        if not audits:
            self.body.addWidget(make_label("Nie wykonano jeszcze żadnego audytu.", "secondary"))
        self.body.addStretch(1)


# --- Szybkie akcje ------------------------------------------------------------------------


class ActionTile(InteractiveSurface):
    """Duży przycisk szybkiej akcji: ikona, nazwa i strzałka."""

    HEIGHT = 54

    def __init__(self, icon: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._icon = SvgIconPainter(icon, self)
        self._chevron = SvgIconPainter("chevron-right", self)
        self._font = make_font(FontSize.BODY, QFont.Weight.Medium)

    def sizeHint(self) -> QSize:
        return QSize(260, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(180, self.HEIGHT)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded_path(rect, 12.0)
        enabled, hover = self.isEnabled(), self.hover
        background = blend(QColor("#171B26"), QColor("#1D2233"), hover)
        painter.fillPath(path, background if enabled else QColor("#12151D"))
        if self.isDown():
            painter.fillPath(path, qcolor("#000000", 0.12))
        border = blend(qcolor("#FFFFFF", 0.07), qcolor(Colors.ACCENT_SOFT, 0.45), hover)
        painter.setPen(QPen(border, 1.0))
        painter.drawPath(path)

        badge = QRectF(10.0, (rect.height() - 34.0) / 2, 34.0, 34.0)
        badge_alpha = 0.16 + 0.1 * hover if enabled else 0.06
        painter.fillPath(rounded_path(badge, 10.0), qcolor(Colors.ACCENT_VIOLET, badge_alpha))
        ink = QColor(Colors.ACCENT_SOFT if enabled else Colors.TEXT_DISABLED)
        self._icon.paint(painter, badge.adjusted(8.0, 8.0, -8.0, -8.0), ink)

        if enabled:
            text_color = blend(QColor(Colors.TEXT_SECONDARY), QColor(Colors.TEXT), hover)
        else:
            text_color = QColor(Colors.TEXT_DISABLED)
        painter.setFont(self._font)
        painter.setPen(text_color)
        text_left = badge.right() + 12.0
        text_rect = QRectF(text_left, 0.0, rect.width() - text_left - 40.0, rect.height())
        text = painter.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(text_rect, _LEFT_CENTER, text)
        chevron = QRectF(rect.right() - 28.0 + 3.0 * hover, (rect.height() - 16.0) / 2, 16.0, 16.0)
        chevron_color = blend(QColor(Colors.TEXT_MUTED), QColor(Colors.TEXT_SECONDARY), hover)
        self._chevron.paint(painter, chevron, chevron_color if enabled else ink)
        self.paint_focus_ring(painter, rect, 12.0)


class QuickActionsCard(Card):
    """Najczęstsze czynności dostępne jednym kliknięciem."""

    action_triggered = Signal(str)

    ACTIONS = (
        ("repeat_last", "repeat", "Powtórz ostatni audyt"),
        ("paste_html", "clipboard", "Wklej HTML ze schowka"),
        ("compare", "compare", "Porównaj audyty"),
        ("open_data", "folder", "Otwórz folder danych"),
    )
    TOOLTIPS = {
        "repeat_last": "Otwiera formularz z adresem ostatnio sprawdzanej strony",
        "paste_html": "Otwiera analizę HTML z kodem skopiowanym do schowka",
        "compare": "Przechodzi do porównań wyników audytów (Ctrl+4)",
        "open_data": "Otwiera w Eksploratorze folder z ustawieniami i dziennikiem aplikacji",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, spacing=10)
        self.body.addWidget(
            SectionHeader("Szybkie akcje", "Najczęstsze czynności jednym kliknięciem")
        )
        self.body.addSpacing(4)
        self.tiles: dict[str, ActionTile] = {}
        for key, icon, text in self.ACTIONS:
            tile = ActionTile(icon, text)
            tile.setToolTip(self.TOOLTIPS[key])
            tile.clicked.connect(lambda _checked=False, key=key: self.action_triggered.emit(key))
            self.body.addWidget(tile)
            self.tiles[key] = tile
        self.body.addStretch(1)
