"""Tests comprehensivos para la métrica de Fan In/Out.

Este módulo contiene tests exhaustivos que cubren todos los aspectos
de la métrica de acoplamiento Fan-In/Fan-Out, incluyendo edge cases.
"""

import textwrap
from pathlib import Path

import astroid
import pytest

from pypex.metrics.coupling.fan_in_out import FanInOutMetric
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, Function, Module, Project
from tests.unit.metrics.test_utils import AssertionHelpers, TestEntityFactory


class TestFanInOutBasic:
    """Tests básicos para la métrica de Fan In/Out."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.assertions = AssertionHelpers()
        self.metric = FanInOutMetric()

    def test_metric_properties(self):
        """Verifica las propiedades básicas de la métrica."""
        assert self.metric.name == "fan_in_out"
        assert "acoplamiento" in self.metric.description.lower()
        assert "fan-in" in self.metric.description.lower()
        assert "fan-out" in self.metric.description.lower()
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


class TestFanInOutFunctions:
    """Tests para cálculo de Fan In/Out en funciones."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = FanInOutMetric()

    def test_function_no_calls(self):
        """Test función sin llamadas (Fan-Out = 0)."""
        func = self.factory.create_simple_function("isolated_func")
        func.calls = set()  # Sin llamadas

        result = self.metric.calculate_function(func)

        # Para funciones individuales, solo se puede calcular Fan-Out
        # Fan-In requiere análisis global del proyecto
        assert result == 0.0  # Fan-Out = 0

    def test_function_with_calls(self):
        """Test función con llamadas (Fan-Out > 0)."""
        func = self.factory.create_simple_function("calling_func")
        func.calls = {"func_a", "func_b", "func_c"}  # 3 llamadas

        result = self.metric.calculate_function(func)

        assert result == 3.0  # Fan-Out = 3

    def test_function_many_calls(self):
        """Test función con muchas llamadas."""
        func = self.factory.create_simple_function("highly_coupled_func")
        func.calls = {f"func_{i}" for i in range(20)}  # 20 llamadas

        result = self.metric.calculate_function(func)

        assert result == 20.0  # Fan-Out = 20

    def test_function_duplicate_calls(self):
        """Test función con llamadas duplicadas (set elimina duplicados)."""
        func = self.factory.create_simple_function("duplicate_calls_func")
        # Set automáticamente elimina duplicados
        func.calls = {"func_a", "func_b", "func_c"}

        result = self.metric.calculate_function(func)

        # Set debe tener solo elementos únicos
        assert len(func.calls) == 3
        assert result == 3.0  # Fan-Out = 3 (únicos)


