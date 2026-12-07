"""Inspección sin estado de nodos Astroid usada por ``AstroidNodeVisitor``.

Cada función extrae datos de un nodo concreto (parámetros y cuerpo de una función, bases,
atributos y MRO de una clase, variables e imports de un módulo, líneas de código) sin
depender del estado del visitante.

Classes:
    CallResolver: Resuelve los destinos de las llamadas de un módulo
    FunctionBodyStats: Recuentos y nombres del cuerpo de una función
"""

import tokenize
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeAlias

import astroid
from astroid import nodes as astroid_nodes

from pypex.parser.code_entities import DecoratorEntity, Function, Import, Parameter
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

FunctionNode: TypeAlias = (
    astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef | astroid_nodes.Lambda
)

# Sentencias compuestas que NO abren un ámbito nuevo: las definiciones que contienen
# pertenecen al ámbito que las rodea (módulo o clase). With/For incluyen sus variantes async.
_BLOCK_STATEMENT_NODES: tuple[type[astroid_nodes.NodeNG], ...] = (
    astroid_nodes.If,
    astroid_nodes.Try,
    astroid_nodes.TryStar,
    astroid_nodes.ExceptHandler,
    astroid_nodes.With,
    astroid_nodes.For,
    astroid_nodes.While,
    astroid_nodes.Match,
    astroid_nodes.MatchCase,
)

# Nodos que abren un ámbito propio: lo que contienen no se atribuye a la función que los rodea.
_NESTED_SCOPE_NODES: tuple[type[astroid_nodes.NodeNG], ...] = (
    astroid_nodes.FunctionDef,
    astroid_nodes.AsyncFunctionDef,
    astroid_nodes.ClassDef,
    astroid_nodes.Lambda,
)

# Definiciones anidadas (funciones y clases): lo que contienen no es de la función que las rodea.
_NESTED_DEFINITION_NODES: tuple[type[astroid_nodes.NodeNG], ...] = (
    astroid_nodes.FunctionDef,
    astroid_nodes.AsyncFunctionDef,
    astroid_nodes.ClassDef,
)

# Nodos que no se recorren al construir el grafo de llamadas de una función: sus decoradores
# y las funciones/clases anidadas. Las lambdas sí se recorren (son expresiones de su cuerpo).
CALL_GRAPH_SKIP_NODES: tuple[type[astroid_nodes.NodeNG], ...] = (
    astroid_nodes.Decorators,
    *_NESTED_DEFINITION_NODES,
)

# Atributos de posición que no se heredan del nodo padre: su fin o columnas no son del hijo.
_NON_INHERITED_LINE_ATTRIBUTES = ("tolineno", "end_lineno", "end_col_offset", "col_offset")

# Decoradores que determinan el tipo de un método, en orden de prioridad.
_METHOD_KIND_DECORATORS = ("staticmethod", "classmethod", "property")

# Decoradores de ``abc`` que declaran un método abstracto.
_ABSTRACT_DECORATORS = (
    "abstractmethod",
    "abstractproperty",
    "abstractclassmethod",
    "abstractstaticmethod",
)


def iter_scope_statements(
    statements: Iterable[astroid_nodes.NodeNG],
) -> Iterator[astroid_nodes.NodeNG]:
    """Recorre las sentencias de un ámbito aplanando bloques if/try/with/for/while/match.

    Devuelve, en orden de código fuente, las sentencias que pertenecen al ámbito
    (módulo o cuerpo de clase) aunque estén dentro de bloques condicionales, p. ej.
    ``if TYPE_CHECKING:`` o ``try: import x / except ImportError: def ...``. No
    desciende en funciones, clases ni lambdas: lo anidado ahí sigue siendo de su padre.
    """
    for node in statements:
        if isinstance(node, _BLOCK_STATEMENT_NODES):
            yield from iter_scope_statements(
                child
                for child in node.get_children()
                if child.is_statement or isinstance(child, _BLOCK_STATEMENT_NODES)
            )
        else:
            yield node


def infer_first(node: astroid_nodes.NodeNG) -> Any | None:
    """Devuelve el primer valor inferido que no sea Uninferable, o None.

    ``infer()`` devuelve un generador, no una lista indexable.
    """
    for inferred in node.infer():
        if inferred is not astroid.Uninferable:
            return inferred
    return None


# --- Líneas de código ---------------------------------------------------------------------


def read_source_lines(path: Path) -> list[str]:
    """Líneas del archivo respetando su codificación declarada (PEP 263, ``tokenize.open``).

    Raises:
        OSError, SyntaxError, UnicodeError o LookupError si no se puede leer o decodificar.
    """
    with tokenize.open(path) as file:
        return file.readlines()


