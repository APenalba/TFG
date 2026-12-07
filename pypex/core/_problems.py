"""Detección de entidades problemáticas: las que alcanzan los umbrales de sus métricas.

Todas las comprobaciones usan la misma frontera que ``interpret`` (``valor >= umbral``) y
evalúan las clases solo con las métricas propias de clase: la complejidad de sus métodos
ya se evalúa en cada método.
"""

from collections.abc import Callable
from typing import Any

from pypex.core._metric_values import (
    aggregation_entity_type,
    extract_metric_scalar,
    is_evaluated,
    iter_successful_entities,
)
from pypex.core._thresholds import entity_threshold, entity_threshold_resolver, registered_metrics
from pypex.core.results import EntityAnalysisResult, ProjectAnalysisResult


class ThresholdChecker:
    """Acumula, por métrica, las entidades que alcanzan su umbral.

    Attributes:
        thresholds: Umbral por métrica.
        threshold_level: Nivel del que proceden los umbrales (``"medium"``...). Si se
            indica, las métricas con escala propia por tipo de entidad (p. ej. las líneas
            de código de una clase) usan el umbral de ese nivel para su tipo, resuelto
            una sola vez por métrica y tipo.
        problematic: Entidades que alcanzan el umbral, por métrica.
    """

    def __init__(self, thresholds: dict[str, float], threshold_level: str | None = None):
        self.thresholds = thresholds
        self.threshold_level = threshold_level
        self.problematic: dict[str, list[EntityAnalysisResult]] = {
            metric: [] for metric in thresholds
        }
        self._threshold_cache: dict[tuple[str, str | None], float] = {}

    def check(self, entity: EntityAnalysisResult) -> None:
        """Añade ``entity`` a las métricas cuyo umbral alcanza."""
        for metric_name, threshold in self.thresholds.items():
            if self._reaches_threshold(entity, metric_name, threshold):
                self.problematic[metric_name].append(entity)

    def _reaches_threshold(
        self, entity: EntityAnalysisResult, metric_name: str, default: float
    ) -> bool:
        """Indica si el valor de ``metric_name`` en ``entity`` alcanza su umbral."""
        if not is_evaluated(entity, metric_name):
            return False
        value = extract_metric_scalar(entity, metric_name)
        return value is not None and value >= self._threshold_for(entity, metric_name, default)

    def _threshold_for(
        self, entity: EntityAnalysisResult, metric_name: str, default: float
    ) -> float:
        """Umbral aplicable a ``entity``: el de su tipo si hay nivel, o ``default``."""
        if self.threshold_level is None:
            return default
        key = (metric_name, aggregation_entity_type(entity))
        if key not in self._threshold_cache:
            self._threshold_cache[key] = entity_threshold(
                metric_name, key[1], self.threshold_level, default
            )
        return self._threshold_cache[key]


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
    checker = ThresholdChecker(thresholds, threshold_level)
    for _file_path, entity in iter_successful_entities(results):
        checker.check(entity)
    return checker.problematic


def entities_above_threshold(
    results: ProjectAnalysisResult,
    metric_name: str,
    level: str = "high",
    profile: str | None = None,
) -> list[dict[str, Any]]:
    """Entidades que alcanzan el umbral de ``level`` junto con el archivo donde están.

    Las clases solo se evalúan con métricas propias de clase. Con el perfil activo
    (``profile`` None), las clases usan el umbral de su tipo en las métricas con
    escala propia (p. ej. líneas de código), como en ``find_problematic_entities``.

    Args:
        results: Resultados del análisis del proyecto
        metric_name: Nombre de la métrica a evaluar
        level: Nivel de threshold ("low", "medium", "high", "very_high")
        profile: Perfil de umbrales (None para usar el perfil activo)

    Returns:
        Lista de diccionarios ``{entity, file_path, metric_value}``, de mayor a menor
        valor de la métrica
    """
    threshold_for = entity_threshold_resolver(metric_name, level, profile)
    entities_with_file: list[dict[str, Any]] = []

    for file_path, entity in iter_successful_entities(results):
        if not is_evaluated(entity, metric_name):
            continue
        value = extract_metric_scalar(entity, metric_name)
        if value is not None and value >= threshold_for(entity):
            entities_with_file.append(
                {"entity": entity, "file_path": file_path, "metric_value": value}
            )

    entities_with_file.sort(key=lambda x: x["metric_value"], reverse=True)
    return entities_with_file


def build_issue_classifier() -> Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]]:
    """Devuelve una función que lista las métricas altas de una entidad.

    Usa la misma frontera que los scores con el perfil activo: ``"high"`` si el
    valor alcanza el umbral ``medium`` de su tipo de entidad y ``"very_high"`` si
    alcanza el ``high``. Las clases solo se evalúan con las métricas de clase.
    Los umbrales se resuelven una sola vez por métrica y tipo de entidad.
    """
    resolvers = {
        metric_name: (
            entity_threshold_resolver(metric_name, "medium", None),
            entity_threshold_resolver(metric_name, "high", None),
        )
        for metric_name in registered_metrics()
    }

    def classify(entity: EntityAnalysisResult) -> dict[str, tuple[float, str]]:
        issues: dict[str, tuple[float, str]] = {}
        for metric_name, (medium_for, high_for) in resolvers.items():
            if not is_evaluated(entity, metric_name):
                continue
            value = extract_metric_scalar(entity, metric_name)
            if value is None or value < medium_for(entity):
                continue
            issues[metric_name] = (value, "very_high" if value >= high_for(entity) else "high")
        return issues

    return classify
