"""Etap 16: wykresy raportowe (SVG) – dane, brak danych, czytelność i poprawność SVG."""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree

import pytest
from PySide6.QtCore import QByteArray
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication
from tests.report_fixtures import comparison_pair, page_snapshot, site_snapshot

from audyt_stron.core.reporting import build_comparison_report, build_report
from audyt_stron.core.reporting.charts import (
    BarChartSpec,
    BarRow,
    GaugeSpec,
    LineChartSpec,
    LinePoint,
    MetricChartSpec,
    PairChartSpec,
    PairRow,
    StatusChartSpec,
    StatusRow,
    render_svg,
)
from audyt_stron.core.reporting.models import ReportDocument
from audyt_stron.ui.widgets.report import SvgChart

SVG = "{http://www.w3.org/2000/svg}"


def parse(svg: str) -> ElementTree.Element:
    root = ElementTree.fromstring(svg)
    assert root.tag == f"{SVG}svg"
    assert root.get("viewBox") and root.get("role") == "img"
    assert root.find(f"{SVG}title") is not None and root.find(f"{SVG}desc") is not None
    return root


def texts(svg: str) -> list[str]:
    return [element.text or "" for element in parse(svg).iter(f"{SVG}text")]


def is_marker(text: str, mode: str) -> bool:
    """Opis pomiaru przy wykresie metryk, np. „M 2,4 s · Dobry” (nie legenda)."""
    return text.startswith(f"{mode} ") and " · " in text


def qt_valid(svg: str) -> bool:
    return QSvgRenderer(QByteArray(svg.encode("utf-8"))).isValid()


def document(kind: str = "page") -> ReportDocument:
    if kind == "comparison":
        return build_comparison_report(comparison_pair()[2])
    if kind == "site":
        return build_report(site_snapshot())
    if kind == "single":
        return build_report(page_snapshot(desktop=False, pagespeed=False))
    if kind == "nolab":
        return build_report(site_snapshot(4, lab=False))
    return build_report(page_snapshot())


def chart_svg(doc: ReportDocument, key: str) -> str:
    chart = doc.chart(key)
    assert chart is not None, key
    return chart.svg


# --- wykresy podstawowe ------------------------------------------------------------------------


def test_overall_gauge_shows_score_and_quality_label() -> None:
    svg = render_svg(GaugeSpec("overall", "Wynik ogólny", 74, "Dobry", "info"))
    labels = texts(svg)
    assert "74" in labels and "/100" in labels and "Dobry" in labels
    assert parse(svg).find(f"{SVG}path") is not None  # łuk wyniku


def test_overall_gauge_without_data_is_not_zero() -> None:
    svg = render_svg(GaugeSpec("overall", "Wynik ogólny", None, "", "none", "Brak wyniku"))
    labels = texts(svg)
    assert "Brak danych" in labels and "0" not in labels
    assert parse(svg).find(f"{SVG}path") is None
    assert 'stroke-dasharray="6 6"' in svg


def test_category_chart_uses_real_scores_and_marks_missing_categories() -> None:
    doc = document()
    svg = chart_svg(doc, "categories")
    labels = texts(svg)
    for category in doc.categories:
        assert category.label in labels
        if category.score is not None:
            assert f"{category.score}/100" in labels
    spec = BarChartSpec(
        "categories",
        "Wyniki kategorii",
        (
            BarRow("SEO", 80.0, "80/100", "info"),
            BarRow("UX i konwersja", None, "", note="brak danych"),
        ),
        maximum=100.0,
    )
    missing = render_svg(spec)
    assert "brak danych" in texts(missing) and 'stroke-dasharray="5 4"' in missing
    assert "0/100" not in texts(missing)


def test_priority_and_severity_charts_match_document_counts() -> None:
    doc = document("site")
    for key, counts in (("priorities", doc.priorities), ("severity", doc.severities)):
        labels = texts(chart_svg(doc, key))
        for item in counts:
            assert item.label in labels and str(item.value) in labels


def test_performance_charts_with_mobile_and_desktop() -> None:
    doc = document()
    scores = texts(chart_svg(doc, "performance-scores"))
    assert "Mobile" in scores and "Desktop" in scores
    metrics = texts(chart_svg(doc, "performance-metrics"))
    assert {"LCP", "CLS", "FCP", "TBT", "SI"} <= set(metrics)
    assert any(is_marker(text, "M") for text in metrics)
    assert any(is_marker(text, "D") for text in metrics)


def test_performance_charts_with_single_lighthouse_profile() -> None:
    doc = document("single")
    scores = chart_svg(doc, "performance-scores")
    assert "nie mierzono" in texts(scores)  # Desktop bez pomiaru – nie zero
    metrics = texts(chart_svg(doc, "performance-metrics"))
    assert any(is_marker(text, "M") for text in metrics)
    assert not any(is_marker(text, "D") for text in metrics)
    assert "D – Desktop" in metrics  # legenda zostaje, pomiaru Desktop brak


def test_performance_and_accessibility_charts_without_measurements() -> None:
    doc = document("nolab")
    assert "Brak pomiarów Lighthouse w tym audycie" in texts(chart_svg(doc, "performance-scores"))
    assert "Brak pomiarów Lighthouse" in texts(chart_svg(doc, "performance-metrics"))
    accessibility = texts(chart_svg(doc, "accessibility"))
    assert any(text.startswith("Brak danych axe-core") for text in accessibility)


