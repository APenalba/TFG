"""Procesador avanzado para análisis y agregación de resultados de análisis PyPex.

Este módulo implementa funcionalidades avanzadas para procesamiento de resultados
de análisis de código, incluyendo agregación de métricas, detección de problemas,
generación de reportes de calidad y recomendaciones automáticas.

Classes:
    ResultsProcessor: Procesador principal para análisis de resultados

Note:
    Es independiente del motor de métricas específico y utiliza umbrales
    configurables para identificar entidades problemáticas y generar reportes.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeGuard

from pypex.core.results import (
    EntityAnalysisResult,
    ErrorSeverity,
    FileAnalysisResult,
    ProjectAnalysisResult,
)
from pypex.metrics.thresholds import get_threshold_config
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def _unique_entities(
    problematic: dict[str, list[EntityAnalysisResult]],
) -> dict[int, EntityAnalysisResult]:
    """Entidades problemáticas sin repetir (una entidad puede fallar en varias métricas)."""
    return {id(entity): entity for entities in problematic.values() for entity in entities}


# Nombres en español de las métricas para los textos que ve el usuario
METRIC_LABELS = {
    "advanced_coupling": "Acoplamiento avanzado",
    "cognitive_complexity": "Complejidad cognitiva",
    "comprehension_complexity": "Complejidad de comprehensions",
    "cyclomatic_complexity": "Complejidad ciclomática",
    "design_complexity": "Complejidad de diseño",
    "essential_complexity": "Complejidad esencial",
    "exception_handling_complexity": "Complejidad de manejo de excepciones",
    "fan_in_out": "Fan-in / Fan-out",
    "generator_complexity": "Complejidad de generadores",
    "halstead": "Halstead",
    "lcom4": "Cohesión (LCOM4)",
    "lines_of_code": "Líneas de código",
    "logical_complexity": "Complejidad lógica",
    "nested_comprehension_depth": "Anidamiento de comprehensions",
    "nesting_depth": "Profundidad de anidamiento",
    "parameter_count": "Número de parámetros",
}


def _metric_name_in_sentence(metric_name: str) -> str:
    """Nombre en español de la métrica para usarlo a mitad de una frase."""
    label = METRIC_LABELS.get(metric_name, metric_name.replace("_", " "))
    if label.startswith(("Halstead", "Fan-")):  # Nombres propios: conservan la mayúscula
        return label
    return label[0].lower() + label[1:]


# Tipo de entidad de los resultados -> tipo que entienden los ``aggregate_result`` de las métricas
_AGGREGATION_ENTITY_TYPES = {
    "function": "function",
    "method": "function",
    "class": "class",
    "module": "module",
    "project": "project",
}

# Métricas que miden la clase como un todo (cohesión, acoplamiento, tamaño). El resto solo
# resume en la clase los valores de sus métodos (máximo, media...): evaluarlas también en
# la clase señalaría dos veces el mismo problema, en el método y en la clase que lo contiene.
_CLASS_LEVEL_METRICS = frozenset({"lcom4", "advanced_coupling", "lines_of_code"})

# Peso de una entidad en el score avanzado según su nivel más grave: HIGH (``>= medium``)
# o VERY_HIGH (``>= high``)
_HIGH_SEVERITY_WEIGHT = 0.5
_VERY_HIGH_SEVERITY_WEIGHT = 1.0


def _is_evaluated(entity: EntityAnalysisResult, metric_name: str) -> bool:
    """Indica si ``metric_name`` se evalúa contra umbrales en ``entity``.

    Las funciones y métodos se evalúan con todas las métricas; las clases solo con las
    métricas propias de clase (``_CLASS_LEVEL_METRICS``).
    """
    return getattr(entity, "entity_type", None) != "class" or metric_name in _CLASS_LEVEL_METRICS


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


def _is_number(value: Any) -> TypeGuard[int | float]:
    """True si ``value`` es int/float (los bool no cuentan)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _iter_file_entities(file_result: FileAnalysisResult) -> Iterator[EntityAnalysisResult]:
    """Entidades de primer nivel de un archivo, cada una seguida de sus hijos (métodos)."""
    for parent in file_result.entities:
        yield parent
        yield from parent.children


def _iter_successful_entities(
    results: ProjectAnalysisResult,
) -> Iterator[tuple[str, EntityAnalysisResult]]:
    """Pares ``(ruta, entidad)`` de los archivos analizados correctamente."""
    for file_path, file_result in results.files.items():
        if file_result.was_successful:
            for entity in _iter_file_entities(file_result):
                yield file_path, entity


