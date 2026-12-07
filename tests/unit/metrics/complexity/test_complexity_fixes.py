"""Regresiones de Halstead, complejidad esencial, ciclomática y cognitiva."""

import textwrap

import astroid
import pytest

from pypex.metrics._ast_utils import is_irrefutable_pattern
from pypex.metrics.complexity.cognitive import CognitiveComplexity
from pypex.metrics.complexity.cyclomatic import CyclomaticComplexity
from pypex.metrics.complexity.essential_complexity import (
    EssentialComplexityMetric,
    _tail_return_ids,
)
from pypex.metrics.complexity.halstead import HalsteadMetric
from pypex.parser.code_entities import Function


def _function(source: str) -> Function:
    """Función con el nodo de la última definición de ``source``."""
    module = astroid.parse(textwrap.dedent(source))
    node = [n for n in module.body if isinstance(n, astroid.nodes.FunctionDef)][-1]
    return Function(name=node.name, astroid_node=node)


class TestHalsteadAggregate:
    RESULT = {
        "volume": 40.0,
        "avg_volume": 25.0,
        "difficulty": 3.0,
        "effort": 120.0,
        "time": 6.7,
        "bugs": 0.01,
    }

    @pytest.mark.parametrize("entity_type", ["function", "method"])
    def test_functions_and_methods_use_volume(self, entity_type):
        assert HalsteadMetric.aggregate_result(self.RESULT, entity_type) == 40.0

    @pytest.mark.parametrize("entity_type", ["class", "module", "project", None])
    def test_containers_use_average_volume(self, entity_type):
        assert HalsteadMetric.aggregate_result(self.RESULT, entity_type) == 25.0

    def test_method_result_without_avg_volume_never_sums_components(self):
        result = {"volume": 12.0, "difficulty": 2.0, "effort": 24.0, "time": 1.3}
        assert HalsteadMetric.aggregate_result(result, "method") == 12.0
        assert HalsteadMetric.aggregate_result(result, "class") == 12.0

    def test_scalar_and_missing(self):
        assert HalsteadMetric.aggregate_result(7, "method") == 7.0
        assert HalsteadMetric.aggregate_result(None, "method") is None


class TestEssentialComplexity:
    def setup_method(self):
        self.metric = EssentialComplexityMetric()

    def test_yield_and_yield_from_are_structured(self):
        func = _function(
            """
            def gen(items):
                for item in items:
                    yield item
                yield from items
                x = yield
            """
        )
        assert self.metric.calculate_function(func) == 1.0

    def test_try_body_return_is_not_tail_with_else(self):
        func = _function(
            """
            def f(x):
                try:
                    return parse(x)
                except ValueError:
                    return None
                else:
                    log(x)
            """
        )
        # El return del try salta el else; el del except es final
        assert self.metric.calculate_function(func) == 2.0

    def test_try_returns_are_not_tail_with_finally(self):
        func = _function(
            """
            def f(x):
                try:
                    return parse(x)
                except ValueError:
                    return None
                finally:
                    cleanup()
            """
        )
        # Con finally, el último código que se ejecuta es el del finally
        assert self.metric.calculate_function(func) == 3.0

    def test_return_in_finally_is_tail(self):
        func = _function(
            """
            def f(x):
                try:
                    parse(x)
                finally:
                    return x
            """
        )
        assert self.metric.calculate_function(func) == 1.0

    def test_plain_try_except_returns_are_tail(self):
        func = _function(
            """
            def f(x):
                try:
                    return parse(x)
                except ValueError:
                    return None
            """
        )
        assert self.metric.calculate_function(func) == 1.0

    def test_try_else_return_is_tail(self):
        func = _function(
            """
            def f(x):
                try:
                    value = parse(x)
                except ValueError:
                    return None
                else:
                    return value
            """
        )
        assert self.metric.calculate_function(func) == 1.0

    def test_tail_returns_are_collected_once(self):
        node = astroid.extract_node(
            """
            def f(x):
                if x:
                    return 1
                for i in x:
                    return i
                with ctx():
                    if x > 1:
                        return 2
                    else:
                        return 3
            """
        )
        returns = list(node.nodes_of_class(astroid.nodes.Return))
        tail = _tail_return_ids(node.body)
        assert [id(r) in tail for r in returns] == [False, False, True, True]

    def test_nested_definitions_are_ignored(self):
        func = _function(
            """
            def outer():
                def inner():
                    for x in []:
                        break
                    raise ValueError
                return inner
            """
        )
        assert self.metric.calculate_function(func) == 1.0


class TestIrrefutablePatterns:
    @pytest.mark.parametrize(
        ("pattern", "expected"),
        [
            ("_", True),
            ("name", True),
            ("1 | _", True),
            ("(_ as whole)", True),
            ("(1 | 2) as num", False),
            ("1 | 2", False),
            ("[_, *rest]", False),
            ("Point(x=0)", False),
        ],
    )
    def test_patterns(self, pattern, expected):
        node = astroid.extract_node(
            f"""
            match value:
                case {pattern}:
                    pass
            """
        )
        assert is_irrefutable_pattern(node.cases[0].pattern) is expected


class TestCyclomaticMatch:
    def setup_method(self):
        self.metric = CyclomaticComplexity()

    def test_or_pattern_with_wildcard_is_irrefutable(self):
        func = _function(
            """
            def f(value):
                match value:
                    case 0:
                        return "zero"
                    case 1 | _:
                        return "other"
            """
        )
        assert self.metric.calculate_function(func) == 2.0

    def test_guards_count_even_on_irrefutable_cases(self):
        func = _function(
            """
            def f(value):
                match value:
                    case int() if value > 0:
                        return "positive"
                    case _ if value is None:
                        return "none"
                    case _:
                        return "other"
            """
        )
        # case int() +1, su guarda +1, la guarda del case _ +1
        assert self.metric.calculate_function(func) == 4.0


class TestCognitiveFixes:
    def setup_method(self):
        self.metric = CognitiveComplexity()

    def test_match_guards_add_one_each(self):
        func = _function(
            """
            def f(value):
                match value:
                    case int() if value > 0:
                        return 1
                    case str() if value:
                        return 2
                    case _:
                        return 3
            """
        )
        # match +1 y cada guarda +1
        assert self.metric.calculate_function(func) == 3.0

    def test_match_guard_is_evaluated_at_match_level(self):
        func = _function(
            """
            def f(value):
                match value:
                    case int() if (value if value else 0):
                        return 1
            """
        )
        # match +1, guarda +1 y el ternario de la guarda +1 (sin anidamiento extra)
        assert self.metric.calculate_function(func) == 3.0

    def test_if_exp_test_is_evaluated_at_its_own_level(self):
        func = _function(
            """
            def f(a, b, c):
                return 1 if (a if b else c) else 2
            """
        )
        # Ternario exterior +1; el de su condición, al mismo nivel, +1
        assert self.metric.calculate_function(func) == 2.0

    def test_if_exp_branches_are_nested(self):
        func = _function(
            """
            def f(a, b, c):
                return (b if c else a) if a else 2
            """
        )
        # Ternario exterior +1; el de su rama, un nivel más adentro, +2
        assert self.metric.calculate_function(func) == 3.0

    def test_if_exp_matches_if_statement_for_test(self):
        statement = _function(
            """
            def f(a, b, c):
                if (a if b else c):
                    return 1
            """
        )
        expression = _function(
            """
            def f(a, b, c):
                return 1 if (a if b else c) else None
            """
        )
        assert self.metric.calculate_function(statement) == 2.0
        assert self.metric.calculate_function(expression) == 2.0
