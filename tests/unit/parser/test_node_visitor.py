import ast

from pypex.parser.node_visitor import ASTNodeVisitor, _calculate_sloc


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
    assert metrics["call_graph"]["sync"] == {"helper", "run", "work"}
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
    assert visitor.call_graph == {"outer": {"f"}, "inner": {"g"}, "task": {"outer"}}
    assert visitor.current_function is None
    assert visitor.function_stack == []


def test_sloc_handles_ranges_and_missing_files(tmp_path):
    path = tmp_path / "sample.py"
    path.write_text('x = 1\n# comment\n"""doc"""\ny = 2\n')
    assert _calculate_sloc(path, 1, 4) == 2
    assert _calculate_sloc(path, 4, 2) == 1
    assert _calculate_sloc(tmp_path / "missing.py", 1, 2) == 0
