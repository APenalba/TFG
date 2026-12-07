"""Módulo para calcular la métrica de complejidad de diseño McCabe iv(G)."""

from astroid import nodes

from pypex.metrics._ast_utils import _COMPREHENSION_NODES, _NESTED_DEF_NODES
from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import Class, Function, Module, Project
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

_TRY_NODES = (nodes.Try, nodes.TryStar)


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
    - Operadores booleanos (``and`` / ``or``): +(operandos - 1) si contienen llamadas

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

    def __init__(self):
        """Inicializa el calculador de complejidad de diseño."""
        super().__init__(
            name="design_complexity",
            description="Mide la complejidad de diseño McCabe iv(G), contando decisiones que gobiernan llamadas.",
        )

    def get_default_thresholds(self) -> dict[str, float]:
        """Obtiene los umbrales por defecto para design_complexity.

        iv(G) es la parte de v(G) que gobierna llamadas (1 <= iv(G) <= v(G)) y acota las
        pruebas de integración de la función (McCabe y Butler, 1989). Se usa la escala de
        McCabe para v(G), cuyo límite recomendado por función es 10 (McCabe y Watson,
        1996): una función es de complejidad alta cuando su integración, por sí sola,
        alcanza ese límite. Orquestar unas pocas llamadas con ``if``/``for`` (iv(G) de 5
        a 9) es normal y no se marca como problema.

        Con el umbral ``medium`` anterior (5) se marcaba en torno al 23 % de las funciones
        del propio PyPex; con 10, en torno al 6 %, y con 20 menos del 1 %. Como
        iv(G) <= v(G) y el umbral ``medium`` de ``cyclomatic_complexity`` es 20, la
        complejidad de diseño señala antes las funciones con mucha lógica de integración.

        Returns:
            Dict[str, float]: Umbrales por defecto {low, medium, high}.
        """
        return {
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

        decisions = 0
        stack = [root.body] if isinstance(root, nodes.Lambda) else list(root.body)
        while stack:
            node = stack.pop()
            if isinstance(node, _NESTED_DEF_NODES):
                continue
            decisions += self._decision_points(node)
            stack.extend(node.get_children())

        return float(1 + decisions)

    def _decision_points(self, node: nodes.NodeNG) -> int:
        """Puntos de decisión que aporta ``node`` y que contienen o gobiernan llamadas."""
        if isinstance(node, (nodes.If, nodes.IfExp, nodes.For, nodes.AsyncFor, nodes.While)):
            return 1 if self._contains_call(node) else 0

        if isinstance(node, _TRY_NODES):
            if any(self._contains_call(s) for s in (*node.body, *node.orelse)):
                return len(node.handlers)
            return sum(1 for handler in node.handlers if self._contains_call(handler))

        if isinstance(node, nodes.MatchCase):
            if not self._contains_call(node):
                return 0
            irrefutable = isinstance(node.pattern, nodes.MatchAs) and node.pattern.pattern is None
            return (0 if irrefutable else 1) + (1 if node.guard is not None else 0)

        if isinstance(node, _COMPREHENSION_NODES):
            if self._contains_call(node):
                return sum(len(g.ifs) for g in node.generators)
            return 0

        if isinstance(node, nodes.BoolOp):
            if len(node.values) > 1 and self._contains_call(node):
                return len(node.values) - 1
            return 0

        return 0

    def _contains_call(self, node: nodes.NodeNG) -> bool:
        """Indica si el subárbol contiene una llamada, sin entrar en funciones o clases anidadas."""
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, nodes.Call):
                return True
            if isinstance(current, _NESTED_DEF_NODES):
                continue
            stack.extend(current.get_children())
        return False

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

    def calculate_module(self, module: Module) -> None:
        """La complejidad de diseño no se calcula a nivel de módulo.

        Aunque el diseño puede ser relevante a nivel de módulo,
        la suma de llamadas individuales no es representativa
        de la calidad arquitectónica del módulo.

        Args:
            module: Módulo a analizar.

        Returns:
            None: Siempre None porque no aplica a módulos.
        """
        logger.debug(f"Complejidad de diseño no aplica a módulo: {module.name} - devolviendo None")
        return None

    def calculate_project(self, project: Project) -> None:
        """La complejidad de diseño no se calcula a nivel de proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            None: Siempre None porque no aplica a proyectos.
        """
        logger.debug(
            f"Complejidad de diseño no aplica a proyecto: {project.name} - devolviendo None"
        )
        return None
