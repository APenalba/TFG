"""Tests de la memoización acotada de cálculos en MetricsEngine."""

import contextlib
import gc
import weakref
from collections import Counter
from pathlib import Path

import pytest

from pypex.core._file_analysis import build_module_entity
from pypex.metrics import _memo
from pypex.metrics import engine as engine_module
from pypex.metrics._memo import memoization_active, memoization_scope, memoized_calculation
from pypex.metrics.base import BaseMetric
from pypex.metrics.engine import MetricsEngine
from pypex.metrics.registry import get_registry
from pypex.parser.ast_parser import ASTParser
from pypex.parser.code_entities import Class, Function, Module, Project

PYPEX_ROOT = Path(__file__).resolve().parents[3] / "pypex"


class CountingMetric(BaseMetric):
    """Métrica que cuenta cuántas veces se ejecuta cada cálculo y entidad.

    Como las métricas reales, la clase, el módulo y el proyecto se agregan volviendo
    a calcular sus funciones (incluso dos veces), para provocar recálculos.
    """

    NAME = "counting"
    DESCRIPTION = "Cuenta ejecuciones"
    DEFAULT_THRESHOLDS = {"low": 1.0, "medium": 2.0, "high": 3.0}

    def __init__(self, name: str = "counting", offset: float = 0.0):
        super().__init__(name)
        self.offset = offset
        self.calls: Counter[tuple[str, int]] = Counter()

    def executions(self, kind: str) -> list[int]:
        """Número de ejecuciones de cada entidad para un tipo de cálculo."""
        return [count for (call_kind, _), count in self.calls.items() if call_kind == kind]

    def calculate_function(self, function: Function) -> dict[str, float] | None:
        self.calls["function", id(function)] += 1
        return {"size": float(function.line_end - function.line_start) + self.offset}

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        self.calls["class", id(cls)] += 1
        sizes = [self.calculate_function(method)["size"] for method in cls.methods]
        largest = max((self.calculate_function(m)["size"] for m in cls.methods), default=0)
        return {"total": sum(sizes), "max": largest}

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        self.calls["module", id(module)] += 1
        functions = [*module.functions, *(m for cls in module.classes for m in cls.methods)]
        total = sum(self.calculate_function(function)["size"] for function in functions)
        classes = sum(self.calculate_class(cls)["total"] for cls in module.classes)
        return {"total": total, "classes": classes}

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        totals = [self.calculate_module(module)["total"] for module in project.modules]
        largest = max((self.calculate_module(m)["total"] for m in project.modules), default=0)
        return {"total": sum(totals), "max": largest}


def _method(name: str, start: int, end: int) -> Function:
    return Function(name=name, line_start=start, line_end=end, is_method=True)


def _module(name: str = "m") -> Module:
    cls = Class(name="C", methods=[_method("a", 1, 4), _method("b", 5, 11)])
    function = Function(name="f", line_start=20, line_end=23)
    return Module(name=name, functions=[function], classes=[cls])


@pytest.fixture
def metric() -> CountingMetric:
    return CountingMetric()


@pytest.fixture
def engine(metric: CountingMetric) -> MetricsEngine:
    return MetricsEngine(specific_metrics=[metric])


