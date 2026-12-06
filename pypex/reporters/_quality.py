"""Helpers compartidos por los reporters para resolver reportes de calidad."""

from __future__ import annotations

from typing import Any

QualityReport = dict[str, Any]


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
