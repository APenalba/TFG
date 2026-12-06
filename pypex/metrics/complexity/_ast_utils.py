"""Utilidades de recorrido del AST de Astroid compartidas por las métricas de complejidad."""

from collections.abc import Iterator

from astroid import nodes as astroid_nodes

# Definiciones anidadas: los recorridos se detienen en ellas para no sumar su complejidad a la
# función contenedora. Las lambdas en línea no se detienen porque forman parte de la expresión
# que las contiene.
_NESTED_DEF_NODES = (
    astroid_nodes.FunctionDef,
    astroid_nodes.AsyncFunctionDef,
    astroid_nodes.ClassDef,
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
