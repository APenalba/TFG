"""Módulo para calcular el Índice de Mantenibilidad (Maintainability Index, MI)."""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from pypex.metrics._ast_utils import iter_module_functions
from pypex.metrics.base import BaseMetric, aggregate_with_keys
from pypex.metrics.complexity.cyclomatic import CyclomaticComplexity
from pypex.metrics.complexity.halstead import HalsteadMetric
from pypex.metrics.registry import get_registry
from pypex.metrics.size.lines_of_code import LinesOfCodeMetric
from pypex.metrics.thresholds import get_threshold_config, level_for_value
from pypex.parser.code_entities import Class, Function, Module, Project
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)

# Coeficientes de la fórmula de Oman y Hagemeister (SEI)
_MI_BASE = 171.0
_VOLUME_WEIGHT = 5.2
_COMPLEXITY_WEIGHT = 0.23
_SLOC_WEIGHT = 16.2
_COMMENT_WEIGHT = 50.0
_COMMENT_SCALE = 2.4

# Escala normalizada (Visual Studio): 0-100, más alto es mejor
_MI_MAX = 100.0

# Componentes expresados en la escala MI (más alto es mejor); se convierten a riesgo
# (``100 - MI``) para compararlos con los umbrales, que son de menor es mejor.
_MI_COMPONENTS = frozenset(
    {"maintainability_index", "mi_with_comments", "min_maintainability_index"}
)

# Resultado de un conjunto sin funciones: sin código no hay nada que mantener
_EMPTY_SUMMARY: dict[str, float] = {
    "maintainability_index": _MI_MAX,
    "mi_with_comments": _MI_MAX,
    "min_maintainability_index": _MI_MAX,
    "maintainability_risk": 0.0,
    "low_mi_entities": 0.0,
}


def _normalize(raw: float) -> float:
    """Lleva un MI sin normalizar (escala 171) a la escala 0-100, redondeado a 2 decimales."""
    return round(min(_MI_MAX, max(0.0, raw * _MI_MAX / _MI_BASE)), 2)


def _raw_mi(volume: float, complexity: float, sloc: float) -> float:
    """MI sin normalizar: ``171 - 5.2·ln(V) - 0.23·CC - 16.2·ln(SLOC)``."""
    return (
        _MI_BASE
        - _VOLUME_WEIGHT * math.log(max(volume, 1.0))
        - _COMPLEXITY_WEIGHT * complexity
        - _SLOC_WEIGHT * math.log(max(sloc, 1.0))
    )


def maintainability_index(volume: float, complexity: float, sloc: float) -> float:
    """Índice de mantenibilidad normalizado (0-100) de Visual Studio / SEI.

    Args:
        volume: Volumen de Halstead (V).
        complexity: Complejidad ciclomática (CC).
        sloc: Líneas de código fuente efectivas.

    Returns:
        float: ``max(0, (171 - 5.2·ln(V) - 0.23·CC - 16.2·ln(SLOC)) · 100 / 171)``.
    """
    return _normalize(_raw_mi(volume, complexity, sloc))


def comment_weight(comment_ratio: float) -> float:
    """Bonificación por comentarios del MI del SEI: ``50·sin(√(2.4·perCM))``.

    Args:
        comment_ratio: Proporción (0-1) de líneas de comentario o docstring.

    Returns:
        float: Bonificación en la escala sin normalizar (0 sin comentarios, ~50 al 100 %).
    """
    ratio = min(1.0, max(0.0, comment_ratio))
    return _COMMENT_WEIGHT * math.sin(math.sqrt(_COMMENT_SCALE * ratio))


def maintainability_index_with_comments(
    volume: float, complexity: float, sloc: float, comment_ratio: float
) -> float:
    """Variante del MI del SEI con peso de comentarios, normalizada a 0-100."""
    return _normalize(_raw_mi(volume, complexity, sloc) + comment_weight(comment_ratio))


def _comment_ratio(function: Function) -> float:
    """Proporción de líneas de comentario y docstring sobre las líneas no vacías."""
    commented = function.comment_sloc + function.docstring_sloc
    total = commented + function.source_lines_of_code
    return commented / total if total > 0 else 0.0


def _risk(mi: float) -> float:
    """Riesgo de mantenibilidad: ``100 - MI`` (menor es mejor, como los umbrales)."""
    return round(_MI_MAX - mi, 2)