class ResultsProcessor:
    """Procesador avanzado para agregación y análisis de resultados de análisis.

    Esta clase proporciona funcionalidades completas para procesar y analizar
    los resultados de análisis de código, incluyendo agregación de métricas,
    identificación de problemas y generación de reportes detallados.

    El procesador utiliza umbrales configurables para clasificar entidades
    como problemáticas y generar recomendaciones automáticas para mejoras.
    También calcula puntuaciones de calidad y genera estadísticas de rendimiento.

    Attributes:
        aggregation_functions: Diccionario de funciones de agregación disponibles
        config: Configuración del sistema cargada

    Example:
        >>> processor = ResultsProcessor()
        >>> metrics = processor.aggregate_metrics(
        ...     results, "cyclomatic_complexity", "avg"
        ... )
        >>> report = processor.generate_quality_report(results)
        >>> print(f"Puntuación de calidad: {report['quality_score']}")
    """

    def __init__(self):
        self.aggregation_functions = {
            "sum": lambda values: sum(values),
            "avg": lambda values: sum(values) / len(values) if values else 0,
            "max": lambda values: max(values) if values else 0,
            "min": lambda values: min(values) if values else 0,
            "count": lambda values: len(values),
        }
        self.config = get_config()

        logger.debug(
            f"ResultsProcessor inicializado con {len(self.aggregation_functions)} funciones de agregación"
        )
        logger.debug(
            f"Configuración cargada: threshold_profile={self.config.get('thresholds_profile', 'normal')}"
        )

    def aggregate_metrics(
        self,
        results: ProjectAnalysisResult,
        metric_name: str,
        aggregation_type: str = "sum",
        entity_types: list[str] | None = None,
    ) -> dict[str, float]:
        """Agrega métricas a través de entidades del proyecto."""

        logger.debug(f"Agregando métricas '{metric_name}' usando tipo '{aggregation_type}'")

        if aggregation_type not in self.aggregation_functions:
            logger.error(f"Tipo de agregación no soportado: {aggregation_type}")
            raise ValueError(f"Tipo de agregación no soportado: {aggregation_type}")

        entity_types = entity_types or ["function", "class", "method"]
        aggregation_func = self.aggregation_functions[aggregation_type]

        collected_values: list[float] = []
        file_aggregations: dict[str, float] = {}

        for file_path, file_result in results.files.items():
            if not file_result.was_successful:
                logger.debug(f"Saltando archivo fallido: {file_path}")
                continue

            file_values = self._collect_file_values(file_result, metric_name, entity_types)
            if file_values:
                collected_values.extend(file_values)
                file_aggregations[file_path] = aggregation_func(file_values)

        logger.debug(
            f"Agregación completada: {len(results.files)} archivos procesados, {len(file_aggregations)} con datos, {len(collected_values)} valores recolectados"
        )

        return {
            "project_total": (aggregation_func(collected_values) if collected_values else 0),
            "files_count": len(file_aggregations),
            "average_per_file": (
                sum(file_aggregations.values()) / len(file_aggregations) if file_aggregations else 0
            ),
            **self._file_aggregation_keys(file_aggregations, getattr(results, "root_path", None)),
        }

    def _collect_file_values(
        self, file_result: FileAnalysisResult, metric_name: str, entity_types: list[str]
    ) -> list[float]:
        """Valores de ``metric_name`` de las entidades del archivo con tipo en ``entity_types``."""
        values = []
        for entity in _iter_file_entities(file_result):
            if entity.entity_type not in entity_types:
                continue
            value = self._extract_metric_scalar(entity, metric_name)
            if value is not None:
                values.append(value)
        return values

    @staticmethod
    def _file_aggregation_keys(
        file_aggregations: dict[str, float], root_path: Any
    ) -> dict[str, float]:
        """Construye las claves ``file_<nombre>`` de la agregación por archivo.

        Se conserva ``file_<stem>`` mientras sea único; si varios archivos comparten
        stem se usa la ruta relativa a la raíz del proyecto (sin extensión) para que
        ninguno sobrescriba a otro.
        """
        stem_counts: dict[str, int] = {}
        for fp in file_aggregations:
            stem = Path(fp).stem
            stem_counts[stem] = stem_counts.get(stem, 0) + 1

        keyed: dict[str, float] = {}
        for fp, val in file_aggregations.items():
            path = Path(fp)
            if stem_counts[path.stem] == 1:
                key = f"file_{path.stem}"
            else:
                relative = path
                if isinstance(root_path, (str, Path)):
                    try:
                        relative = path.relative_to(root_path)
                    except ValueError:
                        relative = path
                key = f"file_{relative.with_suffix('').as_posix().lstrip('/')}"
                suffix = 2
                base_key = key
                while key in keyed:
                    key = f"{base_key}#{suffix}"
                    suffix += 1
            keyed[key] = val
        return keyed

    def _extract_metric_scalar(
        self, entity: EntityAnalysisResult, metric_name: str
    ) -> float | None:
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
        if _is_number(value):
            return float(value)

        raw: Any = value if isinstance(value, dict) else None
        if raw is None:
            raw_metrics = getattr(entity.metrics, "metrics", None)
            if not isinstance(raw_metrics, dict):
                return None
            raw = raw_metrics.get(metric_name)
        if not isinstance(raw, dict):
            return None

        try:
            from pypex.metrics import get_registry

            metric = get_registry().get_metric(metric_name)
        except Exception:
            metric = None
        if metric is not None and hasattr(metric, "aggregate_result"):
            try:
                # El componente representativo depende del tipo de entidad (p. ej. Halstead
                # usa ``volume`` en funciones y ``avg_volume`` en clases; sin el tipo se
                # acababa sumando volumen, esfuerzo, tiempo...)
                aggregated = metric.aggregate_result(
                    raw, _AGGREGATION_ENTITY_TYPES.get(getattr(entity, "entity_type", ""))
                )
            except Exception:
                aggregated = None
            if _is_number(aggregated):
                return float(aggregated)

        for key in _SCALAR_COMPONENT_PRIORITY:
            component = raw.get(key)
            if _is_number(component):
                return float(component)

        numeric_values = [v for v in raw.values() if _is_number(v)]
        return float(sum(numeric_values)) if numeric_values else None

    def find_problematic_entities(
        self,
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

        problematic: dict[str, list[EntityAnalysisResult]] = {
            metric: [] for metric in thresholds.keys()
        }
        threshold_cache: dict[tuple[str, str | None], float] = {}

        for file_result in results.files.values():
            if not file_result.was_successful:
                continue

            for entity in file_result.entities:
                self._check_entity_thresholds(
                    entity, thresholds, problematic, threshold_level, threshold_cache
                )

                for child in entity.children:
                    self._check_entity_thresholds(
                        child, thresholds, problematic, threshold_level, threshold_cache
                    )

        return problematic

    def _check_entity_thresholds(
        self,
        entity: EntityAnalysisResult,
        thresholds: dict[str, float],
        problematic: dict[str, list[EntityAnalysisResult]],
        threshold_level: str | None = None,
        threshold_cache: dict[tuple[str, str | None], float] | None = None,
    ) -> None:
        """Verifica si una entidad alcanza los umbrales (misma frontera que ``interpret``).

        Las clases solo se evalúan con métricas propias de clase: la complejidad de sus
        métodos ya se evalúa en cada método.
        """
        entity_type = _AGGREGATION_ENTITY_TYPES.get(getattr(entity, "entity_type", ""))
        for metric_name, threshold in thresholds.items():
            if not _is_evaluated(entity, metric_name):
                continue
            value = self._extract_metric_scalar(entity, metric_name)
            if value is None:
                continue
            if threshold_level is not None:
                cache = threshold_cache if threshold_cache is not None else {}
                key = (metric_name, entity_type)
                if key not in cache:
                    cache[key] = self._entity_threshold(
                        metric_name, entity_type, threshold_level, threshold
                    )
                threshold = cache[key]
            if value >= threshold:
                problematic[metric_name].append(entity)

    @staticmethod
    def _entity_threshold(
        metric_name: str, entity_type: str | None, level: str, default: float
    ) -> float:
        """Umbral de ``level`` para el tipo de entidad, o ``default`` si no hay uno propio."""
        try:
            from pypex.metrics import get_registry

            metric = get_registry().get_metric(metric_name)
            value = metric.get_thresholds_for_entity(entity_type).get(level)
        except Exception:
            return default
        return float(value) if _is_number(value) else default

    def get_metric_scalar(self, entity: EntityAnalysisResult, metric_name: str) -> float | None:
        """Valor escalar de ``metric_name`` en ``entity`` (el que se compara con los umbrales)."""
        return self._extract_metric_scalar(entity, metric_name)

    def build_issue_classifier(
        self,
    ) -> Callable[[EntityAnalysisResult], dict[str, tuple[float, str]]]:
        """Devuelve una función que lista las métricas altas de una entidad.

        Usa la misma frontera que los scores con el perfil activo: ``"high"`` si el
        valor alcanza el umbral ``medium`` de su tipo de entidad y ``"very_high"`` si
        alcanza el ``high``. Las clases solo se evalúan con las métricas de clase.
        Los umbrales se resuelven una sola vez por métrica y tipo de entidad.
        """
        resolvers = {
            metric_name: (
                self._entity_threshold_resolver(metric_name, "medium", None),
                self._entity_threshold_resolver(metric_name, "high", None),
            )
            for metric_name in self._get_all_registered_metrics()
        }

        def classify(entity: EntityAnalysisResult) -> dict[str, tuple[float, str]]:
            issues: dict[str, tuple[float, str]] = {}
            for metric_name, (medium_for, high_for) in resolvers.items():
                if not _is_evaluated(entity, metric_name):
                    continue
                value = self._extract_metric_scalar(entity, metric_name)
                if value is None or value < medium_for(entity):
                    continue
                issues[metric_name] = (value, "very_high" if value >= high_for(entity) else "high")
            return issues

        return classify

    def _get_all_registered_metrics(self) -> list[str]:
        """Obtiene dinámicamente todas las métricas registradas."""
        from pypex.metrics import get_registry

        try:
            registry = get_registry()
            return registry.get_available_metrics()
        except Exception:
            # Fallback a métricas conocidas si hay problemas
            return [
                "cyclomatic_complexity",
                "cognitive_complexity",
                "fan_in_out",
                "lcom4",
                "nesting_depth",
            ]

    def _get_quality_metrics_config(self, threshold_level: str = "medium") -> dict[str, float]:
        """Obtiene configuración de métricas para evaluación de calidad.

        Args:
            threshold_level: Nivel de threshold a usar ("low", "medium", "high")
        """
        threshold_config = get_threshold_config()
        metrics = self._get_all_registered_metrics()

        thresholds = {}
        for metric_name in metrics:
            try:
                metric_thresholds = threshold_config.get_thresholds(metric_name)
                thresholds[metric_name] = metric_thresholds.get(threshold_level, 10)
            except Exception:
                # Si no hay thresholds configurados, usar valores por defecto según el nivel
                default_values = {"low": 5, "medium": 10, "high": 20}
                thresholds[metric_name] = default_values.get(threshold_level, 10)

        return thresholds

    def generate_quality_report(self, results: ProjectAnalysisResult) -> dict[str, Any] | None:
        """Genera un reporte de calidad basado en el threshold profile configurado.

        Returns:
            None si el profile no requiere este tipo de análisis, Dict con el reporte en caso contrario.
        """

        threshold_profile = self.config.get("thresholds_profile", "normal")
        logger.debug(f"Generando reporte de calidad con profile: {threshold_profile}")

        if threshold_profile == "strict":
            logger.debug("Profile 'strict' detectado - saltando análisis básico")
            return None

        # ThresholdConfig.get_thresholds() ya escala los umbrales según el perfil activo
        # (strict < normal < permissive), así que el nivel es el mismo en ambos casos.
        threshold_level = "medium"

        logger.debug(f"Usando threshold level: {threshold_level}")

        thresholds = self._get_quality_metrics_config(threshold_level)
        logger.debug(f"Thresholds obtenidos para {len(thresholds)} métricas")

        problematic = self.find_problematic_entities(results, thresholds, threshold_level)
        unique_problematic = len(_unique_entities(problematic))
        logger.debug(f"Encontradas {unique_problematic} entidades problemáticas distintas")

        quality_score = self._calculate_quality_score(results, problematic)
        logger.info(f"Puntuación de calidad calculada: {quality_score:.2f}")

        return {
            "analysis_type": "basic",
            "threshold_profile": threshold_profile,
            "threshold_level": threshold_level,
            "overall_quality_score": quality_score,
            "total_entities": self._count_entities(results),
            "problematic_entities": {
                metric: len(entities) for metric, entities in problematic.items()
            },
            "unique_problematic_entities": unique_problematic,
            "files_with_issues": len(
                [file for file in results.files.values() if not file.was_successful or file.errors]
            ),
            "critical_errors": self._count_critical_errors(results),
            "recommendations": self._generate_dynamic_recommendations(problematic),
        }

    def _calculate_quality_score(
        self,
        results: ProjectAnalysisResult,
        problematic: dict[str, list[EntityAnalysisResult]],
    ) -> float:
        """Calcula un score de calidad simple (0-100).

        Es el porcentaje de entidades (funciones, métodos y clases) sin ninguna métrica
        en nivel HIGH, menos una penalización por errores críticos. Una entidad con
        varias métricas altas cuenta una sola vez: así el score no depende de cuántas
        métricas estén activas.

        El análisis avanzado (``generate_detailed_quality_report``) usa la misma base
        pero pondera cada entidad por la gravedad de su peor métrica.
        """
        return self._entity_score(
            results, len(_unique_entities(problematic)) * _VERY_HIGH_SEVERITY_WEIGHT
        )

    @staticmethod
    def _count_entities(results: ProjectAnalysisResult) -> int:
        """Funciones, métodos y clases de los archivos analizados con éxito."""
        return sum(
            len(file.entities) + sum(len(entity.children) for entity in file.entities)
            for file in results.files.values()
            if file.was_successful
        )

    @staticmethod
    def _count_critical_errors(results: ProjectAnalysisResult) -> int:
        """Errores de análisis con severidad crítica."""
        return sum(
            1 for error in results.get_all_errors() if error.severity == ErrorSeverity.CRITICAL
        )

    def _entity_score(self, results: ProjectAnalysisResult, penalized_entities: float) -> float:
        """Score 0-100 a partir del número (ponderado) de entidades con problemas.

        ``100 * (1 - penalizadas / entidades)`` menos 10 puntos por error crítico
        (máximo 50). Sin entidades el score base es 100.
        """
        total_entities = self._count_entities(results)
        if total_entities == 0:
            return 100.0

        base_score = max(0.0, 100 - (penalized_entities / total_entities * 100))
        error_penalty = min(self._count_critical_errors(results) * 10, 50)
        return max(0.0, base_score - error_penalty)

    def _generate_dynamic_recommendations(
        self,
        problematic: dict[str, list[EntityAnalysisResult]] | dict[str, int],
    ) -> list[str]:
        """Genera recomendaciones dinámicas basadas en métricas problemáticas.

        Args:
            problematic: Diccionario con métricas y sus entidades problemáticas o conteos.
        """

        recommendations = []

        # Mapeo de métricas a recomendaciones genéricas
        metric_recommendations = {
            "cyclomatic_complexity": {
                "icon": "🔄",
                "priority": "Alta",
                "action": "Refactorizar",
                "description": "función(es) con alta complejidad ciclomática. Considere aplicar patrones como Strategy o Command.",
            },
            "cognitive_complexity": {
                "icon": "🧠",
                "priority": "Alta",
                "action": "Simplificar",
                "description": "función(es) con alta complejidad cognitiva. Extraiga métodos auxiliares y reduzca el anidamiento.",
            },
            "fan_in_out": {
                "icon": "🔗",
                "priority": "Media",
                "action": "Reducir acoplamiento en",
                "description": "entidad(es) con alto acoplamiento. Considere Dependency Injection o patrones de desacoplamiento.",
            },
            "lcom4": {
                "icon": "🎯",
                "priority": "Media",
                "action": "Mejorar cohesión en",
                "description": "clase(s) con baja cohesión. Considere dividir la clase en clases más específicas.",
            },
            "nesting_depth": {
                "icon": "📊",
                "priority": "Media",
                "action": "Reducir anidamiento en",
                "description": "función(es) con anidamiento excesivo. Use cláusulas de guarda y extracción de métodos.",
            },
        }

        total_issues = 0

        for metric_name, entities in problematic.items():
            # Determinar el conteo basado en el tipo de valor
            if isinstance(entities, list):
                if not entities:
                    continue
                count = len(entities)
            elif isinstance(entities, int):
                if entities <= 0:
                    continue
                count = entities
            else:
                continue  # Tipo no soportado

            total_issues += count

            config = metric_recommendations.get(
                metric_name,
                {
                    "icon": "⚠️",
                    "priority": "Media",
                    "action": "Revisar",
                    "description": (
                        f"entidad(es) con valores altos en {_metric_name_in_sentence(metric_name)}."
                    ),
                },
            )

            recommendation = (
                f"{config['icon']} Prioridad {config['priority']}: "
                f"{config['action']} {count} {config['description']}"
            )
            recommendations.append(recommendation)

        # Recomendación general si hay muchos problemas
        if total_issues > 10:
            recommendations.append(
                f"📋 Recomendación General: Con {total_issues} entidades problemáticas, "
                f"considere implementar un proceso de revisión de código más estricto "
                f"y establecer límites de complejidad en su pipeline de CI/CD."
            )

        return recommendations

    def create_project_report(self, results: ProjectAnalysisResult) -> dict[str, dict[str, int]]:
        """Genera distribuciones y totales del proyecto para los reportes.

        - file_size_distribution: ficheros small (<100 líneas), medium (100-500)
          y large (>500).
        - complexity_distribution: funciones y métodos clasificados según los
          umbrales "low" y "medium" de la complejidad ciclomática.
        - totals: suma de complejidad ciclomática y cognitiva de funciones y
          métodos, y líneas de código del proyecto.
        """
        file_size_distribution = {"small": 0, "medium": 0, "large": 0}
        for file_result in results.files.values():
            if file_result.line_count < 100:
                file_size_distribution["small"] += 1
            elif file_result.line_count <= 500:
                file_size_distribution["medium"] += 1
            else:
                file_size_distribution["large"] += 1

        thresholds = get_threshold_config().get_thresholds("cyclomatic_complexity")
        complexity_distribution = {"low": 0, "medium": 0, "high": 0}
        totals = {"cyclomatic_complexity": 0, "cognitive_complexity": 0}

        def classify(entity: EntityAnalysisResult) -> None:
            if entity.entity_type in ("function", "method"):
                cognitive = entity.metrics.get_metric_value("cognitive_complexity")
                if cognitive is not None:
                    totals["cognitive_complexity"] += int(cognitive)
                value = entity.metrics.get_metric_value("cyclomatic_complexity")
                if value is not None:
                    totals["cyclomatic_complexity"] += int(value)
                    if value < thresholds["low"]:
                        complexity_distribution["low"] += 1
                    elif value < thresholds["medium"]:
                        complexity_distribution["medium"] += 1
                    else:
                        complexity_distribution["high"] += 1
            for child in entity.children:
                classify(child)

        for file_result in results.files.values():
            for entity in file_result.entities:
                classify(entity)

        return {
            "file_size_distribution": file_size_distribution,
            "complexity_distribution": complexity_distribution,
            "totals": {**totals, "lines_of_code": results.total_lines_of_code},
        }

    def create_performance_report(self, results: ProjectAnalysisResult) -> dict[str, Any]:
        """Genera un reporte de rendimiento del análisis."""

        total_files = len(results.files)
        successful_files = results.successful_files
        failed_files = results.failed_files

        # Calcular tiempo promedio por archivo (si está disponible)
        avg_time_per_file = results.analysis_time_ms / total_files if total_files > 0 else 0

        return {
            "analysis_performance": {
                "total_analysis_time_ms": results.analysis_time_ms,
                "total_files_processed": total_files,
                "successful_files": successful_files,
                "failed_files": failed_files,
                "success_rate_percent": (
                    (successful_files / total_files * 100) if total_files > 0 else 0
                ),
                "average_time_per_file_ms": avg_time_per_file,
                "total_lines_processed": results.total_lines_of_code,
            },
            "file_statistics": {
                "largest_file_lines": max(
                    (file.line_count for file in results.files.values()),
                    default=0,
                ),
                "average_file_size_lines": (
                    results.total_lines_of_code / total_files if total_files > 0 else 0
                ),
                "files_with_errors": len([file for file in results.files.values() if file.errors]),
            },
        }

    def get_top_entities_by_metric(
        self,
        results: ProjectAnalysisResult,
        metric_name: str,
        limit: int = 10,
        entity_types: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Obtiene las entidades con los valores más altos para una métrica específica."""

        entity_types = entity_types or ["function", "class", "method"]
        entities_with_values: list[dict[str, Any]] = []

        def add_entity(
            entity: EntityAnalysisResult, file_path: str, parent_name: str | None = None
        ) -> None:
            if entity.entity_type not in entity_types:
                return
            value = self._extract_metric_scalar(entity, metric_name)
            if value is None:
                return
            entities_with_values.append(
                {
                    "entity_name": f"{parent_name}.{entity.name}" if parent_name else entity.name,
                    "entity_type": entity.entity_type,
                    "file_path": str(file_path),
                    "line_start": entity.source_info.get("line_start"),
                    "metric_value": value,
                }
            )

        for file_path, file_result in results.files.items():
            if not file_result.was_successful:
                continue

            for entity in file_result.entities:
                add_entity(entity, file_path)

                # Incluir métodos de clases
                for child in entity.children:
                    add_entity(child, file_path, parent_name=entity.name)

        # Ordenar por valor de métrica descendente
        entities_with_values.sort(key=lambda x: x["metric_value"], reverse=True)

        return entities_with_values[:limit]

    def _resolve_threshold_value(
        self, metric_name: str, level: str, profile: str | None = None
    ) -> float:
        """Obtiene el valor de umbral de ``metric_name`` para ``level``.

        Usa el perfil indicado o, si es None, el perfil activo de ``ThresholdConfig``.
        Si no hay umbrales configurados se usan valores por defecto fijos.
        """
        try:
            thresholds = get_threshold_config().get_thresholds(metric_name, profile=profile)
            # "very_high" usa "high" como mínimo
            key = level if level in ("low", "medium", "high") else "high"
            return thresholds.get(key, 0)
        except Exception:
            default_values = {"low": 5, "medium": 10, "high": 20}
            return default_values.get(level, 20)

    def get_entities_by_threshold_level(
        self,
        results: ProjectAnalysisResult,
        metric_name: str,
        level: str = "high",  # "low", "medium", "high", "very_high"
        profile: str | None = None,
    ) -> list[EntityAnalysisResult]:
        """Obtiene entidades que superan un nivel específico de threshold para una métrica.

        Los umbrales respetan el perfil activo (``strict``/``normal``/``permissive``)
        salvo que se indique ``profile`` explícitamente. Las clases solo se evalúan con
        métricas propias de clase.
        """
        return [
            info["entity"]
            for info in self._get_entities_with_file_info(results, metric_name, level, profile)
        ]

    def _get_entities_with_file_info(
        self,
        results: ProjectAnalysisResult,
        metric_name: str,
        level: str = "high",
        profile: str | None = None,
    ) -> list[dict[str, Any]]:
        """Obtiene entidades problemáticas junto con la información del archivo donde se encuentran.

        Las clases solo se evalúan con métricas propias de clase. Con el perfil activo
        (``profile`` None), las clases usan el umbral de su tipo en las métricas con
        escala propia (p. ej. líneas de código), como en ``find_problematic_entities``.

        Args:
            results: Resultados del análisis del proyecto
            metric_name: Nombre de la métrica a evaluar
            level: Nivel de threshold ("low", "medium", "high", "very_high")
            profile: Perfil de umbrales (None para usar el perfil activo)

        Returns:
            Lista de diccionarios con información de entidad y archivo, de mayor a menor
            valor de la métrica
        """
        threshold_for = self._entity_threshold_resolver(metric_name, level, profile)
        entities_with_file: list[dict[str, Any]] = []

        for file_path, entity in _iter_successful_entities(results):
            if not _is_evaluated(entity, metric_name):
                continue
            value = self._extract_metric_scalar(entity, metric_name)
            if value is not None and value >= threshold_for(entity):
                entities_with_file.append(
                    {"entity": entity, "file_path": file_path, "metric_value": value}
                )

        # Ordenar por valor de métrica descendente
        entities_with_file.sort(key=lambda x: x["metric_value"], reverse=True)

        return entities_with_file

    def _entity_threshold_resolver(
        self, metric_name: str, level: str, profile: str | None
    ) -> Callable[[EntityAnalysisResult], float]:
        """Devuelve la función que da el umbral de ``level`` aplicable a cada entidad.

        Con un perfil explícito todas las entidades usan su umbral. Con el perfil activo
        (``profile`` None), las entidades que no son funciones usan el umbral de su tipo
        si la métrica lo define, calculado una sola vez por tipo.
        """
        threshold_value = self._resolve_threshold_value(metric_name, level, profile)
        if profile is not None:
            return lambda entity: threshold_value

        threshold_level = level if level in ("low", "medium", "high") else "high"
        by_entity_type: dict[str, float] = {}

        def threshold_for(entity: EntityAnalysisResult) -> float:
            entity_type = _AGGREGATION_ENTITY_TYPES.get(getattr(entity, "entity_type", ""))
            if entity_type is None or entity_type == "function":
                return threshold_value
            if entity_type not in by_entity_type:
                by_entity_type[entity_type] = self._entity_threshold(
                    metric_name, entity_type, threshold_level, threshold_value
                )
            return by_entity_type[entity_type]

        return threshold_for

    def generate_detailed_quality_report(
        self, results: ProjectAnalysisResult
    ) -> dict[str, Any] | None:
        """Genera un reporte de calidad detallado basado en el threshold profile configurado.

        El score (``overall_score``) cuenta cada entidad una sola vez, ponderada por el
        nivel más grave que alcanza en alguna métrica: 1 si llega a VERY_HIGH
        (``valor >= high``) y 0.5 si su peor nivel es HIGH (``valor >= medium``). Es la
        misma base que el score básico (que cuenta 1 por entidad en HIGH o superior),
        así que con los mismos umbrales nunca es menor que él y coinciden cuando todos
        los problemas son graves. ``total_problems`` es el número de entidades
        distintas con alguna métrica en VERY_HIGH.

        Returns:
            None si el profile no requiere este tipo de análisis, Dict con el reporte en caso contrario.
        """

        # Obtener el threshold profile configurado
        threshold_profile = self.config.get("thresholds_profile", "normal")

        # Determinar si debe generarse este análisis según el profile
        if threshold_profile == "permissive":
            # Profile permissive solo usa análisis básico, con umbrales más altos (x1.5)
            return None

        from pypex.metrics import get_registry

        registry = get_registry()

        # Obtener todas las métricas registradas dinámicamente
        metrics_to_analyze = self._get_all_registered_metrics()

        detailed_analysis: dict[str, dict[str, Any]] = {}
        # Entidades distintas (por identidad) en VERY_HIGH y en HIGH o superior
        very_high_entities: dict[int, EntityAnalysisResult] = {}
        high_entities: dict[int, EntityAnalysisResult] = {}

        for metric_name in metrics_to_analyze:
            try:
                metric_instance = registry.get_metric(metric_name)

                # Obtener entidades problemáticas con información del archivo
                high_entities_with_file = self._get_entities_with_file_info(
                    results, metric_name, "high"
                )
                medium_entities_with_file = self._get_entities_with_file_info(
                    results, metric_name, "medium"
                )

                # Construir análisis detallado para esta métrica
                top_problematic = []
                for entity_info in high_entities_with_file[:5]:  # Top 5 más problemáticas
                    entity = entity_info["entity"]
                    file_path = entity_info["file_path"]
                    metric_value = entity_info["metric_value"]

                    if metric_value is not None:
                        interpretation = "N/A"
                        try:
                            interpretation = metric_instance.interpret(float(metric_value))
                        except Exception:
                            pass

                        top_problematic.append(
                            {
                                "entity": entity.name,
                                "type": entity.entity_type,
                                "value": metric_value,
                                "interpretation": interpretation,
                                "file": file_path,
                            }
                        )

                detailed_analysis[metric_name] = {
                    "high_complexity_entities": len(high_entities_with_file),
                    "medium_complexity_entities": len(medium_entities_with_file),
                    "top_problematic": top_problematic,
                }

                for info in high_entities_with_file:
                    very_high_entities[id(info["entity"])] = info["entity"]
                for info in medium_entities_with_file:
                    high_entities[id(info["entity"])] = info["entity"]

            except Exception as e:
                detailed_analysis[metric_name] = {"error": str(e)}

        high_only = high_entities.keys() - very_high_entities.keys()
        quality_score = self._entity_score(
            results,
            len(very_high_entities) * _VERY_HIGH_SEVERITY_WEIGHT
            + len(high_only) * _HIGH_SEVERITY_WEIGHT,
        )

        return {
            "analysis_type": "advanced",
            "threshold_profile": threshold_profile,
            "threshold_level": "high",
            "overall_score": quality_score,
            "total_entities_analyzed": self._count_entities(results),
            "metrics_analysis": detailed_analysis,
            "total_problems": len(very_high_entities),
            "recommendations": self._generate_dynamic_recommendations(
                {
                    metric: detailed_analysis[metric].get("high_complexity_entities", 0)
                    for metric in detailed_analysis
                    if isinstance(detailed_analysis[metric], dict)
                    and "high_complexity_entities" in detailed_analysis[metric]
                }
            ),
        }
