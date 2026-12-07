"""Visitante para AST estándar de Python con recolección de métricas básicas.

Este módulo implementa un visitante para recorrer el AST estándar de Python
y recolectar métricas básicas de código.

Classes:
    ASTNodeVisitor: Visitante principal para métricas básicas del AST

Note:
    Este visitante es una alternativa ligera cuando Astroid no está disponible
    o cuando se requiere análisis básico sin dependencias externas complejas.
"""

import ast
from typing import Any

from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def _target_names(target: ast.AST | None) -> list[str]:
    """Nombres que enlaza un destino de asignación (``x``, ``a, (b, *c)``...).

    Los destinos con atributo o subíndice (``self.x``, ``d[k]``) no definen variables.
    """
    if isinstance(target, ast.Starred):
        target = target.value
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for elt in target.elts for name in _target_names(elt)]
    return [target.id] if isinstance(target, ast.Name) else []


def _is_default_case(case: ast.match_case) -> bool:
    """True si ``case`` es el comodín ``case _:`` sin guarda (equivale a un ``else``)."""
    pattern = case.pattern
    return (
        case.guard is None
        and isinstance(pattern, ast.MatchAs)
        and pattern.pattern is None
        and pattern.name is None
    )


class ASTNodeVisitor(ast.NodeVisitor):
    """Visitante robusto para AST estándar de Python con recolección de métricas.

    Esta clase extiende ast.NodeVisitor para recorrer el AST estándar de Python
    y recolectar métricas básicas de código.

    Attributes:
        function_count: Número de funciones encontradas
        class_count: Número de clases encontradas
        import_count: Número de declaraciones de importación
        conditional_count: Número de estructuras condicionales (if, match)
        loop_count: Número de bucles (for, while)
        try_except_count: Número de bloques try-except (también ``except*``)
        complexity_nodes: Lista de nodos que aumentan complejidad
        call_graph: Grafo de llamadas entre funciones, por nombre cualificado
            (``Clase.metodo``, ``externa.interna``) para que dos métodos homónimos de
            clases distintas no se pisen
        variables: Conjunto de variables definidas
        current_function: Nombre cualificado de la función actual siendo visitada
    """

    def __init__(self):
        """Inicializa el visitante de nodos."""
        logger.debug("ASTNodeVisitor inicializado")
        self.function_count = 0
        self.class_count = 0
        self.import_count = 0
        self.conditional_count = 0
        self.loop_count = 0
        self.try_except_count = 0

        self.complexity_nodes: list[ast.AST] = []
        self.call_graph: dict[str, set[str]] = {}
        self.variables: set[str] = set()

        self.current_function: str | None = None
        # Clases y funciones que rodean al nodo actual, para cualificar los nombres
        self._scope: list[str] = []

    # --- Definiciones ---------------------------------------------------------------------

    def _qualified_name(self, name: str) -> str:
        """Nombre de ``name`` cualificado con las clases y funciones que lo rodean."""
        return ".".join([*self._scope, name])

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Registra la función y visita su cuerpo como función actual."""
        self.function_count += 1
        qualified_name = self._qualified_name(node.name)
        # setdefault: una redefinición (p. ej. ``@x.setter``) acumula sus llamadas
        self.call_graph.setdefault(qualified_name, set())

        old_function = self.current_function
        self.current_function = qualified_name
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()
        self.current_function = old_function

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Visita una definición de función."""
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Visita una definición de función asíncrona."""
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Visita una definición de clase."""
        self.class_count += 1
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_Import(self, node: ast.Import) -> None:
        """Visita una declaración de importación."""
        self.import_count += len(node.names)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Visita una declaración de importación desde."""
        self.import_count += len(node.names)
        self.generic_visit(node)

    # --- Control de flujo -----------------------------------------------------------------

    def visit_If(self, node: ast.If) -> None:
        """Visita una declaración if."""
        self.conditional_count += 1
        self.complexity_nodes.append(node)
        self.generic_visit(node)

    def visit_Match(self, node: ast.Match) -> None:
        """Visita una sentencia ``match``: cuenta como una estructura condicional."""
        self.conditional_count += 1
        self.generic_visit(node)

    def visit_match_case(self, node: ast.match_case) -> None:
        """Cada ``case`` es una rama, salvo el comodín ``case _:`` (como un ``else``)."""
        if not _is_default_case(node):
            self.complexity_nodes.append(node)
        self.generic_visit(node)

    def _visit_loop(self, node: ast.For | ast.AsyncFor | ast.While) -> None:
        """Registra un bucle y, en ``for``, las variables que enlaza su destino."""
        self.loop_count += 1
        self.complexity_nodes.append(node)
        if isinstance(node, (ast.For, ast.AsyncFor)):
            self.variables.update(_target_names(node.target))
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        """Visita una declaración for."""
        self._visit_loop(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        """Visita una declaración for asíncrona."""
        self._visit_loop(node)

    def visit_While(self, node: ast.While) -> None:
        """Visita una declaración while."""
        self._visit_loop(node)

    def _visit_try(self, node: ast.Try | ast.TryStar) -> None:
        """Registra un bloque try (con ``except`` o ``except*``)."""
        self.try_except_count += 1
        self.complexity_nodes.append(node)
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        """Visita una declaración try-except."""
        self._visit_try(node)

    def visit_TryStar(self, node: ast.TryStar) -> None:
        """Visita una declaración ``try ... except*`` (grupos de excepciones)."""
        self._visit_try(node)

    # --- Llamadas y variables -------------------------------------------------------------

    def visit_Call(self, node: ast.Call) -> None:
        """Visita una llamada a función."""
        if self.current_function and self.current_function in self.call_graph:
            called_func_name: str | None = None
            if isinstance(node.func, ast.Name):
                called_func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                called_func_name = node.func.attr

            if called_func_name:
                self.call_graph[self.current_function].add(called_func_name)

        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        """Visita una asignación."""
        for target in node.targets:
            self.variables.update(_target_names(target))
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """Visita una asignación anotada."""
        self.variables.update(_target_names(node.target))
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        """Visita una expresión de asignación (``:=``)."""
        self.variables.update(_target_names(node.target))
        self.generic_visit(node)

    def _visit_with(self, node: ast.With | ast.AsyncWith) -> None:
        """Registra las variables enlazadas con ``as`` en un bloque with."""
        for item in node.items:
            self.variables.update(_target_names(item.optional_vars))
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        """Visita un bloque with."""
        self._visit_with(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        """Visita un bloque with asíncrono."""
        self._visit_with(node)

    def _add_capture(self, name: str | None) -> None:
        """Registra la variable capturada por un patrón de ``case`` (si la hay)."""
        if name:
            self.variables.add(name)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        """Visita un patrón de captura (``case x``, ``case [_, *_] as x``)."""
        self._add_capture(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        """Visita un patrón ``*resto`` dentro de una secuencia."""
        self._add_capture(node.name)
        self.generic_visit(node)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        """Visita un patrón de mapeo (``case {"k": v, **resto}``)."""
        self._add_capture(node.rest)
        self.generic_visit(node)

    def get_metrics(self) -> dict[str, Any]:
        """Obtiene las métricas básicas recolectadas."""
        return {
            "function_count": self.function_count,
            "class_count": self.class_count,
            "import_count": self.import_count,
            "conditional_count": self.conditional_count,
            "loop_count": self.loop_count,
            "try_except_count": self.try_except_count,
            "complexity_node_count": len(self.complexity_nodes),
            "unique_variables_defined": len(self.variables),
            "call_graph": self.call_graph,
        }
