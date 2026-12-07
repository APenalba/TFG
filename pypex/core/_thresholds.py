"""Resolución de umbrales de métricas para el procesamiento de resultados.

Obtiene de ``ThresholdConfig`` y del registro de métricas los umbrales por nivel
(``low``/``medium``/``high``), por perfil y por tipo de entidad, con valores por defecto
fijos cuando una métrica no tiene umbrales configurados.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from pypex.core._metric_values import aggregation_entity_type, is_number, registered_metric
from pypex.core.results import EntityAnalysisResult
from pypex.metrics.thresholds import get_threshold_config

# Umbrales por nivel cuando una métrica no tiene umbrales configurados
_DEFAULT_THRESHOLDS = {"low": 5, "medium": 10, "high": 20}

# Niveles con umbral propio; "very_high" usa "high" como mínimo
_THRESHOLD_LEVELS = ("low", "medium", "high")

# Métricas que se usan si no se puede consultar el registro
_FALLBACK_METRICS = (
    "cyclomatic_complexity",
    "cognitive_complexity",
    "fan_in_out",
    "lcom4",
    "nesting_depth",
)


def _threshold_level(level: str) -> str:
    """Nivel con umbral propio equivalente a ``level`` (``"very_high"`` -> ``"high"``)."""
    return level if level in _THRESHOLD_LEVELS else "high"


def registered_metrics() -> list[str]:
    """Obtiene dinámicamente todas las métricas registradas."""
    from pypex.metrics import get_registry

    try:
        return get_registry().get_available_metrics()
    except Exception:
        # Fallback a métricas conocidas si hay problemas
        return list(_FALLBACK_METRICS)


def metric_thresholds(metric_name: str, profile: str | None = None) -> dict[str, float]:
    """Umbrales ``{low, medium, high}`` configurados de ``metric_name`` para ``profile``."""
    return get_threshold_config().get_thresholds(metric_name, profile=profile)


def quality_thresholds(threshold_level: str = "medium") -> dict[str, float]:
    """Umbral de ``threshold_level`` de cada métrica registrada.

    Args:
        threshold_level: Nivel de threshold a usar ("low", "medium", "high")
    """
    threshold_config = get_threshold_config()
    thresholds = {}
    for metric_name in registered_metrics():
        try:
            metric_levels = threshold_config.get_thresholds(metric_name)
            thresholds[metric_name] = metric_levels.get(threshold_level, 10)
        except Exception:
            # Si no hay thresholds configurados, usar valores por defecto según el nivel
            thresholds[metric_name] = _DEFAULT_THRESHOLDS.get(threshold_level, 10)
    return thresholds


def resolve_threshold_value(metric_name: str, level: str, profile: str | None = None) -> float:
    """Obtiene el valor de umbral de ``metric_name`` para ``level``.

    Usa el perfil indicado o, si es None, el perfil activo de ``ThresholdConfig``.
    Si no hay umbrales configurados se usan valores por defecto fijos.
    """
    try:
        return metric_thresholds(metric_name, profile).get(_threshold_level(level), 0)
    except Exception:
        return _DEFAULT_THRESHOLDS.get(level, 20)


def entity_threshold(
    metric_name: str, entity_type: str | None, level: str, default: float
) -> float:
    """Umbral de ``level`` para el tipo de entidad, o ``default`` si no hay uno propio."""
    metric = registered_metric(metric_name)
    value = None
    if metric is not None:
        try:
            value = metric.get_thresholds_for_entity(entity_type).get(level)
        except Exception:
            value = None
    return float(value) if is_number(value) else default


def entity_threshold_resolver(
    metric_name: str, level: str, profile: str | None
) -> Callable[[EntityAnalysisResult], float]:
    """Devuelve la función que da el umbral de ``level`` aplicable a cada entidad.

    Las funciones y métodos usan el umbral general de la métrica; el resto de
    entidades usan el umbral de su tipo si la métrica lo define (p. ej. las clases en
    líneas de código), calculado una sola vez por tipo. Los umbrales se resuelven con
    ``profile`` o, si es None, con el perfil activo de ``ThresholdConfig``.
    """
    threshold_value = resolve_threshold_value(metric_name, level, profile)
    threshold_level = _threshold_level(level)
    by_entity_type: dict[str, float] = {}

    def threshold_for(entity: EntityAnalysisResult) -> float:
        entity_type = aggregation_entity_type(entity)
        if entity_type is None or entity_type == "function":
            return threshold_value
        if entity_type not in by_entity_type:
            with _using_profile(profile):
                by_entity_type[entity_type] = entity_threshold(
                    metric_name, entity_type, threshold_level, threshold_value
                )
        return by_entity_type[entity_type]

    return threshold_for


@contextmanager
def _using_profile(profile: str | None) -> Iterator[None]:
    """Activa temporalmente ``profile`` en ``ThresholdConfig``.

    Los umbrales por tipo de entidad de las métricas se calculan con el perfil activo;
    así también respetan un perfil explícito. Un perfil no válido se trata como
    ``normal``, igual que en ``ThresholdConfig.get_thresholds``. Con ``profile`` None
    se mantiene el perfil activo.
    """
    config = get_threshold_config()
    previous = config.active_profile
    if profile is None or profile == previous:
        yield
        return
    try:
        config.set_active_profile(profile)
    except ValueError:
        config.set_active_profile("normal")
    try:
        yield
    finally:
        config.set_active_profile(previous)