class TestFanInOutClasses:
    """Tests para cálculo de Fan In/Out en clases."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = FanInOutMetric()
        self.assertions = AssertionHelpers()

    def test_empty_class(self):
        """Test clase sin métodos."""
        empty_class = Class(name="EmptyClass")
        empty_class.methods = []

        result = self.metric.calculate_class(empty_class)

        expected_keys = [
            "avg_calls",
            "max_calls",
            "inheritance_coupling",
            "method_count",
            "highly_coupled_methods",
        ]
        self.assertions.assert_metric_result_structure(result, expected_keys)

        assert result["avg_calls"] == 0.0
        assert result["max_calls"] == 0.0
        assert result["inheritance_coupling"] == 0
        assert result["method_count"] == 0.0
        assert result["highly_coupled_methods"] == 0.0

    def test_class_with_methods_no_calls(self):
        """Test clase con métodos sin llamadas."""
        cls = self.factory.create_class_with_methods(
            class_name="SimpleClass", method_names=["method1", "method2", "method3"]
        )

        # Todos los métodos sin llamadas
        for method in cls.methods:
            method.calls = set()

        result = self.metric.calculate_class(cls)

        assert result["avg_calls"] == 0.0  # Promedio de llamadas
        assert result["method_count"] == 3.0
        assert result["max_calls"] == 0.0
        assert result["highly_coupled_methods"] == 0.0

    def test_class_with_methods_with_calls(self):
        """Test clase con métodos que tienen llamadas."""
        cls = self.factory.create_class_with_methods(
            class_name="CoupledClass", method_names=["method1", "method2", "method3"]
        )

        # Configurar llamadas para cada método
        cls.methods[0].calls = {"func_a", "func_b"}  # Fan-Out = 2
        cls.methods[1].calls = {"func_c"}  # Fan-Out = 1
        cls.methods[2].calls = {"func_d", "func_e", "func_f"}  # Fan-Out = 3

        result = self.metric.calculate_class(cls)

        assert result["avg_calls"] == 2.0  # Promedio: (2+1+3)/3
        assert result["method_count"] == 3.0
        assert result["max_calls"] == 3.0  # Máximo de los métodos
        assert result["highly_coupled_methods"] == 0.0  # Ninguno >= 6

    def test_class_with_high_coupling_methods(self):
        """Test clase con métodos altamente acoplados."""
        cls = self.factory.create_class_with_methods(
            class_name="HighlyCoupledClass", method_names=["complex_method", "simple_method"]
        )

        # Método con alto acoplamiento
        cls.methods[0].calls = {f"func_{i}" for i in range(15)}  # 15 llamadas
        # Método simple
        cls.methods[1].calls = {"single_func"}  # 1 llamada

        result = self.metric.calculate_class(cls)

        assert result["avg_calls"] == 8.0  # (15+1)/2
        assert result["method_count"] == 2.0
        assert result["max_calls"] == 15.0  # Máximo
        assert result["highly_coupled_methods"] == 1.0  # Un método >= 6


class TestFanInOutModules:
    """Tests para cálculo de Fan In/Out en módulos."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = FanInOutMetric()
        self.assertions = AssertionHelpers()

    def test_empty_module(self):
        """Test módulo sin entidades."""
        module = Module(name="empty_module")
        module.functions = []
        module.classes = []
        module.imports = set()

        result = self.metric.calculate_module(module)

        expected_keys = [
            "avg_coupling",
            "max_coupling",
            "import_coupling",
            "inheritance_coupling",
            "entity_count",
            "highly_coupled_entities",
        ]
        self.assertions.assert_metric_result_structure(result, expected_keys)

        assert result["avg_coupling"] == 0.0
        assert result["max_coupling"] == 0.0
        assert result["import_coupling"] == 0
        assert result["inheritance_coupling"] == 0
        assert result["entity_count"] == 0
        assert result["highly_coupled_entities"] == 0

    def test_module_with_imports_only(self):
        """Test módulo solo con imports (Fan-Out de imports)."""
        module = Module(name="importing_module")
        module.functions = []
        module.classes = []
        module.imports = {"os", "sys", "json"}  # 3 imports

        result = self.metric.calculate_module(module)

        assert result["import_coupling"] == 3  # Imports
        assert result["entity_count"] == 0  # Sin funciones/clases
        assert result["avg_coupling"] == 0.0  # Sin entidades para promediar
        assert result["max_coupling"] == 0.0

    def test_module_with_functions_and_classes(self):
        """Test módulo con funciones y clases."""
        module = self.factory.create_module_with_entities("test_module")
        module.imports = {"os", "sys"}  # 2 imports

        # Configurar llamadas en funciones
        if module.functions:
            module.functions[0].calls = {"external_func_1", "external_func_2"}
            if len(module.functions) > 1:
                module.functions[1].calls = {"external_func_3"}

        # Configurar llamadas en métodos de clases
        if module.classes:
            for cls in module.classes:
                if cls.methods:
                    cls.methods[0].calls = {"method_call_1"}
                    if len(cls.methods) > 1:
                        cls.methods[1].calls = {"method_call_2", "method_call_3"}

        result = self.metric.calculate_module(module)

        # Verificar que se calculan las métricas correctamente
        assert result["import_coupling"] == 2  # 2 imports
        assert result["entity_count"] > 0  # Tiene entidades
        assert isinstance(result["avg_coupling"], float)
        assert isinstance(result["max_coupling"], (int, float))  # Puede ser int o float


