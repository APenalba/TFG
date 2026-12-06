"""Tests para MetricsEngine."""

from pypex.metrics.base import BaseMetric
from pypex.metrics.engine import MetricsEngine
from pypex.metrics.registry import get_registry
from pypex.parser.code_entities import Function, Module, Project


class ConstantMetric(BaseMetric):
    """Métrica de prueba que devuelve un valor fijo en funciones y proyectos."""

    def __init__(self, name: str = "constant_metric", value: float = 7.0):
        super().__init__(name, "Métrica constante")
        self._value = value

    def get_thresholds(self) -> dict[str, float]:
        return {"low": 1.0, "medium": 2.0, "high": 3.0}

    def calculate_function(self, function: Function) -> float | None:
        return self._value

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        return {"total": self._value}


class ExplodingMetric(ConstantMetric):
    """Métrica que falla al calcular y al pedir umbrales."""

    def calculate_function(self, function: Function) -> float | None:
        raise RuntimeError("boom")

    def get_thresholds(self) -> dict[str, float]:
        raise RuntimeError("sin umbrales")


class TestSpecificMetrics:
    def test_specific_metrics_do_not_mutate_registry(self):
        registry = get_registry()
        before = dict(registry._metrics)

        MetricsEngine(specific_metrics=[ConstantMetric("only_in_engine")])

        assert dict(registry._metrics) == before
        assert "only_in_engine" not in registry.get_available_metrics()

    def test_specific_metrics_are_copied(self):
        metrics = [ConstantMetric("a")]
        engine = MetricsEngine(specific_metrics=metrics)

        metrics.append(ConstantMetric("b"))

        assert [m.name for m in engine.specific_metrics or []] == ["a"]

    def test_none_uses_all_registered_metrics(self):
        engine = MetricsEngine()

        assert engine.specific_metrics is None
        assert engine._get_metrics_to_apply() == get_registry().get_all_metrics_instances()

    def test_empty_list_applies_no_metrics(self):
        engine = MetricsEngine(specific_metrics=[])
        function = Function(name="f")

        result = engine.calculate_all(function)

        assert result.metrics == {}
        assert result.errors == []

    def test_empty_list_applies_no_project_metrics(self):
        engine = MetricsEngine(specific_metrics=[])

        result = engine.calculate_all_for_project(Project(name="p"))

        assert result.metrics == {}

    def test_calculate_all_uses_only_specific_metrics(self):
        engine = MetricsEngine(specific_metrics=[ConstantMetric("mine", 4.0)])

        result = engine.calculate_all(Function(name="f"))

        assert result.metrics == {"mine": 4.0}

    def test_calculate_all_for_project_uses_only_specific_metrics(self):
        engine = MetricsEngine(specific_metrics=[ConstantMetric("mine", 4.0)])

        result = engine.calculate_all_for_project(Project(name="p"))

        assert result.metrics == {"mine": {"total": 4.0}}

    def test_metric_errors_are_reported_without_stopping(self):
        engine = MetricsEngine(
            specific_metrics=[ExplodingMetric("bad"), ConstantMetric("good", 1.0)]
        )

        result = engine.calculate_all(Function(name="f"))

        assert result.metrics == {"good": 1.0}
        assert len(result.errors) == 1
        assert "bad" in result.errors[0].message

    def test_module_metrics_not_applicable_are_skipped(self):
        engine = MetricsEngine(specific_metrics=[ConstantMetric("mine")])

        result = engine.calculate_all(Module(name="m"))

        assert result.metrics == {}


class TestGetMetricsInfo:
    def test_returns_real_thresholds_for_registered_metrics(self):
        info = MetricsEngine().get_metrics_info()
        registry = get_registry()

        assert set(info) == set(registry.get_available_metrics())
        for name, entry in info.items():
            metric = registry.get_metric(name)
            assert entry["name"] == name
            assert entry["description"] == metric.description
            assert entry["thresholds"] == metric.get_thresholds()
            assert set(entry["thresholds"]) == {"low", "medium", "high"}

    def test_respects_specific_metrics(self):
        engine = MetricsEngine(specific_metrics=[ConstantMetric("mine")])

        info = engine.get_metrics_info()

        assert list(info) == ["mine"]
        assert info["mine"]["thresholds"] == {"low": 1.0, "medium": 2.0, "high": 3.0}
        assert info["mine"]["description"] == "Métrica constante"

    def test_empty_specific_metrics_returns_empty_info(self):
        assert MetricsEngine(specific_metrics=[]).get_metrics_info() == {}

    def test_failing_metric_is_skipped(self):
        engine = MetricsEngine(specific_metrics=[ExplodingMetric("bad"), ConstantMetric("good")])

        info = engine.get_metrics_info()

        assert list(info) == ["good"]
