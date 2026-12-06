"""Utilidades compartidas por las métricas: recorrido del AST de Astroid y entidades."""

from collections.abc import Iterator

from astroid import nodes as astroid_nodes

from pypex.parser.code_entities import Function

# Definiciones anidadas: los recorridos se detienen en ellas para no sumar su complejidad a la
# función contenedora. Las lambdas en línea no se detienen porque forman parte de la expresión
# que las contiene.
_NESTED_DEF_NODES = (
    astroid_nodes.FunctionDef,
    astroid_nodes.AsyncFunctionDef,
    astroid_nodes.ClassDef,
)

# Expresiones de comprensión (list, dict, set y generador)
_COMPREHENSION_NODES = (
    astroid_nodes.ListComp,
    astroid_nodes.DictComp,
    astroid_nodes.SetComp,
    astroid_nodes.GeneratorExp,
)


def iter_function_body(func_node: astroid_nodes.NodeNG) -> Iterator[astroid_nodes.NodeNG]:
    """Devuelve los nodos raíz del cuerpo de una función o lambda.

    El cuerpo de una ``Lambda`` es una única expresión, no una lista de sentencias,
    así que se comprueba antes que el atributo genérico ``body``.

    Args:
        func_node: Nodo ``FunctionDef``, ``AsyncFunctionDef`` o ``Lambda``.

    Yields:
        astroid_nodes.NodeNG: Sentencias del cuerpo (o la expresión de la lambda).
    """
    if isinstance(func_node, astroid_nodes.Lambda):
        yield func_node.body
    elif hasattr(func_node, "body"):
        yield from func_node.body


def is_elif_branch(if_node: astroid_nodes.If) -> bool:
    """Indica si el ``orelse`` de un ``if`` es un ``elif``.

    ``If.has_elif_block()`` de Astroid también devuelve ``True`` para un ``else:`` cuyo
    único contenido es un ``if``; se distinguen por la columna: el ``elif`` comparte la
    columna del ``if`` y el ``if`` dentro del ``else`` está indentado.

    Args:
        if_node: Nodo ``If`` a comprobar.

    Returns:
        bool: ``True`` si la rama alternativa es un ``elif``.
    """
    if len(if_node.orelse) != 1 or not isinstance(if_node.orelse[0], astroid_nodes.If):
        return False
    child = if_node.orelse[0]
    return (
        if_node.col_offset is None
        or child.col_offset is None
        or child.col_offset == if_node.col_offset
    )


def walk_function_body(func_node: astroid_nodes.NodeNG) -> Iterator[astroid_nodes.NodeNG]:
    """Recorre todos los nodos del cuerpo de una función sin entrar en definiciones anidadas.

    Args:
        func_node: Nodo ``FunctionDef``, ``AsyncFunctionDef`` o ``Lambda``.

    Yields:
        astroid_nodes.NodeNG: Cada nodo del cuerpo (orden no garantizado).
    """
    pending = list(iter_function_body(func_node))
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_DEF_NODES):
            continue
        yield node
        pending.extend(node.get_children())


def is_staticmethod(function: Function) -> bool:
    """Indica si la función es un ``@staticmethod`` (por decorador o por Astroid).

    Args:
        function: Función o método a comprobar.

    Returns:
        bool: ``True`` si no recibe instancia ni clase como primer argumento.
    """
    for decorator in getattr(function, "decorators", None) or []:
        if decorator.name == "staticmethod" or (decorator.qualified_name or "").endswith(
            ".staticmethod"
        ):
            return True
    node = getattr(function, "astroid_node", None)
    return node is not None and getattr(node, "type", None) == "staticmethod"
