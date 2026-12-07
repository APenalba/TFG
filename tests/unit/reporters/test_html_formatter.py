"""Tests del formateo del reporte HTML: escapado, números, niveles y tooltips."""

import pytest

from pypex.metrics.base import MetricNotFoundError
from pypex.metrics.thresholds import get_threshold_config
from pypex.reporters.html.html_formatter import (
    HTMLFormatter,
    esc,
    format_number,
    humanize,
    level_from_interpretation,
)


class StubMetric:
    def __init__(self, description: str = "", level: str = "Baja"):
        self.description = description
        self.level = level
        self.interpreted: list[tuple[float, str | None, str | None]] = []

    def interpret(self, value: float, component=None, entity_type=None) -> str:
        self.interpreted.append((value, component, entity_type))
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


class TestEscape:
    def test_escapes_text_and_attribute_quotes(self):
        assert esc("<a href='x'>\"</a>") == "&lt;a href=&#x27;x&#x27;&gt;&quot;&lt;/a&gt;"

    def test_non_strings_are_stringified(self):
        assert esc(3) == "3"


class TestFormatNumber:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (7, "7"),
            (7.0, "7"),
            (1234, "1234"),
            (19812, "19 812"),
            (1234567.0, "1 234 567"),
            (0.12345, "0.123"),
            (3.14159, "3.14"),
            (12345.678, "12 345.68"),
            (-0.5, "-0.500"),
        ],
    )
    def test_numbers(self, value, expected):
        assert format_number(value) == expected

    @pytest.mark.parametrize("value", [True, "texto", None])
    def test_non_numbers_are_stringified(self, value):
        assert format_number(value) == str(value)

    @pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
    def test_non_finite_floats_are_unavailable(self, value):
        assert format_number(value) == "N/D"


class TestHumanize:
    def test_snake_case_to_sentence(self):
        assert humanize("avg_volume") == "Avg volume"

    def test_acronyms_are_uppercase(self):
        assert humanize("total_sloc") == "Total SLOC"
        assert humanize("cbo") == "CBO"


class TestQualityLevels:
    @pytest.mark.parametrize(
        ("score", "css", "label"),
        [
            (100, "quality-excellent", "Excelente"),
            (80, "quality-excellent", "Excelente"),
            (79.9, "quality-good", "Bueno"),
            (60, "quality-good", "Bueno"),
            (59.9, "quality-fair", "Aceptable"),
            (40, "quality-fair", "Aceptable"),
            (39.9, "quality-poor", "Deficiente"),
            (20, "quality-poor", "Deficiente"),
            (19.9, "quality-critical", "Crítico"),
            (0, "quality-critical", "Crítico"),
        ],
    )
    def test_score_bands(self, formatter, score, css, label):
        assert formatter.get_quality_class(score) == css
        assert formatter.get_quality_label(score) == label


class TestInterpretLevel:
    def test_registered_metric_uses_active_thresholds(self, formatter):
        high = get_threshold_config().get_thresholds("cyclomatic_complexity")["high"]

        assert formatter.interpret_level("cyclomatic_complexity", 1, "function") == "low"
        assert formatter.interpret_level("cyclomatic_complexity", high, "function") == "very_high"

    def test_entity_type_is_passed_to_interpret(self, formatter):
        metric = StubMetric(level="Alta")
        formatter.metric_registry = StubRegistry({"lines_of_code": metric})

        assert formatter.interpret_level("lines_of_code", 7, "class") == "high"
        assert metric.interpreted == [(7.0, None, "class")]

    def test_unknown_metric_or_level_gives_none(self, formatter):
        formatter.metric_registry = StubRegistry({"m": StubMetric(level="Desconocido")})

        assert formatter.interpret_level("m", 3, None) is None
        assert formatter.interpret_level("missing", 3, None) is None

    @pytest.mark.parametrize(
        ("text", "level"),
        [("Baja", "low"), ("Media", "medium"), ("Alta", "high"), ("Muy Alta", "very_high")],
    )
    def test_level_from_interpretation(self, text, level):
        assert level_from_interpretation(text) == level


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

    def test_unknown_metric_gets_readable_escaped_name(self, formatter):
        assert formatter.get_metric_tooltip("my_<custom>_metric") == (
            "Métrica: My &lt;custom&gt; metric"
        )

    def test_unexpected_registry_error_falls_back_safely(self, formatter):
        formatter.metric_registry = StubRegistry(error=RuntimeError("registro roto"))

        assert formatter.get_metric_tooltip("some_metric") == (
            "Métrica: Some metric (descripción no disponible)"
        )


class TestSafeId:
    def test_symbol_only_text_uses_digest(self, formatter):
        safe = formatter.safe_id("///")

        assert len(safe) == 8
        assert all(c in "0123456789abcdef" for c in safe)

    def test_slug_keeps_alphanumerics_dashes_and_underscores(self, formatter):
        assert formatter.safe_id("pkg/my-mod_1.py").startswith("pkg_my-mod_1_py_")

    def test_colliding_slugs_get_distinct_ids(self, formatter):
        assert formatter.safe_id("a/b.py") != formatter.safe_id("a_b.py")
