"""JSON Reporter para PyPex - Genera reportes estructurados en formato JSON.

Este módulo proporciona funcionalidad para exportar los resultados del análisis
de PyPex en formato JSON con diferentes niveles de detalle y configuraciones.

El contenido se construye en ``_json_sections`` (niveles de detalle) y
``_json_analysis`` (análisis derivados).
"""

import json
import os
from pathlib import Path
from typing import Any

from pypex.core.results import ProjectAnalysisResult
from pypex.core.results_processor import ResultsProcessor
from pypex.reporters import _json_analysis as analysis
from pypex.reporters import _json_sections as sections
from pypex.reporters._quality import rank_hot_spots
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
        return sections.summary_report(self.processor, results)

    def _generate_detailed_report(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """
        Genera un reporte detallado con métricas por archivo y entidad.

        Args:
            results: Resultados del análisis del proyecto

        Returns:
            Dict con información detallada
        """
        return sections.detailed_report(self.processor, results)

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
                sections.extend_file_detail(
                    full_report["files"][file_path], file_result, include_ast
                )

        # Análisis de dependencias del proyecto
        full_report["dependency_analysis"] = analysis.dependency_analysis(results)

        # Análisis de tendencias y patrones
        full_report["pattern_analysis"] = analysis.pattern_analysis(results)

        # Configuración utilizada
        full_report["analysis_configuration"] = {
            "config": self.config.get_all() if hasattr(self.config, "get_all") else self.config,
            "thresholds_used": analysis.thresholds_info(),
        }

        return full_report

    def _get_top_hot_spots(
        self, results: ProjectAnalysisResult, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Obtiene los hot spots principales del proyecto (una entrada por entidad)."""
        return rank_hot_spots(self.processor, results, limit)

    def _get_entities_by_metric(
        self, results: ProjectAnalysisResult, metric_name: str, limit: int
    ) -> list[dict[str, Any]]:
        """Obtiene entidades ordenadas por una métrica específica."""
        return sections.entities_by_metric(self.processor, results, metric_name, limit)

    _extract_key_metrics = staticmethod(sections.key_metrics)
    _analyze_file_dependencies = staticmethod(analysis.file_dependencies)
    _generate_dependency_analysis = staticmethod(analysis.dependency_analysis)
    _generate_pattern_analysis = staticmethod(analysis.pattern_analysis)
    _classify_complexity = staticmethod(analysis.classify_complexity)
    _json_serializer = staticmethod(analysis.json_default)
    _sanitize = staticmethod(analysis.strict_json)

    @classmethod
    def _dump_options(cls, pretty_print: bool) -> dict[str, Any]:
        """Opciones comunes de ``json.dump``/``json.dumps``: siempre JSON estricto."""
        return {
            "indent": 2 if pretty_print else None,
            "ensure_ascii": False,
            "allow_nan": False,
            "default": cls._json_serializer,
        }

    @classmethod
    def to_json(cls, json_data: Any, pretty_print: bool = True) -> str:
        """Serializa ``json_data`` a texto JSON estricto (RFC 8259).

        Los ``NaN`` e infinitos se escriben como ``null`` y las rutas y conjuntos se
        convierten con el mismo serializador que los reportes escritos a disco.
        """
        return json.dumps(cls._sanitize(json_data), **cls._dump_options(pretty_print))

    def _write_json(
        self, json_data: dict[str, Any], output_path: str | Path, pretty_print: bool = True
    ) -> None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(self._sanitize(json_data), f, **self._dump_options(pretty_print))

    # Métodos de conveniencia para generar reportes específicos

    def generate_summary(
        self,
        analysis_results: ProjectAnalysisResult,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Genera solo un reporte de resumen y lo retorna.

        El diccionario devuelto ya está saneado (``NaN``/infinitos como ``None``), así
        que coincide con lo que se escribe en ``output_path``.
        """
        summary: dict[str, Any] = self._sanitize(self._generate_summary_report(analysis_results))
        if output_path is not None:
            self._write_json(summary, output_path)
        return summary

    @staticmethod
    def generate_metrics_only(analysis_results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera un reporte que contiene solo las métricas."""
        return sections.metrics_only_report(analysis_results)
