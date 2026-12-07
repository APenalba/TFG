"""Valores escalares de las métricas de una entidad y recorrido de entidades.

Funciones puras compartidas por los módulos de procesamiento de resultados: reducen una
métrica (simple o compuesta) al escalar que se compara con los umbrales y recorren las
entidades de los archivos analizados.
"""

from collections.abc import Iterator
from typing import Any, TypeGuard

from pypex.core.results import EntityAnalysisResult, FileAnalysisResult, ProjectAnalysisResult

# Tipo de entidad de los resultados -> tipo que entienden los ``aggregate_result`` de las métricas
AGGREGATION_ENTITY_TYPES = {
    "function": "function",
    "method": "function",
    "class": "class",
    "module": "module",
    "project": "project",
}

# Métricas que miden la clase como un todo (cohesión, acoplamiento, tamaño). El resto solo
# resume en la clase los valores de sus métodos (máximo, media...): evaluarlas también en
# la clase señalaría dos veces el mismo problema, en el método y en la clase que lo contiene.
CLASS_LEVEL_METRICS = frozenset(
    {"lcom4", "advanced_coupling", "inheritance_depth", "lines_of_code"}
)

# Claves candidatas (por orden de prioridad) para obtener un escalar representativo
# de una métrica compuesta (dict de componentes).
_SCALAR_COMPONENT_PRIORITY = (
    "total",
    "sum",
    "aggregate",
    "value",
    "lcom4",
    "cbo",
    "distance_main_sequence",
    "total_sloc",
    "avg_calls",
    "avg_coupling",
    "avg_parameters",
    "avg_volume",
    "volume",
    "max_depth",
    "max",
    "average",
)


def is_number(value: Any) -> TypeGuard[int | float]:
    """True si ``value`` es int/float (los bool no cuentan)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def aggregation_entity_type(entity: EntityAnalysisResult) -> str | None:
    """Tipo de la entidad en la nomenclatura de las métricas (métodos -> ``function``)."""
    return AGGREGATION_ENTITY_TYPES.get(getattr(entity, "entity_type", ""))


def is_evaluated(entity: EntityAnalysisResult, metric_name: str) -> bool:
    """Indica si ``metric_name`` se evalúa contra umbrales en ``entity``.

    Las funciones y métodos se evalúan con todas las métricas; las clases solo con las
    métricas propias de clase (``CLASS_LEVEL_METRICS``).
    """
    return getattr(entity, "entity_type", None) != "class" or metric_name in CLASS_LEVEL_METRICS


def iter_file_entities(file_result: FileAnalysisResult) -> Iterator[EntityAnalysisResult]:
    """Todas las entidades de un archivo, cada una seguida de sus descendientes.

    Recorre el árbol a cualquier profundidad (``FileAnalysisResult.iter_entities``):
    métodos de clases internas, funciones anidadas en métodos, etc.
    """
    yield from file_result.iter_entities()


def iter_successful_entities(
    results: ProjectAnalysisResult,
) -> Iterator[tuple[str, EntityAnalysisResult]]:
    """Pares ``(ruta, entidad)`` de los archivos analizados correctamente."""
    for file_path, file_result in results.files.items():
        if file_result.was_successful:
            for entity in iter_file_entities(file_result):
                yield file_path, entity


def registered_metric(metric_name: str) -> Any | None:
    """Métrica registrada con ``metric_name``, o None si no existe o falla el registro."""
    try:
        from pypex.metrics import get_registry

        return get_registry().get_metric(metric_name)
    except Exception:
        return None


def extract_metric_scalar(entity: EntityAnalysisResult, metric_name: str) -> float | None:
    """Obtiene un valor escalar de una métrica de una entidad.

    Las métricas simples devuelven su valor. Las métricas compuestas (dict de
    componentes) se reducen con ``aggregate_result`` de la métrica registrada si
    existe, o con un componente representativo según una prioridad fija
    (``total``, ``sum``, ...) y, como último recurso, la suma de los valores
    numéricos.

    Returns:
        El valor como ``float`` o None si la métrica no está disponible.
    """
    value = entity.metrics.get_metric_value(metric_name)
    if is_number(value):
        return float(value)
    raw = _composite_metric(entity, metric_name, value)
    return None if raw is None else _reduce_composite(entity, metric_name, raw)


def _composite_metric(
    entity: EntityAnalysisResult, metric_name: str, value: Any
) -> dict[str, Any] | None:
    """Componentes de una métrica compuesta (de ``value`` o de los datos en bruto)."""
    if isinstance(value, dict):
        return value
    raw_metrics = getattr(entity.metrics, "metrics", None)
    raw = raw_metrics.get(metric_name) if isinstance(raw_metrics, dict) else None
    return raw if isinstance(raw, dict) else None


def _reduce_composite(
    entity: EntityAnalysisResult, metric_name: str, raw: dict[str, Any]
) -> float | None:
    """Escalar de una métrica compuesta: ``aggregate_result`` o un componente representativo."""
    aggregated = _aggregate_with_metric(entity, metric_name, raw)
    return aggregated if aggregated is not None else _representative_component(raw)


def _aggregate_with_metric(
    entity: EntityAnalysisResult, metric_name: str, raw: dict[str, Any]
) -> float | None:
    """Reduce ``raw`` con el ``aggregate_result`` de la métrica registrada, si lo tiene.

    El componente representativo depende del tipo de entidad (p. ej. Halstead usa
    ``volume`` en funciones y ``avg_volume`` en clases; sin el tipo se acababa sumando
    volumen, esfuerzo, tiempo...).
    """
    metric = registered_metric(metric_name)
    if metric is None or not hasattr(metric, "aggregate_result"):
        return None
    try:
        aggregated = metric.aggregate_result(raw, aggregation_entity_type(entity))
    except Exception:
        aggregated = None
    return float(aggregated) if is_number(aggregated) else None


def _representative_component(raw: dict[str, Any]) -> float | None:
    """Primer componente numérico por prioridad o, si no hay, la suma de los numéricos."""
    component = next(
        (raw[key] for key in _SCALAR_COMPONENT_PRIORITY if is_number(raw.get(key))), None
    )
    if component is not None:
        return float(component)
    numeric_values = [value for value in raw.values() if is_number(value)]
    return float(sum(numeric_values)) if numeric_values else None
