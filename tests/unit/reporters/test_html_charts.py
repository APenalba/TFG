"""Tests de los gráficos SVG inline del resumen del reporte HTML."""

import math
import re
import xml.etree.ElementTree as ET

import pytest

from pypex.core.results import ProjectAnalysisResult
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters.html import HTMLRenderer
from pypex.reporters.html.charts import (
    GAUGE_CIRCUMFERENCE,
    HOTSPOT_BAR_SPACE,
    MAX_HOTSPOT_BARS,
    HotSpotBar,
    fraction,
    hot_spots_chart,
    level_distribution_chart,
    score_gauge,
    shorten,
)
from pypex.reporters.html.html_renderer import _hot_spot_bars
from pypex.reporters.html.view_model import HotSpot
from pypex.services.config_service import get_config
from tests.unit.core.test_results_processor import _project_with_entities
from tests.unit.reporters.test_html_renderer import (
    IMG_PAYLOAD,
    SCRIPT_PAYLOAD,
    assert_no_raw_payload,
    build_model,
    complex_project,
    xss_project,
)

# Atributos numéricos de geometría que nunca deben quedar NaN, infinitos o negativos
GEOMETRY_ATTRS = ("x", "y", "width", "height", "cx", "cy", "r", "x1", "x2", "y1", "y2")
SVG_NS = "{http://www.w3.org/2000/svg}"


@pytest.fixture(autouse=True)
def _reset_global_config():
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")
    yield
    get_config().reset_for_testing()
    get_threshold_config().set_active_profile("normal")


def _parse(svg: str) -> ET.Element:
    """Parsea el SVG como XML (falla si el marcado está mal formado)."""
    return ET.fromstring(svg.replace("<svg ", f'<svg xmlns="{SVG_NS[1:-1]}" ', 1))


def _assert_valid_geometry(svg: str) -> None:
    root = _parse(svg)
    for element in root.iter():
        for name in GEOMETRY_ATTRS:
            if name in element.attrib:
                value = float(element.attrib[name])
                assert math.isfinite(value), (element.tag, name, value)
                assert value >= 0, (element.tag, name, value)
    assert not re.search(r"\b(nan|inf)\b", svg, re.IGNORECASE)


def _assert_accessible(svg: str) -> None:
    root = _parse(svg)
    assert root.get("role") == "img"
    assert root.get("aria-label")
    title = root.find(f"{SVG_NS}title")
    assert title is not None and title.text == root.get("aria-label")
    assert root.get("viewBox")


def _bar(severity: float = 1.0, **overrides) -> HotSpotBar:
    data = {
        "name": "pkg.Clase.metodo",
        "anchor": "file-a",
        "location": "pkg/a.py:3",
        "level": "high",
        "metric": "CC",
        "value": 12.0,
        "severity": severity,
    }
    data.update(overrides)
    return HotSpotBar(**data)


def _bar_widths(svg: str) -> list[float]:
    return [
        float(width) for width in re.findall(r'class="bar bar-[\w-]+"[^>]*width="([\d.]+)"', svg)
    ]


class TestFraction:
    @pytest.mark.parametrize(
        ("value", "total", "expected"),
        [
            (50, 100, 0.5),
            (0, 0, 0.0),
            (5, 0, 0.0),
            (5, -1, 0.0),
            (-5, 10, 0.0),
            (500, 100, 1.0),
            (float("nan"), 100, 0.0),
            (float("inf"), 100, 0.0),
            (10, float("nan"), 0.0),
            (True, 1, 0.0),
        ],
    )
    def test_is_clamped_and_never_divides_by_zero(self, value, total, expected):
        assert fraction(value, total) == expected