def _risk_thresholds(metric_name: str, defaults: Mapping[str, float]) -> dict[str, float]:
    """Umbrales de riesgo: los configurados si la métrica está registrada.

    Sin registrar (la métrica es opcional) se usan ``defaults`` con el multiplicador del
    perfil activo, en lugar de los umbrales genéricos de una métrica desconocida.
    """
    config = get_threshold_config()
    if metric_name in get_registry().get_available_metrics():
        return config.get_thresholds(metric_name)
    multiplier = config.get_profile_multiplier()
    return {key: value * multiplier for key, value in defaults.items()}


def _interpret_risk(value: float, component: str | None, thresholds: dict[str, float]) -> str:
    """Nivel de un valor; los componentes en escala MI se convierten antes a riesgo."""
    risk = _risk(value) if component in _MI_COMPONENTS else value
    return level_for_value(risk, thresholds).value


@dataclass(frozen=True)
class _MIInputs:
    """Métricas base de las que sale el MI: volumen de Halstead, CC y SLOC."""

    halstead: HalsteadMetric = field(default_factory=HalsteadMetric)
    cyclomatic: CyclomaticComplexity = field(default_factory=CyclomaticComplexity)
    lines: LinesOfCodeMetric = field(default_factory=LinesOfCodeMetric)

    def measure(self, function: Function) -> dict[str, float]:
        """Volumen, complejidad, SLOC y proporción de comentarios de una función."""
        halstead = self.halstead.calculate_function(function) or {}
        return {
            "halstead_volume": halstead.get("volume", 0.0),
            "cyclomatic_complexity": self.cyclomatic.calculate_function(function),
            "sloc": self.lines.calculate_function(function),
            "comment_ratio": _comment_ratio(function),
        }


def _function_result(inputs: dict[str, float]) -> dict[str, float]:
    """Resultado del MI de una función a partir de sus entradas (``_MIInputs.measure``)."""
    measures = (inputs["halstead_volume"], inputs["cyclomatic_complexity"], inputs["sloc"])
    mi = maintainability_index(*measures)
    return {
        "maintainability_index": mi,
        "mi_with_comments": maintainability_index_with_comments(*measures, inputs["comment_ratio"]),
        "maintainability_risk": _risk(mi),
        "halstead_volume": inputs["halstead_volume"],
        "cyclomatic_complexity": inputs["cyclomatic_complexity"],
        "sloc": inputs["sloc"],
    }


