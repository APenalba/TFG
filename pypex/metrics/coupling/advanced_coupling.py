"""Módulo para calcular métricas de acoplamiento avanzadas."""

import builtins
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field

from pypex.metrics._ast_utils import is_interface_class
from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.metrics.thresholds import get_threshold_config, level_for_value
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

# Nombres de los builtins (``len``, ``print``...), calculados una sola vez
_BUILTIN_NAMES = frozenset(dir(builtins))

# Imports que no son dependencias reales del módulo (directivas del compilador)
_NON_DEPENDENCY_MODULES = frozenset({"__future__"})

# Claves con el valor representativo de cada tipo de entidad, por prioridad: CBO en las
# clases y distancia a la secuencia principal en módulos y proyectos.
_AGGREGATE_KEYS_BY_ENTITY: dict[str, tuple[str, ...]] = {
    "class": ("cbo",),
    "module": ("distance_main_sequence", "max_distance"),
}
_PROJECT_AGGREGATE_KEYS = ("avg_distance_main_sequence", "max_distance")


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


def is_builtin_call(call: str) -> bool:
    """Indica si la llamada es a un builtin (``builtins.*`` o nombre simple de builtin)."""
    return call == "builtins" or call.startswith("builtins.") or call in _BUILTIN_NAMES


def _external_receiver(call: str, local_variables: Iterable[str]) -> str | None:
    """Receptor externo de una llamada con receptor (``receptor.metodo``), o None.

    El receptor es la clase (o módulo) del proyecto o de una biblioteca de terceros a la
    que se envía el mensaje. Es None si el receptor es una variable local o un parámetro
    del método que astroid no pudo inferir, o si es de la biblioteca estándar: esas
    llamadas no son acoplamiento con otras clases.

    Args:
        call: Llamada con receptor que no es a la propia clase ni a un builtin.
        local_variables: Variables locales y parámetros del método que hace la llamada.
    """
    target = call.rsplit(".", 1)[0]
    root = target.split(".", 1)[0]
    if root in ("self", "cls"):
        # self.dep.metodo(): colaborador guardado en la instancia que astroid no pudo
        # inferir (las llamadas propias ya se descartaron)
        return ".".join(target.split(".", 2)[:2])
    is_local_or_stdlib = root in local_variables or root in _STDLIB_MODULES
    return None if is_local_or_stdlib else target


def _imported_names(imp: Import) -> list[str]:
    """Nombres originales importados por un ``from ... import`` (sin sus alias)."""
    original_by_alias = {alias: original for original, alias in imp.aliases.items()}
    return [original_by_alias.get(name, name) for name in imp.names if name != "*"]


