"""Analizador principal para el cálculo de métricas de complejidad en código Python.

Este módulo contiene la implementación principal del analizador PyPex, que coordina
todo el proceso de análisis de código Python. Maneja tanto archivos individuales
como proyectos completos, integrando parseo AST con cálculo de métricas.

Los pasos concretos viven en módulos internos: ``_file_analysis`` (lectura, parseo y
resultado de un archivo) y ``_project_analysis`` (resultado, progreso y métricas de un
proyecto). ``Analyzer`` los orquesta.

Con ``max_workers > 1`` los archivos de un proyecto se analizan en paralelo en
procesos independientes (``ProcessPoolExecutor``). Cada proceso devuelve el
``FileAnalysisResult`` (serializable) de su archivo; los resultados se registran en el
orden de los archivos y las métricas de proyecto se calculan en el proceso principal,
así que el resultado es idéntico al del análisis secuencial.

Con ``cache_dir`` los resultados de los archivos de un proyecto se guardan en una caché
en disco (``_cache.AnalysisCache``) por hash de su contenido y del de los archivos que
importan. En el siguiente análisis solo se vuelven a analizar los archivos que cambiaron
(o que dependen de uno que cambió); las métricas de proyecto se reutilizan si no cambió
ninguno. El resultado es idéntico al de un análisis sin caché.

Classes:
    Analyzer: Coordinador principal del proceso de análisis

Note:
    Utiliza estrategia de fallback: Astroid para análisis avanzado, AST estándar
    como alternativa si Astroid falla.
"""

from __future__ import annotations

import atexit
import dataclasses
import gc
import multiprocessing
import pickle
import sys
import sysconfig
import time
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict, Unpack, cast

import astroid

from pypex.core import _file_analysis, _project_analysis
from pypex.core._cache import AnalysisCache, ProjectCacheSession, analysis_fingerprint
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
from pypex.services.logging_service import configure_logging, get_logger

if TYPE_CHECKING:
    from pypex.metrics.base import IMetric
    from pypex.metrics.engine import MetricsEngine

logger = get_logger(__name__)


# Entidad de módulo de un archivo del proyecto, o su ruta si su resultado vino de la
# caché (la entidad se construye después, solo si hace falta)
_ModuleSlot = ModuleEntity | Path

# Centinela para distinguir "sin entrada en caché" de "Astroid falló" (None)
_MISSING = object()

# Directorios de la biblioteca estándar y de los paquetes instalados: sus módulos se
# conservan en la caché de Astroid entre análisis porque no cambian.
_LIBRARY_DIRS = tuple(
    {sysconfig.get_path(name) for name in ("stdlib", "platstdlib", "purelib", "platlib")}
)


def _elapsed_ms(start_time: float) -> float:
    """Milisegundos transcurridos desde ``start_time`` (``time.perf_counter()``)."""
    return (time.perf_counter() - start_time) * 1000


def _new_metrics_engine(metrics: list[IMetric] | None) -> MetricsEngine:
    """Crea el motor de métricas (importado en tiempo de ejecución por imports circulares)."""
    from pypex.metrics.engine import MetricsEngine

    return MetricsEngine(specific_metrics=metrics)


class AnalyzerOptions(TypedDict, total=False):
    """Opciones de ``Analyzer``, que se pasan por nombre.

    Attributes:
        max_workers: Procesos con los que se analizan los archivos de un proyecto. Con 1
            (por defecto) el análisis es secuencial; con más, los archivos se analizan
            en paralelo con el mismo resultado.
        cache_dir: Directorio de la caché en disco de los resultados de los archivos de
            un proyecto. Con None (por defecto) no se usa caché.
    """

    max_workers: int
    cache_dir: Path | str | None


def _max_workers(options: AnalyzerOptions) -> int:
    """Número de procesos de ``options`` (1 por defecto), validando las opciones.

    Raises:
        TypeError: Si hay una opción desconocida.
        ValueError: Si ``max_workers`` es menor que 1.
    """
    unknown = sorted(set(options) - AnalyzerOptions.__optional_keys__)
    if unknown:
        raise TypeError(f"Opciones de Analyzer desconocidas: {', '.join(unknown)}")
    max_workers = options.get("max_workers", 1)
    if max_workers < 1:
        raise ValueError(f"max_workers debe ser >= 1 (recibido: {max_workers})")
    return max_workers