class TestScoreGauge:
    @pytest.mark.parametrize("score", [0, 0.0, 37.5, 100, 140, -10, float("nan"), float("inf")])
    def test_geometry_is_always_valid_and_accessible(self, score):
        svg = score_gauge(score, "quality-good", "Bueno")

        _assert_valid_geometry(svg)
        _assert_accessible(svg)

    def test_arc_length_is_proportional_to_score(self):
        svg = score_gauge(25, "quality-poor", "Deficiente")

        dash = re.search(r'stroke-dasharray="([\d.]+) ([\d.]+)"', svg)
        assert dash is not None
        assert float(dash.group(1)) == pytest.approx(GAUGE_CIRCUMFERENCE / 4, abs=0.01)
        assert float(dash.group(2)) == pytest.approx(GAUGE_CIRCUMFERENCE, abs=0.01)
        assert 'class="gauge-value quality-poor"' in svg

    def test_score_and_level_are_announced(self):
        svg = score_gauge(87.25, "quality-good", "Bueno")

        assert 'aria-label="Puntuación de calidad: 87.2 de 100, Bueno"' in svg
        assert ">87.2</text>" in svg

    @pytest.mark.parametrize("score", [0, -5, float("nan")])
    def test_empty_score_draws_no_arc(self, score):
        # Con trazo redondeado, un arco de longitud 0 pintaría un punto suelto
        svg = score_gauge(score, "quality-critical", "Crítico")

        assert "gauge-value" not in svg
        assert "gauge-track" in svg

    def test_non_finite_score_reads_n_d(self):
        assert ">N/D</text>" in score_gauge(float("nan"), "quality-unknown", "Sin datos")

    def test_full_score_closes_the_ring(self):
        svg = score_gauge(100, "quality-excellent", "Excelente")

        dash = re.search(r'stroke-dasharray="([\d.]+) ', svg)
        assert dash is not None
        assert float(dash.group(1)) == pytest.approx(GAUGE_CIRCUMFERENCE, abs=0.01)

    def test_quality_label_is_escaped(self):
        svg = score_gauge(50, "quality-fair", SCRIPT_PAYLOAD)

        assert_no_raw_payload(svg)


class TestLevelDistribution:
    def test_bars_are_relative_to_the_largest_level(self):
        svg = level_distribution_chart({"low": 30, "medium": 15, "high": 3, "very_high": 0})

        _assert_valid_geometry(svg)
        _assert_accessible(svg)
        assert _bar_widths(svg) == [190.0, 95.0, 19.0]
        assert "Baja 30, Media 15, Alta 3, Muy alta 0" in svg

    def test_rows_show_count_and_share(self):
        svg = level_distribution_chart({"low": 3, "very_high": 1})

        assert "3 · 75 %" in svg and "1 · 25 %" in svg
        assert "0 · 0 %" in svg
        for level in ("bar-low", "bar-very-high"):
            assert f'class="bar {level}"' in svg

    def test_every_level_has_a_label_and_a_track(self):
        svg = level_distribution_chart({"low": 1})

        for label in ("Baja", "Media", "Alta", "Muy alta"):
            assert f">{label}</text>" in svg
        assert svg.count('class="bar-track"') == 4

    @pytest.mark.parametrize(
        "counts",
        [{}, {"low": 0, "medium": 0, "high": 0, "very_high": 0}, {"low": -3}],
    )
    def test_empty_project_renders_a_message_not_an_svg(self, counts):
        html = level_distribution_chart(counts)

        assert "<svg" not in html
        assert 'class="chart-empty"' in html

    def test_tiny_counts_stay_visible(self):
        svg = level_distribution_chart({"low": 10_000, "high": 1})

        assert min(_bar_widths(svg)) >= 2.0


