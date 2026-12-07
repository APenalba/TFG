"""Construcción de las secciones y niveles de detalle del reporte JSON."""

from datetime import datetime
from typing import Any

from pypex.core.results import (
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters._json_analysis import (
    complexity_distribution,
    error_analysis,
    extended_file_metrics,
    file_dependencies,
    scalar_of,
    serialize_error,
)
from pypex.reporters._labels import metric_labels
from pypex.reporters._quality import (
    extract_overall_score,
    get_quality_level,
    rank_hot_spots,
    resolve_quality_reports,
    select_recommendations,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Métricas principales a incluir en el resumen
_KEY_METRICS = (
    "cyclomatic_complexity",
    "cognitive_complexity",
    "lines_of_code",
    "parameter_count",
    "fan_in_out",
    "lcom4",
    "nesting_depth",
)
_METRIC_CATEGORIES = {
    "complexity": ("cyclomatic_complexity", "cognitive_complexity", "nesting_depth"),
    "size": ("lines_of_code", "parameter_count"),
    "coupling": ("fan_in_out",),
    "cohesion": ("lcom4",),
}
# Rankings del reporte detallado: clave -> (métrica, número de entidades)
_HOT_SPOT_RANKINGS = {
    "top_complexity": ("cyclomatic_complexity", 10),
    "top_cognitive": ("cognitive_complexity", 10),
    "large_functions": ("lines_of_code", 10),
    "high_coupling": ("fan_in_out", 5),
}
_AST_SUMMARY_KEYS = ("function_count", "class_count", "import_count", "complexity_sum")


def _report_info(level: str) -> dict[str, str]:
    return {
        "version": "1.0",
        "level": level,
        "generated_at": datetime.now().isoformat(),
        "generator": "PyPex JSON Reporter",
    }


def _project_info(results: ProjectAnalysisResult) -> dict[str, Any]:
    return {
        "name": results.project_name,
        "root_path": str(results.root_path),
        "analysis_timestamp": results.analysis_timestamp,
        "summary_stats": results.get_summary_stats(),
    }


def serialize_metrics(metrics: MetricsResult) -> dict[str, Any]:
    """Serializa un MetricsResult a un diccionario."""
    return {
        "entity_name": metrics.entity_name,
        "entity_type": metrics.entity_type,
        "metrics": metrics.metrics,
        "metadata": metrics.metadata,
        "errors": [serialize_error(error) for error in metrics.errors] if metrics.errors else [],
    }


def _optional_metrics(metrics: MetricsResult | None) -> dict[str, Any] | None:
    return serialize_metrics(metrics) if metrics else None


def _entity_detail(entity: EntityAnalysisResult) -> dict[str, Any]:
    """Una entidad del reporte detallado, con sus métodos."""
    data: dict[str, Any] = {
        "name": entity.name,
        "type": entity.entity_type,
        "metrics": serialize_metrics(entity.metrics),
        "source_info": entity.source_info,
    }
    if entity.children:
        data["children"] = [_entity_detail(child) for child in entity.children]
    return data


def _file_detail(file_result: FileAnalysisResult) -> dict[str, Any]:
    """Un archivo del reporte detallado."""
    data: dict[str, Any] = {
        "file_info": {
            "path": str(file_result.file_path),
            "module_name": file_result.module_name,
            "file_size_bytes": file_result.file_size,
            "line_count": file_result.line_count,
            "analysis_time_ms": file_result.analysis_time_ms,
            "was_successful": file_result.was_successful,
            "has_detailed_metrics": file_result.has_detailed_metrics,
        },
        "module_metrics": _optional_metrics(file_result.module_metrics),
        "entities": [_entity_detail(entity) for entity in file_result.entities],
    }

    if file_result.errors:
        data["errors"] = [serialize_error(error) for error in file_result.errors]

    # Datos básicos del AST como fallback
    if file_result.basic_ast_data:
        data["basic_ast_summary"] = {
            key: value
            for key, value in file_result.basic_ast_data.items()
            if key in _AST_SUMMARY_KEYS
        }

    return data


def extend_file_detail(
    data: dict[str, Any], file_result: FileAnalysisResult, include_ast: bool
) -> None:
    """Añade al archivo detallado la información propia del reporte completo."""
    data.update(
        {
            "extended_metrics": extended_file_metrics(file_result),
            "dependency_analysis": file_dependencies(file_result),
            "complexity_distribution": complexity_distribution(file_result),
        }
    )
    if include_ast and file_result.basic_ast_data:
        data["ast_data"] = file_result.basic_ast_data


def key_metrics(project_metrics: MetricsResult) -> dict[str, Any]:
    """Métricas clave del proyecto para el resumen.

    Las compuestas sin escalar representativo se incluyen completas.
    """
    summary: dict[str, Any] = {}
    for metric_name in _KEY_METRICS:
        if metric_name in project_metrics.metrics:
            value = project_metrics.metrics[metric_name]
            scalar = scalar_of(metric_name, value) if isinstance(value, dict) else None
            summary[metric_name] = value if scalar is None else scalar
    return summary


def entities_by_metric(
    processor: ResultsProcessor, results: ProjectAnalysisResult, metric_name: str, limit: int
) -> list[dict[str, Any]]:
    """Entidades ordenadas por una métrica."""
    try:
        return processor.get_top_entities_by_metric(
            results,
            metric_name,
            limit=limit,
            entity_types=["function", "method", "class"],
        )
    except Exception as e:
        logger.warning(f"No se pudieron obtener entidades para métrica {metric_name}: {e}")
        return []


def _aggregated_metrics(
    processor: ResultsProcessor, results: ProjectAnalysisResult
) -> dict[str, Any]:
    """Métricas agregadas por categoría."""
    aggregated: dict[str, dict[str, Any]] = {category: {} for category in _METRIC_CATEGORIES}
    for category, metrics in _METRIC_CATEGORIES.items():
        for metric_name in metrics:
            try:
                aggregated[category][metric_name] = processor.aggregate_metrics(
                    results, metric_name, aggregation_type="sum"
                )
            except Exception as e:
                logger.warning(f"No se pudo agregar métrica {metric_name}: {e}")
    return aggregated


def _performance_summary(
    processor: ResultsProcessor, results: ProjectAnalysisResult
) -> dict[str, Any]:
    report = processor.create_performance_report(results)
    perf = report.get("analysis_performance", {})
    file_stats = report.get("file_statistics", {})
    seconds = perf.get("total_analysis_time_ms", results.analysis_time_ms) / 1000
    total_files = perf.get("total_files_processed", results.total_files)
    return {
        "analysis_time_seconds": seconds,
        "files_per_second": total_files / seconds if seconds > 0 else 0.0,
        "average_time_per_file_ms": perf.get("average_time_per_file_ms", 0),
        "largest_file_lines": file_stats.get("largest_file_lines", 0),
        "average_file_size_lines": file_stats.get("average_file_size_lines", 0),
    }


def _quality_assessment(
    processor: ResultsProcessor, results: ProjectAnalysisResult
) -> dict[str, Any]:
    quality_report, advanced_report = resolve_quality_reports(
        processor, results, advanced_if_basic_missing_only=True
    )
    score = extract_overall_score(quality_report, advanced_report)
    recommendations = select_recommendations(quality_report, advanced_report)
    return {
        "overall_score": score,
        "quality_level": get_quality_level(score),
        "recommendations_count": len(recommendations),
    }


def _errors_summary(results: ProjectAnalysisResult) -> dict[str, int]:
    return {
        "critical_errors": len(results.get_all_errors(ErrorSeverity.CRITICAL)),
        "total_errors": len(results.get_all_errors()),
        "files_with_errors": len([f for f in results.files.values() if f.errors]),
    }


def _report_metric_labels(results: ProjectAnalysisResult) -> dict[str, str]:
    """Nombre visible de cada métrica del reporte (el mismo que en consola y HTML)."""
    names: dict[str, None] = dict.fromkeys(_KEY_METRICS)
    if results.project_metrics is not None:
        names.update(dict.fromkeys(results.project_metrics.metrics))
    for file_result in results.files.values():
        if file_result.module_metrics is not None:
            names.update(dict.fromkeys(file_result.module_metrics.metrics))
        for entity in file_result.entities:
            for item in (entity, *entity.children):
                names.update(dict.fromkeys(item.metrics.metrics))
    return metric_labels(names)


def summary_report(processor: ResultsProcessor, results: ProjectAnalysisResult) -> dict[str, Any]:
    """Reporte de resumen con información básica."""
    return {
        "pypex_report": _report_info("summary"),
        "project": _project_info(results),
        "metrics_summary": key_metrics(results.project_metrics) if results.project_metrics else {},
        "metric_labels": _report_metric_labels(results),
        "quality_assessment": _quality_assessment(processor, results),
        "performance": _performance_summary(processor, results),
        "hot_spots": rank_hot_spots(processor, results, 5),
        "errors_summary": _errors_summary(results),
    }


def _hot_spot_rankings(
    processor: ResultsProcessor, results: ProjectAnalysisResult
) -> dict[str, list[dict[str, Any]]]:
    return {
        key: entities_by_metric(processor, results, metric_name, limit)
        for key, (metric_name, limit) in _HOT_SPOT_RANKINGS.items()
    }


def _detailed_quality(
    processor: ResultsProcessor, results: ProjectAnalysisResult
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reportes de calidad básico y avanzado, y las recomendaciones elegidas."""
    quality_report, advanced_report = resolve_quality_reports(processor, results)
    recommendations = select_recommendations(quality_report, advanced_report)
    reports = {"basic_quality": quality_report, "advanced_quality": advanced_report}
    return reports, {
        "recommendations_count": len(recommendations),
        "recommendations": recommendations,
    }


def _detailed_project(results: ProjectAnalysisResult) -> dict[str, Any]:
    """Información del proyecto con sus métricas agregadas."""
    return {
        **_project_info(results),
        "project_metrics": _optional_metrics(results.project_metrics),
    }


def _files_detail(results: ProjectAnalysisResult) -> dict[str, dict[str, Any]]:
    """Detalle de cada archivo, por ruta."""
    return {path: _file_detail(result) for path, result in results.files.items()}


def detailed_report(processor: ResultsProcessor, results: ProjectAnalysisResult) -> dict[str, Any]:
    """Reporte detallado con métricas por archivo y entidad."""
    quality_reports, recommendations = _detailed_quality(processor, results)
    return {
        "pypex_report": _report_info("detailed"),
        "project": _detailed_project(results),
        "quality_reports": quality_reports,
        "metric_labels": _report_metric_labels(results),
        "metrics_aggregation": _aggregated_metrics(processor, results),
        "performance_analysis": processor.create_performance_report(results),
        "files": _files_detail(results),
        "hot_spots": _hot_spot_rankings(processor, results),
        "error_analysis": error_analysis(results),
        **recommendations,
    }


def _entity_metrics(entity: EntityAnalysisResult) -> dict[str, Any]:
    """Solo las métricas de una entidad y, recursivamente, de sus hijos."""
    data: dict[str, Any] = {
        "name": entity.name,
        "type": entity.entity_type,
        "metrics": serialize_metrics(entity.metrics),
    }
    if entity.children:
        data["children"] = [_entity_metrics(child) for child in entity.children]
    return data


def metrics_only_report(results: ProjectAnalysisResult) -> dict[str, Any]:
    """Reporte que contiene solo las métricas."""
    return {
        "pypex_report": _report_info("metrics_only"),
        "project": {
            "name": results.project_name,
            "root_path": str(results.root_path),
        },
        "project_metrics": _optional_metrics(results.project_metrics),
        "file_metrics": {
            path: {
                "module_metrics": serialize_metrics(result.module_metrics),
                "entities": [_entity_metrics(entity) for entity in result.entities],
            }
            for path, result in results.files.items()
            if result.was_successful and result.module_metrics
        },
    }
