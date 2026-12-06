"""Módulo para calcular métricas de acoplamiento Fan-In y Fan-Out."""

from collections import defaultdict

from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import (
    Class,
    CodeEntity,
    Function,
    Module,
    Project,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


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

    def __init__(self):
        """Inicializa el calculador de métricas Fan-In/Fan-Out."""
        super().__init__(
            name="fan_in_out",
            description="Mide el acoplamiento aferente (Fan-In) y eferente (Fan-Out) de entidades de código.",
        )

    def get_default_thresholds(self) -> dict[str, float]:
        """Obtiene los umbrales por defecto para fan_in_out.

        Basado en métricas de acoplamiento CK.

        Returns:
            Dict[str, float]: Umbrales por defecto {low, medium, high}.
        """
        return {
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
        entities = self._collect_entities(modules)

        by_qname: dict[str, set[str]] = defaultdict(set)
        by_qualified: dict[str, set[str]] = defaultdict(set)
        by_bare: dict[str, set[str]] = defaultdict(set)
        module_functions: dict[str, dict[str, str]] = defaultdict(dict)
        class_methods: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)

        for key, module_id, module, class_qualname, entity in entities:
            qualname = f"{class_qualname}.{entity.name}" if class_qualname else entity.name
            qname = self._astroid_qname(entity)
            if qname:
                by_qname[qname].add(key)
            by_qualified[f"{module.name}.{qualname}"].add(key)
            if class_qualname:
                by_qualified[f"{class_qualname.rsplit('.', 1)[-1]}.{entity.name}"].add(key)
                by_qualified[qualname].add(key)
                class_methods[(module_id, class_qualname)][entity.name] = key
            else:
                by_bare[entity.name].add(key)
                module_functions[module_id][entity.name] = key

        call_graph: dict[str, set[str]] = {key: set() for key, *_ in entities}

        for caller_key, module_id, _module, class_qualname, entity in entities:
            receivers = {"self"}
            if class_qualname:
                first_param = self._first_parameter(entity)
                if first_param:
                    receivers.add(first_param)

            for call in entity.calls:
                callee_key = self._resolve_call(
                    call,
                    receivers if class_qualname else set(),
                    class_methods.get((module_id, class_qualname or ""), {}),
                    by_qname,
                    by_qualified,
                    module_functions.get(module_id, {}),
                    by_bare,
                )
                if callee_key is not None and callee_key != caller_key:
                    call_graph[callee_key].add(caller_key)

        return call_graph

    @staticmethod
    def _unique(candidates: set[str] | None) -> str | None:
        """Devuelve el único candidato, o None si no hay o es ambiguo."""
        if candidates and len(candidates) == 1:
            return next(iter(candidates))
        return None

    def _resolve_call(
        self,
        call: str,
        receivers: set[str],
        own_methods: dict[str, str],
        by_qname: dict[str, set[str]],
        by_qualified: dict[str, set[str]],
        module_functions: dict[str, str],
        by_bare: dict[str, set[str]],
    ) -> str | None:
        """Resuelve una llamada a la clave de la entidad llamada (o None)."""
        # 1. qname exacto de Astroid
        resolved = self._unique(by_qname.get(call))
        if resolved is not None:
            return resolved

        # 2. self.<m> / cls.<m> dentro de la misma clase
        prefix, _, name = call.rpartition(".")
        if prefix in receivers and name in own_methods:
            return own_methods[name]

        # 3. Nombre calificado: Clase.método o módulo.función
        resolved = self._unique(by_qualified.get(call))
        if resolved is not None:
            return resolved

        # 4. Nombre simple de función (sin punto): primero el módulo propio
        if "." not in call:
            if call in module_functions:
                return module_functions[call]
            return self._unique(by_bare.get(call))

        return None

    def _collect_entities(
        self, modules: list[Module]
    ) -> list[tuple[str, str, Module, str | None, Function]]:
        """Lista (clave, id de módulo, módulo, qualname de clase, función) de cada entidad."""
        entities: list[tuple[str, str, Module, str | None, Function]] = []

        def add_class(module_id: str, module: Module, cls: Class, prefix: str) -> None:
            class_qualname = f"{prefix}{cls.name}"
            for method in cls.methods:
                key = f"{module_id}::{class_qualname}.{method.name}"
                entities.append((key, module_id, module, class_qualname, method))
            for inner in cls.inner_classes:
                add_class(module_id, module, inner, f"{class_qualname}.")

        for module in modules:
            module_id = str(module.path) if module.path else module.name
            for func in module.functions:
                entities.append((f"{module_id}::{func.name}", module_id, module, None, func))
            for cls in module.classes:
                add_class(module_id, module, cls, "")

        return entities

    @staticmethod
    def _astroid_qname(entity: Function) -> str | None:
        """qname exacto de Astroid de la entidad, si el nodo está disponible."""
        node = entity.astroid_node
        if node is None or not hasattr(node, "qname"):
            return None
        try:
            qname = node.qname()
        except Exception:
            return None
        return qname if isinstance(qname, str) else None

    @staticmethod
    def _first_parameter(function: Function) -> str | None:
        """Nombre del primer parámetro (self/cls) de un método."""
        if not function.parameters:
            return None
        first = function.parameters[0]
        return first if isinstance(first, str) else first.name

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
                "inheritance_coupling": len(cls.base_classes),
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
            "max_calls": max(method_couplings),
            "inheritance_coupling": inheritance_coupling,
            "method_count": float(len(cls.methods)),
            "highly_coupled_methods": len([c for c in method_couplings if c >= 6]),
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

        function_couplings = []
        method_couplings = []
        total_inheritance_coupling = 0

        # Analizar funciones del módulo
        for func in module.functions:
            func_coupling = self.calculate_function(func)
            function_couplings.append(func_coupling)

        # Analizar clases del módulo
        for cls in module.classes:
            # Métodos de la clase
            for method in cls.methods:
                method_coupling = self.calculate_function(method)
                method_couplings.append(method_coupling)

            # Herencia de la clase
            inheritance_coupling = len(cls.base_classes)
            total_inheritance_coupling += inheritance_coupling

        # Acoplamiento por imports
        import_coupling = len(module.imports)

        all_couplings = function_couplings + method_couplings

        result = {
            "avg_coupling": sum(all_couplings) / len(all_couplings) if all_couplings else 0.0,
            "max_coupling": max(all_couplings) if all_couplings else 0.0,
            "import_coupling": import_coupling,
            "inheritance_coupling": total_inheritance_coupling,
            "entity_count": len(all_couplings),
            "highly_coupled_entities": len([c for c in all_couplings if c >= 6]),
            # Fan-In real: llamadas entre entidades del propio módulo
            **self._fan_in_stats(self._build_call_graph_for_modules([module])),
            **self._fan_out_stats(all_couplings),
        }

        return result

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

        all_couplings = []
        total_import_coupling = 0
        total_inheritance_coupling = 0
        module_count = len(project.modules)

        # Analizar cada módulo
        for module in project.modules:
            # Funciones del módulo
            for func in module.functions:
                func_coupling = self.calculate_function(func)
                all_couplings.append(func_coupling)

            # Clases del módulo
            for cls in module.classes:
                # Métodos de la clase
                for method in cls.methods:
                    method_coupling = self.calculate_function(method)
                    all_couplings.append(method_coupling)

                # Herencia de la clase
                inheritance_coupling = len(cls.base_classes)
                total_inheritance_coupling += inheritance_coupling

            # Imports del módulo
            import_coupling = len(module.imports)
            total_import_coupling += import_coupling

        result = {
            "avg_coupling": sum(all_couplings) / len(all_couplings) if all_couplings else 0.0,
            "max_coupling": max(all_couplings) if all_couplings else 0.0,
            "total_import_coupling": total_import_coupling,
            "total_inheritance_coupling": total_inheritance_coupling,
            "module_count": module_count,
            "entity_count": len(all_couplings),
            "highly_coupled_entities": len([c for c in all_couplings if c >= 6]),
            # Fan-In real: llamadas resueltas entre todas las entidades del proyecto
            **self._fan_in_stats(self._build_call_graph(project)),
            **self._fan_out_stats(all_couplings),
        }

        return result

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

    def get_aggregated_value(self, entity: CodeEntity) -> float:
        """Obtiene un valor agregado para usar con umbrales.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            float: Valor agregado de acoplamiento.
        """
        result = self.aggregate_result(
            self.calculate(entity),
            "class"
            if isinstance(entity, Class)
            else "module"
            if isinstance(entity, Module)
            else "project"
            if isinstance(entity, Project)
            else "function",
        )
        return result if result is not None else 0.0

    def aggregate_result(
        self, result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        if result is None:
            return None
        if isinstance(result, (int, float)):
            return float(result)
        key = {"class": "avg_calls", "module": "avg_coupling", "project": "avg_coupling"}.get(
            entity_type or ""
        )
        return (
            float(result[key])
            if key and key in result
            else super().aggregate_result(result, entity_type)
        )
