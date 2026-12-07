"""Servicio de logging y presentación para la aplicación."""

import logging
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

# Import RichHandler and Progress
try:
    from rich.console import Console
    from rich.logging import RichHandler
    from rich.panel import Panel
    from rich.progress import (
        BarColumn,
        Progress,
        TextColumn,
        TimeElapsedColumn,
        TimeRemainingColumn,
    )
    from rich.table import Table

    _RICH_AVAILABLE = True
except ImportError:
    RichHandler = None  # type: ignore
    Console = None  # type: ignore
    Panel = None  # type: ignore
    Table = None  # type: ignore
    _RICH_AVAILABLE = False

# Import tqdm as fallback
try:
    from tqdm import tqdm

    _TQDM_AVAILABLE = True
except ImportError:
    _TQDM_AVAILABLE = False


def _normalize_log_level(level: int | str, default: int = logging.INFO) -> int:
    """Convierte un nivel de logging (int o nombre) a su valor entero."""
    if isinstance(level, int) and not isinstance(level, bool):
        return level
    if isinstance(level, str):
        return logging.getLevelNamesMapping().get(level.upper(), default)
    return default


def _get_logging_config() -> dict[str, Any]:
    """Obtiene configuración de logging desde ConfigService o valores por defecto."""
    try:
        # Importar aquí para evitar import circular
        from pypex.services.config_service import get_config

        config = get_config()

        return {
            "console_level": _normalize_log_level(
                config.get("logging.console_level", logging.INFO), logging.INFO
            ),
            "file_level": _normalize_log_level(
                config.get("logging.file_level", logging.DEBUG), logging.DEBUG
            ),
            "format": config.get(
                "logging.format", "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
            ),
            "date_format": config.get("logging.date_format", "%Y-%m-%d %H:%M:%S"),
        }
    except ImportError:
        # Fallback si ConfigService no está disponible
        return {
            "console_level": logging.INFO,
            "file_level": logging.DEBUG,
            "format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            "date_format": "%Y-%m-%d %H:%M:%S",
        }


# Cacheo de loggers para reutilización
_loggers: dict[str, logging.Logger] = {}

# Archivo de log activo establecido por configure_logging()
_active_log_file: str | Path | None = None

# Centinela de configure_logging(): distingue "no indicado" de ``log_file=None``
_UNSET: Any = object()

# Logger padre de toda la jerarquía de PyPex: es el único que tiene handlers
# (consola + un único FileHandler); los loggers "pypex.*" heredan de él.
_PARENT_LOGGER_NAME = "pypex"

# Archivos de log explícitos pedidos con get_logger(name, log_file=...)
_explicit_log_files: dict[str, str | Path] = {}


class IProgressBar(Protocol):
    """Interfaz para barras de progreso."""

    def update(self, advance: int = 1, description: str | None = None) -> None:
        """Actualiza la barra de progreso."""
        ...

    def close(self) -> None:
        """Cierra la barra de progreso."""
        ...


class RichProgressBar:
    """Implementación de progress bar usando Rich."""

    def __init__(self, progress: Any, task_id: Any):
        self.progress = progress
        self.task_id = task_id

    def update(self, advance: int = 1, description: str | None = None) -> None:
        """Actualiza la barra de progreso."""
        kwargs: dict[str, Any] = {"advance": advance}
        if description:
            kwargs["description"] = description
        self.progress.update(self.task_id, **kwargs)

    def close(self) -> None:
        """Rich progress se cierra automáticamente con el context manager."""
        pass


class TqdmProgressBar:
    """Implementación de progress bar usando tqdm."""

    def __init__(self, tqdm_instance: Any):
        self.tqdm_instance = tqdm_instance

    def update(self, advance: int = 1, description: str | None = None) -> None:
        """Actualiza la barra de progreso."""
        if description:
            self.tqdm_instance.set_description(description)
        self.tqdm_instance.update(advance)

    def close(self) -> None:
        """Cierra la barra de progreso."""
        self.tqdm_instance.close()


