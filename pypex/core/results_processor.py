"""Procesador avanzado para análisis y agregación de resultados de análisis PyPex.

Este módulo implementa funcionalidades avanzadas para procesamiento de resultados
de análisis de código, incluyendo agregación de métricas, detección de problemas,
generación de reportes de calidad y recomendaciones automáticas.

``ResultsProcessor`` es una fachada sobre módulos internos con una responsabilidad
cada uno:

* ``_metric_values``: valor escalar de una métrica en una entidad.
* ``_thresholds``: umbrales por nivel, perfil y tipo de entidad.
* ``_problems``: entidades que alcanzan los umbrales.
* ``_quality_reports``: scores y reportes de calidad básico y detallado.
* ``_recommendations``: nombres de las métricas y recomendaciones.
* ``_aggregation``: agregación de métricas y estadísticas de proyecto.

Classes:
    ResultsProcessor: Procesador principal para análisis de resultados

Note:
    Es independiente del motor de métricas específico y utiliza umbrales
    configurables para identificar entidades problemáticas y generar reportes.
"""

from collections.abc import Callable, Iterable
from typing import Any

from pypex.core import _aggregation, _problems, _quality_reports
from pypex.core._metric_values import extract_metric_scalar
from pypex.core._recommendations import METRIC_LABELS
from pypex.core.results import EntityAnalysisResult, ProjectAnalysisResult
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger

__all__ = ["METRIC_LABELS", "ResultsProcessor"]

logger = get_logger(__name__)


def _entity_types_or_default(entity_types: list[str] | None) -> Iterable[str]:
    """``entity_types`` tal cual (aunque sea una lista vacía) o, si es None, los de defecto."""
    return entity_types if entity_types is not None else _aggregation.DEFAULT_ENTITY_TYPES


