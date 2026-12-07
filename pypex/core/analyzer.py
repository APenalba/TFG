"""Analizador principal para el cálculo de métricas de complejidad en código Python.

Este módulo contiene la implementación principal del analizador PyPex, que coordina
todo el proceso de análisis de código Python. Maneja tanto archivos individuales
como proyectos completos, integrando parseo AST con cálculo de métricas.

Los pasos concretos viven en módulos internos: ``_file_analysis`` (lectura, parseo y
resultado de un archivo) y ``_project_analysis`` (resultado, progreso y métricas de un
proyecto). ``Analyzer`` los orquesta.

Classes:
    Analyzer: Coordinador principal del proceso de análisis

Note:
    Utiliza estrategia de fallback: Astroid para análisis avanzado, AST estándar
    como alternativa si Astroid falla.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pypex.core import _file_analysis, _project_analysis
from pypex.core.interfaces import (
    FileAnalysisResult,
    IAnalyzer,
    IASTParser,
    IFileProcessor,
    InvalidProjectError,
    ProjectAnalysisResult,
)
from pypex.core.project import Project
from pypex.core.results import ErrorSeverity
from pypex.parser.code_entities import Module as ModuleEntity
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger

if TYPE_CHECKING:
    from pypex.metrics.base import IMetric
    from pypex.metrics.engine import MetricsEngine

logger = get_logger(__name__)


# Centinela para distinguir "sin entrada en caché" de "Astroid falló" (None)
_MISSING = object()


def _elapsed_ms(start_time: float) -> float:
    return (time.time() - start_time) * 1000


def _new_metrics_engine(metrics: list[IMetric] | None) -> MetricsEngine:
    """Crea el motor de métricas (importado en tiempo de ejecución por imports circulares)."""
    from pypex.metrics.engine import MetricsEngine

    return MetricsEngine(specific_metrics=metrics)


class Analyzer(IAnalyzer):
    """Analizador principal para código Python con cálculo de métricas de complejidad.

    Esta clase coordina todo el proceso de análisis de código Python, desde la carga
    de archivos hasta el cálculo de métricas. Implementa la interfaz IAnalyzer y
    proporciona funcionalidades robustas para análisis tanto de archivos individuales
    como de proyectos completos.

    El analizador utiliza una estrategia de fallback que intenta primero usar Astroid
    para análisis avanzado y, si falla, utiliza el módulo AST estándar de Python.

    Attributes:
        config: Configuración del analizador obtenida del ConfigService
        file_processor: Procesador de archivos utilizado
        parser: Parser AST utilizado
        project_class: Clase utilizada para crear proyectos
        reporters: Lista de reporteros configurados
        metrics: Lista de métricas a calcular
        metrics_engine: Motor de métricas inicializado

    Example:
        >>> from pypex.core import Analyzer, FileProcessor
        >>> from pypex.parser.ast_parser import ASTParser
        >>>
        >>> analyzer = Analyzer(
        ...     file_processor=FileProcessor(),
        ...     parser=ASTParser()
        ... )
        >>> result = analyzer.analyze_file("mi_archivo.py")
        >>> print(f"Métricas calculadas: {len(result.entities)}")
    """

    def __init__(
        self,
        parser: IASTParser,
        file_processor: IFileProcessor,
        specific_metrics: list[IMetric] | None = None,
    ):
        """Inicializa el analizador con sus dependencias.

        Args:
            parser: Parser de código a utilizar
            file_processor: Procesador de archivos a utilizar
            specific_metrics: Lista opcional de métricas específicas a usar

        Note:
            Si no se especifican métricas, se utilizarán todas las disponibles.
        """
        logger.debug("Inicializando analizador de código")
        self.parser = parser
        self.file_processor = file_processor
        self.config = get_config()  # Configuración centralizada
        self.reporters: list[Any] = []

        # Configurar clase de proyecto desde configuración o usar por defecto
        self.project_class = Project
        self.metrics_engine = _new_metrics_engine(specific_metrics)

        # Caché de entidades de módulo activa solo durante analyze_project
        # para evitar parsear dos veces cada archivo.
        self._module_cache: dict[Path, ModuleEntity | None] | None = None
        logger.debug("Analizador inicializado correctamente")

    def set_reporters(self, reporters: list[Any]) -> None:
        """Configura los generadores de informes a utilizar.

        Args:
            reporters: Lista de reporteros a utilizar
        """
        self.reporters = reporters

    def set_metrics(self, metrics: list[IMetric]) -> None:
        """Configura las métricas a calcular durante el análisis.

        Args:
            metrics: Lista de métricas a utilizar
        """
        self.metrics = metrics
        self.metrics_engine = _new_metrics_engine(metrics)
        logger.debug(f"Motor de métricas configurado con {len(metrics)} métricas específicas")

    def _ensure_metrics_engine(self) -> MetricsEngine:
        """Asegura que el motor de métricas esté inicializado y lo devuelve."""
        if self.metrics_engine is None:
            logger.debug("Motor de métricas no inicializado, creando instancia por defecto.")
            self.metrics_engine = _new_metrics_engine(getattr(self, "metrics", None))
        return self.metrics_engine

    def _effective_config(self, config: dict[str, Any] | None) -> dict[str, Any]:
        """Configuración del análisis: la indicada o, si no hay, la global."""
        return config or self.config.get_all()

    # --- Archivos --------------------------------------------------------------------

    def analyze_file(
        self,
        file_path: str | Path,
        config: dict[str, Any] | None = None,
    ) -> FileAnalysisResult:
        """Analiza un archivo Python y calcula sus métricas.

        Args:
            file_path: Ruta al archivo a analizar.
            config: Configuración opcional para el análisis.

        Returns:
            FileAnalysisResult: Resultados del análisis. Si el archivo no existe o no es
            Python, el resultado contiene un error crítico.
        """
        start_time = time.time()
        path = Path(file_path)
        result, source = _file_analysis.new_file_result(self.parser, path)

        validation_error = _file_analysis.file_validation_error(path)
        if validation_error is None:
            self._analyze_valid_file(path, source, result)
        else:
            _file_analysis.add_file_error(
                result, validation_error, ErrorSeverity.CRITICAL, "file_analyzer"
            )

        result.analysis_time_ms = _elapsed_ms(start_time)
        return result

    def _analyze_valid_file(
        self, path: Path, source: str | None, result: FileAnalysisResult
    ) -> None:
        """Analiza un archivo Python existente; un fallo inesperado es un error crítico."""
        logger.debug(f"Analizando archivo: {path}")
        try:
            module_entity = self._analyze_module(path, source, result)
            if self._module_cache is not None:
                self._module_cache[path.resolve()] = module_entity
        except Exception as e_critical:
            logger.error(f"Error crítico al analizar {path}: {e_critical}")
            _file_analysis.add_file_error(
                result, f"Critical error: {e_critical}", ErrorSeverity.CRITICAL, "file_analyzer"
            )

    def _analyze_module(
        self, path: Path, source: str | None, result: FileAnalysisResult
    ) -> ModuleEntity | None:
        """Calcula las métricas del módulo con Astroid o, si falla, con AST estándar.

        Returns:
            La entidad de módulo construida por Astroid (aunque fallen sus métricas), o
            None si Astroid no pudo construirla.
        """
        module_entity: ModuleEntity | None = None
        try:
            logger.debug(f"Intentando análisis con astroid para {path}")
            module_entity = _file_analysis.build_module_entity(self.parser, path, source)
            if module_entity:
                _file_analysis.apply_module_metrics(
                    self._ensure_metrics_engine(), module_entity, result
                )
            logger.debug(f"Análisis con astroid completado para {path}")
        except Exception as e_astroid:
            _file_analysis.apply_ast_fallback(self.parser, source, result, e_astroid)
        return module_entity

    # --- Proyectos -------------------------------------------------------------------

    def analyze_project(
        self,
        path: str | Path,
        config: dict[str, Any] | None = None,
    ) -> ProjectAnalysisResult:
        """Analiza un proyecto completo en la ruta especificada.

        Args:
            path: Ruta al directorio del proyecto
            config: Configuración opcional para el análisis

        Returns:
            ProjectAnalysisResult: Resultados completos del análisis. Si la ruta no es un
            directorio o no contiene archivos Python válidos, el resultado contiene un
            error crítico.
        """
        start_time = time.time()
        path_obj = Path(path)
        result = _project_analysis.directory_result(path_obj)

        if path_obj.exists() and path_obj.is_dir():
            self._analyze_project_directory(path_obj, self._effective_config(config), result)
        else:
            _project_analysis.add_critical_error(
                result,
                f"El directorio del proyecto {path_obj} no existe o no es un directorio.",
                "project_analyzer",
            )

        result.analysis_time_ms = _elapsed_ms(start_time)
        return result

    def _analyze_project_directory(
        self, path_obj: Path, project_config: dict[str, Any], result: ProjectAnalysisResult
    ) -> None:
        """Analiza los archivos del proyecto en ``path_obj`` y sus métricas de proyecto."""
        logger.info(f"Analizando proyecto en: {path_obj}")
        project_manager = self._create_project_manager(path_obj, result)
        if project_manager is None:
            return
        module_entities = self._analyze_project_files(
            project_manager.python_files, project_config, result
        )
        if module_entities:
            _project_analysis.calculate_project_metrics(
                self._ensure_metrics_engine(), result, module_entities
            )

    def _create_project_manager(
        self, path_obj: Path, result: ProjectAnalysisResult
    ) -> Project | None:
        """Crea el gestor del proyecto; None (con el error registrado) si no es válido."""
        try:
            project_manager = self.project_class(
                path=path_obj,
                file_processor=self.file_processor,
                ast_parser=self.parser,
            )
            if project_manager.python_files:
                return project_manager
            message = f"El directorio {path_obj} no contiene archivos Python válidos."
        except InvalidProjectError as ipe:
            message = str(ipe)
        except Exception as e_proj_init:
            message = f"Error al inicializar el gestor de proyecto: {e_proj_init}"
        _project_analysis.add_critical_error(result, message, "project_manager")
        return None

    def _analyze_project_files(
        self,
        python_files: list[Path],
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
    ) -> list[ModuleEntity]:
        """Analiza cada archivo del proyecto y devuelve las entidades de módulo obtenidas."""
        module_entities: list[ModuleEntity] = []
        result.total_files = len(python_files)

        self._module_cache = {}
        try:
            _project_analysis.analyze_with_progress(
                python_files,
                not project_config.get("no_progress_bar", False),
                lambda file_path: self._analyze_project_file(
                    file_path, project_config, result, module_entities
                ),
            )
        finally:
            self._module_cache = None
        return module_entities

    def _analyze_project_file(
        self,
        file_path: Path,
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
        module_entities: list[ModuleEntity],
    ) -> None:
        """Analiza un archivo del proyecto y acumula su resultado en ``result``."""
        file_result = self.analyze_file(file_path, project_config)
        _project_analysis.record_file_result(result, file_path, file_result)
        if file_result.was_successful:
            self._take_module_entity(file_path, file_result, module_entities)

    def _take_module_entity(
        self,
        file_path: Path,
        file_result: FileAnalysisResult,
        module_entities: list[ModuleEntity],
    ) -> None:
        """Añade la entidad de módulo ya parseada en ``analyze_file`` para las métricas de proyecto."""
        cache = self._module_cache if self._module_cache is not None else {}
        cached_module = cache.pop(file_path.resolve(), _MISSING)
        if cached_module is _MISSING:
            # analyze_file sustituido (p. ej. en tests o subclases): reparsear
            self._collect_module_entity(file_path, file_result, module_entities)
        elif cached_module is not None:
            module_entities.append(cast("ModuleEntity", cached_module))

    def _collect_module_entity(
        self,
        file_path: Path,
        file_result: FileAnalysisResult,
        module_entities: list[ModuleEntity],
    ) -> None:
        """Recopila entidades de módulo para el análisis de proyecto."""
        module_entity = _file_analysis.rebuild_module_entity(self.parser, file_path)
        if module_entity:
            module_entities.append(module_entity)

    # --- Punto de entrada --------------------------------------------------------------

    def analyze(
        self, path: str | Path, config: dict[str, Any] | None = None
    ) -> ProjectAnalysisResult:
        """Analiza la ruta especificada, que puede ser un archivo o directorio.

        Args:
            path: Ruta al archivo o directorio a analizar.
            config: Configuración opcional para el análisis.

        Returns:
            ProjectAnalysisResult: Resultados del análisis. Si la ruta no existe o no es
            un archivo ni un directorio, el resultado contiene un error crítico.
        """
        path_obj = Path(path)
        if not path_obj.exists():
            result = _project_analysis.invalid_path_result(
                path_obj, f"La ruta {path_obj} no existe."
            )
        elif path_obj.is_file():
            result = self._analyze_single_file(path_obj, self._effective_config(config))
        elif path_obj.is_dir():
            result = self.analyze_project(path_obj, self._effective_config(config))
        else:
            result = _project_analysis.invalid_path_result(
                path_obj, f"La ruta {path_obj} no es un archivo o directorio analizable."
            )
        return result

    def _analyze_single_file(self, path_obj: Path, config: dict[str, Any]) -> ProjectAnalysisResult:
        """Analiza un archivo suelto como un proyecto de un solo archivo."""
        result = _project_analysis.single_file_result(path_obj)
        exclusion_reason = _file_analysis.single_file_exclusion(self.file_processor, path_obj)
        if exclusion_reason is not None:
            _project_analysis.add_exclusion_warning(result, path_obj, exclusion_reason)
        else:
            file_result = self.analyze_file(path_obj, config)
            _project_analysis.record_file_result(result, path_obj, file_result)
            result.analysis_time_ms = file_result.analysis_time_ms
        return result
