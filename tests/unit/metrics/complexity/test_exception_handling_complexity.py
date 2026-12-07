"""Tests comprehensivos para la métrica de Complejidad de Manejo de Excepciones.

Este módulo contiene tests exhaustivos que cubren todos los aspectos
de la métrica de complejidad de manejo de excepciones, incluyendo edge cases.
"""

import pytest

from pypex.metrics.complexity.exception_handling_complexity import ExceptionHandlingComplexityMetric
from pypex.parser.code_entities import Class, Function
from tests.unit.metrics.test_utils import AssertionHelpers, TestEntityFactory


class TestExceptionHandlingComplexityBasic:
    """Tests básicos para la métrica de Complejidad de Manejo de Excepciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.assertions = AssertionHelpers()
        self.metric = ExceptionHandlingComplexityMetric()

    def test_metric_properties(self):
        """Verifica las propiedades básicas de la métrica."""
        assert self.metric.name == "exception_handling_complexity"
        assert "excepciones" in self.metric.description.lower()
        assert "manejo" in self.metric.description.lower()
        assert "complejidad" in self.metric.description.lower()
        assert len(self.metric.description) > 50  # Descripción detallada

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


_EXCEPTIONS = ("ValueError", "TypeError", "KeyError", "OSError", "RuntimeError")


def _try_block(handlers: int, indent: str = "    ") -> str:
    """Bloque ``try`` con ``handlers`` cláusulas ``except`` (con 0, un ``finally``)."""
    lines = [f"{indent}try:", f"{indent}    risky()"]
    for i in range(handlers):
        lines += [f"{indent}except {_EXCEPTIONS[i % len(_EXCEPTIONS)]}:", f"{indent}    pass"]
    if handlers == 0:
        lines += [f"{indent}finally:", f"{indent}    cleanup()"]
    return "\n".join(lines) + "\n"


def _function(name: str, *handlers_per_try: int) -> Function:
    """Función real con un ``try`` secuencial por cada número de manejadores dado."""
    body = "".join(_try_block(handlers) for handlers in handlers_per_try) or "    pass\n"
    return TestEntityFactory.create_function_from_code(f"def {name}():\n{body}", name)


def _class(name: str, *methods: tuple[int, ...]) -> Class:
    """Clase cuyos métodos tienen un ``try`` por cada número de manejadores indicado."""
    cls = Class(name=name)
    cls.methods = [_function(f"m{i}", *handlers) for i, handlers in enumerate(methods)]
    return cls


class TestExceptionHandlingComplexityFunctions:
    """Tests para cálculo de complejidad de manejo de excepciones en funciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ExceptionHandlingComplexityMetric()

    def test_function_no_exception_handling(self):
        """Test función sin manejo de excepciones (complejidad = 0)."""
        assert self.metric.calculate_function(_function("no_exceptions")) == 0.0

    def test_function_simple_try_except(self):
        """Test función con try-except simple."""
        result = self.metric.calculate_function(_function("simple_try_except", 1))

        assert result == 2.0  # 1 try + 1 except

    def test_function_multiple_except_handlers(self):
        """Test función con múltiples manejadores de excepciones."""
        result = self.metric.calculate_function(_function("multiple_except", 3))

        assert result == 4.0  # 1 try + 3 except

    def test_function_nested_try_blocks(self):
        """Test función con bloques try anidados."""
        code = """
def nested_try():
    try:
        try:
            risky()
        except TypeError:
            fallback()
    except ValueError:
        log()
"""
        func = TestEntityFactory.create_function_from_code(code, "nested_try")

        assert self.metric.calculate_function(func) == 4.0  # 2 try + 2 except

    def test_function_complex_exception_handling(self):
        """Test función con manejo complejo de excepciones."""
        result = self.metric.calculate_function(_function("complex_exceptions", 2, 2, 1))

        assert result == 8.0  # 3 try + 5 except

    def test_function_only_try_blocks(self):
        """Test función con solo bloques try/finally (sin except)."""
        result = self.metric.calculate_function(_function("only_try", 0, 0))

        assert result == 2.0  # 2 try + 0 except

    def test_try_star_handlers_count(self):
        """Los ``except*`` cuentan como manejadores de su bloque try."""
        code = """
def grouped():
    try:
        risky()
    except* ValueError:
        pass
    except* TypeError:
        pass
"""
        func = TestEntityFactory.create_function_from_code(code, "grouped")

        assert self.metric.calculate_function(func) == 3.0

    def test_nested_definitions_not_counted(self):
        """Los try de funciones o clases anidadas no suman a la función contenedora."""
        code = """
def outer():
    def inner():
        try:
            risky()
        except ValueError:
            pass

    class Local:
        def method(self):
            try:
                risky()
            except ValueError:
                pass

    return inner
"""
        func = TestEntityFactory.create_function_from_code(code, "outer")

        assert self.metric.calculate_function(func) == 0.0


