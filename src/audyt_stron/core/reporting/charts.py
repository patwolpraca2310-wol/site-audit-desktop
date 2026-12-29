"""Etap 16: wykresy raportowe – specyfikacje danych i deterministyczny renderer SVG.

Jeden wykres = jedna specyfikacja (dane bez stylu) zamieniona na SVG. Ten sam tekst SVG jest
osadzany w HTML, drukowany do PDF przez Chromium i wyświetlany w aplikacji przez QtSvg, więc:

* kolory są atrybutami prezentacji w palecie ciemnego motywu aplikacji (QtSvg nie obsługuje
  zmiennych CSS), a klasy ``f-*``/``s-*``/``c-*`` pozwalają arkuszowi raportu przełączyć paletę
  (jasna wersja do druku) – reguły CSS mają pierwszeństwo przed atrybutami,
* brak danych nigdy nie jest rysowany jako zero: przerywany kontur i napis „brak danych”,
* kolor nie jest jedynym nośnikiem informacji – każda wartość ma etykietę tekstową, a stany
  porównania także znak (▲/▼) i liczbę,
* współrzędne są zaokrąglane, kolejność elementów stała – ten sam wejściowy dokument daje
  identyczny SVG.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass

FONT = "Segoe UI, Inter, Arial, sans-serif"
WIDTH = 720

#: Paleta ciemnego motywu (zgodna z ``ui/theme/tokens.py``) – domyślne atrybuty SVG.
PALETTE = {
    "text": "#E9ECF5",
    "muted": "#A3AAC0",
    "grid": "#2E364C",
    "track": "#1F2433",
    "good": "#3DBA8C",
    "info": "#57B6D9",
    "accent": "#6352D9",
    "navy": "#3A48B5",
    "blue": "#3E86D9",
    "warn": "#E3A64F",
    "bad": "#E46C6C",
    "neutral": "#6E7691",
    "none": "#474E65",
}
TONES = ("good", "info", "accent", "navy", "blue", "warn", "bad", "neutral", "none")


@dataclass(frozen=True)
class BarRow:
    label: str
    value: float | None  # None – brak danych (nie zero)
    display: str
    tone: str = "accent"
    note: str = ""


@dataclass(frozen=True)
class BarChartSpec:
    key: str
    title: str
    rows: tuple[BarRow, ...]
    maximum: float | None = None  # None – największa wartość wiersza
    omitted: int = 0
    empty_text: str = "Brak danych do wykresu"
    width: int = WIDTH  # węższe płótno dla wykresów w połowie szerokości strony


@dataclass(frozen=True)
class GaugeSpec:
    key: str
    title: str
    value: int | None
    label: str
    tone: str
    caption: str = ""


@dataclass(frozen=True)
class PairRow:
    label: str
    before: float | None
    after: float | None
    before_display: str
    after_display: str
    delta_display: str
    state: str  # "improved" | "worsened" | "unchanged" | "no_data"


@dataclass(frozen=True)
class PairChartSpec:
    key: str
    title: str
    rows: tuple[PairRow, ...]
    maximum: float = 100.0
    before_label: str = "BEFORE"
    after_label: str = "AFTER"


@dataclass(frozen=True)
class MetricMarker:
    short: str  # „M” albo „D”
    mode_label: str
    value: float
    display: str
    rating_label: str


@dataclass(frozen=True)
class MetricRow:
    label: str
    good: float
    poor: float
    markers: tuple[MetricMarker, ...]
    good_display: str = ""
    poor_display: str = ""


@dataclass(frozen=True)
class MetricChartSpec:
    key: str
    title: str
    rows: tuple[MetricRow, ...]
    empty_text: str = "Brak pomiarów Lighthouse"


@dataclass(frozen=True)
class StatusRow:
    label: str
    status: str  # "available" | "partial" | "no_data"
    status_label: str
    detail: str = ""


@dataclass(frozen=True)
class StatusChartSpec:
    key: str
    title: str
    rows: tuple[StatusRow, ...]


@dataclass(frozen=True)
class LinePoint:
    label: str
    value: float | None
    display: str
    current: bool = False


@dataclass(frozen=True)
class LineChartSpec:
    key: str
    title: str
    points: tuple[LinePoint, ...]
    maximum: float = 100.0


ChartSpec = BarChartSpec | GaugeSpec | PairChartSpec | MetricChartSpec | StatusChartSpec
AnyChartSpec = ChartSpec | LineChartSpec


# --- narzędzia ---------------------------------------------------------------------------------


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _n(value: float) -> str:
    """Stały format współrzędnych (determinizm i mniejszy plik)."""
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


def clip_label(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def _tone(tone: str) -> str:
    return tone if tone in PALETTE else "accent"


def _text(
    x: float,
    y: float,
    content: str,
    *,
    size: float = 13,
    cls: str = "c-text",
    color: str = "text",
    anchor: str = "start",
    weight: str = "400",
) -> str:
    return (
        f'<text x="{_n(x)}" y="{_n(y)}" font-family="{FONT}" font-size="{_n(size)}" '
        f'font-weight="{weight}" text-anchor="{anchor}" class="{cls}" '
        f'fill="{PALETTE[color]}">{_esc(content)}</text>'
    )


def _svg(
    spec_key: str,
    title: str,
    height: float,
    body: list[str],
    description: str,
    width: float = WIDTH,
) -> str:
    ident = "".join(char if char.isalnum() else "-" for char in spec_key.lower())
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(width)} {_n(height)}" '
        f'width="{_n(width)}" height="{_n(height)}" role="img" class="report-chart" '
        f'aria-labelledby="chart-{ident}-title chart-{ident}-desc">'
        f'<title id="chart-{ident}-title">{_esc(title)}</title>'
        f'<desc id="chart-{ident}-desc">{_esc(description)}</desc>' + "".join(body) + "</svg>"
    )


def describe(spec: AnyChartSpec) -> str:
    """Tekst alternatywny wykresu – te same dane, które widać na rysunku."""
    if isinstance(spec, GaugeSpec):
        if spec.value is None:
            return f"{spec.title}: brak danych."
        return f"{spec.title}: {spec.value}/100 ({spec.label})."
    if isinstance(spec, BarChartSpec):
        if not spec.rows:
            return f"{spec.title}: {spec.empty_text.lower()}."
        parts = [
            f"{row.label}: {row.display if row.value is not None else 'brak danych'}"
            for row in spec.rows
        ]
        suffix = f"; pominięto {spec.omitted}" if spec.omitted else ""
        return f"{spec.title}: " + "; ".join(parts) + suffix + "."
    if isinstance(spec, PairChartSpec):
        parts = [
            f"{row.label}: {row.before_display} → {row.after_display} ({row.delta_display})"
            for row in spec.rows
        ]
        return f"{spec.title}: " + "; ".join(parts) + "."
    if isinstance(spec, MetricChartSpec):
        if not spec.rows:
            return f"{spec.title}: {spec.empty_text.lower()}."
        parts = []
        for row in spec.rows:
            values = ", ".join(
                f"{marker.mode_label} {marker.display} ({marker.rating_label})"
                for marker in row.markers
            )
            parts.append(f"{row.label}: {values}")
        return f"{spec.title}: " + "; ".join(parts) + "."
    if isinstance(spec, StatusChartSpec):
        parts = [f"{row.label}: {row.status_label}" for row in spec.rows]
        return f"{spec.title}: " + "; ".join(parts) + "."
    parts = [f"{point.label}: {point.display}" for point in spec.points]
    return f"{spec.title}: " + "; ".join(parts) + "."


# --- renderery ----------------------------------------------------------------------------------


def _gauge(spec: GaugeSpec) -> str:
    size, width = 228.0, 260.0
    cx, cy, radius, stroke = width / 2, 104.0, 78.0, 16.0
    body = [
        f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(radius)}" fill="none" class="s-track" '
        f'stroke="{PALETTE["track"]}" stroke-width="{_n(stroke)}"/>'
    ]
    if spec.value is None:
        body.append(
            f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(radius)}" fill="none" class="s-none" '
            f'stroke="{PALETTE["none"]}" stroke-width="2" stroke-dasharray="6 6"/>'
        )
        body.append(_text(cx, cy + 4, "—", size=44, anchor="middle", weight="700"))
        body.append(
            _text(
                cx, cy + 34, "Brak danych", size=14, anchor="middle", cls="c-muted", color="muted"
            )
        )
    else:
        value = max(0, min(100, spec.value))
        tone = _tone(spec.tone)
        if value >= 100:
            body.append(
                f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(radius)}" fill="none" '
                f'class="s-{tone}" stroke="{PALETTE[tone]}" stroke-width="{_n(stroke)}"/>'
            )
        elif value > 0:
            angle = 2 * math.pi * value / 100
            end_x = cx + radius * math.sin(angle)
            end_y = cy - radius * math.cos(angle)
            large = 1 if value > 50 else 0
            body.append(
                f'<path d="M {_n(cx)} {_n(cy - radius)} A {_n(radius)} {_n(radius)} 0 {large} 1 '
                f'{_n(end_x)} {_n(end_y)}" fill="none" class="s-{tone}" stroke="{PALETTE[tone]}" '
                f'stroke-width="{_n(stroke)}" stroke-linecap="round"/>'
            )
        body.append(_text(cx, cy + 12, str(spec.value), size=46, anchor="middle", weight="700"))
        body.append(
            _text(cx, cy + 36, "/100", size=13, anchor="middle", cls="c-muted", color="muted")
        )
    label = spec.label if spec.value is not None else (spec.caption or "Wynik nie został wyliczony")
    body.append(_text(cx, 208, clip_label(label, 60), size=15, anchor="middle", weight="600"))
    return _svg(spec.key, spec.title, size, body, describe(spec), width)


def _bars(spec: BarChartSpec) -> str:
    canvas = float(spec.width)
    narrow = canvas < 600
    label_width = 130.0 if narrow else 210.0
    value_width = 78.0 if narrow else 120.0
    row_height, top = 32.0, 8.0
    bar_left = label_width
    bar_width = canvas - label_width - value_width
    if not spec.rows:
        body = [
            f'<rect x="1" y="1" width="{_n(canvas - 2)}" height="58" rx="10" fill="none" '
            f'class="s-none" stroke="{PALETTE["none"]}" stroke-dasharray="6 6"/>',
            _text(
                canvas / 2,
                35,
                spec.empty_text,
                size=14,
                anchor="middle",
                cls="c-muted",
                color="muted",
            ),
        ]
        return _svg(spec.key, spec.title, 60, body, describe(spec), canvas)
    values = [row.value for row in spec.rows if row.value is not None]
    maximum = spec.maximum if spec.maximum is not None else max(values, default=0.0)
    maximum = maximum if maximum > 0 else 1.0
    body: list[str] = []
    for index, row in enumerate(spec.rows):
        y = top + index * row_height
        middle = y + row_height / 2
        label = clip_label(row.label, 18 if narrow else 30)
        group = [f"<g><title>{_esc(row.label)}</title>"]
        group.append(_text(0, middle + 4.5, label, size=13))
        group.append(
            f'<rect x="{_n(bar_left)}" y="{_n(middle - 7)}" width="{_n(bar_width)}" height="14" '
            f'rx="7" class="f-track" fill="{PALETTE["track"]}"/>'
        )
        if row.value is None:
            group.append(
                f'<rect x="{_n(bar_left + 0.5)}" y="{_n(middle - 6.5)}" '
                f'width="{_n(bar_width - 1)}" height="13" rx="6.5" fill="none" class="s-none" '
                f'stroke="{PALETTE["none"]}" '
                'stroke-dasharray="5 4"/>'
            )
            group.append(
                _text(
                    bar_left + bar_width + 10,
                    middle + 4.5,
                    row.note or "brak danych",
                    size=12,
                    cls="c-muted",
                    color="muted",
                )
            )
        else:
            tone = _tone(row.tone)
            share = max(0.0, min(1.0, row.value / maximum))
            if share > 0:
                width = max(14.0, bar_width * share)
                group.append(
                    f'<rect x="{_n(bar_left)}" y="{_n(middle - 7)}" width="{_n(width)}" '
                    f'height="14" rx="7" class="f-{tone}" fill="{PALETTE[tone]}"/>'
                )
            text = row.display + (f" · {row.note}" if row.note else "")
            group.append(
                _text(
                    bar_left + bar_width + 10,
                    middle + 4.5,
                    clip_label(text, 11 if narrow else 18),
                    size=13,
                    weight="600",
                )
            )
        group.append("</g>")
        body.extend(group)
    height = top * 2 + len(spec.rows) * row_height
    if spec.omitted:
        body.append(
            _text(
                0,
                height + 6,
                f"+ {spec.omitted} pozycji pominięto",
                size=12,
                cls="c-muted",
                color="muted",
            )
        )
        height += 16
    return _svg(spec.key, spec.title, height, body, describe(spec), canvas)


def _pairs(spec: PairChartSpec) -> str:
    label_width, delta_width, row_height, top = 170.0, 120.0, 46.0, 30.0
    bar_left = label_width
    bar_width = WIDTH - label_width - delta_width - 70
    maximum = spec.maximum if spec.maximum > 0 else 1.0
    body = [
        f'<rect x="{_n(bar_left)}" y="6" width="12" height="10" rx="3" class="f-neutral" '
        f'fill="{PALETTE["neutral"]}"/>',
        _text(bar_left + 18, 15, spec.before_label, size=12, cls="c-muted", color="muted"),
        f'<rect x="{_n(bar_left + 110)}" y="6" width="12" height="10" rx="3" class="f-accent" '
        f'fill="{PALETTE["accent"]}"/>',
        _text(bar_left + 128, 15, spec.after_label, size=12, cls="c-muted", color="muted"),
    ]
    symbols = {"improved": "▲", "worsened": "▼", "unchanged": "=", "no_data": "–"}
    tones = {"improved": "good", "worsened": "bad", "unchanged": "neutral", "no_data": "none"}
    for index, row in enumerate(spec.rows):
        y = top + index * row_height
        body.append(f"<g><title>{_esc(row.label)}</title>")
        body.append(_text(0, y + 19, clip_label(row.label, 24), size=13))
        for offset, value, display, tone in (
            (4.0, row.before, row.before_display, "neutral"),
            (20.0, row.after, row.after_display, "accent"),
        ):
            body.append(
                f'<rect x="{_n(bar_left)}" y="{_n(y + offset)}" width="{_n(bar_width)}" '
                f'height="11" rx="5.5" class="f-track" fill="{PALETTE["track"]}"/>'
            )
            if value is None:
                body.append(
                    f'<rect x="{_n(bar_left + 0.5)}" y="{_n(y + offset + 0.5)}" '
                    f'width="{_n(bar_width - 1)}" height="10" rx="5" fill="none" class="s-none" '
                    f'stroke="{PALETTE["none"]}" stroke-dasharray="5 4"/>'
                )
            elif value > 0:
                width = max(11.0, bar_width * max(0.0, min(1.0, value / maximum)))
                body.append(
                    f'<rect x="{_n(bar_left)}" y="{_n(y + offset)}" width="{_n(width)}" '
                    f'height="11" rx="5.5" class="f-{tone}" fill="{PALETTE[tone]}"/>'
                )
            body.append(
                _text(
                    bar_left + bar_width + 8,
                    y + offset + 10,
                    display if value is not None else "brak",
                    size=12,
                    cls="c-muted",
                    color="muted",
                )
            )
        tone = tones.get(row.state, "neutral")
        symbol = symbols.get(row.state, "")
        body.append(
            f'<text x="{_n(WIDTH)}" y="{_n(y + 22)}" font-family="{FONT}" font-size="14" '
            f'font-weight="700" text-anchor="end" class="f-{tone}" fill="{PALETTE[tone]}">'
            f"{_esc((symbol + ' ' + row.delta_display).strip())}</text>"
        )
        body.append("</g>")
    height = top + len(spec.rows) * row_height + 4
    return _svg(spec.key, spec.title, height, body, describe(spec))


def _metrics(spec: MetricChartSpec) -> str:
    if not spec.rows:
        return _bars(BarChartSpec(spec.key, spec.title, (), empty_text=spec.empty_text))
    label_width, value_width, row_height, top = 70.0, 250.0, 50.0, 6.0
    track_left = label_width
    track_width = WIDTH - label_width - value_width
    body: list[str] = []
    for index, row in enumerate(spec.rows):
        y = top + index * row_height
        middle = y + 18
        # Skala do 3× progu „słaby”: skrajna wartość nie ściska stref; znacznik spoza skali stoi
        # na końcu toru ze strzałką, a tekst obok zawsze podaje prawdziwą wartość.
        largest = max((marker.value for marker in row.markers), default=0.0)
        upper = max(row.poor * 1.5, min(largest * 1.08, row.poor * 3))
        upper = upper if upper > 0 else 1.0

        def position(value: float, upper: float = upper) -> float:
            return track_left + track_width * max(0.0, min(1.0, value / upper))

        good_x, poor_x = position(row.good), position(row.poor)
        body.append(f"<g><title>{_esc(row.label)}</title>")
        body.append(_text(0, middle + 5, row.label, size=14, weight="700"))
        for start, end, tone in (
            (track_left, good_x, "good"),
            (good_x, poor_x, "warn"),
            (poor_x, track_left + track_width, "bad"),
        ):
            if end > start:
                body.append(
                    f'<rect x="{_n(start)}" y="{_n(middle - 5)}" width="{_n(end - start)}" '
                    f'height="10" class="f-{tone}" fill="{PALETTE[tone]}" fill-opacity="0.35"/>'
                )
        if row.good_display:
            body.append(
                _text(
                    good_x - 2,
                    middle + 22,
                    row.good_display,
                    size=10,
                    anchor="end",
                    cls="c-muted",
                    color="muted",
                )
            )
        if row.poor_display:
            body.append(
                _text(
                    poor_x + 2,
                    middle + 22,
                    row.poor_display,
                    size=10,
                    anchor="start",
                    cls="c-muted",
                    color="muted",
                )
            )
        texts = []
        for marker in row.markers:
            x = position(marker.value)
            if marker.short == "D":
                body.append(
                    f'<rect x="{_n(x - 6)}" y="{_n(middle - 6)}" width="12" height="12" '
                    f'class="f-text" fill="{PALETTE["text"]}" stroke="{PALETTE["track"]}" '
                    'stroke-width="1.5"/>'
                )
            else:
                body.append(
                    f'<circle cx="{_n(x)}" cy="{_n(middle)}" r="7" class="f-text" '
                    f'fill="{PALETTE["text"]}" stroke="{PALETTE["track"]}" stroke-width="1.5"/>'
                )
            if marker.value > upper:
                end = track_left + track_width
                body.append(
                    f'<path d="M {_n(end + 3)} {_n(middle - 6)} L {_n(end + 11)} {_n(middle)} '
                    f'L {_n(end + 3)} {_n(middle + 6)} Z" class="f-text" fill="{PALETTE["text"]}"/>'
                )
            texts.append(f"{marker.short} {marker.display} · {marker.rating_label}")
        for line, content in enumerate(texts[:2]):
            body.append(
                _text(
                    track_left + track_width + 18,
                    middle - 2 + line * 16 - (8 if len(texts) > 1 else -3),
                    content,
                    size=12,
                    weight="600",
                )
            )
        body.append("</g>")
    height = top + len(spec.rows) * row_height + 24
    legend_y = height - 8
    body.append(
        f'<circle cx="6" cy="{_n(legend_y - 4)}" r="5" class="f-text" fill="{PALETTE["text"]}"/>'
    )
    body.append(_text(16, legend_y, "M – Mobile", size=11, cls="c-muted", color="muted"))
    body.append(
        f'<rect x="96" y="{_n(legend_y - 9)}" width="10" height="10" class="f-text" '
        f'fill="{PALETTE["text"]}"/>'
    )
    body.append(_text(112, legend_y, "D – Desktop", size=11, cls="c-muted", color="muted"))
    body.append(
        _text(
            210,
            legend_y,
            "strefy: dobry · do poprawy · słaby (progi Lighthouse/Core Web Vitals)",
            size=11,
            cls="c-muted",
            color="muted",
        )
    )
    return _svg(spec.key, spec.title, height, body, describe(spec))


def _status(spec: StatusChartSpec) -> str:
    row_height, top = 30.0, 6.0
    tones = {"available": "good", "partial": "warn", "no_data": "none"}
    body: list[str] = []
    for index, row in enumerate(spec.rows):
        y = top + index * row_height
        middle = y + row_height / 2
        tone = tones.get(row.status, "none")
        color = PALETTE[tone]
        body.append(f"<g><title>{_esc(row.label)}: {_esc(row.status_label)}</title>")
        if row.status == "available":
            body.append(
                f'<circle cx="11" cy="{_n(middle)}" r="9" class="f-{tone}" fill="{color}"/>'
                f'<path d="M 6.5 {_n(middle)} L 10 {_n(middle + 3.5)} L 15.5 {_n(middle - 3.5)}" '
                f'fill="none" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round"/>'
            )
        elif row.status == "partial":
            body.append(
                f'<circle cx="11" cy="{_n(middle)}" r="8" fill="none" class="s-{tone}" '
                f'stroke="{color}" stroke-width="2"/>'
                f'<path d="M 11 {_n(middle - 8)} A 8 8 0 0 1 11 {_n(middle + 8)} Z" '
                f'class="f-{tone}" fill="{color}"/>'
            )
        else:
            body.append(
                f'<circle cx="11" cy="{_n(middle)}" r="8" fill="none" class="s-{tone}" '
                f'stroke="{PALETTE["neutral"]}" stroke-width="2" stroke-dasharray="3 3"/>'
                f'<line x1="7" y1="{_n(middle)}" x2="15" y2="{_n(middle)}" class="s-{tone}" '
                f'stroke="{PALETTE["neutral"]}" stroke-width="2"/>'
            )
        body.append(_text(30, middle + 4.5, clip_label(row.label, 28), size=13, weight="600"))
        body.append(
            _text(250, middle + 4.5, row.status_label, size=12, cls="c-muted", color="muted")
        )
        if row.detail:
            body.append(
                _text(
                    380,
                    middle + 4.5,
                    clip_label(row.detail, 50),
                    size=12,
                    cls="c-muted",
                    color="muted",
                )
            )
        body.append("</g>")
    height = top * 2 + max(1, len(spec.rows)) * row_height
    return _svg(spec.key, spec.title, height, body, describe(spec))


def _line(spec: LineChartSpec) -> str:
    left, right, top, bottom, height = 40.0, 20.0, 24.0, 40.0, 220.0
    plot_width = WIDTH - left - right
    plot_height = height - top - bottom
    maximum = spec.maximum if spec.maximum > 0 else 1.0
    body: list[str] = []
    for level in (0, 50, 100):
        y = top + plot_height * (1 - level / maximum)
        body.append(
            f'<line x1="{_n(left)}" y1="{_n(y)}" x2="{_n(WIDTH - right)}" y2="{_n(y)}" '
            f'class="s-grid" stroke="{PALETTE["grid"]}" stroke-width="1"/>'
        )
        body.append(
            _text(left - 8, y + 4, str(level), size=11, anchor="end", cls="c-muted", color="muted")
        )
    count = len(spec.points)
    step = plot_width / max(1, count - 1) if count > 1 else 0.0
    coordinates: list[tuple[float, float] | None] = []
    for index, point in enumerate(spec.points):
        x = left + (step * index if count > 1 else plot_width / 2)
        if point.value is None:
            coordinates.append(None)
        else:
            coordinates.append(
                (x, top + plot_height * (1 - max(0.0, min(1.0, point.value / maximum))))
            )
    segment: list[str] = []
    for item in [*coordinates, None]:
        if item is None:
            if len(segment) > 1:
                body.append(
                    f'<polyline points="{" ".join(segment)}" fill="none" class="s-accent" '
                    f'stroke="{PALETTE["accent"]}" stroke-width="2.5"/>'
                )
            segment = []
        else:
            segment.append(f"{_n(item[0])},{_n(item[1])}")
    for index, point in enumerate(spec.points):
        x = left + (step * index if count > 1 else plot_width / 2)
        coordinate = coordinates[index]
        if coordinate is None:
            body.append(
                _text(
                    x,
                    top + plot_height - 6,
                    "brak",
                    size=11,
                    anchor="middle",
                    cls="c-muted",
                    color="muted",
                )
            )
        else:
            radius = 6.5 if point.current else 4.5
            tone = "accent" if point.current else "blue"
            body.append(
                f'<circle cx="{_n(coordinate[0])}" cy="{_n(coordinate[1])}" r="{_n(radius)}" '
                f'class="f-{tone}" fill="{PALETTE[tone]}"/>'
            )
            body.append(
                _text(
                    coordinate[0],
                    coordinate[1] - 11,
                    point.display,
                    size=12,
                    anchor="middle",
                    weight="600",
                )
            )
        body.append(
            _text(
                x,
                height - 18,
                clip_label(point.label, 12) + (" ●" if point.current else ""),
                size=11,
                anchor="middle",
                cls="c-muted",
                color="muted",
            )
        )
    return _svg(spec.key, spec.title, height, body, describe(spec))


def render_svg(spec: AnyChartSpec) -> str:
    """SVG wykresu (bez skryptów i zasobów zewnętrznych)."""
    if isinstance(spec, GaugeSpec):
        return _gauge(spec)
    if isinstance(spec, BarChartSpec):
        return _bars(spec)
    if isinstance(spec, PairChartSpec):
        return _pairs(spec)
    if isinstance(spec, MetricChartSpec):
        return _metrics(spec)
    if isinstance(spec, StatusChartSpec):
        return _status(spec)
    return _line(spec)
