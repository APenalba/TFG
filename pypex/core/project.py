"""Gestión de proyectos Python para análisis de código.

Este módulo proporciona la implementación de la clase Project, que gestiona
la estructura y análisis de proyectos Python completos. Incluye descoberta
de archivos, parseo de módulos y extracción de entidades de código.

Classes:
    Project: Gestor principal de proyectos Python

Note:
    Soporta tanto archivos individuales como directorios completos,
    con análisis robusto usando Astroid y fallback a AST estándar.
"""

import ast
import io
import os
import sys
from pathlib import Path
from typing import Any

from pypex.core._file_analysis import count_lines
from pypex.core.interfaces import IASTParser, IFileProcessor, InvalidProjectError, IProject
from pypex.core.results import AnalysisError, ErrorSeverity
from pypex.parser._astroid_helpers import count_source_lines
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Module
from pypex.parser.code_entities import Project as ProjectEntity
from pypex.parser.node_visitor import ASTNodeVisitor
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def _require_arguments(
    path: str | Path, file_processor: IFileProcessor, ast_parser: IASTParser
) -> None:
    """Lanza ``ValueError`` si falta alguno de los argumentos obligatorios del proyecto."""
    required = (
        (path, "La ruta no puede estar vacía"),
        (file_processor, "file_processor es requerido"),
        (ast_parser, "ast_parser es requerido"),
    )
    for value, message in required:
        if not value:
            raise ValueError(message)


def _validate_python_file(path: Path) -> None:
    """Valida que ``path`` sea un archivo Python accesible (avisa si está vacío).

    Raises:
        ValueError: Si no es un archivo ``.py`` o no se puede acceder a él.
    """
    if path.suffix != ".py":
        raise ValueError(f"El archivo {path} no es un archivo Python")
    try:
        is_empty = path.stat().st_size == 0
    except OSError as e:
        raise ValueError(f"No se puede acceder al archivo {path}: {e}") from e
    if is_empty:
        logger.warning(f"El archivo {path} está vacío")


def _module_parts(relative_path: Path) -> list[str]:
    """Partes del nombre de módulo de una ruta relativa (sin ``.py`` ni ``__init__``)."""
    parts = list(relative_path.parts)
    if parts[-1].endswith(".py"):
        parts[-1] = parts[-1][:-3]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return parts


def _ast_docstring_lines(tree: ast.Module) -> range:
    """Líneas que ocupa el docstring del módulo en el AST estándar (vacío si no tiene)."""
    first = tree.body[0] if tree.body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return range(first.lineno, (first.end_lineno or first.lineno) + 1)
    return range(0)


def _ast_line_counts(tree: ast.Module, source: str) -> dict[str, int]:
    """Líneas de código, docstring, comentarios y en blanco del módulo según el AST estándar.

    Clasifica las líneas igual que ``AstroidNodeVisitor`` (``count_source_lines``), de modo
    que un módulo analizado con el fallback suma lo mismo en los totales del proyecto.
    """
    docstring_lines = _ast_docstring_lines(tree)
    counts = count_source_lines(io.StringIO(source).readlines(), 1, docstring_lines)
    counts["docstring_sloc"] = len(docstring_lines)
    return counts


def _complete_from_ast(module: Module, tree: Any, source: str) -> dict[str, Any] | None:
    """Completa ``module`` con el AST estándar ``tree`` y devuelve las métricas básicas.

    Guarda el árbol y el docstring, cuenta las líneas del módulo (para que los totales del
    proyecto no lo ignoren) y recoge las métricas de ``ASTNodeVisitor``, igual que el
    fallback de ``Analyzer``. Devuelve None, sin tocar el módulo, si ``tree`` no es un módulo.
    """
    if not isinstance(tree, ast.Module):
        return None
    module.ast_node = tree
    module.docstring = ast.get_docstring(tree)
    for field_name, value in _ast_line_counts(tree, source).items():
        setattr(module, field_name, value)
    visitor = ASTNodeVisitor()
    visitor.visit(tree)
    return visitor.get_metrics()


def _is_stdlib_module(module_name: str) -> bool:
    """True si el paquete raíz de ``module_name`` es de la biblioteca estándar o built-in."""
    root_module = module_name.split(".")[0]
    return root_module in sys.stdlib_module_names or root_module in sys.builtin_module_names


def _is_external_import(
    module_name: str | None, is_relative: bool, project_modules: set[str]
) -> bool:
    """True si el import apunta fuera del proyecto y no es de la biblioteca estándar."""
    if is_relative or not module_name or module_name in project_modules:
        return False
    return not _is_stdlib_module(module_name)


