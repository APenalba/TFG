"""Scores de calidad y reportes de calidad básico y detallado.

Ambos scores parten de la misma base: el porcentaje de entidades (funciones, métodos y
clases) sin problemas, menos una penalización por errores críticos y archivos que no se
han podido analizar. El básico cuenta 1
por entidad con alguna métrica en HIGH; el detallado pondera cada entidad por el nivel
más grave que alcanza.
"""

from typing import Any

from pypex.core._problems import entities_above_threshold, find_problematic_entities
from pypex.core._recommendations import generate_recommendations
from pypex.core._thresholds import quality_thresholds, registered_metrics
from pypex.core.results import EntityAnalysisResult, ErrorSeverity, ProjectAnalysisResult
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Peso de una entidad en el score avanzado según su nivel más grave: HIGH (``>= medium``)
# o VERY_HIGH (``>= high``)
HIGH_SEVERITY_WEIGHT = 0.5
VERY_HIGH_SEVERITY_WEIGHT = 1.0

# Nivel de umbral del análisis básico. ``ThresholdConfig.get_thresholds()`` ya escala los
# umbrales según el perfil activo (strict < normal < permissive).
BASIC_THRESHOLD_LEVEL = "medium"

# Entidades más problemáticas que se detallan por métrica en el análisis avanzado
_TOP_PROBLEMATIC_LIMIT = 5


def unique_entities(
    problematic: dict[str, list[EntityAnalysisResult]],
) -> dict[int, EntityAnalysisResult]:
    """Entidades problemáticas sin repetir (una entidad puede fallar en varias métricas)."""
    return {id(entity): entity for entities in problematic.values() for entity in entities}


def count_entities(results: ProjectAnalysisResult) -> int:
    """Funciones, métodos y clases de los archivos analizados con éxito.

    Cuenta las entidades anidadas a cualquier profundidad (clases internas, sus
    métodos...), las mismas que recorren las búsquedas de entidades problemáticas.
    """
    return sum(
        sum(1 for _entity in file.iter_entities())
        for file in results.files.values()
        if file.was_successful
    )


def count_critical_errors(results: ProjectAnalysisResult) -> int:
    """Errores de análisis con severidad crítica."""
    return sum(1 for error in results.get_all_errors() if error.severity == ErrorSeverity.CRITICAL)


def count_fatal_problems(results: ProjectAnalysisResult) -> int:
    """Errores críticos más archivos fallidos sin error crítico propio.

    Un archivo que no se ha podido analizar (p. ej. por un error de sintaxis, que se
    registra con severidad ERROR) no aporta entidades, así que sus problemas no se
    reflejan en la base del score. Los archivos que ya tienen un error crítico no se
    cuentan dos veces.
    """
    failed_without_critical = sum(
        1
        for file in results.files.values()
        if not file.was_successful
        and not any(error.severity == ErrorSeverity.CRITICAL for error in file.errors)
    )
    return count_critical_errors(results) + failed_without_critical


def entity_score(results: ProjectAnalysisResult, penalized_entities: float) -> float:
    """Score 0-100 a partir del número (ponderado) de entidades con problemas.

    ``100 * (1 - penalizadas / entidades)`` menos 10 puntos por error crítico o
    archivo que no se ha podido analizar (máximo 50, ver ``count_fatal_problems``).
    Sin entidades el score base es 100, pero la penalización se aplica igualmente: un
    proyecto en el que todos los archivos fallan (p. ej. por errores de sintaxis) no
    puede obtener la puntuación máxima.
    """
    total_entities = count_entities(results)
    if total_entities == 0:
        base_score = 100.0
    else:
        base_score = max(0.0, 100 - (penalized_entities / total_entities * 100))
    error_penalty = min(count_fatal_problems(results) * 10, 50)
    return max(0.0, base_score - error_penalty)


def calculate_quality_score(
    results: ProjectAnalysisResult,
    problematic: dict[str, list[EntityAnalysisResult]],
) -> float:
    """Calcula un score de calidad simple (0-100).

    Es el porcentaje de entidades (funciones, métodos y clases) sin ninguna métrica
    en nivel HIGH, menos una penalización por errores críticos. Una entidad con
    varias métricas altas cuenta una sola vez: así el score no depende de cuántas
    métricas estén activas.

    El análisis avanzado (``detailed_quality_report``) usa la misma base pero pondera
    cada entidad por la gravedad de su peor métrica.
    """
    return entity_score(results, len(unique_entities(problematic)) * VERY_HIGH_SEVERITY_WEIGHT)


# --- Análisis básico -----------------------------------------------------------------


def basic_quality_report(results: ProjectAnalysisResult, threshold_profile: str) -> dict[str, Any]:
    """Reporte de calidad básico: entidades que alcanzan el umbral ``medium`` del perfil."""
    thresholds = quality_thresholds(BASIC_THRESHOLD_LEVEL)
    problematic = find_problematic_entities(results, thresholds, BASIC_THRESHOLD_LEVEL)
    return {
        "analysis_type": "basic",
        "threshold_profile": threshold_profile,
        "threshold_level": BASIC_THRESHOLD_LEVEL,
        **_basic_scores(results, problematic),
        **_error_summary(results),
        "recommendations": generate_recommendations(problematic),
    }