def _longest_project_prefix(name: str, module_names: set[str]) -> str | None:
    """Módulo del proyecto más específico que es prefijo de ``name`` (``a.b.c`` → ``a.b``)."""
    parts = name.split(".")
    for end in range(len(parts), 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in module_names:
            return candidate
    return None


def _import_targets(module: Module, imp: Import, module_names: set[str]) -> set[str]:
    """Módulos del proyecto de los que depende ``module`` por la sentencia ``imp``.

    ``from paquete import submodulo`` depende del submódulo, y solo del paquete
    (``__init__``) si importa también algún nombre que no es un submódulo (o ``*``).
    ``import a.b.c`` depende del módulo del proyecto más específico de la ruta.
    """
    imported = _absolute_import_name(module, imp)
    if not imp.is_from:
        target = _longest_project_prefix(imported, module_names)
        return set() if target is None else {target}

    names = _imported_names(imp)
    submodules = {
        f"{imported}.{name}" if imported else name
        for name in names
        if (f"{imported}.{name}" if imported else name) in module_names
    }
    imports_symbols = imp.is_wildcard_import or len(submodules) < len(names)
    if imports_symbols:
        target = _longest_project_prefix(imported, module_names) if imported else None
        if target is not None:
            submodules.add(target)
    return submodules


def _isolated_internal_targets(imported: str, imp: Import) -> list[str]:
    """Módulos internos de un import cuando no se conocen los módulos del proyecto.

    ``from . import a, b`` (sin módulo) importa submódulos del paquete: ``paquete.a`` y
    ``paquete.b``. En el resto de casos la dependencia es el módulo importado.
    """
    if imp.is_from and not imp.module and imported:
        return [f"{imported}.{name}" for name in _imported_names(imp)] or [imported]
    return [imported] if imported else []


@dataclass(frozen=True)
class ModuleDependencies:
    """Dependencias de un módulo separadas en internas (del proyecto) y externas.

    Las internas son módulos del proyecto; las externas, paquetes de primer nivel de
    terceros o de la biblioteca estándar (``import os.path`` y ``import os`` son una
    sola dependencia, ``os``).
    """

    internal: frozenset[str]
    external: frozenset[str]

    @property
    def efferent(self) -> int:
        """Ce: número de dependencias distintas del módulo."""
        return len(self.internal) + len(self.external)


def _project_import_dependencies(
    module: Module, imp: Import, imported: str, module_names: set[str]
) -> tuple[set[str], str | None]:
    """Dependencias internas y externa de ``imp`` resueltas contra los módulos del proyecto.

    Un import relativo a un módulo que no se ha analizado sigue siendo del proyecto.
    """
    targets = _import_targets(module, imp, module_names)
    if targets or imp.is_relative:
        return targets or {name for name in (imported,) if name}, None
    return set(), imported.split(".", 1)[0] or None


def _import_dependencies(
    module: Module, imp: Import, module_names: set[str] | None, package_root: str | None
) -> tuple[set[str], str | None]:
    """Dependencias internas y paquete externo de primer nivel (o None) de un import.

    Sin ``module_names`` (cálculo de un módulo aislado) son internos los imports
    relativos y los del mismo paquete de primer nivel (``package_root``).
    """
    imported = _absolute_import_name(module, imp)
    top_level = imported.split(".", 1)[0]
    if top_level in _NON_DEPENDENCY_MODULES:
        return set(), None
    if module_names is not None:
        return _project_import_dependencies(module, imp, imported, module_names)
    return _isolated_import_dependencies(imp, imported, package_root)


def _isolated_import_dependencies(
    imp: Import, imported: str, package_root: str | None
) -> tuple[set[str], str | None]:
    """Dependencias de ``imp`` sin conocer los módulos del proyecto (módulo aislado).

    Son internos los imports relativos y los del mismo paquete de primer nivel.
    """
    top_level = imported.split(".", 1)[0]
    if imp.is_relative or (package_root is not None and top_level == package_root):
        return set(_isolated_internal_targets(imported, imp)), None
    return set(), top_level or None


def _package_root(module: Module) -> str | None:
    """Paquete de primer nivel de ``module``, o None si es un módulo suelto."""
    in_package = "." in module.name or module.is_package_init
    return module.name.split(".", 1)[0] if in_package else None


def module_dependencies(module: Module, module_names: set[str] | None = None) -> ModuleDependencies:
    """Dependencias internas y externas de ``module``.

    Args:
        module: Módulo cuyos imports se analizan.
        module_names: Módulos del proyecto. Sin ellos (cálculo de un módulo aislado) son
            internos los imports relativos y los del mismo paquete de primer nivel.
    """
    internal: set[str] = set()
    external: set[str] = set()
    package_root = _package_root(module)
    for imp in module.imports:
        targets, external_root = _import_dependencies(module, imp, module_names, package_root)
        internal |= targets
        external.update(name for name in (external_root,) if name)
    internal.discard(module.name)
    return ModuleDependencies(frozenset(internal), frozenset(external))


def _project_dependencies(modules: list[Module]) -> dict[str, ModuleDependencies]:
    """Dependencias de cada módulo del proyecto, resueltas contra todos sus módulos."""
    module_names = {module.name for module in modules}
    return {module.name: module_dependencies(module, module_names) for module in modules}


def _count_afferent_coupling(
    dependencies: dict[str, ModuleDependencies],
) -> dict[str, int]:
    """Ca de cada módulo: cuántos otros módulos del proyecto dependen de él."""
    ca_counts = dict.fromkeys(dependencies, 0)
    for deps in dependencies.values():
        for dep in deps.internal:
            if dep in ca_counts:
                ca_counts[dep] += 1
    return ca_counts


@dataclass
class _ExternalCalls:
    """Llamadas de una clase a otras: respuesta (RFC), colaboradores (CBO) y envíos (MPC).

    Attributes:
        excluded: Receptores que no son colaboradores (clases base y la propia clase).
        methods: Métodos externos llamados (amplían el conjunto de respuesta, RFC).
        classes: Clases externas a las que se envían mensajes (CBO, junto a las bases).
        mpc: Llamadas con receptor a métodos de otras clases (no a variables locales sin
            inferir ni a la biblioteca estándar).
    """

    excluded: set[str]
    methods: set[str] = field(default_factory=set)
    classes: set[str] = field(default_factory=set)
    mpc: int = 0

    def add(self, call: str, local_variables: Iterable[str]) -> None:
        """Registra una llamada externa (no builtin ni a la propia clase)."""
        self.methods.add(call)
        receiver = _external_receiver(call, local_variables) if "." in call else None
        if receiver is not None:
            self.mpc += 1
            if receiver not in self.excluded:
                self.classes.add(receiver)


def _own_class_prefixes(cls: Class) -> set[str]:
    """Nombres con los que la clase se refiere a sí misma (simple, qname y padre declarado)."""
    prefixes = {cls.name, *(m.parent_class for m in cls.methods if m.parent_class)}
    if cls.mro_qnames:
        prefixes.add(cls.mro_qnames[0])
    return prefixes


def _martin_metrics(ca: float, ce: float, abstractness: float) -> tuple[float, float]:
    """Inestabilidad I = Ce / (Ca + Ce) y distancia a la secuencia principal |A + I - 1|."""
    instability = ce / (ca + ce) if ca + ce > 0 else 0.0
    return instability, abs(abstractness + instability - 1.0)


def _module_stats_summary(stats: dict[str, list[float]], module_count: int) -> dict[str, float]:
    """Medias, totales y máximos de las métricas de módulo de todo el proyecto."""
    return {
        "avg_ca": _mean(sum(stats["ca"]), module_count),
        "avg_ce": _mean(sum(stats["ce"]), module_count),
        "avg_instability": _mean(sum(stats["instability"]), module_count),
        "avg_abstractness": _mean(sum(stats["abstractness"]), module_count),
        "avg_distance_main_sequence": _mean(sum(stats["distance"]), module_count),
        "module_count": float(module_count),
        "total_dependencies": float(sum(stats["ce"])),
        "internal_dependencies": float(sum(stats["ce_internal"])),
        "external_dependencies": float(sum(stats["ce_external"])),
        # Máximos (para identificar outliers)
        "max_ca": float(max(stats["ca"], default=0)),
        "max_ce": float(max(stats["ce"], default=0)),
        "max_distance": float(max(stats["distance"], default=0)),
    }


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

    NAME = "advanced_coupling"
    DESCRIPTION = "Calcula métricas de acoplamiento avanzadas: CBO, RFC, MPC para clases; Ca, Ce, Instability, Abstractness y Distance from Main Sequence para módulos."
    # Basado en CBO (Coupling Between Objects). Es la escala de las clases; la
    # distancia a la secuencia principal (rango 0-1) usa ``get_distance_thresholds``.
    DEFAULT_THRESHOLDS = {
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
        return level_for_value(distance, self.get_distance_thresholds()).value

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
        return is_builtin_call(call)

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

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        """Calcula métricas de acoplamiento avanzadas para una clase (CBO, RFC, MPC).

        Args:
            cls: Clase a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de acoplamiento de la clase.
        """
        logger.debug(f"Calculando acoplamiento avanzado para clase: {cls.name}")

        own_method_names = {m.name for m in cls.methods}
        own_prefixes = _own_class_prefixes(cls)

        # `object` es la base implícita de toda clase: no es acoplamiento real
        base_classes_set = {b for b in cls.base_classes if b not in ("object", "builtins.object")}

        # CBO: clases base + clases externas referenciadas desde los métodos. RFC: métodos
        # propios + métodos externos llamados; los builtins (len, print, list.append...)
        # no amplían la respuesta de la clase.
        calls = _ExternalCalls(excluded=base_classes_set | own_prefixes)
        for method in cls.methods:
            for call in method.calls:
                if not self._is_internal_call(call, own_method_names, own_prefixes):
                    calls.add(call, method.local_variables)

        return {
            "cbo": float(len(base_classes_set | calls.classes)),
            "rfc": float(len(cls.methods) + len(calls.methods)),
            "mpc": float(calls.mpc),
            "inheritance_coupling": float(len(base_classes_set)),
            "external_classes_used": float(len(calls.classes)),
            "external_methods_called": float(len(calls.methods)),
        }

    @classmethod
    def _is_internal_call(
        cls, call: str, own_method_names: set[str], own_prefixes: set[str]
    ) -> bool:
        """Indica si la llamada es a un builtin o a la propia clase (no es acoplamiento)."""
        return is_builtin_call(call) or cls._is_own_class_call(call, own_method_names, own_prefixes)

    def calculate_module(self, module: Module) -> dict[str, float] | None:
        """Calcula métricas de acoplamiento avanzadas para un módulo (Ca, Ce, I, A, D).

        Nota: Para Ca (Afferent Coupling) se necesita información de todo el proyecto,
        así que aquí vale 0; ``calculate_project`` lo calcula con todos los módulos. Sin
        el proyecto, son dependencias internas los imports relativos y los del mismo
        paquete de primer nivel.

        Args:
            module: Módulo a analizar.

        Returns:
            Optional[Dict[str, float]]: Métricas de acoplamiento del módulo.
        """
        logger.debug(f"Calculando acoplamiento avanzado para módulo: {module.name}")
        return self._module_coupling(module, module_dependencies(module), ca=0)

    @staticmethod
    def _module_coupling(
        module: Module, dependencies: ModuleDependencies, ca: int
    ) -> dict[str, float]:
        """Ca, Ce (interno y externo), I, A y D de un módulo con sus dependencias."""
        # Abstractness: clases abstractas (incluidos los Protocol) / total de clases
        total_classes = len(module.classes)
        abstract_classes = sum(1 for cls in module.classes if is_interface_class(cls))
        abstractness = _mean(abstract_classes, total_classes)

        ce = dependencies.efferent
        instability, distance = _martin_metrics(ca, ce, abstractness)
        return {
            "ca": float(ca),
            "ce": float(ce),
            "ce_internal": float(len(dependencies.internal)),
            "ce_external": float(len(dependencies.external)),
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

        dependencies = _project_dependencies(project.modules)
        ca_counts = _count_afferent_coupling(dependencies)
        module_stats = self._collect_module_stats(project.modules, dependencies, ca_counts)
        return {
            **_module_stats_summary(module_stats, len(project.modules)),
            **self._class_stats_summary(project.modules),
        }

    def _class_stats_summary(self, modules: list[Module]) -> dict[str, float]:
        """Medias de CBO, RFC y MPC de todas las clases del proyecto y su número."""
        total_cbo, total_rfc, total_mpc = self._sum_class_metrics(modules)
        class_count = sum(len(module.classes) for module in modules)
        return {
            "avg_cbo": _mean(total_cbo, class_count),
            "avg_rfc": _mean(total_rfc, class_count),
            "avg_mpc": _mean(total_mpc, class_count),
            "class_count": float(class_count),
        }

    def _collect_module_stats(
        self,
        modules: list[Module],
        dependencies: dict[str, ModuleDependencies],
        ca_counts: dict[str, int],
    ) -> dict[str, list[float]]:
        """Reúne las métricas de cada módulo con el Ca y el Ce de todo el proyecto."""
        keys = {
            "ca": "ca",
            "ce": "ce",
            "ce_internal": "ce_internal",
            "ce_external": "ce_external",
            "instability": "instability",
            "abstractness": "abstractness",
            "distance": "distance_main_sequence",
        }
        stats: dict[str, list[float]] = {key: [] for key in keys}
        for module in modules:
            module_metrics = self._module_coupling(
                module, dependencies[module.name], ca_counts.get(module.name, 0)
            )
            for key, component in keys.items():
                stats[key].append(module_metrics[component])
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

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        keys = _AGGREGATE_KEYS_BY_ENTITY.get(entity_type or "", _PROJECT_AGGREGATE_KEYS)
        return aggregate_with_keys(result, keys)
