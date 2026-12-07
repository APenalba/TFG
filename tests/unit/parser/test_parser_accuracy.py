"""Regresiones de precisión del parser: clases abstractas, decoradores, atributos de
instancia, codificación, líneas de docstring y firmas."""

import textwrap
from pathlib import Path

import astroid
import pytest

from pypex.parser._astroid_helpers import (
    count_source_lines,
    decorator_parts,
    docstring_line_count,
    read_source_lines,
)
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, DecoratorEntity, Function, Module, Parameter


def _analyze_file(path: Path) -> Module:
    tree = astroid.parse(read_source_text(path), module_name=path.stem, path=str(path))
    return AstroidNodeVisitor(tree, str(path)).analyze()


def read_source_text(path: Path) -> str:
    return "".join(read_source_lines(path))


@pytest.fixture
def analyze(tmp_path):
    """Escribe ``source`` en un archivo temporal y devuelve el módulo analizado."""

    def _analyze(source: str, filename: str = "sample.py") -> Module:
        path = tmp_path / filename
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return _analyze_file(path)

    return _analyze


def _cls(module: Module, name: str) -> Class:
    return next(c for c in module.classes if c.name == name)


def _func(module: Module, name: str) -> Function:
    return next(f for f in module.functions if f.name == name)


class TestAbstractClassDetection:
    def test_abcmeta_metaclass_keyword(self, analyze):
        mod = analyze(
            """
            import abc
            from abc import ABCMeta

            class ByName(metaclass=ABCMeta):
                def run(self):
                    return 1

            class ByAttribute(metaclass=abc.ABCMeta):
                def run(self):
                    return 1

            class Plain(metaclass=type):
                def run(self):
                    return 1
            """
        )
        assert _cls(mod, "ByName").is_abstract_class is True
        assert _cls(mod, "ByAttribute").is_abstract_class is True
        assert _cls(mod, "Plain").is_abstract_class is False

    def test_abcmeta_detected_without_inference(self, analyze):
        mod = analyze(
            """
            class Uninferable(metaclass=missing_module.ABCMeta):
                pass
            """
        )
        assert _cls(mod, "Uninferable").is_abstract_class is True

    def test_abc_base_still_detected(self, analyze):
        mod = analyze(
            """
            from abc import ABC

            class Base(ABC):
                pass
            """
        )
        assert _cls(mod, "Base").is_abstract_class is True

    def test_keywords_are_checked_for_metaclass(self):
        """Un nodo con ``metaclass`` en ``keywords`` (otras versiones de astroid) también."""
        from pypex.parser._astroid_helpers import _has_abc_metaclass

        cls_node = astroid.extract_node("class A: pass")
        call = astroid.extract_node("make(metaclass=ABCMeta)")
        assert _has_abc_metaclass(cls_node) is False
        cls_node.keywords = list(call.keywords)
        assert _has_abc_metaclass(cls_node) is True


class TestDecoratorClassification:
    def test_cached_and_custom_property_are_not_properties(self, analyze):
        mod = analyze(
            """
            import functools

            def custom_property(fn):
                return fn

            class C:
                @property
                def real(self):
                    return 1

                @functools.cached_property
                def cached(self):
                    return 2

                @custom_property
                def custom(self):
                    return 3
            """
        )
        assert _cls(mod, "C").property_methods_count == 1

    def test_dataclass_and_abstractmethod_match_without_inference(self, analyze):
        mod = analyze(
            """
            import dataclasses
            import abc

            @dataclasses.dataclass
            class Inferred:
                x: int = 0

            class Abstract:
                @abc.abstractmethod
                def run(self):
                    ...
            """
        )
        assert _cls(mod, "Inferred").is_dataclass is True
        abstract = _cls(mod, "Abstract")
        assert abstract.abstract_methods_list == ["run"]
        assert abstract.is_abstract_class is True

    @pytest.mark.parametrize(
        ("decorator", "expected"),
        [
            (DecoratorEntity(name="dataclasses.dataclass"), True),
            (DecoratorEntity(name="dataclass"), True),
            (DecoratorEntity(name="dc.dataclass", qualified_name="dataclasses.dataclass"), True),
            (DecoratorEntity(name="my_dataclass", qualified_name="mod.my_dataclass"), False),
        ],
    )
    def test_dataclass_matching_by_name_or_qname(self, decorator, expected):
        from pypex.parser._astroid_helpers import _is_dataclass

        assert _is_dataclass([decorator]) is expected

    @pytest.mark.parametrize(
        ("decorator", "expected"),
        [
            (DecoratorEntity(name="abc.abstractmethod"), True),
            (DecoratorEntity(name="abstractmethod"), True),
            (DecoratorEntity(name="am", qualified_name="abc.abstractmethod"), True),
            (DecoratorEntity(name="abc.abstractproperty"), True),
            (
                DecoratorEntity(name="my_abstractmethod", qualified_name="x.my_abstractmethod"),
                False,
            ),
        ],
    )
    def test_abstractmethod_matching(self, decorator, expected):
        from pypex.parser._astroid_helpers import _is_abstract_method

        assert _is_abstract_method(Function(name="m", decorators=[decorator])) is expected

    @pytest.mark.parametrize(
        ("decorator", "expected"),
        [
            (DecoratorEntity(name="property", qualified_name="builtins.property"), "property"),
            (DecoratorEntity(name="property"), "property"),
            (
                DecoratorEntity(
                    name="functools.cached_property", qualified_name="functools.cached_property"
                ),
                None,
            ),
            (DecoratorEntity(name="custom_property", qualified_name="m.custom_property"), None),
            (DecoratorEntity(name="staticmethod"), "staticmethod"),
            (DecoratorEntity(name="x.setter", qualified_name="builtins.property.setter"), None),
        ],
    )
    def test_method_kind(self, decorator, expected):
        from pypex.parser._astroid_helpers import _method_kind

        assert _method_kind(Function(name="m", decorators=[decorator])) == expected


