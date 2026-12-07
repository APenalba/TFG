"""Módulo para calcular métricas de acoplamiento avanzadas."""

import builtins
import sys

from pypex.metrics.base import BaseMetric
from pypex.metrics.thresholds import ComplexityLevel, get_threshold_config
from pypex.parser.code_entities import (
    Class,
    CodeEntity,
    Function,
    Import,
    Module,
    Project,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Módulos de la biblioteca estándar (incluidos los built-in como ``_io``): las llamadas a
# ellos no son acoplamiento con otras clases del proyecto (CBO)
_STDLIB_MODULES = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names)


def _mean(total: float, count: int) -> float:
    return total / count if count > 0 else 0.0


def _absolute_import_name(module: Module, imp: Import) -> str:
    """Nombre del módulo importado, resolviendo los imports relativos."""
    if imp.level <= 0:
        return imp.module

    parts = module.name.split(".")
    levels_up = imp.level - 1 if module.is_package_init else imp.level
    parts = parts[: max(len(parts) - levels_up, 0)]
    if imp.module:
        parts.extend(imp.module.split("."))
    return ".".join(parts)


def _project_dependencies(module: Module, module_names: set[str]) -> set[str]:
    """Módulos del proyecto importados por ``module``."""
    resolved: set[str] = set()
    for imp in module.imports:
        imported = _absolute_import_name(module, imp)
        candidates = [f"{imported}.{name}" if imported else name for name in imp.names]
        resolved.update(name for name in (imported, *candidates) if name in module_names)
    return resolved


def _count_afferent_coupling(modules: list[Module]) -> dict[str, int]:
    """Ca de cada módulo: cuántos otros módulos del proyecto dependen de él."""
    ca_counts = {module.name: 0 for module in modules}
    module_names = set(ca_counts)
    for module in modules:
        for dep in _project_dependencies(module, module_names):
            if dep != module.name:
                ca_counts[dep] += 1
    return ca_counts


