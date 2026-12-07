"""Pasos del análisis de un proyecto: resultados, progreso y métricas de proyecto.

Funciones que usa ``Analyzer`` para construir el ``ProjectAnalysisResult``, acumular
en él los resultados de cada archivo, registrar errores globales, mostrar el progreso
y calcular las métricas a nivel de proyecto.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from pypex.core.results import (
    AnalysisError,
    ErrorSeverity,
    FileAnalysisResult,
    ProjectAnalysisResult,
)
from pypex.parser.code_entities import Module as ModuleEntity
from pypex.parser.code_entities import Project as ProjectEntity
from pypex.services.logging_service import get_logger, get_progress_manager

if TYPE_CHECKING:
    from pypex.metrics.engine import MetricsEngine

logger = get_logger(__name__)


# --- Construcción del resultado --------------------------------------------------------


def _new_result(project_name: str, root_path: Path, total_files: int = 0) -> ProjectAnalysisResult:
    """Resultado de proyecto vacío con la marca de tiempo actual."""
    return ProjectAnalysisResult(
        project_name=project_name,
        root_path=root_path,
        analysis_timestamp=datetime.now().isoformat(),
        total_files=total_files,
    )


def directory_result(path: Path) -> ProjectAnalysisResult:
    """Resultado vacío del proyecto en el directorio ``path``.

    La ruta se resuelve para que rutas como ``"."`` produzcan un nombre de proyecto real.
    """
    resolved_path = path.resolve()
    return _new_result(resolved_path.name or "current_project", resolved_path)


def single_file_result(path: Path) -> ProjectAnalysisResult:
    """Resultado vacío de un proyecto formado solo por el archivo ``path``."""
    return _new_result(path.stem, path.parent, total_files=1)


def invalid_path_result(path: Path, message: str) -> ProjectAnalysisResult:
    """Resultado de una ruta que no se puede analizar, con el error crítico ``message``."""
    result = _new_result("Unknown", path)
    add_critical_error(result, message, "analyzer")
    return result


def add_critical_error(result: ProjectAnalysisResult, message: str, component: str) -> None:
    """Registra en el log y en el resultado un error que impide analizar el proyecto."""
    logger.error(message)
    result.global_errors.append(
        AnalysisError(message=message, severity=ErrorSeverity.CRITICAL, component=component)
    )


def add_exclusion_warning(result: ProjectAnalysisResult, path: Path, reason: str) -> None:
    """Registra que el archivo suelto ``path`` no se analiza por ``reason``."""
    result.total_files = 0
    logger.warning(reason)
    result.global_errors.append(
        AnalysisError(
            message=reason,
            severity=ErrorSeverity.WARNING,
            component="analyzer",
            file_path=str(path),
        )
    )


def record_file_result(
    result: ProjectAnalysisResult, file_path: Path, file_result: FileAnalysisResult
) -> None:
    """Acumula en ``result`` el resultado del análisis de un archivo."""
    result.files[str(file_path)] = file_result
    if file_result.was_successful:
        result.successful_files += 1
    else:
        result.failed_files += 1
    result.total_lines_of_code += file_result.line_count


# --- Progreso --------------------------------------------------------------------------


def _log_progress(idx: int, total_files: int, file_path: Path) -> None:
    """Registra el progreso periódicamente cuando no hay barra de progreso visual."""
    if (idx + 1) % 10 == 0 or idx == total_files - 1 or total_files < 10:
        logger.info(f"Procesando archivo {idx + 1}/{total_files}: {file_path}")


def analyze_with_progress(
    python_files: list[Path], show_progress_bar: bool, analyze_one: Callable[[Path], None]
) -> None:
    """Aplica ``analyze_one`` a cada archivo mostrando el progreso.

    Sin barra de progreso visual, el avance se registra periódicamente en el log.
    """
    total_files = len(python_files)
    with get_progress_manager().create_progress_bar(
        total=total_files,
        description="Analizando archivos del proyecto...",
        disable=not show_progress_bar,
    ) as progress_bar:
        for idx, file_path in enumerate(python_files):
            progress_bar.update(0, description=f"Analizando: {file_path.name}")
            if not show_progress_bar:
                _log_progress(idx, total_files, file_path)
            analyze_one(file_path)
            progress_bar.update(1)


# --- Métricas de proyecto --------------------------------------------------------------


def calculate_project_metrics(
    engine: MetricsEngine, result: ProjectAnalysisResult, module_entities: list[ModuleEntity]
) -> None:
    """Calcula las métricas a nivel de proyecto a partir de sus módulos.

    Un fallo se registra como aviso global sin interrumpir el análisis.
    """
    try:
        project_entity = ProjectEntity(
            name=result.project_name,
            root_path=result.root_path,
            modules=module_entities,
        )
        result.project_metrics = engine.calculate_all_for_project(project_entity)
    except Exception as e_proj_metrics:
        logger.error(f"Error al calcular métricas a nivel de proyecto: {e_proj_metrics}")
        result.global_errors.append(
            AnalysisError(
                message=f"Error calculando métricas de proyecto: {e_proj_metrics}",
                severity=ErrorSeverity.WARNING,
                component="project_metrics",
            )
        )