class Project(IProject):
    """Clase que maneja la estructura y el análisis de un proyecto Python completo.

    Esta clase encapsula toda la lógica necesaria para analizar un proyecto Python,
    incluyendo la descoberta de archivos, parseo de módulos y extracción de entidades.
    Soporta tanto archivos individuales como directorios completos.

    Attributes:
        path: Ruta al directorio raíz del proyecto o archivo individual
        name: Nombre del proyecto
        python_files: Lista de archivos Python encontrados
        modules: Diccionario de módulos parseados
        file_processor: Procesador de archivos utilizado
        ast_parser: Parser AST utilizado
        errors: Lista de errores encontrados durante el procesamiento
        basic_ast_data: Métricas de ``ASTNodeVisitor`` de los archivos analizados con el
            fallback a AST estándar (ruta relativa -> métricas), como en ``Analyzer``
    """

    def __init__(
        self,
        path: str | Path,
        file_processor: IFileProcessor,
        ast_parser: IASTParser,
        name: str | None = None,
    ):
        """Inicializa un proyecto para análisis.

        Los patrones de exclusión y el tamaño máximo de archivo los aplica el
        ``file_processor`` recibido, que ya los tiene configurados.

        Args:
            path: Ruta al directorio raíz del proyecto o archivo individual.
            file_processor: Procesador de archivos a utilizar.
            ast_parser: Parser AST a utilizar.
            name: Nombre del proyecto. Si no se proporciona, se usa el nombre del directorio.

        Raises:
            ValueError: Si falta algún argumento o el archivo no es Python válido.
            FileNotFoundError: Si la ruta no existe.
            InvalidProjectError: Si no se encuentran archivos Python válidos.
        """
        _require_arguments(path, file_processor, ast_parser)

        self._path = Path(path).resolve()
        self._validate_path()

        self._name = name or self._generate_project_name()
        self.file_processor = file_processor
        self.ast_parser = ast_parser
        self._python_files: list[Path] = []
        self.modules: dict[str, Module] = {}
        self.errors: list[AnalysisError] = []
        self.basic_ast_data: dict[str, dict[str, Any]] = {}

        self._initialize_files()
        logger.info(f"Proyecto '{self._name}' inicializado con {len(self._python_files)} archivos")

    def _initialize_files(self) -> None:
        """Carga los archivos del proyecto; cualquier fallo se notifica como proyecto inválido.

        Raises:
            InvalidProjectError: Si no hay archivos Python o no se pudieron buscar.
        """
        try:
            self._load_project_files()
        except InvalidProjectError:
            raise
        except Exception as e:
            logger.error(f"Error inicializando proyecto en {self._path}: {e}")
            raise InvalidProjectError(f"Error al inicializar proyecto: {e}") from e

    def _validate_path(self) -> None:
        """Valida que la ruta sea válida y accesible.

        Raises:
            FileNotFoundError: Si la ruta no existe.
            ValueError: Si el archivo no es Python válido.
            PermissionError: Si no hay permisos para acceder a la ruta.
        """
        if not self._path.exists():
            raise FileNotFoundError(f"La ruta {self._path} no existe")

        if not os.access(self._path, os.R_OK):
            raise PermissionError(f"Sin permisos de lectura en {self._path}")

        if self._path.is_file():
            _validate_python_file(self._path)

    def _generate_project_name(self) -> str:
        """Genera un nombre de proyecto basado en la ruta.

        Returns:
            str: Nombre del proyecto generado
        """
        if self._path.is_file():
            return self._path.stem
        else:
            # Para directorios, usar el nombre del directorio
            name = self._path.name
            if not name or name == ".":
                # Si es el directorio actual, usar "current_project"
                return "current_project"
            return name

    @property
    def path(self) -> Path:
        """Ruta al directorio raíz del proyecto o archivo individual."""
        return self._path

    @property
    def name(self) -> str:
        """Nombre del proyecto."""
        return self._name

    @property
    def python_files(self) -> list[Path]:
        """Lista de archivos Python en el proyecto."""
        return self._python_files.copy()  # Retornar copia para evitar modificaciones

    def _load_project_files(self) -> None:
        """Carga todos los archivos Python del proyecto.

        Raises:
            InvalidProjectError: Si no se encuentran archivos Python.
            Exception: Si hay errores durante la búsqueda de archivos.
        """
        logger.info(f"Buscando archivos Python en {self.path}")

        try:
            self._python_files = self.file_processor.find_python_files(self.path)

            if not self._python_files:
                raise InvalidProjectError(f"No se encontraron archivos Python en {self.path}")

            logger.info(f"Encontrados {len(self._python_files)} archivos Python")

            # Log de archivos encontrados en modo debug
            for file_path in self._python_files:
                logger.debug(f"Archivo encontrado: {file_path}")

        except Exception as e:
            logger.error(f"Error al buscar archivos Python: {str(e)}")
            self.errors.append(
                AnalysisError(
                    message=f"Error buscando archivos Python: {str(e)}",
                    severity=ErrorSeverity.CRITICAL,
                    component="project_loader",
                    file_path=str(self.path),
                )
            )
            raise

    def get_module_name(self, file_path: Path) -> str:
        """Determina el nombre del módulo a partir de la ruta del archivo.

        Args:
            file_path: Ruta al archivo Python.

        Returns:
            str: Nombre del módulo en notación de puntos.

        Raises:
            ValueError: Si file_path no es relativo al proyecto.
        """
        # Si es un archivo individual, solo usar el nombre del archivo
        if self.path.is_file():
            return self.path.stem

        parts = _module_parts(self._relative_to_project(Path(file_path)))
        # Si no quedan partes (``__init__.py`` en la raíz), usar el nombre del directorio
        return ".".join(parts) if parts else self.path.name

    def _relative_to_project(self, file_path: Path) -> Path:
        """Ruta de ``file_path`` relativa a la raíz del proyecto.

        ``self.path`` ya está resuelto: se resuelve también ``file_path`` para que rutas
        relativas (o con enlaces simbólicos) se comparen con la misma base. Si un enlace
        simbólico apunta fuera del proyecto, se recurre a la ruta léxica absoluta.

        Raises:
            ValueError: Si ``file_path`` no está dentro del proyecto.
        """
        try:
            return file_path.resolve().relative_to(self.path)
        except ValueError:
            pass
        try:
            return Path(os.path.abspath(file_path)).relative_to(self.path)
        except ValueError as e:
            raise ValueError(
                f"El archivo {file_path} no está dentro del proyecto {self.path}"
            ) from e

    def parse_file(self, file_path: Path) -> Module | None:
        """Parsea un archivo Python y crea un objeto Module completo.

        El archivo se lee una sola vez (con la codificación PEP 263 del parser) y ese
        texto se reutiliza en el parseo con Astroid, el visitante y el fallback a AST
        estándar. Si Astroid falla, el módulo conserva la información básica.

        Args:
            file_path: Ruta al archivo Python.

        Returns:
            Optional[Module]: Objeto Module si el parseo fue exitoso, None en caso contrario.
        """
        file_path = Path(file_path)
        logger.debug(f"Parseando archivo: {file_path}")

        try:
            source = self._read_module_source(file_path)
            module = None if source is None else self._build_module(file_path, source)
        except Exception as e:
            logger.error(f"Error crítico parseando {file_path}: {e}")
            self._add_parsing_error(file_path, f"Error crítico: {e}")
            module = None
        return module

    def _build_module(self, file_path: Path, source: str) -> Module:
        """Crea el módulo de ``file_path`` y lo completa con Astroid o, si falla, con AST."""
        module = Module(
            name=self.get_module_name(file_path),
            line_start=1,
            line_end=count_lines(source),
            source_file=file_path,
            path=file_path,
        )
        try:
            module = self._analyze_with_astroid(module, file_path, source)
        except Exception as e:
            logger.warning(f"Error con Astroid en {file_path}: {e}. Usando información básica.")
            self._add_parsing_error(
                file_path, f"Análisis avanzado falló: {e}", ErrorSeverity.WARNING
            )
            self._apply_ast_fallback(module, file_path, source)

        logger.debug(f"Archivo {file_path} parseado correctamente")
        return module

    def _read_module_source(self, file_path: Path) -> str | None:
        """Lee el código fuente del archivo; registra el error y devuelve None si no puede."""
        if not file_path.exists():
            self._add_parsing_error(file_path, f"El archivo {file_path} no existe")
            return None
        if not file_path.is_file():
            self._add_parsing_error(file_path, f"La ruta {file_path} no es un archivo")
            return None
        try:
            return self.ast_parser.read_source(file_path)
        except Exception as e:
            self._add_parsing_error(file_path, f"Error leyendo archivo: {str(e)}")
            return None

    def _analyze_with_astroid(self, module: Module, file_path: Path, source: str) -> Module:
        """Completa ``module`` con las entidades que extrae AstroidNodeVisitor."""
        astroid_module = self.ast_parser.parse_with_astroid(str(file_path), source=source)
        if not astroid_module:
            logger.warning(f"Astroid no pudo parsear {file_path}")
            return module

        visitor = AstroidNodeVisitor(
            astroid_module, str(file_path), source_lines=io.StringIO(source).readlines()
        )
        detailed_module = visitor.analyze()
        if not detailed_module:
            logger.warning(f"AstroidNodeVisitor no pudo analizar {file_path}")
            return module

        module = self._merge_module_data(module, detailed_module)
        module.astroid_node = astroid_module
        return module

    def _apply_ast_fallback(self, module: Module, file_path: Path, source: str) -> None:
        """Completa ``module`` con el AST estándar cuando Astroid ha fallado.

        Las métricas de ``ASTNodeVisitor`` se guardan en ``basic_ast_data`` con la ruta
        relativa del archivo (ver ``_complete_from_ast``).
        """
        try:
            ast_tree = self.ast_parser.parse_file(str(file_path), source=source)
            metrics = _complete_from_ast(module, ast_tree, source)
            if metrics is not None:
                self.basic_ast_data[self._relative_posix(file_path)] = metrics
        except Exception as ast_e:
            logger.error(f"También falló el fallback AST para {file_path}: {str(ast_e)}")
            self._add_parsing_error(file_path, f"Análisis básico también falló: {str(ast_e)}")

    def _merge_module_data(self, basic_module: Module, detailed_module: Module) -> Module:
        """Combina información básica con datos detallados del módulo.

        Args:
            basic_module: Módulo con información básica
            detailed_module: Módulo con análisis detallado de Astroid

        Returns:
            Module: Módulo combinado con toda la información disponible
        """
        # Copiar información detallada al módulo básico
        basic_module.docstring = detailed_module.docstring
        basic_module.functions = detailed_module.functions
        basic_module.classes = detailed_module.classes
        basic_module.imports = detailed_module.imports
        basic_module.variables = detailed_module.variables
        basic_module.module_level_constants = detailed_module.module_level_constants
        basic_module.future_imports = detailed_module.future_imports
        basic_module.shebang = detailed_module.shebang
        basic_module.is_package_init = detailed_module.is_package_init
        basic_module.has_main_block = detailed_module.has_main_block

        # Copiar métricas de líneas de código
        basic_module.source_lines_of_code = detailed_module.source_lines_of_code
        basic_module.docstring_sloc = detailed_module.docstring_sloc
        basic_module.comment_sloc = detailed_module.comment_sloc
        basic_module.blank_lines_count = detailed_module.blank_lines_count

        return basic_module

    def _add_parsing_error(
        self, file_path: Path, message: str, severity: ErrorSeverity = ErrorSeverity.ERROR
    ) -> None:
        """Añade un error de parseo a la lista de errores del proyecto.

        Args:
            file_path: Ruta del archivo donde ocurrió el error
            message: Mensaje de error
            severity: Severidad del error
        """
        error = AnalysisError(
            message=message, severity=severity, component="project_parser", file_path=str(file_path)
        )
        self.errors.append(error)

    def _relative_posix(self, file_path: Path) -> str:
        """Ruta de ``file_path`` relativa al proyecto en formato POSIX (o la propia ruta)."""
        try:
            return file_path.resolve().relative_to(self.path).as_posix()
        except ValueError:
            return file_path.as_posix()

    def parse_all_files(self) -> None:
        """Parsea todos los archivos Python del proyecto.

        Este método procesa todos los archivos encontrados y los almacena
        en el diccionario de módulos. Los errores se almacenan pero no
        detienen el procesamiento de otros archivos.
        """
        logger.info(f"Iniciando parseo de {len(self.python_files)} archivos")

        successful_count = 0
        failed_count = 0

        for file_path in self.python_files:
            try:
                module = self.parse_file(file_path)
                if module:
                    module_key = module.name
                    if module_key in self.modules:
                        module_key = f"{module.name}#{self._relative_posix(file_path)}"
                        logger.warning(
                            f"Nombre de módulo duplicado '{module.name}' en {file_path}: "
                            f"se almacena como '{module_key}' para no sobrescribir el anterior"
                        )
                    self.modules[module_key] = module
                    successful_count += 1
                    logger.debug(f"Módulo {module.name} parseado correctamente")
                else:
                    failed_count += 1
                    logger.warning(f"No se pudo parsear {file_path}")

            except Exception as e:
                failed_count += 1
                logger.error(f"Error crítico procesando {file_path}: {str(e)}")
                self._add_parsing_error(file_path, f"Error crítico durante parseo: {str(e)}")

        logger.info(
            f"Parseo completado. {successful_count} módulos procesados correctamente, "
            f"{failed_count} fallos"
        )

        if successful_count == 0:
            logger.warning("No se pudo parsear ningún archivo correctamente")

    def to_entity(self) -> ProjectEntity:
        """Convierte el proyecto a una entidad ProjectEntity.

        Returns:
            ProjectEntity: Entidad del proyecto con métricas agregadas.
        """
        modules = list(self.modules.values())
        total_sloc = sum(module.source_lines_of_code for module in modules)
        total_docstring_sloc = sum(module.docstring_sloc for module in modules)
        total_comment_sloc = sum(module.comment_sloc for module in modules)
        total_blank_lines = sum(module.blank_lines_count for module in modules)

        return ProjectEntity(
            name=self.name,
            root_path=self.path,
            modules=modules,
            total_sloc_code=total_sloc,
            total_sloc_docstrings=total_docstring_sloc,
            total_sloc_comments=total_comment_sloc,
            total_blank_lines=total_blank_lines,
            external_dependencies=self._external_dependencies(),
            line_start=1,
            line_end=total_sloc + total_docstring_sloc + total_comment_sloc + total_blank_lines,
        )

    def _external_dependencies(self) -> set[str]:
        """Módulos importados que no son del proyecto ni de la biblioteca estándar.

        Los imports relativos y los ``from . import x`` (sin módulo) no cuentan.
        """
        project_modules = set(self.modules)
        return {
            import_stmt.module
            for module in self.modules.values()
            for import_stmt in module.imports
            if _is_external_import(import_stmt.module, import_stmt.is_relative, project_modules)
        }

    def _is_standard_library_import(self, module_name: str) -> bool:
        """Verifica si un módulo pertenece a la biblioteca estándar de Python.

        Args:
            module_name: Nombre del módulo a verificar

        Returns:
            bool: True si es un módulo estándar, False en caso contrario
        """
        return bool(module_name) and _is_stdlib_module(module_name)

    def get_summary(self) -> dict[str, Any]:
        """Obtiene un resumen detallado del proyecto.

        Returns:
            Dict[str, Any]: Información resumida del proyecto incluyendo estadísticas.
        """
        total_functions = sum(len(module.functions) for module in self.modules.values())
        total_classes = sum(len(module.classes) for module in self.modules.values())
        total_imports = sum(len(module.imports) for module in self.modules.values())

        # Contar métodos en clases
        total_methods = 0
        for module in self.modules.values():
            for class_entity in module.classes:
                total_methods += len(class_entity.methods)

        return {
            "name": self.name,
            "path": str(self.path),
            "files_count": len(self.python_files),
            "modules_count": len(self.modules),
            "modules": [m.name for m in self.modules.values()],
            "total_functions": total_functions,
            "total_classes": total_classes,
            "total_methods": total_methods,
            "total_imports": total_imports,
            "errors_count": len(self.errors),
            "critical_errors": len(
                [e for e in self.errors if e.severity == ErrorSeverity.CRITICAL]
            ),
            "warnings": len([e for e in self.errors if e.severity == ErrorSeverity.WARNING]),
        }

    def has_errors(self, min_severity: ErrorSeverity = ErrorSeverity.WARNING) -> bool:
        """Verifica si el proyecto tiene errores de al menos cierta severidad.

        Args:
            min_severity: Severidad mínima de errores a considerar

        Returns:
            bool: True si hay errores de la severidad especificada o mayor
        """
        return any(error.severity >= min_severity for error in self.errors)

    def get_errors_by_severity(self, severity: ErrorSeverity) -> list[AnalysisError]:
        """Obtiene todos los errores de una severidad específica.

        Args:
            severity: Severidad de errores a filtrar

        Returns:
            List[AnalysisError]: Lista de errores de la severidad especificada
        """
        return [error for error in self.errors if error.severity == severity]

    def __str__(self) -> str:
        """Representación en string del proyecto."""
        return f"Project(name='{self.name}', path='{self.path}', modules={len(self.modules)})"

    def __repr__(self) -> str:
        """Representación detallada del proyecto."""
        return (
            f"Project(name='{self.name}', path='{self.path}', "
            f"files={len(self.python_files)}, modules={len(self.modules)}, "
            f"errors={len(self.errors)})"
        )