class TestExceptionHandlingComplexityClasses:
    """Tests para cálculo de complejidad de manejo de excepciones en clases."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ExceptionHandlingComplexityMetric()
        self.assertions = AssertionHelpers()

    def test_empty_class(self):
        """Test clase sin métodos."""
        empty_class = Class(name="EmptyClass")
        empty_class.methods = []

        result = self.metric.calculate_class(empty_class)

        expected_keys = ["average", "max", "method_count", "methods_with_exceptions"]
        self.assertions.assert_metric_result_structure(result, expected_keys)

        assert result["average"] == 0.0
        assert result["max"] == 0.0
        assert result["method_count"] == 0.0
        assert result["methods_with_exceptions"] == 0.0

    def test_class_with_no_exception_handling(self):
        """Test clase con métodos sin manejo de excepciones."""
        result = self.metric.calculate_class(_class("NoExceptionsClass", (), (), ()))

        assert result["average"] == 0.0  # Todos sin excepciones
        assert result["max"] == 0.0
        assert result["method_count"] == 3.0
        assert result["methods_with_exceptions"] == 0.0  # Ninguno con excepciones

    def test_class_with_exception_handling(self):
        """Test clase con métodos que manejan excepciones."""
        # Sin excepciones = 0; try-except simple = 2; complejo (2 try, 3 except) = 5
        cls = _class("ExceptionsClass", (), (1,), (2, 1))

        result = self.metric.calculate_class(cls)

        assert result["average"] == pytest.approx(2.33, abs=0.01)  # (0+2+5)/3
        assert result["max"] == 5.0
        assert result["method_count"] == 3.0
        assert result["methods_with_exceptions"] == 2.0  # Dos métodos con excepciones

    def test_class_all_methods_with_exceptions(self):
        """Test clase donde todos los métodos manejan excepciones."""
        cls = _class("AllExceptionsClass", (1,), (1, 1))  # 2 y 4

        result = self.metric.calculate_class(cls)

        assert result["average"] == 3.0  # (2+4)/2
        assert result["max"] == 4.0
        assert result["method_count"] == 2.0
        assert result["methods_with_exceptions"] == 2.0  # Todos los métodos

    def test_class_high_exception_complexity(self):
        """Test clase con alta complejidad de manejo de excepciones."""
        cls = _class("HighExceptionClass", (2, 2, 2, 2))  # 4 try + 8 except

        result = self.metric.calculate_class(cls)

        assert result["average"] == 12.0
        assert result["max"] == 12.0
        assert result["method_count"] == 1.0
        assert result["methods_with_exceptions"] == 1.0


class TestExceptionHandlingComplexityModulesAndProjects:
    """Tests para módulos y proyectos (que devuelven None)."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = ExceptionHandlingComplexityMetric()

    def test_module_returns_none(self):
        """Test que módulos devuelven None."""
        module = self.factory.create_module_with_entities("test_module")

        result = self.metric.calculate_module(module)

        assert result is None

    def test_project_returns_none(self):
        """Test que proyectos devuelven None."""
        project = self.factory.create_project_with_modules("test_project")

        result = self.metric.calculate_project(project)

        assert result is None