class MaintainabilityIndexMetric(BaseMetric):
    """Calcula el Índice de Mantenibilidad (MI) normalizado de Visual Studio / SEI.

    ## ¿Qué es el Índice de Mantenibilidad?

    Propuesto por Oman y Hagemeister (1992) y adoptado por el SEI y por Visual Studio,
    combina en un único número el volumen de Halstead, la complejidad ciclomática y el
    tamaño para estimar lo fácil que es mantener un fragmento de código.

    ## ¿Cómo se calcula?

    **MI = max(0, (171 − 5.2·ln(V) − 0.23·CC − 16.2·ln(SLOC)) · 100 / 171)**

    - **V**: volumen de Halstead (``HalsteadMetric``)
    - **CC**: complejidad ciclomática (``CyclomaticComplexity``)
    - **SLOC**: líneas de código fuente efectivas (``LinesOfCodeMetric``)

    Los logaritmos usan ``max(x, 1)`` para que el código vacío no los indetermine.

    La variante del SEI con comentarios (``mi_with_comments``) suma
    ``50·sin(√(2.4·perCM))`` antes de normalizar, siendo ``perCM`` la proporción (0-1)
    de líneas de comentario o docstring.

    ## Escala y riesgo

    El MI es de **mayor es mejor** (0-100), al contrario que los umbrales de PyPex. Por
    eso cada resultado incluye ``maintainability_risk = 100 − MI``, que es el valor
    agregado de la métrica y el que se compara con los umbrales.

    ## Interpretación (MI → riesgo):

    - **MI ≥ 50** (riesgo < 50): **Baja** - muy mantenible (≈ 85 en la escala 171)
    - **MI 38-50** (riesgo 50-62): **Media** - mantenibilidad moderada (≈ 65-85)
    - **MI 20-38** (riesgo 62-80): **Alta** - difícil de mantener
    - **MI < 20** (riesgo ≥ 80): **Muy alta** - umbral rojo/amarillo de Visual Studio

    ## ¿Cuándo se aplica?

    **✅ FUNCIONES Y MÉTODOS**: MI, variante con comentarios y riesgo.

    **✅ CLASES, MÓDULOS Y PROYECTOS**: media del MI de sus funciones y métodos (como
    Visual Studio), el peor MI y cuántos alcanzan el umbral de riesgo ``medium``.

    ## Referencias:
    - Oman, P. & Hagemeister, J. (1992). "Metrics for assessing a software system's
      maintainability"
    - Coleman, D. et al. (1994). "Using metrics to evaluate software system
      maintainability"
    - Microsoft Docs: "Code metrics - Maintainability index range and meaning"
    """

    NAME = "maintainability_index"
    DESCRIPTION = (
        "Índice de mantenibilidad normalizado (0-100, mayor es mejor) a partir del "
        "volumen de Halstead, la complejidad ciclomática y las líneas de código."
    )
    # Umbrales sobre el riesgo (100 - MI), de menor es mejor
    DEFAULT_THRESHOLDS = {
        "low": 50.0,
        "medium": 62.0,
        "high": 80.0,
    }

    def __init__(self, name: str | None = None, description: str | None = None):
        """Inicializa la métrica y las métricas base de las que depende."""
        super().__init__(name, description)
        self._inputs = _MIInputs()

    def calculate_function(self, function: Function) -> dict[str, float]:
        """Calcula el MI de una función o método.

        Args:
            function: Función a analizar.

        Returns:
            dict[str, float]: ``maintainability_index``, ``mi_with_comments``,
            ``maintainability_risk`` y las entradas ``halstead_volume``,
            ``cyclomatic_complexity`` y ``sloc``.
        """
        logger.debug(f"Calculando índice de mantenibilidad para función: {function.name}")
        return _function_result(self._inputs.measure(function))

    def _summary(self, functions: Iterable[Function]) -> dict[str, float]:
        """Media, peor MI y funciones de riesgo alto de un conjunto de funciones."""
        results = [self.calculate_function(function) for function in functions]
        if not results:
            return dict(_EMPTY_SUMMARY)
        indexes = [result["maintainability_index"] for result in results]
        average = round(sum(indexes) / len(indexes), 2)
        with_comments = [result["mi_with_comments"] for result in results]
        return {
            "maintainability_index": average,
            "mi_with_comments": round(sum(with_comments) / len(with_comments), 2),
            "min_maintainability_index": min(indexes),
            "maintainability_risk": _risk(average),
            "low_mi_entities": self.count_high_values(_risk(mi) for mi in indexes),
        }

    def calculate_class(self, cls: Class) -> dict[str, float]:
        """Calcula el MI medio de los métodos de una clase.

        Args:
            cls: Clase a analizar.

        Returns:
            dict[str, float]: Resumen del MI de los métodos y ``method_count``.
        """
        logger.debug(f"Calculando índice de mantenibilidad para clase: {cls.name}")
        return {**self._summary(cls.methods), "method_count": float(len(cls.methods))}

    def calculate_module(self, module: Module) -> dict[str, float]:
        """Calcula el MI medio de las funciones y métodos de un módulo.

        Args:
            module: Módulo a analizar.

        Returns:
            dict[str, float]: Resumen del MI y ``entity_count``.
        """
        logger.debug(f"Calculando índice de mantenibilidad para módulo: {module.name}")
        functions = list(iter_module_functions(module))
        return {**self._summary(functions), "entity_count": float(len(functions))}

    def calculate_project(self, project: Project) -> dict[str, float]:
        """Calcula el MI medio de todas las funciones y métodos del proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            dict[str, float]: Resumen del MI, ``total_entities`` y ``module_count``.
        """
        logger.debug(f"Calculando índice de mantenibilidad para proyecto: {project.name}")
        functions = [
            function for module in project.modules for function in iter_module_functions(module)
        ]
        return {
            **self._summary(functions),
            "total_entities": float(len(functions)),
            "module_count": float(len(project.modules)),
        }

    def get_thresholds(self) -> dict[str, float]:
        """Umbrales de riesgo: los configurados si la métrica está registrada.

        Sin registrar (la métrica es opcional) se usan sus umbrales por defecto con el
        multiplicador del perfil activo, en lugar de los genéricos.
        """
        return _risk_thresholds(self.name, self.get_default_thresholds())

    def interpret(
        self,
        value: float,
        component: str | None = None,
        entity_type: str | None = None,
    ) -> str:
        """Interpreta un valor; los componentes en escala MI se convierten antes a riesgo."""
        return _interpret_risk(value, component, self.get_thresholds())

    @staticmethod
    def aggregate_result(
        result: float | dict[str, float] | None, entity_type: str | None = None
    ) -> float | None:
        # El valor comparable con umbrales (de menor es mejor) es el riesgo
        return aggregate_with_keys(result, ("maintainability_risk",))
