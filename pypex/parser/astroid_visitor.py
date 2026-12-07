"""Visitante avanzado para Astroid con análisis detallado de código Python.

Este módulo implementa un visitante especializado para recorrer el AST de Astroid
y extraer información detallada de código Python.

Classes:
    AstroidNodeVisitor: Visitante principal para análisis avanzado con Astroid

La inspección de nodos sin estado del visitante (parámetros, cuerpo de funciones, bases y
MRO de una clase, variables e imports de un módulo, resolución de llamadas) está en
``pypex.parser._astroid_helpers``.
"""

from pathlib import Path
from typing import Any

from astroid import nodes as astroid_nodes

from pypex.parser._astroid_helpers import (
    CALL_GRAPH_SKIP_NODES,
    CallResolver,
    FunctionBodyStats,
    FunctionNode,
    base_class_qnames,
    class_attributes,
    class_trait_fields,
    count_source_lines,
    decorator_parts,
    decorator_qname,
    defined_instance_attributes,
    docstring_line_count,
    docstring_text,
    function_signature_fields,
    future_imports,
    has_main_block,
    import_entities,
    iter_scope_statements,
    module_variables,
    parent_line_number,
    read_source_lines,
)
from pypex.parser.code_entities import (
    Class,
    DecoratorEntity,
    Function,
    Import,
    Module,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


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
                # Respeta la codificación declarada en el archivo (PEP 263)
                self.source_lines_cache = read_source_lines(self.file_path)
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
        resolver = CallResolver.for_module(self.module_node, self.file_path)
        for func_node in self.module_node.nodes_of_class(
            (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)
        ):
            q_name = func_node.qname()
            callees = self.module_call_graph.setdefault(q_name, set())
            for call_node in func_node.nodes_of_class(
                astroid_nodes.Call, skip_klass=CALL_GRAPH_SKIP_NODES
            ):
                try:
                    resolver.add_call_targets(call_node, callees)
                except Exception as e:
                    logger.debug(
                        f"Could not process call in {q_name}: {call_node.func.as_string()} due to {e}"
                    )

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
            line = val if val > 0 else (1 if attribute in ("lineno", "fromlineno") else 0)
        elif isinstance(node, astroid_nodes.Module) and attribute == "tolineno" and val is None:
            line = len(self.source_lines_cache) if self.source_lines_cache else default
        else:
            inherited = parent_line_number(node, attribute)
            line = default if inherited is None else inherited
        return line

    def _entity_source_lines(self, node: astroid_nodes.NodeNG) -> list[str]:
        """Líneas de código de la entidad (de su ``source`` o de la cache del archivo)."""
        node_source = getattr(node, "source", None)
        if isinstance(node_source, str):
            return node_source.splitlines()
        if not self.source_lines_cache:
            return []
        start_line = self._get_line_number(node, "fromlineno", 1)
        end_line = self._get_line_number(node, "tolineno", start_line)
        return self._read_lines_from_cache(start_line, end_line)

    def _analyze_code_block_lines(
        self,
        entity_node: astroid_nodes.NodeNG,
        entity_docstring_node: astroid_nodes.Const | None,
    ) -> dict[str, int]:
        docstring_lines = range(0)
        if entity_docstring_node and isinstance(entity_docstring_node.value, str):
            docstring_lines = range(
                self._get_line_number(entity_docstring_node, "lineno", -1),
                self._get_line_number(entity_docstring_node, "end_lineno", -1) + 1,
            )
        docstring_sloc = docstring_line_count(entity_docstring_node, docstring_lines)

        counts = count_source_lines(
            self._entity_source_lines(entity_node),
            self._get_line_number(entity_node, "fromlineno", 1),
            docstring_lines,
        )
        return {"docstring_sloc": docstring_sloc, **counts}

    def _entity_fields(
        self, node: FunctionNode | astroid_nodes.ClassDef, default_start: int = 0
    ) -> dict[str, Any]:
        """Campos comunes de funciones y clases: posición, líneas de código y docstring."""
        start_line = self._get_line_number(node, "lineno", default_start)
        docstring_node = getattr(node, "doc_node", None)
        return {
            "line_start": start_line,
            "line_end": self._get_line_number(node, "end_lineno", start_line),
            "source_file": self.file_path,
            "docstring": docstring_text(docstring_node),
            "astroid_node": node,
            **self._analyze_code_block_lines(node, docstring_node),
        }

    def _create_decorator_entity(self, expr_node: astroid_nodes.NodeNG) -> DecoratorEntity:
        name, args, node_to_infer = decorator_parts(expr_node)
        line_start = self._get_line_number(expr_node, "lineno")
        return DecoratorEntity(
            name=name,
            qualified_name=decorator_qname(node_to_infer, name, self.file_path),
            args=args,
            line_start=line_start,
            line_end=self._get_line_number(expr_node, "end_lineno", line_start),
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

    def _function_calls(self, func_node: FunctionNode) -> set[str]:
        """Llamadas de la función según el grafo del módulo (las lambdas no tienen entrada)."""
        if isinstance(func_node, astroid_nodes.Lambda) or not hasattr(func_node, "qname"):
            return set()
        return self.module_call_graph.get(func_node.qname(), set())

    def _create_function_entity(
        self, func_node: FunctionNode, parent_class_qname: str | None = None
    ) -> Function:
        is_lambda = isinstance(func_node, astroid_nodes.Lambda)
        return Function(
            name="lambda" if is_lambda else func_node.name,
            parent_class=parent_class_qname,
            **self._entity_fields(func_node, default_start=0 if is_lambda else 1),
            **function_signature_fields(func_node),
            **FunctionBodyStats.scan(func_node).function_fields(func_node),
            decorators=self._create_decorators(func_node),
            calls=self._function_calls(func_node),
        )

    def _class_content_fields(self, cls_node: astroid_nodes.ClassDef) -> dict[str, Any]:
        """Campos de ``Class`` que describen sus miembros, bases y rasgos."""
        methods, inner_classes = self._collect_class_members(cls_node)
        base_qnames = base_class_qnames(cls_node)
        decorators = self._create_decorators(cls_node)
        return {
            "methods": methods,
            "inner_classes": inner_classes,
            "base_classes": base_qnames,
            "decorators": decorators,
            "attributes": class_attributes(cls_node),
            **class_trait_fields(cls_node, methods, base_qnames, decorators),
        }

    def _create_class_entity(self, cls_node: astroid_nodes.ClassDef) -> Class:
        fields = self._entity_fields(cls_node)
        contents = self._class_content_fields(cls_node)
        try:
            return Class(
                name=cls_node.name,
                defined_instance_attributes=defined_instance_attributes(cls_node),
                **fields,
                **contents,
            )
        except Exception as e:
            start_line, end_line = fields["line_start"], fields["line_end"]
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
        for stmt in iter_scope_statements(cls_node.body):
            if isinstance(stmt, (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)):
                methods_list.append(
                    self._create_function_entity(stmt, parent_class_qname=cls_node.qname())
                )
            elif isinstance(stmt, astroid_nodes.ClassDef):
                inner_classes_list.append(self._create_class_entity(stmt))
        return methods_list, inner_classes_list

    def _module_content_fields(self) -> dict[str, Any]:
        """Campos de ``Module`` con sus variables, imports, funciones y clases."""
        variables, constants = module_variables(self.module_node)
        imports = self._extract_imports()
        functions, classes = self._collect_module_definitions()
        return {
            "variables": variables,
            "module_level_constants": constants,
            "imports": imports,
            "functions": functions,
            "classes": classes,
        }

    def _module_file_fields(self) -> dict[str, Any]:
        """Campos de ``Module`` referidos al archivo: posición, líneas y rasgos."""
        docstring_node = getattr(self.module_node, "doc_node", None)
        start_line, end_line = self._module_line_range()
        return {
            "line_start": start_line,
            "line_end": end_line,
            "docstring": docstring_text(docstring_node),
            "future_imports": future_imports(self.module_node),
            "shebang": self._shebang(),
            "is_package_init": self.file_path.name == "__init__.py" if self.file_path else False,
            "has_main_block": has_main_block(self.module_node),
            **self._analyze_code_block_lines(self.module_node, docstring_node),
        }

    def _create_module_entity(self) -> Module:
        contents = self._module_content_fields()
        file_fields = self._module_file_fields()
        try:
            return Module(
                name=self.module_node.name,
                source_file=self.file_path,
                path=self.file_path,
                astroid_node=self.module_node,
                **contents,
                **file_fields,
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
                line = self._get_line_number(imp_node, "lineno")
                imports_list.extend(import_entities(imp_node, line))
            except Exception as e:
                logger.warning(
                    f"Error extrayendo import en {self.file_path}: {e}",
                    exc_info=True,
                )
        return imports_list

    def _collect_module_definitions(self) -> tuple[list[Function], list[Class]]:
        """Funciones (incluidas lambdas con nombre) y clases de nivel de módulo.

        Se mantiene el orden del código e incluye definiciones y lambdas asignadas dentro de
        bloques if/try/with/for/while/match. ``iter_scope_statements`` no entra en clases ni
        funciones: toda definición que devuelve es de módulo.
        """
        functions_list: list[Function] = []
        classes_list: list[Class] = []
        for item in iter_scope_statements(self.module_node.body):
            if isinstance(item, (astroid_nodes.FunctionDef, astroid_nodes.AsyncFunctionDef)):
                if not item.is_method():
                    functions_list.append(self._create_function_entity(item))
            elif isinstance(item, astroid_nodes.ClassDef):
                classes_list.append(self._create_class_entity(item))
            elif isinstance(item, (astroid_nodes.Assign, astroid_nodes.AnnAssign)):
                lambda_function = self._create_named_lambda_entity(item)
                if lambda_function is not None:
                    functions_list.append(lambda_function)
        return functions_list, classes_list

    def _create_named_lambda_entity(
        self, assign_node: astroid_nodes.Assign | astroid_nodes.AnnAssign
    ) -> Function | None:
        """Función de una lambda asignada a un único nombre, o None.

        Cubre ``f = lambda x: x`` y la forma anotada ``f: Callable[[int], int] = lambda x: x``.
        La entidad toma el nombre de la variable en lugar del genérico ``lambda``.
        """
        if not isinstance(assign_node.value, astroid_nodes.Lambda):
            return None
        targets = (
            [assign_node.target]
            if isinstance(assign_node, astroid_nodes.AnnAssign)
            else assign_node.targets
        )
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
