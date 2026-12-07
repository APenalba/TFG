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


_ABSTRACT_DECORATORS = frozenset(
    {"abstractmethod", "abstractproperty", "abstractclassmethod", "abstractstaticmethod"}
)


def is_abstractmethod(function: Function) -> bool:
    """Indica si la función está decorada con ``@abstractmethod`` (o sus variantes de ``abc``).

    Args:
        function: Función o método a comprobar.

    Returns:
        bool: ``True`` si algún decorador es ``abstractmethod``, ``abstractproperty``,
        ``abstractclassmethod`` o ``abstractstaticmethod``.
    """
    for decorator in getattr(function, "decorators", None) or []:
        names = (decorator.name or "", decorator.qualified_name or "")
        if any(name.rsplit(".", 1)[-1] in _ABSTRACT_DECORATORS for name in names):
            return True
    return False


def is_stub_function(function: Function) -> bool:
    """Indica si el cuerpo de la función es solo una declaración, sin implementación.

    Un cuerpo es un stub si solo contiene docstring, ``...``, ``pass`` o
    ``raise NotImplementedError`` (con o sin argumentos). Sin nodo AST no se puede
    saber y se devuelve ``False``.

    Args:
        function: Función o método a comprobar.

    Returns:
        bool: ``True`` si el cuerpo no tiene ninguna otra sentencia.
    """
    node = getattr(function, "astroid_node", None)
    if not isinstance(node, (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)):
        return False
    return all(_is_stub_statement(statement) for statement in node.body)


def _is_stub_statement(statement: astroid_nodes.NodeNG) -> bool:
    """``pass``, ``...``, una cadena suelta (docstring) o ``raise NotImplementedError``."""
    if isinstance(statement, astroid_nodes.Pass):
        return True
    if isinstance(statement, astroid_nodes.Expr) and isinstance(
        statement.value, astroid_nodes.Const
    ):
        return statement.value.value is Ellipsis or isinstance(statement.value.value, str)
    if isinstance(statement, astroid_nodes.Raise):
        exc = statement.exc
        if isinstance(exc, astroid_nodes.Call):
            exc = exc.func
        return isinstance(exc, astroid_nodes.Name) and exc.name == "NotImplementedError"
    return False
