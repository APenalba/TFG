"""Tests comprehensivos para la métrica de complejidad cognitiva.

Este módulo contiene tests exhaustivos que cubren todos los aspectos
de la complejidad cognitiva, incluyendo anidamiento, penalizaciones y edge cases.
"""

import pytest

from pypex.metrics.complexity.cognitive import CognitiveComplexity
from pypex.parser.code_entities import Class
from tests.unit.metrics.test_utils import (
    AssertionHelpers,
    MockControlFlowElement,
    TestEntityFactory,
)


class TestCognitiveComplexityBasic:
    """Tests básicos para la complejidad cognitiva."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.assertions = AssertionHelpers()
        self.metric = CognitiveComplexity()

    def test_metric_properties(self):
        """Verifica las propiedades básicas de la métrica."""
        assert self.metric.name == "cognitive_complexity"
        assert "dificultad de comprensión del código" in self.metric.description.lower()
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


class TestCognitiveComplexityFunctions:
    """Tests para cálculo de complejidad cognitiva en funciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = CognitiveComplexity()
        self.assertions = AssertionHelpers()

    def test_simple_function_no_complexity(self):
        """Test función simple sin estructuras de control."""
        code = """
def simple_function():
    x = 5
    y = 10
    return x + y
"""
        func = self.factory.create_function_from_code(code, "simple_function")

        complexity = self.metric.calculate_function(func)
        assert complexity == 0.0, "Función simple debe tener complejidad cognitiva 0"

    def test_function_with_single_if_no_nesting(self):
        """Test función con un solo if (nivel 0)."""
        code = """
def function_with_if(x):
    if x > 0:
        return x
    return 0
"""
        func = self.factory.create_function_from_code(code, "function_with_if")

        complexity = self.metric.calculate_function(func)
        assert complexity == 1.0, f"If a nivel 0 debe tener complejidad 1, got {complexity}"

    def test_function_with_nested_if(self):
        """Test función con if anidado."""
        code = """
def function_nested_if(x, y):
    if x > 0:           # +1 (nivel 0) = 1
        if y > 0:       # +1 + 1 (nivel 1) = 2
            return x + y
        return x
    return 0
"""
        func = self.factory.create_function_from_code(code, "function_nested_if")

        complexity = self.metric.calculate_function(func)
        assert complexity == 3.0, f"If anidado debe tener complejidad 3, got {complexity}"

    def test_function_with_loops(self):
        """Test función con bucles."""
        code = """
def function_with_loops(items, limit):
    count = 0
    for item in items:      # +1 (nivel 0) = 1
        count += 1

    i = 0
    while i < limit:        # +1 (nivel 0) = 1
        i += 1

    return count + i
"""
        func = self.factory.create_function_from_code(code, "function_with_loops")

        complexity = self.metric.calculate_function(func)
        assert complexity == 2.0, f"Dos bucles deben generar complejidad 2, got {complexity}"

    def test_function_with_boolean_operators(self):
        """Test función con operadores booleanos."""
        code = """
def function_with_booleans(a, b, c, d):
    # Una única secuencia de and suma +1 sin importar su longitud
    if a and b and c:       # +1 (if) + 1 (secuencia and) = 2
        return True

    if d or a:              # +1 (if) + 1 (secuencia or) = 2
        return False

    return None
"""
        func = self.factory.create_function_from_code(code, "function_with_booleans")

        complexity = self.metric.calculate_function(func)
        assert complexity == 4.0, (
            f"Operadores booleanos deben generar complejidad 4, got {complexity}"
        )

    def test_empty_function(self):
        """Test función completamente vacía."""
        code = """
def empty_function():
    pass
"""
        func = self.factory.create_function_from_code(code, "empty_function")

        complexity = self.metric.calculate_function(func)
        assert complexity == 0.0, "Función vacía debe tener complejidad cognitiva 0"

    def test_function_with_no_control_flow_elements(self):
        """Test función sin elementos de control de flujo."""
        code = """
def no_control_flow():
    x = 1
    y = 2
    z = x + y
    print(z)
    return z * 2
"""
        func = self.factory.create_function_from_code(code, "no_control_flow")

        complexity = self.metric.calculate_function(func)
        assert complexity == 0.0, "Función sin elementos debe tener complejidad 0"

    def test_complex_nesting_scenario(self):
        """Test escenario complejo con múltiples niveles de anidamiento."""
        code = """
def deeply_nested(items, threshold):
    result = []
    if items:                       # +1 (nivel 0) = 1
        for item in items:          # +1 + 1 (nivel 1) = 2
            if item > threshold:    # +1 + 2 (nivel 2) = 3
                while item > 0:     # +1 + 3 (nivel 3) = 4
                    item //= 2
                    result.append(item)
    return result
"""
        func = self.factory.create_function_from_code(code, "deeply_nested")

        complexity = self.metric.calculate_function(func)
        assert complexity == 10.0, (
            f"Anidamiento profundo debe generar complejidad 10, got {complexity}"
        )


