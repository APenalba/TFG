"""Tests de la métrica ABC (Assignments, Branches, Conditions)."""

import math

import pytest

from pypex.metrics import ABCMetric as ExportedABCMetric
from pypex.metrics.complexity import ABCMetric as PackageABCMetric
from pypex.metrics.complexity.abc_metric import ABCMetric
from pypex.metrics.registry import get_registry
from pypex.parser.code_entities import Class, Function, Module
from tests.unit.metrics.test_utils import TestEntityFactory


@pytest.fixture
def metric() -> ABCMetric:
    """Métrica ABC registrada para que sus umbrales por defecto se resuelvan.

    Aún no está entre las métricas por defecto del registro; el fixture autouse de
    ``tests/conftest.py`` restaura el registro tras cada test.
    """
    instance = ABCMetric()
    get_registry().register_metric(instance)
    return instance


def _abc(metric: ABCMetric, code: str, name: str = "f") -> dict[str, float]:
    return metric.calculate_function(TestEntityFactory.create_function_from_code(code, name))


def _vector(result: dict[str, float]) -> tuple[float, float, float]:
    return result["assignments"], result["branches"], result["conditions"]


class TestABCMetricIdentity:
    def test_name_description_and_thresholds(self, metric):
        assert metric.name == "abc_metric"
        assert "asignaciones" in metric.description.lower()
        assert metric.get_default_thresholds() == {"low": 15.0, "medium": 30.0, "high": 60.0}

    def test_exported_from_packages(self):
        assert ExportedABCMetric is ABCMetric
        assert PackageABCMetric is ABCMetric

    def test_not_yet_a_default_metric(self):
        # Se registrará en ``_DEFAULT_METRICS`` en un cambio aparte
        from pypex.metrics.registry import _DEFAULT_METRICS

        assert all(class_name != "ABCMetric" for _, class_name in _DEFAULT_METRICS)

    def test_registered_thresholds_drive_interpretation(self, metric):
        assert metric.get_thresholds() == {"low": 15.0, "medium": 30.0, "high": 60.0}


class TestABCMetricFunction:
    def test_empty_function(self, metric):
        result = _abc(metric, "def f():\n    pass\n")
        assert result == {
            "assignments": 0.0,
            "branches": 0.0,
            "conditions": 0.0,
            "magnitude": 0.0,
        }

    def test_all_values_are_pure_floats(self, metric):
        result = _abc(metric, "def f(x):\n    y = g(x)\n    return y > 1\n")
        assert set(result) == {"assignments", "branches", "conditions", "magnitude"}
        assert all(type(value) is float for value in result.values())

    def test_docstring_example(self, metric):
        code = """
def f(items):
    total = 0
    for item in items:
        if item.price > 10:
            total += item.price
    return round(total, 2)
"""
        result = _abc(metric, code)
        assert _vector(result) == (2.0, 1.0, 3.0)
        assert result["magnitude"] == 3.74

    def test_magnitude_is_rounded_euclidean_norm(self, metric):
        code = "def f():\n    a = 1\n    b = 2\n    g()\n"
        result = _abc(metric, code)
        assert _vector(result) == (2.0, 1.0, 0.0)
        assert result["magnitude"] == round(math.sqrt(5), 2) == 2.24

    def test_no_ast_node_returns_zero_vector(self, metric):
        result = metric.calculate_function(Function(name="f"))
        assert result == dict.fromkeys(("assignments", "branches", "conditions", "magnitude"), 0.0)


class TestABCAssignments:
    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("x = 1", 1.0),
            ("a = b = 1", 2.0),
            ("a, b = 1, 2", 1.0),
            ("x = 0\n    x += 1\n    x -= 1\n    x *= 2", 4.0),
            ("x: int", 0.0),
            ("x: int = 0", 1.0),
            ("self.attr = 1", 1.0),
            ("items[0] = 1", 1.0),
            ("print(y := 3)", 1.0),
        ],
    )
    def test_assignment_operators(self, metric, body, expected):
        assert _abc(metric, f"def f(self, items):\n    {body}\n")["assignments"] == expected

    def test_bindings_that_are_not_assignments(self, metric):
        code = """
def f(items):
    for item in items:
        pass
    with open("x") as handle:
        pass
    try:
        pass
    except ValueError as error:
        pass
    import os
"""
        assert _abc(metric, code)["assignments"] == 0.0


class TestABCBranches:
    def test_each_call_is_a_branch(self, metric):
        code = """
def f(data):
    result = process(data)
    obj = MyClass()
    obj.method().chain()
    return len(str(result))
"""
        assert _abc(metric, code)["branches"] == 6.0

    def test_calls_in_decorators_and_defaults_are_not_counted(self, metric):
        code = """
@decorator()
def f(x=compute()):
    return x
"""
        assert _abc(metric, code)["branches"] == 0.0

    def test_calls_inside_lambdas_count(self, metric):
        code = "def f(items):\n    return sorted(items, key=lambda i: abs(i))\n"
        assert _abc(metric, code)["branches"] == 2.0


