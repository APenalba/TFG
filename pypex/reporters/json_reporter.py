"""JSON Reporter para PyPex - Genera reportes estructurados en formato JSON.

Este módulo proporciona funcionalidad para exportar los resultados del análisis
de PyPex en formato JSON con diferentes niveles de detalle y configuraciones.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    MetricsResult,
    ProjectAnalysisResult,
)
from pypex.core.results_processor import ResultsProcessor
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


class JSONReporter:
    """
    Generador de reportes JSON para PyPex.

    Proporciona múltiples niveles de detalle y configuraciones flexibles
    para exportar resultados de análisis en formato JSON estructurado.
    """

    def __init__(self, output_path: str | Path = "pypex_report.json"):
        """
        Inicializa el reporter JSON.

        Args:
            output_path: Ruta donde guardar el reporte JSON
        """
        self.output_path = output_path
        self.processor = ResultsProcessor()
        self.config = get_config()

    def generate_report(
        self,
        analysis_results: ProjectAnalysisResult,
        detail_level: str = "detailed",
        include_ast_data: bool = False,
        pretty_print: bool = True,
    ) -> None:
        """
        Genera el reporte JSON completo.

        Args:
            analysis_results: Resultados del análisis del proyecto
            detail_level: Nivel de detalle ("summary", "detailed", "full")
            include_ast_data: Si incluir datos del AST (solo en nivel "full")
            pretty_print: Si formatear el JSON con indentación
        """
        try:
            # Generar el contenido JSON según el nivel de detalle
            if detail_level == "summary":
                json_data = self._generate_summary_report(analysis_results)
            elif detail_level == "detailed":
                json_data = self._generate_detailed_report(analysis_results)
            elif detail_level == "full":
                json_data = self._generate_full_report(analysis_results, include_ast_data)
            else:
                raise ValueError(f"Nivel de detalle no válido: {detail_level}")

            self._write_json(json_data, self.output_path, pretty_print)

            logger.info(
                f"Reporte JSON generado exitosamente en: {os.path.abspath(self.output_path)}"
            )

        except Exception as e:
            logger.error(f"Error al generar el reporte JSON: {e}", exc_info=True)
            raise

    def _generate_summary_report(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """
        Genera un reporte de resumen con información básica.

        Args:
            results: Resultados del análisis del proyecto

        Returns:
            Dict con información de resumen
        """
        # Generar estadísticas agregadas
        quality_report = self.processor.generate_quality_report(results)
        advanced_quality_report = None
        if quality_report is None:
            advanced_quality_report = self.processor.generate_detailed_quality_report(results)
        performance_report = self.processor.create_performance_report(results)
        perf = performance_report.get("analysis_performance", {})
        file_stats = performance_report.get("file_statistics", {})
        analysis_time_seconds = perf.get("total_analysis_time_ms", results.analysis_time_ms) / 1000
        total_files = perf.get("total_files_processed", results.total_files)
        files_per_second = total_files / analysis_time_seconds if analysis_time_seconds > 0 else 0.0
        score = (
            quality_report.get("overall_quality_score", 0.0)
            if quality_report is not None
            else advanced_quality_report.get("overall_score", 0.0)
            if advanced_quality_report is not None
            else 0.0
        )
        recommendations = (
            quality_report.get("recommendations", [])
            if quality_report is not None
            else advanced_quality_report.get("recommendations", [])
            if advanced_quality_report is not None
            else []
        )

        # Agregar métricas principales
        main_metrics = {}
        if results.project_metrics:
            main_metrics = self._extract_key_metrics(results.project_metrics)

        # Encontrar hot spots principales
        hot_spots = self._get_top_hot_spots(results, limit=5)

        return {
            "pypex_report": {
                "version": "1.0",
                "level": "summary",
                "generated_at": datetime.now().isoformat(),
                "generator": "PyPex JSON Reporter",
            },
            "project": {
                "name": results.project_name,
                "root_path": str(results.root_path),
                "analysis_timestamp": results.analysis_timestamp,
                "summary_stats": results.get_summary_stats(),
            },
            "metrics_summary": main_metrics,
            "quality_assessment": {
                "overall_score": score,
                "quality_level": self._get_quality_level(score),
                "recommendations_count": len(recommendations),
            },
            "performance": {
                "analysis_time_seconds": analysis_time_seconds,
                "files_per_second": files_per_second,
                "average_time_per_file_ms": perf.get("average_time_per_file_ms", 0),
                "largest_file_lines": file_stats.get("largest_file_lines", 0),
                "average_file_size_lines": file_stats.get("average_file_size_lines", 0),
            },
            "hot_spots": hot_spots,
            "errors_summary": {
                "critical_errors": len(results.get_all_errors(ErrorSeverity.CRITICAL)),
                "total_errors": len(results.get_all_errors()),
                "files_with_errors": len([f for f in results.files.values() if f.errors]),
            },
        }

    def _generate_detailed_report(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """
        Genera un reporte detallado con métricas por archivo y entidad.

        Args:
            results: Resultados del análisis del proyecto

        Returns:
            Dict con información detallada
        """
        # Obtener reportes de calidad
        quality_report = self.processor.generate_quality_report(results)
        advanced_quality_report = self.processor.generate_detailed_quality_report(results)
        performance_report = self.processor.create_performance_report(results)

        # Procesar archivos
        files_data = {}
        for file_path, file_result in results.files.items():
            files_data[file_path] = self._process_file_detailed(file_result)

        # Métricas agregadas por categoría
        aggregated_metrics = self._generate_aggregated_metrics(results)

        return {
            "pypex_report": {
                "version": "1.0",
                "level": "detailed",
                "generated_at": datetime.now().isoformat(),
                "generator": "PyPex JSON Reporter",
            },
            "project": {
                "name": results.project_name,
                "root_path": str(results.root_path),
                "analysis_timestamp": results.analysis_timestamp,
                "summary_stats": results.get_summary_stats(),
                "project_metrics": self._serialize_metrics_result(results.project_metrics)
                if results.project_metrics
                else None,
            },
            "quality_reports": {
                "basic_quality": quality_report,
                "advanced_quality": advanced_quality_report,
            },
            "metrics_aggregation": aggregated_metrics,
            "performance_analysis": performance_report,
            "files": files_data,
            "hot_spots": {
                "top_complexity": self._get_entities_by_metric(
                    results, "cyclomatic_complexity", 10
                ),
                "top_cognitive": self._get_entities_by_metric(results, "cognitive_complexity", 10),
                "large_functions": self._get_entities_by_metric(results, "lines_of_code", 10),
                "high_coupling": self._get_entities_by_metric(results, "fan_in_out", 5),
            },
            "error_analysis": self._generate_error_analysis(results),
            "recommendations": self._generate_recommendations(
                quality_report, advanced_quality_report
            ),
        }

    def _generate_full_report(
        self,
        results: ProjectAnalysisResult,
        include_ast: bool = False,
    ) -> dict[str, Any]:
        """
        Genera un reporte completo con toda la información disponible.

        Args:
            results: Resultados del análisis del proyecto
            include_ast: Si incluir datos del AST

        Returns:
            Dict con información completa
        """
        # Comenzar con el reporte detallado
        full_report = self._generate_detailed_report(results)

        # Añadir información adicional
        full_report["pypex_report"]["level"] = "full"

        # Información extendida de archivos
        for file_path, file_result in results.files.items():
            if file_path in full_report["files"]:
                full_report["files"][file_path].update(
                    {
                        "extended_metrics": self._get_extended_file_metrics(file_result),
                        "dependency_analysis": self._analyze_file_dependencies(file_result),
                        "complexity_distribution": self._get_complexity_distribution(file_result),
                    }
                )

                if include_ast and file_result.basic_ast_data:
                    full_report["files"][file_path]["ast_data"] = file_result.basic_ast_data

        # Análisis de dependencias del proyecto
        full_report["dependency_analysis"] = self._generate_dependency_analysis(results)

        # Análisis de tendencias y patrones
        full_report["pattern_analysis"] = self._generate_pattern_analysis(results)

        # Configuración utilizada
        full_report["analysis_configuration"] = {
            "config": self.config.get_all() if hasattr(self.config, "get_all") else self.config,
            "thresholds_used": self._get_thresholds_info(),
        }

        return full_report

    def _process_file_detailed(self, file_result: FileAnalysisResult) -> dict[str, Any]:
        """Procesa un archivo para el reporte detallado."""
        file_data: dict[str, Any] = {
            "file_info": {
                "path": str(file_result.file_path),
                "module_name": file_result.module_name,
                "file_size_bytes": file_result.file_size,
                "line_count": file_result.line_count,
                "analysis_time_ms": file_result.analysis_time_ms,
                "was_successful": file_result.was_successful,
                "has_detailed_metrics": file_result.has_detailed_metrics,
            },
            "module_metrics": self._serialize_metrics_result(file_result.module_metrics)
            if file_result.module_metrics
            else None,
            "entities": [],
        }

        # Procesar entidades (funciones y clases)
        for entity in file_result.entities:
            entity_data = self._process_entity_detailed(entity)
            file_data["entities"].append(entity_data)

        # Errores del archivo
        if file_result.errors:
            file_data["errors"] = [self._serialize_error(error) for error in file_result.errors]

        # Datos básicos del AST como fallback
        if file_result.basic_ast_data:
            file_data["basic_ast_summary"] = {
                key: value
                for key, value in file_result.basic_ast_data.items()
                if key
                in [
                    "function_count",
                    "class_count",
                    "import_count",
                    "complexity_sum",
                ]
            }

        return file_data

    def _process_entity_detailed(self, entity: EntityAnalysisResult) -> dict[str, Any]:
        """Procesa una entidad para el reporte detallado."""
        entity_data: dict[str, Any] = {
            "name": entity.name,
            "type": entity.entity_type,
            "metrics": self._serialize_metrics_result(entity.metrics),
            "source_info": entity.source_info,
        }

        # Procesar entidades hijas (métodos de clases)
        if entity.children:
            entity_data["children"] = []
            for child in entity.children:
                child_data = self._process_entity_detailed(child)
                entity_data["children"].append(child_data)

        return entity_data

    def _serialize_metrics_result(self, metrics: MetricsResult) -> dict[str, Any]:
        """Serializa un MetricsResult a un diccionario."""
        return {
            "entity_name": metrics.entity_name,
            "entity_type": metrics.entity_type,
            "metrics": metrics.metrics,
            "metadata": metrics.metadata,
            "errors": [self._serialize_error(error) for error in metrics.errors]
            if metrics.errors
            else [],
        }

    def _serialize_error(self, error: AnalysisError) -> dict[str, Any]:
        """Serializa un AnalysisError a un diccionario."""
        return {
            "message": error.message,
            "severity": error.severity.value,
            "component": error.component,
            "file_path": error.file_path,
            "line_number": error.line_number,
        }

    _METRIC_SCALAR_KEYS: dict[str, tuple[str, ...]] = {
        "lines_of_code": ("total_sloc", "total", "sum", "total_loc"),
        "fan_in_out": (
            "total",
            "sum",
            "avg_coupling",
            "max_fan_out",
            "fan_out",
            "avg_fan_out",
            "avg_calls",
        ),
        "parameter_count": ("avg_parameters", "total", "sum", "max_parameters"),
        "cyclomatic_complexity": ("total", "sum", "max", "average"),
        "cognitive_complexity": ("total", "sum", "max", "average"),
        "nesting_depth": ("total", "sum", "max", "average"),
    }
    _DEFAULT_SCALAR_KEYS: tuple[str, ...] = ("total", "sum")

    @classmethod
    def _extract_scalar_from_metric(cls, metric_name: str, value: Any) -> int | float | None:
        """Extrae un escalar representativo cuando una métrica es escalar o dict."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, dict):
            candidate_keys = cls._METRIC_SCALAR_KEYS.get(metric_name, cls._DEFAULT_SCALAR_KEYS)
            for key in candidate_keys:
                comp = value.get(key)
                if isinstance(comp, (int, float)) and not isinstance(comp, bool):
                    return comp
        return None

    def _extract_key_metrics(self, project_metrics: MetricsResult) -> dict[str, Any]:
        """Extrae métricas clave del proyecto para el resumen."""
        key_metrics: dict[str, Any] = {}

        # Métricas principales a incluir en el resumen
        important_metrics = [
            "cyclomatic_complexity",
            "cognitive_complexity",
            "lines_of_code",
            "parameter_count",
            "fan_in_out",
            "lcom4",
            "nesting_depth",
        ]

        for metric_name in important_metrics:
            if metric_name in project_metrics.metrics:
                value = project_metrics.metrics[metric_name]
                if isinstance(value, dict):
                    scalar = self._extract_scalar_from_metric(metric_name, value)
                    if scalar is not None:
                        key_metrics[metric_name] = scalar
                    else:
                        # Incluir el diccionario completo para métricas complejas sin escalar directo
                        key_metrics[metric_name] = value
                else:
                    key_metrics[metric_name] = value

        return key_metrics

    def _get_top_hot_spots(
        self, results: ProjectAnalysisResult, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Obtiene los hot spots principales del proyecto."""
        from pypex.metrics.thresholds import get_threshold_config

        hot_spots = []

        # Métricas importantes para hot spots
        important_metrics = [
            "cyclomatic_complexity",
            "cognitive_complexity",
            "lines_of_code",
        ]

        threshold_config = get_threshold_config()
        high_thresholds: dict[str, float] = {}
        for metric_name in important_metrics:
            try:
                high_thresholds[metric_name] = float(
                    threshold_config.get_thresholds(metric_name).get("high", 20.0)
                )
            except Exception:
                high_thresholds[metric_name] = 20.0

        for metric_name in important_metrics:
            try:
                entities = self.processor.get_top_entities_by_metric(
                    results,
                    metric_name,
                    limit=limit,
                    entity_types=["function", "method"],
                )

                for entity_info in entities:
                    hot_spots.append(
                        {
                            "metric": metric_name,
                            "entity_name": entity_info["entity_name"],
                            "entity_type": entity_info["entity_type"],
                            "value": entity_info["metric_value"],
                            "file_path": entity_info.get("file_path"),
                            "line_start": entity_info.get("line_start"),
                        }
                    )
            except Exception as e:
                logger.warning(f"No se pudieron obtener hot spots para {metric_name}: {e}")

        # Ordenar por severidad normalizada respecto al umbral 'high' (valor bruto como desempate)
        hot_spots.sort(
            key=lambda x: (
                x["value"] / max(high_thresholds.get(x["metric"], 20.0), 1.0),
                x["value"],
            ),
            reverse=True,
        )
        return hot_spots[:limit]

    def _get_entities_by_metric(
        self, results: ProjectAnalysisResult, metric_name: str, limit: int
    ) -> list[dict[str, Any]]:
        """Obtiene entidades ordenadas por una métrica específica."""
        try:
            return self.processor.get_top_entities_by_metric(
                results,
                metric_name,
                limit=limit,
                entity_types=["function", "method", "class"],
            )
        except Exception as e:
            logger.warning(f"No se pudieron obtener entidades para métrica {metric_name}: {e}")
            return []

    def _generate_aggregated_metrics(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera métricas agregadas por categoría."""
        aggregated: dict[str, dict[str, Any]] = {
            "complexity": {},
            "size": {},
            "coupling": {},
            "cohesion": {},
        }

        # Definir métricas por categoría
        metric_categories = {
            "complexity": [
                "cyclomatic_complexity",
                "cognitive_complexity",
                "nesting_depth",
            ],
            "size": ["lines_of_code", "parameter_count"],
            "coupling": ["fan_in_out"],
            "cohesion": ["lcom4"],
        }

        for category, metrics in metric_categories.items():
            for metric_name in metrics:
                try:
                    aggregation = self.processor.aggregate_metrics(
                        results, metric_name, aggregation_type="sum"
                    )
                    aggregated[category][metric_name] = aggregation
                except Exception as e:
                    logger.warning(f"No se pudo agregar métrica {metric_name}: {e}")

        return aggregated

    def _generate_error_analysis(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera un análisis detallado de errores."""
        all_errors = results.get_all_errors()

        error_analysis: dict[str, Any] = {
            "total_errors": len(all_errors),
            "by_severity": {},
            "by_component": {},
            "by_file": {},
            "error_details": [],
        }

        # Análisis por severidad
        for severity in ErrorSeverity:
            count = len([e for e in all_errors if e.severity == severity])
            error_analysis["by_severity"][severity.value] = count

        # Análisis por componente
        components: dict[str, int] = {}
        for error in all_errors:
            components[error.component] = components.get(error.component, 0) + 1
        error_analysis["by_component"] = components

        # Análisis por archivo
        files: dict[str, int] = {}
        for error in all_errors:
            if error.file_path:
                files[error.file_path] = files.get(error.file_path, 0) + 1
        error_analysis["by_file"] = files

        # Detalles de errores (limitado a los más importantes)
        critical_errors = [e for e in all_errors if e.severity == ErrorSeverity.CRITICAL][:10]
        error_analysis["error_details"] = [self._serialize_error(e) for e in critical_errors]

        return error_analysis

    def _generate_recommendations(
        self,
        quality_report: dict | None,
        advanced_quality_report: dict | None,
    ) -> list[str]:
        """Genera recomendaciones basadas en los reportes de calidad."""
        recommendations = []

        if quality_report and "recommendations" in quality_report:
            recommendations.extend(quality_report["recommendations"])

        if advanced_quality_report and "recommendations" in advanced_quality_report:
            recommendations.extend(advanced_quality_report["recommendations"])

        # Eliminar duplicados manteniendo el orden
        seen = set()
        unique_recommendations = []
        for rec in recommendations:
            if rec not in seen:
                seen.add(rec)
                unique_recommendations.append(rec)

        return unique_recommendations

    def _get_extended_file_metrics(self, file_result: FileAnalysisResult) -> dict[str, Any]:
        """Obtiene métricas extendidas de un archivo."""
        metrics: dict[str, Any] = {
            "entity_count": len(file_result.entities),
            "function_count": len([e for e in file_result.entities if e.entity_type == "function"]),
            "class_count": len([e for e in file_result.entities if e.entity_type == "class"]),
            "method_count": sum(
                len(e.children) for e in file_result.entities if e.entity_type == "class"
            ),
        }

        # Estadísticas de complejidad
        complexities = []
        for entity in file_result.entities:
            complexity = entity.metrics.get_metric_value("cyclomatic_complexity")
            if complexity:
                complexities.append(complexity)

            # Incluir métodos
            for child in entity.children:
                child_complexity = child.metrics.get_metric_value("cyclomatic_complexity")
                if child_complexity:
                    complexities.append(child_complexity)

        if complexities:
            metrics["complexity_stats"] = {
                "average": sum(complexities) / len(complexities),
                "max": max(complexities),
                "min": min(complexities),
                "total": sum(complexities),
            }

        return metrics

    def _analyze_file_dependencies(self, file_result: FileAnalysisResult) -> dict[str, Any]:
        """Analiza las dependencias de un archivo."""
        metrics = file_result.module_metrics.metrics if file_result.module_metrics else {}
        advanced = metrics.get("advanced_coupling", {})
        import_count = (
            advanced["imports_count"]
            if isinstance(advanced, dict) and "imports_count" in advanced
            else (file_result.basic_ast_data or {}).get("import_count", 0)
        )
        analysis = {
            "import_count": import_count,
        }
        for key in ("imports_count", "ce", "ca", "instability", "abstractness"):
            if isinstance(advanced, dict) and key in advanced:
                analysis[key] = advanced[key]
        for key in ("advanced_coupling", "fan_in_out"):
            if key in metrics:
                analysis[key] = metrics[key]
        return analysis

    def _get_complexity_distribution(self, file_result: FileAnalysisResult) -> dict[str, Any]:
        """Obtiene la distribución de complejidad en el archivo."""
        distribution = {"low": 0, "medium": 0, "high": 0, "very_high": 0}

        for entity in file_result.entities:
            complexity = entity.metrics.get_metric_value("cyclomatic_complexity")
            if complexity:
                level = self._classify_complexity(complexity)
                distribution[level] += 1

            # Incluir métodos
            for child in entity.children:
                child_complexity = child.metrics.get_metric_value("cyclomatic_complexity")
                if child_complexity:
                    level = self._classify_complexity(child_complexity)
                    distribution[level] += 1

        return distribution

    def _classify_complexity(self, value: float) -> str:
        """Clasifica un valor de complejidad en categorías."""
        from pypex.metrics.thresholds import get_threshold_config

        thresholds = get_threshold_config().get_thresholds("cyclomatic_complexity")
        if value < thresholds["low"]:
            return "low"
        elif value < thresholds["medium"]:
            return "medium"
        elif value < thresholds["high"]:
            return "high"
        return "very_high"

    def _generate_dependency_analysis(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera análisis de dependencias del proyecto."""
        files = []
        for path, file_result in results.files.items():
            data = self._analyze_file_dependencies(file_result)
            advanced = data.get("advanced_coupling", {})
            fan = data.get("fan_in_out", {})
            ce = data.get("ce", advanced.get("ce", 0) if isinstance(advanced, dict) else 0)
            ca = data.get("ca", advanced.get("ca", 0) if isinstance(advanced, dict) else 0)
            if isinstance(fan, dict):
                fan_out = fan.get("fan_out", fan.get("max_fan_out", fan.get("avg_fan_out", 0)))
            elif isinstance(fan, (int, float)):
                fan_out = fan
            else:
                fan_out = 0
            files.append({"module": str(path), "ce": ce, "ca": ca, "fan_out": fan_out})
        total_ce = sum(item["ce"] for item in files if isinstance(item["ce"], (int, float)))
        total_ca = sum(item["ca"] for item in files if isinstance(item["ca"], (int, float)))
        total_fan_out = sum(
            item["fan_out"] for item in files if isinstance(item["fan_out"], (int, float))
        )
        project_coupling = (
            results.project_metrics.metrics if results.project_metrics is not None else {}
        )
        return {
            "module_count": len(files),
            "project_coupling": {
                key: project_coupling[key]
                for key in ("advanced_coupling", "fan_in_out")
                if key in project_coupling
            },
            "coupling_totals": {"ce": total_ce, "ca": total_ca, "fan_out": total_fan_out},
            "coupling_averages": {
                "ce": total_ce / len(files) if files else 0,
                "ca": total_ca / len(files) if files else 0,
                "fan_out": total_fan_out / len(files) if files else 0,
            },
            "most_coupled_modules": sorted(
                files,
                key=lambda x: x["fan_out"] if isinstance(x["fan_out"], (int, float)) else 0,
                reverse=True,
            )[:5],
        }

    def _generate_pattern_analysis(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera análisis de patrones en el código."""
        patterns: dict[str, list[dict[str, Any]]] = {
            "large_classes": [],
            "long_methods": [],
            "god_classes": [],
        }
        from pypex.metrics.thresholds import get_threshold_config

        thresholds = get_threshold_config()
        long_threshold = thresholds.get_thresholds("lines_of_code")["medium"]
        lcom_high = thresholds.get_thresholds("lcom4")["high"]
        complexity_high = thresholds.get_thresholds("cyclomatic_complexity")["high"]
        size_high = thresholds.get_thresholds("lines_of_code")["high"]
        cbo_high = thresholds.get_thresholds("advanced_coupling")["high"]

        def append_long_method(entity: EntityAnalysisResult, name: str, file_path: str) -> None:
            loc = self._extract_scalar_from_metric(
                "lines_of_code", entity.metrics.metrics.get("lines_of_code")
            )
            if loc is not None and loc > long_threshold:
                patterns["long_methods"].append(
                    {"name": name, "file": file_path, "lines_of_code": loc}
                )

        # Identificar clases grandes
        for file_result in results.files.values():
            if not file_result.was_successful:
                continue

            for entity in file_result.entities:
                if entity.entity_type == "class":
                    method_count = len(entity.children)
                    if method_count > 10:  # Threshold configurable
                        patterns["large_classes"].append(
                            {
                                "name": entity.name,
                                "file": str(file_result.file_path),
                                "method_count": method_count,
                            }
                        )
                    metrics = entity.metrics.metrics
                    lcom = self._extract_scalar_from_metric("lcom4", metrics.get("lcom4"))
                    complexity = (
                        self._extract_scalar_from_metric(
                            "cyclomatic_complexity", metrics.get("cyclomatic_complexity")
                        )
                        or 0
                    )
                    loc = (
                        self._extract_scalar_from_metric(
                            "lines_of_code", metrics.get("lines_of_code")
                        )
                        or 0
                    )
                    coupling = metrics.get("advanced_coupling", {})
                    cbo = coupling.get("cbo", 0) if isinstance(coupling, dict) else 0
                    if (
                        lcom is not None
                        and lcom > lcom_high
                        and (
                            complexity > complexity_high
                            or loc > size_high
                            or method_count > 10
                            or cbo > cbo_high
                        )
                    ):
                        patterns["god_classes"].append(
                            {
                                "name": entity.name,
                                "file": str(file_result.file_path),
                                "lcom4": lcom,
                                "cyclomatic_complexity": complexity,
                                "lines_of_code": loc,
                                "method_count": method_count,
                                "cbo": cbo,
                            }
                        )

                if entity.entity_type in ["function", "method"]:
                    append_long_method(entity, entity.name, str(file_result.file_path))
                for child in entity.children:
                    append_long_method(
                        child, f"{entity.name}.{child.name}", str(file_result.file_path)
                    )

        return patterns

    def _get_thresholds_info(self) -> dict[str, Any]:
        """Obtiene información sobre los thresholds utilizados."""
        try:
            from pypex.metrics.registry import get_registry
            from pypex.metrics.thresholds import get_threshold_config

            threshold_config = get_threshold_config()

            # Obtener thresholds para métricas principales
            thresholds_info: dict[str, Any] = {"active_profile": threshold_config._active_profile}
            for metric_name in get_registry().get_available_metrics():
                try:
                    thresholds = threshold_config.get_thresholds(metric_name)
                    thresholds_info[metric_name] = thresholds
                except Exception:
                    pass

            return thresholds_info
        except Exception:
            return {}

    def _get_quality_level(self, score: float) -> str:
        """Convierte un score numérico a nivel de calidad."""
        if score >= 80:
            return "excellent"
        elif score >= 60:
            return "good"
        elif score >= 40:
            return "fair"
        elif score >= 20:
            return "poor"
        else:
            return "critical"

    def _json_serializer(self, obj):
        """Serializador personalizado para objetos no serializables por defecto."""
        if isinstance(obj, Path):
            return str(obj)
        elif isinstance(obj, set):
            return list(obj)
        elif hasattr(obj, "__dict__"):
            return obj.__dict__
        else:
            return str(obj)

    def _write_json(
        self, json_data: dict[str, Any], output_path: str | Path, pretty_print: bool = True
    ) -> None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(
                json_data,
                f,
                indent=2 if pretty_print else None,
                ensure_ascii=False,
                default=self._json_serializer,
            )

    # Métodos de conveniencia para generar reportes específicos

    def generate_summary(
        self,
        analysis_results: ProjectAnalysisResult,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Genera solo un reporte de resumen y lo retorna."""
        summary = self._generate_summary_report(analysis_results)
        if output_path is not None:
            self._write_json(summary, output_path)
        return summary

    def _serialize_entity_metrics_only(self, entity: EntityAnalysisResult) -> dict[str, Any]:
        """Serializa solo las métricas de una entidad y recursivamente sus hijos."""
        data: dict[str, Any] = {
            "name": entity.name,
            "type": entity.entity_type,
            "metrics": self._serialize_metrics_result(entity.metrics),
        }
        if entity.children:
            data["children"] = [
                self._serialize_entity_metrics_only(child) for child in entity.children
            ]
        return data

    def generate_metrics_only(self, analysis_results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera un reporte que contiene solo las métricas."""
        metrics_report: dict[str, Any] = {
            "pypex_report": {
                "version": "1.0",
                "level": "metrics_only",
                "generated_at": datetime.now().isoformat(),
                "generator": "PyPex JSON Reporter",
            },
            "project": {
                "name": analysis_results.project_name,
                "root_path": str(analysis_results.root_path),
            },
            "project_metrics": self._serialize_metrics_result(analysis_results.project_metrics)
            if analysis_results.project_metrics
            else None,
            "file_metrics": {},
        }

        for file_path, file_result in analysis_results.files.items():
            if file_result.was_successful and file_result.module_metrics:
                metrics_report["file_metrics"][file_path] = {
                    "module_metrics": self._serialize_metrics_result(file_result.module_metrics),
                    "entities": [
                        self._serialize_entity_metrics_only(entity)
                        for entity in file_result.entities
                    ],
                }

        return metrics_report