class TestSingleExecution:
    """(a) Cada método se calcula una sola vez por ámbito."""

    def test_class_analysis_computes_each_method_once(self, engine, metric):
        cls = _module().classes[0]

        result = engine.calculate_all_for_class(cls)

        assert metric.executions("function") == [1, 1]
        assert result.metrics.metrics["counting"] == {"total": 9.0, "max": 6.0}
        assert [child.metrics.metrics["counting"] for child in result.children] == [
            {"size": 3.0},
            {"size": 6.0},
        ]

    def test_module_entities_compute_each_function_once(self, engine, metric):
        engine.get_entities_from_module(_module())

        assert metric.executions("function") == [1, 1, 1]
        assert metric.executions("class") == [1]

    def test_module_metrics_compute_each_entity_once(self, engine, metric):
        result = engine.calculate_all_for_module(_module())

        assert result.metrics["counting"] == {"total": 12.0, "classes": 9.0}
        assert metric.executions("function") == [1, 1, 1]
        assert metric.executions("class") == [1]

    def test_project_metrics_compute_each_module_once(self, engine, metric):
        project = Project(name="p", modules=[_module("m1"), _module("m2")])

        result = engine.calculate_all_for_project(project)

        assert result.metrics["counting"] == {"total": 24.0, "max": 12.0}
        assert metric.executions("module") == [1, 1]
        assert metric.executions("function") == [1] * 6

    def test_explicit_scope_shares_cache_between_engine_calls(self, engine, metric):
        module = _module()

        with engine.memoization_scope():
            engine.calculate_all_for_module(module)
            engine.get_entities_from_module(module)
            assert memoization_active()

        assert metric.executions("function") == [1, 1, 1]
        assert metric.executions("class") == [1]
        assert not memoization_active()

    def test_without_scope_every_call_recomputes(self, engine, metric):
        cls = _module().classes[0]

        engine.calculate_all(cls)
        engine.calculate_all(cls.methods[0])

        # Sin ámbito el comportamiento es el de siempre: 2 + 1 cálculos de «a».
        assert sorted(metric.executions("function")) == [2, 3]

    def test_metric_instances_do_not_share_cache(self):
        first, second = CountingMetric("first"), CountingMetric("second", offset=100.0)
        engine = MetricsEngine(specific_metrics=[first, second])
        method = _method("a", 1, 4)

        result = engine.calculate_all_for_class(Class(name="C", methods=[method]))

        assert result.children[0].metrics.metrics == {
            "first": {"size": 3.0},
            "second": {"size": 103.0},
        }
        assert first.executions("function") == second.executions("function") == [1]

    def test_real_metrics_compute_each_method_once(self, monkeypatch):
        cyclomatic = get_registry().get_metric("cyclomatic_complexity")
        calls: Counter[int] = Counter()
        original = type(cyclomatic).calculate_function.__wrapped__

        def counting(self, function):
            calls[id(function)] += 1
            return original(self, function)

        monkeypatch.setattr(type(cyclomatic), "calculate_function", memoized_calculation(counting))
        module = _parse_module(PYPEX_ROOT / "metrics" / "engine.py")

        MetricsEngine(specific_metrics=[cyclomatic]).get_entities_from_module(module)

        assert calls and set(calls.values()) == {1}


