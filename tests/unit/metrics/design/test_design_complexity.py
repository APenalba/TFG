"""Tests unitarios para la métrica de Complejidad de Diseño.

Tests básicos pero robustos que verifican la funcionalidad core de la métrica.
"""

import textwrap
from unittest.mock import patch

import astroid
import pytest

from pypex.metrics.complexity.cyclomatic import CyclomaticComplexity
from pypex.metrics.design.design_complexity import DesignComplexityMetric
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, Function
from tests.unit.metrics.test_utils import TestEntityFactory


class TestDesignComplexityBasic:
    """Tests básicos para DesignComplexityMetric."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = DesignComplexityMetric()
        self.factory = TestEntityFactory()

    def test_metric_properties(self):
        """Verifica propiedades básicas de la métrica."""
        assert self.metric.name == "design_complexity"
        assert "iv(g)" in self.metric.description.lower()
        assert isinstance(self.metric.description, str)
        assert len(self.metric.description) > 10

    def test_get_default_thresholds(self):
        """Verifica umbrales por defecto."""
        thresholds = self.metric.get_default_thresholds()

        assert isinstance(thresholds, dict)
        assert "low" in thresholds
        assert "medium" in thresholds
        assert "high" in thresholds
        assert thresholds["low"] == 5.0
        assert thresholds["medium"] == 10.0
        assert thresholds["high"] == 20.0


def _functions(source: str) -> dict[str, Function]:
    """Parsea código real y devuelve las funciones de primer nivel por nombre."""
    module_node = astroid.parse(textwrap.dedent(source), module_name="sample")
    module = AstroidNodeVisitor(module_node, "").analyze()
    return {f.name: f for f in module.functions}


def _iv(source: str, name: str = "f") -> float:
    return DesignComplexityMetric().calculate_function(_functions(source)[name])


class TestDesignComplexityFunctions:
    """Tests para funciones: iv(G) = 1 + decisiones que contienen o gobiernan llamadas."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = DesignComplexityMetric()
        self.factory = TestEntityFactory()

    def test_function_without_ast_node_is_one(self):
        """Sin nodo AST no hay decisiones que contar: iv(G) = 1."""
        func = self.factory.create_simple_function("test_func")
        func.calls = ["func1", "func2", "func3"]

        assert self.metric.calculate_function(func) == 1.0

    def test_number_of_calls_alone_does_not_raise_it(self):
        """Muchas llamadas en secuencia siguen siendo iv(G) = 1."""
        assert _iv("def f():\n    a()\n    b()\n    c()\n    d()\n") == 1.0

    def test_empty_function(self):
        assert _iv("def f():\n    pass\n") == 1.0

    def test_if_without_calls_is_ignored(self):
        assert _iv("def f(x):\n    if x > 0:\n        return 1\n    return 2\n") == 1.0

    def test_if_with_call_in_body(self):
        assert _iv("def f(x):\n    if x:\n        g()\n") == 2.0

    def test_if_with_call_in_condition(self):
        assert _iv("def f(x):\n    if g(x):\n        return 1\n") == 2.0

    def test_elif_chain_counts_each_governing_branch(self):
        src = """
        def f(x):
            if x == 1:
                a()
            elif x == 2:
                b()
            else:
                return 0
        """
        # if externo (contiene a() y b()) + elif (contiene b()) = 2 decisiones
        assert _iv(src) == 3.0

    def test_elif_without_calls_is_not_counted(self):
        src = """
        def f(x):
            if x == 1:
                a()
            elif x == 2:
                return 2
            else:
                return 0
        """
        assert _iv(src) == 2.0

    def test_ifexp(self):
        assert _iv("def f(x):\n    return g() if x else 0\n") == 2.0
        assert _iv("def f(x):\n    return 1 if x else 0\n") == 1.0

    @pytest.mark.parametrize(
        "src",
        [
            "def f(xs):\n    for x in xs:\n        g(x)\n",
            "def f(xs):\n    while g():\n        pass\n",
        ],
    )
    def test_loops_with_calls(self, src):
        assert _iv(src) == 2.0

    def test_async_for_with_call(self):
        src = "async def f(xs):\n    async for x in xs:\n        g(x)\n"
        assert _iv(src) == 2.0

    def test_loop_without_calls_is_ignored(self):
        assert _iv("def f(xs):\n    t = 0\n    for x in xs:\n        t += x\n") == 1.0

    def test_try_counts_handlers_when_body_has_calls(self):
        src = """
        def f():
            try:
                g()
            except ValueError:
                pass
            except KeyError:
                pass
        """
        assert _iv(src) == 3.0

    def test_try_counts_only_handlers_with_calls_when_body_has_none(self):
        src = """
        def f(d):
            try:
                x = d["a"]
            except KeyError:
                log()
            except ValueError:
                pass
        """
        assert _iv(src) == 2.0

    def test_try_without_calls_is_ignored(self):
        src = "def f(d):\n    try:\n        x = d['a']\n    except KeyError:\n        pass\n"
        assert _iv(src) == 1.0

    def test_boolop_with_call(self):
        assert _iv("def f(a, b):\n    return g(a) and b and a\n") == 3.0

    def test_boolop_without_call(self):
        assert _iv("def f(a, b):\n    return a and b\n") == 1.0

    def test_comprehension_filters_with_calls(self):
        src = "def f(xs):\n    return [g(x) for x in xs if x if x > 1]\n"
        assert _iv(src) == 3.0

    def test_comprehension_without_calls_is_ignored(self):
        assert _iv("def f(xs):\n    return [x for x in xs if x]\n") == 1.0

    @pytest.mark.parametrize(
        "src",
        [
            "def f(xs):\n    return {g(x) for x in xs if x}\n",
            "def f(xs):\n    return {x: g(x) for x in xs if x}\n",
            "def f(xs):\n    return list(g(x) for x in xs if x)\n",
        ],
    )
    def test_other_comprehensions_with_calls(self, src):
        # Cada comprensión con llamadas aporta su único filtro `if` (+1).
        assert _iv(src) == 2.0

    def test_match_cases(self):
        src = """
        def f(x):
            match x:
                case 1:
                    a()
                case 2 if g(x):
                    b()
                case _:
                    c()
        """
        # case 1: +1; case 2 con guarda: +1 (patrón) +1 (guarda); case _ irrefutable: +0
        assert _iv(src) == 4.0

    def test_match_case_without_calls_is_ignored(self):
        src = """
        def f(x):
            match x:
                case 1:
                    return 1
                case _:
                    return 2
        """
        assert _iv(src) == 1.0

    def test_nested_function_is_not_traversed(self):
        src = """
        def f(x):
            def inner(y):
                if y:
                    g()
            return inner
        """
        assert _iv(src) == 1.0

    def test_nested_class_is_not_traversed(self):
        src = """
        def f(x):
            class K:
                def m(self, y):
                    if y:
                        g()
            return K
        """
        assert _iv(src) == 1.0

    def test_call_inside_nested_function_does_not_make_outer_decision_count(self):
        src = """
        def f(x):
            if x:
                def inner():
                    g()
        """
        assert _iv(src) == 1.0

    def test_lambda_root(self):
        module = astroid.parse("fn = lambda x: g(x) if x else 0\n")
        lam = module.body[0].value
        func = Function(name="<lambda>", is_lambda=True)
        func.astroid_node = lam
        assert self.metric.calculate_function(func) == 2.0

    def test_async_function(self):
        assert _iv("async def f(x):\n    if x:\n        await g()\n") == 2.0

    def test_iv_is_bounded_by_cyclomatic_complexity(self):
        src = """
        def f(xs, d):
            total = 0
            for x in xs:
                if x > 0 and d.get(x):
                    total += x
                elif x < -10:
                    continue
                else:
                    total -= 1
            try:
                send(total)
            except OSError:
                pass
            return [y for y in xs if y] if total else None
        """
        func = _functions(src)["f"]
        iv = self.metric.calculate_function(func)
        cyclomatic = CyclomaticComplexity().calculate_function(func)
        assert 1.0 <= iv <= cyclomatic

    def test_returns_float(self):
        assert isinstance(_iv("def f():\n    pass\n"), float)


