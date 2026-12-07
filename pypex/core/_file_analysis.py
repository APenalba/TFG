"""Pasos del análisis de un archivo: lectura, parseo y construcción del resultado.

Funciones que usa ``Analyzer`` para analizar un archivo: leen el código una sola vez,
construyen la entidad de módulo con Astroid, recurren al AST estándar si Astroid falla
y registran los errores en el ``FileAnalysisResult``.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import TYPE_CHECKING

from pypex.core.interfaces import IASTParser, IFileProcessor
from pypex.core.results import AnalysisError, ErrorSeverity, FileAnalysisResult
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Module as ModuleEntity
from pypex.parser.node_visitor import ASTNodeVisitor
from pypex.services.logging_service import get_logger

if TYPE_CHECKING:
    from pypex.metrics.engine import MetricsEngine

logger = get_logger(__name__)


# --- Lectura del archivo ---------------------------------------------------------------


def count_lines(source: str) -> int:
    """Cuenta líneas como al iterar el archivo (solo ``\\n`` separa líneas).

    ``str.splitlines()`` también corta en ``\\f``, ``\\x1c``, ``\\u2028``..., lo que
    desalinearía el conteo con los números de línea de astroid.
    """
    if not source:
        return 0
    return source.count("\n") + (0 if source.endswith("\n") else 1)


def _split_lines(source: str) -> list[str]:
    """Divide el código en líneas conservando el salto (equivale a ``readlines()``)."""
    return io.StringIO(source).readlines()


def _count_file_lines(path: Path) -> int:
    """Cuenta las líneas leyendo el archivo ignorando errores de codificación."""
    with open(path, encoding="utf-8", errors="ignore") as f:
        return sum(1 for _ in f)


def _source_kwargs(source: str | None) -> dict[str, str]:
    """Argumentos para reutilizar el código ya leído en el parser, si lo hay."""
    return {"source": source} if source is not None else {}


def _read_source(parser: IASTParser, path: Path) -> str | None:
    """Lee el archivo una sola vez a través del parser; ``None`` si no es posible.

    Si la lectura falla (p. ej. codificación inválida), el parseo posterior
    vuelve a intentarlo y registra el error con su severidad.
    """
    try:
        source = parser.read_source(path)
    except Exception as e:
        logger.debug(f"No se pudo leer {path} por adelantado: {e}")
        return None
    return source if isinstance(source, str) else None


def _read_file_info(parser: IASTParser, path: Path) -> tuple[int, int, str | None]:
    """Devuelve tamaño, número de líneas y código fuente (None si no se pudo leer).

    El código fuente se lee una sola vez y se reutiliza en el conteo de líneas,
    el parseo con astroid, el visitor y el fallback a AST estándar.
    """
    file_size = 0
    line_count = 0
    source: str | None = None
    try:
        if path.exists():
            file_size = path.stat().st_size
            source = _read_source(parser, path)
            line_count = count_lines(source) if source is not None else _count_file_lines(path)
    except Exception:
        pass
    return file_size, line_count, source


def new_file_result(parser: IASTParser, path: Path) -> tuple[FileAnalysisResult, str | None]:
    """Resultado vacío de ``path`` (tamaño y líneas) y su código fuente, si se pudo leer."""
    file_size, line_count, source = _read_file_info(parser, path)
    result = FileAnalysisResult(
        file_path=path,
        module_name=path.stem,
        file_size=file_size,
        line_count=line_count,
    )
    return result, source


# --- Validación ------------------------------------------------------------------------


def file_validation_error(path: Path) -> str | None:
    """Motivo por el que ``path`` no se puede analizar como archivo Python, o None."""
    if not path.exists() or not path.is_file():
        return f"El archivo {path} no existe o no es un archivo."
    if path.suffix != ".py":
        return f"El archivo {path} no es un archivo Python."
    return None


def single_file_exclusion(file_processor: IFileProcessor, path: Path) -> str | None:
    """Motivo por el que se descarta un ``.py`` analizado en solitario, o None.

    Los archivos sueltos también respetan ``--ignore`` y ``--max-file-size``.
    """
    if path.suffix != ".py" or file_processor.should_ignore(path, path.parent) is not True:
        return None
    return _exclusion_reason(file_processor, path)


def _exclusion_reason(file_processor: IFileProcessor, path: Path) -> str:
    """Mensaje que explica por qué se descarta un archivo individual."""
    max_size = getattr(file_processor, "max_file_size", None)
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if isinstance(max_size, int) and size > max_size:
        return (
            f"El archivo {path} no se analiza: su tamaño ({size} bytes) "
            f"supera el máximo permitido ({max_size} bytes)."
        )
    return f"El archivo {path} no se analiza: coincide con un patrón de exclusión."


# --- Errores ---------------------------------------------------------------------------


def add_file_error(
    result: FileAnalysisResult, message: str, severity: ErrorSeverity, component: str
) -> None:
    """Registra en ``result`` un error del análisis de su archivo."""
    result.errors.append(
        AnalysisError(
            message=message,
            severity=severity,
            component=component,
            file_path=str(result.file_path),
        )
    )


# --- Parseo y métricas -----------------------------------------------------------------


def build_module_entity(parser: IASTParser, path: Path, source: str | None) -> ModuleEntity | None:
    """Parsea ``path`` con Astroid y construye su entidad de módulo."""
    astroid_tree_root = parser.parse_with_astroid(str(path), **_source_kwargs(source))
    astroid_visitor = AstroidNodeVisitor(
        astroid_tree_root,
        str(path),
        source_lines=_split_lines(source) if source is not None else None,
    )
    return astroid_visitor.analyze()


def rebuild_module_entity(parser: IASTParser, path: Path) -> ModuleEntity | None:
    """Vuelve a construir la entidad de módulo de ``path``; None (con aviso) si falla."""
    try:
        astroid_tree_root = parser.parse_with_astroid(str(path))
        return AstroidNodeVisitor(astroid_tree_root, str(path)).analyze()
    except Exception as e:
        logger.warning(f"No se pudo recopilar entidad de módulo para {path}: {e}")
        return None


def apply_module_metrics(
    engine: MetricsEngine, module_entity: ModuleEntity, result: FileAnalysisResult
) -> None:
    """Rellena las métricas del módulo y sus entidades (funciones y clases)."""
    result.module_metrics = engine.calculate_all_for_module(module_entity)
    result.entities = engine.get_entities_from_module(module_entity)


def apply_ast_fallback(
    parser: IASTParser, source: str | None, result: FileAnalysisResult, astroid_error: Exception
) -> None:
    """Registra el fallo de Astroid y extrae métricas básicas con AST estándar."""
    path = result.file_path
    logger.warning(
        f"No se pudo realizar análisis avanzado con astroid para {path}: {astroid_error}. "
        f"Utilizando AST estándar como alternativa."
    )
    add_file_error(
        result,
        f"Astroid analysis failed: {astroid_error}",
        ErrorSeverity.WARNING,
        "astroid_parser",
    )

    try:
        ast_tree = parser.parse_file(str(path), **_source_kwargs(source))
        ast_visitor = ASTNodeVisitor()
        ast_visitor.visit(ast_tree)
        result.basic_ast_data = ast_visitor.get_metrics()
    except Exception as e_ast:
        logger.error(f"Fallback a AST estándar también falló para {path}: {e_ast}")
        add_file_error(result, f"AST fallback failed: {e_ast}", ErrorSeverity.ERROR, "ast_parser")