class TestScopeLifetime:
    """(b) La caché se vacía al salir del ámbito: sin fugas ni valores obsoletos."""

    def test_mutated_entity_is_recomputed_in_next_run(self, engine):
        cls = _module().classes[0]
        first = engine.calculate_all_for_class(cls)

        cls.methods[0].line_end = 30
        second = engine.calculate_all_for_class(cls)

        assert first.children[0].metrics.metrics["counting"] == {"size": 3.0}
        assert second.children[0].metrics.metrics["counting"] == {"size": 29.0}
        assert second.metrics.metrics["counting"] == {"total": 35.0, "max": 29.0}

    def test_cache_is_cleared_and_deactivated_after_run(self, engine, monkeypatch):
        caches: list[dict] = []
        real_scope = _memo.memoization_scope

        @contextlib.contextmanager
        def spying_scope():
            with real_scope():
                caches.append(_memo._ACTIVE_CACHE.get())
                yield

        monkeypatch.setattr(engine_module, "memoization_scope", spying_scope)

        engine.get_entities_from_module(_module())

        assert caches and all(cache == {} for cache in caches)
        assert _memo._ACTIVE_CACHE.get() is None

    def test_entities_are_not_retained_after_run(self, engine):
        module = _module()
        refs = [weakref.ref(entity) for entity in (module, *module.classes, *module.functions)]

        engine.calculate_all_for_module(module)
        engine.get_entities_from_module(module)
        del module
        gc.collect()

        assert all(ref() is None for ref in refs)

    def test_scope_is_closed_when_body_raises(self):
        with pytest.raises(RuntimeError), memoization_scope():
            assert memoization_active()
            raise RuntimeError("boom")

        assert not memoization_active()

    def test_nested_scope_keeps_outer_cache_until_outer_exits(self, metric):
        method = _method("a", 1, 4)

        with memoization_scope():
            with memoization_scope():
                metric.calculate_function(method)
            assert memoization_active()
            metric.calculate_function(method)

        assert metric.executions("function") == [1]
        metric.calculate_function(method)
        assert metric.executions("function") == [2]

    def test_failures_are_not_memoized(self):
        class FlakyMetric(CountingMetric):
            def calculate_function(self, function):
                self.calls["function", id(function)] += 1
                if self.calls["function", id(function)] == 1:
                    raise RuntimeError("primer intento")
                return 1.0

        metric = FlakyMetric()
        method = _method("a", 1, 4)

        with memoization_scope():
            with pytest.raises(RuntimeError):
                metric.calculate_function(method)
            assert metric.calculate_function(method) == 1.0

    def test_cached_results_are_independent_copies(self, metric):
        method = _method("a", 1, 4)

        with memoization_scope():
            first = metric.calculate_function(method)
            first["size"] = -1.0
            second = metric.calculate_function(method)
            second["size"] = -2.0
            third = metric.calculate_function(method)

        assert third == {"size": 3.0}
        assert metric.executions("function") == [1]

    def test_nested_containers_are_copied(self):
        original = {"values": [1.0, {"inner": 2.0}], "scalar": 3.0}

        copied = _memo._copy_result(original)

        assert copied == original
        assert copied["values"] is not original["values"]
        assert copied["values"][1] is not original["values"][1]


class TestWrapping:
    def test_only_concrete_calculations_are_wrapped(self):
        for name in _memo.MEMOIZED_METHODS:
            method = getattr(CountingMetric, name)
            assert getattr(method, "__pypex_memoized__", False), name
        assert not hasattr(CountingMetric.calculate_project, "__pypex_memoized__")
        assert not hasattr(CountingMetric.calculate, "__pypex_memoized__")

    def test_wrapping_is_idempotent_and_keeps_metadata(self):
        wrapped = CountingMetric.calculate_function
        assert memoized_calculation(wrapped) is wrapped
        assert wrapped.__name__ == "calculate_function"
        assert wrapped.__wrapped__.__qualname__ == "CountingMetric.calculate_function"


def _parse_module(path: Path) -> Module:
    module = build_module_entity(ASTParser(), path, path.read_text(encoding="utf-8"))
    assert module is not None
    return module


def _analyze(engine: MetricsEngine, modules: list[Module]) -> list:
    results: list = []
    for module in modules:
        results.append(engine.calculate_all_for_module(module))
        results.extend(engine.get_entities_from_module(module))
    results.append(engine.calculate_all_for_project(Project(name="p", modules=modules)))
    return results


class TestExactIdentity:
    """(c) Con todas las métricas registradas los resultados son idénticos bit a bit."""

    @pytest.mark.parametrize(
        "relative_paths",
        [
            ("metrics/engine.py", "metrics/base.py", "metrics/_memo.py"),
            ("metrics/complexity/halstead.py", "metrics/coupling/fan_in_out.py"),
            ("metrics/coupling/advanced_coupling.py", "metrics/cohesion/lcom4.py"),
        ],
    )
    def test_memoized_results_match_unmemoized(self, monkeypatch, relative_paths):
        modules = [_parse_module(PYPEX_ROOT / path) for path in relative_paths]
        engine = MetricsEngine()

        memoized = _analyze(engine, modules)
        monkeypatch.setattr(engine_module, "memoization_scope", contextlib.nullcontext)
        plain = _analyze(engine, modules)

        assert memoized == plain
        assert repr(memoized) == repr(plain)
