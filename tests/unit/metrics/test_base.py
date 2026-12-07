"""Tests para el módulo base de métricas.

Este módulo contiene tests para IMetric, BaseMetric, excepciones
y funcionalidad base del sistema de métricas.
"""

import pytest

from pypex.metrics.base import (
    BaseMetric,
    IMetric,
    InvalidEntityError,
    MetricError,
    aggregate_with_keys,
    entity_type_of,
    first_key_value,
)
from pypex.metrics.thresholds import ComplexityLevel
from pypex.parser.code_entities import Class, Function, Module, Project
from tests.unit.metrics.test_utils import AssertionHelpers, TestEntityFactory


class TestIMetricInterface:
    """Tests para la interfaz IMetric."""

    def test_imetric_is_abstract(self):
        """Verifica que IMetric es abstracta y no se puede instanciar."""
        with pytest.raises(TypeError):
            IMetric()

    def test_imetric_has_required_methods(self):
        """Verifica que IMetric define todos los métodos abstractos necesarios."""
        required_methods = [
            "name",
            "description",
            "calculate",
            "calculate_function",
            "calculate_class",
            "calculate_module",
            "calculate_project",
            "get_thresholds",
            "interpret",
        ]

        for method_name in required_methods:
            assert hasattr(IMetric, method_name), f"IMetric debe definir {method_name}"


class TestMetricError:
    """Tests para la excepción MetricError."""

    def test_metric_error_creation(self):
        """Verifica que se puede crear MetricError correctamente."""
        error = MetricError("Test error message")
        assert str(error) == "Test error message"
        assert isinstance(error, Exception)

    def test_metric_error_inheritance(self):
        """Verifica que MetricError hereda correctamente de Exception."""
        error = MetricError("Test")
        assert isinstance(error, Exception)
        assert isinstance(error, MetricError)


class TestInvalidEntityError:
    """Tests para la excepción InvalidEntityError."""

    def test_invalid_entity_error_creation(self):
        """Verifica que se puede crear InvalidEntityError correctamente."""
        error = InvalidEntityError("Invalid entity type")
        assert str(error) == "Invalid entity type"
        assert isinstance(error, MetricError)
        assert isinstance(error, Exception)


class MockMetric(BaseMetric):
    """Métrica mock para testing de BaseMetric."""

    def __init__(self, name: str = "mock_metric", description: str = "Mock metric for testing"):
        super().__init__(name, description)
        self.function_calls = []
        self.class_calls = []
        self.module_calls = []
        self.project_calls = []

    def calculate_function(self, function: Function) -> float | None:
        """Mock implementation para funciones."""
        self.function_calls.append(function.name)
        # Simular cálculo basado en parámetros
        return float(len(function.parameters)) if function.parameters else 1.0

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        """Mock implementation para clases."""
        self.class_calls.append(cls.name)
        return {
            "method_count": float(len(cls.methods)),
            "attribute_count": float(len(cls.attributes)),
            "total_complexity": float(len(cls.methods) + len(cls.attributes)),
        }

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        """Mock implementation para módulos."""
        self.module_calls.append(module.name)
        return {
            "function_count": float(len(module.functions)),
            "class_count": float(len(module.classes)),
            "import_count": float(len(module.imports)),
        }

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        """Mock implementation para proyectos."""
        self.project_calls.append(project.name)
        return {
            "module_count": float(len(project.modules)),
            "total_entities": float(
                sum(len(m.functions) + len(m.classes) for m in project.modules)
            ),
        }


