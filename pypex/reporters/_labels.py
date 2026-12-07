"""Nombres visibles de las métricas, compartidos por todos los reporters.

Consola, JSON y HTML leen de aquí el nombre y la abreviatura de cada métrica, de modo
que una métrica se llama igual en los tres formatos. La fuente de los nombres es
``METRIC_LABELS`` de ``ResultsProcessor`` (la misma que usan las recomendaciones).
"""

from typing import Any

from pypex.core.results_processor import METRIC_LABELS

# Abreviaturas de las métricas que se muestran en columnas y puntos críticos
METRIC_ABBREVIATIONS: dict[str, str] = {
    "cyclomatic_complexity": "CC",
    "cognitive_complexity": "CogC",
    "nesting_depth": "Anid.",
    "lines_of_code": "SLOC",
    "parameter_count": "Parám.",
    "lcom4": "LCOM4",
    "inheritance_depth": "DIT",
    "abc_metric": "ABC",
}

# Siglas que se muestran en mayúsculas al humanizar nombres de componentes
_ACRONYMS = frozenset(
    {"ca", "ce", "cbo", "rfc", "mpc", "loc", "sloc", "lcom4", "dit", "noc", "abc"}
)


def humanize(name: Any) -> str:
    """``snake_case`` -> texto legible con mayúscula inicial y siglas en mayúsculas."""
    words = [w.upper() if w in _ACRONYMS else w for w in str(name).replace("_", " ").split()]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def metric_display_name(metric_name: Any) -> str:
    """Nombre en español de una métrica (las desconocidas se humanizan)."""
    return METRIC_LABELS.get(str(metric_name)) or humanize(metric_name)


def metric_abbreviation(metric_name: Any) -> str:
    """Abreviatura de una métrica; su nombre visible si no tiene abreviatura."""
    return METRIC_ABBREVIATIONS.get(str(metric_name)) or metric_display_name(metric_name)


def metric_labels(metric_names: Any = None) -> dict[str, str]:
    """Nombre visible de cada métrica de ``metric_names`` (por defecto, todas las conocidas)."""
    names = METRIC_LABELS if metric_names is None else metric_names
    return {str(name): metric_display_name(name) for name in names}