def docstring_line_count(docstring_node: astroid_nodes.Const | None, lines: range) -> int:
    """Líneas físicas que ocupa el docstring (con sus líneas en blanco internas).

    Se usa el rango de líneas del nodo; si no es válido, el número de líneas de su valor.
    """
    if docstring_node is None or not isinstance(docstring_node.value, str):
        return 0
    if lines and lines.start > 0:
        return len(lines)
    return len(docstring_node.value.splitlines())


def count_source_lines(lines: list[str], start_line: int, docstring_lines: range) -> dict[str, int]:
    """Clasifica ``lines`` en código, comentarios y líneas en blanco.

    Las líneas del docstring (también las que están en blanco) no cuentan como código,
    comentario ni línea en blanco: ya se cuentan en ``docstring_sloc``.

    Args:
        lines: Líneas de la entidad.
        start_line: Número de línea de la primera de ellas.
        docstring_lines: Líneas que ocupa el docstring.
    """
    counts = {"source_lines_of_code": 0, "comment_sloc": 0, "blank_lines_count": 0}
    for line_no, line in enumerate(lines, start_line):
        if line_no in docstring_lines:
            continue
        stripped = line.strip()
        if not stripped:
            key = "blank_lines_count"
        elif stripped.startswith("#"):
            key = "comment_sloc"
        else:
            key = "source_lines_of_code"
        counts[key] += 1
    return counts


def parent_line_number(node: Any, attribute: str) -> int | None:
    """Valor positivo de ``attribute`` en el padre de ``node``, o None.

    Solo se hereda la posición de inicio: el fin o las columnas del padre no son del nodo.
    """
    parent = getattr(node, "parent", None)
    if not parent or attribute in _NON_INHERITED_LINE_ATTRIBUTES:
        return None
    parent_val = getattr(parent, attribute, None)
    if isinstance(parent_val, int) and parent_val > 0:
        return parent_val
    return None


# --- Parámetros y firma -------------------------------------------------------------------


def _node_at(nodes: list[astroid_nodes.NodeNG | None], index: int) -> astroid_nodes.NodeNG | None:
    """Elemento ``index`` de ``nodes``, o None si no existe."""
    return nodes[index] if index < len(nodes) else None


def _source_text(node: astroid_nodes.NodeNG | None) -> str | None:
    """Código fuente del nodo, o None si no hay nodo."""
    if node is None:
        return None
    text: str = node.as_string()
    return text


def _parameter(
    name: str,
    annotation: astroid_nodes.NodeNG | None,
    default: astroid_nodes.NodeNG | None = None,
    **kind: bool,
) -> Parameter:
    return Parameter(
        name=name,
        annotation=_source_text(annotation),
        default_value=_source_text(default),
        **kind,
    )


def _positional_parameters(args_node: astroid_nodes.Arguments) -> Iterator[Parameter]:
    """Parámetros solo posicionales seguidos de los posicionales normales."""
    # Los valores por defecto se alinean por la derecha sobre posonlyargs + args juntos.
    positional = [*args_node.posonlyargs, *args_node.args]
    defaults = [None] * (len(positional) - len(args_node.defaults)) + list(args_node.defaults)
    num_posonly = len(args_node.posonlyargs)

    for index, arg in enumerate(positional):
        is_posonly = index < num_posonly
        annotation = (
            _node_at(args_node.posonlyargs_annotations, index)
            if is_posonly
            else _node_at(args_node.annotations, index - num_posonly)
        )
        yield _parameter(arg.name, annotation, defaults[index], is_positional_only=is_posonly)


def _keyword_only_parameters(args_node: astroid_nodes.Arguments) -> Iterator[Parameter]:
    for index, arg in enumerate(args_node.kwonlyargs):
        yield _parameter(
            arg.name,
            _node_at(args_node.kwonlyargs_annotations, index),
            args_node.kw_defaults[index],
            is_keyword_only=True,
        )


def extract_parameters(args_node: astroid_nodes.Arguments) -> list[Parameter]:
    """Parámetros de una función en el orden de su firma."""
    if not args_node:
        return []

    params = list(_positional_parameters(args_node))
    if args_node.vararg:
        annotation = getattr(args_node, "varargannotation", None)
        params.append(_parameter(args_node.vararg, annotation, is_variadic_positional=True))
    params.extend(_keyword_only_parameters(args_node))
    if args_node.kwarg:
        annotation = getattr(args_node, "kwargannotation", None)
        params.append(_parameter(args_node.kwarg, annotation, is_variadic_keyword=True))
    return params


def _returns_annotation(func_node: FunctionNode) -> str | None:
    """Anotación de retorno como texto, o None si no tiene (las lambdas nunca la tienen)."""
    returns = getattr(func_node, "returns", None)
    if not returns:
        return None
    annotation: str = returns.as_string()
    return annotation


