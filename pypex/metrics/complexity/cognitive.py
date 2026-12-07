"""Módulo para calcular la complejidad cognitiva."""

from collections.abc import Iterable
from itertools import pairwise

from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import (
    _NESTED_DEF_NODES,
    is_elif_branch,
    iter_function_body,
    walk_function_body,
)
from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import Class, Function
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def _method_receivers(func_node: astroid_nodes.FunctionDef) -> set[str]:
    """Nombres con los que un método se llama a sí mismo: su primer parámetro y su clase.

    ``@staticmethod`` no recibe instancia ni clase, así que solo cuenta el nombre de la
    clase (``Clase.metodo()``).
    """
    receivers = {func_node.parent.name}
    positional = [*func_node.args.posonlyargs, *(func_node.args.args or [])]
    if positional and func_node.type != "staticmethod":
        receivers.add(positional[0].name)
    return receivers


def _calls_itself(call: astroid_nodes.Call, func_node: astroid_nodes.FunctionDef) -> bool:
    """Indica si ``call`` es una llamada directa de la función ``func_node`` a sí misma.

    En una función, ``nombre()`` solo es recursiva si el nombre se resuelve a la propia
    definición (no a una variable o función local que la oculte). En un método,
    ``nombre()`` no lo es (el ámbito de clase no es visible): solo ``self.nombre()``,
    ``cls.nombre()`` o ``Clase.nombre()``.
    """
    if isinstance(func_node.parent, astroid_nodes.ClassDef):
        return _is_receiver_call(call.func, func_node)
    return _is_name_call(call.func, func_node)


def _is_receiver_call(callee: astroid_nodes.NodeNG, func_node: astroid_nodes.FunctionDef) -> bool:
    """``self.<nombre>``, ``cls.<nombre>`` o ``Clase.<nombre>`` del propio método."""
    match callee:
        case astroid_nodes.Attribute(expr=astroid_nodes.Name(name=receiver), attrname=attrname):
            return attrname == func_node.name and receiver in _method_receivers(func_node)
        case _:
            return False


def _is_name_call(callee: astroid_nodes.NodeNG, func_node: astroid_nodes.FunctionDef) -> bool:
    """``<nombre>`` que se resuelve a la propia definición de la función."""
    if not isinstance(callee, astroid_nodes.Name) or callee.name != func_node.name:
        return False
    _, definitions = callee.lookup(callee.name)
    return func_node in definitions


def _is_directly_recursive(func_node: astroid_nodes.NodeNG) -> bool:
    """Indica si una función o método se llama directamente a sí mismo en su cuerpo."""
    if not isinstance(func_node, astroid_nodes.FunctionDef):  # incluye AsyncFunctionDef
        return False
    return any(
        isinstance(node, astroid_nodes.Call) and _calls_itself(node, func_node)
        for node in walk_function_body(func_node)
    )