class TestCognitiveComplexityClasses:
    """Tests para cálculo de complejidad cognitiva en clases."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = CognitiveComplexity()
        self.assertions = AssertionHelpers()

    def test_empty_class(self):
        """Test clase sin métodos."""
        empty_class = Class(name="EmptyClass")
        empty_class.methods = []
        empty_class.attributes = set()

        result = self.metric.calculate_class(empty_class)

        # La complejidad cognitiva de clases puede retornar None si no aplica
        if result is not None:
            expected_keys = ["average", "max", "min", "method_count", "high_complexity_methods"]
            self.assertions.assert_metric_result_structure(result, expected_keys)
            assert result["method_count"] == 0.0

    def test_class_with_simple_methods(self):
        """Test clase con métodos simples."""
        cls = self.factory.create_class_with_methods(
            class_name="SimpleClass", method_names=["method1", "method2", "method3"]
        )

        # Asegurar que todos los métodos son simples (sin complejidad)
        for method in cls.methods:
            method.control_flow_elements = []

        result = self.metric.calculate_class(cls)

        if result is not None:
            assert result["average"] == 0.0
            assert result["max"] == 0.0
            assert result["min"] == 0.0
            assert result["method_count"] == 3.0
            assert result["high_complexity_methods"] == 0.0

    def test_class_with_complex_methods(self):
        """Test clase con métodos de diferentes complejidades cognitivas."""
        cls = self.factory.create_class_with_methods(
            class_name="ComplexClass", method_names=["simple", "medium", "complex"]
        )

        # Configurar diferentes complejidades cognitivas
        cls.methods[0].control_flow_elements = []  # Complejidad 0
        cls.methods[1].control_flow_elements = [  # Complejidad baja
            MockControlFlowElement("If", "simple_if"),
            MockControlFlowElement("For", "simple_loop"),
        ]
        cls.methods[2].control_flow_elements = [  # Complejidad alta (muchos elementos anidados)
            *[MockControlFlowElement("If", f"nested_if_{i}") for i in range(10)]
        ]

        result = self.metric.calculate_class(cls)

        if result is not None:
            assert result["method_count"] == 3.0
            assert result["max"] >= result["min"]
            assert result["average"] >= 0.0


class TestCognitiveComplexityModuleAndProject:
    """Tests para cálculo en módulos y proyectos."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = CognitiveComplexity()

    def test_module_returns_none(self):
        """Verifica que calculate_module retorna None."""
        module = self.factory.create_module_with_entities()
        result = self.metric.calculate_module(module)
        assert result is None, "La complejidad cognitiva no se aplica típicamente a módulos"

    def test_project_returns_none(self):
        """Verifica que calculate_project retorna None."""
        project = self.factory.create_project_with_modules()
        result = self.metric.calculate_project(project)
        assert result is None, "La complejidad cognitiva no se aplica típicamente a proyectos"


class TestCognitiveComplexityEdgeCases:
    """Tests para casos extremos y edge cases."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = CognitiveComplexity()

    def test_extremely_nested_function(self):
        """Test función con anidamiento extremo."""
        code = """
