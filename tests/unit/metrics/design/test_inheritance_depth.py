"""Tests de la métrica de profundidad del árbol de herencia (DIT).

La métrica no está entre las registradas por defecto (le faltan la etiqueta y la
documentación de los reporters): los tests la registran temporalmente para que
``ThresholdConfig`` encuentre sus umbrales.
"""

import textwrap

import astroid
import pytest

from pypex.metrics import MetricsEngine, get_registry
from pypex.metrics.design.inheritance_depth import InheritanceDepthMetric
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, Function, Module, Project

_HIERARCHY = """
from abc import ABC
from typing import Generic, Protocol, TypeVar

from paquete_no_instalado import Foreign

T = TypeVar("T")


class Root:
    pass


class Child(Root):
    pass


class GrandChild(Child):
    pass


class ExplicitObject(Root, object):
    pass


class Diamond(GrandChild, ExplicitObject):
    pass


class MyError(Exception):
    pass


class SubError(MyError):
    pass


class Interface(ABC):
    pass


class Box(Generic[T]):
    pass


class Shape(Protocol):
    pass


class Plugin(Foreign):
    pass


class SubPlugin(Plugin):
    pass
"""


def _module(source: str = _HIERARCHY) -> Module:
    tree = astroid.parse(textwrap.dedent(source), module_name="sample")
    return AstroidNodeVisitor(tree, "").analyze()


def _class(name: str) -> Class:
    return next(cls for cls in _module().classes if cls.name == name)


@pytest.fixture(autouse=True)
def registered_metric():
    """Registra la métrica en el registro global durante el test y lo restaura después."""
    registry = get_registry()
    saved = dict(registry._metrics)
    metric = InheritanceDepthMetric()
    registry.register_metric(metric)
    try:
        yield metric
    finally:
        registry._metrics.clear()
        registry._metrics.update(saved)


def _chain_source(depth: int) -> str:
    """Código con una cadena lineal ``C0 <- C1 <- ... <- C{depth}``."""
    classes = ["class C0:\n    pass\n"]
    classes += [f"class C{i}(C{i - 1}):\n    pass\n" for i in range(1, depth + 1)]
    return "\n".join(classes)


class TestInheritanceDepthBasics:
    @pytest.fixture(autouse=True)
    def _metric(self, registered_metric):
        self.metric = registered_metric

    def test_metric_identity_and_thresholds(self):
        assert self.metric.name == "inheritance_depth"
        assert "herencia" in self.metric.description.lower()
        assert self.metric.get_default_thresholds() == {"low": 2.0, "medium": 4.0, "high": 6.0}

    def test_not_registered_by_default(self):
        from pypex.metrics.registry import _default_metric_classes

        assert InheritanceDepthMetric not in _default_metric_classes()

    def test_engine_applies_it_when_registered_explicitly(self):
        engine = MetricsEngine(specific_metrics=[InheritanceDepthMetric()])

        result = engine.calculate_all(_class("GrandChild"))

        assert result.metrics["inheritance_depth"]["dit"] == 2.0

    def test_functions_do_not_apply(self):
        assert self.metric.calculate_function(Function(name="f")) is None

    @pytest.mark.parametrize(
        "value,level",
        [(0.0, "Baja"), (1.0, "Baja"), (2.0, "Media"), (4.0, "Alta"), (6.0, "Muy Alta")],
    )
    def test_interpretation_follows_thresholds(self, value, level):
        assert self.metric.interpret(value) == level


class TestClassDepth:
    @pytest.fixture(autouse=True)
    def _metric(self, registered_metric):
        self.metric = registered_metric

    @pytest.mark.parametrize(
        "name,expected_dit",
        [
            ("Root", 0.0),  # Sin bases: solo hereda de object
            ("Child", 1.0),
            ("GrandChild", 2.0),
            ("ExplicitObject", 1.0),  # Heredar explícitamente de object no suma
            ("Diamond", 3.0),  # Rama más profunda (GrandChild), no el tamaño del MRO
            ("MyError", 2.0),  # Exception -> BaseException
            ("SubError", 3.0),
            ("Interface", 1.0),
            ("Box", 1.0),  # Generic es una forma especial de typing: un nivel
            ("Shape", 1.0),  # Protocol (que internamente deriva de Generic): un nivel
            ("Plugin", 1.0),  # Base no inferible: cuenta como un nivel
            ("SubPlugin", 2.0),
        ],
    )
    def test_depth_of_inheritance_tree(self, name, expected_dit):
        result = self.metric.calculate_class(_class(name))

        assert result["dit"] == expected_dit

    def test_direct_bases_and_ancestors(self):
        result = self.metric.calculate_class(_class("Diamond"))

        # Bases explícitas: GrandChild y ExplicitObject (sin object)
        assert result["direct_bases"] == 2.0
        # MRO sin la propia clase ni object: GrandChild, Child, ExplicitObject, Root
        assert result["ancestors"] == 4.0

    def test_results_are_floats(self):
        result = self.metric.calculate_class(_class("SubError"))

        assert all(type(value) is float for value in result.values())

    def test_aggregated_value_is_dit(self):
        assert self.metric.get_aggregated_value(_class("GrandChild")) == 2.0

    def test_without_ast_uses_mro_ancestors(self):
        cls = Class(
            name="Legacy",
            base_classes=["pkg.Base"],
            mro_qnames=["pkg.Legacy", "pkg.Base", "pkg.Root", "builtins.object"],
        )

        result = self.metric.calculate_class(cls)

        assert result == {"dit": 2.0, "direct_bases": 1.0, "ancestors": 2.0}

    def test_cyclic_hierarchy_does_not_recurse_forever(self):
        module = _module("class A(B):\n    pass\n\nclass B(A):\n    pass\n")

        for cls in module.classes:
            assert self.metric.calculate_class(cls)["dit"] >= 0.0


class TestModuleAndProjectSummary:
    @pytest.fixture(autouse=True)
    def _metric(self, registered_metric):
        self.metric = registered_metric

    def test_module_summary(self):
        module = _module(_chain_source(5))  # C0..C5: DIT 0..5

        result = self.metric.calculate_module(module)

        assert result["max_dit"] == 5.0
        assert result["avg_dit"] == pytest.approx(2.5)
        assert result["class_count"] == 6.0
        assert result["deep_classes"] == 2.0  # C4 y C5 (>= umbral medium, 4)
        assert self.metric.get_aggregated_value(module) == 5.0

    def test_module_without_classes(self):
        result = self.metric.calculate_module(Module(name="vacio"))

        assert result == {"max_dit": 0.0, "avg_dit": 0.0, "class_count": 0.0, "deep_classes": 0.0}

    def test_project_summary(self):
        project = Project(name="proyecto")
        project.modules = [_module(_chain_source(1)), _module(_chain_source(3))]

        result = self.metric.calculate_project(project)

        assert result["max_dit"] == 3.0
        assert result["class_count"] == 6.0  # 2 + 4 clases
        assert result["avg_dit"] == pytest.approx((0 + 1 + 0 + 1 + 2 + 3) / 6)
        assert result["deep_classes"] == 0.0