class CognitiveComplexity(BaseMetric):
    """Calcula la complejidad cognitiva de código Python.

    ## ¿Qué es la Complejidad Cognitiva?

    La complejidad cognitiva es una métrica de software desarrollada por SonarSource que mide
    qué tan difícil es entender el flujo de control de un código. A diferencia de la complejidad
    ciclomática, la complejidad cognitiva considera el anidamiento y la dificultad mental
    de seguir el flujo del código.

    ## ¿Cómo se calcula?

    Se sigue la especificación de SonarSource (Campbell, 2018) con tres tipos de incremento:

    ### Incremento estructural (+1 + nivel de anidamiento):
    - `if` (el primero de una cadena) y expresión condicional `a if c else b`
    - `for` / `async for` / `while`
    - cada `except` / `except*`
    - `match` (una sola vez; cada `case` suma +0)

    ### Incremento híbrido (+1 sin penalización de anidamiento):
    - cada `elif` y el `else` de un `if`
    - el `else` de `for` / `while` / `try`
    - cada guarda `if` de un `case` (`case x if cond:`)

    ### Incremento fundamental (+1):
    - cada secuencia de operadores booleanos iguales leída de izquierda a derecha:
      `a and b and c` → +1, `a and b or c` → +2, `a and (b or c) and d` → +3
    - la recursión directa: +1 (una sola vez) si la función se llama a sí misma por su
      nombre, o un método mediante `self.<nombre>()`, `cls.<nombre>()` o
      `Clase.<nombre>()`. La recursión indirecta (`a` → `b` → `a`) no se detecta.

    ### Estructuras que incrementan el anidamiento de su cuerpo:
    - `if` / `elif` / `else`, expresión condicional y lambdas en línea
    - `for` / `while` (y su `else`)
    - `except` y `else` de `try` (el cuerpo de `try` y `finally` no anidan)
    - cada `case` de un `match`

    Las condiciones de `if` / `elif` / expresión condicional, las guardas de `case` y las
    cabeceras de los bucles se evalúan al nivel de la estructura, no dentro de ella.
    Las funciones y clases anidadas no se suman a la función contenedora.

    ### Algoritmo paso a paso:
    1. Recorrer el cuerpo de la función empezando en nivel de anidamiento 0
    2. Para cada incremento estructural: sumar 1 + nivel_anidamiento
    3. Para cada incremento híbrido o fundamental: sumar 1
    4. Al entrar en el cuerpo de una estructura anidable: incrementar nivel_anidamiento
    5. Al salir de ella: decrementar nivel_anidamiento

    ## Interpretación de valores:

    - **0-5**: **Bajo** - Código muy fácil de entender
    - **6-10**: **Moderado** - Código fácil de entender
    - **11-15**: **Alto** - Código difícil de entender, considerar refactoring
    - **16-25**: **Muy alto** - Código muy difícil de entender, refactoring recomendado
    - **25+**: **Extremo** - Código extremadamente difícil, refactoring urgente

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES**: Aplicación principal y más valiosa
    - Mide la dificultad cognitiva de entender una función específica
    - Identifica funciones que necesitan simplificación
    - Mejor predictor de dificultad de mantenimiento que la complejidad ciclomática
    - Útil para establecer límites en revisiones de código

    **❓ CLASES**: Aplicación limitada, principalmente para decoradores
    - La definición de clase en sí no suele tener flujo de control
    - Principalmente útil para analizar decoradores complejos
    - Los métodos se analizan individualmente
    - En la mayoría de casos devuelve valores muy bajos o cero

    **❓ MÓDULOS**: Aplicación limitada, solo para código a nivel de módulo
    - Analiza únicamente el código ejecutable directo del módulo
    - No incluye funciones ni clases (se analizan por separado)
    - Útil para scripts con lógica a nivel de módulo
    - En muchos casos devuelve cero (módulos solo con definiciones)

    **❓ PROYECTOS**: Aplicación teórica, principalmente para análisis de dependencias
    - No es una aplicación estándar de complejidad cognitiva
    - Podría usarse para analizar patrones de dependencias complejas
    - Generalmente no se usa en la práctica
    - En la mayoría de casos devuelve valores muy bajos

    ## Diferencias con Complejidad Ciclomática:

    | Aspecto | Ciclomática | Cognitiva |
    |---------|-------------|-----------|
    | **Anidamiento** | No considera | Penaliza fuertemente |
    | **else/elif** | Solo cuenta elif | elif y else suman +1 sin anidamiento |
    | **Operadores booleanos** | Cuenta todos | Solo secuencias |
    | **switch/match** | Cuenta cases | Cuenta solo la estructura |
    | **Enfoque** | Caminos de ejecución | Dificultad mental |

    ## Ejemplo de cálculo:

    ```python
    def ejemplo_cognitiva(items):           # Base = 0
        total = 0
        if len(items) > 0:                  # +1 (estructural) + 0 (nivel 0) = 1
            for item in items:              # +1 (estructural) + 1 (nivel 1) = 2
                if item.is_valid():         # +1 (estructural) + 2 (nivel 2) = 3
                    if item.process():      # +1 (estructural) + 3 (nivel 3) = 4
                        total += item.value
                    else:                   # +1 (híbrido)
                        logger.warning("Failed")
                elif item.is_special():     # +1 (híbrido)
                    total += item.special_value
        return total
    # Complejidad cognitiva total = 1 + 2 + 3 + 4 + 1 + 1 = 12
    ```

    ## Beneficios de usar esta métrica:
    - Mejor correlación con la percepción humana de complejidad
    - Identifica código realmente difícil de entender
    - Enfoque en la legibilidad y mantenibilidad
    - Útil para establecer estándares de código
    - Complementa la complejidad ciclomática

    ## Referencias:
    - Campbell, G. A. (2018). "Cognitive Complexity: An Overview and Evaluation"
    - SonarSource White Paper on Cognitive Complexity
    - ISO/IEC 25023:2016 Systems and software engineering
    """

    NAME = "cognitive_complexity"
    DESCRIPTION = "Mide la dificultad de comprensión del código para los desarrolladores."
    # Basado en investigación de SonarSource y mejores prácticas:
    # - 0-15: Fácil de entender
    # - 16-25: Moderadamente complejo
    # - 26+: Difícil de entender, refactoring recomendado
    DEFAULT_THRESHOLDS = {
        "low": 15.0,  # 0-15: fácil de entender
        "medium": 25.0,  # 16-25: moderadamente complejo
        "high": 50.0,  # 26+: difícil de entender
    }

    def _calculate_cognitive_complexity_astroid(
        self, node: astroid_nodes.NodeNG, nesting_level: int = 0
    ) -> int:
        """Calcula la complejidad cognitiva de un nodo Astroid según SonarSource.

        Args:
            node: Nodo Astroid a analizar.
            nesting_level: Nivel de anidamiento actual.

        Returns:
            int: Complejidad cognitiva.
        """
        if isinstance(node, _NESTED_DEF_NODES):
            # Las definiciones anidadas no suman a la función contenedora
            return 0

        match node:
            case astroid_nodes.Lambda():
                # Una lambda en línea incrementa el anidamiento de su cuerpo
                return self._calculate_cognitive_complexity_astroid(node.body, nesting_level + 1)
            case astroid_nodes.If():
                return self._complexity_if(node, nesting_level)
            case astroid_nodes.IfExp():
                return self._complexity_if_exp(node, nesting_level)
            case astroid_nodes.For() | astroid_nodes.While():  # For incluye AsyncFor
                return self._complexity_loop(node, nesting_level)
            case astroid_nodes.Try() | astroid_nodes.TryStar():
                return self._complexity_try(node, nesting_level)
            case astroid_nodes.Match():
                return self._complexity_match(node, nesting_level)
            case astroid_nodes.BoolOp():
                return self._complexity_bool_op(node, nesting_level)
            case _:
                return self._sum_nodes(node.get_children(), nesting_level)

    def _sum_nodes(self, nodes: Iterable[astroid_nodes.NodeNG], nesting_level: int) -> int:
        """Suma la complejidad cognitiva de varios nodos al mismo nivel de anidamiento."""
        return sum(
            self._calculate_cognitive_complexity_astroid(child, nesting_level) for child in nodes
        )

    def _complexity_if(self, node: astroid_nodes.If, nesting_level: int) -> int:
        """Complejidad de una cadena if / elif / else.

        El ``if`` suma +1 más el anidamiento; cada ``elif`` y el ``else`` final suman +1
        sin penalización de anidamiento. Los cuerpos se recorren un nivel más adentro.
        """
        complexity = 1 + nesting_level
        current = node
        while True:
            complexity += self._calculate_cognitive_complexity_astroid(current.test, nesting_level)
            complexity += self._sum_nodes(current.body, nesting_level + 1)
            if is_elif_branch(current):
                current = current.orelse[0]
                complexity += 1  # elif: incremento híbrido
                continue
            if current.orelse:
                complexity += 1  # else: incremento híbrido
                complexity += self._sum_nodes(current.orelse, nesting_level + 1)
            return complexity

    def _complexity_if_exp(self, node: astroid_nodes.IfExp, nesting_level: int) -> int:
        """Expresión condicional: +1 (con anidamiento) y sus ramas un nivel más adentro.

        Como en ``_complexity_if``, la condición se evalúa al nivel de la propia
        expresión: solo sus ramas quedan anidadas.
        """
        test = self._calculate_cognitive_complexity_astroid(node.test, nesting_level)
        branches = self._sum_nodes([node.body, node.orelse], nesting_level + 1)
        return 1 + nesting_level + test + branches

    def _complexity_loop(
        self, node: astroid_nodes.For | astroid_nodes.While, nesting_level: int
    ) -> int:
        """Bucle ``for``/``while``: +1 (con anidamiento), su cabecera, cuerpo y ``else``."""
        header_nodes = (
            [node.target, node.iter] if isinstance(node, astroid_nodes.For) else [node.test]
        )
        header = self._sum_nodes(header_nodes, nesting_level)
        return 1 + nesting_level + header + self._complexity_loop_blocks(node, nesting_level)

    def _complexity_match(self, node: astroid_nodes.Match, nesting_level: int) -> int:
        """``match``: +1 (con anidamiento), el sujeto y la guarda y el cuerpo de cada ``case``.

        Cada guarda (``case x if cond``) es una condición más: suma +1 sin anidamiento
        (como un ``elif``) y su expresión se evalúa al nivel del ``match``, igual que la
        condición de un ``if``.
        """
        complexity = 1 + nesting_level
        complexity += self._calculate_cognitive_complexity_astroid(node.subject, nesting_level)
        for case in node.cases:
            if case.guard is not None:
                complexity += 1 + self._calculate_cognitive_complexity_astroid(
                    case.guard, nesting_level
                )
            complexity += self._sum_nodes(case.body, nesting_level + 1)
        return complexity

    def _complexity_loop_blocks(
        self,
        node: astroid_nodes.For | astroid_nodes.AsyncFor | astroid_nodes.While,
        nesting_level: int,
    ) -> int:
        """Cuerpo y ``else`` de un bucle; el ``else`` suma +1 sin anidamiento."""
        complexity = self._sum_nodes(node.body, nesting_level + 1)
        if node.orelse:
            complexity += 1 + self._sum_nodes(node.orelse, nesting_level + 1)
        return complexity

    def _complexity_try(
        self, node: astroid_nodes.Try | astroid_nodes.TryStar, nesting_level: int
    ) -> int:
        """Complejidad de try / except / else / finally.

        ``try`` y ``finally`` no suman ni anidan; cada ``except`` suma +1 más el anidamiento
        y anida su cuerpo; el ``else`` suma +1 sin anidamiento y anida su cuerpo.
        """
        complexity = self._sum_nodes(node.body, nesting_level)
        for handler in node.handlers:
            complexity += 1 + nesting_level
            if handler.type is not None:
                complexity += self._calculate_cognitive_complexity_astroid(
                    handler.type, nesting_level
                )
            complexity += self._sum_nodes(handler.body, nesting_level + 1)
        if node.orelse:
            complexity += 1 + self._sum_nodes(node.orelse, nesting_level + 1)
        complexity += self._sum_nodes(node.finalbody, nesting_level)
        return complexity

    def _complexity_bool_op(self, node: astroid_nodes.BoolOp, nesting_level: int) -> int:
        """Complejidad de una expresión booleana según SonarSource.

        Suma +1 por cada secuencia contigua de operadores iguales, leyendo los operadores
        de izquierda a derecha tras aplanar los ``BoolOp`` anidados (``a and b or c`` → +2).
        """
        operators: list[str] = []
        leaves: list[astroid_nodes.NodeNG] = []

        def flatten(bool_op: astroid_nodes.BoolOp) -> None:
            for index, value in enumerate(bool_op.values):
                if index:
                    operators.append(bool_op.op)
                if isinstance(value, astroid_nodes.BoolOp):
                    flatten(value)
                else:
                    leaves.append(value)

        flatten(node)
        sequences = 1 + sum(1 for left, right in pairwise(operators) if left != right)
        return sequences + self._sum_nodes(leaves, nesting_level)

    def calculate_function(self, function: Function) -> float:
        """Calcula la complejidad cognitiva de una función.

        Esta es la aplicación principal y más valiosa de la complejidad cognitiva.
        Mide qué tan difícil es mentalmente seguir el flujo de control de la función,
        considerando tanto las estructuras de control como su anidamiento.

        Args:
            function: Función a analizar.

        Returns:
            float: Complejidad cognitiva de la función.
        """
        logger.debug(f"Calculando complejidad cognitiva para función: {function.name}")

        # Calcular directamente desde el nodo AST si está disponible
        node = function.astroid_node
        if node is not None:
            complexity = self._sum_nodes(iter_function_body(node), 0)
            # Recursión directa: incremento fundamental (SonarSource)
            return float(complexity + _is_directly_recursive(node))

        # Fallback: función sin AST detectable
        logger.debug(f"No hay nodo AST disponible para {function.name}")
        return 0.0

    def calculate_class(self, cls: Class) -> dict[str, float] | None:
        """Calcula estadísticas de complejidad cognitiva para una clase.

        Analiza la complejidad cognitiva de los métodos de la clase para
        proporcionar estadísticas útiles, pero no suma total.

        Args:
            cls: Clase a analizar.

        Returns:
            Optional[Dict[str, float]]: Estadísticas de complejidad cognitiva de la clase,
                                      o None si no hay métodos.
        """
        logger.debug(f"Calculando estadísticas de complejidad cognitiva para clase: {cls.name}")

        if not cls.methods:
            logger.debug(f"Clase {cls.name} sin métodos - devolviendo None")
            return None

        method_complexities = []

        # Calcular complejidad para cada método
        for method in cls.methods:
            method_complexity = self.calculate_function(method)
            method_complexities.append(method_complexity)

        # Solo estadísticas útiles, NO suma total
        result = {
            "average": sum(method_complexities) / len(method_complexities),
            "max": max(method_complexities),
            "min": min(method_complexities),
            "method_count": float(len(cls.methods)),
            "high_complexity_methods": self.count_high_values(method_complexities),
        }

        return result