def _new_cache(options: AnalyzerOptions) -> AnalysisCache | None:
    """Caché en disco del directorio ``cache_dir`` de ``options``, o None si no se pide."""
    cache_dir = options.get("cache_dir")
    return AnalysisCache(cache_dir) if cache_dir is not None else None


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
        **options: Unpack[AnalyzerOptions],
    ):
        """Inicializa el analizador con sus dependencias.

        Args:
            parser: Parser de código a utilizar
            file_processor: Procesador de archivos a utilizar
            specific_metrics: Lista opcional de métricas específicas a usar
            **options: ``max_workers`` (procesos de análisis, 1 por defecto) y
                ``cache_dir`` (directorio de la caché en disco, sin caché por defecto);
                ver ``AnalyzerOptions``.

        Raises:
            TypeError: Si se pasa una opción desconocida.
            ValueError: Si ``max_workers`` es menor que 1.

        Note:
            Si no se especifican métricas, se utilizarán todas las disponibles.
        """
        logger.debug("Inicializando analizador de código")
        self.max_workers = _max_workers(options)
        self.parser = parser
        self.file_processor = file_processor
        self.config = get_config()  # Configuración centralizada
        self.reporters: list[Any] = []

        # Configurar clase de proyecto desde configuración o usar por defecto
        self.project_class = Project
        # Métricas específicas (None: todas las registradas); set_metrics las reemplaza
        self.metrics: list[IMetric] | None = specific_metrics
        self._specific_metrics = specific_metrics
        self.metrics_engine = _new_metrics_engine(specific_metrics)

        # Caché de entidades de módulo activa solo durante analyze_project
        # para evitar parsear dos veces cada archivo.
        self._module_cache: dict[Path, ModuleEntity | None] | None = None
        # Raíz del proyecto en análisis (None fuera de analyze_project): da nombre a
        # los módulos fuera de un paquete clásico (PEP 420) para resolver sus imports.
        self._project_root: Path | None = None
        # Caché en disco (opcional) y su sesión, activa solo durante analyze_project
        self.cache = _new_cache(options)
        self._cache_session: ProjectCacheSession | None = None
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
        self._specific_metrics = metrics
        self.metrics_engine = _new_metrics_engine(metrics)
        logger.debug(f"Motor de métricas configurado con {len(metrics)} métricas específicas")

    def _ensure_metrics_engine(self) -> MetricsEngine:
        """Asegura que el motor de métricas esté inicializado y lo devuelve."""
        if self.metrics_engine is None:
            logger.debug("Motor de métricas no inicializado, creando instancia por defecto.")
            self.metrics_engine = _new_metrics_engine(self.metrics)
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
            Python, el resultado contiene un error crítico (y el archivo no se lee).
        """
        start_time = time.perf_counter()
        path = Path(file_path)

        validation_error = _file_analysis.file_validation_error(path)
        if validation_error is None:
            result, source = _file_analysis.new_file_result(self.parser, path)
            self._analyze_valid_file(path, source, result)
        else:
            result = _file_analysis.failed_file_result(path, validation_error, "file_analyzer")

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
            module_entity = _file_analysis.build_module_entity(
                self.parser, path, source, self._project_root
            )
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
        start_time = time.perf_counter()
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
        _forget_project_modules()
        python_files = project_manager.python_files
        self._cache_session = _open_cache_session(self, python_files, result)
        try:
            with _project_on_sys_path(result.root_path):
                module_entities = self._analyze_project_files(python_files, project_config, result)
                self._calculate_project_metrics(result, module_entities)
        finally:
            self._cache_session = None

    def _calculate_project_metrics(
        self, result: ProjectAnalysisResult, module_entities: list[ModuleEntity]
    ) -> None:
        """Calcula las métricas de proyecto o las toma de la caché."""
        session = self._cache_session
        if session is not None and session.restore_project_metrics(result):
            return
        if module_entities:
            _project_analysis.calculate_project_metrics(
                self._ensure_metrics_engine(), result, module_entities
            )
        if session is not None:
            session.store_project_metrics(result)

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
        """Analiza cada archivo del proyecto y devuelve las entidades de módulo obtenidas.

        Con ``max_workers > 1`` y varios archivos, el análisis se reparte entre procesos.
        """
        result.total_files = len(python_files)
        to_analyze = self._files_to_analyze(python_files)
        setup = self._parallel_setup(to_analyze, project_config, result.root_path)

        self._module_cache = {}
        self._project_root = result.root_path
        try:
            if setup is None:
                modules = self._analyze_files_sequentially(python_files, project_config, result)
            else:
                modules = self._analyze_files_in_parallel(
                    python_files, project_config, result, setup
                )
            module_entities = self._resolve_cached_modules(modules)
        finally:
            self._module_cache = None
            self._project_root = None
        return module_entities

    # --- Caché de resultados -----------------------------------------------------------

    def _files_to_analyze(self, python_files: list[Path]) -> list[Path]:
        """Archivos sin resultado en caché (todos si no hay caché)."""
        session = self._cache_session
        return python_files if session is None else session.misses(python_files)

    def _record_cached_result(
        self, file_path: Path, result: ProjectAnalysisResult, modules: list[_ModuleSlot]
    ) -> bool:
        """Registra el resultado en caché de ``file_path``; False si no lo hay.

        Su entidad de módulo queda pendiente (la ruta en ``modules``): solo se construye
        si las métricas de proyecto no están también en caché.
        """
        session = self._cache_session
        cached = session.cached(file_path) if session is not None else None
        if cached is None:
            return False
        _project_analysis.record_file_result(result, file_path, cached)
        if cached.was_successful:
            modules.append(file_path)
        return True

    def _store_in_cache(self, file_path: Path, file_result: FileAnalysisResult) -> None:
        """Guarda en la caché (si la hay) el resultado recién calculado de ``file_path``."""
        if self._cache_session is not None:
            self._cache_session.store(file_path, file_result)

    def _resolve_cached_modules(self, modules: list[_ModuleSlot]) -> list[ModuleEntity]:
        """Entidades de módulo en orden, construyendo las de los archivos en caché.

        Si las métricas de proyecto están en caché no se construyen (no hacen falta).
        """
        session = self._cache_session
        skip_cached = session is not None and session.has_project_metrics()
        module_entities: list[ModuleEntity] = []
        for module in modules:
            if isinstance(module, ModuleEntity):
                module_entities.append(module)
            elif not skip_cached:
                rebuilt = _file_analysis.rebuild_module_entity(
                    self.parser, module, self._project_root
                )
                if rebuilt:
                    module_entities.append(rebuilt)
        return module_entities

    # --- Análisis secuencial -----------------------------------------------------------

    def _analyze_files_sequentially(
        self,
        python_files: list[Path],
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
    ) -> list[_ModuleSlot]:
        """Analiza los archivos uno a uno en este proceso."""
        module_entities: list[_ModuleSlot] = []
        _project_analysis.analyze_with_progress(
            python_files,
            _shows_progress_bar(project_config),
            lambda file_path: self._analyze_project_file(
                file_path, project_config, result, module_entities
            ),
        )
        return module_entities

    # --- Análisis en paralelo ----------------------------------------------------------

    def _parallel_setup(
        self, python_files: list[Path], project_config: dict[str, Any], project_root: Path
    ) -> _WorkerSetup | None:
        """Preparación de los procesos, o None si el análisis debe ser secuencial.

        ``python_files`` son los archivos a analizar (los que no están en caché). Es
        secuencial con ``max_workers=1``, con un solo archivo o si las dependencias
        del analizador (parser, métricas, configuración) no se pueden serializar.
        """
        workers = min(self.max_workers, len(python_files))
        if workers < 2:
            return None
        setup = _WorkerSetup(
            workers=workers,
            parser=self.parser,
            file_processor=self.file_processor,
            specific_metrics=self._specific_metrics,
            config=self.config.get_all(),
            project_root=project_root,
        )
        try:
            pickle.dumps((setup, project_config))
        except Exception as e:
            logger.warning(f"Análisis paralelo no disponible ({e}); se analiza secuencialmente")
            return None
        return setup

    def _analyze_files_in_parallel(
        self,
        python_files: list[Path],
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
        setup: _WorkerSetup,
    ) -> list[_ModuleSlot]:
        """Analiza los archivos en procesos y registra los resultados en su orden.

        Los procesos devuelven la entidad de módulo sin sus nodos de Astroid (que no se
        pueden enviar entre procesos); aquí se vuelven a asignar, en orden, para las
        métricas de proyecto, que se calculan en este proceso. Los archivos en caché no
        se envían a los procesos.
        """
        module_entities: list[_ModuleSlot] = []
        with _new_worker_pool(setup) as executor:
            futures = _submit_files(executor, self._files_to_analyze(python_files), project_config)
            _project_analysis.analyze_with_progress(
                python_files,
                _shows_progress_bar(project_config),
                lambda file_path: self._record_worker_result(
                    file_path, futures, result, module_entities
                ),
            )
        return module_entities

    def _record_worker_result(
        self,
        file_path: Path,
        futures: Iterator[Future[_WorkerOutput]],
        result: ProjectAnalysisResult,
        module_entities: list[_ModuleSlot],
    ) -> None:
        """Registra el resultado de un proceso y recopila la entidad de su módulo.

        Si ``file_path`` está en caché se registra ese resultado y no consume futuro.
        """
        if self._record_cached_result(file_path, result, module_entities):
            return
        file_result, detached = _worker_output(file_path, next(futures))
        self._store_in_cache(file_path, file_result)
        _project_analysis.record_file_result(result, file_path, file_result)
        if file_result.was_successful and detached is not None:
            self._attach_module_entity(file_path, file_result, detached, module_entities)

    def _attach_module_entity(
        self,
        file_path: Path,
        file_result: FileAnalysisResult,
        detached: _file_analysis.DetachedModule,
        module_entities: list[_ModuleSlot],
    ) -> None:
        """Añade la entidad que envió un proceso con sus nodos de Astroid ya asignados.

        Si no se pueden asignar (p. ej. el archivo cambió entre medias) se reconstruye.
        """
        module_entity = _file_analysis.attach_module_entity(
            self.parser, file_path, detached, self._project_root
        )
        if module_entity is None:
            self._collect_module_entity(file_path, file_result, module_entities)
        else:
            module_entities.append(module_entity)

    def _analyze_project_file(
        self,
        file_path: Path,
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
        module_entities: list[_ModuleSlot],
    ) -> None:
        """Analiza un archivo del proyecto y acumula su resultado en ``result``.

        Si el archivo está en caché se reutiliza su resultado sin analizarlo.
        """
        if self._record_cached_result(file_path, result, module_entities):
            return
        file_result = self.analyze_file(file_path, project_config)
        self._store_in_cache(file_path, file_result)
        _project_analysis.record_file_result(result, file_path, file_result)
        if file_result.was_successful:
            self._take_module_entity(file_path, file_result, module_entities)

    def _take_module_entity(
        self,
        file_path: Path,
        file_result: FileAnalysisResult,
        module_entities: list[_ModuleSlot],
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
        module_entities: list[_ModuleSlot],
    ) -> None:
        """Recopila entidades de módulo para el análisis de proyecto."""
        module_entity = _file_analysis.rebuild_module_entity(
            self.parser, file_path, self._project_root
        )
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


def _open_cache_session(
    analyzer: Analyzer, python_files: list[Path], result: ProjectAnalysisResult
) -> ProjectCacheSession | None:
    """Sesión de caché del proyecto de ``result``; None sin caché o si no se puede usar.

    La huella del análisis incluye el parser y las métricas del analizador, en orden.
    """
    cache = analyzer.cache
    if cache is None:
        return None
    metrics = analyzer._ensure_metrics_engine()._get_metrics_to_apply()
    try:
        return cache.open_project(
            analysis_fingerprint(analyzer.parser, metrics), result, python_files
        )
    except Exception as e:
        logger.warning(f"Caché de análisis no disponible ({e}); se analiza sin caché")
        return None


@contextmanager
def _project_on_sys_path(project_root: Path) -> Iterator[None]:
    """Añade ``project_root`` a ``sys.path`` temporalmente para la inferencia de Astroid."""
    root_str = str(project_root.resolve())
    inserted = root_str not in sys.path
    if inserted:
        sys.path.insert(0, root_str)
    try:
        yield
    finally:
        if inserted:
            with suppress(ValueError):
                sys.path.remove(root_str)


def _forget_project_modules() -> None:
    """Quita de la caché global de Astroid los módulos de código de usuario.

    Astroid guarda por nombre los módulos que carga al inferir. Si se conservaran, un
    módulo homónimo de un análisis anterior en el mismo proceso (p. ej. ``pkg.base`` de
    otro proyecto) se usaría en la inferencia y el resultado dependería de lo analizado
    antes; así coincide además con el análisis en paralelo, cuyos procesos empiezan con
    la caché vacía. La biblioteca estándar y los paquetes instalados se conservan.
    """
    manager = astroid.MANAGER
    for name, module in list(manager.astroid_cache.items()):
        if not _is_library_module(module):
            del manager.astroid_cache[name]
    manager._mod_file_cache.clear()


def _is_library_module(module: Any) -> bool:
    """Indica si ``module`` es integrado o está en la biblioteca estándar o instalada."""
    file = getattr(module, "file", None)
    return file is None or str(file).startswith(_LIBRARY_DIRS)


def _shows_progress_bar(project_config: dict[str, Any]) -> bool:
    """Indica si la configuración pide barra de progreso visual."""
    return not project_config.get("no_progress_bar", False)


# --- Procesos de análisis en paralelo --------------------------------------------------


@dataclasses.dataclass
class _WorkerSetup:
    """Lo que necesita cada proceso para analizar archivos igual que este proceso."""

    workers: int
    parser: IASTParser
    file_processor: IFileProcessor
    specific_metrics: list[IMetric] | None
    config: dict[str, Any]
    project_root: Path


# Salida de un proceso: resultado del archivo y su entidad de módulo sin nodos de Astroid
_WorkerOutput = tuple[FileAnalysisResult, "_file_analysis.DetachedModule | None"]

# Analizador de cada proceso (lo crea ``_init_worker`` al arrancar el proceso)
_worker_analyzer: Analyzer | None = None


def _new_worker_pool(setup: _WorkerSetup) -> ProcessPoolExecutor:
    """Procesos de análisis (``spawn``: no heredan hilos ni estado del proceso actual)."""
    logger.info(f"Analizando archivos con {setup.workers} procesos")
    return ProcessPoolExecutor(
        max_workers=setup.workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init_worker,
        initargs=(setup,),
    )


def _submit_files(
    executor: ProcessPoolExecutor, python_files: list[Path], project_config: dict[str, Any]
) -> Iterator[Future[_WorkerOutput]]:
    """Encola el análisis de todos los archivos; los futuros se recorren en su orden."""
    futures = [
        executor.submit(_analyze_file_in_worker, path, project_config) for path in python_files
    ]
    return iter(futures)


def _init_worker(setup: _WorkerSetup) -> None:
    """Prepara un proceso: misma configuración (umbrales, logging) y su analizador.

    Al terminar, el proceso congela el recolector de basura: así no recorre las cachés
    de Astroid al cerrar el intérprete (casi un segundo por proceso).
    """
    global _worker_analyzer
    atexit.register(gc.freeze)
    root_str = str(setup.project_root.resolve())
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    config = get_config()
    config.update_from_dict(setup.config)
    configure_logging(log_file=config.get("log_file"))
    _worker_analyzer = Analyzer(setup.parser, setup.file_processor, setup.specific_metrics)
    _worker_analyzer._project_root = setup.project_root


def _analyze_file_in_worker(file_path: Path, config: dict[str, Any]) -> _WorkerOutput:
    """Analiza ``file_path`` en el proceso actual (preparado con ``_init_worker``).

    Returns:
        El resultado del archivo y, si se analizó correctamente con Astroid, su entidad
        de módulo sin nodos de Astroid (para las métricas de proyecto).
    """
    analyzer = _worker_analyzer
    if analyzer is None:
        raise RuntimeError("El proceso de análisis no se ha inicializado")
    analyzer._module_cache = {}
    file_result = analyzer.analyze_file(file_path, config)
    module_entity = analyzer._module_cache.pop(Path(file_path).resolve(), None)
    analyzer._module_cache = None
    if module_entity is None or not file_result.was_successful:
        return file_result, None
    return file_result, _file_analysis.detach_module_entity(module_entity)


def _worker_output(file_path: Path, future: Future[_WorkerOutput]) -> _WorkerOutput:
    """Salida de un proceso o, si el proceso falló, un resultado con error crítico."""
    try:
        return future.result()
    except Exception as e:
        logger.error(f"Error crítico en el proceso que analizaba {file_path}: {e}")
        failed = _file_analysis.failed_file_result(
            file_path, f"Critical error: {e}", "parallel_analyzer"
        )
        return failed, None
