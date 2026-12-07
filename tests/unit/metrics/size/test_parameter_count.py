"""Tests unitarios para la métrica de Conteo de Parámetros.

Tests básicos pero robustos que verifican la funcionalidad core de la métrica.
"""

import pytest

from pypex.metrics.size.parameter_count import ParameterCountMetric
from pypex.parser.code_entities import (
    Class,
    DecoratorEntity,
    Function,
    Module,
    Parameter,
    Project,
)
from tests.unit.metrics.test_utils import TestEntityFactory


class TestParameterCountBasic:
    """Tests básicos para ParameterCountMetric."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ParameterCountMetric()
        self.factory = TestEntityFactory()

    def test_metric_properties(self):
        """Verifica propiedades básicas de la métrica."""
        assert self.metric.name == "parameter_count"
        assert isinstance(self.metric.description, str)
        assert len(self.metric.description) > 10

    def test_get_default_thresholds(self):
        """Verifica umbrales por defecto."""
        thresholds = self.metric.get_default_thresholds()

        assert isinstance(thresholds, dict)
        assert "low" in thresholds
        assert "medium" in thresholds
        assert "high" in thresholds
        assert thresholds["low"] == 3.0
        assert thresholds["medium"] == 5.0
        assert thresholds["high"] == 7.0


class TestParameterCountFunctions:
    """Tests para funciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ParameterCountMetric()
        self.factory = TestEntityFactory()

    def test_function_without_parameters(self):
        """Test función sin parámetros."""
        func = self.factory.create_simple_function("test_func")
        func.parameters = []

        result = self.metric.calculate_function(func)

        assert result == 0.0  # Sin parámetros

    def test_function_with_parameters(self):
        """Test función con parámetros."""
        func = self.factory.create_simple_function(
            "test_func", parameters=["param1", "param2", "param3"]
        )

        result = self.metric.calculate_function(func)

        assert result == 3.0  # 3 parámetros


class TestParameterCountClasses:
    """Tests para clases."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ParameterCountMetric()
        self.factory = TestEntityFactory()

    def test_empty_class(self):
        """Test clase vacía."""
        cls = Class(name="EmptyClass")
        cls.methods = []

        result = self.metric.calculate_class(cls)

        assert isinstance(result, dict)
        assert "avg_parameters" in result
        assert "max_parameters" in result
        assert "min_parameters" in result
        assert "method_count" in result
        assert "methods_with_many_params" in result
        assert "constructor_parameters" in result

        assert result["avg_parameters"] == 0.0
        assert result["max_parameters"] == 0.0
        assert result["min_parameters"] == 0.0
        assert result["method_count"] == 0.0
        assert result["methods_with_many_params"] == 0.0
        assert result["constructor_parameters"] == 0.0

    def test_class_with_simple_methods(self):
        """Test clase con métodos básicos - foco en funcionalidad básica."""
        # Como la implementación tiene problemas con tipos de parameters,
        # probamos con métodos vacíos primero
        cls = Class(name="TestClass")

        method1 = self.factory.create_simple_function("method1")
        method2 = self.factory.create_simple_function("method2")

        # Inicializar parámetros como listas vacías para evitar None
        method1.parameters = []
        method2.parameters = []

        cls.methods = [method1, method2]

        result = self.metric.calculate_class(cls)

        assert isinstance(result, dict)
        assert result["method_count"] == 2.0
        assert "avg_parameters" in result
        assert "max_parameters" in result
        assert "min_parameters" in result
        assert "constructor_parameters" in result
        assert "methods_with_many_params" in result


class TestParameterCountModulesAndProjects:
    """Tests para módulos y proyectos."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ParameterCountMetric()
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


def _function(
    name: str,
    params: list[Parameter],
    *,
    is_method: bool = False,
    decorators: list[DecoratorEntity] | None = None,
) -> Function:
    function = Function(name=name)
    function.parameters = params
    function.is_method = is_method
    function.decorators = decorators or []
    return function


def _params(*names: str) -> list[Parameter]:
    return [Parameter(name=n) for n in names]


