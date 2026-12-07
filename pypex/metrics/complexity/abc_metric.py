"""Módulo para calcular la métrica ABC (Assignments, Branches, Conditions)."""

import math
from collections.abc import Callable
from typing import Any

from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import walk_function_body
from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.parser.code_entities import Class, Function
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Componentes del vector ABC, en el orden del resultado
_ASSIGNMENTS = "assignments"
_BRANCHES = "branches"
_CONDITIONS = "conditions"

_Contribution = tuple[str, Callable[[Any], int]]


def _one(node: Any) -> int:
    return 1


def _assign_targets(node: astroid_nodes.Assign) -> int:
    # ``a = b = 0`` son dos asignaciones
    return len(node.targets)


def _has_value(node: astroid_nodes.AnnAssign) -> int:
    # ``x: int`` solo declara; ``x: int = 0`` asigna
    return int(node.value is not None)


def _comparison_operators(node: astroid_nodes.Compare) -> int:
    # ``a < b < c`` son dos comparaciones
    return len(node.ops)


def _boolean_operators(node: astroid_nodes.BoolOp) -> int:
    # ``a and b and c`` son dos operadores
    return len(node.values) - 1


def _try_and_handlers(node: Any) -> int:
    # El ``try`` y cada ``except`` / ``except*``
    return 1 + len(node.handlers)


def _case_and_guard(node: astroid_nodes.MatchCase) -> int:
    # Cada ``case`` y su guarda ``if``
    return 1 + int(node.guard is not None)


def _comprehension_filters(node: astroid_nodes.Comprehension) -> int:
    # Cada filtro ``if`` de una comprensión
    return len(node.ifs)


# Componente y peso de cada tipo de nodo; ``isinstance`` respeta subclases como
# ``AsyncFor`` de ``For``. Los nodos que no aparecen no suman.
_CONTRIBUTIONS: tuple[tuple[tuple[type[astroid_nodes.NodeNG], ...], _Contribution], ...] = (
    ((astroid_nodes.Assign,), (_ASSIGNMENTS, _assign_targets)),
    ((astroid_nodes.AugAssign, astroid_nodes.NamedExpr), (_ASSIGNMENTS, _one)),
    ((astroid_nodes.AnnAssign,), (_ASSIGNMENTS, _has_value)),
    ((astroid_nodes.Call,), (_BRANCHES, _one)),
    ((astroid_nodes.Compare,), (_CONDITIONS, _comparison_operators)),
    ((astroid_nodes.BoolOp,), (_CONDITIONS, _boolean_operators)),
    (
        (astroid_nodes.If, astroid_nodes.IfExp, astroid_nodes.For, astroid_nodes.While),
        (_CONDITIONS, _one),
    ),
    ((astroid_nodes.Match,), (_CONDITIONS, _one)),
    ((astroid_nodes.Try, astroid_nodes.TryStar), (_CONDITIONS, _try_and_handlers)),
    ((astroid_nodes.MatchCase,), (_CONDITIONS, _case_and_guard)),
    ((astroid_nodes.Comprehension,), (_CONDITIONS, _comprehension_filters)),
)


def _contribution(node: astroid_nodes.NodeNG) -> _Contribution | None:
    """Componente ABC al que suma ``node`` y cuánto (None si no suma)."""
    return next(
        (contribution for types, contribution in _CONTRIBUTIONS if isinstance(node, types)),
        None,
    )


def _magnitude(assignments: float, branches: float, conditions: float) -> float:
    """Magnitud del vector ABC: ``sqrt(A² + B² + C²)`` redondeada a 2 decimales."""
    return round(math.sqrt(assignments**2 + branches**2 + conditions**2), 2)


def _abc_vector(func_node: astroid_nodes.NodeNG) -> dict[str, float]:
    """Cuenta asignaciones, ramas y condiciones del cuerpo de una función y su magnitud."""
    counts = dict.fromkeys((_ASSIGNMENTS, _BRANCHES, _CONDITIONS), 0)
    for node in walk_function_body(func_node):
        contribution = _contribution(node)
        if contribution is not None:
            component, weight = contribution
            counts[component] += weight(node)
    vector = {component: float(count) for component, count in counts.items()}
    return {**vector, "magnitude": _magnitude(*vector.values())}


# Resultado de una función sin nodo AST
_EMPTY_VECTOR: dict[str, float] = dict.fromkeys(
    (_ASSIGNMENTS, _BRANCHES, _CONDITIONS, "magnitude"), 0.0
)

# Resultado de una clase sin métodos
_EMPTY_CLASS: dict[str, float] = dict.fromkeys(
    ("average", "max", "total", "method_count", "high_abc_methods"), 0.0
)