class TestABCConditions:
    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("return a == b", 1.0),
            ("return a < b < c", 2.0),
            ("return a in b and a is not None", 3.0),
            ("return a and b and c", 2.0),
            ("return a or b", 1.0),
            ("return a if b else c", 1.0),
            ("return [x for x in a if x if not x]", 2.0),
            ("return [x for x in a]", 0.0),
        ],
    )
    def test_expression_conditions(self, metric, body, expected):
        assert _abc(metric, f"def f(a, b, c):\n    {body}\n")["conditions"] == expected

    def test_if_elif_else(self, metric):
        code = """
def f(a):
    if a:
        pass
    elif a:
        pass
    else:
        pass
"""
        # if + elif; else no suma
        assert _abc(metric, code)["conditions"] == 2.0

    def test_loops(self, metric):
        code = """
async def f(a):
    for x in a:
        pass
    async for y in a:
        pass
    while a:
        pass
"""
        assert _abc(metric, code)["conditions"] == 3.0

    def test_try_and_each_handler(self, metric):
        code = """
def f():
    try:
        pass
    except ValueError:
        pass
    except (TypeError, KeyError):
        pass
    else:
        pass
    finally:
        pass
"""
        assert _abc(metric, code)["conditions"] == 3.0

    def test_try_star(self, metric):
        code = """
def f():
    try:
        pass
    except* ValueError:
        pass
"""
        assert _abc(metric, code)["conditions"] == 2.0

    def test_match_cases_and_guards(self, metric):
        code = """
def f(command):
    match command:
        case "go":
            pass
        case [x] if x:
            pass
        case _:
            pass
"""
        # match + 3 case + 1 guarda
        assert _abc(metric, code)["conditions"] == 5.0


class TestABCScope:
    def test_nested_definitions_are_excluded(self, metric):
        code = """
def f():
    x = 1
    def inner():
        y = compute()
        if y > 1:
            return y
    class Local:
        z = make()
    return x
"""
        assert _vector(_abc(metric, code)) == (1.0, 0.0, 0.0)

    def test_lambda_body_counts(self, metric):
        code = "def f(a):\n    g = lambda x: x > 0 and x < 10\n"
        assert _vector(_abc(metric, code)) == (1.0, 0.0, 3.0)


def _method(code: str, name: str) -> Function:
    method = TestEntityFactory.create_function_from_code(code, name)
    method.is_method = True
    return method


class TestABCClass:
    CODE = """
class C:
    def small(self):
        return 1

    def medium(self, a):
        x = a
        if x > 1:
            return g(x)

    def large(self, a):
        total = 0
        for i in a:
            if i > 0 and i < 10:
                total += f(i)
        return total
"""

    def _class(self) -> Class:
        cls = Class(name="C")
        cls.methods = [_method(self.CODE, name) for name in ("small", "medium", "large")]
        return cls

    def test_class_statistics(self, metric):
        cls = self._class()
        magnitudes = [metric.calculate_function(m)["magnitude"] for m in cls.methods]
        result = metric.calculate_class(cls)

        assert set(result) == {"average", "max", "total", "method_count", "high_abc_methods"}
        assert result["total"] == pytest.approx(sum(magnitudes))
        assert result["average"] == pytest.approx(sum(magnitudes) / 3)
        assert result["max"] == max(magnitudes)
        assert result["method_count"] == 3.0
        assert result["high_abc_methods"] == 0.0
        assert all(type(value) is float for value in result.values())

    def test_high_abc_methods_use_medium_threshold(self, metric):
        body = "\n".join(f"    v{i} = call{i}(v{i})" for i in range(25))
        big = _method(f"def big(self):\n{body}\n", "big")
        assert metric.calculate_function(big)["magnitude"] >= 30.0

        cls = Class(name="C", methods=[big, _method(self.CODE, "small")])
        assert metric.calculate_class(cls)["high_abc_methods"] == 1.0

    def test_class_without_methods(self, metric):
        assert metric.calculate_class(Class(name="Empty")) == dict.fromkeys(
            ("average", "max", "total", "method_count", "high_abc_methods"), 0.0
        )

    def test_dispatch_through_calculate(self, metric):
        cls = self._class()
        assert metric.calculate(cls) == metric.calculate_class(cls)
        assert metric.calculate(cls.methods[0]) == metric.calculate_function(cls.methods[0])

    def test_module_and_project_do_not_apply(self, metric):
        assert metric.calculate(Module(name="m")) is None


class TestABCAggregation:
    def test_function_aggregates_to_magnitude(self, metric):
        result = {"assignments": 3.0, "branches": 4.0, "conditions": 0.0, "magnitude": 5.0}
        assert metric.aggregate_result(result, "function") == 5.0
        assert metric.aggregate_result(result, "method") == 5.0

    def test_class_aggregates_to_max_not_total(self, metric):
        result = {
            "average": 4.0,
            "max": 9.0,
            "total": 12.0,
            "method_count": 3.0,
            "high_abc_methods": 0.0,
        }
        assert metric.aggregate_result(result, "class") == 9.0

    def test_none_and_numbers(self, metric):
        assert metric.aggregate_result(None) is None
        assert metric.aggregate_result(7.0) == 7.0

    def test_get_aggregated_value(self, metric):
        func = TestEntityFactory.create_function_from_code(
            "def f():\n    a = 1\n    b = 2\n    c = 3\n    g()\n", "f"
        )
        # A = 3, B = 1, C = 0
        assert metric.get_aggregated_value(func) == round(math.sqrt(10), 2)