class ResultsProcessor:
    """Procesador avanzado para agregación y análisis de resultados de análisis.

    Esta clase proporciona funcionalidades completas para procesar y analizar
    los resultados de análisis de código, incluyendo agregación de métricas,
    identificación de problemas y generación de reportes detallados.

    El procesador utiliza umbrales configurables para clasificar entidades
    como problemáticas y generar recomendaciones automáticas para mejoras.
    También calcula puntuaciones de calidad y genera estadísticas de rendimiento.

    Attributes:
        aggregation_functions: Diccionario de funciones de agregación disponibles
        config: Configuración del sistema cargada

    Example:
        >>> processor = ResultsProcessor()
        >>> metrics = processor.aggregate_metrics(
        ...     results, "cyclomatic_complexity", "avg"
        ... )
        >>> report = processor.generate_quality_report(results)
        >>> print(f"Puntuación de calidad: {report['quality_score']}")
    """

    def __init__(self):
        self.aggregation_functions = _aggregation.default_aggregation_functions()
        self.config = get_config()

        logger.debug(
            f"ResultsProcessor inicializado con {len(self.aggregation_functions)} funciones de agregación"
        )
        logger.debug(f"Configuración cargada: threshold_profile={self._threshold_profile()}")

    def _threshold_profile(self) -> str:
        """Perfil de umbrales configurado (``strict``, ``normal`` o ``permissive``)."""
        profile: str = self.config.get("thresholds_profile", "normal")
        return profile

    def aggregate_metrics(
        self,
        results: ProjectAnalysisResult,
        metric_name: str,
        aggregation_type: str = "sum",
        entity_types: list[str] | None = None,
    ) -> dict[str, float]:
        """Agrega métricas a través de entidades del proyecto."""
        logger.debug(f"Agregando métricas '{metric_name}' usando tipo '{aggregation_type}'")

        if aggregation_type not in self.aggregation_functions:
            logger.error(f"Tipo de agregación no soportado: {aggregation_type}")
            raise ValueError(f"Tipo de agregación no soportado: {aggregation_type}")

        return _aggregation.aggregate_metrics(
            results,
            metric_name,
            self.aggregation_functions[aggregation_type],
            _entity_types_or_default(entity_types),
        )

    @staticmethod
    def find_problematic_entities(
        results: ProjectAnalysisResult,
        thresholds: dict[str, float],
        threshold_level: str | None = None,
    ) -> dict[str, list[EntityAnalysisResult]]:
        """Encuentra entidades que alcanzan los umbrales (``valor >= umbral``).

        Args:
            results: Resultados del análisis.
            thresholds: Umbral por métrica.
            threshold_level: Nivel del que proceden los umbrales (``"medium"``...). Si se
                indica, las métricas con escala propia por tipo de entidad (p. ej. las
                líneas de código de una clase) usan el umbral de ese nivel para su tipo.
        """
        return _problems.find_problematic_entities(results, thresholds, threshold_level)

    @staticmethod
    def get_metric_scalar(entity: EntityAnalysisResult, metric_name: str) -> float | None:
        """Valor escalar de ``metric_name`` en ``entity`` (el que se compara con los umbrales)."""
        return extract_metric_scalar(entity, metric_name)

    @staticmethod
    def build_issue_classifier() -> Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]]:
        """Devuelve una función que lista las métricas altas de una entidad.

        Usa la misma frontera que los scores con el perfil activo: ``"high"`` si el
        valor alcanza el umbral ``medium`` de su tipo de entidad y ``"very_high"`` si
        alcanza el ``high``. Las clases solo se evalúan con las métricas de clase.
        Los umbrales se resuelven una sola vez por métrica y tipo de entidad.
        """
        return _problems.build_issue_classifier()

    def generate_quality_report(self, results: ProjectAnalysisResult) -> dict[str, Any] | None:
        """Genera un reporte de calidad basado en el threshold profile configurado.

        Returns:
            None si el profile no requiere este tipo de análisis, Dict con el reporte en caso contrario.
        """
        threshold_profile = self._threshold_profile()
        logger.debug(f"Generando reporte de calidad con profile: {threshold_profile}")

        if threshold_profile == "strict":
            logger.debug("Profile 'strict' detectado - saltando análisis básico")
            return None
        return _quality_reports.basic_quality_report(results, threshold_profile)

    def generate_detailed_quality_report(
        self, results: ProjectAnalysisResult
    ) -> dict[str, Any] | None:
        """Genera un reporte de calidad detallado basado en el threshold profile configurado.

        El score (``overall_score``) cuenta cada entidad una sola vez, ponderada por el
        nivel más grave que alcanza en alguna métrica: 1 si llega a VERY_HIGH
        (``valor >= high``) y 0.5 si su peor nivel es HIGH (``valor >= medium``). Es la
        misma base que el score básico (que cuenta 1 por entidad en HIGH o superior),
        así que con los mismos umbrales nunca es menor que él y coinciden cuando todos
        los problemas son graves. ``total_problems`` es el número de entidades
        distintas con alguna métrica en VERY_HIGH.

        Returns:
            None si el profile no requiere este tipo de análisis, Dict con el reporte en caso contrario.
        """
        threshold_profile = self._threshold_profile()
        # Profile permissive solo usa análisis básico, con umbrales más altos (x1.5)
        if threshold_profile == "permissive":
            return None
        return _quality_reports.detailed_quality_report(results, threshold_profile)

    @staticmethod
    def create_project_report(results: ProjectAnalysisResult) -> dict[str, dict[str, int]]:
        """Genera distribuciones y totales del proyecto para los reportes.

        - file_size_distribution: ficheros small (<100 líneas), medium (100-500)
          y large (>500).
        - complexity_distribution: funciones y métodos clasificados según los
          umbrales "low" y "medium" de la complejidad ciclomática.
        - totals: suma de complejidad ciclomática y cognitiva de funciones y
          métodos, y líneas de código del proyecto.
        """
        return _aggregation.project_report(results)

    @staticmethod
    def create_performance_report(results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera un reporte de rendimiento del análisis."""
        return _aggregation.performance_report(results)

    @staticmethod
    def get_top_entities_by_metric(
        results: ProjectAnalysisResult,
        metric_name: str,
        limit: int = 10,
        entity_types: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Obtiene las entidades con los valores más altos para una métrica específica."""
        return _aggregation.top_entities_by_metric(
            results, metric_name, limit, _entity_types_or_default(entity_types)
        )

    @staticmethod
    def get_entities_by_threshold_level(
        results: ProjectAnalysisResult,
        metric_name: str,
        level: str = "high",  # "low", "medium", "high", "very_high"
        profile: str | None = None,
    ) -> list[EntityAnalysisResult]:
        """Obtiene entidades que superan un nivel específico de threshold para una métrica.

        Los umbrales respetan el perfil activo (``strict``/``normal``/``permissive``)
        salvo que se indique ``profile`` explícitamente. Las clases solo se evalúan con
        métricas propias de clase.
        """
        return [
            info["entity"]
            for info in _problems.entities_above_threshold(results, metric_name, level, profile)
        ]