class ABCMetric(BaseMetric):
    """Calcula la métrica ABC (Assignments, Branches, Conditions) de Fitzpatrick.

    ## ¿Qué es la métrica ABC?

    Propuesta por Jerry Fitzpatrick (1997), mide el tamaño de un fragmento de código
    como un vector de tres componentes, menos sensible al estilo que las líneas de
    código: cuántos datos mueve (A), cuánto delega en otras rutinas (B) y cuántas
    decisiones toma (C).

    ## ¿Cómo se calcula?

    ### A — Asignaciones (transferencias explícitas de datos a una variable):
    - `=` (una por destino: `a = b = 0` suma 2), `+=` y demás asignaciones aumentadas
    - `x: int = 0` (una anotación sin valor no suma) y el operador morsa `:=`

    ### B — Ramas (transferencias de control fuera del ámbito):
    - cada llamada a función o método y cada instanciación de clase

    ### C — Condiciones (pruebas lógicas):
    - cada operador de comparación (`a < b < c` suma 2)
    - `if` / `elif`, expresión condicional, `for` / `async for` / `while`
    - `try` y cada `except` / `except*`
    - `match`, cada `case` y cada guarda `if` de un `case`
    - cada operador `and` / `or` adicional y cada filtro `if` de una comprensión

    ### Magnitud:
    **|ABC| = √(A² + B² + C²)**, redondeada a 2 decimales.

    Las funciones y clases anidadas no se suman a la función contenedora; las lambdas
    en línea sí forman parte de su expresión.

    ## Interpretación de valores (magnitud):

    - **0-15**: **Baja** - función pequeña y fácil de seguir
    - **15-30**: **Moderada** - aceptable, vigilar su crecimiento
    - **30-60**: **Alta** - considerar dividir la función
    - **60+**: **Muy alta** - refactoring recomendado

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES Y MÉTODOS**: el vector completo y su magnitud.

    **✅ CLASES**: estadísticas de la magnitud de sus métodos (media, máximo, total,
    número de métodos y cuántos alcanzan el umbral ``medium``).

    ## Ejemplo de cálculo:

    ```python
    def ejemplo(items):
        total = 0                   # A +1
        for item in items:          # C +1
            if item.price > 10:     # C +1 (if) +1 (>)
                total += item.price # A +1
        return round(total, 2)      # B +1
    # A = 2, B = 1, C = 3 → |ABC| = √(4 + 1 + 9) = 3.74
    ```

    ## Referencias:
    - Fitzpatrick, J. (1997). "Applying the ABC Metric to C, C++, and Java"
    """

    NAME = "abc_metric"
    DESCRIPTION = (
        "Mide el tamaño de funciones y métodos como vector de asignaciones, ramas "
        "(llamadas) y condiciones, y su magnitud √(A² + B² + C²)."
    )
    DEFAULT_THRESHOLDS = {
        "low": 15.0,
        "medium": 30.0,
        "high": 60.0,
    }

    def calculate_function(self, function: Function) -> dict[str, float]:
        """Calcula el vector ABC y su magnitud para una función o método.

        Args:
            function: Función a analizar.

        Returns:
            dict[str, float]: ``assignments``, ``branches``, ``conditions`` y
            ``magnitude``; todo 0 si no hay nodo AST.
        """
        logger.debug(f"Calculando métrica ABC para función: {function.name}")
        if function.astroid_node is None:
            return dict(_EMPTY_VECTOR)
        return _abc_vector(function.astroid_node)

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula estadísticas de la magnitud ABC de los métodos de una clase.

        Args:
            cls: Clase a analizar.

        Returns:
            dict[str, float]: ``average``, ``max``, ``total``, ``method_count`` y
            ``high_abc_methods`` (métodos con magnitud ``>=`` umbral ``medium``).
        """
        logger.debug(f"Calculando métrica ABC para clase: {cls.name}")
        if not cls.methods:
            return dict(_EMPTY_CLASS)
        magnitudes = [self.calculate_function(method)["magnitude"] for method in cls.methods]
        total = sum(magnitudes)
        return {
            "average": total / len(magnitudes),
            "max": max(magnitudes),
            "total": total,
            "method_count": float(len(magnitudes)),
            "high_abc_methods": self.count_high_values(magnitudes),
        }

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        # Una función o método informa su magnitud; una clase, la de su peor método
        # (no el total, que crece con el número de métodos y no es comparable con los
        # umbrales).
        return aggregate_with_keys(result, ("magnitude", "max", "average"))
