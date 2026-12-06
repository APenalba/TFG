"""Helpers compartidos por los reporters para resolver reportes de calidad."""

from __future__ import annotations

from typing import Any

from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

QualityReport = dict[str, Any]

# Métricas que definen los hot spots y abreviatura con la que se muestran
HOT_SPOT_METRICS: dict[str, str] = {
    "cyclomatic_complexity": "CC",
    "cognitive_complexity": "CogC",
    "lines_of_code": "LOC",
}


def resolve_quality_reports(
    processor: Any, results: Any, *, advanced_if_basic_missing_only: bool = False
) -> tuple[QualityReport | None, QualityReport | None]:
    """Calcula (reporte básico, reporte avanzado) una sola vez.

    Si ``advanced_if_basic_missing_only`` es True, el reporte avanzado solo se
    calcula cuando el básico no está disponible.
    """
    quality_report = processor.generate_quality_report(results)
    advanced_quality_report = None
    if not advanced_if_basic_missing_only or quality_report is None:
        advanced_quality_report = processor.generate_detailed_quality_report(results)
    return quality_report, advanced_quality_report


def extract_overall_score(
    quality_report: QualityReport | None, advanced_quality_report: QualityReport | None
) -> float:
    """Obtiene el score global, prefiriendo el reporte básico."""
    if quality_report is not None:
        return float(quality_report.get("overall_quality_score", 0.0))
    if advanced_quality_report is not None:
        return float(advanced_quality_report.get("overall_score", 0.0))
    return 0.0


def collect_unique_recommendations(
    quality_report: QualityReport | None, advanced_quality_report: QualityReport | None
) -> list[str]:
    """Une las recomendaciones de ambos reportes sin duplicados, en orden."""
    recommendations: list[str] = []
    for report in (quality_report, advanced_quality_report):
        if report and "recommendations" in report:
            recommendations.extend(report["recommendations"])
    return list(dict.fromkeys(recommendations))


def get_quality_level(score: float) -> str:
    """Convierte un score numérico a nivel de calidad (minúsculas)."""
    if score >= 80:
        return "excellent"
    if score >= 60:
        return "good"
    if score >= 40:
        return "fair"
    if score >= 20:
        return "poor"
    return "critical"


def rank_hot_spots(processor: Any, results: Any, limit: int = 5) -> list[dict[str, Any]]:
    """Funciones y métodos más problemáticos, una entrada por entidad.

    La severidad de cada métrica es su valor normalizado por el umbral ``high`` del
    perfil activo, de modo que las líneas de código no eclipsan a la complejidad.
    Si una entidad destaca en varias métricas aparece una sola vez: ``metric`` y
    ``value`` son los de su métrica más severa y ``metrics`` recoge todas las
    destacadas, de más a menos severa.

    Args:
        processor: ``ResultsProcessor`` con ``get_top_entities_by_metric``.
        results: Resultados del análisis del proyecto.
        limit: Número máximo de entidades.

    Returns:
        Lista de dicts con ``entity_name``, ``entity_type``, ``file_path``,
        ``line_start``, ``metric``, ``value`` y ``metrics``.
    """
    from pypex.metrics.thresholds import get_threshold_config

    threshold_config = get_threshold_config()
    high: dict[str, float] = {}
    for metric_name in HOT_SPOT_METRICS:
        try:
            high[metric_name] = max(
                float(threshold_config.get_thresholds(metric_name).get("high", 20.0)), 1.0
            )
        except Exception:
            high[metric_name] = 20.0

    def severity(item: tuple[str, float]) -> tuple[float, float]:
        metric_name, value = item
        return (value / high[metric_name], value)

    grouped: dict[tuple[Any, Any, str], dict[str, Any]] = {}
    for metric_name in HOT_SPOT_METRICS:
        try:
            entities = processor.get_top_entities_by_metric(
                results, metric_name, limit=limit, entity_types=["function", "method"]
            )
        except Exception as e:
            logger.warning(f"No se pudieron obtener hot spots para {metric_name}: {e}")
            continue
        for info in entities:
            key = (info.get("file_path"), info.get("line_start"), info["entity_name"])
            spot = grouped.setdefault(
                key,
                {
                    "entity_name": info["entity_name"],
                    "entity_type": info["entity_type"],
                    "file_path": info.get("file_path"),
                    "line_start": info.get("line_start"),
                    "metrics": {},
                },
            )
            spot["metrics"][metric_name] = info["metric_value"]

    ranked: list[tuple[tuple[float, float], dict[str, Any]]] = []
    for spot in grouped.values():
        ordered = sorted(spot["metrics"].items(), key=severity, reverse=True)
        metric_name, value = ordered[0]
        ranked.append(
            (
                severity(ordered[0]),
                {"metric": metric_name, "value": value, **spot, "metrics": dict(ordered)},
            )
        )
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [spot for _, spot in ranked[:limit]]
