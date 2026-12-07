"""Regresiones de los recorridos del AST compartidos por las métricas de complejidad.

Cubren lambdas, definiciones anidadas, elif, expresiones condicionales, comprensiones,
match/case, except*, las reglas de SonarSource para la complejidad cognitiva, la
posición final de un return, la extracción de Halstead y los umbrales alcanzables.
"""

import textwrap

import astroid
import pytest
from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import is_elif_branch, iter_function_body
from pypex.metrics.complexity import (
    CognitiveComplexity,
    ComprehensionComplexityMetric,
    CyclomaticComplexity,
    EssentialComplexityMetric,
    ExceptionHandlingComplexityMetric,
    GeneratorComplexityMetric,
    HalsteadMetric,
    LogicalComplexityMetric,
    NestedComprehensionDepthMetric,
    NestingDepth,
)
from pypex.metrics.thresholds import ThresholdConfig
from pypex.parser.code_entities import Function


def _function(code: str) -> Function:
    """Crea una Function con el primer def del código (o la lambda si es una expresión)."""
    module = astroid.parse(textwrap.dedent(code))
    node = module.body[0]
    if isinstance(node, astroid_nodes.Expr):
        node = node.value
    assert isinstance(node, (astroid_nodes.FunctionDef, astroid_nodes.Lambda))
    return Function(
        name=getattr(node, "name", "<lambda>"),
        line_start=node.lineno,
        line_end=node.end_lineno or node.lineno,
        astroid_node=node,
    )


def _cyclomatic(code: str) -> float:
    return CyclomaticComplexity().calculate_function(_function(code))


def _cognitive(code: str) -> float:
    return CognitiveComplexity().calculate_function(_function(code))


def _nesting(code: str) -> float:
    return NestingDepth().calculate_function(_function(code))


def _essential(code: str) -> float:
    return EssentialComplexityMetric().calculate_function(_function(code))


def _halstead_counts(code: str) -> tuple[dict[str, int], dict[str, int]]:
    node = _function(code).astroid_node
    return HalsteadMetric()._extract_operators_and_operands_from_ast(node)


class TestAstUtils:
    def test_iter_function_body_lambda_yields_expression(self):
        node = _function("lambda x: x + 1").astroid_node
        assert list(iter_function_body(node)) == [node.body]

    def test_iter_function_body_function_yields_statements(self):
        node = _function("def f():\n    a = 1\n    return a\n").astroid_node
        assert list(iter_function_body(node)) == node.body

    @pytest.mark.parametrize(
        "code,expected",
        [
            ("if a:\n    pass\nelif b:\n    pass\n", True),
            ("if a:\n    pass\nelse:\n    if b:\n        pass\n", False),
            ("if a:\n    pass\nelse:\n    x = 1\n    if b:\n        pass\n", False),
            ("if a:\n    pass\n", False),
        ],
    )
    def test_is_elif_branch(self, code, expected):
        if_node = astroid.parse(code).body[0]
        assert is_elif_branch(if_node) is expected


class TestLambdas:
    """Una función lambda no debe romper ninguna métrica."""

    LAMBDA = "lambda xs: [x for x in xs if x and x > 0] if xs else []"

    @pytest.mark.parametrize(
        "metric_class,expected",
        [
            (CyclomaticComplexity, 4.0),  # 1 + if-else + if del filtro + and
            (CognitiveComplexity, 2.0),  # expresión condicional + secuencia and
            (NestingDepth, 1.0),  # comprensión
            (EssentialComplexityMetric, 1.0),
            (LogicalComplexityMetric, 2.0),
            (ComprehensionComplexityMetric, 1.0),
            (NestedComprehensionDepthMetric, 1.0),
            (ExceptionHandlingComplexityMetric, 0.0),
            (GeneratorComplexityMetric, 0.0),
        ],
    )
    def test_lambda_metrics(self, metric_class, expected):
        assert metric_class().calculate_function(_function(self.LAMBDA)) == expected

    def test_lambda_halstead(self):
        operators, operands = _halstead_counts("lambda x: x * 2")
        assert operators == {"*": 1}
        assert operands == {"x": 1, "const:int:2": 1}