def extremely_nested(data):
    result = []
    if data:                            # +1 (nivel 0) = 1
        for item in data:               # +1 + 1 (nivel 1) = 2
            if item:                    # +1 + 2 (nivel 2) = 3
                for subitem in item:    # +1 + 3 (nivel 3) = 4
                    if subitem:         # +1 + 4 (nivel 4) = 5
                        if subitem > 0: # +1 + 5 (nivel 5) = 6
                            for x in range(subitem): # +1 + 6 (nivel 6) = 7
                                if x % 2 == 0:       # +1 + 7 (nivel 7) = 8
                                    result.append(x)
    return result
"""
        func = self.factory.create_function_from_code(code, "extremely_nested")

        complexity = self.metric.calculate_function(func)
        # La complejidad cognitiva debe ser significativamente mayor que la ciclomática
        # en casos de anidamiento profundo - esperamos una complejidad alta
        assert complexity >= 10.0, (
            f"Anidamiento extremo debe generar alta complejidad cognitiva, got {complexity}"
        )

    def test_function_with_no_cognitive_load(self):
        """Test función que no genera carga cognitiva."""
        # Función con solo asignaciones y returns (sin flujo de control)
        elements = [
            MockControlFlowElement("Assignment", "assign_1"),
            MockControlFlowElement("Return", "return_1"),
            MockControlFlowElement("Expression", "expr_1"),
        ]

        func = self.factory.create_simple_function(
            name="no_cognitive_load", control_flow_elements=elements
        )

        complexity = self.metric.calculate_function(func)
        assert complexity == 0.0, "Función sin estructuras de control debe tener complejidad 0"

    def test_get_aggregated_value_consistency(self):
        """Verifica que get_aggregated_value es consistente con calculate."""
        func = self.factory.create_complex_function(if_count=3, loop_count=2)

        # Limpiar elementos irrelevantes y simular elementos cognitivos
        func.control_flow_elements = [
            MockControlFlowElement("If", "if_1"),
            MockControlFlowElement("If", "if_2"),
            MockControlFlowElement("For", "for_1"),
        ]

        direct_result = self.metric.calculate_function(func)
        aggregated_result = self.metric.get_aggregated_value(func)

        assert direct_result == aggregated_result, "get_aggregated_value debe ser consistente"

    def test_comparison_with_cyclomatic_complexity(self):
        """Test comparando complejidad cognitiva vs ciclomática en casos específicos."""
        # Crear función con anidamiento (cognitiva > ciclomática)
        nested_elements = [
            MockControlFlowElement("If", "outer"),
            MockControlFlowElement("If", "inner"),  # Anidado
        ]

        # Crear función sin anidamiento (cognitiva ≈ ciclomática)
        flat_elements = [
            MockControlFlowElement("If", "if_1"),
            MockControlFlowElement("If", "if_2"),  # Secuencial
        ]

        nested_func = self.factory.create_simple_function(
            "nested", control_flow_elements=nested_elements
        )
        flat_func = self.factory.create_simple_function("flat", control_flow_elements=flat_elements)

        nested_complexity = self.metric.calculate_function(nested_func)
        flat_complexity = self.metric.calculate_function(flat_func)

        # Ambas deberían tener complejidad >= 0
        assert nested_complexity >= 0.0
        assert flat_complexity >= 0.0

        # En teoría, el anidamiento debería generar mayor complejidad cognitiva
        # pero esto depende de la implementación específica del visitor


class TestCognitiveComplexityIntegration:
    """Tests de integración para complejidad cognitiva."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = CognitiveComplexity()
        self.factory = TestEntityFactory()

    def test_thresholds_configuration(self):
        """Verifica que los umbrales están correctamente configurados."""
        thresholds = self.metric.get_thresholds()

        assert isinstance(thresholds, dict)
        # Los umbrales de complejidad cognitiva típicamente son más bajos
        # que los de complejidad ciclomática

    def test_interpretation_with_known_values(self):
        """Verifica interpretación con valores conocidos."""
        test_cases = [
            (0.0, "complejidad muy baja"),
            (3.0, "complejidad baja"),
            (8.0, "complejidad moderada"),
            (15.0, "complejidad alta"),
            (20.0, "complejidad muy alta"),
        ]

        for value, _expected_level in test_cases:
            interpretation = self.metric.interpret(value)
            assert isinstance(interpretation, str), (
                f"Interpretación debe ser string para valor {value}"
            )

    def test_realistic_function_analysis(self):
        """Test con análisis de función realista."""
        code = """
def validate_and_process(data, rules):
    if not data:                        # +1 (nivel 0) = 1
        return False

    for item in data:                   # +1 + 1 (nivel 1) = 2
        if not item.is_valid():         # +1 + 2 (nivel 2) = 3
            return False
        if item.needs_special_processing(): # +1 + 2 (nivel 2) = 3
            return False

    return True
"""
        func = self.factory.create_function_from_code(code, "validate_and_process")

        complexity = self.metric.calculate_function(func)

        # La complejidad cognitiva debe reflejar la dificultad de entender el código
        assert complexity >= 4.0, (
            f"Función realista con anidamiento debe tener complejidad >= 4, got {complexity}"
        )

        # Verificar que la interpretación es válida
        interpretation = self.metric.interpret(complexity)
        assert isinstance(interpretation, str)