class TestHotSpotsChart:
    def test_bars_scale_to_the_worst_severity_with_threshold_marker(self):
        svg = hot_spots_chart([_bar(2.0), _bar(1.0, level="medium"), _bar(0.5, anchor="")])

        _assert_valid_geometry(svg)
        _assert_accessible(svg)
        assert _bar_widths(svg) == [HOTSPOT_BAR_SPACE, HOTSPOT_BAR_SPACE / 2, HOTSPOT_BAR_SPACE / 4]
        # La marca del umbral alto (1.0) queda a mitad del ancho
        assert re.search(rf'class="chart-threshold" d="M{HOTSPOT_BAR_SPACE / 2:.1f} ', svg)

    def test_scale_never_shrinks_below_the_threshold(self):
        svg = hot_spots_chart([_bar(0.5)])

        assert _bar_widths(svg) == [HOTSPOT_BAR_SPACE / 2]
        assert f'd="M{HOTSPOT_BAR_SPACE:.1f} ' in svg

    def test_rows_link_to_file_detail_when_anchor_exists(self):
        svg = hot_spots_chart([_bar(anchor="file-x"), _bar(anchor="")])

        assert svg.count('<a class="chart-link" href="#file-x">') == 1
        assert svg.count('<g class="chart-row">') == 1

    def test_tooltip_carries_name_location_metric_and_ratio(self):
        svg = hot_spots_chart([_bar(1.5, value=18.0, metric="CogC")])

        assert "<title>pkg.Clase.metodo · pkg/a.py:3 · CogC 18 (1.5× umbral alto)</title>" in svg

    def test_at_most_eight_bars(self):
        svg = hot_spots_chart([_bar(float(index)) for index in range(12)])

        # Un <title> por barra más el del gráfico, y una marca de umbral por barra
        assert svg.count("<title>") == MAX_HOTSPOT_BARS + 1
        assert svg.count("v16") == MAX_HOTSPOT_BARS

    def test_empty_list_renders_a_message(self):
        html = hot_spots_chart([])

        assert "<svg" not in html
        assert 'class="chart-empty"' in html

    @pytest.mark.parametrize("severity", [0.0, float("nan"), float("inf"), -1.0])
    def test_invalid_severities_never_break_coordinates(self, severity):
        svg = hot_spots_chart([_bar(severity, value=float("nan")), _bar(0.0, level=None)])

        _assert_valid_geometry(svg)
        assert "N/D" in svg

    def test_untrusted_text_is_escaped(self):
        svg = hot_spots_chart(
            [_bar(name=SCRIPT_PAYLOAD, location=IMG_PAYLOAD, metric=SCRIPT_PAYLOAD, anchor='x"y')]
        )

        assert_no_raw_payload(svg)
        assert 'href="#x&quot;y"' in svg
        _parse(svg)

    def test_long_names_keep_their_end(self):
        name = "paquete.modulo_largo." * 5 + "Clase.metodo_importante"

        short = shorten(name)
        assert short.startswith("…") and short.endswith("Clase.metodo_importante")
        assert len(short) == 46
        assert shorten("corto") == "corto"


class TestHotSpotBarsFromModel:
    def test_uses_the_most_severe_metric_and_location(self):
        spot = HotSpot(
            name="f",
            entity_type="function",
            rel_path="a.py",
            anchor="file-a",
            line=7,
            level="very_high",
            metrics={"cognitive_complexity": 400.0, "cyclomatic_complexity": 12.0},
        )

        (bar,) = _hot_spot_bars([spot])

        assert bar.metric == "CogC" and bar.value == 400.0
        assert bar.location == "a.py:7"
        assert bar.severity == spot.severity > 1.0

    def test_spot_without_metrics_does_not_crash(self):
        spot = HotSpot("f", "function", "a.py", "", None, None, {})

        (bar,) = _hot_spot_bars([spot])

        assert bar.metric == "" and bar.location == "a.py"
        assert bar.severity == 0.0


class TestOverviewIntegration:
    def test_summary_contains_the_three_charts(self):
        model = build_model(_project_with_entities())
        html = HTMLRenderer().render_summary(model)

        charts = html.split('<div class="charts">', 1)[1]
        assert charts.count('<figure class="chart-card') == 3
        assert charts.count('role="img"') == 3
        for title in ("Puntuación de calidad", "Entidades por nivel", "Puntos críticos (top 8)"):
            assert f"{title}</figcaption>" in charts
        # Los gráficos van entre la franja de indicadores y la nota de la puntuación
        assert html.index('class="stats"') < html.index('class="charts"')
        assert html.index('class="charts"') < html.index('id="score-details"')

    def test_charts_reflect_the_model(self, tmp_path):
        model = build_model(complex_project(tmp_path))
        html = HTMLRenderer().render_charts(model)

        assert "Muy alta 1" in html
        assert f'href="#{model.files[0].anchor}"' in html

    def test_empty_project_renders_without_broken_svg(self, tmp_path):
        empty = build_model(ProjectAnalysisResult("p", tmp_path, "2026-01-01T00:00:00"))
        html = HTMLRenderer().render_charts(empty)

        assert html.count('class="chart-empty"') == 2
        gauge = re.search(r"<svg.*?</svg>", html)
        assert gauge is not None
        _assert_valid_geometry(gauge.group(0))
        _assert_accessible(gauge.group(0))

    def test_untrusted_project_data_is_escaped(self, tmp_path):
        html = HTMLRenderer().render_charts(build_model(xss_project(tmp_path)))

        assert_no_raw_payload(html)
        for svg in re.findall(r"<svg.*?</svg>", html):
            _parse(svg)