def function_signature_fields(func_node: FunctionNode) -> dict[str, Any]:
    """Campos de ``Function`` que describen la firma y el tipo de la función."""
    is_lambda = isinstance(func_node, astroid_nodes.Lambda)
    return {
        "parameters": extract_parameters(func_node.args) if hasattr(func_node, "args") else [],
        "is_method": (not is_lambda) and func_node.is_method(),
        "is_async": isinstance(func_node, astroid_nodes.AsyncFunctionDef),
        "is_lambda": is_lambda,
        "returns": _returns_annotation(func_node),
    }


def docstring_text(docstring_node: astroid_nodes.Const | None) -> str | None:
    """Texto del docstring, o None si no hay nodo o su valor no es una cadena."""
    if docstring_node and isinstance(docstring_node.value, str):
        return docstring_node.value
    return None


# --- Cuerpo de funciones ------------------------------------------------------------------


def _argument_names(func_node: FunctionNode) -> set[str]:
    """Nombres de todos los parámetros de la función, incluidos ``*args`` y ``**kwargs``."""
    args = getattr(func_node, "args", None)
    if not args:
        return set()
    names = {arg.name for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    names.update(name for name in (args.vararg, args.kwarg) if name)
    return names


@dataclass
class FunctionBodyStats:
    """Recuentos y nombres extraídos del cuerpo de una función en un único recorrido.

    No se desciende en funciones, clases ni lambdas anidadas (With/For incluyen
    AsyncWith/AsyncFor; TryStar es ``try ... except*``).
    """

    yield_expressions_count: int = 0
    assert_statements_count: int = 0
    raise_statements_count: int = 0
    with_statements_count: int = 0
    return_points_count: int = 0
    try_blocks_count: int = 0
    finally_blocks_count: int = 0
    else_blocks_in_loops_count: int = 0
    exception_handlers_count: int = 0
    # Nombres asignados directamente en el ámbito de la función (no en comprensiones)
    assigned_names: set[str] = field(default_factory=set)
    declared_globals: set[str] = field(default_factory=set)
    declared_nonlocals: set[str] = field(default_factory=set)

    @classmethod
    def scan(cls, func_node: FunctionNode) -> "FunctionBodyStats":
        stats = cls()
        for sub_node in func_node.nodes_of_class(
            astroid_nodes.NodeNG, skip_klass=_NESTED_SCOPE_NODES
        ):
            stats._record(sub_node, func_node)
        return stats

    def function_fields(self, func_node: FunctionNode) -> dict[str, Any]:
        """Campos de ``Function`` derivados del cuerpo recorrido."""
        declared = self.declared_globals | self.declared_nonlocals
        return {
            # Un nombre declarado global/nonlocal no es una variable local de la función
            "local_variables": (_argument_names(func_node) | self.assigned_names) - declared,
            "is_generator": self.yield_expressions_count > 0,
            "yield_expressions_count": self.yield_expressions_count,
            "assert_statements_count": self.assert_statements_count,
            "raise_statements_count": self.raise_statements_count,
            "with_statements_count": self.with_statements_count,
            "return_points_count": self.return_points_count,
            "try_blocks_count": self.try_blocks_count,
            "finally_blocks_count": self.finally_blocks_count,
            "else_blocks_in_loops_count": self.else_blocks_in_loops_count,
            "exception_handlers_count": self.exception_handlers_count,
            # Toda variable declarada se considera accedida; modificada si además se asigna
            # directamente (no cubre global_obj.attr = 5 ni global_list[0] = 5)
            "global_variables_accessed": set(self.declared_globals),
            "global_variables_modified": self.assigned_names & self.declared_globals,
            "nonlocal_variables_accessed": set(self.declared_nonlocals),
            "nonlocal_variables_modified": self.assigned_names & self.declared_nonlocals,
        }

    def _record(self, node: astroid_nodes.NodeNG, func_node: astroid_nodes.NodeNG) -> None:
        if isinstance(node, (astroid_nodes.AssignName, astroid_nodes.Global)):
            self._record_name_binding(node, func_node)
        elif isinstance(node, astroid_nodes.Nonlocal):
            self.declared_nonlocals.update(node.names)
        elif isinstance(node, (astroid_nodes.Try, astroid_nodes.TryStar)):
            self._record_try(node)
        elif isinstance(node, (astroid_nodes.For, astroid_nodes.While)):
            self.else_blocks_in_loops_count += 1 if node.orelse else 0
        else:
            self._record_simple_node(node)

    def _record_name_binding(
        self,
        node: astroid_nodes.AssignName | astroid_nodes.Global,
        func_node: astroid_nodes.NodeNG,
    ) -> None:
        if isinstance(node, astroid_nodes.Global):
            self.declared_globals.update(node.names)
        elif node.scope() == func_node:
            self.assigned_names.add(node.name)

    def _record_try(self, node: astroid_nodes.Try | astroid_nodes.TryStar) -> None:
        self.try_blocks_count += 1
        self.finally_blocks_count += 1 if node.finalbody else 0
        self.exception_handlers_count += len(node.handlers)

    def _record_simple_node(self, node: astroid_nodes.NodeNG) -> None:
        """Nodos que solo incrementan un contador."""
        if isinstance(node, (astroid_nodes.Yield, astroid_nodes.YieldFrom)):
            self.yield_expressions_count += 1
        elif isinstance(node, astroid_nodes.Assert):
            self.assert_statements_count += 1
        elif isinstance(node, astroid_nodes.Raise):
            self.raise_statements_count += 1
        elif isinstance(node, astroid_nodes.With):
            self.with_statements_count += 1
        elif isinstance(node, astroid_nodes.Return):
            self.return_points_count += 1


# --- Resolución de llamadas ---------------------------------------------------------------


def _split_attribute_chain(
    func_expr: astroid_nodes.NodeNG,
) -> tuple[astroid_nodes.Name | None, list[str]]:
    """Separa ``a.b.c`` en el nombre raíz (``a``) y los atributos (``["b", "c"]``).

    El nombre raíz es None si la cadena no empieza por un nombre (p. ej. ``f().x``).
    """
    attrs: list[str] = []
    root = func_expr
    while isinstance(root, astroid_nodes.Attribute):
        attrs.insert(0, root.attrname)
        root = root.expr
    return (root if isinstance(root, astroid_nodes.Name) else None), attrs


def _name_bindings(name_node: astroid_nodes.Name) -> list[astroid_nodes.NodeNG]:
    """Sentencias que ligan el nombre en su ámbito (vacío si no pueden obtenerse)."""
    try:
        bindings: list[astroid_nodes.NodeNG] = name_node.lookup(name_node.name)[1]
    except (astroid.InferenceError, KeyError):
        return []
    return bindings


def _resolve_import_binding(
    binding: astroid_nodes.Import, name: str, attrs: list[str]
) -> str | None:
    """Nombre cualificado de ``name.attrs`` si ``name`` lo liga este ``import``."""
    for mod, alias in binding.names:
        if (alias or mod.split(".")[0]) == name:
            prefix = mod if alias else name
            return ".".join([prefix, *attrs])
    return None


def _resolve_import_from_binding(
    binding: astroid_nodes.ImportFrom, imported_module: str, name: str, attrs: list[str]
) -> str | None:
    """Nombre cualificado de ``name.attrs`` si ``name`` lo liga este ``from ... import``."""
    for imported_name, alias in binding.names:
        if (alias or imported_name) == name:
            target = [imported_module, imported_name, *attrs]
            return ".".join(part for part in target if part)
    return None


@dataclass(frozen=True)
class CallResolver:
    """Resuelve a nombres cualificados las llamadas hechas desde un módulo."""

    module_name: str
    is_package: bool

    @classmethod
    def for_module(
        cls, module_node: astroid_nodes.Module, file_path: Path | None
    ) -> "CallResolver":
        is_package = bool(module_node.package) or (
            file_path is not None and file_path.name == "__init__.py"
        )
        return cls(module_name=module_node.name, is_package=is_package)

    def add_call_targets(self, call_node: astroid_nodes.Call, callees: set[str]) -> None:
        """Añade a ``callees`` los nombres cualificados a los que puede resolverse la llamada.

        Usa la inferencia de astroid y, si no resuelve nada, el import que liga el nombre
        llamado. Si la inferencia falla, se recurre al import o al texto de la expresión.
        """
        try:
            resolved = False
            for inferred_called in call_node.func.infer():
                if inferred_called is not astroid.Uninferable and hasattr(inferred_called, "qname"):
                    callees.add(inferred_called.qname())
                    resolved = True
            if not resolved:
                imported_call = self._resolve_imported_call(call_node.func)
                if imported_call:
                    callees.add(imported_call)
        except astroid.InferenceError:
            func_str = call_node.func.as_string()
            fallback = self._resolve_imported_call(call_node.func) or func_str
            if fallback:
                callees.add(fallback)

    def _resolve_imported_call(self, func_expr: astroid_nodes.NodeNG) -> str | None:
        """Resolve a call through its import binding without requiring inference."""
        root, attrs = _split_attribute_chain(func_expr)
        if root is None:
            return None

        candidates = (
            self._resolve_binding(binding, root.name, attrs) for binding in _name_bindings(root)
        )
        return next((resolved for resolved in candidates if resolved is not None), None)

    def _resolve_binding(
        self, binding: astroid_nodes.NodeNG, name: str, attrs: list[str]
    ) -> str | None:
        """Nombre cualificado de ``name.attrs`` si ``binding`` es el import que liga ``name``."""
        if isinstance(binding, astroid_nodes.Import):
            return _resolve_import_binding(binding, name, attrs)
        if isinstance(binding, astroid_nodes.ImportFrom):
            return _resolve_import_from_binding(
                binding, self._absolute_import_module(binding), name, attrs
            )
        return None

    def _absolute_import_module(self, binding: astroid_nodes.ImportFrom) -> str:
        """Nombre absoluto del módulo de un ``from ... import`` (resuelve los relativos)."""
        level = binding.level or 0
        if level == 0:
            return binding.modname or ""
        package_parts = self.module_name.split(".")
        if not self.is_package:
            package_parts.pop()
        # Cada nivel adicional sube un paquete
        package_parts = package_parts[: max(0, len(package_parts) - (level - 1))]
        if binding.modname:
            package_parts.extend(binding.modname.split("."))
        return ".".join(package_parts)


# --- Decoradores --------------------------------------------------------------------------


def decorator_parts(
    expr_node: astroid_nodes.NodeNG,
) -> tuple[str, list[str], astroid_nodes.NodeNG]:
    """Nombre, argumentos y nodo a inferir de la expresión de un decorador.

    Los argumentos se devuelven como texto en el orden de la llamada: primero los
    posicionales (``*args`` incluido) y después los nombrados (``clave=valor`` y
    ``**kwargs``).
    """
    if isinstance(expr_node, astroid_nodes.Call):
        args = [arg_node.as_string() for arg_node in expr_node.args]
        args.extend(keyword.as_string() for keyword in expr_node.keywords or ())
        return expr_node.func.as_string(), args, expr_node.func
    return expr_node.as_string(), [], expr_node


def decorator_qname(
    node: astroid_nodes.NodeNG, decorator_name: str, file_path: Path | None
) -> str | None:
    """Nombre cualificado del objeto que decora, o None si no puede inferirse."""
    try:
        inferred_obj = infer_first(node)
        if inferred_obj is not None and hasattr(inferred_obj, "qname"):
            qname: str = inferred_obj.qname()
            return qname
    except astroid.InferenceError:
        logger.debug(
            f"InferenceError for decorator {decorator_name} in {file_path}, qname will be None."
        )
    except Exception as e:
        logger.debug(
            f"Exception during inference for decorator {decorator_name} in {file_path}: {e}, qname will be None."
        )
    return None


# --- Clases -------------------------------------------------------------------------------


def _inferred_type_name(value_node: astroid_nodes.NodeNG) -> str:
    """Tipo del valor inferido (o el tipo de nodo si no puede inferirse)."""
    try:
        inferred_value = infer_first(value_node)
        if inferred_value is None:
            return type(value_node).__name__
        pytype: str = getattr(inferred_value, "pytype", lambda: "Any")()
        return pytype
    except Exception:
        return "Any"


def _class_attribute_type(assign_node: astroid_nodes.AssignName) -> str:
    """Anotación del atributo o, si es una asignación simple, el tipo de su valor inferido."""
    parent_assign = assign_node.parent
    if isinstance(parent_assign, astroid_nodes.AnnAssign) and parent_assign.annotation:
        annotation_str: str = parent_assign.annotation.as_string()
        return annotation_str
    if isinstance(parent_assign, astroid_nodes.Assign):
        return _inferred_type_name(parent_assign.value)
    return "Any"


def _is_annotated_target(assign_node: astroid_nodes.AssignName) -> bool:
    """True si ``assign_node`` es el destino de una asignación anotada (``x: int = ...``)."""
    parent = assign_node.parent
    return isinstance(parent, astroid_nodes.AnnAssign) and parent.target is assign_node


@dataclass
class _TypedNames:
    """Tipos de los nombres asignados en un ámbito, sin perder las anotaciones.

    ``x: int = 1`` seguido de ``x = compute()`` conserva ``int``: la reasignación sin
    anotación no cambia el tipo declarado. Una anotación posterior sí lo sustituye.
    """

    types: dict[str, str] = field(default_factory=dict)
    annotated: set[str] = field(default_factory=set)

    def record(self, name: str, type_name: str, is_annotated: bool) -> None:
        """Registra ``type_name`` para ``name`` salvo que pise una anotación previa."""
        if name in self.annotated and not is_annotated:
            return
        self.types[name] = type_name
        if is_annotated:
            self.annotated.add(name)


def class_attributes(cls_node: astroid_nodes.ClassDef) -> dict[str, str]:
    """Atributos asignados directamente en el cuerpo de la clase y su tipo aparente.

    Una reasignación sin anotación no sustituye la anotación declarada antes.
    """
    attributes = _TypedNames()
    for assign_node in cls_node.nodes_of_class(astroid_nodes.AssignName):
        if assign_node.scope() == cls_node:
            attributes.record(
                assign_node.name,
                _class_attribute_type(assign_node),
                _is_annotated_target(assign_node),
            )
    return attributes.types


def _first_parameter_name(
    func_node: astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef,
) -> str | None:
    """Nombre del primer parámetro posicional (la instancia en un método normal)."""
    args = func_node.args
    if args and args.posonlyargs:
        name: str = args.posonlyargs[0].name
        return name
    if args and args.args:
        name = args.args[0].name
        return name
    return None


def _assigned_instance_attributes(
    method_node: astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef,
    instance_name: str,
) -> Iterator[str]:
    """Atributos asignados como ``<instance_name>.attr`` en el método.

    Cubre cualquier destino de asignación: ``self.a = ...``, anotaciones (``self.a: int``),
    desempaquetado (``self.a, self.b = ...``, también anidado o con ``*``), asignación
    aumentada (``self.a += 1``) y destinos de ``for``/``with``. No se desciende en
    funciones ni clases anidadas: su primer parámetro no es la instancia.
    """
    for target in method_node.nodes_of_class(
        astroid_nodes.AssignAttr, skip_klass=_NESTED_DEFINITION_NODES
    ):
        if isinstance(target.expr, astroid_nodes.Name) and target.expr.name == instance_name:
            yield target.attrname


def defined_instance_attributes(cls_node: astroid_nodes.ClassDef) -> set[str]:
    """Extrae los atributos definidos vía self.atributo en los métodos de la clase."""
    attrs: set[str] = set()
    for method_node in iter_scope_statements(cls_node.body):
        if not isinstance(
            method_node,
            (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef),
        ):
            continue
        # Los métodos estáticos y de clase no reciben la instancia como primer parámetro
        if getattr(method_node, "type", None) in ("staticmethod", "classmethod"):
            continue
        instance_name = _first_parameter_name(method_node)
        if instance_name:
            attrs.update(_assigned_instance_attributes(method_node, instance_name))
    return attrs


def _base_class_name(base_expr_node: astroid_nodes.NodeNG, inferred: Any) -> str:
    """Nombre de una base inferida; para las no inferibles, el nombre o texto de la expresión."""
    if inferred is not astroid.Uninferable and hasattr(inferred, "qname"):
        qname: str = inferred.qname()
        return qname
    if hasattr(base_expr_node, "name"):
        name: str = base_expr_node.name
        return name
    text: str = base_expr_node.as_string()
    return text


def base_class_qnames(cls_node: astroid_nodes.ClassDef) -> list[str]:
    """Nombres cualificados de las bases de la clase (texto de la expresión si no se infieren)."""
    qnames: list[str] = []
    for base_expr_node in cls_node.bases:
        try:
            for inf_base in base_expr_node.infer():
                qnames.append(_base_class_name(base_expr_node, inf_base))
        except astroid.InferenceError:
            qnames.append(base_expr_node.as_string())
    return qnames


def _mro_qnames(cls_node: astroid_nodes.ClassDef) -> list[str]:
    """Nombres cualificados del MRO de la clase (vacío si no puede calcularse)."""
    mro_qnames: list[str] = []
    try:
        for mro_cls in cls_node.mro():
            if hasattr(mro_cls, "qname"):
                mro_qnames.append(mro_cls.qname())
    except Exception as e:  # MROError u otros
        logger.debug(f"Could not compute MRO for {cls_node.name}: {e}")
    return mro_qnames


def _decorator_matches(decorator: DecoratorEntity, name: str, module: str = "builtins") -> bool:
    """True si el decorador es ``name`` del módulo ``module``.

    Coincide el nombre simple (``@property``), el nombre con el módulo (``@abc.abstractmethod``,
    útil si la inferencia falla) o el nombre cualificado inferido (``builtins.property``).
    No basta con que el nombre termine igual: ``functools.cached_property`` o
    ``custom_property`` no son ``property``.
    """
    full_name = f"{module}.{name}"
    return decorator.name in (name, full_name) or decorator.qualified_name == full_name


def _is_dataclass(decorators: list[DecoratorEntity]) -> bool:
    return any(_decorator_matches(dec, "dataclass", "dataclasses") for dec in decorators)


def _is_abstract_method(method: Function) -> bool:
    return any(
        _decorator_matches(dec, name, "abc")
        for dec in method.decorators
        for name in _ABSTRACT_DECORATORS
    )


def _is_abc_metaclass(expr_node: astroid_nodes.NodeNG) -> bool:
    """True si la expresión de la metaclase es ``ABCMeta`` (por nombre o inferida)."""
    if expr_node.as_string().rsplit(".", 1)[-1] == "ABCMeta":
        return True
    try:
        inferred = infer_first(expr_node)
    except astroid.InferenceError:
        return False
    return inferred is not None and getattr(inferred, "qname", lambda: "")() == "abc.ABCMeta"


def _has_abc_metaclass(cls_node: astroid_nodes.ClassDef) -> bool:
    """True si la clase declara ``metaclass=ABCMeta``.

    Se mira el argumento ``metaclass`` de ``keywords`` y, como astroid lo retira de ahí
    al construir el nodo, también la expresión que guarda aparte (``_metaclass``).
    """
    metaclass_exprs = [
        keyword.value
        for keyword in getattr(cls_node, "keywords", None) or ()
        if keyword.arg == "metaclass"
    ]
    declared = getattr(cls_node, "_metaclass", None)
    if isinstance(declared, astroid_nodes.NodeNG):
        metaclass_exprs.append(declared)
    return any(_is_abc_metaclass(expr) for expr in metaclass_exprs)


def _is_abstract_class(
    cls_node: astroid_nodes.ClassDef, base_qnames: list[str], abstract_methods: list[str]
) -> bool:
    """True si la clase tiene métodos abstractos, hereda de ``ABC`` o usa ``ABCMeta``."""
    abc_bases = ("abc.ABC", "ABC", "abc.ABCMeta", "ABCMeta")
    return (
        bool(abstract_methods)
        or any(base in abc_bases for base in base_qnames)
        or _has_abc_metaclass(cls_node)
    )


def _is_exception_class(mro_qnames: list[str], base_qnames: list[str]) -> bool:
    """True si la clase hereda de BaseException.

    Si el MRO no es calculable (p. ej. base no inferible) se usa el nombre de las bases.
    """
    if mro_qnames:
        return any(
            qname in ("builtins.BaseException", "builtins.Exception") for qname in mro_qnames[1:]
        )
    return any(base.endswith(("Exception", "BaseException")) for base in base_qnames)


def _method_kind(method: Function) -> str | None:
    """Tipo de método según el primer decorador reconocido (static, class o property).

    Solo cuentan los builtins: ``functools.cached_property`` no es una ``property``.
    """
    for dec in method.decorators:
        for kind in _METHOD_KIND_DECORATORS:
            if _decorator_matches(dec, kind):
                return kind
    return None


def _count_method_kinds(methods: list[Function]) -> dict[str, int]:
    """Cuenta los métodos estáticos, de clase, propiedades y dunder (``__x__``)."""
    counts = dict.fromkeys((*_METHOD_KIND_DECORATORS, "dunder"), 0)
    for method in methods:
        if method.name.startswith("__") and method.name.endswith("__"):
            counts["dunder"] += 1
        kind = _method_kind(method)
        if kind is not None:
            counts[kind] += 1
    return counts


def class_trait_fields(
    cls_node: astroid_nodes.ClassDef,
    methods: list[Function],
    base_qnames: list[str],
    decorators: list[DecoratorEntity],
) -> dict[str, Any]:
    """Campos de ``Class`` derivados de su jerarquía, decoradores y métodos."""
    mro_qnames = _mro_qnames(cls_node)
    abstract_methods = [m.name for m in methods if _is_abstract_method(m)]
    method_kinds = _count_method_kinds(methods)
    return {
        "is_abstract_class": _is_abstract_class(cls_node, base_qnames, abstract_methods),
        "abstract_methods_list": abstract_methods,
        "is_dataclass": _is_dataclass(decorators),
        "is_exception_class": _is_exception_class(mro_qnames, base_qnames),
        # El primer elemento del MRO es la propia clase
        "inheritance_depth": len(mro_qnames) - 1 if mro_qnames else 0,
        "mro_qnames": mro_qnames,
        "static_methods_count": method_kinds["staticmethod"],
        "class_methods_count": method_kinds["classmethod"],
        "property_methods_count": method_kinds["property"],
        "dunder_methods_count": method_kinds["dunder"],
    }


# --- Módulos ------------------------------------------------------------------------------


def _module_assignment(
    assign_node: astroid_nodes.AssignName | astroid_nodes.AnnAssign,
) -> tuple[str | None, str, astroid_nodes.NodeNG | None]:
    """Nombre asignado, anotación (``"Any"`` si no tiene) y valor asignado de una sentencia.

    El destino de un AnnAssign se registra desde el propio AnnAssign (con su anotación), así
    que su AssignName no devuelve nombre.
    """
    if isinstance(assign_node, astroid_nodes.AnnAssign):
        name = (
            assign_node.target.name
            if isinstance(assign_node.target, astroid_nodes.AssignName)
            else None
        )
        annotation = assign_node.annotation.as_string() if assign_node.annotation else "Any"
        # El valor puede ser None en declaraciones solo anotadas
        return name, annotation, assign_node.value or None
    parent = assign_node.parent
    if isinstance(parent, astroid_nodes.AnnAssign) and parent.target is assign_node:
        return None, "Any", None
    value_node = parent.value if isinstance(parent, astroid_nodes.Assign) else None
    return assign_node.name, "Any", value_node


def module_variables(
    module_node: astroid_nodes.Module,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Variables de nivel de módulo (nombre -> anotación) y las constantes literales."""
    module_vars = _TypedNames()
    module_consts: dict[str, Any] = {}
    for assign_node in module_node.nodes_of_class(
        (astroid_nodes.AssignName, astroid_nodes.AnnAssign)
    ):
        if assign_node.scope() != module_node:
            continue
        name, annotation, value_node = _module_assignment(assign_node)
        if not name:
            continue
        module_vars.record(name, annotation, isinstance(assign_node, astroid_nodes.AnnAssign))
        if value_node and isinstance(value_node, astroid_nodes.Const):
            module_consts[name] = value_node.value
    return module_vars.types, module_consts


def _is_conditional_import(imp_node: astroid_nodes.Import | astroid_nodes.ImportFrom) -> bool:
    """True si la importación está dentro de un if/try/match de su función, clase o módulo."""
    scope_nodes = (astroid_nodes.Module, astroid_nodes.FunctionDef, astroid_nodes.ClassDef)
    conditional_nodes = (
        astroid_nodes.If,
        astroid_nodes.Try,
        astroid_nodes.TryStar,
        astroid_nodes.Match,
        astroid_nodes.MatchCase,
    )
    parent = imp_node.parent
    while parent and not isinstance(parent, scope_nodes):
        if isinstance(parent, conditional_nodes):
            return True
        parent = parent.parent
    return False


def _import_from_names(
    imp_node: astroid_nodes.ImportFrom,
) -> tuple[list[str], dict[str, str], bool]:
    """Nombres efectivos, alias (original -> alias) y si es ``from m import *``."""
    names: list[str] = []
    aliases: dict[str, str] = {}
    for name, alias in imp_node.names:
        if name == "*":
            # El comodín va solo y no admite alias
            names.append("*")
            return names, aliases, True
        names.append(alias or name)
        if alias:
            aliases[name] = alias
    return names, aliases, False


def import_entities(
    imp_node: astroid_nodes.Import | astroid_nodes.ImportFrom, line: int
) -> Iterator[Import]:
    """Genera las entidades de una sentencia de importación.

    ``import os, sys`` importa varios módulos: se genera una entidad Import por módulo.
    ``from m import a, b`` genera una sola entidad con todos los nombres importados.
    """
    is_conditional = _is_conditional_import(imp_node)
    if isinstance(imp_node, astroid_nodes.Import):
        for name, alias in imp_node.names:
            yield Import(
                module=name,
                line=line,
                names=[alias or name],  # nombre efectivo (alias u original)
                is_from=False,
                level=0,
                is_wildcard_import=False,
                is_conditional=is_conditional,
                aliases={name: alias} if alias else {},
            )
    elif isinstance(imp_node, astroid_nodes.ImportFrom):
        names, aliases, is_wildcard = _import_from_names(imp_node)
        yield Import(
            module=imp_node.modname or "",
            line=line,
            names=names,
            is_from=True,
            level=imp_node.level or 0,
            is_wildcard_import=is_wildcard,
            is_conditional=is_conditional,
            aliases=aliases,
        )


def future_imports(module_node: astroid_nodes.Module) -> set[str]:
    """Nombres importados desde ``__future__`` en cualquier punto del módulo."""
    return {
        name
        for imp_from_node in module_node.nodes_of_class(astroid_nodes.ImportFrom)
        if imp_from_node.modname == "__future__"
        for name, _ in imp_from_node.names
    }


def _is_name(node: astroid_nodes.NodeNG, name: str) -> bool:
    return isinstance(node, astroid_nodes.Name) and node.name == name


def _is_constant(node: astroid_nodes.NodeNG, value: str) -> bool:
    return isinstance(node, astroid_nodes.Const) and node.value == value


def _is_main_guard(test: astroid_nodes.NodeNG) -> bool:
    """True si ``test`` es ``__name__ == "__main__"`` (en cualquiera de los dos órdenes)."""
    if not isinstance(test, astroid_nodes.Compare) or len(test.ops) != 1:
        return False
    operator, right = test.ops[0]
    sides = (test.left, right)
    return (
        operator == "=="
        and any(_is_name(side, "__name__") for side in sides)
        and any(_is_constant(side, "__main__") for side in sides)
    )


def has_main_block(module_node: astroid_nodes.Module) -> bool:
    """True si el módulo tiene un ``if __name__ == "__main__":`` fuera de funciones y clases."""
    return any(
        _is_main_guard(if_node.test)
        for if_node in module_node.nodes_of_class(astroid_nodes.If, skip_klass=_NESTED_SCOPE_NODES)
    )