class TestBaseMetric:
    """Tests comprehensivos para BaseMetric."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.assertions = AssertionHelpers()
        self.metric = MockMetric()

    def test_initialization(self):
        """Verifica la inicialización correcta de BaseMetric."""
        metric = MockMetric("test_metric", "Test description")
        assert metric.name == "test_metric"
        assert metric.description == "Test description"

    def test_property_access(self):
        """Verifica el acceso a propiedades name y description."""
        assert isinstance(self.metric.name, str)
        assert isinstance(self.metric.description, str)
        assert len(self.metric.name) > 0
        assert len(self.metric.description) > 0

    def test_calculate_delegates_to_specific_methods(self):
        """Verifica que calculate() delega correctamente a métodos específicos."""
        # Test con Function
        function = self.factory.create_simple_function("test_func")
        result = self.metric.calculate(function)
        assert isinstance(result, float)
        assert "test_func" in self.metric.function_calls

        # Test con Class
        cls = self.factory.create_class_with_methods("TestClass")
        result = self.metric.calculate(cls)
        assert isinstance(result, dict)
        assert "TestClass" in self.metric.class_calls

        # Test con Module
        module = self.factory.create_module_with_entities("test_module")
        result = self.metric.calculate(module)
        assert isinstance(result, dict)
        assert "test_module" in self.metric.module_calls

    def test_calculate_with_project_raises_error(self):
        """Verifica que calculate() con Project lanza InvalidEntityError."""
        project = self.factory.create_project_with_modules("test_project")

        with pytest.raises(InvalidEntityError) as exc_info:
            self.metric.calculate(project)

        assert "Project" in str(exc_info.value)
        assert "calculate_project" in str(exc_info.value)

    def test_calculate_with_invalid_entity_raises_error(self):
        """Verifica que calculate() con entidad inválida lanza InvalidEntityError."""

        # Crear un objeto mock que no es una entidad válida pero tiene name
        class InvalidEntity:
            def __init__(self):
                self.name = "invalid_entity"

        invalid_entity = InvalidEntity()

        with pytest.raises(InvalidEntityError) as exc_info:
            self.metric.calculate(invalid_entity)

        assert "no está soportado" in str(exc_info.value)

    def test_calculate_function_implementation(self):
        """Verifica la implementación de calculate_function."""
        # Función sin parámetros
        func_no_params = self.factory.create_simple_function("no_params", parameters=[])
        result = self.metric.calculate_function(func_no_params)
        assert result == 1.0

        # Función con parámetros
        func_with_params = self.factory.create_simple_function(
            "with_params", parameters=["a", "b", "c"]
        )
        result = self.metric.calculate_function(func_with_params)
        assert result == 3.0

    def test_calculate_class_implementation(self):
        """Verifica la implementación de calculate_class."""
        cls = self.factory.create_class_with_methods(
            "TestClass", method_names=["method1", "method2"], attributes={"attr1", "attr2", "attr3"}
        )
        result = self.metric.calculate_class(cls)

        expected_keys = ["method_count", "attribute_count", "total_complexity"]
        self.assertions.assert_metric_result_structure(result, expected_keys)
        assert result["method_count"] == 2.0
        assert result["attribute_count"] == 3.0
        assert result["total_complexity"] == 5.0

    def test_calculate_module_implementation(self):
        """Verifica la implementación de calculate_module."""
        module = self.factory.create_module_with_entities(
            "TestModule", function_count=3, class_count=2, import_count=5
        )
        result = self.metric.calculate_module(module)

        expected_keys = ["function_count", "class_count", "import_count"]
        self.assertions.assert_metric_result_structure(result, expected_keys)
        assert result["function_count"] == 3.0
        assert result["class_count"] == 2.0
        assert result["import_count"] == 5.0

    def test_calculate_project_implementation(self):
        """Verifica la implementación de calculate_project."""
        project = self.factory.create_project_with_modules("TestProject", module_count=3)
        result = self.metric.calculate_project(project)

        expected_keys = ["module_count", "total_entities"]
        self.assertions.assert_metric_result_structure(result, expected_keys)
        assert result["module_count"] == 3.0
        assert result["total_entities"] > 0.0

    def test_get_aggregated_value_for_function(self):
        """Verifica get_aggregated_value para función."""
        func = self.factory.create_simple_function(parameters=["a", "b"])
        value = self.metric.get_aggregated_value(func)
        assert value == 2.0  # Número de parámetros

    def test_get_aggregated_value_for_class(self):
        """Verifica get_aggregated_value para clase."""
        cls = self.factory.create_class_with_methods("TestClass")
        value = self.metric.get_aggregated_value(cls)
        assert isinstance(value, float)
        assert value >= 0.0

    def test_get_aggregated_value_with_none_result(self):
        """Verifica get_aggregated_value cuando calculate devuelve None."""

        class MetricThatReturnsNone(BaseMetric):
            def __init__(self):
                super().__init__("none_metric", "Always returns None")

            def calculate_function(self, function: Function) -> None:
                return None

        metric = MetricThatReturnsNone()
        func = self.factory.create_simple_function()
        value = metric.get_aggregated_value(func)
        assert value == 0.0

    def test_get_aggregated_value_with_dict_result(self):
        """Verifica get_aggregated_value con resultado de diccionario."""
        cls = self.factory.create_class_with_methods()
        value = self.metric.get_aggregated_value(cls)
        assert isinstance(value, float)
        assert value >= 0.0

    def test_get_thresholds_default_implementation(self):
        """Verifica la implementación por defecto de get_thresholds."""
        thresholds = self.metric.get_thresholds()
        assert isinstance(thresholds, dict)

    def test_interpret_default_implementation(self):
        """Verifica la implementación por defecto de interpret."""
        interpretation = self.metric.interpret(5.0)
        assert isinstance(interpretation, str)
        assert interpretation in {level.value for level in ComplexityLevel}

    @pytest.mark.parametrize(
        "value,expected",
        [
            (0.0, "Baja"),
            (7.0, "Media"),
            (12.0, "Alta"),
            (100.0, "Muy Alta"),
        ],
    )
    def test_interpret_returns_complexity_level_value(self, value, expected):
        """interpret devuelve el .value de ComplexityLevel, no el nombre del enum."""
        # Umbrales por defecto de BaseMetric: 5 / 10 / 15
        assert self.metric.interpret(value) == expected

    def test_assert_threshold_consistency_accepts_complexity_levels(self):
        """El helper de tests valida contra los valores reales de ComplexityLevel."""
        AssertionHelpers.assert_threshold_consistency(self.metric, [0.0, 7.0, 12.0, 100.0])

    def test_metric_interface_compliance(self):
        """Verifica que la métrica cumple con la interfaz IMetric."""
        # Verificar propiedades básicas
        assert hasattr(self.metric, "name"), "La métrica debe tener propiedad 'name'"
        assert hasattr(self.metric, "description"), "La métrica debe tener propiedad 'description'"
        assert isinstance(self.metric.name, str), "El nombre debe ser string"
        assert isinstance(self.metric.description, str), "La descripción debe ser string"
        assert len(self.metric.name) > 0, "El nombre no puede estar vacío"
        assert len(self.metric.description) > 0, "La descripción no puede estar vacía"

        # Verificar métodos obligatorios
        assert callable(getattr(self.metric, "calculate", None)), "Debe implementar calculate()"
        assert callable(getattr(self.metric, "calculate_function", None)), (
            "Debe implementar calculate_function()"
        )
        assert callable(getattr(self.metric, "calculate_class", None)), (
            "Debe implementar calculate_class()"
        )
        assert callable(getattr(self.metric, "calculate_module", None)), (
            "Debe implementar calculate_module()"
        )
        assert callable(getattr(self.metric, "calculate_project", None)), (
            "Debe implementar calculate_project()"
        )
        assert callable(getattr(self.metric, "get_thresholds", None)), (
            "Debe implementar get_thresholds()"
        )
        assert callable(getattr(self.metric, "interpret", None)), "Debe implementar interpret()"


class TestBaseMetricEdgeCases:
    """Tests para casos extremos de BaseMetric."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = MockMetric()

    def test_empty_function(self):
        """Test con función vacía."""
        empty_func = self.factory.create_simple_function("empty", parameters=[])
        result = self.metric.calculate_function(empty_func)
        assert result == 1.0  # Valor por defecto de la implementación mock

    def test_empty_class(self):
        """Test con clase vacía."""
        empty_class = Class(name="EmptyClass")
        empty_class.methods = []
        empty_class.attributes = set()

        result = self.metric.calculate_class(empty_class)
        assert result["method_count"] == 0.0
        assert result["attribute_count"] == 0.0

    def test_empty_module(self):
        """Test con módulo vacío."""
        empty_module = Module(name="EmptyModule")
        empty_module.functions = []
        empty_module.classes = []
        empty_module.imports = []

        result = self.metric.calculate_module(empty_module)
        assert result["function_count"] == 0.0
        assert result["class_count"] == 0.0
        assert result["import_count"] == 0.0

    def test_empty_project(self):
        """Test con proyecto vacío."""
        empty_project = Project(name="EmptyProject")
        empty_project.modules = []

        result = self.metric.calculate_project(empty_project)
        assert result["module_count"] == 0.0
        assert result["total_entities"] == 0.0

    def test_large_function(self):
        """Test con función con muchos parámetros."""
        large_params = [f"param_{i}" for i in range(100)]
        large_func = self.factory.create_simple_function("large_func", parameters=large_params)

        result = self.metric.calculate_function(large_func)
        assert result == 100.0

    def test_get_aggregated_value_with_complex_dict(self):
        """Test get_aggregated_value con diccionario complejo."""

        class ComplexDictMetric(BaseMetric):
            def __init__(self):
                super().__init__("complex_dict", "Returns complex dict")

            def calculate_function(self, function: Function) -> dict[str, float]:
                return {
                    "value1": 10.0,
                    "value2": 20.0,
                    "non_numeric": "string",  # Valor no numérico
                    "total": 30.0,  # Valor total que debería usar
                }

        metric = ComplexDictMetric()
        func = self.factory.create_simple_function()
        value = metric.get_aggregated_value(func)
        assert value == 30.0  # Debe usar la clave 'total'

    def test_get_aggregated_value_with_dict_no_total_key(self):
        """Test get_aggregated_value con diccionario sin clave total."""

        class NoTotalKeyMetric(BaseMetric):
            def __init__(self):
                super().__init__("no_total", "No total key")

            def calculate_function(self, function: Function) -> dict[str, float]:
                return {"metric1": 5.0, "metric2": 3.0}

        metric = NoTotalKeyMetric()
        func = self.factory.create_simple_function()
        value = metric.get_aggregated_value(func)
        assert value == 8.0  # Suma de valores numéricos

    def test_get_aggregated_value_prefers_statistical_summary(self):
        class SummaryMetric(BaseMetric):
            def __init__(self):
                super().__init__("summary", "Returns a statistical summary")

            def calculate_class(self, cls: Class) -> dict[str, float]:
                return {"average": 3.0, "max": 5.0, "method_count": 4.0}

        metric = SummaryMetric()
        assert metric.get_aggregated_value(Class(name="C")) == 5.0


