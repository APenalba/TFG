"""Visitante avanzado para Astroid con análisis detallado de código Python.

Este módulo implementa un visitante especializado para recorrer el AST de Astroid
y extraer información detallada de código Python.

Classes:
    AstroidNodeVisitor: Visitante principal para análisis avanzado con Astroid

Functions:
    _iter_scope_statements: Recorre las sentencias de un ámbito aplanando bloques condicionales

El resto de funciones privadas del módulo extraen datos de un nodo concreto (bases y MRO de
una clase, variables e imports de un módulo, resolución de imports) sin estado del visitante.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import astroid
from astroid import nodes as astroid_nodes

from pypex.parser.code_entities import (
    Class,
    DecoratorEntity,
    Function,
    Import,
    Module,
    Parameter,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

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
_CALL_GRAPH_SKIP_NODES: tuple[type[astroid_nodes.NodeNG], ...] = (
    astroid_nodes.Decorators,
    *_NESTED_DEFINITION_NODES,
)

# Atributos de posición que no se heredan del nodo padre: su fin o columnas no son del hijo.
_NON_INHERITED_LINE_ATTRIBUTES = ("tolineno", "end_lineno", "end_col_offset", "col_offset")

# Decoradores que determinan el tipo de un método, en orden de prioridad.
_METHOD_KIND_DECORATORS = ("staticmethod", "classmethod", "property")


def _iter_scope_statements(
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
            yield from _iter_scope_statements(
                child
                for child in node.get_children()
                if child.is_statement or isinstance(child, _BLOCK_STATEMENT_NODES)
            )
        else:
            yield node


class AstroidNodeVisitor:
    """Visitante especializado para análisis avanzado de código Python con Astroid.

    Esta clase proporciona análisis detallado de código Python utilizando Astroid
    para extraer información completa de entidades, métricas de complejidad,
    relaciones entre clases y métodos, y análisis de flujo de control.

    Attributes:
        module_node: Nodo raíz del módulo Astroid
        file_path: Ruta al archivo siendo analizado
        source_lines_cache: Cache de líneas de código fuente
        all_functions_in_module: Lista de todas las funciones encontradas
        all_classes_in_module: Lista de todas las clases encontradas
        all_imports_in_module: Lista de todas las importaciones encontradas
        module_call_graph: Grafo de llamadas a nivel de módulo
    """

    def __init__(
        self,
        module_node: astroid_nodes.Module,
        file_path_str: str,
        source_lines: list[str] | None = None,
    ):
        logger.debug(f"AstroidNodeVisitor inicializado para {file_path_str}")
        self.module_node: astroid_nodes.Module = module_node
        self.file_path: Path | None = Path(file_path_str) if file_path_str else None
        self.source_lines_cache: list[str] | None = source_lines

        if self.source_lines_cache is None and self.file_path and self.file_path.exists():
            try:
                with open(self.file_path, encoding="utf-8") as f:
                    self.source_lines_cache = f.readlines()
                logger.debug(
                    f"Cache de líneas de código creado: {len(self.source_lines_cache)} líneas"
                )
            except Exception as e:
                logger.error(f"Failed to cache source lines for {self.file_path}: {e}")
                self.source_lines_cache = None

        self.all_functions_in_module: list[
            astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef | astroid_nodes.Lambda
        ] = []
        self.all_classes_in_module: list[astroid_nodes.ClassDef] = []
        self.all_imports_in_module: list[astroid_nodes.Import | astroid_nodes.ImportFrom] = []
        self.module_call_graph: dict[str, set[str]] = {}

    def _read_lines_from_cache(self, start_line: int, end_line: int) -> list[str]:
        if not self.source_lines_cache:
            return []
        s_idx = max(0, start_line - 1)
        e_idx = min(len(self.source_lines_cache), end_line)
        if s_idx >= e_idx:
            return []
        return self.source_lines_cache[s_idx:e_idx]

    def analyze(self) -> Module:
        """Analiza el módulo Astroid y crea la entidad Module completa."""
        logger.debug("Iniciando análisis completo del módulo con Astroid")

        self.all_functions_in_module = list(
            self.module_node.nodes_of_class(
                (
                    astroid_nodes.FunctionDef,
                    astroid_nodes.AsyncFunctionDef,
                    astroid_nodes.Lambda,
                )
            )
        )
        logger.debug(f"Encontradas {len(self.all_functions_in_module)} funciones en el módulo")

        self.all_classes_in_module = list(self.module_node.nodes_of_class(astroid_nodes.ClassDef))
        logger.debug(f"Encontradas {len(self.all_classes_in_module)} clases en el módulo")

        self.all_imports_in_module = list(
            self.module_node.nodes_of_class((astroid_nodes.Import, astroid_nodes.ImportFrom))
        )
        logger.debug(f"Encontradas {len(self.all_imports_in_module)} declaraciones de importación")

        logger.debug("Construyendo grafo de llamadas del módulo")
        self._build_module_call_graph()

        logger.debug("Creando entidad Module final")
        module_entity = self._create_module_entity()
        logger.debug(
            f"Análisis Astroid completado: {len(module_entity.functions)} funciones, {len(module_entity.classes)} clases"
        )

        return module_entity

    def _build_module_call_graph(self) -> None:
        for func_node in self.module_node.nodes_of_class(
            (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)
        ):
            q_name = func_node.qname()
            callees = self.module_call_graph.setdefault(q_name, set())
            for call_node in func_node.nodes_of_class(
                astroid_nodes.Call, skip_klass=_CALL_GRAPH_SKIP_NODES
            ):
                try:
                    self._add_call_targets(call_node, callees)
                except Exception as e:
                    logger.debug(
                        f"Could not process call in {q_name}: {call_node.func.as_string()} due to {e}"
                    )

    def _add_call_targets(self, call_node: astroid_nodes.Call, callees: set[str]) -> None:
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

        try:
            bindings = root.lookup(root.name)[1]
        except (astroid.InferenceError, KeyError):
            return None

        for binding in bindings:
            if isinstance(binding, astroid_nodes.Import):
                resolved = _resolve_import_binding(binding, root.name, attrs)
            elif isinstance(binding, astroid_nodes.ImportFrom):
                resolved = _resolve_import_from_binding(
                    binding, self._absolute_import_module(binding), root.name, attrs
                )
            else:
                continue
            if resolved is not None:
                return resolved
        return None

    def _absolute_import_module(self, binding: astroid_nodes.ImportFrom) -> str:
        """Nombre absoluto del módulo de un ``from ... import`` (resuelve los relativos)."""
        level = binding.level or 0
        if level == 0:
            return binding.modname or ""
        package_parts = self.module_node.name.split(".")
        is_pkg = bool(self.module_node.package) or (
            self.file_path is not None and self.file_path.name == "__init__.py"
        )
        if not is_pkg and package_parts:
            package_parts.pop()
        # Cada nivel adicional sube un paquete
        package_parts = package_parts[: max(0, len(package_parts) - (level - 1))]
        if binding.modname:
            package_parts.extend(binding.modname.split("."))
        return ".".join(package_parts)

    @staticmethod
    def _annotation_at(annotations: list[astroid_nodes.NodeNG | None], index: int) -> str | None:
        """Devuelve la anotación en ``index`` como texto, o None si no existe."""
        if index < len(annotations):
            annotation_node = annotations[index]
            if annotation_node is not None:
                annotation_str: str = annotation_node.as_string()
                return annotation_str
        return None

    def _extract_parameters(self, args_node: astroid_nodes.Arguments) -> list[Parameter]:
        params: list[Parameter] = []
        if not args_node:
            return params

        # Los valores por defecto se alinean por la derecha sobre posonlyargs + args juntos.
        all_positional = list(args_node.posonlyargs) + list(args_node.args)
        defaults_offset = len(all_positional) - len(args_node.defaults)
        num_posonly = len(args_node.posonlyargs)

        for i, arg in enumerate(args_node.posonlyargs):
            default_val_str = None
            if i >= defaults_offset:
                default_val_str = args_node.defaults[i - defaults_offset].as_string()
            params.append(
                Parameter(
                    name=arg.name,
                    annotation=self._annotation_at(args_node.posonlyargs_annotations, i),
                    default_value=default_val_str,
                    is_positional_only=True,
                )
            )

        for i, arg in enumerate(args_node.args):
            default_val_str = None
            positional_idx = num_posonly + i
            if positional_idx >= defaults_offset:
                default_val_str = args_node.defaults[positional_idx - defaults_offset].as_string()
            annotation_str = self._annotation_at(args_node.annotations, i)
            params.append(
                Parameter(
                    name=arg.name,
                    annotation=annotation_str,
                    default_value=default_val_str,
                )
            )

        if args_node.vararg:
            vararg_annotation_node = getattr(args_node, "varargannotation", None)
            vararg_annotation = (
                vararg_annotation_node.as_string() if vararg_annotation_node else None
            )
            params.append(
                Parameter(
                    name=args_node.vararg,
                    annotation=vararg_annotation,
                    is_variadic_positional=True,
                )
            )

        for i, arg in enumerate(args_node.kwonlyargs):
            default_val_str = None
            if args_node.kw_defaults[i] is not None:
                default_val_str = args_node.kw_defaults[i].as_string()
            annotation_str = self._annotation_at(args_node.kwonlyargs_annotations, i)
            params.append(
                Parameter(
                    name=arg.name,
                    annotation=annotation_str,
                    default_value=default_val_str,
                    is_keyword_only=True,
                )
            )

        if args_node.kwarg:
            kwarg_annotation_node = getattr(args_node, "kwargannotation", None)
            kwarg_annotation = kwarg_annotation_node.as_string() if kwarg_annotation_node else None
            params.append(
                Parameter(
                    name=args_node.kwarg,
                    annotation=kwarg_annotation,
                    is_variadic_keyword=True,
                )
            )
        return params

    def _get_line_number(
        self,
        node: astroid_nodes.NodeNG | None,
        attribute: str = "lineno",
        default: int = 0,
    ) -> int:
        if node is None:
            return default
        val = getattr(node, attribute, None)
        if isinstance(val, int) and val >= 0:
            return val if val > 0 else (1 if attribute in ("lineno", "fromlineno") else 0)

        if isinstance(node, astroid_nodes.Module) and attribute == "tolineno" and val is None:
            return len(self.source_lines_cache) if self.source_lines_cache else default

        inherited = _parent_line_number(node, attribute)
        return default if inherited is None else inherited

    def _analyze_code_block_lines(
        self,
        entity_node: astroid_nodes.NodeNG,
        entity_docstring_node: astroid_nodes.Const | None,
    ) -> dict[str, int]:
        counts = {
            "source_lines_of_code": 0,
            "docstring_sloc": 0,
            "comment_sloc": 0,
            "blank_lines_count": 0,
        }

        start_line = self._get_line_number(entity_node, "fromlineno", 1)

        docstring_actual_sloc = 0
        doc_start_src_line, doc_end_src_line = -1, -1

        if entity_docstring_node and isinstance(entity_docstring_node.value, str):
            docstring_content = entity_docstring_node.value
            docstring_actual_sloc = len(docstring_content.splitlines())
            counts["docstring_sloc"] = docstring_actual_sloc
            doc_start_src_line = self._get_line_number(entity_docstring_node, "lineno", -1)
            doc_end_src_line = self._get_line_number(entity_docstring_node, "end_lineno", -1)

        entity_lines: list[str] = []
        node_source_attr = getattr(entity_node, "source", None)

        if isinstance(node_source_attr, str):
            entity_lines = node_source_attr.splitlines()
        elif self.source_lines_cache:
            node_start_line_for_read = self._get_line_number(entity_node, "fromlineno", 1)
            node_end_line_for_read = self._get_line_number(
                entity_node, "tolineno", node_start_line_for_read
            )
            entity_lines = self._read_lines_from_cache(
                node_start_line_for_read, node_end_line_for_read
            )

        effective_sloc = 0
        comment_sloc = 0
        blank_lines = 0

        for idx, line_content_full in enumerate(entity_lines):
            current_line_no = start_line + idx
            line_content_stripped = line_content_full.strip()

            if not line_content_stripped:
                blank_lines += 1
                continue

            is_part_of_docstring_node = False
            if doc_start_src_line <= current_line_no <= doc_end_src_line:
                is_part_of_docstring_node = True

            if is_part_of_docstring_node:
                continue

            if line_content_stripped.startswith("#"):
                comment_sloc += 1
            else:
                effective_sloc += 1

        counts["source_lines_of_code"] = effective_sloc
        counts["comment_sloc"] = comment_sloc
        counts["blank_lines_count"] = blank_lines
        return counts

    def _infer_first(self, node: astroid_nodes.NodeNG) -> Any | None:
        """Devuelve el primer valor inferido que no sea Uninferable, o None.

        ``infer()`` devuelve un generador, no una lista indexable.
        """
        for inferred in node.infer():
            if inferred is not astroid.Uninferable:
                return inferred
        return None

    def _create_decorator_entity(
        self, actual_decorator_expr_node: astroid_nodes.NodeNG
    ) -> DecoratorEntity:
        name_str = ""
        q_name = None
        args_list = []

        node_to_infer = actual_decorator_expr_node
        if isinstance(actual_decorator_expr_node, astroid_nodes.Call):
            if hasattr(actual_decorator_expr_node, "func"):
                name_str = actual_decorator_expr_node.func.as_string()
                node_to_infer = actual_decorator_expr_node.func
            else:
                name_str = actual_decorator_expr_node.as_string()

            if hasattr(actual_decorator_expr_node, "args"):
                for arg_node in actual_decorator_expr_node.args:
                    args_list.append(arg_node.as_string())
        elif isinstance(
            actual_decorator_expr_node,
            (astroid_nodes.Name, astroid_nodes.Attribute),
        ):
            name_str = actual_decorator_expr_node.as_string()
        else:
            name_str = actual_decorator_expr_node.as_string()

        try:
            inferred_obj = self._infer_first(node_to_infer)
            if inferred_obj is not None and hasattr(inferred_obj, "qname"):
                q_name = inferred_obj.qname()
        except astroid.InferenceError:
            logger.debug(
                f"InferenceError for decorator {name_str} in {self.file_path}, qname will be None."
            )
        except Exception as e:
            logger.debug(
                f"Exception during inference for decorator {name_str} in {self.file_path}: {e}, qname will be None."
            )

        return DecoratorEntity(
            name=name_str,
            qualified_name=q_name,
            args=args_list,
            line_start=self._get_line_number(actual_decorator_expr_node, "lineno"),
            line_end=self._get_line_number(
                actual_decorator_expr_node,
                "end_lineno",
                self._get_line_number(actual_decorator_expr_node, "lineno"),
            ),
        )

    def _create_decorators(
        self,
        node: astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef | astroid_nodes.ClassDef,
    ) -> list[DecoratorEntity]:
        """Crea las entidades de los decoradores de una función o clase."""
        decorators = getattr(node, "decorators", None)
        if not decorators:
            return []
        return [self._create_decorator_entity(dec_node) for dec_node in decorators.nodes]

    def _function_calls(
        self,
        func_node: astroid_nodes.FunctionDef
        | astroid_nodes.AsyncFunctionDef
        | astroid_nodes.Lambda,
    ) -> set[str]:
        """Llamadas de la función según el grafo del módulo (las lambdas no tienen entrada)."""
        if isinstance(func_node, astroid_nodes.Lambda) or not hasattr(func_node, "qname"):
            return set()
        return self.module_call_graph.get(func_node.qname(), set())

    def _create_function_entity(
        self,
        func_node: astroid_nodes.FunctionDef
        | astroid_nodes.AsyncFunctionDef
        | astroid_nodes.Lambda,
        parent_class_qname: str | None = None,
    ) -> Function:
        is_lambda = isinstance(func_node, astroid_nodes.Lambda)
        func_name = "lambda" if is_lambda else func_node.name

        start_line = self._get_line_number(func_node, "lineno", 0 if is_lambda else 1)
        end_line = self._get_line_number(func_node, "end_lineno", start_line)

        docstring_node = getattr(func_node, "doc_node", None) if not is_lambda else None
        line_counts = self._analyze_code_block_lines(func_node, docstring_node)

        body = _FunctionBodyStats.scan(func_node)
        declared_globals = body.declared_globals
        declared_nonlocals = body.declared_nonlocals
        # Un nombre declarado global/nonlocal no es una variable local de la función
        local_vars_set = (_argument_names(func_node) | body.assigned_names) - (
            declared_globals | declared_nonlocals
        )

        return Function(
            name=func_name,
            line_start=start_line,
            line_end=end_line,
            source_file=self.file_path,
            source_lines_of_code=line_counts["source_lines_of_code"],
            docstring_sloc=line_counts["docstring_sloc"],
            comment_sloc=line_counts["comment_sloc"],
            blank_lines_count=line_counts["blank_lines_count"],
            parameters=self._extract_parameters(func_node.args)
            if hasattr(func_node, "args")
            else [],
            is_method=(not is_lambda) and func_node.is_method(),
            is_async=isinstance(func_node, astroid_nodes.AsyncFunctionDef),
            is_lambda=is_lambda,
            is_generator=body.yield_expressions_count > 0,
            parent_class=parent_class_qname,
            docstring=_docstring_text(docstring_node),
            returns=_returns_annotation(func_node),
            decorators=self._create_decorators(func_node),
            calls=self._function_calls(func_node),
            local_variables=local_vars_set,
            yield_expressions_count=body.yield_expressions_count,
            assert_statements_count=body.assert_statements_count,
            raise_statements_count=body.raise_statements_count,
            with_statements_count=body.with_statements_count,
            return_points_count=body.return_points_count,
            try_blocks_count=body.try_blocks_count,
            finally_blocks_count=body.finally_blocks_count,
            else_blocks_in_loops_count=body.else_blocks_in_loops_count,
            exception_handlers_count=body.exception_handlers_count,
            # Toda variable declarada se considera accedida; modificada si además se asigna
            # directamente (no cubre global_obj.attr = 5 ni global_list[0] = 5)
            global_variables_accessed=set(declared_globals),
            global_variables_modified=body.assigned_names & declared_globals,
            nonlocal_variables_accessed=set(declared_nonlocals),
            nonlocal_variables_modified=body.assigned_names & declared_nonlocals,
            astroid_node=func_node,
        )

    def _create_class_entity(self, cls_node: astroid_nodes.ClassDef) -> Class:
        start_line = self._get_line_number(cls_node, "lineno")
        end_line = self._get_line_number(cls_node, "end_lineno", start_line)

        docstring_node = getattr(cls_node, "doc_node", None)
        line_counts = self._analyze_code_block_lines(cls_node, docstring_node)

        methods_list, inner_classes_list = self._collect_class_members(cls_node)
        base_class_qnames = _base_class_qnames(cls_node)
        decorators_list = self._create_decorators(cls_node)
        class_attributes = self._extract_class_attributes(cls_node)
        mro_qnames_list = _mro_qnames(cls_node)
        abstract_methods = [m.name for m in methods_list if _is_abstract_method(m)]
        # La comprobación de ABCMeta como metaclase es aproximada (solo mira las bases)
        is_abstract = bool(abstract_methods) or (
            "abc.ABC" in base_class_qnames or "ABCMeta" in base_class_qnames
        )
        is_dataclass = _is_dataclass(decorators_list)
        is_exception = _is_exception_class(mro_qnames_list, base_class_qnames)
        method_kinds = _count_method_kinds(methods_list)

        try:
            return Class(
                name=cls_node.name,
                line_start=start_line,
                line_end=end_line,
                source_file=self.file_path,
                source_lines_of_code=line_counts["source_lines_of_code"],
                docstring_sloc=line_counts["docstring_sloc"],
                comment_sloc=line_counts["comment_sloc"],
                blank_lines_count=line_counts["blank_lines_count"],
                docstring=_docstring_text(docstring_node),
                base_classes=base_class_qnames,
                decorators=decorators_list,
                methods=methods_list,
                attributes=class_attributes,
                inner_classes=inner_classes_list,
                defined_instance_attributes=self._extract_defined_instance_attributes(cls_node),
                is_abstract_class=is_abstract,
                abstract_methods_list=abstract_methods,
                is_dataclass=is_dataclass,
                is_exception_class=is_exception,
                # El primer elemento del MRO es la propia clase
                inheritance_depth=len(mro_qnames_list) - 1 if mro_qnames_list else 0,
                mro_qnames=mro_qnames_list,
                static_methods_count=method_kinds["staticmethod"],
                class_methods_count=method_kinds["classmethod"],
                property_methods_count=method_kinds["property"],
                dunder_methods_count=method_kinds["dunder"],
                astroid_node=cls_node,
            )
        except Exception as e:
            logger.warning(
                f"Error creating Class entity for {cls_node.name} at {self.file_path}:{start_line}: {e}",
                exc_info=True,
            )
            return Class(
                name=cls_node.name,
                line_start=start_line if start_line > 0 else 1,
                line_end=end_line if end_line >= start_line else start_line,
                source_file=self.file_path,
            )

    def _collect_class_members(
        self, cls_node: astroid_nodes.ClassDef
    ) -> tuple[list[Function], list[Class]]:
        """Métodos y clases internas definidos en el cuerpo de la clase, en orden de código.

        Se recorre el cuerpo sintáctico (incluidos bloques if/try/...) en vez de mymethods():
        mymethods() deduplica por nombre (pierde ramas alternativas, @overload y setters de
        property) e incluye miembros sintéticos de los brains de astroid (p. ej. Enum.name).
        """
        methods_list: list[Function] = []
        inner_classes_list: list[Class] = []
        for stmt in _iter_scope_statements(cls_node.body):
            if isinstance(stmt, (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)):
                methods_list.append(
                    self._create_function_entity(stmt, parent_class_qname=cls_node.qname())
                )
            elif isinstance(stmt, astroid_nodes.ClassDef):
                inner_classes_list.append(self._create_class_entity(stmt))
        return methods_list, inner_classes_list

    def _extract_class_attributes(self, cls_node: astroid_nodes.ClassDef) -> dict[str, str]:
        """Atributos asignados directamente en el cuerpo de la clase y su tipo aparente."""
        return {
            assign_node.name: self._class_attribute_type(assign_node)
            for assign_node in cls_node.nodes_of_class(astroid_nodes.AssignName)
            if assign_node.scope() == cls_node
        }

    def _class_attribute_type(self, assign_node: astroid_nodes.AssignName) -> str:
        """Anotación del atributo o, si es una asignación simple, el tipo de su valor inferido."""
        parent_assign = assign_node.parent
        if isinstance(parent_assign, astroid_nodes.AnnAssign) and parent_assign.annotation:
            annotation_str: str = parent_assign.annotation.as_string()
            return annotation_str
        if not isinstance(parent_assign, astroid_nodes.Assign):
            return "Any"
        try:
            inferred_value = self._infer_first(parent_assign.value)
            if inferred_value is None:
                return type(parent_assign.value).__name__
            pytype: str = getattr(inferred_value, "pytype", lambda: "Any")()
            return pytype
        except Exception:
            return "Any"

    def _create_module_entity(self) -> Module:
        docstring_node = getattr(self.module_node, "doc_node", None)
        line_counts = self._analyze_code_block_lines(self.module_node, docstring_node)

        module_vars, module_consts = _module_variables(self.module_node)
        imports_list = self._extract_imports()
        functions_list, classes_list = self._collect_module_definitions()
        future_imports = _future_imports(self.module_node)
        shebang = self._shebang()
        is_package_init = self.file_path.name == "__init__.py" if self.file_path else False
        has_main_block = _has_main_block(self.module_node)
        start_line, end_line = self._module_line_range()

        try:
            return Module(
                name=self.module_node.name,
                line_start=start_line,
                line_end=end_line,
                source_file=self.file_path,
                source_lines_of_code=line_counts["source_lines_of_code"],
                docstring_sloc=line_counts["docstring_sloc"],
                comment_sloc=line_counts["comment_sloc"],
                blank_lines_count=line_counts["blank_lines_count"],
                path=self.file_path,
                docstring=_docstring_text(docstring_node),
                functions=functions_list,
                classes=classes_list,
                imports=imports_list,
                variables=module_vars,
                module_level_constants=module_consts,
                future_imports=future_imports,
                shebang=shebang,
                is_package_init=is_package_init,
                has_main_block=has_main_block,
                astroid_node=self.module_node,
            )
        except Exception as e:
            logger.warning(
                f"Error creating Module entity for {self.file_path}: {e}",
                exc_info=True,
            )
            return Module(
                name=(
                    self.module_node.name if hasattr(self.module_node, "name") else "unknown_module"
                ),
                line_start=1,
                line_end=1,
                source_file=self.file_path,
                path=self.file_path,
            )

    def _extract_imports(self) -> list[Import]:
        """Entidades Import de todas las importaciones del módulo (también las anidadas)."""
        imports_list: list[Import] = []
        for imp_node in self.all_imports_in_module:
            try:
                imports_list.extend(self._create_import_entities(imp_node))
            except Exception as e:
                logger.warning(
                    f"Error extrayendo import en {self.file_path}: {e}",
                    exc_info=True,
                )
        return imports_list

    def _create_import_entities(
        self, imp_node: astroid_nodes.Import | astroid_nodes.ImportFrom
    ) -> Iterator[Import]:
        """Genera las entidades de una sentencia de importación.

        ``import os, sys`` importa varios módulos: se genera una entidad Import por módulo.
        ``from m import a, b`` genera una sola entidad con todos los nombres importados.
        """
        is_conditional = _is_conditional_import(imp_node)
        line = self._get_line_number(imp_node, "lineno")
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

    def _collect_module_definitions(self) -> tuple[list[Function], list[Class]]:
        """Funciones (incluidas lambdas con nombre) y clases de nivel de módulo.

        Se mantiene el orden del código e incluye definiciones y lambdas asignadas dentro de
        bloques if/try/with/for/while/match. ``_iter_scope_statements`` no entra en clases ni
        funciones: toda definición que devuelve es de módulo.
        """
        functions_list: list[Function] = []
        classes_list: list[Class] = []
        for item in _iter_scope_statements(self.module_node.body):
            if isinstance(item, (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)):
                if not item.is_method():
                    functions_list.append(self._create_function_entity(item))
            elif isinstance(item, astroid_nodes.ClassDef):
                classes_list.append(self._create_class_entity(item))
            elif isinstance(item, astroid_nodes.Assign):
                lambda_function = self._create_named_lambda_entity(item)
                if lambda_function is not None:
                    functions_list.append(lambda_function)
        return functions_list, classes_list

    def _create_named_lambda_entity(self, assign_node: astroid_nodes.Assign) -> Function | None:
        """Función de una lambda asignada a un único nombre (``f = lambda x: x``), o None.

        La entidad toma el nombre de la variable en lugar del genérico ``lambda``.
        """
        if not isinstance(assign_node.value, astroid_nodes.Lambda):
            return None
        targets = assign_node.targets
        if len(targets) != 1 or not isinstance(targets[0], astroid_nodes.AssignName):
            return None
        lambda_function = self._create_function_entity(assign_node.value)
        lambda_function.name = targets[0].name
        return lambda_function

    def _shebang(self) -> str | None:
        """Primera línea del archivo si es un shebang (``#!``)."""
        if self.source_lines_cache and self.source_lines_cache[0].startswith("#!"):
            return self.source_lines_cache[0].strip()
        return None

    def _module_line_range(self) -> tuple[int, int]:
        """Líneas de inicio y fin del módulo (``tolineno`` cubre el archivo completo)."""
        start_line = self._get_line_number(self.module_node, "fromlineno", 1)
        end_line = self._get_line_number(self.module_node, "tolineno", start_line)
        if self.source_lines_cache and end_line <= 1:
            end_line = len(self.source_lines_cache)
        return start_line, end_line

    def _extract_defined_instance_attributes(self, cls_node: astroid_nodes.ClassDef) -> set[str]:
        """Extrae los atributos definidos vía self.atributo en los métodos de la clase."""
        attrs: set[str] = set()
        for method_node in _iter_scope_statements(cls_node.body):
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


@dataclass
class _FunctionBodyStats:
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
    def scan(
        cls,
        func_node: astroid_nodes.FunctionDef
        | astroid_nodes.AsyncFunctionDef
        | astroid_nodes.Lambda,
    ) -> "_FunctionBodyStats":
        stats = cls()
        for sub_node in func_node.nodes_of_class(
            astroid_nodes.NodeNG, skip_klass=_NESTED_SCOPE_NODES
        ):
            stats._record(sub_node, func_node)
        return stats

    def _record(self, node: astroid_nodes.NodeNG, func_node: astroid_nodes.NodeNG) -> None:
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
        elif isinstance(node, (astroid_nodes.Try, astroid_nodes.TryStar)):
            self.try_blocks_count += 1
            self.finally_blocks_count += 1 if node.finalbody else 0
            self.exception_handlers_count += len(node.handlers)
        elif isinstance(node, (astroid_nodes.For, astroid_nodes.While)):
            self.else_blocks_in_loops_count += 1 if node.orelse else 0
        elif isinstance(node, astroid_nodes.AssignName):
            if node.scope() == func_node:
                self.assigned_names.add(node.name)
        elif isinstance(node, astroid_nodes.Global):
            self.declared_globals.update(node.names)
        elif isinstance(node, astroid_nodes.Nonlocal):
            self.declared_nonlocals.update(node.names)


def _argument_names(
    func_node: astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef | astroid_nodes.Lambda,
) -> set[str]:
    """Nombres de todos los parámetros de la función, incluidos ``*args`` y ``**kwargs``."""
    args = getattr(func_node, "args", None)
    if not args:
        return set()
    names = {arg.name for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    names.update(name for name in (args.vararg, args.kwarg) if name)
    return names


def _returns_annotation(
    func_node: astroid_nodes.FunctionDef | astroid_nodes.AsyncFunctionDef | astroid_nodes.Lambda,
) -> str | None:
    """Anotación de retorno como texto, o None si no tiene (las lambdas nunca la tienen)."""
    returns = getattr(func_node, "returns", None)
    if not returns:
        return None
    annotation: str = returns.as_string()
    return annotation


def _docstring_text(docstring_node: astroid_nodes.Const | None) -> str | None:
    """Texto del docstring, o None si no hay nodo o su valor no es una cadena."""
    if docstring_node and isinstance(docstring_node.value, str):
        return docstring_node.value
    return None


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
    """Atributos asignados como ``<instance_name>.attr = ...`` (o anotados) en el método.

    No se desciende en funciones ni clases anidadas: su primer parámetro no es la instancia.
    """
    for assign_node in method_node.nodes_of_class(
        (astroid_nodes.Assign, astroid_nodes.AnnAssign), skip_klass=_NESTED_DEFINITION_NODES
    ):
        targets = (
            assign_node.targets
            if isinstance(assign_node, astroid_nodes.Assign)
            else [assign_node.target]
        )
        for target in targets:
            if (
                isinstance(target, astroid_nodes.AssignAttr)
                and isinstance(target.expr, astroid_nodes.Name)
                and target.expr.name == instance_name
            ):
                yield target.attrname


def _base_class_qnames(cls_node: astroid_nodes.ClassDef) -> list[str]:
    """Nombres cualificados de las bases de la clase (texto de la expresión si no se infieren)."""
    base_class_qnames: list[str] = []
    for base_expr_node in cls_node.bases:
        try:
            for inf_base in base_expr_node.infer():
                base_class_qnames.append(_base_class_name(base_expr_node, inf_base))
        except astroid.InferenceError:
            base_class_qnames.append(base_expr_node.as_string())
    return base_class_qnames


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


def _decorator_matches(decorator: DecoratorEntity, name: str) -> bool:
    """True si el decorador se llama ``name`` o su nombre cualificado termina en ``name``."""
    return decorator.name == name or bool(
        decorator.qualified_name and decorator.qualified_name.endswith(name)
    )


def _is_dataclass(decorators: list[DecoratorEntity]) -> bool:
    return any(
        dec.name == "dataclass"
        or bool(dec.qualified_name and "dataclasses.dataclass" in dec.qualified_name)
        for dec in decorators
    )


def _is_abstract_method(method: Function) -> bool:
    return any(
        dec.name == "abstractmethod"
        or bool(dec.qualified_name and "abc.abstractmethod" in dec.qualified_name)
        for dec in method.decorators
    )


def _is_exception_class(mro_qnames: list[str], base_class_qnames: list[str]) -> bool:
    """True si la clase hereda de BaseException.

    Si el MRO no es calculable (p. ej. base no inferible) se usa el nombre de las bases.
    """
    if mro_qnames:
        return any(
            qname in ("builtins.BaseException", "builtins.Exception") for qname in mro_qnames[1:]
        )
    return any(base.endswith(("Exception", "BaseException")) for base in base_class_qnames)


def _method_kind(method: Function) -> str | None:
    """Tipo de método según el primer decorador reconocido (static, class o property)."""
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


def _module_variables(
    module_node: astroid_nodes.Module,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Variables de nivel de módulo (nombre -> anotación) y las constantes literales."""
    module_vars: dict[str, str] = {}
    module_consts: dict[str, Any] = {}
    for assign_node in module_node.nodes_of_class(
        (astroid_nodes.AssignName, astroid_nodes.AnnAssign)
    ):
        if assign_node.scope() != module_node:
            continue
        name, annotation, value_node = _module_assignment(assign_node)
        if name:
            module_vars[name] = annotation
            if value_node and isinstance(value_node, astroid_nodes.Const):
                module_consts[name] = value_node.value
    return module_vars, module_consts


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


def _is_conditional_import(imp_node: astroid_nodes.Import | astroid_nodes.ImportFrom) -> bool:
    """True si la importación está dentro de un if/try de su función, clase o módulo."""
    scope_nodes = (astroid_nodes.Module, astroid_nodes.FunctionDef, astroid_nodes.ClassDef)
    conditional_nodes = (astroid_nodes.If, astroid_nodes.Try, astroid_nodes.TryStar)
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


def _future_imports(module_node: astroid_nodes.Module) -> set[str]:
    """Nombres importados desde ``__future__`` en cualquier punto del módulo."""
    return {
        name
        for imp_from_node in module_node.nodes_of_class(astroid_nodes.ImportFrom)
        if imp_from_node.modname == "__future__"
        for name, _ in imp_from_node.names
    }


def _has_main_block(module_node: astroid_nodes.Module) -> bool:
    """True si el módulo tiene un ``if __name__ == "__main__":`` fuera de funciones y clases."""
    return any(
        _is_main_guard(if_node.test)
        for if_node in module_node.nodes_of_class(astroid_nodes.If, skip_klass=_NESTED_SCOPE_NODES)
    )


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


def _parent_line_number(node: Any, attribute: str) -> int | None:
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


def _is_main_guard(test: astroid_nodes.NodeNG) -> bool:
    """True si ``test`` es ``__name__ == "__main__"`` (en cualquiera de los dos órdenes)."""
    if not isinstance(test, astroid_nodes.Compare) or len(test.ops) != 1:
        return False
    operator, right = test.ops[0]
    if operator != "==":
        return False
    sides = (test.left, right)
    has_name = any(isinstance(n, astroid_nodes.Name) and n.name == "__name__" for n in sides)
    has_main = any(isinstance(n, astroid_nodes.Const) and n.value == "__main__" for n in sides)
    return has_name and has_main