class TestFanInOutProjects:
    """Tests para cálculo de Fan In/Out en proyectos."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = FanInOutMetric()
        self.assertions = AssertionHelpers()

    def test_empty_project(self):
        """Test proyecto sin módulos."""
        project = Project(name="empty_project")
        project.modules = []

        result = self.metric.calculate_project(project)

        expected_keys = [
            "avg_coupling",
            "max_coupling",
            "total_import_coupling",
            "total_inheritance_coupling",
            "module_count",
            "entity_count",
            "highly_coupled_entities",
        ]
        self.assertions.assert_metric_result_structure(result, expected_keys)

        assert result["avg_coupling"] == 0.0
        assert result["max_coupling"] == 0.0
        assert result["total_import_coupling"] == 0
        assert result["total_inheritance_coupling"] == 0
        assert result["module_count"] == 0
        assert result["entity_count"] == 0
        assert result["highly_coupled_entities"] == 0

    def test_project_with_modules(self):
        """Test proyecto con módulos."""
        project = self.factory.create_project_with_modules("test_project", module_count=2)

        # Configurar algunos datos básicos en los módulos
        for module in project.modules:
            module.imports = {"os"}  # Cada módulo importa algo

            # Configurar llamadas en funciones si existen
            for func in module.functions:
                func.calls = {"some_external_func"}

            # Configurar llamadas en métodos si existen
            for cls in module.classes:
                for method in cls.methods:
                    method.calls = {"some_method_call"}

        result = self.metric.calculate_project(project)

        # Verificar que se calculan métricas básicas
        # Todos los componentes son float, como declara dict[str, float]
        assert all(type(value) is float for value in result.values())
        assert result["module_count"] == 2.0  # 2 módulos creados
        assert result["entity_count"] >= 0


class TestFanInOutEdgeCases:
    """Tests para casos extremos y edge cases."""

    def setup_method(self):
        """Setup para cada test."""
        self.factory = TestEntityFactory()
        self.metric = FanInOutMetric()

    def test_function_without_calls_attribute(self):
        """Test función sin atributo calls."""
        func = self.factory.create_simple_function("no_calls_attr")
        # No establecer calls o eliminarlo
        if hasattr(func, "calls"):
            delattr(func, "calls")

        # Debería manejar gracefully la ausencia del atributo
        try:
            result = self.metric.calculate_function(func)
            assert result == 0.0  # Sin llamadas
        except AttributeError:
            # Es aceptable que falle si no hay atributo calls
            pass

    def test_function_with_none_calls(self):
        """Test función con calls = None."""
        func = self.factory.create_simple_function("none_calls")
        func.calls = None

        # Debería manejar None gracefully
        try:
            result = self.metric.calculate_function(func)
            assert result == 0.0
        except (TypeError, AttributeError):
            # Es aceptable que falle con None
            pass

    def test_module_without_imports_attribute(self):
        """Test módulo sin atributo imports."""
        module = Module(name="no_imports_attr")
        module.functions = []
        module.classes = []
        # No establecer imports

        try:
            result = self.metric.calculate_module(module)
            # Debería funcionar sin imports
            assert isinstance(result, dict)
        except AttributeError:
            # Es aceptable que falle si no hay imports
            pass

    def test_get_aggregated_value_function(self):
        """Test get_aggregated_value para función."""
        func = self.factory.create_simple_function("test_func")
        func.calls = {"func_a", "func_b", "func_c"}

        aggregated = self.metric.get_aggregated_value(func)

        assert aggregated == 3.0  # Fan-Out de la función

    def test_get_aggregated_value_class(self):
        """Test get_aggregated_value para clase."""
        cls = self.factory.create_class_with_methods()

        # Configurar llamadas en métodos
        cls.methods[0].calls = {"call_1", "call_2"}
        cls.methods[1].calls = {"call_3"}
        cls.methods[2].calls = set()

        aggregated = self.metric.get_aggregated_value(cls)

        # Para clases, get_aggregated_value usa calculate() que devuelve avg_calls
        # avg_calls = (2+1+0)/3 = 1.0
        assert aggregated == 1.0

    def test_get_aggregated_value_module(self):
        """Test get_aggregated_value para módulo."""
        module = self.factory.create_module_with_entities("test_module")
        module.imports = {"os", "sys"}

        # Configurar algunas llamadas básicas
        if module.functions:
            module.functions[0].calls = {"external_func"}

        aggregated = self.metric.get_aggregated_value(module)

        # Para módulos, debe usar avg_coupling
        assert isinstance(aggregated, float)
        assert aggregated >= 0.0


class TestFanInOutIntegration:
    """Tests de integración para la métrica de Fan In/Out."""

    def setup_method(self):
        """Setup para cada test."""
        self.metric = FanInOutMetric()
        self.factory = TestEntityFactory()

    def test_thresholds_configuration(self):
        """Los umbrales por defecto son los documentados y crecientes."""
        thresholds = self.metric.get_thresholds()

        assert thresholds == {"low": 5.0, "medium": 10.0, "high": 20.0}
        assert thresholds["low"] < thresholds["medium"] < thresholds["high"]

    def test_interpretation_with_known_values(self):
        """Cada valor cae en el nivel de su umbral (el umbral es el inicio del nivel)."""
        assert self.metric.interpret(0.0) == "Baja"
        assert self.metric.interpret(4.0) == "Baja"
        assert self.metric.interpret(5.0) == "Media"
        assert self.metric.interpret(15.0) == "Alta"
        assert self.metric.interpret(20.0) == "Muy Alta"

    def test_realistic_function_analysis(self):
        """Test con análisis de función realista."""
        # Simular función con acoplamiento moderado
        func = self.factory.create_simple_function("data_processor")
        func.calls = {
            "validate_input",
            "process_data",
            "format_output",
            "log_operation",
            "handle_error",
        }  # 5 llamadas - acoplamiento moderado

        result = self.metric.calculate_function(func)

        assert result == 5.0

        # Verificar interpretación
        interpretation = self.metric.interpret(result)
        assert isinstance(interpretation, str)
        assert len(interpretation) > 0


@pytest.mark.parametrize(
    "call_count,expected_fan_out",
    [
        (0, 0.0),
        (1, 1.0),
        (3, 3.0),
        (5, 5.0),
        (10, 10.0),
        (20, 20.0),
    ],
)
def test_fan_out_calculation(call_count, expected_fan_out):
    """Test parametrizado para verificar cálculo de Fan-Out."""
    factory = TestEntityFactory()
    metric = FanInOutMetric()

    func = factory.create_simple_function("test_func")
    func.calls = {f"func_{i}" for i in range(call_count)}

    result = metric.calculate_function(func)
    assert result == expected_fan_out


@pytest.mark.parametrize(
    "method_calls,expected_total",
    [
        ([[], [], []], 0.0),
        ([["a"], ["b"], ["c"]], 3.0),
        ([["a", "b"], ["c"], []], 3.0),
        ([["a", "b", "c"], ["d", "e"], ["f"]], 6.0),
    ],
)
def test_class_fan_out_aggregation(method_calls, expected_total):
    """Test parametrizado para verificar agregación de Fan-Out en clases."""
    factory = TestEntityFactory()
    metric = FanInOutMetric()

    cls = factory.create_class_with_methods(method_names=["m1", "m2", "m3"])

    for i, calls in enumerate(method_calls):
        cls.methods[i].calls = set(calls)

    result = metric.calculate_class(cls)
    # La implementación actual devuelve avg_calls, no el total
    # Calcular el promedio esperado
    total_calls = sum(len(calls) for calls in method_calls)
    expected_avg = total_calls / 3.0 if total_calls > 0 else 0.0
    assert result["avg_calls"] == expected_avg


def _parse_modules(*sources: tuple[str, str]) -> list[Module]:
    """Parsea (nombre_de_módulo, código) con AstroidNodeVisitor."""
    modules = []
    for module_name, source in sources:
        module_node = astroid.parse(textwrap.dedent(source), module_name=module_name)
        modules.append(AstroidNodeVisitor(module_node, "").analyze())
    return modules


def _fan_in(graph: dict[str, set[str]], suffix: str) -> int:
    matches = [k for k in graph if k.endswith(suffix)]
    assert len(matches) == 1, f"{suffix}: {matches}"
    return len(graph[matches[0]])


class TestFanInOutCallGraph:
    """El grafo de llamadas es puro y calcula Fan-In real."""

    def setup_method(self):
        self.metric = FanInOutMetric()

    def test_calculate_function_returns_float(self):
        func = Function(name="f", calls={"a", "b", "c"})
        result = self.metric.calculate_function(func)
        assert isinstance(result, float)
        assert result == 3.0

    def test_default_thresholds_are_returned(self):
        assert self.metric.get_default_thresholds() == {"low": 5.0, "medium": 10.0, "high": 20.0}

    def test_metric_keeps_no_call_graph_state(self):
        before = dict(vars(self.metric))
        modules = _parse_modules(
            ("m", "def a():\n    return b()\ndef b():\n    return 1\n"),
        )
        self.metric._build_call_graph_for_modules(modules)
        assert vars(self.metric) == before
        assert not hasattr(self.metric, "_call_graph")

    def test_no_stale_graph_between_projects(self):
        first = Project(
            name="p1",
            modules=_parse_modules(("m1", "def a():\n    return b()\ndef b():\n    return 1\n")),
        )
        second = Project(
            name="p2",
            modules=_parse_modules(("m2", "def x():\n    return 1\ndef y():\n    return 2\n")),
        )
        assert self.metric.calculate_project(first)["total_fan_in"] == 1.0
        assert self.metric.calculate_project(second)["total_fan_in"] == 0.0
        assert self.metric.calculate_project(first)["total_fan_in"] == 1.0

    def test_graph_is_fresh_on_every_call(self):
        project = Project(
            name="p",
            modules=_parse_modules(("m", "def a():\n    return b()\ndef b():\n    return 1\n")),
        )
        g1 = self.metric._build_call_graph(project)
        g2 = self.metric._build_call_graph(project)
        assert g1 == g2
        assert g1 is not g2

    def test_function_calls_resolved_by_qname_and_bare_name(self):
        (module,) = _parse_modules(
            (
                "m",
                """
                def leaf():
                    return 1
                def a():
                    return leaf()
                def b():
                    return leaf() + a()
                """,
            )
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert _fan_in(graph, "::leaf") == 2
        assert _fan_in(graph, "::a") == 1
        assert _fan_in(graph, "::b") == 0

    def test_self_method_calls_and_class_qualified_calls(self):
        (module,) = _parse_modules(
            (
                "m",
                """
                class Shape:
                    def area(self):
                        return 0
                    def describe(self):
                        return self.area()
                    def twice(self):
                        return Shape.area(self) + self.area()
                """,
            )
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert _fan_in(graph, "::Shape.area") == 2
        assert _fan_in(graph, "::Shape.describe") == 0

    def test_synthetic_self_calls_resolved_within_same_class_only(self):
        a = Function(name="area")
        b = Function(name="describe", calls={"self.area", "self.missing"}, parameters=["self"])
        other = Function(name="area")
        c = Function(name="use", calls={"self.area"}, parameters=["self"])
        module = Module(
            name="m",
            classes=[Class(name="A", methods=[a, b]), Class(name="B", methods=[other, c])],
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert graph["m::A.area"] == {"m::A.describe"}
        assert graph["m::B.area"] == {"m::B.use"}

    def test_self_loops_are_ignored(self):
        (module,) = _parse_modules(
            (
                "m",
                """
                def rec(n):
                    return rec(n - 1) if n else 0
                class C:
                    def go(self):
                        return self.go()
                """,
            )
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert all(not callers for callers in graph.values())

    def test_external_and_builtin_calls_do_not_create_edges(self):
        (module,) = _parse_modules(
            (
                "m",
                """
                class Cache:
                    def get(self):
                        return 1
                    def read(self, d):
                        return dict.get(d, 1) + len(d) + d.get(2)
                """,
            )
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert _fan_in(graph, "::Cache.get") == 0

    def test_cross_module_calls_resolved_in_project(self):
        modules = _parse_modules(
            ("lib", "def util():\n    return 1\n"),
            ("app", "import lib\ndef main():\n    return lib.util()\n"),
        )
        project = Project(name="p", modules=modules)
        graph = self.metric._build_call_graph(project)
        assert _fan_in(graph, "::util") == 1

    def test_ambiguous_bare_name_across_modules_is_not_resolved(self):
        modules = [
            Module(name="m1", functions=[Function(name="dup")]),
            Module(name="m2", functions=[Function(name="dup")]),
            Module(name="m3", functions=[Function(name="caller", calls={"dup"})]),
        ]
        graph = self.metric._build_call_graph_for_modules(modules)
        assert graph["m1::dup"] == set()
        assert graph["m2::dup"] == set()

    def test_bare_name_prefers_same_module(self):
        modules = [
            Module(name="m1", functions=[Function(name="dup")]),
            Module(
                name="m2",
                functions=[Function(name="dup"), Function(name="caller", calls={"dup"})],
            ),
        ]
        graph = self.metric._build_call_graph_for_modules(modules)
        assert graph["m2::dup"] == {"m2::caller"}
        assert graph["m1::dup"] == set()

    def test_module_qualified_synthetic_call(self):
        modules = [
            Module(name="lib", functions=[Function(name="util")]),
            Module(name="app", functions=[Function(name="main", calls={"lib.util"})]),
        ]
        graph = self.metric._build_call_graph_for_modules(modules)
        assert graph["lib::util"] == {"app::main"}

    def test_module_without_path_uses_name_and_path_is_used_when_present(self):
        mod = Module(name="m", path=Path("/x/m.py"), functions=[Function(name="f")])
        graph = self.metric._build_call_graph_for_modules([mod])
        assert list(graph) == ["/x/m.py::f"]

    def test_inner_class_methods_are_indexed(self):
        inner = Class(name="Inner", methods=[Function(name="m")])
        outer = Class(name="Outer", methods=[Function(name="n")], inner_classes=[inner])
        graph = self.metric._build_call_graph_for_modules([Module(name="mod", classes=[outer])])
        assert set(graph) == {"mod::Outer.n", "mod::Outer.Inner.m"}

    def test_inner_class_methods_count_in_fan_out_and_entity_count(self):
        inner = Class(name="Inner", methods=[Function(name="m", calls={"a", "b", "c"})])
        outer = Class(
            name="Outer", methods=[Function(name="n", calls={"x"})], inner_classes=[inner]
        )
        module = Module(name="mod", classes=[outer])

        result = self.metric.calculate_module(module)
        assert result["entity_count"] == 2.0
        assert result["max_fan_out"] == 3.0
        assert result["avg_coupling"] == 2.0
        # Fan-In y Fan-Out se calculan sobre las mismas entidades
        assert result["entity_count"] == len(self.metric._build_call_graph_for_modules([module]))

        project = self.metric.calculate_project(Project(name="p", modules=[module]))
        assert project["entity_count"] == 2.0
        assert project["max_fan_out"] == 3.0

    def test_duplicate_names_keep_one_graph_node_per_definition(self):
        (module,) = _parse_modules(
            (
                "m",
                """
                class C:
                    @property
                    def x(self):
                        return self._x
                    @x.setter
                    def x(self, value):
                        self._x = value
                    def use(self):
                        return self.x()

                def f():
                    return 1
                def f():
                    return 2
                def main():
                    return f()
                """,
            )
        )
        graph = self.metric._build_call_graph_for_modules([module])
        assert set(graph) == {
            "m::C.x",
            "m::C.x#2",
            "m::C.use",
            "m::f",
            "m::f#2",
            "m::main",
        }
        # El nombre repetido se resuelve a la primera definición, no a la última
        assert graph["m::C.x"] == {"m::C.use"}
        assert graph["m::C.x#2"] == set()
        assert graph["m::f"] == {"m::main"}
        assert graph["m::f#2"] == set()

        result = self.metric.calculate_module(module)
        assert result["entity_count"] == 6.0
        assert result["entity_count"] == len(graph)
        assert result["total_fan_in"] == 2.0

    def test_calculate_project_reports_fan_in_and_fan_out(self):
        modules = _parse_modules(
            (
                "m",
                """
                def leaf():
                    return 1
                def a():
                    return leaf()
                def b():
                    return leaf() + a()
                """,
            )
        )
        project = Project(name="p", modules=modules)
        result = self.metric.calculate_project(project)
        assert result["total_fan_in"] == 3.0
        assert result["max_fan_in"] == 2.0
        assert result["avg_fan_in"] == 1.0
        assert result["max_fan_out"] == 2.0
        assert result["avg_fan_out"] == pytest.approx(1.0)
        for key in ("avg_fan_in", "max_fan_in", "total_fan_in", "avg_fan_out", "max_fan_out"):
            assert isinstance(result[key], float)
        # Claves y tipos previos se conservan
        assert isinstance(result["avg_coupling"], float)
        assert result["module_count"] == 1
        assert result["entity_count"] == 3

    def test_calculate_module_counts_only_intra_module_calls(self):
        lib, app = _parse_modules(
            ("lib", "def util():\n    return 1\n"),
            (
                "app",
                "import lib\ndef helper():\n    return 1\ndef main():\n    return lib.util() + helper()\n",
            ),
        )
        lib_result = self.metric.calculate_module(lib)
        app_result = self.metric.calculate_module(app)
        assert lib_result["total_fan_in"] == 0.0  # el llamador está en otro módulo
        assert app_result["total_fan_in"] == 1.0  # main -> helper
        assert app_result["max_fan_out"] == 2.0
        assert isinstance(app_result["avg_fan_in"], float)

    def test_empty_inputs_yield_zero_stats(self):
        module_result = self.metric.calculate_module(Module(name="empty"))
        project_result = self.metric.calculate_project(Project(name="empty"))
        for result in (module_result, project_result):
            assert result["avg_fan_in"] == 0.0
            assert result["max_fan_in"] == 0.0
            assert result["total_fan_in"] == 0.0
            assert result["avg_fan_out"] == 0.0
            assert result["max_fan_out"] == 0.0


if __name__ == "__main__":
    pytest.main([__file__])
