"""Analizador principal para el cálculo de métricas de complejidad en código Python.

Este módulo contiene la implementación principal del analizador PyPex, que coordina
todo el proceso de análisis de código Python. Maneja tanto archivos individuales
como proyectos completos, integrando parseo AST con cálculo de métricas.

Classes:
    Analyzer: Coordinador principal del proceso de análisis

Note:
    Utiliza estrategia de fallback: Astroid para análisis avanzado, AST estándar
    como alternativa si Astroid falla.
"""

from __future__ import annotations

import io
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pypex.core.interfaces import (
    FileAnalysisResult,
    IAnalyzer,
    IASTParser,
    IFileProcessor,
    InvalidProjectError,
    ProjectAnalysisResult,
)
from pypex.core.project import Project
from pypex.core.results import AnalysisError, ErrorSeverity
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Module as ModuleEntity
from pypex.parser.code_entities import Project as ProjectEntity
from pypex.parser.node_visitor import ASTNodeVisitor
from pypex.services.config_service import get_config
from pypex.services.logging_service import get_logger, get_progress_manager

if TYPE_CHECKING:
    from pypex.metrics.base import IMetric
    from pypex.metrics.engine import MetricsEngine

logger = get_logger(__name__)


def _count_lines(source: str) -> int:
    """Cuenta líneas como al iterar el archivo (solo ``\\n`` separa líneas).

    ``str.splitlines()`` también corta en ``\\f``, ``\\x1c``, ``\\u2028``..., lo que
    desalinearía el conteo con los números de línea de astroid.
    """
    if not source:
        return 0
    return source.count("\n") + (0 if source.endswith("\n") else 1)


def _split_lines(source: str) -> list[str]:
    """Divide el código en líneas conservando el salto (equivale a ``readlines()``)."""
    return io.StringIO(source).readlines()


# Centinela para distinguir "sin entrada en caché" de "Astroid falló" (None)
_MISSING = object()


def _count_file_lines(path: Path) -> int:
    """Cuenta las líneas leyendo el archivo ignorando errores de codificación."""
    with open(path, encoding="utf-8", errors="ignore") as f:
        return sum(1 for _ in f)


def _source_kwargs(source: str | None) -> dict[str, str]:
    """Argumentos para reutilizar el código ya leído en el parser, si lo hay."""
    return {"source": source} if source is not None else {}


def _file_validation_error(path: Path) -> str | None:
    """Motivo por el que ``path`` no se puede analizar como archivo Python, o None."""
    if not path.exists() or not path.is_file():
        return f"El archivo {path} no existe o no es un archivo."
    if path.suffix != ".py":
        return f"El archivo {path} no es un archivo Python."
    return None


def _log_progress(idx: int, total_files: int, file_path: Path) -> None:
    """Registra el progreso periódicamente cuando no hay barra de progreso visual."""
    if (idx + 1) % 10 == 0 or idx == total_files - 1 or total_files < 10:
        logger.info(f"Procesando archivo {idx + 1}/{total_files}: {file_path}")


def _add_critical_project_error(
    result: ProjectAnalysisResult, message: str, component: str
) -> None:
    """Registra en el log y en el resultado un error que impide analizar el proyecto."""
    logger.error(message)
    result.global_errors.append(
        AnalysisError(message=message, severity=ErrorSeverity.CRITICAL, component=component)
    )


