"""Módulo para calcular la métrica LCOM4 (Lack of Cohesion of Methods 4)."""

from collections import defaultdict

from pypex.metrics._ast_utils import is_abstractmethod, is_staticmethod, is_stub_function
from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import Class, Function, Module, Project
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


class LCOM4(BaseMetric):
    """Calcula la métrica LCOM4 (Lack of Cohesion of Methods 4).

    ## ¿Qué es LCOM4?

    LCOM4 (Lack of Cohesion of Methods 4) es una métrica de cohesión que mide qué tan bien
    están relacionados los métodos de una clase. Fue desarrollada por Martin Hitz y Behzad Montazeri
    como una versión mejorada de las métricas LCOM anteriores.

    ## ¿Cómo se calcula?

    LCOM4 construye un grafo no dirigido donde:
    - **Nodos**: Cada método de la clase
    - **Aristas**: Conectan métodos que están relacionados por:
      * **Compartir atributos de instancia**: Dos métodos que acceden al mismo atributo de instancia
      * **Llamadas directas**: Un método llama directamente a otro método de la misma clase

    Una vez construido el grafo, LCOM4 cuenta el número de **componentes conectados**.

    ### Métodos abstractos e interfaces:
    Un método abstracto (``@abstractmethod``) solo declara un contrato: no accede a
    atributos y, si contara como nodo, cada uno sería un componente aislado que
    penalizaría a toda interfaz. Por eso los métodos abstractos (y, en clases abstractas
    o ``Protocol``, los métodos cuyo cuerpo es solo ``...``, ``pass``, docstring o
    ``raise NotImplementedError``) se mantienen en el grafo para conectar a los métodos
    concretos que los llaman (patrón *template method*), pero solo se cuentan los
    componentes que contienen algún método concreto. Una interfaz sin métodos concretos
    tiene LCOM4 = 0, igual que una clase sin métodos.

    ### Algoritmo paso a paso:
    1. Crear un nodo para cada método de la clase
    2. Para cada par de métodos (m1, m2):
       - Si ambos acceden al mismo atributo de instancia → crear arista
       - Si m1 llama a m2 o viceversa → crear arista
    3. Aplicar algoritmo de búsqueda (DFS/BFS) para contar componentes conectados
    4. LCOM4 = número de componentes conectados

    ## Interpretación de valores:

    - **LCOM4 = 1**: **Excelente cohesión** - Todos los métodos están interconectados
    - **LCOM4 = 2**: **Buena cohesión** - La clase tiene dos grupos de métodos relacionados
    - **LCOM4 = 3**: **Cohesión moderada** - Tres grupos separados, considerar refactoring
    - **LCOM4 > 3**: **Pobre cohesión** - Muchos grupos no relacionados, refactoring necesario

    ## ¿Cuándo se aplica?

    **✅ CLASES**: Es la aplicación principal y única correcta de LCOM4
    - Analiza las relaciones entre métodos de una clase
    - Ayuda a identificar clases con múltiples responsabilidades
    - Útil para detectar violaciones del principio de responsabilidad única

    **❌ FUNCIONES**: No aplica - devuelve None
    - Las funciones no tienen métodos internos para analizar
    - El concepto de cohesión entre métodos no existe en funciones

    **❌ MÓDULOS**: No aplica - devuelve None
    - LCOM4 es específica para la cohesión interna de clases
    - Los módulos pueden contener múltiples clases independientemente
    - La cohesión a nivel de módulo se mide con otras métricas

    **❌ PROYECTOS**: No aplica - devuelve None
    - LCOM4 es una métrica a nivel de clase únicamente
    - Los proyectos requieren métricas de nivel arquitectónico

    ## Ejemplo de cálculo:

    ```python
    class EjemploClase:
        def __init__(self):
            self.attr1 = 0
            self.attr2 = 0

        def metodo_a(self):  # Accede a attr1
            return self.attr1 * 2

        def metodo_b(self):  # Accede a attr1, llama a metodo_a
            result = self.metodo_a()
            return self.attr1 + result

        def metodo_c(self):  # Accede a attr2
            return self.attr2 + 1
    ```

    **Análisis**:
    - metodo_a y metodo_b están conectados (ambos usan attr1 + llamada directa)
    - metodo_c está aislado (solo usa attr2)
    - **Resultado**: LCOM4 = 2 (dos componentes conectados)

    ## Referencias:
    - Hitz, M., & Montazeri, B. (1995). "Measuring coupling and cohesion in object-oriented systems"
    - ISO/IEC 25023:2016 Systems and software engineering
    """

    def __init__(self):
        """Inicializa el calculador LCOM4."""
        super().__init__(
            name="lcom4",
            description="Mide la cohesión de clases contando componentes conectados entre métodos.",
        )

    def get_default_thresholds(self) -> dict[str, float]:
        """Obtiene los umbrales por defecto para LCOM4.

        Basado en investigación de Hitz & Montazeri y mejores prácticas:
        - LCOM4 = 1: Excelente cohesión (todos los métodos están interconectados)
        - LCOM4 = 2: Buena cohesión (dos grupos de métodos relacionados)
        - LCOM4 = 3: Cohesión moderada (considerar refactoring)
        - LCOM4 > 3: Pobre cohesión (refactoring necesario)

        Returns:
            Dict[str, float]: Umbrales por defecto {low, medium, high}.
        """
        return {
            "low": 2.0,  # LCOM4 < 2 (=1): excelente cohesión
            "medium": 3.0,  # 2 <= LCOM4 < 3: buena cohesión
            "high": 4.0,  # 3 <= LCOM4 < 4: moderada; >= 4: pobre
        }

    def calculate_function(self, function: Function) -> float | None:
        """LCOM4 no aplica a funciones individuales.

        LCOM4 está diseñada específicamente para medir la cohesión entre métodos
        de una clase. Las funciones no tienen métodos internos, por lo que el
        concepto de cohesión entre métodos no aplica.

        Args:
            function: Función a analizar.

        Returns:
            None: Siempre None porque LCOM4 no aplica a funciones.
        """
        logger.debug(f"LCOM4 no aplica a función: {function.name} - devolviendo None")
        return None

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula LCOM4 para una clase.

        Esta es la aplicación principal de LCOM4. Analiza las relaciones entre
        métodos de la clase basándose en atributos compartidos y llamadas directas.

        Args:
            cls: Clase a analizar.

        Returns:
            Dict[str, float]: Diccionario con LCOM4 y métricas relacionadas.
        """
        logger.debug(f"Calculando LCOM4 para clase: {cls.name}")

        # Definiciones con el mismo nombre representan un único método en ejecución.
        cohesion_methods = self._cohesion_methods(cls)
        concrete_names = self._concrete_method_names(cls, cohesion_methods)

        # Si no hay métodos concretos, LCOM4 = 0 (sin cohesión porque no hay métodos;
        # incluye las interfaces con solo métodos abstractos)
        if len(concrete_names) == 0:
            return {
                "lcom4": 0.0,
                "total_methods": 0,
                "connected_components": 0,
                "method_connections": 0.0,
                "attribute_connections": 0.0,
                "total": 0.0,  # Para compatibilidad con umbrales
            }

        # Si hay un solo método, la cohesión es perfecta
        if len(concrete_names) == 1:
            return {
                "lcom4": 1.0,
                "total_methods": 1,
                "connected_components": 1,
                "method_connections": 0.0,
                "attribute_connections": 0.0,
                "total": 1.0,  # Para compatibilidad con umbrales
            }

        # Construir grafo de conexiones entre métodos
        method_graph = self._build_method_connection_graph(cls)

        # Contar componentes conectados con algún método concreto
        components_count = self._count_connected_components(method_graph, concrete_names)

        # Calcular estadísticas adicionales
        total_methods = len(concrete_names)
        method_connections = self._count_method_call_connections(cls, cohesion_methods)
        attribute_connections = self._count_attribute_connections(cls, cohesion_methods)

        lcom4_value = float(components_count)

        return {
            "lcom4": lcom4_value,
            "total_methods": total_methods,
            "connected_components": components_count,
            "method_connections": method_connections,
            "attribute_connections": attribute_connections,
            "total": lcom4_value,  # Para compatibilidad con umbrales
        }

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        """LCOM4 no aplica a módulos.

        LCOM4 es una métrica específica para la cohesión interna de clases,
        midiendo las relaciones entre métodos de una misma clase. Los módulos
        pueden contener múltiples clases independientes, por lo que aplicar
        LCOM4 a nivel de módulo no tiene sentido conceptual.

        Para analizar cohesión a nivel de módulo, considere otras métricas como:
        - Análisis de dependencias entre clases
        - Métricas de acoplamiento entre componentes
        - Análisis de responsabilidades funcionales

        Args:
            module: Módulo a analizar.

        Returns:
            None: Siempre None porque LCOM4 no aplica a módulos.
        """
        logger.debug(f"LCOM4 no aplica a módulo: {module.name} - devolviendo None")
        return None

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        """LCOM4 no aplica a proyectos.

        LCOM4 es una métrica a nivel de clase que mide la cohesión entre métodos.
        Los proyectos requieren métricas de nivel arquitectónico que analicen
        la estructura general del sistema, no la cohesión interna de clases.

        Para analizar proyectos, considere métricas como:
        - Métricas de acoplamiento entre módulos
        - Análisis de dependencias del proyecto
        - Métricas de complejidad arquitectónica
        - Análisis de patrones de diseño

        Args:
            project: Proyecto a analizar.

        Returns:
            None: Siempre None porque LCOM4 no aplica a proyectos.
        """
        logger.debug(f"LCOM4 no aplica a proyecto: {project.name} - devolviendo None")
        return None

    def _build_method_connection_graph(self, cls: Class) -> dict[str, set[str]]:
        """Construye un grafo de conexiones entre métodos de una clase.

        Cada nodo representa un nombre de método distinto. Definiciones con el mismo
        nombre (ramas alternativas, overloads o getter/setter) se agrupan en ese nodo;
        sus atributos y llamadas contribuyen a la unión de sus conexiones.

        Args:
            cls: Clase a analizar.

        Returns:
            Dict[str, Set[str]]: Grafo donde cada método apunta a sus conectados.
        """
        graph: defaultdict[str, set[str]] = defaultdict(set)
        cohesion_methods = self._cohesion_methods(cls)
        method_names = {method.name for method in cohesion_methods}

        # Inicializar nodos del grafo
        for method in cohesion_methods:
            graph[method.name] = set()

        # Crear conexiones basadas en atributos compartidos
        self._add_attribute_connections(cls, graph, cohesion_methods)

        # Crear conexiones basadas en llamadas entre métodos
        self._add_method_call_connections(cls, graph, method_names, cohesion_methods)

        return dict(graph)

    def _cohesion_methods(self, cls: Class) -> list[Function]:
        """Métodos que participan en la cohesión (excluye los @staticmethod)."""
        return [m for m in cls.methods if not is_staticmethod(m)]

    def _concrete_method_names(self, cls: Class, cohesion_methods: list[Function]) -> set[str]:
        """Nombres de método con alguna definición concreta (no abstracta).

        Es abstracta una definición con ``@abstractmethod`` y, si la clase es abstracta o
        un ``Protocol``, también una cuyo cuerpo es solo una declaración (``...``,
        ``pass``, docstring o ``raise NotImplementedError``).
        """
        interface = self._is_interface(cls)
        return {
            method.name
            for method in cohesion_methods
            if not (is_abstractmethod(method) or (interface and is_stub_function(method)))
        }

    @staticmethod
    def _is_interface(cls: Class) -> bool:
        """Clase abstracta (``ABC`` o con métodos abstractos) o ``Protocol`` explícito."""
        if getattr(cls, "is_abstract_class", False):
            return True
        bases = getattr(cls, "base_classes", None) or []
        return any(str(base).rsplit(".", 1)[-1] == "Protocol" for base in bases)

    def _add_attribute_connections(
        self,
        cls: Class,
        graph: dict[str, set[str]],
        cohesion_methods: list[Function] | None = None,
    ):
        """Añade conexiones basadas en atributos de instancia compartidos.

        Args:
            cls: Clase a analizar.
            graph: Grafo a modificar.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)

        # Crear mapa de atributo -> métodos que lo acceden
        attribute_to_methods = defaultdict(set)

        for method in cohesion_methods:
            accessed_attrs = self._extract_accessed_attributes_from_ast(method)
            for attr in accessed_attrs:
                attribute_to_methods[attr].add(method.name)

        # Conectar métodos que acceden al mismo atributo
        for methods in attribute_to_methods.values():
            if len(methods) > 1:
                method_list = list(methods)
                for i, method1 in enumerate(method_list):
                    for j, method2 in enumerate(method_list):
                        if i != j:
                            graph[method1].add(method2)
                            graph[method2].add(method1)

    def _first_param_name(self, method: Function) -> str | None:
        """Nombre del primer parámetro posicional (self/cls), si existe."""
        from astroid import nodes as astroid_nodes

        args = getattr(method.astroid_node, "args", None)
        if isinstance(args, astroid_nodes.Arguments):
            first = (args.posonlyargs or args.args or [None])[0]
            return first.name if first is not None else None
        if method.parameters:
            first_param = method.parameters[0]
            return first_param if isinstance(first_param, str) else first_param.name
        return None

    def _extract_accessed_attributes_from_ast(self, method: Function) -> set[str]:
        """Extrae atributos de instancia accedidos desde el método.

        Primero intenta usar el atributo accessed_instance_attributes si está disponible
        (útil para testing), y luego recurre al análisis AST. Cuenta lecturas, escrituras
        (``self.x = 1``, ``self.x += 1``) y borrados (``del self.x``), y no desciende a
        funciones o clases anidadas. Las llamadas directas ``self.metodo(...)`` no son
        atributos: se cuentan como llamadas entre métodos.

        Args:
            method: Método a analizar.

        Returns:
            Set[str]: Conjunto de atributos de instancia accedidos.
        """
        # Primero verificar si ya tenemos los atributos accedidos
        # (usado para testing y cuando ya se han calculado)
        if (
            hasattr(method, "accessed_instance_attributes")
            and method.accessed_instance_attributes is not None
        ):
            return set(method.accessed_instance_attributes)

        # Si no hay nodo AST, no podemos extraer atributos
        if method.astroid_node is None:
            return set()

        from astroid import nodes as astroid_nodes

        first_param_name = self._first_param_name(method)
        if first_param_name is None:
            return set()

        accessed_attrs: set[str] = set()
        nested = (
            astroid_nodes.FunctionDef,
            astroid_nodes.AsyncFunctionDef,
            astroid_nodes.ClassDef,
        )

        def find_attribute_accesses(node):
            if isinstance(node, nested):
                return

            if isinstance(
                node, (astroid_nodes.Attribute, astroid_nodes.AssignAttr, astroid_nodes.DelAttr)
            ):
                is_receiver = (
                    isinstance(node.expr, astroid_nodes.Name) and node.expr.name == first_param_name
                )
                is_method_call = (
                    isinstance(node, astroid_nodes.Attribute)
                    and isinstance(node.parent, astroid_nodes.Call)
                    and node.parent.func is node
                )
                if is_receiver and not is_method_call:
                    accessed_attrs.add(node.attrname)

            for child in node.get_children():
                find_attribute_accesses(child)

        for stmt in getattr(method.astroid_node, "body", []):
            find_attribute_accesses(stmt)

        return accessed_attrs

    def _add_method_call_connections(
        self,
        cls: Class,
        graph: dict[str, set[str]],
        method_names: set[str],
        cohesion_methods: list[Function] | None = None,
    ):
        """Añade conexiones basadas en llamadas entre métodos.

        Args:
            cls: Clase a analizar.
            graph: Grafo a modificar.
            method_names: Conjunto de nombres de métodos de la clase.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)

        for method in cohesion_methods:
            for called in method.calls:
                called_method = self._extract_method_name(called, cls, method)

                # Solo conectar si es un método de la misma clase
                if called_method in method_names and called_method != method.name:
                    graph[method.name].add(called_method)
                    graph[called_method].add(method.name)

    def _extract_method_name(
        self, call: str, cls: Class | None = None, method: Function | None = None
    ) -> str | None:
        """Extrae el nombre del método si la llamada va dirigida a la propia clase.

        Solo se aceptan receptores de la misma clase, sin saltos adicionales:
        ``self.m``, ``<primer_parametro>.m`` (p. ej. ``cls.m``) y ``<Clase>.m`` (nombre
        simple o qname completo). Las llamadas externas (``dict.get``, ``obj.get``,
        ``builtins.dict.get``), las cadenas (``self.a.b``) y las llamadas sin receptor
        devuelven None, de forma que nunca se confunden con un método propio.

        Args:
            call: Cadena de llamada (ej: "self.method_name", "/ruta/mod.py.Clase.metodo").
            cls: Clase analizada.
            method: Método que realiza la llamada.

        Returns:
            str | None: Nombre del método llamado, o None si no es una llamada propia.
        """
        prefix, sep, name = call.rpartition(".")
        if not sep or not prefix or not name or "." in name:
            return None

        receivers = {"self"}
        if method is not None:
            first_param = self._first_param_name(method)
            if first_param:
                receivers.add(first_param)
            if method.parent_class:
                receivers.add(method.parent_class)
        if cls is not None:
            receivers.add(cls.name)
            if cls.mro_qnames:
                receivers.add(cls.mro_qnames[0])

        return name if prefix in receivers else None

    def _count_connected_components(
        self, graph: dict[str, set[str]], counted: set[str] | None = None
    ) -> int:
        """Cuenta el número de componentes conectados en el grafo.

        Args:
            graph: Grafo de conexiones entre métodos.
            counted: Si se indica, solo cuentan los componentes con algún nodo de este
                conjunto (los métodos concretos); el resto de nodos solo conectan.

        Returns:
            int: Número de componentes conectados.
        """
        visited: set[str] = set()
        components = 0

        for node in graph:
            if counted is not None and node not in counted:
                continue
            if node not in visited:
                self._dfs(graph, node, visited)
                components += 1

        return components

    def _dfs(self, graph: dict[str, set[str]], node: str, visited: set[str]):
        """Búsqueda en profundidad para encontrar componentes conectados.

        Args:
            graph: Grafo de conexiones.
            node: Nodo actual.
            visited: Conjunto de nodos visitados.
        """
        visited.add(node)
        for neighbor in graph[node]:
            if neighbor not in visited:
                self._dfs(graph, neighbor, visited)

    def _count_method_call_connections(
        self, cls: Class, cohesion_methods: list[Function] | None = None
    ) -> float:
        """Cuenta conexiones por llamadas entre métodos.

        Args:
            cls: Clase a analizar.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).

        Returns:
            float: Número de conexiones por llamadas de método.
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)
        method_names = {method.name for method in cohesion_methods}
        connections: set[tuple[str, str]] = set()

        for method in cohesion_methods:
            for called in method.calls:
                called_method = self._extract_method_name(called, cls, method)
                if called_method in method_names and called_method != method.name:
                    first, second = sorted((method.name, called_method))
                    connections.add((first, second))

        return float(len(connections))

    def _count_attribute_connections(
        self, cls: Class, cohesion_methods: list[Function] | None = None
    ) -> float:
        """Cuenta conexiones por atributos compartidos.

        Args:
            cls: Clase a analizar.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).

        Returns:
            float: Número de conexiones por atributos compartidos.
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)
        attribute_to_methods = defaultdict(set)

        for method in cohesion_methods:
            accessed_attrs = self._extract_accessed_attributes_from_ast(method)
            for attr in accessed_attrs:
                attribute_to_methods[attr].add(method.name)

        connections = 0
        for methods in attribute_to_methods.values():
            if len(methods) > 1:
                # n métodos que comparten un atributo crean n*(n-1)/2 conexiones
                n = len(methods)
                connections += n * (n - 1) // 2

        return float(connections)

    def get_aggregated_value(self, entity) -> float:
        """Obtiene un valor agregado para usar con umbrales.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            float: Valor LCOM4 agregado.
        """
        entity_type = (
            "class"
            if isinstance(entity, Class)
            else "module"
            if isinstance(entity, Module)
            else "project"
            if isinstance(entity, Project)
            else None
        )
        value = self.aggregate_result(self.calculate(entity), entity_type)
        return value if value is not None else 0.0

    def aggregate_result(
        self, result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        if result is None:
            return None
        if isinstance(result, (int, float)):
            return float(result)
        for key in ("lcom4", "total", "module_max_lcom4", "project_max_lcom4"):
            if key in result:
                return float(result[key])
        return None

    def interpret_cohesion_level(self, lcom4: float) -> str:
        """Interpreta el nivel de cohesión basado en LCOM4.

        Args:
            lcom4: Valor LCOM4.

        Returns:
            str: Interpretación del nivel de cohesión.
        """
        if lcom4 <= 1:
            return "Excelente"
        elif lcom4 <= 2:
            return "Buena"
        elif lcom4 <= 3:
            return "Moderada"
        else:
            return "Pobre"

    def get_cohesion_analysis(self, cls: Class) -> dict[str, str | int | float]:
        """Obtiene un análisis detallado de cohesión para una clase.

        Args:
            cls: Clase a analizar.

        Returns:
            Dict: Análisis detallado de cohesión.
        """
        metrics = self.calculate_class(cls)
        lcom4_value = metrics["lcom4"]

        return {
            "lcom4_value": lcom4_value,
            "interpretation": self.interpret_cohesion_level(lcom4_value),
            "total_methods": metrics["total_methods"],
            "connected_groups": metrics["connected_components"],
            "method_calls": int(metrics["method_connections"]),
            "shared_attributes": int(metrics["attribute_connections"]),
            "needs_refactoring": lcom4_value > 3,
            "refactoring_priority": (
                "High" if lcom4_value > 3 else "Medium" if lcom4_value > 1 else "Low"
            ),
        }