class SimpleProgressBar:
    """Implementación simple de progress bar usando prints en stderr."""

    def __init__(self, total: int, description: str = "Progress"):
        self.total = total
        self.current = 0
        self.description = description
        self.start_time = time.time()
        self.last_print_time = 0.0
        self._print_progress()

    def update(self, advance: int = 1, description: str | None = None) -> None:
        """Actualiza la barra de progreso."""
        self.current += advance
        if description:
            self.description = description

        # Solo imprimir cada segundo o al completar
        current_time = time.time()
        if current_time - self.last_print_time >= 1.0 or self.current >= self.total:
            self._print_progress()
            self.last_print_time = current_time

    def _print_progress(self) -> None:
        """Imprime el progreso actual."""
        if self.total > 0:
            percentage = (self.current / self.total) * 100
            elapsed = time.time() - self.start_time

            if self.current > 0 and elapsed > 0:
                rate = self.current / elapsed
                eta = (self.total - self.current) / rate if rate > 0 else 0
                print(
                    f"\r{self.description}: {self.current}/{self.total} ({percentage:.1f}%) "
                    f"- ETA: {eta:.0f}s",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                print(
                    f"\r{self.description}: {self.current}/{self.total} ({percentage:.1f}%)",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )

        if self.current >= self.total:
            print(file=sys.stderr)  # Nueva línea al completar

    def close(self) -> None:
        """Finaliza la barra de progreso."""
        if self.current < self.total:
            self.current = self.total
            self._print_progress()


class _DisabledProgressBar:
    """Barra de progreso que no muestra nada."""

    def update(self, advance: int = 1, description: str | None = None) -> None:
        """No hace nada."""

    def close(self) -> None:
        """No hace nada."""


# Barra de progreso abierta y la función que la libera
_ProgressBackend = tuple[IProgressBar, Callable[[], object]]


def _build_disabled_bar() -> _ProgressBackend:
    bar = _DisabledProgressBar()
    return bar, bar.close


def _new_rich_progress() -> "Progress":
    return Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeRemainingColumn(),
        TimeElapsedColumn(),
        # La interfaz de progreso va a stderr: stdout queda para el reporte
        console=Console(stderr=True),
        redirect_stdout=False,
        transient=True,
    )


def _build_rich_bar(total: int, description: str) -> _ProgressBackend | None:
    """Barra de Rich ya iniciada, o None si no puede crearse."""
    try:
        progress = _new_rich_progress()
        progress.start()
        try:
            task_id = progress.add_task(description, total=total)
        except Exception:
            progress.stop()
            raise
        return RichProgressBar(progress, task_id), progress.stop
    except Exception:
        return None  # Fallback a la siguiente opción


def _build_tqdm_bar(total: int, description: str) -> _ProgressBackend | None:
    """Barra de tqdm, o None si no puede crearse."""
    try:
        tqdm_instance = tqdm(total=total, desc=description)
        return TqdmProgressBar(tqdm_instance), tqdm_instance.close
    except Exception:
        return None  # Fallback a la implementación simple


def _build_simple_bar(total: int, description: str) -> _ProgressBackend:
    bar = SimpleProgressBar(total, description)
    return bar, bar.close


class ProgressBarManager:
    """Gestor de barras de progreso que selecciona la mejor implementación disponible."""

    def __init__(self, prefer_rich: bool = True, prefer_tqdm: bool = True):
        self.prefer_rich = prefer_rich
        self.prefer_tqdm = prefer_tqdm

    @contextmanager
    def create_progress_bar(
        self, total: int, description: str = "Progress", disable: bool = False
    ) -> Iterator[IProgressBar]:
        """Crea una barra de progreso usando la mejor implementación disponible.

        Args:
            total: Número total de elementos a procesar
            description: Descripción de la tarea
            disable: Si True, desactiva la barra de progreso

        Yields:
            IProgressBar: Instancia de barra de progreso
        """
        bar, close = (
            _build_disabled_bar() if disable else self._open_progress_bar(total, description)
        )
        try:
            yield bar
        finally:
            close()

    def _open_progress_bar(self, total: int, description: str) -> _ProgressBackend:
        """Abre la barra preferida disponible: Rich, tqdm o la implementación simple."""
        builders = []
        if self.prefer_rich and _RICH_AVAILABLE:
            builders.append(_build_rich_bar)
        if self.prefer_tqdm and _TQDM_AVAILABLE:
            builders.append(_build_tqdm_bar)

        for build in builders:
            backend = build(total, description)
            if backend is not None:
                return backend
        return _build_simple_bar(total, description)