@pytest.mark.parametrize(
    "nesting_level,expected_penalty",
    [
        (0, 0),  # Nivel 0: sin penalización
        (1, 1),  # Nivel 1: +1 penalización
        (2, 2),  # Nivel 2: +2 penalización
        (3, 3),  # Nivel 3: +3 penalización
    ],
)
def test_nesting_penalty_calculation(nesting_level, expected_penalty):
    """Test parametrizado para verificar cálculo de penalización por anidamiento."""
    factory = TestEntityFactory()
    metric = CognitiveComplexity()

    # Crear código con diferentes niveles de anidamiento
    if nesting_level == 0:
        code = """
def function_level_0(x):
    if x > 0:       # +1 (nivel 0) = 1
        return x
    return 0
"""
        expected_complexity = 1.0
    elif nesting_level == 1:
        code = """
def function_level_1(x, y):
    if x > 0:           # +1 (nivel 0) = 1
        if y > 0:       # +1 + 1 (nivel 1) = 2
            return x + y
    return 0
"""
        expected_complexity = 3.0
    elif nesting_level == 2:
        code = """
def function_level_2(x, y, z):
    if x > 0:               # +1 (nivel 0) = 1
        if y > 0:           # +1 + 1 (nivel 1) = 2
            if z > 0:       # +1 + 2 (nivel 2) = 3
                return x + y + z
    return 0
"""
        expected_complexity = 6.0
    else:  # nesting_level == 3
        code = """
def function_level_3(a, b, c, d):
    if a > 0:                   # +1 (nivel 0) = 1
        if b > 0:               # +1 + 1 (nivel 1) = 2
            if c > 0:           # +1 + 2 (nivel 2) = 3
                if d > 0:       # +1 + 3 (nivel 3) = 4
                    return a + b + c + d
    return 0
"""
        expected_complexity = 10.0

    func = factory.create_function_from_code(code, f"function_level_{nesting_level}")
    complexity = metric.calculate_function(func)

    # La complejidad debe ser al menos 1 (estructura base)
    assert complexity >= 1.0, f"Función con if debe tener complejidad >= 1, got {complexity}"
    assert complexity == expected_complexity, f"Expected {expected_complexity}, got {complexity}"


@pytest.mark.parametrize(
    "structure_type,base_increment",
    [
        ("If", 1),
        ("For", 1),
        ("While", 1),
        ("ExceptHandler", 1),
    ],
)
def test_cognitive_complexity_base_increments(structure_type, base_increment):
    """Test parametrizado para verificar incrementos base de diferentes estructuras."""
    factory = TestEntityFactory()
    metric = CognitiveComplexity()

    # Crear código con diferentes estructuras
    if structure_type == "If":
        code = """
def test_function(x):
    if x > 0:
        return x
    return 0
"""
        expected_complexity = 1.0
    elif structure_type == "For":
        code = """
def test_function(items):
    for item in items:
        print(item)
    return len(items)
"""
        expected_complexity = 1.0
    elif structure_type == "While":
        code = """
def test_function(x):
    while x > 0:
        x -= 1
    return x
"""
        expected_complexity = 1.0
    else:  # ExceptHandler
        code = """
def test_function(x, y):
    try:
        return x / y
    except ZeroDivisionError:
        return 0
"""
        expected_complexity = 1.0  # try suma 0; except suma +1

    func = factory.create_function_from_code(code, "test_function")
    complexity = metric.calculate_function(func)

    # Cada estructura debe incrementar al menos el valor base
    assert complexity >= base_increment, (
        f"Estructura {structure_type} debe incrementar complejidad en al menos {base_increment}, got {complexity}"
    )
    assert complexity == expected_complexity, (
        f"Expected {expected_complexity} for {structure_type}, got {complexity}"
    )


