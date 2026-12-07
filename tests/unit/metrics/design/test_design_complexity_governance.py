"""Regresiones de iv(G): operadores booleanos que gobiernan llamadas y recorrido O(N)."""

import textwrap

import astroid
import pytest

from pypex.metrics.design import design_complexity as design_module
from pypex.metrics.design.design_complexity import DesignComplexityMetric, _call_containment
from pypex.parser.code_entities import Function


def _function(source: str) -> Function:
    module = astroid.parse(textwrap.dedent(source))
    node = [n for n in module.body if isinstance(n, astroid.nodes.FunctionDef)][-1]
    return Function(name=node.name, astroid_node=node)


class TestGoverningBoolOps:
    def setup_method(self):
        self.metric = DesignComplexityMetric()

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            # if +1 y el and que decide la llamada +1
            ("def f(a, b):\n    if a and b:\n        foo()\n", 3.0),
            # and/or encadenados: +2 operadores
            ("def f(a, b, c):\n    if a and b or c:\n        foo()\n", 4.0),
            # dentro de not (...) sigue siendo la condición
            ("def f(a, b):\n    if not (a and b):\n        foo()\n", 3.0),
            ("def f(a, b):\n    while a or b:\n        a = step()\n", 3.0),
            ("def f(a, b):\n    return foo() if a and b else 0\n", 3.0),
            # elif: cada condición gobierna su propia rama
            ("def f(a, b, c):\n    if a:\n        pass\n    elif b and c:\n        foo()\n", 4.0),
        ],
    )
    def test_boolop_in_governing_condition_counts(self, source, expected):
        assert self.metric.calculate_function(_function(source)) == expected

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            # sin llamadas: nada gobierna integración
            ("def f(a, b):\n    if a and b:\n        return 1\n", 1.0),
            ("def f(a, b):\n    x = a and b\n    foo(x)\n", 1.0),
            # el and que contiene la llamada cuenta por sí mismo
            ("def f(a):\n    x = a and foo()\n    return x\n", 2.0),
            # el and del cuerpo de un if no es su condición
            ("def f(a, b, c):\n    if a:\n        foo()\n        x = b and c\n", 2.0),
        ],
    )
    def test_boolop_outside_governing_condition(self, source, expected):
        assert self.metric.calculate_function(_function(source)) == expected

    def test_comprehension_filter_boolop_governs_call(self):
        func = _function(
            """
            def f(rows):
                return [g(x) for x in rows if x and x > 0]
            """
        )
        # filtro if +1 y su and +1
        assert self.metric.calculate_function(func) == 3.0

    def test_match_guard_boolop_governs_call(self):
        func = _function(
            """
            def f(value, a, b):
                match value:
                    case 1 if a and b:
                        foo()
                    case 1 | _:
                        bar()
            """
        )
        # case 1 +1, guarda +1, and de la guarda +1; ``1 | _`` es irrefutable
        assert self.metric.calculate_function(func) == 4.0

    def test_boolop_with_call_inside_governing_condition_counts_once(self):
        func = _function(
            """
            def f(a):
                if a and check():
                    foo()
            """
        )
        assert self.metric.calculate_function(func) == 3.0


class TestCallContainmentPass:
    def test_marks_each_subtree(self):
        node = astroid.extract_node(
            """
            def f(a):
                if a:
                    foo()
                x = a + 1
                def nested():
                    bar()
            """
        )
        contains = _call_containment(list(node.body))
        if_node, assign, nested = node.body
        assert contains[id(if_node)] is True
        assert contains[id(if_node.test)] is False
        assert contains[id(assign)] is False
        assert contains[id(nested)] is False

    def test_lambda_body_is_part_of_the_expression(self):
        node = astroid.extract_node("def f(a):\n    if a:\n        g = lambda: foo()\n")
        assert _call_containment(list(node.body))[id(node.body[0])] is True

    def test_function_traversal_is_linear(self, monkeypatch):
        """Cada nodo se visita un número constante de veces (antes era O(N²))."""
        lines = ["def f(a):"]
        indent = "    "
        for depth in range(30):
            lines.append(f"{indent * (depth + 1)}if a:")
        lines.append(f"{indent * 31}foo()")
        func = _function("\n".join(lines) + "\n")

        calls = 0
        original = design_module._call_containment

        def counting(roots):
            nonlocal calls
            calls += 1
            return original(roots)

        monkeypatch.setattr(design_module, "_call_containment", counting)
        assert DesignComplexityMetric().calculate_function(func) == 31.0
        assert calls == 1