class TestDesignComplexityClasses:
    """Tests para clases."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = DesignComplexityMetric()
        self.factory = TestEntityFactory()

    def test_empty_class(self):
        """Test clase vacía."""
        cls = Class(name="EmptyClass")
        cls.methods = []

        result = self.metric.calculate_class(cls)

        assert isinstance(result, dict)
        assert "average" in result
        assert "max" in result
        assert "method_count" in result
        assert "methods_with_calls" in result

        assert result["average"] == 0.0
        assert result["max"] == 0.0
        assert result["method_count"] == 0.0
        assert result["methods_with_calls"] == 0.0

    def test_class_with_simple_methods(self):
        """Test clase con métodos sin AST (iv(G) = 1)."""
        method1 = self.factory.create_simple_function("method1")
        method1.calls = ["call1"]
        method2 = self.factory.create_simple_function("method2")
        method2.calls = []

        cls = Class(name="TestClass")
        cls.methods = [method1, method2]

        result = self.metric.calculate_class(cls)

        assert isinstance(result, dict)
        assert result["method_count"] == 2.0
        assert result["average"] == 1.0
        assert result["max"] == 1.0
        assert result["methods_with_calls"] == 0.0

    def test_class_statistics_with_real_methods(self):
        module_node = astroid.parse(
            textwrap.dedent(
                """
                class C:
                    def plain(self):
                        return 1
                    def orchestrates(self, xs):
                        for x in xs:
                            if self.ok(x):
                                self.save(x)
                    def ok(self, x):
                        return x
                    def save(self, x):
                        return x
                """
            ),
            module_name="sample",
        )
        cls = AstroidNodeVisitor(module_node, "").analyze().classes[0]
        result = self.metric.calculate_class(cls)
        assert result["method_count"] == 4.0
        assert result["max"] == 3.0
        assert result["average"] == pytest.approx((1 + 3 + 1 + 1) / 4)
        assert result["methods_with_calls"] == 1.0


class TestDesignComplexityModulesAndProjects:
    """Tests para módulos y proyectos."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = DesignComplexityMetric()
        self.factory = TestEntityFactory()

    def test_module_returns_none(self):
        """Test que módulos devuelven None."""
        module = self.factory.create_module_with_entities()

        result = self.metric.calculate_module(module)

        assert result is None

    def test_project_returns_none(self):
        """Test que proyectos devuelven None."""
        project = self.factory.create_project_with_modules()

        result = self.metric.calculate_project(project)

        assert result is None