class TestDecoratorArguments:
    def test_keyword_and_starred_arguments_are_kept(self):
        node = astroid.extract_node(
            """
            @route("/x", *extra, methods=["GET"], **options)
            def view():
                pass
            """
        )
        expr = node.decorators.nodes[0]
        name, args, _ = decorator_parts(expr)
        assert name == "route"
        assert args == ["'/x'", "*extra", "methods=['GET']", "**options"]

    def test_decorator_without_call_has_no_arguments(self):
        node = astroid.extract_node(
            """
            @plain
            def view():
                pass
            """
        )
        assert decorator_parts(node.decorators.nodes[0])[:2] == ("plain", [])


class TestDefinedInstanceAttributes:
    def test_unpacking_augassign_and_other_targets(self, analyze):
        mod = analyze(
            """
            class C:
                def __init__(self):
                    self.a, self.b = 1, 2
                    [self.c, (self.d, *self.e)] = [3, (4, 5, 6)]
                    self.f: int
                    for self.g in range(2):
                        pass
                    with open("x") as self.h:
                        pass

                def bump(self):
                    self.counter += 1

                def ignored(self, other):
                    other.z = 1
                    def nested(inner):
                        inner.y = 1
            """
        )
        assert _cls(mod, "C").defined_instance_attributes == {
            "a",
            "b",
            "c",
            "d",
            "e",
            "f",
            "g",
            "h",
            "counter",
        }


class TestSourceEncoding:
    def test_pep263_latin1_file(self, tmp_path):
        path = tmp_path / "latin.py"
        source = '# -*- coding: latin-1 -*-\n"""Módulo en latin-1: ñandú."""\n\nNAME = "ñ"\n'
        path.write_bytes(source.encode("latin-1"))

        mod = _analyze_file(path)

        assert mod.docstring == "Módulo en latin-1: ñandú."
        assert mod.source_lines_of_code == 1
        assert mod.comment_sloc == 1
        assert mod.docstring_sloc == 1

    def test_visitor_reads_lines_with_declared_encoding(self, tmp_path):
        path = tmp_path / "latin.py"
        path.write_bytes('# coding: latin-1\nX = "ñ"\n'.encode("latin-1"))
        tree = astroid.parse('# coding: latin-1\nX = "ñ"\n', module_name="latin", path=str(path))

        visitor = AstroidNodeVisitor(tree, str(path))

        assert visitor.source_lines_cache == ["# coding: latin-1\n", 'X = "ñ"\n']