class TestNestedDefinitionsIgnored:
    """Las funciones y clases anidadas no se suman a la función contenedora."""

    CODE = """
    def outer(items):
        def helper(x):
            if x and x > 0:
                for i in x:
                    try:
                        yield i
                    except ValueError:
                        raise
            return [y for y in x if y]

        class Inner:
            def method(self):
                while True:
                    break

        async def runner():
            async with lock:
                await helper(items)

        return helper
    """

    @pytest.mark.parametrize(
        "metric_class,expected",
        [
            (CyclomaticComplexity, 1.0),
            (CognitiveComplexity, 0.0),
            (NestingDepth, 0.0),
            (EssentialComplexityMetric, 1.0),
            (LogicalComplexityMetric, 1.0),
            (ComprehensionComplexityMetric, 0.0),
            (NestedComprehensionDepthMetric, 0.0),
            (ExceptionHandlingComplexityMetric, 0.0),
            (GeneratorComplexityMetric, 0.0),
        ],
    )
    def test_nested_definitions_not_counted(self, metric_class, expected):
        assert metric_class().calculate_function(_function(self.CODE)) == expected

    def test_halstead_ignores_nested_definitions(self):
        operators, operands = _halstead_counts(self.CODE)
        assert operators == {"return": 1}
        assert operands == {"helper": 1}

    def test_inline_lambda_still_counted(self):
        code = """
        def sort_by_key(items):
            return sorted(items, key=lambda item: item[1] or item[0])
        """
        assert _cyclomatic(code) == 2.0
        assert _cognitive(code) == 1.0
        assert LogicalComplexityMetric().calculate_function(_function(code)) == 2.0


class TestCyclomatic:
    def test_elif_counted_once(self):
        code = """
        def classify(n):
            if n < 0:
                return "negative"
            elif n == 0:
                return "zero"
            elif n < 10:
                return "small"
            else:
                return "large"
        """
        assert _cyclomatic(code) == 4.0

    def test_ternary_counts(self):
        assert _cyclomatic("def f(x):\n    return 1 if x > 0 else 2\n") == 2.0

    def test_comprehension_filters_count(self):
        code = "def f(m):\n    return [x for row in m for x in row if x if x > 1]\n"
        assert _cyclomatic(code) == 3.0

    def test_generator_expression_filter_counts(self):
        assert _cyclomatic("def f(v):\n    return sum(x for x in v if x > 0)\n") == 2.0

    def test_match_case_guard_and_wildcard(self):
        code = """
        def f(cmd, flag):
            match cmd:
                case "a" if flag:   # +1 case, +1 guarda
                    return 1
                case [x, y]:        # +1
                    return 2
                case y if y > 0:    # captura irrefutable +0, guarda +1
                    return 3
                case _:             # +0
                    return 0
        """
        assert _cyclomatic(code) == 5.0

    def test_try_star_handlers_count(self):
        code = """
        def f():
            try:
                g()
            except* ValueError:
                pass
            except* TypeError:
                pass
        """
        assert _cyclomatic(code) == 3.0


class TestCognitiveSonarSource:
    @pytest.mark.parametrize(
        "expression,expected",
        [
            ("a", 0.0),
            ("not a", 0.0),
            ("a and b", 1.0),
            ("a and b and c", 1.0),
            ("a and b or c", 2.0),
            ("a or b and c", 2.0),
            ("a and (b or c) and d", 3.0),
            ("a and not (b and c)", 2.0),
            ("a or b or c and d and e or f", 3.0),
        ],
    )
    def test_bool_op_sequences(self, expression, expected):
        assert _cognitive(f"def f(a, b, c, d, e, f):\n    return {expression}\n") == expected

    def test_if_elif_else_hybrid_increments(self):
        code = """
        def f(x):
            if x > 0:       # +1
                return 1
            elif x < 0:     # +1
                return -1
            else:           # +1
                return 0
        """
        assert _cognitive(code) == 3.0

    def test_else_with_nested_if_is_not_elif(self):
        code = """
        def f(x):
            if x > 0:       # +1
                return 1
            else:           # +1
                if x < 0:   # +2 (anidado)
                    return -1
            return 0
        """
        assert _cognitive(code) == 4.0

    def test_elif_has_no_nesting_penalty(self):
        code = """
        def f(xs, a, b):
            for x in xs:    # +1
                if a:       # +2
                    pass
                elif b:     # +1
                    pass
                else:       # +1
                    pass
        """
        assert _cognitive(code) == 5.0

    def test_ternary_nested(self):
        code = """
        def f(a, b):
            if a:                       # +1
                return 1 if b else 2    # +2
            return 0
        """
        assert _cognitive(code) == 3.0

    def test_try_except_else_finally(self):
        code = """
        def f(xs):
            for x in xs:            # +1
                try:                # +0
                    g()
                except ValueError:  # +2
                    if x:           # +3
                        pass
                else:               # +1
                    pass
                finally:
                    if x:           # +2
                        pass
        """
        assert _cognitive(code) == 9.0

    def test_try_star(self):
        code = """
        def f():
            try:
                g()
            except* ValueError:     # +1
                pass
            except* TypeError:      # +1
                pass
        """
        assert _cognitive(code) == 2.0

    def test_loop_else(self):
        code = """
        def f(xs, n):
            for x in xs:    # +1
                pass
            else:           # +1
                pass
            while n:        # +1
                n -= 1
            else:           # +1
                pass
        """
        assert _cognitive(code) == 4.0

    def test_match_counts_once(self):
        code = """
        def f(cmd, x):
            match cmd:          # +1
                case 1:
                    if x:       # +2
                        return 1
                case 2:
                    return 2
                case _:
                    return 0
        """
        assert _cognitive(code) == 3.0


