"""Módulo para calcular métricas de acoplamiento Fan-In y Fan-Out."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple

from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.parser.code_entities import (
    Class,
    CodeEntity,
    Function,
    Module,
    Project,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


# Componente con el acoplamiento medio de cada tipo de entidad compuesta.
_AGGREGATE_KEYS_BY_ENTITY: dict[str, tuple[str, ...]] = {
    "class": ("avg_calls",),
    "module": ("avg_coupling",),
    "project": ("avg_coupling",),
}


def _inheritance_coupling(module: Module) -> int:
    """Número total de clases base de las clases del módulo."""
    return sum(len(cls.base_classes) for cls in module.classes)


class _Entry(NamedTuple):
    """Función o método del grafo de llamadas, con el contexto para resolver sus llamadas."""

    key: str  # clave canónica ``{módulo}::{qualname}``
    module_id: str
    module: Module
    class_qualname: str | None  # None en las funciones de módulo
    function: Function
    # Definición repetida de un nombre ya definido en el mismo ámbito (clave ``#n``)
    is_redefinition: bool = False


def _collect_entries(modules: list[Module]) -> list[_Entry]:
    """Funciones y métodos (incluidos los de clases anidadas) de ``modules``, en orden.

    Cada definición es una entidad con clave propia: si un nombre se repite en el mismo
    ámbito (getter y setter de un ``@property``, ``@overload`` o redefiniciones), la
    primera conserva la clave canónica y las siguientes la reciben con el sufijo ``#n``
    (``mod::C.x#2``) y se marcan como redefinición, así ninguna se pierde en el grafo de
    llamadas.
    """
    entries: list[_Entry] = []
    seen: Counter[str] = Counter()

    def add(module_id: str, module: Module, class_qualname: str | None, func: Function) -> None:
        qualname = f"{class_qualname}.{func.name}" if class_qualname else func.name
        key = f"{module_id}::{qualname}"
        seen[key] += 1
        count = seen[key]
        unique_key = key if count == 1 else f"{key}#{count}"
        entries.append(_Entry(unique_key, module_id, module, class_qualname, func, count > 1))

    def add_class(module_id: str, module: Module, cls: Class, prefix: str) -> None:
        class_qualname = f"{prefix}{cls.name}"
        for method in cls.methods:
            add(module_id, module, class_qualname, method)
        for inner in cls.inner_classes:
            add_class(module_id, module, inner, f"{class_qualname}.")

    for module in modules:
        module_id = str(module.path) if module.path else module.name
        for func in module.functions:
            add(module_id, module, None, func)
        for cls in module.classes:
            add_class(module_id, module, cls, "")

    return entries


def _astroid_qname(function: Function) -> str | None:
    """qname exacto de Astroid de la entidad, si el nodo está disponible."""
    node = function.astroid_node
    if node is None or not hasattr(node, "qname"):
        return None
    try:
        qname = node.qname()
    except Exception:
        return None
    return qname if isinstance(qname, str) else None


def _first_parameter(function: Function) -> str | None:
    """Nombre del primer parámetro (self/cls) de un método."""
    if not function.parameters:
        return None
    first = function.parameters[0]
    return first if isinstance(first, str) else first.name


def _receivers(entry: _Entry) -> set[str]:
    """Nombres con los que un método se refiere a su propia clase (ninguno en funciones)."""
    if not entry.class_qualname:
        return set()
    first_param = _first_parameter(entry.function)
    return {"self", first_param} if first_param else {"self"}


def _unique(candidates: set[str] | None) -> str | None:
    """Devuelve el único candidato, o None si no hay o es ambiguo."""
    return next(iter(candidates)) if candidates and len(candidates) == 1 else None


@dataclass
class _CallGraphIndex:
    """Índices de las entidades por cada nombre con el que se las puede llamar."""

    by_qname: defaultdict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    by_qualified: defaultdict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    by_bare: defaultdict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    module_functions: defaultdict[str, dict[str, str]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    class_methods: defaultdict[tuple[str, str], dict[str, str]] = field(
        default_factory=lambda: defaultdict(dict)
    )

    def add(self, entry: _Entry) -> None:
        """Indexa una entidad por su qname de Astroid y por sus nombres calificados.

        Las redefiniciones no se indexan: las llamadas por un nombre repetido se
        resuelven siempre a su primera definición en vez de volverse ambiguas.
        """
        if entry.is_redefinition:
            return
        qname = _astroid_qname(entry.function)
        if qname:
            self.by_qname[qname].add(entry.key)
        if entry.class_qualname:
            self._add_method(entry, entry.class_qualname)
        else:
            self._add_function(entry)

    def _add_function(self, entry: _Entry) -> None:
        """Indexa una función de módulo: ``módulo.función`` y nombre simple."""
        name = entry.function.name
        self.by_qualified[f"{entry.module.name}.{name}"].add(entry.key)
        self.by_bare[name].add(entry.key)
        self.module_functions[entry.module_id][name] = entry.key

    def _add_method(self, entry: _Entry, class_qualname: str) -> None:
        """Indexa un método: ``módulo.Clase.método``, ``Clase.método`` y qualname."""
        name = entry.function.name
        qualname = f"{class_qualname}.{name}"
        self.by_qualified[f"{entry.module.name}.{qualname}"].add(entry.key)
        self.by_qualified[f"{class_qualname.rsplit('.', 1)[-1]}.{name}"].add(entry.key)
        self.by_qualified[qualname].add(entry.key)
        self.class_methods[(entry.module_id, class_qualname)][name] = entry.key

    def resolve(self, call: str, caller: _Entry, receivers: set[str]) -> str | None:
        """Resuelve una llamada de ``caller`` a la clave de la entidad llamada (o None).

        Las estrategias se prueban por prioridad y gana la primera que resuelve:

        1. qname exacto de Astroid.
        2. ``self.<m>`` / ``cls.<m>`` dentro de la misma clase.
        3. Nombre calificado: ``Clase.método`` o ``módulo.función``.
        4. Nombre simple de función (sin punto): primero el módulo propio y después
           el único homónimo del resto de módulos.
        """
        prefix, _, name = call.rpartition(".")
        own_methods = (
            self.class_methods.get((caller.module_id, caller.class_qualname or ""), {})
            if prefix in receivers
            else {}
        )
        is_bare_name = "." not in call
        candidates = (
            _unique(self.by_qname.get(call)),
            own_methods.get(name),
            _unique(self.by_qualified.get(call)),
            self.module_functions.get(caller.module_id, {}).get(call) if is_bare_name else None,
            _unique(self.by_bare.get(call)) if is_bare_name else None,
        )
        return next((key for key in candidates if key is not None), None)


class FanInOutMetric(BaseMetric):
    """Calcula las métricas de Fan-In y Fan-Out para evaluar acoplamiento.

    ## ¿Qué son Fan-In y Fan-Out?

    Fan-In y Fan-Out son métricas de acoplamiento que miden las dependencias entre
    componentes de software. Fueron introducidas por Henry y Kafura en 1981 como
    parte de las métricas de complejidad de software.

    ### Fan-In (Acoplamiento Aferente):
    Número de módulos, clases o funciones que **dependen** de esta entidad.
    - **¿Quién me llama?** - Mide la responsabilidad
    - **Alto Fan-In**: Indica que muchas entidades dependen de esta
    - **Ventaja**: Reutilización, componente central importante
    - **Riesgo**: Cambios pueden afectar muchos dependientes

    ### Fan-Out (Acoplamiento Eferente):
    Número de módulos, clases o funciones de las que **depende** esta entidad.
    - **¿A quién llamo?** - Mide las dependencias
    - **Alto Fan-Out**: Indica que esta entidad depende de muchas otras
    - **Riesgo**: Acoplamiento fuerte, difícil de mantener
    - **Problema**: Cambios en dependencias pueden romper esta entidad

    ## ¿Cómo se calcula?

    ### Para Funciones:
    - **Fan-In**: Número de funciones que llaman a esta función
    - **Fan-Out**: Número de funciones que esta función llama

    ### Para Clases:
    - **Fan-In**: Número de clases que usan esta clase (herencia, instanciación, etc.)
    - **Fan-Out**: Número de clases que esta clase usa (herencia, composición, etc.)

    ### Para Módulos:
    - **Fan-In**: Número de módulos que importan este módulo
    - **Fan-Out**: Número de módulos que este módulo importa

    ### Algoritmo paso a paso:
    1. **Construir grafo de dependencias** del proyecto completo
    2. **Para cada entidad**, contar:
       - **Fan-In**: Aristas entrantes (quién depende de mí)
       - **Fan-Out**: Aristas salientes (de quién dependo)
    3. **Calcular métricas derivadas** como estabilidad e inestabilidad

    ## Interpretación de valores:

    ### Fan-In:
    - **0**: No es usado (código muerto o punto de entrada)
    - **1-3**: Uso moderado, buena encapsulación
    - **4-10**: Uso alto, componente importante
    - **10+**: Uso muy alto, posible violación SRP

    ### Fan-Out:
    - **0**: No tiene dependencias (muy raro)
    - **1-5**: Pocas dependencias, bajo acoplamiento
    - **6-15**: Dependencias moderadas
    - **15+**: Alto acoplamiento, considerar refactoring

    ### Métricas Derivadas:
    - **Inestabilidad (I)**: Fan-Out / (Fan-In + Fan-Out)
      - I = 0: Completamente estable (solo Fan-In)
      - I = 1: Completamente inestable (solo Fan-Out)
    - **Abstractness (A)**: Número de abstracciones / Total de entidades
    - **Distancia del Main Sequence**: |A + I - 1|

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES**: Aplicación básica útil
    - Fan-Out fácil de calcular (llamadas directas)
    - Fan-In requiere análisis global del proyecto
    - Útil para identificar funciones muy acopladas
    - Ayuda en decisiones de refactoring

    **✅ CLASES**: Aplicación muy valiosa
    - Mide acoplamiento entre clases
    - Identifica clases con demasiadas dependencias
    - Útil para evaluar arquitectura OOP
    - Ayuda a detectar violaciones de principios SOLID

    **✅ MÓDULOS**: Aplicación principal y más importante
    - Esta es la aplicación más común y útil
    - Analiza dependencias entre módulos/paquetes
    - Crítico para arquitectura de software
    - Útil para decisiones de modularización

    **✅ PROYECTOS**: Aplicación agregada valiosa
    - Estadísticas de acoplamiento general del proyecto
    - Métricas de calidad arquitectónica
    - Útil para comparar proyectos
    - Tracking de métricas a lo largo del tiempo

    ## Ejemplo de cálculo:

    ```python
    # módulo_a.py
    from módulo_b import ClassB  # Fan-Out +1
    from módulo_c import func_c  # Fan-Out +1

    class ClassA:
        def __init__(self):
            self.b = ClassB()    # Fan-Out +1 (composición)

        def method(self):
            func_c()             # Fan-Out +1 (llamada)

    # Para módulo_a:
    # Fan-Out = 2 (importa módulo_b y módulo_c)
    # Fan-In = ? (depende de quién importe módulo_a)
    ```

    ## Principios de Diseño relacionados:

    ### Principios SOLID:
    - **SRP**: Alto Fan-Out puede indicar múltiples responsabilidades
    - **OCP**: Alto Fan-In facilita extensión
    - **LSP**: Fan-In/Out ayuda a evaluar jerarquías
    - **ISP**: Fan-Out alto puede indicar interfaces grandes
    - **DIP**: Fan-Out hacia abstracciones vs. concreciones

    ### Patrones Arquitectónicos:
    - **Layered Architecture**: Fan-Out debe ir hacia capas inferiores
    - **Hexagonal Architecture**: Núcleo debe tener bajo Fan-Out
    - **Microservices**: Minimizar Fan-In/Out entre servicios

    ## Beneficios de usar estas métricas:
    - Identifica componentes críticos (alto Fan-In)
    - Detecta acoplamiento excesivo (alto Fan-Out)
    - Evalúa estabilidad de componentes
    - Ayuda en decisiones de arquitectura
    - Útil para planificación de testing
    - Facilita identificación de puntos de cambio riesgosos

    ## Referencias:
    - Henry, S., & Kafura, D. (1981). "Software Structure Metrics"
    - Martin, R. C. (2003). "Agile Software Development: Principles, Patterns, and Practices"
    - IEEE Standard 982.1-2005 for Software Engineering
    - ISO/IEC 25023:2016 Systems and software engineering
    """

    NAME = "fan_in_out"
    DESCRIPTION = (
        "Mide el acoplamiento aferente (Fan-In) y eferente (Fan-Out) de entidades de código."
    )
    # Basado en métricas de acoplamiento CK.
    DEFAULT_THRESHOLDS = {
        "low": 5.0,
        "medium": 10.0,
        "high": 20.0,
    }

    def _build_call_graph(self, project: Project) -> dict[str, set[str]]:
        """Construye el grafo de llamadas del proyecto completo.

        La función es pura: construye y devuelve un grafo nuevo en cada llamada y no
        guarda estado en la instancia, por lo que no hay caché obsoleta entre proyectos.

        Args:
            project: Proyecto a analizar.

        Returns:
            Dict[str, Set[str]]: Para cada entidad (``módulo::nombre.calificado``), el
            conjunto de entidades que la llaman (Fan-In).
        """
        return self._build_call_graph_for_modules(project.modules)

    def _build_call_graph_for_modules(self, modules: list[Module]) -> dict[str, set[str]]:
        """Construye el grafo de llamadas restringido a un conjunto de módulos.

        Cada función y método se indexa por clave canónica ``{módulo}::{qualname}``, por
        el qname exacto de Astroid, por ``{módulo}.{qualname}``, por ``Clase.método`` y
        por nombre simple (funciones). Las llamadas de cada entidad se resuelven por
        prioridad: qname exacto, ``self.<m>`` dentro de la misma clase, nombre calificado
        (``Clase.método`` / ``mod.func``) y, si no hay punto, nombre simple de función.
        Las llamadas ambiguas o no resolubles se ignoran, igual que las autollamadas.

        Args:
            modules: Módulos entre los que se resuelven las llamadas.

        Returns:
            Dict[str, Set[str]]: Para cada entidad, el conjunto de entidades que la llaman.
        """
        return self._call_graph_for_entries(_collect_entries(modules))

    @staticmethod
    def _call_graph_for_entries(entries: list[_Entry]) -> dict[str, set[str]]:
        """Grafo de llamadas (Fan-In) entre las entidades de ``entries``."""
        index = _CallGraphIndex()
        for entry in entries:
            index.add(entry)

        call_graph: dict[str, set[str]] = {entry.key: set() for entry in entries}
        for caller in entries:
            receivers = _receivers(caller)
            for call in caller.function.calls:
                callee_key = index.resolve(call, caller, receivers)
                if callee_key is not None and callee_key != caller.key:
                    call_graph[callee_key].add(caller.key)

        return call_graph

    def _fan_in_stats(self, call_graph: dict[str, set[str]]) -> dict[str, float]:
        """Estadísticas de Fan-In a partir del grafo de llamadas."""
        fan_ins = [len(callers) for callers in call_graph.values()]
        total = float(sum(fan_ins))
        return {
            "avg_fan_in": total / len(fan_ins) if fan_ins else 0.0,
            "max_fan_in": float(max(fan_ins)) if fan_ins else 0.0,
            "total_fan_in": total,
        }

    @staticmethod
    def _fan_out_stats(fan_outs: list[float]) -> dict[str, float]:
        """Estadísticas de Fan-Out (número de llamadas distintas por entidad)."""
        return {
            "avg_fan_out": sum(fan_outs) / len(fan_outs) if fan_outs else 0.0,
            "max_fan_out": float(max(fan_outs)) if fan_outs else 0.0,
        }

    def calculate_function(self, function: Function) -> float:
        """Calcula el acoplamiento Fan-Out para una función.

        Para funciones individuales, el Fan-Out es más fácil de calcular que el Fan-In
        (ya que las llamadas están disponibles directamente). El Fan-In requeriría
        análisis de todo el proyecto.

        Cuenta las llamadas distintas que realiza la función. El Fan-In real se calcula
        en ``calculate_module`` y ``calculate_project`` con el grafo de llamadas.

        Args:
            function: Función a analizar.

        Returns:
            float: Fan-Out de la función (número de llamadas que hace).
        """
        logger.debug(f"Calculando Fan-Out para función: {function.name}")
        return float(len(function.calls))

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula estadísticas de acoplamiento Fan-In/Fan-Out para una clase.

        Analiza el acoplamiento de la clase tanto a nivel de métodos como de
        estructura de clase (herencia, composición).

        Args:
            cls: Clase a analizar.

        Returns:
            Dict[str, float]: Estadísticas de acoplamiento de la clase.
        """
        logger.debug(f"Calculando acoplamiento para clase: {cls.name}")

        if not cls.methods:
            return {
                "avg_calls": 0.0,
                "max_calls": 0.0,
                "inheritance_coupling": float(len(cls.base_classes)),
                "method_count": 0.0,
                "highly_coupled_methods": 0.0,
            }

        method_couplings = []

        # Calcular acoplamiento para cada método
        for method in cls.methods:
            method_fan_out = self.calculate_function(method)
            method_couplings.append(method_fan_out)

        # Calcular acoplamiento estructural de la clase
        inheritance_coupling = len(cls.base_classes)

        result = {
            "avg_calls": sum(method_couplings) / len(method_couplings),
            "max_calls": float(max(method_couplings)),
            "inheritance_coupling": float(inheritance_coupling),
            "method_count": float(len(cls.methods)),
            "highly_coupled_methods": self.count_high_values(method_couplings),
        }

        return result

    def calculate_module(self, module: Module) -> dict[str, float]:
        """Calcula métricas de acoplamiento Fan-In/Fan-Out para un módulo.

        Esta es una aplicación importante de estas métricas.
        Analiza las dependencias entre módulos y la cohesión interna.

        Args:
            module: Módulo a analizar.

        Returns:
            Dict[str, float]: Métricas útiles de acoplamiento del módulo.
        """
        logger.debug(f"Calculando acoplamiento para módulo: {module.name}")

        structural = {
            "import_coupling": float(len(module.imports)),
            "inheritance_coupling": float(_inheritance_coupling(module)),
        }
        # Fan-In real: llamadas entre entidades del propio módulo
        return self._entries_summary(_collect_entries([module]), structural)

    def calculate_project(self, project: Project) -> dict[str, float]:
        """Calcula estadísticas de acoplamiento Fan-In/Fan-Out a nivel de proyecto.

        Proporciona métricas agregadas de acoplamiento para evaluar
        la calidad arquitectónica general del proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            Dict[str, float]: Estadísticas útiles de acoplamiento del proyecto.
        """
        logger.debug(f"Calculando acoplamiento para proyecto: {project.name}")

        modules = project.modules
        structural = {
            "total_import_coupling": float(sum(len(module.imports) for module in modules)),
            "total_inheritance_coupling": float(
                sum(_inheritance_coupling(module) for module in modules)
            ),
            "module_count": float(len(modules)),
        }
        # Fan-In real: llamadas resueltas entre todas las entidades del proyecto
        return self._entries_summary(_collect_entries(modules), structural)

    def _entries_summary(
        self, entries: list[_Entry], structural: dict[str, float]
    ) -> dict[str, float]:
        """Resultado de módulo o proyecto a partir de sus funciones y métodos.

        El Fan-Out y el Fan-In salen de las mismas entidades (incluidos los métodos de
        clases anidadas y las definiciones con nombre repetido), así que ``entity_count``
        coincide con los nodos del grafo de llamadas.
        """
        fan_outs = [self.calculate_function(entry.function) for entry in entries]
        return self._coupling_summary(fan_outs, structural, self._call_graph_for_entries(entries))

    def _coupling_summary(
        self,
        fan_outs: list[float],
        structural: dict[str, float],
        call_graph: dict[str, set[str]],
    ) -> dict[str, float]:
        """Resultado de módulo o proyecto a partir del Fan-Out de sus entidades.

        Args:
            fan_outs: Fan-Out de cada función y método.
            structural: Acoplamiento por imports y herencia (y número de módulos).
            call_graph: Grafo de llamadas del que se obtiene el Fan-In.
        """
        return {
            "avg_coupling": sum(fan_outs) / len(fan_outs) if fan_outs else 0.0,
            "max_coupling": float(max(fan_outs, default=0.0)),
            **structural,
            "entity_count": float(len(fan_outs)),
            "highly_coupled_entities": self.count_high_values(fan_outs),
            **self._fan_in_stats(call_graph),
            **self._fan_out_stats(fan_outs),
        }

    def calculate(self, entity: CodeEntity) -> float | dict[str, float]:
        """Calcula la métrica para una entidad específica delegando al método apropiado.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            float: Valor de la métrica para la entidad.
        """
        if isinstance(entity, Function):
            return self.calculate_function(entity)
        elif isinstance(entity, Class):
            return self.calculate_class(entity)
        elif isinstance(entity, Module):
            return self.calculate_module(entity)
        elif isinstance(entity, Project):
            return self.calculate_project(entity)
        else:
            logger.warning(f"Tipo de entidad no soportado: {type(entity)}")
            return 0.0

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        return aggregate_with_keys(result, _AGGREGATE_KEYS_BY_ENTITY.get(entity_type or "", ()))
