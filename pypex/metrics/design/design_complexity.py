"""Módulo para calcular la métrica de complejidad de diseño McCabe iv(G)."""

from astroid import nodes

from pypex.metrics._ast_utils import (
    _COMPREHENSION_NODES,
    _NESTED_DEF_NODES,
    is_irrefutable_pattern,
)
from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import Class, Function
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

_TRY_NODES = (nodes.Try, nodes.TryStar)


def _call_containment(roots: list[nodes.NodeNG]) -> dict[int, bool]:
    """Indica, para cada nodo (por ``id``), si su subárbol contiene una llamada.

    Un único recorrido en postorden (O(N)): cada nodo combina el resultado de sus hijos.
    No se entra en funciones ni clases anidadas (tienen su propio iv(G)); las lambdas
    en línea sí se recorren porque son parte de la expresión.
    """
    contains: dict[int, bool] = {}
    pending: list[tuple[nodes.NodeNG, bool]] = [(root, False) for root in roots]
    while pending:
        node, children_done = pending.pop()
        if isinstance(node, _NESTED_DEF_NODES):
            contains[id(node)] = False
            continue
        children = list(node.get_children())
        if not children_done:
            pending.append((node, True))
            pending.extend((child, False) for child in children)
            continue
        contains[id(node)] = isinstance(node, nodes.Call) or any(
            contains.get(id(child), False) for child in children
        )
    return contains


def _governed_tests(node: nodes.NodeNG) -> list[nodes.NodeNG]:
    """Condiciones de ``node`` que deciden si se ejecuta el resto de la construcción.

    La condición de ``if``/``while``/expresión condicional, la guarda de un ``case`` y
    los filtros ``if`` de una comprensión.
    """
    match node:
        case nodes.If() | nodes.While() | nodes.IfExp():
            return [node.test]
        case nodes.MatchCase():
            return [node.guard] if node.guard is not None else []
        case nodes.Comprehension():
            return list(node.ifs)
        case _:
            return []


def _decision_owner(node: nodes.NodeNG) -> nodes.NodeNG:
    """Construcción cuyas llamadas gobiernan las condiciones de ``node``.

    Los filtros ``if`` cuelgan de cada ``for`` (``Comprehension``) de una comprensión,
    pero la decisión es de la comprensión entera.
    """
    return node.parent if isinstance(node, nodes.Comprehension) else node


def _branch_count(node: nodes.NodeNG) -> int:
    """Puntos de decisión estructurales de ``node`` (sin mirar si contiene llamadas).

    ``if``, expresión condicional y bucles aportan uno; un ``case`` refutable, uno más
    su guarda; una comprensión, uno por filtro ``if``; y una expresión booleana, uno por
    operador. Los ``try`` se tratan aparte porque dependen de dónde están las llamadas.
    """
    match node:
        case nodes.If() | nodes.IfExp() | nodes.For() | nodes.While():  # For incluye AsyncFor
            return 1
        case nodes.MatchCase():
            irrefutable = is_irrefutable_pattern(node.pattern)
            return (0 if irrefutable else 1) + (1 if node.guard is not None else 0)
        case nodes.BoolOp():
            return max(len(node.values) - 1, 0)
        case _ if isinstance(node, _COMPREHENSION_NODES):
            return sum(len(generator.ifs) for generator in node.generators)
        case _:
            return 0