class TestDesignComplexityEdgeCases:
    """Tests para casos especiales."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = DesignComplexityMetric()
        self.factory = TestEntityFactory()

    def test_get_aggregated_value_function(self):
        """Test get_aggregated_value para función."""
        func = self.factory.create_simple_function("test_func")
        func.calls = ["call1", "call2"]

        aggregated = self.metric.get_aggregated_value(func)
        expected = self.metric.calculate_function(func)

        assert aggregated == expected

    def test_get_aggregated_value_class(self):
        """Test get_aggregated_value para clase."""
        method = self.factory.create_simple_function("method")
        method.calls = ["call1"]
        cls = Class(name="TestClass")
        cls.methods = [method]

        aggregated = self.metric.get_aggregated_value(cls)

        assert isinstance(aggregated, float)
        assert aggregated >= 0.0

    def test_get_aggregated_value_module(self):
        """Test get_aggregated_value para módulo."""
        module = self.factory.create_module_with_entities()

        aggregated = self.metric.get_aggregated_value(module)

        assert aggregated == 0.0  # Módulos devuelven None, agregado es 0.0

    def test_interpret_design_complexity(self):
        """Test función de interpretación."""
        interpretation = self.metric.interpret(10.0)

        assert isinstance(interpretation, str)
        assert len(interpretation) > 0

    @pytest.mark.parametrize(
        "value,expected",
        [
            (1.0, "Baja"),
            (4.0, "Baja"),
            (5.0, "Media"),
            (9.0, "Media"),
            (10.0, "Alta"),
            (19.0, "Alta"),
            (20.0, "Muy Alta"),
        ],
    )
    def test_interpret_calibrated_boundaries(self, value, expected):
        """Escala de McCabe: orquestar unas pocas llamadas (iv(G) 5-9) no es complejidad alta."""
        from pypex.metrics.thresholds import ThresholdConfig

        with patch("pypex.metrics.base.get_threshold_config", return_value=ThresholdConfig()):
            assert self.metric.interpret(value) == expected


if __name__ == "__main__":
    pytest.main([__file__])
