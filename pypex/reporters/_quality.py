"""Helpers compartidos por los reporters para resolver reportes de calidad."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

QualityReport = dict[str, Any]
# Clasificador de ``ResultsProcessor.build_issue_classifier``: métricas altas de una entidad
IssueClassifier = Callable[[Any], dict[str, tuple[float, str]]]

# Métricas que definen los hot spots (su abreviatura sale de ``_labels``)
HOT_SPOT_METRICS: tuple[str, ...] = (
    "cyclomatic_complexity",
    "cognitive_complexity",
    "lines_of_code",
)

# Nivel de calidad de una puntuación que no es un número finito
UNKNOWN_QUALITY = "unknown"

# Puntuación mínima de cada nivel de calidad, de mejor a peor
_QUALITY_FLOORS: tuple[tuple[int, str], ...] = (
    (80, "excellent"),
    (60, "good"),
    (40, "fair"),
    (20, "poor"),
)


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


def is_finite_number(value: Any) -> bool:
    """Número real utilizable: ``int`` o ``float`` finito, nunca ``bool``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def finite_or_none(value: Any) -> int | float | None:
    """``value`` si es un número finito (no booleano); None en otro caso."""
    return value if is_finite_number(value) else None


def as_int(value: Any, default: int = 0) -> int:
    """Entero de un número finito; ``default`` para NaN, infinitos, booleanos u otros."""
    return int(value) if is_finite_number(value) else default


def extract_overall_score(
    quality_report: QualityReport | None, advanced_quality_report: QualityReport | None
) -> float:
    """Obtiene el score global, prefiriendo el reporte básico.

    Un score que no es un número finito (NaN, infinito, booleano...) se devuelve como
    ``nan``: su nivel es ``unknown`` y nunca se confunde con ``critical``.
    """
    if quality_report is not None:
        return _score_value(quality_report.get("overall_quality_score", 0.0))
    if advanced_quality_report is not None:
        return _score_value(advanced_quality_report.get("overall_score", 0.0))
    return 0.0


def _score_value(value: Any) -> float:
    return float(value) if is_finite_number(value) else math.nan


def format_score(score: Any) -> str:
    """Score con un decimal, o ``N/D`` si no es un número finito."""
    return f"{float(score):.1f}" if is_finite_number(score) else "N/D"


def select_recommendations(
    quality_report: QualityReport | None, advanced_quality_report: QualityReport | None
) -> list[str]:
    """Recomendaciones del reporte que da la puntuación, sin duplicados y en orden.

    Es la misma selección en consola, JSON y HTML: el reporte básico si existe y, si
    no, el avanzado. Mezclar los dos repetía cada métrica con recuentos distintos
    (umbral ``medium`` frente a ``high``).
    """
    report = quality_report if quality_report is not None else advanced_quality_report
    if not report:
        return []
    raw = report.get("recommendations") or []
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        return []
    return list(dict.fromkeys(str(item) for item in raw if item))


def finite_issue_classifier(processor: Any) -> IssueClassifier:
    """``processor.build_issue_classifier()`` sin alertas de valores no finitos.

    Un NaN o un infinito no es una métrica alta: es un dato inválido. Consola y HTML
    usan este mismo clasificador, así que cuentan las mismas entidades con alertas.
    """
    classify = processor.build_issue_classifier()

    def finite(entity: Any) -> dict[str, tuple[float, str]]:
        return {
            name: issue for name, issue in classify(entity).items() if is_finite_number(issue[0])
        }

    return finite


def get_quality_level(score: float) -> str:
    """Convierte un score numérico a nivel de calidad (minúsculas).

    NaN, infinitos, booleanos y valores no numéricos dan ``unknown``.
    """
    if not is_finite_number(score):
        return UNKNOWN_QUALITY
    return next((level for floor, level in _QUALITY_FLOORS if score >= floor), "critical")


def threshold_band(value: float, thresholds: Mapping[str, float]) -> int:
    """Banda de ``value``: 0 (< low), 1 (< medium), 2 (< high) o 3 (resto).

    Los valores que no son números finitos deben filtrarse antes (``is_finite_number``).
    """
    limits = ("low", "medium", "high")
    return next((band for band, key in enumerate(limits) if value < thresholds[key]), len(limits))


def metric_scalar(value: Any, keys: tuple[str, ...]) -> int | float | None:
    """Escalar de una métrica: ella misma, o el primer componente numérico finito de ``keys``."""
    candidates = [value.get(key) for key in keys] if isinstance(value, dict) else [value]
    return next((item for item in candidates if is_finite_number(item)), None)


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
    high = _high_thresholds()

    def severity(item: tuple[str, float]) -> tuple[float, float]:
        metric_name, value = item
        return (value / high[metric_name], value)

    ranked: list[tuple[tuple[float, float], dict[str, Any]]] = []
    for spot in _group_hot_spots(processor, results, limit):
        if not spot["metrics"]:
            continue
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


def _high_thresholds() -> dict[str, float]:
    """Umbral ``high`` (mínimo 1) de cada métrica de hot spots en el perfil activo."""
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
    return high


def _group_hot_spots(processor: Any, results: Any, limit: int) -> list[dict[str, Any]]:
    """Reúne en una entrada por entidad los rankings de cada métrica de hot spots."""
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
            value = info.get("metric_value")
            if is_finite_number(value):
                spot["metrics"][metric_name] = value
    return list(grouped.values())