# Instancia global del gestor de progress bars
_progress_manager = ProgressBarManager()


class IPresentationService(Protocol):
    """Interfaz para servicios de presentación."""

    def print_success(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de éxito."""
        ...

    def print_info(self, message: str, **kwargs) -> None:
        """Imprime un mensaje informativo."""
        ...

    def print_warning(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de advertencia."""
        ...

    def print_error(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de error."""
        ...

    def create_table(self, title: str = "", **kwargs) -> Any:
        """Crea una tabla para mostrar datos."""
        ...

    def create_panel(self, content: str, title: str = "", **kwargs) -> Any:
        """Crea un panel informativo."""
        ...

    def print_table(self, table: Any) -> None:
        """Imprime una tabla."""
        ...

    def print_panel(self, panel: Any) -> None:
        """Imprime un panel."""
        ...


class RichPresentationService:
    """Servicio de presentación usando Rich.

    Los errores van a ``error_console`` (stderr por defecto) para que no se mezclen con
    la salida normal cuando esta se redirige o se procesa con otras herramientas.
    """

    def __init__(self, console: Console | None = None, error_console: Console | None = None):
        self.console = console or Console()
        self.error_console = error_console or Console(stderr=True)

    def print_success(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de éxito."""
        self.console.print(f"✅ [bold green]{message}[/bold green]", **kwargs)

    def print_info(self, message: str, **kwargs) -> None:
        """Imprime un mensaje informativo."""
        self.console.print(f"ℹ️ [cyan]{message}[/cyan]", **kwargs)

    def print_warning(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de advertencia."""
        self.console.print(f"⚠️ [yellow]{message}[/yellow]", **kwargs)

    def print_error(self, message: str, **kwargs) -> None:
        """Imprime un mensaje de error en la consola de errores (stderr)."""
        self.error_console.print(f"❌ [bold red]{message}[/bold red]", **kwargs)

    @staticmethod
    def create_table(title: str = "", **kwargs) -> Table:
        """Crea una tabla para mostrar datos."""
        return Table(title=title, **kwargs)

    @staticmethod
    def create_panel(content: str, title: str = "", **kwargs) -> Panel:
        """Crea un panel informativo."""
        return Panel(content, title=title, **kwargs)

    def print_table(self, table: Table) -> None:
        """Imprime una tabla."""
        self.console.print(table)

    def print_panel(self, panel: Panel) -> None:
        """Imprime un panel."""
        self.console.print(panel)

    def print(self, *args, **kwargs) -> None:
        """Imprime usando Rich console."""
        self.console.print(*args, **kwargs)


class FallbackPresentationService:
    """Servicio de presentación usando print estándar."""

    @staticmethod
    def print_success(message: str, **kwargs) -> None:
        """Imprime un mensaje de éxito."""
        print(f"✅ {message}")

    @staticmethod
    def print_info(message: str, **kwargs) -> None:
        """Imprime un mensaje informativo."""
        print(f"ℹ️ {message}")

    @staticmethod
    def print_warning(message: str, **kwargs) -> None:
        """Imprime un mensaje de advertencia."""
        print(f"⚠️ {message}")

    @staticmethod
    def print_error(message: str, **kwargs) -> None:
        """Imprime un mensaje de error en stderr."""
        print(f"❌ {message}", file=sys.stderr)

    @staticmethod
    def create_table(title: str = "", **kwargs) -> dict:
        """Crea una representación de tabla como diccionario."""
        return {"title": title, "columns": [], "rows": [], **kwargs}

    @staticmethod
    def create_panel(content: str, title: str = "", **kwargs) -> dict:
        """Crea una representación de panel como diccionario."""
        return {"content": content, "title": title, **kwargs}

    @staticmethod
    def print_table(table: dict) -> None:
        """Imprime una tabla usando formato texto plano."""
        if table["title"]:
            print(f"\n{table['title']}")
            print("=" * len(table["title"]))

        # Imprimir headers si existen
        if "columns" in table and table["columns"]:
            headers = " | ".join(col.get("header", "") for col in table["columns"])
            print(headers)
            print("-" * len(headers))

        # Imprimir filas si existen
        if "rows" in table and table["rows"]:
            for row in table["rows"]:
                print(" | ".join(str(cell) for cell in row))

    @staticmethod
    def print_panel(panel: dict) -> None:
        """Imprime un panel usando formato texto plano."""
        title = panel.get("title", "")
        content = panel.get("content", "")

        if title:
            print(f"\n{title}")
            print("=" * len(title))

        print(content)

    @staticmethod
    def print(*args, **kwargs) -> None:
        """Imprime usando print estándar."""
        print(*args, **kwargs)


# Instancia global del servicio de presentación
_presentation_service: IPresentationService | None = None


def configure_presentation_service(prefer_rich: bool = True) -> IPresentationService:
    """Configura y retorna el servicio de presentación.

    Args:
        prefer_rich: Si preferir Rich cuando esté disponible

    Returns:
        IPresentationService: Servicio de presentación configurado
    """
    global _presentation_service

    if prefer_rich and _RICH_AVAILABLE:
        _presentation_service = RichPresentationService()
    else:
        _presentation_service = FallbackPresentationService()

    return _presentation_service


def get_presentation_service() -> IPresentationService:
    """Obtiene el servicio de presentación.

    Returns:
        IPresentationService: Servicio de presentación activo
    """
    global _presentation_service

    if _presentation_service is None:
        _presentation_service = configure_presentation_service()

    return _presentation_service


def configure_logging(
    console_level: int | str | None = None,
    file_level: int | str | None = None,
    log_file: str | Path | None = _UNSET,
    log_format: str | None = None,
) -> None:
    """Configura el sistema de logging de PyPex con niveles y archivo.

    Solo se configuran los handlers del logger padre ``pypex`` (y los de los loggers
    con archivo propio); el logger raíz de Python no se modifica.

    Args:
        console_level: Nivel de logging para consola
        file_level: Nivel de logging para archivo
        log_file: Archivo de log. Si no se indica se mantiene el archivo activo;
            ``None`` lo desactiva explícitamente (y cierra su handler).
        log_format: Formato de log opcional
    """
    global _active_log_file

    from pypex.services.config_service import get_config

    config = get_config()

    # Persistir los parámetros para que los loggers nuevos los hereden
    if console_level is not None:
        config.set("logging.console_level", _normalize_log_level(console_level, logging.INFO))
    if file_level is not None:
        config.set("logging.file_level", _normalize_log_level(file_level, logging.DEBUG))
    if log_format is not None:
        config.set("logging.format", log_format)
    if log_file is not _UNSET:
        _active_log_file = log_file

    # Obtener configuración resultante
    logging_config = _get_logging_config()

    # Handlers únicos (consola + archivo) en el logger padre "pypex"
    _configure_parent_logger(logging_config)

    # Aplicar a loggers existentes (los hijos de "pypex" solo heredan del padre)
    for name, logger in _loggers.items():
        _configure_logger_handlers(logger, _explicit_log_files.get(name), logging_config)


def configure_progress_bars(prefer_rich: bool = True, prefer_tqdm: bool = True) -> None:
    """Configura las preferencias para las barras de progreso.

    Args:
        prefer_rich: Si preferir Rich para las barras de progreso
        prefer_tqdm: Si preferir tqdm como fallback
    """
    global _progress_manager
    _progress_manager = ProgressBarManager(prefer_rich=prefer_rich, prefer_tqdm=prefer_tqdm)


def get_progress_manager() -> ProgressBarManager:
    """Obtiene el gestor de barras de progreso.

    Returns:
        ProgressBarManager: Gestor de barras de progreso
    """
    return _progress_manager


def get_logger(name: str, log_file: str | Path | None = None) -> logging.Logger:
    """
    Obtiene un logger configurado con el nombre especificado.

    Los loggers ``pypex.*`` no tienen handlers propios: propagan al logger padre
    ``"pypex"``, que es el único con handlers de consola y de archivo. Si se pasa
    ``log_file`` (o el nombre no pertenece a PyPex) el logger se configura de forma
    independiente.

    Args:
        name: Nombre del logger (típicamente __name__)
        log_file: Archivo de log opcional

    Returns:
        Logger configurado
    """
    if log_file is not None:
        _explicit_log_files[name] = log_file
        # Reconfigurar aunque ya exista en la caché: el archivo explícito manda
        logger = logging.getLogger(name)
        _loggers[name] = logger
        _ensure_parent_logger()
        _configure_logger_handlers(logger, log_file)
        return logger

    if name in _loggers:
        return _loggers[name]

    logger = logging.getLogger(name)
    _ensure_parent_logger()
    _configure_logger_handlers(logger, _explicit_log_files.get(name))
    _loggers[name] = logger

    return logger


def _close_handlers(logger: logging.Logger) -> None:
    """Quita y cierra todos los handlers de un logger."""
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()


def _is_pypex_child(logger: logging.Logger) -> bool:
    return logger.name.startswith(f"{_PARENT_LOGGER_NAME}.")


def _ensure_parent_logger() -> None:
    """Configura el logger padre ``pypex`` si todavía no tiene handlers."""
    if not logging.getLogger(_PARENT_LOGGER_NAME).handlers:
        _configure_parent_logger()


def _configure_parent_logger(logging_config: dict[str, Any] | None = None) -> None:
    """Configura los handlers del logger padre ``pypex`` (los hijos heredan de él)."""
    _configure_direct_logger(logging.getLogger(_PARENT_LOGGER_NAME), None, logging_config)


def _configure_logger_handlers(
    logger: logging.Logger,
    log_file: str | Path | None = None,
    logging_config: dict[str, Any] | None = None,
) -> None:
    """Configura los handlers de un logger específico.

    * ``pypex.*`` sin ``log_file`` explícito: sin handlers propios, nivel ``NOTSET``
      y propagación al padre ``pypex`` (así hay un único ``FileHandler``).
    * Resto de casos (el propio ``pypex``, ``log_file`` explícito o loggers ajenos a
      PyPex): handlers propios y sin propagación.
    """
    if log_file is None and _is_pypex_child(logger):
        _close_handlers(logger)
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
        return

    _configure_direct_logger(logger, log_file, logging_config)


def _full_formatter(logging_config: dict[str, Any]) -> logging.Formatter:
    return logging.Formatter(fmt=logging_config["format"], datefmt=logging_config["date_format"])


def _build_console_handler(level: int, logging_config: dict[str, Any]) -> logging.Handler:
    """Handler de consola (stderr): Rich si está disponible, ``StreamHandler`` si no."""
    handler: logging.Handler
    # Formato simplificado para Rich, completo para StreamHandler
    if _RICH_AVAILABLE:
        handler = RichHandler(console=Console(stderr=True), show_time=False, show_path=False)
        formatter = logging.Formatter("%(message)s")
    else:
        handler = logging.StreamHandler(sys.stderr)
        formatter = _full_formatter(logging_config)
    handler.setLevel(level)
    handler.setFormatter(formatter)
    return handler


def _build_file_handler(
    log_file: str | Path, level: int, logging_config: dict[str, Any]
) -> logging.Handler:
    """Handler de archivo; crea el directorio del log si no existe."""
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(_full_formatter(logging_config))
    return handler


def _configure_direct_logger(
    logger: logging.Logger,
    log_file: str | Path | None = None,
    logging_config: dict[str, Any] | None = None,
) -> None:
    """Instala handlers de consola y archivo directamente en ``logger``."""
    # Obtener configuración actual
    if logging_config is None:
        logging_config = _get_logging_config()
    effective_log_file = log_file if log_file is not None else _active_log_file
    console_level = _normalize_log_level(logging_config["console_level"], logging.INFO)
    file_level = _normalize_log_level(logging_config["file_level"], logging.DEBUG)

    # Limpiar handlers existentes (cerrándolos para no filtrar descriptores)
    _close_handlers(logger)

    # Los loggers de PyPex tienen sus propios handlers; sin esto el mensaje
    # se emitiría también por el handler raíz que añade logging.basicConfig()
    logger.propagate = False

    logger.addHandler(_build_console_handler(console_level, logging_config))
    if effective_log_file:
        logger.addHandler(_build_file_handler(effective_log_file, file_level, logging_config))

    logger.setLevel(min(console_level, file_level) if effective_log_file else console_level)
