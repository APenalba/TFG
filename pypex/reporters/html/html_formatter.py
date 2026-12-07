"""Utilidades de formateo y escapado para el reporte HTML.

Todo dato procedente del análisis (nombres, rutas, errores, recomendaciones...) se
considera no confiable y se escapa con :func:`esc` antes de interpolarlo.
"""

import hashlib
import html
import math
from typing import Any

from pypex.metrics import MetricNotFoundError, get_registry
from pypex.reporters._quality import get_quality_level

# Nivel de calidad (``get_quality_level``) -> etiqueta visible
QUALITY_LABELS = {
    "excellent": "Excelente",
    "good": "Bueno",
    "fair": "Aceptable",
    "poor": "Deficiente",
    "critical": "Crítico",
}

# Nivel de una métrica -> etiqueta visible (misma escala que ``Metric.interpret``)
LEVEL_LABELS = {
    "low": "Baja",
    "medium": "Media",
    "high": "Alta",
    "very_high": "Muy alta",
}

# Texto que devuelve ``Metric.interpret`` -> nivel
_INTERPRETED_LEVELS = {
    "Baja": "low",
    "Media": "medium",
    "Alta": "high",
    "Muy Alta": "very_high",
}


def esc(value: Any) -> str:
    """Escapa cualquier valor para interpolarlo en HTML (texto o atributo)."""
    return html.escape(str(value), quote=True)


def _group_thousands(text: str) -> str:
    """Separa los miles con un espacio fino a partir de 10 000 (norma RAE)."""
    digits = text.lstrip("-").split(".")[0]
    return text.replace(",", " ") if len(digits.replace(",", "")) > 4 else text.replace(",", "")


def _is_finite_number(value: Any) -> bool:
    """Número real utilizable: ni booleano, ni NaN, ni infinito."""
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int) and not isinstance(value, bool)


def format_number(value: Any) -> str:
    """Formatea un número de forma compacta; el resto de valores como texto."""
    if not _is_finite_number(value):
        return str(value)
    if isinstance(value, int) or value.is_integer():
        return _group_thousands(f"{int(value):,}")
    return f"{value:.3f}" if abs(value) < 1 else _group_thousands(f"{value:,.2f}")


def level_from_interpretation(text: str) -> str | None:
    """Convierte el texto de ``Metric.interpret`` al nivel interno."""
    return _INTERPRETED_LEVELS.get(text)


# Siglas que se muestran en mayúsculas al humanizar nombres de componentes
_ACRONYMS = frozenset({"ca", "ce", "cbo", "rfc", "mpc", "loc", "sloc", "lcom4", "dit", "noc"})


def humanize(name: Any) -> str:
    """``snake_case`` -> texto legible con mayúscula inicial y siglas en mayúsculas."""
    words = [w.upper() if w in _ACRONYMS else w for w in str(name).replace("_", " ").split()]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


class HTMLFormatter:
    """Identificadores, clases CSS y descripciones de métricas para el reporte."""

    def __init__(self):
        self.metric_registry = get_registry()

    @staticmethod
    def safe_id(text: str) -> str:
        """Convierte texto a un ID HTML seguro y sin colisiones.

        Se añade un sufijo hash determinista para que entradas distintas que se
        sanean igual (``a/b.py`` y ``a_b.py``) no compartan ID.
        """
        raw = str(text)
        slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in raw).strip("_")
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
        return f"{slug}_{digest}" if slug else digest

    @staticmethod
    def get_quality_class(score: float) -> str:
        """Clase CSS del nivel de calidad de un score 0-100."""
        return f"quality-{get_quality_level(score)}"

    @staticmethod
    def get_quality_label(score: float) -> str:
        """Etiqueta visible del nivel de calidad de un score 0-100."""
        return QUALITY_LABELS[get_quality_level(score)]

    def interpret_level(
        self, metric_name: str, value: float, entity_type: str | None
    ) -> str | None:
        """Nivel (``low``...``very_high``) de un valor según los umbrales del perfil activo."""
        try:
            metric = self.metric_registry.get_metric(metric_name)
            return level_from_interpretation(metric.interpret(float(value), None, entity_type))
        except Exception:
            return None

    def get_metric_tooltip(self, metric_name: str) -> str:
        """Descripción de una métrica ya escapada para un atributo ``title``."""
        try:
            metric = self.metric_registry.get_metric(metric_name.split(".")[0])
            return esc(metric.description)
        except MetricNotFoundError:
            return esc(f"Métrica: {humanize(metric_name)}")
        except Exception:
            return esc(f"Métrica: {humanize(metric_name)} (descripción no disponible)")
