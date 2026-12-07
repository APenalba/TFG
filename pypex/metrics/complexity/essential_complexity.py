"""Módulo para calcular la métrica de complejidad esencial."""

from astroid import nodes as astroid_nodes

from pypex.metrics._ast_utils import _NESTED_DEF_NODES, iter_function_body
from pypex.metrics.base import BaseMetric
from pypex.parser.code_entities import Class, Function
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


# Saltos que rompen la estructura del flujo de control. ``yield`` no está: suspende la
# función y la reanuda en el mismo punto, sin alterar la estructura del grafo.
_UNSTRUCTURED_JUMP_NODES = (astroid_nodes.Break, astroid_nodes.Continue, astroid_nodes.Raise)


def _tail_return_ids(stmts: list) -> set[int]:
    """Identificadores de los ``return`` en posición final de ``stmts``.

    Un ``return`` está en posición final si es la última sentencia del bloque o, si la
    última sentencia es una estructura con ramas, si está en posición final de alguna
    rama. Los bucles nunca son posición final. Se recorre solo la cola de cada bloque.
    """
    tail_ids: set[int] = set()
    pending = [stmts]
    while pending:
        block = pending.pop()
        if not block:
            continue
        last = block[-1]
        if isinstance(last, astroid_nodes.Return):
            tail_ids.add(id(last))
        pending.extend(_tail_blocks(last))
    return tail_ids


def _try_tail_blocks(stmt: astroid_nodes.Try | astroid_nodes.TryStar) -> list[list]:
    """Bloques de un ``try`` que terminan la sentencia.

    Con ``finally``, el último código que se ejecuta es siempre el del ``finally``: un
    ``return`` en otra rama lo salta y no es final. Sin ``finally``, terminan los
    ``except`` y el ``else``; el cuerpo del ``try`` solo si no hay ``else`` (un ``return``
    en el cuerpo salta el ``else``).
    """
    if stmt.finalbody:
        return [stmt.finalbody]
    handlers = [handler.body for handler in stmt.handlers]
    if stmt.orelse:
        return [*handlers, stmt.orelse]
    return [stmt.body, *handlers]


def _tail_blocks(stmt: astroid_nodes.NodeNG) -> list[list]:
    """Bloques de ``stmt`` cuya última sentencia puede ser la última que ejecuta ``stmt``.

    Son las ramas de ``if``, ``match`` y ``try`` y el cuerpo de ``with``; los bucles y las
    sentencias simples no tienen ninguno.
    """
    match stmt:
        case astroid_nodes.If():
            return [stmt.body, stmt.orelse]
        case astroid_nodes.Match():
            return [case.body for case in stmt.cases]
        case astroid_nodes.With():
            return [stmt.body]
        case astroid_nodes.Try() | astroid_nodes.TryStar():
            return _try_tail_blocks(stmt)
        case _:
            return []


