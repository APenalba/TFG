"""Módulo para calcular la métrica LCOM4 (Lack of Cohesion of Methods 4)."""

from collections import defaultdict
from itertools import combinations

from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import (
    is_abstractmethod,
    is_interface_class,
    is_staticmethod,
    is_stub_function,
    walk_function_body,
)
from pypex.metrics.base import BaseMetric, first_key_value
from pypex.parser.code_entities import Class, Function
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Claves que contienen el valor LCOM4 de un resultado compuesto, por prioridad.
_AGGREGATE_KEYS = ("lcom4", "total", "module_max_lcom4", "project_max_lcom4")

# Accesos a atributo: lectura (``x.a``), asignación (``x.a = 1``) y borrado (``del x.a``)
_ATTRIBUTE_NODES = (astroid_nodes.Attribute, astroid_nodes.AssignAttr, astroid_nodes.DelAttr)


def _is_method_call(node: astroid_nodes.NodeNG) -> bool:
    """Indica si ``node`` es el ``x.metodo`` de una llamada ``x.metodo(...)``."""
    parent = node.parent
    is_call_parent = isinstance(parent, astroid_nodes.Call) and parent.func is node
    return isinstance(node, astroid_nodes.Attribute) and is_call_parent


def _is_receiver_attribute(node: astroid_nodes.NodeNG, receiver: str) -> bool:
    """Indica si ``node`` accede a un atributo de ``receiver`` sin llamarlo como método."""
    is_access = isinstance(node, _ATTRIBUTE_NODES) and isinstance(node.expr, astroid_nodes.Name)
    return is_access and node.expr.name == receiver and not _is_method_call(node)


