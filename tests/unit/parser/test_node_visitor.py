import ast
import textwrap

from pypex.parser.node_visitor import ASTNodeVisitor


def test_visits_definitions_control_flow_imports_assignments_and_calls(tmp_path):
    source = """\
import os, sys
from pathlib import Path
class C:
    def sync(self, values):
        x = 1
        y: int = 2
        for a, b in values:
            if a:
                helper()
        while x:
            self.run()
        try:
            work()
        except Exception:
            pass
        return x
    async def async_method(self, values):
        async for item in values:
            pass
"""
    tree = ast.parse(source)
    visitor = ASTNodeVisitor()
    visitor.visit(tree)
    metrics = visitor.get_metrics()
    assert metrics["function_count"] == 2
    assert metrics["class_count"] == 1
    assert metrics["import_count"] == 3
    assert metrics["conditional_count"] == 1
    assert metrics["loop_count"] == 3
    assert metrics["try_except_count"] == 1
    assert metrics["call_graph"]["C.sync"] == {"helper", "run", "work"}
    assert {"x", "y", "a", "b", "item"} <= visitor.variables
    assert metrics["complexity_node_count"] == 5


def test_nested_function_call_graph_and_async_state_restoration():
    tree = ast.parse("""\
def outer():
    f()
    def inner():
        g()
async def task():
    await outer()
""")
    visitor = ASTNodeVisitor()
    visitor.visit(tree)
    assert visitor.call_graph == {"outer": {"f"}, "outer.inner": {"g"}, "task": {"outer"}}
    assert visitor.current_function is None
    assert visitor._scope == []


def _visit(source: str) -> ASTNodeVisitor:
    visitor = ASTNodeVisitor()
    visitor.visit(ast.parse(textwrap.dedent(source)))
    return visitor


class TestDuplicateFunctionNames:
    def test_methods_with_the_same_name_in_different_classes_keep_their_calls(self):
        visitor = _visit("""\
            class A:
                def __init__(self):
                    setup_a()
            class B:
                def __init__(self):
                    setup_b()
            """)
        assert visitor.call_graph == {"A.__init__": {"setup_a"}, "B.__init__": {"setup_b"}}
        assert visitor.function_count == 2

    def test_redefinition_in_the_same_scope_accumulates_calls(self):
        visitor = _visit("""\
            class C:
                @property
                def x(self):
                    return read()
                @x.setter
                def x(self, value):
                    write(value)
            """)
        assert visitor.call_graph == {"C.x": {"read", "write"}}

    def test_nested_class_methods_are_fully_qualified(self):
        visitor = _visit("""\
            class Outer:
                class Inner:
                    async def run(self):
                        go()
            """)
        assert visitor.call_graph == {"Outer.Inner.run": {"go"}}
        assert visitor._scope == []


class TestTryStar:
    def test_try_except_star_counts_as_try_block(self):
        visitor = _visit("""\
            def f():
                try:
                    work()
                except* ValueError as group:
                    handle(group)
                except* (TypeError, KeyError):
                    pass
            """)
        metrics = visitor.get_metrics()
        assert metrics["try_except_count"] == 1
        assert metrics["complexity_node_count"] == 1
        assert visitor.call_graph["f"] == {"work", "handle"}

    def test_try_star_and_plain_try_are_both_counted(self):
        visitor = _visit("""\
            try:
                a()
            except ValueError:
                pass
            try:
                b()
            except* ValueError:
                pass
            """)
        assert visitor.try_except_count == 2
        assert all(isinstance(n, (ast.Try, ast.TryStar)) for n in visitor.complexity_nodes)


class TestMatch:
    SRC = """\
        def handle(command):
            match command:
                case ["go", direction]:
                    move(direction)
                case {"action": action, **extra}:
                    run(action, extra)
                case Point(x=px) as point if px > 0:
                    draw(point)
                case [first, *rest]:
                    pass
                case _:
                    fail()
        """

    def test_match_counts_as_conditional_and_cases_as_branches(self):
        metrics = _visit(self.SRC).get_metrics()
        assert metrics["conditional_count"] == 1
        # 4 cases con patrón; el comodín ``case _:`` no añade rama (es el ``else``)
        assert metrics["complexity_node_count"] == 4

    def test_guarded_wildcard_is_still_a_branch(self):
        visitor = _visit("""\
            match x:
                case _ if x:
                    pass
            """)
        assert len(visitor.complexity_nodes) == 1

    def test_case_captures_are_variables(self):
        visitor = _visit(self.SRC)
        assert {"direction", "action", "extra", "px", "point", "first", "rest"} <= visitor.variables
        assert "_" not in visitor.variables

    def test_calls_inside_cases_are_in_the_call_graph(self):
        # ``Point(x=px)`` es un patrón de clase, no una llamada
        assert _visit(self.SRC).call_graph["handle"] == {"move", "run", "draw", "fail"}


class TestBindingNodes:
    def test_named_expression_defines_variable(self):
        visitor = _visit("""\
            if (n := compute()) > 10:
                pass
            values = [y for x in data if (y := f(x))]
            """)
        assert {"n", "y", "values"} <= visitor.variables

    def test_with_targets_define_variables(self):
        visitor = _visit("""\
            async def f():
                with open(p) as fh, lock:
                    pass
                async with session() as (a, [b, *c]):
                    pass
                with ctx() as self.attr:
                    pass
            """)
        assert {"fh", "a", "b", "c"} <= visitor.variables
        assert "attr" not in visitor.variables and "lock" not in visitor.variables

    def test_starred_and_nested_assignment_targets(self):
        visitor = _visit("first, *(second, third), obj.attr, d[k] = items\n")
        assert visitor.variables == {"first", "second", "third"}