class EssentialComplexityMetric(BaseMetric):
    """Calcula la complejidad esencial basada en elementos de flujo irreducibles.

    ## ¿Qué es la Complejidad Esencial?

    La complejidad esencial es una métrica desarrollada por Thomas McCabe que mide
    la complejidad mínima que no puede ser reducida mediante refactoring estructurado.
    Esta métrica identifica código que tiene estructuras de control irreducibles
    o "spaghetti code" que es inherentemente difícil de entender y mantener.

    ### Conceptos Fundamentales:

    **Complejidad Reducible**: Estructuras de control bien formadas
    - Secuencias lineales de código
    - Estructuras if-else balanceadas
    - Bucles con una sola entrada y salida
    - Bloques try-except bien estructurados

    **Complejidad Esencial**: Estructuras irreducibles
    - Múltiples puntos de salida (return, break, continue)
    - Manejo de excepciones con raise en lugares inesperados
    - Bucles con break/continue múltiples
    - Flujo de control excepcional no estructurado

    ## ¿Cómo se calcula?

    ### Algoritmo Base:
    1. **Recorrer el AST** de la función (sin entrar en funciones o clases anidadas)
    2. **Contar los saltos no estructurados** (ver abajo)
    3. **Sumar complejidad base** + saltos no estructurados
    4. **La fórmula**: Essential = 1 + saltos_no_estructurados

    ### Elementos que contribuyen:
    - **Return statements**: return fuera del final de función (un return en el
      ``try`` con ``else`` o ``finally`` tampoco es final: salta esos bloques)
    - **Break/Continue**: en bucles anidados
    - **Raise statements**: manejo de excepciones no estructurado

    ``yield`` y ``yield from`` no cuentan: suspenden la función y la reanudan en el mismo
    punto, sin saltar a otra parte del grafo de control.

    ## Interpretación de valores:

    - **1**: Código completamente estructurado, sin complejidad esencial
    - **2-3**: Complejidad esencial baja, pocas estructuras irreducibles
    - **4-6**: Complejidad esencial moderada, algunas mejoras posibles
    - **7+**: Complejidad esencial alta, refactoring urgente necesario

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES**: Aplicación principal y más valiosa
    - Identificar funciones con flujo de control desestructurado
    - Detectar "spaghetti code" que necesita refactoring
    - Evaluar la facilidad de testing y debugging
    - Priorizar esfuerzos de refactoring estructural

    **✅ CLASES**: Aplicación agregada útil
    - Identificar clases con métodos mal estructurados
    - Evaluar complejidad arquitectónica de la clase
    - Detectar patrones de diseño problemáticos

    **✅ MÓDULOS**: Aplicación para métricas generales
    - Evaluar calidad estructural del módulo
    - Identificar áreas que necesitan restructuración
    - Métricas de mantenibilidad

    ## Ejemplo de cálculo:

    ```python
    def ejemplo_estructurado(x):  # Essential = 1
        if x > 0:
            return x * 2
        else:
            return 0
    # Solo flujo estructurado

    def ejemplo_no_estructurado(x):  # Essential = 4
        for i in range(x):
            if i == 5:
                break        # +1 (exceptional flow)
            if i < 0:
                continue     # +1 (exceptional flow)
            if i == 10:
                raise ValueError("Error")  # +1 (exceptional flow)
        return x
    # 1 (base) + 3 (exceptional) = 4
    ```

    ## Beneficios de usar esta métrica:
    - **Detecta código spaghetti**: Identifica estructuras irreducibles
    - **Guía de refactoring**: Prioriza qué código restructurar
    - **Mejora testing**: Código estructurado es más fácil de testear
    - **Reduce bugs**: Código estructurado tiene menos defectos
    - **Facilita mantenimiento**: Estructuras claras son más mantenibles

    ## Referencias:
    - McCabe, T. J. (1976). "A Complexity Measure"
    - IEEE Standard 982.1-2005 for Software Engineering
    - Watson, A. H., & McCabe, T. J. (1996). "Structured Testing"
    """

    NAME = "essential_complexity"
    DESCRIPTION = "Mide la complejidad irreducible basada en elementos de flujo excepcional."
    # Basado en teoría de grafos de flujo de control.
    DEFAULT_THRESHOLDS = {
        "low": 2.0,  # 1: completamente estructurado (el mínimo)
        "medium": 4.0,  # 2-3: pocas salidas no estructuradas
        "high": 7.0,  # 4-6: moderada; 7+: alta
    }

    def calculate_function(self, function: Function) -> float:
        """Calcula la complejidad esencial de una función.

        Analiza el nodo AST para identificar elementos de flujo excepcional que
        contribuyen a la complejidad irreducible. Sin nodo AST, la función solo
        tiene la complejidad base (1).

        Args:
            function: Función a analizar.

        Returns:
            float: Complejidad esencial de la función.
        """
        logger.debug(f"Calculando complejidad esencial para función: {function.name}")
        if function.astroid_node is None:
            return 1.0
        return float(1 + self._calculate_exceptional_flow_from_ast(function.astroid_node))

    def _calculate_exceptional_flow_from_ast(self, func_node) -> int:
        """Calcula elementos de flujo excepcional directamente desde el AST.

        Las funciones y clases anidadas no se recorren ni suman a la función contenedora.

        Args:
            func_node: Nodo de función (o lambda) de Astroid.

        Returns:
            int: Número de elementos de flujo excepcional.
        """
        body = list(iter_function_body(func_node))
        # Los return finales se localizan una sola vez por función
        tail_returns = _tail_return_ids(body)
        exceptional_count = 0
        pending = list(body)
        while pending:
            node = pending.pop()
            if isinstance(node, _NESTED_DEF_NODES):
                continue
            if isinstance(node, _UNSTRUCTURED_JUMP_NODES):
                exceptional_count += 1
            elif isinstance(node, astroid_nodes.Return) and id(node) not in tail_returns:
                # Un return en posición final no rompe la estructura
                exceptional_count += 1
            pending.extend(node.get_children())

        return exceptional_count

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula estadísticas de complejidad esencial para una clase.

        Analiza cada método de la clase para proporcionar estadísticas útiles
        pero no suma total que no sería comparable con umbrales.

        Args:
            cls: Clase a analizar.

        Returns:
            Dict[str, float]: Estadísticas de complejidad esencial de la clase.
        """
        logger.debug(f"Calculando complejidad esencial para clase: {cls.name}")

        if not cls.methods:
            return {
                "average": 0.0,
                "max": 0.0,
                "min": 0.0,
                "method_count": 0.0,
                "high_essential_methods": 0.0,
            }

        method_essentials = [self.calculate_function(method) for method in cls.methods]
        return {
            "average": sum(method_essentials) / len(method_essentials),
            "max": max(method_essentials),
            "min": min(method_essentials),
            "method_count": float(len(cls.methods)),
            "high_essential_methods": self.count_high_values(method_essentials),
        }