class DesignComplexityMetric(BaseMetric):
    """Calcula la Complejidad de Diseño de McCabe, iv(G).

    ## ¿Qué es la Complejidad de Diseño?

    iv(G) (*design complexity*) es la complejidad ciclomática del **grafo de diseño
    reducido** de una función (McCabe y Butler, 1989). Mide cuánto de la lógica de
    control de una función es relevante para la integración con otras rutinas: solo se
    conservan las decisiones que contienen o gobiernan una llamada a otra función o
    método. Una función cuyos ``if``/bucles no llaman a nada tiene iv(G) = 1 aunque su
    complejidad ciclomática v(G) sea alta.

    ### Propiedades:
    - 1 <= iv(G) <= v(G)
    - iv(G) = 1: la función no tiene decisiones que gobiernen llamadas (se integra
      como una simple secuencia)
    - iv(G) = v(G): todas las decisiones contienen o gobiernan llamadas

    ## ¿Cómo se calcula?

    ### Fórmula:
    iv(G) = 1 + número de puntos de decisión que contienen o gobiernan una llamada

    ### Puntos de decisión considerados (como en la complejidad ciclomática):
    - ``if`` / ``elif`` / expresiones ``a if c else b`` / ``for`` / ``async for`` /
      ``while``: +1 si la construcción contiene alguna llamada (en su condición, cuerpo
      o ramas)
    - ``try``: +1 por cada ``except`` si el ``except`` o el cuerpo del ``try`` contienen
      llamadas
    - ``match``: +1 por cada ``case`` no irrefutable que contenga llamadas, y +1 más si
      tiene guarda (``if``) y contiene llamadas
    - Comprensiones y generadores: +1 por cada ``if`` del filtro si la comprensión
      contiene llamadas
    - Operadores booleanos (``and`` / ``or``): +(operandos - 1) si contienen llamadas o
      si forman la condición de una construcción que gobierna llamadas
      (``if a and b: guardar()`` suma 2: el ``if`` y el ``and``)

    Las funciones, lambdas y clases anidadas no se recorren: tienen su propio iv(G).

    ## Interpretación de valores:

    - **1-4**: Integración sencilla, poco control gobernando llamadas ✅
    - **5-9**: Integración moderada 🟨
    - **10-19**: Integración compleja, tantas rutas de integración como el límite de McCabe
      para v(G) 🟧
    - **20+**: Muy compleja, candidata a refactoring ❌

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES**: Aplicación directa
    - iv(G) es la cota del número de pruebas de integración necesarias
    - Distingue lógica de control "local" (no cuenta) de lógica que orquesta llamadas

    **✅ CLASES**: Estadísticas (media, máximo) de iv(G) de sus métodos

    **❌ MÓDULOS y PROYECTOS**: No aplica - devuelve None

    ## Ejemplo de cálculo:

    ```python
    def local(x):                 # v(G) = 3, iv(G) = 1
        if x > 0:                 # no hay llamadas: no cuenta
            return x
        return -x if x < -1 else 0

    def orquesta(items):          # v(G) = 3, iv(G) = 3
        for item in items:        # contiene una llamada: +1
            if item.ok():         # gobierna una llamada: +1
                save(item)
    ```

    ## Referencias:
    - McCabe, T. J., & Butler, C. W. (1989). "Design Complexity Measurement and Testing".
      Communications of the ACM, 32(12).
    - McCabe, T. J., & Watson, A. H. (1996). "Structured Testing: A Testing Methodology
      Using the Cyclomatic Complexity Metric". NIST SP 500-235.
    """

    NAME = "design_complexity"
    DESCRIPTION = (
        "Mide la complejidad de diseño McCabe iv(G), contando decisiones que gobiernan llamadas."
    )
    # iv(G) es la parte de v(G) que gobierna llamadas (1 <= iv(G) <= v(G)) y acota las
    # pruebas de integración de la función (McCabe y Butler, 1989). Se usa la escala de
    # McCabe para v(G), cuyo límite recomendado por función es 10 (McCabe y Watson,
    # 1996): una función es de complejidad alta cuando su integración, por sí sola,
    # alcanza ese límite. Orquestar unas pocas llamadas con ``if``/``for`` (iv(G) de 5
    # a 9) es normal y no se marca como problema.
    #
    # Con el umbral ``medium`` anterior (5) se marcaba en torno al 23 % de las funciones
    # del propio PyPex; con 10, en torno al 6 %, y con 20 menos del 1 %. Como
    # iv(G) <= v(G) y el umbral ``medium`` de ``cyclomatic_complexity`` es 20, la
    # complejidad de diseño señala antes las funciones con mucha lógica de integración.
    DEFAULT_THRESHOLDS = {
        "low": 5.0,  # < 5: integración sencilla
        "medium": 10.0,  # 5-9: moderada; 10+: alta (límite de McCabe para v(G))
        "high": 20.0,  # 10-19: alta; 20+: muy alta
    }

    def calculate_function(self, function: Function) -> float:
        """Calcula iv(G) de una función.

        Args:
            function: Función a analizar.

        Returns:
            float: iv(G) = 1 + decisiones que contienen o gobiernan llamadas. Devuelve 1.0
            si la función no tiene nodo AST.
        """
        logger.debug(f"Calculando complejidad de diseño para función: {function.name}")

        root = function.astroid_node
        if root is None:
            return 1.0

        roots = [root.body] if isinstance(root, nodes.Lambda) else list(root.body)
        # Un recorrido calcula qué subárboles llaman; otro, de arriba abajo, cuenta las
        # decisiones sabiendo si cada expresión es condición de una construcción que llama
        contains_call = _call_containment(roots)
        decisions = 0
        stack: list[tuple[nodes.NodeNG, bool]] = [(node, False) for node in roots]
        while stack:
            node, governed = stack.pop()
            if isinstance(node, _NESTED_DEF_NODES):
                continue
            decisions += self._decision_points(node, contains_call, governed)
            stack.extend(self._children_with_governance(node, contains_call, governed))

        return float(1 + decisions)

    @staticmethod
    def _children_with_governance(
        node: nodes.NodeNG, contains_call: dict[int, bool], governed: bool
    ) -> list[tuple[nodes.NodeNG, bool]]:
        """Hijos de ``node`` y si forman parte de una condición que gobierna llamadas.

        Una condición gobierna llamadas si su construcción las contiene; las subexpresiones
        de una condición gobernada (``not (a and b)``) también lo están.
        """
        owner_calls = contains_call.get(id(_decision_owner(node)), False)
        governing_ids = {id(test) for test in _governed_tests(node)} if owner_calls else set()
        return [
            (child, id(child) in governing_ids or (governed and not child.is_statement))
            for child in node.get_children()
        ]

    def _decision_points(
        self,
        node: nodes.NodeNG,
        contains_call: dict[int, bool] | None = None,
        governed: bool = False,
    ) -> int:
        """Puntos de decisión que aporta ``node`` y que contienen o gobiernan llamadas.

        Args:
            node: Nodo a evaluar.
            contains_call: Resultado de ``_call_containment`` (se calcula si falta).
            governed: Si ``node`` forma parte de la condición de una construcción que llama.
        """
        if contains_call is None:
            contains_call = _call_containment([node])
        if isinstance(node, _TRY_NODES):
            return self._try_decision_points(node, contains_call)
        branches = _branch_count(node)
        if not branches:
            return 0
        if contains_call.get(id(node), False):
            return branches
        # Un and/or sin llamadas cuenta si es la condición que decide una llamada
        return branches if governed and isinstance(node, nodes.BoolOp) else 0

    @staticmethod
    def _try_decision_points(
        node: nodes.Try | nodes.TryStar, contains_call: dict[int, bool]
    ) -> int:
        """Cada ``except`` cuenta si el bloque protegido (``try``/``else``) o él mismo llama."""
        protected_calls = any(
            contains_call.get(id(stmt), False) for stmt in (*node.body, *node.orelse)
        )
        return sum(
            1
            for handler in node.handlers
            if protected_calls or contains_call.get(id(handler), False)
        )

    def _contains_call(self, node: nodes.NodeNG) -> bool:
        """Indica si el subárbol contiene una llamada, sin entrar en funciones o clases anidadas."""
        return _call_containment([node]).get(id(node), False)

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula estadísticas de complejidad de diseño para una clase."""
        logger.debug(f"Calculando complejidad de diseño para clase: {cls.name}")

        if not cls.methods:
            return {
                "average": 0.0,
                "max": 0.0,
                "method_count": 0.0,
                "methods_with_calls": 0.0,
            }

        method_designs = []

        for method in cls.methods:
            method_design = self.calculate_function(method)
            method_designs.append(method_design)

        result = {
            "average": sum(method_designs) / len(method_designs),
            "max": max(method_designs),
            "method_count": float(len(cls.methods)),
            "methods_with_calls": len([d for d in method_designs if d > 1.0]),
        }

        return result