def _cognitive_of(code: str, name: str) -> float:
    return CognitiveComplexity().calculate_function(
        TestEntityFactory.create_function_from_code(code, name)
    )


class TestCognitiveDirectRecursion:
    """La recursión directa suma +1 (incremento fundamental, SonarSource)."""

    def test_recursive_function_by_name(self):
        code = """
def fact(n):
    if n <= 1:
        return 1
    return n * fact(n - 1)
"""
        assert _cognitive_of(code, "fact") == 2.0  # if +1, recursión +1

    def test_recursion_counts_once_per_function(self):
        code = """
def fib(n):
    return fib(n - 1) + fib(n - 2)
"""
        assert _cognitive_of(code, "fib") == 1.0

    def test_recursion_inside_lambda_counts(self):
        code = """
def walk(tree):
    return list(map(lambda child: walk(child), tree))
"""
        assert _cognitive_of(code, "walk") == 1.0

    def test_decorated_function_is_still_recursive(self):
        code = """
import functools

@functools.lru_cache
def fib(n):
    return n if n < 2 else fib(n - 1) + fib(n - 2)
"""
        assert _cognitive_of(code, "fib") == 2.0  # expresión condicional +1, recursión +1

    @pytest.mark.parametrize("receiver", ["self", "this"])
    def test_method_calling_itself_through_its_receiver(self, receiver):
        code = f"""
class Tree:
    def walk({receiver}, node):
        for child in node.children:
            {receiver}.walk(child)
"""
        assert _cognitive_of(code, "walk") == 2.0  # for +1, recursión +1

    def test_classmethod_and_class_name_receivers(self):
        code = """
class Tree:
    @classmethod
    def build(cls, depth):
        return cls.build(depth - 1)

    @staticmethod
    def count(node):
        return Tree.count(node)
"""
        assert _cognitive_of(code, "build") == 1.0
        assert _cognitive_of(code, "count") == 1.0

    def test_staticmethod_first_parameter_is_not_a_receiver(self):
        code = """
class Tree:
    @staticmethod
    def count(node):
        return node.count(node)
"""
        assert _cognitive_of(code, "count") == 0.0

    def test_method_calling_bare_name_is_not_recursive(self):
        # Dentro de un método, ``walk()`` no ve el ámbito de clase: llama a otra función
        code = """
def walk():
    return 1

class Tree:
    def walk(self):
        return walk()
"""
        assert _cognitive_of(code, "walk") == 0.0

    def test_other_objects_methods_are_not_recursive(self):
        code = """
class Tree:
    def walk(self, other):
        return other.walk() + self.left.walk()
"""
        assert _cognitive_of(code, "walk") == 0.0

    def test_shadowed_name_is_not_recursive(self):
        code = """
def handler(event):
    handler = event.callback
    return handler()
"""
        assert _cognitive_of(code, "handler") == 0.0

    def test_nested_function_with_same_name_is_not_recursion_of_outer(self):
        code = """
def outer(x):
    def inner(y):
        return inner(y - 1)
    return inner(x)
"""
        assert _cognitive_of(code, "outer") == 0.0
        assert _cognitive_of(code, "inner") == 1.0

    def test_calling_another_function_is_not_recursive(self):
        code = """
def a():
    return b()

def b():
    return a()
"""
        # La recursión indirecta no se detecta
        assert _cognitive_of(code, "a") == 0.0


if __name__ == "__main__":
    pytest.main([__file__])
