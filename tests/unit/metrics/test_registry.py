"""Tests para MetricsRegistry."""

import pytest

from pypex.metrics.base import BaseMetric, IMetric
from pypex.metrics.registry import MetricsRegistry, get_registry


class DummyMetric(BaseMetric):
    def __init__(self, name: str = "dummy_metric"):
        super().__init__(name, "Métrica de prueba")


class TestRegisterMetric:
    def test_same_instance_is_idempotent(self):
        registry = get_registry()
        metric = DummyMetric("dup_same")

        registry.register_metric(metric)
        registry.register_metric(metric)

        assert registry.get_metric("dup_same") is metric

    def test_different_instance_same_name_raises(self):
        registry = get_registry()
        registry.register_metric(DummyMetric("dup_other"))

        with pytest.raises(ValueError):
            registry.register_metric(DummyMetric("dup_other"))


class TestDiscoverMetrics:
    def test_skips_abstract_base_classes(self):
        registry = get_registry()

        registry.discover_metrics("pypex.metrics")

        instances = registry.get_all_metrics_instances()
        assert all(type(m) not in (IMetric, BaseMetric) for m in instances)
        assert "BaseMetric" not in registry.get_available_metrics()

    def test_is_idempotent(self, caplog):
        registry = get_registry()
        registry.discover_metrics("pypex.metrics")
        names = registry.get_available_metrics()
        instances = {name: registry.get_metric(name) for name in names}

        with caplog.at_level("WARNING"):
            registry.discover_metrics("pypex.metrics")

        assert registry.get_available_metrics() == names
        for name, metric in instances.items():
            assert registry.get_metric(name) is metric
        assert not [r for r in caplog.records if "instanciar o registrar" in r.getMessage()]

    def test_does_not_replace_registered_metric(self):
        registry = get_registry()
        registry.discover_metrics("pypex.metrics")
        custom = registry.get_metric("cyclomatic_complexity")

        registry.discover_metrics("pypex.metrics")

        assert registry.get_metric("cyclomatic_complexity") is custom

    def test_discovery_on_fresh_registry_registers_concrete_metrics(self):
        registry = MetricsRegistry()
        saved = dict(registry._metrics)
        try:
            registry._metrics.clear()

            registry.discover_metrics("pypex.metrics")

            assert "cyclomatic_complexity" in registry.get_available_metrics()
            assert "parameter_count" in registry.get_available_metrics()
        finally:
            registry._metrics.clear()
            registry._metrics.update(saved)
