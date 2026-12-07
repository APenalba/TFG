"""Motor de cálculo de métricas para análisis de código Python.

Este módulo implementa el motor principal que coordina el cálculo de métricas
sobre entidades de código. Actúa como intermediario entre el analizador y el
registro de métricas, proporcionando una API unificada para aplicar métricas.

Classes:
    MetricsEngine: Motor principal para cálculo de métricas

Note:
    El motor puede usar todas las métricas registradas o un subconjunto específico.
    Maneja automáticamente errores en métricas individuales sin afectar el análisis global.
    Cada cálculo multinivel (clase, módulo, proyecto) se ejecuta dentro de un ámbito de
    memoización: cada métrica recorre el AST de cada entidad una sola vez por ámbito, y
    la caché se descarta al terminar.
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager

from pypex.core.results import (
    AnalysisError,
    EntityAnalysisResult,
    ErrorSeverity,
    MetricsResult,
)
from pypex.metrics._memo import memoization_scope
from pypex.metrics.base import IMetric, entity_type_of
from pypex.metrics.registry import get_registry
from pypex.parser.code_entities import (
    Class,
    CodeEntity,
    Function,
    Module,
    Project,
)
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def _entity_type(entity: CodeEntity) -> str:
    """Tipo de entidad del resultado (``function``, ``method``, ``class``, ``module``...)."""
    if isinstance(entity, Function):
        return "method" if getattr(entity, "is_method", False) else "function"
    return entity_type_of(entity) or "unknown"


def _metric_error(message: str) -> AnalysisError:
    """Aviso del motor por una métrica que no se pudo calcular."""
    return AnalysisError(
        message=message, severity=ErrorSeverity.WARNING, component="metrics_engine"
    )


def _source_info(entity: CodeEntity) -> dict[str, int]:
    """Ubicación de la entidad en el fichero fuente."""
    return {"line_start": entity.line_start, "line_end": entity.line_end}


class MetricsEngine:
    """Motor de cálculo de métricas para entidades de código Python.

    Esta clase coordina el cálculo de métricas aplicando automáticamente todas
    las métricas registradas o un subconjunto específico a las entidades de código.
    Proporciona una API unificada para el análisis de funciones, clases, módulos y proyectos.

    Attributes:
        registry: Registro de métricas disponibles
        specific_metrics: Lista opcional de métricas específicas a usar

    Example:
        >>> engine = MetricsEngine()
        >>> resultado = engine.calculate_all(mi_funcion)
        >>> print(resultado.metrics)

    Note:
        Los errores en métricas individuales se capturan y reportan sin detener
        el análisis completo. Las métricas que no aplican devuelven None.
        ``calculate_all_for_class``, ``calculate_all_for_module``,
        ``calculate_all_for_project`` y ``get_entities_from_module`` memoizan los
        cálculos por entidad solo mientras se ejecutan (ver ``memoization_scope``).
    """

    def __init__(self, specific_metrics: list[IMetric] | None = None):
        """Inicializa el motor de métricas.

        Args:
            specific_metrics: Lista opcional de métricas específicas a utilizar.
                Si no se proporciona (``None``), se usarán todas las métricas registradas;
                una lista vacía no aplica ninguna. No modifica el registro global.
        """
        self.registry = get_registry()
        self.specific_metrics: list[IMetric] | None = (
            list(specific_metrics) if specific_metrics is not None else None
        )
        logger.debug("Motor de métricas inicializado")

    @staticmethod
    def memoization_scope() -> AbstractContextManager[None]:
        """Ámbito en el que cada métrica calcula cada entidad una sola vez.

        Permite compartir la caché entre varias llamadas al motor sobre las mismas
        entidades (p. ej. ``calculate_all_for_module`` y ``get_entities_from_module``).
        Es reentrante y la caché se vacía al salir del ámbito más externo, por lo que
        no retiene entidades ni sirve valores obsoletos en análisis posteriores.

        Example:
            >>> with engine.memoization_scope():
            ...     module_metrics = engine.calculate_all_for_module(module)
            ...     entities = engine.get_entities_from_module(module)
        """
        return memoization_scope()

    def _get_metrics_to_apply(self) -> list[IMetric]:
        """Devuelve las métricas a aplicar: las específicas o todas las registradas.

        Una lista específica vacía significa «ninguna métrica», no «todas».
        """
        if self.specific_metrics is not None:
            return self.specific_metrics
        return self.registry.get_all_metrics_instances()

    def calculate_all(self, entity: CodeEntity) -> MetricsResult:
        """Calcula todas las métricas aplicables a una entidad.

        Args:
            entity: Entidad de código a analizar.

        Returns:
            MetricsResult: Resultado unificado de métricas para la entidad.
        """
        logger.debug(
            f"Calculando todas las métricas para la entidad: {entity.name} (Tipo: {type(entity).__name__})"
        )

        metrics_to_apply = self._get_metrics_to_apply()
        metrics_dict: dict[str, float | dict[str, float]] = {}
        errors: list[AnalysisError] = []
        entity_type = _entity_type(entity)

        for metric in metrics_to_apply:
            try:
                # IMetric.calculate ahora devuelve Union[float, Dict[str, float], None]
                result = metric.calculate(entity)

                # Solo incluir métricas que devuelven valores (no None)
                if result is not None:
                    metrics_dict[metric.name] = result
                else:
                    logger.debug(
                        f"Métrica '{metric.name}' no aplica a {entity_type}: {entity.name}"
                    )

            except Exception as e:
                logger.warning(f"Error al calcular métrica '{metric.name}' para {entity.name}: {e}")
                errors.append(_metric_error(f"Error calculando {metric.name}: {e}"))
                # No agregamos valores de fallback para errores

        return MetricsResult(
            entity_name=entity.name,
            entity_type=entity_type,
            metrics=metrics_dict,
            errors=errors,
        )

    def calculate_all_for_function(self, function: Function) -> MetricsResult:
        """Calcula todas las métricas aplicables a una función.

        Args:
            function: Función a analizar.

        Returns:
            MetricsResult: Resultado unificado de métricas para la función.
        """
        logger.debug(f"Calculando métricas para función: {function.name}")
        return self.calculate_all(function)

    def calculate_all_for_class(self, cls: Class) -> EntityAnalysisResult:
        """Calcula todas las métricas aplicables a una clase y sus métodos.

        Args:
            cls: Clase a analizar.

        Returns:
            EntityAnalysisResult: Resultado completo del análisis de la clase.
        """
        logger.debug(f"Calculando métricas para clase: {cls.name}")
        with memoization_scope():
            return self._class_result(cls)

    def _class_result(self, cls: Class) -> EntityAnalysisResult:
        """Resultado de la clase con un hijo por método (dentro de un ámbito memoizado)."""
        # Métricas de la definición de la clase
        class_metrics = self.calculate_all(cls)

        # Crear resultado de entidad
        class_result = EntityAnalysisResult(
            name=cls.name,
            entity_type="class",
            metrics=class_metrics,
            source_info=_source_info(cls),
        )

        # Calcular métricas para cada método
        for method in cls.methods:
            method_metrics = self.calculate_all(method)
            method_result = EntityAnalysisResult(
                name=method.name,
                entity_type="method",
                metrics=method_metrics,
                source_info=_source_info(method),
            )
            class_result.children.append(method_result)

        return class_result

    def calculate_all_for_module(self, module: Module) -> MetricsResult:
        """Calcula todas las métricas aplicables a un módulo.

        Args:
            module: Módulo a analizar.

        Returns:
            MetricsResult: Resultado unificado de métricas para el módulo.
        """
        logger.debug(f"Calculando métricas para módulo: {module.name}")
        with memoization_scope():
            return self.calculate_all(module)

    def calculate_all_for_project(self, project: Project) -> MetricsResult:
        """Calcula todas las métricas aplicables a un proyecto.

        Args:
            project: Proyecto a analizar.

        Returns:
            MetricsResult: Resultado unificado de métricas para el proyecto.
        """
        logger.debug(f"Calculando métricas para proyecto: {project.name}")
        with memoization_scope():
            return self._project_result(project)

    def _project_result(self, project: Project) -> MetricsResult:
        """Métricas de proyecto de todas las métricas (dentro de un ámbito memoizado)."""
        metrics_dict: dict[str, float | dict[str, float]] = {}
        errors: list[AnalysisError] = []
        metrics_to_apply = self._get_metrics_to_apply()

        for metric in metrics_to_apply:
            try:
                # Usar metric.calculate_project() que devuelve Optional[Dict[str, float]]
                project_result = metric.calculate_project(project)

                # Solo incluir métricas que devuelven valores (no None)
                if project_result is not None:
                    metrics_dict[metric.name] = project_result
                else:
                    logger.debug(f"Métrica '{metric.name}' no aplica a proyecto: {project.name}")

            except Exception as e:
                logger.warning(
                    f"Error al calcular métrica de proyecto '{metric.name}' para el proyecto {project.name}: {str(e)}"
                )
                errors.append(
                    _metric_error(f"Error calculando métrica de proyecto {metric.name}: {e}")
                )
                # No agregamos valores de fallback para errores

        return MetricsResult(
            entity_name=project.name,
            entity_type="project",
            metrics=metrics_dict,
            errors=errors,
        )

    def get_entities_from_module(self, module: Module) -> list[EntityAnalysisResult]:
        """Extrae entidades (funciones y clases) de un módulo con sus métricas.

        Args:
            module: Módulo a procesar.

        Returns:
            List[EntityAnalysisResult]: Lista de entidades analizadas.
        """
        with memoization_scope():
            return list(self._module_entities(module))

    def _module_entities(self, module: Module) -> Iterator[EntityAnalysisResult]:
        """Funciones del módulo y, después, sus clases con sus métricas."""
        for func in module.functions:
            yield EntityAnalysisResult(
                name=func.name,
                entity_type="function",
                metrics=self.calculate_all(func),
                source_info=_source_info(func),
            )
        for cls in module.classes:
            yield self.calculate_all_for_class(cls)

    def get_metrics_info(self) -> dict[str, dict]:
        """Obtiene información sobre todas las métricas disponibles (descripción, umbrales).

        Returns:
            Dict: Diccionario con información sobre las métricas disponibles.
        """
        metrics_info = {}

        for metric in self._get_metrics_to_apply():
            try:
                metrics_info[metric.name] = {
                    "name": metric.name,
                    "description": metric.description,
                    "thresholds": metric.get_thresholds(),
                }
            except Exception as e:
                logger.warning(f"No se pudo obtener información de una métrica: {str(e)}")

        return metrics_info