class TestNestingDepth:
    def test_elif_chain_is_flat(self):
        code = """
        def f(x):
            if x < 0:
                return -1
            elif x == 0:
                return 0
            elif x < 10:
                return 1
            else:
                return 2
        """
        assert _nesting(code) == 1.0

    def test_if_inside_else_is_nested(self):
        code = """
        def f(x):
            if x < 0:
                return -1
            else:
                if x == 0:
                    return 0
        """
        assert _nesting(code) == 2.0

    def test_try_except_adds_one_level(self):
        code = """
        def f():
            try:
                g()
            except ValueError:
                h()
        """
        assert _nesting(code) == 1.0

    def test_match_case_adds_one_level(self):
        code = """
        def f(cmd):
            match cmd:
                case 1:
                    return 1
                case _:
                    return 0
        """
        assert _nesting(code) == 1.0

    def test_comprehension_in_if_test_not_nested(self):
        code = """
        def f(xs):
            if any(x for x in xs):
                return True
        """
        assert _nesting(code) == 1.0


class TestEssentialFinalReturn:
    @pytest.mark.parametrize(
        "code,expected",
        [
            ("def f(xs):\n    for x in xs:\n        return x\n", 2.0),
            ("def f(x):\n    while x:\n        if x:\n            return 1\n", 2.0),
            ("def f(x):\n    if x:\n        return 1\n    print(x)\n", 2.0),
            ("def f(x):\n    if x:\n        return 1\n    return 0\n", 2.0),
            ("def f(x):\n    if x:\n        return 1\n    else:\n        return 0\n", 1.0),
            ("def f(p):\n    with open(p) as h:\n        return h.read()\n", 1.0),
            (
                "def f():\n    try:\n        return g()\n    except E:\n        return None\n",
                1.0,
            ),
            (
                "def f(c):\n    match c:\n        case 1:\n            return 1\n"
                "        case _:\n            return 0\n",
                1.0,
            ),
        ],
    )
    def test_tail_position(self, code, expected):
        assert _essential(code) == expected


class TestComprehensionMetrics:
    @pytest.mark.parametrize(
        "expression,complexity,depth",
        [
            ("[x for x in xs]", 0.0, 1.0),
            ("[x for x in xs if x]", 1.0, 1.0),
            ("[x for row in xs for x in row]", 1.0, 2.0),
            ("[x for row in xs for x in row if x if x > 1]", 3.0, 2.0),
            ("[[y for y in r] for r in xs]", 0.0, 2.0),
            ("[[y for y in r for z in y] for r in xs]", 1.0, 3.0),
        ],
    )
    def test_comprehension_values(self, expression, complexity, depth):
        function = _function(f"def f(xs):\n    return {expression}\n")
        assert ComprehensionComplexityMetric().calculate_function(function) == complexity
        assert NestedComprehensionDepthMetric().calculate_function(function) == depth


