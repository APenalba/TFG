"""Módulo para calcular la profundidad del árbol de herencia (DIT, Depth of Inheritance Tree)."""

from collections.abc import Iterable

import astroid
from astroid import nodes

from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.parser.code_entities import Class, Module, Project
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Raíz implícita de toda jerarquía: heredar de ella no añade profundidad
_ROOT_CLASSES = frozenset({"builtins.object", "object"})

# Formas especiales de ``typing``: heredar de ellas suma un nivel, pero su implementación
# interna (``Protocol`` deriva de ``Generic``, ``TypedDict`` de ``dict``) no es parte del
# diseño de la clase
_TYPING_FORMS = frozenset(
    f"{module}.{name}"
    for module in ("typing", "typing_extensions")
    for name in ("Generic", "Protocol", "TypedDict", "NamedTuple")
)

# Componentes con el valor representativo: DIT en clases y DIT máximo en módulos y proyectos
_AGGREGATE_KEYS = ("dit", "max_dit")


def _infer_class(expression: nodes.NodeNG) -> nodes.ClassDef | None:
    """Clase a la que se refiere la expresión de una base, o None si no se puede inferir."""
    try:
        inferred = next(expression.infer(), None)
    except (astroid.InferenceError, StopIteration):
        return None
    return inferred if isinstance(inferred, nodes.ClassDef) else None


def _base_depth(base: nodes.NodeNG, visiting: frozenset[str]) -> int:
    """Profundidad que aporta una base: 1 más la de la propia base.

    Heredar de ``object`` no suma. Una base que no se puede inferir (p. ej. de una
    dependencia no instalada) y las formas especiales de ``typing`` cuentan como un
    nivel: se sabe que existen, pero su jerarquía no es parte del diseño.
    """
    inferred = _infer_class(base)
    qname = None if inferred is None else inferred.qname()
    if qname in _ROOT_CLASSES:
        return 0
    if inferred is None or qname in _TYPING_FORMS:
        return 1
    return 1 + _tree_depth(inferred, visiting)


def _tree_depth(node: nodes.ClassDef, visiting: frozenset[str] = frozenset()) -> int:
    """Longitud del camino de herencia más largo desde ``node`` hasta ``object``.

    Con herencia múltiple cuenta la rama más profunda (no el tamaño del MRO). Las
    jerarquías cíclicas (código inválido) se cortan en la clase repetida.
    """
    qname = node.qname()
    if qname in visiting:
        return 0
    return max((_base_depth(base, visiting | {qname}) for base in node.bases), default=0)


def _ancestors(cls: Class) -> list[str]:
    """Ancestros de la clase según su MRO, sin ella misma ni ``object``."""
    return [qname for qname in cls.mro_qnames[1:] if qname not in _ROOT_CLASSES]


def _summary(depths: list[float], deep_classes: float) -> dict[str, float]:
    """DIT máximo y medio de un conjunto de clases, su número y las clases profundas."""
    return {
        "max_dit": max(depths, default=0.0),
        "avg_dit": sum(depths) / len(depths) if depths else 0.0,
        "class_count": float(len(depths)),
        "deep_classes": deep_classes,
    }