def _basic_scores(
    results: ProjectAnalysisResult, problematic: dict[str, list[EntityAnalysisResult]]
) -> dict[str, Any]:
    """Score básico y conteos de entidades problemáticas (por métrica y distintas)."""
    unique_problematic = len(unique_entities(problematic))
    logger.debug(f"Encontradas {unique_problematic} entidades problemáticas distintas")

    quality_score = calculate_quality_score(results, problematic)
    logger.info(f"Puntuación de calidad calculada: {quality_score:.2f}")

    return {
        "overall_quality_score": quality_score,
        "total_entities": count_entities(results),
        "problematic_entities": {metric: len(entities) for metric, entities in problematic.items()},
        "unique_problematic_entities": unique_problematic,
    }


def _error_summary(results: ProjectAnalysisResult) -> dict[str, int]:
    """Archivos con fallos o errores y número de errores críticos."""
    return {
        "files_with_issues": sum(
            1 for file in results.files.values() if not file.was_successful or file.errors
        ),
        "critical_errors": count_critical_errors(results),
    }


# --- Análisis detallado --------------------------------------------------------------


class _SeverityTally:
    """Entidades distintas (por identidad) en VERY_HIGH y en HIGH o superior."""

    def __init__(self) -> None:
        self.very_high: dict[int, EntityAnalysisResult] = {}
        self.high: dict[int, EntityAnalysisResult] = {}

    def add(self, very_high: list[dict[str, Any]], high: list[dict[str, Any]]) -> None:
        """Registra las entidades de una métrica en VERY_HIGH y en HIGH o superior."""
        self.very_high.update((id(info["entity"]), info["entity"]) for info in very_high)
        self.high.update((id(info["entity"]), info["entity"]) for info in high)

    def penalized_entities(self) -> float:
        """Entidades ponderadas por su peor nivel: 1 en VERY_HIGH y 0.5 solo en HIGH."""
        high_only = self.high.keys() - self.very_high.keys()
        return (
            len(self.very_high) * VERY_HIGH_SEVERITY_WEIGHT + len(high_only) * HIGH_SEVERITY_WEIGHT
        )


def detailed_quality_report(
    results: ProjectAnalysisResult, threshold_profile: str
) -> dict[str, Any]:
    """Reporte de calidad detallado con el análisis de cada métrica registrada.

    El score (``overall_score``) cuenta cada entidad una sola vez, ponderada por el
    nivel más grave que alcanza en alguna métrica: 1 si llega a VERY_HIGH
    (``valor >= high``) y 0.5 si su peor nivel es HIGH (``valor >= medium``). Es la
    misma base que el score básico (que cuenta 1 por entidad en HIGH o superior),
    así que con los mismos umbrales nunca es menor que él y coinciden cuando todos
    los problemas son graves. ``total_problems`` es el número de entidades
    distintas con alguna métrica en VERY_HIGH.
    """
    metrics_analysis, tally = _analyze_metrics(results)
    return {
        "analysis_type": "advanced",
        "threshold_profile": threshold_profile,
        "threshold_level": "high",
        "overall_score": entity_score(results, tally.penalized_entities()),
        "total_entities_analyzed": count_entities(results),
        "metrics_analysis": metrics_analysis,
        "total_problems": len(tally.very_high),
        "recommendations": generate_recommendations(_high_counts(metrics_analysis)),
    }


def _analyze_metrics(
    results: ProjectAnalysisResult,
) -> tuple[dict[str, dict[str, Any]], _SeverityTally]:
    """Análisis de cada métrica registrada y entidades distintas por nivel."""
    from pypex.metrics import get_registry

    registry = get_registry()
    tally = _SeverityTally()
    metrics_analysis: dict[str, dict[str, Any]] = {}
    for metric_name in registered_metrics():
        metrics_analysis[metric_name] = _analyze_metric(results, registry, metric_name, tally)
    return metrics_analysis, tally


def _analyze_metric(
    results: ProjectAnalysisResult, registry: Any, metric_name: str, tally: _SeverityTally
) -> dict[str, Any]:
    """Entidades en HIGH/VERY_HIGH de una métrica y sus casos más graves.

    Un fallo al evaluar la métrica queda registrado como ``{"error": mensaje}``.
    """
    try:
        metric = registry.get_metric(metric_name)
        very_high = entities_above_threshold(results, metric_name, "high")
        high = entities_above_threshold(results, metric_name, "medium")
        analysis = {
            "high_complexity_entities": len(very_high),
            "medium_complexity_entities": len(high),
            "top_problematic": [
                _describe_problem(metric, info)
                for info in very_high[:_TOP_PROBLEMATIC_LIMIT]
                if info["metric_value"] is not None
            ],
        }
        tally.add(very_high, high)
    except Exception as e:
        analysis = {"error": str(e)}
    return analysis


def _describe_problem(metric: Any, info: dict[str, Any]) -> dict[str, Any]:
    """Descripción de una entidad problemática para el reporte detallado."""
    entity = info["entity"]
    return {
        "entity": entity.name,
        "type": entity.entity_type,
        "value": info["metric_value"],
        "interpretation": _interpret(metric, info["metric_value"], entity.entity_type),
        "file": info["file_path"],
    }


def _interpret(metric: Any, value: float, entity_type: str | None = None) -> str:
    """Interpretación del valor según la métrica, o ``"N/A"`` si no se puede obtener.

    El tipo de entidad permite a las métricas con escalas propias por tipo (p. ej.
    líneas de código de una clase) interpretar el valor con los umbrales adecuados.
    """
    try:
        interpretation: str = metric.interpret(float(value), entity_type=entity_type)
    except Exception:
        interpretation = "N/A"
    return interpretation


def _high_counts(metrics_analysis: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Entidades en VERY_HIGH de cada métrica analizada sin error."""
    return {
        metric: analysis["high_complexity_entities"]
        for metric, analysis in metrics_analysis.items()
        if "high_complexity_entities" in analysis
    }