class TestExceptionAndGenerator:
    def test_exception_counts_try_star(self):
        code = """
        def f():
            try:
                g()
            except* ValueError:
                pass
            except* TypeError:
                pass
            try:
                h()
            finally:
                pass
        """
        assert ExceptionHandlingComplexityMetric().calculate_function(_function(code)) == 4.0

    def test_exception_without_ast_is_zero(self):
        # Sin AST no se usan los contadores del parser: no hay bloques try que contar
        function = Function(name="f", exception_handlers_count=2, try_blocks_count=1)
        assert ExceptionHandlingComplexityMetric().calculate_function(function) == 0.0

    def test_generator_counts_yields(self):
        code = """
        def f(xs):
            for x in xs:
                yield x
            yield from xs
        """
        assert GeneratorComplexityMetric().calculate_function(_function(code)) == 2.0

    def test_generator_fallback_without_ast(self):
        function = Function(name="f", yield_expressions_count=4)
        assert GeneratorComplexityMetric().calculate_function(function) == 4.0


class TestHalsteadExtraction:
    def test_simple_function_metrics(self):
        result = HalsteadMetric().calculate_function(_function("def f(a, b):\n    return a + b\n"))
        assert result["eta1"] == 2.0  # return, +
        assert result["eta2"] == 2.0  # a, b
        assert result["volume"] == 8.0
        assert result["difficulty"] == 1.0

    def test_call_and_attribute_not_double_counted(self):
        operators, operands = _halstead_counts("def f(a):\n    return a.b.c(1)\n")
        assert operators == {"return": 1, "()": 1, ".": 2}
        assert operands == {"a": 1, "b": 1, "c": 1, "const:int:1": 1}

    def test_constants_keyed_by_type(self):
        _, operands = _halstead_counts('def f(x):\n    return (1, 1.0, "1", True, None, x)\n')
        assert len(operands) == 6
        assert operands["x"] == 1

    def test_all_compare_and_bool_operators(self):
        operators, _ = _halstead_counts("def f(a, b, c):\n    return a < b <= c and a and b\n")
        assert operators["<"] == 1
        assert operators["<="] == 1
        assert operators["and"] == 2

    def test_assignments(self):
        code = """
        def f(self, y, d):
            self.x = y
            n: int = 1
            n += 2
            d[0] = (z := n)
            del d[0]
            return -z
        """
        operators, operands = _halstead_counts(code)
        assert operators["="] == 3
        assert operators[":"] == 1
        assert operators["+="] == 1
        assert operators[":="] == 1
        assert operators["[]"] == 2
        assert operators["del"] == 1
        assert operators["-"] == 1
        assert operators["."] == 1
        assert operands["x"] == 1
        assert operands["n"] == 3
        assert operands["z"] == 2

    def test_if_elif_else_operators(self):
        code = """
        def f(x):
            if x:
                pass
            elif not x:
                pass
            else:
                pass
        """
        operators, _ = _halstead_counts(code)
        assert operators["if"] == 1
        assert operators["elif"] == 1
        assert operators["else"] == 1

    def test_statement_keywords(self):
        code = """
        async def f(xs, lock):
            for x in xs:
                if x:
                    break
                continue
            else:
                pass
            while xs:
                assert xs
            try:
                raise ValueError
            except ValueError:
                pass
            else:
                pass
            finally:
                pass
            async with lock:
                await g()
            async for y in xs:
                pass
            match xs:
                case 1:
                    pass
            ys = [y for y in xs if y if not y]
            yield ys
            return
        """
        operators, _ = _halstead_counts(code)
        for keyword, count in {
            "for": 2,
            "async for": 1,
            "if": 3,
            "else": 2,
            "while": 1,
            "assert": 1,
            "try": 1,
            "except": 1,
            "finally": 1,
            "raise": 1,
            "break": 1,
            "continue": 1,
            "async with": 1,
            "await": 1,
            "match": 1,
            "case": 1,
            "yield": 1,
            "return": 1,
        }.items():
            assert operators[keyword] == count, keyword


class TestReachableLowInterpretation:
    @pytest.mark.parametrize(
        "metric_class,value",
        [
            (EssentialComplexityMetric, 1.0),  # código estructurado
            (ExceptionHandlingComplexityMetric, 2.0),  # try/except básico
            (GeneratorComplexityMetric, 2.0),  # generador simple
            (NestedComprehensionDepthMetric, 1.0),  # comprensión simple
        ],
    )
    def test_typical_value_is_low(self, metric_class, value):
        # Umbrales por defecto vía el registro, sin tocar la configuración global
        thresholds = ThresholdConfig().get_default_thresholds(metric_class().name)
        assert thresholds == metric_class().get_default_thresholds()
        assert value < thresholds["low"]
