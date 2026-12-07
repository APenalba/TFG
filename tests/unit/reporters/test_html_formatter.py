"""Tests del HTMLFormatter: clases CSS de calidad y métricas, y tooltips."""

import pytest

from pypex.metrics.base import MetricNotFoundError
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters.html.html_formatter import HTMLFormatter


class StubMetric:
    def __init__(self, description: str = "", level: str = "Baja"):
        self.description = description
        self.level = level
        self.interpreted: list[tuple[float, str | None]] = []

    def interpret(self, value: float, component: str | None = None) -> str:
        self.interpreted.append((value, component))
        return self.level


class StubRegistry:
    """Registro mínimo: devuelve las métricas dadas o lanza el error indicado."""

    def __init__(self, metrics: dict | None = None, error: Exception | None = None):
        self.metrics = metrics or {}
        self.error = error

    def get_metric(self, name: str):
        if self.error:
            raise self.error
        if name not in self.metrics:
            raise MetricNotFoundError(name)
        return self.metrics[name]


@pytest.fixture
def formatter() -> HTMLFormatter:
    return HTMLFormatter()


class TestQualityClass:
    @pytest.mark.parametrize(
        ("score", "expected"),
        [
            (100, "quality-excellent"),
            (80, "quality-excellent"),
            (79.9, "quality-good"),
            (60, "quality-good"),
            (59.9, "quality-fair"),
            (40, "quality-fair"),
            (39.9, "quality-poor"),
            (0, "quality-poor"),
        ],
    )
    def test_score_bands(self, formatter, score, expected):
        assert formatter.get_quality_class(score) == expected


class TestMetricColorClass:
    def test_registered_metric_uses_its_interpretation(self, formatter):
        thresholds = get_threshold_config().get_thresholds("cyclomatic_complexity")

        assert formatter.get_metric_color_class("cyclomatic_complexity", 1) == "metric-low"
        assert (
            formatter.get_metric_color_class("cyclomatic_complexity", thresholds["high"])
            == "metric-very-high"
        )

    def test_component_is_passed_to_interpret(self, formatter):
        metric = StubMetric(level="Alta")
        formatter.metric_registry = StubRegistry({"advanced_coupling": metric})

        css = formatter.get_metric_color_class("advanced_coupling.cbo", 7)

        assert css == "metric-high"
        assert metric.interpreted == [(7.0, "cbo")]

    def test_unknown_interpretation_level(self, formatter):
        formatter.metric_registry = StubRegistry({"m": StubMetric(level="Desconocido")})

        assert formatter.get_metric_color_class("m", 3) == "metric-unknown"

    @pytest.mark.parametrize("value", ["alto", None, [1]])
    def test_non_numeric_values_are_not_applicable(self, formatter, value):
        assert formatter.get_metric_color_class("cyclomatic_complexity", value) == "metric-na"

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (50, "metric-very-high"),
            (20, "metric-high"),
            (19.9, "metric-medium"),
            (10, "metric-medium"),
            (9, "metric-low"),
        ],
    )
    def test_unregistered_metric_uses_numeric_heuristic(self, formatter, value, expected):
        assert formatter.get_metric_color_class("metric_that_does_not_exist", value) == expected


class TestMetricTooltip:
    def test_registered_metric_description_is_escaped(self, formatter):
        formatter.metric_registry = StubRegistry({"m": StubMetric(description='<b>"x" & y</b>')})

        assert formatter.get_metric_tooltip("m.component") == (
            "&lt;b&gt;&quot;x&quot; &amp; y&lt;/b&gt;"
        )

    def test_real_metric_description(self, formatter):
        tooltip = formatter.get_metric_tooltip("cyclomatic_complexity")

        assert tooltip
        assert not tooltip.startswith("Métrica:")

    def test_unknown_metric_gets_title_cased_name(self, formatter):
        assert formatter.get_metric_tooltip("my_<custom>_metric") == (
            "Métrica: My &lt;Custom&gt; Metric"
        )

    def test_unexpected_registry_error_falls_back_safely(self, formatter):
        formatter.metric_registry = StubRegistry(error=RuntimeError("registro roto"))

        assert formatter.get_metric_tooltip("some_metric") == (
            "Métrica: Some Metric (descripción no disponible)"
        )


class TestSafeId:
    def test_symbol_only_text_uses_digest(self, formatter):
        safe = formatter.safe_id("///")

        assert len(safe) == 8
        assert all(c in "0123456789abcdef" for c in safe)

    def test_slug_keeps_alphanumerics_dashes_and_underscores(self, formatter):
        assert formatter.safe_id("pkg/my-mod_1.py").startswith("pkg_my-mod_1_py_")