class TestBaseMetricIntegration:
    """Tests de integración para BaseMetric."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = MockMetric()

    def test_basic_functionality_integration(self):
        """Verifica funcionalidad básica de integración."""
        # Test con función simple
        simple_func = self.factory.create_simple_function()
        result = self.metric.calculate_function(simple_func)

        if result is not None:
            assert isinstance(result, (int, float)), "El resultado de función debe ser numérico"
            assert result >= 0.0, "El resultado debe ser no negativo"

        # Test con clase simple
        simple_class = self.factory.create_class_with_methods()
        class_result = self.metric.calculate_class(simple_class)

        if class_result is not None:
            assert isinstance(class_result, dict), "El resultado de clase debe ser diccionario"


@pytest.mark.parametrize(
    "entity_type,expected_result_type",
    [
        ("function", float),
        ("class", dict),
        ("module", dict),
        ("project", dict),
    ],
)
def test_calculate_return_types(entity_type, expected_result_type):
    """Test parametrizado para verificar tipos de retorno."""
    factory = TestEntityFactory()
    metric = MockMetric()

    if entity_type == "function":
        entity = factory.create_simple_function()
        result = metric.calculate_function(entity)
    elif entity_type == "class":
        entity = factory.create_class_with_methods()
        result = metric.calculate_class(entity)
    elif entity_type == "module":
        entity = factory.create_module_with_entities()
        result = metric.calculate_module(entity)
    elif entity_type == "project":
        entity = factory.create_project_with_modules()
        result = metric.calculate_project(entity)

    assert isinstance(result, expected_result_type), (
        f"{entity_type} debe retornar {expected_result_type.__name__}"
    )


if __name__ == "__main__":
    pytest.main([__file__])


class BareMetric(BaseMetric):
    """Métrica que no redefine nada: usa todos los comportamientos por defecto."""

    def __init__(self, name: str = "cyclomatic_complexity"):
        super().__init__(name, "Métrica sin cálculos propios")


class DirectMetric(IMetric):
    """Implementación directa de IMetric que delega en los cuerpos por defecto."""

    def __init__(self, result=None, name: str = "cyclomatic_complexity"):
        self._result = result
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return "directa"

    def calculate(self, entity):
        return self._result

    def calculate_function(self, function):
        return None

    def calculate_class(self, cls):
        return None

    def calculate_module(self, module):
        return None

    def calculate_project(self, project):
        return None

    def get_thresholds(self):
        return super().get_thresholds()

    def get_default_thresholds(self):
        return {"low": 1.0, "medium": 2.0, "high": 3.0}

    def interpret(self, value, component=None, entity_type=None):
        return super().interpret(value, component, entity_type)


def _cc_thresholds() -> dict[str, float]:
    from pypex.metrics.thresholds import get_threshold_config

    return get_threshold_config().get_thresholds("cyclomatic_complexity")


class TestBaseMetricDefaults:
    def test_entity_specific_calculations_default_to_none(self):
        metric = BareMetric()

        assert metric.calculate(Function(name="f")) is None
        assert metric.calculate(Class(name="C")) is None
        assert metric.calculate(Module(name="m")) is None
        assert metric.calculate_project(Project(name="p")) is None
        assert metric.get_aggregated_value(Class(name="C")) == 0.0

    def test_generic_default_thresholds_warn(self, caplog):
        metric = BareMetric("sin_umbrales")

        with caplog.at_level("WARNING", logger="pypex"):
            thresholds = metric.get_default_thresholds()

        assert thresholds == {"low": 5.0, "medium": 10.0, "high": 15.0}
        assert any("umbrales genéricos" in r.getMessage() for r in caplog.records)

    def test_thresholds_for_entity_default_to_metric_thresholds(self):
        assert BareMetric().get_thresholds_for_entity("class") == _cc_thresholds()

    def test_count_high_values_uses_medium_threshold(self):
        medium = _cc_thresholds()["medium"]

        count = BareMetric().count_high_values([medium - 1, medium, medium + 5])

        assert count == 2

    def test_aggregate_result_without_numbers_is_none(self):
        metric = BareMetric()

        assert metric.aggregate_result({"label": "x", "flag": True}) is None
        assert metric.aggregate_result({"max": 4.0, "average": 2.0}) == 4.0
        assert metric.aggregate_result({"a": 1, "b": 2.5}) == 3.5


class TestIMetricDefaultBodies:
    def test_thresholds_and_interpretation_come_from_threshold_config(self):
        metric = DirectMetric()
        thresholds = _cc_thresholds()

        assert metric.get_thresholds() == thresholds
        assert metric.get_thresholds_for_entity("function") == thresholds
        assert metric.interpret(0) == ComplexityLevel.LOW.value
        assert metric.interpret(thresholds["high"]) == ComplexityLevel.VERY_HIGH.value

    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            (None, 0.0),
            (7, 7.0),
            ({"sum": 4, "other": 100}, 4.0),
            ({"a": 1.5, "b": 2}, 3.5),
        ],
    )
    def test_get_aggregated_value(self, result, expected):
        assert DirectMetric(result).get_aggregated_value(Function(name="f")) == expected

    def test_get_aggregated_value_without_numbers_warns_and_returns_zero(self, caplog):
        metric = DirectMetric({"label": "sin números"})

        with caplog.at_level("WARNING", logger="pypex"):
            value = metric.get_aggregated_value(Function(name="f"))

        assert value == 0.0
        assert any("valor agregado" in r.getMessage() for r in caplog.records)


class DeclaredMetric(BaseMetric):
    """Métrica que declara su identidad y sus umbrales como atributos de clase."""

    NAME = "declarada"
    DESCRIPTION = "Métrica declarativa"
    DEFAULT_THRESHOLDS = {"low": 1.0, "medium": 2.0, "high": 3.0}


class TestBaseMetricClassAttributes:
    def test_name_and_description_come_from_class_attributes(self):
        metric = DeclaredMetric()

        assert metric.name == "declarada"
        assert metric.description == "Métrica declarativa"

    def test_constructor_arguments_override_class_attributes(self):
        metric = DeclaredMetric("otra", "Otra descripción")

        assert metric.name == "otra"
        assert metric.description == "Otra descripción"

    def test_default_thresholds_are_a_copy_of_the_declared_ones(self, caplog):
        metric = DeclaredMetric()

        with caplog.at_level("WARNING", logger="pypex"):
            thresholds = metric.get_default_thresholds()
        thresholds["low"] = 99.0

        assert metric.get_default_thresholds() == {"low": 1.0, "medium": 2.0, "high": 3.0}
        assert not any("umbrales genéricos" in r.getMessage() for r in caplog.records)


class TestAggregationHelpers:
    def test_first_key_value_follows_key_priority(self):
        result = {"b": 2, "a": 1}

        assert first_key_value(result, ("missing", "a", "b")) == 1.0
        assert first_key_value(result, ("missing",)) is None

    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            (None, None),
            (3, 3.0),
            ({"preferred": 5, "total": 9}, 5.0),
            # Sin claves preferidas se usa el agregado genérico de IMetric
            ({"total": 9, "other": 1}, 9.0),
            ({"a": 1, "b": 2.5}, 3.5),
            ({"label": "x"}, None),
        ],
    )
    def test_aggregate_with_keys(self, result, expected):
        assert aggregate_with_keys(result, ("preferred",)) == expected

    @pytest.mark.parametrize(
        ("entity", "expected"),
        [
            (Function(name="f"), "function"),
            (Class(name="C"), "class"),
            (Module(name="m"), "module"),
            (Project(name="p"), "project"),
            (object(), None),
        ],
    )
    def test_entity_type_of(self, entity, expected):
        assert entity_type_of(entity) == expected