class TestDocstringLines:
    def test_blank_lines_inside_docstring_are_not_double_counted(self, analyze):
        mod = analyze(
            '''\
            def f():
                """Resumen.

                Detalle tras una línea en blanco.

                Más detalle.
                """

                return 1
            '''
        )
        func = _func(mod, "f")
        assert func.docstring_sloc == 6
        assert func.blank_lines_count == 1  # solo la línea tras el docstring
        assert func.source_lines_of_code == 2
        total = (
            func.source_lines_of_code
            + func.docstring_sloc
            + func.comment_sloc
            + func.blank_lines_count
        )
        assert total == func.length

    def test_module_lines_add_up_to_its_length(self, analyze):
        mod = analyze(
            '''\
            """Módulo.

            Con párrafos.
            """

            # comentario
            X = 1


            class C:
                """Clase.

                Con detalle.
                """

                y = 2
            '''
        )
        total = mod.source_lines_of_code + mod.docstring_sloc + mod.comment_sloc
        assert total + mod.blank_lines_count == mod.length
        assert mod.docstring_sloc == 4
        assert _cls(mod, "C").docstring_sloc == 4

    def test_count_source_lines_skips_docstring_range(self):
        lines = ['"""Doc.\n', "\n", "   \n", 'Fin."""\n', "\n", "# c\n", "x = 1\n"]
        assert count_source_lines(lines, 1, range(1, 5)) == {
            "source_lines_of_code": 1,
            "comment_sloc": 1,
            "blank_lines_count": 1,
        }

    def test_docstring_line_count_falls_back_to_value(self):
        node = astroid.extract_node('x = """a\nb"""').value
        assert docstring_line_count(node, range(-1, 0)) == 2
        assert docstring_line_count(node, range(3, 7)) == 4
        assert docstring_line_count(None, range(1, 3)) == 0


class TestSignature:
    @staticmethod
    def _signature(source: str) -> str:
        from pypex.parser._astroid_helpers import function_signature_fields

        node = astroid.extract_node(source)
        return Function(name=node.name, **function_signature_fields(node)).signature

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("def f(a, b=1): pass", "def f(a, b = 1)"),
            ("def f(a, /, b): pass", "def f(a, /, b)"),
            ("def f(a, b, /): pass", "def f(a, b, /)"),
            ("def f(a, *, b): pass", "def f(a, *, b)"),
            ("def f(*, b=2): pass", "def f(*, b = 2)"),
            ("def f(a, *args, b, **kw): pass", "def f(a, *args, b, **kw)"),
            ("def f(a, /, *, b): pass", "def f(a, /, *, b)"),
            ("def f(a, /, *args): pass", "def f(a, /, *args)"),
            (
                "def f(x: int, /, *args: str, key: bool = True, **kw: object) -> None: pass",
                "def f(x: int, /, *args: str, key: bool = True, **kw: object) -> None",
            ),
            ("async def f(**kw): pass", "async def f(**kw)"),
        ],
    )
    def test_markers_are_preserved(self, source, expected):
        assert self._signature(source) == expected

    def test_signature_from_parameters(self):
        func = Function(
            name="g",
            parameters=[
                Parameter(name="a", is_positional_only=True),
                Parameter(name="k", is_keyword_only=True, default_value="None"),
            ],
        )
        assert func.signature == "def g(a, /, *, k = None)"


class TestAnnotationPreservation:
    def test_module_reassignment_keeps_earlier_annotation(self, analyze):
        mod = analyze(
            """\
            TIMEOUT: float = 1
            TIMEOUT = compute()
            plain = 1
            plain = "x"
            """
        )
        assert mod.variables["TIMEOUT"] == "float"
        assert mod.variables["plain"] == "Any"

    def test_module_later_annotation_replaces_earlier_one(self, analyze):
        mod = analyze(
            """\
            value = 1
            value: int = 2
            value = 3
            value: str = "x"
            """
        )
        assert mod.variables["value"] == "str"
        assert mod.module_level_constants["value"] == "x"

    def test_module_annotation_inside_conditional_block_is_kept(self, analyze):
        mod = analyze(
            """\
            if True:
                path: str = "a"
            path = 42
            """
        )
        assert mod.variables["path"] == "str"

    def test_class_reassignment_keeps_earlier_annotation(self, analyze):
        cls = _cls(
            analyze(
                """\
                class Config:
                    retries: int = 3
                    retries = load()
                    name = "x"
                    name = 1
                """
            ),
            "Config",
        )
        assert cls.attributes["retries"] == "int"
        assert cls.attributes["name"] in {"int", "builtins.int"}

    def test_class_later_annotation_replaces_earlier_one(self, analyze):
        cls = _cls(
            analyze(
                """\
                class Config:
                    mode = 1
                    mode: str = "fast"
                """
            ),
            "Config",
        )
        assert cls.attributes["mode"] == "str"