class AdvancedCouplingMetric(BaseMetric):
    """Calcula métricas de acoplamiento avanzadas para clases y módulos.

    ## ¿Qué son las métricas de acoplamiento avanzadas?

    Las métricas de acoplamiento avanzadas son un conjunto de métricas que evalúan
    las interdependencias entre componentes de software a diferentes niveles de
    granularidad. Fueron desarrolladas por Chidamber & Kemerer (1994) y Martin (1994)
    como parte de las métricas de calidad de software orientado a objetos.

    ## Métricas para CLASES:

    ### 1. Coupling Between Objects (CBO):
    **CBO = Número de clases de las que esta clase depende**
    - Incluye herencia (base_classes)
    - Incluye composición y agregación (referencias a otras clases)
    - Incluye uso de tipos en parámetros y variables
    - **No incluye** clases del sistema/bibliotecas estándar

    ### 2. Response for Class (RFC):
    **RFC = Número de métodos que pueden ser ejecutados en respuesta a un mensaje**
    - RFC = Métodos propios + Métodos llamados externamente
    - Incluye métodos definidos en la clase
    - Incluye métodos externos que la clase puede invocar
    - Mide la complejidad de testing de la clase

    ### 3. Message Passing Coupling (MPC):
    **MPC = Número de llamadas a métodos externos**
    - Cuenta llamadas a métodos de otras clases
    - No incluye llamadas a métodos de la misma clase
    - Mide el acoplamiento dinámico entre objetos

    ## Métricas para MÓDULOS:

    ### 4. Afferent Coupling (Ca):
    **Ca = Número de módulos que dependen de este módulo**
    - Módulos que importan este módulo
    - Mide la responsabilidad del módulo
    - Alto Ca = módulo central, muchos dependientes

    ### 5. Efferent Coupling (Ce):
    **Ce = Número de módulos de los que depende este módulo**
    - Módulos que este módulo importa
    - Mide las dependencias salientes del módulo
    - Alto Ce = módulo con muchas dependencias

    ### 6. Instability (I):
    **I = Ce / (Ca + Ce)**
    - Rango: [0, 1]
    - I = 0: Completamente estable (solo dependientes, sin dependencias)
    - I = 1: Completamente inestable (solo dependencias, sin dependientes)
    - I ≈ 0.5: Equilibrio entre estabilidad e inestabilidad

    ### 7. Abstractness (A):
    **A = Clases abstractas / Total de clases**
    - Rango: [0, 1]
    - A = 0: Completamente concreto
    - A = 1: Completamente abstracto
    - Mide el grado de abstracción del módulo

    ### 8. Distance from Main Sequence (D):
    **D = |A + I - 1|**
    - Rango: [0, 1]
    - D = 0: En la secuencia principal (equilibrio ideal)
    - D → 1: Alejado del equilibrio
    - Basado en principios de Robert C. Martin

    ## Interpretación de valores:

    ### CBO (Coupling Between Objects):
    - **0-5**: Acoplamiento bajo, diseño bien encapsulado
    - **6-10**: Acoplamiento moderado, aceptable
    - **11-20**: Acoplamiento alto, considerar refactoring
    - **>20**: Acoplamiento muy alto, violación de principios OOP

    ### RFC (Response for Class):
    - **0-20**: Complejidad baja, fácil de testear
    - **21-50**: Complejidad moderada
    - **51-100**: Complejidad alta, difícil de testear
    - **>100**: Complejidad muy alta, refactoring urgente

    ### MPC (Message Passing Coupling):
    - **0-5**: Acoplamiento dinámico bajo
    - **6-15**: Acoplamiento dinámico moderado
    - **16-30**: Acoplamiento dinámico alto
    - **>30**: Acoplamiento dinámico excesivo

    ### Ca (Afferent Coupling):
    - **0**: Módulo no utilizado (posible código muerto)
    - **1-3**: Uso moderado
    - **4-10**: Módulo importante, bien utilizado
    - **>10**: Módulo central crítico

    ### Ce (Efferent Coupling):
    - **0-3**: Pocas dependencias, módulo independiente
    - **4-8**: Dependencias moderadas
    - **9-15**: Muchas dependencias, considerar refactoring
    - **>15**: Dependencias excesivas, alto acoplamiento

    ### Instability (I):
    - **0.0-0.2**: Muy estable (ideal para bibliotecas base)
    - **0.2-0.4**: Estable (componentes de bajo nivel)
    - **0.4-0.6**: Equilibrado
    - **0.6-0.8**: Inestable (componentes de alto nivel)
    - **0.8-1.0**: Muy inestable (interfaces/abstracciones)

    ### Abstractness (A):
    - **0.0-0.2**: Muy concreto (implementaciones específicas)
    - **0.2-0.4**: Principalmente concreto
    - **0.4-0.6**: Equilibrado
    - **0.6-0.8**: Principalmente abstracto
    - **0.8-1.0**: Muy abstracto (interfaces/contratos)

    ### Distance from Main Sequence (D):
    - **0.0-0.1**: Excelente, en la secuencia principal
    - **0.1-0.2**: Bueno, cerca del equilibrio ideal
    - **0.2-0.4**: Aceptable, ligero desequilibrio
    - **0.4-0.7**: Problemático, alejado del equilibrio
    - **0.7-1.0**: Crítico, refactoring urgente necesario

    ## Zonas problemáticas en el gráfico A vs I:

    ### Zone of Pain (A≈0, I≈0):
    - **Módulos concretos y estables**
    - Difíciles de cambiar y extender
    - Pueden volverse legacy rápidamente

    ### Zone of Uselessness (A≈1, I≈1):
    - **Módulos abstractos e inestables**
    - Abstracciones sin uso
    - Código muerto potencial

    ### Main Sequence (A + I ≈ 1):
    - **Equilibrio ideal**
    - Estables y abstractos O inestables y concretos
    - Fáciles de mantener y extender

    ## ¿Cuándo se aplica?

    **❌ FUNCIONES**: No aplicable
    - Las métricas de acoplamiento avanzadas no tienen sentido a nivel de función
    - Usar métricas más simples como Fan-In/Fan-Out para funciones

    **✅ CLASES**: Aplicación principal (CBO, RFC, MPC)
    - Evaluación de diseño orientado a objetos
    - Identificación de clases problemáticas
    - Guía para refactoring de clases
    - Medición de testabilidad

    **✅ MÓDULOS**: Aplicación muy importante (Ca, Ce, I, A, D)
    - Análisis de arquitectura de software
    - Evaluación de dependencias entre módulos
    - Identificación de puntos críticos de cambio
    - Planificación de modularización

    **✅ PROYECTOS**: Aplicación agregada valiosa
    - Métricas de calidad arquitectónica general
    - Identificación de patrones problemáticos
    - Comparación entre proyectos
    - Tracking de evolución arquitectónica

    ## Beneficios de usar estas métricas:
    - **Calidad del diseño**: Evaluación objetiva de arquitectura OOP
    - **Mantenibilidad**: Identificación de código difícil de mantener
    - **Testabilidad**: Predicción de dificultad de testing
    - **Estabilidad**: Evaluación de robustez ante cambios
    - **Refactoring**: Guía para mejoras arquitectónicas
    - **Riesgo**: Identificación de componentes de alto riesgo

    ## Principios de diseño relacionados:
    - **SRP**: CBO y RFC altos pueden indicar múltiples responsabilidades
    - **OCP**: Abstractness y estabilidad facilitan extensibilidad
    - **LSP**: CBO ayuda a evaluar jerarquías de herencia
    - **ISP**: RFC alto puede indicar interfaces demasiado grandes
    - **DIP**: Abstractness mide adherencia a este principio

    ## Referencias:
    - Chidamber, S. R., & Kemerer, C. F. (1994). "A metrics suite for object oriented design"
    - Martin, R. C. (1994). "OO Design Quality Metrics: An Analysis of Dependencies"
    - ISO/IEC 25023:2016 Systems and software engineering
    - IEEE Standard 982.1-2005 for Software Engineering Metrics
    """

    def __init__(self):
        """Inicializa el calculador de métricas de acoplamiento avanzadas."""
        super().__init__(
            name="advanced_coupling",
            description="Calcula métricas de acoplamiento avanzadas: CBO, RFC, MPC para clases; Ca, Ce, Instability, Abstractness y Distance from Main Sequence para módulos.",
        )

    def get_default_thresholds(self) -> dict[str, float]:
        """Obtiene los umbrales por defecto para advanced_coupling.

        Basado en CBO (Coupling Between Objects). Es la escala de las clases; la
        distancia a la secuencia principal (rango 0-1) usa ``get_distance_thresholds``.

        Returns:
            Dict[str, float]: Umbrales por defecto {low, medium, high}.
        """
        return {
            "low": 5.0,
            "medium": 10.0,
            "high": 20.0,
        }

    def get_distance_thresholds(self, profile: str | None = None) -> dict[str, float]:
        """Obtiene los umbrales para la distancia a la secuencia principal (D ∈ [0, 1]).

        Returns:
            Dict[str, float]: Umbrales {low, medium, high} en la escala de D.
        """
        base = {"low": 0.2, "medium": 0.4, "high": 0.7}
        caps = {"low": 0.35, "medium": 0.65, "high": 0.90}
        multiplier = get_threshold_config().get_profile_multiplier(profile)
        return {key: min(value * multiplier, caps[key]) for key, value in base.items()}

    def interpret_distance(self, distance: float) -> str:
        """Interpreta la distancia a la secuencia principal con su propia escala.

        Aplica el multiplicador del perfil activo (strict/permissive) si no es normal.

        Args:
            distance: Valor de D (0.0-1.0).

        Returns:
            str: Nivel de complejidad (``ComplexityLevel.*.value``).
        """
        thresholds = self.get_distance_thresholds()
        if distance < thresholds["low"]:
            return ComplexityLevel.LOW.value
        if distance < thresholds["medium"]:
            return ComplexityLevel.MEDIUM.value
        if distance < thresholds["high"]:
            return ComplexityLevel.HIGH.value
        return ComplexityLevel.VERY_HIGH.value

    def interpret(
        self,
        value: float,
        component: str | None = None,
        entity_type: str | None = None,
    ) -> str:
        """Interpreta un valor; la distancia a la secuencia principal usa su propia escala.

        Args:
            value: Valor a interpretar.
            component: Sub-métrica (``distance_main_sequence``, ``avg_distance_main_sequence``
                o ``max_distance`` usan la escala de distancia).

        Returns:
            str: Nivel de complejidad.
        """
        if component in (
            "distance_main_sequence",
            "avg_distance_main_sequence",
            "max_distance",
        ) or (component is None and entity_type in ("module", "módulo", "project", "proyecto")):
            return self.interpret_distance(value)
        return super().interpret(value)

    def get_thresholds_for_entity(self, entity_type: str | None = None) -> dict[str, float]:
        if entity_type in ("module", "módulo", "project", "proyecto"):
            return self.get_distance_thresholds()
        return self.get_thresholds()

    @staticmethod
    def _is_builtin_call(call: str) -> bool:
        """Indica si la llamada es a un builtin (``builtins.*`` o nombre simple de builtin)."""
        return (
            call == "builtins"
            or call.startswith("builtins.")
            or ("." not in call and call in dir(builtins))
        )

    @staticmethod
    def _is_own_class_call(call: str, own_method_names: set[str], own_prefixes: set[str]) -> bool:
        """Indica si la llamada se dirige a la propia clase (no cuenta como acoplamiento).

        Son propias ``self.<m>``, ``cls.<m>``, ``<Clase>.<m>`` (nombre simple o qname) y
        los nombres de método sin receptor. Con saltos adicionales (``self.data.get``)
        la llamada ya no es de la propia clase.
        """
        if call in own_method_names or call in own_prefixes:
            return True
        for prefix in ("self", "cls", *own_prefixes):
            if call.startswith(f"{prefix}.") and "." not in call[len(prefix) + 1 :]:
                return True
        return False

    def calculate_function(self, function: Function) -> float | None:
        """Las métricas de acoplamiento avanzadas no se aplican a funciones individuales.

        Args:
            function: Función a analizar.

        Returns:
            None: Estas métricas no aplican a funciones.
        """
        logger.debug(f"Métricas de acoplamiento avanzadas no aplican a función: {function.name}")
        return None

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        """Calcula métricas de acoplamiento avanzadas para una clase (CBO, RFC, MPC).

        Args:
            cls: Clase a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de acoplamiento de la clase.
        """
        logger.debug(f"Calculando acoplamiento avanzado para clase: {cls.name}")

        own_method_names = {m.name for m in cls.methods}
        own_prefixes = {cls.name}
        if cls.mro_qnames:
            own_prefixes.add(cls.mro_qnames[0])
        own_prefixes |= {m.parent_class for m in cls.methods if m.parent_class}

        # `object` es la base implícita de toda clase: no es acoplamiento real
        base_classes_set = {b for b in cls.base_classes if b not in ("object", "builtins.object")}

        # CBO: clases base + clases externas referenciadas desde los métodos
        external_classes: set[str] = set()
        # RFC: métodos propios + métodos externos llamados (conjunto de respuesta)
        external_methods: set[str] = set()
        # MPC: llamadas con receptor a métodos de otros objetos
        mpc = 0

        for method in cls.methods:
            for call in method.calls:
                if self._is_own_class_call(call, own_method_names, own_prefixes):
                    continue

                external_methods.add(call)

                if "." not in call:
                    continue
                if self._is_builtin_call(call):
                    continue
                mpc += 1

                target = call.rsplit(".", 1)[0]
                root = target.split(".", 1)[0]
                if root in ("self", "cls"):
                    # self.dep.metodo(): colaborador guardado en la instancia que astroid
                    # no pudo inferir (las llamadas propias se descartaron arriba)
                    external_classes.add(".".join(target.split(".", 2)[:2]))
                    continue
                # Receptor local (variable o parámetro) o biblioteca estándar: no es
                # una clase externa del proyecto
                if root in method.local_variables or root in _STDLIB_MODULES:
                    continue
                if target not in base_classes_set and target not in own_prefixes:
                    external_classes.add(target)

        cbo = len(base_classes_set | external_classes)
        rfc = len(cls.methods) + len(external_methods)

        return {
            "cbo": float(cbo),
            "rfc": float(rfc),
            "mpc": float(mpc),
            "inheritance_coupling": float(len(base_classes_set)),
            "external_classes_used": float(len(external_classes)),
            "external_methods_called": float(len(external_methods)),
        }

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        """Calcula métricas de acoplamiento avanzadas para un módulo (Ca, Ce, I, A, D).

        Nota: Para Ca (Afferent Coupling) se necesita información de todo el proyecto,
        por lo que esta implementación simplificada no puede calcularlo completamente.

        Args:
            module: Módulo a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de acoplamiento del módulo.
        """
        logger.debug(f"Calculando acoplamiento avanzado para módulo: {module.name}")

        # Ce: Efferent Coupling - módulos que este módulo importa
        ce = len({d for d in module.dependencies if d})

        # Ca: Afferent Coupling - no se puede calcular sin contexto del proyecto
        # Se deja en 0 y se calculará en calculate_project
        ca = 0.0

        # Abstractness: clases abstractas / total de clases
        total_classes = len(module.classes)
        abstract_classes = sum(1 for cls in module.classes if cls.is_abstract_class)
        abstractness = 0.0
        if total_classes > 0:
            abstractness = abstract_classes / total_classes

        # Instability: Ce / (Ca + Ce)
        instability = 0.0
        if ca + ce > 0:
            instability = ce / (ca + ce)

        # Distance from Main Sequence: |A + I - 1|
        distance = abs(abstractness + instability - 1.0)

        return {
            "ca": ca,  # Se actualizará en calculate_project
            "ce": float(ce),
            "instability": instability,
            "abstractness": abstractness,
            "distance_main_sequence": distance,
            "total_classes": float(total_classes),
            "abstract_classes": float(abstract_classes),
            "imports_count": float(len(module.imports)),
        }

    def calculate_project(self, project: Project) -> dict[str, float] | None:
        """Calcula métricas de acoplamiento avanzadas agregadas para un proyecto.

        Aquí se puede calcular correctamente Ca para cada módulo ya que tenemos
        información de todo el proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de acoplamiento agregadas del proyecto.
        """
        logger.debug(f"Calculando acoplamiento avanzado para proyecto: {project.name}")

        ca_counts = _count_afferent_coupling(project.modules)
        module_stats = self._collect_module_stats(project.modules, ca_counts)
        total_cbo, total_rfc, total_mpc = self._sum_class_metrics(project.modules)

        module_count = len(project.modules)
        class_count = sum(len(module.classes) for module in project.modules)
        all_ca = module_stats["ca"]
        all_ce = module_stats["ce"]
        all_distance = module_stats["distance"]

        return {
            # Estadísticas de módulos
            "avg_ca": _mean(sum(all_ca), module_count),
            "avg_ce": _mean(sum(all_ce), module_count),
            "avg_instability": _mean(sum(module_stats["instability"]), module_count),
            "avg_abstractness": _mean(sum(module_stats["abstractness"]), module_count),
            "avg_distance_main_sequence": _mean(sum(all_distance), module_count),
            # Estadísticas de clases
            "avg_cbo": _mean(total_cbo, class_count),
            "avg_rfc": _mean(total_rfc, class_count),
            "avg_mpc": _mean(total_mpc, class_count),
            # Conteos
            "module_count": float(module_count),
            "class_count": float(class_count),
            "total_dependencies": float(sum(all_ce)),
            # Máximos (para identificar outliers)
            "max_ca": float(max(all_ca, default=0)),
            "max_ce": float(max(all_ce, default=0)),
            "max_distance": float(max(all_distance, default=0)),
        }

    def _collect_module_stats(
        self, modules: list[Module], ca_counts: dict[str, int]
    ) -> dict[str, list[float]]:
        """Reúne las métricas por módulo, recalculadas con el Ca de todo el proyecto."""
        stats: dict[str, list[float]] = {
            "ca": [],
            "ce": [],
            "instability": [],
            "abstractness": [],
            "distance": [],
        }

        for module in modules:
            module_metrics = self.calculate_module(module)
            if not module_metrics:
                continue

            ca = ca_counts.get(module.name, 0)
            ce = module_metrics["ce"]

            # Recalcular instability con Ca correcto
            instability = ce / (ca + ce) if ca + ce > 0 else 0.0

            # Recalcular distance con instability correcto
            abstractness = module_metrics["abstractness"]

            stats["ca"].append(ca)
            stats["ce"].append(ce)
            stats["instability"].append(instability)
            stats["abstractness"].append(abstractness)
            stats["distance"].append(abs(abstractness + instability - 1.0))

        return stats

    def _sum_class_metrics(self, modules: list[Module]) -> tuple[float, float, float]:
        """Suma CBO, RFC y MPC de todas las clases de los módulos."""
        total_cbo = total_rfc = total_mpc = 0.0

        for module in modules:
            for cls in module.classes:
                class_metrics = self.calculate_class(cls)
                if class_metrics:
                    total_cbo += class_metrics["cbo"]
                    total_rfc += class_metrics["rfc"]
                    total_mpc += class_metrics["mpc"]

        return total_cbo, total_rfc, total_mpc

    def calculate(self, entity: CodeEntity) -> float | dict[str, float] | None:
        """Calcula las métricas de acoplamiento avanzadas para una entidad específica.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            Union[Dict[str, float], None]: Métricas de acoplamiento para la entidad.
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
            return None

    def get_aggregated_value(self, entity: CodeEntity) -> float:
        """Obtiene un valor agregado para usar con umbrales.

        Para clases usa CBO, para módulos usa Distance from Main Sequence,
        para proyectos usa el promedio de distancia.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            float: Valor agregado de acoplamiento avanzado.
        """
        entity_type = (
            "class"
            if isinstance(entity, Class)
            else "module"
            if isinstance(entity, Module)
            else "project"
            if isinstance(entity, Project)
            else "function"
        )
        value = self.aggregate_result(self.calculate(entity), entity_type)
        return value if value is not None else 0.0

    def aggregate_result(
        self, result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        if result is None:
            return None
        if not isinstance(result, dict):
            return float(result)
        if entity_type == "class":
            keys: tuple[str, ...] = ("cbo",)
        elif entity_type == "module":
            keys = ("distance_main_sequence", "max_distance")
        else:
            keys = ("avg_distance_main_sequence", "max_distance")
        for key in keys:
            if key in result:
                return float(result[key])
        return super().aggregate_result(result, entity_type)