def _elapsed_ms(start_time: float) -> float:
    return (time.time() - start_time) * 1000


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

        # Importar en tiempo de ejecución para evitar imports circulares
        from pypex.metrics.engine import MetricsEngine

        self.metrics_engine = MetricsEngine(specific_metrics)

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
        from pypex.metrics.engine import MetricsEngine

        self.metrics = metrics
        self.metrics_engine = MetricsEngine(specific_metrics=metrics)
        logger.debug(f"Motor de métricas configurado con {len(metrics)} métricas específicas")

    def _ensure_metrics_engine(self) -> MetricsEngine:
        """Asegura que el motor de métricas esté inicializado y lo devuelve."""
        if self.metrics_engine is None:
            logger.debug("Motor de métricas no inicializado, creando instancia por defecto.")
            from pypex.metrics.engine import MetricsEngine

            self.metrics_engine = MetricsEngine(specific_metrics=getattr(self, "metrics", None))
        return self.metrics_engine

    def _read_source(self, path: Path) -> str | None:
        """Lee el archivo una sola vez a través del parser; ``None`` si no es posible.

        Si la lectura falla (p. ej. codificación inválida), el parseo posterior
        vuelve a intentarlo y registra el error con su severidad.
        """
        try:
            source = self.parser.read_source(path)
        except Exception as e:
            logger.debug(f"No se pudo leer {path} por adelantado: {e}")
            return None
        return source if isinstance(source, str) else None

    def _read_file_info(self, path: Path) -> tuple[int, int, str | None]:
        """Devuelve tamaño, número de líneas y código fuente (None si no se pudo leer).

        El código fuente se lee una sola vez y se reutiliza en el conteo de líneas,
        el parseo con astroid, el visitor y el fallback a AST estándar.
        """
        file_size = 0
        line_count = 0
        source: str | None = None
        try:
            if path.exists():
                file_size = path.stat().st_size
                source = self._read_source(path)
                line_count = _count_lines(source) if source is not None else _count_file_lines(path)
        except Exception:
            pass
        return file_size, line_count, source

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
            FileAnalysisResult: Resultados del análisis.

        Raises:
            FileNotFoundError: Si el archivo no existe.
            InvalidPythonFileError: Si el archivo no es un archivo Python.
        """
        start_time = time.time()
        path = Path(file_path)
        file_size, line_count, source = self._read_file_info(path)

        result = FileAnalysisResult(
            file_path=path,
            module_name=path.stem,
            file_size=file_size,
            line_count=line_count,
        )

        validation_error = _file_validation_error(path)
        if validation_error is not None:
            result.errors.append(
                AnalysisError(
                    message=validation_error,
                    severity=ErrorSeverity.CRITICAL,
                    component="file_analyzer",
                    file_path=str(path),
                )
            )
            result.analysis_time_ms = _elapsed_ms(start_time)
            return result

        logger.debug(f"Analizando archivo: {path}")

        try:
            module_entity = self._analyze_module(path, source, result)
            if self._module_cache is not None:
                self._module_cache[path.resolve()] = module_entity
        except Exception as e_critical:
            logger.error(f"Error crítico al analizar {file_path}: {str(e_critical)}")
            result.errors.append(
                AnalysisError(
                    message=f"Critical error: {str(e_critical)}",
                    severity=ErrorSeverity.CRITICAL,
                    component="file_analyzer",
                    file_path=str(path),
                )
            )

        result.analysis_time_ms = _elapsed_ms(start_time)
        return result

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
            astroid_tree_root = self.parser.parse_with_astroid(str(path), **_source_kwargs(source))
            astroid_visitor = AstroidNodeVisitor(
                astroid_tree_root,
                str(path),
                source_lines=_split_lines(source) if source is not None else None,
            )
            module_entity = astroid_visitor.analyze()
            if module_entity:
                self._apply_module_metrics(module_entity, result)
            logger.debug(f"Análisis con astroid completado para {path}")
        except Exception as e_astroid:
            self._analyze_with_ast_fallback(path, source, result, e_astroid)
        return module_entity

    def _apply_module_metrics(
        self, module_entity: ModuleEntity, result: FileAnalysisResult
    ) -> None:
        """Rellena las métricas del módulo y sus entidades (funciones y clases)."""
        engine = self._ensure_metrics_engine()
        result.module_metrics = engine.calculate_all_for_module(module_entity)
        result.entities = engine.get_entities_from_module(module_entity)

    def _analyze_with_ast_fallback(
        self,
        path: Path,
        source: str | None,
        result: FileAnalysisResult,
        astroid_error: Exception,
    ) -> None:
        """Registra el fallo de Astroid y extrae métricas básicas con AST estándar."""
        logger.warning(
            f"No se pudo realizar análisis avanzado con astroid para {path}: {str(astroid_error)}. "
            f"Utilizando AST estándar como alternativa."
        )
        result.errors.append(
            AnalysisError(
                message=f"Astroid analysis failed: {str(astroid_error)}",
                severity=ErrorSeverity.WARNING,
                component="astroid_parser",
                file_path=str(path),
            )
        )

        try:
            ast_tree = self.parser.parse_file(str(path), **_source_kwargs(source))
            ast_visitor = ASTNodeVisitor()
            ast_visitor.visit(ast_tree)
            result.basic_ast_data = ast_visitor.get_metrics()
        except Exception as e_ast:
            logger.error(f"Fallback a AST estándar también falló para {path}: {str(e_ast)}")
            result.errors.append(
                AnalysisError(
                    message=f"AST fallback failed: {str(e_ast)}",
                    severity=ErrorSeverity.ERROR,
                    component="ast_parser",
                    file_path=str(path),
                )
            )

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
            ProjectAnalysisResult: Resultados completos del análisis.

        Raises:
            FileNotFoundError: Si la ruta no existe
            InvalidProjectError: Si la ruta no contiene archivos Python válidos
        """
        start_time = time.time()
        path_obj = Path(path)
        # Resolver para que rutas como "." produzcan un nombre de proyecto real
        resolved_path = path_obj.resolve()

        result = ProjectAnalysisResult(
            project_name=resolved_path.name or "current_project",
            root_path=resolved_path,
            analysis_timestamp=datetime.now().isoformat(),
        )

        if not path_obj.exists() or not path_obj.is_dir():
            _add_critical_project_error(
                result,
                f"El directorio del proyecto {path_obj} no existe o no es un directorio.",
                "project_analyzer",
            )
        else:
            logger.info(f"Analizando proyecto en: {path_obj}")
            project_config = config or self.config.get_all()
            project_manager = self._create_project_manager(path_obj, project_config, result)
            if project_manager is not None:
                module_entities = self._analyze_project_files(
                    project_manager.python_files, project_config, result
                )
                if module_entities:
                    self._calculate_project_metrics(result, module_entities)

        result.analysis_time_ms = _elapsed_ms(start_time)
        return result

    def _create_project_manager(
        self, path_obj: Path, project_config: dict[str, Any], result: ProjectAnalysisResult
    ) -> Project | None:
        """Crea el gestor del proyecto; None (con el error registrado) si no es válido."""
        try:
            project_manager = self.project_class(
                path=path_obj,
                file_processor=self.file_processor,
                ast_parser=self.parser,
                ignore_patterns=project_config.get("ignore_patterns"),
                max_file_size=project_config.get("max_file_size", 1024 * 1024),
            )
            if project_manager.python_files:
                return project_manager
            message = f"El directorio {path_obj} no contiene archivos Python válidos."
        except InvalidProjectError as ipe:
            message = str(ipe)
        except Exception as e_proj_init:
            message = f"Error al inicializar el gestor de proyecto: {e_proj_init}"
        _add_critical_project_error(result, message, "project_manager")
        return None

    def _analyze_project_files(
        self,
        python_files: list[Path],
        project_config: dict[str, Any],
        result: ProjectAnalysisResult,
    ) -> list[ModuleEntity]:
        """Analiza cada archivo del proyecto y devuelve las entidades de módulo obtenidas."""
        module_entities: list[ModuleEntity] = []
        total_files = len(python_files)
        result.total_files = total_files
        use_progress_bar = not project_config.get("no_progress_bar", False)

        self._module_cache = {}
        try:
            with get_progress_manager().create_progress_bar(
                total=total_files,
                description="Analizando archivos del proyecto...",
                disable=not use_progress_bar,
            ) as progress_bar:
                for idx, file_path_obj in enumerate(python_files):
                    progress_bar.update(0, description=f"Analizando: {file_path_obj.name}")
                    if not use_progress_bar:
                        _log_progress(idx, total_files, file_path_obj)
                    self._analyze_project_file(
                        file_path_obj, project_config, result, module_entities
                    )
                    progress_bar.update(1)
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
        result.files[str(file_path)] = file_result

        if file_result.was_successful:
            result.successful_files += 1
            self._take_module_entity(file_path, file_result, module_entities)
        else:
            result.failed_files += 1

        result.total_lines_of_code += file_result.line_count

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

    def _calculate_project_metrics(
        self, result: ProjectAnalysisResult, module_entities: list[ModuleEntity]
    ) -> None:
        """Calcula las métricas a nivel de proyecto a partir de sus módulos."""
        try:
            project_entity = ProjectEntity(
                name=result.project_name,
                root_path=result.root_path,
                modules=module_entities,
            )
            engine = self._ensure_metrics_engine()
            result.project_metrics = engine.calculate_all_for_project(project_entity)
        except Exception as e_proj_metrics:
            logger.error(f"Error al calcular métricas a nivel de proyecto: {e_proj_metrics}")
            result.global_errors.append(
                AnalysisError(
                    message=f"Error calculando métricas de proyecto: {e_proj_metrics}",
                    severity=ErrorSeverity.WARNING,
                    component="project_metrics",
                )
            )

    def _collect_module_entity(
        self,
        file_path: Path,
        file_result: FileAnalysisResult,
        module_entities: list[ModuleEntity],
    ) -> None:
        """Recopila entidades de módulo para el análisis de proyecto."""
        try:
            # Intentar recrear la entidad del módulo usando Astroid
            astroid_tree_root = self.parser.parse_with_astroid(str(file_path))
            astroid_visitor = AstroidNodeVisitor(astroid_tree_root, str(file_path))
            module_entity = astroid_visitor.analyze()

            if module_entity:
                module_entities.append(module_entity)
        except Exception as e:
            logger.warning(f"No se pudo recopilar entidad de módulo para {file_path}: {e}")

    def _is_excluded_single_file(self, path_obj: Path) -> bool:
        """Indica si el procesador de archivos excluye un archivo analizado en solitario."""
        return self.file_processor.should_ignore(path_obj, path_obj.parent) is True

    def _single_file_exclusion_reason(self, path_obj: Path) -> str:
        """Mensaje que explica por qué se descarta un archivo individual."""
        max_size = getattr(self.file_processor, "max_file_size", None)
        try:
            size = path_obj.stat().st_size
        except OSError:
            size = 0
        if isinstance(max_size, int) and size > max_size:
            return (
                f"El archivo {path_obj} no se analiza: su tamaño ({size} bytes) "
                f"supera el máximo permitido ({max_size} bytes)."
            )
        return f"El archivo {path_obj} no se analiza: coincide con un patrón de exclusión."

    def analyze(
        self, path: str | Path, config: dict[str, Any] | None = None
    ) -> ProjectAnalysisResult:
        """Analiza la ruta especificada, que puede ser un archivo o directorio.

        Args:
            path: Ruta al archivo o directorio a analizar.
            config: Configuración opcional para el análisis.

        Returns:
            ProjectAnalysisResult: Resultados del análisis.

        Raises:
            FileNotFoundError: Si la ruta no existe o no es archivo/directorio.
        """
        path_obj = Path(path)

        if not path_obj.exists():
            # Crear resultado de error
            result = ProjectAnalysisResult(
                project_name="Unknown",
                root_path=path_obj,
                analysis_timestamp=datetime.now().isoformat(),
            )
            error_msg = f"La ruta {path_obj} no existe."
            logger.error(error_msg)
            result.global_errors.append(
                AnalysisError(
                    message=error_msg,
                    severity=ErrorSeverity.CRITICAL,
                    component="analyzer",
                )
            )
            return result

        current_config = config or self.config.get_all()

        if path_obj.is_file():
            # Análisis de archivo único - crear proyecto con un solo archivo
            result = ProjectAnalysisResult(
                project_name=path_obj.stem,
                root_path=path_obj.parent,
                analysis_timestamp=datetime.now().isoformat(),
                total_files=1,
            )

            # Los archivos .py también respetan --ignore y --max-file-size
            if path_obj.suffix == ".py" and self._is_excluded_single_file(path_obj):
                result.total_files = 0
                reason = self._single_file_exclusion_reason(path_obj)
                logger.warning(reason)
                result.global_errors.append(
                    AnalysisError(
                        message=reason,
                        severity=ErrorSeverity.WARNING,
                        component="analyzer",
                        file_path=str(path_obj),
                    )
                )
                return result

            file_result = self.analyze_file(path_obj, current_config)
            result.files[str(path_obj)] = file_result

            if file_result.was_successful:
                result.successful_files = 1
            else:
                result.failed_files = 1

            result.total_lines_of_code = file_result.line_count
            result.analysis_time_ms = file_result.analysis_time_ms

            return result
        elif path_obj.is_dir():
            return self.analyze_project(path_obj, current_config)
        else:
            # Crear resultado de error para tipos no soportados
            result = ProjectAnalysisResult(
                project_name="Unknown",
                root_path=path_obj,
                analysis_timestamp=datetime.now().isoformat(),
            )
            error_msg = f"La ruta {path_obj} no es un archivo o directorio analizable."
            logger.error(error_msg)
            result.global_errors.append(
                AnalysisError(
                    message=error_msg,
                    severity=ErrorSeverity.CRITICAL,
                    component="analyzer",
                )
            )
            return result