class TestExceptionHandlingComplexityEdgeCases:
    """Tests para casos extremos y edge cases."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = ExceptionHandlingComplexityMetric()

    def test_function_without_ast_node(self):
        """Sin nodo AST no hay bloques try que contar: la complejidad es 0."""
        func = self.factory.create_simple_function("no_ast")

        assert func.astroid_node is None
        assert self.metric.calculate_function(func) == 0.0

    def test_function_with_high_exception_counts(self):
        """Test función con conteos muy altos de excepciones."""
        func = _function("high_exc", *([2] * 10))  # 10 try + 20 except

        assert self.metric.calculate_function(func) == 30.0

    def test_get_aggregated_value_function(self):
        """Test get_aggregated_value para función."""
        aggregated = self.metric.get_aggregated_value(_function("test_func", 2))

        assert aggregated == 3.0  # 1 try + 2 except

    def test_get_aggregated_value_class(self):
        """Test get_aggregated_value para clase."""
        cls = _class("Aggregated", (1,), (0,), ())  # 2, 1 y 0

        aggregated = self.metric.get_aggregated_value(cls)

        # Para clases, se usa el máximo de complejidad y no se suman estadísticas.
        assert aggregated == 2.0

    def test_get_aggregated_value_module(self):
        """Test get_aggregated_value para módulo."""
        module = self.factory.create_module_with_entities("test_module")

        aggregated = self.metric.get_aggregated_value(module)

        # Para módulos, debe devolver 0.0 ya que calculate devuelve None
        assert aggregated == 0.0


class TestExceptionHandlingComplexityIntegration:
    """Tests de integración para la métrica de Complejidad de Manejo de Excepciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = ExceptionHandlingComplexityMetric()
        self.factory = TestEntityFactory()

    def test_thresholds_configuration(self):
        """Los umbrales por defecto son los documentados y crecientes."""
        thresholds = self.metric.get_thresholds()

        assert thresholds == {"low": 3.0, "medium": 6.0, "high": 9.0}
        assert thresholds["low"] < thresholds["medium"] < thresholds["high"]

    def test_interpretation_with_known_values(self):
        """Cada valor cae en el nivel de su umbral (el umbral es el inicio del nivel)."""
        assert self.metric.interpret(0.0) == "Baja"
        assert self.metric.interpret(2.0) == "Baja"
        assert self.metric.interpret(3.0) == "Media"
        assert self.metric.interpret(6.0) == "Alta"
        assert self.metric.interpret(9.0) == "Muy Alta"

    def test_realistic_function_analysis(self):
        """Test con análisis de función realista."""
        code = """
def file_processor(path):
    try:
        with open(path) as handle:
            return handle.read()
    except FileNotFoundError:
        return None
    except PermissionError:
        raise
"""
        func = TestEntityFactory.create_function_from_code(code, "file_processor")

        result = self.metric.calculate_function(func)

        assert result == 3.0  # 1 try + 2 except

        # Verificar interpretación
        interpretation = self.metric.interpret(result)
        assert isinstance(interpretation, str)
        assert len(interpretation) > 0

    def test_class_statistics_consistency(self):
        """Test que las estadísticas de clase son consistentes."""
        cls = _class("ConsistencyTest", (), (1,), (2, 2))  # 0, 2 y 6

        result = self.metric.calculate_class(cls)

        # Verificar consistencia de estadísticas
        assert result["max"] >= result["average"]
        assert result["method_count"] == 3.0
        assert result["methods_with_exceptions"] == 2.0  # Solo los métodos con try


@pytest.mark.parametrize(
    "handlers_per_try,expected_complexity",
    [
        ((), 0.0),
        ((0,), 1.0),
        ((1,), 2.0),
        ((3,), 4.0),
        ((0, 1, 1), 5.0),
        ((2, 2, 1), 8.0),
    ],
)
def test_exception_handling_complexity_calculation(handlers_per_try, expected_complexity):
    """Cada bloque try suma 1 más su número de manejadores."""
    metric = ExceptionHandlingComplexityMetric()

    result = metric.calculate_function(_function("test_func", *handlers_per_try))

    assert result == expected_complexity


@pytest.mark.parametrize(
    "methods,expected_stats",
    [
        (((), (), ()), {"avg": 0.0, "max": 0.0, "with_exc": 0}),
        (((1,), (), ()), {"avg": 0.67, "max": 2.0, "with_exc": 1}),
        (((1,), (2,), (2, 1)), {"avg": 3.33, "max": 5.0, "with_exc": 3}),
        (((), (3, 2), (1,)), {"avg": 3.0, "max": 7.0, "with_exc": 2}),
    ],
)
def test_class_exception_handling_complexity_aggregation(methods, expected_stats):
    """Agregación por clase de la complejidad de manejo de excepciones de sus métodos."""
    metric = ExceptionHandlingComplexityMetric()

    result = metric.calculate_class(_class("Aggregated", *methods))

    assert abs(result["average"] - expected_stats["avg"]) < 0.01  # Tolerancia para decimales
    assert result["max"] == expected_stats["max"]
    assert result["methods_with_exceptions"] == expected_stats["with_exc"]


if __name__ == "__main__":
    pytest.main([__file__])