def test_accessibility_chart_shows_impacts() -> None:
    doc = document("site")
    labels = texts(chart_svg(doc, "accessibility"))
    for item in doc.accessibility:
        assert item.label in labels and str(item.value) in labels
    assert [item.key for item in doc.accessibility] == ["critical", "serious", "moderate", "minor"]


def test_coverage_chart_lists_every_area_with_status_text() -> None:
    doc = document("site")
    labels = " ".join(texts(chart_svg(doc, "coverage")))
    for item in doc.coverage:
        assert item.status_label in labels
    for key in ("Crawler", "robots.txt", "Sitemap"):
        assert key in labels
    svg = render_svg(
        StatusChartSpec(
            "coverage",
            "Zakres",
            (
                StatusRow("Lighthouse", "available", "Dostępne"),
                StatusRow("axe-core", "partial", "Dane częściowe"),
                StatusRow("UX", "no_data", "Brak danych"),
            ),
        )
    )
    assert {"Dostępne", "Dane częściowe", "Brak danych"} <= set(texts(svg))


def test_comparison_charts_show_before_after_and_changes() -> None:
    before, after, result = comparison_pair()
    doc = document("comparison")
    scores = texts(chart_svg(doc, "comparison-scores"))
    assert "BEFORE" in scores and "AFTER" in scores and "Wynik ogólny" in scores
    delta = (after.overall_score or 0) - (before.overall_score or 0)
    assert any(text.endswith(f"+{delta}") for text in scores)  # znak i liczba, nie sam kolor
    changes = texts(chart_svg(doc, "comparison-changes"))
    assert "Rozwiązany" in changes and str(result.count(result.findings[0].state)) in changes


def test_pair_chart_without_data_is_marked() -> None:
    svg = render_svg(
        PairChartSpec(
            "x", "Porównanie", (PairRow("Performance", None, 70.0, "", "70", "—", "no_data"),)
        )
    )
    assert "brak" in texts(svg) and qt_valid(svg)


def test_history_line_chart_handles_gaps() -> None:
    svg = render_svg(
        LineChartSpec(
            "history",
            "Historia",
            (
                LinePoint("01.09", 50.0, "50"),
                LinePoint("08.09", None, "brak"),
                LinePoint("15.09", 70.0, "70", current=True),
            ),
        )
    )
    labels = texts(svg)
    assert "50" in labels and "70" in labels and "brak" in labels and qt_valid(svg)


# --- czytelność i poprawność --------------------------------------------------------------------


def test_long_labels_are_clipped_and_kept_in_title() -> None:
    label = "Bardzo długa nazwa kategorii " * 12
    svg = render_svg(BarChartSpec("x", "Długie", (BarRow(label, 10.0, "10"),)))
    visible = texts(svg)[0]
    assert visible.endswith("…") and len(visible) <= 30
    titles = [element.text for element in parse(svg).iter(f"{SVG}title")]
    assert label in titles


def test_fifty_values_render_as_valid_svg() -> None:
    rows = tuple(BarRow(f"Strona {index}", float(index), str(index)) for index in range(50))
    svg = render_svg(BarChartSpec("many", "50 wartości", rows))
    root = parse(svg)
    assert len([group for group in root.iter(f"{SVG}g")]) == 50
    height = float(root.get("height") or 0)
    assert 50 * 30 < height < 50 * 40
    assert qt_valid(svg)


def test_chart_text_is_escaped() -> None:
    hostile = '<script>alert(1)</script>"&'
    svg = render_svg(BarChartSpec("x", hostile, (BarRow(hostile, 1.0, hostile),)))
    assert "<script" not in svg and "&lt;script&gt;" in svg
    parse(svg)


def test_metric_chart_keeps_true_value_beyond_scale() -> None:
    from audyt_stron.core.reporting.charts import MetricMarker, MetricRow

    row = MetricRow("LCP", 2500, 4000, (MetricMarker("M", "Mobile", 40400, "40,4 s", "Słaby"),))
    svg = render_svg(MetricChartSpec("m", "Metryki", (row,)))
    assert "M 40,4 s · Słaby" in texts(svg)
    assert qt_valid(svg)


@pytest.mark.parametrize("kind", ["page", "site", "single", "nolab", "comparison"])
def test_every_document_chart_is_valid_deterministic_and_self_contained(
    kind: str, qapp: QApplication
) -> None:
    first, second = document(kind), document(kind)
    assert [chart.key for chart in first.charts][:4] == [
        "overall",
        "categories",
        "priorities",
        "severity",
    ]
    for chart, again in zip(first.charts, second.charts, strict=True):
        assert chart.svg == again.svg  # determinizm
        parse(chart.svg)
        assert qt_valid(chart.svg), chart.key
        assert "href" not in chart.svg and "<script" not in chart.svg
        assert "http" not in chart.svg.replace("http://www.w3.org/2000/svg", "")
        assert chart.description.startswith(chart.title)


def test_charts_render_in_application(qapp: QApplication) -> None:
    doc = document("site")
    for chart in doc.charts:
        widget = SvgChart(chart.svg)
        assert widget.is_valid()
        assert widget.heightForWidth(600) > 0
        widget.resize(600, widget.heightForWidth(600))
        assert not widget.grab().isNull()
        widget.deleteLater()
    gauge = SvgChart(chart_svg(doc, "overall"), max_width=250)
    assert gauge.heightForWidth(1000) == gauge.heightForWidth(250)