def _receiver_attributes(func_node: astroid_nodes.NodeNG, receiver: str) -> set[str]:
    """Atributos de ``receiver`` accedidos en el cuerpo, sin entrar en definiciones anidadas."""
    return {
        node.attrname
        for node in walk_function_body(func_node)
        if _is_receiver_attribute(node, receiver)
    }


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
      * **Accesos a propiedades**: Un método lee una ``@property`` de la clase (``self.prop``)
        o usa otro método sin llamarlo (p. ej. como callback)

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
       - Si m1 accede a m2 sin llamarlo (una ``@property``: ``self.prop``) → crear arista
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

    NAME = "lcom4"
    DESCRIPTION = "Mide la cohesión de clases contando componentes conectados entre métodos."
    # Basado en investigación de Hitz & Montazeri y mejores prácticas:
    # - LCOM4 = 1: Excelente cohesión (todos los métodos están interconectados)
    # - LCOM4 = 2: Buena cohesión (dos grupos de métodos relacionados)
    # - LCOM4 = 3: Cohesión moderada (considerar refactoring)
    # - LCOM4 > 3: Pobre cohesión (refactoring necesario)
    DEFAULT_THRESHOLDS = {
        "low": 2.0,  # LCOM4 < 2 (=1): excelente cohesión
        "medium": 3.0,  # 2 <= LCOM4 < 3: buena cohesión
        "high": 4.0,  # 3 <= LCOM4 < 4: moderada; >= 4: pobre
    }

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

        # El cuerpo de cada método se recorre una sola vez para todo el cálculo
        accessed = self._accessed_attributes_by_method(cohesion_methods)
        call_pairs = self._method_call_pairs(cls, cohesion_methods, accessed)
        attribute_pairs = self._attribute_pairs(cohesion_methods, accessed)

        # Contar componentes conectados con algún método concreto
        method_graph = self._graph_from_pairs(cohesion_methods, call_pairs | attribute_pairs)
        components_count = self._count_connected_components(method_graph, concrete_names)
        lcom4_value = float(components_count)

        return {
            "lcom4": lcom4_value,
            "total_methods": len(concrete_names),
            "connected_components": components_count,
            "method_connections": float(len(call_pairs)),
            "attribute_connections": float(len(attribute_pairs)),
            "total": lcom4_value,  # Para compatibilidad con umbrales
        }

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
        cohesion_methods = self._cohesion_methods(cls)
        accessed = self._accessed_attributes_by_method(cohesion_methods)
        pairs = self._method_call_pairs(cls, cohesion_methods, accessed)
        pairs |= self._attribute_pairs(cohesion_methods, accessed)
        return self._graph_from_pairs(cohesion_methods, pairs)

    @staticmethod
    def _graph_from_pairs(
        cohesion_methods: list[Function], pairs: set[tuple[str, str]]
    ) -> dict[str, set[str]]:
        """Grafo no dirigido con un nodo por nombre de método y una arista por par."""
        graph: dict[str, set[str]] = {method.name: set() for method in cohesion_methods}
        for first, second in pairs:
            graph[first].add(second)
            graph[second].add(first)
        return graph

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
        return is_interface_class(cls)

    def _accessed_attributes_by_method(
        self, cohesion_methods: list[Function]
    ) -> dict[str, set[str]]:
        """Atributos de instancia accedidos por cada nombre de método (un recorrido por método).

        Las definiciones con el mismo nombre (overloads, getter/setter) unen sus accesos.
        """
        accessed: defaultdict[str, set[str]] = defaultdict(set)
        for method in cohesion_methods:
            accessed[method.name] |= self._extract_accessed_attributes_from_ast(method)
        return dict(accessed)

    @staticmethod
    def _attribute_pairs(
        cohesion_methods: list[Function], accessed: dict[str, set[str]]
    ) -> set[tuple[str, str]]:
        """Pares de métodos (ordenados) que comparten algún atributo de instancia.

        Un acceso a otro método sin llamarlo (``self.propiedad``) no es un atributo: es
        una conexión entre métodos (``_method_call_pairs``). Cada par se cuenta una vez
        aunque los métodos compartan varios atributos.
        """
        method_names = {method.name for method in cohesion_methods}
        attribute_to_methods: defaultdict[str, set[str]] = defaultdict(set)
        for method_name, attributes in accessed.items():
            for attr in attributes - method_names:
                attribute_to_methods[attr].add(method_name)
        return {
            pair
            for methods in attribute_to_methods.values()
            for pair in combinations(sorted(methods), 2)
        }

    def _method_call_pairs(
        self,
        cls: Class,
        cohesion_methods: list[Function],
        accessed: dict[str, set[str]] | None = None,
    ) -> set[tuple[str, str]]:
        """Pares de métodos (ordenados) conectados porque uno usa directamente al otro.

        Un método usa a otro si lo llama (``self.m()``) o si accede a él sin llamarlo,
        como una ``@property`` (``self.prop``) o un método enlazado pasado como callback.
        """
        method_names = {method.name for method in cohesion_methods}
        pairs: set[tuple[str, str]] = set()
        for method in cohesion_methods:
            used = {self._extract_method_name(called, cls, method) for called in method.calls}
            if accessed is not None:
                used |= accessed.get(method.name, set()) & method_names
            for used_name in used:
                if used_name in method_names and used_name != method.name:
                    first, second = sorted((method.name, used_name))
                    pairs.add((first, second))
        return pairs

    def _first_param_name(self, method: Function) -> str | None:
        """Nombre del primer parámetro posicional (self/cls), si existe."""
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
        # Atributos ya calculados (usado para testing y cuando ya se han calculado)
        precomputed = getattr(method, "accessed_instance_attributes", None)
        if precomputed is not None:
            return set(precomputed)

        # Sin nodo AST o sin receptor (self/cls) no se pueden extraer atributos
        node = method.astroid_node
        receiver = self._first_param_name(method) if node is not None else None
        return _receiver_attributes(node, receiver) if receiver is not None else set()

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
        """Búsqueda en profundidad (iterativa) para encontrar componentes conectados.

        Args:
            graph: Grafo de conexiones.
            node: Nodo actual.
            visited: Conjunto de nodos visitados.
        """
        pending = [node]
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            pending.extend(neighbor for neighbor in graph[current] if neighbor not in visited)

    def _count_method_call_connections(
        self, cls: Class, cohesion_methods: list[Function] | None = None
    ) -> float:
        """Cuenta los pares de métodos conectados por llamadas o accesos directos.

        Args:
            cls: Clase a analizar.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).

        Returns:
            float: Número de pares de métodos conectados por uso directo.
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)
        accessed = self._accessed_attributes_by_method(cohesion_methods)
        return float(len(self._method_call_pairs(cls, cohesion_methods, accessed)))

    def _count_attribute_connections(
        self, cls: Class, cohesion_methods: list[Function] | None = None
    ) -> float:
        """Cuenta los pares de métodos que comparten algún atributo de instancia.

        Cada par cuenta una vez aunque compartan varios atributos.

        Args:
            cls: Clase a analizar.
            cohesion_methods: Métodos a considerar (por defecto, los no estáticos).

        Returns:
            float: Número de pares de métodos conectados por atributos compartidos.
        """
        if cohesion_methods is None:
            cohesion_methods = self._cohesion_methods(cls)
        accessed = self._accessed_attributes_by_method(cohesion_methods)
        return float(len(self._attribute_pairs(cohesion_methods, accessed)))

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        if isinstance(result, dict):
            return first_key_value(result, _AGGREGATE_KEYS)
        return None if result is None else float(result)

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