class InheritanceDepthMetric(BaseMetric):
    """Calcula la profundidad del árbol de herencia (DIT) de cada clase.

    ## ¿Qué es DIT?

    DIT (*Depth of Inheritance Tree*) es una de las métricas orientadas a objetos de
    Chidamber y Kemerer (1994). Mide cuántos niveles de herencia hay entre una clase y
    la raíz de su jerarquía: cuanto más profunda es una clase, más métodos y atributos
    hereda y más difícil es predecir su comportamiento sin leer todas sus superclases.

    ## ¿Cómo se calcula?

    - Una clase sin bases (o que hereda solo de ``object``) tiene DIT 0.
    - Cada nivel de herencia suma 1: ``class B(A)`` con ``class A`` tiene DIT 1.
    - Con herencia múltiple se toma la rama más profunda, no el tamaño del MRO:
      ``class C(A, B)`` con ``A`` y ``B`` sin bases tiene DIT 1.
    - Las clases de la biblioteca estándar cuentan como cualquier otra:
      ``class MiError(Exception)`` tiene DIT 2 (``Exception`` → ``BaseException``).
    - Una base que no se puede inferir y las formas especiales de ``typing``
      (``Generic``, ``Protocol``, ``TypedDict``, ``NamedTuple``) cuentan como un nivel.

    Sin nodo AST se usan los ancestros del MRO que calcula el parser, que coinciden con
    DIT en las jerarquías sin herencia múltiple.

    ## Componentes

    - **Clases**: ``dit``, ``direct_bases`` (bases explícitas sin ``object``) y
      ``ancestors`` (ancestros distintos del MRO sin ``object``).
    - **Módulos y proyectos**: ``max_dit``, ``avg_dit``, ``class_count`` y
      ``deep_classes`` (clases con DIT en nivel alto).

    ## Interpretación (umbrales por defecto)

    - **0-1**: jerarquía plana, fácil de seguir.
    - **2-3**: herencia moderada.
    - **4-5**: jerarquía profunda; valorar composición en lugar de herencia.
    - **6+**: jerarquía muy profunda, difícil de entender y de probar.

    ## Referencias
    - Chidamber, S. R., & Kemerer, C. F. (1994). "A Metrics Suite for Object Oriented
      Design". IEEE Transactions on Software Engineering, 20(6).
    """

    NAME = "inheritance_depth"
    DESCRIPTION = (
        "Profundidad del árbol de herencia (DIT): niveles de herencia entre una clase y la "
        "raíz de su jerarquía."
    )
    DEFAULT_THRESHOLDS = {
        "low": 2.0,  # 0-1: jerarquía plana
        "medium": 4.0,  # 2-3: herencia moderada
        "high": 6.0,  # 4-5: profunda; 6+: muy profunda
    }

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula la profundidad de herencia de una clase.

        Args:
            cls: Clase a analizar.

        Returns:
            Dict[str, float]: ``dit``, ``direct_bases`` y ``ancestors`` de la clase.
        """
        logger.debug(f"Calculando profundidad de herencia para clase: {cls.name}")
        direct_bases = [base for base in cls.base_classes if base not in _ROOT_CLASSES]
        return {
            "dit": float(self._class_depth(cls)),
            "direct_bases": float(len(direct_bases)),
            "ancestors": float(len(_ancestors(cls))),
        }

    @staticmethod
    def _class_depth(cls: Class) -> int:
        """DIT desde el nodo AST, o el número de ancestros del MRO si no hay nodo."""
        node = cls.astroid_node
        if isinstance(node, nodes.ClassDef):
            return _tree_depth(node)
        return len(_ancestors(cls))

    def _classes_summary(self, classes: Iterable[Class]) -> dict[str, float]:
        """Resumen de DIT de ``classes``."""
        depths = [float(self._class_depth(cls)) for cls in classes]
        return _summary(depths, self.count_high_values(depths))

    def calculate_module(self, module: Module) -> dict[str, float]:
        """Calcula el DIT máximo y medio de las clases de un módulo.

        Args:
            module: Módulo a analizar.

        Returns:
            Dict[str, float]: ``max_dit``, ``avg_dit``, ``class_count`` y ``deep_classes``.
        """
        logger.debug(f"Calculando profundidad de herencia para módulo: {module.name}")
        return self._classes_summary(module.classes)

    def calculate_project(self, project: Project) -> dict[str, float]:
        """Calcula el DIT máximo y medio de todas las clases del proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            Dict[str, float]: ``max_dit``, ``avg_dit``, ``class_count`` y ``deep_classes``.
        """
        logger.debug(f"Calculando profundidad de herencia para proyecto: {project.name}")
        return self._classes_summary(cls for module in project.modules for cls in module.classes)

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        return aggregate_with_keys(result, _AGGREGATE_KEYS)
