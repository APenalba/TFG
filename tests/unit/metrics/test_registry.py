"""Tests para MetricsRegistry."""

import sys

import pytest

from pypex.metrics.base import BaseMetric, IMetric, MetricNotFoundError
from pypex.metrics.registry import MetricsRegistry, get_registry
from pypex.parser.code_entities import Function, Project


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


class RecordingMetric(BaseMetric):
    """Métrica con resultados fijos (o que falla) para probar la aplicación en lote."""

    def __init__(self, name: str, value=None, project_value=None, error: Exception | None = None):
        super().__init__(name, "Métrica de prueba")
        self._value = value
        self._project_value = project_value
        self._error = error

    def calculate(self, entity):
        if self._error:
            raise self._error
        return self._value

    def calculate_project(self, project):
        if self._error:
            raise self._error
        return self._project_value


@pytest.fixture
def empty_registry():
    """Registro global vacío (``tests/conftest.py`` restaura sus métricas al terminar)."""
    registry = get_registry()
    registry._metrics.clear()
    return registry


class TestApplyAll:
    def test_collects_each_metric_and_marks_failures(self, empty_registry):
        empty_registry.register_metric(RecordingMetric("simple", value=3.0))
        empty_registry.register_metric(RecordingMetric("compound", value={"total": 2.0}))
        empty_registry.register_metric(RecordingMetric("broken", error=RuntimeError("boom")))

        results = empty_registry.apply_all(Function(name="f"))

        assert results == {"simple": 3.0, "compound": {"total": 2.0}, "broken": -1.0}

    def test_project_level_metrics_mark_failures_with_error_component(self, empty_registry):
        empty_registry.register_metric(RecordingMetric("ok", project_value={"modules": 2.0}))
        empty_registry.register_metric(RecordingMetric("na", project_value=None))
        empty_registry.register_metric(RecordingMetric("broken", error=ValueError("boom")))

        results = empty_registry.apply_project_level_metrics(Project(name="p"))

        assert results == {"ok": {"modules": 2.0}, "na": None, "broken": {"error": -1.0}}

    def test_get_metric_unknown_name_raises(self, empty_registry):
        with pytest.raises(MetricNotFoundError, match="no_existe"):
            empty_registry.get_metric("no_existe")


METRIC_TEMPLATE = """
from pypex.metrics.base import BaseMetric


class {cls}(BaseMetric):
    def __init__(self):
        super().__init__("{name}", "descubierta")
"""


@pytest.fixture
def metrics_package(tmp_path, monkeypatch):
    """Paquete de métricas temporal con módulos válidos, rotos y un subpaquete."""
    root = tmp_path / "fake_metrics_pkg"
    (root / "sub").mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "sub" / "__init__.py").write_text("")
    (root / "good.py").write_text(METRIC_TEMPLATE.format(cls="GoodMetric", name="good_metric"))
    (root / "sub" / "nested.py").write_text(
        METRIC_TEMPLATE.format(cls="NestedMetric", name="nested_metric")
    )
    (root / "bad_ctor.py").write_text(
        "from pypex.metrics.base import BaseMetric\n\n"
        "class BadCtorMetric(BaseMetric):\n"
        "    def __init__(self):\n"
        "        raise RuntimeError('ctor')\n"
    )
    (root / "missing_dep.py").write_text("import pypex_module_that_does_not_exist\n")
    (root / "explodes.py").write_text("raise RuntimeError('import time')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "fake_metrics_pkg"
    for name in [m for m in sys.modules if m.startswith("fake_metrics_pkg")]:
        del sys.modules[name]


class TestDiscoverMetricsErrors:
    def test_registers_valid_metrics_and_survives_broken_modules(
        self, empty_registry, metrics_package, caplog
    ):
        with caplog.at_level("WARNING", logger="pypex"):
            empty_registry.discover_metrics(metrics_package)

        assert sorted(empty_registry.get_available_metrics()) == ["good_metric", "nested_metric"]
        messages = "\n".join(r.getMessage() for r in caplog.records)
        assert "BadCtorMetric" in messages
        assert f"{metrics_package}.missing_dep" in messages
        assert f"{metrics_package}.explodes" in messages

    def test_unknown_package_is_logged_not_raised(self, empty_registry, caplog):
        with caplog.at_level("ERROR", logger="pypex"):
            empty_registry.discover_metrics("pypex_package_that_does_not_exist")

        assert empty_registry.get_available_metrics() == []
        assert any("No se pudo importar" in r.getMessage() for r in caplog.records)

    def test_module_instead_of_package_is_logged_not_raised(self, empty_registry, caplog):
        with caplog.at_level("ERROR", logger="pypex"):
            empty_registry.discover_metrics("pypex.metrics.base")

        assert empty_registry.get_available_metrics() == []
        assert any("Error general" in r.getMessage() for r in caplog.records)


def test_default_registration_conflict_is_logged(empty_registry, caplog):
    from pypex.metrics.registry import _register_default_metrics

    placeholder = DummyMetric("cyclomatic_complexity")
    empty_registry.register_metric(placeholder)

    with caplog.at_level("WARNING", logger="pypex"):
        _register_default_metrics(empty_registry)

    assert empty_registry.get_metric("cyclomatic_complexity") is placeholder
    assert any("métricas por defecto" in r.getMessage() for r in caplog.records)


def test_default_metrics_declare_their_own_thresholds():
    from pypex.metrics.registry import _default_metric_classes

    classes = _default_metric_classes()
    names = [metric_class.NAME for metric_class in classes]

    assert all(issubclass(metric_class, BaseMetric) for metric_class in classes)
    assert len(set(names)) == len(names) == 16
    assert all(metric_class.DEFAULT_THRESHOLDS for metric_class in classes)


def test_default_metrics_are_registered_in_declaration_order(empty_registry):
    from pypex.metrics.registry import _default_metric_classes, _register_default_metrics

    _register_default_metrics(empty_registry)

    expected = [metric_class.NAME for metric_class in _default_metric_classes()]
    assert empty_registry.get_available_metrics() == expected