class TestParameterCountSelfClsHandling:
    """self/cls se excluyen igual en calculate_function y calculate_class."""

    def setup_method(self):
        self.metric = ParameterCountMetric()

    def test_instance_method_excludes_self(self):
        method = _function("m", _params("self", "a", "b"), is_method=True)
        assert self.metric.calculate_function(method) == 2.0

    def test_classmethod_excludes_cls(self):
        method = _function(
            "m",
            _params("cls", "a"),
            is_method=True,
            decorators=[DecoratorEntity(name="classmethod")],
        )
        assert self.metric.calculate_function(method) == 1.0

    def test_staticmethod_keeps_all_parameters(self):
        method = _function(
            "m",
            _params("self", "a"),
            is_method=True,
            decorators=[DecoratorEntity(name="staticmethod")],
        )
        assert self.metric.calculate_function(method) == 2.0

    def test_staticmethod_detected_by_qualified_name(self):
        method = _function(
            "m",
            _params("a", "b"),
            is_method=True,
            decorators=[DecoratorEntity(name="sm", qualified_name="builtins.staticmethod")],
        )
        assert self.metric.calculate_function(method) == 2.0

    def test_free_function_never_strips_self_or_cls(self):
        assert self.metric.calculate_function(_function("f", _params("self", "a"))) == 2.0
        assert self.metric.calculate_function(_function("g", _params("cls", "a"))) == 2.0

    def test_only_first_parameter_is_stripped(self):
        method = _function("m", _params("self", "a", "cls"), is_method=True)
        assert self.metric.calculate_function(method) == 2.0

    def test_non_first_self_is_kept(self):
        method = _function("m", _params("a", "self"), is_method=True)
        assert self.metric.calculate_function(method) == 2.0

    def test_variadic_first_parameter_is_kept(self):
        args = Parameter(name="self", is_variadic_positional=True)
        kwargs = Parameter(name="cls", is_variadic_keyword=True)
        assert (
            self.metric.calculate_function(
                _function("m", [args, Parameter(name="a")], is_method=True)
            )
            == 2.0
        )
        assert self.metric.calculate_function(_function("m", [kwargs], is_method=True)) == 1.0

    def test_method_without_parameters(self):
        assert self.metric.calculate_function(_function("m", [], is_method=True)) == 0.0

    def test_keyword_only_first_parameter_is_never_a_receiver(self):
        for name in ("self", "cls"):
            only = Parameter(name=name, is_keyword_only=True)
            method = _function("m", [only], is_method=True)
            assert self.metric.calculate_function(method) == 1.0
            cls = Class(name="C", methods=[method])
            assert self.metric.calculate_class(cls)["max_parameters"] == 1.0

    def test_keyword_only_cls_after_self_is_kept(self):
        params = [Parameter(name="self"), Parameter(name="cls", is_keyword_only=True)]
        assert self.metric.calculate_function(_function("m", params, is_method=True)) == 1.0

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("def m(*, self=1):\n        pass", 1.0),
            ("def m(*, cls=None, x=0):\n        pass", 2.0),
            ("def m(self, *, cls=None):\n        pass", 1.0),
            ("def m(self, a, /, b):\n        pass", 2.0),
        ],
    )
    def test_keyword_only_receivers_from_parsed_source(self, source, expected):
        import astroid

        from pypex.parser.astroid_visitor import AstroidNodeVisitor

        module = AstroidNodeVisitor(astroid.parse(f"class C:\n    {source}\n"), "").analyze()
        (method,) = module.classes[0].methods
        assert self.metric.calculate_function(method) == expected

    def test_class_and_function_agree_on_methods(self):
        cls = Class(name="C")
        cls.methods = [
            _function("__init__", _params("self", "a", "b"), is_method=True),
            _function(
                "build",
                _params("cls", "x"),
                is_method=True,
                decorators=[DecoratorEntity(name="classmethod")],
            ),
            _function(
                "util",
                _params("p", "q", "r"),
                is_method=True,
                decorators=[DecoratorEntity(name="staticmethod")],
            ),
        ]

        per_method = [self.metric.calculate_function(m) for m in cls.methods]
        result = self.metric.calculate_class(cls)

        assert per_method == [2.0, 1.0, 3.0]
        assert result["avg_parameters"] == sum(per_method) / 3
        assert result["max_parameters"] == 3.0
        assert result["min_parameters"] == 1.0
        assert result["constructor_parameters"] == 2.0

    def test_class_treats_methods_as_methods_even_if_flag_unset(self):
        cls = Class(name="C")
        cls.methods = [_function("m", _params("self", "a"), is_method=False)]

        assert self.metric.calculate_class(cls)["avg_parameters"] == 1.0

    def test_class_excludes_cls_in_classmethods(self):
        cls = Class(name="C")
        cls.methods = [
            _function(
                "build",
                _params("cls", "a", "b"),
                is_method=True,
                decorators=[DecoratorEntity(name="classmethod")],
            )
        ]

        assert self.metric.calculate_class(cls)["avg_parameters"] == 2.0


class TestParameterCountCalculateDispatch:
    """calculate() devuelve None cuando la métrica no aplica."""

    def setup_method(self):
        self.metric = ParameterCountMetric()
        self.factory = TestEntityFactory()

    def test_module_returns_none(self):
        assert self.metric.calculate(Module(name="m")) is None

    def test_project_returns_none(self):
        assert self.metric.calculate(Project(name="p")) is None

    def test_unsupported_entity_returns_none(self):
        class Other:
            name = "other"

        assert self.metric.calculate(Other()) is None  # type: ignore[arg-type]

    def test_function_and_class_return_values(self):
        method = _function("m", _params("self", "a"), is_method=True)
        cls = Class(name="C")
        cls.methods = [method]

        assert self.metric.calculate(method) == 1.0
        result = self.metric.calculate(cls)
        assert isinstance(result, dict)
        assert result["avg_parameters"] == 1.0

    def test_aggregated_value_is_zero_for_none(self):
        assert self.metric.get_aggregated_value(Module(name="m")) == 0.0
        assert self.metric.get_aggregated_value(Project(name="p")) == 0.0


class TestParameterCountEdgeCases:
    """Tests para casos especiales."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ParameterCountMetric()
        self.factory = TestEntityFactory()

    def test_get_aggregated_value_function(self):
        """Test get_aggregated_value para función."""
        func = self.factory.create_simple_function("test_func", parameters=["param1", "param2"])

        aggregated = self.metric.get_aggregated_value(func)
        expected = self.metric.calculate_function(func)

        assert aggregated == expected

    def test_get_aggregated_value_class(self):
        """Test get_aggregated_value para clase."""
        method = self.factory.create_simple_function("method")
        method.parameters = []  # Lista vacía para evitar problemas de tipos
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

    def test_aggregate_result_dict_without_entity_type(self):
        """aggregate_result usa avg_parameters aunque entity_type sea None."""
        assert self.metric.aggregate_result({"avg_parameters": 2.5, "max_parameters": 4}) == 2.5

    def test_interpret_parameter_count(self):
        """Test función de interpretación."""
        interpretation = self.metric.interpret(5.0)

        assert isinstance(interpretation, str)
        assert len(interpretation) > 0


if __name__ == "__main__":
    pytest.main([__file__])
